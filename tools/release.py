"""Builds the release trees (engine, then each template with the engine SHA stamped in) and scans them before you push.

  python3 tools/release.py engine DEST            the engine repo's files, from git ls-files
  python3 tools/release.py templates SHA DEST     every template repo (see TEMPLATES), pinned to engine SHA

It never pushes. It refuses a tree holding a secret-shaped token, an email address, a home path or a special file.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_REPO = "0xctx/pivotal"
PLACEHOLDER = "PIVOTAL_ENGINE_SHA"
TEMPLATES = {"starter": "pivotal-starter", "kb": "pivotal-youtube", "social": "pivotal-bluesky", "arcade": "pivotal-arcade",
             "tracker": "pivotal-charts", "awesome": "awesome-pivotal", "profile": "pivotal-profile",
             "piv": "pivotal-issue-to-pr", "brain": "pivotal-brain",
             "audit": "pivotal-audit", "lab": "pivotal-gpu"}
def pitch(folder: str) -> tuple[str, str]:
    """The README's title and first bold sentence: the card says what the repo's own page says."""
    text = (ROOT / "templates" / folder / "README.md").read_text(encoding="utf-8")
    h1 = re.search(r"^# (.+)$", text, re.M)  # the profile's README opens with an HTML comment and has no h1
    title = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", h1.group(1)).strip() if h1 \
        else "👋 A GitHub profile that keeps itself up to date" if folder == "profile" else TEMPLATES[folder]
    body = re.sub(r"\*\*\[[^\]]*\]\([^)]*\)\*\*|\[\*\*[^\]]*\*\*\]\([^)]*\)", "",
                  re.split(r"^## ", text[h1.end() if h1 else 0:], maxsplit=1, flags=re.M)[0])  # the intro only
    bold = re.search(r"\*\*(.+?)\*\*", body, re.S)  # the first bold text that is not only a link
    quote = re.search(r"^> .+(?:\n> .+)*", body, re.M)  # else the opening quote (awesome's), all its lines
    line = bold.group(1) if bold else re.sub(r"^> ", "", quote.group(0), flags=re.M) if quote else ""
    line = " ".join(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line).replace("`", "").split())  # a link keeps its words
    out = ""
    for sentence in re.split(r"(?<=\.) ", line):
        if out and len(out) + len(sentence) > 170:
            break
        out = f"{out} {sentence}".strip()
    return title, out if out.endswith((".", "!", "?")) else out + "."


BAD = [
    (re.compile(rb"(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|gsk_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{30,}"
                rb"|AIza[0-9A-Za-z_-]{30,}|xox[abp]-[A-Za-z0-9-]{20,}|sb_secret_[A-Za-z0-9_-]{20,})"), "secret-shaped token"),
    (re.compile(rb"[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com|example\.com)[A-Za-z0-9.-]+\.[a-z]{2,}"), "email address"),
    (re.compile(rb"/home/[a-z][a-z0-9_-]*/|/Users/[A-Za-z]"), "home path"),
]
ALLOWED_AT = (b"41898282+github-actions[bot]@users.noreply.github.com",)


def stamp(text: str, sha: str, repo: str = ENGINE_REPO) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise SystemExit("the engine SHA must be 40 hex characters")
    return text.replace(PLACEHOLDER, sha).replace(ENGINE_REPO, repo)


def scan(tree: Path) -> list[str]:
    found = []
    for p in sorted(tree.rglob("*")):
        rel = p.relative_to(tree)
        if p.is_symlink() or (not p.is_file() and not p.is_dir()):
            found.append(f"{rel}: special file")
            continue
        if not p.is_file():
            continue
        data = p.read_bytes()
        for rx, what in BAD:
            for m in rx.finditer(data):
                if what == "email address" and any(m.group(0) in a for a in ALLOWED_AT):
                    continue
                found.append(f"{rel}: {what}")
                break
    return found


def engine(dest: Path) -> None:
    files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.split(b"\0")
    for f in filter(None, files):
        rel = f.decode()
        if rel.startswith((".sysop/", ".claude/")):
            continue
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, dest / rel)


def templates(sha: str, dest: Path) -> None:
    caller = stamp((ROOT / "templates" / "workflow" / "pivotal.yml").read_text(), sha)
    spec_md = (ROOT / "docs" / "spec.md").read_text()
    for name, repo in TEMPLATES.items():
        out = dest / repo
        shutil.copytree(ROOT / "templates" / name, out, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_site"))
        (out / ".github" / "workflows").mkdir(parents=True)
        (out / ".github" / "workflows" / "pivotal.yml").write_text(caller)
        (out / "PIVOTAL.md").write_text(spec_md)


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "engine":
        dest = Path(argv[2])
        build = lambda: engine(dest)  # noqa: E731
    elif len(argv) >= 4 and argv[1] == "templates":
        dest = Path(argv[3])
        build = lambda: templates(argv[2], dest)  # noqa: E731
    else:
        print(__doc__)
        return 2
    if dest.exists() and any(dest.iterdir()):
        print(f"{dest} is not empty")
        return 1
    dest.mkdir(parents=True, exist_ok=True)
    build()
    problems = scan(dest)
    for p in problems:
        print("REFUSED", p)
    if problems:
        return 1
    print(f"built and scanned {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
