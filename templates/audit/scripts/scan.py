"""Builds and tests the contracts, runs Slither, proves the PoCs on a Base Sepolia fork, and writes audit/findings.json."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from http.client import HTTPException
from pathlib import Path

from pinned import CHAIN, TOOLS, ready, source_hash

IMPACTS = ("High", "Medium", "Low", "Informational", "Optimization")
POC = re.compile(r"test/poc/([A-Za-z0-9_-]{1,80})\.t\.sol:")


def finding_id(d: dict) -> str:
    names = sorted(f"{e.get('type')}:{e.get('name')}" for e in d.get("elements", []) if e.get("type") in ("function", "contract"))
    first = (d.get("elements") or [{}])[0].get("source_mapping", {}).get("filename_relative", "")
    digest = hashlib.sha256("|".join([d["check"], first, *names]).encode()).hexdigest()[:8]
    return f"S-{d['check']}-{digest}"


def findings(doc: dict) -> list[dict]:
    """Slither's detector results as fixed-schema findings, most severe first, one per id."""
    if not doc.get("success"):
        raise SystemExit(f"slither failed: {str(doc.get('error'))[:300]}")
    out = {}
    for d in (doc.get("results") or {}).get("detectors", []):
        maps = [e.get("source_mapping") or {} for e in d.get("elements") or [{}]]
        if maps[0].get("filename_relative", "").startswith(("lib/", "test/")):
            continue  # a library or a test: built, never deployed on its own
        sm = maps[0]
        lines = sm.get("lines") or [0]
        f = {"id": finding_id(d), "tool": "slither", "check": d["check"], "impact": d["impact"],
             "confidence": d["confidence"], "file": sm.get("filename_relative", ""), "lines": [min(lines), max(lines)],
             "description": " ".join(d.get("description", "").split())[:300]}
        if same := out.get(f["id"]):  # one kind of flaw twice in one function is one finding that names both places
            same["lines"] = [min(same["lines"][0], f["lines"][0]), max(same["lines"][1], f["lines"][1])]
            same["description"] = f"{same['description']} Also: {f['description']}"[:600]
        out.setdefault(f["id"], f)
    return sorted(out.values(), key=lambda f: (IMPACTS.index(f["impact"]) if f["impact"] in IMPACTS else 9, f["id"]))


def outcomes(forge_json: str) -> dict:
    """`forge test --json` as {"file:Contract.test()": "pass", "skipped", "exploited" or "error"}."""
    out = {}
    for suite, s in (json.loads(forge_json) if forge_json.strip().startswith("{") else {}).items():
        for name, r in ((s or {}).get("test_results") or {}).items():
            reason = str(r.get("reason") or "")
            out[f"{suite}.{name}"] = ({"Success": "pass", "Skipped": "skipped"}.get(r.get("status")) or
                                      ("exploited" if reason.startswith("exploited") else "error"))
    return out


def tally(res: dict) -> dict:
    """The repo's own tests, counted; a skipped one is neither passed nor failed."""
    bad = sorted(k for k, v in res.items() if v not in ("pass", "skipped"))
    return {"passed": sum(v == "pass" for v in res.values()), "failed": len(bad), "failing": bad[:20]}


def pocs(res: dict, where: str, files=None, before=()) -> list[dict]:
    """A PoC states what should be true and fails with "exploited: ..." while the flaw is there. Any other failure is
    a broken PoC, never a proof, and so is a PoC in `files` ({id: sha256}) that gave no result at all. A PoC that passes
    shows a fix only when an earlier scan (`before`, its PoCs) saw this same file fail; until then it is unproven."""
    files = files or {}
    proved = {p.get("id") for p in before if p.get("proved") and p.get("sha256") == files.get(p.get("id"))}
    by = {i: ["error"] for i in files if not any((m := POC.match(t)) and m.group(1) == i for t in res)}
    for test, how in res.items():
        if m := POC.match(test):
            by.setdefault(m.group(1), []).append(how)
    out = []
    for i, v in sorted(by.items()):
        status = ("broken" if {"error", "skipped"} & set(v) else "exploitable" if "exploited" in v
                  else "fixed" if i in proved else "unproven")
        out.append({"id": i, "file": f"test/poc/{i}.t.sol", "status": status, "where": where, "sha256": files.get(i),
                    "proved": i in proved or status == "exploitable"})
    return out


