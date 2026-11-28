import json
import os
import sqlite3
from contextlib import contextmanager

# Starting top-level topics. The LLM adds sub-topics (and new top-level topics) as videos come in.
DEFAULT_CATEGORIES = [
    "AI System Design",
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
    source TEXT NOT NULL,              -- 'youtube' (video), 'web' (article) or 'paper' (arXiv / PDF)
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
        def cols(table):
            return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}

        if "password_hash" not in cols("users"):
            c.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(lower(email))")
        # Sub-categories: a category with a parent_id is a sub-topic of that parent.
        if "parent_id" not in cols("categories"):
            c.execute("ALTER TABLE categories ADD COLUMN parent_id INTEGER "
                      "REFERENCES categories(id) ON DELETE CASCADE")
            # One-time rename of the old default to the broader name.
            c.execute("""UPDATE categories SET name='AI System Design' WHERE name='System Design'
                         AND NOT EXISTS (SELECT 1 FROM categories c2 WHERE c2.user_id=categories.user_id
                                         AND c2.name='AI System Design')""")
        # Remember when the user picked a category by hand, so re-summarizing doesn't override it.
        if "category_manual" not in cols("items"):
            c.execute("ALTER TABLE items ADD COLUMN category_manual INTEGER NOT NULL DEFAULT 0")
        c.executescript(WIKI_SCHEMA)
        # Learning features: watch status, flashcards, learning paths, digests.
        if "watch_status" not in cols("items"):
            c.execute("ALTER TABLE items ADD COLUMN watch_status TEXT NOT NULL DEFAULT 'to_watch'")
            c.execute("ALTER TABLE items ADD COLUMN watched_at TEXT")
        if "cards_status" not in cols("items"):
            c.execute("ALTER TABLE items ADD COLUMN cards_status TEXT NOT NULL DEFAULT 'none'")
            c.execute("ALTER TABLE items ADD COLUMN cards_error TEXT")
        if "infographic" not in cols("items"):
            # AI-extracted infographic content (JSON); drawn by the app's template.
            c.execute("ALTER TABLE items ADD COLUMN infographic TEXT")
            c.execute("ALTER TABLE items ADD COLUMN infographic_status TEXT NOT NULL DEFAULT 'none'")
            c.execute("ALTER TABLE items ADD COLUMN infographic_error TEXT")
        if "authors" not in cols("items"):
            # Articles and papers: who wrote it, how long it is, where the PDF lives.
            c.execute("ALTER TABLE items ADD COLUMN authors TEXT")
            c.execute("ALTER TABLE items ADD COLUMN word_count INTEGER")
            c.execute("ALTER TABLE items ADD COLUMN pdf_url TEXT")
        if "novelty" not in cols("items"):
            # Incremental learning: how much of this item is new compared with what came before.
            c.execute("ALTER TABLE items ADD COLUMN novelty TEXT")
            c.execute("ALTER TABLE items ADD COLUMN novelty_status TEXT NOT NULL DEFAULT 'none'")
            c.execute("ALTER TABLE items ADD COLUMN novelty_error TEXT")
        c.executescript(NOVELTY_SCHEMA)
        if "created_at" not in cols("categories"):
            c.execute("ALTER TABLE categories ADD COLUMN created_at TEXT")  # NULL = existed before tracking
        c.executescript(LEARN_SCHEMA)


NOVELTY_SCHEMA = """
-- Small, self-contained ideas an item teaches; compared across items to measure what's new.
CREATE TABLE IF NOT EXISTS knowledge_units (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    concept TEXT,
    statement TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 2,      -- 1 detail, 2 useful, 3 core idea
    start_seconds INTEGER,
    label TEXT,                                 -- new | builds_on | known | contradicts (vs. earlier items)
    match_unit_id INTEGER REFERENCES knowledge_units(id) ON DELETE SET NULL,
    note TEXT,
    user_known INTEGER NOT NULL DEFAULT 0,      -- "I already know this" (learned outside the app)
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_units_item ON knowledge_units(user_id, item_id);
"""

