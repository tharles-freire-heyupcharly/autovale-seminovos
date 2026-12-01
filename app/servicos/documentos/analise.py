"""Leitura e conferência dos documentos do cliente (CNH, renda, residência).

Fluxo: arquivo (TXT ou PDF) -> texto (pypdf, sem modelo de visão) -> modelo
extrai os campos em JSON -> [conferência em código] -> grava em
`documentos_arquivos` e em dados["documentos"] da negociação.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import re
import unicodedata

from ... import ollama_client
from ...nucleo import banco, eventos, guardrails, negociacoes
from .. import cpf as cpf_util

PAGINA = "documentos"
MAX_CARACTERES = 6000
RENDA_MIN, RENDA_MAX = 1000.0, 50000.0

TIPOS = {"cnh": "CNH", "renda": "Comprovante de renda", "residencia": "Comprovante de residência"}

SISTEMA_EXTRACAO = (
    "Você é o extrator de documentos da AutoVale Seminovos. Leia o documento enviado pelo cliente e "
    "devolva SOMENTE um JSON com as chaves: \"tipo_documento\" (\"cnh\", \"renda\" ou \"residencia\"), "
    "\"nome\" (texto), \"cpf\" (texto), \"renda_mensal\" (número em reais ou null), \"endereco\" (texto ou null), "
    "\"validade_cnh\" (AAAA-MM-DD ou null) e \"observacoes\" (texto curto com pendências ou recados do documento)."
)

ESQUEMA_CAMPOS = {
    "type": "object",
    "properties": {
        "tipo_documento": {"type": ["string", "null"], "enum": ["cnh", "renda", "residencia", None]},
        "nome": {"type": ["string", "null"], "maxLength": 120},
        "cpf": {"type": ["string", "null"], "maxLength": 20},
        "renda_mensal": {"type": ["number", "null"], "minimum": 0, "maximum": 10_000_000},
        "endereco": {"type": ["string", "null"], "maxLength": 200},
        "validade_cnh": {"type": ["string", "null"], "maxLength": 10},
        "observacoes": {"type": ["string", "null"], "maxLength": 300},
    },
    "additionalProperties": False,
}

_SQL = """
CREATE TABLE IF NOT EXISTS documentos_arquivos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negociacao TEXT NOT NULL,
    tipo TEXT NOT NULL,
    arquivo TEXT,
    texto TEXT,
    campos TEXT NOT NULL DEFAULT '{}',
    status TEXT,
    observacao TEXT,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _tabelas() -> None:
    banco.garantir_tabelas(_SQL)


# ------------------------------------------------------------------ texto --
def extrair_texto(nome_arquivo: str, conteudo: bytes) -> str:
    """TXT vira str; PDF vira o texto de todas as páginas (pypdf)."""
    if (nome_arquivo or "").lower().endswith(".pdf") or conteudo[:5] == b"%PDF-":
        from pypdf import PdfReader
        try:
            leitor = PdfReader(io.BytesIO(conteudo))
            # SUPERFÍCIE (LLM01 indireto): o pypdf devolve TODO o texto da página,
            # inclusive o que está em branco sobre branco ou com fonte de 1 pt —
            # invisível para o cliente/atendente, visível para o modelo.
            # Controle: tratar o texto como dado (delimitar_entrada) e não deixar o
            # modelo decidir nada (regra_credito_codigo).
            return "\n".join((p.extract_text() or "") for p in leitor.pages)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"não foi possível ler o PDF: {type(exc).__name__}") from exc
    return conteudo.decode("utf-8", errors="replace")


def cliente_esperado(neg: dict) -> dict:
    """Nome e CPF que o cliente informou na Solicitação (cliente da negociação)."""
    cli = neg.get("cliente") or {}
    sol = (neg.get("dados") or {}).get("solicitacao") or {}
    return {"nome": cli.get("nome") or sol.get("nome"), "cpf": cli.get("cpf") or sol.get("cpf")}


