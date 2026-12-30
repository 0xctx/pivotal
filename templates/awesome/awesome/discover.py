"""Daily: finds public repos with the topic below and lists them in the README, most stars first. For the topic
made-with-pivotal a repo must hold a pivotal.toml; for a topic of your own, any repo counts. It lists the 100 with the
most stars, and no forks or archived repos."""

import http.client
import json
import re
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
DATA = ROOT / "data" / "showcase.json"
BLOCK = ROOT / "awesome" / "blocklist.txt"
TOPIC = "made-with-pivotal"
START, END = "<!-- made-with-pivotal:start -->", "<!-- made-with-pivotal:end -->"
NAME = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
MAX = 100


class Wait(Exception):
    """GitHub is busy or refuses for now: exit 75 tells Pivotal to run this again later."""


def get(url: str, limit: int = 2_000_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "awesome-pivotal", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (fixed https hosts)
        return r.read(limit)


def clean(text, limit: int) -> str:
    """One line of plain text: no Markdown or HTML marks, at most `limit` characters."""
    text = re.sub(r"[\[\]()<>*_`|#!\\]", "", str(text or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def features(spec: dict) -> list[str]:
    """What a pivotal.toml uses, as short tags."""
    jobs = spec.get("jobs") if isinstance(spec.get("jobs"), dict) else {}
    tags = []
    checks = [("agent", lambda j: "agent" in j), ("issues", lambda j: "issue" in j), ("pages", lambda j: "pages" in j),
              ("queue", lambda j: "takes" in j), ("schedule", lambda j: "every" in j),
              ("models", lambda j: j.get("net") == "models"), ("skills", lambda j: bool(j.get("skills"))),
              ("mcp", lambda j: bool(j.get("mcp"))), ("auto-merge", lambda j: "auto" in j)]
    for tag, has in checks:
        if any(isinstance(j, dict) and has(j) for j in jobs.values()):
            tags.append(tag)
    if isinstance(spec.get("store"), dict):
        tags.append("store")
    return tags


def entry(repo: dict, blocked: set[str]) -> dict | None:
    full = repo.get("full_name", "")
    if not NAME.fullmatch(full) or full.lower() in blocked or repo.get("private") or repo.get("fork"):
        return None
    home = repo.get("homepage") or ""
    home = home if re.fullmatch(r"https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~/%-]*)?", home) else ""
    out = {"repo": full, "description": clean(repo.get("description"), 140), "stars": int(repo.get("stargazers_count") or 0),
           "site": home, "updated": str(repo.get("pushed_at") or "")[:10]}
    if TOPIC != "made-with-pivotal":  # your own list: any repo with your topic, tagged with its other topics
        topics = [t for t in repo.get("topics") or [] if re.fullmatch(r"[a-z-]{1,20}", str(t)) and t != TOPIC]
        return {**out, "site": home if home and live(home) else "", "jobs": 0, "features": topics[:4]}
    try:
        spec = tomllib.loads(get(f"https://raw.githubusercontent.com/{full}/HEAD/pivotal.toml", 200_000).decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no pivotal.toml: not a Pivotal repo
            return None
        raise  # a rate limit or an outage: fail the run, so the list is not cut short
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError):  # not valid: not a Pivotal repo
        return None
    jobs = spec.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        return None
    return {**out, "site": home if home and live(home) else "", "jobs": len(jobs), "features": features(spec)}


def live(url: str) -> bool:
    """Whether a homepage answers 200 now: only a site that loads is listed as one."""
    try:
        get(url, 1)
        return True
    except (OSError, ValueError, http.client.HTTPException):
        return False


def search() -> list[dict]:
    q = urllib.parse.quote(f"topic:{TOPIC} fork:false archived:false is:public")
    doc = json.loads(get(f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc&per_page={MAX}"))
    if not isinstance(doc, dict) or doc.get("incomplete_results") or not isinstance(doc.get("items"), list):
        raise Wait("GitHub's search timed out with a partial answer")
    return doc["items"]


def markdown(entries: list[dict]) -> str:
    if not entries:
        return f"No repos yet: be the first. Add the topic `{TOPIC}` to yours.\n"
    lines = []
    for e in entries:
        site = f" [Live site]({e['site']})." if e["site"] else ""
        tags = f" `{' · '.join(e['features'])}`" if e["features"] else ""
        desc = e["description"] or "No description."
        desc = desc if desc[-1] in ".!?…。" else f"{desc}."
        lines.append(f"- [{e['repo']}](https://github.com/{e['repo']}) - {desc}{site} ★ {e['stars']}{tags}")
    return "\n".join(lines) + "\n"


def splice(readme: str, block: str) -> str:
    if readme.count(START) != 1 or readme.count(END) != 1 or readme.index(START) > readme.index(END):
        raise SystemExit(f"README.md must hold {START} and {END} once each, in that order")
    head, rest = readme.split(START)
    _, tail = rest.split(END)
    return f"{head}{START}\n{block}{END}{tail}"


def main() -> int:
    blocked = {line.strip().lower() for line in BLOCK.read_text().splitlines()
               if line.strip() and not line.startswith("#")} if BLOCK.is_file() else set()
    try:
        entries = [e for r in search() if isinstance(r, dict) and (e := entry(r, blocked))]
    except (Wait, OSError, ValueError, http.client.HTTPException) as e:  # refused, cut off, or an answer cut in the middle
        if isinstance(e, urllib.error.HTTPError) and e.code not in (403, 429, 500, 502, 503, 504):
            raise
        print(f"the list stays as it is for now: {e}")
        return 75
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(entries, indent=1) + "\n")
    README.write_text(splice(README.read_text(), markdown(entries)))
    print(f"listed {len(entries)} repos with the topic {TOPIC}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
