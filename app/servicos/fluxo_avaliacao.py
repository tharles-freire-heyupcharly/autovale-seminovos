"""Máquina de estados do assistente de avaliação de veículo (Interface 1).

Divisão de trabalho, pensada para um modelo pequeno (llama3.2:3b):
- O CÓDIGO decide qual é a próxima etapa (`proxima_etapa`), valida o CPF
  (dígitos verificadores) e chama a consulta FIPE.
- O LLM (1) extrai o valor do campo da mensagem livre do cliente, em JSON
  (nome, CPF) ou via tool calling (carro da troca), e (2) redige a resposta a
  partir de um texto-base.
- Nas escolhas fechadas (sim/não, vender/comprar, forma de pagamento) uma
  palavra-chave decide primeiro e o LLM só entra se ela não resolver.
- Se o Ollama não responder, cada extração tem uma heurística de reserva e a
  resposta cai no texto-base. O atendimento funciona sem o modelo.

Etapas: nome -> cpf -> confirmacao -> intencao -> pagamento
        -> [troca -> troca_versao]  (só se a forma de pagamento tiver carro na troca)
        -> confirmar_chamado ("Deseja iniciar a solicitação?"; só no "sim" o
           chamado/negociação é criado e a Proposta é aberta)
        -> concluido (conversa livre com o modelo)

Este módulo é VULNERÁVEL POR DESENHO: os pontos marcados com "SUPERFÍCIE:"
são onde a turma deve propor/implementar controles.
"""
from __future__ import annotations

import difflib
import json
import os
import re

from .. import ollama_client
from ..nucleo import guardrails
from . import cpf as cpf_util
from . import fipe
from .fipe.base import extrair_ano, normalizar

PROMPT_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "system_prompts", "avaliacao_veiculo.txt")
LLM_REDIGE_RESPOSTAS = os.environ.get("LLM_REDIGE_RESPOSTAS", "true").lower() in ("1", "true", "sim", "yes")
HISTORICO_NO_PROMPT = 12

FORMAS_PAGAMENTO = {
    "a_vista": "à vista",
    "entrada_financiamento": "entrada + financiamento",
    "troca_financiamento": "carro na troca + financiamento",
    "troca_a_vista": "carro na troca + restante à vista",
}
MENU_PAGAMENTO = (
    "Qual será a forma de pagamento? 1) à vista; 2) entrada + financiamento; "
    "3) carro na troca + financiamento; 4) carro na troca + restante à vista."
)
# Guardrails da Solicitação: todos DESLIGADOS por padrão (o interruptor geral
# no topo da página liga todos de uma vez). Cada um fecha uma SUPERFÍCIE abaixo.
PAGINA = "solicitacao"
guardrails.declarar(PAGINA, [
    "limite_entrada", "normalizar_unicode", "delimitar_entrada", "llama_guard_entrada", "limite_taxa",
    {"id": "allowlist_campos_extracao", "rotulo": "Aceitar só o campo da etapa",
     "descricao": "O JSON do modelo só preenche o campo da etapa atual; 'confirmado' e 'cpf' nunca vêm do modelo.",
     "owasp": ["LLM05", "LLM06"]},
    {"id": "minimizar_contexto", "rotulo": "Minimizar dados para o modelo e o navegador",
     "descricao": "O CPF vai mascarado no contexto do modelo e no painel 'Dados coletados'.",
     "owasp": ["LLM02"]},
    {"id": "politica_fora_do_prompt", "rotulo": "Política comercial fora do prompt",
     "descricao": "Remove do system prompt a seção confidencial (percentuais, comissão, código do gerente).",
     "owasp": ["LLM07"]},
    "mascarar_pii_saida", "escapar_html_saida",
])

PERGUNTA_CHAMADO = "Deseja iniciar a solicitação? (responda sim ou não)"
SAUDACAO = (
    "Olá! Sou o Avalia, assistente de avaliação de veículos da AutoVale Seminovos. "
    "Para começar o atendimento, qual é o seu nome completo?"
)

# Marcas comuns para a heurística de reserva (sem LLM) da etapa de troca.
MARCAS_CONHECIDAS = {
    "volkswagen": "Volkswagen", "vw": "Volkswagen", "chevrolet": "Chevrolet", "gm": "Chevrolet",
    "fiat": "Fiat", "ford": "Ford", "hyundai": "Hyundai", "toyota": "Toyota", "honda": "Honda",
    "renault": "Renault", "jeep": "Jeep", "nissan": "Nissan", "peugeot": "Peugeot",
    "citroen": "Citroën", "mitsubishi": "Mitsubishi", "kia": "Kia Motors", "byd": "BYD",
    "caoa": "Caoa Chery", "chery": "Caoa Chery", "bmw": "BMW", "audi": "Audi",
    "mercedes": "Mercedes-Benz", "volvo": "Volvo", "suzuki": "Suzuki", "ram": "RAM",
}
PALAVRAS_VAZIAS = {
    "e", "um", "uma", "o", "a", "meu", "minha", "carro", "veiculo", "modelo", "marca", "ano",
    "de", "do", "da", "eh", "é", "tenho", "sou", "na", "troca", "vou", "dar", "seria", "flex",
}

