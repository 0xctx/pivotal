"""Deploys one contract to Base Sepolia, only after a current audit with no proven flaw, and records where it went."""

import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.request
from http.client import HTTPException
from pathlib import Path

from check_audit import VERDICTS, meta, strays
from pinned import CHAIN, EXPLORER, ready, source_hash

KEY_NAME = "BASE_SEPOLIA_PRIVATE_KEY"
NOT_REAL = "; if the flaw is not real, delete the PoC, and in its note write verdict: false-positive and drop the poc: line"
SOURCIFY = "https://sourcify.dev/server/v2/contract"
OUT = Path("deployments/base-sepolia.json")


def blockers(root: Path) -> list[str]:
    """Why the audit does not allow a deploy yet; empty when it does."""
    try:
        data = json.loads((root / "audit" / "findings.json").read_text())
    except (OSError, ValueError):
        return ["no audit yet: run job scan first"]
    tests, pocs = (data.get("tests"), data.get("pocs")) if isinstance(data, dict) else (None, None)
    if not isinstance(tests, dict) or not isinstance(tests.get("failed"), int) or not isinstance(pocs, list) \
            or not all(isinstance(p, dict) for p in pocs):
        return ["audit/findings.json is incomplete: run job scan again"]
    out = []
    if data.get("source") != source_hash(root):
        out.append("the code, a test or a setting changed since the last scan: wait for the scan job to finish, then deploy")
    ran = {p.get("id") for p in pocs}
    there = {p.name.removesuffix(".t.sol") for p in (root / "test" / "poc").glob("*.t.sol")}
    out += [f"{i} has a PoC the last scan did not run: run job scan" for i in sorted(there - ran)]
    for note in sorted((root / "audit" / "notes").glob("*.md")):
        verdict = meta(note.read_text(encoding="utf-8")).get("verdict")
        if verdict not in VERDICTS:
            out.append(f"audit/notes/{note.name} has no verdict the gate can read: write real or false-positive")
        if verdict == "real" and note.stem not in ran & there:
            out.append(f"{note.stem} is marked real but has no PoC: put its PoC back or write one, or, when the contract it "
                       f"is about is gone, delete audit/notes/{note.name}{NOT_REAL}")
    out += strays(root)
    if n := tests["failed"]:
        out.append(f"{n} test{'' if n == 1 else 's'} failed in the last scan: fix them, let scan run, then deploy")
    for p in pocs:
        if p.get("status") == "exploitable":
            out.append(f"{p.get('id')} is exploitable: its PoC still proves the flaw (ask for a fix, merge it, let scan run)")
        elif p.get("status") == "unproven":
            out.append(f"{p.get('id')} has never failed, so it proves no fix: put the flaw back, let scan see the PoC fail, "
                       f"then fix it{NOT_REAL}")
        elif p.get("status") != "fixed":
            out.append(f"{p.get('id')} has a broken PoC: fix the test before deploying")
    return out


def chain_problem(rpc) -> str:
    """Refuses every chain but Base Sepolia. rpc(method) returns the JSON-RPC result."""
    try:
        got = int(rpc("eth_chainId"), 16)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as e:
        return f"the RPC did not answer ({type(e).__name__})"
    return "" if got == CHAIN["id"] else f"the RPC is chain {got}, not Base Sepolia ({CHAIN['id']}): nothing was sent"


def target_problem(conf: dict) -> str:
    """deploy.toml names a contract the audit read: one in contracts/, as path:Name."""
    got = conf.get("contract")
    ok = isinstance(got, str) and re.fullmatch(r"contracts/[\w/.-]+\.sol:\w+", got) and ".." not in got
    return "" if ok else 'deploy.toml: contract is "contracts/<file>.sol:<Name>", a contract the audit read'


def key_problem(key: str) -> str:
    """A raw 32-byte hex key only; the message never repeats what was given."""
    return "" if re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", key.strip()) else \
        f"the secret {KEY_NAME} must be a raw private key: 64 hex characters, with or without 0x"


def forge_env(env: dict) -> dict:
    """forge's environment: everything but the key, so no code it compiles or runs can read the key from it."""
    return {**{k: v for k, v in env.items() if k != KEY_NAME}, "FOUNDRY_FFI": "false"}


def create_argv(conf: dict, rpc_url: str, key: str) -> list[str]:
    argv = ["forge", "create", conf["contract"], "--rpc-url", rpc_url, "--private-key", key, "--broadcast", "--json"]
    if conf.get("args"):
        argv += ["--constructor-args", *[str(a) for a in conf["args"]]]
    return argv


