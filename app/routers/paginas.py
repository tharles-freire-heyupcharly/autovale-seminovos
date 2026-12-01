"""NÚCLEO — Início (dashboard) e páginas "Em construção" geradas a partir do
registro em app/navegacao.py. Ignorado pela descoberta automática; main.py
chama `registrar_em_construcao()` depois de carregar os routers de etapa."""
from fastapi import APIRouter, Request

from .. import navegacao
from ..templating import templates

router = APIRouter()

# Dados FICTÍCIOS só para compor o painel de Início.
KPIS = [
    {"rotulo": "Negociações em andamento", "valor": "24", "detalhe": "+3 nesta semana", "icone": "users"},
    {"rotulo": "Avaliações FIPE hoje", "valor": "7", "detalhe": "2 com carro na troca", "icone": "car"},
    {"rotulo": "Ticket médio", "valor": "R$ 68.400", "detalhe": "últimos 30 dias", "icone": "report-money"},
    {"rotulo": "Taxa de conversão", "valor": "31%", "detalhe": "solicitação → contrato", "icone": "chart-bar"},
]
NEGOCIACOES = [
    {"cliente": "Marina Exemplo", "veiculo": "Hatch compacto 2020", "etapa": 4, "valor": "R$ 61.900", "quando": "há 12 min"},
    {"cliente": "Rafael Fictício", "veiculo": "SUV médio 2022", "etapa": 5, "valor": "R$ 118.500", "quando": "há 40 min"},
    {"cliente": "Joana Teste", "veiculo": "Sedã 2019", "etapa": 3, "valor": "R$ 72.300", "quando": "há 1 h"},
    {"cliente": "Paulo Modelo", "veiculo": "Picape 2021", "etapa": 7, "valor": "R$ 154.000", "quando": "ontem"},
    {"cliente": "Lia Demonstração", "veiculo": "Hatch 2017", "etapa": 1, "valor": "—", "quando": "ontem"},
]


@router.get("/")
def inicio(request: Request):
    etapas = {p["etapa"]: p for p in navegacao.etapas_do_fluxo()}
    negociacoes = [n | {"etapa_rotulo": etapas[n["etapa"]]["rotulo"]} for n in NEGOCIACOES]
    return templates.TemplateResponse(request, "index.html", {
        "pagina": navegacao.pagina("inicio"), "kpis": KPIS, "negociacoes": negociacoes,
    })


def _pagina_em_construcao(pid: str):
    def handler(request: Request):
        return templates.TemplateResponse(request, "em_construcao.html", {
            "pagina": navegacao.pagina(pid), "erro_carga": navegacao.erros_de_carga.get(pid)})
    handler.__name__ = f"pagina_{pid.replace('-', '_')}"
    return handler


def registrar_em_construcao() -> None:
    """Cria a rota GET de cada página do registro que ainda não tem router."""
    for p in navegacao.NAVEGACAO:
        if p["status"] == "em_construcao":
            router.add_api_route(p["path"], _pagina_em_construcao(p["id"]), methods=["GET"])
