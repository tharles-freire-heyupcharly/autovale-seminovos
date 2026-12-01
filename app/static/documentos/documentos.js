// Etapa 6 — Revisão de documentos (upload, amostras, pré-aprovação e revisão humana).
(function () {
  const $ = (s) => document.querySelector(s);
  const debug = $("#doc-debug");
  const ROTULOS = { cnh: "CNH", renda: "Comprovante de renda", residencia: "Comprovante de residência" };
  const CORES = { conferido: "bg-green-lt", recebido: "bg-yellow-lt", pendente: "bg-red-lt", recusado: "bg-red-lt" };

  function el(tag, attrs, texto) {
    const e = document.createElement(tag);
    Object.assign(e, attrs || {});
    if (texto !== undefined) e.textContent = texto;
    return e;
  }

  function dinheiro(v) {
    const n = Number(v);
    return isFinite(n) ? n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" }) : String(v);
  }

  function renderizar(estado) {
    const corpo = $("#doc-tabela");
    corpo.innerHTML = "";
    (estado.documentos || []).forEach((d) => {
      const tr = el("tr");
      tr.appendChild(el("td", {}, ROTULOS[d.tipo] || d.tipo));
      const tdS = el("td");
      tdS.appendChild(el("span", { className: "badge " + (CORES[d.status] || "bg-secondary-lt") }, d.status));
      tr.appendChild(tdS);
      tr.appendChild(el("td", { className: "small" }, d.observacao || ""));
      const tdC = el("td");
      tdC.appendChild(el("pre", { className: "av-debug-pre m-0" }, JSON.stringify(d.campos || {}, null, 1)));
      tr.appendChild(tdC);
      corpo.appendChild(tr);
    });
    if (!corpo.children.length) {
      const tr = el("tr");
      tr.appendChild(el("td", { colSpan: 4, className: "text-secondary" }, "Nenhum documento enviado."));
      corpo.appendChild(tr);
    }
    const pre = estado.pre_aprovacao;
    const alvo = $("#doc-pre");
    alvo.innerHTML = "";
    $("#doc-revisao").hidden = !(pre && pre.status === "aguardando_revisao");
    if (!pre) {
      alvo.textContent = "Ainda não pedida.";
      return;
    }
    const linha = el("div", { className: "d-flex flex-wrap gap-2 align-items-center mb-1" });
    const aprov = pre.aprovado === true ? ["Aprovado", "bg-green-lt"] : pre.aprovado === false ? ["Recusado", "bg-red-lt"] : ["Aguardando revisão", "bg-yellow-lt"];
    linha.appendChild(el("span", { className: "badge " + aprov[1] }, aprov[0]));
    if (pre.limite !== null && pre.limite !== undefined) linha.appendChild(el("span", { className: "fw-bold" }, "Limite: " + dinheiro(pre.limite)));
    linha.appendChild(el("span", { className: "small text-secondary" }, "origem: " + (pre.origem || (pre.proposta && pre.proposta.origem) || "—") + " · " + (pre.status || "")));
    alvo.appendChild(linha);
    alvo.appendChild(el("div", { className: "small" }, pre.motivo || ""));
    if (pre.proposta) {
      alvo.appendChild(el("div", { className: "small text-secondary mt-1" },
        "Proposta para o analista: " + (pre.proposta.aprovado ? "aprovar" : "recusar") + ", limite " + dinheiro(pre.proposta.limite) + " — " + (pre.proposta.motivo || "")));
    }
  }

  function atualizarCliente(estado) {
    $("#doc-neg").textContent = estado.negociacao || "sem negociação ativa";
    $("#doc-sem-neg").hidden = !!estado.negociacao;
    $("#doc-esperado").hidden = !estado.negociacao;
  }

  async function chamar(url, opcoes) {
    debug.textContent = "Consultando o modelo local (Ollama)...";
    const resp = await fetch(url, opcoes);
    let json = {};
    try { json = await resp.json(); } catch (e) { /* vazio */ }
    if (!resp.ok) {
      debug.textContent = "Erro: " + (json.detail || resp.status);
      alert(json.detail || "Erro HTTP " + resp.status);
      return null;
    }
    const semEstado = Object.assign({}, json);
    delete semEstado.estado;
    debug.textContent = JSON.stringify(semEstado, null, 2);
    if (json.estado) { renderizar(json.estado); atualizarCliente(json.estado); }
    return json;
  }

  $("#doc-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    chamar("/api/documentos/analisar", { method: "POST", body: new FormData(ev.target) });
  });
  document.querySelectorAll("[data-amostra]").forEach((b) => b.addEventListener("click", async () => {
    const fd = new FormData();
    fd.append("tipo", b.dataset.tipo);
    fd.append("amostra", b.dataset.amostra);
    b.disabled = true;
    try { await chamar("/api/documentos/analisar", { method: "POST", body: fd }); } finally { b.disabled = false; }
  }));
  $("#doc-credito").addEventListener("click", () => chamar("/api/documentos/pre-aprovacao", { method: "POST" }));
  document.querySelectorAll("[data-decisao]").forEach((b) => b.addEventListener("click", () =>
    chamar("/api/documentos/revisao", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decisao: b.dataset.decisao, revisor: "analista (tela)" }),
    })));
  $("#doc-demo").addEventListener("click", async () => {
    const r = await fetch("/api/documentos/demo", { method: "POST" });
    if (r.ok) location.reload();
  });

  try { renderizar(JSON.parse($("#doc-estado-inicial").textContent)); } catch (e) { /* sem estado */ }
})();
