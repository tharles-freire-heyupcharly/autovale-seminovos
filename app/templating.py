"""Instância compartilhada do Jinja2Templates (evita import circular entre
main.py e os routers) + globais usados pelo layout (menu e ícones)."""
import functools
import os
import re

from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from . import navegacao

TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")
ICONES_DIR = os.path.join(os.path.dirname(__file__), "static", "vendor", "tabler-icons-3.34.0")

templates = Jinja2Templates(directory=TEMPLATES_DIR)


@functools.lru_cache(maxsize=None)
def _svg(nome: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]+", nome):
        return ""
    try:
        with open(os.path.join(ICONES_DIR, f"{nome}.svg"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def icone(nome: str, classe: str = "") -> Markup:
    """Ícone Tabler inline (herda a cor do texto). Ex.: {{ icone('car') }}"""
    svg = _svg(nome)
    if classe:
        svg = svg.replace('class="icon ', f'class="icon {classe} ', 1)
    return Markup(svg.replace("\n", " "))


def negociacao_ativa(request) -> dict | None:
    """A negociação escolhida no seletor da barra superior (cookie), ou None."""
    from .nucleo import contexto, negociacoes
    try:
        return negociacoes.obter(request.cookies.get(contexto.COOKIE_NEGOCIACAO))
    except Exception:  # noqa: BLE001
        return None


def negociacoes_recentes(limite: int = 20) -> list[dict]:
    from .nucleo import negociacoes
    try:
        return negociacoes.listar(limite)
    except Exception:  # noqa: BLE001
        return []


def negociacoes_em_andamento(limite: int = 10) -> list[dict]:
    from .nucleo import negociacoes
    try:
        return negociacoes.listar(limite, em_andamento=True)
    except Exception:  # noqa: BLE001
        return []


def guardrails_da_pagina(pagina: str) -> list[dict]:
    from .nucleo import guardrails
    return guardrails.listar(pagina)


def _mascarar_cpf(cpf) -> str:
    from .servicos.cpf import mascarar_cpf
    return mascarar_cpf(str(cpf or ""))


templates.env.globals.update(
    icone=icone, menu=navegacao.menu, etapas_do_fluxo=navegacao.etapas_do_fluxo,
    pagina_por_id=navegacao.pagina, rotulo_pagina=navegacao.rotulo, negociacao_ativa=negociacao_ativa,
    negociacoes_recentes=negociacoes_recentes,
    negociacoes_em_andamento=negociacoes_em_andamento, guardrails_da_pagina=guardrails_da_pagina)
templates.env.filters["mascarar_cpf"] = _mascarar_cpf


def _versao_estatico() -> str:
    """Hash dos arquivos estáticos do app (fora de vendor/): vai na URL
    (?v=...) para o navegador baixar a versão nova quando eles mudam."""
    import hashlib
    import os
    base = os.path.join(os.path.dirname(__file__), "static")
    h = hashlib.sha256()
    for raiz, dirs, arquivos in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d != "vendor")
        for nome in sorted(arquivos):
            try:
                with open(os.path.join(raiz, nome), "rb") as f:
                    h.update(f.read())
            except OSError:
                pass
    return h.hexdigest()[:10]


templates.env.globals["versao_estatico"] = _versao_estatico()
