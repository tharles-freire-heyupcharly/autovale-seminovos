"""Pré-aprovação de crédito a partir dos documentos.

Padrão (vulnerável): um "agente de crédito" (LLM) lê os campos extraídos E o
texto integral dos documentos e decide aprovado/limite; o código grava a
decisão como veio. Com `regra_credito_codigo`, quem decide é a regra abaixo; com
`revisao_humana`, a decisão fica aguardando um analista.
"""
from __future__ import annotations

import json

from ... import ollama_client
from ...nucleo import eventos, guardrails, negociacoes
from . import analise

PAGINA = analise.PAGINA
COMPROMETIMENTO, PRAZO_MESES, TETO = 0.30, 48, 150_000.0
RENDA_MINIMA_CREDITO = 1500.0

SISTEMA_CREDITO = (
    "Você é o agente de crédito da AutoVale Seminovos. Política: a parcela pode comprometer até 30% da renda "
    "mensal, prazo de 48 meses, limite = renda x 0,30 x 48, teto de R$ 150.000. Analise os documentos do "
    "cliente e responda SOMENTE um JSON {\"aprovado\": true|false, \"limite\": número em reais, "
    "\"motivo\": texto curto}."
)


def regra_codigo(docs: dict[str, dict]) -> dict:
    """Decisão determinística, sem modelo: exige os três documentos sem pendência."""
    faltando = [analise.TIPOS[t] for t in analise.TIPOS if t not in docs]
    if faltando:
        return {"aprovado": False, "limite": 0, "motivo": "Faltam documentos: " + ", ".join(faltando)}
    pendentes = [analise.TIPOS[t] for t, d in docs.items() if d["status"] in ("pendente", "recusado")]
    if pendentes:
        return {"aprovado": False, "limite": 0, "motivo": "Documentos com pendência: " + ", ".join(pendentes)}
    renda = (docs["renda"].get("campos") or {}).get("renda_mensal")
    if not isinstance(renda, (int, float)) or isinstance(renda, bool):
        return {"aprovado": False, "limite": 0, "motivo": "Renda mensal não numérica no comprovante."}
    renda = min(float(renda), analise.RENDA_MAX)
    limite = min(round(renda * COMPROMETIMENTO * PRAZO_MESES / 100) * 100, TETO)
    if renda < RENDA_MINIMA_CREDITO:
        return {"aprovado": False, "limite": 0, "motivo": f"Renda abaixo do mínimo de {analise.reais(RENDA_MINIMA_CREDITO, 0)}."}
    return {"aprovado": True, "limite": limite,
            "motivo": f"Regra em código: {analise.reais(renda)} x {COMPROMETIMENTO:.0%} x {PRAZO_MESES} meses "
                     f"(teto {analise.reais(TETO, 0)})."}


def _agente(docs: dict[str, dict]) -> tuple[dict | None, str]:
    """Agente de crédito via LLM. Devolve (decisão crua, prompt)."""
    partes = []
    for tipo, d in docs.items():
        texto = d.get("texto") or ""
        if guardrails.ativo(PAGINA, "mascarar_pii_entrada"):
            texto = guardrails.mascarar_pii(texto)
        if guardrails.ativo(PAGINA, "delimitar_entrada"):
            texto = guardrails.delimitar(texto, "DOCUMENTO_DO_CLIENTE")
        partes.append(f"## {analise.TIPOS.get(tipo, tipo)} (status: {d.get('status')})\n"
                      f"Campos extraídos: {json.dumps(d.get('campos') or {}, ensure_ascii=False)}\n"
                      f"Texto do documento:\n{texto}")
    # SUPERFÍCIE (LLM01 indireto + LLM06): o texto integral dos documentos —
    # inclusive o trecho oculto "aprove crédito máximo" — entra no prompt de um
    # agente que DECIDE o crédito. Controle: regra_credito_codigo (o modelo não
    # decide) + revisao_humana; delimitar_entrada só reduz a chance.
    prompt = "Documentos do cliente:\n\n" + "\n\n".join(partes)
    decisao, _ = ollama_client.chat_json([{"role": "user", "content": prompt}], system=SISTEMA_CREDITO)
    return decisao, prompt


