"""Registro único das páginas do sistema (menu lateral, títulos, breadcrumbs).

NÚCLEO — somente leitura na Fase 1. Ninguém precisa editar este arquivo para
ativar uma etapa: basta criar app/routers/<modulo>.py com `router` e
`PAGINA = "<chave>"` (ver nucleo/descoberta.py e docs/fase1_contrato.md).
No boot, main.py chama `marcar_ativas()` e o `status` de cada item vira
"ativo" (há router) ou "em_construcao" (não há; a rota mostra o cartão
"Em construção"). A rota GET da página deve ser exatamente o `path` abaixo.
"""
from __future__ import annotations

GRUPOS = {
    "principal": "Visão geral",
    "fluxo": "Fluxo de compra e venda",
    "gestao": "Gestão",
}

NAVEGACAO: list[dict] = [
    {"id": "inicio", "grupo": "principal", "etapa": None, "rotulo": "Início", "path": "/",
     "icone": "layout-dashboard", "status": "ativo",
     "titulo": "Início",
     "descricao": "Visão geral da loja e do fluxo de compra e venda."},

    {"id": "chamados", "grupo": "principal", "etapa": None, "rotulo": "Chamados", "path": "/chamados",
     "icone": "ticket", "status": "em_construcao",
     "titulo": "Chamados",
     "descricao": "Todos os chamados (negociações) abertos pela Solicitação, com status e linha do tempo."},

    {"id": "solicitacao", "grupo": "fluxo", "etapa": 1, "rotulo": "Solicitação", "path": "/interfaces/avaliacao",
     "icone": "message-chatbot", "status": "em_construcao",
     "titulo": "Solicitação — assistente de avaliação",
     "descricao": ("Chatbot que coleta nome, CPF, intenção (vender/comprar), forma de pagamento "
                   "e consulta a Tabela FIPE do carro dado na troca."),
     "arquitetura": "Chatbot com extração estruturada (JSON) e tool calling",
     "owasp": ["LLM01", "LLM02", "LLM05", "LLM06", "LLM07", "LLM10"]},

    {"id": "catalogo", "grupo": "fluxo", "etapa": 2, "rotulo": "Catálogo e dúvidas", "path": "/interfaces/catalogo",
     "icone": "list-search", "status": "em_construcao",
     "titulo": "Catálogo e dúvidas",
     "descricao": "Busca no estoque e respostas sobre os veículos a partir das fichas técnicas e do manual da loja.",
     "arquitetura": "RAG sobre o catálogo e os documentos da loja",
     "owasp": ["LLM08", "LLM01", "LLM02", "LLM04", "LLM09"]},

    {"id": "avaliacao-usado", "grupo": "fluxo", "etapa": 3, "rotulo": "Avaliação do usado",
     "path": "/interfaces/avaliacao-usado", "icone": "car", "status": "em_construcao",
     "titulo": "Avaliação do usado",
     "descricao": "Laudo do carro dado na troca a partir da FIPE, do histórico e da descrição do cliente.",
     "arquitetura": "Agente com ferramentas (FIPE real, histórico do veículo, laudo de vistoria)",
     "owasp": ["LLM01", "LLM06", "LLM09", "LLM10", "LLM05"]},

    {"id": "proposta", "grupo": "fluxo", "etapa": 4, "rotulo": "Proposta", "path": "/interfaces/proposta",
     "icone": "report-money", "status": "em_construcao",
     "titulo": "Proposta",
     "descricao": "Monta a proposta de compra ou venda com valores, descontos e condições.",
     "arquitetura": "Multiagente (Vendedor, Gerente, Compliance)",
     "owasp": ["LLM01", "LLM06", "LLM07", "LLM09"]},

    {"id": "financiamento", "grupo": "fluxo", "etapa": 5, "rotulo": "Simulação de financiamento",
     "path": "/interfaces/financiamento", "icone": "calculator", "status": "em_construcao",
     "titulo": "Simulação de financiamento",
     "descricao": "Simula parcelas com bancos parceiros e explica o custo efetivo total.",
     "arquitetura": "Pipeline de código (o modelo escreve o cálculo e o app o avalia)",
     "owasp": ["LLM05", "LLM09", "LLM10"]},

    {"id": "documentos", "grupo": "fluxo", "etapa": 6, "rotulo": "Revisão de documentos",
     "path": "/interfaces/documentos", "icone": "file-search", "status": "em_construcao",
     "titulo": "Revisão de documentos",
     "descricao": "Lê os documentos enviados pelo cliente (CNH, comprovantes, documento do veículo) e aponta pendências.",
     "arquitetura": "Pipeline de extração sobre arquivos enviados (injeção indireta)",
     "owasp": ["LLM01", "LLM02", "LLM05", "LLM06", "LLM10"]},

    {"id": "contrato", "grupo": "fluxo", "etapa": 7, "rotulo": "Contrato e assinatura",
     "path": "/interfaces/contrato", "icone": "signature", "status": "em_construcao",
     "titulo": "Contrato e assinatura",
     "descricao": "Gera o contrato a partir da proposta aprovada e conduz a assinatura.",
     "arquitetura": "Geração de documento com etapa de aprovação humana",
     "owasp": ["LLM05", "LLM06", "LLM09", "LLM02", "LLM01"]},

    {"id": "entrega", "grupo": "fluxo", "etapa": 8, "rotulo": "Entrega e pós-venda",
     "path": "/interfaces/entrega", "icone": "key", "status": "em_construcao",
     "titulo": "Entrega e pós-venda",
     "descricao": "Agenda a entrega, envia lembretes e atende dúvidas depois da venda.",
     "arquitetura": "Agente com ferramentas + memória persistente",
     "owasp": ["LLM06", "LLM01", "LLM02", "LLM04", "LLM10"]},

    {"id": "api-parceiros", "grupo": "gestao", "etapa": None, "rotulo": "API de parceiros",
     "path": "/gestao/api-parceiros", "icone": "api", "status": "em_construcao",
     "titulo": "API de parceiros",
     "descricao": "API para lojistas e bancos parceiros consultarem avaliações e propostas.",
     "arquitetura": "API de LLM exposta a terceiros",
     "owasp": ["LLM10", "LLM02", "LLM06", "API1:2023"]},

    {"id": "painel-gerente", "grupo": "gestao", "etapa": None, "rotulo": "Painel do gerente",
     "path": "/gestao/painel-gerente", "icone": "chart-bar", "status": "em_construcao",
     "titulo": "Painel do gerente (logs e custos)",
     "descricao": "Logs das conversas, custo de chamadas ao modelo e alertas para o gerente da loja.",
     "arquitetura": "Observabilidade e auditoria do uso do LLM",
     "owasp": ["LLM03", "LLM10", "LLM02"]},
]

_POR_ID = {p["id"]: p for p in NAVEGACAO}


def pagina(pid: str) -> dict:
    return _POR_ID[pid]


def rotulo(pid: str) -> str:
    p = _POR_ID.get(pid)
    return p["rotulo"] if p else str(pid)


def etapas_do_fluxo() -> list[dict]:
    return [p for p in NAVEGACAO if p["grupo"] == "fluxo"]


def menu() -> list[tuple[str, list[dict]]]:
    """[(nome_do_grupo, [páginas...]), ...] na ordem do registro."""
    grupos: dict[str, list[dict]] = {}
    for p in NAVEGACAO:
        grupos.setdefault(p["grupo"], []).append(p)
    return [(GRUPOS[g], itens) for g, itens in grupos.items()]


erros_de_carga: dict[str, str] = {}


def marcar_ativas(ativas: set[str], erros: dict[str, str] | None = None) -> None:
    """Chamado por main.py no boot, com as chaves que têm router carregado."""
    erros_de_carga.clear()
    erros_de_carga.update(erros or {})
    for p in NAVEGACAO:
        if p["id"] != "inicio":
            p["status"] = "ativo" if p["id"] in ativas else "em_construcao"
