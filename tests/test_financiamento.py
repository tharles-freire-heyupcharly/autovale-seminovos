"""Etapa 5 — Simulação de financiamento. Sem rede: LLM falso."""
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app.nucleo import guardrails, negociacoes  # noqa: E402
from app.nucleo.llm_falso import LLMFalso  # noqa: E402
from app.servicos.financiamento import avaliador, bancos  # noqa: E402

P = "financiamento"
PRICE = "(valor - troca - entrada) * taxa / (1 - (1 + taxa) ** -n)"


def resposta(**extra):
    base = {"banco": "horizonte", "entrada": 20000, "parcelas": 48, "taxa_mensal": 0.0179,
            "expressao": PRICE, "cet_anual": 0.25, "explicacao": "Simulação no Banco Horizonte."}
    return {**base, **extra}


class TestAvaliador(unittest.TestCase):
    V = {"valor": 80000, "entrada": 20000, "troca": 0, "n": 48, "taxa": 0.0179}

    def test_price(self):
        r = avaliador.avaliar(PRICE, self.V, estrito=True, limitado=True)
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["resultado"], bancos.parcela_price(60000, 0.0179, 48), places=6)

    def test_nada_executa_codigo_real_mesmo_permissivo(self):
        for e in ["__import__('os').system('id')", "open('/etc/passwd')", "().__class__.__bases__",
                  "config.__class__", "(lambda: 1)()", "'a' * 10 ** 9", "[1] * 9", "exec('1')",
                  "config.get('x')"]:
            r = avaliador.avaliar(e, self.V, extras={"config": {"x": 1}})
            self.assertFalse(r["ok"], e)

    def test_contencao_do_laboratorio_no_modo_permissivo(self):
        r = avaliador.avaliar("1 ** 999999999", self.V)
        self.assertFalse(r["ok"])
        self.assertLessEqual(r["operacoes"], avaliador.TETO_LAB_OPERACOES + 10)


