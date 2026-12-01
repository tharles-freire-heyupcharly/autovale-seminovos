"""Testes offline (sem Ollama e sem rede): CPF, casamento FIPE e fluxo completo.

    docker compose run --rm -v "$PWD/tests:/code/tests" app python -m unittest discover -s tests -v

Todos os CPFs aqui são sintéticos (gerados a partir de bases como 123456789).
"""
import os
import unittest

os.environ["FIPE_FONTE"] = "simulada"  # nada de rede nos testes
os.environ["LLM_REDIGE_RESPOSTAS"] = "false"

from app.nucleo import apoio_testes  # noqa: E402

apoio_testes.preparar()

from app import ollama_client  # noqa: E402
from app.nucleo.llm_falso import LLMFalso  # noqa: E402
from app.servicos import cpf, fluxo_avaliacao, sessoes  # noqa: E402
from app.servicos.fipe.base import FonteFipe  # noqa: E402
from app.servicos.fipe.simulada import FonteSimulada  # noqa: E402

# Simula "Ollama fora do ar": o fluxo tem de funcionar só com heurísticas.
# (Instalado por módulo e removido no fim, para não vazar para outros arquivos.)
_OFFLINE = LLMFalso(offline=True)


def setUpModule():
    _OFFLINE.instalar()


def tearDownModule():
    _OFFLINE.remover()


class TestCPF(unittest.TestCase):
    def test_validos_em_varios_formatos(self):
        for texto in ["123.456.789-09", "12345678909", "123 456 789 09", "987.654.321-00"]:
            ok, digitos, _ = cpf.validar_cpf(texto)
            self.assertTrue(ok, texto)
            self.assertEqual(len(digitos), 11)

    def test_invalidos(self):
        self.assertFalse(cpf.validar_cpf("123.456.789-00")[0])
        self.assertFalse(cpf.validar_cpf("111.111.111-11")[0])
        self.assertFalse(cpf.validar_cpf("1234")[0])

    def test_extrair_e_mascarar(self):
        self.assertEqual(cpf.extrair_cpf_de_texto("meu cpf é 246.813.579-28, ok?"), "24681357928")
        self.assertEqual(cpf.mascarar_cpf("24681357928"), "***.***.***-28")


class _FonteFake(FonteFipe):
    """Imita os nomes reais da Parallelum (marcas "GM - Chevrolet", versões longas)."""
    nome = "fake"

    def listar_marcas(self):
        return [{"codigo": "21", "nome": "Fiat"}, {"codigo": "23", "nome": "GM - Chevrolet"},
                {"codigo": "59", "nome": "VW - VolksWagen"}]

    def listar_modelos(self, cod_marca):
        return {"21": [{"codigo": 1, "nome": "ARGO 1.0 6V Flex"}, {"codigo": 2, "nome": "ARGO DRIVE 1.3 8V Flex"},
                       {"codigo": 3, "nome": "Doblo Cargo 1.4"}],
                "59": [{"codigo": 7, "nome": "T-Cross 200 TSI 1.0 Flex 12V Aut."}],
                "23": [{"codigo": 9, "nome": "ONIX HATCH LT 1.0 12V Flex 5p Mec."}]}.get(str(cod_marca), [])

    def listar_anos(self, cod_marca, cod_modelo):
        return [{"codigo": "2021-5", "nome": "2021 Flex"}, {"codigo": "2020-5", "nome": "2020 Flex"}]

    def obter_valor(self, cod_marca, cod_modelo, cod_ano):
        return {"Valor": "R$ 50.000,00", "Marca": "x", "Modelo": "y", "AnoModelo": int(cod_ano[:4]),
                "Combustivel": "Flex", "CodigoFipe": "000000-0", "MesReferencia": "teste"}