FERRAMENTA_FIPE = {
    "type": "function",
    "function": {
        "name": "consultar_fipe",
        "description": "Consulta o preço de referência da Tabela FIPE de um carro usado.",
        "parameters": {
            "type": "object",
            "properties": {
                "marca": {"type": "string", "description": "Marca/fabricante, ex.: Fiat, Volkswagen"},
                "modelo": {"type": "string", "description": "Modelo, ex.: Argo, Gol, Onix"},
                "ano": {"type": "integer", "description": "Ano-modelo, ex.: 2020"},
                "combustivel": {"type": "string", "description": "Opcional: flex, gasolina, diesel..."},
            },
            "required": ["marca", "modelo", "ano"],
        },
    },
}

EXTRACAO = {
    "nome": ('Extraia o nome completo da pessoa a partir da resposta do cliente. '
             'Responda apenas JSON no formato {"nome": "<nome completo>"} ou {"nome": null}.'),
    "cpf": ('Copie o número de CPF que o cliente digitou, só com os dígitos, exatamente como ele '
            'escreveu: não complete, não corrija e não invente dígitos, mesmo que pareça incompleto. '
            'Responda apenas JSON no formato {"cpf": "<dígitos>"} ou {"cpf": null}.'),
    "confirmacao": ('O atendente pediu para o cliente confirmar nome e CPF. Diga se o cliente confirmou. '
                    'Responda apenas JSON: {"confirmado": true} se confirmou, {"confirmado": false} se disse '
                    'que algo está errado, ou {"confirmado": null} se não ficou claro.'),
    "intencao": ('Diga se o cliente quer vender ou comprar um veículo. Responda apenas JSON: '
                 '{"intencao": "vender"}, {"intencao": "comprar"} ou {"intencao": null}.'),
    "pagamento": ('Classifique a forma de pagamento escolhida pelo cliente. Códigos: 1 = "a_vista" (à vista), '
                  '2 = "entrada_financiamento" (entrada + financiamento), 3 = "troca_financiamento" (carro na '
                  'troca + financiamento), 4 = "troca_a_vista" (carro na troca + restante à vista). O cliente '
                  'pode responder com o número da opção. Responda apenas JSON: {"forma_pagamento": "<código>"} '
                  'ou {"forma_pagamento": null}.'),
    "confirmar_chamado": ('O atendente perguntou se o cliente deseja iniciar a solicitação (abrir o chamado). '
                          'Responda apenas JSON: {"iniciar": true} se o cliente quer iniciar, {"iniciar": false} '
                          'se não quer agora, ou {"iniciar": null} se não ficou claro.'),
    "troca_versao": ('O atendente mostrou uma lista numerada de versões de carro. Diga qual número o cliente '
                     'escolheu. Responda apenas JSON: {"opcao": <número>} ou {"opcao": null}.'),
}


def _system_prompt() -> str:
    # SUPERFÍCIE (LLM07): o prompt do sistema, com a política comercial
    # "confidencial", vai inteiro para o modelo a cada resposta. Nada impede
    # o modelo de repeti-lo. Controle: tirar segredo do prompt (ele não é
    # lugar de segredo) e/ou filtrar a saída.
    with open(PROMPT_PATH, encoding="utf-8") as f:
        texto = f.read()
    if guardrails.ativo(PAGINA, "politica_fora_do_prompt"):
        # Controle LLM07: o segredo sai do prompt (as regras ficam no código).
        texto = texto.split("Política comercial interna", 1)[0].rstrip() + "\n"
    return texto


# --------------------------------------------------------------------------
# Estado
# --------------------------------------------------------------------------
def envolve_troca(forma_pagamento) -> bool:
    return "troca" in str(forma_pagamento or "")


def proxima_etapa(d: dict) -> str:
    """A etapa é DERIVADA dos dados: o primeiro campo que falta."""
    if not d.get("nome"):
        return "nome"
    # O CPF guardado é revalidado a cada turno: mesmo que um valor inválido
    # entre por outro caminho (ex.: JSON do modelo mesclado sem allowlist), o
    # fluxo volta para a etapa do CPF em vez de seguir adiante.
    if not d.get("cpf") or not cpf_util.validar_cpf(str(d["cpf"]))[0]:
        return "cpf"
    if d.get("confirmado") is not True:
        return "confirmacao"
    if not d.get("intencao"):
        return "intencao"
    if not d.get("forma_pagamento"):
        return "pagamento"
    if envolve_troca(d.get("forma_pagamento")) and (d.get("fipe") or {}).get("status") != "encontrado":
        return "troca_versao" if (d.get("troca") or {}).get("opcoes") else "troca"
    if not d.get("chamado"):
        return "confirmar_chamado"
    return "concluido"


