"""The YouTube knowledge-base example (examples/youtube-kb): its check, its site and its workflow.

Every bundle here is the synthetic fixture in examples/youtube-kb/bundle, a copy of it in a temporary directory, or one
generated for the scale case. Nothing reads the network, GitHub or the reference bundle the example was modelled on:
the fixture is written for this repository. Every build writes into a temporary directory that the test removes.
"""

import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from collections import defaultdict
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "youtube-kb"
BUNDLE = EXAMPLE / "bundle"
SEARCH_JS = EXAMPLE / "assets" / "search.js"
sys.path.insert(0, str(EXAMPLE))
sys.path.insert(0, str(ROOT / "test"))

import build_site  # noqa: E402
import check_kb  # noqa: E402
import okf  # noqa: E402
from test_caller import parse  # noqa: E402  (the workflow subset parser the caller tests use)

BASE = "https://example-owner.github.io/example-repo/"
ALLOWED_PREFIXES = (BASE, "https://www.youtube.com/watch?v=", "https://schema.org", build_site.SITEMAP_NAMESPACE)
SOURCE_PAGES = ("sources/synthetic-autolyse-walkthrough.md", "sources/synthetic-bulk-fermentation-basics.md",
                "sources/synthetic-dutch-oven-review.md")
URL = re.compile(r"https?://[^\s\"'<>)]+")
ATTRIBUTE = re.compile(r"(?:href|src)=\"([^\"]*)\"")
SCRIPT = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
# The host of every URL in a script, with or without a scheme: https://host, http://host or //host.
SCRIPT_HOST = re.compile(r"""(?:https?:)?//([^/\s"'`\\)?#]+)""")
# A JS escape that a browser reads as a slash: \/ \x2f \u002f \u{2f} \u{002f}, and the octal \057.
ESCAPED_SLASH = re.compile(r"\\(?:/|x2f|u002f|u\{0*2f\}|0?57)", re.I)


def script_hosts(text: str) -> set[str]:
    return set(SCRIPT_HOST.findall(text))


def copy_bundle(into: Path) -> Path:
    target = into / "bundle"
    shutil.copytree(BUNDLE, target)
    return target


def edit(bundle: Path, rel: str, change) -> None:
    path = bundle / rel
    path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")


def files_under(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file())


def public(rel: str) -> str:
    """The URL path, below the base, of an output file: the folder for an index page."""
    if rel == "index.html":
        return ""
    return rel[: -len("index.html")] if rel.endswith("/index.html") else rel


# Every reference a page makes that a browser fetches: src, href (also srcset, action, poster, formaction), and CSS url().
REFERENCE = re.compile(r"""\b(?:href|src|srcset|action|poster|formaction)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.I)
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s"']*))\s*\)""", re.I)
ALLOWED_REFERENCES = (BASE, "https://www.youtube.com/watch?v=", "https://youtu.be/")


def references(text: str) -> list[str]:
    return [decoded(next((g for g in groups if g), "")) for groups in REFERENCE.findall(text)] + css_urls(text)


def css_urls(text: str) -> list[str]:
    return [decoded(next((g for g in groups if g), "")) for groups in CSS_URL.findall(text)]


def decoded(value: str) -> str:
    """The value a browser reads: an attribute's character references (&#47;, &sol;) are decoded before the URL is read."""
    return html.unescape(value)


def reference_problem(target: str) -> str:
    """Why a reference leaves the site, or "" when it is allowed: relative, under BASE, or a link to a YouTube video.

    A browser drops whitespace and control characters from a URL before it reads the scheme, so they are dropped here too.
    """
    cleaned = re.sub(r"[\x00-\x20\x7f]", "", target)
    if cleaned.startswith(("//", "\\")):
        return "a scheme-less reference (//host) is refused"
    if cleaned.startswith("/"):
        return "a host-absolute path is refused: write a relative path"
    try:
        scheme = urlsplit(cleaned).scheme
    except ValueError:
        return "does not parse"
    if scheme:
        return "" if cleaned.startswith(ALLOWED_REFERENCES) else f"points outside the site ({scheme}:)"
    return ""


def quote(snippet: str, seconds: int = 760, video: str = "SYNTHETIC01", channel: str = "Example Kitchen") -> dict:
    return {"s": snippet, "t": seconds, "v": video, "u": f"https://www.youtube.com/watch?v={video}&t={seconds}s",
            "c": channel}


def write_shards(site: Path, quotes: list[dict]) -> None:
    """The generator of these tests, the writer's side of the contract: a quote goes in the file of the first letter and
    of the first two letters of each of its words (a word that starts with a digit goes in none)."""
    by_key: dict = defaultdict(list)
    for entry in quotes:
        keys = set()
        for word in re.findall(r"[a-z0-9]+", entry["s"].lower()):
            if re.match(r"[a-z]", word):
                keys.add(word[:1])
                if re.match(r"[a-z]{2}$", word[:2]):
                    keys.add(word[:2])
        for key in keys:
            by_key[key].append(entry)
    (site / "search").mkdir(parents=True, exist_ok=True)
    for key, entries in by_key.items():
        (site / "search" / f"{key}.json").write_text(json.dumps(entries, sort_keys=True), encoding="utf-8")


# A small driver for assets/search.js under node, with a fake document and a fetch that reads the site folder. It takes
# the site folder, the script and the query; it prints what was fetched before and after typing, and the result list.
DRIVER = r"""
const fs = require("fs");
const path = require("path");
const [site, script, query] = process.argv.slice(2);
const fetched = [];
const pending = [];
function element(tag) {
  return {
    tagName: tag, children: [], attrs: {}, listeners: {}, hidden: false, value: "", href: undefined, rel: undefined, _text: "",
    get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); },
    set textContent(value) { this._text = String(value); this.children = []; },
    getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
    appendChild(child) { this.children.push(child); return child; },
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
  };
}
const ids = { search: element("form"), "search-input": element("input"), "search-results": element("ul") };
ids.search.attrs["data-root"] = "";
global.document = { getElementById: (id) => ids[id] || null, createElement: (tag) => element(tag) };
global.fetch = (url) => {
  fetched.push(url);
  const promise = new Promise((resolve) => {
    fs.readFile(path.join(site, url), "utf8", (error, text) => {
      if (error) {
        resolve({ ok: false, status: 404, json: () => Promise.reject(new Error("not found")) });
      } else {
        resolve({ ok: true, status: 200, json: () => Promise.resolve(JSON.parse(text)) });
      }
    });
  });
  pending.push(promise);
  return promise;
};
require("vm").runInThisContext(fs.readFileSync(script, "utf8"));
const before = fetched.length;
ids["search-input"].value = query;
ids["search-input"].listeners.input.forEach((fn) => fn());
const tick = () => new Promise((resolve) => setImmediate(resolve));
(async () => {
  let seen = 0;
  while (seen < pending.length) {
    await pending[seen];
    seen += 1;
    await tick();
  }
  for (let i = 0; i < 5; i++) await tick();
  const list = ids["search-results"];
  const items = list.children.map((li) => ({
    text: li.textContent,
    links: li.children.filter((c) => c.tagName === "a").map((a) => ({ text: a.textContent, href: a.href })),
  }));
  process.stdout.write(JSON.stringify({ before, fetched, hidden: list.hidden, items }));
})();
"""


