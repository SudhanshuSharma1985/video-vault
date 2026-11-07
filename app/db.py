import json
import os
import sqlite3
from contextlib import contextmanager

DEFAULT_CATEGORIES = [
    "System Design",
    "Inference Engineering",
    "LLM Breakthroughs",
    "SLM Pre-training",
    "Fine-tuning",
    "Reinforcement Learning",
    "Podcasts",
    "Finance",
    "Books",
    "General",
]

JSON_FIELDS = ("tags", "key_points", "sections", "mentions")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    google_sub TEXT UNIQUE NOT NULL,
    email TEXT NOT NULL,
    name TEXT,
    picture TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE(user_id, name)
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    source TEXT NOT NULL,              -- 'youtube' or 'web'
    video_id TEXT,
    title TEXT,
    channel TEXT,
    channel_url TEXT,
    thumbnail TEXT,
    description TEXT,
    published TEXT,
    duration_seconds INTEGER,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    tags TEXT DEFAULT '[]',
    brief TEXT,
    key_points TEXT DEFAULT '[]',
    sections TEXT DEFAULT '[]',
    mentions TEXT DEFAULT '[]',
    notes TEXT DEFAULT '',
    transcript TEXT,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | processing | done | failed
    error TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, url)
);
CREATE INDEX IF NOT EXISTS idx_items_user ON items(user_id, created_at);
"""


PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def db_path() -> str:
    p = os.getenv("DATABASE_PATH", "vault.db")
    return p if os.path.isabs(p) else os.path.join(PROJECT_DIR, p)


@contextmanager
def connect():
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "password_hash" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(lower(email))")


def row_to_item(row) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    for f in JSON_FIELDS:
        try:
            d[f] = json.loads(d.get(f) or "[]")
        except json.JSONDecodeError:
            d[f] = []
    return d


# ---------- users & categories ----------

def _seed_categories(c, uid: int) -> None:
    for name_ in DEFAULT_CATEGORIES:
        c.execute("INSERT OR IGNORE INTO categories (user_id, name) VALUES (?, ?)", (uid, name_))


def get_user_by_email(email: str):
    with connect() as c:
        r = c.execute("SELECT * FROM users WHERE lower(email)=lower(?)", (email,)).fetchone()
        return dict(r) if r else None


def register_user(email: str, name: str, password_hash: str) -> int | None:
    """Create an account with any email. Returns None if that email is already registered.

    If an account without a password is left over from the old single-password login,
    the first person to register takes it over (with their own email), so the items
    saved before registration existed are kept.
    """
    with connect() as c:
        if c.execute("SELECT 1 FROM users WHERE lower(email)=lower(?) AND password_hash IS NOT NULL",
                     (email,)).fetchone():
            return None
        legacy = c.execute("SELECT id FROM users WHERE password_hash IS NULL ORDER BY id LIMIT 1").fetchone()
        if legacy:
            uid = legacy["id"]
            c.execute("UPDATE users SET google_sub=?, email=?, name=?, password_hash=? WHERE id=?",
                      (f"local:{email.lower()}", email, name, password_hash, uid))
        else:
            uid = c.execute(
                "INSERT INTO users (google_sub, email, name, password_hash) VALUES (?, ?, ?, ?)",
                (f"local:{email.lower()}", email, name, password_hash),
            ).lastrowid
        _seed_categories(c, uid)
        return uid


def get_user(uid: int):
    with connect() as c:
        r = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return dict(r) if r else None


def list_categories(uid: int) -> list[dict]:
    with connect() as c:
        rows = c.execute(
            """SELECT cat.id, cat.name,
                      (SELECT COUNT(*) FROM items i WHERE i.category_id = cat.id) AS count
               FROM categories cat WHERE cat.user_id=? ORDER BY cat.id""",
            (uid,),
        ).fetchall()
        return [dict(r) for r in rows]


def add_category(uid: int, name: str) -> None:
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO categories (user_id, name) VALUES (?, ?)", (uid, name))


def category_by_name(uid: int, name: str):
    with connect() as c:
        r = c.execute(
            "SELECT id, name FROM categories WHERE user_id=? AND lower(name)=lower(?)", (uid, name)
        ).fetchone()
        return dict(r) if r else None


# ---------- items ----------

def find_item_by_url(uid: int, url: str):
    with connect() as c:
        return row_to_item(c.execute("SELECT * FROM items WHERE user_id=? AND url=?", (uid, url)).fetchone())


def create_item(uid: int, url: str, source: str, video_id: str | None) -> int:
    with connect() as c:
        cur = c.execute(
            "INSERT INTO items (user_id, url, source, video_id) VALUES (?, ?, ?, ?)",
            (uid, url, source, video_id),
        )
        return cur.lastrowid


def get_item(uid: int, item_id: int):
    with connect() as c:
        r = c.execute(
            """SELECT i.*, cat.name AS category FROM items i
               LEFT JOIN categories cat ON cat.id = i.category_id
               WHERE i.id=? AND i.user_id=?""",
            (item_id, uid),
        ).fetchone()
        return row_to_item(r)


def get_item_any(item_id: int):
    """Used by the background worker, which runs outside a request."""
    with connect() as c:
        return row_to_item(c.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone())


def update_item(item_id: int, **fields) -> None:
    if not fields:
        return
    for f in JSON_FIELDS:
        if f in fields and not isinstance(fields[f], str):
            fields[f] = json.dumps(fields[f], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields) + ", updated_at=CURRENT_TIMESTAMP"
    with connect() as c:
        c.execute(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))


def delete_item(uid: int, item_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM items WHERE id=? AND user_id=?", (item_id, uid))


def list_items(uid: int, category_id: int | None = None, q: str | None = None,
               uncategorized: bool = False) -> list[dict]:
    sql = """SELECT i.id, i.url, i.source, i.title, i.channel, i.thumbnail, i.brief, i.tags,
                    i.status, i.error, i.duration_seconds, i.created_at, cat.name AS category,
                    '[]' AS key_points, '[]' AS sections, '[]' AS mentions
             FROM items i LEFT JOIN categories cat ON cat.id = i.category_id
             WHERE i.user_id=?"""
    args: list = [uid]
    if category_id:
        sql += " AND i.category_id=?"
        args.append(category_id)
    elif uncategorized:
        sql += " AND i.category_id IS NULL"
    if q:
        like = f"%{q}%"
        sql += """ AND (i.title LIKE ? OR i.channel LIKE ? OR i.brief LIKE ? OR i.tags LIKE ?
                        OR i.key_points LIKE ? OR i.notes LIKE ? OR i.mentions LIKE ?)"""
        args += [like] * 7
    sql += " ORDER BY i.created_at DESC, i.id DESC"
    with connect() as c:
        return [row_to_item(r) for r in c.execute(sql, args).fetchall()]


def count_uncategorized(uid: int) -> int:
    with connect() as c:
        return c.execute(
            "SELECT COUNT(*) FROM items WHERE user_id=? AND category_id IS NULL", (uid,)
        ).fetchone()[0]


def total_items(uid: int) -> int:
    with connect() as c:
        return c.execute("SELECT COUNT(*) FROM items WHERE user_id=?", (uid,)).fetchone()[0]
