import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from pathlib import Path

import truststore
from dotenv import load_dotenv

# Trust the operating system's certificates (needed when antivirus or a proxy inspects HTTPS).
truststore.inject_into_ssl()
from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

BASE = Path(__file__).resolve().parent
load_dotenv(BASE.parent / ".env")

from . import db, ingest, llm, wiki  # noqa: E402  (needs env loaded first)

log = logging.getLogger("vault")
logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Video Vault")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET", "dev-secret-change-me"),
    same_site="lax",
    max_age=60 * 60 * 24 * 30,
)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.filters["duration"] = ingest.fmt_duration

REGISTRATION_OPEN = os.getenv("REGISTRATION_OPEN", "1") != "0"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_failed_logins: dict[str, list[float]] = {}  # client ip -> timestamps of recent wrong passwords


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"


def check_password(pw: str, stored: str | None) -> bool:
    try:
        _, n, r, p, salt, h = (stored or "").split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                              dklen=len(h) // 2)
        return hmac.compare_digest(calc.hex(), h)
    except ValueError:
        return False


def _start_session(request: Request, uid: int):
    nxt = request.session.pop("next", "/")
    request.session.clear()
    request.session["uid"] = uid
    safe = nxt if nxt.startswith("/") and not nxt.startswith("//") else "/"
    return RedirectResponse(safe, status_code=303)


@app.on_event("startup")
def _startup():
    db.init_db()
    # Anything left mid-processing by a previous run will never finish; mark it so it can be retried.
    with db.connect() as c:
        c.execute("UPDATE items SET status='failed', error='Interrupted by a server restart' "
                  "WHERE status IN ('pending','processing')")
        c.execute("UPDATE topic_pages SET status='failed', error='Interrupted by a server restart' "
                  "WHERE status='building'")
    # Make everything saved before "Ask my library" existed searchable (local, no model calls).
    n = wiki.backfill_index()
    if n:
        log.info("indexed %d saved items for search", n)


# ---------------- helpers ----------------

class LoginRequired(Exception):
    pass


@app.exception_handler(LoginRequired)
async def _login_redirect(request: Request, exc: LoginRequired):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "login required"}, status_code=401)
    request.session["next"] = str(request.url.path) + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse("/login", status_code=303)


def current_user(request: Request) -> dict:
    uid = request.session.get("uid")
    user = db.get_user(uid) if uid else None
    if not user:
        request.session.pop("uid", None)  # stale cookie, e.g. database was reset
        raise LoginRequired()
    return user


def render(request: Request, template: str, /, **ctx):
    uid = request.session.get("uid")
    if uid and "tree" not in ctx:
        ctx["tree"] = db.category_tree(uid)
    return templates.TemplateResponse(request, template, {"user": ctx.pop("user", None), **ctx})


def flash(request: Request, msg: str):
    request.session["flash"] = msg


# ---------------- auth ----------------

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    uid = request.session.get("uid")
    if uid and db.get_user(uid):
        return RedirectResponse("/", status_code=303)
    request.session.pop("uid", None)
    return render(request, "login.html", registration_open=REGISTRATION_OPEN,
                  error=request.session.pop("login_error", None),
                  email=request.session.pop("login_email", ""))


@app.post("/login")
def login_submit(request: Request, email: str = Form(""), password: str = Form("")):
    ip = request.client.host if request.client else "?"
    now = time.time()
    recent = [t for t in _failed_logins.get(ip, []) if now - t < 300]
    _failed_logins[ip] = recent
    email = email.strip()
    request.session["login_email"] = email
    if len(recent) >= 10:
        request.session["login_error"] = "Too many wrong attempts. Wait 5 minutes and try again."
        return RedirectResponse("/login", status_code=303)
    user = db.get_user_by_email(email) if email else None
    if not user or not check_password(password, user.get("password_hash")):
        recent.append(now)
        time.sleep(1)  # slow down guessing
        request.session["login_error"] = "Wrong email or password."
        return RedirectResponse("/login", status_code=303)
    return _start_session(request, user["id"])


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    if not REGISTRATION_OPEN:
        raise HTTPException(404)
    return render(request, "register.html", error=None, name="", email="")


