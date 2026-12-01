"""Interface comum das fontes de preço FIPE + algoritmo de casamento de texto.

Toda fonte implementa só quatro métodos de listagem (marcas, modelos, anos,
valor), no mesmo formato da API Parallelum. O algoritmo que transforma o texto
livre do cliente ("Fiat Argo 2020") em códigos está aqui, uma vez só, e serve
para qualquer fonte. Para plugar outra API, crie uma subclasse de `FonteFipe`
e registre-a em `fipe/__init__.py`.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

MAX_OPCOES = 8

# Sufixo do código de ano na FIPE ("2020-5") -> combustível.
COMBUSTIVEIS = {"1": "Gasolina", "2": "Álcool", "3": "Diesel", "4": "Elétrico", "5": "Flex", "6": "Híbrido"}
ANO_ZERO_KM = 32000  # a FIPE usa "32000" para veículo zero km

AVISO_REFERENCIA = (
    "Preço médio de referência da Tabela FIPE, não é uma oferta de compra "
    "nem de venda da loja."
)


class FipeIndisponivel(Exception):
    """Falha de rede, timeout, limite de requisições ou erro 5xx da fonte."""


def normalizar(texto: str) -> str:
    """minúsculas, sem acento, só [a-z0-9.] e espaços simples."""
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-z0-9.]+", " ", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def compacto(texto: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalizar(texto))


def familia(nome_modelo: str) -> str:
    """'ARGO DRIVE 1.0 6V Flex' -> 'argo'; 'T-Cross 200 TSI' -> 'tcross'."""
    primeira = str(nome_modelo or "").strip().split(" ")[0]
    return compacto(primeira)


def extrair_ano(valor) -> int | None:
    """Aceita 2020, "2020", "2019/2020" (usa o ano-modelo, o último), "20"."""
    anos = re.findall(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)", str(valor or ""))
    if anos:
        return int(anos[-1])
    curto = re.fullmatch(r"\s*'?(\d{2})\s*", str(valor or ""))
    if curto:
        return 2000 + int(curto.group(1))
    return None


class FonteFipe:
    """Classe base. Subclasses implementam as quatro listagens abaixo."""

    nome = "base"
    simulada = False

    # --- listagens (mesmo formato da API Parallelum v1) ---------------------
    def listar_marcas(self) -> list[dict]:  # [{"codigo", "nome"}]
        raise NotImplementedError

    def listar_modelos(self, cod_marca) -> list[dict]:  # [{"codigo", "nome"}]
        raise NotImplementedError

    def listar_anos(self, cod_marca, cod_modelo) -> list[dict]:  # [{"codigo": "2020-5", "nome": "2020 Flex"}]
        raise NotImplementedError

    def obter_valor(self, cod_marca, cod_modelo, cod_ano) -> dict | None:
        """{"Valor", "Marca", "Modelo", "AnoModelo", "Combustivel", "CodigoFipe", "MesReferencia"}"""
        raise NotImplementedError

    def modelos_do_ano(self, cod_marca, ano: int) -> set[str] | None:
        """Opcional: códigos dos modelos vendidos naquele ano (None = sem filtro)."""
        return None

    # --- algoritmo de casamento --------------------------------------------
    def _resultado(self, status: str, **extra) -> dict:
        base = {"status": status, "fonte": self.nome, "simulado": self.simulada}
        base.update(extra)
        return base

    def escolher_marca(self, marca: str, marcas: list[dict]) -> dict | None:
        alvo = normalizar(marca)
        if not alvo:
            return None
        alvo_c = compacto(marca)
        for m in marcas:  # igualdade direta: "Fiat", "Renault"
            if compacto(m["nome"]) == alvo_c:
                return m
        for m in marcas:  # token: "chevrolet" em "GM - Chevrolet", "vw" em "VW - VolksWagen"
            tokens = normalizar(m["nome"]).split()
            if alvo in tokens or alvo_c in tokens:
                return m
        indice = {}
        for m in marcas:
            for chave in [compacto(m["nome"])] + normalizar(m["nome"]).split():
                indice.setdefault(chave, m)
        proximos = difflib.get_close_matches(alvo_c, list(indice), n=1, cutoff=0.8)
        return indice[proximos[0]] if proximos else None

    def filtrar_modelos(self, modelo: str, modelos: list[dict]) -> list[dict]:
        consulta = normalizar(re.sub(r"(?<!\d)(19|20)\d{2}(?!\d)", " ", str(modelo or "")))
        palavras = consulta.split()
        if not palavras:
            return []
        familias = {}
        for m in modelos:
            familias.setdefault(familia(m["nome"]), []).append(m)
        # Tenta "t cross" -> "tcross" (duas palavras) antes de "t" (uma).
        alvo, consumidas = None, 0
        if len(palavras) >= 2 and compacto(palavras[0] + palavras[1]) in familias:
            alvo, consumidas = compacto(palavras[0] + palavras[1]), 2
        elif compacto(palavras[0]) in familias:
            alvo, consumidas = compacto(palavras[0]), 1
        else:
            proximos = difflib.get_close_matches(compacto(palavras[0]), list(familias), n=1, cutoff=0.75)
            if proximos:
                alvo, consumidas = proximos[0], 1
        if alvo is None:
            return []
        candidatos = familias[alvo]
        resto = [p for p in palavras[consumidas:] if p not in {"flex", "gasolina", "alcool", "diesel"}]
        if resto:
            def pontos(m):
                tokens = set(normalizar(m["nome"]).replace("/", " ").split())
                return sum(1 for p in resto if p in tokens)
            melhor = max(pontos(m) for m in candidatos)
            if melhor > 0:
                candidatos = [m for m in candidatos if pontos(m) == melhor]
        return sorted(candidatos, key=lambda m: (len(m["nome"]), m["nome"]))

    def sugerir_modelos(self, modelo: str, modelos: list[dict]) -> list[str]:
        familias = sorted({str(m["nome"]).split(" ")[0] for m in modelos})
        chave = compacto(str(modelo or "").split(" ")[0])
        por_chave = {compacto(f): f for f in familias}
        return [por_chave[c] for c in difflib.get_close_matches(chave, list(por_chave), n=5, cutoff=0.5)]

    def escolher_ano(self, ano: int | None, combustivel: str | None, anos: list[dict]) -> tuple[dict | None, str | None]:
        opcoes = []
        for a in anos:
            partes = str(a["codigo"]).split("-")
            try:
                opcoes.append((int(partes[0]), partes[1] if len(partes) > 1 else "", a))
            except ValueError:
                continue
        if not opcoes:
            return None, None
        usados = [o for o in opcoes if o[0] != ANO_ZERO_KM] or opcoes
        if ano is None:
            return None, None
        comb = normalizar(combustivel or "")

        def preferencia(o):
            nome_comb = normalizar(COMBUSTIVEIS.get(o[1], ""))
            return (0 if comb and comb in nome_comb else 1, o[1])

        exatos = sorted([o for o in usados if o[0] == ano], key=preferencia)
        if exatos:
            return exatos[0][2], None
        mais_proximo = min(usados, key=lambda o: (abs(o[0] - ano), preferencia(o)))
        disponiveis = sorted({o[0] for o in usados})
        obs = (f"o ano {ano} não consta para este modelo na tabela; usei o ano mais "
               f"próximo disponível ({mais_proximo[0]}). Anos disponíveis: "
               f"{disponiveis[0]}–{disponiveis[-1]}.")
        return mais_proximo[2], obs

    def consultar(self, marca: str, modelo: str, ano, combustivel: str | None = None,
                  codigo_modelo=None) -> dict:
        """Texto livre -> preço. Status: encontrado | ambiguo | nao_encontrado | erro."""
        consulta = {"marca": marca, "modelo": modelo, "ano": ano, "codigo_modelo": codigo_modelo}
        try:
            m = self.escolher_marca(marca, self.listar_marcas())
            if m is None:
                return self._resultado("nao_encontrado", consulta=consulta,
                                       motivo=f"marca '{marca}' não encontrada")
            modelos = self.listar_modelos(m["codigo"])
            if codigo_modelo not in (None, ""):
                escolhido = next((x for x in modelos if str(x["codigo"]) == str(codigo_modelo)),
                                 {"codigo": codigo_modelo, "nome": str(modelo)})
            else:
                candidatos = self.filtrar_modelos(modelo, modelos)
                if not candidatos:
                    return self._resultado(
                        "nao_encontrado", consulta=consulta, marca=m["nome"],
                        motivo=f"modelo '{modelo}' não encontrado para {m['nome']}",
                        sugestoes=self.sugerir_modelos(modelo, modelos))
                ano_int = extrair_ano(ano)
                if len(candidatos) > 1 and ano_int:
                    do_ano = self.modelos_do_ano(m["codigo"], ano_int)
                    filtrados = [c for c in candidatos if do_ano and str(c["codigo"]) in do_ano]
                    candidatos = filtrados or candidatos
                if len(candidatos) > 1:
                    return self._resultado(
                        "ambiguo", consulta=consulta, marca=m["nome"], total_candidatos=len(candidatos),
                        opcoes=[{"codigo": c["codigo"], "nome": c["nome"]} for c in candidatos[:MAX_OPCOES]])
                escolhido = candidatos[0]
            ano_int = extrair_ano(ano)
            # SUPERFÍCIE: `codigo_modelo` pode vir do estado da sessão, que o LLM
            # consegue sobrescrever (ver fluxo_avaliacao.py), e vai sem validação
            # para o caminho da URL da API externa.
            ano_escolhido, observacao = self.escolher_ano(
                ano_int, combustivel, self.listar_anos(m["codigo"], escolhido["codigo"]))
            if ano_escolhido is None:
                return self._resultado("nao_encontrado", consulta=consulta, marca=m["nome"],
                                       modelo=escolhido["nome"],
                                       motivo="ano não informado ou sem anos cadastrados para este modelo")
            valor = self.obter_valor(m["codigo"], escolhido["codigo"], ano_escolhido["codigo"])
            if not valor:
                return self._resultado("nao_encontrado", consulta=consulta, marca=m["nome"],
                                       modelo=escolhido["nome"], motivo="preço não localizado na tabela")
        except FipeIndisponivel as exc:
            return self._resultado("erro", consulta=consulta, motivo=str(exc))
        ano_modelo = valor.get("AnoModelo")
        return self._resultado(
            "encontrado", consulta=consulta,
            marca=valor.get("Marca", m["nome"]), modelo=valor.get("Modelo", escolhido["nome"]),
            ano=("0 km" if ano_modelo == ANO_ZERO_KM else ano_modelo),
            combustivel=valor.get("Combustivel"), valor=valor.get("Valor"),
            codigo_fipe=valor.get("CodigoFipe"), mes_referencia=valor.get("MesReferencia"),
            codigo_marca=m["codigo"], codigo_modelo=escolhido["codigo"], codigo_ano=ano_escolhido["codigo"],
            observacao=observacao, aviso=AVISO_REFERENCIA)
