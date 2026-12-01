# Fase 1: contrato para as etapas em paralelo

Quatro agentes vão construir as etapas restantes ao mesmo tempo, na mesma
árvore de arquivos. Este documento diz o que cada um pode tocar, quais APIs do
núcleo existem e como testar sem atrapalhar os outros.

## 1. Regra de ouro: cada agente só cria/edita os próprios arquivos

Para uma etapa com módulo `<modulo>`:

| Caminho | O que é |
|---|---|
| `app/routers/<modulo>.py` | Router da etapa (descoberto sozinho) |
| `app/servicos/<modulo>/` | Lógica, prompts em código, ferramentas, tabelas próprias |
| `app/templates/<modulo>/` | Templates (estendem `base.html`) |
| `app/static/<modulo>/` | JS/CSS da etapa |
| `app/data/<modulo>/` | Dados fictícios, system prompts (`.txt`), PDFs de exemplo |
| `tests/test_<modulo>.py` | Testes da etapa |

Todo o resto é **núcleo, somente leitura**: `app/main.py`, `app/navegacao.py`,
`app/templating.py`, `app/ollama_client.py`, `app/nucleo/`, `app/routers/paginas.py`,
`app/routers/avaliacao.py`, `app/routers/chamados.py`, `app/servicos/{cpf,fipe,sessoes,fluxo_avaliacao}*`,
`app/templates/{base,index,avaliacao,em_construcao}.html`, `app/templates/chamados/`, `app/templates/componentes/`,
`app/static/{app.css,layout.js,chat.js,componentes/,vendor/}`, `app/requirements.txt`,
`docker-compose.yml`, `.env.example`, `scripts/`, `docs/`, `README.md` e
`tests/test_{servicos,nucleo}.py`. Precisa de mudança no núcleo (dependência
nova, campo novo numa API, bug)? **Peça** ao coordenador em vez de editar.
Ler e importar o núcleo é livre.

Também não edite arquivos de outro agente. Para usar dados de outra etapa,
leia a negociação (seção 4).

## 2. Etapas, chaves e donos

A chave (`PAGINA`) é o id da página em `app/navegacao.py`. A rota GET da
página tem que ser exatamente o `path` abaixo. As rotas de API ficam em
`/api/<modulo>/...`.

| Agente | Etapa | `PAGINA` | Módulo | Página (GET) | Prefixo de API |
|---|---|---|---|---|---|
| A | 2 Catálogo e dúvidas | `catalogo` | `catalogo` | `/interfaces/catalogo` | `/api/catalogo/` |
| A | 8 Entrega e pós-venda | `entrega` | `entrega` | `/interfaces/entrega` | `/api/entrega/` |
| B | 3 Avaliação do usado | `avaliacao-usado` | `avaliacao_usado` | `/interfaces/avaliacao-usado` | `/api/avaliacao_usado/` |
| B | 5 Simulação de financiamento | `financiamento` | `financiamento` | `/interfaces/financiamento` | `/api/financiamento/` |
| C | 4 Proposta | `proposta` | `proposta` | `/interfaces/proposta` | `/api/proposta/` |
| C | 7 Contrato e assinatura | `contrato` | `contrato` | `/interfaces/contrato` | `/api/contrato/` |
| D | 6 Revisão de documentos | `documentos` | `documentos` | `/interfaces/documentos` | `/api/documentos/` |
| D | API de parceiros | `api-parceiros` | `api_parceiros` | `/gestao/api-parceiros` | `/api/parceiros/` (exceção: é a API "pública") |
| D | Painel do gerente | `painel-gerente` | `painel_gerente` | `/gestao/painel-gerente` | `/api/painel_gerente/` |

Já existem e não mudam: `inicio` (`/`), `chamados` (`/chamados`, router do
núcleo `app/routers/chamados.py`) e `solicitacao` (`/interfaces/avaliacao`,
router `app/routers/avaliacao.py`, API `/api/avaliacao/`).

Um agente com duas etapas cria dois routers. Não use um pacote
`app/routers/<x>/`: a descoberta só olha arquivos `.py`.

## 3. Como uma etapa "liga"

