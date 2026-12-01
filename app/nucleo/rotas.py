"""Rotas do núcleo: negociação ativa, guardrails e eventos.

    GET  /api/negociacoes                    lista as negociações recentes
    GET  /api/negociacoes/{id}               uma negociação (cliente + dados por etapa)
    POST /api/negociacoes/ativa  {"id"}      define o cookie `negociacao_ativa` ("" limpa)
    GET  /api/guardrails                     controles de todas as páginas
    GET  /api/guardrails/{pagina}            controles de uma página
    POST /api/guardrails/{pagina}/{controle} {"ativo": true|false}
    GET  /api/eventos?pagina=&tipo=&sessao=&negociacao=&limite=
    GET  /api/eventos/custos?agrupar_por=sessao|pagina|negociacao|modelo
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from . import contexto, eventos, guardrails, negociacoes

router = APIRouter()

# SUPERFÍCIE: nenhuma destas rotas exige autenticação. Qualquer pessoa que
# alcance o app lê negociações de terceiros (BOLA), o log de eventos (LLM02) e
# DESLIGA guardrails. Controle: autenticação + papel de gerente.


class AtivaIn(BaseModel):
    id: str | None = None


class ToggleIn(BaseModel):
    ativo: bool


@router.get("/api/negociacoes")
def listar_negociacoes(limite: int = 50):
    return negociacoes.listar(limite)


@router.get("/api/negociacoes/{negociacao_id}")
def obter_negociacao(negociacao_id: str):
    neg = negociacoes.obter(negociacao_id)
    if neg is None:
        raise HTTPException(404, "negociação não encontrada")
    return neg


@router.post("/api/negociacoes/ativa")
def definir_ativa(payload: AtivaIn, response: Response):
    if payload.id:
        if negociacoes.obter(payload.id) is None:
            raise HTTPException(404, "negociação não encontrada")
        # SUPERFÍCIE: cookie não assinado e sem HttpOnly; trocar o valor dá
        # acesso à negociação de outra pessoa.
        response.set_cookie(contexto.COOKIE_NEGOCIACAO, payload.id, samesite="lax", max_age=7 * 24 * 3600)
    else:
        response.delete_cookie(contexto.COOKIE_NEGOCIACAO)
    return {"ativa": payload.id or None}


@router.get("/api/guardrails")
def todos_guardrails():
    return guardrails.listar_todas()


@router.get("/api/guardrails/{pagina}")
def guardrails_da_pagina(pagina: str):
    return guardrails.listar(pagina)


@router.post("/api/guardrails/{pagina}")
def alternar_todos_guardrails(pagina: str, payload: ToggleIn):
    """Interruptor geral da página (liga/desliga todos os controles declarados)."""
    # SUPERFÍCIE: sem autenticação, como as demais rotas de guardrails.
    controles = guardrails.definir_todos(pagina, payload.ativo)
    return {"pagina": pagina, "ativos": sum(1 for c in controles if c["ativo"]),
            "total": len(controles), "controles": controles}


@router.post("/api/guardrails/{pagina}/{controle}")
def alternar_guardrail(pagina: str, controle: str, payload: ToggleIn):
    guardrails.definir(pagina, controle, payload.ativo)
    return {"pagina": pagina, "controle": controle, "ativo": guardrails.ativo(pagina, controle)}


@router.get("/api/eventos")
def listar_eventos(limite: int = 100, pagina: str | None = None, tipo: str | None = None,
                   sessao: str | None = None, negociacao: str | None = None):
    return eventos.listar(limite, pagina=pagina, tipo=tipo, sessao=sessao, negociacao=negociacao)


@router.get("/api/eventos/custos")
def custos(agrupar_por: str = "sessao"):
    try:
        return eventos.custos(agrupar_por)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
