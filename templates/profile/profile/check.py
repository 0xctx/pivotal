"""Checks profile/now.md, the line the `now` agent drafts: plain text, at most 280 characters, no links or markup,
written only once the profile job has saved data/profile.json for it to be based on."""

import re
import sys
from pathlib import Path

LIMIT = 280


def problems(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return ["profile/now.md is empty"]
    out = []
    if len(text) > LIMIT:
        out.append(f"it has {len(text)} characters, more than {LIMIT}")
    if re.search(r"https?://|www\.|[<>\[\]`#*|]", text):
        out.append("it holds a link or markup; the line is plain text")
    return out


def main(root: Path = Path(".")) -> int:
    p = root / "profile" / "now.md"
    if not (root / "data" / "profile.json").is_file():
        found = ["data/profile.json is missing: the profile job has not run yet, so there is nothing to base the line on"]
    else:
        found = problems(p.read_text(errors="replace")) if p.is_file() else ["profile/now.md is missing"]
    print("\n".join(found) or "now.md ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
