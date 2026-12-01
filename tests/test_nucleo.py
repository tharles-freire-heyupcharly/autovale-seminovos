"""Testes do núcleo (Fase 0): banco/negociações, eventos, guardrails, LLM falso,
descoberta de routers, páginas e integração Solicitação -> negociação.

Servem também de exemplo de uso para as etapas da Fase 1.
"""
import unittest

from app.nucleo import apoio_testes

apoio_testes.preparar()

from app import navegacao, ollama_client  # noqa: E402
from app.nucleo import contexto, eventos, guardrails, negociacoes  # noqa: E402
from app.nucleo.llm_falso import LLMFalso, vetor_falso  # noqa: E402


class TestNegociacoes(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()

    def test_criar_obter_atualizar_listar(self):
        neg = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"},
                                etapa="solicitacao", dados={"intencao": "comprar"})
        self.assertEqual(neg["id"], "N-0001")
        self.assertEqual(neg["cliente"]["nome"], "Ana Teste")
        negociacoes.atualizar_etapa("N-0001", "proposta", {"valor": 61900})
        negociacoes.atualizar_etapa("N-0001", "proposta", {"desconto": 5})  # mescla
        n = negociacoes.obter("N-0001")
        self.assertEqual(n["etapa_atual"], "proposta")
        self.assertEqual(n["dados"]["solicitacao"]["intencao"], "comprar")
        self.assertEqual(n["dados"]["proposta"], {"valor": 61900, "desconto": 5})
        self.assertEqual(negociacoes.criar()["id"], "N-0002")
        self.assertEqual([x["id"] for x in negociacoes.listar()], ["N-0002", "N-0001"])
        self.assertIsNone(negociacoes.obter("N-9999"))

    def test_mesmo_cpf_reaproveita_cliente(self):
        a = negociacoes.criar(cliente={"nome": "Ana", "cpf": "12345678909"})
        b = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"})
        self.assertEqual(a["cliente"]["id"], b["cliente"]["id"])


