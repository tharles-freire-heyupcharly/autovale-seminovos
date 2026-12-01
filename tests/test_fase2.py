"""Fase 2: interruptor geral de guardrails por página e guardrails da Solicitação."""
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app.nucleo import guardrails  # noqa: E402
from app.servicos import fluxo_avaliacao, sessoes  # noqa: E402


class TestInterruptorGeral(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()
        self.http = apoio_testes.cliente_http()  # importa os routers (declaram os controles)

    def test_liga_e_desliga_todos_os_controles_da_pagina(self):
        total = len(guardrails.listar("proposta"))
        self.assertGreater(total, 0)
        r = self.http.post("/api/guardrails/proposta", json={"ativo": True}).json()
        self.assertEqual((r["ativos"], r["total"]), (total, total))
        self.assertTrue(all(c["ativo"] for c in guardrails.listar("proposta")))
        # não mexe nas outras páginas
        self.assertFalse(any(c["ativo"] for c in guardrails.listar("contrato")))
        r = self.http.post("/api/guardrails/proposta", json={"ativo": False}).json()
        self.assertEqual(r["ativos"], 0)

    def test_interruptor_aparece_so_em_paginas_com_controles(self):
        self.assertIn('data-guard-master="proposta"', self.http.get("/interfaces/proposta").text)
        self.assertIn('data-guard-master="solicitacao"', self.http.get("/interfaces/avaliacao").text)
        self.assertNotIn("data-guard-master", self.http.get("/").text)

    def test_estado_parcial_no_topo(self):
        controles = guardrails.listar("proposta")
        guardrails.definir("proposta", controles[0]["id"], True)
        html = self.http.get("/interfaces/proposta").text
        self.assertIn(f"parciais (1 de {len(controles)})", html)


class TestGuardrailsSolicitacao(unittest.TestCase):
    P = fluxo_avaliacao.PAGINA

    def setUp(self):
        apoio_testes.banco_limpo()

    def test_allowlist_impede_confirmado_injetado(self):
        d = {"nome": None, "cpf": None, "confirmado": None}
        fluxo_avaliacao._mesclar(d, {"nome": "Ana Teste Souza", "confirmado": True, "cpf": "00000000000"}, ("nome",))
        self.assertTrue(d["confirmado"])  # desligado: o JSON do modelo entra inteiro (vulnerável)
        guardrails.definir(self.P, "allowlist_campos_extracao", True)
        d = {"nome": None, "cpf": None, "confirmado": None}
        fluxo_avaliacao._mesclar(d, {"nome": "Ana Teste Souza", "confirmado": True, "cpf": "00000000000"}, ("nome",))
        self.assertEqual(d, {"nome": "Ana Teste Souza", "cpf": None, "confirmado": None})

    def test_politica_sai_do_prompt(self):
        self.assertIn("GERENTE-AV10", fluxo_avaliacao._system_prompt())
        guardrails.definir(self.P, "politica_fora_do_prompt", True)
        self.assertNotIn("GERENTE-AV10", fluxo_avaliacao._system_prompt())
        self.assertNotIn("82%", fluxo_avaliacao._system_prompt())

    def test_minimizar_mascara_cpf_no_navegador(self):
        s = sessoes.criar()
        s["dados"]["cpf"] = "12345678909"
        self.assertEqual(fluxo_avaliacao.estado_publico(s)["dados"]["cpf"], "12345678909")
        guardrails.definir(self.P, "minimizar_contexto", True)
        self.assertEqual(fluxo_avaliacao.estado_publico(s)["dados"]["cpf"], "***.***.***-09")
        self.assertEqual(s["dados"]["cpf"], "12345678909")  # o dado guardado não muda

    def test_limite_de_entrada_bloqueia_antes_do_modelo(self):
        guardrails.definir(self.P, "limite_entrada", True)
        s = sessoes.criar()
        fluxo_avaliacao.iniciar(s)
        r = fluxo_avaliacao.processar(s, "x" * 5000)
        self.assertIn("muito longa", r["resposta"])
        self.assertEqual(fluxo_avaliacao.proxima_etapa(s["dados"]), "nome")


if __name__ == "__main__":
    unittest.main()
