"""Checks the wiki against wiki/SCHEMA.md: page types, dated facts, links that resolve, the log and the saved links."""

import re
import sys
from pathlib import Path

KINDS = {"people": "person", "projects": "project", "ideas": "idea"}
DATED = re.compile(r"- \d{4}-\d{2}-\d{2}: \S.*")
LOGGED = re.compile(r"- \d{4}-\d{2}-\d{2} \d{2}:\d{2}: \S.*")
SAVED = re.compile(r"- <https?://[^\s<>]+>( .*)?")
LINK = re.compile(r"\]\(((?:\.\./)?(?:(?:people|projects|ideas)/)?[A-Za-z0-9_.-]+\.md)\)")


def meta(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return dict(re.findall(r'^(\w+): "?(.*?)"?$', m.group(1), re.M)) if m else {}


def section(text: str, name: str) -> list[str]:
    m = re.search(rf"(?ms)^## {name}\s*$(.*?)(?=^## |\Z)", text)
    return [x for x in m.group(1).splitlines() if x.strip()] if m else []


def broken(text: str, here: Path) -> list[str]:
    return [f"broken link to {link}" for link in LINK.findall(text) if not (here / link).resolve().is_file()]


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
    links = (wiki / "links.md").read_text(encoding="utf-8") if (wiki / "links.md").is_file() else ""
    out += [f"links.md: one `- <https://...>` per line: {x[:60]}" for x in links.splitlines()
            if x.startswith("- ") and not SAVED.fullmatch(x)]
    index = wiki / "index.md"
    out += [f"index.md: {why}" for why in broken(index.read_text(encoding="utf-8"), wiki)] if index.is_file() else \
        ["index.md: the front page is missing"]
    return out


def main() -> int:
    found = problems(Path("wiki"))
    for why in found:
        print(why)
    print("wiki ok" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
