"""Checks drafts: each file in posts/drafts is named for its day (YYYY-MM-DD.md) and is non-empty plain text of at
most 300 characters (Bluesky's limit)."""

import re
import sys
from pathlib import Path

LIMIT = 300  # Bluesky counts graphemes; characters are a close, stricter stand-in


def problems(folder: Path) -> list[str]:
    out = []
    for p in sorted(folder.iterdir()) if folder.is_dir() else []:
        if p.name == ".gitkeep":
            continue
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.md", p.name):
            out.append(f"{p.name} is not named for the day it posts, like 2026-12-31.md")
            continue
        text = p.read_text().strip()
        if not text:
            out.append(f"{p.name} is empty")
        elif len(text) > LIMIT:
            out.append(f"{p.name} has {len(text)} characters, more than {LIMIT}")
        elif "<" in text and ">" in text:
            out.append(f"{p.name} looks like it holds markup; posts are plain text")
    return out


if __name__ == "__main__":
    found = problems(Path("posts/drafts"))
    print("\n".join(found) or "drafts ok")
    sys.exit(1 if found else 0)
