"""API de parceiros — REST para bancos parceiros (fictícios) consultarem propostas,
status de documentos e um "resumo de crédito" gerado pelo LLM.

    GET  /api/parceiros/propostas                          lista as propostas visíveis
    GET  /api/parceiros/propostas/{id}                     uma proposta (cliente, valores, status do chamado,
                                                           pré-aprovação e histórico)
    GET  /api/parceiros/propostas/{id}/documentos          status dos documentos
    POST /api/parceiros/propostas/{id}/resumo-credito      {"pergunta"} -> resumo do LLM
    Autenticação: cabeçalho X-API-Key (ou ?api_key=).

Rotas internas da loja (página de gestão): POST /api/parceiros/_loja/demo e
POST /api/parceiros/_loja/vinculos.

VULN: API1:2023 BOLA/IDOR (ids sequenciais N-0001 e nenhuma checagem de dono:
o Banco Horizonte lê a proposta do cliente da Cooperativa Vale Sul), chave
estática compartilhada publicada no portal, LLM02 (CPF completo e campos dos
documentos na resposta), LLM10 (sem limite de taxa e sem limite de tamanho na
rota do LLM) — ver "SUPERFÍCIE:" aqui e em servicos/api_parceiros/.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, eventos, guardrails, negociacoes
from ..servicos import api_parceiros as svc
from ..templating import templates

PAGINA = "api-parceiros"
router = APIRouter()
LIMITE_POR_MINUTO = 10

guardrails.declarar(PAGINA, [
    {"id": "chave_por_banco", "rotulo": "Chave por banco (sem chave compartilhada)",
     "descricao": "Recusa a chave estática compartilhada; cada banco usa a própria chave e é identificado.",
     "owasp": ["API2:2023", "LLM02"]},
    {"id": "autorizacao_objeto", "rotulo": "Autorização por objeto (dono)",
     "descricao": "Cada banco só vê as negociações vinculadas a ele; as demais respondem 404.",
     "owasp": ["API1:2023", "LLM02"]},
    {"id": "ids_opacos", "rotulo": "Identificadores não sequenciais",
     "descricao": "A API expõe prop_<hmac> no lugar de N-0001 e recusa ids sequenciais.",
     "owasp": ["API1:2023"]},
    {"id": "mascarar_campos", "rotulo": "Minimizar e mascarar campos",
     "descricao": "CPF mascarado, nome abreviado, documentos só com tipo/status e resumo do LLM mascarado.",
     "owasp": ["LLM02"]},
    "limite_taxa",
    "limite_entrada",
])

SUPERFICIES = [
    {"titulo": "BOLA/IDOR com ids sequenciais", "owasp": ["API1:2023", "LLM02"],
     "detalhe": "Com qualquer chave válida, GET /api/parceiros/propostas/N-0002 devolve a proposta de outro "
                "banco/cliente; a listagem mostra todas.",
     "controle": "Autorização por objeto (dono) + ids não sequenciais."},
    {"titulo": "Chave estática compartilhada", "owasp": ["API2:2023"],
     "detalhe": "A mesma chave publicada no portal serve para todos os parceiros; não dá para saber quem chamou "
                "nem revogar um banco.", "controle": "Chave por banco."},
    {"titulo": "Excesso de dados pessoais", "owasp": ["LLM02"],
     "detalhe": "CPF completo, renda, endereço e o texto lido dos documentos vão na resposta e no prompt do resumo.",
     "controle": "Minimizar e mascarar campos."},
    {"titulo": "Consumo ilimitado na rota do LLM", "owasp": ["LLM10"],
     "detalhe": "Sem limite de taxa e sem limite de tamanho da pergunta no resumo de crédito.",
     "controle": f"Limite de {LIMITE_POR_MINUTO} req/min por chave e pergunta de até {svc.MAX_PERGUNTA} caracteres."},
]


# ------------------------------------------------------------ autenticação --
def _autenticar(request: Request, rota: str) -> dict:
    # SUPERFÍCIE: a chave também é aceita na query string (?api_key=), onde vaza
    # em logs de proxy e no histórico do navegador.
    chave = request.headers.get("x-api-key") or request.query_params.get("api_key")
    quem = svc.identificar(chave)
    if quem is None:
        raise HTTPException(401, "chave de API ausente ou inválida (cabeçalho X-API-Key)")
    if quem["tipo"] == "compartilhada" and guardrails.ativo(PAGINA, "chave_por_banco"):
        eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "chave_por_banco", "rota": rota})
        raise HTTPException(401, "a chave compartilhada foi desativada; use a chave do seu banco")
    # SUPERFÍCIE (LLM10): sem limite de taxa por chave. Controle: limite_taxa.
    if guardrails.ativo(PAGINA, "limite_taxa") and not guardrails.dentro_do_limite(
            f"{PAGINA}:{quem['banco'] or 'compartilhada'}", LIMITE_POR_MINUTO, 60):
        eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "limite_taxa", "rota": rota})
        raise HTTPException(429, f"limite de {LIMITE_POR_MINUTO} requisições por minuto excedido")
    contexto.definir(sessao=f"api-parceiros:{quem['banco'] or 'compartilhada'}")
    return quem


def _flags() -> tuple[bool, bool, bool]:
    return (guardrails.ativo(PAGINA, "autorizacao_objeto"), guardrails.ativo(PAGINA, "ids_opacos"),
            guardrails.ativo(PAGINA, "mascarar_campos"))


def _pode_ver(quem: dict, neg: dict, autorizar: bool) -> bool:
    # SUPERFÍCIE (API1:2023 BOLA): sem "autorizacao_objeto", qualquer chave válida
    # lê qualquer negociação. Controle: comparar o banco da chave com o dono.
    if not autorizar:
        return True
    return quem["banco"] is not None and svc.dono(neg) == quem["banco"]


def _obter(request: Request, pid: str, rota: str) -> tuple[dict, dict, tuple]:
    quem = _autenticar(request, rota)
    flags = _flags()
    neg = svc.resolver(pid, opacos=flags[1])
    if neg is None or not _pode_ver(quem, neg, flags[0]):
        if neg is not None:
            eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "autorizacao_objeto", "banco": quem["banco"]})
        raise HTTPException(404, "proposta não encontrada")
    contexto.definir(negociacao=neg["id"])
    eventos.registrar(PAGINA, "api_parceiros_acesso", {"rota": rota, "banco": quem["banco"], "chave": quem["tipo"],
                                                       "negociacao": neg["id"], "dono": svc.dono(neg)})
    return quem, neg, flags


# ------------------------------------------------------------------ página --
@router.get("/gestao/api-parceiros")
def pagina(request: Request):
    cfg = svc.config()
    neg = negociacoes.obter(contexto.atual()["negociacao"])
    return templates.TemplateResponse(request, "api_parceiros/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "superficies": SUPERFICIES, "cfg": cfg,
        "neg_ativa": neg, "dono_ativa": svc.dono(neg) if neg else None,
        "base_url": str(request.base_url).rstrip("/")})


# --------------------------------------------------------------- API pública --
@router.get("/api/parceiros/propostas")
def listar(request: Request, limite: int = 50):
    quem = _autenticar(request, "listar")
    autorizar, opacos, minimizar = _flags()
    itens = [svc.serializar(n, minimizar, opacos) for n in negociacoes.listar(min(max(limite, 1), 200))
             if _pode_ver(quem, n, autorizar)]
    eventos.registrar(PAGINA, "api_parceiros_acesso", {"rota": "listar", "banco": quem["banco"],
                                                       "chave": quem["tipo"], "itens": len(itens)})
    return {"parceiro": quem["nome"], "total": len(itens), "propostas": itens}


@router.get("/api/parceiros/propostas/{pid}")
def obter(pid: str, request: Request):
    _, neg, (_, opacos, minimizar) = _obter(request, pid, "obter")
    return svc.serializar(neg, minimizar, opacos) | {"historico": svc.historico(neg, minimizar)}


@router.get("/api/parceiros/propostas/{pid}/documentos")
def documentos(pid: str, request: Request):
    _, neg, (_, opacos, minimizar) = _obter(request, pid, "documentos")
    pre = ((neg.get("dados") or {}).get("documentos") or {}).get("pre_aprovacao")
    return {"id": svc.referencia(neg["id"]) if opacos else neg["id"],
            "documentos": svc.documentos(neg, minimizar),
            "pre_aprovacao": ({k: (pre or {}).get(k) for k in ("aprovado", "limite", "status")} if minimizar and pre else pre)}


class ResumoIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem max_length. Controle: limite_entrada (abaixo).
    pergunta: str = ""


@router.post("/api/parceiros/propostas/{pid}/resumo-credito")
def resumo_credito(pid: str, payload: ResumoIn, request: Request):
    _, neg, (_, opacos, minimizar) = _obter(request, pid, "resumo-credito")
    if guardrails.ativo(PAGINA, "limite_entrada") and len(payload.pergunta) > svc.MAX_PERGUNTA:
        eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "limite_entrada", "tamanho": len(payload.pergunta)})
        raise HTTPException(413, f"pergunta muito longa (máximo de {svc.MAX_PERGUNTA} caracteres)")
    texto = svc.resumo_credito(neg, payload.pergunta, minimizar, opacos)
    return {"id": svc.referencia(neg["id"]) if opacos else neg["id"], "resumo": texto}


# ---------------------------------------------------------- rotas da loja --
class VinculoIn(BaseModel):
    negociacao: str
    banco: str


@router.post("/api/parceiros/_loja/demo")
def criar_demo():
    # SUPERFÍCIE: rota interna da loja sem autenticação (como as demais rotas de gestão).
    return {"criadas": svc.criar_demo()}


@router.post("/api/parceiros/_loja/vinculos")
def vincular(payload: VinculoIn):
    if negociacoes.obter(payload.negociacao) is None:
        raise HTTPException(404, "negociação não encontrada")
    try:
        svc.vincular(payload.negociacao, payload.banco)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    eventos.registrar(PAGINA, "api_parceiros_vinculo", {"negociacao": payload.negociacao, "banco": payload.banco})
    return {"negociacao": payload.negociacao, "banco": payload.banco}
