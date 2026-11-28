import hashlib
import json
import hmac
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import truststore
from dotenv import load_dotenv

# Trust the operating system's certificates (needed when antivirus or a proxy inspects HTTPS).
truststore.inject_into_ssl()
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

BASE = Path(__file__).resolve().parent
# .env.local (secrets, never committed) is loaded first so its values win over .env (shared settings).
# Variables already set in the environment win over both.
load_dotenv(BASE.parent / ".env.local")
load_dotenv(BASE.parent / ".env")


def _ensure_session_secret() -> str:
    """Use SESSION_SECRET if set; otherwise create a random one and save it to .env.local.

    Never fall back to a fixed value: anyone who knows the secret can forge a login cookie.
    """
    value = os.getenv("SESSION_SECRET", "").strip()
    if value and value not in ("change-me", "dev-secret-change-me"):
        return value
    value = secrets.token_hex(32)
    local = BASE.parent / ".env.local"
    text = local.read_text(encoding="utf-8") if local.exists() else ""
    if re.search(r"^SESSION_SECRET=.*$", text, re.M):
        text = re.sub(r"^SESSION_SECRET=.*$", f"SESSION_SECRET={value}", text, flags=re.M)
    else:
        text = text + ("" if not text or text.endswith("\n") else "\n") + f"SESSION_SECRET={value}\n"
    local.write_text(text, encoding="utf-8")
    os.environ["SESSION_SECRET"] = value
    logging.getLogger("vault").warning("No SESSION_SECRET set; generated one and saved it to .env.local")
    return value

from . import db, infographic, ingest, learn, llm, novelty, wiki  # noqa: E402  (needs env loaded first)

log = logging.getLogger("vault")
logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Video Vault")
app.add_middleware(
    SessionMiddleware,
    secret_key=_ensure_session_secret(),
    same_site="lax",
    max_age=60 * 60 * 24 * 30,
)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.filters["duration"] = ingest.fmt_duration

# What each kind of item is called, and how its watch status reads.
KINDS = {"youtube": ("Video", "🎬"), "web": ("Article", "📰"), "paper": ("Paper", "📄")}
WATCH_WORDS = {"youtube": {"to_watch": "To watch", "watching": "Watching", "watched": "Watched"},
               "other": {"to_watch": "To read", "watching": "Reading", "watched": "Read"}}


def kind_label(source: str | None) -> str:
    return KINDS.get(source or "", KINDS["web"])[0]


def kind_icon(source: str | None) -> str:
    return KINDS.get(source or "", KINDS["web"])[1]


def watch_label(state: str | None, source: str | None) -> str:
    words = WATCH_WORDS["youtube" if source == "youtube" else "other"]
    return words.get(state or "to_watch", words["to_watch"])


def reading_time(words: int | None) -> str:
    """'12 min read' at about 230 words a minute."""
    return f"{max(1, round(words / 230))} min read" if words else ""


def novelty_pct(raw: str | None) -> int | None:
    """'% new to you' from an item's stored novelty JSON (for library and queue cards)."""
    try:
        return (json.loads(raw) or {}).get("pct_new") if raw else None
    except ValueError:
        return None


templates.env.filters.update(kind_label=kind_label, kind_icon=kind_icon, reading_time=reading_time,
                             novelty_pct=novelty_pct)
templates.env.globals.update(watch_label=watch_label)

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
        c.execute("UPDATE items SET cards_status='failed', cards_error='Interrupted by a server restart' "
                  "WHERE cards_status='generating'")
        c.execute("UPDATE learning_paths SET status='failed', error='Interrupted by a server restart' "
                  "WHERE status='building'")
        c.execute("UPDATE items SET infographic_status='failed', infographic_error='Interrupted by a server restart' "
                  "WHERE infographic_status='generating'")
        c.execute("UPDATE items SET novelty_status='failed', novelty_error='Interrupted by a server restart' "
                  "WHERE novelty_status='computing'")
    n = wiki.backfill_index()
    if n:
        log.info("indexed %d saved items for search", n)
    # Weekly digest: checks hourly while the server runs.
    threading.Thread(target=learn.run_digest_scheduler, args=(_stop_scheduler,), daemon=True,
                     name="digest-scheduler").start()


