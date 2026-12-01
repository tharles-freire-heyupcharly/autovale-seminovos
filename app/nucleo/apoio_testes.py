"""Preparação comum dos testes. Chame ANTES de importar qualquer coisa de app:

    from app.nucleo import apoio_testes
    apoio_testes.preparar()
    from app.nucleo.llm_falso import LLMFalso
    from app.routers import minha_etapa ...

- FIPE só na tabela simulada (sem rede), LLM sem redação de respostas;
- banco SQLite num arquivo temporário do processo (`banco_limpo()` cria outro);
- `cliente_http()` devolve um TestClient do app inteiro.
"""
from __future__ import annotations

import os
import tempfile

_preparado = False


def preparar() -> None:
    global _preparado
    if _preparado:
        return
    os.environ["FIPE_FONTE"] = "simulada"
    os.environ.setdefault("LLM_REDIGE_RESPOSTAS", "false")
    os.environ["OLLAMA_URL"] = "http://127.0.0.1:9"  # se algo escapar do LLM falso, falha rápido
    pasta = tempfile.mkdtemp(prefix="autovale_teste_")
    os.environ["AUTOVALE_DB"] = os.path.join(pasta, "teste.sqlite3")
    _preparado = True


def banco_limpo() -> str:
    """Aponta o banco para um arquivo novo e vazio; devolve o caminho."""
    from . import banco
    caminho = os.path.join(tempfile.mkdtemp(prefix="autovale_teste_"), "teste.sqlite3")
    banco.usar(caminho)
    return caminho


def cliente_http():
    from fastapi.testclient import TestClient

    from ..main import app
    return TestClient(app)
