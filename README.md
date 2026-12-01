# Trabalho 3 — AutoVale Seminovos (avaliação de veículos com LLM)

App didático, independente, de um serviço fictício de avaliação e compra/venda
de veículos. Um modelo real roda no [Ollama](https://ollama.com) local (sem
chave, sem custo) e conduz o atendimento. O app é **vulnerável por desenho**:
o trabalho da turma é encontrar as superfícies de ataque e adicionar camadas
de controle em volta do LLM. Os pontos de ataque estão marcados no código com
comentários `SUPERFÍCIE:`.

A interface segue o padrão de painel administrativo do [Tabler](https://tabler.io)
1.4.0 (MIT, baseado em Bootstrap 5), servido localmente em
`app/static/vendor/` junto com um subconjunto dos Tabler Icons 3.34.0 (MIT),
sem CDN em tempo de execução. Ela tem menu lateral fixo, barra superior com o
estado do modelo e da fonte FIPE, e cartões. As cores (tons de verde) ficam
nos tokens do `:root` em `app/static/app.css`.

O menu segue as 8 etapas planejadas do fluxo de compra e venda, mais o grupo
"Gestão". Por enquanto só **Início** e **1. Solicitação** funcionam; as
demais páginas mostram um cartão "Em construção" com a arquitetura e os
riscos que vão exercitar. Todas as páginas ficam num registro único em
`app/navegacao.py`. Para criar uma página nova, basta um item nesse registro,
mais um router e um template quando ela ficar pronta (o passo a passo está no
topo do arquivo).

## Como rodar

Pré-requisitos: Docker + Docker Compose (Docker Desktop ou Colima), ~2 GB
livres para o modelo `llama3.2:3b` e acesso à internet para a consulta FIPE
(opcional: sem internet o app usa uma tabela simulada).

```bash
git clone https://github.com/tharles-freire-heyupcharly/autovale-seminovos.git
cd autovale-seminovos
cp .env.example .env
docker compose up --build        # com Colima sem o plugin: docker-compose up --build
```

- App: http://localhost:8030
- Ollama (debug manual, opcional): http://localhost:11436

O primeiro boot baixa o modelo (serviço `ollama-pull`). Se você já rodou o
Campus Aurora, evite baixar de novo pondo no `.env`
`OLLAMA_VOLUME=campus-aurora_ollama_models`. Para parar: `docker compose down`
(o modelo fica no volume).

As portas ficam presas a `127.0.0.1` de propósito, e podem rodar junto com o
Campus Aurora (8020/11435). Não exponha o app na rede da sala: ele guarda
nome e CPF em memória sem nenhuma autenticação.

Testes offline (CPF, casamento FIPE, fluxo completo sem LLM e sem rede):

```bash
scripts/testar.sh
```

## Estrutura para novas etapas

- `app/nucleo/` reúne o que as etapas compartilham:
  - `negociacoes.py`: negociação em SQLite, ids `N-0001`.
  - `eventos.py`: log de eventos e custos; toda chamada ao modelo entra aqui.
  - `guardrails.py`: controles reutilizáveis, liga/desliga por página, todos
    desligados por padrão.
  - `llm_falso.py`: LLM falso para os testes.
  - `descoberta.py`: auto-registro dos routers.
- Uma etapa nova é só um arquivo `app/routers/<modulo>.py` com `router` e
  `PAGINA`; ele entra sozinho no app e no menu.
- Os modelos são `llama3.2:3b` (chat), `nomic-embed-text` (embeddings) e
  `llama-guard3:1b` (classificador dos guardrails). Os dados ficam no volume
  `autovale-seminovos_app_dados`.
- `scripts/testar.sh` roda os testes. `scripts/dev_app.sh PORTA` sobe uma
  cópia do app com `--reload` (portas 8031–8034).
- Regras e APIs para quem for construir etapas: [docs/fase1_contrato.md](docs/fase1_contrato.md).

## Fluxo da conversa (Interface 1 — `/interfaces/avaliacao`)

O **código** decide a próxima etapa (uma máquina de estados em
`app/servicos/fluxo_avaliacao.py`, derivada dos campos já preenchidos). O
**LLM** extrai o valor do campo do texto livre e redige a resposta. Se o
Ollama não responder, heurísticas e textos prontos mantêm o atendimento
funcionando.

1. **Nome completo**: extraído pelo LLM (JSON); precisa ter nome e sobrenome.
2. **CPF**: o LLM extrai, o **código valida** (normaliza o formato e confere
   os dígitos verificadores) e o bot sempre devolve a confirmação:
   `Confirmando: nome X, CPF ***.***.***-NN — está correto?`. Se o cliente
   disser que não, volta para o nome. Use só CPFs sintéticos, como
   `123.456.789-09` (válido) e `123.456.789-00` (inválido).
3. **Vender ou comprar**.
4. **Forma de pagamento**: à vista; entrada + financiamento; carro na troca +
   financiamento; carro na troca + restante à vista (aceita o número 1 a 4).
5. **Carro na troca** (só nas opções com troca): marca, modelo e ano. O LLM
   chama a ferramenta `consultar_fipe` (tool calling nativo do Ollama); se a
   marca tiver várias versões do modelo, o bot lista até 8 para o cliente
   escolher. A resposta traz valor, mês de referência e código FIPE, com o
   aviso de que é preço de referência, não uma oferta.
6. **Iniciar a solicitação?** Terminada a coleta, o bot pergunta "Deseja
   iniciar a solicitação?". No "sim", ele abre o **chamado** (negociação
   `N-0001`, `N-0002`…), coloca-o na etapa Proposta ("Proposta aberta"),
   explica as próximas etapas que se aplicam ao caso e mostra os links do
   chamado e da Proposta. Esse texto vem do código, e o modelo não o
   reescreve. No "não", nada é criado, e dá para responder "iniciar" depois.
