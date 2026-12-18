"""Saves the text of each new page in wiki/links.md to the private Kaggle store, never to git; 20 pages a run at most."""

import hashlib
import html.parser
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = re.compile(r"^- <(https?://[^\s<>]+)>", re.M)
MAX_PAGES, MAX_BYTES, TRIES = 20, 2_000_000, 3


class Text(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__()
        self.parts, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        self.depth += tag in self.SKIP

    def handle_endtag(self, tag):
        self.depth -= tag in self.SKIP and self.depth > 0

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(data)


def text_of(page: str) -> str:
    t = Text()
    t.feed(page)
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", " ".join(t.parts))).strip()


def key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def new_links(links: str, done: set[str]) -> list[str]:
    out = []
    for url in URL.findall(links):
        if key(url) not in done and url not in out:
            out.append(url)
    return out


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"user-agent": "pivotal-brain-snapshot"})
    with urllib.request.urlopen(req, timeout=30) as r:
        kind = r.headers.get("content-type", "")
        if not kind.startswith(("text/html", "text/plain")):
            raise ValueError(f"not a text page ({kind[:40] or 'no type'})")
        body = r.read(MAX_BYTES + 1)[:MAX_BYTES].decode(r.headers.get_content_charset() or "utf-8", "replace")
    return text_of(body) if kind.startswith("text/html") else body


def main() -> int:
    store = Path(os.environ.get("PIVOTAL_STORE") or "store") / "links"
    store.mkdir(parents=True, exist_ok=True)
    index_path = store / "index.json"
    index = json.loads(index_path.read_text()) if index_path.is_file() else {}
    done = {k for k, v in index.items() if v.get("status") == "ok" or v.get("tries", 0) >= TRIES}
    todo = new_links(Path("wiki/links.md").read_text(encoding="utf-8"), done)[:MAX_PAGES]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for url in todo:
        k, entry = key(url), index.get(key(url), {"url": url, "tries": 0})
        entry["tries"] += 1
        try:
            (store / f"{k}.txt").write_text(f"{url}\n{now}\n\n{fetch(url)}\n", encoding="utf-8")
            entry.update(status="ok", at=now)
        except Exception as e:  # one page failing leaves the others; it is tried again, 3 times in all
            entry.update(status=f"failed: {type(e).__name__}", at=now)
        index[k] = entry
        print(f"{entry['status']}: {url[:80]}")
    index_path.write_text(json.dumps(index, indent=1, sort_keys=True))
    print(f"{len(todo)} page(s) tried, {sum(v.get('status') == 'ok' for v in index.values())} saved in all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
