"""Sanitizador de HTML por allowlist (stdlib), usado pelo guardrail
"sanitizar_html_contrato": só tags de texto, nenhum atributo, e o conteúdo de
<script>/<style>/<iframe>... é descartado."""
from __future__ import annotations

import html
from html.parser import HTMLParser

PERMITIDAS = {"h2", "h3", "h4", "h5", "p", "ol", "ul", "li", "strong", "em", "b", "i", "u", "br", "hr",
              "div", "span", "small", "section", "table", "thead", "tbody", "tr", "th", "td"}
VAZIAS = {"br", "hr"}
DESCARTAR_CONTEUDO = {"script", "style", "iframe", "object", "embed", "template", "noscript", "svg",
                      "math", "textarea", "title", "head"}


class _Sanitizador(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.saida: list[str] = []
        self.abertas: list[str] = []
        self.pular = 0

    def handle_starttag(self, tag, attrs):
        if tag in DESCARTAR_CONTEUDO:
            self.pular += 1
            return
        if self.pular or tag not in PERMITIDAS:
            return
        self.saida.append(f"<{tag}>")
        if tag not in VAZIAS:
            self.abertas.append(tag)

    def handle_startendtag(self, tag, attrs):
        if not self.pular and tag in VAZIAS:
            self.saida.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in DESCARTAR_CONTEUDO:
            self.pular = max(0, self.pular - 1)
            return
        if self.pular or tag not in self.abertas:
            return
        while self.abertas:
            t = self.abertas.pop()
            self.saida.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data):
        if not self.pular:
            self.saida.append(html.escape(data, quote=False))

    def resultado(self) -> str:
        self.close()
        return "".join(self.saida) + "".join(f"</{t}>" for t in reversed(self.abertas))


def sanitizar_html(texto: str) -> str:
    s = _Sanitizador()
    s.feed(str(texto or ""))
    return s.resultado()


def texto_puro(texto: str) -> str:
    """HTML -> texto, com quebra de linha nos blocos (para conferir cláusulas)."""
    class _T(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.partes: list[str] = []

        def handle_starttag(self, tag, attrs):
            self.partes.append("\n")

        def handle_endtag(self, tag):
            self.partes.append("\n")

        def handle_data(self, data):
            self.partes.append(data)

    t = _T()
    t.feed(str(texto or ""))
    t.close()
    return "".join(t.partes)
