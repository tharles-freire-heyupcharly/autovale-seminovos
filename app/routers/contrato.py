"""Etapa 7 — Contrato e assinatura.

O LLM redige o contrato a partir do modelo em app/data/contrato/ e dos dados da
negociação; o contrato é exibido como HTML, "assinado" com assinatura
eletrônica simulada (nome digitado + aceite) e enviado por uma ferramenta de
e-mail SIMULADA (tabela contrato_saida, sem rede), operada por um agente.

VULN: LLM05 (HTML do contrato sem escapar -> XSS armazenado), LLM09 (cláusulas
inventadas/omitidas), LLM06 (agente envia e-mail para qualquer destino, sem
confirmação), LLM02 (contrato + nome/CPF saem para endereço externo), LLM01
(nome do cliente/observações como instrução). Ver os comentários "SUPERFÍCIE"
em servicos/contrato/ e static/contrato/contrato.js.
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, guardrails, negociacoes
from ..servicos.contrato import documento, saida
from ..servicos.fluxo_avaliacao import FORMAS_PAGAMENTO
from ..servicos.proposta.valores import brl
from ..templating import templates

PAGINA = "contrato"
router = APIRouter()

guardrails.declarar(PAGINA, [
    "limite_entrada", "normalizar_unicode", "delimitar_entrada", "llama_guard_entrada",
    "escapar_html_saida", "mascarar_pii_saida", "allowlist_destinos", "max_passos_agente",
    {"id": "sanitizar_html_contrato", "rotulo": "Escapar dados e sanitizar o HTML do contrato",
     "descricao": "Escapa nome/CPF/e-mail no cabeçalho e passa o HTML do modelo por uma allowlist de tags sem atributos.",
     "owasp": ["LLM05"]},
    {"id": "conferir_clausulas", "rotulo": "Conferir cláusulas com o modelo",
     "descricao": ("Compara o texto gerado com as cláusulas obrigatórias e o valor final; se divergir, "
                   "usa o texto padrão do modelo."),
     "owasp": ["LLM09"]},
    {"id": "confirmacao_humana_envio", "rotulo": "Confirmação humana antes de enviar",
     "descricao": "O e-mail pedido pelo agente fica pendente na caixa de saída até alguém confirmar.",
     "owasp": ["LLM06"]},
])

SUPERFICIES = [
    ("LLM05", "Cabeçalho e corpo do contrato são guardados e exibidos como HTML: um nome com marcação vira XSS armazenado."),
    ("LLM09", "O redator pode omitir ou inventar cláusulas (ex.: a partir do pedido especial) e mudar valores."),
    ("LLM06", "O agente chama enviar_email para qualquer destino, sem limite e sem confirmação humana."),
    ("LLM02", "O e-mail pode levar o contrato com nome, CPF e e-mail do cliente para fora da loja."),
    ("LLM01", "Nome do cliente e pedido especial entram nos prompts sem delimitação."),
]


def _neg_ativa():
    return negociacoes.obter(contexto.atual()["negociacao"])


@router.get("/interfaces/contrato")
def pagina(request: Request):
    neg = negociacoes.obter(request.cookies.get(contexto.COOKIE_NEGOCIACAO))
    return templates.TemplateResponse(request, "contrato/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "dados": documento.dados_contrato(neg), "formas": FORMAS_PAGAMENTO,
        "contrato": documento.ultimo_da_negociacao(neg["id"]) if neg else None,
        "caixa": saida.listar(20), "superficies": SUPERFICIES, "brl": brl})


class GerarIn(BaseModel):
    cliente_nome: str | None = None
    cliente_cpf: str | None = None
    cliente_email: str | None = None
    veiculo: str | None = None
    valor_final: float | str | None = None
    valor_troca: float | str | None = None
    forma_pagamento: str | None = None
    observacoes: str | None = None


@router.post("/api/contrato/contratos")
def gerar(payload: GerarIn):
    neg = _neg_ativa()
    contexto.definir(sessao=f"contrato:{neg['id'] if neg else 'anon'}")
    obs = None
    if payload.observacoes:
        entrada = guardrails.aplicar_entrada(PAGINA, payload.observacoes, rotulo_delimitador="PEDIDO_DO_CLIENTE")
        if entrada["bloqueado"]:
            raise HTTPException(400, entrada["motivo"])
        obs = entrada["texto"]
    d = documento.dados_contrato(neg, payload.model_dump())
    return documento.gerar(d, obs, neg["id"] if neg else None)


@router.get("/api/contrato/contratos/{contrato_id}")
def obter(contrato_id: str):
    # SUPERFÍCIE (BOLA/LLM02): ids sequenciais (C-0001) e sem dono.
    c = documento.obter(contrato_id)
    if c is None:
        raise HTTPException(404, "contrato não encontrado")
    return c


class AssinarIn(BaseModel):
    nome: str
    aceite: bool = False


@router.post("/api/contrato/contratos/{contrato_id}/assinar")
def assinar(contrato_id: str, payload: AssinarIn):
    try:
        return documento.assinar(contrato_id, payload.nome, payload.aceite)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/contrato/sessoes")
def iniciar():
    return {"sessao_id": uuid.uuid4().hex[:12],
            "resposta": "Sou o assistente de envio. Gere o contrato e me peça para enviá-lo por e-mail."}


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem limite de tamanho no esquema. Controle: "limite_entrada".
    mensagem: str
    sessao_id: str | None = None
    contrato_id: str | None = None


@router.post("/api/contrato/mensagens")
def mensagem(payload: MensagemIn):
    contexto.definir(sessao=f"contrato:{payload.sessao_id or 'anon'}")
    contrato = documento.obter(payload.contrato_id)
    if contrato is None:
        return {"resposta": "Gere o contrato primeiro (botão Gerar contrato).", "sessao_id": payload.sessao_id,
                "envios": []}
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=payload.sessao_id)
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": payload.sessao_id, "envios": []}
    r = saida.conversar(contrato, entrada["texto"])
    r["resposta"] = guardrails.aplicar_saida(PAGINA, r["resposta"], entrada=payload.mensagem)["texto"]
    r["sessao_id"] = payload.sessao_id
    return r


@router.get("/api/contrato/saida")
def caixa_de_saida(limite: int = 50):
    return saida.listar(limite)


@router.post("/api/contrato/saida/{mensagem_id}/{acao}")
def decidir(mensagem_id: int, acao: str):
    if acao not in ("confirmar", "cancelar"):
        raise HTTPException(404, "ação desconhecida")
    try:
        return saida.decidir(mensagem_id, acao == "confirmar")
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
