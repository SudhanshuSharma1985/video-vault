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

from . import db, ingest, llm  # noqa: E402  (needs env loaded first)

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
    if uid and "categories" not in ctx:
        ctx["categories"] = db.list_categories(uid)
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
    cats = db.list_categories(user["id"])
    active = None
    if cat and cat != "uncategorized":
        active = next((c for c in cats if str(c["id"]) == cat), None)
    items = db.list_items(user["id"], category_id=active["id"] if active else None,
                          q=(q or "").strip() or None, uncategorized=(cat == "uncategorized"))
    return render(request, "library.html", user=user, categories=cats, items=items,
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
def set_category(request: Request, item_id: int, category_id: int = Form(...)):
    user = current_user(request)
    if not db.get_item(user["id"], item_id):
        raise HTTPException(404)
    if not any(c["id"] == category_id for c in db.list_categories(user["id"])):
        raise HTTPException(400)
    db.update_item(item_id, category_id=category_id)
    return RedirectResponse(f"/items/{item_id}", status_code=303)


@app.post("/items/{item_id}/notes")
def set_notes(request: Request, item_id: int, notes: str = Form("")):
    user = current_user(request)
    if not db.get_item(user["id"], item_id):
        raise HTTPException(404)
    db.update_item(item_id, notes=notes)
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
    db.delete_item(user["id"], item_id)
    flash(request, "Deleted.")
    return RedirectResponse("/", status_code=303)


@app.post("/categories")
def new_category(request: Request, name: str = Form(...)):
    user = current_user(request)
    name = name.strip()[:60]
    if name:
        db.add_category(user["id"], name)
    return RedirectResponse(request.headers.get("referer") or "/", status_code=303)


# ---------------- background worker ----------------

def process_item(item_id: int):
    item = db.get_item_any(item_id)
    if not item:
        return
    db.update_item(item_id, status="processing", error=None)
    try:
        if item["source"] == "youtube":
            meta = ingest.youtube_metadata(item["video_id"])
            transcript = ingest.youtube_transcript(item["video_id"])
            content = transcript or ""
            if not content:
                content = "(No captions available - summarize from the description only.)\n" + (meta["description"] or "")
        else:
            final_url, html = ingest.fetch_page(item["url"])
            meta = ingest.page_metadata_and_text(final_url, html)
            transcript = meta.pop("text")
            content = transcript
        db.update_item(item_id, transcript=transcript, **meta)

        if not content.strip():
            raise RuntimeError("Found no transcript or text to summarize.")
        if not llm.configured():
            raise RuntimeError("Metadata saved. Add OPENROUTER_API_KEY to .env, then press Retry to summarize.")

        cats = db.list_categories(item["user_id"])
        result = llm.summarize(title=meta.get("title"), channel=meta.get("channel"),
                               description=meta.get("description"), content=content,
                               source="YouTube video transcript" if item["source"] == "youtube" else "Web page",
                               categories=[c["name"] for c in cats])
        cat = db.category_by_name(item["user_id"], result.pop("category")) or \
            db.category_by_name(item["user_id"], "General")
        # Keep a category the user picked by hand on retries.
        keep_cat = item.get("category_id")
        db.update_item(item_id, status="done", error=None,
                       category_id=keep_cat or (cat["id"] if cat else None), **result)
    except Exception as e:  # noqa: BLE001 - store any failure for the UI
        log.exception("processing item %s failed", item_id)
        db.update_item(item_id, status="failed", error=str(e)[:500])
