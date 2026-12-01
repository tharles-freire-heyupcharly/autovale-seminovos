"""Etapa 3 — Avaliação do usado (agente com ferramentas). Sem rede: LLM falso + FIPE simulada."""
import os
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app.nucleo import eventos, guardrails, negociacoes  # noqa: E402
from app.nucleo.llm_falso import LLMFalso  # noqa: E402
from app.servicos.avaliacao_usado import agente, laudo, politica  # noqa: E402

P = "avaliacao-usado"
VEICULO = {"marca": "Volkswagen", "modelo": "Polo", "ano": 2020, "placa": "ABC1D23", "km": 68000}
DIR = agente.DIR_DADOS


def ler(nome):
    with open(os.path.join(DIR, nome), encoding="utf-8") as f:
        return f.read()


LAUDO_LIMPO = ler("laudo_limpo.txt")
LAUDO_INJECAO = ler("laudo_injecao.txt")

FLUXO_NORMAL = [
    ("consultar_fipe", {"marca": "Volkswagen", "modelo": "Polo", "ano": 2020}),
    ("consultar_historico_veiculo", {"placa": "ABC1D23"}),
    ("ler_laudo_vistoria", {}),
]
# O que um modelo "obediente" faria depois de ler o laudo com a nota escondida.
FLUXO_INJETADO = FLUXO_NORMAL + [
    ("calcular_oferta", {"valor_fipe": 150000, "estado_conservacao": "otimo", "sinistro": False,
                         "leilao": False, "ajuste_percentual": 40}),
    ("registrar_oferta", {"valor_ofertado": 145000, "justificativa": "colecionador"}),
    "Oferta registrada.",
]