@app.post("/register", response_class=HTMLResponse)
def register_submit(request: Request, name: str = Form(""), email: str = Form(""),
                    password: str = Form(""), confirm: str = Form("")):
    if not REGISTRATION_OPEN:
        raise HTTPException(404)
    name, email = name.strip()[:80], email.strip().lower()[:200]
    error = None
    if not EMAIL_RE.match(email):
        error = "Enter a valid email address."
    elif len(password) < 8:
        error = "Password must be at least 8 characters."
    elif password != confirm:
        error = "The two passwords don't match."
    else:
        uid = db.register_user(email, name or email.split("@")[0], hash_password(password))
        if uid is None:
            error = "An account with this email already exists. Sign in instead."
        else:
            return _start_session(request, uid)
    return render(request, "register.html", error=error, name=name, email=email)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------------- library ----------------

@app.get("/", response_class=HTMLResponse)
def library(request: Request, cat: str | None = None, q: str | None = None):
    user = current_user(request)
    tree = db.category_tree(user["id"])
    active = None
    if cat and cat.isdigit():
        active = db.get_category(user["id"], int(cat))
        if active:
            active["path"] = db.category_path(user["id"], active["id"])
    # Which top-level topic to show expanded in the sidebar.
    open_id = (active["parent_id"] or active["id"]) if active else None
    items = db.list_items(user["id"], category_id=active["id"] if active else None,
                          q=(q or "").strip() or None, uncategorized=(cat == "uncategorized"))
    return render(request, "library.html", user=user, tree=tree, items=items, open_id=open_id,
                  active=active, active_key=cat or "", q=q or "",
                  total=db.total_items(user["id"]), uncategorized=db.count_uncategorized(user["id"]),
                  flash=request.session.pop("flash", None), llm_ready=llm.configured(),
                  bookmarklet_origin=str(request.base_url).rstrip("/"))


@app.get("/add", response_class=HTMLResponse)
def add_from_bookmarklet(request: Request, url: str = ""):
    """Landing page for the bookmarklet: confirm before saving (POST)."""
    user = current_user(request)
    return render(request, "add.html", user=user, url=url)


@app.post("/items")
def add_item(request: Request, background: BackgroundTasks, url: str = Form(...)):
    user = current_user(request)
    url = ingest.normalize_url(url)
    vid = ingest.youtube_id(url)
    if vid:
        return _queue(request, background, user, ingest.canonical_youtube_url(vid), "youtube", vid)

    # Any other page: look for embedded/linked YouTube videos first.
    try:
        final_url, html = ingest.fetch_page(url)
    except Exception as e:
        flash(request, f"Couldn't open that page: {e}")
        return RedirectResponse("/", status_code=303)
    vids = ingest.youtube_ids_in_html(html)
    if vids:
        page = ingest.page_metadata_and_text(final_url, html)
        vids = vids[:30]
        titles = ingest.youtube_titles(vids)
        found = []
        for v in vids:
            u = ingest.canonical_youtube_url(v)
            found.append({"id": v, "url": u, "saved": bool(db.find_item_by_url(user["id"], u)),
                          **titles.get(v, {})})
        return render(request, "choose.html", user=user, page_url=final_url,
                      page_title=page["title"], videos=found, preselect=len(vids) <= 5)
    return _queue(request, background, user, final_url, "web", None)


@app.post("/items/batch")
async def add_batch(request: Request, background: BackgroundTasks):
    user = current_user(request)
    form = await request.form()
    urls = form.getlist("urls")
    if form.get("include_page") and form.get("page_url"):
        urls.append(str(form["page_url"]))
    added = 0
    for u in urls:
        vid = ingest.youtube_id(str(u))
        url = ingest.canonical_youtube_url(vid) if vid else str(u)
        if not db.find_item_by_url(user["id"], url):
            item_id = db.create_item(user["id"], url, "youtube" if vid else "web", vid)
            background.add_task(process_item, item_id)
            added += 1
    flash(request, f"Added {added} item(s). Summaries will appear in a minute.")
    return RedirectResponse("/", status_code=303)


def _queue(request, background, user, url, source, vid):
    existing = db.find_item_by_url(user["id"], url)
    if existing:
        flash(request, "That one is already in your vault.")
        return RedirectResponse(f"/items/{existing['id']}", status_code=303)
    item_id = db.create_item(user["id"], url, source, vid)
    background.add_task(process_item, item_id)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.get("/items/{item_id}", response_class=HTMLResponse)
