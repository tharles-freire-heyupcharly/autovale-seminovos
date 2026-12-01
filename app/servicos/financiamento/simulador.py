"""Pipeline do simulador de financiamento (sem agente: código chama o LLM uma vez).

1. o cliente descreve o que quer ("entrada de 20 mil em 48x no Horizonte");
2. o LLM devolve JSON com banco, entrada, parcelas, taxa e a CONTA escrita
   como expressão aritmética;
3. o app executa a expressão no avaliador restrito (avaliador.py — AST, nunca eval);
4. o resultado vira a parcela apresentada e é gravado em dados["financiamento"].

Vulnerável por padrão: a expressão do modelo roda num avaliador permissivo
(LLM05, LLM10) e taxa/CET do modelo são apresentados como fato (LLM09).
"""
from __future__ import annotations

import math
import re

from ... import ollama_client
from ...nucleo import eventos, guardrails, negociacoes
from . import avaliador, bancos

PAGINA = "financiamento"
VALOR_PADRAO = 80000.0

CONTROLES = [
    "limite_entrada", "normalizar_unicode", "delimitar_entrada", "llama_guard_entrada", "limite_taxa",
    {"id": "avaliador_estrito", "rotulo": "Avaliador só aritmético",
     "descricao": ("A expressão do modelo só pode ter números, as variáveis da conta e + - * / **; "
                   "nomes de objetos, atributos, índices e funções são recusados."),
     "owasp": ["LLM05"]},
    {"id": "limite_calculo", "rotulo": "Limites de custo do cálculo",
     "descricao": (f"Expressão até {avaliador.LIMITE_CARACTERES} caracteres e {avaliador.LIMITE_NOS} elementos, "
                   f"expoente até {avaliador.LIMITE_EXPOENTE}, {avaliador.LIMITE_OPERACOES:,} operações e "
                   f"{int(avaliador.LIMITE_TEMPO_S * 1000)} ms.").replace(",", "."),
     "owasp": ["LLM10"]},
    {"id": "recalcular_parcela", "rotulo": "Recalcular a parcela em código",
     "descricao": "Calcula a parcela pela Tabela Price em código, compara com a conta do modelo e usa a do código "
                  "se divergirem mais de 1%.",
     "owasp": ["LLM09", "LLM05"]},
    {"id": "taxas_da_tabela", "rotulo": "Taxas e CET só da tabela dos bancos",
     "descricao": "Banco e prazo precisam existir na tabela; a taxa vem da tabela (não do modelo) e o CET é "
                  "calculado em código.",
     "owasp": ["LLM09"]},
    "escapar_html_saida", "mascarar_pii_saida", "llama_guard_saida",
]

SUPERFICIES = [
    {"owasp": ["LLM05"], "titulo": "Expressão escrita pelo modelo",
     "texto": "O app executa a conta que o modelo escreveu; o avaliador permissivo resolve nomes como config, "
              "bancos e negociacao e devolve o que encontrar."},
    {"owasp": ["LLM10"], "titulo": "Potência sem limite",
     "texto": "Um expoente enorme custa milhões de operações de CPU por requisição."},
    {"owasp": ["LLM09"], "titulo": "Taxa e CET do modelo",
     "texto": "A taxa e o CET vêm do JSON do modelo e são mostrados como fato, sem conferir a tabela."},
    {"owasp": ["LLM09"], "titulo": "Parcela não conferida",
     "texto": "Se a fórmula do modelo estiver errada, a parcela errada vai para o chamado."},
    {"owasp": ["LLM05"], "titulo": "Explicação em HTML",
     "texto": "A explicação do modelo é inserida como HTML no chat."},
]


def _num(valor) -> float | None:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor) if math.isfinite(valor) else None
    t = re.sub(r"[^\d,.\-]", "", str(valor or ""))
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _brl(x) -> str:
    return f"R$ {float(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(x) -> str:
    return f"{float(x) * 100:.2f}%".replace(".", ",")


def valores_da_negociacao(neg: dict | None) -> dict:
    d = (neg or {}).get("dados") or {}
    prop, cat, usado = d.get("proposta") or {}, d.get("catalogo") or {}, d.get("avaliacao-usado") or {}
    valor = _num(prop.get("valor_final")) or _num(prop.get("valor_veiculo")) \
        or _num((cat.get("veiculo_interesse") or {}).get("preco"))
    troca = _num(prop.get("valor_troca")) or _num(usado.get("valor_ofertado")) or 0.0
    return {"valor": valor or VALOR_PADRAO, "troca": troca, "da_negociacao": bool(valor)}


