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
  const novPoll = document.querySelector("[data-poll-novelty]");
  if (novPoll) poll(`/api/items/${novPoll.dataset.pollNovelty}/novelty/status`, (j) => j.status !== "computing");
  const igPoll = document.querySelector("[data-poll-infographic]");
  if (igPoll) poll(`/api/items/${igPoll.dataset.pollInfographic}/infographic/status`, (j) => j.status !== "generating");
  const index = document.querySelector("[data-poll-topics]");
  if (index && index.querySelector(".badge.warn .spinner")) poll("/api/topics/status", (j) => j.building === 0);
})();

// Infographic -> PNG. The image library (html-to-image, pinned version) loads only when first used.
(function () {
  const LIB = "https://cdn.jsdelivr.net/npm/html-to-image@1.11.11/dist/html-to-image.js";
  let loading = null;
  const loadLib = () => loading || (loading = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = LIB;
    s.onload = () => resolve(window.htmlToImage);
    s.onerror = () => { loading = null; reject(new Error("Couldn't load the image library (are you online?)")); };
    document.head.appendChild(s);
  }));
  const fileName = (title) =>
    (title || "infographic").replace(/[\\/:*?"<>|#]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 80) + " - infographic.png";

  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-ig-download]");
    if (!btn) return;
    const node = document.getElementById(btn.dataset.igDownload);
    if (!node) return;
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Preparing…";
    try {
      const lib = await loadLib();
      // 2× resolution so text stays crisp when shared or printed.
      const url = await lib.toPng(node, { pixelRatio: 2, cacheBust: true });
      const a = document.createElement("a");
      a.href = url;
      a.download = fileName(btn.dataset.igName);
      a.click();
    } catch (err) {
      alert("Download failed: " + (err && err.message ? err.message : err));
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  });
})();
