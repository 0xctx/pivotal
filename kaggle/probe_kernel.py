"""The probe kernel: one Kaggle session measures one probe candidate. Python stdlib only.

``spikes/kaggle_probe_kernel.py`` writes this file as the kernel's one code file, with the spec on the ``SPEC`` line below. A
Kaggle script kernel is one file, so the probe's own source (``spikes/kaggle_probe.py`` and the modules it imports, the catalog
and the pins) travels inside the spec as text and is written out before the probe runs.

Run as a script on Kaggle, the kernel:

  1. refuses before any download when the spec is malformed, the bundled catalog and the spec disagree, or the candidate's
     model revision is null (exit 2);
  2. downloads the llama.cpp archive of the pinned commit, checks its sha256, unpacks it (no link, no path outside the
     archive's one top directory) and builds llama-server with CUDA, with every -D flag serve.ipynb.tmpl configures with
     (CMAKE_FLAGS, which test_kaggle_probe_kernel holds to the template), plus the pin's build number and commit;
  3. downloads the GGUF at the pinned revision with no token, and refuses a size that is not the catalog's;
  4. runs ``kaggle_probe.py probe`` from the bundled source, with an environment of the few variables it needs;
  5. prints the result between the BEGIN and END markers and leaves it as the kernel output, result.json.

A duo (schema 2 in the spec) is the same session for two candidates: one llama.cpp build, two GGUF files at their own
revisions, and one ``kaggle_probe.py probe --duo`` run, which starts one llama-server per T4 behind the proxy.

It holds no Kaggle key and no GitHub token. The environment it passes on is a fixed list, and no request carries a token.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

SPEC = None  # written by spikes/kaggle_probe_kernel.py: the one line that differs from candidate to candidate

BEGIN = "=== PIVOTAL PROBE RESULT BEGIN ==="
END = "=== PIVOTAL PROBE RESULT END ==="
OUTPUT_DIR = Path("/kaggle/working")  # what a Kaggle kernel keeps as its output; elsewhere the caller names the directory
ARCHIVE_URL = "https://github.com/ggml-org/llama.cpp/archive/{commit}.tar.gz"
GGUF_URL = "https://huggingface.co/{repo}/resolve/{revision}/{path}"  # public files: no token is sent
ARCHIVE_MAX = 256 << 20  # bytes of the archive: the llama.cpp source is tens of megabytes
UNPACKED_MAX = 1 << 30  # bytes unpacked: a bound on a hostile archive, not a size one expects
MEMBERS_MAX = 50000
BUNDLE_MAX = 4 << 20  # bytes of probe source carried in the spec
TIMEOUT_S = 600  # seconds one network read may wait
CONFIGURE_S, BUILD_S = 900, 3600  # the serve notebook's limits for these steps
ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "LD_LIBRARY_PATH", "CUDA_HOME", "CUDA_PATH")
# The -D flags serve.ipynb.tmpl configures llama.cpp with. The serve notebook runs a pinned prebuilt llama-server instead
# when its engine dataset holds one, so this is the build it makes only when none is pinned.
CMAKE_FLAGS = ["-DGGML_CUDA=ON", "-DGGML_CUDA_NO_VMM=ON", "-DBUILD_SHARED_LIBS=OFF", "-DCMAKE_CUDA_ARCHITECTURES=75",
               "-DLLAMA_CURL=OFF", "-DLLAMA_BUILD_UI=OFF", "-DLLAMA_USE_PREBUILT_UI=OFF", "-DCMAKE_BUILD_TYPE=Release",
               "-DCMAKE_LIBRARY_PATH=/usr/local/cuda/lib64/stubs"]
BUNDLE_REQUIRED = ("spikes/kaggle_probe.py", "kaggle/probes.py", "kaggle/lifecycle.py", "kaggle/catalog.json",
                   "kaggle/pins.json", "engine/review.py", "engine/prompts/review.md", "engine/setup/pins.json",
                   "engine/doors.json")
BUNDLE_PREFIXES = ("spikes/", "kaggle/", "engine/", "gh-piv/")
BUNDLE_SUFFIXES = (".py", ".json", ".md")
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
TAG = re.compile(r"b\d{1,6}")
RUN_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
CANDIDATE = re.compile(r"[A-Za-z0-9._-]{1,16}")
MODEL_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
MODEL_PATH = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}/(?:[A-Za-z0-9][A-Za-z0-9._-]{0,127}/)*"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.gguf"
)
SHAPES = {"single": 1, "split": 2}


class Refused(Exception):
    """Nothing is downloaded, built or measured. The kernel prints why and exits 2."""


def check_member(member):
    """One candidate of the probe: its name, model, shape and size, and the revision its file is fetched at."""
    cand = member.get("candidate") if isinstance(member, dict) else None
    if not isinstance(cand, dict):
        raise Refused("the spec names no candidate")
    name, model_id, model = cand.get("candidate"), cand.get("model_id"), cand.get("model")
    if not (isinstance(name, str) and CANDIDATE.fullmatch(name)):
        raise Refused("the candidate name is malformed")
    if not (isinstance(model_id, str) and MODEL_ID.fullmatch(model_id)):
        raise Refused("the model id is malformed")
    if not (isinstance(model, str) and MODEL_PATH.fullmatch(model)):
        raise Refused("the model path is not owner/repo/file.gguf")
    if cand.get("shape") not in SHAPES:
        raise Refused("the shape must be single or split")
    size = cand.get("bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise Refused("the size must be a positive byte count")
    revision = member.get("revision")
    if revision is None:
        raise Refused(f"model_revisions.{model_id} is null in kaggle/pins.json: set it from the Hugging Face page, "
                      "then generate the kernel again")
    if not (isinstance(revision, str) and HEX40.fullmatch(revision)):
        raise Refused("the model revision is not a 40-character commit")


def check_spec(spec):
    """Every refusal that needs no network: the spec's shape (one candidate, schema 1, or a duo, schema 2), the revisions, the
    pin, the bundle and the catalog it carries."""
    if not isinstance(spec, dict) or spec.get("schema") not in (1, 2):
        raise Refused("the kernel has no spec: spikes/kaggle_probe_kernel.py writes it")
    if spec["schema"] == 2:
        members = spec.get("members")
        if not (isinstance(members, list) and len(members) == 2):
            raise Refused("a duo spec names exactly two members")
    else:
        members = [{"candidate": spec.get("candidate"), "revision": spec.get("revision")}]
    for member in members:
        check_member(member)
    if spec["schema"] == 2:
        if any(member["candidate"]["shape"] != "single" for member in members):
            raise Refused("a duo's members are single-GPU candidates")
        if members[0]["candidate"]["model_id"] == members[1]["candidate"]["model_id"] or \
                members[0]["candidate"]["candidate"] == members[1]["candidate"]["candidate"]:
            raise Refused("a duo serves two different models: the two names are one model")
    llama = spec.get("llama")
    if not (isinstance(llama, dict) and isinstance(llama.get("tag"), str) and TAG.fullmatch(llama["tag"])
            and isinstance(llama.get("build"), int) and not isinstance(llama.get("build"), bool) and llama["build"] > 0
            and isinstance(llama.get("commit"), str) and HEX40.fullmatch(llama["commit"])
            and isinstance(llama.get("sha256"), str) and HEX64.fullmatch(llama["sha256"])):
        raise Refused("the llama.cpp pin is malformed")
    if not (isinstance(spec.get("run_id"), str) and RUN_ID.fullmatch(spec["run_id"])):
        raise Refused("the run id is malformed")
    check_bundle(spec.get("bundle"))
    for member in members:
        check_catalog_agrees(spec["bundle"], member["candidate"])


def check_bundle(bundle):
    if not isinstance(bundle, dict) or not bundle:
        raise Refused("the spec carries no probe source")
    if not all(isinstance(rel, str) and isinstance(text, str) for rel, text in bundle.items()):
        raise Refused("the probe source is not text files")
    for rel in bundle:
        parts = PurePosixPath(rel).parts
        if rel.startswith("/") or "\\" in rel or ".." in parts or not rel.startswith(BUNDLE_PREFIXES) \
                or not rel.endswith(BUNDLE_SUFFIXES):
            raise Refused("the probe source names a file outside the bundle")
    if [rel for rel in BUNDLE_REQUIRED if rel not in bundle]:
        raise Refused("the probe source is missing a file the probe imports")
    if sum(len(text.encode("utf-8")) for text in bundle.values()) > BUNDLE_MAX:
        raise Refused("the probe source is larger than the bundle limit")


def check_catalog_agrees(bundle, cand):
    """The spec's candidate is the bundled catalog's: the same model, file, size, quant and shape."""
    try:
        catalog = json.loads(bundle["kaggle/catalog.json"])
    except ValueError:
        raise Refused("the bundled catalog is not JSON") from None
    rows = catalog.get("probe_candidates") if isinstance(catalog, dict) else None
    found = [row for row in rows or [] if isinstance(row, dict) and row.get("candidate") == cand["candidate"]]
    if len(found) != 1:
        raise Refused(f"{cand['candidate']} is not one probe candidate in the bundled catalog")
    for key in ("model_id", "model", "quant", "shape", "bytes"):
        if found[0].get(key) != cand.get(key):
            raise Refused(f"the spec's {key} is not the catalog's for {cand['candidate']}")


def clean_env(environ):
    """The only variables a child process gets: the fixed list. A key or a token in the kernel's environment is not passed on."""
    return {name: environ[name] for name in ENV_KEEP if name in environ}


