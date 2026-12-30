"""Counts each game's votes, the reactions on its request issue, into data/votes.json for the gallery's leaderboard.

A vote is a 👍, ❤️, 🎉 or 🚀 reaction on the issue a game was built from (its game.json "issue"), minus 👎. It needs
no label and no key: it reads the public issues list, one unauthenticated call per 100 issues (GitHub allows 60 such
calls an hour per address: docs.github.com, "Rate limits for the REST API", read 2026-12-12).
"""

import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

from lib import ROOT, games

GOOD = ("+1", "heart", "hooray", "rocket")
OUT = ROOT / "data" / "votes.json"


def score(reactions) -> int:
    if not isinstance(reactions, dict):
        return 0
    n = sum(reactions.get(k, 0) for k in GOOD if isinstance(reactions.get(k), int))
    return max(0, n - (reactions["-1"] if isinstance(reactions.get("-1"), int) else 0))


def tally(issues: list, wanted: set[int]) -> dict[str, int]:
    """Votes per issue, for the issues games were built from (pull requests share the list and are skipped)."""
    return {str(i["number"]): score(i.get("reactions")) for i in issues
            if isinstance(i, dict) and i.get("number") in wanted and "pull_request" not in i}


def fetch(repo: str, wanted: set[int], pages: int = 50) -> list:
    """Issues and pull requests, newest first, until every wanted issue is seen or the list passes the oldest."""
    out, left = [], set(wanted)
    for page in range(1, pages + 1):
        url = (f"https://api.github.com/repos/{repo}/issues?state=all&per_page=100&page={page}")
        req = urllib.request.Request(url, headers={"accept": "application/vnd.github+json", "user-agent": "pivotal-arcade"})
        with urllib.request.urlopen(req, timeout=30) as r:
            batch = json.loads(r.read())
        out += batch
        left -= {i.get("number") for i in batch if isinstance(i, dict)}
        if len(batch) < 100 or not left:
            break
    return out


def main() -> int:
    repo = os.environ.get("PIVOTAL_REPO", "")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", repo):
        print("PIVOTAL_REPO is not set; nothing to count")
        return 1
    wanted = {meta["issue"] for _, meta in games() if meta["issue"]}
    try:
        votes = tally(fetch(repo, wanted), wanted)
    except (OSError, ValueError, http.client.HTTPException) as e:  # refused, cut off, or an answer cut in the middle
        if isinstance(e, urllib.error.HTTPError) and e.code not in (403, 429, 500, 502, 503, 504):
            raise
        print(f"the votes stay as they are for now, GitHub is at its hourly limit or busy: {e}")
        return 75  # Pivotal runs this again later
    OUT.parent.mkdir(exist_ok=True)
    old = json.loads(OUT.read_text()).get("votes") if OUT.is_file() else None
    if old == votes:
        print("votes unchanged")
        return 0
    OUT.write_text(json.dumps({"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "votes": votes},
                              indent=1, sort_keys=True) + "\n")
    print(f"{sum(votes.values())} votes on {len(votes)} requests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
