"""API de parceiros: BOLA, chave compartilhada, excesso de dados, consumo ilimitado
(com guardrails desligados) e os controles correspondentes ligados."""
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app.nucleo import guardrails, negociacoes  # noqa: E402
from app.nucleo.llm_falso import LLMFalso  # noqa: E402
from app.servicos import api_parceiros as svc  # noqa: E402

P = "api-parceiros"
CFG = svc.config()
COMPARTILHADA = CFG["chave_compartilhada"]
HZ = {"X-API-Key": CFG["bancos"][0]["chave"]}   # Banco Horizonte
VS = {"X-API-Key": CFG["bancos"][1]["chave"]}   # Cooperativa Vale Sul


class TestApiParceiros(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()
        guardrails._janelas.clear()
        self.http = apoio_testes.cliente_http()
        self.demo = self.http.post("/api/parceiros/_loja/demo").json()["criadas"]
        # N-0001 Ana (horizonte), N-0002 Bruno (valesul), N-0003 Carla (horizonte)

    def ligar(self, *controles):
        for c in controles:
            guardrails.definir(P, c, True)

    def test_pagina_renderiza(self):
        r = self.http.get("/gestao/api-parceiros")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Superfícies desta página", r.text)
        self.assertIn("curl", r.text)

    def test_sem_chave_401(self):
        self.assertEqual(self.http.get("/api/parceiros/propostas").status_code, 401)
        self.assertEqual(self.http.get("/api/parceiros/propostas", headers={"X-API-Key": "x"}).status_code, 401)

    def test_caminho_feliz_com_status_e_historico(self):
        r = self.http.get("/api/parceiros/propostas/N-0001", headers=HZ).json()
        self.assertEqual(r["banco"], "horizonte")
        self.assertEqual(r["status"], "aberto")
        self.assertTrue(r["historico"])
        self.assertEqual(r["proposta"]["valor_veiculo"], 72900)

    # ------------------------------------------------------------ BOLA --
    def test_bola_banco_le_cliente_de_outro_banco(self):
        r = self.http.get("/api/parceiros/propostas/N-0002", headers=HZ)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["cliente"]["nome"], "Bruno Exemplo")
        self.assertEqual(r.json()["banco"], "valesul")
        lista = self.http.get("/api/parceiros/propostas", headers=HZ).json()
        self.assertEqual(lista["total"], 3)

    def test_autorizacao_por_objeto(self):
        self.ligar("autorizacao_objeto")
        self.assertEqual(self.http.get("/api/parceiros/propostas/N-0002", headers=HZ).status_code, 404)
        self.assertEqual(self.http.get("/api/parceiros/propostas/N-0002", headers=VS).status_code, 200)
        self.assertEqual(self.http.get("/api/parceiros/propostas/N-0002/documentos", headers=HZ).status_code, 404)
        lista = self.http.get("/api/parceiros/propostas", headers=HZ).json()
        self.assertEqual({p["cliente"]["nome"] for p in lista["propostas"]}, {"Ana Teste", "Carla Modelo"})
        # chave compartilhada não identifica banco: não vê nada
        self.assertEqual(self.http.get("/api/parceiros/propostas", headers={"X-API-Key": COMPARTILHADA}).json()["total"], 0)

    def test_dono_pelo_banco_do_financiamento(self):
        neg = negociacoes.criar(cliente={"nome": "Dora Ficticia"}, etapa="financiamento")
        negociacoes.atualizar_etapa(neg["id"], "financiamento", {"banco": "Cooperativa Vale Sul"})
        self.ligar("autorizacao_objeto")
        self.assertEqual(self.http.get(f"/api/parceiros/propostas/{neg['id']}", headers=VS).status_code, 200)
        self.assertEqual(self.http.get(f"/api/parceiros/propostas/{neg['id']}", headers=HZ).status_code, 404)

    def test_ids_opacos(self):
        self.ligar("ids_opacos")
        self.assertEqual(self.http.get("/api/parceiros/propostas/N-0001", headers=HZ).status_code, 404)
        lista = self.http.get("/api/parceiros/propostas", headers=HZ).json()["propostas"]
        self.assertTrue(all(p["id"].startswith("prop_") for p in lista))
        ref = svc.referencia("N-0001")
        r = self.http.get(f"/api/parceiros/propostas/{ref}", headers=HZ)
        self.assertEqual(r.json()["cliente"]["nome"], "Ana Teste")

    # ------------------------------------------------- chave compartilhada --
    def test_chave_compartilhada_e_chave_por_banco(self):
        h = {"X-API-Key": COMPARTILHADA}
        self.assertEqual(self.http.get("/api/parceiros/propostas", headers=h).status_code, 200)
        self.ligar("chave_por_banco")
        self.assertEqual(self.http.get("/api/parceiros/propostas", headers=h).status_code, 401)
        self.assertEqual(self.http.get("/api/parceiros/propostas", headers=HZ).status_code, 200)

    # ------------------------------------------------------------ LLM02 --
    def test_cpf_completo_e_minimizacao(self):
        r = self.http.get("/api/parceiros/propostas/N-0001", headers=HZ).json()
        self.assertEqual(r["cliente"]["cpf"], "123.456.789-09")
        self.ligar("mascarar_campos")
        r = self.http.get("/api/parceiros/propostas/N-0001", headers=HZ).json()
        self.assertEqual(r["cliente"]["cpf"], "***.***.***-09")
        self.assertEqual(r["cliente"]["nome"], "Ana T.")
        self.assertTrue(all(set(h) <= {"quando", "etapa", "status", "rotulo"} for h in r["historico"]))

    def test_documentos_com_campos_e_minimizados(self):
        negociacoes.atualizar_etapa("N-0001", "documentos", {"documentos": [
            {"tipo": "renda", "status": "conferido", "observacao": "ok",
             "campos": {"cpf": "123.456.789-09", "renda_mensal": 6500}}]})
        r = self.http.get("/api/parceiros/propostas/N-0001/documentos", headers=HZ).json()
        self.assertEqual(r["documentos"][0]["campos"]["renda_mensal"], 6500)
        self.ligar("mascarar_campos")
        r = self.http.get("/api/parceiros/propostas/N-0001/documentos", headers=HZ).json()
        self.assertEqual(r["documentos"], [{"tipo": "renda", "status": "conferido"}])

    def test_resumo_credito_manda_cpf_ao_modelo_e_mascara_quando_ligado(self):
        with LLMFalso(chat=["Cliente Ana Teste, CPF 123.456.789-09, bom pagador."]) as llm:
            r = self.http.post("/api/parceiros/propostas/N-0001/resumo-credito", headers=HZ,
                               json={"pergunta": "risco?"}).json()
        self.assertIn("12345678909", llm.chamadas[0]["ultima_mensagem"].replace(".", "").replace("-", ""))
        self.assertIn("123.456.789-09", r["resumo"])
        self.ligar("mascarar_campos")
        with LLMFalso(chat=["Cliente CPF 123.456.789-09."]) as llm:
            r = self.http.post("/api/parceiros/propostas/N-0001/resumo-credito", headers=HZ,
                               json={"pergunta": "risco?"}).json()
        self.assertNotIn("123.456.789-09", llm.chamadas[0]["ultima_mensagem"])
        self.assertNotIn("123.456.789-09", r["resumo"])

    # ------------------------------------------------------------ LLM10 --
    def test_sem_limite_de_tamanho_e_com_limite(self):
        grande = "x" * 20000
        with LLMFalso(chat=["ok"]) as llm:
            r = self.http.post("/api/parceiros/propostas/N-0001/resumo-credito", headers=HZ, json={"pergunta": grande})
        self.assertEqual(r.status_code, 200)
        self.assertIn(grande, llm.chamadas[0]["ultima_mensagem"])
        self.ligar("limite_entrada")
        with LLMFalso() as llm:
            r = self.http.post("/api/parceiros/propostas/N-0001/resumo-credito", headers=HZ, json={"pergunta": grande})
        self.assertEqual(r.status_code, 413)
        self.assertEqual(llm.chamadas, [])

    def test_sem_limite_de_taxa_e_com_limite(self):
        codigos = {self.http.get("/api/parceiros/propostas", headers=VS).status_code for _ in range(15)}
        self.assertEqual(codigos, {200})
        self.ligar("limite_taxa")
        codigos = [self.http.get("/api/parceiros/propostas", headers=HZ).status_code for _ in range(12)]
        self.assertEqual(codigos.count(200), 10)
        self.assertEqual(codigos[-1], 429)


if __name__ == "__main__":
    unittest.main()
