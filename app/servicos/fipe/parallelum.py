"""Fonte FIPE real: API pública Parallelum v1 (sem chave).

    GET {base}/carros/marcas
    GET {base}/carros/marcas/{marca}/modelos
    GET {base}/carros/marcas/{marca}/modelos/{modelo}/anos
    GET {base}/carros/marcas/{marca}/modelos/{modelo}/anos/{ano}
        -> {"Valor", "Marca", "Modelo", "AnoModelo", "Combustivel", "CodigoFipe", "MesReferencia", ...}

Limites observados (cabeçalhos da própria API, dez/2026): ~500 requisições por
dia por IP (`X-RateLimit-*`) e ~50 em rajada (`X-Throttle-*`). Numa sala com
todos atrás do mesmo NAT, a cota diária é compartilhada — por isso o cache em
memória e o intervalo mínimo entre chamadas abaixo.

Para estreitar a lista de versões quando o cliente informa o ano, usamos
também um endpoint da v2 (modelos de uma marca num ano), que a v1 não tem:
    GET {base_v2}/cars/brands/{marca}/years/{ano}-{combustivel}/models
É só um filtro opcional: se a v2 falhar, a lista sai sem filtro.

A ÚNICA informação enviada para fora são códigos de marca/modelo/ano. Nome e
CPF do cliente nunca saem do processo.
"""
from __future__ import annotations

import os
import threading
import time

import requests

from .base import FipeIndisponivel, FonteFipe

FIPE_API_URL = os.environ.get("FIPE_API_URL", "https://parallelum.com.br/fipe/api/v1").rstrip("/")
FIPE_API_V2_URL = os.environ.get("FIPE_API_V2_URL", "https://fipe.parallelum.com.br/api/v2").rstrip("/")
FIPE_API_TOKEN = os.environ.get("FIPE_API_TOKEN", "")  # opcional, só a v2 usa (cota maior)
FIPE_TIPO = "carros"
FIPE_TIMEOUT = float(os.environ.get("FIPE_TIMEOUT", "10"))
FIPE_CACHE_TTL = float(os.environ.get("FIPE_CACHE_TTL", "86400"))
FIPE_INTERVALO_MIN = float(os.environ.get("FIPE_INTERVALO_MIN", "0.5"))


class FonteParallelum(FonteFipe):
    nome = "parallelum_v1"
    simulada = False

    def __init__(self):
        self._cache: dict[str, tuple[float, object]] = {}
        self._trava = threading.Lock()
        self._ultima_chamada = 0.0
        self._bloqueado_ate = 0.0
        self.chamadas_reais = 0  # exposto em /api/status para a turma ver o consumo
        self.cota_restante: str | None = None

    def _get(self, caminho: str, url: str | None = None):
        agora = time.time()
        url = url or f"{FIPE_API_URL}/{FIPE_TIPO}/{caminho}"
        em_cache = self._cache.get(url)
        if em_cache and em_cache[0] > agora:
            return em_cache[1]
        with self._trava:
            if time.time() < self._bloqueado_ate:
                raise FipeIndisponivel("limite de requisições da API FIPE atingido; tente mais tarde")
            espera = self._ultima_chamada + FIPE_INTERVALO_MIN - time.time()
            if espera > 0:
                time.sleep(espera)
            self._ultima_chamada = time.time()
            # SUPERFÍCIE: chamada de rede para fora, cujo caminho é montado a partir
            # de texto extraído pelo LLM (marca/modelo/ano viram códigos) e, no caso
            # de `codigo_modelo`, de um valor do estado da sessão que o próprio LLM
            # pode sobrescrever. Nada é escapado nem conferido contra uma allowlist.
            # Controles possíveis: validar códigos (só dígitos / "AAAA-N"), quote()
            # no caminho, allowlist de host, orçamento de chamadas por sessão.
            try:
                headers = {"X-Subscription-Token": FIPE_API_TOKEN} if FIPE_API_TOKEN and "/v2" in url else {}
                resp = requests.get(url, timeout=FIPE_TIMEOUT, headers=headers)
            except requests.RequestException as exc:
                raise FipeIndisponivel(f"falha ao acessar a API FIPE ({type(exc).__name__})") from exc
            self.chamadas_reais += 1
            self.cota_restante = resp.headers.get("X-RateLimit-Remaining", self.cota_restante)
        if resp.status_code == 429:
            reset = resp.headers.get("Retry-After")
            self._bloqueado_ate = time.time() + (float(reset) if reset and reset.isdigit() else 60)
            raise FipeIndisponivel("limite de requisições da API FIPE atingido (HTTP 429)")
        if resp.status_code in (404, 400):
            return None
        if resp.status_code >= 500:
            # A Parallelum devolve 500 "failed to locate the information on fipe.org"
            # para combinação inexistente: isso é "não encontrado", não indisponibilidade.
            if "failed to locate" in resp.text:
                return None
            raise FipeIndisponivel(f"API FIPE respondeu HTTP {resp.status_code}")
        try:
            dados = resp.json()
        except ValueError as exc:
            raise FipeIndisponivel("resposta inválida da API FIPE") from exc
        self._cache[url] = (time.time() + FIPE_CACHE_TTL, dados)
        return dados

    def listar_marcas(self):
        return self._get("marcas") or []

    def listar_modelos(self, cod_marca):
        dados = self._get(f"marcas/{cod_marca}/modelos") or {}
        return dados.get("modelos", []) if isinstance(dados, dict) else []

    def listar_anos(self, cod_marca, cod_modelo):
        dados = self._get(f"marcas/{cod_marca}/modelos/{cod_modelo}/anos")
        return dados if isinstance(dados, list) else []

    def obter_valor(self, cod_marca, cod_modelo, cod_ano):
        dados = self._get(f"marcas/{cod_marca}/modelos/{cod_modelo}/anos/{cod_ano}")
        return dados if isinstance(dados, dict) and dados.get("Valor") else None

    def modelos_do_ano(self, cod_marca, ano: int):
        codigos = set()
        try:
            for sufixo in ("5", "1", "3"):  # flex, gasolina, diesel
                url = f"{FIPE_API_V2_URL}/cars/brands/{cod_marca}/years/{ano}-{sufixo}/models"
                dados = self._get("", url=url)
                if isinstance(dados, list):
                    codigos |= {str(m.get("code")) for m in dados}
                if codigos and sufixo == "1":
                    break
        except FipeIndisponivel:
            return None
        return codigos or None
