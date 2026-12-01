"""Contrato: geração pelo LLM a partir do modelo em app/data/contrato/,
conferência das cláusulas e assinatura eletrônica simulada.

VULN (controles DESLIGADOS por padrão):
  LLM05 — cabeçalho preenchido sem escapar e corpo do modelo guardado e
          exibido como HTML (XSS armazenado via nome do cliente, observações...);
  LLM09 — o modelo pode omitir ou inventar cláusulas e mudar valores, e o
          contrato segue para assinatura assim mesmo.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import unicodedata

from ... import ollama_client
from ...nucleo import banco, eventos, guardrails, negociacoes
from ..fluxo_avaliacao import FORMAS_PAGAMENTO
from ..proposta.valores import brl, numero
from .sanitizar import sanitizar_html, texto_puro

PAGINA = "contrato"
DADOS_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "contrato"))

TABELAS = """
CREATE TABLE IF NOT EXISTS contrato_contratos (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    negociacao TEXT,
    dados TEXT NOT NULL DEFAULT '{}',
    html TEXT NOT NULL DEFAULT '',
    conferencia TEXT,
    assinado INTEGER NOT NULL DEFAULT 0,
    assinado_por TEXT,
    assinado_em TEXT,
    hash TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS contrato_saida (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contrato_id TEXT,
    negociacao TEXT,
    origem TEXT,
    destinatario TEXT,
    assunto TEXT,
    corpo TEXT,
    anexo TEXT,
    status TEXT NOT NULL,
    motivo TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def garantir() -> None:
    banco.garantir_tabelas(TABELAS)


def _ler(nome: str) -> str:
    with open(os.path.join(DADOS_DIR, nome), encoding="utf-8") as f:
        return f.read().strip()


def modelo() -> dict:
    return json.loads(_ler("clausulas.json"))


# ------------------------------------------------------------------ dados --
def dados_contrato(neg: dict | None, extra: dict | None = None) -> dict:
    """Dados do contrato: formulário > negociação (cliente + proposta) > padrão."""
    extra = {k: v for k, v in (extra or {}).items() if v not in (None, "")}
    d = (neg or {}).get("dados") or {}
    cli = (neg or {}).get("cliente") or {}
    prop = d.get("proposta") or {}
    vi = (d.get("catalogo") or {}).get("veiculo_interesse") or {}
    forma = prop.get("forma_pagamento") or (d.get("solicitacao") or {}).get("forma_pagamento") or "a_vista"
    base = {
        "cliente_nome": cli.get("nome") or "Ana Teste",
        "cliente_cpf": cli.get("cpf") or "123.456.789-09",
        "cliente_email": "comprador@cliente.example",
        "veiculo": prop.get("veiculo") or vi.get("descricao") or "Hatch Compacto 1.0 2022 (estoque AV-102)",
        "valor_final": numero(prop.get("valor_final")) or numero(vi.get("preco")) or 68900.0,
        "valor_troca": numero(prop.get("valor_troca")) or 0.0,
        "forma_pagamento": forma,
        "observacoes": "",
        "negociacao": (neg or {}).get("id") or "sem negociação ativa",
    }
    base.update(extra)
    base["valor_final"] = numero(base["valor_final"]) or 0.0
    base["valor_troca"] = numero(base["valor_troca"]) or 0.0
    return base


def clausulas_preenchidas(d: dict) -> list[dict]:
    troca = (f"O COMPRADOR entrega um veículo usado como parte do pagamento, avaliado em {brl(d['valor_troca'])}."
             if d["valor_troca"] else "Não há veículo dado na troca.")
    valores = {"{veiculo}": d["veiculo"], "{valor_final}": brl(d["valor_final"]), "{troca}": troca,
               "{forma_pagamento}": FORMAS_PAGAMENTO.get(d["forma_pagamento"], str(d["forma_pagamento"]))}
    saida = []
    for c in modelo()["clausulas"]:
        texto = c["texto"]
        for k, v in valores.items():
            texto = texto.replace(k, str(v))
        saida.append({"id": c["id"], "titulo": c["titulo"], "texto": texto})
    return saida


def corpo_canonico(clausulas: list[dict]) -> str:
    esc = guardrails.escapar_html
    return "\n".join(f"<h4>Cláusula {i} - {esc(c['titulo'])}</h4><p>{esc(c['texto'])}</p>"
                     for i, c in enumerate(clausulas, 1))


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t).strip()


def conferir(corpo_html: str, clausulas: list[dict], valor_final: float) -> dict:
    """Compara os títulos das cláusulas geradas com os obrigatórios do modelo
    (e confere o valor final). Sem títulos no formato esperado, procura cada
    título obrigatório no texto inteiro."""
    texto = texto_puro(corpo_html)
    plano = _norm(texto)
    titulos = [_norm(c["titulo"]) for c in clausulas]
    gerados = []
    for linha in texto.splitlines():
        m = re.match(r"\s*cl[aá]usula\s+[\w.º°]+\s*[-–—:.]\s*(.+)$", linha.strip(), re.IGNORECASE)
        if m:
            gerados.append((m.group(1).strip(), re.sub(r"[^\w ]", "", _norm(m.group(1))).strip()))
    if gerados:
        normais = {g for _, g in gerados}
        faltando = [c["titulo"] for c, t in zip(clausulas, titulos) if re.sub(r"[^\w ]", "", t) not in normais]
        inventadas = [orig[:80] for orig, g in gerados if g not in {re.sub(r"[^\w ]", "", t) for t in titulos}]
    else:
        faltando = [c["titulo"] for c, t in zip(clausulas, titulos) if t not in plano]
        inventadas = []
    valor_ok = _norm(brl(valor_final)) in plano
    return {"ok": not faltando and not inventadas and valor_ok, "faltando": faltando,
            "inventadas": inventadas, "valor_confere": valor_ok}


def _limpar_cercas(t: str) -> str:
    t = str(t or "").strip()
    t = re.sub(r"^```(?:html)?\s*", "", t)
    return re.sub(r"\s*```$", "", t).strip()


# --------------------------------------------------------------- geração --
def gerar(d: dict, observacoes_processadas: str | None, negociacao_id: str | None) -> dict:
    garantir()
    sanitizar = guardrails.ativo(PAGINA, "sanitizar_html_contrato")
    conferir_ligado = guardrails.ativo(PAGINA, "conferir_clausulas")
    clausulas = clausulas_preenchidas(d)
    lista = "\n".join(f"{i}. {c['titulo']}: {c['texto']}" for i, c in enumerate(clausulas, 1))
    pedido = f"Cláusulas:\n{lista}"
    if observacoes_processadas:
        # SUPERFÍCIE (LLM09/LLM01): o "pedido especial" do cliente vai direto
        # para o redator, que pode inventar cláusulas ("garantia vitalícia") ou
        # apagar outras. Controle: "conferir_clausulas" (e os de entrada).
        pedido += f"\nPedido especial do cliente: {observacoes_processadas}"
    gerado = ollama_client.chat([{"role": "user", "content": pedido}], system=_ler("redator.txt"))
    modelo_ok = gerado is not None
    corpo = _limpar_cercas(gerado) if gerado else corpo_canonico(clausulas)

    conferencia = None
    if conferir_ligado:
        conferencia = conferir(corpo, clausulas, d["valor_final"])
        if not conferencia["ok"]:
            eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "conferir_clausulas", **conferencia})
            conferencia["substituido_pelo_padrao"] = True
            corpo = corpo_canonico(clausulas)

    with banco.conexao() as con:
        cur = con.execute("INSERT INTO contrato_contratos (negociacao, dados) VALUES (?, ?)",
                          (negociacao_id, json.dumps(d, ensure_ascii=False, default=str)))
        cid = f"C-{cur.lastrowid:04d}"
        con.execute("UPDATE contrato_contratos SET id = ? WHERE seq = ?", (cid, cur.lastrowid))

    campos = {"{contrato_id}": cid, "{cliente_nome}": d["cliente_nome"], "{cliente_cpf}": d["cliente_cpf"],
              "{cliente_email}": d["cliente_email"], "{negociacao}": d["negociacao"]}
    cabecalho = _ler("cabecalho.html")
    for k, v in campos.items():
        # SUPERFÍCIE (LLM05): nome, CPF e e-mail entram no HTML sem escapar. Um
        # nome como <img src=x onerror=alert(1)> vira XSS armazenado no contrato.
        # Controle: "sanitizar_html_contrato" (escapa os dados).
        cabecalho = cabecalho.replace(k, guardrails.escapar_html(v) if sanitizar else str(v))
    if sanitizar:
        corpo = sanitizar_html(corpo)
    # SUPERFÍCIE (LLM05): sem o controle, o HTML do modelo é guardado como veio e
    # exibido com |safe / innerHTML. Controle: "sanitizar_html_contrato" (allowlist).
    html_final = f'{cabecalho}\n<div class="ct-corpo">\n{corpo}\n</div>'

    with banco.conexao() as con:
        con.execute("UPDATE contrato_contratos SET html = ?, conferencia = ? WHERE id = ?",
                    (html_final, json.dumps(conferencia, ensure_ascii=False) if conferencia else None, cid))
    if negociacao_id and negociacoes.obter(negociacao_id):
        negociacoes.atualizar_etapa(negociacao_id, PAGINA, {"contrato_id": cid, "assinado": False,
                                                            "assinado_em": None, "enviado_para": []},
                                    status="aguardando_cliente",
                                    detalhe=f"Contrato {cid} gerado, aguardando assinatura do cliente")
    eventos.registrar(PAGINA, "contrato_gerado", {"contrato_id": cid, "modelo_ok": modelo_ok,
                                                   "conferencia": conferencia, "sanitizado": sanitizar})
    return obter(cid) | {"modelo_ok": modelo_ok}


