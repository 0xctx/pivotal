"""Checks the KB against kb/SCHEMA.md: frontmatter, verbatim quotes, links that resolve. Exit 1 on any problem."""

import re
import sys

from urllib.parse import unquote

from kblib import ROOT, find_quote, frontmatter, norm, raw_path, transcript_text


def quotes(body: str) -> list[str]:
    """The quoted words of each `- [hh:mm:ss](url) "words": why` line; the words may hold double quotes."""
    return re.findall(r'^- \[\d\d:\d\d:\d\d\]\([^)]*\) "(.*?)"(?=: |\s*$)', body, re.M)


def broken(body: str, here) -> list[str]:
    """A note for each link to a .md page in the KB that does not exist, read from the page's own folder."""
    links = re.findall(r"\]\(((?:\.\./)?(?:(?:sources|concepts|entities)/)?[^()\s/:]+\.md)\)", body)
    return [f"broken link to {link}" for link in links if not (here / unquote(link)).resolve().is_file()]


def unsourced(body: str, known: str) -> list[str]:
    """A note for each sentence in quotation marks that no source page quotes. A few words name a thing, not a quote."""
    said = [*quotes(body), *re.findall(r'"([^"\n]+)"|“([^”\n]+)”', re.sub(r'^- \[\d\d:.*$', "", body, flags=re.M))]
    said = [q if isinstance(q, str) else q[0] or q[1] for q in said]
    return [f"no source page quotes this: {q[:60]}" for q in said
            if (len(norm(q).split()) > 5 or q in quotes(body)) and norm(q) not in known]


def problems() -> list[str]:
    out, known = [], []
    for p in sorted((ROOT / "sources").glob("*.md")):
        meta, body = frontmatter(p.read_text())
        if meta.get("type") != "source" or not meta.get("id"):
            out.append(f"{p.name}: frontmatter needs type: source and id")
            continue
        raw = raw_path(meta["id"])
        rows = transcript_text(raw.read_text()) if raw.exists() else []
        known += [norm(q) for q in quotes(body)] + [norm(str(meta.get("title") or ""))]
        for q in quotes(body):
            if find_quote(q, rows) is None:
                out.append(f"{p.name}: quote not verbatim in raw/{meta['id']}.md: {q[:60]}")
    for folder, kind in (("concepts", "concept"), ("entities", "entity")):
        for p in sorted((ROOT / folder).glob("*.md")):
            if p.name == "index.md":
                continue
            meta, body = frontmatter(p.read_text())
            if meta.get("type") != kind or not meta.get("title"):
                out.append(f"{p.name}: frontmatter needs type: {kind} and title")
            out += [f"{p.name}: {why}" for why in broken(body, ROOT / folder) + unsourced(body, "\n".join(known))]
    if not (ROOT / "index.md").is_file():
        out.append("index.md: the KB's front page is missing")
    else:
        out += [f"index.md: {why}" for why in broken((ROOT / "index.md").read_text(), ROOT)]
    return out


if __name__ == "__main__":
    found = problems()
    for f in found:
        print(f)
    print(f"{len(found)} problems")
    sys.exit(1 if found else 0)