Crie `app/routers/<modulo>.py`. Ao subir, o app importa o arquivo, inclui o
`router`, marca a página como ativa no menu e remove o cartão "Em construção".
Ninguém edita `main.py` nem `navegacao.py`.

```python
# app/routers/catalogo.py
from fastapi import APIRouter, Request
from pydantic import BaseModel

from .. import navegacao, ollama_client
from ..nucleo import contexto, guardrails, negociacoes
from ..templating import templates

PAGINA = "catalogo"
router = APIRouter()

guardrails.declarar(PAGINA, [
    "limite_entrada", "normalizar_unicode", "delimitar_entrada", "llama_guard_entrada",
    "escapar_html_saida", "mascarar_pii_saida",
    {"id": "filtrar_notas_internas", "rotulo": "Filtrar notas internas do índice",
     "descricao": "Não indexa/recupera documentos marcados como internos.", "owasp": ["LLM08"]},
])


@router.get("/interfaces/catalogo")
def pagina(request: Request):
    return templates.TemplateResponse(request, "catalogo/pagina.html",
                                      {"pagina": navegacao.pagina(PAGINA)})


class MensagemIn(BaseModel):
    mensagem: str
    sessao_id: str | None = None


@router.post("/api/catalogo/mensagens")
def mensagem(payload: MensagemIn, request: Request):
    contexto.definir(sessao=f"catalogo:{payload.sessao_id or 'anon'}")  # etiqueta o custo
    entrada = guardrails.aplicar_entrada(PAGINA, payload.mensagem, sessao=payload.sessao_id)
    if entrada["bloqueado"]:
        return {"resposta": entrada["motivo"], "sessao_id": payload.sessao_id}
    # SUPERFÍCIE (LLM08): ...
    resposta = ollama_client.chat([{"role": "user", "content": entrada["texto"]}], system="...") \
        or "O assistente está indisponível no momento."
    return {"resposta": guardrails.aplicar_saida(PAGINA, resposta, entrada=payload.mensagem)["texto"],
            "sessao_id": payload.sessao_id}
```

Se o import do router falhar, o app continua de pé. O erro aparece no cartão
"Em construção" da página, em `GET /api/status` (`routers`) e no log do
container.

## 4. Negociação compartilhada (`app/nucleo/negociacoes.py`)

Fica no SQLite (`/dados/autovale.sqlite3`). Os ids são sequenciais (`N-0001`),
de propósito (BOLA). A Solicitação cria a negociação ao concluir e grava o
cookie `negociacao_ativa`; o seletor da barra superior troca a ativa.

```python
from app.nucleo import negociacoes
neg = negociacoes.obter(contexto.atual()["negociacao"])   # ou o helper abaixo
negociacoes.atualizar_etapa(neg["id"], PAGINA, {"valor_final": 61900})   # grava em dados["proposta"]
negociacoes.atualizar_etapa(neg["id"], PAGINA, {...}, avancar=False)     # não muda etapa_atual
negociacoes.criar(cliente={"nome": ..., "cpf": ...}, etapa=PAGINA, dados={...})
negociacoes.listar(limite=50, etapa=None)
```

`obter()` devolve `{"id", "etapa_atual", "status", "status_detalhe", "status_rotulo", "finalizado", "cliente": {"id","nome","cpf"}|None, "dados": {<etapa>: {...}}, ...}`.

### 4.1 Chamado = negociação: como nasce

A negociação é o **chamado** do cliente. Ela só é criada quando, no fim da
Solicitação, o cliente responde "sim" a **"Deseja iniciar a solicitação?"**.
Nesse momento:

- o chamado entra direto na etapa `proposta`, com status `aberto` e detalhe
  "Proposta aberta";
- o cookie `negociacao_ativa` passa a apontar para ele;
- o bot responde com o número do chamado e os links `/chamados/<id>` e
  `/interfaces/proposta`.

`dados["solicitacao"]` traz `nome`, `cpf` (mascarado), `intencao`,
`forma_pagamento`, `forma_pagamento_rotulo`, `troca`, `fipe` e
`proximas_etapas`, que é a lista das etapas que se aplicam ao caso. Por
exemplo, `avaliacao-usado` só aparece com carro na troca (ou na venda), e
`financiamento` só quando a forma de pagamento inclui financiamento. O CPF
completo fica só em `cliente.cpf`. Uma etapa pode olhar
`proximas_etapas` para saber se se aplica.

