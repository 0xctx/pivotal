"""Builds the static site for an OKF bundle: HTML pages, a sitemap, robots.txt, a 404 and a search index. Stdlib only.

python3 build_site.py [--bundle DIR] [--out DIR] [--base-url URL]
python3 build_site.py --validate-shards DIR   checks the quote shards in DIR (search/) and builds nothing

The bundle is checked first (check_kb.check), and a bundle with any problem is not built. Only the root index.md and the
folders concepts/, entities/ and sources/ are published: raw/ and every other file is never read into the site, linked
or copied. The base URL is --base-url; without it, the Pages URL of GITHUB_REPOSITORY (https://OWNER.github.io/REPO/).
Nothing in the site is hard-coded to an address: the one URL namespace in the output is the JSON-LD context and the
sitemap's, and every other link is inside the site or goes to a YouTube video.

Nothing is written until every page is rendered and the site fits LIMIT_BYTES. A site over WARN_BYTES is built, with a
warning. The output directory must be new or empty and must not be inside the bundle.
"""

import argparse
import html
import json
import os
import posixpath
import re
import stat
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

import check_kb
import okf

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"
WARN_BYTES = 500 * 1024 * 1024
LIMIT_BYTES = 1024 ** 3
SEARCH_TEXT_CHARS = 1000
DESCRIPTION_CHARS = 160
RELATED_MAX = 8
TAG_FANOUT = 60  # the pages per tag a page looks at when it ranks related pages by shared tags
DEFAULT_SITE = "Knowledge base"
SECTION_NAMES = {"concepts": "Concepts", "entities": "Entities", "sources": "Sources"}
SCHEMA_CONTEXT = "https://schema.org"
SITEMAP_NAMESPACE = "http://www.sitemaps.org/schemas/sitemap/0.9"
PAGES_REPOSITORY = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100})$")
INLINE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    r"|\[(?P<label>[^\]\n]*)\]\((?P<target>[^)\s]*)\)"
    r"|\*\*(?P<strong>[^*\n]+)\*\*"
    r"|(?<![\w*])\*(?P<em>[^*\n]+)\*(?![\w*])"
    r"|(?<![\w_])_(?P<under>[^_\n]+)_(?![\w_])"
)
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
RULE = re.compile(r"^ {0,3}(-{3,}|\*{3,}|_{3,})\s*$")
BULLET = re.compile(r"^[ \t]*[-*][ \t]+(.*)$")
NUMBERED = re.compile(r"^[ \t]*\d{1,9}[.)][ \t]+(.*)$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# The quote shards, written at deploy time under search/ (the contract is in README.md, "Quote shards").
SHARD_NAME = re.compile(r"^[a-z]{1,2}\.json$")
SHARD_KEY = re.compile(r"^[a-z]{1,2}$")
SHARD_FIELDS = ("c", "s", "t", "u", "v")  # the keys of an entry, in sorted order
SHARD_SNIPPET_CHARS = 300
SHARD_MAX_SECONDS = 359999
SHARD_MAX_BYTES = 20 * 1024 * 1024
SHARD_URL_PREFIXES = ("https://www.youtube.com/", "https://youtu.be/")


class SiteError(Exception):
    """A build that is refused: a bad base URL, a bad output directory, a failing bundle, or a site over the limit."""


@dataclass
class Item:
    out: str  # the path of the page under the site, e.g. "concepts/autolyse.html"
    kind: str  # home, index, concept, entity, source, tags, tag, channels, channel
    title: str  # the page's own name, as its heading and in the search index
    page_title: str  # the text of the <title> element: unique across the site
    description: str
    body: str  # the HTML of the main content
    text: str  # plain text for the search index
    tags: list = field(default_factory=list)
    channel: str = ""
    dates: dict = field(default_factory=dict)  # created, published, updated, as ISO dates
    duration: str = ""
    video: str = ""  # the YouTube id of a source page
    crumbs: list = field(default_factory=list)  # (name, out) from the home page to this page, the last one this page
    related: list = field(default_factory=list)  # (title, out)
    rel: str = ""  # the bundle path, "" for a generated page


@dataclass
class Stats:
    pages: int = 0
    files: int = 0
    bytes: int = 0


class TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def plain(markup: str, limit: int) -> str:
    reader = TextOnly()
    reader.feed(markup)
    return " ".join(" ".join(reader.parts).split())[:limit].rstrip()


def normalize_base(url) -> str:
    """The base URL with exactly one trailing slash: https, or http for localhost only; no query, fragment or credentials."""
    if not isinstance(url, str) or not url or len(url) > 300 or re.search(r"[\s\"'<>\\]", url):
        raise SiteError("the base URL is not a plain URL")
    try:
        parts = urlsplit(url)
        parts.port  # raises ValueError for a port that is not a number
    except ValueError as exc:
        raise SiteError(f"the base URL {url!r} does not parse") from exc
    local = parts.hostname in ("localhost", "127.0.0.1")
    secure = parts.scheme == "https" or (parts.scheme == "http" and local)
    if not secure or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise SiteError(f"the base URL {url!r} must be https (http for localhost), with no query, fragment or credentials")
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}/"


