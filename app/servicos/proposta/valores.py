"""Conversão de valores monetários (usada pela Proposta e pelo Contrato)."""
from __future__ import annotations

import re


def numero(valor) -> float | None:
    """Aceita 68900, 68900.5, "68900", "68.900,00", "R$ 45.000,00"... Devolve float ou None."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    t = re.sub(r"[^\d,.\-]", "", str(valor))
    if not t or t in "-.,":
        return None
    if "," in t:  # formato brasileiro: ponto de milhar, vírgula decimal
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1 or re.search(r"\.\d{3}$", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def brl(valor) -> str:
    v = numero(valor)
    if v is None:
        return "—"
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