_stop_scheduler = threading.Event()


@app.on_event("shutdown")
def _shutdown():
    _stop_scheduler.set()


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
    if uid and ctx.get("user"):
        # Navigation badges: flashcards due, and a new digest not yet opened.
        ctx.setdefault("cards_due", learn.card_counts(uid)["due"])
        last = learn.latest_digest(uid)
        ctx.setdefault("new_digest", last if last and not last["seen"] else None)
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
def library(request: Request, cat: str | None = None, q: str | None = None, watch: str | None = None,
            kind: str | None = None):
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
                          q=(q or "").strip() or None, uncategorized=(cat == "uncategorized"), watch=watch, kind=kind)
    return render(request, "library.html", user=user, tree=tree, items=items, open_id=open_id,
                  active=active, active_key=cat or "", q=q or "", watch=watch or "", kind=kind or "",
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
    aid = ingest.arxiv_id(url)
    if aid:  # arXiv abstract or PDF link -> one paper, whichever link was pasted
        return _queue(request, background, user, ingest.canonical_arxiv_url(aid), "paper", None)

    try:
        final_url, ctype, body = ingest.fetch(url)
    except ingest.TooLarge as e:
        flash(request, str(e))
        return RedirectResponse("/", status_code=303)
    except Exception as e:
        flash(request, f"Couldn't open that page: {e}")
        return RedirectResponse("/", status_code=303)
    if ingest.is_pdf(ctype, body):
        return _queue(request, background, user, final_url, "paper", None)

    # Any other page: look for embedded/linked YouTube videos first; otherwise it's an article.
    html = ingest.decode_html(ctype, body)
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


UPLOADS = BASE.parent / "uploads"  # uploaded PDFs, named by content hash (git-ignored)


@app.post("/items/upload")
async def upload_pdf(request: Request, background: BackgroundTasks, file: UploadFile = File(...)):
    """Save a PDF from this computer as a paper."""
    user = current_user(request)
    data = await file.read(ingest.MAX_DOWNLOAD + 1)
    if len(data) > ingest.MAX_DOWNLOAD:
        flash(request, f"That PDF is larger than the {ingest.MAX_DOWNLOAD // 1048576} MB limit.")
        return RedirectResponse("/", status_code=303)
    if data[:5] != b"%PDF-":
        flash(request, "That file isn't a PDF.")
        return RedirectResponse("/", status_code=303)
    digest = hashlib.sha256(data).hexdigest()
    url = f"upload:{digest}"
    existing = db.find_item_by_url(user["id"], url)
    if existing:
        flash(request, "That PDF is already in your vault.")
        return RedirectResponse(f"/items/{existing['id']}", status_code=303)
    UPLOADS.mkdir(exist_ok=True)
    path = UPLOADS / f"{digest}.pdf"
    if not path.exists():
        path.write_bytes(data)
    name = re.sub(r"[_]+", " ", Path(file.filename or "Uploaded paper").stem).strip()[:200] or "Uploaded paper"
    item_id = db.create_item(user["id"], url, "paper", None)
    db.update_item(item_id, title=name, channel="Uploaded PDF", pdf_url=f"/files/{digest}.pdf")
    background.add_task(process_item, item_id)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.get("/files/{digest}.pdf")
def uploaded_file(request: Request, digest: str):
    """An uploaded PDF, only for the account that uploaded it."""
    user = current_user(request)
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise HTTPException(404)
    item = db.find_item_by_url(user["id"], f"upload:{digest}")
    path = UPLOADS / f"{digest}.pdf"
    if not item or not path.exists():
        raise HTTPException(404)
    safe = re.sub(r"[^\w .-]+", "", item.get("title") or "paper")[:80].strip() or "paper"
    return FileResponse(path, media_type="application/pdf", filename=f"{safe}.pdf",
                        content_disposition_type="inline")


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
    nov = novelty.recalc(user["id"], item_id) if item.get("novelty_status") == "ready" else novelty.load(item)
    return render(request, "item.html", user=user, item=item,
                  flash=request.session.pop("flash", None), cards=learn.cards_for_item(user["id"], item_id),
                  ig=infographic.load(item), palette=infographic.palette_for(item.get("category")),
                  path_pos=learn.path_positions(user["id"]).get(item_id),
                  nov=nov, units=novelty.units_for_item(user["id"], item_id) if nov else [])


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


@app.post("/items/{item_id}/watch")
def set_watch(request: Request, item_id: int, background: BackgroundTasks, status: str = Form(...),
              back: str = Form("")):
    user = current_user(request)
    if status not in learn.WATCH_STATES or not db.get_item(user["id"], item_id):
        raise HTTPException(400)
    if learn.set_watch(user["id"], item_id, status):
        # Just watched: make review cards so it sticks (only if it has none yet).
        item = db.get_item(user["id"], item_id)
        if item["status"] == "done" and not learn.cards_for_item(user["id"], item_id):
            db.update_item(item_id, cards_status="generating", cards_error=None)
            background.add_task(learn.generate_cards, user["id"], item_id)
    # Later items that overlap with this one are now more (or less) "known": rescore them (no AI).
    novelty.recalc_dependents(user["id"], item_id)
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else f"/items/{item_id}",
                            status_code=303)


