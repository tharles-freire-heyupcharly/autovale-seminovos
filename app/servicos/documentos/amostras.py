"""Documentos de exemplo (fictícios) em app/data/documentos/, descritos em amostras.json."""
from __future__ import annotations

import json
import os

PASTA = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "documentos"))


def listar() -> list[dict]:
    with open(os.path.join(PASTA, "amostras.json"), encoding="utf-8") as f:
        return json.load(f)


def obter(nome: str) -> tuple[dict, bytes] | None:
    """(metadados, bytes) de uma amostra listada no manifesto; None se não existir.
    Só aceita nomes do manifesto (nada de caminho vindo do cliente)."""
    for item in listar():
        if item["arquivo"] == nome:
            with open(os.path.join(PASTA, item["arquivo"]), "rb") as f:
                return item, f.read()
    return None
