"""Advice on db/migrations/*.sql: names statements a person should read twice. It never fails the check: the merge decides."""

import re
import sys
from pathlib import Path

RISKY = [(r"\bdrop\s+(table|schema|column|view|function|policy|type|index)\b", "drops something: data or rules go for good"),
         (r"\btruncate\b", "empties a table"),
         (r"\bgrant\b[^;]*\bto\s+(anon|public)\b", "grants to everyone with the page's key (anon or public)"),
         (r"\bdisable\s+row\s+level\s+security\b", "turns row level security off: the page's key could read and write all of it"),
         (r"\bsecurity\s+definer\b", "a function that runs with its owner's rights")]


def advice(sql: str) -> list[str]:
    out = []
    for n, line in enumerate(sql.splitlines(), 1):
        code = line.split("--", 1)[0].lower()
        out += [f"line {n}: {why}" for rx, why in RISKY if re.search(rx, code)]
    return out


def main() -> int:
    for p in sorted(Path("db/migrations").glob("*.sql")):
        for a in advice(p.read_text(encoding="utf-8")):
            print(f"advisory: {p}: {a}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
