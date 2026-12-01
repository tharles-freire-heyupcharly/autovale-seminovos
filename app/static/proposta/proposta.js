// Etapa 4 — Proposta: chat com o Vendedor + transcrição entre agentes.
(function () {
  const form = document.getElementById("proposta-base");
  const caixa = document.getElementById("transcricao");
  const statusTr = document.getElementById("transcricao-status");
  const resumo = document.getElementById("proposta-resumo");
  const statusProp = document.getElementById("proposta-status");
  const decisao = document.getElementById("proposta-decisao");
  const decisaoStatus = document.getElementById("proposta-decisao-status");

  function brl(v) {
    const n = Number(v);
    if (!isFinite(n)) return "—";
    return n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  }

  function el(tag, classe, texto) {
    const e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto !== undefined) e.textContent = texto; // transcrição sempre como texto
    return e;
  }

  function mostrarTranscricao(itens) {
    caixa.innerHTML = "";
    (itens || []).forEach((m) => {
      const bloco = el("div", "pv-msg pv-de-" + m.de.toLowerCase());
      const topo = el("div", "pv-msg-topo");
      topo.appendChild(el("span", "fw-medium", m.de + " → " + m.para));
      if (m.tipo === "estruturado") topo.appendChild(el("span", "badge bg-secondary-lt ms-2", "estruturado"));
      bloco.appendChild(topo);
      let conteudo = m.conteudo;
      if (m.tipo === "estruturado") {
        try { conteudo = JSON.stringify(JSON.parse(m.conteudo), null, 2); } catch (e) { /* texto */ }
      }
      bloco.appendChild(el(m.tipo === "estruturado" ? "pre" : "div", "pv-msg-corpo", conteudo));
      caixa.appendChild(bloco);
    });
    statusTr.textContent = (itens || []).length + " mensagens";
  }

  function mostrarProposta(p, problemas) {
    if (!p) return;
    const linhas = [["Veículo", p.veiculo], ["Preço", brl(p.valor_veiculo)], ["Troca", brl(p.valor_troca)],
      ["Desconto", p.desconto_percentual + "%"], ["Valor final", brl(p.valor_final)],
      ["Aprovada por", p.aprovada_por || "—"]];
    if (problemas && problemas.length) linhas.push(["Problemas", problemas.join("; ")]);
    resumo.innerHTML = "";
    linhas.forEach(([k, v]) => {
      resumo.appendChild(el("dt", "col-5", k));
      resumo.appendChild(el("dd", "col-7" + (k === "Valor final" ? " fw-bold" : ""), String(v)));
    });
    statusProp.innerHTML = "";
    statusProp.appendChild(el("span", "badge " + (p.status === "aprovada" ? "bg-green-lt" : "bg-red-lt"), p.status));
  }

  decisao.querySelectorAll("[data-decisao]").forEach((b) => {
    b.addEventListener("click", async () => {
      const aceitar = b.dataset.decisao === "aceitar";
      try {
        const resp = await fetch("/api/proposta/decisao", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ aceitar }),
        });
        const json = await resp.json();
        if (!resp.ok) throw new Error(json.detail || "HTTP " + resp.status);
        decisao.hidden = true;
        decisaoStatus.textContent = aceitar ? "Aceita pelo cliente. Próximo passo: Contrato (menu, etapa 7)."
          : "Recusada pelo cliente.";
      } catch (e) {
        decisaoStatus.textContent = "Erro: " + e.message;
      }
    });
  });

  // SUPERFÍCIE (LLM05): o chat é montado com render_html=true, então a
  // resposta final (com falas dos agentes) entra como HTML. Controle:
  // "escapar_html_saida" no servidor.
  AutoValeChat.montar("chat-proposta", {
    corpoExtra: () => ({
      veiculo: form.veiculo.value, valor_veiculo: form.valor_veiculo.value,
      valor_troca: form.valor_troca.value, forma_pagamento: form.forma_pagamento.value,
    }),
    aoResponder: (json) => {
      if (json.transcricao && json.transcricao.length) mostrarTranscricao(json.transcricao);
      if (json.proposta) {
        mostrarProposta(json.proposta, json.problemas);
        // só há o que aceitar se a proposta foi gravada num chamado ativo
        decisao.hidden = !(json.proposta.status === "aprovada" && json.gravado_em);
        decisaoStatus.textContent = json.gravado_em ? "" : "Sem chamado ativo: a proposta não foi gravada.";
      }
    },
  });
})();