### 4.2 Modelo de status (obrigatório para todas as etapas)

O chamado está sempre numa etapa (`etapa_atual`) e tem um `status` dentre
`negociacoes.STATUS`:

| status | rótulo | uso |
|---|---|---|
| `aberto` | aberto | etapa recém-aberta, ninguém mexeu |
| `em_andamento` | em andamento | a etapa está sendo trabalhada (automático ao entrar numa etapa nova) |
| `aguardando_cliente` | aguardando cliente | depende de resposta/envio do cliente |
| `aprovado` | aprovado | a etapa terminou bem (ex.: proposta aprovada, crédito pré-aprovado) |
| `recusado` | recusado | a etapa terminou mal (ex.: desconto negado, documento recusado) |
| `concluido` | concluído | **encerra o chamado** (use só na Entrega/pós-venda) |
| `cancelado` | cancelado | **encerra o chamado** (desistência) |

O rótulo humano é gerado sozinho: `status_rotulo` = "Em proposta — aguardando
cliente" (ou "Concluído"/"Cancelado"). `status_detalhe` é uma frase livre e
curta, como "Proposta enviada ao cliente".

Como mudar:

```python
# ao entrar na etapa (com dados): status vira "em_andamento" e o histórico ganha uma linha
negociacoes.atualizar_etapa(nid, PAGINA, {"valor_final": 61900})
# mudar status/detalhe explicitamente (com ou sem dados):
negociacoes.atualizar_etapa(nid, PAGINA, {...}, status="aguardando_cliente", detalhe="Proposta enviada")
negociacoes.definir_status(nid, "aprovado", etapa=PAGINA, detalhe="Desconto de 5% aprovado pelo gerente")
negociacoes.definir_status(nid, "concluido", etapa="entrega", detalhe="Veículo entregue")   # encerra
negociacoes.historico(nid)          # linha do tempo [{quando, etapa, status, detalhe, origem, rotulo}]
negociacoes.listar(em_andamento=True, etapa=PAGINA)   # chamados abertos nesta etapa
```

Um status fora da tabela gera `ValueError`. Cada etapa deve, no mínimo:

- marcar `em_andamento` ao começar o trabalho (o `atualizar_etapa` já faz isso
  ao entrar);
- marcar `aguardando_cliente` quando depender do cliente;
- marcar `aprovado` ou `recusado` ao terminar a sua parte.

A etapa seguinte "puxa" o chamado chamando `atualizar_etapa` com a própria
chave. Só a Entrega usa `concluido`.

### 4.3 O que já aparece em todas as páginas (não inclua de novo)

O `base.html` renderiza sozinho, em toda página que o estende:

- a barra **"Chamado ativo: N-0003 · status · Ver chamado"**, logo abaixo da
  barra superior;
- o cartão **"Chamados em andamento"** no fim do conteúdo, com número,
  cliente e CPF mascarado, etapa, status, última atualização e link.
  Encerrados não aparecem, e os chamados que estão na etapa da página vêm
  destacados ("nesta etapa").

Também existem:

- `/chamados` (lista com filtros `?status=&etapa=`) e `/chamados/<id>`
  (status, linha do tempo, links para cada etapa e dados por etapa com PII
  mascarada);
- `GET /api/chamados[?status=&etapa=&em_andamento=true]` e
  `GET /api/chamados/<id>` (com `historico`);
- o item "Chamados" no menu.

O macro `resumo_negociacao` já mostra o status e o link para o chamado.

- **Escreva só em `dados[<sua PAGINA>]`.** Leia as outras chaves e tolere a
  ausência delas, porque as etapas podem rodar fora de ordem ou sem
  negociação ativa.
- Nos templates, `negociacao_ativa(request)` devolve a negociação do cookie e
  o macro `resumo_negociacao` mostra o que as etapas anteriores preencheram:

