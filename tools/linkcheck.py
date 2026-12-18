"""Checks every link to the 0xctx repos, and every relative link, against the engine and template repos as released.

Usage: python3 tools/linkcheck.py ENGINE_DIR TEMPLATES_DIR (the outputs of tools/release.py engine and templates).
"""
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

ENGINE, TEMPLATES = Path(sys.argv[1]), Path(sys.argv[2])
REPOS = {"pivotal": ENGINE} | {d.name: d for d in TEMPLATES.iterdir() if d.is_dir()}
TEXT = (".md", ".py", ".js", ".yml", ".toml", ".html", ".css")
bad = []

def slug(h):
    h = re.sub(r"`|\*|\[|\]\([^)]*\)", "", h).strip().lower()
    return "".join(c for c in h if c in " -_" or unicodedata.category(c)[0] in "LNM").replace(" ", "-")

def anchors(md: Path):
    return {slug(h) for h in re.findall(r"^#{1,6} (.+)$", md.read_text(), re.M)}

def check_path(where, repo, path, frag):
    root = REPOS[repo]
    target = root / unquote(path) if path else root / "README.md"
    if path and not target.exists():
        bad.append(f"{where}: {repo} has no {path}")
        return
    if frag and target.is_file() and target.suffix == ".md" and unquote(frag) not in anchors(target):
        bad.append(f"{where}: {repo}/{path or 'README.md'} has no heading #{frag}")

for name, root in REPOS.items():
    for f in sorted(root.rglob("*")):
        if ".git" in f.parts or not f.is_file() or f.suffix not in TEXT:
            continue
        if name == "pivotal" and f.relative_to(root).parts[0] == "templates":
            continue  # template sources: their PIVOTAL.md and issue forms exist only in the released repos
        text = f.read_text(errors="replace")
        where = f"{name}/{f.relative_to(root)}"
        for m in re.finditer(r"https://github\.com/0xctx/([A-Za-z0-9._-]+)([^\s)\"'<>`]*)", text):
            repo, rest = m.group(1), m.group(2)
            if repo not in REPOS:
                bad.append(f"{where}: links to 0xctx/{repo}, which is not one of the repos")
                continue
            if mm := re.match(r"/(?:blob|tree)/main/([^#?]*)(?:#(\S+))?", rest):
                check_path(where, repo, mm.group(1).rstrip("/"), mm.group(2))
            elif mm := re.match(r"/issues/new\?template=([A-Za-z0-9._-]+)", rest):
                if not (REPOS[repo] / ".github/ISSUE_TEMPLATE" / mm.group(1)).exists():
                    bad.append(f"{where}: {repo} has no issue form {mm.group(1)}")
            elif mm := re.match(r"#(\S+)", rest):
                check_path(where, repo, "", mm.group(1))
        for m in re.finditer(r"https://0xctx\.github\.io/([A-Za-z0-9._-]+)", text):
            if m.group(1) not in REPOS:
                bad.append(f"{where}: Pages link to {m.group(1)}, not one of the repos")
        if f.suffix == ".md":
            prose = re.sub(r"```.*?```|`[^`]*`", "", text, flags=re.S)
            for m in re.finditer(r"\]\(([^)\s]+)\)", prose):
                link = m.group(1)
                if re.match(r"[a-z]+:|#", link):
                    continue
                if link.startswith("../../issues/new?template="):
                    form = link.split("=", 1)[1].split("&")[0]
                    if not (root / ".github/ISSUE_TEMPLATE" / form).exists():
                        bad.append(f"{where}: no issue form {form}")
                    continue
                path, _, frag = link.partition("#")
                target = (f.parent / unquote(path)).resolve()
                if not target.exists():
                    bad.append(f"{where}: relative link {link} goes nowhere")
                elif frag and target.suffix == ".md" and frag not in anchors(target):
                    bad.append(f"{where}: {path} has no heading #{frag}")
    if name != "pivotal":
        readme = (root / "README.md").read_text()
        if "https://github.com/0xctx/pivotal)" not in readme and "https://github.com/0xctx/pivotal/" not in readme:
            bad.append(f"{name}/README.md: no link back to the engine")
        if not (root / "LICENSE").exists():
            bad.append(f"{name}: no LICENSE")
eng = (REPOS["pivotal"] / "README.md").read_text()
for t in REPOS:
    if t != "pivotal" and f"https://github.com/0xctx/{t})" not in eng:
        bad.append(f"pivotal/README.md: does not link to {t}")
for b in bad:
    print(b)
print(f"checked {len(REPOS)} repos: " + ("all links ok" if not bad else f"{len(bad)} problems"))
sys.exit(1 if bad else 0)
