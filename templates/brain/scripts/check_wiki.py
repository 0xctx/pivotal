"""Checks the wiki against wiki/SCHEMA.md: page types, dated facts, links that resolve, the log and the saved links."""

import re
import sys
from pathlib import Path
from urllib.parse import unquote

KINDS = {"people": "person", "projects": "project", "ideas": "idea"}
DATED = re.compile(r"- \d{4}-\d{2}-\d{2}: \S.*")
LOGGED = re.compile(r"- \d{4}-\d{2}-\d{2} \d{2}:\d{2}: \S.*")
SAVED = re.compile(r"- <https?://[^\s<>]+>( .*)?")
LINK = re.compile(r"\]\((?:<([^<>\n]+?\.md)(?:#[^<>\n]*)?>|([^()<>\s]+?\.md)(?:#[^()\s]*)?)\)")


def meta(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return dict(re.findall(r'^(\w+): "?(.*?)"?$', m.group(1), re.M)) if m else {}


def section(text: str, name: str) -> list[str]:
    m = re.search(rf"(?ms)^## {name}\s*$(.*?)(?=^## |\Z)", text)
    return [x for x in m.group(1).splitlines() if x.strip()] if m else []


def links_in(text: str) -> list[str]:
    """The pages a text links to: relative .md addresses, with %20 and the like read as the characters they stand for."""
    return [unquote(a or b) for a, b in LINK.findall(text) if not re.match(r"[a-z][a-z0-9+.-]*:|/", a or b, re.I)]


def broken(text: str, here: Path) -> list[str]:
    return [f"broken link to {link}" for link in links_in(text) if not (here / link).resolve().is_file()]


def problems(wiki: Path) -> list[str]:
    out = []
    for folder, kind in KINDS.items():
        for p in sorted((wiki / folder).glob("*.md")):
            text, name = p.read_text(encoding="utf-8"), f"{folder}/{p.name}"
            m = meta(text)
            if m.get("type") != kind or not m.get("title"):
                out.append(f"{name}: frontmatter needs type: {kind} and title")
            out += [f"{name}: a fact is `- YYYY-MM-DD: ...`: {x[:60]}" for x in section(text, "Facts") if not DATED.fullmatch(x)]
            out += [f"{name}: {why}" for why in broken(text, p.parent)]
    log = (wiki / "log.md").read_text(encoding="utf-8") if (wiki / "log.md").is_file() else ""
    out += [f"log.md: a capture is `- YYYY-MM-DD HH:MM: ...`: {x[:60]}" for x in log.splitlines()
            if x.strip() and not x.startswith("#") and not x.startswith("One line") and not LOGGED.fullmatch(x)]
    out += [f"{p.relative_to(wiki).as_posix()}: end the file with a newline" for p in sorted(wiki.rglob("*.md"))
            if not p.read_text(encoding="utf-8").endswith("\n")]  # else the next capture changes its last line
    links = (wiki / "links.md").read_text(encoding="utf-8") if (wiki / "links.md").is_file() else ""
    out += [f"links.md: one `- <https://...>` per line: {x[:60]}" for x in links.splitlines()
            if x.startswith("- ") and not SAVED.fullmatch(x)]
    index = wiki / "index.md"
    if not index.is_file():
        return [*out, "index.md: the front page is missing"]
    front = index.read_text(encoding="utf-8")
    out += [f"index.md: {why}" for why in broken(front, wiki)]
    linked = {(wiki / link).resolve() for link in links_in(front)}
    out += [f"index.md: no link to {folder}/{p.name}" for folder in KINDS for p in sorted((wiki / folder).glob("*.md"))
            if p.resolve() not in linked]
    return out


def main() -> int:
    found = problems(Path("wiki"))
    for why in found:
        print(why)
    print("wiki ok" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
