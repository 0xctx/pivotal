"""Writes TODAY.md from the wiki: open loops, what is due within a week, what changed since yesterday, and one model line."""

import json
import os
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DUE = re.compile(r"\bdue (\d{4}-\d{2}-\d{2})\b")


def line(text: str) -> str:
    """Model text as one printable line of at most 300 characters that mentions no one."""
    one = " ".join("".join(c for c in str(text or "") if c.isprintable() or c == "\n").split())[:300]
    return one.replace("@", "@​")


def render(wiki: Path, today: str, model_text: str) -> str:
    day = date.fromisoformat(today)
    loops = []
    for p in sorted(wiki.glob("*/*.md")):
        title = re.search(r'^title: "?(.*?)"?$', p.read_text(encoding="utf-8"), re.M)
        for x in p.read_text(encoding="utf-8").splitlines():
            if x.startswith("- [ ] "):
                loops.append((x[6:].strip(), title.group(1) if title else p.stem, p.relative_to(wiki).as_posix()))
    due = sorted((DUE.search(t).group(1), t, name, rel) for t, name, rel in loops if DUE.search(t)
                 and date.fromisoformat(DUE.search(t).group(1)) <= day + timedelta(days=7))
    log = (wiki / "log.md").read_text(encoding="utf-8") if (wiki / "log.md").is_file() else ""
    since = (day - timedelta(days=1)).isoformat()
    changed = [x for x in log.splitlines() if re.match(r"- \d{4}-\d{2}-\d{2} ", x) and x[2:12] >= since]
    out = [f"# 🧭 Today, {today}", "", "Written by the `checkin` job from [the wiki](wiki/index.md).", ""]
    if model_text.strip():
        out += [f"> {line(model_text)}", ""]
    out += ["## 📅 Due", ""]
    out += [f"- {'⚠️ overdue ' if d < today else ''}{d}: {t} ([{n}](wiki/{r}))" for d, t, n, r in due] or ["- Nothing this week."]
    out += ["", "## 🔁 Open loops", ""]
    out += [f"- {t} ([{n}](wiki/{r}))" for t, n, r in loops] or ["- None."]
    out += ["", "## 📝 What changed", ""] + (changed or [f"- Nothing captured since {since}."])
    return "\n".join(out) + "\n"


def ask(page: str) -> str:
    """One line from the model on what matters today; empty when there is no model or it fails."""
    gate, model = os.environ.get("PIVOTAL_GATE"), os.environ.get("PIVOTAL_MODEL")
    if not gate or not model:
        return ""
    body = {"model": model, "messages": [{"role": "user", "content": "In one sentence, the one thing to do first "
                                          "today, from this list:\n\n" + page}]}
    req = urllib.request.Request(f"{gate}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())["choices"][0]["message"]["content"]
    except (OSError, ValueError, KeyError, IndexError) as e:  # the lists are the point; the line is extra
        print(f"no model line today: {type(e).__name__}")
        return ""


def main() -> int:
    today = datetime.now(timezone.utc).date().isoformat()
    page = render(Path("wiki"), today, "")
    Path("TODAY.md").write_text(render(Path("wiki"), today, ask(page)), encoding="utf-8")
    print("TODAY.md written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
