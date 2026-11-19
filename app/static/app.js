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
  const path = document.querySelector("[data-poll-path]");
  if (path) poll(`/api/topics/${path.dataset.pollPath}/path/status`, finished);
  const cards = document.querySelector("[data-poll-cards]");
  if (cards) poll(`/api/items/${cards.dataset.pollCards}/cards/status`, (j) => j.status !== "generating");
  const digest = document.querySelector("[data-poll-digest]");
  if (digest) poll("/api/digest/latest", (j) => String(j.id) !== digest.dataset.pollDigest);
  const index = document.querySelector("[data-poll-topics]");
  if (index && index.querySelector(".badge.warn .spinner")) poll("/api/topics/status", (j) => j.building === 0);
})();