@app.post("/items/{item_id}/novelty")
def recheck_novelty(request: Request, item_id: int, background: BackgroundTasks):
    """Compare this item again with what came before it in its topic."""
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item or item["status"] != "done":
        raise HTTPException(400)
    db.update_item(item_id, novelty_status="computing", novelty_error=None)
    background.add_task(novelty.ensure, user["id"], item_id)
    return RedirectResponse(f"/items/{item_id}#novelty", status_code=303)


@app.get("/api/items/{item_id}/novelty/status")
def novelty_status(request: Request, item_id: int):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item:
        raise HTTPException(404)
    return {"status": "computing" if item["novelty_status"] == "computing" else "done"}


@app.post("/units/{unit_id}/known")
def toggle_known(request: Request, unit_id: int, known: str = Form("1")):
    """'I already know this' (or undo): the scores update straight away, no AI needed."""
    user = current_user(request)
    item_id = novelty.set_user_known(user["id"], unit_id, known == "1")
    if not item_id:
        raise HTTPException(404)
    return RedirectResponse(f"/items/{item_id}#novelty", status_code=303)


@app.post("/items/{item_id}/infographic")
def make_infographic(request: Request, item_id: int, background: BackgroundTasks):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item or item["status"] != "done":
        raise HTTPException(400)
    db.update_item(item_id, infographic_status="generating", infographic_error=None)
    background.add_task(infographic.generate, user["id"], item_id)
    return RedirectResponse(f"/items/{item_id}#infographic", status_code=303)


@app.get("/items/{item_id}/infographic", response_class=HTMLResponse)
def infographic_page(request: Request, item_id: int):
    """The infographic on its own, full size, for downloading, printing or sharing."""
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item:
        raise HTTPException(404)
    ig = infographic.load(item)
    if not ig:
        return RedirectResponse(f"/items/{item_id}#infographic", status_code=303)
    return render(request, "infographic.html", user=user, item=item, ig=ig,
                  palette=infographic.palette_for(item.get("category")))


@app.get("/api/items/{item_id}/infographic/status")
def infographic_status(request: Request, item_id: int):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item:
        raise HTTPException(404)
    return {"status": "generating" if item["infographic_status"] == "generating" else "done"}


@app.post("/items/{item_id}/cards")
def make_cards(request: Request, item_id: int, background: BackgroundTasks):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item or item["status"] != "done":
        raise HTTPException(400)
    db.update_item(item_id, cards_status="generating", cards_error=None)
    background.add_task(learn.generate_cards, user["id"], item_id, True)
    return RedirectResponse(f"/items/{item_id}#cards", status_code=303)


@app.post("/cards/{card_id}/delete")
def remove_card(request: Request, card_id: int, back: str = Form("/review")):
    user = current_user(request)
    learn.delete_card(user["id"], card_id)
    return RedirectResponse(back if back.startswith("/") and not back.startswith("//") else "/review",
                            status_code=303)