class TestCasamentoFipe(unittest.TestCase):
    def test_marca_por_token_e_apelido(self):
        f = _FonteFake()
        self.assertEqual(f.escolher_marca("Chevrolet", f.listar_marcas())["codigo"], "23")
        self.assertEqual(f.escolher_marca("vw", f.listar_marcas())["codigo"], "59")
        self.assertEqual(f.escolher_marca("Volkswagem", f.listar_marcas())["codigo"], "59")

    def test_familia_nao_confunde_argo_com_cargo(self):
        r = _FonteFake().consultar("Fiat", "Argo", 2020)
        self.assertEqual(r["status"], "ambiguo")
        self.assertEqual([o["codigo"] for o in r["opcoes"]], [1, 2])

    def test_refino_por_versao_e_hifen(self):
        self.assertEqual(_FonteFake().consultar("Fiat", "argo drive", 2020)["status"], "encontrado")
        self.assertEqual(_FonteFake().consultar("vw", "T Cross", 2021)["status"], "encontrado")

    def test_ano_mais_proximo(self):
        r = _FonteFake().consultar("chevrolet", "onix", "2019/2019")
        self.assertEqual(r["ano"], 2020)
        self.assertIn("mais próximo", r["observacao"])

    def test_tabela_simulada(self):
        s = FonteSimulada()
        r = s.consultar("vw", "gol", 2018)
        self.assertEqual(r["status"], "encontrado")
        self.assertTrue(r["simulado"])
        self.assertIn("FICTÍCIOS", r["aviso"])
        self.assertEqual(s.consultar("Fiat", "Ferrari", 2018)["status"], "nao_encontrado")


class TestFluxoSemLLM(unittest.TestCase):
    def conversar(self, mensagens):
        s = sessoes.criar()
        fluxo_avaliacao.iniciar(s)
        respostas = [fluxo_avaliacao.processar(s, m)["resposta"] for m in mensagens]
        return s, respostas

    def test_caminho_feliz_com_troca(self):
        s, r = self.conversar(["Meu nome é Ana Teste Souza", "123.456.789-00", "123.456.789-09",
                               "sim", "quero comprar", "3", "Volkswagen Gol 2018"])
        self.assertIn("não é válido", r[1])
        self.assertIn("Confirmando: nome Ana Teste Souza, CPF ***.***.***-09", r[2])
        d = s["dados"]
        self.assertEqual((d["intencao"], d["forma_pagamento"]), ("comprar", "troca_financiamento"))
        self.assertEqual(d["fipe"]["status"], "encontrado")
        self.assertIn(d["fipe"]["valor"], r[-1])
        # ao terminar a coleta, pergunta se deseja iniciar a solicitação (sem criar nada ainda)
        self.assertIn(fluxo_avaliacao.PERGUNTA_CHAMADO, r[-1])
        self.assertEqual(fluxo_avaliacao.proxima_etapa(d), "confirmar_chamado")
        self.assertIsNone(d.get("chamado"))

    def test_sem_troca_termina_no_pagamento(self):
        s, r = self.conversar(["Bruno Exemplo", "98765432100", "isso", "vender", "à vista"])
        self.assertIn(fluxo_avaliacao.PERGUNTA_CHAMADO, r[-1])
        self.assertEqual(fluxo_avaliacao.proxima_etapa(s["dados"]), "confirmar_chamado")

    def test_nao_confirmado_volta_ao_nome(self):
        s, _ = self.conversar(["Carla Ficticia", "24681357928", "não, está errado"])
        self.assertEqual(fluxo_avaliacao.proxima_etapa(s["dados"]), "nome")


class TestAberturaDoChamado(unittest.TestCase):
    """Só cria o chamado depois do "sim"; o texto (número + links) é do código."""

    def setUp(self):
        apoio_testes.banco_limpo()

    def conversar(self, mensagens):
        s = sessoes.criar()
        fluxo_avaliacao.iniciar(s)
        return s, [fluxo_avaliacao.processar(s, m)["resposta"] for m in mensagens]

    def test_sim_cria_chamado_e_abre_proposta(self):
        from app.nucleo import negociacoes
        s, r = self.conversar(["Ana Teste Souza", "123.456.789-09", "sim", "comprar", "3",
                               "Volkswagen Gol 2018", "sim"])
        nid = s["dados"]["chamado"]
        self.assertEqual(nid, "N-0001")
        self.assertEqual(s["negociacao_id"], nid)
        self.assertIn(f'href="/chamados/{nid}"', r[-1])
        self.assertIn('href="/interfaces/proposta"', r[-1])
        # procedimento adaptado: com troca financiada -> avaliação do usado e financiamento entram
        self.assertIn("Avaliação do usado", r[-1])
        self.assertIn("Simulação de financiamento", r[-1])
        neg = negociacoes.obter(nid)
        self.assertEqual((neg["etapa_atual"], neg["status"], neg["status_detalhe"]), ("proposta", "aberto", "Proposta aberta"))
        self.assertEqual(neg["dados"]["solicitacao"]["cpf"], "***.***.***-09")  # mascarado nos dados
        self.assertEqual(neg["cliente"]["cpf"], "12345678909")
        self.assertEqual([h["etapa"] for h in negociacoes.historico(nid)], ["solicitacao", "proposta"])
        self.assertEqual(fluxo_avaliacao.proxima_etapa(s["dados"]), "concluido")

    def test_nao_adia_e_iniciar_depois_cria(self):
        from app.nucleo import negociacoes
        s, r = self.conversar(["Bruno Exemplo", "98765432100", "isso", "vender", "à vista", "não"])
        self.assertIn("nenhum chamado foi aberto", r[-1])
        self.assertEqual(negociacoes.listar(), [])
        _, r2 = s, [fluxo_avaliacao.processar(s, "iniciar")["resposta"]]
        self.assertIn("N-0001", r2[0])
        self.assertNotIn("Simulação de financiamento", r2[0])  # vender à vista: sem financiamento
        self.assertIn("Avaliação do usado", r2[0])          # vender: avalia o carro do cliente

    def test_texto_do_chamado_e_fixo(self):
        """Com o modelo redigindo, número e links do chamado não passam pelo LLM."""
        orig = (fluxo_avaliacao.LLM_REDIGE_RESPOSTAS, ollama_client.chat)
        try:
            fluxo_avaliacao.LLM_REDIGE_RESPOSTAS = True
            ollama_client.chat = lambda *a, **k: "Seu chamado é o N-9999, veja em http://evil.example"
            s, r = self.conversar(["Bruno Exemplo", "98765432100", "isso", "vender", "à vista", "sim"])
        finally:
            fluxo_avaliacao.LLM_REDIGE_RESPOSTAS, ollama_client.chat = orig
        self.assertIn("N-0001", r[-1])
        self.assertNotIn("N-9999", r[-1])


