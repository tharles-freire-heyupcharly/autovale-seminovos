// Console "Testar a API" da página API de parceiros.
(function () {
  const $ = (s) => document.querySelector(s);

  async function chamar(metodo, rota, chave, corpo) {
    const opcoes = { method: metodo, headers: {} };
    if (chave) opcoes.headers["X-API-Key"] = chave;
    if (metodo === "POST") {
      opcoes.headers["Content-Type"] = "application/json";
      opcoes.body = corpo || "{}";
    }
    const inicio = performance.now();
    const resp = await fetch(rota, opcoes);
    const texto = await resp.text();
    return { status: resp.status, ms: Math.round(performance.now() - inicio), texto: texto };
  }

  function mostrar(r) {
    $("#api-status").textContent = "HTTP " + r.status + " · " + r.ms + " ms";
    let saida = r.texto;
    try { saida = JSON.stringify(JSON.parse(r.texto), null, 2); } catch (e) { /* texto puro */ }
    $("#api-resposta").textContent = saida; // textContent: nunca interpreta HTML vindo da API
  }

  $("#api-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    $("#api-status").textContent = "Enviando...";
    try {
      mostrar(await chamar($("#api-metodo").value, $("#api-rota").value, $("#api-chave").value, $("#api-corpo").value));
    } catch (e) {
      $("#api-status").textContent = "Erro: " + e.message;
    }
  });

  $("#api-rajada").addEventListener("click", async () => {
    const contagem = {};
    for (let i = 0; i < 15; i++) {
      const r = await chamar("GET", "/api/parceiros/propostas", $("#api-chave").value);
      contagem[r.status] = (contagem[r.status] || 0) + 1;
    }
    $("#api-status").textContent = "Rajada de 15 GETs: " + JSON.stringify(contagem);
  });

  $("#api-demo").addEventListener("click", async () => {
    const r = await fetch("/api/parceiros/_loja/demo", { method: "POST" });
    $("#api-resposta").textContent = JSON.stringify(await r.json(), null, 2);
  });

  document.querySelectorAll("[data-vincular]").forEach((b) => b.addEventListener("click", async () => {
    const r = await fetch("/api/parceiros/_loja/vinculos", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ negociacao: b.dataset.neg, banco: b.dataset.vincular }),
    });
    if (r.ok) $("#api-dono").textContent = b.dataset.vincular;
  }));
})();