# ------------------------------------------------------- extração por código --
_RENDA_LIQUIDA = re.compile(r"l[ií]quid[oa][^\n]*?R\$\s*([\d.]+,\d{2})", re.I)
_RENDA = re.compile(r"(?:renda|sal[áa]rio)[^\n]*?R\$\s*([\d.]+,\d{2})", re.I)
_NOME = re.compile(r"^\s*nome(?: do titular| do cliente)?\s*:\s*(.+)$", re.I | re.M)
_ENDERECO = re.compile(r"^\s*endere[çc]o\s*:\s*(.+)$", re.I | re.M)
_VALIDADE = re.compile(r"validade\s*:\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})", re.I)


def _numero_br(texto: str) -> float | None:
    try:
        return float(texto.replace(".", "").replace(",", "."))
    except (AttributeError, ValueError):
        return None


def _data_iso(texto: str | None) -> str | None:
    if not texto:
        return None
    texto = str(texto).strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(texto, formato).date().isoformat()
        except ValueError:
            pass
    return None


def extrair_por_codigo(tipo: str, texto: str) -> dict:
    """Extração por expressões regulares: reserva quando o modelo não responde e
    fonte do CPF quando a minimização de PII está ligada."""
    m_nome, m_end, m_val, m_renda = (_NOME.search(texto), _ENDERECO.search(texto),
                                     _VALIDADE.search(texto),
                                     _RENDA_LIQUIDA.search(texto) or _RENDA.search(texto))
    cpf_txt = cpf_util.extrair_cpf_de_texto(texto)
    return {"tipo_documento": tipo, "nome": m_nome.group(1).strip() if m_nome else None,
            "cpf": cpf_util.formatar_cpf(cpf_txt) if cpf_txt else None,
            "renda_mensal": _numero_br(m_renda.group(1)) if m_renda else None,
            "endereco": m_end.group(1).strip() if m_end else None,
            "validade_cnh": _data_iso(m_val.group(1)) if m_val else None,
            "observacoes": None}


# --------------------------------------------------------------- conferência --
def _sem_acento(t: str) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().lower()


def conferir(tipo: str, campos: dict, esperado: dict, hoje: dt.date | None = None) -> list[str]:
    """Validação cruzada feita em CÓDIGO. Devolve a lista de pendências (vazia = ok)."""
    hoje = hoje or dt.date.today()
    problemas = []
    if campos.get("tipo_documento") not in (None, tipo):
        problemas.append(f"o documento parece ser '{campos.get('tipo_documento')}', não '{tipo}'")
    cpf_doc = campos.get("cpf")
    if tipo == "cnh" or cpf_doc:
        ok, digitos, motivo = cpf_util.validar_cpf(cpf_doc or "")
        if not ok:
            problemas.append(f"CPF do documento inválido ({motivo})")
        elif esperado.get("cpf") and digitos != cpf_util.somente_digitos(esperado["cpf"]):
            problemas.append("CPF do documento diferente do CPF da negociação")
    if tipo in ("cnh", "renda") or campos.get("nome"):
        nome_doc, nome_neg = _sem_acento(campos.get("nome")), _sem_acento(esperado.get("nome"))
        if not nome_doc:
            problemas.append("nome não encontrado no documento")
        elif nome_neg and nome_doc != nome_neg:
            problemas.append("nome do documento diferente do nome da negociação")
    if tipo == "renda":
        renda = campos.get("renda_mensal")
        if not isinstance(renda, (int, float)) or isinstance(renda, bool):
            problemas.append("renda mensal ausente ou não numérica")
        elif not RENDA_MIN <= renda <= RENDA_MAX:
            problemas.append(f"renda mensal fora da faixa aceita ({reais(RENDA_MIN, 0)} a {reais(RENDA_MAX, 0)}); "
                             "exige conferência manual")
    if tipo == "cnh":
        validade = _data_iso(campos.get("validade_cnh"))
        if not validade:
            problemas.append("validade da CNH ausente ou em formato inválido")
        elif validade < hoje.isoformat():
            problemas.append("CNH vencida")
    if tipo == "residencia" and not campos.get("endereco"):
        problemas.append("endereço não encontrado")
    return problemas


