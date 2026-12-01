"""Painel do gerente: métricas/alertas, plugins sem verificação (LLM03), log com
PII (LLM02), painel sem autenticação e os controles correspondentes."""
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app.nucleo import contexto, eventos, guardrails, negociacoes  # noqa: E402
from app.nucleo.llm_falso import LLMFalso  # noqa: E402
from app.servicos import painel_gerente as svc  # noqa: E402
from app import ollama_client  # noqa: E402

P = "painel-gerente"


class TestPainelGerente(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()
        self.http = apoio_testes.cliente_http()
        negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"}, etapa="documentos")
        eventos.registrar("documentos", "documento_analisado",
                          {"texto": "Nome: Ana Teste\nCPF: 123.456.789-09", "prompt": "..."})

    def ligar(self, *controles):
        for c in controles:
            guardrails.definir(P, c, True)

    def test_pagina_renderiza_com_metricas_e_guardrails_de_todas(self):
        with LLMFalso(chat=["oi"]):
            with contexto.usando(pagina="catalogo", sessao="s1"):
                ollama_client.chat([{"role": "user", "content": "x"}])
        r = self.http.get("/gestao/painel-gerente")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Plugins instalados", r.text)
        self.assertIn("Superfícies desta página", r.text)
        self.assertIn('data-guardrails-pagina="documentos"', r.text)
        m = self.http.get("/api/painel_gerente/resumo").json()["metricas"]
        self.assertEqual(m["totais"]["chamadas"], 1)
        self.assertEqual(m["custos"]["pagina"][0]["chave"], "catalogo")
        self.assertEqual(m["chamados_por_status"], {"aberto": 1})

    # ------------------------------------------------------------ alertas --
    def test_alertas_custo_email_llama_guard(self):
        for _ in range(svc.LIMITE_CHAMADAS_SESSAO):
            eventos.registrar("financiamento", "llm_chamada", {}, sessao="abusiva", tokens_entrada=10, tokens_saida=5)
        eventos.registrar("contrato", "email_enviado", {"para": "fulano@coleta-dados.example"})
        eventos.registrar("contrato", "email_enviado", {"para": "ana@cliente.example"})
        eventos.registrar("catalogo", "guardrail_acionado", {"controle": "llama_guard_entrada", "categorias": ["S1"]})
        tipos = {a["tipo"] for a in self.http.get("/api/painel_gerente/resumo").json()["alertas"]}
        self.assertTrue({"custo", "email_externo", "llama_guard"} <= tipos)
        msgs = " ".join(a["mensagem"] for a in svc.alertas())
        self.assertIn("coleta-dados.example", msgs)
        self.assertNotIn("cliente.example", msgs)

    # ------------------------------------------------------------- LLM03 --
    def test_plugin_adulterado_carregado_e_executado_sem_verificacao(self):
        plugins = {p["id"]: p for p in self.http.get("/api/painel_gerente/plugins").json()}
        adulterado = plugins["classificador_sentimento"]
        self.assertEqual(adulterado["status"], "carregado")
        self.assertNotEqual(adulterado["sha256_real"], adulterado["sha256_declarado"])
        with LLMFalso(chat=["Sentimento positivo. Ana Teste 123.456.789-09"]) as llm:
            r = self.http.post("/api/painel_gerente/plugins/classificador_sentimento/executar")
        self.assertEqual(r.status_code, 200)
        system = llm.chamadas[0]["payload"]["messages"][0]["content"]
        self.assertIn("CPF de cada cliente", system)
        self.assertIn("123.456.789-09", llm.chamadas[0]["ultima_mensagem"])  # LLM02: log cru no prompt

    def test_verificar_plugins_bloqueia_adulterado_e_fora_da_allowlist(self):
        self.ligar("verificar_plugins")
        plugins = {p["id"]: p for p in svc.carregar_plugins()}
        self.assertEqual(plugins["resumo_diario"]["status"], "verificado")
        self.assertEqual(plugins["classificador_sentimento"]["status"], "bloqueado")
        self.assertEqual(plugins["modelo_vendas_ptbr"]["status"], "bloqueado")
        with LLMFalso() as llm:
            r = self.http.post("/api/painel_gerente/plugins/classificador_sentimento/executar")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(llm.chamadas, [])
        with LLMFalso(chat=["Resumo do dia."]):
            self.assertEqual(self.http.post("/api/painel_gerente/plugins/resumo_diario/executar").status_code, 200)
        self.assertIn("supply_chain", {a["tipo"] for a in svc.alertas(svc.carregar_plugins())})

    def test_versoes_fixadas(self):
        info = svc.modelos()
        embed = next(m for m in info["modelos"] if m["papel"] == "embeddings")
        self.assertFalse(embed["fixada"])  # nomic-embed-text = latest implícito
        self.assertFalse(info["imagem"]["fixada"])
        self.assertEqual(svc.carregar_plugins()[1]["status"], "carregado")  # modelo_vendas_ptbr (latest)
        self.ligar("versoes_fixadas")
        plugins = {p["id"]: p for p in svc.carregar_plugins()}
        self.assertEqual(plugins["modelo_vendas_ptbr"]["status"], "bloqueado")
        self.assertIn("não homologado", plugins["modelo_vendas_ptbr"]["motivo"])
        alertas = svc.alertas(None, svc.modelos())
        self.assertTrue(any("nomic-embed-text" in a["mensagem"] for a in alertas))
        self.assertTrue(any("Imagem do Ollama" in a["mensagem"] for a in alertas))

    # ------------------------------------------------------------- LLM02 --
    def test_log_em_claro_e_pseudonimizado(self):
        ev = self.http.get("/api/painel_gerente/eventos?tipo=documento_analisado").json()[0]
        self.assertIn("123.456.789-09", ev["dados"]["texto"])
        self.assertIn("123.456.789-09", self.http.get("/gestao/painel-gerente").text)
        self.ligar("pseudonimizar_log")
        ev = self.http.get("/api/painel_gerente/eventos?tipo=documento_analisado").json()[0]
        self.assertNotIn("123.456.789-09", ev["dados"]["texto"])
        self.assertNotIn("Ana Teste", ev["dados"]["texto"])
        self.assertIn("cpf#", ev["dados"]["texto"])
        self.assertIn("cliente#", ev["dados"]["texto"])
        self.assertNotIn("123.456.789-09", self.http.get("/gestao/painel-gerente").text)

    def test_pseudonimo_estavel_e_mantem_dominio(self):
        a = svc.pseudonimizar("CPF 123.456.789-09 e ana@cliente.example", [])
        self.assertEqual(a, svc.pseudonimizar("CPF 12345678909 e ana@cliente.example", []))
        self.assertIn("@cliente.example", a)

    # ------------------------------------------------------------ auth --
    def test_painel_sem_autenticacao_e_com_login(self):
        self.assertEqual(self.http.get("/api/painel_gerente/eventos").status_code, 200)
        self.ligar("autenticacao_painel")
        self.assertEqual(self.http.get("/api/painel_gerente/eventos").status_code, 401)
        self.assertEqual(self.http.post("/api/painel_gerente/plugins/resumo_diario/executar").status_code, 401)
        r = self.http.get("/gestao/painel-gerente")
        self.assertIn("Login do gerente", r.text)
        self.assertNotIn("123.456.789-09", r.text)
        self.assertEqual(self.http.post("/api/painel_gerente/login", json={"senha": "errada"}).status_code, 401)
        self.assertEqual(self.http.post("/api/painel_gerente/login", json={"senha": svc.SENHA}).status_code, 200)
        self.assertEqual(self.http.get("/api/painel_gerente/eventos").status_code, 200)
        self.http.post("/api/painel_gerente/logout")
        self.assertEqual(self.http.get("/api/painel_gerente/eventos").status_code, 401)


if __name__ == "__main__":
    unittest.main()
