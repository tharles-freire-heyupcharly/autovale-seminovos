"""Descoberta automática dos routers de etapa em app/routers/.

Cada arquivo app/routers/<modulo>.py que expõe `router` (APIRouter) é incluído
no app. A chave da página no menu vem de `PAGINA = "<chave>"` no módulo (ou,
na falta dela, do nome do módulo com "_" trocado por "-"). Se a chave existe em
app/navegacao.py, a página passa a "ativo" e o cartão "Em construção" some.

Um router que falha ao importar NÃO derruba o app: o erro aparece no cartão
"Em construção" da página e em GET /api/status (útil com vários agentes
trabalhando ao mesmo tempo na mesma árvore).
"""
from __future__ import annotations

import importlib
import pkgutil
import traceback
from dataclasses import dataclass, field

IGNORAR = {"paginas"}  # routers do núcleo, incluídos à parte


@dataclass
class RouterEtapa:
    modulo: str
    pagina: str
    router: object = None
    erro: str | None = None
    rotas: list[str] = field(default_factory=list)


def carregar_routers(pacote: str = "app.routers") -> list[RouterEtapa]:
    pkg = importlib.import_module(pacote)
    encontrados = []
    for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda i: i.name):
        nome = info.name
        if nome.startswith("_") or nome in IGNORAR or info.ispkg:
            continue
        item = RouterEtapa(modulo=nome, pagina=nome.replace("_", "-"))
        try:
            mod = importlib.import_module(f"{pacote}.{nome}")
            item.pagina = getattr(mod, "PAGINA", item.pagina)
            item.router = getattr(mod, "router", None)
            if item.router is None:
                item.erro = "módulo sem `router`"
            else:
                item.rotas = [getattr(r, "path", "?") for r in item.router.routes]
        except Exception as exc:  # noqa: BLE001
            item.erro = f"{type(exc).__name__}: {exc}"
            print(f"[descoberta] falha ao importar app.routers.{nome}:\n{traceback.format_exc()}", flush=True)
        encontrados.append(item)
    return encontrados
