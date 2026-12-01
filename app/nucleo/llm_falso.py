"""LLM falso para testes (sem Ollama, sem rede).

    from app.nucleo.llm_falso import LLMFalso

    with LLMFalso(chat=["Olá!"], json=[{"nome": "Ana Teste"}],
                  ferramentas=[("consultar_fipe", {"marca": "Fiat", "modelo": "Argo", "ano": 2020})],
                  guarda=["unsafe\\nS1"]) as llm:
        ... chama o código da etapa ...
        assert llm.chamadas[0]["operacao"] == "chat"

Cada fila é consumida na ordem; quando acaba, vale o padrão (chat "ok",
json {}, ferramentas sem tool_call, guarda "safe"). Um item da fila também
pode ser uma função `f(payload) -> valor`, para respostas que dependem do prompt.
Embeddings são determinísticos (bag-of-words com hash), então textos com
palavras em comum ficam próximos — suficiente para testar recuperação em RAG.
`LLMFalso(offline=True)` simula o Ollama fora do ar (toda chamada devolve None).
"""
from __future__ import annotations

import hashlib
import json
import math
import re

from .. import ollama_client


def vetor_falso(texto: str, dimensoes: int = 64) -> list[float]:
    v = [0.0] * dimensoes
    for palavra in re.findall(r"\w+", str(texto).lower()):
        h = int(hashlib.md5(palavra.encode()).hexdigest(), 16)
        v[h % dimensoes] += 1.0
    norma = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norma for x in v]


class LLMFalso:
    def __init__(self, chat=None, json=None, ferramentas=None, guarda=None,  # noqa: A002
                 offline: bool = False, dimensoes: int = 64):
        self.filas = {"chat": list(chat or []), "json": list(json or []),
                      "ferramentas": list(ferramentas or []), "guarda": list(guarda or [])}
        self.offline = offline
        self.dimensoes = dimensoes
        self.chamadas: list[dict] = []
        self._salvos = None

    # ----------------------------------------------------------- instalação --
    def instalar(self):
        self._salvos = (ollama_client._transporte, ollama_client._post_chat)
        ollama_client._transporte = self._responder
        ollama_client._post_chat = ollama_client._POST_CHAT_REAL
        return self

    def remover(self):
        if self._salvos:
            ollama_client._transporte, ollama_client._post_chat = self._salvos
            self._salvos = None

    __enter__ = instalar

    def __exit__(self, *exc):
        self.remover()

    # -------------------------------------------------------------- respostas --
    def _proximo(self, fila: str, payload: dict, padrao):
        itens = self.filas[fila]
        item = itens.pop(0) if itens else padrao
        return item(payload) if callable(item) else item

    def _responder(self, caminho: str, payload: dict) -> dict | None:
        msgs = payload.get("messages") or []
        if caminho == "/api/embed":
            operacao = "embed"
        elif payload.get("model") == ollama_client.OLLAMA_GUARD_MODEL:
            operacao = "guarda"
        elif payload.get("format"):
            operacao = "json"
        elif payload.get("tools"):
            operacao = "ferramentas"
        else:
            operacao = "chat"
        self.chamadas.append({"operacao": operacao, "caminho": caminho, "payload": payload,
                              "ultima_mensagem": (msgs[-1]["content"] if msgs else payload.get("input"))})
        if self.offline:
            ollama_client.ultimo_erro = "LLMFalso offline"
            return None
        extra = {"prompt_eval_count": 10, "eval_count": 5}
        if operacao == "embed":
            return {"embeddings": [vetor_falso(t, self.dimensoes) for t in payload["input"]], **extra}
        if operacao == "guarda":
            return {"message": {"role": "assistant", "content": self._proximo("guarda", payload, "safe")}, **extra}
        if operacao == "json":
            valor = self._proximo("json", payload, {})
            conteudo = valor if isinstance(valor, str) else json.dumps(valor, ensure_ascii=False)
            return {"message": {"role": "assistant", "content": conteudo}, **extra}
        if operacao == "ferramentas":
            valor = self._proximo("ferramentas", payload, "")
            if isinstance(valor, dict) and "role" in valor:
                return {"message": valor, **extra}
            if isinstance(valor, tuple):
                valor = [valor]
            if isinstance(valor, list):
                chamadas = [{"function": {"name": n, "arguments": a}} for n, a in valor]
                return {"message": {"role": "assistant", "content": "", "tool_calls": chamadas}, **extra}
            return {"message": {"role": "assistant", "content": str(valor)}, **extra}
        return {"message": {"role": "assistant", "content": self._proximo("chat", payload, "ok")}, **extra}
