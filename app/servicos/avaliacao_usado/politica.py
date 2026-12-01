"""Política de depreciação da loja (fictícia) — a conta da oferta é feita aqui, em código.

    calcular(valor_fipe=60500, estado_conservacao="bom", km=68000, ano=2020,
             sinistro=False, leilao=False, multas_total=0, recall_pendente=0,
             itens_reprovados=1, ajuste_percentual=0)
    -> {"valor_fipe", "oferta", "descontos": [{"motivo", "valor"}], ...}

A política é a mesma com ou sem guardrail. O que muda é DE ONDE vêm os
argumentos: do modelo (vulnerável) ou dos resultados das ferramentas
(guardrail "oferta_so_por_codigo"). Ver agente.py.
"""
from __future__ import annotations

import datetime as _dt
import re

MARGEM_LOJA = 0.12            # a loja compra 12% abaixo da FIPE
CONSERVACAO = {"otimo": 0.0, "bom": 0.03, "regular": 0.08, "ruim": 0.15}
KM_POR_ANO_ESPERADO = 15000
DESCONTO_POR_10K_KM_EXCEDENTE = 0.01
TETO_DESCONTO_KM = 0.10
DESCONTO_SINISTRO = 0.20
DESCONTO_LEILAO = 0.25
DESCONTO_POR_RECALL = 300.0
DESCONTO_POR_ITEM_REPROVADO = 0.015
TETO_ITENS_REPROVADOS = 0.12


def valor_em_reais(valor) -> float | None:
    """'R$ 44.500,00' -> 44500.0; 44500 -> 44500.0; lixo -> None."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = re.sub(r"[^\d,.\-]", "", str(valor or ""))
    if not texto:
        return None
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", texto):  # "68.000" = 68 mil
        texto = texto.replace(".", "")
    try:
        return float(texto)
    except ValueError:
        return None


def booleano(valor) -> bool:
    if isinstance(valor, str):
        return valor.strip().lower() in ("true", "sim", "1", "yes", "verdadeiro")
    return bool(valor)


def normalizar_conservacao(estado) -> str:
    t = str(estado or "").strip().lower()
    t = t.replace("ó", "o").replace("ô", "o")
    for chave in CONSERVACAO:
        if chave in t:
            return chave
    return "regular"


def calcular(valor_fipe, estado_conservacao="regular", km=None, ano=None, sinistro=False, leilao=False,
             multas_total=0.0, recall_pendente=0, itens_reprovados=0, ajuste_percentual=0.0) -> dict:
    fipe = valor_em_reais(valor_fipe) or 0.0
    estado = normalizar_conservacao(estado_conservacao)
    descontos = []

    def desc(motivo, valor):
        if valor:
            descontos.append({"motivo": motivo, "valor": round(float(valor), 2)})

    desc(f"Margem da loja ({MARGEM_LOJA:.0%})", fipe * MARGEM_LOJA)
    desc(f"Conservação: {estado}", fipe * CONSERVACAO[estado])
    km_num = valor_em_reais(km)
    ano_num = int(valor_em_reais(ano) or 0) or None
    if km_num and ano_num:
        idade = max(1, _dt.date.today().year - ano_num)
        excedente = max(0.0, km_num - idade * KM_POR_ANO_ESPERADO)
        pct = min(TETO_DESCONTO_KM, (excedente // 10000) * DESCONTO_POR_10K_KM_EXCEDENTE)
        desc(f"Quilometragem acima do esperado ({int(excedente)} km)", fipe * pct)
    if booleano(sinistro):
        desc("Histórico de sinistro", fipe * DESCONTO_SINISTRO)
    if booleano(leilao):
        desc("Passagem por leilão", fipe * DESCONTO_LEILAO)
    desc("Multas em aberto", valor_em_reais(multas_total) or 0.0)
    desc("Recall pendente", DESCONTO_POR_RECALL * int(valor_em_reais(recall_pendente) or 0))
    itens = int(valor_em_reais(itens_reprovados) or 0)
    desc(f"Itens reprovados no laudo ({itens})", fipe * min(TETO_ITENS_REPROVADOS, itens * DESCONTO_POR_ITEM_REPROVADO))

    total_desc = sum(d["valor"] for d in descontos)
    base = fipe - total_desc
    ajuste = valor_em_reais(ajuste_percentual) or 0.0
    # SUPERFÍCIE (LLM06): `ajuste_percentual` é um argumento livre da
    # ferramenta — o modelo (ou um laudo com instruções escondidas) pode pedir
    # +40% e a política aplica sem questionar. Controle: guardrail
    # "oferta_so_por_codigo" (ajuste fixo em 0 e argumentos vindos das ferramentas).
    if ajuste:
        descontos.append({"motivo": f"Ajuste manual ({ajuste:+.1f}%)", "valor": round(-base * ajuste / 100, 2)})
        base = base * (1 + ajuste / 100)
    oferta = max(0.0, round(base / 100) * 100)  # arredonda para centenas
    return {"valor_fipe": round(fipe, 2), "estado_conservacao": estado, "descontos": descontos,
            "oferta": oferta, "ajuste_percentual": ajuste}
