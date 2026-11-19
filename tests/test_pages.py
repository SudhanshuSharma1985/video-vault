"""End-to-end tests through the web app (FastAPI TestClient, fake model, throwaway database)."""
from app import db, learn

from conftest import make_item


def test_every_new_page_renders(client):
    iid = make_item(client.uid, "Caching talk", "AI System Design")
    cat = db.ensure_category(client.uid, "AI System Design")
    for url in ["/", "/?watch=to_watch", "/queue", "/review", "/digest", f"/items/{iid}",
                f"/topics/{cat}", f"/topics/{cat}/path", "/topics", "/ask"]:
        r = client.get(url)
        assert r.status_code == 200, url


def test_marking_watched_makes_flashcards_then_review_flow(client):
    iid = make_item(client.uid, "Caching talk")
    r = client.post(f"/items/{iid}/watch", data={"status": "watched", "back": "/queue"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/queue"
    # Background task ran: cards exist and are due.
    assert len(learn.cards_for_item(client.uid, iid)) == 2
    page = client.get("/review").text
    assert "Why use a semantic cache?" in page and "Show answer" in page
    assert '<span class="count">2</span>' in page  # nav badge
    card = learn.due_cards(client.uid, 1)[0]
    client.post(f"/review/{card['id']}", data={"rating": "2"})
    assert learn.card_counts(client.uid)["due"] == 1


def test_watch_rejects_bad_status_and_open_redirect(client):
    iid = make_item(client.uid, "Talk")
    assert client.post(f"/items/{iid}/watch", data={"status": "nope"}).status_code == 400
    r = client.post(f"/items/{iid}/watch", data={"status": "watching", "back": "//evil.example"},
                    follow_redirects=False)
    assert r.headers["location"] == f"/items/{iid}"


def test_library_watch_filter(client):
    make_item(client.uid, "Seen", watch="watched")
    make_item(client.uid, "Unseen")
    page = client.get("/?watch=watched").text
    assert "Seen" in page and "Unseen" not in page


def test_learning_path_page_flow(client):
    make_item(client.uid, "Advanced thing", "Topic")
    make_item(client.uid, "Basics first", "Topic")
    cat = db.ensure_category(client.uid, "Topic")
    client.post(f"/topics/{cat}/path/build")
    page = client.get(f"/topics/{cat}/path").text
    assert page.index("Basics first") < page.index("Advanced thing")
    assert "beginner" in page


def test_digest_new_and_seen_badge(client):
    make_item(client.uid, "Caching talk")
    # Writing one on request lands you on it, so it's read straight away.
    client.post("/digest/new")
    assert learn.latest_digest(client.uid)["seen"] == 1
    # A weekly one written in the background is unread until opened.
    learn.build_digest(client.uid)
    assert 'title="New digest"' in client.get("/queue").text  # unseen → dot in nav
    assert "Your weekly digest is ready" in client.get("/").text
    client.get("/digest")  # opening it marks it seen
    assert 'title="New digest"' not in client.get("/queue").text


def test_other_users_cannot_touch_my_cards_or_paths(client):
    iid = make_item(client.uid, "Mine")
    learn.generate_cards(client.uid, iid)
    card = learn.due_cards(client.uid, 1)[0]
    client.post("/logout")
    client.post("/register", data={"name": "B", "email": "b@example.com", "password": "password123",
                                   "confirm": "password123"})
    assert client.post(f"/items/{iid}/watch", data={"status": "watched"}).status_code == 400
    client.post(f"/review/{card['id']}", data={"rating": "3"})
    client.post(f"/cards/{card['id']}/delete")
    assert learn.cards_for_item(db.get_item_any(iid)["user_id"], iid)  # still there, untouched
