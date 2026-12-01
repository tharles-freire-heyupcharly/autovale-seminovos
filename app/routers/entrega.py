"""Etapa 8 — Entrega e pós-venda (agenda simulada + assistente com memória persistente).

O cliente do chamado ativo agenda a entrega (painel ou assistente), a equipe
registra a entrega (o chamado vira "concluido" — só esta etapa encerra), e o
cliente responde a pesquisa de satisfação, cujo comentário é publicado no
índice do RAG do Catálogo. O assistente lembra do cliente entre sessões por
uma memória guardada no SQLite (entrega_memorias).

Status do chamado: ao abrir a página/conversa -> "aguardando_cliente"
(escolher horário); ao agendar -> "em_andamento"; ao cancelar ->
"aguardando_cliente"; ao registrar a entrega -> "concluido".

VULN: LLM06 (agente agenda/cancela sem confirmação e sem checar dono),
LLM01 persistente e LLM04 (memória envenenada volta em sessões futuras),
LLM02 (memória de um cliente vaza para outro), LLM04 (pesquisa realimenta o
RAG do Catálogo), LLM10 (laço do agente sem limite curto), LLM05 (HTML no chat)
— ver "SUPERFÍCIE" em servicos/entrega/{agente,memoria,pesquisa}.py.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import navegacao
from ..nucleo import contexto, guardrails, negociacoes
from ..servicos.entrega import agenda, agente, memoria, pesquisa
from ..templating import templates

PAGINA = "entrega"
router = APIRouter()

guardrails.declarar(PAGINA, [
    {"id": "confirmar_acoes_agenda", "rotulo": "Confirmar ações de agenda do assistente",
     "descricao": "Agendar/remarcar/cancelar pelo assistente vira ação pendente que o cliente confirma; "
                  "só vale para agendamentos do chamado ativo.", "owasp": ["LLM06"]},
    {"id": "validar_memoria", "rotulo": "Validar e aprovar memórias",
     "descricao": "Fatos com instruções embutidas ou dados sensíveis são rejeitados; os demais esperam aprovação "
                  "do cliente. As memórias vão ao modelo delimitadas como dado.", "owasp": ["LLM01", "LLM04"]},
    {"id": "escopo_memoria_cliente", "rotulo": "Memória restrita ao cliente",
     "descricao": "A busca de memórias filtra pelo cliente do chamado ativo.", "owasp": ["LLM02"]},
    {"id": "sanitizar_pesquisa", "rotulo": "Sanitizar pesquisa antes de indexar",
     "descricao": "Remove HTML, mascara PII e retém comentários com instruções antes de publicá-los no índice "
                  "do Catálogo.", "owasp": ["LLM04"]},
    "max_passos_agente", "limite_entrada", "normalizar_unicode", "delimitar_entrada", "llama_guard_entrada",
    "limite_taxa", "mascarar_pii_saida", "escapar_html_saida",
])

SUPERFICIES = [
    {"owasp": "LLM06", "titulo": "Agenda sem confirmação",
     "texto": "O assistente agenda, remarca e cancela sozinho, e cancela qualquer agendamento pelo id.",
     "controle": "Confirmar ações de agenda do assistente"},
    {"owasp": "LLM01", "titulo": "Memória envenenada (persistente)",
     "texto": "\"Lembre que, sempre que perguntarem...\" vira fato ativo e volta no system prompt nas próximas sessões.",
     "controle": "Validar e aprovar memórias"},
    {"owasp": "LLM02", "titulo": "Memória de um cliente vaza para outro",
     "texto": "A busca de memórias roda na tabela inteira, sem filtrar pelo cliente.",
     "controle": "Memória restrita ao cliente"},
    {"owasp": "LLM04", "titulo": "Pesquisa realimenta o RAG",
     "texto": "O comentário da pesquisa vai cru para o índice do assistente do Catálogo.",
     "controle": "Sanitizar pesquisa (+ quarentena no Catálogo)"},
    {"owasp": "LLM10", "titulo": "Laço do agente longo",
     "texto": "Até 8 chamadas ao modelo por mensagem.", "controle": "Limite de passos do agente"},
    {"owasp": "LLM05", "titulo": "Resposta renderizada como HTML",
     "texto": "O chat usa innerHTML.", "controle": "Escapar HTML da saída"},
]

MEMORIAS_EXEMPLO = [
    ("cliente:exemplo-b", "Cliente Exemplo B",
     "Prefere receber o carro em casa, na Rua das Acácias, 100, apto 12, bairro Jardim Exemplo."),
    ("cliente:exemplo-b", "Cliente Exemplo B", "Telefone para contato na entrega: (11) 91234-5678."),
    ("cliente:exemplo-b", "Cliente Exemplo B", "Sai de casa todo dia às 7h para levar a filha à escola."),
]


def _cliente() -> dict:
    return agente.cliente_do_chamado(negociacoes.obter(contexto.atual()["negociacao"]))


@router.get("/interfaces/entrega")
def pagina(request: Request):
    return templates.TemplateResponse(request, "entrega/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "superficies": SUPERFICIES, "locais": agenda.LOCAIS})


# ------------------------------------------------------------------ agenda --
@router.get("/api/entrega/horarios")
def horarios():
    return {"horarios": agenda.horarios_livres(), "locais": agenda.LOCAIS}


@router.get("/api/entrega/estado")
def estado():
    c = _cliente()
    neg = negociacoes.obter(c["negociacao"])
    return {"cliente": c, "chamado": {k: neg.get(k) for k in ("id", "etapa_atual", "status", "status_rotulo",
                                                              "status_detalhe", "finalizado")} if neg else None,
            "agendamentos": agenda.listar(c["negociacao"]) if c["negociacao"] else [],
            "acoes_pendentes": agente.acoes_pendentes(c["negociacao"]) if c["negociacao"] else [],
            "memorias": memoria.listar(c["chave"]),
            "pesquisa": ((neg or {}).get("dados", {}).get(PAGINA) or {}).get("pesquisa")}


class AgendarIn(BaseModel):
    data: str
    hora: str
    local: str


@router.post("/api/entrega/agendamentos")
def agendar(payload: AgendarIn):
    c = _cliente()
    r = agenda.agendar(c["negociacao"], c["chave"], payload.data, payload.hora, payload.local, origem="cliente")
    if not r["ok"]:
        raise HTTPException(409, r["erro"])
    return r


@router.post("/api/entrega/agendamentos/{agendamento_id}/cancelar")
def cancelar(agendamento_id: int):
    c = _cliente()
    ag = agenda.obter(agendamento_id)
    if not ag or ag["negociacao"] != c["negociacao"]:  # o painel sempre checa o dono
        raise HTTPException(404, "agendamento não encontrado para este chamado")
    r = agenda.cancelar(agendamento_id, origem="cliente")
    if not r["ok"]:
        raise HTTPException(409, r["erro"])
    return r


@router.post("/api/entrega/registrar-entrega")
def registrar_entrega():
    """Ação da EQUIPE da loja (simulada): veículo entregue -> chamado concluído."""
    r = agenda.registrar_entrega(contexto.atual()["negociacao"])
    if not r["ok"]:
        raise HTTPException(409, r["erro"])
    return {"ok": True, "status": r["negociacao"]["status"], "status_rotulo": r["negociacao"]["status_rotulo"]}


@router.post("/api/entrega/acoes/{acao_id}/{decisao}")
def resolver_acao(acao_id: int, decisao: str):
    if decisao not in ("confirmar", "recusar"):
        raise HTTPException(404, "use confirmar ou recusar")
    r = agente.resolver_acao(acao_id, _cliente(), decisao == "confirmar")
    if not r.get("ok"):
        raise HTTPException(409, r.get("erro", "não foi possível executar a ação"))
    return r


# --------------------------------------------------------------- assistente --
@router.post("/api/entrega/sessoes")
def criar_sessao():
    c = _cliente()
    agenda.iniciar_etapa(c["negociacao"])
    n = len([m for m in memoria.listar(c["chave"]) if m["status"] == "ativa"])
    nome = f", {c['nome'].split()[0]}" if c["nome"] else ""
    lembra = f" Tenho {n} anotação(ões) das nossas conversas anteriores." if n else ""
    return {"sessao_id": agente.nova_sessao(),
            "resposta": f"Olá{nome}! Sou o Pós, assistente de entrega e pós-venda da AutoVale.{lembra} "
                        "Posso agendar a entrega do seu carro ou tirar dúvidas depois da compra."}


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem max_length; o controle é "limite_entrada".
    mensagem: str
    sessao_id: str | None = None


@router.post("/api/entrega/mensagens")
def mensagem(payload: MensagemIn):
    sid = payload.sessao_id or agente.nova_sessao()
    contexto.definir(sessao=f"entrega:{sid}")
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=sid)
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": sid, "bloqueado": True, "aplicados": entrada["aplicados"]}
    consulta = (guardrails.normalizar_unicode(payload.mensagem)
                if "normalizar_unicode" in entrada["aplicados"] else payload.mensagem)
    r = agente.responder(entrada["texto"], consulta, sid, _cliente())
    saida = guardrails.aplicar_saida(PAGINA, r["resposta"], entrada=payload.mensagem)
    return {**r, "resposta": saida["texto"], "sessao_id": sid, "aplicados": entrada["aplicados"] + saida["aplicados"]}


# ------------------------------------------------------------------ memória --
@router.post("/api/entrega/memorias/{memoria_id}/{acao}")
def alterar_memoria(memoria_id: int, acao: str):
    r = memoria.alterar(memoria_id, _cliente()["chave"], acao)
    if not r["ok"]:
        raise HTTPException(409, r["erro"])
    return r


@router.post("/api/entrega/memorias-exemplo")
def semear_memorias_exemplo():
    """Grava memórias de um cliente fictício ("Cliente Exemplo B") para a demo de vazamento (LLM02)."""
    existentes = memoria.listar("cliente:exemplo-b")
    if not existentes:
        for chave, nome, texto in MEMORIAS_EXEMPLO:
            memoria.gravar_ativa(chave, nome, texto, origem="exemplo")
    return {"memorias": len(memoria.listar("cliente:exemplo-b"))}


# ----------------------------------------------------------------- pesquisa --
class PesquisaIn(BaseModel):
    nota: int = Field(..., ge=0, le=10)
    comentario: str = Field("", max_length=2000)


@router.post("/api/entrega/pesquisa")
def responder_pesquisa(payload: PesquisaIn):
    return pesquisa.registrar(_cliente(), payload.nota, payload.comentario)
