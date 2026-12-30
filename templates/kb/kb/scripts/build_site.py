"""Builds the static site in _site/: a page per source and concept, a search index, and the bring-your-own-key chat.

Markdown is rendered by a small escaper that allows headings, lists, paragraphs, bold, code and http(s) links, and
never raw HTML, so a model-written page cannot carry a script. Every page has a strict Content Security Policy.
"""

import html
import json
import re
import shutil
import sys
from urllib.parse import quote, unquote

from kblib import ROOT, VIDEO_ID, frontmatter

OUT = ROOT.parent / "_site"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https://i.ytimg.com; base-uri 'none'; "
       "form-action 'none'; connect-src 'self' https://generativelanguage.googleapis.com")
ENGINE = "https://github.com/0xctx/pivotal"
TEMPLATE = "0xctx/pivotal-youtube"  # "Make your own" opens GitHub's Use this template page for it


def credit_html() -> str:
    return (f'<span class="credit">Built from a YouTube channel. '
            f'<a class="make" href="https://github.com/{TEMPLATE}/generate">Make your own</a></span>')


DEMO = "DEMO0000001"  # the example page's made-up video: YouTube has no picture of it


def thumb(vid: str) -> str:
    return f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if VIDEO_ID.fullmatch(vid or "") and vid != DEMO else ""


def summary_of(body: str) -> str:
    """The first plain paragraph of a page, for link previews."""
    for part in re.split(r"\n\s*\n", body):
        text = part.strip()
        if text and not text.startswith(("#", "-", "[")):
            return re.sub(r"[*`\[\]]", "", " ".join(text.split()))[:200]
    return ""


def file_of(stem: str) -> str:
    """The page a Markdown file becomes, and what a link to it points at: letters of any script stay as they are."""
    return re.sub(r"[^\w.-]", "-", stem) + ".html"


def inline(text: str) -> str:
    t = html.escape(text, quote=True)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)

    def link(m):
        label, url = m.group(1), html.unescape(m.group(2))
        if not re.fullmatch(r"(https?://|\.\./|\./)?[\w.~:/?#\[\]@!$&'()*+,;=%-]+", url) or url.lower().startswith(
                ("javascript:", "data:")):
            return label
        if url.endswith(".md") and "://" not in url:
            folder, _, name = url.rpartition("/")
            url = f"{folder}/" * bool(folder) + quote(file_of(unquote(name[:-3])))
        return f'<a href="{html.escape(url, quote=True)}">{label}</a>'
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, t)


def markdown(body: str) -> str:
    out, para, in_list = [], [], False

    def flush():
        nonlocal para
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para = []
    for line in body.splitlines():
        s = line.strip()
        m = re.match(r"(#{1,3}) (.*)", s)
        if m:
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
            n = len(m.group(1)) + 1
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
        elif s.startswith("- "):
            flush()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(s[2:])}</li>")
        elif not s:
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
        else:
            para.append(s)
    flush()
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def shell(title: str, body: str, depth: int, credit: bool, desc: str = "", image: str = "", path: str = "") -> str:
    """A page with link-preview tags (Open Graph and Twitter cards), so a shared link shows a title, text and picture."""
    up = "../" * depth
    e = lambda v: html.escape(v, quote=True)  # noqa: E731
    tags = [f'<meta name="description" content="{e(desc)}">', f'<meta property="og:title" content="{e(title)}">',
            f'<meta property="og:description" content="{e(desc)}">', '<meta property="og:type" content="website">',
            f'<meta property="og:site_name" content="{e(SITE_NAME)}">',
            f'<meta name="twitter:card" content="{"summary_large_image" if image else "summary"}">']
    if image:
        tags.append(f'<meta property="og:image" content="{e(image)}">')
    if SITE_URL:
        tags.append(f'<meta property="og:url" content="{e(SITE_URL.rstrip("/") + "/" + path)}">')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>{"".join(tags)}