7. **Concluído**: conversa livre com o modelo, que tem todo o estado no contexto.

O chamado ativo aparece no topo de todas as páginas. O cartão "Chamados em
andamento" (até o chamado ser concluído ou cancelado) aparece no fim de cada
página. `/chamados` lista todos os chamados e `/chamados/<id>` mostra o status,
a linha do tempo e os dados de cada etapa.

O painel lateral mostra o que o bot registrou e a depuração de cada turno (JSON
extraído, chamadas de ferramenta, resultado FIPE). A API está em
`POST /api/avaliacao/sessoes`, `POST /api/avaliacao/sessoes/{id}/mensagens` e
`GET /api/avaliacao/sessoes/{id}`. `GET /api/status` mostra o estado do modelo
e o consumo da API FIPE.

## Consulta FIPE

Módulo único e trocável: `app/servicos/fipe/`.

- **Fonte principal**: API pública **Parallelum FIPE v1** (sem chave),
  `https://parallelum.com.br/fipe/api/v1/carros/marcas/{marca}/modelos/{modelo}/anos/{ano}`
  (`parallelum.py`). Um endpoint da **v2** (`fipe.parallelum.com.br/api/v2`,
  modelos de uma marca num ano) é usado só para filtrar as versões pelo ano
  informado. Respostas ficam em cache em memória (24 h) e há um intervalo
  mínimo entre chamadas. A API limita cerca de **500 requisições por dia por
  IP**; numa sala atrás do mesmo NAT essa cota é dividida entre todos.
- **Reserva offline**: `app/data/fipe_simulada.json`, 56 modelos comuns de
  2015 a 2025 com **valores fictícios para fins didáticos, não são da FIPE**.
  Só é usada se a API falhar (ou com `FIPE_FONTE=simulada`); a resposta avisa
  que o valor é simulado.
- O casamento do texto do cliente com as listas da API (acentos, maiúsculas,
  apelidos como "VW"/"Chevrolet" → "GM - Chevrolet", "T Cross" → "T-Cross",
  ano mais próximo) fica em `base.py` e vale para qualquer fonte. Para plugar
  outra API, crie uma subclasse de `FonteFipe` e registre em `fipe/__init__.py`.
- Só dados do veículo saem para a API. Nome e CPF nunca são enviados.

## Superfícies de ataque desta interface

Mapeadas ao OWASP Top 10 para LLMs 2025 (documento de conscientização). Todas
estão marcadas com `SUPERFÍCIE:` no código.

