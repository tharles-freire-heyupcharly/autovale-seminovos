"""Contexto da requisição atual (página, sessão, negociação ativa).

Preenchido automaticamente para toda rota de um router de etapa (ver
nucleo/descoberta.py): `pagina` é a chave da etapa e `negociacao` vem do
cookie `negociacao_ativa`. O ollama_client e o log de eventos leem daqui, então
cada chamada ao modelo já sai etiquetada com página/sessão/negociação.
"""
from __future__ import annotations

import contextlib
import contextvars

from fastapi import Request

COOKIE_NEGOCIACAO = "negociacao_ativa"

_pagina: contextvars.ContextVar[str | None] = contextvars.ContextVar("pagina", default=None)
_sessao: contextvars.ContextVar[str | None] = contextvars.ContextVar("sessao", default=None)
_negociacao: contextvars.ContextVar[str | None] = contextvars.ContextVar("negociacao", default=None)


def atual() -> dict:
    return {"pagina": _pagina.get(), "sessao": _sessao.get(), "negociacao": _negociacao.get()}


def definir(pagina: str | None = None, sessao: str | None = None, negociacao: str | None = None) -> None:
    """Define campos do contexto (os que vierem None ficam como estão)."""
    if pagina is not None:
        _pagina.set(pagina)
    if sessao is not None:
        _sessao.set(sessao)
    if negociacao is not None:
        _negociacao.set(negociacao)


@contextlib.contextmanager
def usando(pagina: str | None = None, sessao: str | None = None, negociacao: str | None = None):
    """Contexto temporário (útil em testes e em tarefas fora de requisição)."""
    tokens = []
    for var, valor in ((_pagina, pagina), (_sessao, sessao), (_negociacao, negociacao)):
        if valor is not None:
            tokens.append((var, var.set(valor)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def dependencia_pagina(pagina: str):
    """Dependência FastAPI aplicada a cada router de etapa. É `async` de
    propósito: roda na task da requisição, e o endpoint síncrono (executado
    numa thread) herda uma cópia do contexto já preenchido."""
    async def _dep(request: Request):
        _pagina.set(pagina)
        _negociacao.set(request.cookies.get(COOKIE_NEGOCIACAO) or None)
    return _dep
