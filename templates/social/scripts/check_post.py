"""Checks the draft for tomorrow: posts/drafts/<YYYY-MM-DD>.md is non-empty plain text of at most 300 characters
(Bluesky's limit). What is wrong with the other files there is printed, but it does not fail a new draft."""

import datetime
import re
import sys
import unicodedata
from pathlib import Path

LIMIT = 300  # Bluesky counts graphemes: characters without marks and joiners are a close, slightly stricter stand-in


def wrong(p: Path) -> str:
    """Why Bluesky would refuse this draft, or "" when it would not. post.py asks this too, before it sends one."""
    try:
        text = p.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        return f"{p.name} is not UTF-8 text"
    if not text:
        return f"{p.name} is empty"
    seen = sum(unicodedata.category(c)[0] != "M" and unicodedata.category(c) != "Cf" for c in text)
    return f"{p.name} has {seen} characters, more than {LIMIT}" if seen > LIMIT else ""


def problems(folder: Path) -> list[str]:
    out = []
    for p in sorted(folder.iterdir()) if folder.is_dir() else []:
        if p.name == ".gitkeep":
            continue
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.md", p.name):
            out.append(f"{p.name} is not named for the day it posts, like 2026-12-31.md")
            continue
        try:
            datetime.date.fromisoformat(p.stem)
        except ValueError:
            out.append(f"{p.name}: there is no such day")
            continue
        text = p.read_text(errors="replace")
        if why := wrong(p):
            out.append(why)
        elif "<" in text and ">" in text:
            out.append(f"{p.name} looks like it holds markup; posts are plain text")
    return out


def verdict(folder: Path, now: datetime.datetime) -> tuple[list[str], list[str]]:
    """(what is wrong with tomorrow's draft, what is wrong with the other files there). Just after midnight UTC, the
    draft that was begun before it is today's."""
    names = [f"{now.date() + datetime.timedelta(days=n)}.md" for n in ((1, 0) if now.hour < 2 else (1,))]
    if not any((folder / n).is_file() for n in names):
        return [f"there is no draft for tomorrow, posts/drafts/{names[0]}"], problems(folder)
    found = problems(folder)
    ahead = re.compile(r"\d{4}-\d\d-\d\d\.") if now.hour < 2 else re.compile("$^")  # which one is new is unsure then
    bad = [x for x in found if x.startswith(tuple(names)) or ahead.match(x) and x[:10] > names[-1][:10]]
    return bad, [x for x in found if x not in bad]


def main() -> int:
    bad, notes = verdict(Path("posts/drafts"), datetime.datetime.now(datetime.timezone.utc))
    for x in notes:
        print(f"note: {x}")
    print("\n".join(bad) or "draft ok")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
