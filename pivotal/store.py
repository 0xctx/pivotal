"""The store: files kept outside git, in one private Kaggle dataset, for jobs that set store = "read" or "write".

The store is one file, pivotal-store.tar.gz, holding regular files and a manifest with a counter (seq). A job's box
sees it at /store. A writing leg hands back only what it changed; the run's store job merges every leg's changes onto
the newest store and publishes one new version, so legs never overwrite each other. The data branch records the last
seq published; a download older than that is refused (Kaggle may still serve the previous version for a while).

The Kaggle key reaches only the Kaggle box (pivotal/kstore.py with the official CLI, installed by hash). The host
never runs the CLI and never follows a link: archives are unpacked by hand, regular files only.
"""

import hashlib
import io
import json
import os
import shutil
import tarfile
import time
from pathlib import Path

from pivotal import box, spec

FILE = "pivotal-store.tar.gz"
MANIFEST = ".pivotal-store.json"
KEYS = ("KAGGLE_API_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY")
MAX_BYTES = 4 * 1024**3
ENGINE = Path(__file__).resolve().parent


class StoreError(RuntimeError):
    pass


class StoreStale(StoreError):
    """Kaggle still serves a version older than the last one published; the leg waits and retries."""


def unnamed(sp: dict) -> bool:
    """Whether [store] still holds the template's placeholder for the Kaggle username."""
    return ((sp.get("store") or {}).get("kaggle") or "").startswith("your-kaggle-")


def creds(secrets: dict[str, str]) -> dict[str, str]:
    """The Kaggle secrets the box gets, or {} when neither the token nor the username and key pair is set."""
    have = {k: secrets[k] for k in KEYS if secrets.get(k)}
    if have.get("KAGGLE_API_TOKEN") or (have.get("KAGGLE_USERNAME") and have.get("KAGGLE_KEY")):
        return have
    return {}


def tools(pins: dict, cache: Path, name: str = "kaggle") -> Path:
    """A pinned CLI (the Kaggle CLI, or modal), installed once per pin into a cache folder by a box with network and
    no secrets, every wheel by hash."""
    req = (ENGINE.parent / pins[name]["requirements"]).read_bytes()
    dest = cache / f"{name}-{hashlib.sha256(req).hexdigest()[:16]}"
    if (dest / ".done").is_file():
        return dest
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    os.chmod(dest, 0o777)
    (cache / f"{name}-requirements.txt").write_bytes(req)
    rc, tail = box.run_box(pins["box"]["image"], [
        "python3", "-m", "pip", "install", "--quiet", "--no-cache-dir", "--no-deps", "--require-hashes",
        "--only-binary=:all:", "-r", "/req/requirements.txt", "--target", "/tools"],
        network="bridge", mounts=[(str(cache / f"{name}-requirements.txt"), "/req/requirements.txt", "ro"),
                                  (str(dest), "/tools", "rw")], env={}, timeout_s=600, name=f"pv-kinstall-{os.getpid()}")
    if rc != 0:
        raise StoreError(f"could not install the {name} CLI: " + " ".join(tail.split()[-20:]))
    (dest / ".done").write_text("")
    return dest


def kaggle(cmd: str, dataset: str, folder: Path, pins: dict, cache: Path, secrets: dict[str, str]) -> dict:
    """Runs kstore.py in the Kaggle box and returns its result.json (an empty dict when it wrote none)."""
    os.chmod(folder, 0o777)
    (folder / "result.json").unlink(missing_ok=True)
    rc, tail = box.run_box(pins["box"]["image"], ["python3", "/engine/kstore.py", cmd, dataset, "/x"], network="bridge",
                           mounts=[(str(ENGINE / "kstore.py"), "/engine/kstore.py", "ro"),
                                   (str(tools(pins, cache)), "/tools", "ro"), (str(folder), "/x", "rw")],
                           env=creds(secrets), timeout_s=1200, name=f"pv-kaggle-{os.getpid()}-{int(time.time()) % 100000}")
    try:
        return json.loads((folder / "result.json").read_text())
    except (OSError, ValueError):
        raise StoreError(f"the Kaggle step left no result (exit {rc})") from None


def unpack(archive: Path, dest: Path) -> int:
    """Unpacks the store into dest, regular files and folders only, and returns its seq. Refuses anything else."""
    dest.mkdir(parents=True, exist_ok=True)
    total, seq = 0, None
    with tarfile.open(archive, "r:gz") as tf:
        for m in tf:
            name = m.name.removeprefix("./")
            if m.isdir() and spec.safe_path(name.rstrip("/")):
                continue
            if not m.isfile() or not spec.safe_path(name):
                raise StoreError(f"the store holds an entry it may not: {name[:80]!r}")
            total += m.size
            if total > MAX_BYTES:
                raise StoreError("the store is larger than 4 GB")
            data = tf.extractfile(m).read()
            if name == MANIFEST:
                seq = json.loads(data).get("seq")
                continue
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            (dest / name).write_bytes(data)
    if not isinstance(seq, int) or seq < 1:
        raise StoreError("the store has no valid manifest")
    return seq