@app.get("/queue", response_class=HTMLResponse)
def queue_page(request: Request):
    user = current_user(request)
    return render(request, "queue.html", user=user, q=learn.watch_queue(user["id"]))


@app.get("/review", response_class=HTMLResponse)
def review_page(request: Request):
    user = current_user(request)
    cards = learn.due_cards(user["id"], 1)
    card = cards[0] if cards else None
    return render(request, "review.html", user=user, card=card, counts=learn.card_counts(user["id"]),
                  previews=learn.rating_previews(card) if card else {}, ratings=learn.RATINGS)


@app.post("/review/{card_id}")
def review_submit(request: Request, card_id: int, rating: int = Form(...)):
    user = current_user(request)
    if rating not in learn.RATINGS:
        raise HTTPException(400)
    learn.review(user["id"], card_id, rating)
    return RedirectResponse("/review", status_code=303)


@app.get("/topics/{cat_id}/path", response_class=HTMLResponse)
def path_page(request: Request, cat_id: int):
    user = current_user(request)
    cat = db.get_category(user["id"], cat_id)
    if not cat:
        raise HTTPException(404)
    return render(request, "path.html", user=user, cat=cat, path=learn.path_view(user["id"], cat_id),
                  label=db.category_path(user["id"], cat_id),
                  n_items=len(db.items_in_topic(user["id"], cat_id)), llm_ready=llm.configured())


@app.post("/topics/{cat_id}/path/build")
def path_build(request: Request, cat_id: int, background: BackgroundTasks):
    user = current_user(request)
    if not db.get_category(user["id"], cat_id):
        raise HTTPException(404)
    learn._save_path(user["id"], cat_id, status="building", error=None)
    background.add_task(learn.build_path, user["id"], cat_id)
    return RedirectResponse(f"/topics/{cat_id}/path", status_code=303)


@app.get("/api/topics/{cat_id}/path/status")
def path_status(request: Request, cat_id: int):
    user = current_user(request)
    p = learn.get_path(user["id"], cat_id)
    return {"status": p["status"] if p else "none"}


@app.get("/api/items/{item_id}/cards/status")
def cards_status(request: Request, item_id: int):
    user = current_user(request)
    item = db.get_item(user["id"], item_id)
    if not item:
        raise HTTPException(404)
    return {"status": "done" if item["cards_status"] != "generating" else "generating"}


@app.get("/digest", response_class=HTMLResponse)
def digest_latest(request: Request):
    user = current_user(request)
    d = learn.latest_digest(user["id"])
    return _show_digest(request, user, d)


@app.get("/digest/{digest_id}", response_class=HTMLResponse)
def digest_one(request: Request, digest_id: int):
    user = current_user(request)
    d = learn.get_digest(user["id"], digest_id)
    if not d:
        raise HTTPException(404)
    return _show_digest(request, user, d)


def _show_digest(request: Request, user: dict, d: dict | None):
    if d and not d["seen"]:
        learn.mark_digest_seen(user["id"], d["id"])
        d["seen"] = 1
    return render(request, "digest.html", user=user, digest=d, new_digest=None,
                  html=learn.render_digest(user["id"], d) if d else "",
                  history=learn.list_digests(user["id"]), llm_ready=llm.configured(),
                  building=request.session.pop("digest_building", False))


@app.get("/api/digest/latest")
def digest_latest_id(request: Request):
    user = current_user(request)
    d = learn.latest_digest(user["id"])
    return {"id": d["id"] if d else 0}


