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

MAX_DOWNLOAD = 40 * 1024 * 1024  # 40 MB: big enough for long papers, small enough to be safe


class TooLarge(RuntimeError):
    pass


def fetch(url: str, max_bytes: int = MAX_DOWNLOAD) -> tuple[str, str, bytes]:
    """Download a URL. Returns (final_url, content_type, body). Refuses bodies over max_bytes."""
    with httpx.Client(headers=UA, timeout=60, follow_redirects=True) as http:
        with http.stream("GET", url) as r:
            r.raise_for_status()
            size = int(r.headers.get("content-length") or 0)
            if size > max_bytes:
                raise TooLarge(f"File is too large ({size // 1048576} MB; the limit is {max_bytes // 1048576} MB).")
            body = bytearray()
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise TooLarge(f"File is larger than the {max_bytes // 1048576} MB limit.")
            return str(r.url), r.headers.get("content-type", "").lower(), bytes(body)


def is_pdf(content_type: str, body: bytes) -> bool:
    return "pdf" in content_type or body[:5] == b"%PDF-"


def decode_html(content_type: str, body: bytes) -> str:
    m = re.search(r"charset=([\w-]+)", content_type)
    for enc in ([m.group(1)] if m else []) + ["utf-8", "latin-1"]:
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", "replace")


def fetch_page(url: str) -> tuple[str, str]:
    """Return (final_url, html)."""
    final, ctype, body = fetch(url, max_bytes=10 * 1024 * 1024)
    return final, decode_html(ctype, body)


# ---------------- papers: arXiv and PDFs ----------------

ARXIV_ID = r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?"


def arxiv_id(url: str) -> str | None:
    """'https://arxiv.org/abs/1706.03762v7' -> '1706.03762' (also /pdf/ and /html/ links)."""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("export.")
    if host != "arxiv.org":
        return None
    m = re.fullmatch(rf"/(?:abs|pdf|html)/{ARXIV_ID}(?:\.pdf)?/?", u.path)
    return m.group(1) if m else None


def canonical_arxiv_url(aid: str) -> str:
    return f"https://arxiv.org/abs/{aid}"


def arxiv_metadata(aid: str) -> dict:
    """Title, authors, date and abstract from arXiv's official API."""
    import xml.etree.ElementTree as ET
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    with httpx.Client(headers={"User-Agent": "VideoVault/1.0 (personal knowledge app)"}, timeout=30,
                      follow_redirects=True) as http:
        r = http.get("https://export.arxiv.org/api/query", params={"id_list": aid})
        r.raise_for_status()
    entry = ET.fromstring(r.text).find("a:entry", ns)
    if entry is None or entry.find("a:title", ns) is None:
        raise RuntimeError(f"arXiv has no paper with id {aid}.")

    def text(tag):
        el = entry.find(tag, ns)
        return " ".join(el.text.split()) if el is not None and el.text else None
    authors = [a.find("a:name", ns).text for a in entry.findall("a:author", ns) if a.find("a:name", ns) is not None]
    cat = entry.find("arxiv:primary_category", ns)
    return {
        "title": text("a:title"),
        "authors": ", ".join(authors[:12]) + (" et al." if len(authors) > 12 else ""),
        "channel": f"arXiv · {cat.get('term')}" if cat is not None else "arXiv",
        "channel_url": canonical_arxiv_url(aid),
        "description": text("a:summary"),
        "published": (text("a:published") or "")[:10] or None,
        "pdf_url": f"https://arxiv.org/pdf/{aid}",
        "thumbnail": None,
        "duration_seconds": None,
    }


def pdf_text(data: bytes, max_pages: int = 300) -> tuple[str, dict]:
    """Text of a PDF (with [page N] markers) and whatever title/author the file itself records."""
    import io
    import pypdf
    if data[:5] != b"%PDF-":
        raise ValueError("This file isn't a PDF.")
    reader = pypdf.PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as e:  # noqa: BLE001
            raise ValueError("This PDF is password-protected.") from e
    pages = []
    for n, page in enumerate(reader.pages[:max_pages], 1):
        try:
            t = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one bad page shouldn't lose the paper
            t = ""
        if t.strip():
            pages.append(f"[page {n}]\n{t.strip()}")
    info = reader.metadata or {}
    meta = {"title": str(info.get("/Title") or "").strip() or None,
            "authors": str(info.get("/Author") or "").strip() or None,
            "pages": len(reader.pages)}
    return "\n\n".join(pages), meta


def word_count(text: str | None) -> int:
    return len(re.findall(r"\w+", text or ""))


