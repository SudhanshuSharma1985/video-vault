"""Infographics: content validation (no invented numbers), generation, pages."""
import json

from app import db, infographic
from app.main import after_item_done

from conftest import make_item

SOURCE = "10,000 users send 5 requests a day: 50,000 requests/day. Uptime 99.9%. Small models are 200x cheaper."


def base(**over):
    raw = {"headline": "Headline here", "big_idea": "Idea",
           "sections": [{"icon": "🛡️", "title": f"T{i}", "text": "x"} for i in range(4)],
           "stats": [], "flow": None, "compare": None, "takeaways": ["a", "b", "c", "d"]}
    raw.update(over)
    return raw


def test_stats_keep_only_numbers_from_the_source():
    out = infographic.clean(base(stats=[
        {"value": "50,000", "label": "requests per day"},       # in source (as 50,000)
        {"value": "99.9%", "label": "uptime"},                  # in source
        {"value": "200x", "label": "cheaper"},                  # in source
        {"value": "43 min", "label": "invented downtime"},      # NOT in source -> dropped
        {"value": "fast", "label": "no number at all"},         # no number -> dropped
        {"value": "10,000 → 50,000", "label": "users to requests"},  # both numbers in source
        {"value": "12,345", "label": "fifth one"},             # dropped (invented) anyway
    ]), SOURCE)
    assert [s["value"] for s in out["stats"]] == ["50,000", "99.9%", "200x", "10,000 → 50,000"]


def test_sponsor_and_promo_content_is_dropped():
    out = infographic.clean(base(
        stats=[{"value": "200x", "label": "cheaper"}, {"value": "50,000", "label": "apps (sponsor)"}],
        sections=[{"icon": "🛡️", "title": "Guardrails", "text": "x"}, {"icon": "💸", "title": "Use promo code VAULT", "text": "x"},
                  {"icon": "⚡", "title": "Cache", "text": "x"}, {"icon": "🔁", "title": "Fallback", "text": "Sponsored by Acme"},
                  {"icon": "📈", "title": "Observe", "text": "x"}],
        takeaways=["Cap tokens", "Get 20% discount with my link", "Cache FAQs", "Monitor"]), SOURCE)
    assert [s["label"] for s in out["stats"]] == ["cheaper"]
    assert [s["title"] for s in out["sections"]] == ["Guardrails", "Cache", "Observe"]
    assert out["takeaways"] == ["Cap tokens", "Cache FAQs", "Monitor"]


def test_sponsor_segments_are_removed_before_the_model_sees_them(user, model):
    """Real case: an Odoo ad. The summary labels it; nothing from it may reach the infographic."""
    iid = make_item(user, "Board of AI advisors", key_points=["4 advisors debate in 3 rounds",
                                                              "Odoo has 70+ integrated apps"],
                    mentions=[{"name": "Odoo", "kind": "company", "note": "Business suite, sponsor of the video."},
                              {"name": "Apify", "kind": "tool", "note": "Scrapes public content."}],
                    sections=[{"title": "Odoo Sponsorship", "start_seconds": 26, "summary": "Promotion of Odoo, 580 rupees/user."},
                              {"title": "Building the board", "start_seconds": 90, "summary": "4 advisors."}])
    clean_item, sponsors = infographic.without_ads(db.get_item(user, iid))
    assert sponsors == ("Odoo",)
    assert [m["name"] for m in clean_item["mentions"]] == ["Apify"]
    assert [s["title"] for s in clean_item["sections"]] == ["Building the board"]
    assert clean_item["key_points"] == ["4 advisors debate in 3 rounds"]
    # Even if the model still mentions it, it's dropped, and its numbers no longer validate.
    out = infographic.clean(base(stats=[{"value": "70+", "label": "Odoo integrated apps"},
                                        {"value": "580", "label": "rupees per user"}]),
                            infographic.source_text(clean_item), sponsors)
    assert out["stats"] == []
    infographic.generate(user, iid)
    prompt = next(c["prompt"] for c in model.calls if "infographics" in c["system"])
    assert "Odoo" not in prompt and "580" not in prompt


def test_long_stat_values_are_dropped_never_cut():
    out = infographic.clean(base(stats=[{"value": "10,000 users → 50,000 requests", "label": "scale"}]), SOURCE)
    assert out["stats"] == []


