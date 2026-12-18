"""Builds the tracker site in _site/: the page, data.json with every series, the latest note, and alerts.xml (RSS)."""

import csv
import html
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from email.utils import format_datetime

from lib import DATA, ROOT, history, load

OUT = ROOT / "_site"
SITE = ROOT / "track" / "site"
MAX_POINTS = 2000
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/pivotal-tracker"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731


def recent_alerts(limit=50) -> list[dict]:
    p = DATA / "alerts.csv"
    if not p.is_file() or p.is_symlink():
        return []
    with p.open(newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("time") and r.get("text")]
    return [{"time": r["time"], "series": r.get("series", ""), "text": r["text"][:300]} for r in rows[-limit:]][::-1]


def latest_note() -> dict:
    notes = sorted(p for p in (DATA / "notes").glob("*.txt") if p.is_file() and not p.is_symlink())
    if not notes:
        return {}
    return {"date": notes[-1].stem, "lines": notes[-1].read_text(errors="replace").splitlines()[:12]}


def rss(alerts: list[dict], title: str) -> str:
    items = []
    for a in alerts:
        when = datetime.strptime(a["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        items.append(f"<item><title>{E(a['text'])}</title><guid isPermaLink=\"false\">{E(a['time'] + a['series'])}</guid>"
                     f"<pubDate>{format_datetime(when)}</pubDate></item>")
    return (f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>{E(title)} alerts</title>'
            f"<link>https://github.com/{REPO}</link><description>Alerts from {E(title)}</description>"
            f"{''.join(items)}</channel></rss>\n")


def build() -> int:
    series = load()
    errors = {}
    if (DATA / "errors.json").is_file():
        errors = json.loads((DATA / "errors.json").read_text()).get("errors", {})
    out_series = [{"id": s["id"], "title": s["title"], "unit": s.get("unit", ""),
                   "source": s.get("github_stars") and f"https://github.com/{s['github_stars']}" or s["url"],
                   "points": history(s["id"])[-MAX_POINTS:], "error": errors.get(s["id"], "")} for s in series]
    alerts = recent_alerts()
    title = "Tracker"
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for name in ("app.js", "chart.js", "style.css"):
        shutil.copyfile(SITE / name, OUT / name)
    data = {"repo": REPO, "series": out_series, "alerts": alerts[:10], "note": latest_note()}
    blob = json.dumps(data, separators=(",", ":"))
    (OUT / "data.json").write_text(blob)
    inline = blob.replace("<", "\\u003c")  # a data block, never run: no "</script>" can end it early
    (OUT / "alerts.xml").write_text(rss(alerts, title))
    desc = f"{len(series)} numbers read on a schedule by a git-scraping bot on GitHub Actions, with alerts and a weekly AI note."
    (OUT / "index.html").write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title><meta name="description" content="{E(desc)}">
<meta property="og:title" content="{E(title)}"><meta property="og:description" content="{E(desc)}">
<meta property="og:type" content="website"><meta name="twitter:card" content="summary">
<link rel="alternate" type="application/rss+xml" title="Alerts" href="alerts.xml">
<link rel="stylesheet" href="pivotal.css"><link rel="stylesheet" href="style.css"></head>
<body>
<header class="pv-top"><span class="badge">⚡ runs itself</span><a href="https://github.com/{E(REPO)}">source</a></header>
<header><h1>{E(title)}</h1><p class="lead">{E(desc)} Every reading is a commit in
<a href="https://github.com/{E(REPO)}">the repo</a>.</p>
<nav class="ranges" aria-label="Time range"><button data-range="1">24h</button><button data-range="7">7 days</button>
<button data-range="30" class="on">30 days</button><button data-range="0">All</button>
<a class="feed" href="alerts.xml">RSS alerts</a></nav></header>
<main><section id="note" class="note" hidden></section><section id="alerts" class="alerts" hidden></section>
<section id="grid" class="grid"></section></main>
<footer class="pv-foot"><span>made with Pivotal · <a href="https://github.com/0xctx/pivotal">⭐ 0xctx/pivotal</a></span>
<span><a href="https://github.com/0xctx/pivotal-tracker/generate">Track your own numbers</a> ·
<a href="https://github.com/{E(REPO)}/issues/new?template=track.yml">Ask for a new chart</a></span></footer>
<script id="data" type="application/json">{inline}</script>
<script type="module" src="app.js"></script></body></html>
""")
    (OUT / ".nojekyll").write_text("")
    print(f"built {len(series)} series, {sum(len(s['points']) for s in out_series)} readings, {len(alerts)} alerts")
    return 0


if __name__ == "__main__":
    sys.exit(build())