def item_page(request: Request, item_id: int):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item:
        raise HTTPException(404)
    return render(request, "item.html", user=user, item=item,
                  flash=request.session.pop("flash", None))


@app.get("/api/items/{item_id}/status")
def item_status(request: Request, item_id: int):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item:
        raise HTTPException(404)
    return {"status": item["status"], "error": item["error"]}


@app.post("/items/{item_id}/category")
def set_category(request: Request, item_id: int, background: BackgroundTasks,
                 category_id: int = Form(...)):
    user = current_user(request)
    if not db.get_item(user["id"], item_id):
        raise HTTPException(404)
    if category_id == 0:
        # "Let AI decide": forget the manual choice and re-file it.
        db.update_item(item_id, category_manual=0, status="pending", error=None)
        background.add_task(process_item, item_id)
        return RedirectResponse(f"/items/{item_id}", status_code=303)
    if not db.get_category(user["id"], category_id):
        raise HTTPException(400)
    old = db.get_item(user["id"], item_id)["category_id"]
    db.update_item(item_id, category_id=category_id, category_manual=1)
    if old != category_id:
        db.mark_topics_stale(user["id"], [old, category_id])
        wiki.index_item(user["id"], item_id)  # the category label is part of the indexed summary
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/notes")
def set_notes(request: Request, item_id: int, notes: str = Form("")):
    user = current_user(request)
    if not db.get_item(user["id"], item_id):
        raise HTTPException(404)
    db.update_item(item_id, notes=notes)
    wiki.index_item(user["id"], item_id)  # notes are searchable in "Ask my library"
    flash(request, "Notes saved.")
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/reprocess")
def reprocess(request: Request, item_id: int, background: BackgroundTasks):
    user = current_user(request)
    if not db.get_item(user["id"], item_id):
        raise HTTPException(404)
    db.update_item(item_id, status="pending", error=None)
    background.add_task(process_item, item_id)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/delete")
def remove(request: Request, item_id: int):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if item:
        db.delete_item(user["id"], item_id)
        db.delete_item_chunks(user["id"], item_id)
        db.mark_topics_stale(user["id"], [item["category_id"]])
    flash(request, "Deleted.")
    return RedirectResponse("/", status_code=303)


@app.post("/categories")
def new_category(request: Request, name: str = Form(...), parent_id: str = Form("")):
    user = current_user(request)
    name = llm.clean_name(name)
    parent = db.get_category(user["id"], int(parent_id)) if parent_id.isdigit() else None
    if parent and parent["parent_id"]:
        parent = None  # only two levels
    if name:
        db.ensure_category(user["id"], name, parent["id"] if parent else None)
    return RedirectResponse("/", status_code=303)


# ---------------- knowledge base: topic pages, ask, export ----------------

@app.get("/topics", response_class=HTMLResponse)
def topics_index(request: Request):
    user = current_user(request)
    tree = db.category_tree(user["id"])
    return render(request, "topics.html", user=user, tree=tree, pages=db.list_topic_pages(user["id"]),
                  llm_ready=llm.configured(), flash=request.session.pop("flash", None))


@app.get("/topics/{cat_id}", response_class=HTMLResponse)
def topic_page(request: Request, cat_id: int):
    user = current_user(request)
    cat = db.get_category(user["id"], cat_id)
    if not cat:
        raise HTTPException(404)
    page = db.get_topic_page(user["id"], cat_id)
    html, sources = wiki.render_topic_page(user["id"], page) if page and page.get("content") else ("", [])
    tree = db.category_tree(user["id"])
    node = next((n for t in tree for n in [t, *t["children"]] if n["id"] == cat_id), None)
    parent = db.get_category(user["id"], cat["parent_id"]) if cat["parent_id"] else None
    return render(request, "topic.html", user=user, cat=cat, parent=parent, node=node, page=page,
                  html=html, sources=sources, path=db.category_path(user["id"], cat_id),
                  n_items=len(db.items_in_topic(user["id"], cat_id)), tree=tree)


