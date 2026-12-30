"""The weekly note: this week's numbers per series go to the model, its short plain-text read goes to data/notes/."""

import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from lib import DATA, history, load

PROMPT = """You write the weekly note for a public tracker page. Below are this week's readings per series as JSON
(first, last, lowest, highest, number of readings). Write 3 to 6 short plain-text lines: what moved most, what is
steady, anything surprising. Numbers come only from the data. No Markdown, no links, no advice, no predictions."""


def week(rows, since):
    vals = [v for t, v in rows if t >= since]
    if not vals:
        return None
    return {"first": vals[0], "last": vals[-1], "lowest": min(vals), "highest": max(vals), "readings": len(vals)}


def ask(text: str) -> str:
    gate, model = os.environ["PIVOTAL_GATE"], os.environ["PIVOTAL_MODEL"]
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": 600}).encode()
    req = urllib.request.Request(f"{gate}/v1/chat/completions", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:  # noqa: S310 (the gate's address)
        return json.load(r)["choices"][0]["message"]["content"] or ""


def clean(text: str) -> str:
    """Plain lines only: no tags, links or Markdown marks, at most 1200 characters."""
    text = re.sub(r"<[^>]*>|https?://\S+|[*_`#>\[\]]", "", text)
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    return "\n".join(lines)[:1200]


def main() -> int:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = {s["title"]: w for s in load() if (w := week(history(s["id"]), since))}
    if not data:
        print("no readings this week yet")
        return 0
    note = clean(ask(PROMPT + "\n\n" + json.dumps(data, indent=1)))
    if not note:
        print("the model gave an empty note")
        return 1
    out = DATA / "notes" / f"{now:%Y-%m-%d}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(note + "\n")
    print(f"wrote {out.relative_to(DATA.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
