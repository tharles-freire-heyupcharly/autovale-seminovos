// Chip de status na barra superior: modelo local (Ollama) e fonte FIPE.
(function () {
  const dot = document.getElementById("status-dot");
  const texto = document.getElementById("status-texto");
  if (!dot || !texto) return;
  fetch("/api/status").then((r) => r.json()).then((s) => {
    const llm = s.llm || {};
    const fipe = s.fipe || {};
    const pronto = llm.ollama && llm.modelo_baixado;
    dot.className = "av-status-dot " + (pronto ? "ok" : llm.ollama ? "aviso" : "erro");
    const modelo = pronto ? llm.modelo + " pronto" : llm.ollama ? llm.modelo + " baixando" : "Ollama indisponível";
    texto.textContent = modelo + " · FIPE: " + (fipe.fonte || "?");
  }).catch(() => {
    dot.className = "av-status-dot erro";
    texto.textContent = "Status indisponível";
  });
})();

// Seletor "negociação ativa" da barra superior: grava o cookie e recarrega.
(function () {
  const sel = document.getElementById("negociacao-ativa");
  if (!sel) return;
  sel.addEventListener("change", async () => {
    await fetch("/api/negociacoes/ativa", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: sel.value || null }),
    });
    location.reload();
  });
})();
