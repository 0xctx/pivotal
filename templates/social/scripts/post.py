"""Posts the oldest merged draft whose date has come and that is not in posts/sent/, to Bluesky, and records it.

One post per run. A draft always gets the same record key, made from its date (a TID: atproto.com/specs/tid, read
2026-12-29), and the key is looked up first. So when Bluesky made a post but its answer was lost, the next run finds
it and writes it down instead of posting it twice.
"""

import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from check_post import wrong

PDS = "https://bsky.social/xrpc"
POST = "app.bsky.feed.post"
TID = "234567abcdefghijklmnopqrstuvwxyz"


def call(method: str, body: dict, token: str = "") -> dict:
    headers = {"content-type": "application/json"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{PDS}/{method}", data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:  # Bluesky says why in the answer: a wrong password, a post it refuses
        try:
            why = json.loads(e.read())["message"]
        except (ValueError, KeyError, TypeError):
            why = e.reason
        raise SystemExit(f"Bluesky refused {method.rsplit('.', 1)[-1]} (HTTP {e.code}): {str(why)[:200]}") from None


def facets(text: str) -> list[dict]:
    """Marks each web address as a link: Bluesky shows it as plain text otherwise. Places count in UTF-8 bytes
    (docs.bsky.app/docs/advanced-guides/post-richtext, read 2026-12-29)."""
    out = []
    for m in re.finditer(r"https?://[^\s<>\"、。，．！？；：「」『』（）【】《》〈〉“”‘’]+", text):
        url = m.group(0)
        while url[-1] in ".,;:!?'" or (url[-1] == ")" and url.count(")") > url.count("(")):
            url = url[:-1]
        start = len(text[:m.start()].encode())
        out.append({"index": {"byteStart": start, "byteEnd": start + len(url.encode())},
                    "features": [{"$type": "app.bsky.richtext.facet#link", "uri": url}]})
    return out


def key_of(day: str) -> str:
    """The draft's record key: its date in microseconds, then 10 bits from its name, as 13 base32 characters."""
    t = datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time(), datetime.timezone.utc)
    n = int(t.timestamp()) * 1_000_000 << 10 | zlib.crc32(day.encode()) & 1023
    return "".join(TID[n >> 5 * i & 31] for i in reversed(range(13)))


def existing(did: str, rkey: str) -> dict | None:
    """The post with this key ({"uri", "value"}), or None when Bluesky says there is none (a public read, no key)."""
    q = urllib.parse.urlencode({"repo": did, "collection": POST, "rkey": rkey})
    try:
        with urllib.request.urlopen(f"{PDS}/com.atproto.repo.getRecord?{q}", timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (400, 404) and b"RecordNotFound" in e.read():
            return None
        raise


def due(drafts: Path, sent: Path, today: str) -> tuple[list[Path], list[str]]:
    """The drafts whose day has come and that are not sent, oldest first, and why a file there can never be one."""
    out, odd = [], []
    for p in sorted(drafts.iterdir()) if drafts.is_dir() else []:
        if p.name.startswith("."):
            continue
        try:
            if p.suffix != ".md":
                raise ValueError
            day = datetime.date.fromisoformat(p.stem).isoformat()
        except ValueError:
            odd.append(f"{p.name} is not named for the day it posts, like 2026-12-31.md")
            continue
        if day <= today and not (sent / f"{p.stem}.json").exists():
            out.append(p)
    return out, odd


def post_next(drafts: Path, sent: Path, today: str, handle: str, password: str) -> str | None:
    """Posts the oldest due draft and returns its file name, or None when nothing is due. A draft Bluesky would refuse
    does not hold up the next one; once only such drafts are left, the run fails and names the first."""
    todo, odd = due(drafts, sent, today)
    bad = {p: why for p in todo if (why := wrong(p))}
    skipped = [*bad.values(), *odd]
    for why in skipped:
        print(f"skipped: {why}")
    p = next((p for p in todo if p not in bad), None)
    if p is None:
        if skipped:
            raise SystemExit(f"{skipped[0]}. Fix the file in posts/drafts/ or delete it")
        return None
    session = call("com.atproto.server.createSession", {"identifier": handle, "password": password})
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    record = {"$type": POST, "text": p.read_text(encoding="utf-8").strip(), "createdAt": now}
    if links := facets(record["text"]):
        record["facets"] = links
    rkey = key_of(p.stem)
    there = existing(session["did"], rkey)
    if there and (there.get("value") or {}).get("text") != record["text"]:
        raise SystemExit(f"{p.name}: Bluesky already has a different post made from this day. Delete that post to send this "
                         "one, or give the draft another day")
    uri = there["uri"] if there else call("com.atproto.repo.createRecord", {
        "repo": session["did"], "collection": POST, "rkey": rkey, "record": record}, session["accessJwt"]).get("uri")
    sent.mkdir(parents=True, exist_ok=True)
    (sent / f"{p.stem}.json").write_text(json.dumps({"uri": uri, "posted": now}) + "\n")
    return p.name


def main() -> int:
    name = post_next(Path("posts/drafts"), Path("posts/sent"), datetime.date.today().isoformat(),
                     os.environ["BLUESKY_HANDLE"].strip().removeprefix("@"), os.environ["BLUESKY_APP_PASSWORD"])
    print(f"posted {name}" if name else "nothing to post")
    return 0


if __name__ == "__main__":
    sys.exit(main())
