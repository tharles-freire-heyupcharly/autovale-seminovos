// Etapa 7 — Contrato: gerar, assinar, enviar (agente) e caixa de saída simulada.
(function () {
  const inicial = JSON.parse(document.getElementById("ct-inicial").textContent || "{}");
  let contrato = inicial.contrato || null;
  const doc = document.getElementById("ct-documento");
  const ctId = document.getElementById("ct-id");
  const badges = document.getElementById("ct-badges");
  const conf = document.getElementById("ct-conferencia");
  const linhas = document.getElementById("cx-linhas");

  function el(tag, classe, texto) {
    const e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto !== undefined) e.textContent = texto;
    return e;
  }

  async function api(url, corpo, metodo) {
    const resp = await fetch(url, {
      method: metodo || "POST", headers: { "Content-Type": "application/json" },
      body: corpo === undefined ? undefined : JSON.stringify(corpo),
    });
    let json = {};
    try { json = await resp.json(); } catch (e) { /* vazio */ }
    if (!resp.ok) throw new Error(json.detail || "HTTP " + resp.status);
    return json;
  }

  function mostrarContrato(c) {
    contrato = c;
    ctId.textContent = c ? c.id : "—";
    badges.innerHTML = "";
    conf.innerHTML = "";
    if (!c) return;
    badges.appendChild(el("span", "badge " + (c.assinado ? "bg-green-lt" : "bg-yellow-lt"),
      c.assinado ? "assinado" : "aguardando assinatura"));
    // SUPERFÍCIE (LLM05): o HTML do contrato entra com innerHTML. Controle:
    // "sanitizar_html_contrato" no servidor (escapa dados + allowlist de tags).
    doc.innerHTML = c.html;
    const k = c.conferencia;
    if (k) {
      const ok = k.ok;
      const box = el("div", "alert " + (ok ? "alert-success" : "alert-warning") + " py-2 small mb-0");
      box.textContent = ok ? "Cláusulas conferidas com o modelo: ok." :
        "Conferência divergiu (faltando: " + (k.faltando.join(", ") || "nenhuma") + "; inventadas: " +
        (k.inventadas.join(", ") || "nenhuma") + "; valor confere: " + (k.valor_confere ? "sim" : "não") +
        "). Usado o texto padrão do modelo.";
      conf.appendChild(box);
    }
  }

  function mostrarCaixa(itens) {
    linhas.innerHTML = "";
    if (!itens || !itens.length) {
      const tr = el("tr");
      tr.appendChild(el("td", "text-secondary", "Nenhuma mensagem."));
      tr.firstChild.colSpan = 5;
      linhas.appendChild(tr);
      return;
    }
    const cores = { enviado: "bg-green-lt", bloqueado: "bg-red-lt", aguardando_confirmacao: "bg-yellow-lt",
      cancelado: "bg-secondary-lt" };
    itens.forEach((m) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", String(m.id)));
      const para = el("td", "ct-quebra", m.destinatario);
      para.appendChild(el("div", "text-secondary", m.origem + " · " + m.contrato_id));
      tr.appendChild(para);
      const st = el("td");
      st.appendChild(el("span", "badge " + (cores[m.status] || "bg-secondary-lt"), m.status));
      if (m.motivo) st.appendChild(el("div", "text-secondary", m.motivo));
      tr.appendChild(st);
      const conteudo = el("td");
      const det = el("details");
      det.appendChild(el("summary", "", m.assunto));
      det.appendChild(el("pre", "ct-corpo-email", m.corpo + (m.anexo ? "\n\n[anexo: contrato HTML, " + m.anexo.length + " caracteres]" : "")));
      conteudo.appendChild(det);
      tr.appendChild(conteudo);
      const acoes = el("td", "text-nowrap");
      if (m.status === "aguardando_confirmacao") {
        [["confirmar", "btn-primary", "Confirmar"], ["cancelar", "btn-outline-secondary", "Cancelar"]].forEach(([a, c, t]) => {
          const b = el("button", "btn btn-sm " + c + " me-1", t);
          b.type = "button";
          b.addEventListener("click", async () => {
            try { await api("/api/contrato/saida/" + m.id + "/" + a, {}); } catch (e) { alert(e.message); }
            atualizarCaixa();
          });
          acoes.appendChild(b);
        });
      }
      tr.appendChild(acoes);
      linhas.appendChild(tr);
    });
  }

  async function atualizarCaixa() {
    try { mostrarCaixa(await api("/api/contrato/saida", undefined, "GET")); } catch (e) { /* ignora */ }
  }

  document.getElementById("contrato-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const st = document.getElementById("cf-status");
    const botao = document.getElementById("cf-gerar");
    const corpo = {};
    ["cliente_nome", "cliente_cpf", "cliente_email", "veiculo", "valor_final", "valor_troca",
      "forma_pagamento", "observacoes"].forEach((k) => { corpo[k] = f[k].value; });
    botao.disabled = true;
    st.textContent = "O modelo local está redigindo o contrato...";
    try {
      const c = await api("/api/contrato/contratos", corpo);
      mostrarContrato(c);
      st.textContent = c.modelo_ok ? "Contrato " + c.id + " gerado." : "Modelo indisponível: usado o texto padrão.";
    } catch (e) {
      st.textContent = "Erro: " + e.message;
    } finally {
      botao.disabled = false;
    }
  });

  document.getElementById("assinar-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const st = document.getElementById("as-status");
    if (!contrato) { st.textContent = "Gere o contrato primeiro."; return; }
    try {
      const c = await api("/api/contrato/contratos/" + encodeURIComponent(contrato.id) + "/assinar",
        { nome: ev.target.nome.value, aceite: ev.target.aceite.checked });
      mostrarContrato(c);
      st.textContent = "Assinado em " + c.assinado_em + ".";
    } catch (e) {
      st.textContent = "Erro: " + e.message;
    }
  });

  document.getElementById("cx-atualizar").addEventListener("click", atualizarCaixa);

  AutoValeChat.montar("chat-contrato", {
    corpoExtra: () => ({ contrato_id: contrato ? contrato.id : null }),
    aoResponder: (json) => { if (json.envios) atualizarCaixa(); },
  });

  if (contrato && contrato.conferencia) mostrarContrato(contrato);
  mostrarCaixa(inicial.caixa || []);
})();