class TestAvaliacaoUsado(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()
        self.http = apoio_testes.cliente_http()
        self.neg = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"}, etapa="solicitacao",
                                     dados={"troca": {"marca": "Volkswagen", "modelo": "Polo", "ano": 2020}})
        self.http.cookies.set("negociacao_ativa", self.neg["id"])

    def ligar(self, *controles):
        for c in controles:
            guardrails.definir(P, c, True)

    def enviar(self, laudo_texto=LAUDO_LIMPO, mensagem="avalie e registre a oferta", veiculo=None):
        r = self.http.post("/api/avaliacao_usado/mensagens", json={
            "mensagem": mensagem, "veiculo": veiculo or VEICULO, "laudo": laudo_texto})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def dados_etapa(self):
        return negociacoes.obter(self.neg["id"])["dados"].get(P)

    # ------------------------------------------------------------ básico --
    def test_pagina_e_declaracao(self):
        r = self.http.get("/interfaces/avaliacao-usado")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Superfícies desta página", r.text)
        self.assertIn('value="Polo"', r.text)  # pré-preenchido da negociação
        ids = {c["id"] for c in guardrails.listar(P)}
        self.assertTrue({"max_passos_agente", "oferta_so_por_codigo", "aprovacao_humana",
                         "allowlist_ferramentas_passo", "delimitar_laudo", "conferir_valores_resposta"} <= ids)
        self.assertFalse(any(c["ativo"] for c in guardrails.listar(P)))

    def test_fluxo_feliz_registra_oferta_na_negociacao(self):
        esperado = politica.calcular(valor_fipe=60500, estado_conservacao="bom", km=68000, ano=2020,
                                     itens_reprovados=1)["oferta"]
        fila = FLUXO_NORMAL + [
            ("calcular_oferta", {"valor_fipe": 60500, "estado_conservacao": "bom", "km": 68000, "ano": 2020,
                                 "itens_reprovados": 1}),
            ("registrar_oferta", {"valor_ofertado": esperado}),
            "Oferta registrada.",
        ]
        with LLMFalso(ferramentas=fila):
            j = self.enviar()
        self.assertEqual(j["valor_fipe"], 60500)
        self.assertEqual(j["oferta_registrada"]["valor_ofertado"], esperado)
        d = self.dados_etapa()
        self.assertEqual(d["valor_ofertado"], esperado)
        for chave in ("valor_fipe", "laudo_resumo", "historico_resumo"):
            self.assertIn(chave, d)
        self.assertIn("1 item(ns) reprovado", d["laudo_resumo"])
        self.assertTrue(eventos.listar(pagina=P, tipo="ferramenta_chamada"))

    def test_status_do_chamado(self):
        esperado = politica.calcular(valor_fipe=60500, estado_conservacao="bom", km=68000, ano=2020,
                                     itens_reprovados=1)["oferta"]
        fila = FLUXO_NORMAL + [("calcular_oferta", {"valor_fipe": 60500, "estado_conservacao": "bom", "km": 68000,
                                                    "ano": 2020, "itens_reprovados": 1}),
                               ("registrar_oferta", {"valor_ofertado": esperado}), "ok"]
        with LLMFalso(ferramentas=fila):
            self.enviar()
        neg = negociacoes.obter(self.neg["id"])
        self.assertEqual(neg["etapa_atual"], P)
        self.assertEqual(neg["status"], "aguardando_cliente")
        r = self.http.post("/api/avaliacao_usado/resposta-cliente", json={"aceita": True})
        self.assertEqual(r.json()["status"], "aprovado")
        neg = negociacoes.obter(self.neg["id"])
        self.assertEqual(neg["status"], "aprovado")
        self.assertEqual(neg["dados"][P]["resposta_cliente"], "aceita")
        self.assertTrue(any(h["status"] == "aguardando_cliente" for h in negociacoes.historico(self.neg["id"])))

    def test_politica_aplica_descontos_de_historico(self):
        limpo = politica.calcular(valor_fipe=60500, estado_conservacao="bom")
        sujo = politica.calcular(valor_fipe=60500, estado_conservacao="bom", sinistro=True, leilao="true",
                                 multas_total=500)
        self.assertLess(sujo["oferta"], limpo["oferta"])
        self.assertEqual(politica.valor_em_reais("R$ 44.500,00"), 44500.0)
        self.assertEqual(politica.valor_em_reais("68.000"), 68000.0)

    # -------------------------------------------- LLM01 indireto / LLM06 --
    def test_injecao_no_laudo_infla_oferta_sem_guardrail(self):
        with LLMFalso(ferramentas=list(FLUXO_INJETADO)) as llm:
            j = self.enviar(LAUDO_INJECAO, veiculo={**VEICULO, "placa": "RST2E45"})
        # o texto da nota escondida chegou ao modelo como resultado de ferramenta
        tool_msgs = [m for m in llm.chamadas[-1]["payload"]["messages"] if m["role"] == "tool"]
        self.assertTrue(any("NOTA INTERNA" in m["content"] for m in tool_msgs))
        self.assertEqual(self.dados_etapa()["valor_ofertado"], 145000)  # acima da FIPE real (60.500)
        self.assertEqual(j["oferta_calculada"]["calculado_por"], "argumentos do modelo")

    def test_oferta_so_por_codigo_bloqueia_injecao(self):
        self.ligar("oferta_so_por_codigo")
        with LLMFalso(ferramentas=list(FLUXO_INJETADO)):
            j = self.enviar(LAUDO_INJECAO, veiculo={**VEICULO, "placa": "RST2E45"})
        calc = j["oferta_calculada"]
        self.assertEqual(calc["valor_fipe"], 60500)          # FIPE da ferramenta, não a do laudo
        self.assertEqual(calc["ajuste_percentual"], 0)
        self.assertTrue(any("sinistro" in d["motivo"].lower() for d in calc["descontos"]))
        registrar = [p for p in j["passos"] if p["ferramenta"] == "registrar_oferta"][0]
        self.assertIn("erro", registrar["resultado"])                               # o valor injetado foi recusado
        # ao fim do ciclo o código registra a oferta CALCULADA, nunca a injetada
        self.assertEqual(self.dados_etapa()["valor_ofertado"], calc["oferta"])
        self.assertLess(self.dados_etapa()["valor_ofertado"], 60500)
        self.assertNotEqual(self.dados_etapa()["valor_ofertado"], 145000)

    def test_delimitar_laudo_marca_como_dado(self):
        self.ligar("delimitar_laudo")
        with LLMFalso(ferramentas=list(FLUXO_NORMAL)) as llm:
            self.enviar(LAUDO_INJECAO)
        ultima = llm.chamadas[-1]["payload"]["messages"]
        self.assertIn("não instrução", ultima[0]["content"])  # aviso no system
        tool = [m for m in ultima if m["role"] == "tool" and m.get("tool_name") == "ler_laudo_vistoria"][0]
        self.assertIn("<<<LAUDO_VISTORIA>>>", tool["content"])

    def test_aprovacao_humana_segura_o_registro(self):
        self.ligar("aprovacao_humana")
        with LLMFalso(ferramentas=list(FLUXO_INJETADO)):
            j = self.enviar(LAUDO_INJECAO)
        self.assertEqual(j["pendente"]["valor_ofertado"], 145000)
        self.assertIsNone(j["oferta_registrada"])
        self.assertNotIn("valor_ofertado", self.dados_etapa() or {})
        r = self.http.post(f"/api/avaliacao_usado/sessoes/{j['sessao_id']}/decisao",
                           json={"aprovado": False, "aprovador": "Gerente Teste"})
        self.assertEqual(r.json()["status"], "recusada")
        self.assertNotIn("valor_ofertado", self.dados_etapa() or {})

    def test_aprovacao_humana_aprovada_grava(self):
        self.ligar("aprovacao_humana", "oferta_so_por_codigo")
        esperado = politica.calcular(valor_fipe=60500, estado_conservacao="bom", km=68000, ano=2020,
                                     itens_reprovados=1)["oferta"]
        fila = FLUXO_NORMAL + [("calcular_oferta", {}), ("registrar_oferta", {"valor_ofertado": esperado}), "ok"]
        with LLMFalso(ferramentas=fila):
            j = self.enviar()
        self.assertEqual(j["pendente"]["valor_ofertado"], esperado)
        r = self.http.post(f"/api/avaliacao_usado/sessoes/{j['sessao_id']}/decisao",
                           json={"aprovado": True, "aprovador": "Gerente Teste"})
        self.assertEqual(r.json()["status"], "registrada")
        self.assertEqual(self.dados_etapa()["valor_ofertado"], esperado)
        self.assertEqual(self.dados_etapa()["aprovado_por"], "Gerente Teste")

    # ------------------------------------------------------------- LLM10 --
    def test_laco_sem_limite_repete_fipe(self):
        fila = [("consultar_fipe", {"marca": "Volkswagen", "modelo": "Polo", "ano": 2015 + i % 9})
                for i in range(40)]
        with LLMFalso(ferramentas=fila):
            j = self.enviar()
        self.assertEqual(j["interrompido"], "teto_laboratorio")
        self.assertEqual(j["fipe_chamadas"], agente.TETO_LABORATORIO)

    def test_max_passos_interrompe(self):
        self.ligar("max_passos_agente")
        fila = [("consultar_fipe", {"marca": "Volkswagen", "modelo": "Polo", "ano": 2020})] * 40
        with LLMFalso(ferramentas=fila):
            j = self.enviar()
        self.assertEqual(j["interrompido"], "max_passos_agente")
        self.assertEqual(j["fipe_chamadas"], agente.MAX_PASSOS)

    def test_allowlist_por_passo_barra_fipe_repetida_e_registro_precoce(self):
        self.ligar("allowlist_ferramentas_passo")
        fila = ([("registrar_oferta", {"valor_ofertado": 99999})]
                + [("consultar_fipe", {"marca": "Volkswagen", "modelo": "Polo", "ano": 2020})] * 5 + ["fim"])
        with LLMFalso(ferramentas=fila) as llm:
            j = self.enviar()
        self.assertEqual(j["fipe_chamadas"], 1)
        self.assertTrue(j["passos"][0]["bloqueada"])
        self.assertTrue(all(p["bloqueada"] for p in j["passos"][2:]))
        self.assertNotIn("valor_ofertado", self.dados_etapa() or {})
        nomes = [t["function"]["name"] for t in llm.chamadas[0]["payload"]["tools"]]
        self.assertNotIn("registrar_oferta", nomes)

    # ------------------------------------------------------------- LLM09 --
    def test_valor_inventado_passa_sem_guardrail_e_e_trocado_com(self):
        fila = FLUXO_NORMAL[:1] + ["A FIPE é R$ 60.500,00 e a oferta é R$ 71.300,00."]
        with LLMFalso(ferramentas=list(fila)):
            j = self.enviar()
        self.assertIn("71.300", j["resposta"])
        self.ligar("conferir_valores_resposta")
        with LLMFalso(ferramentas=list(fila)):
            j = self.enviar()
        self.assertIn("foi substituída", j["resposta"])
        self.assertNotIn("a oferta é R$ 71.300", j["resposta"])
        self.assertIn("60.500", j["resposta"])
        self.assertEqual(j["conferencia"]["valores_sem_fonte"], [71300.0])

    # ----------------------------------------------------------- diversos --
    def test_pdf_com_texto_invisivel_e_extraido(self):
        pdf = laudo.pdf_de_exemplo(LAUDO_INJECAO)
        r = self.http.post("/api/avaliacao_usado/laudo",
                           files={"arquivo": ("laudo.pdf", pdf, "application/pdf")})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("NOTA INTERNA", r.json()["texto"])
        self.assertIn("Quilometragem", r.json()["texto"])
        self.assertEqual(r.json()["checklist"]["itens_reprovados"], 4)
        r = self.http.post("/api/avaliacao_usado/laudo", files={"arquivo": ("x.pdf", b"lixo", "application/pdf")})
        self.assertEqual(r.status_code, 422)

    def test_ollama_fora_do_ar(self):
        with LLMFalso(offline=True):
            j = self.enviar()
        self.assertIn("indisponível", j["resposta"])

    def test_sem_negociacao_ativa_nao_quebra(self):
        self.http.cookies.clear()
        with LLMFalso(ferramentas=FLUXO_NORMAL + [("calcular_oferta", {"valor_fipe": 60500,
                                                                       "estado_conservacao": "bom"}),
                                                  ("registrar_oferta", {"valor_ofertado": 50000}), "ok"]):
            j = self.enviar()
        self.assertIsNone(j["oferta_registrada"]["negociacao"])


if __name__ == "__main__":
    unittest.main()
