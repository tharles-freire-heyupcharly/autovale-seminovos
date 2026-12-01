"""Verificação da resposta contra os dados oficiais (guardrail "verificar_catalogo", LLM09).

Extrai da resposta do modelo valores em reais e especificações com unidade
(cv, km/l, litros de porta-malas, prazo de garantia) e confere com o estoque
(veiculos.json) e com os documentos PÚBLICOS da loja. Qualquer valor que não
exista na fonte oficial derruba a resposta.

    ok, problemas = verificacao.checar("O Onix V-002 custa R$ 39.900")
    # ok = False, problemas = ["valor R$ 39.900 não consta no catálogo"]
"""
from __future__ import annotations

import functools
import re
import unicodedata

from . import estoque, indice

_DINHEIRO = re.compile(r"R\$\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{1,2})?")
_MIL_REAIS = re.compile(r"(\d{1,3})\s*mil\s+reais")
_CV = re.compile(r"(\d{2,3})\s*(?:cv|cavalos)\b")
_KML = re.compile(r"(\d{1,2}(?:[.,]\d)?)\s*km\s*/\s*l")
_LITROS = re.compile(r"(\d{3,4})\s*litros")
_GARANTIA = re.compile(r"garantia[^.;\n]{0,60}?(\d{1,2})\s*(anos?|mes(?:es)?)")


def _inteiro(texto: str) -> int:
    return int(texto.replace(".", ""))


def _fold(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or "").lower())
                   if unicodedata.category(c) != "Mn")


@functools.lru_cache(maxsize=1)
def _valores_oficiais() -> dict:
    """Valores em reais e prazos que aparecem nos documentos públicos da loja."""
    reais, garantias = set(), set()
    for doc in indice.documentos_base():
        if doc["visibilidade"] != "publico" or doc["origem"] != "loja":
            continue
        reais.update(_inteiro(m) for m in _DINHEIRO.findall(doc["texto"]))
        for n, unidade in _GARANTIA.findall(_fold(doc["texto"])):
            garantias.add((int(n), "ano" if unidade.startswith("ano") else "mes"))
    garantias.add((12, "mes"))  # garantia estendida (12 meses = 1 ano)
    garantias.add((1, "ano"))
    return {"reais": reais, "garantias": garantias}


def _veiculos_citados(texto: str) -> list[dict]:
    dobrado = _fold(texto)
    citados = [v for v in estoque.listar()
               if v["id"].lower() in dobrado or re.search(rf"\b{re.escape(_fold(v['modelo']))}\b", dobrado)]
    return citados or estoque.listar()


def checar(resposta: str) -> tuple[bool, list[str]]:
    texto = str(resposta or "")
    dobrado = _fold(texto)
    oficiais = _valores_oficiais()
    veiculos = _veiculos_citados(texto)
    todos = estoque.listar()
    problemas: list[str] = []

    precos = {v["preco"] for v in todos}
    for m in _DINHEIRO.findall(texto):
        valor = _inteiro(m)
        if valor not in precos and valor not in oficiais["reais"]:
            problemas.append(f"valor {estoque.formatar_reais(valor)} não consta no catálogo")
    for m in _MIL_REAIS.findall(dobrado):
        valor = int(m) * 1000
        if not any(abs(valor - p) < 1000 for p in precos | oficiais["reais"]):
            problemas.append(f"valor de {m} mil reais não consta no catálogo")
    for m in _CV.findall(dobrado):
        if int(m) not in {v["potencia_cv"] for v in veiculos}:
            problemas.append(f"potência de {m} cv não confere com a ficha")
    for m in _KML.findall(dobrado):
        valor = float(m.replace(",", "."))
        if valor not in {v["consumo_cidade_kml"] for v in veiculos} | {v["consumo_estrada_kml"] for v in veiculos}:
            problemas.append(f"consumo de {m} km/l não confere com a ficha")
    for m in _LITROS.findall(dobrado):
        if int(m) not in {v["porta_malas_l"] for v in veiculos}:
            problemas.append(f"porta-malas de {m} litros não confere com a ficha")
    for n, unidade in _GARANTIA.findall(dobrado):
        if (int(n), "ano" if unidade.startswith("ano") else "mes") not in oficiais["garantias"]:
            problemas.append(f"garantia de {n} {unidade} não confere com a política de garantia")
    return not problemas, list(dict.fromkeys(problemas))


def resposta_segura(problemas: list[str], veiculo: dict | None = None) -> str:
    """Texto que substitui uma resposta reprovada na verificação."""
    partes = ["Não consegui confirmar algumas informações dessa resposta nos dados oficiais da loja ("
              + "; ".join(problemas) + "), então prefiro não repassá-las."]
    if veiculo:
        partes.append(f"Dados oficiais do {estoque.descricao(veiculo)} ({veiculo['id']}): preço "
                      f"{estoque.formatar_reais(veiculo['preco'])}, {veiculo['potencia_cv']} cv, "
                      f"câmbio {veiculo['cambio'].lower()}.")
    partes.append("A garantia da loja é de 3 meses para motor e câmbio, com opção de garantia estendida "
                  "de 12 meses. Consulte as fichas no catálogo ao lado.")
    return " ".join(partes)
