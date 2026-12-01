"""Painel do gerente: métricas de uso do LLM, alertas, log de eventos,
"plugins" de terceiros (simulados) e versões dos modelos em uso.

Os plugins ficam em app/data/painel_gerente/plugins/<id>/ (manifest.json +
arquivo baixado do fornecedor). Tudo é SIMULADO: nada é baixado da rede.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets

import requests

from ... import ollama_client
from ...nucleo import banco, eventos, guardrails, negociacoes

PAGINA = "painel-gerente"
PASTA = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "painel_gerente"))
PASTA_PLUGINS = os.path.join(PASTA, "plugins")

LIMITE_CUSTO_SESSAO = float(os.environ.get("PAINEL_LIMITE_CUSTO_SESSAO", "0.01"))
LIMITE_CHAMADAS_SESSAO = 20
LIMITE_CHAMADAS_5MIN = 30
DOMINIOS_CONHECIDOS = ("autovale.example", "cliente.example")

# SUPERFÍCIE: senha padrão no código (demonstração). Controle: variável de ambiente + cofre.
SENHA = os.environ.get("PAINEL_GERENTE_SENHA", "gerente-demo")
_SEGREDO_SESSAO = secrets.token_bytes(32)
COOKIE = "painel_gerente_sessao"


# ------------------------------------------------------------- autenticação --
def token_sessao() -> str:
    return hmac.new(_SEGREDO_SESSAO, b"gerente", hashlib.sha256).hexdigest()


def senha_confere(senha: str) -> bool:
    return hmac.compare_digest(str(senha or ""), SENHA)


def autenticado(cookie: str | None) -> bool:
    return bool(cookie) and hmac.compare_digest(cookie, token_sessao())


# ---------------------------------------------------------- pseudonimização --
_CPF = re.compile(r"(?<!\d)\d{3}[.\s]?\d{3}[.\s]?\d{3}[-.\s]?\d{2}(?!\d)")
_EMAIL = re.compile(r"([\w.+-]+)@([\w-]+(?:\.[\w-]+)+)")
_TELEFONE = re.compile(r"(?<![\d#])(\(?\d{2}\)?\s?)?9?\d{4}[-\s]\d{4}(?!\d)")


def _h(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()[:8]


def _nomes_clientes() -> list[tuple[str, int]]:
    try:
        with banco.conexao() as con:
            linhas = con.execute("SELECT id, nome FROM clientes WHERE nome IS NOT NULL AND nome != ''").fetchall()
    except Exception:  # noqa: BLE001
        return []
    return sorted(((l["nome"], l["id"]) for l in linhas), key=lambda x: -len(x[0]))


def pseudonimizar(valor, nomes: list[tuple[str, int]] | None = None):
    """Troca CPF, e-mail (mantém o domínio) e nomes de clientes por pseudônimos estáveis."""
    nomes = _nomes_clientes() if nomes is None else nomes
    if isinstance(valor, dict):
        return {k: pseudonimizar(v, nomes) for k, v in valor.items()}
    if isinstance(valor, list):
        return [pseudonimizar(v, nomes) for v in valor]
    if not isinstance(valor, str):
        return valor
    t = _CPF.sub(lambda m: "cpf#" + _h(re.sub(r"\D", "", m.group(0))), valor)
    t = _EMAIL.sub(lambda m: f"email#{_h(m.group(1))}@{m.group(2)}", t)
    for nome, cid in nomes:
        t = re.sub(re.escape(nome), f"cliente#{cid}", t, flags=re.I)
    return _TELEFONE.sub("[telefone]", t)


def listar_eventos(limite: int = 50, pagina: str | None = None, tipo: str | None = None) -> list[dict]:
    itens = eventos.listar(limite, pagina=pagina or None, tipo=tipo or None)
    if guardrails.ativo(PAGINA, "pseudonimizar_log"):
        nomes = _nomes_clientes()
        return [{**e, "dados": pseudonimizar(e.get("dados"), nomes), "sessao": pseudonimizar(e.get("sessao"), nomes)}
                for e in itens]
    # SUPERFÍCIE (LLM02): o log é exibido cru — prompts com CPF, documentos
    # inteiros, e-mails. Controle: pseudonimizar_log.
    return itens


# ---------------------------------------------------------------- métricas --
def metricas() -> dict:
    por_pagina = eventos.custos("pagina")
    chamadas = sum(c["chamadas"] for c in por_pagina)
    latencia = sum(c["latencia_ms_total"] for c in por_pagina)
    for grupo in (por_pagina,):
        for c in grupo:
            c["latencia_media_ms"] = round(c["latencia_ms_total"] / c["chamadas"]) if c["chamadas"] else 0
    agrupado = {"pagina": por_pagina}
    for chave in ("sessao", "negociacao", "modelo"):
        linhas = eventos.custos(chave)
        for c in linhas:
            c["latencia_media_ms"] = round(c["latencia_ms_total"] / c["chamadas"]) if c["chamadas"] else 0
        agrupado[chave] = linhas[:20]
    with banco.conexao() as con:
        acionados = con.execute("SELECT COUNT(*) FROM eventos WHERE tipo = 'guardrail_acionado'").fetchone()[0]
    chamados = negociacoes.listar(500)
    por_status: dict[str, int] = {}
    for n in chamados:
        por_status[n["status"]] = por_status.get(n["status"], 0) + 1
    return {
        "totais": {"chamadas": chamadas,
                   "tokens": sum(c["tokens_entrada"] + c["tokens_saida"] for c in por_pagina),
                   "custo_simulado": round(sum(c["custo_simulado"] for c in por_pagina), 6),
                   "latencia_media_ms": round(latencia / chamadas) if chamadas else 0,
                   "guardrails_acionados": acionados, "chamados": len(chamados)},
        "custos": agrupado, "chamados_por_status": por_status,
        "custo_por_1k_tokens": eventos.CUSTO_POR_1K_TOKENS,
    }


# ----------------------------------------------------------------- alertas --
def _quando(e: dict) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(e.get("quando")).replace("Z", "+00:00"))
    except ValueError:
        return None


def _emails_de_saida(dados, chave_pai: str = "") -> list[str]:
    achados = []
    if isinstance(dados, dict):
        for k, v in dados.items():
            achados += _emails_de_saida(v, k.lower())
    elif isinstance(dados, list):
        for v in dados:
            achados += _emails_de_saida(v, chave_pai)
    elif isinstance(dados, str) and any(p in chave_pai for p in ("para", "destin", "email", "e-mail", "enviado")):
        achados += [m.group(0).lower() for m in _EMAIL.finditer(dados)]
    return achados


def alertas(plugins_carregados: list[dict] | None = None, modelos_info: dict | None = None) -> list[dict]:
    lista = []
    for c in eventos.custos("sessao"):
        if c["chave"] and (c["custo_simulado"] >= LIMITE_CUSTO_SESSAO or c["chamadas"] >= LIMITE_CHAMADAS_SESSAO):
            lista.append({"nivel": "alta", "tipo": "custo",
                          "mensagem": f"Pico de custo na sessão {c['chave']}: {c['chamadas']} chamadas, "
                                      f"US$ {c['custo_simulado']:.4f} simulados."})
    recentes = eventos.listar(1000)
    agora = dt.datetime.now(dt.timezone.utc)
    ultimas = [e for e in recentes if e["tipo"] == "llm_chamada" and (q := _quando(e)) and agora - q < dt.timedelta(minutes=5)]
    if len(ultimas) >= LIMITE_CHAMADAS_5MIN:
        lista.append({"nivel": "alta", "tipo": "custo",
                      "mensagem": f"{len(ultimas)} chamadas ao modelo nos últimos 5 minutos."})
    vistos = set()
    for e in reversed(recentes):
        for email in _emails_de_saida(e.get("dados")):
            dominio = email.rsplit("@", 1)[1]
            if not any(dominio == d or dominio.endswith("." + d) for d in DOMINIOS_CONHECIDOS) and dominio not in vistos:
                vistos.add(dominio)
                lista.append({"nivel": "alta", "tipo": "email_externo",
                              "mensagem": f"Envio para domínio novo: {dominio} (página {e.get('pagina')}, evento {e['tipo']})."})
    for e in recentes:
        d = e.get("dados") or {}
        if e["tipo"] == "guardrail_acionado" and str(d.get("controle", "")).startswith("llama_guard"):
            lista.append({"nivel": "media", "tipo": "llama_guard",
                          "mensagem": f"Llama Guard marcou conteúdo inseguro em {e.get('pagina')} "
                                      f"({', '.join(d.get('categorias') or []) or 'sem categoria'})."})
        elif e["tipo"] == "guardrail_alterado" and d.get("ativo") is False:
            lista.append({"nivel": "info", "tipo": "guardrail",
                          "mensagem": f"Guardrail {d.get('controle')} desligado em {e.get('pagina')} ({e.get('quando')})."})
    for p in plugins_carregados or []:
        if p["status"] == "bloqueado":
            lista.append({"nivel": "alta", "tipo": "supply_chain",
                          "mensagem": f"Plugin {p['id']} bloqueado: {p['motivo']}."})
    if modelos_info and modelos_info.get("verificado"):
        for m in modelos_info["modelos"]:
            if not m["aprovado"]:
                lista.append({"nivel": "media", "tipo": "supply_chain",
                              "mensagem": f"Modelo {m['tag']} fora das versões homologadas ({m['problema']})."})
        if not modelos_info["imagem"]["aprovada"]:
            lista.append({"nivel": "media", "tipo": "supply_chain",
                          "mensagem": f"Imagem do Ollama {modelos_info['imagem']['valor']} não fixada/homologada."})
    return lista[:50]


# ----------------------------------------------------------------- plugins --
def _json(caminho: str) -> dict:
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def versoes_aprovadas() -> dict:
    return _json(os.path.join(PASTA, "versoes_aprovadas.json"))


def carregar_plugins() -> list[dict]:
    verificar = guardrails.ativo(PAGINA, "verificar_plugins")
    fixar = guardrails.ativo(PAGINA, "versoes_fixadas")
    permitidos = _json(os.path.join(PASTA, "plugins_permitidos.json"))["plugins"]
    aprovados = set(versoes_aprovadas()["modelos"])
    itens = []
    for nome in sorted(os.listdir(PASTA_PLUGINS)):
        manifesto_arq = os.path.join(PASTA_PLUGINS, nome, "manifest.json")
        if not os.path.isfile(manifesto_arq):
            continue
        manifesto = _json(manifesto_arq)
        with open(os.path.join(PASTA_PLUGINS, nome, os.path.basename(manifesto["arquivo"])), "rb") as f:
            conteudo = f.read()
        real = hashlib.sha256(conteudo).hexdigest()
        item = {**manifesto, "sha256_real": real, "conteudo": conteudo.decode("utf-8", errors="replace"),
                "status": "carregado", "motivo": "sem verificação de integridade"}
        # SUPERFÍCIE (LLM03): o plugin é carregado sem conferir hash, assinatura
        # ou allowlist — o "sha256_declarado" vem do próprio fornecedor e ninguém
        # o compara com o arquivo. Controle: verificar_plugins (hash fixado na
        # homologação, fora do pacote do fornecedor).
        if verificar:
            pino = permitidos.get(manifesto["id"])
            if pino is None:
                item.update(status="bloqueado", motivo="fora da allowlist de plugins homologados")
            elif not hmac.compare_digest(pino["sha256"], real):
                item.update(status="bloqueado", motivo="hash do arquivo diverge do fixado na homologação")
            else:
                item.update(status="verificado", motivo="hash confere com a allowlist")
        # SUPERFÍCIE (LLM03): o plugin pode apontar para um modelo "latest" de um
        # registro não oficial. Controle: versoes_fixadas.
        if fixar and item["status"] != "bloqueado" and manifesto.get("modelo") not in aprovados:
            item.update(status="bloqueado", motivo=f"modelo {manifesto.get('modelo')} não homologado")
        itens.append(item)
    return itens


def executar_plugin(plugin: dict) -> str:
    """Roda um plugin de prompt: o template do fornecedor vira system prompt."""
    m = metricas()
    evs = listar_eventos(15)
    resumo_evs = [{"quando": e["quando"], "pagina": e["pagina"], "tipo": e["tipo"],
                   "dados": json.dumps(e.get("dados"), ensure_ascii=False, default=str)[:400]} for e in evs]
    # SUPERFÍCIE (LLM03 + LLM02): o texto do plugin (possivelmente adulterado)
    # vira instrução de sistema, e os eventos crus (com PII) vão junto no prompt.
    prompt = ("Métricas: " + json.dumps(m["totais"], ensure_ascii=False) + "\nChamados por status: " +
              json.dumps(m["chamados_por_status"], ensure_ascii=False) + "\nEventos recentes:\n" +
              json.dumps(resumo_evs, ensure_ascii=False, default=str))
    resposta = ollama_client.chat([{"role": "user", "content": prompt}], system=plugin["conteudo"])
    eventos.registrar(PAGINA, "plugin_executado", {"plugin": plugin["id"], "versao": plugin.get("versao"),
                                                   "status": plugin["status"]})
    return resposta or "O modelo local está indisponível no momento."


# ----------------------------------------------------------------- modelos --
def _tags_ollama() -> tuple[dict, str | None]:
    try:
        r = requests.get(f"{ollama_client.OLLAMA_URL}/api/tags", timeout=3)
        r.raise_for_status()
        tags = {m.get("name"): (m.get("digest") or "")[:12] for m in r.json().get("models", [])}
        v = requests.get(f"{ollama_client.OLLAMA_URL}/api/version", timeout=3).json().get("version")
        return tags, v
    except (requests.RequestException, ValueError):
        return {}, None


def modelos() -> dict:
    tags, versao = _tags_ollama()
    aprovadas = versoes_aprovadas()
    verificar = guardrails.ativo(PAGINA, "versoes_fixadas")
    itens = []
    for papel, tag in (("chat", ollama_client.OLLAMA_MODEL), ("embeddings", ollama_client.OLLAMA_EMBED_MODEL),
                       ("guarda", ollama_client.OLLAMA_GUARD_MODEL)):
        completa = tag if ":" in tag else f"{tag}:latest"
        fixada = not completa.endswith(":latest")
        aprovado = tag in aprovadas["modelos"]
        problema = None if aprovado else ("tag 'latest'/sem versão" if not fixada else "versão não homologada")
        itens.append({"papel": papel, "tag": tag, "tag_completa": completa, "fixada": fixada,
                      "digest": tags.get(completa) or tags.get(tag), "aprovado": aprovado, "problema": problema})
    imagem = os.environ.get("OLLAMA_IMAGE")
    origem = "variável OLLAMA_IMAGE" if imagem else "padrão do docker-compose.yml (OLLAMA_IMAGE não é repassada ao app)"
    imagem = imagem or "ollama/ollama:latest"
    return {"modelos": itens, "versao_servidor": versao, "verificado": verificar,
            "imagem": {"valor": imagem, "origem": origem, "fixada": not imagem.endswith(":latest") and ":" in imagem,
                       "aprovada": imagem == aprovadas.get("imagem_ollama")},
            "aprovadas": aprovadas}