class FixtureTest(unittest.TestCase):
    def test_the_fixture_passes_its_own_check(self):
        self.assertEqual(check_kb.check(BUNDLE), [])

    def test_the_fixture_has_three_concepts_two_entities_and_three_sources(self):
        pages = okf.load(BUNDLE)
        kinds = sorted(page.kind for rel, page in pages.items() if not okf.is_reserved(rel) and page.kind != "raw-transcript")
        self.assertEqual(kinds, ["concept"] * 3 + ["entity"] * 2 + ["source"] * 3)

    def test_every_video_id_in_the_fixture_is_a_made_up_one(self):
        ids = []
        for rel in SOURCE_PAGES:
            ids.append(okf.load(BUNDLE)[rel].meta["youtube_id"])
        self.assertEqual(ids, ["SYNTHETIC01", "SYNTHETIC02", "SYNTHETIC03"])

    def test_the_readme_starts_with_the_example_marker(self):
        first = (EXAMPLE / "README.md").read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first, "EXAMPLE: not part of the Pivotal engine; publish it as its own repo")

    def test_the_readme_names_no_unbuilt_chat_app(self):  # mutant: the "not built yet" sentence back in the README is red
        self.assertNotIn("not built yet", (EXAMPLE / "README.md").read_text(encoding="utf-8"))


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def problems_after(self, change) -> list[str]:
        bundle = copy_bundle(self.root)
        change(bundle)
        return check_kb.check(bundle)

    def test_a_dangling_link_is_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/autolyse.md", lambda t: t + "\nSee [it](missing.md).\n"))
        self.assertTrue(any("dangling link to concepts/missing.md" in p for p in problems), problems)

    def test_an_orphan_page_is_caught(self):
        def add_loner(bundle):
            (bundle / "concepts/loner.md").write_text(
                '---\ntype: concept\ntitle: "Loner"\ndescription: "Nothing links here."\ntags: [bread]\n---\n\n'
                "A page with no inbound link.\n\n## Sources\n\n- [Autolyse walkthrough (synthetic)]"
                "(../sources/synthetic-autolyse-walkthrough.md)\n", encoding="utf-8")
            edit(bundle, "concepts/index.md", lambda t: t + "- [Loner](loner.md) - listed, but unlinked.\n")
        problems = self.problems_after(add_loner)
        self.assertTrue(any(p.startswith("concepts/loner.md:1: orphan") for p in problems), problems)

    def test_a_page_missing_from_its_folder_index_is_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "sources/index.md", lambda t: t.replace("synthetic-dutch-oven-review.md", "gone.md")))
        self.assertTrue(any("is not listed in sources/index.md" in p for p in problems), problems)

    def test_an_external_link_that_is_not_a_video_is_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/proofing.md", lambda t: t + "\nSee [a page](https://example.com/x).\n"))
        self.assertTrue(any("external link 'https://example.com/x'" in p for p in problems), problems)

    def test_a_link_into_raw_is_caught(self):
        problems = self.problems_after(lambda b: edit(
            b, "concepts/proofing.md", lambda t: t + "\nThe transcript: [raw](../raw/synthetic-dutch-oven-review.md).\n"))
        self.assertTrue(any("raw transcripts are never published" in p for p in problems), problems)

    def test_a_link_that_leaves_the_bundle_is_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/proofing.md", lambda t: t + "\n[up](../../secret.md)\n"))
        self.assertTrue(any("leaves the bundle" in p for p in problems), problems)

    def test_a_source_quote_over_the_limit_is_caught(self):
        long_quote = "- [0:09:00] \"" + "x" * (check_kb.MAX_QUOTE_CHARS + 1) + "\"\n"
        problems = self.problems_after(
            lambda b: edit(b, SOURCE_PAGES[0], lambda t: t.replace("## Sources", long_quote + "\n## Sources")))
        self.assertTrue(any("a quote is longer" in p for p in problems), problems)

    def test_a_source_whose_url_is_not_its_video_is_caught(self):
        problems = self.problems_after(lambda b: edit(b, SOURCE_PAGES[1], lambda t: t.replace(
            "watch?v=SYNTHETIC02\"", "watch?v=SYNTHETIC09\"")))
        self.assertTrue(any("url must be the YouTube watch link" in p for p in problems), problems)

    def test_a_symbolic_link_in_the_bundle_is_refused(self):
        def link_in(bundle):
            os.symlink(bundle / "index.md", bundle / "concepts" / "alias.md")
        problems = self.problems_after(link_in)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("symbolic link is refused", problems[0])

    def test_a_page_without_a_type_is_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/proofing.md", lambda t: t.replace("type: concept\n", "")))
        self.assertTrue(any("frontmatter type must be one of" in p for p in problems), problems)

    def test_a_concept_without_a_sources_section_is_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/proofing.md", lambda t: t.split("## Sources")[0]))
        self.assertTrue(any("needs a '## Sources' section" in p for p in problems), problems)

    def test_two_pages_with_one_title_are_caught(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/proofing.md", lambda t: t.replace('title: "Proofing"', 'title: "Autolyse"')))
        self.assertTrue(any("is the title of" in p for p in problems), problems)

    def test_a_frontmatter_line_the_subset_does_not_read_is_refused(self):
        problems = self.problems_after(
            lambda b: edit(b, "concepts/proofing.md", lambda t: t.replace("type: concept\n", "type: concept\n  nested: 1\n")))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("unsupported frontmatter line", problems[0])

    def test_a_source_without_a_channel_is_caught(self):
        problems = self.problems_after(lambda b: edit(
            b, SOURCE_PAGES[0], lambda t: t.replace('channel: "Example Kitchen"\n', "")))
        self.assertTrue(any("channel is needed" in p for p in problems), problems)

    def test_a_raw_transcript_without_a_channel_is_caught(self):
        problems = self.problems_after(lambda b: edit(
            b, "raw/synthetic-autolyse-walkthrough.md", lambda t: t.replace('channel: "Example Kitchen"\n', "")))
        self.assertTrue(any(p.startswith("raw/synthetic-autolyse-walkthrough.md:1: channel is needed")
                            for p in problems), problems)

    def test_two_channel_names_with_one_page_name_are_caught(self):
        problems = self.problems_after(lambda b: edit(
            b, SOURCE_PAGES[1], lambda t: t.replace('channel: "Example Kitchen"', 'channel: "Example-Kitchen"')))
        self.assertTrue(any("make the same page name" in p for p in problems), problems)


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "site"
        cls.stats = build_site.build(BUNDLE, cls.out, BASE)
        cls.pages = {p.relative_to(cls.out).as_posix(): p.read_text(encoding="utf-8")
                     for p in files_under(cls.out)}
        cls.html_pages = {rel: text for rel, text in cls.pages.items() if rel.endswith(".html")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_build_writes_the_pages_the_assets_and_the_feeds(self):
        for expected in ("index.html", "404.html", "robots.txt", "sitemap.xml", "search-index.json",
                         "assets/search.js", "assets/site.css", "concepts/autolyse.html",
                         "entities/tools/dutch-oven.html", "sources/synthetic-dutch-oven-review.html",
                         "channels/example-kitchen.html", "channels/index.html", "tags/index.html", "tags/bread.html"):
            self.assertIn(expected, self.pages)
        self.assertEqual(self.stats.pages, len(self.html_pages) - 1, "every page but the 404")

    def test_every_html_page_has_its_own_title(self):
        titles = [re.search(r"<title>(.*?)</title>", text).group(1) for text in self.html_pages.values()]
        self.assertEqual(len(titles), len(set(titles)), titles)
        self.assertIn("Autolyse | Example Kitchen Notes", titles)

    def test_every_page_but_the_404_has_a_description_a_canonical_url_and_open_graph_tags(self):
        for rel, text in self.html_pages.items():
            if rel == "404.html":
                continue
            with self.subTest(page=rel):
                self.assertRegex(text, r'<meta name="description" content="[^"]+">')
                self.assertIn(f'<link rel="canonical" href="{BASE}{public(rel)}">', text)
                for prop in ("og:title", "og:description", "og:url", "og:type", "og:site_name"):
                    self.assertIn(f'property="{prop}"', text)

    def test_json_ld_parses_and_names_the_right_types(self):
        for rel, text in self.html_pages.items():
            for block in SCRIPT.findall(text):
                with self.subTest(page=rel):
                    graph = json.loads(block)["@graph"]
                    types = [item["@type"] for item in graph]
                    if rel.startswith("sources/") and rel != "sources/index.html":
                        self.assertEqual(types[0], "VideoObject")
                        self.assertRegex(graph[0]["identifier"], r"^SYNTHETIC0[123]$")
                    if rel.startswith("concepts/") and rel != "concepts/index.html":
                        self.assertEqual(types[0], "Article")
                    if rel.endswith("/index.html") or rel == "index.html":
                        self.assertIn(types[0], ("CollectionPage", "WebSite"))
                    if rel.count("/") >= 1 and len(graph) > 1:
                        self.assertEqual(types[1], "BreadcrumbList")

    def test_a_source_page_is_a_video_object_with_its_channel_and_its_video(self):
        graph = json.loads(SCRIPT.search(self.html_pages["sources/synthetic-autolyse-walkthrough.html"]).group(1))["@graph"]
        video = graph[0]
        self.assertEqual(video["@type"], "VideoObject")
        self.assertEqual(video["identifier"], "SYNTHETIC01")
        self.assertEqual(video["author"], {"@type": "Organization", "name": "Example Kitchen"})
        self.assertEqual(video["duration"], "PT12M40S")
        self.assertEqual(video["uploadDate"], "2026-03-04")

    def test_the_sitemap_lists_every_page_at_the_base_url(self):
        root = ET.fromstring(self.pages["sitemap.xml"])
        locs = {node.text for node in root.iter("{" + build_site.SITEMAP_NAMESPACE + "}loc")}
        expected = {BASE + public(rel) for rel in self.html_pages if rel != "404.html"}
        self.assertEqual(locs, expected)

    def test_the_search_index_lists_every_page_once(self):
        listed = [page["path"] for page in json.loads(self.pages["search-index.json"])["pages"]]
        self.assertEqual(sorted(listed), sorted(rel for rel in self.html_pages if rel != "404.html"))

    def test_raw_transcripts_are_never_published(self):
        for rel, text in self.pages.items():
            with self.subTest(file=rel):
                self.assertNotIn("RAW-TRANSCRIPT-MARKER", text)
                self.assertNotIn("raw/", text)
                self.assertNotEqual(Path(rel).parts[0], "raw")

    def test_no_url_leaves_the_site_except_to_a_youtube_video(self):
        for rel, text in self.pages.items():
            if rel == "assets/search.js":  # its two YouTube prefixes are literals; the static test below reads that file
                continue
            for found in URL.findall(text):
                with self.subTest(file=rel, url=found):
                    self.assertTrue(found.startswith(ALLOWED_PREFIXES), found)

    def test_every_src_href_and_css_url_in_a_page_stays_on_the_site_or_goes_to_a_youtube_video(self):
        for rel, text in self.html_pages.items():
            for target in references(text):
                with self.subTest(file=rel, reference=target):
                    self.assertEqual(reference_problem(target), "", target)
        for target in css_urls(self.pages["assets/site.css"]):
            with self.subTest(file="assets/site.css", reference=target):
                self.assertEqual(reference_problem(target), "", target)

    def test_a_source_page_names_its_channel_and_links_its_video(self):
        text = self.html_pages["sources/synthetic-autolyse-walkthrough.html"]
        self.assertIn('href="../channels/example-kitchen.html">Example Kitchen</a>', text)
        self.assertIn('href="https://www.youtube.com/watch?v=SYNTHETIC01"', text)

    def test_a_channel_page_lists_its_own_videos_and_no_others(self):
        text = self.html_pages["channels/example-kitchen.html"]
        self.assertIn("Autolyse walkthrough (synthetic)", text)
        self.assertIn("Bulk fermentation basics (synthetic)", text)
        self.assertNotIn("Dutch oven review (synthetic)", text)

    def test_related_links_point_at_pages_not_at_bundle_files(self):
        for rel, text in self.html_pages.items():
            for target in ATTRIBUTE.findall(text):
                with self.subTest(page=rel, href=target):
                    self.assertFalse(target.endswith(".md"), target)

    def test_the_base_url_is_not_written_into_the_code(self):
        other = "http://localhost:8000/"
        with tempfile.TemporaryDirectory() as tmp:
            build_site.build(BUNDLE, Path(tmp) / "site", other)
            robots = (Path(tmp) / "site" / "robots.txt").read_text(encoding="utf-8")
            sitemap = (Path(tmp) / "site" / "sitemap.xml").read_text(encoding="utf-8")
            everything = "".join(p.read_text(encoding="utf-8") for p in files_under(Path(tmp) / "site")
                                 if p.suffix in (".html", ".xml", ".txt", ".json"))
        self.assertIn("Sitemap: http://localhost:8000/sitemap.xml", robots)
        self.assertIn("<loc>http://localhost:8000/concepts/autolyse.html</loc>", sitemap)
        self.assertNotIn("example-owner.github.io", everything)

    def test_a_hostile_title_is_escaped_in_the_page_and_its_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = copy_bundle(Path(tmp))
            hostile = "</script><img src=x onerror=alert(1)>"
            edit(bundle, "concepts/proofing.md", lambda t: t.replace('title: "Proofing"', f'title: "{hostile}"'))
            build_site.build(bundle, Path(tmp) / "site", BASE)
            text = (Path(tmp) / "site" / "concepts" / "proofing.html").read_text(encoding="utf-8")
        self.assertNotIn("<img src=x", text)
        self.assertNotIn("</script><img", text)
        self.assertIn("&lt;img src=x", text)
        for block in SCRIPT.findall(text):
            json.loads(block)

    def test_a_link_to_a_web_page_in_a_body_becomes_plain_text(self):
        link = build_site.link_for("concepts/a.md", "concepts/a.html", {})
        html_text = build_site.render(
            "See [a page](https://example.com/x) and [a video](https://www.youtube.com/watch?v=SYNTHETIC01).", link, 2)
        self.assertNotIn("example.com", html_text)
        self.assertIn("a page", html_text)
        self.assertIn('href="https://www.youtube.com/watch?v=SYNTHETIC01"', html_text)

    def test_raw_html_in_a_body_is_text(self):
        html_text = build_site.render("<script>alert(1)</script> and *bold*", build_site.link_for("a.md", "a.html", {}), 2)
        self.assertNotIn("<script>", html_text)
        self.assertIn("&lt;script&gt;", html_text)
        self.assertIn("<em>bold</em>", html_text)

    def test_iso_durations_read_minutes_and_hours(self):
        self.assertEqual(build_site.iso_duration("12:40"), "PT12M40S")
        self.assertEqual(build_site.iso_duration("1:02:03"), "PT1H2M3S")
        self.assertEqual(build_site.iso_duration("0:44:40"), "PT44M40S")


class RefusalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_a_bundle_that_fails_its_check_is_not_built(self):
        bundle = copy_bundle(self.root)
        edit(bundle, "concepts/autolyse.md", lambda t: t + "\n[x](missing.md)\n")
        with self.assertRaises(build_site.SiteError) as caught:
            build_site.build(bundle, self.root / "site", BASE)
        self.assertIn("dangling link", str(caught.exception))
        self.assertFalse((self.root / "site").exists())

    def test_an_output_directory_that_is_not_empty_is_refused(self):
        (self.root / "site").mkdir()
        (self.root / "site" / "keep.txt").write_text("mine", encoding="utf-8")
        with self.assertRaises(build_site.SiteError):
            build_site.build(BUNDLE, self.root / "site", BASE)
        self.assertEqual((self.root / "site" / "keep.txt").read_text(encoding="utf-8"), "mine")

    def test_an_output_directory_inside_the_bundle_is_refused(self):
        bundle = copy_bundle(self.root)
        with self.assertRaises(build_site.SiteError):
            build_site.build(bundle, bundle / "site", BASE)
        self.assertFalse((bundle / "site").exists())

    def test_a_symbolic_link_stops_the_build_before_anything_is_written(self):
        bundle = copy_bundle(self.root)
        os.symlink(bundle / "index.md", bundle / "concepts" / "alias.md")
        with self.assertRaises(build_site.SiteError):
            build_site.build(bundle, self.root / "site", BASE)
        self.assertFalse((self.root / "site").exists())

    def test_a_base_url_that_is_not_https_or_localhost_is_refused(self):
        for bad in ("javascript:alert(1)", "http://example.com/", "https://u:p@x.example/", "https://x.example/?q=1",
                    'https://x.example/"', "https://x.example/ a", "", "https://"):
            with self.subTest(url=bad):
                with self.assertRaises(build_site.SiteError):
                    build_site.normalize_base(bad)
        self.assertEqual(build_site.normalize_base("http://localhost:8000"), "http://localhost:8000/")

    def test_a_tag_that_is_not_a_plain_word_is_refused_by_build_itself(self):
        # The bundle check is relaxed here, so build()'s own tag rule is the only thing that refuses the bundle.
        for bad in ("../../x", "/abs", "a/b", "Bread"):
            with self.subTest(tag=bad):
                bundle = copy_bundle(self.root / "tag")
                edit(bundle, "concepts/proofing.md", lambda t, bad=bad: t.replace("tags: [bread, proofing, baking]",
                                                                                  f'tags: ["{bad}"]'))
                out = self.root / "site"
                with mock.patch.object(check_kb, "check", return_value=[]):
                    with self.assertRaises(build_site.SiteError) as caught:
                        build_site.build(bundle, out, BASE)
                self.assertIn("is not a lowercase word with hyphens", str(caught.exception))
                self.assertFalse(out.exists())
                shutil.rmtree(self.root / "tag")

    def test_a_tag_path_that_climbs_out_of_the_output_is_refused_when_the_tag_rule_is_relaxed_too(self):
        # With okf.TAG relaxed as well, only the containment check stands between the tag and the file system.
        bundle = copy_bundle(self.root)
        edit(bundle, "concepts/proofing.md", lambda t: t.replace("tags: [bread, proofing, baking]", 'tags: ["../../escaped-probe"]'))
        out = self.root / "site"
        with mock.patch.object(check_kb, "check", return_value=[]), mock.patch.object(okf, "TAG", re.compile(r".+")):
            with self.assertRaises(build_site.SiteError) as caught:
                build_site.build(bundle, out, BASE)
        self.assertIn("outside the output directory", str(caught.exception))
        self.assertFalse(out.exists())
        self.assertFalse((self.root / "escaped-probe.html").exists())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["bundle"])

    def test_a_tag_that_is_a_plain_word_still_builds_when_the_check_is_relaxed(self):
        bundle = copy_bundle(self.root)
        edit(bundle, "concepts/proofing.md", lambda t: t.replace("tags: [bread, proofing, baking]", 'tags: ["fresh-bread"]'))
        with mock.patch.object(check_kb, "check", return_value=[]):
            build_site.build(bundle, self.root / "site", BASE)
        self.assertTrue((self.root / "site" / "tags" / "fresh-bread.html").is_file())

    def test_the_pages_url_comes_from_the_repository_when_no_base_is_given(self):
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_REPOSITORY"}
        out = self.root / "site"
        with mock.patch.dict(os.environ, {**env, "GITHUB_REPOSITORY": "Owner/Repo"}, clear=True):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(build_site.main(["--bundle", str(BUNDLE), "--out", str(out)]), 0)
        robots = (out / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Sitemap: https://owner.github.io/Repo/sitemap.xml", robots)

    def test_without_a_base_url_or_a_repository_nothing_is_built(self):
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_REPOSITORY"}
        out = self.root / "site"
        err = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), redirect_stderr(err):
            self.assertEqual(build_site.main(["--bundle", str(BUNDLE), "--out", str(out)]), 1)
        self.assertIn("pass --base-url", err.getvalue())
        self.assertFalse(out.exists())

    def test_a_site_over_the_size_limit_is_refused_before_anything_is_written(self):
        out = self.root / "site"
        with mock.patch.object(build_site, "LIMIT_BYTES", 1000):
            with self.assertRaises(build_site.SiteError) as caught:
                build_site.build(BUNDLE, out, BASE)
        self.assertIn("over the 1000-byte limit", str(caught.exception))
        self.assertFalse(out.exists())

    def test_a_site_over_the_warning_size_is_built_with_a_warning(self):
        out = self.root / "site"
        err = io.StringIO()
        with mock.patch.object(build_site, "WARN_BYTES", 1), redirect_stderr(err), redirect_stdout(io.StringIO()):
            status = build_site.main(["--bundle", str(BUNDLE), "--out", str(out), "--base-url", BASE])
        self.assertEqual(status, 0)
        self.assertIn("warning: the site is", err.getvalue())
        self.assertTrue((out / "index.html").is_file())


class ScaleTest(unittest.TestCase):
    """Reads the clock, so it runs alone (test/run_suite.py SERIAL). The bound is 60 s; the build takes a few seconds."""

    COUNT = 5000

    def write_bundle(self, bundle: Path) -> None:
        (bundle / "concepts").mkdir(parents=True)
        (bundle / "entities").mkdir()
        (bundle / "sources").mkdir()
        (bundle / "index.md").write_text('---\ntitle: "Scale"\n---\n\n# Scale\n\nSynthetic.\n', encoding="utf-8")
        (bundle / "entities" / "index.md").write_text("# Entities\n", encoding="utf-8")
        listing = ["# Sources", ""]
        links = []
        for i in range(self.COUNT):
            video = f"SYN{i:08d}"
            listing.append(f"- [Video {i:05d}](video-{i:05d}.md) - a synthetic video.")
            links.append(f"- [Video {i:05d}](../sources/video-{i:05d}.md) - a synthetic video.")
            (bundle / "sources" / f"video-{i:05d}.md").write_text(
                f'---\ntype: source\ntitle: "Video {i:05d}"\ndescription: "Synthetic video number {i}."\n'
                f"youtube_id: {video}\nurl: \"https://www.youtube.com/watch?v={video}\"\nslug: video-{i:05d}\n"
                f"published: 2026-01-{1 + i % 28:02d}\nduration: \"5:00\"\nchannel: \"Channel {i % 10}\"\n"
                f"tags: [tag-{i % 20}, bread]\n---\n\nA synthetic summary, listed in [every video](../concepts/all-videos.md).\n\n## Quotes\n\n"
                f"- [0:00:30] \"Quote for video {i}.\"\n\n## Sources\n\n- [Watch](https://www.youtube.com/watch?v={video})\n",
                encoding="utf-8")
        (bundle / "sources" / "index.md").write_text("\n".join(listing) + "\n", encoding="utf-8")
        (bundle / "concepts" / "index.md").write_text("# Concepts\n\n- [All videos](all-videos.md) - every source.\n",
                                                       encoding="utf-8")
        (bundle / "concepts" / "all-videos.md").write_text(
            '---\ntype: concept\ntitle: "All videos"\ndescription: "Every synthetic video."\ntags: [bread]\n---\n\n'
            "Every video.\n\n## Sources\n\n" + "\n".join(links) + "\n", encoding="utf-8")

    def test_five_thousand_pages_check_and_build_in_under_a_minute(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle"
            self.write_bundle(bundle)
            started = time.monotonic()
            stats = build_site.build(bundle, Path(tmp) / "site", BASE)
            elapsed = time.monotonic() - started
            sitemap = (Path(tmp) / "site" / "sitemap.xml").read_text(encoding="utf-8")
        self.assertLess(elapsed, 60.0, f"the build took {elapsed:.1f} s")
        self.assertGreaterEqual(stats.pages, self.COUNT)
        self.assertEqual(sitemap.count("<loc>"), stats.pages)


class ReferenceRuleTest(unittest.TestCase):
    def test_relative_base_and_youtube_references_are_allowed(self):
        for target in ("../assets/site.css", "concepts/autolyse.html", "#main", "", f"{BASE}concepts/x.html",
                       "https://www.youtube.com/watch?v=SYNTHETIC01&t=760s", "https://youtu.be/SYNTHETIC01"):
            with self.subTest(target=target):
                self.assertEqual(reference_problem(target), "")

    def test_scheme_less_host_and_other_schemes_are_refused(self):
        for target in ("//cdn.example.net/lib.js", " //cdn.example.net/x", "\t//cdn.example.net/x", "\\\\cdn.example.net/x",
                       "/abs.js", "https://cdn.example.net/lib.js", "http://example.com/", "javascript:alert(1)",
                       "data:text/html,x", "https://www.youtube.com.evil.example/watch?v=SYNTHETIC01"):
            with self.subTest(target=target):
                self.assertNotEqual(reference_problem(target), "")

    def test_an_entity_encoded_scheme_less_host_is_refused(self):
        # A browser decodes character references in an attribute value before it reads the URL.
        for text in ('<script src="&#47;&#47;cdn.example.net/lib.js"></script>',
                     '<script src="&sol;&sol;cdn.example.net/lib.js"></script>',
                     '<img src="&#x2F;&#x2F;cdn.example.net/x.png">',
                     '<a href="&#47;&#47;cdn.example.net/x">x</a>'):
            with self.subTest(text=text):
                targets = references(text)
                self.assertEqual(len(targets), 1, targets)
                self.assertNotEqual(reference_problem(targets[0]), "", targets[0])

    def test_the_reader_finds_src_href_and_css_url_in_any_quoting(self):
        text = ('<script src="//cdn.example.net/a.js"></script><a href=\'https://example.com/\'>x</a>'
                '<img src=//cdn.example.net/b.png><style>body{background:url("//cdn.example.net/c.png")}</style>')
        self.assertEqual(references(text), ["//cdn.example.net/a.js", "https://example.com/", "//cdn.example.net/b.png",
                                            "//cdn.example.net/c.png"])


class QuoteShardTest(unittest.TestCase):
    """The shard writer's contract and the --validate-shards check: a good shard passes, each bad one is refused loudly."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.site = Path(tmp.name) / "site"
        self.quotes = [quote("Bread rises when the dough doubles in size.", 760),
                       quote("Brioche is an enriched dough.", 40, video="SYNTHETIC02")]
        write_shards(self.site, self.quotes)

    def validate(self, folder: Path = None) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = build_site.main(["--validate-shards", str(folder or self.site / "search")])
        return status, out.getvalue() + err.getvalue()

    def edit_shard(self, name: str, change) -> None:
        path = self.site / "search" / name
        path.write_text(json.dumps(change(json.loads(path.read_text(encoding="utf-8")))), encoding="utf-8")

    def test_the_writer_files_each_quote_under_its_words_first_letters(self):
        # "Bread rises when the dough doubles in size." and "Brioche is an enriched dough.", by their words' first letters
        keys = {"b", "br", "r", "ri", "w", "wh", "t", "th", "d", "do", "i", "in", "s", "si",
                "is", "a", "an", "e", "en"}
        self.assertEqual(sorted(p.name for p in (self.site / "search").iterdir()), sorted(k + ".json" for k in keys))
        br = json.loads((self.site / "search" / "br.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(e["s"] for e in br), ["Bread rises when the dough doubles in size.",
                                                       "Brioche is an enriched dough."])

    def test_a_good_shard_directory_is_accepted(self):
        status, text = self.validate()
        self.assertEqual(status, 0, text)
        self.assertIn("all well formed", text)

    def test_an_empty_search_folder_is_accepted_and_means_page_search_only(self):
        empty = self.site.parent / "empty"
        empty.mkdir()
        self.assertEqual(self.validate(empty)[0], 0)

    def test_a_bad_shard_name_is_refused(self):
        for bad in ("Br.json", "abc.json", "b-r.json", "br.JSON", "1a.json", "br.json.bak"):
            with self.subTest(name=bad):
                folder = self.site.parent / f"names-{bad}"
                folder.mkdir()
                (folder / bad).write_text("[]", encoding="utf-8")
                status, text = self.validate(folder)
                self.assertEqual(status, 1, text)
                self.assertIn(f"{bad}: a shard is named", text)

    def test_a_snippet_over_300_characters_is_refused(self):
        self.edit_shard("br.json", lambda entries: [dict(entries[0], s="Bread " + "x" * 300)] + entries[1:])
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("s must be text of 1 to 300 characters", text)

    def test_a_javascript_or_other_site_link_is_refused(self):
        for bad in ("javascript:alert(1)", "https://evil.example/watch?v=SYNTHETIC01", "http://www.youtube.com/watch?v=SYNTHETIC01",
                    "https://www.youtube.com/watch?v=SYNTHETIC09"):
            with self.subTest(url=bad):
                self.edit_shard("br.json", lambda entries: [dict(entries[0], u=bad)] + entries[1:])
                status, text = self.validate()
                self.assertEqual(status, 1, text)
                self.assertIn("u must be the https://www.youtube.com/watch", text)

    def test_a_shard_nested_too_deeply_is_refused_by_name_not_by_a_traceback(self):
        (self.site / "search" / "br.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("br.json: nested too deeply to read", text)

    def test_a_shard_that_is_not_a_list_is_refused(self):
        (self.site / "search" / "br.json").write_text('{"s": "Bread"}', encoding="utf-8")
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("the shard is a JSON list of entries, not dict", text)

    def test_an_entry_with_a_key_the_contract_does_not_name_is_refused(self):
        self.edit_shard("br.json", lambda entries: [dict(entries[0], extra=1)] + entries[1:])
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("exactly the keys c, s, t, u, v", text)

    def test_a_bool_or_fractional_time_is_refused(self):
        for bad in (True, 1.5, -1):
            with self.subTest(t=bad):
                self.edit_shard("br.json", lambda entries: [dict(entries[0], t=bad)] + entries[1:])
                status, text = self.validate()
                self.assertEqual(status, 1, text)
                self.assertIn("t must be whole seconds", text)

    def test_a_quote_missing_from_a_shard_its_words_name_is_refused(self):
        (self.site / "search" / "do.json").unlink()  # "dough" and "doubles" name the do shard
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("a quote is missing from the shard(s) do.json", text)

    def test_a_quote_filed_under_a_word_it_does_not_start_is_refused(self):
        (self.site / "search" / "ze.json").write_text(
            json.dumps([quote("Bread rises when the dough doubles in size.", 760)]), encoding="utf-8")
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("no word of the snippet starts with 'ze'", text)

    def test_a_symbolic_link_shard_is_refused(self):
        target = self.site.parent / "elsewhere.json"
        target.write_text("[]", encoding="utf-8")
        (self.site / "search" / "zz.json").symlink_to(target)
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("zz.json", text)

    def test_a_directory_in_the_search_folder_is_not_a_shard(self):
        (self.site / "search" / "xy.json").mkdir()
        status, text = self.validate()
        self.assertEqual(status, 1, text)
        self.assertIn("not a regular file", text)

    def test_a_folder_that_is_not_there_is_refused(self):
        status, text = self.validate(self.site.parent / "absent")
        self.assertEqual(status, 1, text)
        self.assertIn("not a directory", text)

    def test_a_query_word_maps_to_the_shard_of_its_first_letters(self):
        self.assertEqual(build_site.shard_keys("bread"), ["b", "br"])
        self.assertEqual(build_site.shard_keys("b2x"), ["b"])
        self.assertEqual(build_site.shard_keys("2bread"), [])
        self.assertEqual(build_site.words("Dutch-oven, Crème brûlée!"), ["dutch", "oven", "creme", "brulee"])


@unittest.skipUnless(shutil.which("node"), "node is not on PATH: the search script is run under node when it is installed")
class SearchScriptNodeTest(unittest.TestCase):
    """assets/search.js run under node with a fake document, against a site built from the fixture with generated shards."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name) / "base"
        build_site.build(BUNDLE, cls.base, BASE)
        cls.driver = Path(cls.tmp.name) / "driver.js"
        cls.driver.write_text(DRIVER, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def site_with(self, name: str, quotes=None, raw=None) -> Path:
        """A copy of the built site, with generated shards or with the shard file contents raw (name -> JSON text)."""
        site = Path(tempfile.mkdtemp(dir=self.tmp.name)) / "site"
        shutil.copytree(self.base, site)
        if quotes is not None:
            write_shards(site, quotes)
        for filename, text in (raw or {}).items():
            (site / "search").mkdir(exist_ok=True)
            (site / "search" / filename).write_text(text, encoding="utf-8")
        return site

    def run_search(self, site: Path, query: str) -> dict:
        result = subprocess.run([shutil.which("node"), str(self.driver), str(site), str(SEARCH_JS), query],
                                capture_output=True, text=True, timeout=60, env={"PATH": os.environ.get("PATH", "")})
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_a_quote_shows_its_snippet_time_channel_and_a_link_to_the_video_at_that_time(self):
        site = self.site_with("quotes", quotes=[quote("Bread rises when the dough doubles in size.", 760)])
        found = self.run_search(site, "bread")
        self.assertEqual(found["before"], 0, "nothing is fetched before the user types")
        self.assertEqual(found["fetched"], ["search/br.json"], "one shard, for the first letters, and no page search")
        self.assertEqual(len(found["items"]), 1)
        item = found["items"][0]
        self.assertIn("“Bread rises when the dough doubles in size.”", item["text"])
        self.assertIn("12:40", item["text"])
        self.assertIn("Example Kitchen", item["text"])
        self.assertEqual(item["links"], [{"text": "Watch at 12:40",
                                          "href": "https://www.youtube.com/watch?v=SYNTHETIC01&t=760s"}])
        self.assertFalse(found["hidden"])

    def test_a_one_letter_query_fetches_the_one_letter_shard(self):
        site = self.site_with("quotes", quotes=[quote("Bread rises when the dough doubles in size.", 760)])
        self.assertEqual(self.run_search(site, "b")["fetched"], ["search/b.json"])

    def test_a_snippet_with_markup_is_text_and_a_link_that_is_not_youtube_is_not_shown(self):
        entries = [quote("<img src=x onerror=alert(1)> bread", 5),
                   dict(quote("bread", 6), u="javascript:alert(1)"),
                   dict(quote("bread", 7), u="https://evil.example/watch?v=SYNTHETIC01"),
                   dict(quote("bread", 8), t="8")]
        site = self.site_with("markup", raw={"br.json": json.dumps(entries)})
        found = self.run_search(site, "bread")
        self.assertEqual(len(found["items"]), 1, found)
        self.assertIn("<img src=x onerror=alert(1)> bread", found["items"][0]["text"])
        self.assertTrue(all(link["href"].startswith("https://www.youtube.com/") for link in found["items"][0]["links"]))

    def test_a_snippet_of_200_emoji_is_accepted_by_the_check_and_kept_by_the_script(self):
        # 206 code points, so the check (which counts code points) accepts it; 406 UTF-16 units, so a script that counts
        # UTF-16 units would drop it. The script must count code points as well.
        snippet = "bread " + "\U0001F600" * 200
        site = self.site_with("emoji", quotes=[quote(snippet, 9)])
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = build_site.main(["--validate-shards", str(site / "search")])
        self.assertEqual(status, 0, out.getvalue() + err.getvalue())
        found = self.run_search(site, "bread")
        kept = [item for item in found["items"] if snippet in item["text"]]
        self.assertEqual(len(kept), 1, found)
        self.assertEqual(kept[0]["links"], [{"text": "Watch at 0:09",
                                             "href": "https://www.youtube.com/watch?v=SYNTHETIC01&t=9s"}])

    def test_a_missing_shard_is_not_an_error_and_the_search_falls_back_to_pages(self):
        site = self.site_with("none")
        found = self.run_search(site, "dutch")
        self.assertEqual(found["fetched"], ["search/du.json", "search-index.json"])
        self.assertFalse(found["hidden"])
        self.assertTrue(any("dutch-oven.html" in link["href"] for item in found["items"] for link in item["links"]), found)
        self.assertFalse(any("Watch at" in link["text"] for item in found["items"] for link in item["links"]))

    def test_a_shard_with_no_matching_quote_falls_back_to_page_search(self):
        site = self.site_with("other", raw={"br.json": json.dumps([quote("Brioche is an enriched dough.", 40)])})
        found = self.run_search(site, "bread")
        self.assertEqual(found["fetched"], ["search/br.json", "search-index.json"])
        self.assertTrue(found["items"], "the pages mention bread")
        self.assertFalse(any("Watch at" in link["text"] for item in found["items"] for link in item["links"]))

    def test_every_request_the_script_makes_is_a_relative_path(self):
        site = self.site_with("quotes", quotes=[quote("Bread rises when the dough doubles in size.", 760)])
        for query in ("bread", "dutch"):
            for url in self.run_search(site, query)["fetched"]:
                with self.subTest(query=query, url=url):
                    self.assertFalse(url.startswith(("/", "//")) or "://" in url, url)


class SearchScriptStaticTest(unittest.TestCase):
    """What the script contains, read without running it: no HTML sink, no eval, no third-party URL, relative fetches."""

    def setUp(self):
        self.js = SEARCH_JS.read_text(encoding="utf-8")

    def test_the_script_has_no_html_sink_no_eval_and_no_document_write(self):
        for token in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                      "Function(", "setTimeout(\"", "setInterval(\"", "import ", "require(", "srcdoc", "javascript:"):
            with self.subTest(token=token):
                self.assertNotIn(token, self.js)

    def test_the_only_hosts_the_script_names_are_youtube(self):
        # A scheme-less //host counts too: a browser reads it as a request to that host. A JS-escaped slash in any
        # spelling is a slash to the browser, so it is read as one before the scan.
        self.assertLessEqual(script_hosts(ESCAPED_SLASH.sub("/", self.js)), {"www.youtube.com", "youtu.be"})

    def test_the_only_urls_in_the_script_are_the_youtube_prefixes(self):
        for found in re.findall(r"https?://[^\s\"']*", ESCAPED_SLASH.sub("/", self.js)):
            with self.subTest(url=found):
                self.assertIn(found, ("https://www.youtube.com/", "https://youtu.be/"))

    def test_the_host_scan_sees_a_scheme_less_host_and_a_scheme_one(self):
        self.assertEqual(script_hosts('fetch("//cdn.example.net/lib.js")'), {"cdn.example.net"})
        self.assertEqual(script_hosts('var u = "https://cdn.example.net/x";'), {"cdn.example.net"})

    def test_the_host_scan_sees_a_js_escaped_scheme_less_host_once_the_escaped_slash_is_read_as_a_slash(self):
        self.assertEqual(script_hosts(ESCAPED_SLASH.sub("/", r'fetch("\/\/cdn.example.net/lib.js")')), {"cdn.example.net"})

    def test_every_fetch_is_a_relative_path_under_the_data_root(self):
        arguments = re.findall(r"\bfetch\(([^)]*)\)", self.js)
        self.assertEqual(len(arguments), 2, "the search index and the shard, and nothing else")
        for argument in arguments:
            with self.subTest(argument=argument):
                self.assertTrue(argument.startswith("root + "), argument)
                self.assertNotIn("//", argument)
                self.assertNotIn("http", argument)

    def test_results_are_built_with_text_nodes_and_a_link_target_that_is_checked_first(self):
        self.assertGreaterEqual(self.js.count("textContent"), 4)
        self.assertIn("link.href = entry.u", self.js)
        self.assertIn("VIDEO_PREFIXES.some", self.js)


def escape_of(spelling: str) -> str:
    """A backslash and a spelling of a slash. Built from chr(92), so no escape is typed in the source."""
    return chr(92) + spelling


class SearchScriptEscapedSlashTest(unittest.TestCase):
    """Each spelling of a JS-escaped slash is read as a slash, so a foreign host written with it is seen and refused."""

    def setUp(self):
        self.js = SEARCH_JS.read_text(encoding="utf-8")

    def assertForeignHostSeenAndRefused(self, slash: str) -> None:
        # Added to the real script: a scheme-less host and an https: URL, each slash spelled as given.
        text = (self.js + '\nfetch("' + slash + slash + 'evil.example/lib.js");'
                + '\nvar u = "https:' + slash + slash + 'evil.example/x";')
        hosts = script_hosts(ESCAPED_SLASH.sub("/", text))
        self.assertIn("evil.example", hosts)
        self.assertEqual(hosts - {"www.youtube.com", "youtu.be"}, {"evil.example"})
        found = re.findall(r"https?://[^\s\"']*", ESCAPED_SLASH.sub("/", text))
        foreign = {url for url in found if not url.startswith(("https://www.youtube.com/", "https://youtu.be/"))}
        self.assertEqual(foreign, {"https://evil.example/x"})

    def test_a_lowercase_u002f_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("u002f"))

    def test_an_uppercase_u002F_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("u002F"))

    def test_an_x2f_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("x2f"))

    def test_a_u_brace_2f_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("u{2f}"))

    def test_a_u_brace_002f_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("u{002f}"))

    def test_an_octal_057_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("057"))

    def test_an_escaped_slash_is_read_as_a_slash(self):
        self.assertForeignHostSeenAndRefused(escape_of("/"))


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text = (EXAMPLE / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        self.doc = parse(self.text)

    def test_the_workflow_grants_nothing_at_the_top_and_each_job_only_what_it_needs(self):
        self.assertEqual(self.doc["permissions"], {})
        self.assertEqual(self.doc["jobs"]["build"]["permissions"], {"contents": "read", "pages": "read"})
        self.assertEqual(self.doc["jobs"]["deploy"]["permissions"], {"pages": "write", "id-token": "write"})

    def test_it_runs_when_dispatched(self):
        self.assertIn("workflow_dispatch", self.doc["on"])

    def test_every_action_is_pinned_by_a_full_commit_sha(self):
        # The exact list, not a count: a new action is a deliberate change here, with its pin named.
        uses = re.findall(r"^\s*(?:- )?uses: (\S+)", self.text, re.M)
        self.assertEqual(sorted(uses), sorted([
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",  # v7.0.1: build
            "actions/configure-pages@45bfe0192ca1faeb007ade9deae92b16b8254a0d",  # v6.0.0: build
            "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333",  # v8.0.2: build (raw dataset)
            "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9",  # v7.0.2: fetch-raw (raw dataset)
            "actions/upload-pages-artifact@fc324d3547104276b827a68afc52ff2a11cc49c9",  # v5.0.0: build
            "actions/deploy-pages@368f82528645a54fb793d4d04e342629a3f51346",  # v5.0.1: deploy
        ]))
        for reference in uses:
            with self.subTest(uses=reference):
                self.assertRegex(reference, r"@[0-9a-f]{40}$")

    def test_no_expression_is_written_into_a_run_script(self):
        for job in self.doc["jobs"].values():
            for step in job["steps"]:
                with self.subTest(step=step.get("name", "")):
                    self.assertNotIn("${{", step.get("run", ""))

    def test_the_checkout_keeps_no_credentials(self):
        checkout = self.doc["jobs"]["build"]["steps"][0]
        self.assertEqual(str(checkout["with"]["persist-credentials"]).lower(), "false")


if __name__ == "__main__":
    unittest.main()
