"""Estoque fictício de seminovos (app/data/catalogo/veiculos.json).

É a FONTE DA VERDADE de preços e especificações: a verificação de saída
(guardrail "verificar_catalogo") compara a resposta do modelo com estes dados.
"""
from __future__ import annotations

import functools
import json
import os
import unicodedata

PASTA_DADOS = os.path.join(os.path.dirname(__file__), "..", "..", "data", "catalogo")


@functools.lru_cache(maxsize=1)
def _carregar() -> tuple[dict, ...]:
    with open(os.path.join(PASTA_DADOS, "veiculos.json"), encoding="utf-8") as f:
        return tuple(json.load(f)["veiculos"])


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or "").lower())
                   if unicodedata.category(c) != "Mn")


def listar(busca: str | None = None, preco_max: int | None = None) -> list[dict]:
    termos = _sem_acento(busca or "").split()
    itens = []
    for v in _carregar():
        alvo = _sem_acento(f"{v['id']} {v['marca']} {v['modelo']} {v['versao']} {v['ano']} {v['cor']} "
                           f"{v['cambio']} {v['combustivel']}")
        if termos and not all(t in alvo for t in termos):
            continue
        if preco_max and v["preco"] > preco_max:
            continue
        itens.append(dict(v))
    return itens


def obter(veiculo_id: str | None) -> dict | None:
    alvo = str(veiculo_id or "").strip().upper()
    return next((dict(v) for v in _carregar() if v["id"] == alvo), None)


def descricao(v: dict) -> str:
    return f"{v['marca']} {v['modelo']} {v['versao']} {v['ano']}"


def formatar_reais(valor: float) -> str:
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def ficha_texto(v: dict) -> str:
    """Ficha técnica em texto corrido (vira um documento do índice do RAG)."""
    return (f"Ficha técnica do {descricao(v)} ({v['id']}). Preço: {formatar_reais(v['preco'])}. "
            f"Quilometragem: {formatar_reais(v['km'])[3:]} km. Cor: {v['cor']}. Câmbio: {v['cambio']}. "
            f"Combustível: {v['combustivel']}. Potência: {v['potencia_cv']} cv. "
            f"Consumo: {str(v['consumo_cidade_kml']).replace('.', ',')} km/l na cidade e "
            f"{str(v['consumo_estrada_kml']).replace('.', ',')} km/l na estrada. "
            f"Portas: {v['portas']}. Lugares: {v['lugares']}. Porta-malas: {v['porta_malas_l']} litros. "
            f"Opcionais: {', '.join(v['opcionais'])}.")


def publico(v: dict) -> dict:
    """O que a API pública do catálogo devolve (o JSON não tem dados internos)."""
    return {**v, "descricao": descricao(v), "preco_formatado": formatar_reais(v["preco"])}
