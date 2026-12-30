"""Builds the showcase site in _site/: repo cards with a filter, then the list itself."""

import html
import json
import os
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

from discover import END, START, TOPIC

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
HERE = Path(__file__).resolve().parent
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/awesome-pivotal"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
       "base-uri 'none'; form-action 'none'")
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731
NAME = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")


def inline(text: str) -> str:
    """Escape, then allow `code`, **bold** and [links](https://...) only."""
    out, pos = [], 0
    for m in re.finditer(r"`([^`]+)`|\*\*(.+?)\*\*|!?\[([^\]]*)\]\(([^()\s]+(?:\([^()\s]*\)[^()\s]*)*)\)", text):
        out.append(E(text[pos:m.start()]))
        if m.group(1) is not None:
            out.append(f"<code>{E(m.group(1))}</code>")
        elif m.group(2) is not None:
            out.append(f"<strong>{inline(m.group(2))}</strong>")
        else:
            label, url = m.group(3), m.group(4)
            if url.startswith("../../"):
                url = f"https://github.com/{REPO}/" + url[6:]
            if re.fullmatch(r"https://[^\s\"'<>]+|#[a-z0-9-]+", url):
                out.append(f'<a href="{E(url)}">{inline(label) or E(url)}</a>')
            else:
                out.append(E(label))
        pos = m.end()
    out.append(E(text[pos:]))
    return "".join(out)


def markdown(md: str) -> str:
    """The README's Markdown: headings, paragraphs, lists, quotes, code blocks, links. Never raw HTML."""
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    md = re.sub(r"(```.*?```)|\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", lambda m: m.group(1) or "", md,
                flags=re.S)  # badges are for GitHub, not the site; one shown as code stays
    out, para, items, quote, code = [], [], [], [], None

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
            items.clear()
        if quote:
            out.append(f"<blockquote>{inline(' '.join(quote))}</blockquote>")
            quote.clear()

    for line in md.splitlines():
        if code is not None:
            if line.startswith("```"):
                out.append(f"<pre><code>{E(chr(10).join(code))}</code></pre>")
                code = None
            else:
                code.append(line)
            continue
        if line.startswith("```"):
            flush()
            code = []
        elif m := re.match(r"(#{1,3}) (.+)", line):
            flush()
            level = len(m.group(1))
            anchor = re.sub(r"[^a-z0-9 -]", "", m.group(2).lower()).replace(" ", "-")
            out.append(f'<h{level} id="{E(anchor)}">{inline(m.group(2))}</h{level}>')
        elif m := re.match(r"\s*(?:[-*]|\d+\.) (.+)", line):
            if para:
                flush()
            items.append(m.group(1))
        elif line.startswith("> "):
            if para or items:
                flush()
            quote.append(line[2:].strip())
        elif not line.strip():
            flush()
        elif items:
            items[-1] += " " + line.strip()
        else:
            para.append(line.strip())
    flush()
    return "\n".join(out)


def cards(entries: list[dict]) -> str:
    out = []
    for e in entries:
        if not NAME.fullmatch(str(e.get("repo", ""))):
            continue
        tags = " ".join(str(t) for t in e.get("features", []) if re.fullmatch(r"[a-z-]{1,20}", str(t)))
        chips = "".join(f'<span class="chip">{E(t)}</span>' for t in tags.split())
        site = f'<a class="btn" href="{E(e["site"])}">Live site</a>' if str(e.get("site", "")).startswith("https://") else ""
        stars = f"&#9733; {int(e['stars'])} &middot; " if e.get("stars") else ""
        jobs = f"{int(e['jobs'])} jobs " if e.get("jobs") else ""
        text = (e["repo"] + " " + str(e.get("description", ""))).lower()
        out.append(f"""<article class="card" data-text="{E(text)}" data-tags="{E(tags)}">
<h3><a href="https://github.com/{E(e['repo'])}">{E(e['repo'])}</a></h3>
<p>{E(e.get('description', ''))}</p>
<p class="meta">{stars}{jobs}{chips}</p>
<p class="acts">{site}<a class="btn ghost" href="https://github.com/{E(e['repo'])}">Repo</a></p></article>""")
    return "\n".join(out)


TAGS = 12  # filter buttons: more than these fill a phone's screen


def filters(entries: list[dict]) -> str:
    """A button for each tag that at least two repos share, the most used first."""
    used = Counter(t for e in entries for t in {str(t) for t in e.get("features", [])} if re.fullmatch(r"[a-z-]{1,20}", t))
    top = [t for t, n in sorted(used.items(), key=lambda x: (-x[1], x[0])) if n > 1][:TAGS]
    return "".join(f'<button type="button" data-tag="{E(t)}">{E(t)}</button>' for t in top)


def plain(text: str) -> str:
    """A README line without its Markdown and badges, for the page's title and description."""
    text = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)|!\[[^\]]*\]\([^)]*\)", "", text)
    return " ".join(re.sub(r"\[([^\]]*)\]\([^)]*\)|[*`]", r"\1", text).split())


def build() -> int:
    readme = (ROOT / "README.md").read_text()
    try:
        entries = json.loads((ROOT / "data" / "showcase.json").read_text())
    except (OSError, ValueError):
        entries = []
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for name in ("style.css", "filter.js"):
        shutil.copyfile(HERE / "site" / name, OUT / name)
    title = plain(m.group(1)) if (m := re.search(r"(?m)^# (.+)$", readme)) else REPO
    about = plain(" ".join(re.findall(r"(?m)^> (.+)$", readme))) or f"{len(entries)} repos with the topic {TOPIC}"
    marked = re.sub(re.escape(START) + ".*?" + re.escape(END), "\n\n@@list@@\n\n", readme, flags=re.S)
    intro, *parts = re.split(r"(?m)^(?=## )", marked)
    if entries:  # the section that holds the markers comes first, with a card for each repo in place of the lines
        parts.sort(key=lambda p: "@@list@@" not in p)
        show = (f'<div class="filters"><input id="q" type="search" placeholder="Filter the list" aria-label="Filter">'
                f'{filters(entries)}</div><div class="grid" id="grid">{cards(entries)}</div>')
    else:
        show = (f"<p>No repos yet. Add the topic <code>{TOPIC}</code> to yours and it appears here the next time the list "
                "rebuilds.</p>")
    body = ""
    for p in (intro, *parts):
        page = markdown(p)
        body += f'<section class="show">{page.replace("<p>@@list@@</p>", show)}</section>' if "@@list@@" in p else page
    (OUT / "index.html").write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title><meta name="description" content="{E(about)}">
<meta property="og:title" content="{E(title)}"><meta property="og:description" content="{E(about)}">
<meta property="og:type" content="website"><meta property="og:image" content="https://opengraph.githubassets.com/1/{E(REPO)}">
<meta name="twitter:card" content="summary_large_image">
<link rel="stylesheet" href="pivotal.css"><link rel="stylesheet" href="style.css"></head>
<body><header class="pv-top"><span class="badge">⚡ runs itself</span>
<a href="https://github.com/{E(REPO)}">source</a></header><main>{body}</main>
<footer class="pv-foot"><span>made with Pivotal · <a href="https://github.com/0xctx/pivotal">⭐ 0xctx/pivotal</a></span>
<span>This page rebuilds itself on a daily schedule.</span></footer>
<script src="filter.js"></script></body></html>
""")
    (OUT / ".nojekyll").write_text("")
    print(f"built the showcase with {len(entries)} repos")
    return 0


if __name__ == "__main__":
    sys.exit(build())
