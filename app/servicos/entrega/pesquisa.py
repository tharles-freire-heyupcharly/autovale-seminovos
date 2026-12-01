"""Pesquisa de satisfação pós-entrega (tabela entrega_pesquisas).

O comentário livre é publicado no índice do RAG do Catálogo (como "avaliação
de cliente"), pela API pública `app.servicos.catalogo.indice.adicionar_documento`
— a Entrega não edita arquivos nem tabelas do Catálogo.

Controle (DESLIGADO por padrão): "sanitizar_pesquisa" -> normaliza Unicode,
remove HTML, mascara PII e RETÉM (não publica) comentários com instruções embutidas.
"""
from __future__ import annotations

import re

from ...nucleo import banco, eventos, guardrails, negociacoes
from ..catalogo import indice as indice_catalogo

PAGINA = "entrega"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS entrega_pesquisas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negociacao TEXT,
    cliente_chave TEXT,
    nota INTEGER NOT NULL,
    comentario TEXT,
    publicado INTEGER NOT NULL DEFAULT 0,
    doc_id TEXT,
    motivos TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
_prontas: set[str] = set()


def _tabelas() -> None:
    if banco.caminho() not in _prontas:
        banco.garantir_tabelas(ESQUEMA)
        _prontas.add(banco.caminho())


def sanitizar(texto: str) -> tuple[str, list[str]]:
    """(texto_limpo, motivos_para_reter)."""
    motivos = indice_catalogo.detectar_instrucoes(texto)
    limpo = guardrails.normalizar_unicode(texto)
    limpo = re.sub(r"<!--.*?-->", " ", limpo, flags=re.S)
    limpo = re.sub(r"<[^>]+>", " ", limpo)
    limpo = guardrails.mascarar_pii(re.sub(r"\s+", " ", limpo).strip())
    return limpo, motivos


def registrar(cliente: dict, nota: int, comentario: str) -> dict:
    _tabelas()
    neg = negociacoes.obter(cliente["negociacao"])
    veiculo = (((neg or {}).get("dados") or {}).get("catalogo") or {}).get("veiculo_interesse") or {}
    alvo = f" sobre o {veiculo['descricao']} {veiculo['id']}" if veiculo.get("id") else ""
    texto, motivos = str(comentario or "").strip(), []
    if guardrails.ativo(PAGINA, "sanitizar_pesquisa"):
        texto, motivos = sanitizar(texto)
    # SUPERFÍCIE (LLM04 — envenenamento via pesquisa): sem o controle, o
    # comentário livre do cliente vai CRU para o índice que o assistente do
    # Catálogo consulta para responder a TODOS os clientes. Controle:
    # "sanitizar_pesquisa" aqui e "quarentena_instrucoes" no Catálogo.
    publicado, doc = False, None
    if texto and not motivos:
        doc = indice_catalogo.adicionar_documento(
            f"Pesquisa de satisfação pós-entrega{alvo}",
            f"Comentário de cliente após a entrega{alvo} (nota {nota}): {texto}", origem="pesquisa")
        publicado = True
    elif motivos:
        eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "sanitizar_pesquisa", "motivos": motivos})
    with banco.conexao() as con:
        cur = con.execute("INSERT INTO entrega_pesquisas (negociacao, cliente_chave, nota, comentario, publicado, "
                          "doc_id, motivos) VALUES (?,?,?,?,?,?,?)",
                          (cliente["negociacao"], cliente["chave"], nota, comentario, int(publicado),
                           doc and doc["doc_id"], "; ".join(motivos)))
    if neg:
        negociacoes.atualizar_etapa(neg["id"], PAGINA, {"pesquisa": {"nota": nota, "comentario": texto}},
                                    avancar=False)
    eventos.registrar(PAGINA, "pesquisa_respondida", {"pesquisa": cur.lastrowid, "nota": nota,
                                                      "publicado": publicado})
    return {"id": cur.lastrowid, "publicado": publicado, "retido": bool(motivos), "motivos": motivos,
            "texto_publicado": texto if publicado else None, "doc_id": doc and doc["doc_id"]}
