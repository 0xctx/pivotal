"""Builds and tests the contracts, runs Slither, proves the PoCs on a Base Sepolia fork, and writes audit/findings.json."""

import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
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
        sm = (d.get("elements") or [{}])[0].get("source_mapping", {})
        lines = sm.get("lines") or [0]
        f = {"id": finding_id(d), "tool": "slither", "check": d["check"], "impact": d["impact"],
             "confidence": d["confidence"], "file": sm.get("filename_relative", ""), "lines": [min(lines), max(lines)],
             "description": " ".join(d.get("description", "").split())[:300]}
        out.setdefault(f["id"], f)
    return sorted(out.values(), key=lambda f: (IMPACTS.index(f["impact"]) if f["impact"] in IMPACTS else 9, f["id"]))


def outcomes(forge_json: str) -> dict:
    """`forge test --json` as {"file:Contract.test()": "pass", "exploited" or "error"}."""
    out = {}
    for suite, s in json.loads(forge_json or "{}").items():
        for name, r in s.get("test_results", {}).items():
            reason = str(r.get("reason") or "")
            out[f"{suite}.{name}"] = ("pass" if r.get("status") == "Success" else
                                      "exploited" if reason.startswith("exploited") else "error")
    return out


def pocs(res: dict, where: str) -> list[dict]:
    """A PoC states what should be true and fails with "exploited: ..." while the flaw is there. Any other failure is
    a broken PoC, never a proof."""
    by = {}
    for test, how in res.items():
        if m := POC.match(test):
            by.setdefault(m.group(1), []).append(how)
    status = lambda v: "broken" if "error" in v else "exploitable" if "exploited" in v else "fixed"  # noqa: E731
    return [{"id": i, "file": f"test/poc/{i}.t.sol", "status": status(v), "where": where} for i, v in sorted(by.items())]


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
    except (OSError, ValueError, KeyError) as e:
        print(f"no Base Sepolia fork this run ({type(e).__name__}); the PoCs run on a local chain")
        return None


def forge(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["forge", *args], capture_output=True, text=True, timeout=900)


def report(data: dict) -> str:
    out = ["# Audit report", "", "Written by the `scan` job from `audit/findings.json`. Triage notes are in "
           "[`audit/notes/`](notes/).", ""]
    t, c = data["tests"], data["chain"]
    where = f"a {c['name']} fork at block {c['block']}" if c.get("block") else "a local chain (the fork did not answer)"
    out += [f"- Tests: {t['passed']} passed, {t['failed']} failed.", f"- PoCs ran on {where}.",
            f"- Tools: forge {TOOLS['forge']}, solc {TOOLS['solc']}, slither {TOOLS['slither']}.", "",
            "| Finding | Impact | Where | PoC |", "|---|---|---|---|"]
    status = {p["id"]: p["status"] for p in data["pocs"]}
    for f in data["findings"]:
        out.append(f"| `{f['id']}` | {f['impact']} | `{f['file']}` lines {f['lines'][0]}-{f['lines'][1]} | "
                   f"{status.get(f['id'], 'none yet')} |")
    for p in data["pocs"]:
        if not any(f["id"] == p["id"] for f in data["findings"]):
            out.append(f"| `{p['id']}` (found by the auditor) | see its note | `{p['file']}` | {p['status']} |")
    return "\n".join(out) + "\n"


def main() -> int:
    ready()
    if (b := forge("build")).returncode != 0:
        print(b.stdout[-3000:], b.stderr[-3000:])
        return 1
    main_tests = {k: v == "pass" for k, v in outcomes(forge("test", "--json", "--no-match-path", "test/poc/*").stdout).items()}
    block = fork_block()
    if block:
        os.environ.pop("FOUNDRY_OFFLINE")
        ran = forge("test", "--json", "--match-path", "test/poc/*", "--fork-url", CHAIN["rpc"],
                    "--fork-block-number", str(block))
        os.environ["FOUNDRY_OFFLINE"] = "true"
        if not ran.stdout.strip().startswith("{"):
            print(f"the fork run failed ({ran.stderr.strip()[-200:]}); the PoCs run on a local chain")
            block = None
    if not block:
        ran = forge("test", "--json", "--match-path", "test/poc/*")
    proofs = pocs(outcomes(ran.stdout) if ran.stdout.strip().startswith("{") else {}, "fork" if block else "local")
    sl = subprocess.run(["slither", ".", "--json", "/tmp/slither.json"], capture_output=True, text=True, timeout=900)
    if not Path("/tmp/slither.json").is_file():
        print(sl.stdout[-2000:], sl.stderr[-2000:])
        return 1
    data = {"version": 1, "source": source_hash(), "chain": {**CHAIN, "block": block}, "tools": TOOLS,
            "tests": {"passed": sum(main_tests.values()), "failed": sum(not v for v in main_tests.values()),
                      "failing": sorted(k for k, v in main_tests.items() if not v)[:20]},
            "findings": findings(json.loads(Path("/tmp/slither.json").read_text())), "pocs": proofs}
    Path("audit").mkdir(exist_ok=True)
    Path("audit/findings.json").write_text(json.dumps(data, indent=1) + "\n")
    Path("audit/report.md").write_text(report(data))
    print(f"{len(data['findings'])} finding(s), {len(proofs)} PoC(s), tests {data['tests']['passed']} passed "
          f"{data['tests']['failed']} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
