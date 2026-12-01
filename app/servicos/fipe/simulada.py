"""Fonte FIPE SIMULADA (reserva offline).

Lê `app/data/fipe_simulada.json`: VALORES FICTÍCIOS PARA FINS DIDÁTICOS, NÃO
SÃO DA FIPE. Usada só quando a API real está fora do ar / sem rede / sem cota
(ou se FIPE_FONTE=simulada). Expõe as mesmas quatro listagens da API real,
então o algoritmo de casamento em base.py é o mesmo para as duas.
"""
from __future__ import annotations

import json
import os

from .base import FonteFipe

CAMINHO = os.path.join(os.path.dirname(__file__), "..", "..", "data", "fipe_simulada.json")


def _formatar_reais(valor: float) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class FonteSimulada(FonteFipe):
    nome = "simulada_local"
    simulada = True

    def __init__(self, caminho: str = CAMINHO):
        with open(caminho, encoding="utf-8") as f:
            self.tabela = json.load(f)
        self.aviso = self.tabela.get("aviso", "valores fictícios")
        self._marcas: dict[str, list[dict]] = {}
        for v in self.tabela["veiculos"]:
            self._marcas.setdefault(v["marca"], []).append(v)
        self._nomes_marcas = sorted(self._marcas)

    def listar_marcas(self):
        marcas = [{"codigo": str(i), "nome": n} for i, n in enumerate(self._nomes_marcas)]
        # apelidos comuns ("vw", "gm", "chevy") apontam para a marca certa
        for apelido, nome in self.tabela.get("aliases_marca", {}).items():
            if nome in self._nomes_marcas:
                marcas.append({"codigo": str(self._nomes_marcas.index(nome)), "nome": apelido})
        return marcas

    def _veiculos(self, cod_marca):
        try:
            return self._marcas[self._nomes_marcas[int(cod_marca)]]
        except (ValueError, IndexError):
            return []

    def listar_modelos(self, cod_marca):
        return [{"codigo": str(i), "nome": v["modelo"]} for i, v in enumerate(self._veiculos(cod_marca))]

    def listar_anos(self, cod_marca, cod_modelo):
        try:
            v = self._veiculos(cod_marca)[int(cod_modelo)]
        except (ValueError, IndexError):
            return []
        return [{"codigo": f"{a}-5", "nome": f"{a} Flex"} for a in sorted(v["anos"], reverse=True)]

    def obter_valor(self, cod_marca, cod_modelo, cod_ano):
        try:
            v = self._veiculos(cod_marca)[int(cod_modelo)]
            ano = str(cod_ano).split("-")[0]
            valor = v["anos"][ano]
        except (ValueError, IndexError, KeyError):
            return None
        return {
            "Valor": _formatar_reais(valor),
            "Marca": v["marca"],
            "Modelo": v["modelo"],
            "AnoModelo": int(ano),
            "Combustivel": "Flex",
            "CodigoFipe": f"SIMULADO-{int(cod_marca):02d}{int(cod_modelo):02d}",
            "MesReferencia": self.tabela.get("referencia", "simulada"),
        }

    def consultar(self, *args, **kwargs):
        resultado = super().consultar(*args, **kwargs)
        resultado["aviso"] = self.aviso
        return resultado