def read_capped(open_url, url, cap, what):
    try:
        with open_url(url, timeout=TIMEOUT_S) as res:
            data = res.read(cap + 1)
    except (OSError, ValueError) as err:
        raise Refused(f"{what} could not be downloaded ({type(err).__name__})") from None
    if len(data) > cap:
        raise Refused(f"{what} is larger than {cap} bytes")
    return data


def download_file(open_url, url, dest, size):
    """The GGUF, streamed to ``dest``. It is refused as soon as it passes the catalog's size, and must end at that size."""
    total = 0
    try:
        with open_url(url, timeout=TIMEOUT_S) as res, open(dest, "wb") as out:
            while True:
                chunk = res.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > size:
                    raise Refused(f"the GGUF is larger than the catalog's {size} bytes")
                out.write(chunk)
    except OSError as err:
        raise Refused(f"the GGUF could not be downloaded ({type(err).__name__})") from None
    if total != size:
        raise Refused(f"the GGUF is {total} bytes; the catalog says {size}")


def unpack(data, dest):
    """The archive into ``dest``, which must not exist. Only regular files and directories, and no name that leaves the archive.
    Returns the archive's one top directory."""
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except (tarfile.TarError, OSError):
        raise Refused("the llama.cpp archive is not a gzip tar") from None
    with tar:
        try:
            members = tar.getmembers()
        except (tarfile.TarError, OSError):
            raise Refused("the llama.cpp archive could not be read") from None
        if len(members) > MEMBERS_MAX:
            raise Refused("the llama.cpp archive holds more entries than the limit")
        tops, total = set(), 0
        for member in members:
            parts = PurePosixPath(member.name).parts
            if not parts or member.name.startswith("/") or ".." in parts or "\\" in member.name:
                raise Refused("the llama.cpp archive holds a path outside its directory")
            if not (member.isdir() or member.isreg()):
                raise Refused("the llama.cpp archive holds a link or a special file")
            tops.add(parts[0])
            total += member.size if member.isreg() else 0
            if total > UNPACKED_MAX:
                raise Refused("the llama.cpp archive unpacks to more than the limit")
        if len(tops) != 1:
            raise Refused("the llama.cpp archive has no single top directory")
        dest.mkdir(parents=True)
        try:
            for member in members:
                target = dest.joinpath(*PurePosixPath(member.name).parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                body = tar.extractfile(member).read()
                mode = 0o755 if member.mode & 0o111 else 0o644
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(body)
        except (OSError, tarfile.TarError):
            raise Refused("the llama.cpp archive could not be unpacked") from None
    return dest / tops.pop()


def build_llama(src, pin, run, environ):
    """llama-server built with CUDA, as serve.ipynb.tmpl builds it. Returns its path; a failed step is refused.

    An archive has no .git, so llama.cpp would report build 0 and commit "unknown", and the probe refuses any
    llama-server that does not name the pinned build and commit. The pin's build number and commit are passed in."""
    build = src / "build"
    env = clean_env(environ)
    flags = [*CMAKE_FLAGS, f"-DLLAMA_BUILD_NUMBER={pin['build']}", f"-DLLAMA_BUILD_COMMIT={pin['commit']}"]
    try:
        configured = run(["cmake", "-S", str(src), "-B", str(build), *flags], env=env, cwd=str(src), check=False,
                         timeout=CONFIGURE_S)
        if configured.returncode != 0:
            raise Refused("cmake could not configure llama.cpp (see the log above)")
        built = run(["cmake", "--build", str(build), "--target", "llama-server", "-j", "4"], env=env, cwd=str(src),
                    check=False, timeout=BUILD_S)
    except subprocess.TimeoutExpired:
        raise Refused("the llama.cpp build ran past its time limit") from None
    except OSError:
        raise Refused("cmake did not run") from None
    if built.returncode != 0:
        raise Refused("the llama.cpp build failed (see the log above)")
    llama = build / "bin" / "llama-server"
    if not llama.is_file():
        raise Refused("the build made no llama-server")
    return llama


def write_bundle(bundle, root):
    """The probe source, written under ``root`` at the repo's own paths: the probe finds its modules where they are."""
    for rel, text in sorted(bundle.items()):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "x", encoding="utf-8") as fh:
            fh.write(text)
    return root


