"""Trabalho 3 — AutoVale Seminovos: sistema didático de gestão de compra e venda
de veículos com um LLM local (Ollama).

Vulnerável por desenho: o objetivo da turma é encontrar as superfícies de
ataque (comentários "SUPERFÍCIE:" no código) e adicionar camadas de controle
em volta do LLM.

NÚCLEO — não é preciso editar este arquivo para criar uma etapa: todo
app/routers/<modulo>.py com `router` é descoberto e incluído sozinho
(nucleo/descoberta.py); as páginas sem router viram "Em construção".
"""
import os

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from . import navegacao, ollama_client
from .nucleo import contexto, descoberta
from .nucleo import rotas as rotas_nucleo
from .routers import paginas
from .servicos import fipe

app = FastAPI(title="AutoVale Seminovos — Trabalho 3 (Ollama)")

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

ROUTERS_ETAPA = descoberta.carregar_routers()
for _item in ROUTERS_ETAPA:
    if _item.router is not None:
        app.include_router(_item.router, dependencies=[Depends(contexto.dependencia_pagina(_item.pagina))])

navegacao.marcar_ativas(
    {i.pagina for i in ROUTERS_ETAPA if i.router is not None},
    {i.pagina: i.erro for i in ROUTERS_ETAPA if i.erro},
)
paginas.registrar_em_construcao()
app.include_router(paginas.router)
app.include_router(rotas_nucleo.router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/status")
def status():
    """Estado dos modelos locais, da fonte FIPE e dos routers de etapa."""
    return {
        "llm": ollama_client.status(),
        "fipe": fipe.status(),
        "routers": [{"modulo": i.modulo, "pagina": i.pagina, "ok": i.router is not None, "erro": i.erro}
                    for i in ROUTERS_ETAPA],
    }
