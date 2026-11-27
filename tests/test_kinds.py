"""Articles and papers: arXiv links, PDF reading, article extraction, routing, uploads, processing."""
import hashlib

import pytest

from app import db, ingest

from conftest import make_item


def make_pdf(text: str) -> bytes:
    """A tiny but valid one-page PDF containing `text` (built by hand, with a correct xref table)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ---------- arXiv and PDFs ----------

@pytest.mark.parametrize("url,expected", [
    ("https://arxiv.org/abs/1706.03762v7", "1706.03762"),
    ("https://arxiv.org/pdf/2310.06825", "2310.06825"),
    ("http://www.arxiv.org/pdf/2310.06825v2.pdf", "2310.06825"),
    ("https://arxiv.org/html/2310.06825v1", "2310.06825"),
    ("https://arxiv.org/abs/hep-th/9901001", "hep-th/9901001"),
    ("https://example.com/abs/1706.03762", None),
    ("https://arxiv.org/list/cs.AI/recent", None),
])
def test_arxiv_ids(url, expected):
    assert ingest.arxiv_id(url) == expected


def test_pdf_text_reads_pages_and_rejects_non_pdfs():
    text, meta = ingest.pdf_text(make_pdf("Transformers reach 41.8 BLEU"))
    assert "[page 1]" in text and "41.8 BLEU" in text and meta["pages"] == 1
    with pytest.raises(ValueError):
        ingest.pdf_text(b"<html>not a pdf</html>")


def test_fetch_refuses_oversized_downloads(monkeypatch):
    class Resp:
        headers = {"content-length": str(50 * 1024 * 1024), "content-type": "application/pdf"}
        url = "https://x/y.pdf"
        def raise_for_status(self): pass
        def iter_bytes(self): yield b"%PDF-"
        def __enter__(self): return self
        def __exit__(self, *a): pass

    class Client:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def stream(self, method, url): return Resp()
    monkeypatch.setattr(ingest.httpx, "Client", Client)
    with pytest.raises(ingest.TooLarge):
        ingest.fetch("https://x/y.pdf")


# ---------- article extraction ----------

ARTICLE = """<html><head><title>Site | How Swiggy uses SLMs</title>
<meta property="og:title" content="How Swiggy is using SLMs to improve search">
<meta property="og:site_name" content="AI Engg">
<script type="application/ld+json">{"@type": "BlogPosting", "author": {"name": "Priya Rao"}, "datePublished": "2025-03-04T10:00:00Z"}</script>
</head><body>
<nav>Home Blog About</nav><div class="cookie-banner">We use cookies. Accept?</div>
<div class="sidebar"><p>Subscribe to our newsletter for weekly AI tips and tricks and more!</p></div>
<article>
  <h1>How Swiggy is using SLMs to improve search</h1>
  <p>Swiggy fine-tuned small language models to understand food search queries better than keyword search.</p>
  <h2>Why small models</h2>
  <p>A 1B parameter model served at 20 ms latency was cheaper than calling a large hosted model for every query.</p>
  <ul><li>Lower latency</li><li>Lower cost</li></ul>
  <div class="share-buttons"><p>Share on Twitter</p></div>
