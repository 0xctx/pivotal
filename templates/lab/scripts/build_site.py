"""Builds the lab site in _site/: the model catalog with a tier filter, the bench leaderboard, and a playground page."""

import html
import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/pivotal-gpu"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src https:; base-uri 'none'; "
       "form-action 'none'")
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731


def page(title: str, desc: str, body: str, script: str = "") -> str:
    js = f'<script src="{script}"></script>' if script else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title><meta name="description" content="{E(desc)}">
<meta property="og:title" content="{E(title)}"><meta property="og:description" content="{E(desc)}">
<link rel="stylesheet" href="pivotal.css"><link rel="stylesheet" href="style.css">{js}</head>
<body>
<header class="pv-top"><span class="badge">⚡ runs itself</span><a href="index.html">models</a>
<a href="playground.html">playground</a><a href="https://github.com/{E(REPO)}">source</a></header>
<header class="hero"><h1>{E(title)}</h1><p class="lead">{E(desc)}</p></header>
<main>{body}</main>
<footer class="pv-foot"><span>made with Pivotal · <a href="https://github.com/0xctx/pivotal">⭐ 0xctx/pivotal</a></span>
<span><a href="https://github.com/0xctx/pivotal-gpu/generate">Run your own lab</a></span></footer>
</body></html>
"""


def gb(files: list[dict]) -> str:
    return f"{sum(f['size'] for f in files) / 1e9:.1f} GB"


def best(runs: list[dict]) -> dict[str, dict]:
    """Per model, its latest bench run's rows that the model itself answered (fallback rows never count)."""
    out = {}
    for run in runs:
        rows = {r["prompt"]: r for r in run.get("rows", []) if r.get("ok") and not r.get("fallback")}
        if rows:
            out[run["gpu"]] = {"date": run["date"], "rows": rows}
    return out


def build() -> int:
    doc = json.loads((ROOT / "models.json").read_text())
    serving = tomllib.loads((ROOT / "pivotal.toml").read_text()).get("gpu", {}).get("model", "")
    bench_file = ROOT / "bench" / "results.json"
    measured = best(json.loads(bench_file.read_text())["runs"] if bench_file.is_file() else [])
    rows = []
    for name, m in sorted(doc["models"].items(), key=lambda kv: (kv[1]["tier"] != "official", kv[0])):
        b = measured.get(name, {}).get("rows", {})
        cells = "".join(f"<td>{E(b[p]['decode_tps']) if p in b and b[p]['decode_tps'] is not None else '–'}</td>"
                        for p in ("chat", "long", "code"))
        tool = b.get("tool", {}).get("tool_valid")
        kinds = " ".join(["official" if m["tier"] == "official" else "community"] + m["labels"])
        hosts = ", ".join(f"{h} {gb(v['files'])}" for h, v in m["hosts"].items())
        speeds = f"{cells}<td>{'yes' if tool else 'no' if tool is False else '–'}</td>" if measured else ""
        rows.append(f'<tr data-kind="{E(kinds)}"><td><a href="https://huggingface.co/{E(m["repo"])}">{E(name)}</a>'
                    f'{" <b>serving</b>" if name == serving else ""}</td><td>{E(m["tier"])}'
                    f'{"".join(f" <span class=tag>{E(x)}</span>" for x in m["labels"])}</td><td>{E(hosts)}</td>'
                    f"{speeds}</tr>")
    heads = "<th>chat tok/s</th><th>14k tok/s</th><th>code tok/s</th><th>tool call</th>" if measured else ""
    note = ("Decode tokens per second from this repo's bench job, on the free GPU the model ran on; – is not measured yet. "
            "A row answered by a fallback model never counts." if measured else
            "Serve one and run the job <code>bench</code>: its speeds show here.")
    table = ('<p class="filter"><label>Show <select id="kind"><option value="">all</option><option>official</option>'
             '<option>community</option><option>uncensored</option></select></label></p>'
             '<table id="models"><thead><tr><th>model</th><th>tier</th><th>GPU files</th>' + heads + "</tr></thead><tbody>"
             + "".join(rows) + f"</tbody></table><p class=note>{note}</p>")
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for f in ("style.css", "lab.js"):
        shutil.copyfile(ROOT / "site" / f, OUT / f)
    (OUT / "index.html").write_text(page(
        "Open models on free GPUs", "Open models ready to serve on your own Modal or Kaggle GPU, each file pinned "
        "by sha256. The scout proposes new ones every week, and the bench measures the one you serve.", table, "lab.js"))
    (OUT / "playground.html").write_text(page(
        "Playground", "Chat with your own endpoint. The URL and key stay in this tab's memory only.",
        (ROOT / "site" / "playground.html").read_text().replace("{REPO}", E(REPO)), "lab.js"))
    (OUT / ".nojekyll").write_text("")
    print(f"built the site: {len(rows)} models, {len(measured)} measured")
    return 0


if __name__ == "__main__":
    sys.exit(build())
