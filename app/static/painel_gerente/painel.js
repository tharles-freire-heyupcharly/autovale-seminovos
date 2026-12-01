// Painel do gerente: executar plugin e sair.
(function () {
  const saida = document.getElementById("pg-saida");
  document.querySelectorAll("[data-plugin]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    saida.textContent = "Executando " + b.dataset.plugin + " no modelo local (Ollama)...";
    try {
      const r = await fetch("/api/painel_gerente/plugins/" + encodeURIComponent(b.dataset.plugin) + "/executar", { method: "POST" });
      const json = await r.json();
      saida.textContent = r.ok ? json.resposta : "HTTP " + r.status + ": " + (json.detail || "");
    } catch (e) {
      saida.textContent = "Erro: " + e.message;
    } finally {
      b.disabled = false;
    }
  }));
  const sair = document.getElementById("pg-sair");
  if (sair) sair.addEventListener("click", async () => {
    await fetch("/api/painel_gerente/logout", { method: "POST" });
    location.reload();
  });
})();