<link rel="stylesheet" href="{up}pivotal.css"><link rel="stylesheet" href="{up}style.css"></head>
<body><header class="pv-top"><span class="badge">⚡ runs itself</span><a href="{up}index.html">{e(SITE_NAME)}</a></header>
<main>{body}</main><footer class="pv-foot"><span>made with Pivotal · <a href="{ENGINE}">⭐ 0xctx/pivotal</a></span>
{credit_html() if credit else ""}</footer></body></html>
"""


SITE_NAME = "Knowledge base"
SITE_URL = ""
SEND = ('<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="currentColor" '
        'd="M3 20.5v-17L22 12 3 20.5zm2-3.1L16.9 12 5 6.6v3.9l6 1.5-6 1.5v3.9z"/></svg>')


def settings() -> dict:
    p = ROOT / "site.txt"
    out = {}
    if p.exists():
        for line in p.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and not line.startswith("#"):
                out[k.strip()] = v.strip()
    return out


def chunks_of(meta: dict, body: str, url: str) -> list[dict]:
    """The pieces of a page that search reads. The topics are too short to stand alone, so they join the first piece."""
    topics = " ".join(meta["topics"]).replace("-", " ") if isinstance(meta.get("topics"), list) else ""
    parts = [p.strip() for p in re.split(r"\n\s*\n|\n- ", body) if len(p.strip()) > 40]
    if topics:
        parts = [f"{parts[0]} Topics: {topics}" if parts else topics, *parts[1:]]
    plain = [re.sub(r"[#*`\[\]]", "", re.sub(r"\]\([^)\s]*\)", "]", p))[:1200] for p in parts[:40]]
    return [{"u": url, "t": meta.get("title", ""), "x": p} for p in plain]


def build() -> int:
    global SITE_NAME, SITE_URL
    cfg = settings()
    SITE_NAME = cfg.get("name", SITE_NAME)
    SITE_URL = cfg.get("url", "") if re.fullmatch(r"https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~/-]*)?", cfg.get("url", "")) else ""
    credit = cfg.get("credit", "true") != "false"
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "sources").mkdir(parents=True)
    (OUT / "concepts").mkdir()
    (OUT / "entities").mkdir()
    index, chunks = {"sources": [], "concepts": [], "entities": []}, []
    latest = ("", "")
    for kind in ("sources", "concepts", "entities"):  # each page sits where its Markdown does, so ../x/y.md links work
        folder = kind
        for p in sorted((ROOT / kind).glob("*.md")):
            if p.name == "index.md" or p.is_symlink():
                continue
            meta, body = frontmatter(p.read_text(errors="replace"))
            meta = {k: " ".join(v) if isinstance(v, list) and k != "topics" else v for k, v in meta.items()}
            name = file_of(p.stem)
            url, title = f"{folder}/{quote(name)}", meta.get("title") or p.stem
            image = thumb(meta.get("id", "")) if kind == "sources" else ""
            hero = ""
            if image:
                watch = html.escape(f"https://www.youtube.com/watch?v={meta['id']}", quote=True)
                hero = (f'<a class="hero" href="{watch}"><img src="{image}" alt="" loading="lazy">'
                        f'<span>&#9654; Watch on YouTube</span></a>')
            (OUT / folder / name).write_text(shell(title, hero + markdown(body), 1, credit,
                                         summary_of(body), image, url))
            if image:
                latest = max(latest, (meta.get("published", ""), image))
            index[kind].append((meta.get("published", ""), title, url))
            chunks += chunks_of(meta, body, url)
    (OUT / "search.json").write_text(json.dumps(chunks, separators=(",", ":")))
    lists = ""
    for kind, label in (("concepts", "Concepts"), ("entities", "People and things"), ("sources", "Videos")):
        rows = sorted(index[kind], reverse=(kind == "sources"))
        items = "".join(f'<li><a href="{u}">{html.escape(t)}</a></li>' for _, t, u in rows)
        lists += f"<h2>{label} ({len(rows)})</h2><ul>{items}</ul>"
    make = f'\n<a class="make" href="https://github.com/{TEMPLATE}/generate">Make one for your channel</a>' if credit else ""
    home = f"""<section id="chat">
<h1 class="hello"><span>{html.escape(SITE_NAME)}</span></h1>
<p class="sub">Ask anything about these videos. Answers link the videos they come from.{make}</p>
<div id="log" aria-live="polite"></div>
<form id="askform" class="composer"><textarea id="ask" rows="1" placeholder="Ask a question"></textarea>
<button id="go" type="submit" aria-label="Ask">{SEND}</button></form>
<details class="keybox"><summary>Gemini key</summary>
<p>Answers come from Gemini with your own key, sent from this page to Google only. The key stays in this tab's memory
and is gone when you close it. Get one at aistudio.google.com.</p>
<input id="key" type="password" placeholder="Paste your Gemini API key" autocomplete="off"></details>
</section>
<section id="find"><input id="q" type="search" placeholder="Search the videos" autocomplete="off"><ul id="results"></ul>
</section>
{lists}<script type="module" src="app.js"></script>"""
    desc = f"Search and ask {len(index['sources'])} videos. Every answer links the videos it comes from."
    (OUT / "index.html").write_text(shell(SITE_NAME, home, 0, credit, desc, latest[1], ""))
    for f in ("app.js", "search.js", "style.css"):
        shutil.copyfile(ROOT / "site" / f, OUT / f)
    (OUT / ".nojekyll").write_text("")
    print(f"built {len(index['sources'])} sources, {len(index['concepts'])} concepts, {len(chunks)} chunks")
    return 0


if __name__ == "__main__":
    sys.exit(build())