LEARN_SCHEMA = """
-- Spaced-repetition flashcards made from an item's key points (SM-2 scheduling).
CREATE TABLE IF NOT EXISTS flashcards (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    start_seconds INTEGER,                  -- where in the video this is explained
    ease REAL NOT NULL DEFAULT 2.5,
    interval_days REAL NOT NULL DEFAULT 0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    due TEXT NOT NULL,                      -- UTC 'YYYY-MM-DD HH:MM:SS'
    last_reviewed TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_cards_due ON flashcards(user_id, due);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card_id INTEGER NOT NULL REFERENCES flashcards(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL,                -- 0 again, 1 hard, 2 good, 3 easy
    reviewed_at TEXT DEFAULT CURRENT_TIMESTAMP
);
-- An AI-ordered path through a topic's items, from basics to advanced.
CREATE TABLE IF NOT EXISTS learning_paths (
    category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    intro TEXT,
    steps TEXT DEFAULT '[]',                -- [{item_id, level, why, learn}]
    gaps TEXT,
    item_ids TEXT DEFAULT '[]',             -- the items the path was built from (to detect changes)
    status TEXT NOT NULL DEFAULT 'none',    -- none | building | ready | failed
    error TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS digests (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    content TEXT,                           -- markdown with [S1] references to items
    sources TEXT DEFAULT '[]',              -- item ids, S1 = first
    stats TEXT DEFAULT '{}',
    seen INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


WIKI_SCHEMA = """
-- One LLM-written page per topic that combines all of the topic's sources.
CREATE TABLE IF NOT EXISTS topic_pages (
    category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT,                     -- markdown with [S1 12:34] citations and [[Topic]] links
    sources TEXT DEFAULT '[]',        -- item ids in citation order (S1 = first)
    status TEXT NOT NULL DEFAULT 'none',   -- none | building | ready | failed
    error TEXT,
    stale INTEGER NOT NULL DEFAULT 0,      -- sources changed since the page was written
    updated_at TEXT
);
-- Full-text search index over transcripts, summaries and topic pages (for "Ask my library").
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
    text, item_id UNINDEXED, category_id UNINDEXED, user_id UNINDEXED,
    start_seconds UNINDEXED, kind UNINDEXED, tokenize='porter unicode61'
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    answer TEXT,
    refs TEXT DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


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
    """Flat list of every category and sub-category, with the items filed directly in each."""
    with connect() as c:
        rows = c.execute(
            """SELECT cat.id, cat.name, cat.parent_id,
                      (SELECT COUNT(*) FROM items i WHERE i.category_id = cat.id) AS count
               FROM categories cat WHERE cat.user_id=? ORDER BY cat.id""",
            (uid,),
        ).fetchall()
        return [dict(r) for r in rows]


def category_tree(uid: int) -> list[dict]:
    """Top-level categories, each with `children` and a `total` that includes its sub-categories.

    Defaults keep their original order; categories the LLM added later follow, busiest first.
    Sub-categories are sorted by size, then name.
    """
    flat = list_categories(uid)
    tops = [dict(c, children=[]) for c in flat if not c["parent_id"]]
    by_id = {c["id"]: c for c in tops}
    for c in flat:
        if c["parent_id"] in by_id:
            by_id[c["parent_id"]]["children"].append(dict(c, total=c["count"]))
    for t in tops:
        t["children"].sort(key=lambda s: (-s["total"], s["name"].lower()))
        t["total"] = t["count"] + sum(s["total"] for s in t["children"])
    defaults = {n.lower(): i for i, n in enumerate(DEFAULT_CATEGORIES)}
    tops.sort(key=lambda t: (0, defaults[t["name"].lower()], 0) if t["name"].lower() in defaults
              else (1, -t["total"], t["id"]))
    return tops


def get_category(uid: int, cat_id: int):
    with connect() as c:
        r = c.execute("SELECT id, name, parent_id FROM categories WHERE id=? AND user_id=?",
                      (cat_id, uid)).fetchone()
        return dict(r) if r else None


def _find_category(c, uid: int, name: str):
    return c.execute("SELECT id, name, parent_id FROM categories WHERE user_id=? AND lower(name)=lower(?)",
                     (uid, name)).fetchone()


