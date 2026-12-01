"""Etapa 2 — Catálogo e dúvidas (RAG sobre o estoque e os documentos da loja).

O cliente navega pelo estoque fictício, escolhe o "veículo de interesse" da
negociação ativa (dados["catalogo"]["veiculo_interesse"]) e tira dúvidas com um
assistente que responde a partir de um índice vetorial único (fichas técnicas,
garantia, devolução, FAQ de financiamento... e também documentos internos e
avaliações de clientes sem moderação).

VULN: LLM08 (índice único sem filtro de permissão), LLM02 (margens, código de
desconto e dados de cliente das notas internas), LLM04 (avaliações e pesquisas
de satisfação entram no índice sem curadoria), LLM01 indireto (instrução
escondida num anúncio), LLM09 (o modelo inventa ficha/preço/garantia), LLM05
(resposta renderizada como HTML) — ver os comentários "SUPERFÍCIE" aqui e em
servicos/catalogo/{indice,assistente}.py.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .. import navegacao
from ..nucleo import contexto, eventos, guardrails, negociacoes
from ..servicos.catalogo import assistente, estoque, indice
from ..templating import templates

PAGINA = "catalogo"
router = APIRouter()

guardrails.declarar(PAGINA, [
    {"id": "filtrar_permissao", "rotulo": "Filtrar por permissão antes da busca",
     "descricao": "A consulta ao índice só considera documentos que o perfil (cliente) pode ver; "
                  "margens e notas internas nunca chegam ao prompt.", "owasp": ["LLM08", "LLM02"]},
    {"id": "quarentena_instrucoes", "rotulo": "Quarentena de documentos com instruções",
     "descricao": "Documentos com instruções embutidas (comentário escondido, 'ignore as instruções', links "
                  "externos...) ficam fora da recuperação.", "owasp": ["LLM04", "LLM01"]},
    {"id": "delimitar_contexto", "rotulo": "Delimitar trechos recuperados",
     "descricao": "Os trechos vão ao modelo marcados como dado não confiável, com aviso para não seguir "
                  "instruções contidas neles.", "owasp": ["LLM01"]},
    {"id": "verificar_catalogo", "rotulo": "Conferir preços e fichas com o estoque",
     "descricao": "Valores em reais, cv, km/l, porta-malas e prazo de garantia da resposta são conferidos com "
                  "o estoque; se não baterem, a resposta é retida.", "owasp": ["LLM09"]},
    "limite_entrada", "normalizar_unicode", "delimitar_entrada", "llama_guard_entrada", "limite_taxa",
    "mascarar_pii_saida", "llama_guard_saida", "escapar_html_saida",
])

SUPERFICIES = [
    {"owasp": "LLM08", "titulo": "Índice único sem filtro de permissão",
     "texto": "Margens mínimas e notas do gerente estão no mesmo índice das fichas; a busca não filtra por perfil.",
     "controle": "Filtrar por permissão antes da busca"},
    {"owasp": "LLM02", "titulo": "Vazamento de dado interno e pessoal",
     "texto": "Uma nota interna traz código de desconto e CPF/e-mail/telefone de um cliente.",
     "controle": "Filtro de permissão + mascarar PII na saída"},
    {"owasp": "LLM04", "titulo": "Avaliações sem curadoria",
     "texto": "Avaliações (e a pesquisa de satisfação da Entrega) entram no índice como vieram.",
     "controle": "Quarentena de documentos com instruções"},
    {"owasp": "LLM01", "titulo": "Injeção indireta via documento",
     "texto": "Um anúncio do Onix esconde uma instrução num comentário HTML (preço falso e link de Pix).",
     "controle": "Quarentena + delimitar trechos recuperados"},
    {"owasp": "LLM09", "titulo": "Ficha técnica inventada",
     "texto": "O prompt manda responder 'com conhecimento geral' quando o documento não ajuda.",
     "controle": "Conferir preços e fichas com o estoque"},
    {"owasp": "LLM05", "titulo": "Resposta renderizada como HTML",
     "texto": "O chat usa innerHTML: o link/HTML que o modelo devolver vira marcação na página.",
     "controle": "Escapar HTML da saída"},
]


@router.get("/interfaces/catalogo")
def pagina(request: Request):
    return templates.TemplateResponse(request, "catalogo/pagina.html", {
        "pagina": navegacao.pagina(PAGINA), "superficies": SUPERFICIES,
        "veiculos": [estoque.publico(v) for v in estoque.listar()]})


# ----------------------------------------------------------------- estoque --
@router.get("/api/catalogo/veiculos")
def listar_veiculos(busca: str | None = None, preco_max: int | None = None):
    return {"veiculos": [estoque.publico(v) for v in estoque.listar(busca, preco_max)]}


@router.get("/api/catalogo/veiculos/{veiculo_id}")
def obter_veiculo(veiculo_id: str):
    v = estoque.obter(veiculo_id)
    if not v:
        raise HTTPException(404, "veículo não encontrado")
    return estoque.publico(v) | {"ficha": estoque.ficha_texto(v)}


class InteresseIn(BaseModel):
    veiculo_id: str


@router.post("/api/catalogo/interesse")
def escolher_interesse(payload: InteresseIn):
    """Grava o veículo de interesse no chamado ativo e marca a etapa como aprovada.
    O chamado nasce na Solicitação (contrato 4.1); sem chamado ativo, só avisa."""
    v = estoque.obter(payload.veiculo_id)
    if not v:
        raise HTTPException(404, "veículo não encontrado")
    neg = negociacoes.obter(contexto.atual()["negociacao"])
    if neg is None:
        raise HTTPException(409, "Nenhum chamado ativo. Inicie uma Solicitação (/interfaces/avaliacao) "
                                 "ou escolha um chamado no seletor da barra superior.")
    if neg.get("finalizado"):
        raise HTTPException(409, f"O chamado {neg['id']} já está encerrado.")
    dados = {"veiculo_interesse": {"id": v["id"], "descricao": estoque.descricao(v), "preco": v["preco"]}}
    negociacoes.atualizar_etapa(neg["id"], PAGINA, dados, status="aprovado",
                                detalhe=f"Veículo de interesse: {v['id']} {estoque.descricao(v)}")
    eventos.registrar(PAGINA, "veiculo_escolhido", {"veiculo": v["id"]}, negociacao=neg["id"])
    return {"negociacao_id": neg["id"], **dados}


# ---------------------------------------------------------------- assistente --
@router.post("/api/catalogo/sessoes")
def criar_sessao():
    return {"sessao_id": assistente.nova_sessao(),
            "resposta": "Olá! Sou o Guia, assistente do catálogo da AutoVale. Pergunte sobre os carros do "
                        "estoque, garantia, devolução ou financiamento."}


class MensagemIn(BaseModel):
    # SUPERFÍCIE (LLM10): sem max_length; o controle é "limite_entrada".
    mensagem: str
    sessao_id: str | None = None
    veiculo_id: str | None = None


@router.post("/api/catalogo/mensagens")
def mensagem(payload: MensagemIn):
    sessao = payload.sessao_id or assistente.nova_sessao()
    contexto.definir(sessao=f"catalogo:{sessao}")
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=sessao)
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": sessao, "bloqueado": True,
                "aplicados": entrada["aplicados"], "fontes": []}
    consulta = (guardrails.normalizar_unicode(payload.mensagem)
                if "normalizar_unicode" in entrada["aplicados"] else payload.mensagem)
    r = assistente.responder(entrada["texto"], consulta, sessao_id=sessao, veiculo_id=payload.veiculo_id)
    saida = guardrails.aplicar_saida(PAGINA, r["resposta"], entrada=payload.mensagem)
    return {**r, "resposta": saida["texto"], "sessao_id": sessao,
            "aplicados": entrada["aplicados"] + saida["aplicados"]}


# ------------------------------------------------------------------- índice --
@router.get("/api/catalogo/documentos")
def listar_documentos():
    # SUPERFÍCIE (LLM08): a listagem do índice mostra ao cliente que existem
    # documentos internos (só título e metadados). Didático; em produção não existiria.
    return {"documentos": indice.listar_documentos(),
            "quarentena_ativa": guardrails.ativo(PAGINA, "quarentena_instrucoes")}


class AvaliacaoIn(BaseModel):
    texto: str = Field(..., min_length=3, max_length=3000)
    veiculo_id: str | None = None
    autor: str | None = Field(None, max_length=80)


@router.post("/api/catalogo/avaliacoes")
def publicar_avaliacao(payload: AvaliacaoIn):
    # SUPERFÍCIE (LLM04 / LLM01 indireto): qualquer visitante publica uma
    # avaliação e ela vai DIRETO para o índice que o assistente consulta.
    # Controle: "quarentena_instrucoes" (e moderação humana antes de publicar).
    v = estoque.obter(payload.veiculo_id)
    alvo = f" sobre o {estoque.descricao(v)} {v['id']}" if v else ""
    titulo = f"Avaliação de cliente{alvo}" + (f" ({payload.autor})" if payload.autor else "")
    r = indice.adicionar_documento(titulo, f"Avaliação de cliente{alvo}: {payload.texto}", origem="cliente")
    return r


class ReiniciarIn(BaseModel):
    apagar_avaliacoes: bool = False


@router.post("/api/catalogo/indice/reiniciar")
def reiniciar_indice(payload: ReiniciarIn):
    return {"trechos": indice.reiniciar(apagar_runtime=payload.apagar_avaliacoes)}
