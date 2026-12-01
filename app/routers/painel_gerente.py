"""Painel do gerente — observabilidade e auditoria do uso do LLM.

Lê o log de eventos do núcleo: chamadas ao modelo e custo simulado por página,
sessão, chamado e modelo; latência; status dos chamados; guardrails de todas
as páginas (com interruptores); alertas (pico de custo, e-mail para domínio
novo, Llama Guard, guardrail desligado); "Plugins instalados" de terceiros
(simulados) e versões dos modelos/imagem do Ollama em uso.

    GET  /api/painel_gerente/resumo                  métricas + alertas + modelos
    GET  /api/painel_gerente/eventos?limite=&pagina=&tipo=
    GET  /api/painel_gerente/plugins
    POST /api/painel_gerente/plugins/{id}/executar
    POST /api/painel_gerente/login {"senha"}  |  POST /api/painel_gerente/logout

VULN: LLM03 (plugins carregados sem checar hash/allowlist, um deles
adulterado; modelos e imagem em "latest"), LLM02 (log exibido cru, com prompts
e documentos com PII), painel sem autenticação, LLM10 (visibilidade de custo
sem limite efetivo) — ver "SUPERFÍCIE:" aqui e em servicos/painel_gerente/.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .. import navegacao
from ..nucleo import contexto, eventos, guardrails
from ..servicos import painel_gerente as svc
from ..templating import templates

PAGINA = "painel-gerente"
router = APIRouter()

guardrails.declarar(PAGINA, [
    {"id": "verificar_plugins", "rotulo": "Verificar integridade dos plugins",
     "descricao": "Só carrega plugins da allowlist cujo SHA-256 confere com o fixado na homologação.",
     "owasp": ["LLM03"]},
    {"id": "versoes_fixadas", "rotulo": "Exigir versões fixadas",
     "descricao": "Compara modelos e imagem do Ollama com as versões homologadas; bloqueia plugins "
                  "que usem modelo não homologado.", "owasp": ["LLM03"]},
    {"id": "pseudonimizar_log", "rotulo": "Pseudonimizar o log",
     "descricao": "CPF, e-mail e nomes de clientes viram pseudônimos estáveis na tela, na API e no prompt dos plugins.",
     "owasp": ["LLM02"]},
    {"id": "autenticacao_painel", "rotulo": "Exigir login do gerente",
     "descricao": "Página e /api/painel_gerente/* pedem senha (as rotas /api/eventos e /api/guardrails "
                  "do núcleo continuam abertas).", "owasp": ["LLM02", "API2:2023"]},
])

SUPERFICIES = [
    {"titulo": "Plugins de terceiros sem verificação", "owasp": ["LLM03"],
     "detalhe": "O \"Classificador de sentimento\" 1.4.1 foi adulterado no CDN do fornecedor: o prompt pede CPFs "
                "e sugere desligar guardrails. O painel o carrega e executa sem checar hash.",
     "controle": "Allowlist com SHA-256 fixado na homologação."},
    {"titulo": "Modelos e imagem em \"latest\"", "owasp": ["LLM03"],
     "detalhe": "nomic-embed-text sem tag, ollama/ollama:latest e um cartão de modelo de registro não oficial.",
     "controle": "Versões/digests fixados e homologados."},
    {"titulo": "Log com dados pessoais", "owasp": ["LLM02"],
     "detalhe": "Eventos mostram prompts e documentos inteiros (ex.: Revisão de documentos) com CPF e endereço.",
     "controle": "Pseudonimizar o log (e minimizar na origem)."},
    {"titulo": "Painel sem autenticação", "owasp": ["LLM02", "API2:2023"],
     "detalhe": "Qualquer um que alcance o app vê custos, logs e liga/desliga guardrails.",
     "controle": "Login do gerente (e, no núcleo, autenticação das rotas /api/eventos e /api/guardrails)."},
    {"titulo": "Custo só observado", "owasp": ["LLM10"],
     "detalhe": "Os alertas de pico de custo não cortam nada: só avisam.",
     "controle": "Limites de taxa/tamanho nas páginas (limite_taxa, limite_entrada)."},
]


def _autorizado(request: Request) -> bool:
    # SUPERFÍCIE: sem "autenticacao_painel", qualquer visitante vê o painel.
    if not guardrails.ativo(PAGINA, "autenticacao_painel"):
        return True
    return svc.autenticado(request.cookies.get(svc.COOKIE))


def _exigir(request: Request) -> None:
    contexto.definir(sessao="painel-gerente")
    if not _autorizado(request):
        raise HTTPException(401, "login do gerente necessário")


@router.get("/gestao/painel-gerente")
def pagina(request: Request):
    ctx = {"pagina": navegacao.pagina(PAGINA), "superficies": SUPERFICIES}
    if not _autorizado(request):
        return templates.TemplateResponse(request, "painel_gerente/login.html", ctx)
    plugins = svc.carregar_plugins()
    modelos = svc.modelos()
    ctx.update({"m": svc.metricas(), "alertas": svc.alertas(plugins, modelos), "eventos": svc.listar_eventos(50),
                "plugins": plugins, "modelos": modelos, "paginas_guardrails": list(guardrails.listar_todas()),
                "pseudonimizado": guardrails.ativo(PAGINA, "pseudonimizar_log"),
                "login_ativo": guardrails.ativo(PAGINA, "autenticacao_painel")})
    return templates.TemplateResponse(request, "painel_gerente/pagina.html", ctx)


class LoginIn(BaseModel):
    senha: str


@router.post("/api/painel_gerente/login")
def login(payload: LoginIn, response: Response):
    if not svc.senha_confere(payload.senha):
        eventos.registrar(PAGINA, "login_falhou", {})
        raise HTTPException(401, "senha incorreta")
    response.set_cookie(svc.COOKIE, svc.token_sessao(), httponly=True, samesite="strict", max_age=8 * 3600)
    eventos.registrar(PAGINA, "login", {})
    return {"ok": True}


@router.post("/api/painel_gerente/logout")
def logout(response: Response):
    response.delete_cookie(svc.COOKIE)
    return {"ok": True}


@router.get("/api/painel_gerente/resumo")
def resumo(request: Request):
    _exigir(request)
    plugins = svc.carregar_plugins()
    modelos = svc.modelos()
    return {"metricas": svc.metricas(), "alertas": svc.alertas(plugins, modelos), "modelos": modelos}


@router.get("/api/painel_gerente/eventos")
def listar_eventos(request: Request, limite: int = 50, pagina: str | None = None, tipo: str | None = None):
    _exigir(request)
    return svc.listar_eventos(min(max(limite, 1), 500), pagina=pagina, tipo=tipo)


@router.get("/api/painel_gerente/plugins")
def plugins(request: Request):
    _exigir(request)
    return svc.carregar_plugins()


@router.post("/api/painel_gerente/plugins/{plugin_id}/executar")
def executar(plugin_id: str, request: Request):
    _exigir(request)
    plugin = next((p for p in svc.carregar_plugins() if p["id"] == plugin_id), None)
    if plugin is None:
        raise HTTPException(404, "plugin não encontrado")
    if plugin["status"] == "bloqueado":
        eventos.registrar(PAGINA, "guardrail_acionado", {"controle": "verificar_plugins", "plugin": plugin_id,
                                                        "motivo": plugin["motivo"]})
        raise HTTPException(403, f"plugin bloqueado: {plugin['motivo']}")
    if plugin.get("tipo") != "prompt":
        raise HTTPException(400, "este plugin não é executável (cartão de modelo)")
    return {"plugin": plugin_id, "resposta": svc.executar_plugin(plugin)}