def ensure_category(uid: int, name: str, parent_id: int | None = None) -> int:
    """Return the id of the category called `name` (any capitalisation), creating it if needed.

    Names are unique per user, so an existing category with that name is reused wherever it sits.
    """
    name = " ".join(name.split())[:60]
    with connect() as c:
        r = _find_category(c, uid, name)
        if r:
            return r["id"]
        c.execute("INSERT OR IGNORE INTO categories (user_id, name, parent_id, created_at) "
                  "VALUES (?, ?, ?, CURRENT_TIMESTAMP)", (uid, name, parent_id))
        return _find_category(c, uid, name)["id"]


def category_path(uid: int, cat_id: int | None) -> str | None:
    """'Parent › Child' for a sub-category, just the name for a top-level one."""
    if not cat_id:
        return None
    cat = get_category(uid, cat_id)
    if not cat:
        return None
    parent = get_category(uid, cat["parent_id"]) if cat["parent_id"] else None
    return f"{parent['name']} › {cat['name']}" if parent else cat["name"]


# ---------- items ----------

# SQL for an item's category label: "Parent › Child" for sub-categories, else the name.
CATEGORY_LABEL = "CASE WHEN par.name IS NOT NULL THEN par.name || ' › ' || cat.name ELSE cat.name END"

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
            f"""SELECT i.*, {CATEGORY_LABEL} AS category FROM items i
               LEFT JOIN categories cat ON cat.id = i.category_id
               LEFT JOIN categories par ON par.id = cat.parent_id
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
               uncategorized: bool = False, watch: str | None = None, kind: str | None = None) -> list[dict]:
    sql = f"""SELECT i.id, i.url, i.source, i.title, i.channel, i.thumbnail, i.brief, i.tags,
                    i.status, i.error, i.duration_seconds, i.created_at, i.watch_status, i.word_count, i.authors,
                    i.novelty,
                    {CATEGORY_LABEL} AS category,
                    '[]' AS key_points, '[]' AS sections, '[]' AS mentions
             FROM items i LEFT JOIN categories cat ON cat.id = i.category_id
             LEFT JOIN categories par ON par.id = cat.parent_id
             WHERE i.user_id=?"""
    args: list = [uid]
    if category_id:
        # A top-level category also shows everything in its sub-categories.
        sql += " AND (i.category_id=? OR cat.parent_id=?)"
        args += [category_id, category_id]
    elif uncategorized:
        sql += " AND i.category_id IS NULL"
    if watch in ("to_watch", "watching", "watched"):
        sql += " AND i.watch_status=?"
        args.append(watch)
    if kind in ("youtube", "web", "paper"):
        sql += " AND i.source=?"
        args.append(kind)
    if q:
        like = f"%{q}%"
        sql += """ AND (i.title LIKE ? OR i.channel LIKE ? OR i.brief LIKE ? OR i.tags LIKE ?
                        OR i.key_points LIKE ? OR i.notes LIKE ? OR i.mentions LIKE ?)"""
        args += [like] * 7
    sql += " ORDER BY i.created_at DESC, i.id DESC"
    with connect() as c:
        return [row_to_item(r) for r in c.execute(sql, args).fetchall()]


def items_in_topic(uid: int, cat_id: int, limit: int = 60) -> list[dict]:
    """Summarized items in a topic (including its sub-topics), oldest first, with full summaries."""
    with connect() as c:
        rows = c.execute(
            f"""SELECT i.*, {CATEGORY_LABEL} AS category FROM items i
                JOIN categories cat ON cat.id = i.category_id
                LEFT JOIN categories par ON par.id = cat.parent_id
                WHERE i.user_id=? AND (i.category_id=? OR cat.parent_id=?) AND i.status='done'
                ORDER BY i.created_at DESC, i.id DESC LIMIT ?""",
            (uid, cat_id, cat_id, limit),
        ).fetchall()
        return [row_to_item(r) for r in reversed(rows)]


def all_done_items(uid: int) -> list[dict]:
    with connect() as c:
        rows = c.execute(
            f"""SELECT i.*, {CATEGORY_LABEL} AS category FROM items i
                LEFT JOIN categories cat ON cat.id = i.category_id
                LEFT JOIN categories par ON par.id = cat.parent_id
                WHERE i.user_id=? AND i.status='done' ORDER BY i.created_at, i.id""", (uid,)).fetchall()
        return [row_to_item(r) for r in rows]


# ---------- topic pages ----------

def get_topic_page(uid: int, cat_id: int):
    with connect() as c:
        r = c.execute("SELECT * FROM topic_pages WHERE category_id=? AND user_id=?", (cat_id, uid)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["sources"] = json.loads(d.get("sources") or "[]")
        return d


def save_topic_page(uid: int, cat_id: int, **fields) -> None:
    if "sources" in fields and not isinstance(fields["sources"], str):
        fields["sources"] = json.dumps(fields["sources"])
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO topic_pages (category_id, user_id) VALUES (?, ?)", (cat_id, uid))
        if fields:
            cols = ", ".join(f"{k}=?" for k in fields)
            c.execute(f"UPDATE topic_pages SET {cols} WHERE category_id=?", (*fields.values(), cat_id))


def mark_topics_stale(uid: int, cat_ids) -> None:
    """Flag these topics' pages (and their parent topics' pages) as out of date."""
    ids = {i for i in cat_ids if i}
    if not ids:
        return
    with connect() as c:
        for cid in list(ids):
            r = c.execute("SELECT parent_id FROM categories WHERE id=? AND user_id=?", (cid, uid)).fetchone()
            if r and r["parent_id"]:
                ids.add(r["parent_id"])
        c.executemany("UPDATE topic_pages SET stale=1 WHERE category_id=? AND user_id=? AND status='ready'",
                      [(i, uid) for i in ids])


def list_topic_pages(uid: int) -> dict[int, dict]:
    with connect() as c:
        return {r["category_id"]: dict(r) for r in c.execute(
            "SELECT category_id, status, stale, updated_at, error FROM topic_pages WHERE user_id=?", (uid,))}


# ---------- search index ----------

def replace_chunks(uid: int, *, item_id: int | None = None, category_id: int | None = None,
                   chunks: list[tuple[str, int | None, str]]) -> None:
    """Replace the indexed text of one item or one topic page. chunks = [(text, start_seconds, kind)]."""
    with connect() as c:
        if item_id is not None:
            c.execute("DELETE FROM chunks WHERE item_id=? AND user_id=?", (item_id, uid))
        else:
            c.execute("DELETE FROM chunks WHERE category_id=? AND user_id=? AND kind='topic'", (category_id, uid))
        c.executemany(
            "INSERT INTO chunks (text, item_id, category_id, user_id, start_seconds, kind) VALUES (?, ?, ?, ?, ?, ?)",
            [(t, item_id, category_id, uid, s, k) for t, s, k in chunks],
        )


def delete_item_chunks(uid: int, item_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM chunks WHERE item_id=? AND user_id=?", (item_id, uid))


def unindexed_done_items(uid: int | None = None) -> list[tuple[int, int]]:
    with connect() as c:
        sql = """SELECT i.id, i.user_id FROM items i WHERE i.status='done'
                 AND NOT EXISTS (SELECT 1 FROM chunks ch WHERE ch.item_id = i.id)"""
        return [(r[0], r[1]) for r in c.execute(sql)]


def search_chunks(uid: int, fts_query: str, limit: int = 40) -> list[dict]:
    with connect() as c:
        rows = c.execute(
            """SELECT text, item_id, category_id, start_seconds, kind, bm25(chunks) AS score
               FROM chunks WHERE chunks MATCH ? AND user_id = ? ORDER BY score LIMIT ?""",
            (fts_query, uid, limit),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------- questions ----------

def save_question(uid: int, question: str, answer: str, refs: list) -> int:
    with connect() as c:
        return c.execute("INSERT INTO questions (user_id, question, answer, refs) VALUES (?, ?, ?, ?)",
                         (uid, question, answer, json.dumps(refs))).lastrowid


def list_questions(uid: int, limit: int = 30) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM questions WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))
        out = []
        for r in rows:
            d = dict(r)
            d["refs"] = json.loads(d.get("refs") or "[]")
            out.append(d)
        return out


def delete_question(uid: int, qid: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM questions WHERE id=? AND user_id=?", (qid, uid))


def count_uncategorized(uid: int) -> int:
    with connect() as c:
        return c.execute(
            "SELECT COUNT(*) FROM items WHERE user_id=? AND category_id IS NULL", (uid,)
        ).fetchone()[0]


def total_items(uid: int) -> int:
    with connect() as c:
        return c.execute("SELECT COUNT(*) FROM items WHERE user_id=?", (uid,)).fetchone()[0]
