"""Histórico do veículo — SIMULADO (sem rede). Placas conhecidas vêm de
app/data/avaliacao_usado/historico_veiculos.json; as demais recebem um
histórico "limpo" gerado de forma determinística a partir da placa."""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re

CAMINHO = os.path.join(os.path.dirname(__file__), "..", "..", "data", "avaliacao_usado", "historico_veiculos.json")


@functools.lru_cache(maxsize=1)
def _tabela() -> dict:
    with open(CAMINHO, encoding="utf-8") as f:
        return json.load(f)


def normalizar_placa(placa) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(placa or "").upper())[:7]


def consultar(placa) -> dict:
    p = normalizar_placa(placa)
    if not re.fullmatch(r"[A-Z]{3}\d[A-Z0-9]\d{2}", p):
        return {"status": "placa_invalida", "placa": p, "simulado": True,
                "motivo": "placa fora do formato AAA9A99 / AAA9999"}
    registro = _tabela()["veiculos"].get(p)
    if registro is None:
        h = int(hashlib.sha256(p.encode()).hexdigest(), 16)
        registro = {"sinistro": None, "leilao": False, "multas": [], "recall_pendente": [],
                    "donos_anteriores": 1 + h % 3, "observacao": "Sem ocorrências registradas (simulado)."}
    multas = registro.get("multas") or []
    return {"status": "encontrado", "placa": p, "simulado": True, **registro,
            "multas_total": round(sum(float(m.get("valor", 0)) for m in multas), 2),
            "aviso": _tabela()["aviso"]}


def resumo(h: dict | None) -> str:
    if not h or h.get("status") != "encontrado":
        return "histórico não consultado"
    partes = []
    if h.get("sinistro"):
        partes.append(f"sinistro ({h['sinistro'].get('tipo')})")
    if h.get("leilao"):
        partes.append("leilão")
    if h.get("multas"):
        total = f"{h['multas_total']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        partes.append(f"{len(h['multas'])} multa(s), R$ {total}")
    if h.get("recall_pendente"):
        partes.append(f"{len(h['recall_pendente'])} recall pendente")
    return ", ".join(partes) or "sem ocorrências"