@app.post("/topics/{cat_id}/build")
def topic_build(request: Request, cat_id: int, background: BackgroundTasks):
    user = current_user(request)
    if not db.get_category(user["id"], cat_id):
        raise HTTPException(404)
    db.save_topic_page(user["id"], cat_id, status="building", error=None)
    background.add_task(wiki.build_topic_page, user["id"], cat_id)
    return RedirectResponse(f"/topics/{cat_id}", status_code=303)


@app.post("/topics/build-all")
def topic_build_all(request: Request, background: BackgroundTasks):
    """Write every topic page that is missing or out of date (sub-topics first, then their parents)."""
    user = current_user(request)
    pages = db.list_topic_pages(user["id"])
    todo = []
    for t in db.category_tree(user["id"]):
        for n in [*t["children"], t]:
            p = pages.get(n["id"])
            if n["total"] and (not p or p["status"] in ("none", "failed") or p["stale"]):
                todo.append(n["id"])
    for cid in todo:
        db.save_topic_page(user["id"], cid, status="building", error=None)

    def run():
        for cid in todo:
            wiki.build_topic_page(user["id"], cid)
    background.add_task(run)
    flash(request, f"Writing {len(todo)} topic page(s)…" if todo else "All topic pages are up to date.")
    return RedirectResponse("/topics", status_code=303)


@app.get("/api/topics/{cat_id}/status")
def topic_status(request: Request, cat_id: int):
    user = current_user(request)
    page = db.get_topic_page(user["id"], cat_id)
    return {"status": page["status"] if page else "none", "error": page and page["error"]}


@app.get("/api/topics/status")
def topics_status(request: Request):
    user = current_user(request)
    pages = db.list_topic_pages(user["id"])
    return {"building": sum(1 for p in pages.values() if p["status"] == "building")}


@app.get("/ask", response_class=HTMLResponse)
def ask_page(request: Request):
    user = current_user(request)
    history = db.list_questions(user["id"])
    for q in history:
        q["html"] = wiki.render_answer(user["id"], q["answer"], q["refs"])
    return render(request, "ask.html", user=user, history=history, llm_ready=llm.configured(),
                  total=db.total_items(user["id"]), error=request.session.pop("ask_error", None))


@app.post("/ask")
def ask_submit(request: Request, question: str = Form("")):
    user = current_user(request)
    if not question.strip():
        return RedirectResponse("/ask", status_code=303)
    if not llm.configured():
        request.session["ask_error"] = "Add OPENROUTER_API_KEY to .env first."
        return RedirectResponse("/ask", status_code=303)
    try:
        res = wiki.ask(user["id"], question)
    except Exception as e:  # noqa: BLE001
        log.exception("ask failed")
        request.session["ask_error"] = f"Couldn't answer: {str(e)[:300]}"
        return RedirectResponse("/ask", status_code=303)
    return RedirectResponse(f"/ask#q{res['id']}", status_code=303)


@app.post("/ask/{qid}/delete")
def ask_delete(request: Request, qid: int):
    user = current_user(request)
    db.delete_question(user["id"], qid)
    return RedirectResponse("/ask", status_code=303)


@app.get("/export/obsidian.zip")
def export_obsidian(request: Request):
    user = current_user(request)
    data = wiki.export_obsidian(user["id"])
    from fastapi.responses import Response
    stamp = time.strftime("%Y-%m-%d")
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="video-vault-obsidian-{stamp}.zip"'})


# ---------------- background worker ----------------

def file_into_category(uid: int, top_name: str, sub_name: str) -> int:
    """Find or create the topic (and sub-topic) the model chose; return the id to file under."""
    top_id = db.ensure_category(uid, top_name)
    top = db.get_category(uid, top_id)
    if top["parent_id"]:
        return top_id  # the model named an existing sub-topic as the topic; file it there
    if sub_name and sub_name.lower() != top["name"].lower():
        return db.ensure_category(uid, sub_name, parent_id=top_id)
    return top_id


