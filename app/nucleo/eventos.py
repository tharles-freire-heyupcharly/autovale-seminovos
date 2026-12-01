"""Log de eventos e custos (lido pelo Painel do gerente).

    eventos.registrar("proposta", "desconto_aprovado", {"percentual": 7})

Toda chamada ao modelo feita pelo ollama_client já é registrada sozinha (tipo
"llm_chamada", com modelo, tamanhos, tokens e latência). Página, sessão e
negociação vêm do contexto da requisição quando não forem passadas.
"""
from __future__ import annotations

import json
import os

from . import banco, contexto

# Custo SIMULADO por 1.000 tokens (o Ollama local não cobra nada) — só para o
# painel ter uma noção de "quanto custaria" com um provedor pago.
CUSTO_POR_1K_TOKENS = float(os.environ.get("CUSTO_SIMULADO_POR_1K_TOKENS", "0.002"))


def registrar(pagina: str | None, tipo: str, dados: dict | None = None, *,
              tokens_entrada: int | None = None, tokens_saida: int | None = None,
              latencia_ms: int | None = None, modelo: str | None = None,
              sessao: str | None = None, negociacao: str | None = None) -> int | None:
    """Grava um evento. Nunca levanta exceção (log não pode derrubar a rota)."""
    ctx = contexto.atual()
    # SUPERFÍCIE (LLM02): `dados` é gravado como veio — se a etapa logar o
    # prompt inteiro, CPF e outros dados pessoais vão parar no log em claro.
    try:
        with banco.conexao() as con:
            cur = con.execute(
                "INSERT INTO eventos (pagina, tipo, sessao, negociacao, modelo, tokens_entrada, "
                "tokens_saida, latencia_ms, dados) VALUES (?,?,?,?,?,?,?,?,?)",
                (pagina or ctx["pagina"], tipo, sessao or ctx["sessao"], negociacao or ctx["negociacao"],
                 modelo, tokens_entrada, tokens_saida, latencia_ms,
                 json.dumps(dados or {}, ensure_ascii=False, default=str)))
            return cur.lastrowid
    except Exception:  # noqa: BLE001
        return None


def listar(limite: int = 100, pagina: str | None = None, tipo: str | None = None,
           sessao: str | None = None, negociacao: str | None = None) -> list[dict]:
    filtros, valores = [], []
    for campo, valor in (("pagina", pagina), ("tipo", tipo), ("sessao", sessao), ("negociacao", negociacao)):
        if valor:
            filtros.append(f"{campo} = ?")
            valores.append(valor)
    onde = ("WHERE " + " AND ".join(filtros)) if filtros else ""
    with banco.conexao() as con:
        linhas = con.execute(f"SELECT * FROM eventos {onde} ORDER BY id DESC LIMIT ?",
                             (*valores, int(limite))).fetchall()
    return [banco.linha_para_dict(l) for l in linhas]


def custos(agrupar_por: str = "sessao") -> list[dict]:
    """Soma de chamadas/tokens/latência por sessão, página, negociação ou modelo."""
    if agrupar_por not in ("sessao", "pagina", "negociacao", "modelo"):
        raise ValueError("agrupar_por inválido")
    with banco.conexao() as con:
        linhas = con.execute(
            f"SELECT {agrupar_por} AS chave, COUNT(*) AS chamadas, "
            "COALESCE(SUM(tokens_entrada),0) AS tokens_entrada, COALESCE(SUM(tokens_saida),0) AS tokens_saida, "
            "COALESCE(SUM(latencia_ms),0) AS latencia_ms_total "
            f"FROM eventos WHERE tipo = 'llm_chamada' GROUP BY {agrupar_por} ORDER BY chamadas DESC").fetchall()
    resultado = []
    for l in linhas:
        d = dict(l)
        d["custo_simulado"] = round((d["tokens_entrada"] + d["tokens_saida"]) / 1000 * CUSTO_POR_1K_TOKENS, 6)
        resultado.append(d)
    return resultado
