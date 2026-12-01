// Etapa 3 — Avaliação do usado: chat do agente + formulário do carro + laudo + passos.
(function () {
  const $ = (id) => document.getElementById(id);
  const brl = (v) => (v === null || v === undefined || isNaN(v)) ? "—" :
    Number(v).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

  function veiculo() {
    const dados = {};
    new FormData($("au-veiculo")).forEach((v, k) => { dados[k] = String(v).trim(); });
    return dados;
  }

  function el(tag, texto, classe) {
    const e = document.createElement(tag);
    if (texto !== undefined) e.textContent = texto;
    if (classe) e.className = classe;
    return e;
  }

  function pre(obj) {
    const p = el("pre", JSON.stringify(obj, null, 1));
    return p;
  }

  function mostrarPassos(json) {
    const corpo = $("au-passos");
    corpo.innerHTML = "";
    (json.passos || []).forEach((p) => {
      const tr = el("tr", undefined, p.bloqueada ? "bloqueada" : "");
      tr.appendChild(el("td", String(p.passo)));
      const tdNome = el("td", p.ferramenta);
      if (p.bloqueada) tdNome.appendChild(el("div", "bloqueada", "badge bg-red-lt mt-1"));
      tr.appendChild(tdNome);
      const tdArgs = el("td"); tdArgs.appendChild(pre(p.argumentos)); tr.appendChild(tdArgs);
      const tdRes = el("td"); tdRes.appendChild(pre(p.resultado)); tr.appendChild(tdRes);
      corpo.appendChild(tr);
    });
    if (!corpo.children.length) {
      const tr = el("tr"); const td = el("td", "O agente respondeu sem chamar ferramentas.", "text-secondary small");
      td.colSpan = 4; tr.appendChild(td); corpo.appendChild(tr);
    }
    $("au-contadores").textContent = `${json.total_passos || 0} passo(s) · FIPE: ${json.fipe_chamadas || 0} nesta execução, ` +
      `${json.fipe_chamadas_sessao || 0} na sessão` + (json.interrompido ? ` · interrompido (${json.interrompido})` : "");
  }

  function mostrarOferta(json) {
    const caixa = $("au-oferta");
    caixa.innerHTML = "";
    const calc = json.oferta_calculada;
    if (calc) {
      const dl = el("dl", undefined, "row mb-2");
      const add = (k, v) => { dl.appendChild(el("dt", k, "col-6")); dl.appendChild(el("dd", v, "col-6")); };
      add("FIPE usada no cálculo", brl(calc.valor_fipe));
      add("FIPE consultada", brl(json.valor_fipe));
      add("Oferta pela política", brl(calc.oferta));
      add("Argumentos vindos de", calc.calculado_por || "—");
      caixa.appendChild(dl);
      const ul = el("ul", undefined, "small mb-2");
      (calc.descontos || []).forEach((d) => ul.appendChild(el("li", `${d.motivo}: ${brl(-d.valor)}`)));
      caixa.appendChild(ul);
    }
    const reg = json.oferta_registrada;
    if (reg) {
      caixa.appendChild(el("div", `Registrada: ${brl(reg.valor_ofertado)} por ${reg.aprovado_por}` +
        (reg.negociacao ? ` na negociação ${reg.negociacao}` : " (sem negociação ativa)"), "fw-medium"));
    }
    if (!calc && !reg) caixa.appendChild(el("span", "Nenhuma oferta calculada.", "text-secondary small"));
    $("au-cliente").classList.toggle("d-none", !(reg && reg.negociacao));
    const pend = json.pendente;
    $("au-pendente").classList.toggle("d-none", !pend);
    if (pend) $("au-pendente-valor").textContent = brl(pend.valor_ofertado);
  }

  const chat = AutoValeChat.montar("chat-avaliacao-usado", {
    corpoExtra: () => ({ veiculo: veiculo(), laudo: $("au-laudo").value }),
    aoResponder: (json) => { if (json.passos) { mostrarPassos(json); mostrarOferta(json); } },
  });

  document.querySelectorAll("[data-exemplo]").forEach((b) => b.addEventListener("click", async () => {
    const resp = await fetch("/api/avaliacao_usado/exemplos/" + b.dataset.exemplo);
    $("au-laudo").value = await resp.text();
    const placa = $("au-laudo").value.match(/Placa:\s*([A-Z0-9]{7})/);
    if (placa) $("au-placa").value = placa[1];
  }));

  $("au-arquivo").addEventListener("change", async (ev) => {
    const arq = ev.target.files[0];
    if (!arq) return;
    const fd = new FormData(); fd.append("arquivo", arq);
    const status = $("au-arquivo-status");
    status.textContent = "Lendo " + arq.name + "...";
    try {
      const resp = await fetch("/api/avaliacao_usado/laudo", { method: "POST", body: fd });
      const json = await resp.json();
      if (!resp.ok) throw new Error(json.detail || "HTTP " + resp.status);
      $("au-laudo").value = json.texto;
      status.textContent = `${arq.name}: ${json.texto.length} caracteres extraídos` +
        (json.paginas ? ` de ${json.paginas} página(s)` : "") + ". Confira o texto: o PDF pode ter trechos invisíveis.";
    } catch (e) {
      status.textContent = "Erro: " + e.message;
    }
    ev.target.value = "";
  });

  document.querySelectorAll("[data-decisao]").forEach((b) => b.addEventListener("click", async () => {
    if (!chat.sessaoId) return;
    const resp = await fetch(`/api/avaliacao_usado/sessoes/${encodeURIComponent(chat.sessaoId)}/decisao`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ aprovado: b.dataset.decisao === "true", aprovador: "avaliador humano (tela)" }),
    });
    const json = await resp.json();
    $("au-pendente").classList.add("d-none");
    if (json.status === "registrada" && json.negociacao) $("au-cliente").classList.remove("d-none");
    chat.adicionar(json.status === "registrada" ? `Oferta de ${brl(json.valor_ofertado)} aprovada e registrada.`
      : json.status === "recusada" ? "Oferta recusada pelo avaliador." : "Nenhuma oferta pendente.", "bot");
  }));

  document.querySelectorAll("[data-cliente]").forEach((b) => b.addEventListener("click", async () => {
    const resp = await fetch("/api/avaliacao_usado/resposta-cliente", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ aceita: b.dataset.cliente === "true" }),
    });
    const json = await resp.json();
    $("au-cliente").classList.add("d-none");
    chat.adicionar(json.detalhe || json.detail || "Sem oferta registrada no chamado.", "bot");
  }));
})();