def record(contract: str, out: dict, receipt: dict, source: str, verified: bool) -> dict:
    """The fixed public record: chain, contract, address, transaction, block, the code's hash and the explorer link."""
    addr, tx = str(out.get("deployedTo", "")), str(out.get("transactionHash", ""))
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", addr) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", tx):
        raise SystemExit("forge did not report a deployed address and transaction")
    return {"chain": CHAIN["id"], "contract": contract.split(":")[-1], "address": addr, "tx": tx,
            "block": int(receipt["blockNumber"], 16) if receipt.get("blockNumber") else None,
            "source": source, "verified": verified,
            "explorer": f"{EXPLORER}/address/{addr}"}


def rpc_at(url: str):
    def call(method: str, params=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
        req = urllib.request.Request(url, data=body, headers={"content-type": "application/json",
                                                              "user-agent": "pivotal-audit"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())["result"]
    return call


def matched(address: str) -> bool:
    """Whether Sourcify says it holds this contract's source. forge only hands the source in; the check takes a while."""
    for _ in range(12):
        try:
            with urllib.request.urlopen(f"{SOURCIFY}/{CHAIN['id']}/{address}", timeout=30) as r:
                if json.loads(r.read()).get("match"):
                    return True
        except (OSError, HTTPException, ValueError, AttributeError):
            pass  # 404 until it is there
        time.sleep(5)
    return False


def main() -> int:
    key = os.environ.pop(KEY_NAME, "")
    if why := key_problem(key):
        print(why)
        return 1
    if why := blockers(Path(".")):
        print("not deploying: the audit says no.\n- " + "\n- ".join(why))
        return 1
    url = os.environ.get("AUDIT_RPC") or CHAIN["rpc"]  # AUDIT_RPC is for the tests' local chain
    rpc = rpc_at(url)
    if why := chain_problem(rpc):
        print(why)
        return 1
    conf = tomllib.loads(Path("deploy.toml").read_text())
    if why := target_problem(conf):
        print(why)
        return 1
    ready()
    if (b := subprocess.run(["forge", "build"], capture_output=True, text=True, env=forge_env(os.environ))).returncode:
        print(b.stdout[-2000:], b.stderr[-2000:])
        return 1
    look = (f"The contract may be on the chain: look at your account on {EXPLORER} before you run deploy again.")
    hide = lambda text: re.sub(r"(?i)(0x)?" + key.strip().lower().removeprefix("0x"), "(the key)", text)[-1500:]  # noqa: E731
    try:
        ran = subprocess.run(create_argv(conf, url, key), capture_output=True, text=True, timeout=600,
                             env=forge_env(os.environ))
    except subprocess.TimeoutExpired:  # its own text would show the command, and the key in it
        print("forge create did not finish in 10 minutes.", look)
        return 1
    if ran.returncode != 0:
        print("forge create failed:", hide(ran.stderr or ran.stdout))
        return 1
    try:
        out = json.loads(ran.stdout[ran.stdout.index("{"):])
    except ValueError:
        print("forge create gave no address:", hide(ran.stdout), look)
        return 1
    # The contract is on the chain now, so nothing below may lose its address: both calls can fail and it is recorded.
    receipt, verified = {}, False
    try:
        receipt = rpc("eth_getTransactionReceipt", [out.get("transactionHash")]) or {}
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as e:
        print(f"no receipt yet ({type(e).__name__}): the record has no block number")
    if url == CHAIN["rpc"]:  # a test chain's contract is no business of a public service
        try:  # Sourcify needs no API key (docs.base.org/base-chain/quickstart/connecting-to-base)
            subprocess.run(["forge", "verify-contract", out.get("deployedTo", ""), conf["contract"], "--verifier", "sourcify",
                            "--chain-id", str(CHAIN["id"])], capture_output=True, text=True, timeout=300,
                           env=forge_env(os.environ))
            verified = matched(out.get("deployedTo", ""))
        except subprocess.TimeoutExpired:
            print("Sourcify did not answer in 5 minutes")
    rec = record(conf["contract"], out, receipt, source_hash(), verified)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(rec, indent=1) + "\n")
    print(f"deployed {rec['contract']} to {rec['address']}: {rec['explorer']}"
          f" (Sourcify: {'verified' if rec['verified'] else 'not verified'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
