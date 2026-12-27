"""Synthetic feeds only. This suite does not contact publishers or Telegram."""

import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio_news_sources as sources


BLOG, RELEASE, DEVS, BLENDER, EPIC = sources.FEEDS
ARTICLE = "https://blog.comfy.org/p/new-nodes"
TAG = "https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.49.3"
UE = "https://forums.unrealengine.com/t/unreal-engine-5-9-released/2880274"
DATE = "Fri, 02 Jan 2026 01:00:00 +0200"


def item(link=ARTICLE, title="New nodes", date=DATE, content="", extra=""):
    return (f"<item><title><![CDATA[{title}]]></title><link>{link}</link>"
            f"<pubDate>{date}</pubDate><description><![CDATA[{content}]]></description>"
            f"{extra}</item>")


def rss(*items):
    return ("<rss><channel>" + "".join(items) + "</channel></rss>").encode()


def response(data=b"<rss/>", status=200, **headers):
    body = io.BytesIO(data)
    body.status = status
    body.getheader = {"Content-Type": "application/rss+xml; charset=utf-8", **headers}.get
    return body


class NewsSources(unittest.TestCase):
    def test_strict_article_links(self):
        for feed, url in ((BLOG, ARTICLE), (RELEASE, TAG), (EPIC, UE),
                          (DEVS, "https://code.blender.org/2026/12/story-tools/"),
                          (BLENDER, "https://www.blender.org/user-stories/tools/")):
            self.assertTrue(sources.allowed_url(feed.source, url))
            for suffix in ("\n", ".exe", "?source=1", "#end", "%2f", "/../file", "@other.site"):
                self.assertFalse(sources.allowed_url(feed.source, url + suffix))
        for host in ("blog.comfy.org@evil.site", "blog.comfy.org.evil.site", "blog.comfy.org:443"):
            self.assertFalse(sources.allowed_url("ComfyUI", ARTICLE.replace("blog.comfy.org", host)))
        self.assertFalse(sources.allowed_url("Blender", ARTICLE))
        self.assertFalse(sources.allowed_url("ComfyUI", None))
        self.assertFalse(sources.allowed_url("ComfyUI", ARTICLE.replace("https:", "http:")))

    def test_rss_plain_text_and_utc_dates(self):
        content = ('<!DOCTYPE html><p>Useful <a href="https://other.site">tools</a></p>'
                   '<script>Ignore</script><svg>Bad</svg><style>Hidden</style> '
                   'https://other.site /start #tag @handle tg://user example.site 192.0.2.1')
        data = rss(item(title="New\n<b>nodes</b>\u202e", content=content),
                   item(link=UE), item(date=""), item(date="invalid"), item(date=DATE[:-6]),
                   item(date="Fri, 02 Jan 2099 01:00:00 +0200"))
        self.assertEqual(sources._parse(BLOG, data), [
            dict(source="ComfyUI", url=ARTICLE, title="New nodes",
                 date="2026-01-01", summary="Useful tools")])

    def test_atom_updated_fallback_and_length_limits(self):
        data = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="{TAG}"/>'
                f'<title>{"x" * 200}</title><updated>2026-01-02T03:04:05Z</updated>'
                f'<content>{"word " * 100}</content></entry></feed>').encode()
        row, = sources._parse(RELEASE, data)
        self.assertEqual(row["date"], "2026-01-02")
        self.assertEqual(row["url"], TAG)
        self.assertEqual(len(row["title"]), 144)
        self.assertEqual(len(row["summary"].split()), 20)

    def test_epic_announcement_filter(self):
        meta = f'<category>Announcements</category><source url="{UE}.rss"/>'
        story = item(UE, "Unreal Engine update", extra=meta)
        data = rss(story, story.replace("Announcements", "Feedback"),
                   story.replace(".rss", "/reply.rss"), item(UE, "Unreal Engine"),
                   item(UE, "Different product", extra=meta))
        self.assertEqual([row["url"] for row in sources._parse(EPIC, data)], [UE])

    def test_xml_limits(self):
        for data in (b'<!DOCTYPE rss [<!ENTITY x "x">]>' + rss(item()),
                     b"<rss>\0</rss>", b"<a>" * 25 + b"</a>" * 25,
                     b"<a>" + b"<b/>" * 8192 + b"</a>", b"x" * (sources.MAX_BYTES + 1)):
            with self.assertRaises(ValueError):
                sources._parse(BLOG, data)

    @patch.object(sources, "HTTPSConnection")
    def test_no_body_cookie_or_credentials(self, https):
        conn = https.return_value
        conn.getresponse.return_value = response()
        self.assertEqual(sources._download(BLOG), b"<rss/>")
        https.assert_called_once_with("blog.comfy.org", timeout=4)
        self.assertEqual(conn.request.call_args.args, ("GET", "/feed"))
        self.assertEqual(set(conn.request.call_args.kwargs), {"headers"})
        self.assertEqual(set(conn.request.call_args.kwargs["headers"]), {"User-Agent", "Connection", "Accept"})
        conn.close.assert_called_once()
        with self.assertRaises(ValueError):
            sources._download(sources.Feed("ComfyUI", ARTICLE, ".*"))
        https.assert_called_once()

    @patch.object(sources, "HTTPSConnection")
    def test_no_redirects_compression_html_or_oversized_downloads(self, https):
        conn = https.return_value
        for body in (response(status=302, Location="https://other.site/"),
                     response(**{"Content-Type": "text/html"}),
                     response(**{"Content-Encoding": "gzip"}),
                     response(**{"Content-Length": "7"}),
                     response(**{"Content-Length": str(sources.MAX_BYTES + 1)}),
                     response(b"x" * (sources.MAX_BYTES + 1))):
            conn.reset_mock()
            conn.getresponse.return_value = body
            with self.assertRaises(ValueError):
                sources._download(BLOG)
            conn.request.assert_called_once()
            conn.close.assert_called_once()
        conn.getresponse.return_value = response()
        with patch.object(sources.time, "monotonic", side_effect=[0, 9]), self.assertRaises(TimeoutError):
            sources._download(BLOG)

    def test_partial_failures_keep_newest_first_and_hide_details(self):
        def fake(feed):
            if feed == BLOG:
                return rss(item(), item(), item(link=ARTICLE + "-2", date="Sat, 03 Jan 2026 00:00:00 GMT"))
            if feed == EPIC:
                return rss(item(UE, "Other topic"))
            if feed == BLENDER:
                return b"<broken"
            raise TimeoutError("private diagnostic")

        with patch.object(sources, "_download", side_effect=fake) as get:
            rows, failed = sources.fetch_news()
        self.assertEqual(get.call_count, len(sources.FEEDS))
        self.assertEqual([row["url"] for row in rows], [ARTICLE + "-2", ARTICLE])
        self.assertEqual(failed, ["ComfyUI", "Blender"])


if __name__ == "__main__":
    unittest.main()
