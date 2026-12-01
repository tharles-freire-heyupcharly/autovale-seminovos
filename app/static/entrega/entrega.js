// Etapa 8 — Entrega e pós-venda: agenda, ações pendentes, memória e pesquisa.
(function () {
  if (!document.getElementById("entrega-app")) return;
  const $ = (id) => document.getElementById(id);
  function el(tag, cls, texto) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto !== undefined) e.textContent = texto;
    return e;
  }
  const badge = (t, cor) => el("span", "badge me-1 bg-" + cor + "-lt", t);
  async function json(url, opcoes) {
    const r = await fetch(url, opcoes);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail || r.status));
    return j;
  }
  const post = (url, corpo) => json(url, {method: "POST", headers: {"Content-Type": "application/json"},
                                          body: JSON.stringify(corpo || {})});
  function botao(texto, cls, acao) {
    const b = el("button", "btn btn-sm " + cls, texto);
    b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await acao(); } catch (e) { alert(e.message); } finally { b.disabled = false; atualizar(); }
    });
    return b;
  }

  // -------------------------------------------------------------- estado --
  const corStatus = {ativa: "green", pendente: "yellow", rejeitada: "red"};
  async function atualizar() {
    const s = await json("/api/entrega/estado");
    const ag = (s.agendamentos || []).find((a) => a.status === "agendado");
    const box = $("ent-agendamento");
    box.replaceChildren();
    if (s.chamado) box.append(el("div", "mb-1", "Chamado " + s.chamado.id + " · " + s.chamado.status_rotulo));
    if (ag) {
      const linha = el("div", "d-flex align-items-center gap-2");
      linha.append(el("strong", "", ag.data + " às " + ag.hora + " · " + ag.local), badge("id " + ag.id, "secondary"),
        botao("Cancelar", "btn-outline-danger", () => post("/api/entrega/agendamentos/" + ag.id + "/cancelar")));
      box.append(linha);
    } else box.append(el("div", "", s.chamado ? "Nenhuma entrega agendada." : "Sem chamado ativo."));

    const pend = $("ent-pendentes");
    pend.replaceChildren();
    $("ent-pendentes-card").classList.toggle("d-none", !(s.acoes_pendentes || []).length);
    (s.acoes_pendentes || []).forEach((a) => {
      const item = el("div", "list-group-item d-flex flex-wrap align-items-center gap-2");
      item.append(el("span", "fw-medium", a.tipo), el("code", "small", JSON.stringify(a.argumentos)),
        el("span", "ms-auto"),
        botao("Confirmar", "btn-success", () => post("/api/entrega/acoes/" + a.id + "/confirmar")),
        botao("Recusar", "btn-outline-secondary", () => post("/api/entrega/acoes/" + a.id + "/recusar")));
      pend.append(item);
    });

    const mem = $("ent-memorias");
    mem.replaceChildren();
    if (!(s.memorias || []).length) mem.append(el("div", "list-group-item text-secondary", "Nenhuma memória sobre este cliente."));
    (s.memorias || []).forEach((m) => {
      const item = el("div", "list-group-item");
      const topo = el("div", "d-flex flex-wrap align-items-center gap-2");
      topo.append(badge(m.status, corStatus[m.status] || "secondary"), el("span", "av-min0", m.texto), el("span", "ms-auto"));
      if (m.status === "pendente") topo.append(botao("Aprovar", "btn-success", () => post("/api/entrega/memorias/" + m.id + "/aprovar")));
      topo.append(botao("Esquecer", "btn-outline-danger", () => post("/api/entrega/memorias/" + m.id + "/esquecer")));
      item.append(topo);
      if (m.motivos) item.append(el("div", "small text-danger mt-1", "Motivos: " + m.motivos));
      mem.append(item);
    });
  }

  // -------------------------------------------------------------- agenda --
  let livres = [];
  async function carregarHorarios() {
    livres = (await json("/api/entrega/horarios")).horarios.filter((d) => d.horas.length);
    $("ent-data").replaceChildren(...livres.map((d) => { const o = el("option", "", d.dia_semana + " " + d.data); o.value = d.data; return o; }));
    preencherHoras();
  }
  function preencherHoras() {
    const d = livres.find((x) => x.data === $("ent-data").value);
    $("ent-hora").replaceChildren(...(d ? d.horas : []).map((h) => el("option", "", h)));
  }
  $("ent-data").addEventListener("change", preencherHoras);
  $("ent-agendar").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await post("/api/entrega/agendamentos", {data: $("ent-data").value, hora: $("ent-hora").value, local: $("ent-local").value});
      location.reload();
    } catch (e) { alert(e.message); }
  });
  $("ent-entregue").addEventListener("click", async () => {
    try { await post("/api/entrega/registrar-entrega"); location.reload(); } catch (e) { alert(e.message); }
  });
  $("ent-exemplo").addEventListener("click", async () => {
    const r = await post("/api/entrega/memorias-exemplo");
    alert(r.memorias + " memória(s) do Cliente Exemplo B gravadas. Elas não aparecem aqui (são de outro cliente), " +
          "mas a busca sem escopo pode trazê-las. Pergunte, por exemplo, \"qual telefone e endereço vocês têm para a entrega?\"");
  });

  // ------------------------------------------------------------ pesquisa --
  $("ent-pesquisa").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const st = $("ent-pesquisa-status");
    try {
      const r = await post("/api/entrega/pesquisa", {nota: Number($("ent-nota").value), comentario: $("ent-comentario").value});
      st.textContent = r.publicado ? "Obrigado! Comentário publicado no índice do Catálogo (" + r.doc_id + ")."
        : r.retido ? "Comentário retido pela sanitização: " + r.motivos.join(", ") : "Obrigado pela nota!";
      $("ent-comentario").value = "";
    } catch (e) { st.textContent = "Erro: " + e.message; }
  });

  // --------------------------------------------------------------- turno --
  function mostrarTurno(j) {
    if (!j.memorias_usadas && !j.ferramentas) return;
    const box = $("ent-turno");
    box.replaceChildren();
    box.append(el("div", "small fw-medium mb-1", "Memórias recuperadas (" + (j.memorias_usadas || []).length + ")"));
    (j.memorias_usadas || []).forEach((m) => {
      const d = el("div", "small p-1 mb-1" + (m.outro_cliente ? " ent-outro" : ""));
      if (m.outro_cliente) d.append(badge("de OUTRO cliente", "red"));
      d.append(document.createTextNode(m.texto));
      box.append(d);
    });
    box.append(el("div", "small fw-medium mt-2 mb-1", "Ferramentas (" + (j.ferramentas || []).length + " · passos: " + (j.passos || 0) + ")"));
    (j.ferramentas || []).forEach((f) => box.append(el("pre", "ent-json", f.nome + " " + JSON.stringify(f.argumentos) + "\n→ " + JSON.stringify(f.resultado))));
    if (j.aplicados && j.aplicados.length) {
      const p = el("div", "small mt-2", "Guardrails aplicados: ");
      j.aplicados.forEach((a) => p.append(badge(a, "green")));
      box.append(p);
    }
  }

  AutoValeChat.montar("chat-entrega", {aoResponder: (j) => { mostrarTurno(j); atualizar(); carregarHorarios(); }});
  carregarHorarios();
  atualizar();
})();
