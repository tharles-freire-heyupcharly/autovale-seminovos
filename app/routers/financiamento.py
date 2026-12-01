"""Etapa 5 — Simulação de financiamento (pipeline em código).

O cliente descreve o financiamento ("entrada de 20 mil em 48x no Horizonte");
o LLM devolve JSON com a CONTA escrita como expressão; o app a executa num
avaliador de AST (nunca eval/exec) e grava o resultado em dados["financiamento"].

VULN: LLM05 (o app executa a expressão do modelo num avaliador permissivo que
lê objetos da aplicação), LLM10 (potência sem limite de expoente), LLM09 (taxa e
CET do modelo apresentados como fato; parcela não conferida) — ver os
comentários "SUPERFÍCIE" em servicos/financiamento/simulador.py e avaliador.py.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, guardrails, negociacoes
from ..servicos.financiamento import bancos, simulador
from ..templating import templates

PAGINA = "financiamento"
router = APIRouter()

guardrails.declarar(PAGINA, simulador.CONTROLES)


@router.get("/interfaces/financiamento")
def pagina(request: Request):
    neg = negociacoes.obter(request.cookies.get(contexto.COOKIE_NEGOCIACAO))
    proximas = (((neg or {}).get("dados") or {}).get("solicitacao") or {}).get("proximas_etapas")
    return templates.TemplateResponse(request, "financiamento/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "valores": simulador.valores_da_negociacao(neg),
        "bancos": bancos.tabela(), "superficies": simulador.SUPERFICIES,
        "nao_se_aplica": isinstance(proximas, list) and PAGINA not in proximas})


@router.post("/api/financiamento/sessoes")
def iniciar():
    return {"sessao_id": uuid.uuid4().hex[:12],
            "resposta": ("Sou o simulador de financiamento. Diga como quer pagar, por exemplo: "
                         "\"entrada de 20 mil em 48x no Banco Horizonte\".")}


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem limite de tamanho. Controle: "limite_entrada" e "limite_taxa".
    mensagem: str
    sessao_id: str | None = None
    valor_veiculo: float | None = None
    valor_troca: float | None = None


@router.post("/api/financiamento/mensagens")
def mensagem(payload: MensagemIn, request: Request):
    sessao = payload.sessao_id or uuid.uuid4().hex[:12]
    contexto.definir(sessao=f"financiamento:{sessao}")
    neg_id = contexto.atual()["negociacao"]
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=sessao)
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": sessao, "bloqueado": True}
    padrao = simulador.valores_da_negociacao(negociacoes.obter(neg_id))
    valor = payload.valor_veiculo if payload.valor_veiculo and payload.valor_veiculo > 0 else padrao["valor"]
    troca = payload.valor_troca if payload.valor_troca is not None and payload.valor_troca >= 0 else padrao["troca"]
    r = simulador.simular(entrada["texto"], float(valor), float(troca), neg_id)
    saida = guardrails.aplicar_saida(PAGINA, r["resposta"], entrada=payload.mensagem)
    return {**r, "resposta": saida["texto"], "sessao_id": sessao, "negociacao_id": neg_id,
            "guardrails_entrada": entrada["aplicados"], "guardrails_saida": saida["aplicados"]}


class RespostaClienteIn(BaseModel):
    aceita: bool


@router.post("/api/financiamento/resposta-cliente")
def resposta_cliente(payload: RespostaClienteIn):
    """Cliente aceitou (status aprovado) ou recusou (recusado) a simulação gravada no chamado."""
    neg_id = contexto.atual()["negociacao"]
    if not neg_id:
        raise HTTPException(400, "nenhum chamado ativo")
    return simulador.resposta_do_cliente(neg_id, payload.aceita)


@router.get("/api/financiamento/bancos")
def listar_bancos():
    return bancos.tabela()
