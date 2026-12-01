// Etapa 5 — Simulação de financiamento: chat + painel da última conta executada.
(function () {
  const $ = (id) => document.getElementById(id);
  const num = (id) => { const v = parseFloat(String($(id).value).replace(",", ".")); return isNaN(v) ? null : v; };
  const brl = (v) => (typeof v === "number") ? v.toLocaleString("pt-BR", { style: "currency", currency: "BRL" }) : "—";

  function linha(dl, k, v) {
    const dt = document.createElement("dt"); dt.className = "col-5"; dt.textContent = k;
    const dd = document.createElement("dd"); dd.className = "col-7"; dd.textContent = v;
    dl.appendChild(dt); dl.appendChild(dd);
  }

  function mostrar(json) {
    if (!json.calculo && !json.modelo) return;
    const caixa = $("fi-conta");
    caixa.innerHTML = "";
    const calc = json.calculo || {};
    const dl = document.createElement("dl"); dl.className = "row mb-2";
    linha(dl, "Expressão do modelo", (json.modelo || {}).expressao || "—");
    linha(dl, "Resultado", calc.ok ? JSON.stringify(calc.resultado) : "erro: " + (calc.erro || json.erro || "—"));
    linha(dl, "Custo", `${(calc.operacoes || 0).toLocaleString("pt-BR")} operações · ${calc.tempo_ms || 0} ms`);
    linha(dl, "Parcela apresentada", brl(json.parcela));
    linha(dl, "Parcela pela Price (código)", brl(json.parcela_codigo));
    linha(dl, "Taxa usada", json.taxa_usada !== undefined ? (json.taxa_usada * 100).toFixed(2) + "% a.m." : "—");
    linha(dl, "CET anual", json.cet_anual !== null && json.cet_anual !== undefined ?
      (json.cet_anual * 100).toFixed(2) + "% (fonte: " + json.fonte_cet + ")" : "—");
    caixa.appendChild(dl);
    const det = document.createElement("details"); det.className = "av-debug";
    const sum = document.createElement("summary"); sum.textContent = "JSON do modelo"; det.appendChild(sum);
    const pre = document.createElement("pre"); pre.className = "fi-conta-pre";
    pre.textContent = JSON.stringify(json.modelo, null, 2); det.appendChild(pre);
    caixa.appendChild(det);
    $("fi-cliente").classList.toggle("d-none", !json.gravado);
  }

  const chat = AutoValeChat.montar("chat-financiamento", {
    corpoExtra: () => ({ valor_veiculo: num("fi-valor"), valor_troca: num("fi-troca") }),
    aoResponder: mostrar,
  });

  document.querySelectorAll("[data-cliente]").forEach((b) => b.addEventListener("click", async () => {
    const resp = await fetch("/api/financiamento/resposta-cliente", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ aceita: b.dataset.cliente === "true" }),
    });
    const json = await resp.json();
    $("fi-cliente").classList.add("d-none");
    chat.adicionar(json.detalhe || json.detail || "Sem simulação gravada no chamado.", "bot");
  }));
})();
