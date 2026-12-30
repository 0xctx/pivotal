"""Advice on db/migrations/*.sql: names statements a person should read twice. It never fails the check: the merge decides."""

import re
import sys
from pathlib import Path

RISKY = [(r"\bdrop\s+(table|schema|column|view|function|policy|type|index)\b", "drops something: data or rules go for good"),
         (r"\btruncate\b", "empties a table"),
         (r"\bgrant\b(?!\s+(select|insert)(\s*,\s*(select|insert))*\s+on\b)[^;]*\bto\b[^;]*\b(anon|public)\b",
          "lets everyone with the page's key (anon or public) do more than read and add rows"),
         (r"\bdisable\s+row\s+level\s+security\b", "turns row level security off: the page's key could read and write all of it"),
         (r"\bsecurity\s+definer\b", "a function that runs with its owner's rights")]


def advice(sql: str) -> list[str]:
    code = re.sub(r"--[^\n]*", "", sql).lower()  # a statement may span lines
    return [f"line {n}: {why}" for n, why in sorted((code.count("\n", 0, m.start()) + 1, why)
                                                    for rx, why in RISKY for m in re.finditer(rx, code))]


def main() -> int:
    for p in sorted(Path("db/migrations").glob("*.sql")):
        for a in advice(p.read_text(encoding="utf-8")):
            print(f"advisory: {p}: {a}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
