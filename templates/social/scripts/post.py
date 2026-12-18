"""Posts the oldest merged draft whose date has come and that is not in posts/sent/, to Bluesky, and records it.

One post per run: if a call fails, nothing was posted, so no record is lost and the next run tries again.
"""

import datetime
import json
import os
import sys
import urllib.request
from pathlib import Path

PDS = "https://bsky.social/xrpc"


def call(method: str, body: dict, token: str = "") -> dict:
    headers = {"content-type": "application/json"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{PDS}/{method}", data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def due(drafts: Path, sent: Path, today: str) -> list[Path]:
    return [p for p in sorted(drafts.glob("*.md")) if p.stem <= today and not (sent / f"{p.stem}.json").exists()]


def post_next(drafts: Path, sent: Path, today: str, handle: str, password: str) -> str | None:
    """Posts the oldest due draft and returns its file name, or None when nothing is due."""
    todo = due(drafts, sent, today)
    if not todo:
        return None
    p = todo[0]
    session = call("com.atproto.server.createSession", {"identifier": handle, "password": password})
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    record = {"$type": "app.bsky.feed.post", "text": p.read_text().strip(), "createdAt": now}
    rec = call("com.atproto.repo.createRecord", {"repo": session["did"], "collection": "app.bsky.feed.post",
                                                 "record": record}, session["accessJwt"])
    sent.mkdir(parents=True, exist_ok=True)
    (sent / f"{p.stem}.json").write_text(json.dumps({"uri": rec.get("uri"), "posted": now}) + "\n")
    return p.name


def main() -> int:
    name = post_next(Path("posts/drafts"), Path("posts/sent"), datetime.date.today().isoformat(),
                     os.environ["BLUESKY_HANDLE"], os.environ["BLUESKY_APP_PASSWORD"])
    print(f"posted {name}" if name else "nothing to post")
    return 0


if __name__ == "__main__":
    sys.exit(main())
