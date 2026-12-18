"""Deploys one contract to Base Sepolia, only after a current audit with no proven flaw, and records where it went."""

import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path

from pinned import CHAIN, EXPLORER, ready, source_hash

KEY_NAME = "BASE_SEPOLIA_PRIVATE_KEY"
OUT = Path("deployments/base-sepolia.json")


def blockers(root: Path) -> list[str]:
    """Why the audit does not allow a deploy yet; empty when it does."""
    try:
        data = json.loads((root / "audit" / "findings.json").read_text())
    except (OSError, ValueError):
        return ["no audit yet: run job scan first"]
    out = []
    if data.get("source") != source_hash(root):
        out.append("contracts/ changed since the last scan: wait for the scan job to finish, then deploy")
    for p in data.get("pocs", []):
        if p.get("status") == "exploitable":
            out.append(f"{p['id']} is exploitable: its PoC still proves the flaw (ask for a fix, merge it, let scan run)")
        elif p.get("status") != "fixed":
            out.append(f"{p.get('id')} has a broken PoC: fix the test before deploying")
    return out


def chain_problem(rpc) -> str:
    """Refuses every chain but Base Sepolia. rpc(method) returns the JSON-RPC result."""
    try:
        got = int(rpc("eth_chainId"), 16)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"the RPC did not answer ({type(e).__name__})"
    return "" if got == CHAIN["id"] else f"the RPC is chain {got}, not Base Sepolia ({CHAIN['id']}): nothing was sent"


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
            "block": int(receipt.get("blockNumber") or "0x0", 16), "source": source, "verified": verified,
            "explorer": f"{EXPLORER}/address/{addr}"}


def rpc_at(url: str):
    def call(method: str, params=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
        req = urllib.request.Request(url, data=body, headers={"content-type": "application/json",
                                                              "user-agent": "pivotal-audit"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())["result"]
    return call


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
    ready()
    conf = tomllib.loads(Path("deploy.toml").read_text())
    if (b := subprocess.run(["forge", "build"], capture_output=True, text=True, env=forge_env(os.environ))).returncode:
        print(b.stdout[-2000:], b.stderr[-2000:])
        return 1
    ran = subprocess.run(create_argv(conf, url, key), capture_output=True, text=True, timeout=600,
                         env=forge_env(os.environ))
    key = ""
    if ran.returncode != 0:
        print("forge create failed:", (ran.stderr or ran.stdout).replace(KEY_NAME, "the key")[-1500:])
        return 1
    out = json.loads(ran.stdout[ran.stdout.index("{"):])
    receipt = rpc("eth_getTransactionReceipt", [out.get("transactionHash")]) or {}
    # Sourcify needs no API key (docs.base.org/base-chain/quickstart/connecting-to-base); a failure keeps the deploy
    ver = subprocess.run(["forge", "verify-contract", out.get("deployedTo", ""), conf["contract"], "--verifier",
                          "sourcify", "--chain-id", str(CHAIN["id"])], capture_output=True, text=True, timeout=300,
                         env=forge_env(os.environ))
    rec = record(conf["contract"], out, receipt, source_hash(), ver.returncode == 0)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(rec, indent=1) + "\n")
    print(f"deployed {rec['contract']} to {rec['address']} in block {rec['block']}: {rec['explorer']}"
          f" (Sourcify: {'verified' if rec['verified'] else 'not verified'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
