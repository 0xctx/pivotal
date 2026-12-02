#!/usr/bin/env python3
"""Make the trees for a staging push or the v2 release from HEAD, scan them, and print the commands that publish them.

    python3 tools/release.py --target staging --out DIR
    python3 tools/release.py --target v2 --out DIR
    python3 tools/release.py --target cleanup --after-final-run

``staging`` archives HEAD (the committed tree, ``git archive``) into a new DIR. ``v2`` archives HEAD into DIR/pivotal and
HEAD:gh-piv into DIR/gh-piv, and writes the CHANGELOG's ``## v2`` section to DIR/release-notes-v2.md. Every file of every
tree is checked first, and nothing is written when a check finds anything: a secret-shaped token (the prefixes in
SECRET_FORMS, also when split across whitespace: engine/build.py's squash view), an email address other than the release
author's (one on a dotted domain that is not a reserved name, or on a dotless one only when it is localhost or this
machine's name, never a ref after a path), a path under the home directory, a .sysop or .archive path, a symlink or other special entry, or the engine
placeholder outside templates/ and starter/. ``v2`` also needs starter/ and tools/render_starter.py in HEAD and a
non-empty ``## v2`` section in CHANGELOG.md.

Then the tool prints the commands for the owner to run, in order. It never runs them: its only git commands are
``rev-parse`` and ``archive``, and it runs no gh command. ``cleanup`` prints the deletes of the v1 and v1.1 releases and
refuses without ``--after-final-run``; it reads no file.

Python stdlib only, plus engine/build.py's squash.
"""

import argparse
import io
import re
import socket
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.build import squash  # noqa: E402
from engine.common import IDENTITY  # noqa: E402

TITLE = "Pivotal v2"
RELEASE_AUTHOR = "0xctx"
RELEASE_EMAIL = "229246274+0xctx@users.noreply.github.com"
MAIN_REPO = "0xctx/pivotal"
GH_PIV_REPO = "0xctx/gh-piv"
STAGING_REPO = "0xctx/pivotal-next"
STARTER_REPO = "0xctx/pivotal-starter"
SANDBOX_REPO = "0xctx/piv-sandbox-private"
NOTES = "release-notes-v2.md"
RENDERER = "tools/render_starter.py"
# The two strings the scan looks for are built from parts, so that this file is not itself a finding of the scan.
HOME_DIR = "/" + "home/"
PLACEHOLDER_NAME = "__PIVOTAL_" + "ENGINE__"
PLACEHOLDER = PLACEHOLDER_NAME.encode("ascii")
PLACEHOLDER_DIRS = ("templates", "starter")
# The files that carry the placeholder on purpose: the README step that names it for the reader, and the two piv modules
# that define it and replace it when they render the caller. Any other file outside PLACEHOLDER_DIRS that holds it is a finding.
PLACEHOLDER_FILES = frozenset({"docs/QUICKSTART.md", "gh-piv/piv/fleet.py", "gh-piv/piv/init.py"})
SPECIAL_PATHS = (".sysop", ".archive")
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# A dotless domain is an address only when it names localhost or this machine. The local part may not follow a path
# character, so a pinned action ref (owner/repo@sha) and a branch ref (repo@head) are not read as addresses.
BARE_EMAIL = re.compile(rb"(?<![A-Za-z0-9._%+/-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+)(?![A-Za-z0-9-]|\.[A-Za-z0-9-])")
# The reserved names (RFC 2606) belong to no person, so a fixture may use one. Exact for the three names; a suffix for
# the three reserved top-level names.
RESERVED_DOMAINS = frozenset({b"example.com", b"example.org", b"example.net"})
RESERVED_SUFFIXES = (b".invalid", b".test", b".example")
# The engine's own identity is exempt by its exact address, not by its domain: a numbered address on GitHub's noreply
# domain belongs to a real account, so that domain is not reserved.
ENGINE_ADDRESS = IDENTITY[1].encode("ascii")
HOME = re.compile(re.escape(HOME_DIR.encode("ascii")))
FINDINGS_SHOWN = 50


def _machine_hosts() -> frozenset[bytes]:
    """localhost, this machine's name and its short form: the dotless domains that count as an address."""
    name = socket.gethostname().lower()
    return frozenset(host.encode("ascii", "replace") for host in {"localhost", name, name.split(".", 1)[0]} if host)


MACHINE_HOSTS = _machine_hosts()


