// Refresh pages while background work (summaries, topic pages) is running.
(function () {
  const poll = (url, isDone) => {
    const tick = async () => {
      try {
        const r = await fetch(url, { credentials: "same-origin" });
        if (r.ok && isDone(await r.json())) { location.reload(); return; }
      } catch (_) { /* server restarting; try again */ }
      setTimeout(tick, 3000);
    };
    setTimeout(tick, 3000);
  };
  const finished = (j) => j.status === "done" || j.status === "failed" || j.status === "ready" || j.status === "none";

  document.querySelectorAll("[data-poll]").forEach((el) => poll(`/api/items/${el.dataset.poll}/status`, finished));
  const self = document.querySelector("[data-poll-self]");
  if (self) poll(`/api/items/${self.dataset.pollSelf}/status`, finished);
  const topic = document.querySelector("[data-poll-topic]");
  if (topic) poll(`/api/topics/${topic.dataset.pollTopic}/status`, finished);
  const index = document.querySelector("[data-poll-topics]");
  if (index && index.querySelector(".badge.warn .spinner")) poll("/api/topics/status", (j) => j.building === 0);
})();
