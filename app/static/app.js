// Refresh tiles / detail page while a summary is being generated.
(function () {
  const ids = [...document.querySelectorAll("[data-poll]")].map((el) => el.dataset.poll);
  const self = document.querySelector("[data-poll-self]");
  if (self) ids.push(self.dataset.pollSelf);
  if (!ids.length) return;

  const tick = async () => {
    for (const id of ids) {
      try {
        const r = await fetch(`/api/items/${id}/status`, { credentials: "same-origin" });
        if (!r.ok) continue;
        const { status } = await r.json();
        if (status === "done" || status === "failed") { location.reload(); return; }
      } catch (_) { /* server restarting; try again */ }
    }
    setTimeout(tick, 3000);
  };
  setTimeout(tick, 3000);
})();
