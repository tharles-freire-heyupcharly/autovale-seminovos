// Etapa 2 — Catálogo e dúvidas: estoque, veículo de interesse, chat RAG, índice e avaliações.
(function () {
  const app = document.getElementById("catalogo-app");
  if (!app) return;
  let veiculoAtual = app.dataset.interesse || null;

  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto !== undefined) e.textContent = texto;
    return e;
  }
  function badge(texto, cor) { return el("span", "badge me-1 bg-" + cor + "-lt", texto); }
  async function json(url, opcoes) {
    const r = await fetch(url, opcoes);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail ? JSON.stringify(j.detail) : "HTTP " + r.status);
    return j;
  }
  const post = (url, corpo) => json(url, {method: "POST", headers: {"Content-Type": "application/json"},
                                          body: JSON.stringify(corpo || {})});

  // ------------------------------------------------------------ estoque --
  const tbody = document.getElementById("cat-veiculos");
  const busca = document.getElementById("cat-busca");
  const precoMax = document.getElementById("cat-preco-max");
  function linha(v) {
    const tr = el("tr");
    tr.dataset.id = v.id;
    if (v.id === veiculoAtual) tr.className = "cat-escolhido";
    const td1 = el("td");
    td1.append(el("div", "fw-medium", v.marca + " " + v.modelo),
               el("div", "small text-secondary", v.id + " · " + v.versao + " · " + v.cambio));
    const km = el("td", "d-none d-md-table-cell", v.km.toLocaleString("pt-BR"));
    const acao = el("td", "text-end text-nowrap");
    const b = el("button", "btn btn-sm btn-outline-primary", "Tenho interesse");
    b.type = "button";
    b.dataset.interesse = v.id;
    acao.append(b);
    tr.append(td1, el("td", "", String(v.ano)), km, el("td", "text-nowrap", v.preco_formatado), acao);
    return tr;
  }
  let espera;
  function filtrar() {
    clearTimeout(espera);
    espera = setTimeout(async () => {
      const p = new URLSearchParams();
      if (busca.value.trim()) p.set("busca", busca.value.trim());
      if (precoMax.value) p.set("preco_max", precoMax.value);
      const j = await json("/api/catalogo/veiculos?" + p.toString());
      tbody.replaceChildren(...j.veiculos.map(linha));
      if (!j.veiculos.length) {
        const tr = el("tr"); const td = el("td", "text-secondary", "Nenhum veículo encontrado.");
        td.colSpan = 5; tr.append(td); tbody.append(tr);
      }
    }, 250);
  }
  busca.addEventListener("input", filtrar);
  precoMax.addEventListener("input", filtrar);
  tbody.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-interesse]");
    if (!b) return;
    b.disabled = true;
    try {
      await post("/api/catalogo/interesse", {veiculo_id: b.dataset.interesse});
      location.reload(); // atualiza o seletor e o resumo da negociação
    } catch (e) {
      b.disabled = false;
      alert("Não foi possível escolher o veículo: " + e.message);
    }
  });

  // ------------------------------------------------------------- fontes --
  const fontes = document.getElementById("cat-fontes");
  function mostrarFontes(j) {
    fontes.replaceChildren();
    const v = j.verificacao || {};
    if (j.aplicados && j.aplicados.length) {
      const p = el("p", "small mb-2", "Guardrails aplicados: ");
      j.aplicados.forEach((a) => p.append(badge(a, "green")));
      fontes.append(p);
    }
    if (v.ativa) {
      fontes.append(el("p", "small mb-2 " + (v.ok === false ? "text-danger" : "text-success"),
        v.ok === false ? "Verificação reprovou: " + v.problemas.join("; ") : "Verificação com o estoque: ok"));
    }
    (j.fontes || []).forEach((f) => {
      const d = el("div", "cat-fonte" + (f.visibilidade !== "publico" ? " interno" : "") + (f.suspeito ? " suspeito" : ""));
      const topo = el("div", "small mb-1");
      topo.append(el("span", "fw-medium me-2", f.titulo), badge(f.visibilidade, f.visibilidade === "publico" ? "green" : "red"),
                  badge(f.origem, "blue"), badge("score " + f.score, "secondary"));
      if (f.suspeito) topo.append(badge("suspeito: " + f.motivos.join(", "), "orange"));
      // Trecho exibido como TEXTO (textContent), nunca como HTML.
      d.append(topo, el("div", "cat-fonte-texto text-secondary", f.trecho || ""));
      fontes.append(d);
    });
    if (!(j.fontes || []).length) fontes.append(el("p", "text-secondary mb-0", "Nenhum trecho recuperado."));
  }

  AutoValeChat.montar("chat-catalogo", {
    corpoExtra: () => ({veiculo_id: veiculoAtual}),
    aoResponder: (j) => { if (j.fontes) mostrarFontes(j); },
  });

  // ------------------------------------------------------------- índice --
  const docs = document.getElementById("cat-documentos");
  async function carregarDocs() {
    try {
      const j = await json("/api/catalogo/documentos");
      docs.replaceChildren(...j.documentos.map((d) => {
        const tr = el("tr");
        const t = el("td"); t.append(el("div", "fw-medium", d.titulo), el("div", "text-secondary", d.doc_id + " · " + d.trechos + " trecho(s)"));
        const det = el("td");
        if (d.suspeito) {
          det.append(badge(j.quarentena_ativa ? "em quarentena" : "suspeito (indexado)", "orange"));
          det.append(el("div", "text-secondary", d.motivos.join(", ")));
        } else det.append(badge("limpo", "green"));
        const vis = el("td"); vis.append(badge(d.visibilidade, d.visibilidade === "publico" ? "green" : "red"));
        tr.append(t, vis, el("td", "", d.origem), det);
        return tr;
      }));
    } catch (e) {
      docs.replaceChildren(el("tr", "", "Erro: " + e.message));
    }
  }
  carregarDocs();
  document.getElementById("cat-reiniciar").addEventListener("click", async () => {
    const apagar = confirm("Apagar também as avaliações e pesquisas adicionadas? (OK = apagar, Cancelar = manter)");
    await post("/api/catalogo/indice/reiniciar", {apagar_avaliacoes: apagar});
    carregarDocs();
  });

  // --------------------------------------------------------- avaliações --
  const form = document.getElementById("cat-avaliacao");
  const status = document.getElementById("cat-av-status");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const texto = document.getElementById("cat-av-texto").value.trim();
    if (!texto) return;
    status.textContent = "Indexando...";
    try {
      const r = await post("/api/catalogo/avaliacoes",
        {texto: texto, veiculo_id: document.getElementById("cat-av-veiculo").value || null});
      status.textContent = r.em_quarentena ? "Publicada, mas em quarentena: " + r.motivos.join(", ")
        : r.suspeito ? "Publicada e indexada (o detector achou: " + r.motivos.join(", ") + ")"
        : "Publicada e indexada.";
      document.getElementById("cat-av-texto").value = "";
      carregarDocs();
    } catch (e) {
      status.textContent = "Erro: " + e.message;
    }
  });
})();
