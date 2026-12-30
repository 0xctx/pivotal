"""The KB template's scripts with fakes: feed parsing, quote checking, safe Markdown, extract's page, transcript lines."""

import sys
import unittest

from helpers import ROOT

sys.path.insert(0, str(ROOT / "templates" / "kb" / "kb" / "scripts"))

import extract  # noqa: E402
import feed  # noqa: E402
import kblib  # noqa: E402
import build_site as kbsite  # noqa: E402

FEED = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
<title>Chan</title>
<entry><yt:videoId>abcdefghijk</yt:videoId><title>One</title><link href="https://www.youtube.com/watch?v=abcdefghijk"/>
<published>2026-12-01T00:00:00+00:00</published></entry>
<entry><yt:videoId>shortshort1</yt:videoId><title>S</title><link href="https://www.youtube.com/shorts/shortshort1"/></entry>
<entry><yt:videoId>bad id</yt:videoId><title>X</title></entry></feed>"""

ROWS = [(0, "Hello and welcome to the show."), (5, "Today we talk about fair value gaps,"),
        (9, "which are three candle patterns.")]


class KB(unittest.TestCase):
    def test_feed(self):
        rows = feed.parse_feed(FEED)
        self.assertEqual([r["id"] for r in rows], ["abcdefghijk"])
        self.assertEqual(rows[0]["data"]["channel"], "Chan")

    def test_quotes(self):
        self.assertEqual(kblib.find_quote("fair value gaps, which are three candle", ROWS), 5)
        self.assertIsNone(kblib.find_quote("fair value gaps are five candle patterns", ROWS))
        self.assertIsNone(kblib.find_quote("welcome", ROWS))  # too short to count

    def test_markdown_has_no_raw_html(self):
        html = kbsite.markdown('# T\n<script>alert(1)</script>\n- [x](javascript:alert(1))\n- [ok](../sources/a.md)')
        self.assertNotIn("<script>", html)
        self.assertNotIn("javascript:", html)
        self.assertIn('href="../sources/a.html"', html)

    def test_extract_page_keeps_only_verbatim_quotes(self):
        meta = {"id": "abcdefghijk", "title": "T", "url": "https://www.youtube.com/watch?v=abcdefghijk"}
        ans = {"summary": "S", "topics": ["Fair Value Gaps"], "quotes": [
            {"text": "Today we talk about fair value gaps", "why": "intro"}, {"text": "made up words that never appear"}]}
        page = extract.page(meta, ans, ROWS)
        self.assertIn("&t=5s", page)
        self.assertNotIn("made up", page)
        self.assertIsNone(extract.page(meta, {"quotes": [{"text": "made up words that never appear"}]}, ROWS))

    def test_frontmatter_keeps_quotes_and_unicode(self):
        meta = {"title": 'Café: "best" 🎉', "topics": ['a "b"', "ç"]}
        back, _ = kblib.frontmatter(kblib.render_frontmatter(meta))
        self.assertEqual(back, meta)

    def test_check_reads_quotes_holding_double_quotes(self):
        import check
        body = '- [00:00:05](u&t=5s) "Today we talk about "fair value gaps,"": why'
        self.assertEqual(check.quotes(body), ['Today we talk about "fair value gaps,"'])

    def test_frontmatter_round_trip(self):
        meta = {"type": "source", "topics": ["a", "b"], "title": 'He said "hi"'}
        back, body = kblib.frontmatter(kblib.render_frontmatter(meta) + "\nbody")
        self.assertEqual(back["topics"], ["a", "b"])
        self.assertEqual(body.strip(), "body")


if __name__ == "__main__":
    unittest.main()
