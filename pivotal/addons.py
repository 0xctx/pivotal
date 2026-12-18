"""Gets what an agent box loads besides the repo: skills from GitHub pinned by commit, and MCP servers from npm or PyPI.

Everything is fetched or installed before the agent starts, so the agent's box still has no route out:
- a skill "github:owner/repo/path@<40-hex commit>" is fetched by the host with git, reading blobs by hand (no checkout,
  no filters, no hooks), regular files only;
- an MCP server { npm = "pkg@1.2.3" } or { pip = "pkg==1.2.3" } is installed by a box with network and no secrets
  (npm with --ignore-scripts), into a cache folder the agent's box mounts read-only. npm servers run on pinned Node.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import urllib.request
from pathlib import Path

from pivotal import box, spec

GITHUB = "https://github.com"
REMOTE_SKILL = re.compile(r"github:([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})((?:/[A-Za-z0-9._-]{1,100}){0,8})@([0-9a-f]{40})")


class AddonError(RuntimeError):
    pass


def _git(cwd: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd), "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_NOSYSTEM": "1"}
    r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=", *args], cwd=cwd,
                       capture_output=True, env=env, input=input_bytes, timeout=300)
    if r.returncode != 0:
        raise AddonError(f"git {args[0]} failed: " + r.stderr.decode(errors="replace")[-200:])
    return r.stdout


def remote_skill(ref: str, cache: Path, base: str = GITHUB) -> Path:
    """The folder of a skill pinned by commit, fetched once into the cache."""
    m = REMOTE_SKILL.fullmatch(ref)
    if not m:
        raise AddonError(f"{ref!r} is not github:owner/repo/path@<40-hex commit>")
    owner, repo, path, sha = m.group(1), m.group(2), m.group(3).strip("/"), m.group(4)
    dest = cache / "skills" / hashlib.sha256(ref.encode()).hexdigest()[:20] / (path.rsplit("/", 1)[-1] if path else repo)
    if (dest / "SKILL.md").is_file():
        return dest
    gdir = cache / "skills" / "git"
    gdir.mkdir(parents=True, exist_ok=True)
    if not (gdir / "HEAD").exists():
        _git(gdir, "init", "-q", "--bare")
    _git(gdir, "fetch", "-q", "--depth=1", f"{base}/{owner}/{repo}", sha)
    listing = _git(gdir, "ls-tree", "-r", "-z", "--full-tree", sha, "--", path or ".").split(b"\0")
    found = []
    for entry in filter(None, listing):
        info, name = entry.split(b"\t", 1)
        mode, kind, blob = info.decode().split()
        rel = name.decode()[len(path) + 1:] if path else name.decode()
        if kind != "blob" or mode not in ("100644", "100755") or not spec.safe_path(rel):
            continue  # links, submodules and odd names are left out
        found.append((rel, blob))
    if not any(rel == "SKILL.md" for rel, _ in found):
        raise AddonError(f"{ref} has no SKILL.md")
    tmp = dest.with_name(dest.name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)
    for rel, blob in found:
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp / rel).write_bytes(_git(gdir, "cat-file", "blob", blob))
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return dest


def skills(refs: list[str], repo: Path, cache: Path) -> list[Path]:
    """Host folders for each skill of a job: repo folders checked to stay inside the repo, remote ones fetched."""
    out = []
    for ref in refs:
        if ref.startswith("github:"):
            out.append(remote_skill(ref, cache))
            continue
        src = (repo / ref).resolve()
        if not str(src).startswith(str(repo.resolve()) + "/") or not (src / "SKILL.md").is_file():
            raise AddonError(f"skill {ref!r} has no SKILL.md in the repo")
        if (repo / ref).is_symlink() or any(p.is_symlink() for p in src.rglob("*")):
            raise AddonError(f"skill {ref!r} holds a symlink")
        out.append(src)
    return out


def node(pins: dict, cache: Path) -> Path:
    """Pinned Node.js, downloaded once and checked by sha256. Returns the folder mounted at /opt/node."""
    pin = pins["node"]
    dest = cache / f"node-{pin['version']}"
    if (dest / "bin" / "node").is_file():
        return dest
    blob = cache / f"node-{pin['version']}.tar.xz"
    cache.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(pin["url"], timeout=300) as r, open(blob, "wb") as f:
        shutil.copyfileobj(r, f)
    if hashlib.sha256(blob.read_bytes()).hexdigest() != pin["sha256"]:
        blob.unlink()
        raise AddonError("the Node.js download does not match its pinned sha256")
    tmp = cache / f"node-{pin['version']}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(blob) as tf:
        tf.extractall(tmp, filter="data")
    blob.unlink()
    (tmp / next(p.name for p in tmp.iterdir())).rename(dest)
    shutil.rmtree(tmp, ignore_errors=True)
    return dest


def install(server: dict, pins: dict, cache: Path) -> Path:
    """Installs an npm or pip package (an MCP server, or Wrangler) once into the cache; returns its folder. With
    `lock` (a folder holding package.json and package-lock.json) npm ci installs exactly the locked, hashed tree."""
    what = server.get("npm") or server.get("pip")
    lock = [(Path(server["lock"]) / f).read_bytes() for f in ("package.json", "package-lock.json")] if server.get("lock") else []
    key = json.dumps([server.get("npm"), server.get("pip"), *(hashlib.sha256(b).hexdigest() for b in lock)])
    dest = cache / "mcp" / hashlib.sha256(key.encode()).hexdigest()[:20]
    if (dest / ".done").is_file():
        return dest
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    os.chmod(dest, 0o777)
    mounts = [(str(dest), "/mcp", "rw")]
    if server.get("npm"):
        mounts.append((str(node(pins, cache)), "/opt/node", "ro"))
        for name, data in zip(("package.json", "package-lock.json"), lock, strict=False):  # no lock: nothing
            (dest / name).write_bytes(data)
        cmd = ["/opt/node/bin/node", "/opt/node/lib/node_modules/npm/bin/npm-cli.js", "ci" if lock else "install",
               "--ignore-scripts", "--no-audit", "--no-fund", "--omit=dev", "--prefix", "/mcp", *([] if lock else [what])]
    else:
        cmd = ["python3", "-m", "pip", "install", "--quiet", "--no-cache-dir", "--target", "/mcp", what]
    rc, tail = box.run_box(pins["box"]["image"], cmd, network="bridge", mounts=mounts,
                           env={"npm_config_cache": "/tmp/npm", "npm_config_update_notifier": "false"},
                           timeout_s=900, name=f"pv-mcpinstall-{os.getpid()}")
    if rc != 0:
        raise AddonError(f"could not install {server['name']}: " + " ".join(tail.split()[-20:]))
    (dest / ".done").write_text("")
    return dest


def npm_bin(folder: Path, package: str, wanted: str | None) -> str:
    """The script an npm package runs, from its package.json "bin" field, as a path inside the package."""
    name = package.rsplit("@", 1)[0] if package.count("@") > (1 if package.startswith("@") else 0) else package
    pj = folder / "node_modules" / name / "package.json"
    if pj.is_symlink() or not pj.is_file():
        raise AddonError(f"{name} did not install")
    bins = json.loads(pj.read_text()).get("bin")
    if isinstance(bins, str):
        bins = {name.rsplit("/", 1)[-1]: bins}
    if not isinstance(bins, dict) or not bins:
        raise AddonError(f"{name} has no bin to run")
    key = wanted or (name.rsplit("/", 1)[-1] if name.rsplit("/", 1)[-1] in bins else next(iter(bins)))
    if key not in bins or not spec.safe_path(bins[key].removeprefix("./")):
        raise AddonError(f"{name} has no bin {key!r}")
    return f"node_modules/{name}/{bins[key].removeprefix('./')}"


def mcp(servers: list[dict], pins: dict, cache: Path) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """Turns the job's MCP list into what the agent config names (command, args, env) and the mounts it needs."""
    resolved, mounts, need_node = [], [], False
    for s in servers:
        if "url" in s or "command" in s:
            resolved.append(s)
            continue
        folder = install(s, pins, cache)
        inbox = f"/mcp/{s['name']}"
        mounts.append((str(folder), inbox, "ro"))
        if s.get("npm"):
            need_node = True
            cmd = ["/opt/node/bin/node", f"{inbox}/{npm_bin(folder, s['npm'], s.get('bin'))}", *s.get("args", [])]
            resolved.append({"name": s["name"], "command": cmd})
        else:
            script = s.get("bin") or s["pip"].split("==")[0]
            if not (folder / "bin" / script).is_file():
                raise AddonError(f"{s['pip']} installs no script named {script!r} (set bin)")
            resolved.append({"name": s["name"], "command": ["python3", f"{inbox}/bin/{script}", *s.get("args", [])],
                             "env": {"PYTHONPATH": inbox}})
    if need_node:
        mounts.append((str(node(pins, cache)), "/opt/node", "ro"))
    return resolved, mounts