def test_requires_headline_and_three_ideas():
    assert infographic.clean(base(headline=""), SOURCE) is None
    assert infographic.clean(base(sections=[{"icon": "x", "title": "a", "text": "b"}] * 2), SOURCE) is None
    assert infographic.clean("not a dict", SOURCE) is None


def test_flow_and_compare_need_enough_content():
    two_steps = {"title": "t", "steps": [{"label": "a"}, {"label": "b"}]}
    assert infographic.clean(base(flow=two_steps), SOURCE)["flow"] is None
    flow = {"title": "t", "steps": [{"label": f"s{i}", "detail": "d"} for i in range(8)]}
    assert len(infographic.clean(base(flow=flow), SOURCE)["flow"]["steps"]) == 6  # capped
    one_sided = {"title": "t", "left": {"label": "A", "points": ["x", "y"]}, "right": {"label": "B", "points": ["z"]}}
    assert infographic.clean(base(compare=one_sided), SOURCE)["compare"] is None
    ok = {"title": "t", "left": {"label": "A", "points": ["x", "y"]}, "right": {"label": "B", "points": ["z", "w"]}}
    assert infographic.clean(base(compare=ok), SOURCE)["compare"]["right"]["label"] == "B"


def test_trims_long_text_and_bad_icons():
    out = infographic.clean(base(headline="word " * 40, sections=[
        {"icon": "<script>", "title": "a", "text": "b"}, {"icon": "🚀", "title": "a", "text": "b"},
        {"icon": "", "title": "a", "text": "b"}]), SOURCE)
    assert len(out["headline"]) <= 80 and out["headline"].endswith("…")
    assert [s["icon"] for s in out["sections"]] == ["◆", "🚀", "◆"]
    assert len(out["takeaways"]) == 3


def test_palette_is_stable_per_top_level_topic():
    p = infographic.palette_for("AI System Design › Caching")
    assert p == infographic.palette_for("AI System Design › Agents") == infographic.palette_for("ai system design")
    assert p in infographic.PALETTES


def test_generate_stores_validated_content(user, model):
    iid = make_item(user, "Talk", key_points=["10,000 users send 5 requests: 50,000 requests/day"])
    assert infographic.generate(user, iid)
    item = db.get_item(user, iid)
    data = json.loads(item["infographic"])
    assert item["infographic_status"] == "ready"
    assert [s["value"] for s in data["stats"]] == ["50,000"]  # "7 days" was invented and dropped
    assert data["flow"]["steps"][0]["label"] == "Gateway"


def test_generate_failure_is_recorded(user, model):
    def boom(prompt):
        raise RuntimeError("model down")
    model.replies["infographics"] = boom
    iid = make_item(user, "Talk")
    assert not infographic.generate(user, iid)
    item = db.get_item(user, iid)
    assert item["infographic_status"] == "failed" and "model down" in item["infographic_error"]


def test_made_automatically_after_summary_but_not_replaced(user, model, monkeypatch):
    monkeypatch.setattr("app.wiki.build_topic_page", lambda uid, cid: None)
    iid = make_item(user, "Talk")
    after_item_done(db.get_item(user, iid), None)
    first = db.get_item(user, iid)["infographic"]
    assert first
    calls = sum(1 for c in model.calls if "infographics" in c["system"])
    after_item_done(db.get_item(user, iid), None)  # e.g. re-summarize: keep the existing one
    assert sum(1 for c in model.calls if "infographics" in c["system"]) == calls


def test_pages_show_and_remake_infographic(client):
    iid = make_item(client.uid, "Caching talk", "AI System Design",
                    key_points=["50,000 requests/day"])
    page = client.get(f"/items/{iid}").text
    assert "Make infographic" in page and 'class="ig ' not in page
    client.post(f"/items/{iid}/infographic")  # background task runs in the test client
    page = client.get(f"/items/{iid}").text
    assert 'class="ig ig-' in page and "Production LLM systems" in page and "Remake" in page
    full = client.get(f"/items/{iid}/infographic")
    assert full.status_code == 200 and "Download PNG" in full.text and "made up number" not in full.text


def test_full_page_redirects_when_missing_and_is_private(client):
    iid = make_item(client.uid, "Talk")
    r = client.get(f"/items/{iid}/infographic", follow_redirects=False)
    assert r.status_code == 303
    client.post("/logout")
    client.post("/register", data={"name": "B", "email": "b@example.com", "password": "password123",
                                   "confirm": "password123"})
    assert client.get(f"/items/{iid}/infographic").status_code == 404
    assert client.post(f"/items/{iid}/infographic").status_code == 400