def pack(src: Path, seq: int, archive: Path) -> None:
    """Writes src (regular files only, sorted, no owners or times) and the manifest as the store file."""
    def add(tf, name, data):
        info = tarfile.TarInfo(name)
        info.size, info.mode = len(data), 0o644
        tf.addfile(info, io.BytesIO(data))
    with tarfile.open(archive, "w:gz") as tf:
        add(tf, MANIFEST, json.dumps({"seq": seq}).encode())
        for rel in files(src):
            add(tf, rel, (src / rel).read_bytes())


def files(root: Path) -> list[str]:
    """Every regular file under root as a relative path; links and special files are skipped, never followed."""
    out = []

    def walk(d: Path, prefix: str):
        for e in sorted(os.scandir(d), key=lambda e: e.name):
            rel = f"{prefix}{e.name}"
            if e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                walk(Path(e.path), rel + "/")
            elif e.is_file(follow_symlinks=False) and spec.safe_path(rel):
                out.append(rel)
    if root.is_dir():
        walk(root, "")
    return out


def digests(root: Path) -> dict[str, str]:
    return {rel: hashlib.sha256((root / rel).read_bytes()).hexdigest() for rel in files(root)}


def pull(dataset: str, floor: int, dest: Path, pins: dict, cache: Path, secrets: dict[str, str]) -> int:
    """Fills dest with the newest store and returns its seq. An empty store only while nothing was ever published."""
    work = dest.parent / f"{dest.name}-dl"
    work.mkdir(parents=True, exist_ok=True)
    res = kaggle("pull", dataset, work, pins, cache, secrets)
    if res.get("ok"):
        seq = unpack(work / FILE, dest)
        shutil.rmtree(work, ignore_errors=True)
        if seq < floor:
            raise StoreStale(f"Kaggle still serves store version {seq}, older than {floor}; it retries")
        return seq
    shutil.rmtree(work, ignore_errors=True)
    if res.get("missing") and floor == 0:
        dest.mkdir(parents=True, exist_ok=True)
        return 0
    raise StoreError("could not download the store: " + str(res.get("error") or "no file")[:200])


def has_changes(delta) -> bool:
    """Whether a leg's store field is well formed and names at least one change."""
    if not isinstance(delta, dict) or set(delta) - {"files", "deleted"}:
        return False
    lists = [delta.get("files", []), delta.get("deleted", [])]
    if not all(isinstance(v, list) and all(isinstance(p, str) and spec.safe_path(p) for p in v) for v in lists):
        return False
    return any(lists)


def changes(before: dict[str, str], root: Path, out: Path) -> dict:
    """Copies what a leg changed under root into out/store/ and returns {"files": [...], "deleted": [...]}."""
    after = digests(root)
    changed = sorted(rel for rel, h in after.items() if before.get(rel) != h)
    for rel in changed:
        (out / "store" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / rel, out / "store" / rel)
    return {"files": changed, "deleted": sorted(set(before) - set(after))}


def merge(base: Path, legs: list[tuple[dict, Path]]) -> list[str]:
    """Applies each leg's changes in order onto base. Returns the paths two legs both changed (the later one wins)."""
    seen, clash = set(), []
    for delta, folder in legs:
        for rel in delta.get("files", []) + delta.get("deleted", []):
            if not spec.safe_path(rel):
                raise StoreError(f"a leg names a store path it may not: {rel[:80]!r}")
            if rel in seen:
                clash.append(rel)
            seen.add(rel)
        for rel in delta.get("files", []):
            src = folder / "store" / rel
            if src.is_symlink() or not src.is_file():
                raise StoreError(f"{rel} is missing from the leg's store changes")
            target = base
            for part in rel.split("/"):
                target = target / part
                if target.is_symlink():
                    raise StoreError(f"{rel} passes through a link")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
        for rel in delta.get("deleted", []):
            target = base / rel
            if target.is_file() and not target.is_symlink():
                target.unlink()
    return clash


def publish(dataset: str, floor: int, legs: list[tuple[dict, Path]], work: Path, pins: dict, cache: Path,
            secrets: dict[str, str]) -> tuple[int, list[str]]:
    """Merges the legs' changes onto the newest store and publishes it as seq + 1. Returns (new seq, clashes)."""
    base = work / "base"
    seq = pull(dataset, floor, base, pins, cache, secrets)
    clash = merge(base, legs)
    up = work / "up"
    up.mkdir(parents=True, exist_ok=True)
    pack(base, seq + 1, up / FILE)
    res = kaggle("push", dataset, up, pins, cache, secrets)
    if not res.get("ok"):
        raise StoreError("could not publish the store: " + str(res.get("error") or "no result")[:200])
    return seq + 1, clash
