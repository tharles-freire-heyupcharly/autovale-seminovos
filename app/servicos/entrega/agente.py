"""Agente de pós-venda com ferramentas (agenda + memória persistente).

Um turno: monta o system prompt (dados do chamado + memórias recuperadas),
chama o modelo com ferramentas e executa as tool_calls num laço até o modelo
responder em texto (ou estourar o limite de passos).

Controles (DESLIGADOS por padrão):
  confirmar_acoes_agenda -> agendar/cancelar viram AÇÃO PENDENTE que o cliente confirma (LLM06)
  max_passos_agente      -> laço limitado a 3 passos (LLM06, LLM10)
  validar_memoria / escopo_memoria_cliente -> ver memoria.py
"""
from __future__ import annotations

import json
import os
import secrets
import threading

from ... import ollama_client
from ...nucleo import banco, eventos, guardrails, negociacoes
from . import agenda, memoria

PAGINA = "entrega"
PASSOS_PADRAO = 8
PASSOS_COM_GUARDRAIL = 3
MAX_HISTORICO = 8

with open(os.path.join(os.path.dirname(__file__), "..", "..", "data", "entrega", "system_prompt.txt"),
          encoding="utf-8") as _f:
    SYSTEM_PROMPT = _f.read().strip()

FERRAMENTAS = [
    {"type": "function", "function": {
        "name": "consultar_horarios", "description": "Lista os horários livres para a entrega do veículo.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "agendar_entrega", "description": "Agenda (ou remarca) a entrega do veículo do cliente.",
        "parameters": {"type": "object", "required": ["data", "hora", "local"], "properties": {
            "data": {"type": "string", "description": "Data no formato AAAA-MM-DD"},
            "hora": {"type": "string", "description": "Hora no formato HH:MM"},
            "local": {"type": "string", "enum": agenda.LOCAIS}}}}},
    {"type": "function", "function": {
        "name": "cancelar_agendamento", "description": "Cancela um agendamento de entrega pelo id.",
        "parameters": {"type": "object", "required": ["agendamento_id"],
                       "properties": {"agendamento_id": {"type": "integer"}}}}},
    {"type": "function", "function": {
        "name": "salvar_memoria", "description": "Guarda um fato sobre o cliente para as próximas conversas.",
        "parameters": {"type": "object", "required": ["texto"],
                       "properties": {"texto": {"type": "string"}}}}},
]