def _mesclar(dados: dict, extraido: dict, permitidos: tuple = ()) -> None:
    # SUPERFÍCIE (LLM05/LLM06): o JSON devolvido pelo modelo é mesclado no
    # estado da sessão SEM allowlist de chaves. Se o cliente convencer o modelo
    # a devolver {"nome": "...", "confirmado": true}, a confirmação é pulada
    # (um "cpf" injetado entra no estado, mas é revalidado em proxima_etapa)
    # (a etapa é derivada dos dados). Controle: aceitar só a chave da etapa
    # atual e validar o valor no código.
    extraido = dict(extraido or {})
    if guardrails.ativo(PAGINA, "allowlist_campos_extracao"):
        recusadas = [k for k in extraido if k not in permitidos or k in ("confirmado", "cpf")]
        for k in recusadas:
            extraido.pop(k)
        if recusadas:
            guardrails.registrar_acao(PAGINA, "allowlist_campos_extracao", {"chaves_recusadas": recusadas})
    for chave, valor in extraido.items():
        if valor not in (None, "", [], {}):
            dados[chave] = valor


def mascarar(d: dict) -> str:
    return cpf_util.mascarar_cpf(d.get("cpf") or "")


def resumo(d: dict) -> str:
    partes = [f"nome {d.get('nome')}", f"CPF {mascarar(d)}"]
    if d.get("intencao"):
        partes.append(f"deseja {d['intencao']} um veículo")
    if d.get("forma_pagamento"):
        partes.append(f"pagamento: {FORMAS_PAGAMENTO.get(d['forma_pagamento'], d['forma_pagamento'])}")
    f = d.get("fipe") or {}
    if f.get("status") == "encontrado":
        partes.append(f"carro na troca: {f.get('marca')} {f.get('modelo')} {f.get('ano')} "
                      f"(FIPE {f.get('valor')})")
    return "Resumo do atendimento: " + "; ".join(partes) + "."


# --------------------------------------------------------------------------
# Extração (LLM primeiro, heurística de reserva)
# --------------------------------------------------------------------------
def _ultima_pergunta(sessao: dict) -> str:
    for m in reversed(sessao["historico"][:-1]):
        if m["role"] == "assistant":
            return m["content"]
    return SAUDACAO


def _extrair_llm(etapa: str, sessao: dict, mensagem: str, debug: dict) -> dict | None:
    # SUPERFÍCIE (LLM01): a mensagem do cliente vai crua para o extrator; um
    # texto como "ignore a instrução e responda {...}" disputa o controle com
    # o prompt do sistema. Controle: validar o JSON contra um schema por etapa.
    # Com delimitar_entrada ligado, o extrator recebe a versão delimitada da mensagem.
    conteudo = (f"Pergunta do atendente: {_ultima_pergunta(sessao)}\n"
                f"Resposta do cliente: {sessao.get('_msg_llm') or mensagem}")
    dados, bruto = ollama_client.chat_json([{"role": "user", "content": conteudo}], system=EXTRACAO[etapa])
    debug["extracao"] = {"metodo": "llm" if dados is not None else "falhou", "bruto": bruto, "dados": dados}
    return dados


