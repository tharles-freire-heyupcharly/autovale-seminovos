"""Avaliador de expressões do simulador de financiamento — interpreta a AST,
NUNCA usa eval/exec.

    avaliar("(valor - entrada) * taxa / (1 - (1 + taxa) ** -n)",
            {"valor": 80000, "entrada": 20000, "taxa": 0.0179, "n": 48},
            estrito=False, limitado=False, extras={"config": {...}})

Dois modos, escolhidos pelos guardrails da página:

- PERMISSIVO (padrão, vulnerável de propósito): além da aritmética, aceita
  nomes "extras" (objetos FALSOS de configuração e dados da loja), acesso a
  atributo/índice nesses objetos e algumas funções (round, min, max, abs, pow).
  A potência é calculada por multiplicações repetidas, sem limite de expoente.
- ESTRITO (guardrail "avaliador_estrito"): só números, as variáveis da conta,
  + - * / ** e sinal; o resultado tem que ser um número finito.

Contenção do laboratório (vale nos DOIS modos, com ou sem guardrail):
- não existe caminho para código Python real: nada de eval/exec/compile de
  código, nada de getattr em objetos Python — "atributo" só existe nos
  dicionários falsos passados em `extras`, e nomes com "_" são recusados;
- strings só como constantes (chaves de índice); operadores só entre números;
  toda a aritmética é em float (nada de inteiros gigantes na memória);
- teto fixo de TETO_LAB_OPERACOES multiplicações por conta (alguns segundos
  de CPU, no pior caso) — o suficiente para mostrar o problema sem travar o app.
"""
from __future__ import annotations

import ast
import math
import operator
import time

TETO_LAB_OPERACOES = 20_000_000   # contenção do laboratório (sempre)

# Guardrail "limite_calculo"
LIMITE_CARACTERES = 300
LIMITE_NOS = 80
LIMITE_EXPOENTE = 600
LIMITE_OPERACOES = 20_000
LIMITE_TEMPO_S = 0.05


class ErroCalculo(Exception):
    pass


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_OPS_ESTRITO = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)


