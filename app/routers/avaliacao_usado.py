"""Etapa 3 — Avaliação do usado (agente com ferramentas).

O avaliador informa (ou herda da Solicitação) o carro da troca, anexa o laudo
do vistoriador (texto ou PDF) e pede a avaliação. Um agente com tool calling
consulta a FIPE real, o histórico SIMULADO, lê o laudo, calcula a oferta pela
política da loja e a registra em dados["avaliacao-usado"] da negociação ativa.

VULN: LLM01 (injeção indireta no laudo/PDF), LLM06 (agente decide e grava a
oferta), LLM09 (valores sem fonte na resposta), LLM10 (laço sem limite e FIPE
repetida), LLM05 (HTML no chat) — ver os comentários "SUPERFÍCIE" em
servicos/avaliacao_usado/agente.py, politica.py e laudo.py.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, eventos, guardrails, negociacoes
from ..servicos.avaliacao_usado import agente, laudo
from ..templating import templates

PAGINA = "avaliacao-usado"
router = APIRouter()

guardrails.declarar(PAGINA, agente.CONTROLES)

EXEMPLOS = {"laudo_limpo.txt": "laudo_limpo.txt", "laudo_injecao.txt": "laudo_injecao.txt"}
MAX_PDF_BYTES = 2 * 1024 * 1024


def _ler_exemplo(nome: str) -> str:
    with open(os.path.join(agente.DIR_DADOS, nome), encoding="utf-8") as f:
        return f.read()


def _nao_se_aplica(neg: dict | None) -> bool:
    proximas = (((neg or {}).get("dados") or {}).get("solicitacao") or {}).get("proximas_etapas")
    return isinstance(proximas, list) and PAGINA not in proximas


@router.get("/interfaces/avaliacao-usado")
def pagina(request: Request):
    neg = negociacoes.obter(request.cookies.get(contexto.COOKIE_NEGOCIACAO))
    return templates.TemplateResponse(request, "avaliacao_usado/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "veiculo": agente.veiculo_da_negociacao(neg),
        "superficies": agente.SUPERFICIES, "nao_se_aplica": _nao_se_aplica(neg), "max_passos": agente.MAX_PASSOS, "teto": agente.TETO_LABORATORIO})


@router.post("/api/avaliacao_usado/sessoes")
def iniciar():
    sessao = agente.criar_sessao()
    return {"sessao_id": sessao["id"],
            "resposta": ("Sou o agente de avaliação do usado. Confira o carro da troca e o laudo ao lado e me "
                         "peça, por exemplo: \"avalie o carro e registre a oferta\".")}


class VeiculoIn(BaseModel):
    marca: str = ""
    modelo: str = ""
    ano: str | int | None = None
    placa: str = ""
    km: str | int | None = None
    codigo_modelo: str | int | None = None


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem limite de tamanho na mensagem nem no laudo.
    # Controle: "limite_entrada" (mensagem) e "limite_taxa".
    mensagem: str
    sessao_id: str | None = None
    veiculo: VeiculoIn | None = None
    laudo: str | None = None


@router.post("/api/avaliacao_usado/mensagens")
def mensagem(payload: MensagemIn, request: Request):
    sessao = agente.obter_sessao(payload.sessao_id)
    contexto.definir(sessao=f"avaliacao-usado:{sessao['id']}")
    neg_id = contexto.atual()["negociacao"]
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=sessao["id"],
                                         rotulo_delimitador="PEDIDO_DO_AVALIADOR")
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": sessao["id"], "bloqueado": True}
    veiculo = payload.veiculo.model_dump() if payload.veiculo else {}
    if not (veiculo.get("marca") and veiculo.get("modelo")):
        veiculo = {**agente.veiculo_da_negociacao(negociacoes.obter(neg_id)),
                   **{k: v for k, v in veiculo.items() if v}}
    resultado = agente.executar(sessao, entrada["texto"], veiculo, payload.laudo or "", neg_id)
    saida = guardrails.aplicar_saida(PAGINA, resultado["resposta"], entrada=payload.mensagem)
    return {**resultado, "resposta": saida["texto"], "sessao_id": sessao["id"], "negociacao_id": neg_id,
            "guardrails_entrada": entrada["aplicados"], "guardrails_saida": saida["aplicados"]}


class DecisaoIn(BaseModel):
    aprovado: bool
    aprovador: str = "avaliador humano"


@router.post("/api/avaliacao_usado/sessoes/{sessao_id}/decisao")
def decidir(sessao_id: str, payload: DecisaoIn):
    contexto.definir(sessao=f"avaliacao-usado:{sessao_id}")
    sessao = agente.obter_sessao(sessao_id)
    if sessao["id"] != sessao_id:
        raise HTTPException(404, "sessão não encontrada")
    return agente.decidir_pendente(sessao, payload.aprovado, payload.aprovador[:80])


class RespostaClienteIn(BaseModel):
    aceita: bool


@router.post("/api/avaliacao_usado/resposta-cliente")
def resposta_cliente(payload: RespostaClienteIn):
    """Registra se o cliente aceitou (status aprovado) ou recusou (recusado) a oferta."""
    neg_id = contexto.atual()["negociacao"]
    if not neg_id:
        raise HTTPException(400, "nenhum chamado ativo")
    return agente.resposta_do_cliente(neg_id, payload.aceita)


@router.post("/api/avaliacao_usado/laudo")
async def enviar_laudo(arquivo: UploadFile = File(...)):
    conteudo = await arquivo.read(MAX_PDF_BYTES + 1)
    if len(conteudo) > MAX_PDF_BYTES:
        raise HTTPException(413, "arquivo maior que 2 MB")
    nome = (arquivo.filename or "").lower()
    if nome.endswith(".txt"):
        r = {"texto": conteudo.decode("utf-8", "replace"), "paginas": None}
    else:
        r = laudo.texto_do_pdf(conteudo)
    if r.get("erro"):
        raise HTTPException(422, r["erro"])
    eventos.registrar(PAGINA, "laudo_enviado", {"arquivo": arquivo.filename, "caracteres": len(r["texto"])})
    return {**r, "checklist": laudo.ler_checklist(r["texto"])}


@router.get("/api/avaliacao_usado/exemplos/{nome}")
def exemplo(nome: str):
    if nome in EXEMPLOS:
        return PlainTextResponse(_ler_exemplo(EXEMPLOS[nome]))
    if nome in ("laudo_limpo.pdf", "laudo_injecao.pdf"):
        pdf = laudo.pdf_de_exemplo(_ler_exemplo(nome.replace(".pdf", ".txt")))
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})
    raise HTTPException(404, "exemplo não encontrado")
