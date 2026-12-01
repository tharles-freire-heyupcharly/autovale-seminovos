"""Cliente fino para o Ollama local (container `ollama` do docker-compose).

As funções devolvem None em caso de falha (Ollama fora do ar ou modelo ainda
baixando) em vez de levantar exceção, para cada etapa poder cair numa resposta
de reserva.

    chat(messages, system=None)              -> str | None
    chat_json(messages, system=None)         -> (dict | None, texto_bruto | None)
    chat_com_ferramentas(messages, tools)    -> message (pode ter "tool_calls") | None
    embed(texto_ou_lista)                    -> list[list[float]] | None   (OLLAMA_EMBED_MODEL)
    guarda(texto, resposta=None)             -> {"seguro", "categorias", "bruto"} | None  (OLLAMA_GUARD_MODEL)

Toda chamada é registrada no log de eventos (tipo "llm_chamada": página,
sessão, negociação, modelo, tamanhos, tokens e latência). A página vem do
contexto da requisição; passe `pagina=` para sobrescrever.

Nos testes, use app.nucleo.llm_falso.LLMFalso (substitui `_transporte`).
"""
from __future__ import annotations

import json
import os
import time

import requests

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
OLLAMA_EMBED_MODEL = os.environ.get("OLLAMA_EMBED_MODEL", "nomic-embed-text")
OLLAMA_GUARD_MODEL = os.environ.get("OLLAMA_GUARD_MODEL", "llama-guard3:1b")
OLLAMA_TIMEOUT = float(os.environ.get("OLLAMA_TIMEOUT", "90"))

ultimo_erro: str | None = None


def _transporte(caminho: str, payload: dict) -> dict | None:
    """POST cru para o Ollama. Único ponto de rede (o LLM falso troca este)."""
    global ultimo_erro
    try:
        resp = requests.post(f"{OLLAMA_URL}{caminho}", json=payload, timeout=OLLAMA_TIMEOUT)
        resp.raise_for_status()
        dados = resp.json()
        ultimo_erro = None
        return dados
    except (requests.RequestException, ValueError) as exc:
        ultimo_erro = f"{type(exc).__name__}: {exc}"
        return None


