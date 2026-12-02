"""The worker CLIs a job runs, as engine/setup/install.py installed them (F3).

The install is made by a step that holds no secret, into RUNNER_TEMP, which the agent's own user can write. The entries
of one job run with different door secrets, so a CLI that one entry's agent changed would receive the next entry's key.
So a job reads the manifest once, before any agent starts (its path is the ``PIVOTAL_WORKERS`` variable), keeps the
digests in memory, and checks a worker's tree again before every agent call. A change is a refusal of the job
(``engine_modified``), never a fall-through to the next entry.

A pinned worker runs by its manifest's absolute ``bin`` (``command``), never by its bare name, so what the agent's user
plants in a directory on PATH decides nothing that the engine runs for it, and a same-named CLI earlier on PATH is not a
refusal. The setup step puts no directory on PATH (engine/setup/install.py). Every entry says its ``runner``: ``node`` for
a node script (pi), which also has a ``node`` entry, and ``native`` for a binary, which has none. A node-script worker's
``node`` entry is the real path of the node its install resolved and the sha256 of that file. ``command`` runs it as
``node <bin>``, so the kernel never looks up a ``node`` on the job's PATH (the job's PATH holds no directory the job user can
write, and in the live run that failed with 127 the node was in one). ``verify`` checks that node file too.
What this does not cover is listed in docs/engines.md: the install's dependencies, the child processes a CLI starts by name,
and HOME.

Without the manifest, a job trusts its PATH as it always did: a runner that brings its own CLIs is its operator's to
trust. A worker with no pin is "not installed" when a manifest is loaded.
"""

import hashlib
import json
import os
import re
import shutil
import stat
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from engine.job import JobError

MANIFEST_ENV = "PIVOTAL_WORKERS"
SCHEMA = 1
MANIFEST_MAX = 64 * 1024
NOT_INSTALLED = "not installed"
MODIFIED = "engine_modified"
WORKER = re.compile(r"[a-z]+(?:-[a-z]+)*")  # an agent name: words of letters joined by single hyphens (pi-go)
HEX64 = re.compile(r"[0-9a-f]{64}")
CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Node:
    bin: str  # the real path of the node binary a node-script worker runs under, absolute
    digest: str  # file_digest(bin) when the install was made


RUNNERS = ("node", "native")  # a worker's runner: a node script runs under its node record; a native binary runs by itself


@dataclass(frozen=True)
class Pin:
    root: str  # the install's directory (the npm prefix), absolute
    bin: str  # the real path of the CLI's binary, inside root
    digest: str  # digest(root) when the install was made
    runner: str  # "node" (a node script: `node <bin>` under node) or "native" (the binary runs by itself)
    node: Node | None = None  # set exactly when runner is "node": the node it runs under (command), None for a native binary


def digest(root: Path) -> str:
    """A sha256 over every entry under root, sorted: its relative path, kind, mode and content (a file's own sha256)
    or link text. A symlink is recorded by its text and never followed; a socket, FIFO or device is a refusal."""
    outer = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted([*dirnames, *filenames]):
            path = Path(dirpath, name)
            rel = path.relative_to(root).as_posix()
            info = os.lstat(path)
            mode = stat.S_IMODE(info.st_mode)
            if stat.S_ISLNK(info.st_mode):
                body = b"l:" + os.readlink(path).encode("utf-8", "surrogateescape")
            elif stat.S_ISDIR(info.st_mode):
                body = b"d:"
            elif stat.S_ISREG(info.st_mode):
                inner = hashlib.sha256()
                with open(path, "rb") as fh:
                    for block in iter(lambda: fh.read(CHUNK), b""):
                        inner.update(block)
                body = b"f:" + inner.hexdigest().encode()
            else:
                raise JobError(f"a worker's install holds an entry that is not a file, a link or a directory: {rel}")
            outer.update(f"{rel}\0{mode:o}\0".encode("utf-8", "surrogateescape") + body + b"\n")
    return outer.hexdigest()


def file_digest(path: Path) -> str:
    """The sha256 of one regular file's bytes. A link or a non-file is not hashed: callers check the path first."""
    inner = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            inner.update(block)
    return inner.hexdigest()


