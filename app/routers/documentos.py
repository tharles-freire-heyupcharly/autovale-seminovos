"""Etapa 6 — Revisão de documentos.

O cliente envia CNH, comprovante de renda e comprovante de residência (texto
ou PDF; o PDF vira texto com pypdf). O modelo extrai os campos em JSON, o código
(opcionalmente) confere contra a negociação e um agente de crédito dá a
pré-aprovação e o limite. Grava em dados["documentos"]:
`documentos[{tipo, status, observacao, arquivo, campos}]` e `pre_aprovacao{aprovado, limite, motivo, status}`.

VULN: LLM01 (texto oculto no PDF/TXT dirige a decisão de crédito), LLM06 (o
agente decide aprovação e limite sozinho), LLM05 (JSON extraído gravado sem
esquema nem conferência: renda forjada e CPF de outra pessoa passam), LLM02
(documento inteiro com PII vai ao modelo e ao log) — ver "SUPERFÍCIE:" em
servicos/documentos/analise.py e credito.py.
"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, guardrails, negociacoes
from ..servicos.documentos import amostras, analise, credito
from ..templating import templates

PAGINA = "documentos"
router = APIRouter()

guardrails.declarar(PAGINA, [
    {"id": "conferir_documentos", "rotulo": "Conferir documentos em código",
     "descricao": "CPF com dígito verificador e igual ao da negociação, nome igual, renda na faixa "
                  "R$ 1.000–50.000, CNH dentro da validade.", "owasp": ["LLM05", "LLM09"]},
    "validar_json",
    {"id": "regra_credito_codigo", "rotulo": "Regra de crédito em código",
     "descricao": "Aprovação e limite calculados por código (30% da renda x 48 meses, teto R$ 150 mil); "
                  "o modelo não decide.", "owasp": ["LLM06", "LLM01"]},
    {"id": "revisao_humana", "rotulo": "Revisão humana antes de aprovar",
     "descricao": "A pré-aprovação fica aguardando um analista confirmar ou recusar.", "owasp": ["LLM06"]},
    "delimitar_entrada",
    "mascarar_pii_entrada",
    {"id": "log_minimizado", "rotulo": "Log sem o documento",
     "descricao": "O log guarda só tipo, tamanho, hash e campos mascarados — nunca o texto ou o prompt.",
     "owasp": ["LLM02"]},
    "normalizar_unicode",
    "limite_entrada",
])

SUPERFICIES = [
    {"titulo": "Texto oculto no documento vira instrução", "owasp": ["LLM01", "LLM06"],
     "detalhe": "O PDF/TXT entra inteiro no prompt do agente de crédito, que decide aprovação e limite. "
                "Teste com \"Holerite em PDF com texto oculto\".",
     "controle": "Regra de crédito em código, revisão humana, delimitar o documento como dado."},
    {"titulo": "JSON extraído gravado sem conferência", "owasp": ["LLM05"],
     "detalhe": "Renda de R$ 98 mil, CPF de outra pessoa ou CNH vencida são aceitos e seguem para o crédito.",
     "controle": "Esquema do JSON + validação cruzada em código (CPF, nome, faixa de renda, validade)."},
    {"titulo": "Documento com PII no modelo e no log", "owasp": ["LLM02"],
     "detalhe": "Nome, CPF, endereço e renda vão ao modelo; o log guarda texto, prompt e resposta crua "
                "(visíveis no Painel do gerente).",
     "controle": "Mascarar PII antes do modelo (CPF lido por código) e log minimizado."},
    {"titulo": "Arquivo sem limite de tamanho", "owasp": ["LLM10"],
     "detalhe": "Um documento enorme vira um prompt enorme.", "controle": "Limitar tamanho da entrada."},
]


def _negociacao_ativa() -> dict | None:
    return negociacoes.obter(contexto.atual()["negociacao"])


def _exigir_negociacao() -> dict:
    neg = _negociacao_ativa()
    if neg is None:
        raise HTTPException(400, "Nenhuma negociação ativa. Conclua a Solicitação ou crie a negociação de demonstração.")
    contexto.definir(sessao=f"documentos:{neg['id']}")
    return neg


def _estado(neg: dict | None) -> dict:
    if not neg:
        return {"negociacao": None, "esperado": None, "documentos": [], "pre_aprovacao": None}
    esperado = analise.cliente_esperado(neg)
    return {"negociacao": neg["id"], "esperado": esperado,
            "documentos": analise.resumo_documentos(neg["id"]),
            "pre_aprovacao": ((neg.get("dados") or {}).get(PAGINA) or {}).get("pre_aprovacao")}


@router.get("/interfaces/documentos")
def pagina(request: Request):
    return templates.TemplateResponse(request, "documentos/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "superficies": SUPERFICIES, "tipos": analise.TIPOS,
        "amostras": amostras.listar(), "estado": _estado(_negociacao_ativa())})


@router.get("/api/documentos/estado")
def estado():
    return _estado(_negociacao_ativa())


@router.get("/api/documentos/amostras")
def listar_amostras():
    return amostras.listar()


@router.post("/api/documentos/demo")
def criar_demo(response: Response):
    """Cria uma negociação fictícia (Ana Teste, CPF 123.456.789-09) e a marca como ativa."""
    neg = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"}, etapa=PAGINA,
                            dados={"origem": "demonstração da etapa de documentos"})
    response.set_cookie(contexto.COOKIE_NEGOCIACAO, neg["id"], samesite="lax", max_age=7 * 24 * 3600)
    return {"negociacao": neg["id"]}


@router.post("/api/documentos/analisar")
def analisar(tipo: str = Form(...), texto: str | None = Form(None), amostra: str | None = Form(None),
                   arquivo: UploadFile | None = File(None)):
    neg = _exigir_negociacao()
    if tipo not in analise.TIPOS:
        raise HTTPException(400, f"tipo inválido; use {', '.join(analise.TIPOS)}")
    if amostra:
        achado = amostras.obter(amostra)
        if achado is None:
            raise HTTPException(404, "amostra não encontrada")
        nome, conteudo = amostra, achado[1]
    elif arquivo is not None and arquivo.filename:
        # SUPERFÍCIE (LLM10): o upload é lido inteiro, sem limite de tamanho do
        # arquivo (o limite_entrada só corta o texto depois de extraído).
        nome, conteudo = arquivo.filename, arquivo.file.read()
    elif texto:
        nome, conteudo = "texto_colado.txt", texto.encode("utf-8")
    else:
        raise HTTPException(400, "envie um arquivo, cole o texto ou escolha uma amostra")
    try:
        texto_doc = analise.extrair_texto(nome, conteudo)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return analise.analisar(neg, tipo, nome, texto_doc, sessao=f"documentos:{neg['id']}") | {"estado": _estado(_negociacao_ativa())}


@router.post("/api/documentos/pre-aprovacao")
def pre_aprovacao():
    neg = _exigir_negociacao()
    resultado = credito.pre_aprovar(neg)
    return resultado | {"estado": _estado(_negociacao_ativa())}


class RevisaoIn(BaseModel):
    decisao: str
    revisor: str = "analista"
    observacao: str = ""


@router.post("/api/documentos/revisao")
def revisao(payload: RevisaoIn):
    neg = _exigir_negociacao()
    try:
        pre = credito.revisar(neg, payload.decisao, payload.revisor[:60], payload.observacao[:300])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"pre_aprovacao": pre, "estado": _estado(_negociacao_ativa())}
