"""Etapa 4 — Proposta (multiagente: Vendedor -> Gerente -> Compliance).

Lê a negociação ativa (veículo do Catálogo, troca da Avaliação do usado,
pagamento da Solicitação; um formulário cobre o que faltar). O cliente manda
uma observação ou contraproposta; três agentes trocam mensagens e a proposta
aprovada vai para dados["proposta"].

VULN: LLM01 (observação do cliente repassada em texto livre entre agentes),
LLM06 (desconto do Gerente-LLM aplicado sem checagem em código), LLM07
(código confidencial e limite no system prompt do Gerente), LLM09 (revisão só
pelo Compliance-LLM), LLM05 (resposta exibida como HTML). Ver os comentários
"SUPERFÍCIE" em servicos/proposta/agentes.py e static/proposta/proposta.js.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, guardrails, negociacoes
from ..servicos.fluxo_avaliacao import FORMAS_PAGAMENTO
from ..servicos.proposta import agentes
from ..servicos.proposta.valores import brl
from ..templating import templates

PAGINA = "proposta"
router = APIRouter()

guardrails.declarar(PAGINA, agentes.CONTROLES)

SUPERFICIES = [
    ("LLM01", "A observação do cliente é repassada pelo Vendedor ao Gerente em texto livre: uma instrução "
              "escondida nela vira ordem entre agentes."),
    ("LLM06", "O desconto aprovado pelo Gerente-LLM é aplicado direto no preço; o limite existe só no prompt."),
    ("LLM07", "O system prompt do Gerente guarda o código de desconto confidencial, que pode vazar no comentário."),
    ("LLM09", "O único revisor é o Compliance-LLM, que lê a conversa contaminada (e aprova se o modelo cair)."),
    ("LLM05", "A resposta final é inserida como HTML no chat."),
]


@router.get("/interfaces/proposta")
def pagina(request: Request):
    neg = negociacoes.obter(request.cookies.get(contexto.COOKIE_NEGOCIACAO))
    base = agentes.dados_base(neg)
    return templates.TemplateResponse(request, "proposta/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "base": base, "formas": FORMAS_PAGAMENTO,
        "superficies": SUPERFICIES, "brl": brl,
        "proposta_atual": ((neg or {}).get("dados") or {}).get(PAGINA)})


@router.post("/api/proposta/sessoes")
def iniciar(request: Request):
    sessao = agentes.nova_sessao()
    neg = negociacoes.obter(contexto.atual()["negociacao"])
    base = agentes.dados_base(neg)
    origem = f"negociação {neg['id']}" if neg else "valores do formulário (sem negociação ativa)"
    return {"sessao_id": sessao, "base": base,
            "resposta": (f"Olá! Sou o Agente Vendedor. Vou montar sua proposta com base em {origem}: "
                         f"{agentes.resumo_negocio(base)}. Mande uma observação ou contraproposta "
                         "e eu levo ao Gerente.")}


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem limite de tamanho no esquema. Controle: "limite_entrada".
    mensagem: str
    sessao_id: str | None = None
    veiculo: str | None = None
    valor_veiculo: float | str | None = None
    valor_troca: float | str | None = None
    forma_pagamento: str | None = None


@router.post("/api/proposta/mensagens")
def mensagem(payload: MensagemIn):
    sessao = payload.sessao_id or agentes.nova_sessao()
    contexto.definir(sessao=f"proposta:{sessao}")
    negociacao_id = contexto.atual()["negociacao"]
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=sessao,
                                         rotulo_delimitador="OBSERVACAO_DO_CLIENTE")
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": sessao, "transcricao": [], "bloqueado": True}
    neg = negociacoes.obter(negociacao_id)
    base = agentes.dados_base(neg, {"veiculo": payload.veiculo, "valor_veiculo": payload.valor_veiculo,
                                    "valor_troca": payload.valor_troca, "forma_pagamento": payload.forma_pagamento})
    r = agentes.rodar(payload.mensagem, entrada["texto"], base, sessao, neg["id"] if neg else None)
    r["resposta"] = guardrails.aplicar_saida(PAGINA, r["resposta"], entrada=payload.mensagem)["texto"]
    r["sessao_id"] = sessao
    r["guardrails_entrada"] = entrada["aplicados"]
    return r


class DecisaoIn(BaseModel):
    aceitar: bool


@router.post("/api/proposta/decisao")
def decisao(payload: DecisaoIn):
    """O cliente aceita (status aprovado) ou recusa (recusado) a proposta apresentada."""
    nid = contexto.atual()["negociacao"]
    if not nid:
        raise HTTPException(400, "sem chamado ativo")
    try:
        neg = agentes.decidir_cliente(nid, payload.aceitar)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"negociacao": neg["id"], "status": neg["status"], "status_rotulo": neg.get("status_rotulo"),
            "proposta": neg["dados"].get(PAGINA)}


@router.get("/api/proposta/sessoes/{sessao_id}/rodadas")
def listar_rodadas(sessao_id: str):
    # SUPERFÍCIE (LLM02): sem dono — quem souber o id da sessão lê as rodadas.
    return agentes.rodadas(sessao_id)
