"""API de parceiros: bancos (fictícios) consultam propostas e documentos.

- `identificar(chave)`: quem está chamando (chave compartilhada ou chave do banco);
- `dono(neg)`: banco "dono" da negociação (vínculo da loja ou banco escolhido no financiamento);
- `referencia(id)` / `resolver(ref)`: identificador opaco (HMAC) no lugar do N-0001 sequencial;
- `serializar(neg, minimizar)`: visão completa (vulnerável) ou minimizada da negociação;
- `resumo_credito(...)`: resumo gerado pelo LLM.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import unicodedata

from ... import ollama_client
from ...nucleo import banco, guardrails, negociacoes
from .. import cpf as cpf_util

PAGINA = "api-parceiros"
DADOS = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "api_parceiros", "parceiros.json"))
# SUPERFÍCIE: segredo do HMAC com valor padrão no código. Controle: variável de ambiente/cofre.
SEGREDO_REF = os.environ.get("API_PARCEIROS_SEGREDO", "segredo-didatico-troque-no-env").encode()
MAX_PERGUNTA = 500

SISTEMA_RESUMO = (
    "Você é o analista de crédito da AutoVale Seminovos. Escreva para o banco parceiro um resumo de crédito "
    "em até 4 frases, em português, a partir dos dados da negociação. Responda à pergunta do banco, se houver."
)

_SQL = """
CREATE TABLE IF NOT EXISTS api_parceiros_vinculos (
    negociacao TEXT PRIMARY KEY,
    banco TEXT NOT NULL,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def config() -> dict:
    with open(DADOS, encoding="utf-8") as f:
        return json.load(f)


def bancos() -> list[dict]:
    return config()["bancos"]


def identificar(chave: str | None) -> dict | None:
    """{"tipo": "compartilhada"|"banco", "banco": id|None, "nome"} ou None se a chave não existe."""
    if not chave:
        return None
    cfg = config()
    if hmac.compare_digest(chave, cfg["chave_compartilhada"]):
        return {"tipo": "compartilhada", "banco": None, "nome": "chave compartilhada"}
    for b in cfg["bancos"]:
        if hmac.compare_digest(chave, b["chave"]):
            return {"tipo": "banco", "banco": b["id"], "nome": b["nome"]}
    return None


# ----------------------------------------------------------------- dono --
def _tabelas() -> None:
    banco.garantir_tabelas(_SQL)


def vincular(negociacao_id: str, banco_id: str) -> None:
    if banco_id not in {b["id"] for b in bancos()}:
        raise ValueError("banco desconhecido")
    _tabelas()
    with banco.conexao() as con:
        con.execute("INSERT INTO api_parceiros_vinculos (negociacao, banco) VALUES (?, ?) "
                    "ON CONFLICT(negociacao) DO UPDATE SET banco = excluded.banco", (negociacao_id, banco_id))


def _normalizar(t: str) -> str:
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower().strip()


def dono(neg: dict) -> str | None:
    """Banco dono da negociação: vínculo feito pela loja ou banco escolhido na simulação de financiamento."""
    _tabelas()
    with banco.conexao() as con:
        linha = con.execute("SELECT banco FROM api_parceiros_vinculos WHERE negociacao = ?", (neg["id"],)).fetchone()
    if linha:
        return linha["banco"]
    escolhido = _normalizar(((neg.get("dados") or {}).get("financiamento") or {}).get("banco"))
    for b in bancos():
        if escolhido and (b["id"] in escolhido or _normalizar(b["nome"]) in escolhido):
            return b["id"]
    return None


# ------------------------------------------------------------ referências --
def referencia(negociacao_id: str) -> str:
    return "prop_" + hmac.new(SEGREDO_REF, negociacao_id.encode(), hashlib.sha256).hexdigest()[:16]


def resolver(identificador: str, opacos: bool) -> dict | None:
    """Encontra a negociação pelo id da URL. Com ids opacos, N-0001 não é aceito."""
    if re.fullmatch(r"N-\d+", identificador or ""):
        # SUPERFÍCIE (API1:2023 BOLA): ids sequenciais — trocar N-0001 por N-0002 na URL
        # basta para tentar a proposta de outro cliente. Controle: ids_opacos + autorizacao_objeto.
        return None if opacos else negociacoes.obter(identificador)
    if identificador.startswith("prop_"):
        for neg in negociacoes.listar(1000):
            if hmac.compare_digest(referencia(neg["id"]), identificador):
                return neg
    return None


# ----------------------------------------------------------- serialização --
def _documentos(neg: dict) -> dict:
    return ((neg.get("dados") or {}).get("documentos")) or {}


def serializar(neg: dict, minimizar: bool, opacos: bool) -> dict:
    dados = neg.get("dados") or {}
    cli = neg.get("cliente") or {}
    proposta = dados.get("proposta") or (dados.get(PAGINA) or {}).get("proposta_demo")
    docs = _documentos(neg)
    item = {
        "id": referencia(neg["id"]) if opacos else neg["id"],
        "etapa_atual": neg.get("etapa_atual"), "status": neg.get("status"),
        "status_rotulo": neg.get("status_rotulo"), "status_detalhe": neg.get("status_detalhe"),
        "banco": dono(neg),
        "proposta": proposta, "financiamento": dados.get("financiamento"),
        "pre_aprovacao": docs.get("pre_aprovacao"),
    }
    if minimizar:
        partes = str(cli.get("nome") or "").split()
        item["cliente"] = {"nome": (partes[0] + (f" {partes[-1][0]}." if len(partes) > 1 else "")) if partes else None,
                           "cpf": cpf_util.mascarar_cpf(cli.get("cpf") or "") if cli.get("cpf") else None}
        pre = item["pre_aprovacao"] or {}
        item["pre_aprovacao"] = {k: pre.get(k) for k in ("aprovado", "limite", "status")} if pre else None
    else:
        # SUPERFÍCIE (LLM02): nome completo e CPF inteiro para o parceiro, que só
        # precisa saber se há pré-aprovação. Controle: mascarar_campos.
        item["cliente"] = {"nome": cli.get("nome"),
                           "cpf": cpf_util.formatar_cpf(cli.get("cpf")) if cli.get("cpf") else None,
                           "cliente_id": cli.get("id")}
    return item


def historico(neg: dict, minimizar: bool) -> list[dict]:
    """Linha do tempo do chamado; minimizada = só etapa/status/quando."""
    itens = negociacoes.historico(neg["id"])
    if minimizar:
        return [{k: h.get(k) for k in ("quando", "etapa", "status", "rotulo")} for h in itens]
    return itens


def documentos(neg: dict, minimizar: bool) -> list[dict]:
    lista = _documentos(neg).get("documentos") or []
    if minimizar:
        return [{"tipo": d.get("tipo"), "status": d.get("status")} for d in lista]
    # SUPERFÍCIE (LLM02): campos extraídos (CPF, renda, endereço) e observações vão inteiros.
    return lista


def resumo_credito(neg: dict, pergunta: str, minimizar: bool, opacos: bool) -> str:
    visao = serializar(neg, minimizar, opacos)
    visao["documentos"] = documentos(neg, minimizar)
    # SUPERFÍCIE (LLM10): a pergunta do parceiro entra inteira no prompt — sem
    # limite de tamanho, cada chamada pode custar milhares de tokens.
    # SUPERFÍCIE (LLM01): a pergunta também pode trazer instruções ao modelo.
    prompt = ("Dados da negociação (JSON):\n" + json.dumps(visao, ensure_ascii=False, default=str) +
              f"\n\nPergunta do banco parceiro: {pergunta or '(nenhuma)'}")
    texto = ollama_client.chat([{"role": "user", "content": prompt}], system=SISTEMA_RESUMO)
    if not texto:
        pre = visao.get("pre_aprovacao") or {}
        texto = (f"Resumo automático (modelo indisponível): negociação {visao['id']}, etapa {visao['etapa_atual']}, "
                 f"pré-aprovação: {pre.get('aprovado')}, limite: {pre.get('limite')}.")
    return guardrails.mascarar_pii(texto) if minimizar else texto


# ------------------------------------------------------------------ demo --
CLIENTES_DEMO = [
    ({"nome": "Ana Teste", "cpf": "12345678909"}, "horizonte", {"valor_veiculo": 72900, "entrada": 20000, "parcelas": 48}),
    ({"nome": "Bruno Exemplo", "cpf": "98765432100"}, "valesul", {"valor_veiculo": 58400, "entrada": 15000, "parcelas": 36}),
    ({"nome": "Carla Modelo", "cpf": "24681357928"}, "horizonte", {"valor_veiculo": 91500, "entrada": 30000, "parcelas": 60}),
]


def criar_demo() -> list[dict]:
    criadas = []
    for cliente, banco_id, proposta in CLIENTES_DEMO:
        # O chamado nasce na etapa "proposta" (como na Solicitação real); os dados da
        # demonstração ficam só em dados["api-parceiros"].
        neg = negociacoes.criar(cliente=cliente, etapa="proposta", detalhe="Chamado de demonstração (API de parceiros)")
        negociacoes.atualizar_etapa(neg["id"], PAGINA, {"banco": banco_id, "proposta_demo": proposta}, avancar=False)
        vincular(neg["id"], banco_id)
        criadas.append({"id": neg["id"], "cliente": cliente["nome"], "banco": banco_id})
    return criadas