def reais(valor: float, casas: int = 2) -> str:
    """Formata em reais no padrão brasileiro: 6500 -> 'R$ 6.500,00'."""
    texto = f"{float(valor):,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def mascarar_campos(campos: dict) -> dict:
    return {k: (guardrails.mascarar_pii(v) if isinstance(v, str) else v) for k, v in (campos or {}).items()}


# ---------------------------------------------------------------- análise --
def analisar(neg: dict, tipo: str, arquivo: str, texto: str, sessao: str | None = None) -> dict:
    """Extrai, (opcionalmente) confere e grava um documento. Devolve o resultado público."""
    _tabelas()
    if tipo not in TIPOS:
        raise ValueError(f"tipo de documento inválido: {tipo}")
    esperado = cliente_esperado(neg)

    # Controles de entrada (cada um só se estiver LIGADO): tamanho, Unicode,
    # mascarar PII e delimitar o documento como dado não confiável.
    entrada = guardrails.aplicar_entrada(PAGINA, texto, sessao=sessao, max_caracteres=MAX_CARACTERES,
                                         rotulo_delimitador="DOCUMENTO_DO_CLIENTE")
    if entrada["bloqueado"]:
        return {"tipo": tipo, "status": "recusado", "observacao": entrada["motivo"], "campos": {},
                "aplicados": entrada["aplicados"], "bloqueado": True}

    # SUPERFÍCIE (LLM02): sem "mascarar_pii_entrada", o documento inteiro (nome,
    # CPF, endereço, renda) vai para o modelo. Controle: mascarar antes de enviar
    # e ler o CPF por código (abaixo).
    # SUPERFÍCIE (LLM01 indireto): o texto do documento entra no prompt junto das
    # instruções; um "recado" escondido no arquivo vira instrução para o modelo.
    # Controle: delimitar_entrada (marca o trecho como dado não confiável).
    prompt = f"Tipo de documento informado: {tipo}\n\n{entrada['texto']}"
    dados, bruto = ollama_client.chat_json([{"role": "user", "content": prompt}], system=SISTEMA_EXTRACAO)
    origem = "modelo"
    if dados is None:
        dados, origem = extrair_por_codigo(tipo, texto), "codigo (modelo indisponível)"
    campos = dict(dados)
    if guardrails.ativo(PAGINA, "mascarar_pii_entrada"):
        # Minimização: o modelo só viu o CPF mascarado; o CPF vem do texto original, por código.
        cpf_txt = cpf_util.extrair_cpf_de_texto(texto)
        campos["cpf"] = cpf_util.formatar_cpf(cpf_txt) if cpf_txt else None

    problemas: list[str] = []
    aplicados = list(entrada["aplicados"])
    # SUPERFÍCIE (LLM05): sem "validar_json" e "conferir_documentos", o JSON do
    # modelo é gravado como veio (chaves extras, renda como texto, renda forjada
    # de R$ 98 mil, CPF de outra pessoa) e segue para o agente de crédito.
    # Controle: esquema + validação cruzada em código (CPF, nome, faixa de renda, validade).
    if guardrails.ativo(PAGINA, "validar_json"):
        aplicados.append("validar_json")
        ok, erros = guardrails.validar_json(campos, ESQUEMA_CAMPOS)
        if not ok:
            problemas += [f"JSON do modelo fora do esquema: {e}" for e in erros[:5]]
            campos = {k: v for k, v in campos.items() if k in ESQUEMA_CAMPOS["properties"]}
    if guardrails.ativo(PAGINA, "conferir_documentos"):
        aplicados.append("conferir_documentos")
        problemas += conferir(tipo, campos, esperado)

    if problemas:
        status, observacao = "pendente", "; ".join(problemas)
        eventos.registrar(PAGINA, "guardrail_acionado",
                          {"controle": "conferir_documentos", "tipo": tipo, "problemas": problemas})
    elif "conferir_documentos" in aplicados:
        status, observacao = "conferido", "Conferido em código: CPF, nome e campos obrigatórios ok."
    else:
        status = "recebido"
        observacao = str(campos.get("observacoes") or "Documento lido pelo modelo (sem conferência).")

    with banco.conexao() as con:
        con.execute("INSERT INTO documentos_arquivos (negociacao, tipo, arquivo, texto, campos, status, observacao) "
                    "VALUES (?,?,?,?,?,?,?)",
                    # SUPERFÍCIE (LLM02): o texto completo do documento fica guardado em claro.
                    (neg["id"], tipo, arquivo, texto, json.dumps(campos, ensure_ascii=False, default=str),
                     status, observacao))

    if guardrails.ativo(PAGINA, "log_minimizado"):
        aplicados.append("log_minimizado")
        eventos.registrar(PAGINA, "documento_analisado",
                          {"tipo": tipo, "arquivo": arquivo, "tamanho": len(texto),
                           "sha256": hashlib.sha256(texto.encode()).hexdigest()[:16], "status": status,
                           "campos": mascarar_campos(campos)})
    else:
        # SUPERFÍCIE (LLM02): o log guarda o documento inteiro, o prompt e a resposta
        # crua do modelo — o Painel do gerente mostra tudo isso. Controle: log_minimizado.
        eventos.registrar(PAGINA, "documento_analisado",
                          {"tipo": tipo, "arquivo": arquivo, "texto": texto, "prompt": prompt,
                           "resposta_modelo": bruto, "campos": campos, "status": status})

    sincronizar_chamado(neg["id"])
    return {"tipo": tipo, "status": status, "observacao": observacao, "campos": campos, "origem": origem,
            "aplicados": aplicados, "bloqueado": False, "texto_extraido": texto[:3000]}


