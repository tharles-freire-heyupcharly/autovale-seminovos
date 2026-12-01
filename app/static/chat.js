// Chat do assistente de avaliação (Interface 1). JS puro, sem framework.
// Fluxo: cria uma sessão no servidor, envia cada mensagem para
// /api/avaliacao/sessoes/{id}/mensagens e atualiza o painel com o estado
// que o servidor devolve (o que o bot "acredita" ter coletado).
(function () {
  const log = document.getElementById("chat-log");
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-input");
  const botao = document.getElementById("chat-enviar");
  const dl = document.getElementById("painel-dados");
  const debugPre = document.getElementById("painel-debug");
  let sessaoId = null;

  const ROTULOS = {
    nome: "Nome", cpf: "CPF", confirmado: "Confirmado", intencao: "Intenção",
    forma_pagamento: "Pagamento", troca: "Carro na troca", fipe: "Tabela FIPE",
    chamado: "Chamado",
  };
  let chamadoConhecido = null;

  function adicionar(texto, quem, pendente) {
    const div = document.createElement("div");
    div.className = "msg " + quem + (pendente ? " pendente" : "");
    if (quem === "bot") {
      // SUPERFÍCIE (LLM05 — tratamento inadequado da saída): a resposta do
      // modelo é inserida como HTML, sem escapar. Um nome como
      // "<img src=x onerror=alert(1)>" ecoado pelo bot vira XSS. Controle:
      // usar textContent (ou sanitizar) — saída de LLM é dado, não marcação.
      div.innerHTML = texto;
    } else {
      div.textContent = texto;
    }
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
  }

  function resumoTroca(t) {
    if (!t) return "—";
    return [t.marca, t.modelo, t.ano].filter(Boolean).join(" ") || "—";
  }

  function resumoFipe(f) {
    if (!f) return "—";
    if (f.status !== "encontrado") return f.status + (f.motivo ? " (" + f.motivo + ")" : "");
    let s = f.valor + " · " + f.mes_referencia + " · código " + f.codigo_fipe + " · fonte " + f.fonte;
    if (f.simulado) s += ' · <span class="aviso-simulado">SIMULADO (valores fictícios)</span>';
    return s;
  }

  // Situação de cada campo no painel: pendente / válido / inválido / não se aplica.
  const SITUACAO = {
    pendente: '<span class="badge bg-yellow-lt">pendente</span>',
    valido: '<span class="badge bg-green-lt">válido</span>',
    invalido: '<span class="badge bg-red-lt">inválido</span>',
    na: '<span class="badge bg-secondary-lt">não se aplica</span>',
  };

  function situacao(chave, d, etapa) {
    const temTroca = String(d.forma_pagamento || "").indexOf("troca") >= 0;
    const v = d[chave];
    if (chave === "cpf") {
      if (!v) return "pendente";
      // o servidor revalida o CPF guardado: se continua na etapa "cpf", é inválido
      return etapa === "cpf" ? "invalido" : "valido";
    }
    if (chave === "confirmado") return v === true ? "valido" : "pendente";
    if (chave === "chamado") return v ? "valido" : "pendente";
    if (chave === "troca") {
      if (!temTroca) return d.forma_pagamento ? "na" : "pendente";
      return v && v.marca && v.modelo && v.ano ? "valido" : "pendente";
    }
    if (chave === "fipe") {
      if (!temTroca) return d.forma_pagamento ? "na" : "pendente";
      if (!v || v.status === "ambiguo") return "pendente";
      return v.status === "encontrado" ? "valido" : "invalido";
    }
    return v ? "valido" : "pendente";
  }

  function atualizarPainel(estado, debug) {
    if (!estado) return;
    document.getElementById("sessao-id").textContent = estado.sessao_id;
    document.getElementById("etapa").textContent = estado.etapa;
    const d = estado.dados || {};
    let html = "";
    for (const chave of Object.keys(ROTULOS)) {
      let valor = d[chave];
      if (chave === "troca") valor = resumoTroca(valor);
      else if (chave === "fipe") valor = resumoFipe(valor);
      else if (chave === "confirmado") valor = valor === true ? "sim" : "—";
      else if (chave === "chamado") valor = valor ? '<a href="/chamados/' + valor + '">' + valor + "</a>" : (d.chamado_adiado ? "adiado pelo cliente" : "—");
      else if (valor === null || valor === undefined) valor = "—";
      // SUPERFÍCIE (LLM05/LLM02): o painel também monta HTML com valores que
      // vieram do modelo (nome extraído, troca...) e mostra o CPF completo.
      html += '<div class="av-campo"><div class="av-campo-topo"><span class="av-campo-rotulo">' +
        ROTULOS[chave] + "</span>" + SITUACAO[situacao(chave, d, estado.etapa)] +
        '</div><div class="av-campo-valor">' + valor + "</div></div>";
    }
    dl.innerHTML = html;
    if (debug) debugPre.textContent = JSON.stringify(debug, null, 2);
  }

  async function novaConversa() {
    log.innerHTML = "";
    debugPre.textContent = "—";
    const resp = await fetch("/api/avaliacao/sessoes", { method: "POST" });
    const json = await resp.json();
    sessaoId = json.estado.sessao_id;
    adicionar(json.resposta, "bot");
    atualizarPainel(json.estado);
    input.focus();
  }

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const texto = input.value.trim();
    if (!texto || !sessaoId) return;
    input.value = "";
    adicionar(texto, "user");
    const aguardando = adicionar("Consultando o modelo local (Ollama)...", "bot", true);
    botao.disabled = true;
    try {
      const resp = await fetch("/api/avaliacao/sessoes/" + sessaoId + "/mensagens", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mensagem: texto }),
      });
      const json = await resp.json();
      aguardando.remove();
      if (!resp.ok) {
        adicionar("Erro: " + (json.detail || resp.status), "bot");
        return;
      }
      adicionar(json.resposta, "bot");
      atualizarPainel(json.estado, json.debug);
      if (json.negociacao_id && json.negociacao_id !== chamadoConhecido) {
        chamadoConhecido = json.negociacao_id;
        atualizarBlocosDeChamado();
      }
    } catch (err) {
      aguardando.remove();
      adicionar("Erro de rede: " + err, "bot");
    } finally {
      botao.disabled = false;
      input.focus();
    }
  });

  // Chamado recém-criado: recarrega (sem recarregar a página) a barra "Chamado
  // ativo", o seletor da barra superior e o cartão "Chamados em andamento".
  async function atualizarBlocosDeChamado() {
    try {
      const html = await (await fetch(location.href)).text();
      const novo = new DOMParser().parseFromString(html, "text/html");
      ["chamado-ativo", "chamados-em-andamento", "negociacao-ativa"].forEach((id) => {
        const atual = document.getElementById(id);
        const vindo = novo.getElementById(id);
        if (!atual || !vindo) return;
        // o <select> mantém o elemento (e o listener de layout.js); só troca as opções
        if (id === "negociacao-ativa") atual.innerHTML = vindo.innerHTML;
        else atual.replaceWith(document.importNode(vindo, true));
      });
    } catch (e) { /* só cosmético */ }
  }

  document.getElementById("nova-conversa").addEventListener("click", novaConversa);

  fetch("/api/status").then((r) => r.json()).then((s) => {
    const el = document.getElementById("status-modelo");
    if (!el) return;
    const llm = s.llm || {};
    let txt = llm.modelo_baixado
      ? "Modelo local " + llm.modelo + " pronto."
      : "Modelo local ainda indisponível (pode estar baixando): o atendimento segue com respostas prontas e heurísticas.";
    txt += " Fonte FIPE: " + (s.fipe ? s.fipe.fonte : "?") + (s.fipe && s.fipe.reserva ? " (reserva: " + s.fipe.reserva + ")" : "") + ".";
    el.textContent = txt;
  }).catch(() => {});

  novaConversa();
})();
