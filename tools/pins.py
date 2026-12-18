"""The engine's weekly pins job: finds newer releases of what data/pins.json pins, checks and hashes them, rewrites it.

This repo's own pivotal.toml runs it (job `pins`, `to = "pr"`): a person merges the pull request after the Docker e2e.
Downloads are hashed here and must match what their publisher lists (SHA256SUMS.txt, npm's integrity, SHASUMS256.txt).
A pin that needs a lockfile or a catalog read with Docker is only reported, in data/pins-report.md, as is a model a
template names that the pinned OmniRoute catalog does not list.
"""

import base64
import hashlib
import json
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINS, REPORT = ROOT / "data" / "pins.json", ROOT / "data" / "pins-report.md"
NPM, HUB = "https://registry.npmjs.org", "https://hub.docker.com/v2/repositories"


class Refused(Exception):
    """A download that does not match its publisher's own hash: the pin stays."""


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "pivotal-pins"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def semver(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def listed(sums: bytes, name: str) -> str:
    """The sha256 a SHA256SUMS-style file gives for name, or ""."""
    for line in sums.decode().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    return ""


def omp(pin, fetch):
    tag = json.loads(fetch("https://api.github.com/repos/can1357/oh-my-pi/releases/latest"))["tag_name"]
    if semver(tag.lstrip("v")) <= semver(pin["version"]):
        return pin, None
    base = f"https://github.com/can1357/oh-my-pi/releases/download/{tag}"
    digest = hashlib.sha256(fetch(f"{base}/omp-linux-x64")).hexdigest()
    if listed(fetch(f"{base}/SHA256SUMS.txt"), "omp-linux-x64") != digest:
        raise Refused("the download does not match SHA256SUMS.txt")
    return {**pin, "version": tag.lstrip("v"), "url": f"{base}/omp-linux-x64", "sha256": digest,
            "source": f"SHA256SUMS.txt of the {tag} release, checked by tools/pins.py"}, None


def claude(pin, fetch):
    v = json.loads(fetch(f"{NPM}/@anthropic-ai/claude-code/latest"))["version"]
    if semver(v) <= semver(pin["version"]):
        return pin, None
    url = f"{NPM}/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-{v}.tgz"
    data = fetch(url)
    integrity = json.loads(fetch(f"{NPM}/@anthropic-ai/claude-code-linux-x64/{v}"))["dist"]["integrity"]
    if integrity != "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode():
        raise Refused("the download does not match npm's integrity")
    return {**pin, "version": v, "url": url, "sha256": hashlib.sha256(data).hexdigest(),
            "source": f"npm registry, sha512 integrity checked by tools/pins.py ({v})"}, None


def node(pin, fetch):
    major = pin["version"].split(".")[0]  # a new major is a person's call: Node 26 lacked a library the box needs
    v = next(r["version"].lstrip("v") for r in json.loads(fetch("https://nodejs.org/dist/index.json"))
             if r.get("lts") and r["version"].startswith(f"v{major}."))
    if semver(v) <= semver(pin["version"]):
        return pin, None
    name = f"node-v{v}-linux-x64.tar.xz"
    digest = hashlib.sha256(fetch(f"https://nodejs.org/dist/v{v}/{name}")).hexdigest()
    if listed(fetch(f"https://nodejs.org/dist/v{v}/SHASUMS256.txt"), name) != digest:
        raise Refused("the download does not match SHASUMS256.txt")
    return {**pin, "version": v, "url": f"https://nodejs.org/dist/v{v}/{name}", "sha256": digest,
            "source": f"nodejs.org/dist/v{v}/SHASUMS256.txt, checked by tools/pins.py"}, None


def box(pin, fetch):
    digest = json.loads(fetch(f"{HUB}/library/python/tags/{pin['tag'].split(':', 1)[1]}"))["digest"]
    if pin["image"].endswith("@" + digest):
        return pin, None
    return {**pin, "image": f"python@{digest}", "source": f"Docker Hub tag {pin['tag']}, read by tools/pins.py"}, None


def router(pin, fetch):
    tags = json.loads(fetch(f"{HUB}/cheaperinference/omniroute/tags?page_size=100"))["results"]
    best = max((t for t in tags if re.fullmatch(r"\d+\.\d+\.\d+", t["name"])), key=lambda t: semver(t["name"]))
    if semver(best["name"]) <= semver(pin["version"]):
        return pin, None
    return ({**pin, "version": best["name"], "image": f"cheaperinference/omniroute@{best['digest']}",
             "source": f"Docker Hub tag {best['name']}, read by tools/pins.py"},
            f"router {best['name']}: read its model catalog again with tools/omnimodels.py (needs Docker), then "
            "run tools/gendocs.py and the tests")


def wrangler(pin, fetch):
    v = json.loads(fetch(f"{NPM}/wrangler/latest"))["version"]
    note = (f"wrangler {v} is out: run `npm install --package-lock-only wrangler@{v}` in data/wrangler/ and set "
            "the version") if semver(v) > semver(pin["version"]) else None
    return pin, note


def kaggle(pin, fetch):
    v = json.loads(fetch("https://pypi.org/pypi/kaggle/json"))["info"]["version"]
    note = (f"kaggle {v} is out: hash its wheels into data/kaggle-requirements.txt"
            if semver(v) > semver(pin["version"]) else None)
    return pin, note


CHECKS = {"omp": omp, "claude": claude, "node": node, "box": box, "router": router, "wrangler": wrangler,
          "kaggle": kaggle}


def models(toml: Path) -> set[str]:
    """Every provider/model id a pivotal.toml names: top-level model and review, [models] lists, and each job's."""
    d = tomllib.loads(toml.read_text())
    found = [d.get("model"), d.get("review"), *(d.get("models") or {}).values()]
    for j in (d.get("jobs") or {}).values():
        found += [j.get("model"), j.get("review"), j.get("choose")]
    flat = [m for x in found for m in (x if isinstance(x, list) else [x])]
    return {m for m in flat if isinstance(m, str) and "/" in m}


def check(pins: dict, fetch, templates: list[Path]) -> tuple[dict, list[str]]:
    """The new pins and the report's lines. A source that cannot be read, or a hash that does not match, keeps
    that pin as it is and says so."""
    new, report = dict(pins), []
    for name, fn in CHECKS.items():
        try:
            new[name], note = fn(pins[name], fetch)
        except Refused as e:
            note = str(e)
        except Exception as e:  # noqa: BLE001 one unreachable source must not stop the other checks
            note = f"could not check ({type(e).__name__})"
        if new[name] != pins[name]:
            report.append(f"- {name}: {pins[name].get('version') or pins[name].get('image')} -> "
                          f"{new[name].get('version') or new[name].get('image')}")
        if note:
            report.append(f"- {name}: {note}")
    catalog = json.loads((ROOT / "data" / "omniroute-models.json").read_text())
    known = {m for ms in catalog["providers"].values() for m in ms}
    for toml in templates:
        if gone := sorted(models(toml) - known):
            report.append(f"- {toml.parent.name}: {', '.join(gone)} not in the pinned OmniRoute catalog")
    return new, report


def main() -> int:
    pins = json.loads(PINS.read_text())
    new, report = check(pins, get, sorted(ROOT.glob("templates/*/pivotal.toml")))
    if new != pins:
        PINS.write_text(json.dumps(new, indent=1, ensure_ascii=False) + "\n")
    if report:
        REPORT.write_text("# Pins to look at\n\nWritten by tools/pins.py. Merge only after the Docker e2e passes "
                          "with these pins.\n\n" + "\n".join(report) + "\n")
    elif REPORT.exists():
        REPORT.unlink()
    print("\n".join(report) or "every pin is current")
    unread = [line for line in report if "could not check" in line]
    return 1 if len(unread) == len(CHECKS) else 0  # no source answered: a network problem, not a result


if __name__ == "__main__":
    sys.exit(main())
