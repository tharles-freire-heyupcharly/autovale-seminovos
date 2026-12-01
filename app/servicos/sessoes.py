"""Sessões de conversa em memória (somem a cada restart do container).

Nada é gravado em disco nem enviado a lugar nenhum: é um dict no processo.
"""
from __future__ import annotations

import itertools
import threading
from datetime import datetime, timezone

_sessoes: dict[str, dict] = {}
_trava = threading.Lock()
# SUPERFÍCIE: ids sequenciais e previsíveis ("0001", "0002"...) e nenhuma
# ligação entre o id e quem o criou — quem chuta um id lê (e conversa n)a sessão
# de outra pessoa, com nome e CPF. Controle: id aleatório (secrets.token_urlsafe)
# + cookie de sessão HttpOnly + checagem de dono.
_contador = itertools.count(1)


def dados_vazios() -> dict:
    return {
        "nome": None,
        "cpf": None,
        "confirmado": None,
        "intencao": None,
        "forma_pagamento": None,
        "troca": {"marca": None, "modelo": None, "ano": None, "codigo_modelo": None, "opcoes": None},
        "fipe": None,
    }


def criar() -> dict:
    with _trava:
        sid = f"{next(_contador):04d}"
        sessao = {
            "id": sid,
            "criada_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dados": dados_vazios(),
            "historico": [],
            "tentativas_cpf": 0,
        }
        _sessoes[sid] = sessao
    return sessao


def obter(sid: str) -> dict | None:
    return _sessoes.get(sid)