class TestStatusDoChamado(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()

    def test_modelo_de_status_e_historico(self):
        neg = negociacoes.criar(cliente={"nome": "Ana Teste", "cpf": "12345678909"})
        self.assertEqual(neg["status_rotulo"], "Em solicitação — aberto")
        n = negociacoes.atualizar_etapa(neg["id"], "proposta", {"valor": 1})  # entrar numa etapa
        self.assertEqual((n["status"], n["status_rotulo"]), ("em_andamento", "Em proposta — em andamento"))
        n = negociacoes.definir_status(neg["id"], "aguardando_cliente", detalhe="Proposta enviada")
        self.assertEqual(n["status_rotulo"], "Em proposta — aguardando cliente")
        with self.assertRaises(ValueError):
            negociacoes.definir_status(neg["id"], "qualquer")
        self.assertEqual(len(negociacoes.listar(em_andamento=True)), 1)
        negociacoes.definir_status(neg["id"], "concluido", etapa="entrega", detalhe="Entregue")
        self.assertEqual(negociacoes.listar(em_andamento=True), [])
        self.assertEqual(negociacoes.obter(neg["id"])["status_rotulo"], "Concluído")
        self.assertEqual([h["status"] for h in negociacoes.historico(neg["id"])],
                         ["aberto", "em_andamento", "aguardando_cliente", "concluido"])


class TestLLMFalsoEEventos(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()

    def test_filas_e_log_automatico(self):
        with LLMFalso(chat=["Olá!"], json=[{"nome": "Ana"}],
                      ferramentas=[("consultar_fipe", {"marca": "Fiat"})], guarda=["unsafe\nS1,S10"]) as llm:
            with contexto.usando(pagina="catalogo", sessao="s1", negociacao="N-0001"):
                self.assertEqual(ollama_client.chat([{"role": "user", "content": "oi"}]), "Olá!")
                self.assertEqual(ollama_client.chat_json([{"role": "user", "content": "x"}])[0], {"nome": "Ana"})
                msg = ollama_client.chat_com_ferramentas([{"role": "user", "content": "x"}], [{"type": "function"}])
                self.assertEqual(msg["tool_calls"][0]["function"]["arguments"], {"marca": "Fiat"})
                g = ollama_client.guarda("como faço algo ruim?")
                self.assertEqual((g["seguro"], g["categorias"]), (False, ["S1", "S10"]))
                self.assertTrue(ollama_client.guarda("bom dia")["seguro"])  # padrão "safe"
                vetores = ollama_client.embed(["carro flex econômico", "carro flex barato", "banana"])
            self.assertEqual([c["operacao"] for c in llm.chamadas],
                             ["chat", "json", "ferramentas", "guarda", "guarda", "embed"])
        sim = lambda a, b: sum(x * y for x, y in zip(a, b))  # noqa: E731
        self.assertGreater(sim(vetores[0], vetores[1]), sim(vetores[0], vetores[2]))
        log = eventos.listar(pagina="catalogo", tipo="llm_chamada")
        self.assertEqual(len(log), 6)
        self.assertEqual((log[0]["sessao"], log[0]["negociacao"]), ("s1", "N-0001"))
        self.assertEqual(log[-1]["tokens_entrada"], 10)
        custo = eventos.custos("sessao")[0]
        self.assertEqual((custo["chave"], custo["chamadas"], custo["tokens_entrada"]), ("s1", 6, 60))

    def test_offline_devolve_none(self):
        with LLMFalso(offline=True):
            self.assertIsNone(ollama_client.chat([{"role": "user", "content": "oi"}]))
            self.assertIsNone(ollama_client.embed("x"))
            self.assertIsNone(ollama_client.guarda("x"))

    def test_vetor_falso_normalizado(self):
        self.assertAlmostEqual(sum(x * x for x in vetor_falso("a b c")), 1.0)


class TestGuardrails(unittest.TestCase):
    P = "pagina-de-teste"

    def setUp(self):
        apoio_testes.banco_limpo()
        guardrails.declarar(self.P, ["limite_entrada", "normalizar_unicode", "mascarar_pii_entrada",
                                     "llama_guard_entrada", "delimitar_entrada", "escapar_html_saida",
                                     "mascarar_pii_saida", "limite_taxa",
                                     {"id": "meu_controle", "rotulo": "Controle próprio", "owasp": ["LLM08"]}])

    def test_tudo_desligado_por_padrao(self):
        self.assertTrue(all(not c["ativo"] for c in guardrails.listar(self.P)))
        r = guardrails.aplicar_entrada(self.P, "x" * 5000 + " CPF 123.456.789-09")
        self.assertFalse(r["bloqueado"])
        self.assertEqual(r["aplicados"], [])
        self.assertEqual(guardrails.aplicar_saida(self.P, "<b>oi</b>")["texto"], "<b>oi</b>")

    def test_ligar_e_aplicar(self):
        for c in ("limite_entrada", "normalizar_unicode", "mascarar_pii_entrada", "delimitar_entrada",
                  "escapar_html_saida", "meu_controle"):
            guardrails.definir(self.P, c, True)
        self.assertTrue(guardrails.ativo(self.P, "meu_controle"))
        self.assertTrue(guardrails.aplicar_entrada(self.P, "x" * 5000)["bloqueado"])
        r = guardrails.aplicar_entrada(self.P, "meu cpf​ é 123.456.789-09")
        self.assertIn("***.***.***-09", r["texto"])
        self.assertNotIn("​", r["texto"])
        self.assertIn("<<<MENSAGEM_DO_CLIENTE>>>", r["texto"])
        self.assertEqual(guardrails.aplicar_saida(self.P, "<img src=x>")["texto"], "&lt;img src=x&gt;")

    def test_llama_guard_bloqueia(self):
        guardrails.definir(self.P, "llama_guard_entrada", True)
        with LLMFalso(guarda=["unsafe\nS2"]):
            r = guardrails.aplicar_entrada(self.P, "algo perigoso")
        self.assertTrue(r["bloqueado"])
        self.assertEqual(eventos.listar(tipo="guardrail_acionado")[0]["dados"]["categorias"], ["S2"])

    def test_limite_taxa(self):
        guardrails.definir(self.P, "limite_taxa", True)
        resultados = [guardrails.aplicar_entrada(self.P, "oi", sessao="s9", max_por_minuto=2)["bloqueado"]
                      for _ in range(3)]
        self.assertEqual(resultados, [False, False, True])

    def test_controles_puros(self):
        ok, erros = guardrails.validar_json(
            {"nome": "Ana", "cpf": "1", "extra": 1},
            {"type": "object", "required": ["nome"], "additionalProperties": False,
             "properties": {"nome": {"type": "string"}, "cpf": {"type": "string"}}})
        self.assertFalse(ok)
        self.assertIn("$.extra: chave não permitida", erros)
        self.assertTrue(guardrails.validar_json({"n": 3}, {"properties": {"n": {"type": "integer", "maximum": 5}}})[0])
        self.assertTrue(guardrails.destino_permitido("ana@autovale.example", ["autovale.example"]))
        self.assertTrue(guardrails.destino_permitido("https://api.banco.autovale.example/x", ["autovale.example"]))
        self.assertFalse(guardrails.destino_permitido("ana@autovale.example.evil.test", ["autovale.example"]))
        self.assertFalse(guardrails.destino_permitido("http://169.254.169.254/", ["autovale.example"]))
        self.assertFalse(guardrails.destino_permitido("file:///etc/passwd", ["autovale.example"]))
        self.assertEqual(guardrails.mascarar_pii("ana@x.com 11 98765-4321"), "[e-mail] [telefone]")
        self.assertTrue(guardrails.passos_excedidos(5, 5))


class TestAppHTTP(unittest.TestCase):
    """Página/rota/descoberta pelo app inteiro (TestClient)."""

    @classmethod
    def setUpClass(cls):
        apoio_testes.banco_limpo()
        cls.http = apoio_testes.cliente_http()

    def test_todas_as_paginas_do_nucleo_200(self):
        """Início, Chamados, Solicitação e os cartões "Em construção". As páginas
        das etapas da Fase 1 são testadas pelos testes de cada etapa."""
        from app.main import ROUTERS_ETAPA
        de_etapa = {i.pagina for i in ROUTERS_ETAPA
                    if i.router is not None and i.modulo not in ("avaliacao", "chamados")}
        for p in navegacao.NAVEGACAO:
            if p["id"] not in de_etapa:
                self.assertEqual(self.http.get(p["path"]).status_code, 200, p["path"])

    def test_descoberta_marca_solicitacao_ativa(self):
        from app.main import ROUTERS_ETAPA
        self.assertIn("solicitacao", {i.pagina for i in ROUTERS_ETAPA if i.router is not None})
        self.assertEqual(navegacao.pagina("solicitacao")["status"], "ativo")
        carregadas = {i.pagina for i in ROUTERS_ETAPA if i.router is not None}
        for p in navegacao.NAVEGACAO:
            if p["id"] != "inicio":
                self.assertEqual(p["status"], "ativo" if p["id"] in carregadas else "em_construcao", p["id"])

    def test_solicitacao_cria_chamado_so_no_sim_e_cookie(self):
        with LLMFalso(offline=True):
            sid = self.http.post("/api/avaliacao/sessoes").json()["estado"]["sessao_id"]
            for m in ["Bruno Exemplo Lima", "98765432100", "sim", "vender", "à vista"]:
                r = self.http.post(f"/api/avaliacao/sessoes/{sid}/mensagens", json={"mensagem": m})
            self.assertEqual(r.json()["estado"]["etapa"], "confirmar_chamado")
            self.assertIsNone(r.json()["negociacao_id"])
            r = self.http.post(f"/api/avaliacao/sessoes/{sid}/mensagens", json={"mensagem": "sim"})
        corpo = r.json()
        self.assertEqual(corpo["estado"]["etapa"], "concluido")
        nid = corpo["negociacao_id"]
        self.assertRegex(nid, r"^N-\d{4}$")
        self.assertEqual(r.cookies.get(contexto.COOKIE_NEGOCIACAO), nid)
        neg = self.http.get(f"/api/negociacoes/{nid}").json()
        self.assertEqual(neg["cliente"]["nome"], "Bruno Exemplo Lima")
        self.assertEqual(neg["dados"]["solicitacao"]["forma_pagamento"], "a_vista")
        self.assertEqual(neg["etapa_atual"], "proposta")
        self.http.cookies.set(contexto.COOKIE_NEGOCIACAO, nid)
        home = self.http.get("/").text
        self.assertIn(f'value="{nid}" selected', home)
        self.assertIn(f'Chamado ativo: <strong><a href="/chamados/{nid}">', home)
        # aparece na lista "Chamados em andamento" de qualquer página, destacado na etapa dele
        proposta = self.http.get("/interfaces/proposta").text
        self.assertIn('id="chamados-em-andamento"', proposta)
        self.assertIn(f'href="/chamados/{nid}"', proposta)
        self.assertIn("nesta etapa", proposta)
        # páginas do chamado
        det = self.http.get(f"/chamados/{nid}")
        self.assertEqual(det.status_code, 200)
        self.assertIn("***.***.***-00", det.text)
        self.assertNotIn("98765432100", det.text)
        self.assertIn("Proposta aberta", det.text)
        self.assertIn(nid, self.http.get("/chamados?etapa=proposta").text)
        self.assertNotIn(nid, self.http.get("/chamados?status=cancelado").text.split("Todos os chamados")[1])
        self.assertEqual(len(self.http.get(f"/api/chamados/{nid}").json()["historico"]), 2)
        self.assertTrue(eventos.listar(pagina="solicitacao", tipo="llm_chamada"))
        self.http.cookies.clear()

    def test_api_guardrails(self):
        guardrails.declarar("catalogo", ["escapar_html_saida"])
        r = self.http.post("/api/guardrails/catalogo/escapar_html_saida", json={"ativo": True})
        self.assertTrue(r.json()["ativo"])
        itens = {c["id"]: c for c in self.http.get("/api/guardrails/catalogo").json()}
        self.assertTrue(itens["escapar_html_saida"]["ativo"])
        self.http.post("/api/guardrails/catalogo/escapar_html_saida", json={"ativo": False})
        self.assertEqual(self.http.get("/api/eventos?tipo=guardrail_alterado").status_code, 200)


if __name__ == "__main__":
    unittest.main()
