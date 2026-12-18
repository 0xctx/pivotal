"""Counts this repo's files and lines by kind into status/stats.md: a scheduled job that needs no key and no network."""

import sys
from datetime import datetime, timezone
from pathlib import Path

SKIP = {"status", "node_modules", "__pycache__"}


def count(root: Path) -> dict[str, list[int]]:
    """{suffix: [files, lines]} for every file outside hidden folders, status/ and caches."""
    rows: dict[str, list[int]] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).parts
        if not p.is_file() or p.is_symlink() or any(x.startswith(".") or x in SKIP for x in rel[:-1]):
            continue
        row = rows.setdefault(p.suffix.lower() or p.name, [0, 0])
        row[0] += 1
        row[1] += p.read_bytes().count(b"\n")
    return rows


def render(rows: dict[str, list[int]], day: str) -> str:
    lines = [f"# 📊 This repo on {day}", "", "Counted by the `stats` job: no key, no network.", "",
             "| Kind | Files | Lines |", "|---|---:|---:|"]
    for kind, (files, n) in sorted(rows.items(), key=lambda kv: (-kv[1][1], kv[0])):
        lines.append(f"| `{kind}` | {files} | {n} |")
    lines.append(f"| **all** | **{sum(r[0] for r in rows.values())}** | **{sum(r[1] for r in rows.values())}** |")
    return "\n".join(lines) + "\n"


def main() -> int:
    out = Path("status")
    out.mkdir(exist_ok=True)
    (out / "stats.md").write_text(render(count(Path(".")), datetime.now(timezone.utc).strftime("%Y-%m-%d")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