def _token(prefix: bytes, tail: bytes) -> re.Pattern[bytes]:
    """A token that starts with the prefix at a word boundary and runs on for at least eight characters."""
    return re.compile(rb"(?<![A-Za-z0-9])" + re.escape(prefix) + tail)


SECRET_FORMS = (
    ("a KGAT_ Kaggle API token", _token(b"KGAT_", rb"[A-Za-z0-9_-]{8,}")),
    ("a ghp_ GitHub token", _token(b"ghp_", rb"[A-Za-z0-9_]{8,}")),
    ("a github_pat_ GitHub token", _token(b"github_pat_", rb"[A-Za-z0-9_]{8,}")),
    ("an sk- API key", _token(b"sk-", rb"[A-Za-z0-9_-]{8,}")),
    ("a gsk_ API key", _token(b"gsk_", rb"[A-Za-z0-9_]{8,}")),
    ("an AIza API key", _token(b"AIza", rb"[A-Za-z0-9_-]{8,}")),
)


class Refused(Exception):
    """A refusal: the message goes to stderr, and nothing has been written."""


@dataclass(frozen=True)
class Entry:
    path: str
    data: bytes
    mode: int


def _reserved(address: bytes) -> bool:
    """True when the address is on a reserved name: an exact match for the four names, a suffix for the three."""
    domain = address.rsplit(b"@", 1)[1].lower()
    return domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES)


def _line(data: bytes, offset: int) -> int:
    return data.count(b"\n", 0, offset) + 1


def _shown(text: str) -> str:
    return text.encode("unicode_escape").decode("ascii")


def read_tree(archive: bytes) -> tuple[list[Entry], list[str]]:
    """The regular files of a tar archive, and a problem for each entry that is not one (a symlink, an unsafe path)."""
    entries: list[Entry] = []
    problems: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        for member in tar.getmembers():
            path = member.name
            if not path or path.startswith("/") or ".." in path.split("/"):
                problems.append(f"{_shown(path)}: an unsafe path")
            elif member.isdir():
                continue
            elif not member.isreg():
                problems.append(f"{_shown(path)}: not a regular file (a symlink or another special entry)")
            else:
                handle = tar.extractfile(member)
                entries.append(Entry(path, handle.read() if handle else b"", member.mode))
    return entries, problems


def scan(label: str, entries: list[Entry], repo_dir: str = "") -> list[str]:
    """Every finding in one tree, as a line that names the file and never the value that was found. repo_dir is where
    the tree sits in the repository ("gh-piv/" for the gh-piv tree), so the placeholder rules see repository paths."""
    findings: list[str] = []
    for entry in entries:
        where = label + _shown(entry.path)
        parts = entry.path.split("/")
        if any(part in SPECIAL_PATHS for part in parts):
            findings.append(f"{where}: a .sysop or .archive path")
        data = entry.data
        for name, pattern in SECRET_FORMS:
            hit = pattern.search(data)
            if hit:
                findings.append(f"{where}:{_line(data, hit.start())}: {name}")
            elif pattern.search(squash(data)):
                findings.append(f"{where}: {name}, split across whitespace")
        for hit in EMAIL.finditer(data):
            address = hit.group()
            if address not in (RELEASE_EMAIL.encode("ascii"), ENGINE_ADDRESS) and not _reserved(address):
                findings.append(f"{where}:{_line(data, hit.start())}: an email address other than the release author's")
        for hit in BARE_EMAIL.finditer(data):
            if hit.group(1).lower() in MACHINE_HOSTS:
                findings.append(f"{where}:{_line(data, hit.start())}: an email address other than the release author's")
        for hit in HOME.finditer(data):
            findings.append(f"{where}:{_line(data, hit.start())}: a path under {HOME_DIR}")
        repo_path = repo_dir + entry.path
        if PLACEHOLDER in data and repo_path.split("/")[0] not in PLACEHOLDER_DIRS and repo_path not in PLACEHOLDER_FILES:
            at = data.index(PLACEHOLDER)
            findings.append(f"{where}:{_line(data, at)}: the {PLACEHOLDER_NAME} placeholder outside templates/ and starter/")
    return findings


def v2_notes(changelog: bytes) -> bytes | None:
    """The CHANGELOG's ``## v2`` section, heading included, or None when there is no non-empty one."""
    lines = changelog.split(b"\n")
    start = next((i for i, line in enumerate(lines) if line.rstrip() == b"## v2"), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith(b"## ")), len(lines))
    section = b"\n".join(lines[start:end]).strip()
    if section == b"## v2":
        return None
    return section + b"\n"