def pages_url(repository: str) -> str:
    """The default Pages URL of a repository named OWNER/REPO (a project site on github.io)."""
    match = PAGES_REPOSITORY.match(repository)
    if match is None or match.group(2) in (".", ".."):
        raise SiteError(f"GITHUB_REPOSITORY {repository!r} is not OWNER/REPO: pass --base-url")
    return f"https://{match.group(1).lower()}.github.io/{match.group(2)}/"


def out_path(rel: str) -> str:
    return rel[:-3] + ".html"


def public_path(out: str) -> str:
    """The URL path of an output file: its folder for an index page, the file itself otherwise."""
    if out == "index.html":
        return ""
    if out.endswith("/index.html"):
        return out[: -len("index.html")]
    return out


def href(current: str, target: str) -> str:
    return posixpath.relpath(target, posixpath.dirname(current) or ".")


def closing_fence(line: str, marker: str) -> bool:
    return re.fullmatch(r" {0,3}" + re.escape(marker[0]) + "{" + str(len(marker)) + r",}\s*", line) is not None


def inline(text: str, link) -> str:
    """One line of inline Markdown as HTML. Text is escaped; ``link(target, label)`` makes each link."""
    parts = []
    pos = 0
    for match in INLINE.finditer(text):
        parts.append(html.escape(text[pos:match.start()]))
        pos = match.end()
        if match.group("code") is not None:
            parts.append(f"<code>{html.escape(match.group('code'))}</code>")
        elif match.group("label") is not None:
            parts.append(link(match.group("target"), match.group("label")))
        elif match.group("strong") is not None:
            parts.append(f"<strong>{html.escape(match.group('strong'))}</strong>")
        else:
            emphasis = match.group("em") if match.group("em") is not None else match.group("under")
            parts.append(f"<em>{html.escape(emphasis)}</em>")
    parts.append(html.escape(text[pos:]))
    return "".join(parts)


