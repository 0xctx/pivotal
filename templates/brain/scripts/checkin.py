"""Writes TODAY.md from the wiki: open loops, what is due within a week, what changed since yesterday, and one model line."""

import json
import os
import posixpath
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path

DAY = r"(\d{4}-\d{2}-\d{2})\b"
# A loop's day: the one after "due", else after "by" and the like, else (when no words name one) any day it names but
# does not come from.
WEEKDAY = r"(?:(?:next |this )?(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)"
DUE = [re.compile(rx + r"\(?" + DAY, re.I) for rx in (
    rf"\bdue:?\s+(?:on\s+|by\s+)?{WEEKDAY}?", rf"\b(?:by|before|on|until)\s+{WEEKDAY}?",
    rf"(?<!from )(?<!since )(?<!of )\b(?:{WEEKDAY}|(?:next|this) (?:week|month),?\s+)")]
NAMED = re.compile(r"(?<!from )(?<!since )(?<!of )\b" + DAY, re.I)
ADDRESS = re.compile(r"\]\([^()]*\)|https?://\S+")  # a date in a link's address is no day of the loop
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
# A loop that names a day only in words: shown until it has a date, so it is never missed.
VAGUE = re.compile(rf"\b(?:tomorrow|tonight|end of (?:the |this |next )?(?:day|week|month|year)|"
                   rf"(?:next|this) (?:week|month)|due:?\s+\d|"
                   rf"(?:by|before|on|due|until|next|this) (?:next |this )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
                   rf"(?:by|before|on|due|until) (?:the )?(?:\d{{1,2}}(?:st|nd|rd|th)?(?: of)? {MONTH}|{MONTH} \d))", re.I)


def line(text: str) -> str:
    """Model text as one printable line of at most 300 characters that mentions no one."""
    one = " ".join("".join(c for c in str(text or "") if c.isprintable() or c == "\n").split())[:300]
    return one.replace("@", "@​")


def render(wiki: Path, today: str, model_text: str) -> str:
    day = date.fromisoformat(today)

    def rebase(text: str, folder: str) -> str:
        """The text with its links to other pages made to work from the repo's top, where TODAY.md is."""
        return re.sub(r"\]\((<?)(?![a-z][a-z0-9+.-]*:|[/#])([^()<>\n]+)", lambda m: f"]({m.group(1)}" + posixpath.normpath(
            f"wiki/{folder}/{m.group(2)}"), text, flags=re.I)

    loops = []
    for p in sorted(wiki.glob("*/*.md")):
        title = re.search(r'^title: "?(.*?)"?$', p.read_text(encoding="utf-8"), re.M)
        name, rel = title.group(1) if title else p.stem, p.relative_to(wiki).as_posix()
        for x in p.read_text(encoding="utf-8").splitlines():
            if x.startswith("- [ ] "):
                loops.append((rebase(x[6:].strip(), p.parent.name), name, rel))
    due = []
    for t, name, rel in loops:
        words = ADDRESS.sub("]", t)
        m = next(filter(None, (rx.search(words) for rx in DUE)), None)
        vague = not m and VAGUE.search(words)
        if m := m or (not vague and NAMED.search(words)):
            try:
                when = date.fromisoformat(m.group(1))
            except ValueError:
                due.append((m.group(1), "⚠️ no such date ", t, name, rel))
                continue
            if when <= day + timedelta(days=7):
                due.append((m.group(1), "⚠️ overdue " if when < day else "", t, name, rel))
        elif vague:
            due.append(("needs a date (due YYYY-MM-DD)", "⚠️ ", t, name, rel))
    log = (wiki / "log.md").read_text(encoding="utf-8") if (wiki / "log.md").is_file() else ""
    since = (day - timedelta(days=1)).isoformat()
    changed = [rebase(x, "") for x in log.splitlines() if re.match(r"- \d{4}-\d{2}-\d{2} ", x) and x[2:12] >= since]
    out = [f"# 🧭 Today, {today}", "", "Written by the `checkin` job from [the wiki](wiki/index.md).", ""]
    if model_text.strip():
        out += [f"> {line(model_text)}", ""]
    out += ["## 📅 Due", ""]
    out += [f"- {mark}{d}: {t} ([{n}](wiki/{r}))" for d, mark, t, n, r in sorted(due)] or ["- Nothing this week."]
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
            text = json.loads(r.read())["choices"][0]["message"]["content"]
            return text if isinstance(text, str) else ""
    except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError) as e:  # the lists are the point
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