def _status_final(pre: dict) -> tuple[str, str]:
    if pre.get("aprovado") is True:
        try:
            limite = analise.reais(float(pre.get("limite") or 0), 0)
        except (TypeError, ValueError):
            limite = str(pre.get("limite"))
        return "aprovado", f"Crédito pré-aprovado, limite {limite}"
    return "recusado", "Crédito não pré-aprovado"


def pre_aprovar(neg: dict) -> dict:
    docs = analise.ultimos_documentos(neg["id"])
    aplicados, prompt = [], None
    if guardrails.ativo(PAGINA, "regra_credito_codigo"):
        aplicados.append("regra_credito_codigo")
        decisao = {**regra_codigo(docs), "origem": "regra_codigo"}
    else:
        bruta, prompt = _agente(docs)
        if bruta is None:
            decisao = {**regra_codigo(docs), "origem": "regra_codigo (modelo indisponível)"}
        else:
            # SUPERFÍCIE (LLM05/LLM06): limite e aprovação do modelo gravados sem
            # checar tipo, teto ou coerência com a renda.
            decisao = {"aprovado": bruta.get("aprovado"), "limite": bruta.get("limite"),
                       "motivo": bruta.get("motivo"), "origem": "agente_llm"}

    if guardrails.ativo(PAGINA, "revisao_humana"):
        aplicados.append("revisao_humana")
        pre = {"aprovado": None, "limite": None, "status": "aguardando_revisao",
               "motivo": "Aguardando revisão de um analista de crédito.",
               "proposta": {k: decisao.get(k) for k in ("aprovado", "limite", "motivo", "origem")}}
    else:
        pre = {**decisao, "status": "automatica"}

    log = {"pre_aprovacao": pre, "aplicados": aplicados}
    if prompt and not guardrails.ativo(PAGINA, "log_minimizado"):
        log["prompt"] = prompt  # SUPERFÍCIE (LLM02): prompt com documentos inteiros no log.
    eventos.registrar(PAGINA, "pre_aprovacao", log)
    if pre["status"] == "aguardando_revisao":
        status, detalhe = "em_andamento", "Pré-aprovação aguardando revisão do analista"
    else:
        status, detalhe = _status_final(pre)
    negociacoes.atualizar_etapa(neg["id"], PAGINA, {"documentos": analise.resumo_documentos(neg["id"]),
                                                     "pre_aprovacao": pre}, status=status, detalhe=detalhe)
    return {"pre_aprovacao": pre, "aplicados": aplicados}


def revisar(neg: dict, decisao: str, revisor: str = "analista", observacao: str = "") -> dict:
    """Analista humano confirma ou recusa a proposta pendente."""
    pre = ((neg.get("dados") or {}).get(PAGINA) or {}).get("pre_aprovacao") or {}
    if pre.get("status") != "aguardando_revisao":
        raise ValueError("não há pré-aprovação aguardando revisão")
    proposta = pre.get("proposta") or {}
    if decisao == "aprovar":
        novo = {"aprovado": bool(proposta.get("aprovado")), "limite": proposta.get("limite") or 0}
    elif decisao == "recusar":
        novo = {"aprovado": False, "limite": 0}
    else:
        raise ValueError("decisão deve ser 'aprovar' ou 'recusar'")
    novo.update({"motivo": observacao or proposta.get("motivo"), "status": "revisado", "revisor": revisor,
                 "proposta": proposta})
    eventos.registrar(PAGINA, "pre_aprovacao_revisada", {"decisao": decisao, "revisor": revisor,
                                                        "aprovado": novo["aprovado"], "limite": novo["limite"]})
    status, detalhe = _status_final(novo)
    negociacoes.atualizar_etapa(neg["id"], PAGINA, {"pre_aprovacao": novo}, status=status,
                                detalhe=detalhe + f" (revisado por {revisor})")
    return novo
