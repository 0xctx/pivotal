"""Shared helpers for the KB scripts: frontmatter, timestamps, the job's queue files, and HTTP with no extra package."""

import json
import os
import re
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # the kb/ folder
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def raw_path(vid: str, write: bool = False) -> Path:
    """Where a raw transcript lives: the Kaggle store (/store/raw, private) when the job has it, else kb/raw in git.
    Reading also falls back to kb/raw, which holds the demo transcript."""
    store = os.environ.get("PIVOTAL_STORE")
    in_store = Path(store) / "raw" / f"{vid}.md" if store else None
    if in_store and (write or in_store.exists()):
        return in_store
    return ROOT / "raw" / f"{vid}.md"


def frontmatter(text: str) -> tuple[dict, str]:
    """Simple `key: value` frontmatter (strings and [a, b] lists); the body after it."""
    if not text.startswith("---\n"):
        return {}, text
    head, _, body = text[4:].partition("\n---\n")
    meta = {}
    for line in head.splitlines():
        k, sep, v = line.partition(":")
        if not sep:
            continue
        v = v.strip()
        try:  # written by render_frontmatter: JSON strings and lists
            parsed = json.loads(v)
        except ValueError:
            parsed = None
        if isinstance(parsed, str) or (isinstance(parsed, list) and all(isinstance(x, str) for x in parsed)):
            meta[k.strip()] = parsed
        elif v.startswith("[") and v.endswith("]"):  # written by hand
            meta[k.strip()] = [x.strip().strip('"') for x in v[1:-1].split(",") if x.strip()]
        else:
            meta[k.strip()] = v.strip('"')
    return meta, body


def render_frontmatter(meta: dict) -> str:
    lines = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            lines.append(f"{k}: [{', '.join(json.dumps(str(x)) for x in v)}]")
        else:
            lines.append(f"{k}: {json.dumps(str(v))}")
    return "\n".join(lines) + "\n---\n"


def hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def seconds(stamp: str) -> int:
    h, m, s = (int(x) for x in stamp.split(":"))
    return h * 3600 + m * 60 + s


def items() -> list[dict]:
    p = Path(os.environ.get("PIVOTAL_ITEMS", "/in/items.jsonl"))
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def out(name: str, rows: list[dict]) -> None:
    folder = Path(os.environ.get("PIVOTAL_OUT", "/out"))
    with open(folder / name, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def post_json(url: str, body: dict, headers: dict | None = None, timeout: int = 300) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


UNSPACED = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")  # Thai to Chinese: no spaces


def norm(text: str) -> str:
    """Lower case, letters and digits of any script, single spaces: how quotes are compared with transcripts."""
    return " ".join(re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", text).lower()).split())


def transcript_text(raw_md: str) -> list[tuple[int, str]]:
    """[(seconds, text)] from a raw transcript's `[hh:mm:ss] text` lines."""
    rows = []
    for line in raw_md.splitlines():
        m = re.match(r"\[(\d\d:\d\d:\d\d)\] (.*)", line)
        if m:
            rows.append((seconds(m.group(1)), m.group(2)))
    return rows


def find_quote(quote: str, rows: list[tuple[int, str]]) -> int | None:
    """The second where a quote starts, if it is verbatim in the transcript (spanning lines is fine); else None."""
    q = norm(quote)
    if len(q.split()) < 4 and not (UNSPACED.search(q) and len(q) >= 8):
        return None
    joined, starts = "", []
    for sec, text in rows:
        starts.append((len(joined), sec))
        joined += norm(text) + " "
    at = joined.find(q)
    if at < 0:
        return None
    best = 0
    for pos, sec in starts:
        if pos <= at:
            best = sec
    return best
