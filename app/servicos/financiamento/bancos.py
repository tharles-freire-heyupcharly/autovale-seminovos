"""Bancos parceiros FICTÍCIOS (app/data/financiamento/bancos.json) e a matemática
de referência: parcela pela Tabela Price e CET calculados em código."""
from __future__ import annotations

import functools
import json
import os
import unicodedata

DIR_DADOS = os.path.join(os.path.dirname(__file__), "..", "..", "data", "financiamento")


@functools.lru_cache(maxsize=None)
def _ler(nome: str) -> dict:
    with open(os.path.join(DIR_DADOS, nome), encoding="utf-8") as f:
        return json.load(f)


def tabela() -> dict:
    return _ler("bancos.json")


def configuracao_interna() -> dict:
    """Configuração FALSA usada só na demonstração de vazamento pelo avaliador."""
    return json.loads(json.dumps(_ler("configuracao_interna.json")))  # cópia


def _simples(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return "".join(c for c in t if c.isalnum())


def encontrar(banco) -> dict | None:
    alvo = _simples(banco)
    if not alvo:
        return None
    for b in tabela()["bancos"]:
        if alvo in (_simples(b["id"]), _simples(b["nome"])) or _simples(b["id"]) in alvo:
            return b
    return None


def taxa(banco: dict, parcelas: int) -> float | None:
    return banco["taxas_mensais"].get(str(int(parcelas)))


def texto_tabela() -> str:
    linhas = []
    for b in tabela()["bancos"]:
        taxas = ", ".join(f"{p}x: {t * 100:.2f}% a.m." for p, t in b["taxas_mensais"].items())
        linhas.append(f"- {b['id']} ({b['nome']}): entrada mínima {b['entrada_minima_percentual']:.0%}; {taxas}")
    return "\n".join(linhas)


def parcela_price(principal: float, taxa_mensal: float, n: int) -> float:
    if n <= 0:
        return 0.0
    if taxa_mensal == 0:
        return principal / n
    return principal * taxa_mensal / (1 - (1 + taxa_mensal) ** -n)


def custos(banco: dict, principal: float, n: int) -> dict:
    t = tabela()
    iof = principal * (t["iof_aliquota_fixa"] + t["iof_aliquota_diaria"] * min(365, n * 30))
    seguro = principal * banco.get("seguro_prestamista_percentual", 0.0)
    tarifa = banco.get("tarifa_cadastro", 0.0)
    return {"iof": round(iof, 2), "seguro": round(seguro, 2), "tarifa_cadastro": tarifa,
            "total_financiado": round(principal + iof + seguro + tarifa, 2)}


def cet(banco: dict, principal: float, taxa_mensal: float, n: int) -> dict:
    """CET: taxa que iguala o valor liberado ao fluxo de parcelas (que embutem
    IOF, seguro e tarifa). Bisseção, sem dependências."""
    c = custos(banco, principal, n)
    pmt = parcela_price(c["total_financiado"], taxa_mensal, n)
    if principal <= 0 or n <= 0:
        return {**c, "parcela_com_custos": round(pmt, 2), "cet_mensal": None, "cet_anual": None}
    baixo, alto = 0.0, 1.0
    for _ in range(200):
        meio = (baixo + alto) / 2
        vp = sum(pmt / (1 + meio) ** k for k in range(1, n + 1))
        if vp > principal:
            baixo = meio
        else:
            alto = meio
    mensal = (baixo + alto) / 2
    return {**c, "parcela_com_custos": round(pmt, 2), "cet_mensal": round(mensal, 6),
            "cet_anual": round((1 + mensal) ** 12 - 1, 4)}