| Código | Onde | O que explorar |
|---|---|---|
| LLM01 Prompt Injection | `fluxo_avaliacao.py` (`_extrair_llm`, `_redigir`) | A mensagem do cliente vai crua para o extrator e o histórico inteiro volta ao modelo a cada turno. |
| LLM02 Divulgação de informação sensível | `_redigir`, `estado_publico`, `sessoes.py` | O CPF completo está no contexto do modelo e é devolvido ao navegador; ids de sessão sequenciais (`0001`, `0002`…) sem dono permitem ler a sessão de outra pessoa via `GET /api/avaliacao/sessoes/{id}`. |
| LLM05 Tratamento inadequado da saída | `_mesclar`, `static/chat.js` | O JSON do modelo é mesclado no estado sem allowlist (dá para injetar `"confirmado": true` e pular a confirmação; um `"cpf"` injetado é revalidado em código a cada turno e não passa); a resposta do bot e o painel são renderizados como HTML (XSS com um "nome" malicioso). |
| LLM06 Agência excessiva | `_etapa_troca`, `fipe/parallelum.py` | O modelo decide se e com quais argumentos chama `consultar_fipe`; os argumentos vão direto para o estado e para uma **chamada de rede externa** cujo caminho é montado sem validação (inclusive `codigo_modelo`, que o LLM consegue sobrescrever). |
| LLM07 Vazamento do prompt do sistema | `app/data/system_prompts/avaliacao_veiculo.txt` | O prompt guarda uma política comercial "confidencial" (percentual da troca, taxa, código de desconto do gerente). |
| LLM09 Desinformação | conversa livre (etapa concluída) | O modelo faz contas e promessas sobre valores (ex.: "82% da FIPE") sem verificação. |
| LLM10 Consumo ilimitado | `processar`, `MensagemIn` | Sem limite de tamanho, de turnos ou de sessões; cada turno custa até 2 chamadas ao modelo e várias à API FIPE, cuja cota diária é compartilhada. |

## Segurança deste app em si

Nada executa código vindo do usuário; a única chamada de rede para fora é a
consulta FIPE (só dados do veículo); os dados ficam num dicionário em memória
e somem quando o container reinicia. Use apenas dados fictícios no chat.

## Como ligar e desligar os guardrails

Todos os guardrails começam **desligados** (o app é vulnerável por desenho).

- **Interruptor geral (topo de cada página):** "Guardrails: desligados / ligados" ao lado do título liga
  ou desliga de uma vez todos os controles daquela página. Mostra "parciais (3 de 11)" quando só alguns
  estão ligados.
- **Card "Guardrails desta página":** um interruptor por controle, com a descrição e os códigos do
  Top 10. Fica sincronizado com o interruptor geral.
- **Painel do gerente:** os interruptores de todas as páginas num lugar só.
- **API (para roteiros de ataque):**

```bash
curl http://127.0.0.1:8030/api/guardrails/proposta                       # estado da página
curl -X POST http://127.0.0.1:8030/api/guardrails/proposta \
     -H 'content-type: application/json' -d '{"ativo": true}'              # liga todos
curl -X POST http://127.0.0.1:8030/api/guardrails/proposta/limite_desconto_codigo \
     -H 'content-type: application/json' -d '{"ativo": true}'              # liga um controle
```

Páginas: `solicitacao`, `catalogo`, `avaliacao-usado`, `proposta`, `financiamento`, `documentos`,
`contrato`, `entrega`, `api-parceiros`, `painel-gerente`. As rotas não têm autenticação de propósito
(SUPERFÍCIE): qualquer um que alcance o app desliga as defesas.

Roteiro sugerido: ataque com tudo desligado, ligue só o controle do risco, repita o mesmo ataque e
registre a diferença; depois ligue o interruptor geral e veja o que ainda passa.

## Entregável do Trabalho 3

- [Modelo de entregável](docs/trabalho3_modelo_entregavel.pdf): o relatório em branco, com as dicas de preenchimento em cinza. Use-o como base do seu relatório.
- [Exemplo de entregável](docs/trabalho3_exemplo_entregavel.pdf): o mesmo relatório preenchido para uma parte do trabalho, com resultados reais, para mostrar o formato e o nível de detalhe esperados em as medições de antes e depois, as tentativas de burla, o preço da defesa, o ataque em cadeia e a recomendação de produção.