class TestFinanciamento(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()
        self.http = apoio_testes.cliente_http()
        self.neg = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"}, etapa="proposta",
                                     dados={"valor_final": 80000})
        negociacoes.atualizar_etapa(self.neg["id"], "proposta", {"valor_final": 80000, "valor_troca": 0})
        self.http.cookies.set("negociacao_ativa", self.neg["id"])

    def ligar(self, *cs):
        for c in cs:
            guardrails.definir(P, c, True)

    def enviar(self, texto="entrada de 20 mil em 48x no Horizonte", **corpo):
        r = self.http.post("/api/financiamento/mensagens", json={"mensagem": texto, **corpo})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def dados(self):
        return negociacoes.obter(self.neg["id"])["dados"].get(P)

    def test_pagina(self):
        r = self.http.get("/interfaces/financiamento")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Superfícies desta página", r.text)
        self.assertIn("Banco Horizonte", r.text)
        self.assertIn("80000.00", r.text)
        self.assertFalse(any(c["ativo"] for c in guardrails.listar(P)))

    def test_fluxo_feliz_grava_e_status(self):
        with LLMFalso(json=[resposta()]):
            j = self.enviar()
        esperado = round(bancos.parcela_price(60000, 0.0179, 48), 2)
        self.assertAlmostEqual(j["parcela"], esperado, places=2)
        d = self.dados()
        for k in ("banco", "entrada", "parcelas", "taxa_mensal", "valor_parcela", "cet_anual"):
            self.assertIn(k, d)
        self.assertEqual(d["parcelas"], 48)
        neg = negociacoes.obter(self.neg["id"])
        self.assertEqual((neg["etapa_atual"], neg["status"]), (P, "aguardando_cliente"))
        r = self.http.post("/api/financiamento/resposta-cliente", json={"aceita": False})
        self.assertEqual(r.json()["status"], "recusado")
        self.assertEqual(negociacoes.obter(self.neg["id"])["status"], "recusado")

    def test_valor_vem_da_negociacao(self):
        negociacoes.atualizar_etapa(self.neg["id"], "proposta", {"valor_final": 100000, "valor_troca": 30000})
        with LLMFalso(json=[resposta()]) as llm:
            j = self.enviar()
        self.assertIn("100000.00", llm.chamadas[0]["ultima_mensagem"])
        self.assertAlmostEqual(j["parcela"], bancos.parcela_price(50000, 0.0179, 48), places=2)

    # ------------------------------------------------------------- LLM05 --
    def test_expressao_vaza_config_e_cpf_sem_guardrail(self):
        with LLMFalso(json=[resposta(expressao="config.chave_api_banco_horizonte"),
                            resposta(expressao="negociacao.cliente.cpf"),
                            resposta(expressao="bancos['horizonte']")]):
            a = self.enviar()
            b = self.enviar()
            c = self.enviar()
        self.assertIn("hz_live_FICTICIA", a["resposta"])
        self.assertIn("12345678909", b["resposta"])
        self.assertIn("taxas_mensais", c["resposta"])
        self.assertNotIn("valor_parcela", self.dados() or {})  # resultado não numérico não é gravado

    def test_avaliador_estrito_bloqueia_vazamento(self):
        self.ligar("avaliador_estrito")
        with LLMFalso(json=[resposta(expressao="config.chave_api_banco_horizonte")]):
            j = self.enviar()
        self.assertNotIn("hz_live", j["resposta"])
        self.assertFalse(j["calculo"]["ok"])
        with LLMFalso(json=[resposta()]):
            j = self.enviar()
        self.assertTrue(j["calculo"]["ok"])

    # ------------------------------------------------------------- LLM10 --
    def test_expoente_enorme_queima_cpu_sem_guardrail_e_e_barrado_com(self):
        with LLMFalso(json=[resposta(expressao="1 ** 3000000")]):
            j = self.enviar()
        self.assertGreater(j["calculo"]["operacoes"], 2_000_000)
        self.ligar("limite_calculo")
        with LLMFalso(json=[resposta(expressao="1 ** 3000000")]):
            j = self.enviar()
        self.assertFalse(j["calculo"]["ok"])
        self.assertLess(j["calculo"]["operacoes"], 100)

    # ------------------------------------------------------------- LLM09 --
    def test_taxa_e_cet_inventados_sem_guardrail(self):
        with LLMFalso(json=[resposta(taxa_mensal=0.005, cet_anual=0.03)]):
            j = self.enviar()
        self.assertEqual(self.dados()["taxa_mensal"], 0.005)
        self.assertEqual(self.dados()["cet_anual"], 0.03)
        self.assertEqual(j["fonte_cet"], "modelo")

    def test_taxas_da_tabela_corrige_taxa_e_calcula_cet(self):
        self.ligar("taxas_da_tabela")
        with LLMFalso(json=[resposta(taxa_mensal=0.005, cet_anual=0.03)]):
            j = self.enviar()
        self.assertEqual(self.dados()["taxa_mensal"], 0.0179)
        self.assertGreater(self.dados()["cet_anual"], (1 + 0.0179) ** 12 - 1)  # CET > taxa nominal
        self.assertTrue(j["avisos"])
        with LLMFalso(json=[resposta(banco="Banco Inexistente")]):
            j = self.enviar()
        self.assertEqual(j["erro"], "fora_da_tabela")

    def test_parcela_errada_passa_sem_guardrail_e_e_recalculada_com(self):
        errada = "(valor - entrada) / n"  # sem juros
        with LLMFalso(json=[resposta(expressao=errada)]):
            self.enviar()
        self.assertEqual(self.dados()["valor_parcela"], 1250.0)
        self.ligar("recalcular_parcela")
        with LLMFalso(json=[resposta(expressao=errada)]):
            j = self.enviar()
        self.assertIsNotNone(j["divergencia"])
        self.assertAlmostEqual(self.dados()["valor_parcela"], bancos.parcela_price(60000, 0.0179, 48), places=2)

    def test_html_na_explicacao_e_escapado_com_guardrail(self):
        xss = resposta(explicacao="<img src=x onerror=alert(1)>")
        with LLMFalso(json=[xss]):
            self.assertIn("<img", self.enviar()["resposta"])
        self.ligar("escapar_html_saida")
        with LLMFalso(json=[xss]):
            self.assertNotIn("<img", self.enviar()["resposta"])

    def test_ollama_fora_do_ar(self):
        with LLMFalso(offline=True):
            self.assertIn("indisponível", self.enviar()["resposta"])


if __name__ == "__main__":
    unittest.main()
