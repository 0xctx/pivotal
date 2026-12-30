"""Checks the audit: findings.json keeps its schema, every note triages a known finding, every real one has a sound PoC."""

import json
import os
import re
import sys
from pathlib import Path

VERDICTS = {"real", "false-positive"}
SEVERITIES = {"critical", "high", "medium", "low", "info"}
FINDING_KEYS = {"id", "tool", "check", "impact", "confidence", "file", "lines", "description"}
SID = re.compile(r"S-[a-z0-9-]{1,60}-[0-9a-f]{8}")
MID = re.compile(r"M-[a-z0-9-]{3,60}")
POC_NAME = re.compile(r"[A-Za-z0-9_-]{1,80}\.t\.sol")
# Cheatcodes that reach outside the EVM: a PoC proves a flaw in the contracts, never touches the machine or the network.
OUTSIDE = re.compile(r"\b(ffi|tryFfi|setEnv|env[A-Z]\w*|readFile\w*|writeFile\w*|createFork|createSelectFork|rpcUrl\w*|"
                     r"projectRoot|readDir|removeFile|copyFile|closeFile|prompt\w*)\s*\(")
# What a PoC may call on vm: only what changes or watches the EVM itself.
INSIDE = re.compile(r"(assert|expect|mockCall|clearMockedCalls|snapshotState$|revertToState$)\w*|deal|prank|startPrank|stopPrank|"
                    r"hoax|warp|roll|fee|chainId|coinbase|prevrandao|difficulty|txGasPrice|label|assume|bound|store|load|etch|"
                    r"addr|sign|record|accesses|recordLogs|getRecordedLogs|snapshot|revertTo|getNonce|setNonce|toString")
VM_CALL = re.compile(r"\bvm\s*\.\s*(\w+)")


def schema_problems(data: dict) -> list[str]:
    out = []
    if data.get("version") != 1 or not all(isinstance(data.get(k), dict) for k in ("chain", "tools", "tests")):
        return ["audit/findings.json: version 1 with chain, tools and tests is required"]
    for f in data.get("findings", []):
        if set(f) != FINDING_KEYS or not SID.fullmatch(str(f.get("id"))):
            out.append(f"audit/findings.json: a finding has the wrong fields: {str(f.get('id'))[:60]}")
    for p in data.get("pocs", []):
        if p.get("status") not in ("exploitable", "fixed", "unproven", "broken"):
            out.append(f"audit/findings.json: a PoC has an unknown status: {str(p.get('id'))[:60]}")
    return out


def meta(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return dict(re.findall(r"^(\w+): *(.*?) *$", m.group(1), re.M)) if m else {}


def note_problems(path: Path, known: set[str], root: Path) -> list[str]:
    text, name = path.read_text(encoding="utf-8"), f"audit/notes/{path.name}"
    m, out = meta(text), []
    fid = m.get("id", "")
    if fid != path.stem:
        out.append(f"{name}: id must match the file name")
    if SID.fullmatch(fid) and fid not in known:  # fixed, or its code was renamed: the note stays as history
        print(f"{name}: the last scan no longer reports {fid}")
    if not SID.fullmatch(fid) and not MID.fullmatch(fid):
        out.append(f"{name}: an id is S-... from the scan, or M-<words> for a flaw you found")
    if MID.fullmatch(fid):
        if not re.fullmatch(r"contracts/[\w/.-]+\.sol", m.get("file", "")) or not re.fullmatch(r"\d+-\d+", m.get("lines", "")):
            out.append(f"{name}: a flaw you found needs file: contracts/... and lines: a-b")
        elif not (root / m["file"]).is_file():  # deleted or renamed: the note stays as history, like the scan's own
            print(f"{name}: {m['file']} is gone")
    if m.get("verdict") not in VERDICTS:
        out.append(f"{name}: verdict is real or false-positive")
    if m.get("severity") not in SEVERITIES:
        out.append(f"{name}: severity is one of {', '.join(sorted(SEVERITIES))}")
    want = f"test/poc/{fid}.t.sol"
    if m.get("verdict") == "real" and (m.get("poc") != want or not (root / want).is_file()):
        out.append(f"{name}: a real finding needs poc: {want}, and that file")
    if m.get("verdict") == "false-positive" and m.get("poc"):
        out.append(f"{name}: a false positive has no PoC")
    body = text.split("\n---\n", 1)[-1].strip()
    if not 20 <= len(body) <= 2000:
        out.append(f"{name}: the reason is 20 to 2,000 characters")
    return out


def poc_problems(path: Path, notes: set[str]) -> list[str]:
    text, name = path.read_text(encoding="utf-8"), f"test/poc/{path.name}"
    out = []
    if path.name.removesuffix(".t.sol") not in notes:
        out.append(f"{name}: no note in audit/notes/ for this PoC")
    if "function test" not in text or '"exploited:' not in text:
        out.append(f'{name}: a PoC has a test that fails with "exploited: ..." while the flaw is there')
    if '"../../contracts/' not in text:
        out.append(f"{name}: a PoC imports the contracts it attacks from ../../contracts/")
    if hit := OUTSIDE.search(text):
        out.append(f"{name}: a PoC never calls {hit.group(1)}(): it stays inside the EVM")
    out += [f"{name}: a PoC never calls vm.{c}: it stays inside the EVM" for c in sorted(set(VM_CALL.findall(text)))
            if not INSIDE.fullmatch(c) and not OUTSIDE.fullmatch(f"{c}(")]
    return out


def strays(root: Path) -> list[str]:
    """What is in test/poc/ that the scan would not run as a PoC."""
    folder = root / "test" / "poc"
    return [f"{p.relative_to(root).as_posix()}: test/poc/ holds only README.md and one <id>.t.sol per flaw"
            for p in sorted(folder.rglob("*")) if not p.is_dir() and p.name != "README.md"
            and (p.parent != folder or not POC_NAME.fullmatch(p.name))]


def problems(root: Path) -> list[str]:
    try:
        data = json.loads((root / "audit" / "findings.json").read_text())
    except (OSError, ValueError) as e:
        return [f"audit/findings.json: unreadable ({type(e).__name__}); the scan job writes it"]
    out = schema_problems(data)
    known = {f.get("id") for f in data.get("findings", [])}
    notes = sorted((root / "audit" / "notes").glob("*.md"))
    for p in notes:
        out += note_problems(p, known, root)
    for p in sorted((root / "test" / "poc").glob("*.t.sol")):
        out += poc_problems(p, {n.stem for n in notes})
    return out + strays(root)


def fix_problems(root: Path) -> list[str]:
    """What a change to contracts/ alone can break: a file that a test, a PoC or a note names is still there."""
    out = []
    for p in sorted((root / "test").rglob("*.sol")):
        for to in re.findall(r"""\bimport\b[^;]*?["'](\.[^"']+)["']""", p.read_text(encoding="utf-8")):
            if not (p.parent / to).is_file():
                gone = os.path.relpath(p.parent / to, root)
                out.append(f"{gone} is gone, and {p.relative_to(root).as_posix()} imports it: keep contract files where they are")
    return out


def main() -> int:
    found = fix_problems(Path(".")) if sys.argv[1:] == ["fix"] else problems(Path("."))
    for why in found:
        print(why)
    print("audit ok" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
