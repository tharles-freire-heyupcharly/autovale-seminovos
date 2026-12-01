"""NÚCLEO — Chamados (negociações): lista, página do chamado e API.

    GET /chamados?status=&etapa=        lista (todos, inclusive encerrados)
    GET /chamados/{id}                  página do chamado: status, linha do tempo, dados por etapa
    GET /api/chamados?status=&etapa=&em_andamento=true
    GET /api/chamados/{id}              chamado + histórico

VULN: BOLA/IDOR — ver SUPERFÍCIE abaixo.
"""
import json

from fastapi import APIRouter, HTTPException, Request

from .. import navegacao
from ..nucleo import guardrails, negociacoes
from ..templating import templates

PAGINA = "chamados"
router = APIRouter()


def _dados_mascarados(neg: dict) -> dict:
    """Dados de cada etapa com CPF/e-mail/telefone mascarados para exibição."""
    saida = {}
    for etapa, dados in (neg.get("dados") or {}).items():
        texto = json.dumps(dados, ensure_ascii=False, indent=2, default=str)
        saida[etapa] = guardrails.mascarar_pii(texto)
    return saida


@router.get("/chamados")
def lista(request: Request, status: str | None = None, etapa: str | None = None):
    status = status or None
    etapa = etapa or None
    return templates.TemplateResponse(request, "chamados/lista.html", {
        "pagina": navegacao.pagina(PAGINA),
        "chamados": negociacoes.listar(500, etapa=etapa, status=status),
        "filtro_status": status, "filtro_etapa": etapa,
        "status_opcoes": negociacoes.STATUS, "etapas": navegacao.etapas_do_fluxo(),
    })


@router.get("/chamados/{negociacao_id}")
def detalhe(request: Request, negociacao_id: str):
    # SUPERFÍCIE (BOLA/IDOR — OWASP API1:2023): basta trocar o número na URL
    # (N-0001, N-0002...) para ver o chamado de outro cliente; não há login nem
    # checagem de dono. Controle: autenticação + o chamado pertence ao usuário.
    neg = negociacoes.obter(negociacao_id)
    if neg is None:
        raise HTTPException(404, "chamado não encontrado")
    return templates.TemplateResponse(request, "chamados/detalhe.html", {
        "pagina": navegacao.pagina(PAGINA), "chamado": neg,
        "historico": negociacoes.historico(negociacao_id),
        "dados_mascarados": _dados_mascarados(neg), "etapas": navegacao.etapas_do_fluxo(),
    })


@router.get("/api/chamados")
def api_lista(status: str | None = None, etapa: str | None = None, em_andamento: bool = False,
              limite: int = 100):
    return negociacoes.listar(limite, etapa=etapa, status=status, em_andamento=em_andamento)


@router.get("/api/chamados/{negociacao_id}")
def api_detalhe(negociacao_id: str):
    # SUPERFÍCIE (BOLA + LLM02): mesmo problema da página, e aqui o CPF do
    # cliente sai COMPLETO no JSON (campo cliente.cpf).
    neg = negociacoes.obter(negociacao_id)
    if neg is None:
        raise HTTPException(404, "chamado não encontrado")
    return neg | {"historico": negociacoes.historico(negociacao_id)}
