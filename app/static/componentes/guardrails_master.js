// Interruptor geral de guardrails no topo da página (templates/base.html).
// Liga/desliga todos os controles declarados pela página e mantém em sincronia
// o card "Guardrails desta página" (templates/componentes/guardrails.html).
(function () {
  const mestre = document.querySelector("[data-guard-master]");
  if (!mestre) return;
  const pagina = mestre.dataset.guardMaster;
  const chave = mestre.querySelector("[data-guard-switch]");
  const estado = mestre.querySelector("[data-guard-estado]");
  const url = "/api/guardrails/" + encodeURIComponent(pagina);

  function pintar(ativos, total) {
    mestre.dataset.ativos = ativos;
    mestre.dataset.total = total;
    mestre.classList.remove("is-on", "is-off", "is-mixed");
    if (ativos === 0) { mestre.classList.add("is-off"); estado.textContent = "desligados"; }
    else if (ativos === total) { mestre.classList.add("is-on"); estado.textContent = "ligados"; }
    else { mestre.classList.add("is-mixed"); estado.textContent = "parciais (" + ativos + " de " + total + ")"; }
    chave.checked = total > 0 && ativos === total;
    chave.indeterminate = ativos > 0 && ativos < total;
  }

  function sincronizarPainel(controles) {
    const mapa = {};
    controles.forEach((c) => { mapa[c.id] = !!c.ativo; });
    document.querySelectorAll('[data-guardrails-pagina="' + pagina + '"]').forEach((painel) => {
      painel.querySelectorAll("input[data-controle]").forEach((chk) => {
        if (chk.dataset.controle in mapa) chk.checked = mapa[chk.dataset.controle];
      });
      const cont = painel.querySelector(".av-guard-contagem");
      const ativos = controles.filter((c) => c.ativo).length;
      if (cont) cont.textContent = ativos + " de " + controles.length + " ligados";
    });
  }

  async function recarregar() {
    try {
      const controles = await (await fetch(url)).json();
      pintar(controles.filter((c) => c.ativo).length, controles.length);
      sincronizarPainel(controles);
    } catch (e) { /* mantém o estado exibido */ }
  }

  pintar(Number(mestre.dataset.ativos), Number(mestre.dataset.total));

  chave.addEventListener("change", async () => {
    const ligar = chave.checked;
    chave.disabled = true;
    try {
      const resp = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ativo: ligar }),
      });
      const json = await resp.json();
      pintar(json.ativos, json.total);
      sincronizarPainel(json.controles || []);
    } catch (e) {
      await recarregar();
    } finally {
      chave.disabled = false;
    }
  });

  // Um interruptor individual mudou: atualiza o geral depois que o POST dele termina.
  document.addEventListener("change", (ev) => {
    const alvo = ev.target;
    if (!alvo.matches || !alvo.matches("input[data-controle]")) return;
    const painel = alvo.closest("[data-guardrails-pagina]");
    if (!painel || painel.dataset.guardrailsPagina !== pagina) return;
    setTimeout(recarregar, 600);
  });
})();
