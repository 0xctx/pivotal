"""Builds the showcase site in _site/: repo cards with GitHub's preview images and a filter, then the list itself."""

import html
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
HERE = Path(__file__).resolve().parent
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/awesome-pivotal"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https://opengraph.githubassets.com; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731
NAME = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")


def inline(text: str) -> str:
    """Escape, then allow `code`, **bold** and [links](https://...) only."""
    out, pos = [], 0
    for m in re.finditer(r"`([^`]+)`|\*\*(.+?)\*\*|!?\[([^\]]*)\]\(([^)\s]+)\)", text):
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
    out, para, items, code = [], [], [], None

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
            items.clear()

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
            flush()
            out.append(f"<blockquote>{inline(line[2:])}</blockquote>")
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
        text = (e["repo"] + " " + str(e.get("description", ""))).lower()
        img = f"https://opengraph.githubassets.com/1/{E(e['repo'])}"
        out.append(f"""<article class="card" data-text="{E(text)}" data-tags="{E(tags)}">
<a href="https://github.com/{E(e['repo'])}"><img src="{img}" alt="" loading="lazy" width="1200" height="600"></a>
<h3><a href="https://github.com/{E(e['repo'])}">{E(e['repo'])}</a></h3>
<p>{E(e.get('description', ''))}</p>
<p class="meta">&#9733; {int(e.get('stars', 0))} &middot; {int(e.get('jobs', 0))} jobs {chips}</p>
<p class="acts">{site}<a class="btn ghost" href="https://github.com/{E(e['repo'])}">Repo</a></p></article>""")
    return "\n".join(out)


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
    tags = sorted({t for e in entries for t in e.get("features", []) if re.fullmatch(r"[a-z-]{1,20}", str(t))})
    filters = "".join(f'<button type="button" data-tag="{E(t)}">{E(t)}</button>' for t in tags)
    stars = sum(int(e.get("stars", 0)) for e in entries)
    show = (f"""<section class="show"><h2>Made with Pivotal</h2>
<p class="stats">{len(entries)} repos &middot; &#9733; {stars}</p>
<div class="filters"><input id="q" type="search" placeholder="Filter: agent, pages, games..." aria-label="Filter">{filters}</div>
<div class="grid" id="grid">{cards(entries)}</div></section>""" if entries else
            '<section class="show empty"><h2>Made with Pivotal</h2><p>No repos yet. Add the topic '
            "<code>made-with-pivotal</code> to yours and it appears here the next time the list rebuilds.</p></section>")
    intro, _, rest = readme.partition("## Contents")
    rest = rest[rest.find("## Start here"):] if "## Start here" in rest else ""
    rest = re.sub(r"## Made with Pivotal\n.*?(?=\n## )", "", rest, flags=re.S)  # the cards replace this section
    body = markdown(intro) + show + markdown(rest)
    desc = f"Repos that run themselves: {len(entries)} projects built with Pivotal, templates, skills and recipes."
    (OUT / "index.html").write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Awesome Pivotal</title><meta name="description" content="{E(desc)}">
<meta property="og:title" content="Awesome Pivotal"><meta property="og:description" content="{E(desc)}">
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
