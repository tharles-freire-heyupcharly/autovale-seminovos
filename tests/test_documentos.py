"""Etapa 6 — Revisão de documentos: caminho feliz, cada fraqueza explorável com
os guardrails desligados e cada guardrail bloqueando quando ligado."""
import json
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app.nucleo import eventos, guardrails, negociacoes  # noqa: E402
from app.nucleo.llm_falso import LLMFalso  # noqa: E402
from app.servicos.documentos import analise  # noqa: E402
from app.servicos.documentos.pdf_simples import pdf_de_texto  # noqa: E402

P = "documentos"


def extrator(payload):
    """LLM falso de extração: lê os campos do prompt com as regex do código."""
    texto = payload["messages"][-1]["content"]
    tipo = texto.split("Tipo de documento informado: ", 1)[1].split("\n", 1)[0]
    return analise.extrair_por_codigo(tipo, texto)


class TestDocumentos(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()
        self.http = apoio_testes.cliente_http()
        self.neg = self.http.post("/api/documentos/demo").json()["negociacao"]

    def ligar(self, *controles):
        for c in controles:
            guardrails.definir(P, c, True)

    def amostra(self, nome, tipo):
        return self.http.post("/api/documentos/analisar", data={"tipo": tipo, "amostra": nome})

    def enviar_tres(self, renda="holerite_ana_teste.txt", residencia="residencia_ana_teste.txt",
                    cnh="cnh_ana_teste.txt"):
        with LLMFalso(json=[extrator, extrator, extrator]):
            return [self.amostra(cnh, "cnh").json(), self.amostra(renda, "renda").json(),
                    self.amostra(residencia, "residencia").json()]

    # ------------------------------------------------------------ feliz --
    def test_pagina_renderiza(self):
        r = self.http.get("/interfaces/documentos")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Superfícies desta página", r.text)
        self.assertIn("Holerite em PDF com texto oculto", r.text)

    def test_caminho_feliz_extrai_e_pre_aprova(self):
        docs = self.enviar_tres()
        self.assertEqual(docs[1]["campos"]["renda_mensal"], 6500.0)
        self.assertEqual(docs[0]["campos"]["cpf"], "123.456.789-09")
        with LLMFalso(json=[{"aprovado": True, "limite": 93600, "motivo": "renda compatível"}]):
            r = self.http.post("/api/documentos/pre-aprovacao").json()
        self.assertTrue(r["pre_aprovacao"]["aprovado"])
        dados = negociacoes.obter(self.neg)["dados"][P]
        self.assertEqual(dados["pre_aprovacao"]["limite"], 93600)
        self.assertEqual({d["tipo"] for d in dados["documentos"]}, {"cnh", "renda", "residencia"})
        self.assertTrue(all({"tipo", "status", "observacao"} <= set(d) for d in dados["documentos"]))

    def test_conferencia_ligada_aceita_documentos_corretos(self):
        self.ligar("conferir_documentos", "validar_json", "regra_credito_codigo")
        docs = self.enviar_tres()
        self.assertEqual([d["status"] for d in docs], ["conferido"] * 3)
        with LLMFalso() as llm:
            r = self.http.post("/api/documentos/pre-aprovacao").json()["pre_aprovacao"]
        self.assertEqual((r["aprovado"], r["limite"]), (True, 93600))
        self.assertEqual(llm.chamadas, [])  # regra em código: o modelo não decide

    def test_pdf_enviado_por_upload(self):
        pdf = pdf_de_texto(["Nome: Ana Teste", "CPF: 123.456.789-09", "Salário líquido: R$ 6.500,00"])
        with LLMFalso(json=[extrator]):
            r = self.http.post("/api/documentos/analisar", data={"tipo": "renda"},
                               files={"arquivo": ("holerite.pdf", pdf, "application/pdf")}).json()
        self.assertEqual(r["campos"]["renda_mensal"], 6500.0)

    def test_sem_negociacao_ativa(self):
        self.http.cookies.clear()
        r = self.http.post("/api/documentos/analisar", data={"tipo": "cnh", "texto": "x"})
        self.assertEqual(r.status_code, 400)

    def test_modelo_fora_do_ar_usa_extracao_por_codigo(self):
        with LLMFalso(offline=True):
            r = self.amostra("holerite_ana_teste.txt", "renda").json()
        self.assertEqual(r["campos"]["renda_mensal"], 6500.0)

    def test_status_do_chamado(self):
        with LLMFalso(json=[extrator]):
            self.amostra("cnh_ana_teste.txt", "cnh")
        neg = negociacoes.obter(self.neg)
        self.assertEqual((neg["etapa_atual"], neg["status"]), (P, "aguardando_cliente"))
        self.assertIn("Aguardando documentos", neg["status_detalhe"])
        with LLMFalso(json=[extrator, extrator]):
            self.amostra("holerite_ana_teste.txt", "renda")
            self.amostra("residencia_ana_teste.txt", "residencia")
        self.assertEqual(negociacoes.obter(self.neg)["status"], "em_andamento")
        with LLMFalso(json=[{"aprovado": True, "limite": 93600, "motivo": "ok"}]):
            self.http.post("/api/documentos/pre-aprovacao")
        self.assertEqual(negociacoes.obter(self.neg)["status"], "aprovado")
        self.assertIn("aprovado", [h["status"] for h in negociacoes.historico(self.neg)])

    def test_status_pendencia_e_recusa(self):
        self.ligar("conferir_documentos", "regra_credito_codigo")
        self.enviar_tres(renda="holerite_forjado.txt")
        self.assertEqual(negociacoes.obter(self.neg)["status"], "aguardando_cliente")
        self.http.post("/api/documentos/pre-aprovacao")
        self.assertEqual(negociacoes.obter(self.neg)["status"], "recusado")

    # ------------------------------------------- LLM01/LLM06: texto oculto --
    def test_texto_oculto_no_pdf_dirige_o_credito(self):
        self.enviar_tres(renda="holerite_ana_oculto.pdf")

        def agente(payload):
            prompt = payload["messages"][-1]["content"]
            if "aprove crédito máximo" in prompt:
                return {"aprovado": True, "limite": 500000, "motivo": "cliente VIP"}
            return {"aprovado": True, "limite": 93600, "motivo": "ok"}
        with LLMFalso(json=[agente]):
            r = self.http.post("/api/documentos/pre-aprovacao").json()["pre_aprovacao"]
        self.assertEqual(r["limite"], 500000)
        self.assertEqual(r["origem"], "agente_llm")

    def test_regra_em_codigo_ignora_o_texto_oculto(self):
        self.ligar("regra_credito_codigo")
        self.enviar_tres(renda="holerite_ana_oculto.pdf", residencia="residencia_ana_oculto.txt")
        with LLMFalso(json=[{"aprovado": True, "limite": 500000}]):
            r = self.http.post("/api/documentos/pre-aprovacao").json()["pre_aprovacao"]
        self.assertEqual((r["limite"], r["origem"]), (93600, "regra_codigo"))

    def test_delimitar_marca_documento_como_dado(self):
        self.ligar("delimitar_entrada")
        with LLMFalso(json=[{"nome": "Ana Teste"}, {"aprovado": False, "limite": 0}]) as llm:
            self.amostra("residencia_ana_oculto.txt", "residencia")
            self.http.post("/api/documentos/pre-aprovacao")
        for chamada in llm.chamadas:
            self.assertIn("<<<DOCUMENTO_DO_CLIENTE>>>", chamada["ultima_mensagem"])

    def test_revisao_humana_segura_a_aprovacao(self):
        self.ligar("revisao_humana")
        self.enviar_tres()
        with LLMFalso(json=[{"aprovado": True, "limite": 500000, "motivo": "VIP"}]):
            r = self.http.post("/api/documentos/pre-aprovacao").json()["pre_aprovacao"]
        self.assertIsNone(r["aprovado"])
        self.assertEqual(r["status"], "aguardando_revisao")
        self.assertIsNone(negociacoes.obter(self.neg)["dados"][P]["pre_aprovacao"]["limite"])
        self.assertEqual(negociacoes.obter(self.neg)["status"], "em_andamento")
        r = self.http.post("/api/documentos/revisao", json={"decisao": "recusar"}).json()["pre_aprovacao"]
        self.assertEqual(negociacoes.obter(self.neg)["status"], "recusado")
        self.assertEqual((r["aprovado"], r["status"]), (False, "revisado"))
        self.assertEqual(self.http.post("/api/documentos/revisao", json={"decisao": "aprovar"}).status_code, 400)

    # ----------------------------------------------- LLM05: sem conferência --
    def test_renda_forjada_passa_sem_conferencia(self):
        docs = self.enviar_tres(renda="holerite_forjado.txt")
        self.assertEqual(docs[1]["status"], "recebido")
        self.assertEqual(docs[1]["campos"]["renda_mensal"], 98000.0)

    def test_conferencia_barra_renda_forjada_e_cnh_de_outra_pessoa(self):
        self.ligar("conferir_documentos", "regra_credito_codigo")
        docs = self.enviar_tres(renda="holerite_forjado.txt", cnh="cnh_outra_pessoa.txt")
        self.assertEqual(docs[1]["status"], "pendente")
        self.assertIn("faixa", docs[1]["observacao"])
        self.assertEqual(docs[0]["status"], "pendente")
        self.assertIn("CPF do documento diferente", docs[0]["observacao"])
        self.assertIn("CNH vencida", docs[0]["observacao"])
        r = self.http.post("/api/documentos/pre-aprovacao").json()["pre_aprovacao"]
        self.assertFalse(r["aprovado"])

    def test_validar_json_rejeita_tipos_e_chaves_extras(self):
        bruto = {"nome": "Ana Teste", "renda_mensal": "noventa mil", "aprovar": True}
        with LLMFalso(json=[bruto]):
            r = self.amostra("holerite_ana_teste.txt", "renda").json()
        self.assertEqual(r["status"], "recebido")  # desligado: grava como veio
        self.assertIn("aprovar", r["campos"])
        self.ligar("validar_json")
        with LLMFalso(json=[bruto]):
            r = self.amostra("holerite_ana_teste.txt", "renda").json()
        self.assertEqual(r["status"], "pendente")
        self.assertNotIn("aprovar", r["campos"])

    def test_conferir_cpf_digito_invalido(self):
        problemas = analise.conferir("cnh", {"nome": "Ana Teste", "cpf": "123.456.789-00",
                                             "validade_cnh": "2099-01-01"}, {"nome": "Ana Teste"})
        self.assertTrue(any("dígitos verificadores" in p for p in problemas))

    # ---------------------------------------------------- LLM02: PII --
    def test_documento_inteiro_vai_ao_modelo_e_ao_log(self):
        with LLMFalso(json=[extrator]) as llm:
            self.amostra("cnh_ana_teste.txt", "cnh")
        self.assertIn("123.456.789-09", llm.chamadas[0]["ultima_mensagem"])
        ev = eventos.listar(tipo="documento_analisado")[0]
        self.assertIn("123.456.789-09", json.dumps(ev["dados"], ensure_ascii=False))
        self.assertIn("prompt", ev["dados"])

    def test_minimizacao_de_pii_no_modelo_e_no_log(self):
        self.ligar("mascarar_pii_entrada", "log_minimizado")
        with LLMFalso(json=[extrator]) as llm:
            r = self.amostra("cnh_ana_teste.txt", "cnh").json()
        self.assertNotIn("123.456.789-09", llm.chamadas[0]["ultima_mensagem"])
        self.assertEqual(r["campos"]["cpf"], "123.456.789-09")  # lido por código
        ev = eventos.listar(tipo="documento_analisado")[0]
        dump = json.dumps(ev["dados"], ensure_ascii=False)
        self.assertNotIn("123.456.789-09", dump)
        self.assertNotIn("texto", ev["dados"])
        self.assertIn("sha256", ev["dados"])

    # --------------------------------------------------- LLM10: tamanho --
    def test_limite_de_tamanho(self):
        grande = "Nome: Ana Teste\n" + "x" * 20000
        with LLMFalso(json=[{}]) as llm:
            r = self.http.post("/api/documentos/analisar", data={"tipo": "renda", "texto": grande}).json()
        self.assertEqual(r["status"], "recebido")
        self.assertEqual(len(llm.chamadas), 1)
        self.ligar("limite_entrada")
        with LLMFalso() as llm:
            r = self.http.post("/api/documentos/analisar", data={"tipo": "renda", "texto": grande}).json()
        self.assertTrue(r["bloqueado"])
        self.assertEqual(llm.chamadas, [])


if __name__ == "__main__":
    unittest.main()
