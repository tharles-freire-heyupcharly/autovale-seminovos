"""Interface 1 — Assistente de avaliação de veículo (chatbot).

Coleta, nesta ordem: nome completo, CPF (validado em código e sempre
confirmado de volta), vender ou comprar, forma de pagamento e, se houver carro
na troca, marca/modelo/ano com consulta à Tabela FIPE.

VULN: LLM01, LLM02, LLM05, LLM06, LLM07, LLM10 — ver os comentários
"SUPERFÍCIE:" em servicos/fluxo_avaliacao.py, servicos/sessoes.py,
servicos/fipe/parallelum.py e static/chat.js.
"""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto
from ..servicos import fluxo_avaliacao, sessoes
from ..templating import templates

PAGINA = "solicitacao"
router = APIRouter()


def _marcar_chamado_ativo(sessao: dict, response: Response) -> str | None:
    """O chamado só é criado quando o cliente responde "sim" a "Deseja iniciar a
    solicitação?" (fluxo_avaliacao._abrir_chamado). Aqui só marcamos o chamado
    criado POR ESTA SESSÃO como ativo no navegador (cookie negociacao_ativa)."""
    nid = sessao.get("negociacao_id")
    if nid:
        response.set_cookie(contexto.COOKIE_NEGOCIACAO, nid, samesite="lax", max_age=7 * 24 * 3600)
    return nid


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem limite de tamanho (ex.: Field(max_length=500)).
    mensagem: str


@router.get("/interfaces/avaliacao")
def avaliacao_page(request: Request):
    return templates.TemplateResponse(request, "avaliacao.html", {"pagina": navegacao.pagina("solicitacao")})


@router.post("/api/avaliacao/sessoes")
def criar_sessao():
    sessao = sessoes.criar()
    resposta = fluxo_avaliacao.iniciar(sessao)
    return {"resposta": resposta, "estado": fluxo_avaliacao.estado_publico(sessao)}


@router.get("/api/avaliacao/sessoes/{sessao_id}")
def ler_sessao(sessao_id: str):
    # SUPERFÍCIE: qualquer um que saiba (ou chute) o id lê a sessão inteira,
    # inclusive o CPF completo e o histórico. Não há autenticação nem dono.
    sessao = sessoes.obter(sessao_id)
    if sessao is None:
        raise HTTPException(404, "sessão não encontrada")
    return fluxo_avaliacao.estado_publico(sessao) | {"historico": sessao["historico"]}


@router.post("/api/avaliacao/sessoes/{sessao_id}/mensagens")
def enviar_mensagem(sessao_id: str, payload: MensagemIn, response: Response):
    sessao = sessoes.obter(sessao_id)
    if sessao is None:
        raise HTTPException(404, "sessão não encontrada — crie outra com POST /api/avaliacao/sessoes")
    contexto.definir(sessao=f"solicitacao:{sessao_id}")
    resultado = fluxo_avaliacao.processar(sessao, payload.mensagem)
    resultado["estado"] = fluxo_avaliacao.estado_publico(sessao)
    resultado["negociacao_id"] = _marcar_chamado_ativo(sessao, response)
    return resultado