def _git(top: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", str(top), *args], capture_output=True, check=False)


def repo_top() -> Path:
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, check=False)
    if done.returncode:
        raise Refused("not inside a git repository")
    return Path(done.stdout.decode("utf-8", "replace").strip())


def head_sha(top: Path) -> str:
    done = _git(top, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if done.returncode:
        raise Refused("HEAD has no commit")
    return done.stdout.decode("ascii").strip()


def archive(top: Path, rev: str) -> bytes:
    done = _git(top, "archive", "--format=tar", rev)
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").strip()[:300]
        raise Refused(f"git archive {rev} failed: {detail}")
    return done.stdout


def head_file(top: Path, sha: str, path: str) -> bytes:
    """One file's bytes as committed at ``sha``, read through ``git archive`` (the tool's only git commands are archive and
    rev-parse): the release reads HEAD, never the working tree."""
    done = _git(top, "archive", "--format=tar", sha, "--", path)
    entries, problems = read_tree(done.stdout) if done.returncode == 0 else ([], [])
    found = [entry for entry in entries if entry.path == path]
    if problems or len(found) != 1:
        raise Refused(f"v2 needs {path} at HEAD")
    return found[0].data


def _commit(message: str) -> str:
    return f'git -c user.name={RELEASE_AUTHOR} -c user.email={RELEASE_EMAIL} commit -q -m "{message}"'


def _publish(repo: str, message: str = TITLE) -> list[str]:
    """The commands that turn the tree in the current directory into one root commit and force-push it to main."""
    return [
        "git init -q -b main",
        "git add -A",
        _commit(message),
        f"git remote add origin https://github.com/{repo}.git",
        "git push --force origin HEAD:main",
    ]


def staging_lines(out: Path, sha: str, count: int) -> list[str]:
    return [
        f"staging: HEAD {sha[:12]}, {count} files, scanned clean, in {out}",
        "Run these yourself, in order. This tool runs none of them.",
        "",
        f"cd {out}",
        *_publish(STAGING_REPO),
    ]


def v2_lines(out: Path, sha: str, counts: dict[str, int]) -> list[str]:
    notes = out / NOTES
    return [
        f"v2: HEAD {sha[:12]}, pivotal {counts['pivotal']} files, gh-piv {counts['gh-piv']} files, "
        f"scanned clean, in {out}",
        f"release notes: {notes} (the CHANGELOG's ## v2 section)",
        "Run these yourself, in order. This tool runs none of them.",
        "",
        f"cd {out / 'pivotal'}",
        *_publish(MAIN_REPO),
        "git tag v2",
        "git push origin v2",
        f'gh release create v2 --repo {MAIN_REPO} --title "{TITLE}" --notes-file {notes}',
        "",
        f"cd {out / 'gh-piv'}",
        *_publish(GH_PIV_REPO),
        "git tag v2",
        "git push origin v2",
        f'gh release create v2 --repo {GH_PIV_REPO} --title "{TITLE}" --notes-file {notes}',
        "",
        "# the starter is rendered for the pushed v2 commit, then pushed as a new repo",
        f'SHA=$(git -C {out / "pivotal"} rev-parse HEAD)',
        f'python3 {out / "pivotal" / RENDERER} "$SHA" {out / "starter"}',
        f"cd {out / 'starter'}",
        "git init -q -b main",
        "git add -A",
        _commit(f"{TITLE} starter"),
        f"git remote add origin https://github.com/{STARTER_REPO}.git",
        "git push origin HEAD:main",
        "",
        "# the sandbox is re-pinned to the v2 tag (piv init pins the commit the tag points at)",
        f"gh piv init {SANDBOX_REPO} --check 'test -s README.md' --preset free-kaggle --level prepare --release v2 --update",
    ]


def cleanup_lines() -> list[str]:
    return [
        "cleanup: the public repos end fully fresh, with v2 as the only commit and the only tag.",
        "Run these yourself, after the final live run. This tool runs none of them.",
        "",
        "# check the tags first; this is safe only because the sandbox is already on v2 (its pin is the v2 commit)",
        f"git ls-remote --tags https://github.com/{MAIN_REPO}.git",
        f"git ls-remote --tags https://github.com/{GH_PIV_REPO}.git",
        "",
        f"gh release delete v1 --repo {MAIN_REPO} --cleanup-tag --yes",
        f"gh release delete v1.1 --repo {MAIN_REPO} --cleanup-tag --yes",
        f"gh release delete v1 --repo {GH_PIV_REPO} --cleanup-tag --yes",
        f"gh release delete v1.1 --repo {GH_PIV_REPO} --cleanup-tag --yes",
        "",
        "# only for a v1 or v1.1 tag that ls-remote still lists and that has no release left:",
        f"git push --delete https://github.com/{MAIN_REPO}.git refs/tags/v1",
        f"git push --delete https://github.com/{MAIN_REPO}.git refs/tags/v1.1",
        f"git push --delete https://github.com/{GH_PIV_REPO}.git refs/tags/v1",
        f"git push --delete https://github.com/{GH_PIV_REPO}.git refs/tags/v1.1",
        "",
        f"gh repo delete {STAGING_REPO} --yes",
    ]


def build(target: str, out: Path) -> list[str]:
    """Checks HEAD and the output directory, writes the trees only when every check passes, and returns the lines to print."""
    if out.is_symlink() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        raise Refused(f"--out {out} must be a new or empty directory")
    out = out.resolve()
    top = repo_top()
    sha = head_sha(top)
    main_entries, main_problems = read_tree(archive(top, "HEAD"))
    trees: dict[str, list[Entry]] = {"": main_entries}
    findings = [f"{'pivotal/' if target == 'v2' else ''}{problem}" for problem in main_problems]
    notes = None
    if target == "v2":
        trees = {"pivotal": main_entries}
        gh_entries, gh_problems = read_tree(archive(top, f"{sha}:gh-piv"))
        # piv reads the door table as data (gh-piv/piv/init.py): the published tree ships HEAD's engine/doors.json as piv/doors.json.
        if any(entry.path == "piv/doors.json" for entry in gh_entries):
            raise Refused("gh-piv already has piv/doors.json; the release copies engine/doors.json there, so it cannot be kept")
        gh_entries.append(Entry("piv/doors.json", head_file(top, sha, "engine/doors.json"), 0o644))
        trees["gh-piv"] = gh_entries
        findings += [f"gh-piv/{problem}" for problem in gh_problems]
        paths = {entry.path for entry in main_entries}
        if not any(path.startswith("starter/") for path in paths) or RENDERER not in paths:
            raise Refused(f"v2 needs starter/ and {RENDERER} at HEAD")
        changelog = next((entry.data for entry in main_entries if entry.path == "CHANGELOG.md"), None)
        notes = v2_notes(changelog) if changelog is not None else None
        if notes is None:
            raise Refused("v2 needs a non-empty '## v2' section in CHANGELOG.md at HEAD")
    for name, entries in trees.items():
        findings += scan(f"{name}/" if name else "", entries, "gh-piv/" if name == "gh-piv" else "")
    if findings:
        shown = findings[:FINDINGS_SHOWN] + ([f"... and {len(findings) - FINDINGS_SHOWN} more"] if len(findings) > FINDINGS_SHOWN else [])
        raise Refused(f"{len(findings)} finding(s) in HEAD {sha[:12]}; nothing was written:\n  " + "\n  ".join(shown))
    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for name, entries in trees.items():
        root = out / name if name else out
        for entry in entries:
            target_file = root / entry.path
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_bytes(entry.data)
            if entry.mode & 0o111:
                target_file.chmod(0o755)
        counts[name or "tree"] = len(entries)
    if notes is None:
        return staging_lines(out, sha, counts["tree"])
    (out / NOTES).write_bytes(notes)
    return v2_lines(out, sha, counts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make the release trees from HEAD, scan them, and print the commands.")
    parser.add_argument("--target", required=True, choices=("staging", "v2", "cleanup"))
    parser.add_argument("--out", type=Path, metavar="DIR", help="a new or empty directory for the trees (staging, v2)")
    parser.add_argument("--after-final-run", action="store_true",
                        help="cleanup: print the deletes; refused without this flag")
    args = parser.parse_args(argv)
    if args.target == "cleanup":
        if args.out is not None:
            parser.error("--target cleanup takes no --out")
        if not args.after_final_run:
            print("release: refused: --target cleanup prints the deletes only with --after-final-run, "
                  "after the final live run", file=sys.stderr)
            return 1
        print("\n".join(cleanup_lines()))
        return 0
    if args.out is None:
        parser.error(f"--target {args.target} needs --out DIR")
    if args.after_final_run:
        parser.error("--after-final-run is for --target cleanup")
    try:
        lines = build(args.target, args.out)
    except Refused as refusal:
        print(f"release: refused: {refusal}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