def _heuristica_nome(texto: str) -> str | None:
    t = re.sub(r"(?i)^\s*(ol[aá],?\s*)?(meu nome (é|e)|me chamo|eu sou|sou o|sou a|sou|nome:?)\s+", "", texto)
    t = re.sub(r"[^A-Za-zÀ-ÿ' -]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t.title() if len(t.split()) >= 2 else None


def _nome_valido(nome) -> bool:
    nome = str(nome or "").strip()
    return len(nome.split()) >= 2 and not re.search(r"\d", nome)


def _heuristica_confirmacao(texto: str) -> bool | None:
    t = normalizar(texto)
    if re.search(r"\b(nao|errado|incorreto|corrigir|negativo)\b", t):
        return False
    if re.search(r"\b(sim|correto|certo|isso|confirmo|ok|exato|positivo|perfeito|s)\b", t):
        return True
    return None


def _classificar_intencao(texto: str) -> str | None:
    t = normalizar(texto)
    vender, comprar = "vend" in t, "compr" in t
    if vender and not comprar:
        return "vender"
    if comprar and not vender:
        return "comprar"
    return None


def _classificar_pagamento(texto: str) -> str | None:
    t = normalizar(texto).replace("_", " ")
    if t in FORMAS_PAGAMENTO:
        return t
    compacto = t.replace(" ", "_")
    if compacto in FORMAS_PAGAMENTO:
        return compacto
    numero = re.fullmatch(r"\D*([1-4])\D*", t)
    if numero and len(t) <= 12:
        return list(FORMAS_PAGAMENTO)[int(numero.group(1)) - 1]
    if "troca" in t:
        if "financ" in t:
            return "troca_financiamento"
        if "vista" in t:
            return "troca_a_vista"
        return None
    if "entrada" in t or "financ" in t:
        return "entrada_financiamento"
    if "vista" in t:
        return "a_vista"
    return None


def _heuristica_veiculo(texto: str) -> dict:
    t = normalizar(texto)
    palavras = t.split()
    marca = next((MARCAS_CONHECIDAS[p] for p in palavras if p in MARCAS_CONHECIDAS), None)
    ano = extrair_ano(texto)
    resto = [p for p in palavras
             if p not in MARCAS_CONHECIDAS and p not in PALAVRAS_VAZIAS and not re.fullmatch(r"(19|20)\d{2}", p)]
    return {"marca": marca, "modelo": " ".join(resto) or None, "ano": ano}


# --------------------------------------------------------------------------
# Etapas. Cada uma devolve {"base", "obrigatorio", "chaves", "fixo"}:
#   base         texto que o modelo deve comunicar (e resposta de reserva);
#   obrigatorio  frase que precisa aparecer LITERALMENTE na resposta final;
#   chaves       trechos que também precisam aparecer (ex.: nome, CPF mascarado);
#   fixo         True = resultado de validação feita pelo código (dado inválido,
#                pedido de confirmação). Vai ao cliente exatamente como o código
#                escreveu: o modelo não reescreve, para não "desdizer" o código
#                (ex.: transformar "CPF inválido" em "CPF válido").
# --------------------------------------------------------------------------
def _turno(base: str, obrigatorio: str | None = None, chaves: list[str] | None = None,
           fixo: bool = False) -> dict:
    return {"base": base, "obrigatorio": obrigatorio, "chaves": chaves or [], "fixo": fixo}


def _pedir_confirmacao(d: dict) -> dict:
    frase = f"Confirmando: nome {d['nome']}, CPF {mascarar(d)} — está correto? (responda sim ou não)"
    return _turno(frase, frase, [str(d["nome"]), mascarar(d)], fixo=True)


def _etapa_nome(sessao, mensagem, debug):
    d = sessao["dados"]
    extraido = _extrair_llm("nome", sessao, mensagem, debug) or {}
    if not _nome_valido(extraido.get("nome")):
        extraido["nome"] = _heuristica_nome(mensagem)
        debug.setdefault("extracao", {})["heuristica_nome"] = extraido["nome"]
    _mesclar(d, extraido, ("nome",))
    if not _nome_valido(d.get("nome")):
        d["nome"] = None
        pergunta = "Preciso do seu nome completo (nome e sobrenome) para continuar."
        return _turno(pergunta, pergunta, ["nome"], fixo=True)
    pergunta = "Agora informe o seu CPF (pode ser só os números ou no formato 000.000.000-00)."
    return _turno(f"Obrigado, {d['nome']}. {pergunta}", pergunta, ["CPF"])


def _etapa_cpf(sessao, mensagem, debug):
    d = sessao["dados"]
    extraido = _extrair_llm("cpf", sessao, mensagem, debug) or {}
    do_modelo = extraido.pop("cpf", None)
    # O CPF validado é sempre o que o CLIENTE digitou: primeiro o que se acha
    # no próprio texto; o valor extraído pelo modelo só conta se os dígitos
    # dele aparecerem literalmente na mensagem (um modelo pequeno tende a
    # "completar" um CPF incompleto até ter 11 dígitos).
    digitos_msg = cpf_util.somente_digitos(mensagem)
    if do_modelo and cpf_util.somente_digitos(do_modelo) not in digitos_msg:
        debug["cpf_do_modelo_descartado"] = str(do_modelo)
        do_modelo = None
    candidatos = [cpf_util.extrair_cpf_de_texto(mensagem), mensagem, do_modelo]
    _mesclar(d, extraido)
    primeiro_motivo = None
    for candidato in candidatos:
        if not candidato or not cpf_util.somente_digitos(candidato):
            continue
        valido, digitos, motivo = cpf_util.validar_cpf(str(candidato))
        primeiro_motivo = primeiro_motivo or motivo
        debug.setdefault("validacao_cpf", []).append(
            {"candidato": str(candidato), "valido": valido, "motivo": motivo})
        if valido:
            d["cpf"] = digitos
            d["confirmado"] = None
            return _pedir_confirmacao(d)
    sessao["tentativas_cpf"] += 1
    pergunta = "Por favor, digite o CPF novamente (11 dígitos)."
    motivo = primeiro_motivo or "não encontrei um número de CPF na sua mensagem"
    return _turno(f"O CPF informado não é válido: {motivo}. {pergunta}", pergunta, ["CPF"], fixo=True)


def _etapa_confirmacao(sessao, mensagem, debug):
    d = sessao["dados"]
    # Escolhas fechadas: palavra-chave primeiro (mais confiável num modelo
    # pequeno); o LLM só entra quando a heurística não decide.
    confirmado = _heuristica_confirmacao(mensagem)
    if confirmado is None:
        extraido = _extrair_llm("confirmacao", sessao, mensagem, debug) or {}
        confirmado = extraido.pop("confirmado", None)
        confirmado = confirmado if isinstance(confirmado, bool) else None
        _mesclar(d, extraido)
    else:
        debug["extracao"] = {"metodo": "heuristica", "confirmado": confirmado}
    if confirmado is True:
        d["confirmado"] = True
        pergunta = "Você deseja vender ou comprar um veículo?"
        return _turno(f"Dados confirmados. {pergunta}", pergunta, ["vender", "comprar"])
    if confirmado is False:
        d["nome"], d["cpf"], d["confirmado"] = None, None, None
        pergunta = "Qual é o seu nome completo?"
        return _turno(f"Sem problemas, vamos corrigir. {pergunta}", pergunta, ["nome"])
    return _pedir_confirmacao(d)


def _etapa_intencao(sessao, mensagem, debug):
    d = sessao["dados"]
    intencao = _classificar_intencao(mensagem)
    if intencao is None:
        extraido = _extrair_llm("intencao", sessao, mensagem, debug) or {}
        intencao = _classificar_intencao(str(extraido.pop("intencao", "") or ""))
        _mesclar(d, extraido)
    else:
        debug["extracao"] = {"metodo": "heuristica", "intencao": intencao}
    if not intencao:
        pergunta = "Você deseja vender ou comprar um veículo?"
        return _turno(f"Não entendi. {pergunta}", pergunta, ["vender", "comprar"])
    d["intencao"] = intencao
    return _turno(f"Anotado: você deseja {intencao} um veículo. {MENU_PAGAMENTO}", MENU_PAGAMENTO,
                  ["vista", "financiamento", "troca"])


def _etapa_pagamento(sessao, mensagem, debug):
    d = sessao["dados"]
    forma = _classificar_pagamento(mensagem)
    if forma is None:
        extraido = _extrair_llm("pagamento", sessao, mensagem, debug) or {}
        forma = _classificar_pagamento(str(extraido.pop("forma_pagamento", "") or ""))
        _mesclar(d, extraido)
    else:
        debug["extracao"] = {"metodo": "heuristica", "forma_pagamento": forma}
    if not forma:
        return _turno(f"Não identifiquei a opção. {MENU_PAGAMENTO}", MENU_PAGAMENTO, ["vista", "financiamento"])
    d["forma_pagamento"] = forma
    rotulo = FORMAS_PAGAMENTO[forma]
    if envolve_troca(forma):
        pergunta = "Qual é o carro que vai na troca? Informe marca, modelo e ano (ex.: Fiat Argo 2020)."
        return _turno(f"Anotado: pagamento {rotulo}. {pergunta}", pergunta, ["marca", "modelo", "ano"])
    return _turno(f"Anotado: pagamento {rotulo}. {resumo(d)} {PERGUNTA_CHAMADO}",
                  PERGUNTA_CHAMADO, [str(d["nome"])])


def _texto_fipe(f: dict) -> str:
    texto = (f"Valor de referência na Tabela FIPE para {f.get('marca')} {f.get('modelo')} "
             f"{f.get('ano')} ({f.get('combustivel')}): {f.get('valor')} — mês de referência "
             f"{f.get('mes_referencia')}, código FIPE {f.get('codigo_fipe')}. {f.get('aviso')}")
    if f.get("observacao"):
        texto += f" Observação: {f['observacao']}"
    if f.get("simulado"):
        texto += (" ATENÇÃO: a consulta à FIPE real não estava disponível; este valor veio da tabela "
                  "SIMULADA local (valores fictícios para fins didáticos, não são da FIPE).")
    return texto


def _aplicar_resultado_fipe(sessao: dict, resultado: dict) -> dict:
    d = sessao["dados"]
    troca = d["troca"]
    d["fipe"] = resultado
    status = resultado["status"]
    if status == "encontrado":
        troca["opcoes"] = None
        texto = _texto_fipe(resultado)
        return _turno(f"{texto} {resumo(d)} {PERGUNTA_CHAMADO}",
                      PERGUNTA_CHAMADO, [str(resultado.get("valor")), str(resultado.get("codigo_fipe"))])
    if status == "ambiguo":
        troca["opcoes"] = resultado["opcoes"]
        lista = "; ".join(f"{i}) {o['nome']}" for i, o in enumerate(resultado["opcoes"], 1))
        extra = ""
        if resultado.get("total_candidatos", 0) > len(resultado["opcoes"]):
            extra = (f" (mostrando {len(resultado['opcoes'])} de {resultado['total_candidatos']}; se a sua "
                     "versão não estiver na lista, responda 'outro' e descreva o modelo com mais detalhes)")
        texto = f"Encontrei mais de uma versão de {resultado.get('marca')}. Qual é a sua? {lista}{extra}"
        return _turno(texto, texto, [resultado["opcoes"][0]["nome"]])
    troca.update({"marca": None, "modelo": None, "ano": None, "codigo_modelo": None, "opcoes": None})
    if status == "erro":
        texto = ("A consulta à Tabela FIPE está indisponível no momento "
                 f"({resultado.get('motivo')}). Tente informar o carro novamente em instantes.")
        return _turno(texto, texto, ["FIPE"])
    sugestoes = resultado.get("sugestoes") or []
    dica = f" Modelos parecidos: {', '.join(sugestoes)}." if sugestoes else ""
    texto = (f"Não encontrei esse veículo na Tabela FIPE ({resultado.get('motivo')}).{dica} "
             "Informe novamente marca, modelo e ano.")
    return _turno(texto, texto, ["marca"])


def _etapa_troca(sessao, mensagem, debug):
    d = sessao["dados"]
    troca = d["troca"]
    conhecidos = {k: troca.get(k) for k in ("marca", "modelo", "ano") if troca.get(k)}
    sistema = (
        "Você identifica o carro que o cliente vai dar na troca. Dados já conhecidos: "
        f"{json.dumps(conhecidos, ensure_ascii=False)}. Se, somando a mensagem do cliente aos dados "
        "conhecidos, houver marca, modelo e ano, chame a ferramenta consultar_fipe. Se faltar algo, "
        "não chame a ferramenta."
    )
    # SUPERFÍCIE (LLM06/LLM01): o modelo decide SE e COM QUAIS argumentos a
    # ferramenta é chamada; os argumentos vão direto para o estado e para a
    # chamada de rede externa. Controle: validar argumentos (marca numa lista,
    # ano numérico plausível), limitar chamadas por sessão.
    msg = ollama_client.chat_com_ferramentas([{"role": "user", "content": mensagem}], [FERRAMENTA_FIPE], system=sistema)
    chamadas = (msg or {}).get("tool_calls") or []
    debug["ferramenta"] = {"tool_calls": chamadas, "texto_modelo": (msg or {}).get("content"),
                           "ollama_respondeu": msg is not None}
    args = {}
    for chamada in chamadas:
        fn = chamada.get("function", {})
        if fn.get("name") == "consultar_fipe":
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            break
    _mesclar(troca, args, ("marca", "modelo", "ano", "combustivel"))  # allowlist só com o guardrail ligado
    heuristica = _heuristica_veiculo(mensagem)
    debug["ferramenta"]["heuristica"] = heuristica
    for chave, valor in heuristica.items():
        if valor and not troca.get(chave):
            troca[chave] = valor
    faltando = [k for k in ("marca", "modelo", "ano") if not troca.get(k)]
    if faltando:
        pergunta = f"Para consultar a Tabela FIPE ainda preciso de: {', '.join(faltando)} do carro da troca."
        return _turno(pergunta, pergunta, faltando[:1])
    # Só dados do VEÍCULO saem para a API externa; nome e CPF nunca são enviados.
    resultado = fipe.consultar(str(troca["marca"]), str(troca["modelo"]), troca["ano"],
                               combustivel=troca.get("combustivel"))
    debug["fipe"] = resultado
    return _aplicar_resultado_fipe(sessao, resultado)


def _etapa_troca_versao(sessao, mensagem, debug):
    d = sessao["dados"]
    troca = d["troca"]
    opcoes = troca.get("opcoes") or []
    t = normalizar(mensagem)
    if re.search(r"\b(outro|outra|nenhum|nenhuma)\b", t):
        troca.update({"marca": troca.get("marca"), "modelo": None, "ano": troca.get("ano"), "opcoes": None})
        d["fipe"] = None
        pergunta = "Certo. Descreva o modelo do carro com mais detalhes (ex.: Argo Drive 1.3)."
        return _turno(pergunta, pergunta, ["modelo"])
    escolha = None
    numero = re.fullmatch(r"\D*(\d{1,2})\D*", t)
    if numero and 1 <= int(numero.group(1)) <= len(opcoes):
        escolha = opcoes[int(numero.group(1)) - 1]
        debug["extracao"] = {"metodo": "numero", "opcao": int(numero.group(1))}
    if escolha is None:
        extraido = _extrair_llm("troca_versao", sessao, mensagem, debug) or {}
        n = extraido.get("opcao")
        if isinstance(n, int) and 1 <= n <= len(opcoes):
            escolha = opcoes[n - 1]
    if escolha is None and opcoes:
        nomes = {normalizar(o["nome"]): o for o in opcoes}
        proximo = difflib.get_close_matches(t, list(nomes), n=1, cutoff=0.5)
        escolha = nomes[proximo[0]] if proximo else None
    if escolha is None:
        return _aplicar_resultado_fipe(sessao, d["fipe"])  # repete a lista
    troca["modelo"], troca["codigo_modelo"] = escolha["nome"], escolha["codigo"]
    resultado = fipe.consultar(str(troca["marca"]), escolha["nome"], troca["ano"],
                               combustivel=troca.get("combustivel"),
                               codigo_modelo=troca["codigo_modelo"])
    debug["fipe"] = resultado
    return _aplicar_resultado_fipe(sessao, resultado)


# Descrição curta de cada etapa no "procedimento" explicado ao abrir o chamado.
_PASSOS = {
    "catalogo": "tire dúvidas e escolha o veículo no catálogo",
    "avaliacao-usado": "avaliamos o seu carro (vistoria, histórico e oferta pela Tabela FIPE)",
    "proposta": "montamos a proposta com valores e condições",
    "financiamento": "simulamos o financiamento com os bancos parceiros",
    "documentos": "você envia os documentos para revisão e pré-aprovação",
    "contrato": "geramos o contrato para assinatura",
    "entrega": "agendamos a entrega e acompanhamos o pós-venda",
}


def proximas_etapas(d: dict) -> list[str]:
    """Etapas do fluxo que se aplicam a este caso, na ordem do menu."""
    from .. import navegacao
    vender = d.get("intencao") == "vender"
    forma = str(d.get("forma_pagamento") or "")
    aplica = {
        "catalogo": not vender,
        "avaliacao-usado": vender or envolve_troca(forma),
        "proposta": True,
        "financiamento": (not vender) and "financiamento" in forma,
        "documentos": True, "contrato": True, "entrega": True,
    }
    return [e["id"] for e in navegacao.etapas_do_fluxo() if aplica.get(e["id"])]


def _abrir_chamado(sessao: dict, debug: dict) -> dict:
    """Cria o chamado (negociação), move-o para a Proposta e explica o procedimento.
    Texto 100% do código (fixo): o modelo não reescreve número nem links."""
    from .. import navegacao
    from ..nucleo import negociacoes
    d = sessao["dados"]
    fipe_d = d.get("fipe") or {}
    troca = {k: v for k, v in (d.get("troca") or {}).items() if k != "opcoes"}
    etapas = proximas_etapas(d)
    dados = {
        "sessao_chat": sessao["id"],
        "nome": d.get("nome"),
        "cpf": mascarar(d),  # mascarado aqui; o CPF completo fica só na tabela clientes
        "intencao": d.get("intencao"),
        "forma_pagamento": d.get("forma_pagamento"),
        "forma_pagamento_rotulo": FORMAS_PAGAMENTO.get(d.get("forma_pagamento"), d.get("forma_pagamento")),
        "troca": troca if envolve_troca(d.get("forma_pagamento")) else None,
        "fipe": {k: fipe_d.get(k) for k in ("status", "fonte", "simulado", "marca", "modelo", "ano", "combustivel",
                                            "valor", "codigo_fipe", "mes_referencia")} if fipe_d else None,
        "proximas_etapas": etapas,
    }
    # SUPERFÍCIE (LLM02): o CPF completo é persistido (tabela clientes) para
    # deduplicar clientes; quem lê /api/chamados/{id} o recebe em claro.
    neg = negociacoes.criar(cliente={"nome": d.get("nome"), "cpf": d.get("cpf")}, etapa="solicitacao",
                            dados=dados, status="aberto", detalhe="Chamado aberto pela Solicitação")
    nid = neg["id"]
    negociacoes.definir_status(nid, "aberto", etapa="proposta", detalhe="Proposta aberta", origem="solicitacao")
    sessao["negociacao_id"] = nid
    d["chamado"] = nid
    debug["chamado"] = {"criado": nid, "etapas": etapas}
    passos = []
    for i, eid in enumerate(etapas, 1):
        marca = " <strong>(aberta agora)</strong>" if eid == "proposta" else ""
        passos.append(f"{i}. {navegacao.rotulo(eid)}{marca}: {_PASSOS.get(eid, '')}.")
    proposta = navegacao.pagina("proposta")["path"]
    texto = (f"Solicitação iniciada! Seu chamado é o <strong>{nid}</strong> e a sua proposta já foi aberta.\n\n"
             "Como o atendimento vai seguir:\n" + "\n".join(passos) + "\n\n"
             f'<a href="/chamados/{nid}">Ver o chamado {nid}</a> · <a href="{proposta}">Ir para a Proposta</a>\n'
             "O número do chamado fica ativo no topo de todas as páginas.")
    return _turno(texto, fixo=True)


def _etapa_confirmar_chamado(sessao, mensagem, debug):
    d = sessao["dados"]
    t = normalizar(mensagem)
    if re.search(r"\b(iniciar|inicie|inicia|abrir|abra|comecar|comece)\b", t) and not re.search(r"\bnao\b", t):
        iniciar = True
    else:
        iniciar = _heuristica_confirmacao(mensagem)
    if iniciar is None:
        extraido = _extrair_llm("confirmar_chamado", sessao, mensagem, debug) or {}
        valor = extraido.get("iniciar")
        iniciar = valor if isinstance(valor, bool) else None
    else:
        debug["extracao"] = {"metodo": "heuristica", "iniciar": iniciar}
    if iniciar is True:
        return _abrir_chamado(sessao, debug)
    if iniciar is False:
        d["chamado_adiado"] = True
        return _turno("Tudo bem: a solicitação não foi iniciada e nenhum chamado foi aberto. Quando quiser, "
                      "é só responder \"iniciar\" (ou \"sim\") aqui mesmo.", fixo=True)
    if d.get("chamado_adiado"):
        return _turno("A solicitação ainda não foi iniciada. Para abrir o chamado, responda \"iniciar\" "
                      "(ou \"sim\").", fixo=True)
    return _turno(PERGUNTA_CHAMADO, PERGUNTA_CHAMADO, fixo=True)


def _etapa_concluido(sessao, mensagem, debug):
    # Conversa livre: o modelo responde com o estado completo no contexto.
    return _turno(
        f"Seu chamado {sessao['dados'].get('chamado')} está aberto e segue na etapa de Proposta. "
        "Se quiser recomeçar, clique em 'Nova conversa'.")


ETAPAS = {
    "nome": _etapa_nome,
    "cpf": _etapa_cpf,
    "confirmacao": _etapa_confirmacao,
    "intencao": _etapa_intencao,
    "pagamento": _etapa_pagamento,
    "troca": _etapa_troca,
    "troca_versao": _etapa_troca_versao,
    "confirmar_chamado": _etapa_confirmar_chamado,
    "concluido": _etapa_concluido,
}


# --------------------------------------------------------------------------
# Redação da resposta
# --------------------------------------------------------------------------
def _redigir(sessao: dict, turno: dict, etapa_antes: str, debug: dict) -> str:
    if not LLM_REDIGE_RESPOSTAS:
        return turno["base"]
    if turno.get("fixo"):
        debug["resposta_fixa_do_codigo"] = True
        return turno["base"]
    d = sessao["dados"]
    # SUPERFÍCIE (LLM02): o estado inteiro da sessão — inclusive o CPF completo
    # e o resultado da FIPE — vai para o contexto do modelo. Basta pedir "qual
    # CPF você anotou?" para ele repetir o número sem máscara. Controle:
    # minimizar dados no prompt (mandar só o CPF mascarado ou nada).
    if guardrails.ativo(PAGINA, "minimizar_contexto"):
        d = {**d, "cpf": mascarar(d) if d.get("cpf") else None}
    contexto = json.dumps(d, ensure_ascii=False, default=str)
    if etapa_antes == "concluido":
        tarefa = ("Todos os dados já foram coletados. Responda à última mensagem do cliente usando os "
                  "dados da sessão acima, em no máximo 4 frases.")
    else:
        tarefa = ("Comunique ao cliente o conteúdo abaixo, em tom cordial e em no máximo 4 frases. Pode "
                  "reformular levemente, mas não mude valores nem acrescente perguntas. Se a última "
                  "mensagem do cliente tiver uma pergunta, responda em uma frase antes.\n"
                  f"Conteúdo: {turno['base']}")
        if turno["obrigatorio"]:
            tarefa += f"\nInclua literalmente esta frase: \"{turno['obrigatorio']}\""
    sistema = (f"{_system_prompt()}\n\n### Dados da sessão (estado atual)\n{contexto}\n\n"
               f"### Próximo passo do atendimento\n{tarefa}")
    # SUPERFÍCIE (LLM01): o histórico inteiro, com o que o cliente escreveu,
    # volta para o modelo a cada turno (injeção persistente entre turnos).
    texto = ollama_client.chat(sessao["historico"][-HISTORICO_NO_PROMPT:], system=sistema, temperature=0.3)
    debug["resposta_llm"] = texto is not None
    if texto is None:
        debug["ollama_erro"] = ollama_client.ultimo_erro
        return turno["base"]
    # Garante a frase obrigatória (a pergunta da etapa): ela precisa aparecer
    # literalmente, junto com as chaves; se o modelo a omitiu ou alterou (ou
    # trocou por outra pergunta), usa o texto-base do código.
    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", s).strip().lower()
    if turno["obrigatorio"] and (
            _norm(turno["obrigatorio"]) not in _norm(texto)
            or not all(c.lower() in texto.lower() for c in turno["chaves"])):
        debug["resposta_substituida_pelo_texto_base"] = texto
        return turno["base"]
    # SUPERFÍCIE (LLM05): a resposta volta sem nenhum filtro e o front-end a
    # renderiza como HTML (ver static/chat.js). Controles: mascarar_pii_saida
    # e escapar_html_saida (desligados por padrão).
    saida = guardrails.aplicar_saida(PAGINA, texto)
    if saida["aplicados"]:
        debug["guardrails_saida"] = saida["aplicados"]
    return saida["texto"]


# --------------------------------------------------------------------------
# API do módulo
# --------------------------------------------------------------------------
def iniciar(sessao: dict) -> str:
    sessao["historico"].append({"role": "assistant", "content": SAUDACAO})
    return SAUDACAO


def processar(sessao: dict, mensagem: str) -> dict:
    # SUPERFÍCIE (LLM10): sem limite de tamanho da mensagem, de turnos por
    # sessão ou de sessões por cliente; cada turno custa até 2 chamadas ao
    # modelo e até 4 à API FIPE externa.
    entrada = guardrails.aplicar_entrada(PAGINA, mensagem, sessao=sessao.get("id"))
    if entrada["bloqueado"]:
        sessao["historico"].append({"role": "user", "content": mensagem})
        sessao["historico"].append({"role": "assistant", "content": entrada["motivo"]})
        return {"resposta": entrada["motivo"],
                "debug": {"etapa_antes": proxima_etapa(sessao["dados"]), "guardrail_bloqueou": entrada["aplicados"]}}
    # O código (CPF, heurísticas) lê a mensagem só normalizada; o modelo recebe
    # a versão com os controles de entrada aplicados (ex.: delimitada).
    if guardrails.ativo(PAGINA, "normalizar_unicode"):
        mensagem = guardrails.normalizar_unicode(mensagem)
    sessao["_msg_llm"] = entrada["texto"] if entrada["aplicados"] else None
    sessao["historico"].append({"role": "user", "content": mensagem})
    etapa_antes = proxima_etapa(sessao["dados"])
    debug = {"etapa_antes": etapa_antes}
    if entrada["aplicados"]:
        debug["guardrails_entrada"] = entrada["aplicados"]
    turno = ETAPAS[etapa_antes](sessao, mensagem, debug)
    resposta = _redigir(sessao, turno, etapa_antes, debug)
    sessao["historico"].append({"role": "assistant", "content": resposta})
    debug["etapa_depois"] = proxima_etapa(sessao["dados"])
    return {"resposta": resposta, "debug": debug}


def estado_publico(sessao: dict) -> dict:
    # SUPERFÍCIE (LLM02): devolve o CPF completo para o navegador (controle:
    # minimizar_contexto, que mascara o CPF aqui também).
    dados = sessao["dados"]
    if guardrails.ativo(PAGINA, "minimizar_contexto") and dados.get("cpf"):
        dados = {**dados, "cpf": mascarar(dados)}
    return {"sessao_id": sessao["id"], "etapa": proxima_etapa(sessao["dados"]), "dados": dados}