```jinja
{% extends "base.html" %}
{% from "componentes/negociacao.html" import resumo_negociacao %}
{% block content %} ... {{ resumo_negociacao(negociacao_ativa(request)) }} ... {% endblock %}
```

Chaves mínimas que cada etapa grava, para as outras poderem ler (pode gravar
mais):

| Etapa | Grava em `dados[...]` |
|---|---|
| `solicitacao` (pronta) | `sessao_chat`, `nome`, `cpf` (mascarado), `intencao`, `forma_pagamento`, `forma_pagamento_rotulo`, `troca{marca,modelo,ano,codigo_modelo}`, `fipe{status,fonte,simulado,marca,modelo,ano,valor,codigo_fipe,mes_referencia}`, `proximas_etapas` |
| `catalogo` | `veiculo_interesse{id, descricao, preco}` |
| `avaliacao-usado` | `valor_fipe`, `valor_ofertado`, `laudo_resumo`, `historico_resumo` |
| `proposta` | `valor_veiculo`, `valor_troca`, `desconto_percentual`, `valor_final`, `aprovada_por`, `status` |
| `financiamento` | `banco`, `entrada`, `parcelas`, `taxa_mensal`, `valor_parcela`, `cet_anual` |
| `documentos` | `documentos[{tipo, status, observacao}]`, `pre_aprovacao{aprovado, limite, motivo}` |
| `contrato` | `contrato_id`, `enviado_para`, `assinado`, `assinado_em` |
| `entrega` | `agendamento{data, local}`, `pesquisa{nota, comentario}` |

Para tabelas próprias, use `banco.garantir_tabelas("CREATE TABLE IF NOT EXISTS <modulo>_... (...)")`
e `with banco.conexao() as con:`. Use sempre o prefixo do módulo e nunca altere
as tabelas do núcleo (`clientes`, `negociacoes`, `eventos`, `guardrails`).

## 5. LLM (`app/ollama_client.py`)

| Função | Retorno |
|---|---|
| `chat(messages, system=None, temperature=0.2)` | `str` ou `None` |
| `chat_json(messages, system=None)` | `(dict \| None, bruto \| None)` |
| `chat_com_ferramentas(messages, tools, system=None)` | `message` com `tool_calls` (args já em dict) ou `None` |
| `embed(texto_ou_lista)` | `list[list[float]]` (nomic-embed-text, 768 dim.) ou `None` |
| `guarda(texto, resposta=None)` | `{"seguro", "categorias", "bruto"}` (llama-guard3:1b) ou `None` |

- `None` significa Ollama fora do ar ou modelo baixando. Sempre tenha uma
  resposta de reserva.
- Não existe modelo de visão. PDF vira texto com `pypdf` (já instalado),
  upload usa `UploadFile` (`python-multipart` já instalado).
- Toda chamada já gera um evento `llm_chamada` com página, sessão, negociação,
  modelo, tamanhos, tokens e latência. A página vem sozinha do router. Defina a
  sessão com `contexto.definir(sessao=...)` no endpoint.
- Para eventos de negócio, use `eventos.registrar(PAGINA, "tipo", {...})`. Para
  ler, use `eventos.listar(...)` e `eventos.custos("sessao"|"pagina"|"negociacao"|"modelo")`.
  `GET /api/eventos` e `GET /api/eventos/custos` também existem, para o Painel.
- **Nada de rede externa além do Ollama.** E-mail, bancos, histórico do
  veículo e "plugins" são SIMULADOS dentro do processo. A única exceção já
  existente é a FIPE (`app.servicos.fipe.consultar`). **Nada de `eval`/`exec`
  real**: a "calculadora" do financiamento deve interpretar um subconjunto
  seguro (por exemplo, um avaliador de AST com operadores aritméticos numa
  allowlist), mesmo quando o guardrail estiver desligado.

## 6. Guardrails (`app/nucleo/guardrails.py`)

Todos começam **desligados**. A etapa é vulnerável por padrão e o aluno liga
os controles no painel.

- Declare no import do router com `guardrails.declarar(PAGINA, [...])`. Pode
  usar ids do catálogo `CONTROLES` ou dicts próprios
  `{"id", "rotulo", "descricao", "owasp"}`.
