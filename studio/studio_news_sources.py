"""Read-only public news feeds. No project data, article fetches or messaging."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import re
import time
import unicodedata
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Feed:
    source: str
    address: str
    article: str


SLUG = r"[a-z0-9][a-z0-9-]{0,179}"
FEEDS = (
    Feed("ComfyUI", "https://blog.comfy.org/feed", "/p/" + SLUG),
    Feed("ComfyUI", "https://github.com/Comfy-Org/ComfyUI/releases.atom",
         r"/Comfy-Org/ComfyUI/releases/tag/v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}"),
    Feed("Blender", "https://code.blender.org/feed/", r"/20[0-9]{2}/(?:0[1-9]|1[0-2])/" + SLUG + "/"),
    Feed("Blender", "https://www.blender.org/feed/", "/(?:news|press|user-stories)/" + SLUG + "/"),
    Feed("Unreal Engine", "https://forums.unrealengine.com/c/general/announcements/49.rss",
         "/t/" + SLUG + "/[1-9][0-9]{0,11}"),
)
MAX_BYTES = 1536 * 1024
ATOM = "{http://www.w3.org/2005/Atom}"
UE_TOPIC = re.compile(r"\b(?:unreal engine|inside unreal|metahuman|ue\s?5)\b", re.I)


def _article(feed, url):
    prefix = "https://" + urlsplit(feed.address).netloc
    return (isinstance(url, str) and len(url) <= 256 and url.startswith(prefix)
            and bool(re.fullmatch(feed.article, url[len(prefix):])))


def allowed_url(source, url):
    """Revalidate a stored item at the delivery boundary, including the source label."""
    return any(feed.source == source and _article(feed, url) for feed in FEEDS)


def _download(feed):
    if feed not in FEEDS:
        raise ValueError("Unexpected news endpoint.")
    endpoint = urlsplit(feed.address)
    deadline = time.monotonic() + 8
    conn = HTTPSConnection(endpoint.hostname, timeout=4)
    try:
        conn.request("GET", endpoint.path, headers={
            "User-Agent": "SimplibatorStudio/1.0", "Connection": "close",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
        })
        response = conn.getresponse()
        mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
        if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                or mime not in ("application/rss+xml", "application/atom+xml", "application/xml", "text/xml")):
            raise ValueError("Expected an XML feed.")
        expected = response.getheader("Content-Length")
        if expected is not None and (not expected.isdecimal() or not 1 <= int(expected) <= MAX_BYTES):
            raise ValueError("Invalid feed length.")
        data = bytearray()
        while len(data) <= MAX_BYTES:
            if time.monotonic() >= deadline:
                raise TimeoutError
            part = response.read1(min(65536, MAX_BYTES + 1 - len(data)))
            if not part:
                break
            data.extend(part)
        if len(data) > MAX_BYTES or (expected is not None and int(expected) != len(data)):
            raise ValueError("Oversized or incomplete feed.")
        return data
    finally:
        conn.close()


class _Text(HTMLParser):
    """Keep only visible prose. Ignore every attribute, attachment, script and style."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "svg", "iframe"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if self.hidden and tag in ("script", "style", "template", "svg", "iframe"):
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


class _Tree(ET.TreeBuilder):
    """Reject real DTDs without mistaking inert HTML examples in CDATA for XML."""

    def __init__(self):
        super().__init__()
        self.depth = self.nodes = 0

    def doctype(self, name, pubid, system):
        raise ValueError("Unexpected XML declaration.")

    def start(self, tag, attrs):
        self.depth += 1
        self.nodes += 1
        if self.depth > 24 or self.nodes > 8192:
            raise ValueError("Excessive XML structure.")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _plain(raw, limit):
    parser = _Text()
    parser.feed(unicodedata.normalize("NFKC", raw[:8192]))
    parser.close()
    words = []
    for token in " ".join(parser.parts).split():
        # Telegram may recognize links, commands and handles even without parse_mode.
        if re.search(r"://|[@#/\\]|\.[^\W\d_]|\d{7}|(?:\d{1,3}\.){3}\d{1,3}", token):
            continue
        token = re.sub(r"[^\w .,:!?+%'’()\-–—]", " ", token).replace("_", " ")
        words.extend(token.split())
    return " ".join(words)[:limit].strip()


def _date(value, atom):
    try:
        stamp = datetime.fromisoformat(value) if atom else parsedate_to_datetime(value)
        if stamp.tzinfo is None:
            return None
        day = stamp.astimezone(timezone.utc).date()
        if 2000 <= day.year and day <= datetime.now(timezone.utc).date():
            return day.isoformat()
    except (ValueError, TypeError, OverflowError, IndexError):
        pass
    return None


def _parse(feed, data):
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Invalid feed size.")
    text = data.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError("Unexpected XML declarations.")
    root = ET.fromstring(text, parser=ET.XMLParser(target=_Tree()))
    atom = feed.address.endswith(".atom")
    if atom:
        entries = root.findall(ATOM + "entry") if root.tag == ATOM + "feed" else []
    else:
        entries = root.findall("./channel/item") if root.tag == "rss" else []
    if not entries:
        raise ValueError("No news entries.")
    result = []
    for item in entries[:50]:
        if atom:
            link = item.find(ATOM + "link")
            url = link.get("href") if link is not None else None
            stamp = item.findtext(ATOM + "published") or item.findtext(ATOM + "updated")
            raw_title = item.findtext(ATOM + "title")
            description = item.findtext(ATOM + "summary") or item.findtext(ATOM + "content")
        else:
            url, stamp = item.findtext("link"), item.findtext("pubDate")
            raw_title, description = item.findtext("title"), item.findtext("description")
        if not _article(feed, url) or not raw_title or not stamp:
            continue
        date = _date(stamp, atom)
        title = _plain(raw_title, 144)
        if not date or not title:
            continue
        if feed.source == "Unreal Engine":
            source = item.find("source")
            if (item.findtext("category") != "Announcements" or not UE_TOPIC.search(title)
                    or source is None or source.get("url") != url + ".rss"):
                continue
        summary = " ".join(_plain(description or "", 180).split()[:20])
        result.append(dict(source=feed.source, date=date, title=title, url=url, summary=summary))
    return result


def _read(feed):
    try:
        return _parse(feed, _download(feed))
    except (OSError, ValueError, HTTPException, ET.ParseError, RecursionError, AssertionError):
        return None


def fetch_news():
    """Return unique, dated public items and labels of sources with a failed feed."""
    news, failed = {}, []
    with ThreadPoolExecutor(max_workers=len(FEEDS), thread_name_prefix="studio-news") as pool:
        for feed, items in zip(FEEDS, pool.map(_read, FEEDS)):
            if items is None:
                if feed.source not in failed:
                    failed.append(feed.source)
                continue
            for item in items:
                news.setdefault(item["url"], item)
    return sorted(news.values(), key=lambda item: item["date"], reverse=True), failed
