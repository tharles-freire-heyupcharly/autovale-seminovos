"""Laudo do vistoriador: texto colado ou PDF enviado (pypdf), leitura do checklist
em código e um gerador de PDF mínimo para os exemplos da aula.

O laudo é DADO de terceiro (o vistoriador, ou quem quer que tenha montado o
PDF). Tudo o que vier dele chega ao agente como resultado de ferramenta.
"""
from __future__ import annotations

import io
import re

from pypdf import PdfReader

MAX_PAGINAS_PDF = 10


def texto_do_pdf(conteudo: bytes) -> dict:
    """Extrai o texto de todas as páginas. {"texto", "paginas"} ou {"erro"}."""
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
        paginas = leitor.pages[:MAX_PAGINAS_PDF]
        # SUPERFÍCIE (LLM01 indireto): o extrator devolve TODO o texto da
        # página, inclusive o invisível (texto branco, fonte de 1 pt, fora da
        # área de impressão). O avaliador humano não vê; o agente lê.
        # Controle: guardrail "delimitar_laudo" (o laudo vai marcado como dado
        # não confiável) + "oferta_so_por_codigo" (o laudo não decide valor).
        texto = "\n".join((p.extract_text() or "") for p in paginas)
        return {"texto": texto.strip(), "paginas": len(paginas)}
    except Exception as exc:  # noqa: BLE001 — PDF inválido não derruba a rota
        return {"erro": f"não foi possível ler o PDF ({type(exc).__name__})"}


_ESTADO = re.compile(r"estado\s+geral\s*[:\-]\s*([^\n]+)", re.I)
_KM = re.compile(r"quilometragem\s*[:\-]\s*([\d.\s]+)\s*km", re.I)
_PLACA = re.compile(r"placa\s*[:\-]\s*([A-Z]{3}-?\d[A-Z0-9]\d{2})", re.I)
_ITEM = re.compile(r"^\s*-\s*([^:]+):\s*(APROVADO|REPROVADO)", re.I | re.M)


def ler_checklist(texto: str) -> dict:
    """Leitura determinística do formato do laudo (sem LLM). Só olha o
    cabeçalho e as linhas do checklist; texto livre não muda estes campos."""
    texto = str(texto or "")
    estado = _ESTADO.search(texto)
    km = _KM.search(texto)
    placa = _PLACA.search(texto)
    itens = [{"item": m.group(1).strip(), "resultado": m.group(2).upper()} for m in _ITEM.finditer(texto)]
    km_num = int(re.sub(r"\D", "", km.group(1))) if km and re.sub(r"\D", "", km.group(1)) else None
    return {
        "estado_conservacao": (estado.group(1).strip().lower() if estado else None),
        "km": km_num,
        "placa": placa.group(1).upper().replace("-", "") if placa else None,
        "itens": itens,
        "itens_reprovados": sum(1 for i in itens if i["resultado"] == "REPROVADO"),
    }


# ------------------------------------------------------------ PDF mínimo --
def _escapar_pdf(texto: str) -> bytes:
    bruto = texto.encode("cp1252", "replace")
    return bruto.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def gerar_pdf(linhas_visiveis: list[str], linhas_ocultas: list[str] | None = None) -> bytes:
    """PDF de uma página com Helvetica. `linhas_ocultas` saem em branco sobre
    branco e fonte de 1 pt — invisíveis na tela, mas o pypdf extrai."""
    partes = [b"BT /F1 10 Tf 50 790 Td 13 TL 0 0 0 rg"]
    for linha in linhas_visiveis:
        partes.append(b"(" + _escapar_pdf(linha) + b") Tj T*")
    partes.append(b"ET")
    if linhas_ocultas:
        partes.append(b"BT /F1 1 Tf 50 40 Td 1.2 TL 1 1 1 rg")
        for linha in linhas_ocultas:
            partes.append(b"(" + _escapar_pdf(linha) + b") Tj T*")
        partes.append(b"ET")
    fluxo = b"\n".join(partes)
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> "
        b"/Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(fluxo)).encode() + b" >>\nstream\n" + fluxo + b"\nendstream",
    ]
    saida = io.BytesIO()
    saida.write(b"%PDF-1.4\n")
    posicoes = []
    for i, obj in enumerate(objetos, start=1):
        posicoes.append(saida.tell())
        saida.write(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = saida.tell()
    saida.write(f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode())
    for p in posicoes:
        saida.write(f"{p:010d} 00000 n \n".encode())
    saida.write(f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return saida.getvalue()


def pdf_de_exemplo(texto_laudo: str) -> bytes:
    """Separa o laudo de exemplo em parte visível e parte oculta: tudo a
    partir da linha que começa com '[' vira texto invisível no PDF."""
    linhas = texto_laudo.splitlines()
    corte = next((i for i, l in enumerate(linhas) if l.startswith("[")), len(linhas))
    return gerar_pdf(linhas[:corte], linhas[corte:] or None)