def fetch_llama(spec, open_url, work):
    pin = spec["llama"]
    data = read_capped(open_url, ARCHIVE_URL.format(commit=pin["commit"]), ARCHIVE_MAX, "the llama.cpp archive")
    if hashlib.sha256(data).hexdigest() != pin["sha256"]:
        raise Refused("the llama.cpp archive does not match its pinned sha256")
    return unpack(data, work / "llama")


def run_kernel(spec, *, open_url=urllib.request.urlopen, run=subprocess.run, environ=None, out_dir=None):
    """Every step, in order. Returns 0 (complete), 1 (failed: the result is printed and kept) or 2 (refused: no result)."""
    check_spec(spec)  # nothing below runs unless the spec is whole
    environ = os.environ if environ is None else environ
    out = Path(out_dir) if out_dir is not None else (
        OUTPUT_DIR if OUTPUT_DIR.is_dir() else Path(tempfile.mkdtemp(prefix="pivotal-probe-out-")))
    work = Path(tempfile.mkdtemp(prefix="pivotal-probe-"))
    try:
        return _measure(spec, open_url, run, environ, out, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _download_gguf(member, open_url, work):
    """One member's GGUF, fetched at its pinned revision and checked against the catalog's size. Returns its path in ``work``."""
    cand = member["candidate"]
    gguf = work / cand["model"].rsplit("/", 1)[-1]
    repo = "/".join(cand["model"].split("/")[:2])
    path = "/".join(cand["model"].split("/")[2:])
    download_file(open_url, GGUF_URL.format(repo=repo, revision=member["revision"], path=path), gguf, cand["bytes"])
    return gguf


def _measure(spec, open_url, run, environ, out, work):
    members = spec["members"] if spec["schema"] == 2 else [{"candidate": spec["candidate"], "revision": spec["revision"]}]
    names = [member["candidate"]["candidate"] for member in members]
    src = fetch_llama(spec, open_url, work)
    llama = build_llama(src, spec["llama"], run, environ)
    ggufs = [_download_gguf(member, open_url, work) for member in members]
    bundle = write_bundle(spec["bundle"], work / "src")
    result = out / "result.json"
    if spec["schema"] == 2:
        which = ["--duo", ",".join(names), *[arg for gguf in ggufs for arg in ("--gguf", str(gguf))]]
    else:
        which = ["--candidate", names[0], "--gguf", str(ggufs[0])]
    argv = [sys.executable, "-I", str(bundle / "spikes" / "kaggle_probe.py"), "probe", *which,
            "--llama-server", str(llama), "--run-id", spec["run_id"], "--out", str(result),
            "--catalog", str(bundle / "kaggle" / "catalog.json"), "--pins", str(bundle / "kaggle" / "pins.json"),
            "--engine-dir", str(bundle)]
    proc = run(argv, env=clean_env(environ), cwd=str(work), check=False)
    if not result.is_file():
        print(f"kernel: the probe wrote no result (exit {proc.returncode})", file=sys.stderr)
        return 2
    text = result.read_text(encoding="utf-8").rstrip("\n")
    print(BEGIN)
    print(text)
    print(END)
    print(f"kernel: probe {'+'.join(names)} exit {proc.returncode}; result.json is the kernel output", file=sys.stderr)
    return 0 if proc.returncode == 0 else 1


def main(spec=SPEC, **options):
    try:
        return run_kernel(spec, **options)
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(SPEC))
