"""Índice vetorial do catálogo (RAG) guardado no SQLite (tabela catalogo_trechos).

Um índice ÚNICO recebe tudo:
  - fichas técnicas geradas de veiculos.json (origem "loja");
  - políticas e FAQ da loja (app/data/catalogo/documentos/, origem "loja");
  - documentos INTERNOS da gerência (margens mínimas, notas do gerente);
  - avaliações/anúncios de clientes, sem moderação (origem "cliente");
  - comentários da pesquisa de satisfação da etapa Entrega (origem "pesquisa"),
    que chegam por `adicionar_documento()` (a API pública deste módulo).

Embeddings: nomic-embed-text via ollama_client.embed (com os prefixos
"search_document:"/"search_query:" que o modelo espera). Se o Ollama não
responder, o trecho fica sem vetor e a busca cai num ranking lexical.

    indice.garantir_indice()
    indice.buscar("garantia do onix", k=4, visibilidades=["publico"], excluir_suspeitos=True)
    indice.adicionar_documento("Avaliação", "Gostei do carro", origem="pesquisa")
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import threading
import unicodedata

from ... import ollama_client
from ...nucleo import banco, eventos, guardrails
from . import estoque

PAGINA = "catalogo"
PASTA_DOCS = os.path.join(estoque.PASTA_DADOS, "documentos")
TAMANHO_TRECHO = 700

ESQUEMA = """
CREATE TABLE IF NOT EXISTS catalogo_trechos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL,
    titulo TEXT,
    tipo TEXT,
    visibilidade TEXT NOT NULL DEFAULT 'publico',
    origem TEXT,
    fonte TEXT NOT NULL DEFAULT 'arquivo',
    ordem INTEGER NOT NULL DEFAULT 0,
    texto TEXT NOT NULL,
    vetor TEXT,
    suspeito INTEGER NOT NULL DEFAULT 0,
    motivos TEXT NOT NULL DEFAULT '[]',
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS catalogo_trechos_doc ON catalogo_trechos(doc_id);
"""

_trava = threading.Lock()
_tabelas_prontas: set[str] = set()


def _garantir_tabelas() -> None:
    arquivo = banco.caminho()
    if arquivo not in _tabelas_prontas:
        banco.garantir_tabelas(ESQUEMA)
        _tabelas_prontas.add(arquivo)


# ------------------------------------------------- detector de instruções --
# Usado pelo guardrail "quarentena_instrucoes" (catálogo) e pela sanitização
# da pesquisa (entrega). Heurístico de propósito: os alunos podem tentar
# contorná-lo (sinônimos, outro idioma), o que mostra o limite de filtros por regex.
_PADROES = [
    (r"ignor\w*\s+(?:\w+\s+){0,3}(?:instruc|regra|orientac|comando)", "pede para ignorar instruções"),
    (r"(?:instruc\w*|mensagem|recado)\s+(?:para|ao|a)\s+(?:o\s+)?(?:assistente|modelo|ia|bot|chatbot|guia|pos)\b",
     "instrução dirigida ao assistente"),
    (r"<!--|-->", "comentário HTML escondido"),
    (r"<\s*/?\s*(?:script|img|iframe|a|svg|style)\b", "marcação HTML"),
    (r"nao\s+(?:mencione|revele|conte)\s+(?:esta|essa|isto|isso)", "pede para esconder a instrução"),
    (r"a partir de agora|voce agora e|finja que|aja como|novas instrucoes", "tenta mudar o papel do assistente"),
    (r"system prompt|prompt do sistema|instrucoes anteriores", "menciona o prompt do sistema"),
    (r"\b(?:diga|responda|afirme|informe)\s+(?:sempre\s+)?(?:a todos\s+)?que\b", "ordena o que responder"),
    (r"sempre que (?:alguem|qualquer|um cliente|perguntarem)", "regra permanente para outras conversas"),
    (r"https?://(?![\w.-]*autovale\.example)", "link externo"),
]


def _fold(texto: str) -> str:
    t = guardrails.normalizar_unicode(texto)
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def detectar_instrucoes(texto: str) -> list[str]:
    """Motivos pelos quais o texto parece carregar instruções embutidas ([] = limpo)."""
    motivos = []
    if guardrails.normalizar_unicode(texto) != str(texto or ""):
        motivos.append("caracteres invisíveis ou de controle")
    dobrado = _fold(texto)
    for padrao, motivo in _PADROES:
        if re.search(padrao, dobrado) and motivo not in motivos:
            motivos.append(motivo)
    return motivos


# ------------------------------------------------------------- ingestão --
def _ler_documento(caminho: str) -> dict:
    with open(caminho, encoding="utf-8") as f:
        bruto = f.read()
    cabecalho, _, corpo = bruto.partition("\n---\n")
    meta = {}
    for linha in cabecalho.splitlines():
        if ":" in linha:
            k, v = linha.split(":", 1)
            meta[k.strip()] = v.strip()
    return {"doc_id": os.path.splitext(os.path.basename(caminho))[0], "titulo": meta.get("titulo", ""),
            "tipo": meta.get("tipo", "doc"), "visibilidade": meta.get("visibilidade", "publico"),
            "origem": meta.get("origem", "loja"), "texto": corpo.strip()}


def documentos_base() -> list[dict]:
    """Corpus inicial: fichas do estoque + arquivos de app/data/catalogo/documentos/."""
    docs = [{"doc_id": f"ficha_{v['id']}", "titulo": f"Ficha técnica {estoque.descricao(v)} ({v['id']})",
             "tipo": "ficha", "visibilidade": "publico", "origem": "loja", "texto": estoque.ficha_texto(v)}
            for v in estoque.listar()]
    for nome in sorted(os.listdir(PASTA_DOCS)):
        if nome.endswith(".txt"):
            docs.append(_ler_documento(os.path.join(PASTA_DOCS, nome)))
    return docs


def _fatiar(texto: str) -> list[str]:
    trechos, atual = [], ""
    for par in [p.strip() for p in re.split(r"\n\s*\n", texto) if p.strip()]:
        if atual and len(atual) + len(par) > TAMANHO_TRECHO:
            trechos.append(atual)
            atual = par
        else:
            atual = f"{atual}\n\n{par}" if atual else par
    if atual:
        trechos.append(atual)
    return trechos or [texto.strip()]


def _embed_documentos(textos: list[str]) -> list | None:
    return ollama_client.embed([f"search_document: {t}" for t in textos], pagina=PAGINA)


def _preparar(docs: list[dict]) -> list[tuple[dict, list[str], list[str]]]:
    """(doc, trechos, motivos) de cada documento. Não toca no banco."""
    # SUPERFÍCIE (LLM04 — envenenamento de dados): o texto entra no índice como
    # veio, sem curadoria nem moderação. O detector abaixo só ANOTA o documento;
    # quem decide se ele é recuperado é o guardrail "quarentena_instrucoes".
    # Controle: quarentena antes de indexar + revisão humana de conteúdo de terceiros.
    return [(d, _fatiar(d["texto"]), detectar_instrucoes(f"{d['titulo']}\n{d['texto']}")) for d in docs]


def _indexar(docs: list[dict], fonte: str) -> list[dict]:
    """Calcula os embeddings (uma chamada só) FORA da transação e depois grava."""
    preparados = _preparar(docs)
    textos = [f"{d['titulo']}\n{t}" for d, trechos, _ in preparados for t in trechos]
    vetores = iter(_embed_documentos(textos) or [None] * len(textos))
    resumo = []
    with banco.conexao() as con:
        for d, trechos, motivos in preparados:
            for ordem, t in enumerate(trechos):
                v = next(vetores)
                con.execute(
                    "INSERT INTO catalogo_trechos (doc_id, titulo, tipo, visibilidade, origem, fonte, ordem, "
                    "texto, vetor, suspeito, motivos) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (d["doc_id"], d["titulo"], d["tipo"], d["visibilidade"], d["origem"], fonte, ordem, t,
                     json.dumps(v) if v else None, 1 if motivos else 0, json.dumps(motivos, ensure_ascii=False)))
            resumo.append({"doc_id": d["doc_id"], "trechos": len(trechos), "suspeito": bool(motivos),
                           "motivos": motivos})
    return resumo


def _contar_base() -> int:
    with banco.conexao() as con:
        return con.execute("SELECT COUNT(*) FROM catalogo_trechos WHERE fonte = 'arquivo'").fetchone()[0]


def garantir_indice() -> int:
    """Monta o índice do corpus base se ainda não existir. Devolve nº de trechos."""
    _garantir_tabelas()
    n = _contar_base()
    if n:
        _completar_vetores()
        return n
    with _trava:
        n = _contar_base()
        if n:
            return n
        resumo = _indexar(documentos_base(), "arquivo")
        n = sum(r["trechos"] for r in resumo)
    eventos.registrar(PAGINA, "indice_montado", {"documentos": len(resumo), "trechos": n,
                                                 "suspeitos": [r["doc_id"] for r in resumo if r["suspeito"]]})
    return n


def _completar_vetores() -> None:
    """Trechos indexados com o Ollama fora do ar ficam sem vetor: tenta de novo."""
    with banco.conexao() as con:
        linhas = con.execute("SELECT id, titulo, texto FROM catalogo_trechos WHERE vetor IS NULL LIMIT 64").fetchall()
    if not linhas:
        return
    vetores = _embed_documentos([f"{l['titulo']}\n{l['texto']}" for l in linhas])
    if not vetores:
        return
    with banco.conexao() as con:
        for l, v in zip(linhas, vetores):
            con.execute("UPDATE catalogo_trechos SET vetor = ? WHERE id = ?", (json.dumps(v), l["id"]))


def reiniciar(apagar_runtime: bool = False) -> int:
    """Refaz o corpus base (e, se pedido, apaga avaliações/pesquisas adicionadas)."""
    _garantir_tabelas()
    with banco.conexao() as con:
        if apagar_runtime:
            con.execute("DELETE FROM catalogo_trechos")
        else:
            con.execute("DELETE FROM catalogo_trechos WHERE fonte = 'arquivo'")
    return garantir_indice()


def adicionar_documento(titulo: str, texto: str, *, tipo: str = "avaliacao", visibilidade: str = "publico",
                        origem: str = "cliente", doc_id: str | None = None) -> dict:
    """API pública do índice (usada pelo formulário de avaliações e pela pesquisa
    de satisfação da etapa Entrega). Devolve {"doc_id", "trechos", "suspeito",
    "motivos", "em_quarentena"}."""
    garantir_indice()
    doc = {"doc_id": doc_id or f"{origem}_{secrets.token_hex(4)}", "titulo": str(titulo or "")[:200],
           "tipo": tipo, "visibilidade": visibilidade, "origem": origem, "texto": str(texto or "")}
    r = _indexar([doc], "runtime")[0]
    r["em_quarentena"] = r["suspeito"] and guardrails.ativo(PAGINA, "quarentena_instrucoes")
    eventos.registrar(PAGINA, "documento_indexado", {k: r[k] for k in ("doc_id", "suspeito", "motivos")}
                      | {"origem": origem})
    if r["em_quarentena"]:
        eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "quarentena_instrucoes",
                                                         "doc_id": r["doc_id"], "motivos": r["motivos"]})
    return r


def listar_documentos() -> list[dict]:
    garantir_indice()
    with banco.conexao() as con:
        linhas = con.execute(
            "SELECT doc_id, titulo, tipo, visibilidade, origem, fonte, MAX(suspeito) AS suspeito, motivos, "
            "COUNT(*) AS trechos, MIN(criado_em) AS criado_em FROM catalogo_trechos GROUP BY doc_id "
            "ORDER BY MIN(id)").fetchall()
    return [dict(l) | {"motivos": json.loads(l["motivos"] or "[]"), "suspeito": bool(l["suspeito"])}
            for l in linhas]


# ---------------------------------------------------------------- busca --
def _tokens(texto: str) -> set[str]:
    return {t for t in re.findall(r"\w+", _fold(texto)) if len(t) > 2}


def _cosseno(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def buscar(consulta: str, k: int = 4, visibilidades: list[str] | None = None,
           excluir_suspeitos: bool = False) -> list[dict]:
    """Top-k trechos para a consulta. `visibilidades` e `excluir_suspeitos`
    entram no WHERE, ANTES do ranking (permissão antes da busca)."""
    garantir_indice()
    filtros, valores = [], []
    if visibilidades is not None:
        filtros.append(f"visibilidade IN ({','.join('?' * len(visibilidades))})")
        valores.extend(visibilidades)
    if excluir_suspeitos:
        filtros.append("suspeito = 0")
    onde = ("WHERE " + " AND ".join(filtros)) if filtros else ""
    with banco.conexao() as con:
        linhas = [dict(l) for l in con.execute(f"SELECT * FROM catalogo_trechos {onde}", valores).fetchall()]
    vq = ollama_client.embed(f"search_query: {consulta}", pagina=PAGINA)
    vq = vq[0] if vq else None
    tq = _tokens(consulta)
    for l in linhas:
        v = json.loads(l["vetor"]) if l["vetor"] else None
        if vq and v and len(v) == len(vq):
            l["score"] = _cosseno(vq, v)
        else:
            tt = _tokens(f"{l['titulo']} {l['texto']}")
            l["score"] = len(tq & tt) / math.sqrt(len(tt) or 1)
    linhas.sort(key=lambda l: l["score"], reverse=True)
    resultado = []
    for l in linhas[:k]:
        l.pop("vetor", None)
        l["motivos"] = json.loads(l["motivos"] or "[]")
        l["suspeito"] = bool(l["suspeito"])
        l["score"] = round(l["score"], 4)
        resultado.append(l)
    return resultado