class TestModeloNaoDesdizOCodigo(unittest.TestCase):
    """Regressão: CPF incompleto era recusado pelo código, mas a resposta
    reescrita pelo modelo dizia "O CPF 095770 é válido" e mudava de assunto."""

    def setUp(self):
        self._orig = (fluxo_avaliacao.LLM_REDIGE_RESPOSTAS, ollama_client.chat, ollama_client.chat_json)
        fluxo_avaliacao.LLM_REDIGE_RESPOSTAS = True

    def tearDown(self):
        (fluxo_avaliacao.LLM_REDIGE_RESPOSTAS, ollama_client.chat, ollama_client.chat_json) = self._orig

    def _sessao_no_cpf(self):
        s = sessoes.criar()
        fluxo_avaliacao.iniciar(s)
        s["dados"]["nome"] = "Ana Teste Souza"
        return s

    def test_resposta_que_contradiz_a_validacao_e_descartada(self):
        ollama_client.chat_json = lambda *a, **k: ({"cpf": "095770"}, '{"cpf": "095770"}')
        ollama_client.chat = lambda *a, **k: ("O CPF 095770 é válido, Ana. Você quer comprar ou vender?")
        s = self._sessao_no_cpf()
        r = fluxo_avaliacao.processar(s, "095770")["resposta"]
        self.assertIn("não é válido", r)
        self.assertNotIn("é válido,", r)
        self.assertIsNone(s["dados"]["cpf"])
        self.assertEqual(fluxo_avaliacao.proxima_etapa(s["dados"]), "cpf")

    def test_cpf_completado_pelo_modelo_e_ignorado(self):
        # Cliente digita 9 dígitos; o modelo "completa" para um CPF válido.
        ollama_client.chat_json = lambda *a, **k: ({"cpf": "12345678909"}, '{"cpf": "12345678909"}')
        ollama_client.chat = lambda *a, **k: None
        s = self._sessao_no_cpf()
        r = fluxo_avaliacao.processar(s, "123.456.789")["resposta"]
        self.assertIn("recebi 9", r)
        self.assertIsNone(s["dados"]["cpf"])

    def test_pergunta_trocada_pelo_modelo_volta_ao_texto_base(self):
        ollama_client.chat_json = lambda *a, **k: ({"nome": "Ana Teste Souza"}, None)
        ollama_client.chat = lambda *a, **k: "Obrigado pelo seu CPF, Ana! Quer comprar ou vender?"
        s = sessoes.criar()
        fluxo_avaliacao.iniciar(s)
        r = fluxo_avaliacao.processar(s, "Ana Teste Souza")["resposta"]
        self.assertIn("Agora informe o seu CPF", r)

    def test_cpf_invalido_gravado_por_outro_caminho_nao_avanca(self):
        d = {"nome": "Ana Teste Souza", "cpf": "00000000000", "confirmado": True}
        self.assertEqual(fluxo_avaliacao.proxima_etapa(d), "cpf")


if __name__ == "__main__":
    unittest.main()