def render(text: str, link, floor: int) -> str:
    """A Markdown body as HTML: headings (never above level ``floor``), paragraphs, lists, quotes, rules, code blocks.

    Raw HTML in the source is text, not markup. Nothing here fetches anything.
    """
    out: list[str] = []
    para: list[str] = []
    lines = text.split("\n")
    i = 0

    def flush() -> None:
        if para:
            out.append(f"<p>{inline(' '.join(para), link)}</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        fence = FENCE.match(line)
        if fence:
            flush()
            marker = fence.group(1)
            code = []
            i += 1
            while i < len(lines) and not closing_fence(lines[i], marker):
                code.append(lines[i])
                i += 1
            i += 1
            body = html.escape("\n".join(code))
            out.append(f"<pre><code>{body}</code></pre>")
            continue
        heading = HEADING.match(line)
        if heading:
            flush()
            level = min(6, max(floor, len(heading.group(1))))
            label = heading.group(2)
            out.append(f'<h{level} id="{html.escape(okf.slug(label))}">{inline(label, link)}</h{level}>')
            i += 1
            continue
        if RULE.match(line):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if line.startswith(">"):
            flush()
            quoted = []
            while i < len(lines) and lines[i].startswith(">"):
                quoted.append(re.sub(r"^> ?", "", lines[i]))
                i += 1
            inner = render("\n".join(quoted), link, floor)
            out.append(f"<blockquote>{inner}</blockquote>")
            continue
        kind = BULLET if BULLET.match(line) else NUMBERED if NUMBERED.match(line) else None
        if kind is not None:
            flush()
            items: list[str] = []
            while i < len(lines):
                match = kind.match(lines[i])
                if match:
                    items.append(match.group(1).strip())
                elif lines[i].startswith(" ") and lines[i].strip() and items:
                    items[-1] += " " + lines[i].strip()
                else:
                    break
                i += 1
            tag = "ul" if kind is BULLET else "ol"
            rows = "".join(f"<li>{inline(item, link)}</li>" for item in items)
            out.append(f"<{tag}>{rows}</{tag}>")
            continue
        if not line.strip():
            flush()
            i += 1
            continue
        para.append(line.strip())
        i += 1
    flush()
    return "".join(out)


def link_for(current: str, current_out: str, targets: dict):
    """The link function render() calls: a YouTube video link, a link to a page of the site, or else plain text."""
    def make(target: str, label: str) -> str:
        text = html.escape(label)
        how, value = okf.classify(current, target)
        if how == "external" and okf.youtube_video_id(target) is not None:
            return f'<a href="{html.escape(target)}" rel="noopener">{text}</a>'
        if how == "local" and value in targets:
            fragment = target[target.index("#"):] if "#" in target else ""
            return f'<a href="{html.escape(href(current_out, targets[value]) + fragment)}">{text}</a>'
        return text
    return make


def watch_url(video: str) -> str:
    return f"https://www.youtube.com/watch?v={video}"


def iso_duration(value: str) -> str:
    """M:SS or H:MM:SS as an ISO 8601 duration, PT12M40S for 12:40."""
    parts = [int(p) for p in value.split(":")]
    hours, minutes, seconds = ([0] * (3 - len(parts))) + parts
    return "PT" + (f"{hours}H" if hours else "") + (f"{minutes}M" if minutes or hours else "") + f"{seconds}S"


def crumb_html(crumbs: list, current: str) -> str:
    cells = []
    for name, target in crumbs[:-1]:
        cells.append(f'<li><a href="{html.escape(href(current, target))}">{html.escape(name)}</a></li>')
    if crumbs:
        cells.append(f'<li aria-current="page">{html.escape(crumbs[-1][0])}</li>')
    return f'<nav aria-label="Breadcrumb"><ol class="crumbs">{"".join(cells)}</ol></nav>' if len(cells) > 1 else ""


def structured(item: Item, base: str, site: str) -> dict:
    """The JSON-LD of a page: its primary item and, when it has a trail, the BreadcrumbList."""
    canonical = base + public_path(item.out)
    if item.kind == "home":
        primary: dict = {"@type": "WebSite", "name": site, "url": base}
    elif item.kind == "source":
        primary = {"@type": "VideoObject", "name": item.title, "description": item.description, "url": canonical,
                   "identifier": item.video, "sameAs": [watch_url(item.video)], "keywords": ", ".join(item.tags)}
        if "published" in item.dates:
            primary["uploadDate"] = item.dates["published"]
        if item.duration:
            primary["duration"] = iso_duration(item.duration)
        if item.channel:
            primary["author"] = {"@type": "Organization", "name": item.channel}
    elif item.kind in ("concept", "entity"):
        primary = {"@type": "Article", "headline": item.title, "description": item.description, "url": canonical,
                   "keywords": ", ".join(item.tags),
                   "isPartOf": {"@type": "WebSite", "name": site, "url": base}}
        if "created" in item.dates:
            primary["datePublished"] = item.dates["created"]
    else:
        primary = {"@type": "CollectionPage", "name": item.title, "description": item.description, "url": canonical}
    if "updated" in item.dates:
        primary["dateModified"] = item.dates["updated"]
    graph = [primary]
    if len(item.crumbs) > 1:
        elements = [{"@type": "ListItem", "position": n, "name": name, "item": base + public_path(target)}
                    for n, (name, target) in enumerate(item.crumbs, 1)]
        graph.append({"@type": "BreadcrumbList", "itemListElement": elements})
    return {"@context": SCHEMA_CONTEXT, "@graph": graph}


def script_json(data: dict) -> str:
    """JSON that cannot close its <script> element: the three characters that could are written as escapes."""
    text = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{page_title}</title>
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical}">
<meta property="og:title" content="{page_title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<meta property="og:type" content="{og_type}">
<meta property="og:site_name" content="{site}">
<link rel="stylesheet" href="{root}assets/site.css">
<script type="application/ld+json">{structured}</script>
<script src="{root}assets/search.js" defer></script>
</head>
<body>
<header class="site-header">
<a class="home" href="{root}index.html">{site}</a>
<form id="search" role="search" data-root="{root}">
<label for="search-input">Search</label>
<input id="search-input" type="search" autocomplete="off">
<ul id="search-results"></ul>
</form>
</header>
{crumbs}
<main>
{main}
</main>
<footer class="site-footer"><p>Built from an OKF bundle. Source pages summarise videos and link to them; no transcript is published.</p></footer>
</body>
</html>
"""


def page_html(item: Item, base: str, site: str) -> str:
    root = "../" * item.out.count("/")
    canonical = base + public_path(item.out)
    og_type = "article" if item.kind in ("concept", "entity", "source") else "website"
    related = ""
    if item.related:
        rows = "".join(f'<li><a href="{html.escape(href(item.out, target))}">{html.escape(name)}</a></li>'
                       for name, target in item.related)
        related = f'<aside><nav aria-label="Related"><h2>Related</h2><ul>{rows}</ul></nav></aside>'
    return PAGE.format(
        page_title=html.escape(item.page_title), description=html.escape(item.description, quote=True),
        canonical=html.escape(canonical, quote=True), og_type=og_type, site=html.escape(site), root=root,
        structured=script_json(structured(item, base, site)), crumbs=crumb_html(item.crumbs, item.out),
        main=item.body + related,
    )


def not_found_html(base: str, site: str) -> str:
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Page not found | {html.escape(site)}</title>\n"
        '<meta name="robots" content="noindex">\n'
        f'<link rel="stylesheet" href="{base}assets/site.css">\n'
        f'<script src="{base}assets/search.js" defer></script>\n</head>\n<body>\n'
        f'<header class="site-header"><a class="home" href="{base}">{html.escape(site)}</a>\n'
        '<form id="search" role="search" data-root="' + base + '">\n'
        '<label for="search-input">Search</label>\n<input id="search-input" type="search" autocomplete="off">\n'
        '<ul id="search-results"></ul>\n</form></header>\n<main><article>\n<h1>Page not found</h1>\n'
        f'<p>No page lives at this address. Start at the <a href="{base}">home page</a>.</p>\n'
        "</article></main>\n</body>\n</html>\n"
    )


def site_name(pages: dict) -> str:
    root = pages.get("index.md")
    name = root.meta.get("title") if root is not None else None
    return name if isinstance(name, str) and name else DEFAULT_SITE


def refuse_out(out: str, bundle: str) -> None:
    target = Path(out).resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise SiteError(f"{out} exists and is not empty: give a new or empty directory")
    source = Path(bundle).resolve()
    if target == source or source in target.parents:
        raise SiteError(f"{out} is inside the bundle: build outside it")


def refuse_escape(root: Path, names) -> None:
    """Refuse the build when a name would be written outside root (resolved): a tag or a title can name no other place."""
    for name in names:
        target = (root / name).resolve()
        if target == root or root not in target.parents:
            raise SiteError(f"{name!r} would be written outside the output directory: nothing was written")


def related_pages(rel: str, content: dict, outlinks: dict, inlinks: dict, by_tag: dict) -> list:
    """The bundle paths to link from rel: the pages it links to, the ones that link to it, then those sharing its tags."""
    chosen: list[str] = []
    seen = {rel}

    def add(other: str) -> None:
        if other not in seen:
            seen.add(other)
            chosen.append(other)

    for other in sorted(outlinks[rel], key=lambda r: content[r].meta["title"]):
        add(other)
    for other in sorted(inlinks[rel], key=lambda r: content[r].meta["title"]):
        add(other)
    overlap: Counter = Counter()
    for tag in content[rel].meta.get("tags", []):
        for other in by_tag[tag][:TAG_FANOUT]:
            overlap[other] += 1
    for other, _count in sorted(overlap.items(), key=lambda kv: (-kv[1], content[kv[0]].meta["title"])):
        add(other)
    return chosen[:RELATED_MAX]


def build(bundle, out, base_url: str) -> Stats:
    """Check the bundle, render every page, and write the site to out. Raises SiteError; writes nothing on a refusal."""
    base = normalize_base(base_url)
    bundle, out = os.fspath(bundle), os.fspath(out)
    problems = check_kb.check(bundle)
    if problems:
        raise SiteError("the bundle fails its check, so nothing is built:\n  " + "\n  ".join(problems))
    refuse_out(out, bundle)
    pages = okf.load(bundle)
    site = site_name(pages)
    content = {rel: page for rel, page in pages.items()
               if not okf.is_reserved(rel) and okf.top_dir(rel) in okf.PUBLISHED_DIRS and page.kind in okf.PAGE_TYPES}
    indexes = {"index.md": pages["index.md"], **{f"{d}/index.md": pages[f"{d}/index.md"] for d in okf.PUBLISHED_DIRS}}
    outlinks: dict = {rel: set() for rel in content}
    inlinks: dict = defaultdict(set)
    for rel, page in content.items():
        for _line, _text, target in page.links:
            how, value = okf.classify(rel, target)
            if how == "local" and value in content and value != rel:
                outlinks[rel].add(value)
                inlinks[value].add(rel)
    by_tag: dict = defaultdict(list)
    channels: dict = defaultdict(list)
    channel_names: dict = {}
    for rel in sorted(content):
        for tag in content[rel].meta.get("tags", []):
            if not isinstance(tag, str) or not okf.TAG.match(tag):
                raise SiteError(f"{rel}: the tag {tag!r} is not a lowercase word with hyphens: nothing was written")
            by_tag[tag].append(rel)
        name = content[rel].meta.get("channel")
        if content[rel].kind == "source" and name:
            key = okf.slug(name)
            channels[key].append(rel)
            channel_names.setdefault(key, name)
    targets = {rel: out_path(rel) for rel in [*content, *indexes]}

    items: list[Item] = []
    for rel in sorted(content):
        page = content[rel]
        out_file = targets[rel]
        meta = page.meta
        title = meta["title"]
        link = link_for(rel, out_file, targets)
        body = render(page.body, link, floor=2)
        crumbs = [("Home", "index.html")]
        if page.kind == "source":
            crumbs.append(("Sources", "sources/index.html"))
        elif page.kind == "entity":
            crumbs.append(("Entities", "entities/index.html"))
        else:
            crumbs.append(("Concepts", "concepts/index.html"))
        crumbs.append((title, out_file))
        meta_bits = []
        if page.kind == "source":
            channel = meta.get("channel", "")
            if channel:
                meta_bits.append(f'Channel: <a href="{html.escape(href(out_file, "channels/" + okf.slug(channel) + ".html"))}">'
                                 f"{html.escape(channel)}</a>")
            meta_bits.append(f'Published <time datetime="{html.escape(meta["published"])}">{html.escape(meta["published"])}</time>')
            if meta.get("duration"):
                meta_bits.append(f"Duration {html.escape(meta['duration'])}")
            meta_bits.append(f'<a href="{html.escape(watch_url(meta["youtube_id"]))}" rel="noopener">Watch on YouTube</a>')
        tags = meta.get("tags", [])
        if tags:
            links = ", ".join(f'<a href="{html.escape(href(out_file, "tags/" + t + ".html"))}">{html.escape(t)}</a>' for t in tags)
            meta_bits.append(f"Tags: {links}")
        meta_line = f'<p class="meta">{" · ".join(meta_bits)}</p>' if meta_bits else ""
        dates = {key: str(meta[key]) for key in ("created", "published", "updated") if key in meta}
        items.append(Item(
            out=out_file, kind=page.kind, title=title, page_title=f"{title} | {site}",
            description=meta["description"], body=f"<h1>{html.escape(title)}</h1>{meta_line}{body}",
            text=plain(body, SEARCH_TEXT_CHARS), tags=list(tags), channel=meta.get("channel", ""), dates=dates,
            duration=str(meta.get("duration", "")), video=str(meta.get("youtube_id", "")) if page.kind == "source" else "",
            crumbs=crumbs, rel=rel,
            related=[(content[r].meta["title"], targets[r])
                     for r in related_pages(rel, content, outlinks, inlinks, by_tag)],
        ))

    for rel, page in indexes.items():
        out_file = targets[rel]
        folder = okf.top_dir(rel)
        body = render(page.body, link_for(rel, out_file, targets), floor=1)
        heading = next((m.group(1) for line in page.body.split("\n") for m in [re.match(r"^# (.+)$", line)] if m), "")
        title = heading or (SECTION_NAMES.get(folder) if folder else site)
        if rel == "index.md":
            title, crumbs, description = site, [], plain(body, DESCRIPTION_CHARS)
            page_title = site
        else:
            crumbs = [("Home", "index.html"), (SECTION_NAMES[folder], out_file)]
            description = f"{SECTION_NAMES[folder]} in this knowledge base, one page each."
            page_title = f"{title} | {site}"
        items.append(Item(out=out_file, kind="home" if rel == "index.md" else "index", title=title,
                          page_title=page_title, description=description, body=body,
                          text=plain(body, SEARCH_TEXT_CHARS), crumbs=crumbs, rel=rel))

    tag_targets = {tag: f"tags/{tag}.html" for tag in by_tag}
    channel_targets = {slug: f"channels/{slug}.html" for slug in channels}
    for tag, rels in sorted(by_tag.items()):
        ordered = sorted(rels, key=lambda r: content[r].meta["title"])
        rows = "".join(f'<li><a href="{html.escape(href(tag_targets[tag], targets[r]))}">'
                       f"{html.escape(content[r].meta['title'])}</a> ({content[r].kind})</li>" for r in ordered)
        items.append(Item(out=tag_targets[tag], kind="tag", title=f"Tag: {tag}", page_title=f"Tag: {tag} | {site}",
                          description=f"Pages tagged {tag}: {len(rels)}.", body=f"<h1>Tag: {html.escape(tag)}</h1><ul>{rows}</ul>",
                          text=" ".join(content[r].meta["title"] for r in ordered)[:SEARCH_TEXT_CHARS],
                          crumbs=[("Home", "index.html"), ("Tags", "tags/index.html"), (f"#{tag}", tag_targets[tag])]))
    tag_rows = "".join(f'<li><a href="{html.escape(href("tags/index.html", tag_targets[t]))}">{html.escape(t)}</a>'
                       f" ({len(by_tag[t])})</li>" for t in sorted(by_tag))
    items.append(Item(out="tags/index.html", kind="index", title="Tags", page_title=f"Tags | {site}",
                      description="Every tag in this knowledge base.", body=f"<h1>Tags</h1><ul>{tag_rows}</ul>",
                      text="", crumbs=[("Home", "index.html"), ("Tags", "tags/index.html")]))

    for slug, rels in sorted(channels.items()):
        name = channel_names[slug]
        ordered = sorted(rels, key=lambda r: content[r].meta["title"])
        ordered = sorted(ordered, key=lambda r: str(content[r].meta["published"]), reverse=True)
        rows = "".join(f'<li><a href="{html.escape(href(channel_targets[slug], targets[r]))}">'
                       f"{html.escape(content[r].meta['title'])}</a> "
                       f"<time>{html.escape(str(content[r].meta['published']))}</time></li>" for r in ordered)
        items.append(Item(out=channel_targets[slug], kind="channel", title=f"Channel: {name}",
                          page_title=f"Channel: {name} | {site}",
                          description=f"{len(rels)} videos from {name}.",
                          body=f"<h1>Channel: {html.escape(name)}</h1><ul>{rows}</ul>",
                          text=" ".join(content[r].meta["title"] for r in ordered)[:SEARCH_TEXT_CHARS],
                          crumbs=[("Home", "index.html"), ("Channels", "channels/index.html"),
                                  (name, channel_targets[slug])]))
    channel_rows = "".join(f'<li><a href="{html.escape(href("channels/index.html", channel_targets[s]))}">'
                           f"{html.escape(channel_names[s])}</a> ({len(channels[s])})</li>" for s in sorted(channels))
    items.append(Item(out="channels/index.html", kind="index", title="Channels", page_title=f"Channels | {site}",
                      description="Every channel with a source page.",
                      body=f"<h1>Channels</h1><ul>{channel_rows}</ul>", text="",
                      crumbs=[("Home", "index.html"), ("Channels", "channels/index.html")]))

    titles = Counter(item.page_title for item in items)
    clashes = sorted(title for title, count in titles.items() if count > 1)
    if clashes:
        raise SiteError("two pages would have the same <title>: " + ", ".join(repr(t) for t in clashes))
    outs = Counter(item.out for item in items)
    if max(outs.values()) > 1:
        raise SiteError("two pages would be written to the same file")

    files: dict[str, bytes] = {}
    for item in items:
        files[item.out] = page_html(item, base, site).encode("utf-8")
    files["404.html"] = not_found_html(base, site).encode("utf-8")
    files["robots.txt"] = f"User-agent: *\nAllow: /\n\nSitemap: {base}sitemap.xml\n".encode("utf-8")
    entries = []
    for item in items:
        stamp = max(item.dates.values()) if item.dates else ""
        lastmod = f"<lastmod>{xml_escape(stamp)}</lastmod>" if stamp else ""
        entries.append(f"  <url><loc>{xml_escape(base + public_path(item.out))}</loc>{lastmod}</url>")
    sitemap = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<urlset xmlns="{SITEMAP_NAMESPACE}">',
        *entries,
        "</urlset>",
    ]
    files["sitemap.xml"] = ("\n".join(sitemap) + "\n").encode("utf-8")
    search = {"site": site, "pages": [
        {"path": item.out, "title": item.title, "description": item.description, "kind": item.kind,
         "tags": item.tags, "channel": item.channel, "text": item.text}
        for item in sorted(items, key=lambda i: i.out)]}
    files["search-index.json"] = json.dumps(search, ensure_ascii=False, sort_keys=True).encode("utf-8")
    for name in ("site.css", "search.js"):
        files[f"assets/{name}"] = (ASSETS / name).read_bytes()

    stats = Stats(pages=len(items), files=len(files), bytes=sum(len(data) for data in files.values()))
    if stats.bytes > LIMIT_BYTES:
        raise SiteError(f"the site would be {stats.bytes} bytes, over the {LIMIT_BYTES}-byte limit: nothing was written")
    refuse_escape(Path(out).resolve(), files)
    target = Path(out)
    target.mkdir(parents=True, exist_ok=True)
    for name, data in sorted(files.items()):
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return stats


def words(text: str) -> list[str]:
    """The search words of a text: ASCII letters and digits, lowercase, accents folded. assets/search.js normalises the same way."""
    folded = unicodedata.normalize("NFKD", text)
    folded = re.sub(r"[\u0300-\u036f]", "", folded)
    folded = re.sub(r"[^\x00-\x7f]", " ", folded).lower()
    return re.findall(r"[a-z0-9]+", folded)


def shard_keys(word: str) -> list[str]:
    """The quote shards a word files a quote under: its first letter and its first two letters, when they are letters."""
    if not re.match(r"[a-z]", word):
        return []
    return [key for key in (word[:1], word[:2]) if SHARD_KEY.match(key)]


def read_shard(path: str) -> str:
    """The text of one regular shard file. A symlink, a directory or a file over SHARD_MAX_BYTES is refused."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise SiteError(f"cannot open ({exc.strerror}): a symbolic link is refused") from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SiteError("not a regular file")
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(SHARD_MAX_BYTES + 1)
    if len(data) > SHARD_MAX_BYTES:
        raise SiteError(f"larger than {SHARD_MAX_BYTES} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SiteError("not UTF-8") from exc


def entry_problem(entry) -> str:
    """Why one shard entry is refused, or "" when it is well formed."""
    if not isinstance(entry, dict) or sorted(entry) != list(SHARD_FIELDS):
        return f"an entry is an object with exactly the keys {', '.join(SHARD_FIELDS)}"
    snippet, seconds, video, url, channel = entry["s"], entry["t"], entry["v"], entry["u"], entry["c"]
    if not isinstance(snippet, str) or not 1 <= len(snippet) <= SHARD_SNIPPET_CHARS:
        return f"s must be text of 1 to {SHARD_SNIPPET_CHARS} characters"
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= SHARD_MAX_SECONDS:
        return f"t must be whole seconds, 0 to {SHARD_MAX_SECONDS}"
    if not isinstance(video, str) or not okf.YOUTUBE_ID.match(video):
        return "v must be the 11-character YouTube id"
    if not isinstance(url, str) or not url.startswith(SHARD_URL_PREFIXES) or okf.youtube_video_id(url) != video:
        return "u must be the https://www.youtube.com/watch?v=... or https://youtu.be/... link to the video v"
    if not isinstance(channel, str) or len(channel) > check_kb.MAX_CHANNEL:
        return f"c must be text of up to {check_kb.MAX_CHANNEL} characters"
    return ""


def validate_shards(directory) -> tuple[list[str], int, int]:
    """(problems, shards, quotes) for the quote shards in directory (the site's search/ folder).

    A shard is search/<key>.json, key one or two lowercase letters. Each entry is checked for shape, length and link; each
    entry must sit in every shard its words name (a word's first one and two letters) and in no shard those words do not
    name. Every problem is listed, so a bad index fails loudly rather than answering some queries.
    """
    root = os.fspath(directory)
    if os.path.islink(root) or not os.path.isdir(root):
        return [f"{root}: not a directory (a symbolic link is refused)"], 0, 0
    problems: list[str] = []
    listed: dict[str, set[str]] = defaultdict(set)  # an entry's identity -> the shards that list it
    required: dict[str, set[str]] = {}  # an entry's identity -> the shards its words name
    quotes = 0
    shards = 0
    for name in sorted(os.listdir(root)):
        if not SHARD_NAME.match(name):
            problems.append(f"{name}: a shard is named with one or two lowercase letters and .json, like ba.json")
            continue
        shards += 1
        key = name[: -len(".json")]
        try:
            entries = json.loads(read_shard(os.path.join(root, name)))
        except RecursionError:
            problems.append(f"{name}: nested too deeply to read")
            continue
        except (SiteError, ValueError) as exc:
            problems.append(f"{name}: {exc}")
            continue
        if not isinstance(entries, list):
            problems.append(f"{name}: the shard is a JSON list of entries, not {type(entries).__name__}")
            continue
        for number, entry in enumerate(entries, 1):
            problem = entry_problem(entry)
            if problem:
                problems.append(f"{name} entry {number}: {problem}")
                continue
            quotes += 1
            if not any(word.startswith(key) for word in words(entry["s"])):
                problems.append(f"{name} entry {number}: no word of the snippet starts with {key!r}")
            identity = json.dumps(entry, sort_keys=True, ensure_ascii=False)
            listed[identity].add(key)
            required.setdefault(identity, set()).update(
                k for word in words(entry["s"]) for k in shard_keys(word))
    for identity, keys in sorted(required.items()):
        missing = sorted(keys - listed[identity])
        if missing:
            problems.append(f"a quote is missing from the shard(s) {', '.join(m + '.json' for m in missing)}")
    return problems, shards, quotes


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the static site for an OKF bundle.")
    parser.add_argument("--bundle", default=str(HERE / "bundle"), help="the bundle directory (default: bundle/ here)")
    parser.add_argument("--out", default="site", help="the output directory, new or empty (default: site)")
    parser.add_argument("--base-url", help="the site's public base URL, e.g. https://owner.github.io/repo/")
    parser.add_argument("--validate-shards", metavar="DIR",
                        help="check the quote shards in DIR (the site's search/ folder) and build nothing")
    args = parser.parse_args(argv)
    if args.validate_shards is not None:
        problems, shards, quotes = validate_shards(args.validate_shards)
        if problems:
            for problem in problems:
                print(f"build_site: shard: {problem}", file=sys.stderr)
            return 1
        print(f"build_site: {shards} shard file(s), {quotes} quote(s), all well formed")
        return 0
    try:
        if args.base_url:
            base = args.base_url
        elif os.environ.get("GITHUB_REPOSITORY"):
            base = pages_url(os.environ["GITHUB_REPOSITORY"])
        else:
            raise SiteError("no base URL: pass --base-url (the Pages URL of the site)")
        stats = build(args.bundle, args.out, base)
    except SiteError as exc:
        print(f"build_site: {exc}", file=sys.stderr)
        return 1
    megabytes = stats.bytes / (1024 * 1024)
    print(f"build_site: wrote {stats.files} files, {megabytes:.2f} MB, to {args.out}")
    if stats.bytes > WARN_BYTES:
        print(f"build_site: warning: the site is {megabytes:.0f} MB, above {WARN_BYTES // (1024 * 1024)} MB", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