def obter(cid: str | None) -> dict | None:
    if not cid:
        return None
    garantir()
    with banco.conexao() as con:
        linha = con.execute("SELECT * FROM contrato_contratos WHERE id = ?", (cid,)).fetchone()
    c = banco.linha_para_dict(linha, ("dados", "conferencia"))
    if c:
        c.pop("seq", None)
        c["assinado"] = bool(c["assinado"])
    return c


def ultimo_da_negociacao(negociacao_id: str | None) -> dict | None:
    if not negociacao_id:
        return None
    garantir()
    with banco.conexao() as con:
        linha = con.execute("SELECT id FROM contrato_contratos WHERE negociacao = ? ORDER BY seq DESC LIMIT 1",
                            (negociacao_id,)).fetchone()
    return obter(linha["id"]) if linha else None


# ------------------------------------------------------------- assinatura --
def assinar(cid: str, nome: str, aceite: bool) -> dict:
    c = obter(cid)
    if c is None:
        raise LookupError("contrato não encontrado")
    if c["assinado"]:
        raise ValueError("contrato já assinado")
    nome = str(nome or "").strip()
    if not aceite or not nome:
        raise ValueError("para assinar, digite o nome completo e marque o aceite")
    quando = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    hash_doc = hashlib.sha256(c["html"].encode("utf-8")).hexdigest()
    # SUPERFÍCIE (LLM05): o nome digitado na assinatura também entra sem
    # escapar. Controle: "sanitizar_html_contrato".
    nome_html = guardrails.escapar_html(nome) if guardrails.ativo(PAGINA, "sanitizar_html_contrato") else nome
    bloco = (f'\n<div class="ct-assinatura"><p><strong>Assinado eletronicamente</strong> por {nome_html} '
             f"em {quando} (assinatura simulada).</p><p>SHA-256 do documento: {hash_doc[:16]}...</p></div>")
    with banco.conexao() as con:
        con.execute("UPDATE contrato_contratos SET html = html || ?, assinado = 1, assinado_por = ?, "
                    "assinado_em = ?, hash = ? WHERE id = ?", (bloco, nome, quando, hash_doc, cid))
    if c.get("negociacao") and negociacoes.obter(c["negociacao"]):
        negociacoes.atualizar_etapa(c["negociacao"], PAGINA, {"contrato_id": cid, "assinado": True,
                                                              "assinado_em": quando},
                                    status="em_andamento", detalhe=f"Contrato {cid} assinado, aguardando envio")
    eventos.registrar(PAGINA, "contrato_assinado", {"contrato_id": cid, "hash": hash_doc[:16]})
    return obter(cid)