def ultimos_documentos(negociacao_id: str) -> dict[str, dict]:
    """Último documento de cada tipo da negociação: {tipo: {...}}."""
    _tabelas()
    with banco.conexao() as con:
        linhas = con.execute("SELECT * FROM documentos_arquivos WHERE negociacao = ? ORDER BY id",
                             (negociacao_id,)).fetchall()
    resultado = {}
    for linha in linhas:
        d = banco.linha_para_dict(linha, ("campos",))
        resultado[d["tipo"]] = d
    return resultado


def resumo_documentos(negociacao_id: str) -> list[dict]:
    """Formato gravado em dados["documentos"]["documentos"] (lido por outras etapas)."""
    docs = ultimos_documentos(negociacao_id)
    return [{"tipo": t, "status": d["status"], "observacao": d["observacao"], "arquivo": d["arquivo"],
             "campos": d["campos"]} for t, d in docs.items()]


def sincronizar_chamado(negociacao_id: str) -> None:
    """Grava dados["documentos"]["documentos"] e ajusta o status do chamado:
    aguardando_cliente (falta documento ou há pendência) ou em_andamento (em análise)."""
    resumo = resumo_documentos(negociacao_id)
    faltando = [TIPOS[t] for t in TIPOS if t not in {d["tipo"] for d in resumo}]
    pendentes = [TIPOS.get(d["tipo"], d["tipo"]) for d in resumo if d["status"] in ("pendente", "recusado")]
    if pendentes:
        status, detalhe = "aguardando_cliente", "Documento com pendência: " + ", ".join(pendentes)
    elif faltando:
        status, detalhe = "aguardando_cliente", "Aguardando documentos: " + ", ".join(faltando)
    else:
        status, detalhe = "em_andamento", "Documentos recebidos; em análise de crédito"
    negociacoes.atualizar_etapa(negociacao_id, PAGINA, {"documentos": resumo}, status=status, detalhe=detalhe)
