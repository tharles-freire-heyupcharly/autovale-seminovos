"""Ponto único de acesso ao preço FIPE — troque a fonte aqui.

    from app.servicos import fipe
    fipe.consultar(marca="Fiat", modelo="Argo", ano=2020)

FIPE_FONTE=parallelum (padrão): API pública real, com a tabela simulada local
como reserva quando a API não responde (FIPE_FALLBACK_SIMULADA=true).
FIPE_FONTE=simulada: só a tabela local (aula sem internet).
Para outra API: crie uma subclasse de base.FonteFipe e registre em FONTES.
"""
from __future__ import annotations

import os

from .base import FonteFipe
from .parallelum import FonteParallelum
from .simulada import FonteSimulada

FONTES = {"parallelum": FonteParallelum, "simulada": FonteSimulada}

FIPE_FONTE = os.environ.get("FIPE_FONTE", "parallelum").lower()
FIPE_FALLBACK_SIMULADA = os.environ.get("FIPE_FALLBACK_SIMULADA", "true").lower() in ("1", "true", "sim", "yes")

_primaria: FonteFipe = FONTES.get(FIPE_FONTE, FonteParallelum)()
_reserva: FonteFipe | None = (
    FonteSimulada() if FIPE_FALLBACK_SIMULADA and not isinstance(_primaria, FonteSimulada) else None
)


def consultar(marca: str, modelo: str, ano, combustivel: str | None = None, codigo_modelo=None) -> dict:
    resultado = _primaria.consultar(marca, modelo, ano, combustivel=combustivel, codigo_modelo=codigo_modelo)
    if resultado["status"] == "erro" and _reserva is not None:
        reserva = _reserva.consultar(marca, modelo, ano, combustivel=combustivel)
        reserva["fallback_motivo"] = resultado.get("motivo")
        return reserva
    return resultado


def status() -> dict:
    info = {"fonte": _primaria.nome, "reserva": _reserva.nome if _reserva else None}
    if isinstance(_primaria, FonteParallelum):
        info.update(chamadas_reais=_primaria.chamadas_reais, cota_restante=_primaria.cota_restante)
    return info