</article>
<section class="comments"><p>Great post! Totally agree with everything written here, thanks for sharing.</p></section>
<footer>© 2025</footer></body></html>"""


def test_article_extraction_keeps_content_and_drops_clutter():
    m = ingest.page_metadata_and_text("https://aiengg.dev/blog/how-swiggy", ARTICLE)
    assert m["title"] == "How Swiggy is using SLMs to improve search"
    assert m["authors"] == "Priya Rao" and m["published"] == "2025-03-04" and m["channel"] == "AI Engg"
    t = m["text"]
    assert "## Why small models" in t and "20 ms latency" in t and "Lower cost" in t
    for junk in ("cookies", "newsletter", "Share on Twitter", "Great post", "Home Blog About", "© 2025"):
        assert junk not in t, junk
    assert ingest.word_count(t) > 30


# ---------- routing a pasted link ----------

@pytest.fixture()
def saved(client, monkeypatch):
    """Record which items get queued instead of processing them (no network in tests)."""
    from app import main
    queued = []
    monkeypatch.setattr(main, "process_item", lambda item_id: queued.append(item_id))
    return queued


def test_arxiv_links_become_one_paper(client, saved):
    for url in ["https://arxiv.org/abs/1706.03762v7", "https://arxiv.org/pdf/1706.03762"]:
        client.post("/items", data={"url": url})
    items = db.list_items(client.uid)
    assert len(items) == 1 and items[0]["source"] == "paper"
    assert items[0]["url"] == "https://arxiv.org/abs/1706.03762" and len(saved) == 1


def test_pdf_link_becomes_paper_and_page_becomes_article(client, saved, monkeypatch):
    pages = {"https://x.org/paper.pdf": ("application/pdf", make_pdf("hi")),
             "https://aiengg.dev/blog/how-swiggy": ("text/html; charset=utf-8", ARTICLE.encode())}
    monkeypatch.setattr(ingest, "fetch", lambda url, max_bytes=0: (url, *pages[url]))
    client.post("/items", data={"url": "https://x.org/paper.pdf"})
    client.post("/items", data={"url": "https://aiengg.dev/blog/how-swiggy"})
    kinds = {i["url"]: i["source"] for i in db.list_items(client.uid)}
    assert kinds == {"https://x.org/paper.pdf": "paper", "https://aiengg.dev/blog/how-swiggy": "web"}


# ---------- uploads ----------

def test_upload_pdf_is_private_and_deduplicated(client, saved, tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "UPLOADS", tmp_path / "uploads")
    pdf = make_pdf("uploaded paper")
    digest = hashlib.sha256(pdf).hexdigest()
    r = client.post("/items/upload", files={"file": ("my_great_paper.pdf", pdf, "application/pdf")})
    assert r.status_code == 200 and len(saved) == 1
    item = db.find_item_by_url(client.uid, f"upload:{digest}")
    assert item["source"] == "paper" and item["title"] == "my great paper" and item["pdf_url"] == f"/files/{digest}.pdf"
    assert (tmp_path / "uploads" / f"{digest}.pdf").read_bytes() == pdf
    got = client.get(f"/files/{digest}.pdf")
    assert got.status_code == 200 and got.content == pdf and got.headers["content-type"] == "application/pdf"
    # Same file again: no duplicate. Not a PDF: refused.
    client.post("/items/upload", files={"file": ("again.pdf", pdf, "application/pdf")})
    client.post("/items/upload", files={"file": ("evil.pdf", b"<script>", "application/pdf")})
    assert len(db.list_items(client.uid)) == 1
    assert client.get("/files/../../vault.db").status_code == 404
    # Another account can't open it.
    client.post("/logout")
    client.post("/register", data={"name": "B", "email": "b@example.com", "password": "password123",
                                   "confirm": "password123"})
    assert client.get(f"/files/{digest}.pdf").status_code == 404


# ---------- processing ----------

def test_processing_a_pdf_paper_end_to_end(client, model, monkeypatch, tmp_path):
    from app import main
    monkeypatch.setattr("app.wiki.build_topic_page", lambda uid, cid: None)
    pdf = make_pdf("Attention Is All You Need. We propose the Transformer. 41.8 BLEU")
    monkeypatch.setattr(ingest, "fetch", lambda url, max_bytes=0: (url, "application/pdf", pdf))
    iid = db.create_item(client.uid, "https://papers.example.org/1706.pdf", "paper", None)
    main.process_item(iid)
    it = db.get_item(client.uid, iid)
    assert it["status"] == "done", it["error"]
    assert it["title"] == "Attention Is All You Need" and it["authors"] == "Ashish Vaswani, Noam Shazeer"
    assert it["word_count"] > 5 and "41.8 BLEU" in it["transcript"] and it["pdf_url"].endswith(".pdf")
    assert it["category"] == "LLM Breakthroughs › Transformers"
    summary_prompt = next(c["prompt"] for c in model.calls if "This is a research paper" in c["prompt"])
    assert "Research paper (full text" in summary_prompt
    page = client.get(f"/items/{iid}").text
    assert "📄 Paper" in page and "To read" in page and "Full text" in page and "Open PDF" in page


def test_processing_an_arxiv_paper_uses_official_metadata(client, model, monkeypatch):
    from app import main
    monkeypatch.setattr("app.wiki.build_topic_page", lambda uid, cid: None)
    monkeypatch.setattr(ingest, "arxiv_metadata", lambda aid: {
        "title": "Official arXiv Title", "authors": "A. Author, B. Author", "channel": "arXiv · cs.CL",
        "channel_url": "https://arxiv.org/abs/1706.03762", "description": "Abstract text.",
        "published": "2017-06-12", "pdf_url": "https://arxiv.org/pdf/1706.03762", "thumbnail": None,
        "duration_seconds": None})
    monkeypatch.setattr(ingest, "fetch", lambda url, max_bytes=0: (url, "application/pdf", make_pdf("Full text here")))
    iid = db.create_item(client.uid, "https://arxiv.org/abs/1706.03762", "paper", None)
    main.process_item(iid)
    it = db.get_item(client.uid, iid)
    assert it["status"] == "done", it["error"]
    assert it["title"] == "Official arXiv Title"  # arXiv's title wins over the model's guess
    assert it["authors"] == "A. Author, B. Author" and it["published"] == "2017-06-12"


def test_library_kind_filter_and_labels(client):
    make_item(client.uid, "A video")
    a = make_item(client.uid, "An article", word_count=2300, duration=None)  # articles have no video length
    db.update_item(a, source="web")
    page = client.get("/?kind=web").text
    assert "An article" in page and "A video" not in page and "10 min read" in page
    assert "🎬 Videos" in page and "📄 Papers" in page
