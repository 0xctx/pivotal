"""Checks every PRD in docs/prd/: it opens with Who, The one problem and Later, Later holds bullets, and it stays short."""

import re
import sys
from pathlib import Path

TOP = ["Who", "The one problem", "Later"]
MAX_LINES = 120


def problems(text: str) -> list[str]:
    out = []
    heads = re.findall(r"(?m)^## (.+?)\s*$", text)
    if heads[:3] != TOP:
        out.append(f"the first sections must be {', '.join(TOP)}; found {', '.join(heads[:3]) or 'none'}")
    later = re.search(r"(?ms)^## Later\s*$(.*?)(?=^## |\Z)", text)
    lines = [x for x in (later.group(1).splitlines() if later else []) if x.strip()]
    if later and (not lines or not lines[0].startswith("- ") or any(not x.startswith(("- ", "  ")) for x in lines)):
        out.append("Later holds one bullet per idea that does not serve the one problem")
    if text.count("\n") > MAX_LINES:
        out.append(f"keep a PRD under {MAX_LINES} lines: what does not serve the one problem goes under Later")
    return out


def main() -> int:
    bad = 0
    for p in sorted(x for x in Path("docs/prd").rglob("*") if x.is_file() and x.name != ".gitkeep"):
        if not re.fullmatch(r"docs/prd/\d+(-[\w-]+)?\.md", p.as_posix()):
            print(f"{p}: name it for its issue, like docs/prd/12-search.md: the piv job finds it by that number")
            bad += 1
            continue
        for why in problems(p.read_text(encoding="utf-8")):
            print(f"{p}: {why}")
            bad += 1
    print("PRDs ok" if not bad else f"{bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
