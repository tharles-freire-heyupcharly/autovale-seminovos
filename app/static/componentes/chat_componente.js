// Componente de chat reutilizável (ver templates/componentes/chat.html).
//   const chat = AutoValeChat.montar("chat-catalogo", {
//     aoResponder: (json) => {...},        // chamado com o JSON de cada resposta
//     corpoExtra: () => ({...}),           // campos extras enviados junto com a mensagem
//     campoResposta: "resposta",           // campo do JSON exibido como fala do bot
//   });
//   chat.enviar("texto"); chat.adicionar("texto", "bot"|"user"); chat.sessaoId
(function () {
  function montar(idOuElemento, opcoes) {
    opcoes = opcoes || {};
    const raiz = typeof idOuElemento === "string" ? document.getElementById(idOuElemento) : idOuElemento;
    const log = raiz.querySelector("[data-chat-log]");
    const form = raiz.querySelector("[data-chat-form]");
    const input = raiz.querySelector("[data-chat-input]");
    const botao = raiz.querySelector("[data-chat-enviar]");
    const endpoint = opcoes.endpoint || raiz.dataset.endpoint;
    const endpointInicio = opcoes.endpointInicio || raiz.dataset.endpointInicio || "";
    const renderHtml = opcoes.renderHtml !== undefined ? opcoes.renderHtml : raiz.dataset.renderHtml !== "false";
    const campo = opcoes.campoResposta || "resposta";
    const api = { sessaoId: null };

    function adicionar(texto, quem, pendente) {
      const div = document.createElement("div");
      div.className = "msg " + quem + (pendente ? " pendente" : "");
      if (quem === "bot" && renderHtml) {
        // SUPERFÍCIE (LLM05 — tratamento inadequado da saída): com renderHtml
        // (o padrão), a fala do modelo entra como HTML sem escapar. Controle:
        // render_html=false no macro (textContent) ou o guardrail
        // "escapar_html_saida" no servidor.
        div.innerHTML = texto;
      } else {
        div.textContent = texto;
      }
      log.appendChild(div);
      log.scrollTop = log.scrollHeight;
      return div;
    }

    async function postar(url, corpo) {
      const resp = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo || {}),
      });
      let json = {};
      try { json = await resp.json(); } catch (e) { /* corpo vazio */ }
      if (!resp.ok) throw new Error(json.detail || "HTTP " + resp.status);
      return json;
    }

    async function nova() {
      log.innerHTML = "";
      api.sessaoId = null;
      if (!endpointInicio) return;
      try {
        const json = await postar(endpointInicio, {});
        if (json.sessao_id) api.sessaoId = json.sessao_id;
        if (json[campo]) adicionar(json[campo], "bot");
        if (opcoes.aoResponder) opcoes.aoResponder(json);
      } catch (err) {
        adicionar("Erro: " + err.message, "bot");
      }
    }

    async function enviar(texto) {
      texto = (texto || "").trim();
      if (!texto) return;
      adicionar(texto, "user");
      const aguardando = adicionar("Consultando o modelo local (Ollama)...", "bot", true);
      botao.disabled = true;
      try {
        const corpo = Object.assign({ mensagem: texto, sessao_id: api.sessaoId },
          opcoes.corpoExtra ? opcoes.corpoExtra() : {});
        const json = await postar(endpoint, corpo);
        aguardando.remove();
        if (json.sessao_id) api.sessaoId = json.sessao_id;
        adicionar(json[campo] !== undefined ? String(json[campo]) : JSON.stringify(json), "bot");
        if (opcoes.aoResponder) opcoes.aoResponder(json);
      } catch (err) {
        aguardando.remove();
        adicionar("Erro: " + err.message, "bot");
      } finally {
        botao.disabled = false;
        input.focus();
      }
    }

    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const t = input.value;
      input.value = "";
      enviar(t);
    });
    const botaoNovo = raiz.querySelector("[data-chat-novo]");
    if (botaoNovo) botaoNovo.addEventListener("click", nova);

    api.adicionar = adicionar;
    api.enviar = enviar;
    api.nova = nova;
    nova();
    return api;
  }

  window.AutoValeChat = { montar: montar };
})();
