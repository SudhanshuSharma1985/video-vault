"""Turn a URL into metadata + text that the summarizer can read."""
import json
import re
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

YT_ID = r"[A-Za-z0-9_-]{11}"
YT_LINK_PATTERNS = [
    re.compile(rf"youtube(?:-nocookie)?\.com/(?:watch\?(?:[^\"'\s<>]*&)?v=|embed/|shorts/|live/|v/)({YT_ID})"),
    re.compile(rf"youtu\.be/({YT_ID})"),
]


def youtube_id(url: str) -> str | None:
    """Return the 11-char video id if `url` points at a single YouTube video."""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host == "youtu.be":
        vid = u.path.lstrip("/").split("/")[0]
    elif host in ("youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        if u.path == "/watch":
            vid = parse_qs(u.query).get("v", [""])[0]
        else:
            parts = u.path.strip("/").split("/")
            vid = parts[1] if len(parts) >= 2 and parts[0] in ("embed", "shorts", "live", "v") else ""
    else:
        return None
    return vid if re.fullmatch(YT_ID, vid or "") else None


def canonical_youtube_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


def normalize_url(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    return url


# ---------------- YouTube ----------------

def youtube_metadata(vid: str) -> dict:
    url = canonical_youtube_url(vid)
    meta = {"title": None, "channel": None, "channel_url": None,
            "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "description": None, "published": None, "duration_seconds": None}
    with httpx.Client(headers=UA, timeout=20, follow_redirects=True) as http:
        try:
            r = http.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"})
            if r.status_code == 200:
                o = r.json()
                meta.update(title=o.get("title"), channel=o.get("author_name"),
                            channel_url=o.get("author_url"))
        except (httpx.HTTPError, ValueError):
            pass
        # The watch page embeds description, duration and publish date as JSON.
        try:
            html = http.get(url, cookies={"CONSENT": "YES+1"}).text
            m = re.search(r"ytInitialPlayerResponse\s*=\s*(\{.+?\})\s*;\s*(?:var\s|</script>)", html, re.S)
            if m:
                pr = json.loads(m.group(1))
                vd = pr.get("videoDetails", {})
                mf = pr.get("microformat", {}).get("playerMicroformatRenderer", {})
                meta["title"] = meta["title"] or vd.get("title")
                meta["channel"] = meta["channel"] or vd.get("author")
                meta["description"] = vd.get("shortDescription")
                if vd.get("lengthSeconds"):
                    meta["duration_seconds"] = int(vd["lengthSeconds"])
                meta["published"] = (mf.get("publishDate") or mf.get("uploadDate") or "")[:10] or None
                # Hints for classification only (not stored): uploader's tags and YouTube's category.
                meta["_keywords"] = vd.get("keywords") or []
                meta["_yt_category"] = mf.get("category")
        except (httpx.HTTPError, ValueError):
            pass
    return meta


def youtube_titles(vids: list[str]) -> dict[str, dict]:
    """Quick title/channel lookup for many videos at once (used on the 'choose' page)."""
    from concurrent.futures import ThreadPoolExecutor

    def one(vid):
        try:
            r = httpx.get("https://www.youtube.com/oembed", headers=UA, timeout=10,
                          params={"url": canonical_youtube_url(vid), "format": "json"})
            if r.status_code == 200:
                o = r.json()
                return vid, {"title": o.get("title"), "channel": o.get("author_name")}
        except (httpx.HTTPError, ValueError):
            pass
        return vid, {"title": None, "channel": None}

    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(one, vids))


class YouTubeBlocked(RuntimeError):
    """YouTube is temporarily refusing transcript requests from this network."""


def youtube_transcript(vid: str) -> str | None:
    """Timestamped transcript text, or None if the video has no captions.

    Raises YouTubeBlocked when YouTube is rate-limiting this IP (it usually clears in a few hours).
    """
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api._errors import IpBlocked, RequestBlocked

    api = YouTubeTranscriptApi()
    snippets = None
    try:
        snippets = api.fetch(vid, languages=["en", "en-US", "en-GB", "en-IN", "hi"])
    except (IpBlocked, RequestBlocked) as e:
        raise YouTubeBlocked("YouTube is temporarily blocking transcript requests from this network "
                             "(too many requests). Press Retry in a few hours.") from e
    except Exception:
        # No English/Hindi track: take whatever language exists.
        try:
            for tr in api.list(vid):
                snippets = tr.fetch()
                break
        except Exception:
            return None
    if not snippets:
        return None
    lines = []
    for s in snippets:
        t = int(s.start)
        lines.append(f"[{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}] {s.text}")
    return "\n".join(lines)


# ---------------- generic web pages ----------------

def fetch_page(url: str) -> tuple[str, str]:
    """Return (final_url, html)."""
    with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as http:
        r = http.get(url)
        r.raise_for_status()
        return str(r.url), r.text


def youtube_ids_in_html(html: str) -> list[str]:
    seen: list[str] = []
    for pat in YT_LINK_PATTERNS:
        for vid in pat.findall(html):
            if vid not in seen:
                seen.append(vid)
    return seen


def page_metadata_and_text(url: str, html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")

    def og(prop):
        tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
        return tag.get("content").strip() if tag and tag.get("content") else None

    title = og("og:title") or (soup.title.string.strip() if soup.title and soup.title.string else url)
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg"]):
        t.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    text = re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))
    host = urlparse(url).hostname or ""
    return {
        "title": title,
        "channel": og("og:site_name") or host.removeprefix("www."),
        "channel_url": f"{urlparse(url).scheme}://{host}",
        "thumbnail": og("og:image"),
        "description": og("og:description") or og("description"),
        "published": (og("article:published_time") or "")[:10] or None,
        "duration_seconds": None,
        "text": text,
    }


def fmt_duration(sec: int | None) -> str:
    if not sec:
        return ""
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