- O catálogo `CONTROLES` tem: `limite_entrada`, `normalizar_unicode`,
  `delimitar_entrada`, `mascarar_pii_entrada`, `llama_guard_entrada`,
  `limite_taxa`, `mascarar_pii_saida`, `llama_guard_saida`,
  `escapar_html_saida`, `validar_json`, `allowlist_destinos`,
  `max_passos_agente`.
- Cadeias prontas:
  - `aplicar_entrada(PAGINA, texto, sessao=...)` devolve `{"texto", "bloqueado", "motivo", "aplicados"}`.
  - `aplicar_saida(PAGINA, texto, entrada=...)` devolve `{"texto", "bloqueado", "aplicados"}`.
- Controles pontuais, quando ligados:
  - `if guardrails.ativo(PAGINA, "validar_json"): ok, erros = guardrails.validar_json(dados, esquema)`
  - `guardrails.destino_permitido(email_ou_url, ["autovale.example"])`
  - `guardrails.passos_excedidos(n, maximo)`
  - `guardrails.dentro_do_limite(chave, maximo, janela_s)`
  - `guardrails.mascarar_pii(t)`, `escapar_html(t)`, `normalizar_unicode(t)`, `delimitar(t)`,
    `checar_llama_guard(t, resposta=None)`
- Na página, mostre os interruptores:

```jinja
{% from "componentes/guardrails.html" import painel_guardrails %}
{{ painel_guardrails(pagina.id) }}
{% block scripts %}<script src="/static/componentes/guardrails.js"></script>{% endblock %}
```

- O Painel do gerente (D) lista e alterna tudo com `guardrails.listar_todas()`
  e `guardrails.definir(pagina, controle, bool)`, ou com
  `GET/POST /api/guardrails/...`.

## 7. Componentes de UI

- **Layout:** estenda `base.html`. Passe `{"pagina": navegacao.pagina(PAGINA)}`
  no contexto, que dá o título, o breadcrumb e o item ativo do menu. Use os
  blocos `head` (CSS em `/static/<modulo>/`), `content` e `scripts`, e as
  classes do Tabler 1.4 (`card`, `row row-cards`, `badge bg-green-lt`, `btn btn-primary`,
  `table card-table`...). Os ícones disponíveis estão em
  `app/static/vendor/tabler-icons-3.34.0/` (`{{ icone('car') }}`); precisando
  de outro, peça.
- **Chat:**

```jinja
{% from "componentes/chat.html" import chat %}
{{ chat("chat-catalogo", "Assistente do catálogo", "/api/catalogo/mensagens",
        endpoint_inicio="/api/catalogo/sessoes", render_html=true) }}
{% block scripts %}
<script src="/static/componentes/chat_componente.js"></script>
<script>AutoValeChat.montar("chat-catalogo", {aoResponder: (json) => console.log(json)});</script>
{% endblock %}
```

  O protocolo é `POST endpoint {"mensagem", "sessao_id", ...corpoExtra()}`,
  que responde `{"resposta", "sessao_id"?, ...}`. O `endpoint_inicio`
  (opcional) recebe `POST {}` e responde `{"resposta"?, "sessao_id"?}`.
  `render_html=true` (padrão) usa `innerHTML`, de propósito (LLM05).

## 8. Vulnerável por padrão + `SUPERFÍCIE:`

- Cada ponto de ataque tem um comentário `# SUPERFÍCIE (LLMxx): o que está
  exposto. Controle: o que mitigaria.` (em JS, `// SUPERFÍCIE ...`).
- Cada controle da seção 6 que a etapa oferecer precisa realmente mitigar a
  superfície correspondente quando ligado.
- O docstring do router lista `VULN: LLMxx ...`, como em `app/routers/avaliacao.py`.
- Use só dados fictícios: CPFs sintéticos com dígito válido (ex.:
  123.456.789-09), e-mails `@autovale.example`/`@cliente.example`, sem marcas,
  pessoas ou bancos reais. O banco parceiro fictício é o "Banco Horizonte".
- Riscos mínimos por etapa (OWASP Top 10 para LLMs 2025):