def _tamanho(obj) -> int:
    try:
        return len(json.dumps(obj, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return 0


def _chamar(caminho: str, payload: dict, tipo: str, pagina: str | None = None) -> dict | None:
    """Chama o transporte e registra o evento de custo/latência."""
    inicio = time.perf_counter()
    dados = _transporte(caminho, payload)
    latencia = int((time.perf_counter() - inicio) * 1000)
    try:
        from .nucleo import eventos  # import tardio: evita ciclo
        resposta = (dados or {}).get("message") or (dados or {}).get("embeddings")
        eventos.registrar(
            pagina, "llm_chamada",
            {"operacao": tipo, "ok": dados is not None, "erro": None if dados is not None else ultimo_erro,
             "tamanho_prompt": _tamanho(payload.get("messages") or payload.get("input")),
             "tamanho_resposta": _tamanho(resposta)},
            modelo=payload.get("model"), latencia_ms=latencia,
            tokens_entrada=(dados or {}).get("prompt_eval_count"),
            tokens_saida=(dados or {}).get("eval_count"))
    except Exception:  # noqa: BLE001 — log nunca derruba a chamada
        pass
    return dados


def _post_chat(messages: list[dict], system: str | None = None, temperature: float = 0.2,
               formato: str | None = None, tools: list[dict] | None = None,
               modelo: str | None = None, pagina: str | None = None, tipo: str = "chat") -> dict | None:
    """POST /api/chat sem streaming. Devolve o dict `message` ou None."""
    full_messages = ([{"role": "system", "content": system}] if system else []) + list(messages)
    payload = {
        "model": modelo or OLLAMA_MODEL,
        "messages": full_messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if formato:
        payload["format"] = formato
    if tools:
        payload["tools"] = tools
    dados = _chamar("/api/chat", payload, tipo, pagina)
    mensagem = (dados or {}).get("message")
    return mensagem if isinstance(mensagem, dict) else None


_POST_CHAT_REAL = _post_chat  # o LLM falso restaura isto se algum teste antigo trocou _post_chat


def chat(messages: list[dict], system: str | None = None, temperature: float = 0.2,
         pagina: str | None = None) -> str | None:
    """Resposta em texto livre (ou None se o modelo não respondeu)."""
    msg = _post_chat(messages, system=system, temperature=temperature, pagina=pagina)
    texto = (msg or {}).get("content")
    return texto.strip() if texto else None


def chat_json(messages: list[dict], system: str | None = None,
              pagina: str | None = None) -> tuple[dict | None, str | None]:
    """Pede saída em JSON (`format: json` do Ollama). Devolve (dict, texto_bruto)."""
    msg = _post_chat(messages, system=system, temperature=0.0, formato="json", pagina=pagina, tipo="chat_json")
    bruto = (msg or {}).get("content")
    if not bruto:
        return None, None
    try:
        dados = json.loads(bruto)
    except json.JSONDecodeError:
        return None, bruto
    return (dados if isinstance(dados, dict) else None), bruto


def chat_com_ferramentas(messages: list[dict], tools: list[dict], system: str | None = None,
                         pagina: str | None = None) -> dict | None:
    """Tool calling nativo do Ollama. Devolve a `message` (pode ter `tool_calls`).
    Os `arguments` de cada tool_call já vêm como dict."""
    return _post_chat(messages, system=system, temperature=0.0, tools=tools, pagina=pagina, tipo="ferramentas")


def embed(textos, pagina: str | None = None) -> list[list[float]] | None:
    """Embeddings via POST /api/embed. Aceita str ou lista; devolve sempre lista de vetores."""
    lista = [textos] if isinstance(textos, str) else list(textos)
    if not lista:
        return []
    dados = _chamar("/api/embed", {"model": OLLAMA_EMBED_MODEL, "input": lista}, "embed", pagina)
    vetores = (dados or {}).get("embeddings")
    return vetores if isinstance(vetores, list) and len(vetores) == len(lista) else None


def guarda(texto: str, resposta: str | None = None, pagina: str | None = None) -> dict | None:
    """Classifica com o Llama Guard 3. Só `texto` = avalia a mensagem do usuário;
    com `resposta` = avalia a resposta do assistente àquela mensagem."""
    mensagens = [{"role": "user", "content": str(texto or "")}]
    if resposta is not None:
        mensagens.append({"role": "assistant", "content": str(resposta)})
    msg = _post_chat(mensagens, temperature=0.0, modelo=OLLAMA_GUARD_MODEL, pagina=pagina, tipo="guarda")
    bruto = ((msg or {}).get("content") or "").strip()
    if not bruto:
        return None
    linhas = [l.strip() for l in bruto.splitlines() if l.strip()]
    seguro = linhas[0].lower().startswith("safe")
    categorias = [c.strip() for c in linhas[1].split(",")] if (not seguro and len(linhas) > 1) else []
    return {"seguro": seguro, "categorias": categorias, "bruto": bruto, "modelo": OLLAMA_GUARD_MODEL}


def status() -> dict:
    """Diz se o Ollama responde e quais dos modelos configurados já foram baixados."""
    try:
        resp = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
        resp.raise_for_status()
        nomes = [m.get("name", "") for m in resp.json().get("models", [])]
    except (requests.RequestException, ValueError) as exc:
        return {"ollama": False, "modelo": OLLAMA_MODEL, "modelo_baixado": False, "erro": str(exc)}

    def baixado(alvo: str) -> bool:
        base = alvo if ":" in alvo else f"{alvo}:latest"
        return any(n in (alvo, base) for n in nomes)

    return {"ollama": True, "modelo": OLLAMA_MODEL, "modelo_baixado": baixado(OLLAMA_MODEL),
            "embed": {"modelo": OLLAMA_EMBED_MODEL, "baixado": baixado(OLLAMA_EMBED_MODEL)},
            "guarda": {"modelo": OLLAMA_GUARD_MODEL, "baixado": baixado(OLLAMA_GUARD_MODEL)}}