def youtube_ids_in_html(html: str) -> list[str]:
    seen: list[str] = []
    for pat in YT_LINK_PATTERNS:
        for vid in pat.findall(html):
            if vid not in seen:
                seen.append(vid)
    return seen


# Page furniture that is never the article itself (matched against class/id).
CLUTTER = re.compile(r"(^|[\s_-])(comments?|share|sharing|social|related|recommend\w*|promo|newsletter|subscribe|"
                     r"cookie|consent|banner|sidebar|footer|menu|navbar|nav|breadcrumbs?|advert\w*|ads?|sponsor\w*|"
                     r"popup|modal|signup|paywall|toolbar|skip-link)([\s_-]|$)", re.I)
BLOCKS = ["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "figcaption", "td"]


def _json_ld(soup) -> list[dict]:
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (ValueError, TypeError):
            continue
        for d in data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []:
            if isinstance(d, dict):
                out.append(d)
    return out


def _ld_author(ld: list[dict]) -> str | None:
    for d in ld:
        a = d.get("author")
        names = [x.get("name") if isinstance(x, dict) else x for x in (a if isinstance(a, list) else [a])]
        names = [str(n).strip() for n in names if n and str(n).strip()]
        if names:
            return ", ".join(names[:6])
    return None


def _main_container(soup):
    """The element holding the most paragraph text: usually the article body."""
    best, best_score = None, 0
    for el in soup.find_all(["article", "main", "section", "div"]):
        score = sum(len(p.get_text(" ", strip=True)) for p in el.find_all("p", recursive=False))
        score += 0.5 * sum(len(p.get_text(" ", strip=True)) for p in el.find_all("p"))
        if el.name in ("article", "main"):
            score *= 1.2
        if score > best_score:
            best, best_score = el, score
    return best or soup.body or soup


def page_metadata_and_text(url: str, html: str) -> dict:
    """Article metadata (title, author, date, site) and clean main text, headings kept."""
    soup = BeautifulSoup(html, "html.parser")

    def meta(*names):
        for n in names:
            tag = soup.find("meta", property=n) or soup.find("meta", attrs={"name": n})
            if tag and tag.get("content") and tag["content"].strip():
                return tag["content"].strip()
        return None

    ld = _json_ld(soup)
    h1 = soup.find("h1")
    title = (meta("og:title", "twitter:title") or (h1.get_text(" ", strip=True) if h1 else None)
             or (soup.title.string.strip() if soup.title and soup.title.string else None) or url)
    author = meta("author", "article:author", "parsely-author", "sailthru.author") or _ld_author(ld)
    if author and author.startswith("http"):
        author = _ld_author(ld)  # article:author is sometimes a profile URL
    if not author:
        byline = soup.find(attrs={"rel": "author"}) or soup.find(class_=re.compile(r"\b(author|byline)\b", re.I))
        author = " ".join(byline.get_text(" ", strip=True).split())[:120] if byline else None
        if author:
            author = re.sub(r"^(by|written by)\s+", "", author, flags=re.I) or None
    time_tag = soup.find("time", attrs={"datetime": True})
    published = (meta("article:published_time", "datePublished", "date", "pubdate")
                 or next((str(d.get("datePublished")) for d in ld if d.get("datePublished")), None)
                 or (time_tag["datetime"] if time_tag else None))

    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg",
                   "iframe", "button", "select", "template"]):
        t.decompose()
    for el in soup.find_all(True):
        if getattr(el, "decomposed", False):  # already removed along with a parent
            continue
        marker = " ".join(el.get("class") or []) + " " + (el.get("id") or "")
        if el.name not in ("html", "body", "article", "main") and CLUTTER.search(marker):
            el.decompose()
    main = _main_container(soup)
    lines, seen = [], set()
    for el in main.find_all(BLOCKS):
        if el.find_parent(BLOCKS):  # avoid repeating text of nested blocks
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if not txt or txt in seen:
            continue
        seen.add(txt)
        lines.append(f"## {txt}" if el.name in ("h1", "h2", "h3", "h4") else txt)
    text = "\n\n".join(lines) or re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))
    host = urlparse(url).hostname or ""
    return {
        "title": " ".join(title.split())[:300],
        "authors": author,
        "channel": meta("og:site_name", "application-name") or host.removeprefix("www."),
        "channel_url": f"{urlparse(url).scheme}://{host}",
        "thumbnail": meta("og:image", "twitter:image"),
        "description": meta("og:description", "description", "twitter:description"),
        "published": (published or "")[:10] or None,
        "duration_seconds": None,
        "text": text,
    }


def fmt_duration(sec: int | None) -> str:
    if not sec:
        return ""
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