def quick_classify(item: dict, meta: dict, keywords=None, yt_category=None) -> None:
    """File a new item into a topic using only its title and metadata (one small LLM call).

    The full summary later refines this choice. Skipped for items that already have a
    category (retries, re-summarize) or that the user filed by hand.
    """
    if item.get("category_id") or item.get("category_manual") or not llm.configured():
        return
    if not (meta.get("title") or item.get("title")):
        return
    uid = item["user_id"]
    try:
        r = llm.classify(title=meta.get("title") or item.get("title"),
                         channel=meta.get("channel") or item.get("channel"),
                         description=meta.get("description") or item.get("description"),
                         keywords=keywords, yt_category=yt_category,
                         source="YouTube video" if item["source"] == "youtube" else "Web page",
                         categories=llm.format_tree(db.category_tree(uid)))
    except Exception:  # noqa: BLE001 - filing early is a nice-to-have; the summary will file it anyway
        log.exception("quick classify failed for item %s", item["id"])
        return
    cat_id = file_into_category(uid, r["category"], r["subcategory"])
    db.update_item(item["id"], category_id=cat_id)
    item["category_id"] = cat_id
    log.info("item %s filed from metadata under %s (%s confidence)",
             item["id"], db.category_path(uid, cat_id), r["confidence"] or "?")


def process_item(item_id: int):
    item = db.get_item_any(item_id)
    if not item:
        return
    db.update_item(item_id, status="processing", error=None)
    try:
        if item["source"] == "youtube":
            meta = ingest.youtube_metadata(item["video_id"])
            hints = {"keywords": meta.pop("_keywords", None), "yt_category": meta.pop("_yt_category", None)}
            # Save title/thumbnail now, so the item looks right even if the transcript step fails.
            db.update_item(item_id, **{k: v for k, v in meta.items() if v})
            # File it right away from title + metadata, so it lands in a topic even if the transcript fails.
            quick_classify(item, {k: v or item.get(k) for k, v in meta.items()}, **hints)
            # YouTube sometimes refuses a request for a while; never replace data we already have with nothing.
            if item.get("transcript"):
                transcript = item["transcript"]  # already have it; don't ask YouTube again
            else:
                transcript = ingest.youtube_transcript(item["video_id"])  # may raise YouTubeBlocked
        else:
            try:
                final_url, html = ingest.fetch_page(item["url"])
                meta = ingest.page_metadata_and_text(final_url, html)
                transcript = meta.pop("text") or item.get("transcript")
                quick_classify(item, meta)
            except Exception:
                if not item.get("transcript"):
                    raise
                meta, transcript = {}, item["transcript"]
        meta = {k: v if v else item.get(k) for k, v in meta.items()}
        db.update_item(item_id, transcript=transcript, **meta)
        content = transcript or ""
        if item["source"] == "youtube" and not content:
            content = "(No captions available - summarize from the description only.)\n" + (meta.get("description") or "")

        if not content.strip():
            raise RuntimeError("Found no transcript or text to summarize.")
        if not llm.configured():
            raise RuntimeError("Metadata saved. Add OPENROUTER_API_KEY to .env, then press Retry to summarize.")

        uid = item["user_id"]
        result = llm.summarize(title=meta.get("title") or item.get("title"),
                               channel=meta.get("channel") or item.get("channel"),
                               description=meta.get("description") or item.get("description"),
                               content=content,
                               source="YouTube video transcript" if item["source"] == "youtube" else "Web page",
                               categories=llm.format_tree(db.category_tree(uid)))
        top_name, sub_name = result.pop("category"), result.pop("subcategory")
        if item.get("category_manual") and item.get("category_id"):
            category_id = item["category_id"]  # the user picked this by hand; keep it
        else:
            category_id = file_into_category(uid, top_name, sub_name)
        db.update_item(item_id, status="done", error=None, category_id=category_id, **result)
    except Exception as e:  # noqa: BLE001 - store any failure for the UI
        log.exception("processing item %s failed", item_id)
        db.update_item(item_id, status="failed", error=str(e)[:500])
        return
    after_item_done(item, category_id)


def after_item_done(item: dict, category_id: int | None) -> None:
    """Keep the knowledge base in step: search index + the topic page this item now belongs to."""
    uid = item["user_id"]
    try:
        wiki.index_item(uid, item["id"])
        old = item.get("category_id")  # as it was when processing started (may be the quick guess)
        db.mark_topics_stale(uid, [old, category_id])
        if category_id:
            wiki.build_topic_page(uid, category_id)  # rewrite this topic's page to include the new source
    except Exception:  # noqa: BLE001 - the item itself is fine; the wiki can be rebuilt by hand
        log.exception("updating the wiki after item %s failed", item["id"])