def load(path: str) -> dict[str, Pin] | None:
    """The pins of the manifest at ``path`` (the job's PIVOTAL_WORKERS), or None when it is empty. A manifest that cannot be
    read, or does not have exactly the shape install.py writes, refuses the job (JobError): it is never half trusted."""
    if not path:
        return None
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MANIFEST_MAX:
            raise JobError(f"{MANIFEST_ENV} is not a regular file of a sane size")
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise JobError(f"{MANIFEST_ENV} cannot be read") from None
    if not isinstance(data, dict) or set(data) != {"schema", "workers"} or data["schema"] != SCHEMA \
            or not isinstance(data["workers"], dict):
        raise JobError(f"{MANIFEST_ENV} has the wrong shape")
    pins: dict[str, Pin] = {}
    for name, item in data["workers"].items():
        if not isinstance(name, str) or not WORKER.fullmatch(name) or not isinstance(item, dict) \
                or set(item) not in ({"root", "bin", "digest", "runner"}, {"root", "bin", "digest", "runner", "node"}):
            raise JobError(f"{MANIFEST_ENV} has a bad worker entry")
        root, bin_, sha, runner = item["root"], item["bin"], item["digest"], item["runner"]
        if not (isinstance(root, str) and isinstance(bin_, str) and root.startswith("/") and bin_.startswith(root + "/")) \
                or not (isinstance(sha, str) and HEX64.fullmatch(sha)):
            raise JobError(f"{MANIFEST_ENV} has a bad worker entry")
        # The runner and the node key must agree: a node runner has its node record, a native one has none (F2).
        if runner not in RUNNERS or ("node" in item) != (runner == "node"):
            raise JobError(f"{MANIFEST_ENV} has a bad worker entry: its runner and node do not agree")
        node = _node(item["node"]) if runner == "node" else None
        pins[name] = Pin(root, bin_, sha, runner, node)
    return pins


def _node(item: object) -> Node:
    """The `node` of a worker entry, whose key is present. Its shape is checked like the rest of the manifest (F5): a null is
    refused, never read as no node."""
    if not isinstance(item, dict) or set(item) != {"bin", "digest"} or not isinstance(item["bin"], str) \
            or not item["bin"].startswith("/") or not (isinstance(item["digest"], str) and HEX64.fullmatch(item["digest"])):
        raise JobError(f"{MANIFEST_ENV} has a bad worker entry")
    return Node(item["bin"], item["digest"])


def command(argv: list[str], pins: Mapping[str, Pin] | None) -> list[str]:
    """``argv`` with its worker (argv[0]) replaced by the pinned binary's absolute path. A node script runs as the recorded
    node on that path, so no `node` is looked up by name. Without a manifest, argv is returned as it is: the bare name,
    resolved through PATH as before. A worker with no pin is refused (JobError)."""
    if pins is None:
        return list(argv)
    pin = pins.get(argv[0])
    if pin is None:
        raise JobError(f"{argv[0]} has no pinned install: it cannot run")
    if pin.runner == "node":
        if pin.node is None:  # load refuses this; a Pin built some other way is refused here too, never run bare
            raise JobError(f"{argv[0]} is a node script with no node recorded: it cannot run")
        return [pin.node.bin, pin.bin, *argv[1:]]
    return [pin.bin, *argv[1:]]


def absent(workers: Iterable[str], pins: Mapping[str, Pin] | None, path: str) -> frozenset[str]:
    """The workers a job cannot run (`not installed`): not on PATH without a manifest, or not pinned with one. A pinned
    worker is resolved by the manifest, so a same-named CLI elsewhere on PATH does not make it absent or refuse the job."""
    missing = set()
    for worker in workers:
        if pins is None:
            if shutil.which(worker, path=path) is None:
                missing.add(worker)
        elif worker not in pins:
            missing.add(worker)
    return frozenset(missing)


def verify(worker: str, pins: Mapping[str, Pin] | None) -> str:
    """"" when the worker's install still holds the digest the manifest recorded, its pinned binary is still at the path the
    manifest names, and (a node script) its node is still the file the manifest recorded at the path it names. MODIFIED when
    it does not; NOT_INSTALLED when the manifest does not pin the worker at all.
    Three distinct values, and callers compare each with its constant: a NOT_INSTALLED is a non-empty string, so a test for
    truth would call it a change. Called before each agent call: an earlier entry's agent may have changed the tree.
    Without a manifest there is nothing to compare."""
    if pins is None:
        return ""
    pin = pins.get(worker)
    if pin is None:
        return NOT_INSTALLED
    try:
        if os.path.realpath(pin.bin) != pin.bin or not os.path.isfile(pin.bin) or digest(Path(pin.root)) != pin.digest:
            return MODIFIED
        if pin.runner == "node" and (pin.node is None or os.path.realpath(pin.node.bin) != pin.node.bin
                                     or not os.path.isfile(pin.node.bin) or file_digest(Path(pin.node.bin)) != pin.node.digest):
            return MODIFIED
    except (OSError, JobError):
        return MODIFIED
    return ""