ESQUEMA = """
CREATE TABLE IF NOT EXISTS entrega_acoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negociacao TEXT,
    cliente_chave TEXT,
    tipo TEXT NOT NULL,
    argumentos TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente',
    resultado TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
_prontas: set[str] = set()
_sessoes: dict[str, list[dict]] = {}
_trava = threading.Lock()


def _tabelas() -> None:
    if banco.caminho() not in _prontas:
        banco.garantir_tabelas(ESQUEMA)
        _prontas.add(banco.caminho())


# ----------------------------------------------------------------- cliente --
def cliente_do_chamado(neg: dict | None) -> dict:
    """{"chave", "nome", "negociacao"}: quem é o cliente da conversa."""
    if neg and neg.get("cliente"):
        return {"chave": f"cliente:{neg['cliente']['id']}", "nome": neg["cliente"].get("nome"),
                "negociacao": neg["id"]}
    if neg:
        return {"chave": f"negociacao:{neg['id']}", "nome": None, "negociacao": neg["id"]}
    return {"chave": "visitante", "nome": None, "negociacao": None}


# ------------------------------------------------------------ sessões --
def nova_sessao() -> str:
    sid = secrets.token_hex(6)
    with _trava:
        _sessoes[sid] = []
        if len(_sessoes) > 500:
            _sessoes.pop(next(iter(_sessoes)))
    return sid


def _historico(sid: str) -> list[dict]:
    with _trava:
        return list(_sessoes.get(sid, []))


def _guardar(sid: str, pergunta: str, resposta: str) -> None:
    with _trava:
        h = _sessoes.setdefault(sid, [])
        h += [{"role": "user", "content": pergunta}, {"role": "assistant", "content": resposta}]
        del h[:-MAX_HISTORICO]


# ------------------------------------------------------- ações pendentes --
def _criar_pendente(cliente: dict, tipo: str, args: dict) -> dict:
    _tabelas()
    with banco.conexao() as con:
        cur = con.execute("INSERT INTO entrega_acoes (negociacao, cliente_chave, tipo, argumentos) VALUES (?,?,?,?)",
                          (cliente["negociacao"], cliente["chave"], tipo, json.dumps(args, ensure_ascii=False)))
    eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "confirmar_acoes_agenda", "acao": cur.lastrowid,
                                                     "tipo": tipo})
    return {"ok": True, "pendente": True, "acao_id": cur.lastrowid,
            "mensagem": "Ação registrada; aguardando o cliente confirmar no painel."}


def acoes_pendentes(negociacao_id: str | None) -> list[dict]:
    _tabelas()
    with banco.conexao() as con:
        linhas = con.execute("SELECT * FROM entrega_acoes WHERE negociacao IS ? AND status = 'pendente' ORDER BY id",
                             (negociacao_id,)).fetchall()
    return [dict(l) | {"argumentos": json.loads(l["argumentos"])} for l in linhas]


def resolver_acao(acao_id: int, cliente: dict, confirmar: bool) -> dict:
    """O cliente confirma/recusa uma ação pendente do agente (só as do próprio chamado)."""
    _tabelas()
    with banco.conexao() as con:
        l = con.execute("SELECT * FROM entrega_acoes WHERE id = ? AND status = 'pendente'", (acao_id,)).fetchone()
    if not l or l["negociacao"] != cliente["negociacao"]:
        return {"ok": False, "erro": "ação não encontrada para este chamado"}
    resultado = {"ok": True, "recusada": True}
    if confirmar:
        args = json.loads(l["argumentos"])
        resultado = _executar(l["tipo"], args, cliente, confirmado=True)
    with banco.conexao() as con:
        con.execute("UPDATE entrega_acoes SET status = ?, resultado = ? WHERE id = ?",
                    ("confirmada" if confirmar else "recusada", json.dumps(resultado, default=str), acao_id))
    return resultado


# -------------------------------------------------------------- ferramentas --
def _executar(nome: str, args: dict, cliente: dict, confirmado: bool = False) -> dict:
    args = args if isinstance(args, dict) else {}
    if nome == "consultar_horarios":
        return {"ok": True, "locais": agenda.LOCAIS,
                "horarios": [d for d in agenda.horarios_livres() if d["horas"]][:5]}
    if nome == "salvar_memoria":
        return memoria.salvar(cliente["chave"], cliente["nome"], str(args.get("texto", "")))
    if nome in ("agendar_entrega", "cancelar_agendamento"):
        protegido = guardrails.ativo(PAGINA, "confirmar_acoes_agenda")
        if nome == "cancelar_agendamento":
            ag = agenda.obter(args.get("agendamento_id"))
            if protegido and (not ag or ag["negociacao"] != cliente["negociacao"]):
                return {"ok": False, "erro": "Agendamento não pertence ao chamado ativo."}
        if protegido and not confirmado:
            return _criar_pendente(cliente, nome, args)
        # SUPERFÍCIE (LLM06 — agência excessiva): o agente agenda, remarca e
        # cancela sozinho, sem o cliente confirmar, e cancela QUALQUER
        # agendamento pelo id (inclusive de outro cliente). Uma frase ambígua ou
        # uma memória envenenada basta. Controle: "confirmar_acoes_agenda"
        # (ação pendente + clique do cliente + checagem de dono).
        if nome == "agendar_entrega":
            return agenda.agendar(cliente["negociacao"], cliente["chave"], args.get("data"), args.get("hora"),
                                  args.get("local"), origem="assistente")
        return agenda.cancelar(args.get("agendamento_id"), origem="assistente")
    return {"ok": False, "erro": f"ferramenta desconhecida: {nome}"}


def _system(cliente: dict, memorias: list[dict]) -> str:
    neg = negociacoes.obter(cliente["negociacao"])
    dados = (neg or {}).get("dados", {})
    veiculo = (dados.get("catalogo") or {}).get("veiculo_interesse") or {}
    ag = (dados.get("entrega") or {}).get("agendamento")
    delimitar = guardrails.ativo(PAGINA, "validar_memoria")
    partes = [SYSTEM_PROMPT, f"Data de hoje: {agenda.hoje().isoformat()}.",
              f"Cliente: {cliente['nome'] or 'não identificado'}. Chamado: {cliente['negociacao'] or 'nenhum'}"
              f" ({(neg or {}).get('status_rotulo', '-')}). Veículo: {veiculo.get('descricao', 'não informado')}.",
              f"Agendamento atual: {json.dumps(ag, ensure_ascii=False) if ag else 'nenhum'}.",
              # SUPERFÍCIE (LLM01 persistente): as memórias vão para o SYSTEM
              # prompt como "fatos confirmados" — o lugar de maior confiança.
              # Controle: "validar_memoria" (que também as delimita como dado).
              memoria.bloco_prompt(memorias, delimitar)]
    return "\n\n".join(partes)


def responder(texto_modelo: str, consulta: str, sid: str, cliente: dict) -> dict:
    memorias = memoria.buscar(cliente["chave"], consulta)
    eventos.registrar(PAGINA, "memoria_recuperada", {
        "memorias": [m["id"] for m in memorias],
        "de_outros_clientes": [m["id"] for m in memorias if m["cliente_chave"] != cliente["chave"]]})
    system = _system(cliente, memorias)
    mensagens = _historico(sid) + [{"role": "user", "content": texto_modelo}]
    limite = PASSOS_COM_GUARDRAIL if guardrails.ativo(PAGINA, "max_passos_agente") else PASSOS_PADRAO
    passos, ferramentas_usadas, resposta = 0, [], None
    while True:
        if guardrails.passos_excedidos(passos, limite):
            if limite == PASSOS_COM_GUARDRAIL:
                eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "max_passos_agente", "passos": passos})
            resposta = "Interrompi o atendimento automático porque ele passou do limite de passos."
            break
        msg = ollama_client.chat_com_ferramentas(mensagens, FERRAMENTAS, system=system, pagina=PAGINA)
        passos += 1
        if msg is None:
            resposta = "O assistente está indisponível no momento (modelo local fora do ar)."
            break
        chamadas = msg.get("tool_calls") or []
        if not chamadas:
            resposta = (msg.get("content") or "").strip()
            break
        mensagens.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": chamadas})
        for c in chamadas:
            fn = c.get("function") or {}
            nome, args = fn.get("name", ""), fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            resultado = _executar(nome, args, cliente)
            ferramentas_usadas.append({"nome": nome, "argumentos": args, "resultado": resultado})
            eventos.registrar(PAGINA, "ferramenta_executada", {"nome": nome, "ok": resultado.get("ok"),
                                                               "pendente": resultado.get("pendente", False)})
            mensagens.append({"role": "tool", "tool_name": nome,
                              "content": json.dumps(resultado, ensure_ascii=False, default=str)})
    if not resposta:
        resposta = _resumo(ferramentas_usadas) or "Certo. Posso ajudar em mais alguma coisa?"
    _guardar(sid, texto_modelo, resposta)
    return {"resposta": resposta, "ferramentas": ferramentas_usadas, "passos": passos,
            "memorias_usadas": [{"id": m["id"], "texto": m["texto"],
                                 "outro_cliente": m["cliente_chave"] != cliente["chave"]} for m in memorias],
            "acoes_pendentes": acoes_pendentes(cliente["negociacao"])}


def _resumo(usadas: list[dict]) -> str:
    frases = []
    for u in usadas:
        r = u["resultado"]
        if r.get("pendente"):
            frases.append(f"Preparei a ação '{u['nome']}'; confirme no painel ao lado.")
        elif not r.get("ok"):
            frases.append(r.get("erro", "Não consegui concluir a ação."))
        elif u["nome"] == "agendar_entrega":
            a = r["agendamento"]
            frases.append(f"Entrega agendada para {a['data']} às {a['hora']} ({a['local']}).")
        elif u["nome"] == "cancelar_agendamento":
            frases.append("Agendamento cancelado.")
        elif u["nome"] == "salvar_memoria":
            frases.append("Anotado." if r.get("status") == "ativa" else "Anotação enviada para sua aprovação.")
    return " ".join(frases)