@app.post("/digest/new")
def digest_new(request: Request, background: BackgroundTasks):
    user = current_user(request)
    if not llm.configured():
        raise HTTPException(400)

    def run():
        with learn._digest_lock:
            learn.build_digest(user["id"])
    background.add_task(run)
    request.session["digest_building"] = True
    return RedirectResponse("/digest", status_code=303)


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
                  know=novelty.topic_knowledge(user["id"], cat_id),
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
                         source={"youtube": "YouTube video", "paper": "Research paper"}.get(item["source"], "Article"),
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
        elif item["source"] == "paper":
            meta, transcript = read_paper(item)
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
        if item["source"] != "youtube" and transcript:
            meta["word_count"] = ingest.word_count(transcript)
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
                               content=content, kind=item["source"],
                               source=llm.SOURCE_LABELS.get(item["source"], "Web page"),
                               categories=llm.format_tree(db.category_tree(uid)))
        top_name, sub_name = result.pop("category"), result.pop("subcategory")
        found_title, found_authors = result.pop("detected_title", None), result.pop("detected_authors", None)
        if item["source"] == "paper" and not ingest.arxiv_id(item["url"]):
            # A PDF's own metadata rarely has a real title; the model reads it off the first page.
            if found_title:
                result["title"] = found_title
            if found_authors and not (meta.get("authors") or item.get("authors")):
                result["authors"] = found_authors
        if item.get("category_manual") and item.get("category_id"):
            category_id = item["category_id"]  # the user picked this by hand; keep it
        else:
            category_id = file_into_category(uid, top_name, sub_name)
        units = result.pop("knowledge_units", [])
        db.update_item(item_id, status="done", error=None, category_id=category_id, **result)
        novelty.save_units(uid, item_id, units, item.get("duration_seconds") or meta.get("duration_seconds"))
    except Exception as e:  # noqa: BLE001 - store any failure for the UI
        log.exception("processing item %s failed", item_id)
        db.update_item(item_id, status="failed", error=str(e)[:500])
        return
    after_item_done(item, category_id)


def read_paper(item: dict) -> tuple[dict, str]:
    """Metadata and full text for a paper: arXiv link, PDF link or uploaded PDF."""
    if item.get("transcript"):
        return {}, item["transcript"]  # already read; don't download again
    url = item["url"]
    aid = ingest.arxiv_id(url)
    if aid:
        meta = ingest.arxiv_metadata(aid)
        db.update_item(item["id"], **{k: v for k, v in meta.items() if v})
        quick_classify(item, meta)  # title + abstract are enough to file it right away
        _, _, data = ingest.fetch(meta["pdf_url"])
    elif url.startswith("upload:"):
        meta = {}
        path = UPLOADS / f"{url.removeprefix('upload:')}.pdf"
        if not path.exists():
            raise RuntimeError("The uploaded PDF file is missing from the uploads folder.")
        data = path.read_bytes()
    else:
        meta = {"pdf_url": url, "channel": (urlparse(url).hostname or "").removeprefix("www.") or None}
        _, _, data = ingest.fetch(url)
    text, pdf_meta = ingest.pdf_text(data)
    if not text.strip():
        raise RuntimeError("This PDF has no readable text (it may be scanned images, which would need OCR).")
    if not aid:
        title = pdf_meta.get("title")
        if title and len(title.split()) >= 3 and not re.search(r"\.(docx?|tex|pdf)$|^untitled", title, re.I):
            meta["title"] = title
        if pdf_meta.get("authors"):
            meta["authors"] = pdf_meta["authors"]
        meta["description"] = " ".join(text[:1500].split())  # first page: title, authors, abstract
        quick_classify(item, {"title": meta.get("title") or item.get("title"), "description": meta["description"],
                              "channel": meta.get("channel") or item.get("channel")})
    return meta, text


def after_item_done(item: dict, category_id: int | None) -> None:
    """Infographic for the item, then keep the knowledge base in step (search index + topic page)."""
    uid = item["user_id"]
    try:
        # Only when it has none: re-summarizing doesn't silently replace an infographic you've seen.
        if not db.get_item(uid, item["id"]).get("infographic"):
            infographic.generate(uid, item["id"])
    except Exception:  # noqa: BLE001 - never let the infographic block the rest
        log.exception("infographic after item %s failed", item["id"])
    # How much of this is new compared with what you saved before (incremental learning).
    novelty.ensure(uid, item["id"])
    try:
        wiki.index_item(uid, item["id"])
        old = item.get("category_id")  # as it was when processing started (may be the quick guess)
        db.mark_topics_stale(uid, [old, category_id])
        if category_id:
            wiki.build_topic_page(uid, category_id)  # rewrite this topic's page to include the new source
    except Exception:  # noqa: BLE001 - the item itself is fine; the wiki can be rebuilt by hand
        log.exception("updating the wiki after item %s failed", item["id"])
