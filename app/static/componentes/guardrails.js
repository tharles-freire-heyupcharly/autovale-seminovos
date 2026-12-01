// Interruptores do painel de guardrails (templates/componentes/guardrails.html).
(function () {
  document.querySelectorAll("[data-guardrails-pagina]").forEach((painel) => {
    const pagina = painel.dataset.guardrailsPagina;
    painel.querySelectorAll("input[data-controle]").forEach((chk) => {
      chk.addEventListener("change", async () => {
        chk.disabled = true;
        try {
          const resp = await fetch("/api/guardrails/" + encodeURIComponent(pagina) + "/" +
            encodeURIComponent(chk.dataset.controle), {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ativo: chk.checked }),
          });
          const json = await resp.json();
          chk.checked = !!json.ativo;
        } catch (e) {
          chk.checked = !chk.checked;
        } finally {
          chk.disabled = false;
        }
      });
    });
  });
})();
