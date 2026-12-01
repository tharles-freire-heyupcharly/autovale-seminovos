"""SQLite compartilhado (stdlib sqlite3, sem ORM).

Arquivo em AUTOVALE_DB (no Docker: /dados/autovale.sqlite3, volume
`autovale-seminovos_app_dados`). Cada chamada abre uma conexão curta; o modo
WAL deixa leituras e escritas de várias threads conviverem.

Tabelas do núcleo: clientes, negociacoes, negociacoes_historico, eventos, guardrails. Uma etapa que
precise de tabela própria cria a sua com o prefixo do módulo (ex.:
`catalogo_documentos`) usando `garantir_tabelas(sql)` no próprio
app/servicos/<etapa>/ — nunca altere as tabelas do núcleo.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading

_trava = threading.Lock()
_caminho_forcado: str | None = None
_inicializados: set[str] = set()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS clientes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT,
    cpf TEXT UNIQUE,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS negociacoes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    cliente_id INTEGER REFERENCES clientes(id),
    etapa_atual TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'aberto',
    status_detalhe TEXT,
    dados TEXT NOT NULL DEFAULT '{}',
    criada_em TEXT NOT NULL DEFAULT (datetime('now')),
    atualizada_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    pagina TEXT,
    tipo TEXT NOT NULL,
    sessao TEXT,
    negociacao TEXT,
    modelo TEXT,
    tokens_entrada INTEGER,
    tokens_saida INTEGER,
    latencia_ms INTEGER,
    dados TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS eventos_pagina ON eventos(pagina, id);
CREATE INDEX IF NOT EXISTS eventos_sessao ON eventos(sessao);
CREATE TABLE IF NOT EXISTS negociacoes_historico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negociacao_id TEXT NOT NULL,
    quando TEXT NOT NULL DEFAULT (datetime('now')),
    etapa TEXT,
    status TEXT,
    detalhe TEXT,
    origem TEXT
);
CREATE INDEX IF NOT EXISTS negociacoes_historico_neg ON negociacoes_historico(negociacao_id, id);
CREATE TABLE IF NOT EXISTS guardrails (
    pagina TEXT NOT NULL,
    controle TEXT NOT NULL,
    ativo INTEGER NOT NULL DEFAULT 0,
    atualizado_em TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (pagina, controle)
);
"""


def caminho() -> str:
    return _caminho_forcado or os.environ.get("AUTOVALE_DB", "/dados/autovale.sqlite3")


def usar(caminho_arquivo: str | None) -> None:
    """Troca o arquivo do banco (testes). None volta para AUTOVALE_DB."""
    global _caminho_forcado
    _caminho_forcado = caminho_arquivo


def _migrar(con: sqlite3.Connection) -> None:
    """Migrações simples para bancos criados por versões anteriores."""
    colunas = {r[1] for r in con.execute("PRAGMA table_info(negociacoes)")}
    if "status_detalhe" not in colunas:
        con.execute("ALTER TABLE negociacoes ADD COLUMN status_detalhe TEXT")
    con.execute("UPDATE negociacoes SET status = 'aberto' WHERE status = 'aberta'")


def _inicializar(con: sqlite3.Connection, arquivo: str) -> None:
    if arquivo in _inicializados:
        return
    with _trava:
        if arquivo in _inicializados:
            return
        con.executescript(ESQUEMA)
        _migrar(con)
        try:
            con.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        _inicializados.add(arquivo)


@contextlib.contextmanager
def conexao():
    """with banco.conexao() as con: con.execute(...)  — commit automático."""
    arquivo = caminho()
    pasta = os.path.dirname(arquivo)
    if pasta:
        os.makedirs(pasta, exist_ok=True)
    con = sqlite3.connect(arquivo, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        _inicializar(con, arquivo)
        yield con
        con.commit()
    finally:
        con.close()


def garantir_tabelas(sql: str) -> None:
    """Para tabelas próprias de uma etapa (CREATE TABLE IF NOT EXISTS <etapa>_...)."""
    with conexao() as con:
        con.executescript(sql)


def linha_para_dict(linha: sqlite3.Row | None, campos_json: tuple[str, ...] = ("dados",)) -> dict | None:
    if linha is None:
        return None
    d = dict(linha)
    for campo in campos_json:
        if campo in d and isinstance(d[campo], str):
            try:
                d[campo] = json.loads(d[campo])
            except json.JSONDecodeError:
                pass
    return d