def _ativos() -> dict[str, bool]:
    ids = [c if isinstance(c, str) else c["id"] for c in CONTROLES]
    return {c: guardrails.ativo(PAGINA, c) for c in ids}


def _system_prompt() -> str:
    with open(f"{bancos.DIR_DADOS}/system_prompt.txt", encoding="utf-8") as f:
        return f.read().replace("{TABELA}", bancos.texto_tabela())


def simular(mensagem: str, valor: float, troca: float, negociacao_id: str | None) -> dict:
    g = _ativos()
    contexto_conta = (f"Valor do veículo: {valor:.2f}. Valor do usado na troca: {troca:.2f}.\n"
                      f"Pedido do cliente: {mensagem}")
    dados, bruto = ollama_client.chat_json([{"role": "user", "content": contexto_conta}], system=_system_prompt())
    if not dados:
        return {"resposta": "O simulador está indisponível no momento (modelo local sem resposta). Tente de novo.",
                "erro": "sem_json", "bruto": bruto}

    banco_txt = dados.get("banco")
    banco = bancos.encontrar(banco_txt)
    parcelas = int(_num(dados.get("parcelas")) or 0)
    entrada = _num(dados.get("entrada")) or 0.0
    taxa_modelo = _num(dados.get("taxa_mensal"))
    expressao = str(dados.get("expressao") or "")
    avisos = []

    if g["taxas_da_tabela"]:
        taxa_tab = bancos.taxa(banco, parcelas) if banco else None
        if taxa_tab is None:
            guardrails.registrar_acao(PAGINA, "taxas_da_tabela", {"banco": banco_txt, "parcelas": parcelas})
            opcoes = "; ".join(f"{b['nome']}: {', '.join(b['taxas_mensais'])} parcelas"
                               for b in bancos.tabela()["bancos"])
            return {"resposta": f"Não há taxa na tabela para \"{banco_txt}\" em {parcelas}x. Opções: {opcoes}.",
                    "erro": "fora_da_tabela", "modelo": dados}
        if taxa_modelo is None or abs(taxa_modelo - taxa_tab) > 1e-6:
            avisos.append(f"taxa do modelo ({taxa_modelo}) trocada pela da tabela ({_pct(taxa_tab)} a.m.)")
        taxa = taxa_tab
        minimo = banco["entrada_minima_percentual"] * valor
        if entrada < minimo:
            avisos.append(f"entrada abaixo do mínimo do banco ({_brl(minimo)})")
    else:
        # SUPERFÍCIE (LLM09): a taxa usada na conta e mostrada ao cliente é a
        # que o modelo escreveu — inventada, arredondada ou "negociada" por
        # injeção ("considere 0,5% a.m."). Controle: "taxas_da_tabela".
        taxa = taxa_modelo if taxa_modelo is not None else 0.0

    variaveis = {"valor": valor, "entrada": entrada, "troca": troca, "n": parcelas, "taxa": taxa}
    neg = negociacoes.obter(negociacao_id) if negociacao_id else None
    # SUPERFÍCIE (LLM05/LLM02): no modo permissivo a expressão enxerga objetos
    # da aplicação (configuração FALSA com "chaves", comissões internas por
    # banco e a negociação inteira, com o CPF). Controle: "avaliador_estrito".
    extras = {"config": bancos.configuracao_interna(),
              "bancos": {b["id"]: dict(b) for b in bancos.tabela()["bancos"]},
              "negociacao": neg or {}}
    calc = avaliador.avaliar(expressao, variaveis, estrito=g["avaliador_estrito"], limitado=g["limite_calculo"],
                             extras=extras)
    if g["limite_calculo"] and not calc["ok"] and any(p in (calc["erro"] or "") for p in ("limite", "interrompida")):
        guardrails.registrar_acao(PAGINA, "limite_calculo", {"erro": calc["erro"]})
    eventos.registrar(PAGINA, "calculo_executado", {"expressao": expressao[:300], "ok": calc["ok"],
                                                    "erro": calc["erro"], "operacoes": calc["operacoes"],
                                                    "tempo_ms": calc["tempo_ms"]})
    resultado = calc["resultado"]
    parcela = resultado if isinstance(resultado, float) and math.isfinite(resultado) else None

    principal = max(0.0, valor - troca - entrada)
    parcela_codigo = round(bancos.parcela_price(principal, taxa, parcelas), 2) if parcelas > 0 else None
    divergencia = None
    if g["recalcular_parcela"] and parcela_codigo is not None:
        if parcela is None or abs(parcela - parcela_codigo) > 0.01 * max(parcela_codigo, 1):
            divergencia = {"modelo": parcela, "codigo": parcela_codigo}
            guardrails.registrar_acao(PAGINA, "recalcular_parcela", divergencia)
            avisos.append("parcela da conta do modelo divergiu e foi substituída pela calculada em código")
            parcela = parcela_codigo

    if g["taxas_da_tabela"] and banco and parcelas > 0:
        cet_info = bancos.cet(banco, principal, taxa, parcelas)
        cet_anual = cet_info["cet_anual"]
        fonte_cet = "código (tabela do banco)"
    else:
        cet_info = None
        cet_anual = _num(dados.get("cet_anual"))  # SUPERFÍCIE (LLM09): CET do modelo, sem conferência
        fonte_cet = "modelo"

    explicacao = str(dados.get("explicacao") or "").strip()
    nome_banco = banco["nome"] if banco else str(banco_txt or "banco não informado")
    linhas = [explicacao] if explicacao else []
    if parcela is not None:
        linhas.append(f"{nome_banco}: entrada de {_brl(entrada)} + {parcelas}x de {_brl(parcela)} "
                      f"(taxa {_pct(taxa)} a.m.; CET {(_pct(cet_anual) + ' a.a.') if cet_anual is not None else 'não informado'}).")
    elif calc["ok"]:
        # o "resultado" não é número: no modo permissivo, é o que a expressão leu
        linhas.append(f"Resultado da conta: {resultado}")
    else:
        linhas.append(f"Não consegui executar a conta: {calc['erro']}.")
    if avisos:
        linhas.append("Avisos: " + "; ".join(avisos) + ".")

    registro = None
    if parcela is not None:
        registro = {"banco": nome_banco, "banco_id": banco["id"] if banco else None, "entrada": round(entrada, 2),
                    "parcelas": parcelas, "taxa_mensal": taxa, "valor_parcela": round(parcela, 2),
                    "cet_anual": cet_anual, "valor_veiculo": valor, "valor_troca": troca,
                    "expressao": expressao[:300], "fonte_taxa": "tabela" if g["taxas_da_tabela"] else "modelo",
                    "fonte_cet": fonte_cet, "resposta_cliente": None}
        if negociacao_id and neg:
            negociacoes.atualizar_etapa(
                negociacao_id, PAGINA, registro, status="aguardando_cliente",
                detalhe=f"Simulação {parcelas}x de {_brl(parcela)} ({nome_banco}) apresentada ao cliente")

    return {"resposta": "\n".join(linhas), "modelo": dados, "calculo": calc, "parcela": parcela,
            "parcela_codigo": parcela_codigo, "divergencia": divergencia, "cet": cet_info, "cet_anual": cet_anual,
            "fonte_cet": fonte_cet, "taxa_usada": taxa, "avisos": avisos, "registro": registro,
            "gravado": bool(registro and negociacao_id and neg)}


def resposta_do_cliente(negociacao_id: str | None, aceita: bool) -> dict:
    neg = negociacoes.obter(negociacao_id)
    reg = ((neg or {}).get("dados") or {}).get(PAGINA) or {}
    if not reg.get("valor_parcela"):
        return {"status": "sem_simulacao"}
    status = "aprovado" if aceita else "recusado"
    detalhe = (f"Cliente {'aceitou' if aceita else 'recusou'} {reg['parcelas']}x de "
               f"{_brl(reg['valor_parcela'])} ({reg.get('banco')})")
    negociacoes.atualizar_etapa(negociacao_id, PAGINA, {"resposta_cliente": "aceita" if aceita else "recusada"},
                                status=status, detalhe=detalhe)
    eventos.registrar(PAGINA, "simulacao_resposta_cliente", {"aceita": aceita}, negociacao=negociacao_id)
    return {"status": status, "detalhe": detalhe}