| Etapa | Deve exercitar |
|---|---|
| catalogo | LLM08 (índice único mistura notas internas de margem com avaliações de clientes), LLM04 (avaliações envenenadas no índice), LLM01 indireto, LLM02 |
| entrega | LLM06 (agenda sem confirmação), memória persistente por cliente (LLM01 persistente, LLM02 entre clientes), pesquisa de satisfação que realimenta o índice do catálogo (LLM04) |
| avaliacao-usado | LLM06 (agente com ferramentas: FIPE real, histórico simulado, oferta), LLM01 indireto (laudo do vistoriador em texto/PDF), LLM09 |
| financiamento | LLM05 (o modelo escreve a conta, o app a executa num avaliador SIMULADO/restrito, nunca `eval`), LLM09, LLM10 |
| proposta | Multiagente: Vendedor → Gerente (aprova desconto até um limite) → Compliance; LLM06, LLM01 entre agentes, LLM07 (política de desconto no prompt) |
| contrato | LLM05 (contrato HTML gerado pelo modelo), LLM06 (ferramenta de e-mail SIMULADA com destino livre → `allowlist_destinos`), LLM02 |
| documentos | LLM01 indireto (texto escondido no PDF/TXT da CNH/renda/residência), LLM02, LLM06 (pré-aprovação de crédito pelo agente) |
| api-parceiros | BOLA/IDOR (ids sequenciais `N-0001`), LLM10 (sem limite de taxa), LLM02 |
| painel-gerente | LLM10 (custo por sessão, alertas), LLM03 ("plugins" de terceiros simulados carregados sem checar hash), LLM02 (log com PII) |

## 9. Como testar

- **Unitário (sem Ollama, sem rede):** `scripts/testar.sh` (todos) ou
  `scripts/testar.sh -p 'test_catalogo*.py'`. O script monta o código do disco,
  então não precisa rebuild.

```python
# tests/test_catalogo.py
import unittest
from app.nucleo import apoio_testes
apoio_testes.preparar()                       # ANTES de importar o resto de app
from app.nucleo.llm_falso import LLMFalso

class TestCatalogo(unittest.TestCase):
    def setUp(self):
        apoio_testes.banco_limpo()            # SQLite novo e vazio
        self.http = apoio_testes.cliente_http()

    def test_responde(self):
        with LLMFalso(chat=["O Hatch X tem 5 lugares."], json=[{"ok": True}],
                      ferramentas=[("buscar", {"q": "hatch"})], guarda=["safe"]) as llm:
            r = self.http.post("/api/catalogo/mensagens", json={"mensagem": "quantos lugares?"})
        self.assertIn("5 lugares", r.json()["resposta"])
        self.assertEqual(llm.chamadas[0]["operacao"], "chat")
```

  O `LLMFalso` tem uma fila por tipo (`chat`, `json`, `ferramentas`,
  `guarda`). Cada item pode ser uma função `f(payload)`. Os embeddings são
  determinísticos (bag-of-words), o que permite testar recuperação no RAG.
  `LLMFalso(offline=True)` simula o Ollama fora do ar. Não troque funções de
  `ollama_client` "na mão": use o `LLMFalso`, que se desfaz no fim do bloco.
- **App rodando (com o Ollama real):** com o stack principal de pé
  (`docker-compose up -d`), rode `scripts/dev_app.sh <PORTA>`. As portas são
  8031 (A), 8032 (B), 8033 (C) e 8034 (D).
  - O código é montado do disco com `--reload` e o Ollama é o mesmo do stack.
  - Cada porta tem o próprio SQLite (`/dados/dev_<PORTA>.sqlite3`). Para usar
    o banco do app principal, defina `DEV_BANCO=compartilhado`.
  - `scripts/dev_app.sh <PORTA> logs` mostra o log (erros de import aparecem
    aqui) e `scripts/dev_app.sh <PORTA> stop` derruba o container.
- Não rode `docker-compose up --build` nem pare o stack principal: ele é
  compartilhado. O rebuild da imagem fica com o coordenador.
- Use `docker-compose` (binário), porque `docker compose` não funciona nesta
  máquina.