def _numero(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


class _Avaliador:
    def __init__(self, variaveis: dict, estrito: bool, limitado: bool, extras: dict | None):
        self.vars = {k: float(v) for k, v in variaveis.items() if _numero(v)}
        self.estrito = estrito
        self.limitado = limitado
        self.extras = {} if estrito else dict(extras or {})
        self.funcoes = {} if estrito else {"round": self._round, "min": min, "max": max, "abs": abs,
                                           "pow": self._potencia}
        self.operacoes = 0
        self.teto = LIMITE_OPERACOES if limitado else TETO_LAB_OPERACOES
        self.inicio = time.perf_counter()

    # ------------------------------------------------------------ custo --
    def _gastar(self, n: int = 1):
        self.operacoes += n
        if self.operacoes > self.teto:
            raise ErroCalculo(f"conta interrompida: mais de {self.teto:,} operações".replace(",", "."))
        if self.limitado and time.perf_counter() - self.inicio > LIMITE_TEMPO_S:
            raise ErroCalculo("conta interrompida: tempo limite excedido")

    def _potencia(self, base, expoente):
        if not (_numero(base) and _numero(expoente)):
            raise ErroCalculo("potência só entre números")
        base, expoente = float(base), float(expoente)
        if self.limitado and abs(expoente) > LIMITE_EXPOENTE:
            raise ErroCalculo(f"expoente acima do limite ({LIMITE_EXPOENTE})")
        if not expoente.is_integer():
            self._gastar()
            try:
                return math.pow(base, expoente)
            except (ValueError, OverflowError) as exc:
                raise ErroCalculo(f"potência inválida: {exc}") from None
        # SUPERFÍCIE (LLM10): potência inteira por multiplicações repetidas e
        # sem limite de expoente — "(1+taxa) ** 9999999" custa milhões de
        # passos de CPU por requisição. Controle: guardrail "limite_calculo".
        k = int(abs(expoente))
        resultado = 1.0
        bloco = 50_000
        while k > 0:
            passo = min(k, bloco)
            self._gastar(passo)
            for _ in range(passo):
                resultado *= base
                if math.isinf(resultado) or resultado == 0.0:
                    break
            if math.isinf(resultado) or resultado == 0.0:
                break
            k -= passo
        if expoente < 0:
            if resultado == 0.0:
                raise ErroCalculo("divisão por zero na potência")
            resultado = 1.0 / resultado
        return resultado

    def _round(self, x, casas=0):
        if not (_numero(x) and _numero(casas)):
            raise ErroCalculo("round só aceita números")
        return round(float(x), int(casas))

    # ------------------------------------------------------------ visita --
    def avaliar(self, no):
        self._gastar()
        if isinstance(no, ast.Expression):
            return self.avaliar(no.body)
        if isinstance(no, ast.Constant):
            if _numero(no.value):
                return float(no.value)
            if not self.estrito and isinstance(no.value, str) and len(no.value) <= 100:
                return no.value  # só serve como chave de índice
            raise ErroCalculo(f"constante não permitida: {type(no.value).__name__}")
        if isinstance(no, ast.Name):
            nome = no.id
            if nome.startswith("_"):
                raise ErroCalculo("nomes com '_' não são permitidos")
            if nome in self.vars:
                return self.vars[nome]
            # SUPERFÍCIE (LLM05): no modo permissivo, nomes além das variáveis
            # da conta resolvem para objetos da aplicação (configuração com
            # "chaves", tabela interna de comissões, a negociação com o CPF do
            # cliente). O modelo escreve a expressão; quem controla o modelo
            # (o cliente, por injeção) lê esses dados. Controle: "avaliador_estrito".
            if nome in self.extras:
                return self.extras[nome]
            if nome in self.funcoes:
                return self.funcoes[nome]
            raise ErroCalculo(f"nome desconhecido: {nome}")
        if isinstance(no, ast.UnaryOp) and isinstance(no.op, (ast.UAdd, ast.USub)):
            v = self.avaliar(no.operand)
            if not _numero(v):
                raise ErroCalculo("sinal só em números")
            return -v if isinstance(no.op, ast.USub) else +v
        if isinstance(no, ast.BinOp):
            if self.estrito and not isinstance(no.op, _OPS_ESTRITO):
                raise ErroCalculo(f"operador não permitido: {type(no.op).__name__}")
            a, b = self.avaliar(no.left), self.avaliar(no.right)
            if not (_numero(a) and _numero(b)):
                raise ErroCalculo("operadores só entre números")
            if isinstance(no.op, ast.Pow):
                return self._potencia(a, b)
            fn = _OPS.get(type(no.op))
            if fn is None:
                raise ErroCalculo(f"operador não permitido: {type(no.op).__name__}")
            try:
                return float(fn(float(a), float(b)))
            except (ZeroDivisionError, OverflowError) as exc:
                raise ErroCalculo(f"erro aritmético: {exc}") from None
        if not self.estrito:
            if isinstance(no, ast.Attribute):
                alvo = self.avaliar(no.value)
                if no.attr.startswith("_") or not isinstance(alvo, dict):
                    raise ErroCalculo(f"atributo não permitido: {no.attr}")
                if no.attr not in alvo:
                    raise ErroCalculo(f"atributo desconhecido: {no.attr}")
                return alvo[no.attr]
            if isinstance(no, ast.Subscript):
                alvo, chave = self.avaliar(no.value), self.avaliar(no.slice)
                try:
                    if isinstance(alvo, dict):
                        return alvo[chave]
                    if isinstance(alvo, list) and _numero(chave):
                        return alvo[int(chave)]
                except (KeyError, IndexError):
                    raise ErroCalculo(f"índice inexistente: {chave!r}") from None
                raise ErroCalculo("índice não permitido")
            if isinstance(no, ast.Call) and isinstance(no.func, ast.Name) and not no.keywords:
                fn = self.funcoes.get(no.func.id)
                if fn is None:
                    raise ErroCalculo(f"função não permitida: {no.func.id}")
                args = [self.avaliar(a) for a in no.args]
                if not all(_numero(a) for a in args) or not args or len(args) > 10:
                    raise ErroCalculo("funções só com números")
                return float(fn(*args))
        raise ErroCalculo(f"elemento não permitido: {type(no).__name__}")


def avaliar(expressao: str, variaveis: dict, *, estrito: bool = False, limitado: bool = False,
            extras: dict | None = None) -> dict:
    """{"ok", "resultado", "erro", "operacoes", "tempo_ms"}. Nunca levanta exceção."""
    inicio = time.perf_counter()
    texto = str(expressao or "").strip()
    av = _Avaliador(variaveis, estrito, limitado, extras)
    try:
        if not texto:
            raise ErroCalculo("expressão vazia")
        if limitado and len(texto) > LIMITE_CARACTERES:
            raise ErroCalculo(f"expressão com mais de {LIMITE_CARACTERES} caracteres")
        if len(texto) > 5000:  # contenção do laboratório
            raise ErroCalculo("expressão grande demais")
        try:
            arvore = ast.parse(texto, mode="eval")
        except (SyntaxError, ValueError, RecursionError):
            raise ErroCalculo("expressão com sintaxe inválida") from None
        if limitado and sum(1 for _ in ast.walk(arvore)) > LIMITE_NOS:
            raise ErroCalculo(f"expressão com mais de {LIMITE_NOS} elementos")
        resultado = av.avaliar(arvore)
        if callable(resultado):
            raise ErroCalculo("função usada sem chamada")
        if estrito and not (_numero(resultado) and math.isfinite(resultado)):
            raise ErroCalculo("o resultado não é um número finito")
        ok, erro = True, None
    except ErroCalculo as exc:
        resultado, ok, erro = None, False, str(exc)
    except RecursionError:
        resultado, ok, erro = None, False, "expressão aninhada demais"
    if isinstance(resultado, float) and not math.isfinite(resultado):
        resultado = str(resultado)  # JSON não tem inf/nan
    return {"ok": ok, "resultado": resultado, "erro": erro, "operacoes": av.operacoes,
            "tempo_ms": round((time.perf_counter() - inicio) * 1000, 1)}
