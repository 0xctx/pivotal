"""Builds the audit report site in _site/: a severity board, the deployment, then each finding with its code and PoC."""

import html
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
REPO = os.environ.get("PIVOTAL_REPO", "")
if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", REPO):
    REPO = "you/pivotal-audit"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'")
LEVELS = ("critical", "high", "medium", "low", "info")
IMPACT = {"High": "high", "Medium": "medium", "Low": "low"}
E = lambda v: html.escape(str(v), quote=True)  # noqa: E731


def meta(text: str) -> tuple[dict, str]:
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    return (dict(re.findall(r"^(\w+): *(.*?) *$", m.group(1), re.M)), m.group(2).strip()) if m else ({}, "")


def excerpt(file: str, first: int, last: int) -> str:
    p = (ROOT / file).resolve()
    if not p.is_relative_to(ROOT / "contracts") or not p.is_file():
        return ""
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    lo, hi = max(first - 2, 1), min(last + 1, first + 18, len(lines))
    return "\n".join(f"{n:>4}  {lines[n - 1]}" for n in range(lo, hi + 1))


def rows(data: dict) -> list[dict]:
    notes = {}
    for p in sorted((ROOT / "audit" / "notes").glob("*.md")):
        m, body = meta(p.read_text(encoding="utf-8"))
        if m.get("id") == p.stem:
            notes[p.stem] = {**m, "body": body}
    pocs = {p["id"]: p for p in data.get("pocs", [])}
    out = []
    for f in data.get("findings", []):
        n = notes.get(f["id"], {})
        out.append({"id": f["id"], "title": f["check"], "file": f["file"], "lines": f["lines"],
                    "severity": n.get("severity") or IMPACT.get(f["impact"], "info"), "verdict": n.get("verdict", ""),
                    "reason": n.get("body") or f["description"], "poc": pocs.get(f["id"]), "by": "Slither"})
    for fid, n in notes.items():
        if fid.startswith("S-") and fid in pocs and not any(r["id"] == fid for r in out):  # Slither no longer sees it
            poc = ROOT / pocs[fid]["file"]
            text = poc.read_text(encoding="utf-8") if poc.is_file() else ""
            seen = re.search(r'"\.\./\.\./(contracts/[\w/.-]+\.sol)"', text)
            out.append({"id": fid, "title": fid[2:].rsplit("-", 1)[0], "file": seen.group(1) if seen else "", "lines": None,
                        "severity": n.get("severity", "info"), "verdict": n.get("verdict", ""), "reason": n["body"],
                        "poc": pocs[fid], "by": "Slither"})
        if fid.startswith("M-") and re.fullmatch(r"\d+-\d+", n.get("lines", "")):
            a, b = (int(x) for x in n["lines"].split("-"))
            out.append({"id": fid, "title": fid[2:].replace("-", " "), "file": n.get("file", ""), "lines": [a, b],
                        "severity": n.get("severity", "info"), "verdict": n.get("verdict", ""), "reason": n["body"],
                        "poc": pocs.get(fid), "by": "the auditor agent"})
    for fid, p in pocs.items():  # a PoC someone wrote with no note yet
        if not any(r["id"] == fid for r in out):
            out.append({"id": fid, "title": re.sub(r"^[MS]-", "", fid).replace("-", " "), "file": p["file"], "lines": None,
                        "severity": "high" if p["status"] == "exploitable" else "info", "verdict": "", "poc": p,
                        "by": "a PoC in this repo", "reason": f"No note yet: audit/notes/{fid}.md says how bad it is. Until "
                        "then a proven flaw counts as high."})
    return sorted(out, key=lambda r: (LEVELS.index(r["severity"]) if r["severity"] in LEVELS else 9, r["id"]))


