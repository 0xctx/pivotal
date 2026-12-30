"""Downloads forge and solc for the audit's jobs, checks each against its pinned sha256, and hashes what the audit read."""

import hashlib
import io
import os
import tarfile
import urllib.request
from pathlib import Path

# Every tool is pinned by sha256 and checked before it runs. Slither comes with the job's image, pinned by digest.
PINS = {
    "foundry.tar.gz": ("https://github.com/foundry-rs/foundry/releases/download/v1.11.0/foundry_v1.11.0_linux_amd64.tar.gz",
                       "efd0d8fedb6d8d07c33a66ce3743fe146b63d5f7f673f3e5b77538a0e9088b99"),
    "solc": ("https://binaries.soliditylang.org/linux-amd64/solc-linux-amd64-v0.8.39+commit.ce47f2c8",
             "b8b0642d46838575d3177628b685564b52f51f2aee546cb4dce781951d23c666"),
}
# The versions, as the addresses above name them; Slither's is its image's.
TOOLS = {"forge": PINS["foundry.tar.gz"][0].split("/download/v")[1].split("/")[0],
         "solc": PINS["solc"][0].split("-v")[-1].split("+")[0], "slither": "0.11.6"}
# Base Sepolia, Base's testnet: chain id, public RPC and explorer from docs.base.org/base-chain/quickstart/connecting-to-base
CHAIN = {"name": "Base Sepolia", "id": 84532, "rpc": "https://sepolia.base.org"}
EXPLORER = "https://sepolia.basescan.org"
BIN = Path("/tmp/audit-bin")


def fetch(name: str, cache: Path | None) -> bytes:
    url, sha = PINS[name]
    if cache and (cache / name).is_file():
        data = (cache / name).read_bytes()
    else:
        req = urllib.request.Request(url, headers={"user-agent": "pivotal-audit"})
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
    if hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"{name}: the download does not match its pinned sha256; nothing was run")
    return data


def install(bin_dir: Path, cache: Path | None) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(fetch("foundry.tar.gz", cache))) as t:
        (bin_dir / "forge").write_bytes(t.extractfile(t.getmember("forge")).read())
    (bin_dir / "solc").write_bytes(fetch("solc", cache))
    for b in ("forge", "solc"):
        (bin_dir / b).chmod(0o755)


def ready() -> None:
    """Installs forge and solc once and points Foundry at them, offline, with ffi off."""
    if not (BIN / "forge").is_file():
        install(BIN, Path(os.environ["AUDIT_TOOLS"]) if os.environ.get("AUDIT_TOOLS") else None)
    os.environ.update(PATH=f"{BIN}:{os.environ.get('PATH', '')}", FOUNDRY_SOLC=str(BIN / "solc"),
                      FOUNDRY_OFFLINE="true", FOUNDRY_FFI="false")


def source_hash(root: Path = Path(".")) -> str:
    """One sha256 over all that forge reads: the contracts, the libraries, the tests with the PoCs, any Solidity elsewhere
    (a contract may import it), the settings and this file, which pins the compiler. The audit and the deploy
    must have seen the same ones."""
    h = hashlib.sha256()
    found = {p for d in ("contracts", "lib", "test") for p in (root / d).rglob("*")}
    found |= {p for name in ("*.sol", "foundry.toml", "remappings.txt") for p in root.rglob(name)}
    found.add(root / "scripts" / "pinned.py")
    for p in sorted(found):
        if p.is_file() and ".git" not in p.relative_to(root).parts:
            h.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()