def last_pocs() -> list[dict]:
    """The PoCs of the scan before this one; none when there is no readable one."""
    try:
        got = json.loads(Path("audit/findings.json").read_text())["pocs"]
        return [p for p in got if isinstance(p, dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def rpc(method: str) -> str:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": []}).encode()
    req = urllib.request.Request(CHAIN["rpc"], data=body, headers={"content-type": "application/json",
                                                                   "user-agent": "pivotal-audit"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())["result"]


def fork_block() -> int | None:
    """The Base Sepolia block the PoCs run at, read-only; None when the public RPC does not answer."""
    try:
        if int(rpc("eth_chainId"), 16) != CHAIN["id"]:
            return None
        return int(rpc("eth_blockNumber"), 16)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as e:
        print(f"no Base Sepolia fork this run ({type(e).__name__}); the PoCs run on a local chain")
        return None


def forge(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["forge", *args], capture_output=True, text=True, timeout=900)


def compiler_says(b: subprocess.CompletedProcess) -> str:
    """The compiler's first error on one line, with its place."""
    text = f"{b.stdout}\n{b.stderr}"
    m = re.search(r"^Error \(\d+\): .*", text, re.M) or re.search(r"^Error: .*", text, re.M)
    at = re.search(r"^\s*(--> \S+)", text[m.end():], re.M) if m else None
    return (m.group(0).strip() + (f" {at.group(1)}" if at else ""))[:300] if m else " ".join(text.split())[-300:]


def back(aside: list[Path]) -> None:
    for p in aside:
        shutil.move(p, Path("test/poc") / p.name)


def build() -> tuple[bool, list[Path]]:
    """(whether the contracts and tests compile, the PoCs that do not). Those are moved out of the way, so that one bad
    proof stops nothing else; back() returns them."""
    first = forge("build")
    if first.returncode == 0:
        return True, []
    out = Path(tempfile.mkdtemp())
    aside = [Path(shutil.move(p, out / p.name)) for p in sorted(Path("test/poc").glob("*.t.sol"))]
    if (b := forge("build") if aside else first).returncode != 0:
        back(aside)
        print(b.stdout[-3000:], b.stderr[-3000:])
        print(compiler_says(b))
        return False, []
    bad = []
    for p in aside:
        back([p])
        if (b := forge("build")).returncode != 0:
            bad.append(Path(shutil.move(Path("test/poc") / p.name, p)))
            print(f"test/poc/{p.name} does not compile, so it proves nothing: {compiler_says(b)}")
    return True, bad


def report(data: dict) -> str:
    out = ["# Audit report", "", "Written by the `scan` job from `audit/findings.json`. Triage notes are in "
           "[`audit/notes/`](notes/).", ""]
    t, c = data["tests"], data["chain"]
    where = f"a {c['name']} fork at block {c['block']}" if c.get("block") else "a local chain (the fork did not answer)"
    out += [f"- Tests: {t['passed']} passed, {t['failed']} failed.",
            f"- PoCs ran on {where}." if data["pocs"] else "- No PoCs yet.",
            f"- Tools: forge {TOOLS['forge']}, solc {TOOLS['solc']}, slither {TOOLS['slither']}.", "",
            "| Finding | Impact | Where | PoC |", "|---|---|---|---|"]
    status = {p["id"]: p["status"] for p in data["pocs"]}
    for f in data["findings"]:
        out.append(f"| `{f['id']}` | {f['impact']} | `{f['file']}` lines {f['lines'][0]}-{f['lines'][1]} | "
                   f"{status.get(f['id'], 'none yet')} |")
    for p in data["pocs"]:
        if not any(f["id"] == p["id"] for f in data["findings"]):
            by = "no longer reported by Slither" if p["id"].startswith("S-") else "not from Slither"
            out.append(f"| `{p['id']}` ({by}) | see its PoC | `{p['file']}` | {p['status']} |")
    return "\n".join(out) + "\n"


def main() -> int:
    ready()
    ok, aside = build()
    if not ok:
        return 1
    ran = forge("test", "--json", "--no-match-path", "test/poc/*")
    main_tests = outcomes(ran.stdout)
    if ran.returncode != 0 and not main_tests:
        print(f"forge ran no tests: {ran.stdout[-1500:]} {ran.stderr[-1500:]}")
        return 1
    block = fork_block()
    if block:
        os.environ.pop("FOUNDRY_OFFLINE")
        ran = forge("test", "--json", "--match-path", "test/poc/*", "--fork-url", CHAIN["rpc"],
                    "--fork-block-number", str(block))
        os.environ["FOUNDRY_OFFLINE"] = "true"
        if not ran.stdout.strip().startswith("{"):
            print(f"the fork run failed ({ran.stderr.strip()[-200:]}); the PoCs run on a local chain")
            block = None
    errors = lambda r: sum(v == "error" for v in outcomes(r.stdout).values())  # noqa: E731
    if not block or errors(ran):  # an RPC that stops answering half way breaks a sound proof; a broken one breaks here too
        local = forge("test", "--json", "--match-path", "test/poc/*")
        if not block or errors(local) < errors(ran):
            ran, block = local, None
    sl = subprocess.run(["slither", ".", "--json", "/tmp/slither.json"], capture_output=True, text=True, timeout=900)
    back(aside)
    if not Path("/tmp/slither.json").is_file():
        print(sl.stdout[-2000:], sl.stderr[-2000:])
        return 1
    proofs = pocs(outcomes(ran.stdout), "fork" if block else "local",
                  {p.name.removesuffix(".t.sol"): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in Path("test/poc").glob("*.t.sol")}, last_pocs())
    data = {"version": 1, "source": source_hash(), "chain": {**CHAIN, "block": block}, "tools": TOOLS,
            "tests": tally(main_tests),
            "findings": findings(json.loads(Path("/tmp/slither.json").read_text())), "pocs": proofs}
    Path("audit").mkdir(exist_ok=True)
    Path("audit/findings.json").write_text(json.dumps(data, indent=1) + "\n")
    Path("audit/report.md").write_text(report(data))
    print(f"{len(data['findings'])} finding(s), {len(proofs)} PoC(s), tests {data['tests']['passed']} passed "
          f"{data['tests']['failed']} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
