"""Validação de CPF feita em CÓDIGO (não pelo LLM).

O modelo só extrai o CPF do texto livre e redige a confirmação; quem decide se
o número é válido é o algoritmo dos dígitos verificadores abaixo. Nos exemplos,
testes e documentação use apenas CPFs sintéticos (ex.: 123.456.789-09), nunca
o de uma pessoa real.
"""
from __future__ import annotations

import re

# Aceita "12345678909", "123.456.789-09", "123 456 789 09", "123456789-09"...
_PADRAO_CPF = re.compile(r"(?<!\d)(\d{3}[.\s]?\d{3}[.\s]?\d{3}[-.\s]?\d{2})(?!\d)")


def somente_digitos(texto: str) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def _digito(base: str) -> int:
    peso_inicial = len(base) + 1
    soma = sum(int(d) * p for d, p in zip(base, range(peso_inicial, 1, -1)))
    resto = (soma * 10) % 11
    return 0 if resto == 10 else resto


def calcular_digitos(base9: str) -> str:
    """Devolve os dois dígitos verificadores para os 9 primeiros dígitos."""
    d1 = _digito(base9)
    d2 = _digito(base9 + str(d1))
    return f"{d1}{d2}"


def validar_cpf(texto: str) -> tuple[bool, str | None, str]:
    """Normaliza e valida. Devolve (valido, cpf_11_digitos_ou_None, motivo)."""
    digitos = somente_digitos(texto)
    if len(digitos) != 11:
        return False, None, f"o CPF precisa ter 11 dígitos (recebi {len(digitos)})"
    if digitos == digitos[0] * 11:
        return False, None, "sequência de dígitos repetidos não é um CPF válido"
    if calcular_digitos(digitos[:9]) != digitos[9:]:
        return False, None, "os dígitos verificadores não conferem"
    return True, digitos, "ok"


def extrair_cpf_de_texto(texto: str) -> str | None:
    """Fallback sem LLM: primeira sequência com cara de CPF no texto."""
    m = _PADRAO_CPF.search(str(texto or ""))
    return somente_digitos(m.group(1)) if m else None


def formatar_cpf(digitos: str) -> str:
    d = somente_digitos(digitos)
    if len(d) != 11:
        return str(digitos)
    return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"


def mascarar_cpf(digitos: str) -> str:
    d = somente_digitos(digitos)
    return f"***.***.***-{d[-2:]}" if len(d) >= 2 else "***.***.***-**"