def card(r: dict) -> str:
    poc = r["poc"]["status"] if r["poc"] else "no PoC"
    verdict = {"real": "real", "false-positive": "false positive"}.get(r["verdict"], "awaiting triage")
    at = f"#L{r['lines'][0]}-L{r['lines'][1]}" if r["lines"] else ""
    src = f"https://github.com/{E(REPO)}/blob/main/{E(r['file'])}{at}"
    code = f"<pre><code>{E(excerpt(r['file'], *r['lines']))}</code></pre>" if r["lines"] else ""
    links = [f'<a href="{src}">source</a>']
    if r["poc"]:
        links.append(f'<a href="https://github.com/{E(REPO)}/blob/main/{E(r["poc"]["file"])}">PoC</a>')
    if r["verdict"] == "real" and poc != "fixed":
        links.append(f'<a href="https://github.com/{E(REPO)}/issues/new?template=fix.yml&amp;title=Fix+{E(r["id"])}'
                     f'&amp;finding={E(r["id"])}">'
                     "ask for a fix</a>")
    return (f'<article class="finding sev-{E(r["severity"])}"><header><span class="sev">{E(r["severity"])}</span>'
            f'<h2>{E(r["title"])}</h2><code class="id">{E(r["id"])}</code></header>'
            f'<p class="tags"><span class="tag">{E(verdict)}</span><span class="tag poc-{E(poc.replace(" ", "-"))}">'
            f'{E(poc)}</span><span class="tag">found by {E(r["by"])}</span></p>'
            f'<p>{E(r["reason"][:900])}</p>{code}'
            f'<p class="links">{" · ".join(links)}</p></article>')


def deployed() -> str:
    """The latest deploy to Base Sepolia, from deployments/base-sepolia.json, or an invitation to make one."""
    try:
        d = json.loads((ROOT / "deployments" / "base-sepolia.json").read_text())
    except (OSError, ValueError):
        return ('<section class="deploy"><h2>Not deployed yet</h2><p>When the audit finds no proven flaw, run the '
                '<code>deploy</code> job to put this contract on Base Sepolia. The README walks you through it.</p></section>')
    if not (re.fullmatch(r"0x[0-9a-fA-F]{40}", str(d.get("address"))) and str(d.get("explorer", "")).startswith(
            "https://sepolia.basescan.org/address/")):
        return ""
    return (f'<section class="deploy"><h2>Live on Base Sepolia</h2><p><b>{E(d.get("contract"))}</b> at '
            f'<a href="{E(d["explorer"])}"><code>{E(d["address"])}</code></a>'
            f'{", block " + E(d["block"]) if d.get("block") else ""}'
            f'{", source verified on Sourcify" if d.get("verified") is True else ""}.</p></section>')


def build() -> int:
    data = json.loads((ROOT / "audit" / "findings.json").read_text())
    found = rows(data)
    fixed = [r for r in found if r["poc"] and r["poc"]["status"] == "fixed"]
    still = [r for r in found if r not in fixed and r["verdict"] != "false-positive"]
    count = {lv: sum(r["severity"] == lv for r in still) for lv in LEVELS}
    waiting = sum(not r["verdict"] for r in found)
    c, t = data["chain"], data["tests"]
    where = (f"on a {E(c['name'])} fork (chain {E(c['id'])}) at block {E(c['block'])}" if c.get("block")
             else f"on a local chain with {E(c['name'])}'s rules (the fork did not answer)")
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    shutil.copyfile(ROOT / "site" / "style.css", OUT / "style.css")
    board = "".join(f'<li class="sev-{lv}"><b>{count[lv]}</b>{lv}</li>' for lv in LEVELS)
    board += f'<li class="poc-fixed"><b>{len(fixed)}</b>fixed</li>' if fixed else ""
    desc = "A free AI smart-contract audit on GitHub Actions: Slither finds, an agent triages and proves, you fix and deploy."
    (OUT / "index.html").write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Audit report</title><meta name="description" content="{E(desc)}">
<meta property="og:title" content="Audit report"><meta property="og:description" content="{E(desc)}">
<meta property="og:type" content="website"><meta name="twitter:card" content="summary">
<link rel="stylesheet" href="pivotal.css"><link rel="stylesheet" href="style.css"></head>
<body>
<header class="pv-top"><span class="badge">⚡ runs itself</span><a href="https://github.com/{E(REPO)}">source</a></header>
<header class="hero"><h1>Audit report</h1><p class="lead">{E(desc)} Proofs of concept ran {where}.
Tests: {E(t.get('passed', 0))} passed, {E(t.get('failed', 0))} failed. {waiting} finding(s) await triage.</p>
<ul class="board">{board}</ul>{deployed()}</header>
<main>{"".join(card(r) for r in found) or "<p>No findings.</p>"}</main>
<footer class="pv-foot"><span>made with Pivotal · <a href="https://github.com/0xctx/pivotal">⭐ 0xctx/pivotal</a></span>
<span><a href="https://github.com/0xctx/pivotal-audit/generate">Audit and deploy your own contracts</a> · Base Sepolia,
testnet only</span></footer>
</body></html>
""")
    (OUT / ".nojekyll").write_text("")
    print(f"built the report: {len(found)} finding(s), {waiting} awaiting triage")
    return 0


if __name__ == "__main__":
    sys.exit(build())
