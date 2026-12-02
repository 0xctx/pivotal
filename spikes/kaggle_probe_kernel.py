#!/usr/bin/env python3
"""One push per probe candidate: write a Kaggle kernel folder, and turn its result into a catalog edit. Python stdlib only.

    kaggle_probe_kernel.py P1 --out kernel-P1 [--user NAME]     write the kernel folder (offline; nothing is pushed)
    kaggle_probe_kernel.py apply result.json                    validate a result and print the catalog.json edit

The folder holds kernel-metadata.json (a private script kernel, GPU and internet on, two T4s) and probe.py, the kernel
(kaggle/probe_kernel.py) with its spec written in. The probe's own source travels inside it: a Kaggle script kernel is one file,
so the modules ``spikes/kaggle_probe.py`` imports, the catalog and the pins are written into the spec as text, at the repo's own
paths. Then the owner runs ``kaggle kernels push -p kernel-P1``; the kernel prints the result between the markers below and keeps
it as its output. ``apply`` reads that block (or a bare JSON file) and prints, never writes, the two edits to kaggle/catalog.json
that make the candidate measured: its status and run id, and the result appended to ``probes``.

Refusals happen before anything is written, and exit 2 with the reason on stderr. The generator refuses a candidate whose model
revision is null (kaggle/pins.json), a non-empty folder, an unknown candidate and a missing username. The kernel refuses the same
null before any download. Nothing here reads or writes a Kaggle key or a GitHub token; the username is read from KAGGLE_USERNAME
when ``--user`` is not given.
"""

import argparse
import ast
import copy
import difflib
import json
import os
import re
import secrets
import stat
import sys
import time
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "kaggle"))
import probes  # noqa: E402  the candidate lookup, the pin, the result schema and the MEASURED rule (kaggle/probes.py)

BEGIN, END = "=== PIVOTAL PROBE RESULT BEGIN ===", "=== PIVOTAL PROBE RESULT END ==="  # kaggle/probe_kernel.py prints these
SPEC_LINE = "SPEC = None"  # the one line of kaggle/probe_kernel.py that the generator replaces
KERNEL_SOURCE = ROOT / "kaggle" / "probe_kernel.py"
CODE_FILE = "probe.py"
MACHINE_SHAPE = "NvidiaTeslaT4x2"  # two T4s; the name is the one kaggle kernels push takes, not yet measured on Kaggle
RESULT_MAX = 1 << 20  # bytes a result file may be
USER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,49}")
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX40 = re.compile(r"[0-9a-f]{40}")
# The probe's source: what kaggle_probe.py reaches through its imports, found by reading the code (not by running it).
BUNDLE_ROOTS = ("spikes/kaggle_probe.py", "kaggle/catalog.json", "kaggle/pins.json", "engine/prompts/review.md",
                "engine/setup/pins.json", "engine/doors.json")  # the data files the probe path reads when its modules load (engine/route.py, gh-piv/piv/init.py)
FLAT = {"probes": "kaggle/probes.py", "lifecycle": "kaggle/lifecycle.py"}  # modules that sit in kaggle/ and import by name
PACKAGES = {"engine": ("engine",), "piv": ("gh-piv", "piv")}  # top-level packages and where they live
BUNDLE_MAX = 4 << 20


class Refused(Exception):
    """Nothing was written or printed as a result. ``main`` prints the reason and returns 2."""


# --- the probe's source -------------------------------------------------------------------------------------------------


def _rel(path, root):
    return path.relative_to(root).as_posix()


def module_files(dotted, root=ROOT):
    """The repo files a dotted module name needs: each package above it and the module itself, when the repo holds them.
    A name that is not a module (an attribute, a stdlib module) gives no file."""
    parts = dotted.split(".")
    if parts[0] in FLAT:
        return [FLAT[parts[0]]] if len(parts) == 1 else []
    if parts[0] not in PACKAGES:
        return []
    package = root.joinpath(*PACKAGES[parts[0]])
    found = []
    if (package / "__init__.py").is_file():
        found.append(_rel(package / "__init__.py", root))
    current = package
    for part in parts[1:]:
        current = current / part
        if current.with_suffix(".py").is_file():
            found.append(_rel(current.with_suffix(".py"), root))
            break
        if (current / "__init__.py").is_file():
            found.append(_rel(current / "__init__.py", root))
            continue
        break
    return found


def dotted_of(rel):
    """The dotted name of a repo file: engine/job.py is engine.job, gh-piv/piv/init.py is piv.init, and a package's
    __init__.py is the package itself."""
    parts = list(PurePosixPath(rel).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    for dotted, directories in PACKAGES.items():
        if parts[:len(directories)] == list(directories):
            return [dotted, *parts[len(directories):]]
    return parts


def imported_names(path, rel):
    """Every dotted name a module imports, from its syntax tree (nested imports included). A relative import is resolved
    against the module's own package, as Python resolves it."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = []
            if node.level:
                package = dotted_of(rel) if rel.endswith("__init__.py") else dotted_of(rel)[:-1]
                if node.level - 1 > len(package):
                    raise Refused(f"{rel} imports above its own package")
                base = package[:len(package) - (node.level - 1)]
            module = ".".join(base + (node.module.split(".") if node.module else []))
            if module:
                names.append(module)
                names += [f"{module}.{alias.name}" for alias in node.names if alias.name != "*"]
    return names


def bundle_files(root=ROOT):
    """The probe's source as {repo-relative path: text}: the roots, then every repo module they import, transitively."""
    queue, seen = list(BUNDLE_ROOTS), set()
    while queue:
        rel = queue.pop()
        if rel in seen:
            continue
        seen.add(rel)
        path = root / rel
        if path.suffix != ".py":
            continue
        for dotted in imported_names(path, rel):
            queue.extend(module_files(dotted, root))
    bundle = {rel: (root / rel).read_text(encoding="utf-8") for rel in sorted(seen)}
    if sum(len(text.encode("utf-8")) for text in bundle.values()) > BUNDLE_MAX:
        raise Refused("the probe's source is larger than the bundle limit")
    return bundle


# --- the spec and the folder --------------------------------------------------------------------------------------------


def load_inputs(catalog_path, pins_path):
    """(catalog, pins, catalog text, pins text): the texts are what the kernel carries, so it reads the same files the refusals did."""
    try:
        catalog_text = Path(catalog_path).read_text(encoding="utf-8")
        pins_text = Path(pins_path).read_text(encoding="utf-8")
        catalog, pins = json.loads(catalog_text), json.loads(pins_text)
    except (OSError, ValueError) as err:
        raise Refused(f"cannot read the catalog or the pins: {type(err).__name__}") from None
    if not isinstance(catalog, dict) or not isinstance(pins, dict):
        raise Refused("the catalog and the pins must be JSON objects")
    return catalog, pins, catalog_text, pins_text


def candidate_names(name):
    """The candidate names a generator name asks for: ``P1`` for one candidate, ``P1+P2`` for a duo (two different names)."""
    parts = name.split("+") if isinstance(name, str) else []
    if len(parts) > 2 or not all(probes.CANDIDATE.fullmatch(part or "") for part in parts) or len(set(parts)) != len(parts):
        raise Refused(f"{name!r} is not a probe candidate name (a duo is two different names, as P1+P2)")
    return parts


def make_run_id(name, now=None, token=None):
    """The id this kernel is measured under: ``pk-<candidate>-<UTC time>-<random>``, a duo's candidates joined by ``-``. It names
    this push, not Kaggle's run number, which is not known until the session runs; the result carries it, and the owner
    records it as kaggle_run_id."""
    stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime(time.time() if now is None else now))
    return f"pk-{name.lower().replace('+', '-')}-{stamp}-{token or secrets.token_hex(4)}"


def build_llama_pin(pins):
    """The llama.cpp pin the kernel builds and checks: the release tag, its build and commit, and the archive's sha256."""
    try:
        llama = probes.pinned_llama(pins)
    except ValueError as err:
        raise Refused(str(err)) from None
    sha = pins["llama_cpp"].get("sha256")
    if not (isinstance(sha, str) and HEX64.fullmatch(sha)):
        raise Refused("llama_cpp.sha256 must be the 64-character hex digest of the pinned archive")
    return {"tag": llama["tag"], "build": llama["build"], "commit": llama["commit"], "sha256": sha}


def build_member(catalog, pins, name):
    """One candidate of a probe: its catalog entry and the revision its file is fetched at. Every refusal about the candidate and
    its revision is here, before a folder exists."""
    try:
        cand = probes.probe_candidate(catalog, name)
    except ValueError as err:
        raise Refused(str(err)) from None
    revisions = pins.get("model_revisions")
    if not isinstance(revisions, dict):
        raise Refused("model_revisions must be an object in kaggle/pins.json")
    revision = revisions.get(cand["model_id"])
    if revision is None:
        raise Refused(f"model_revisions.{cand['model_id']} is null in kaggle/pins.json: set it from the Hugging Face page "
                      "(docs/engines.md, the owner's run) before you generate the kernel")
    if not (isinstance(revision, str) and HEX40.fullmatch(revision)):
        raise Refused(f"model_revisions.{cand['model_id']} is not a 40-character commit")
    if not (isinstance(cand.get("bytes"), int) and not isinstance(cand.get("bytes"), bool) and cand["bytes"] > 0):
        raise Refused(f"{name}: the catalog's bytes must be a positive whole number")
    if cand.get("shape") not in probes.SHAPES:
        raise Refused(f"{name}: the catalog's shape must be single or split")
    if not probes.MODEL_PATH.fullmatch(cand.get("model") or ""):
        raise Refused(f"{name}: the catalog's model must be owner/repo/file.gguf")
    return {"candidate": {key: cand[key] for key in ("candidate", "model_id", "model", "quant", "shape", "bytes")},
            "revision": revision}


def build_spec(catalog, pins, name, run_id, bundle):
    """The spec for one candidate (schema 1). Every refusal about the candidate or the pins is here, before a folder exists."""
    member = build_member(catalog, pins, name)
    return {"schema": 1, "candidate": member["candidate"], "revision": member["revision"],
            "llama": build_llama_pin(pins), "run_id": run_id, "bundle": bundle}


def build_duo_spec(catalog, pins, names, run_id, bundle):
    """The spec for a duo (schema 2): two single-GPU candidates of different models, one per T4, each with its own revision."""
    members = [build_member(catalog, pins, name) for name in names]
    for member in members:
        if member["candidate"]["shape"] != "single":
            raise Refused(f"{member['candidate']['candidate']}: a duo's members are single-GPU candidates")
    if members[0]["candidate"]["model_id"] == members[1]["candidate"]["model_id"]:
        raise Refused("a duo serves two different models: the two names are one model")
    return {"schema": 2, "members": members, "llama": build_llama_pin(pins), "run_id": run_id, "bundle": bundle}


def kernel_source(spec):
    """kaggle/probe_kernel.py with the spec written on its SPEC line. The literal is json.dumps of json.dumps (as render.py
    writes the notebook's spec): ASCII, and a value is data inside one string literal."""
    lines = KERNEL_SOURCE.read_text(encoding="utf-8").splitlines(keepends=True)
    marks = [i for i, line in enumerate(lines) if line.startswith(SPEC_LINE)]
    if len(marks) != 1:
        raise Refused("kaggle/probe_kernel.py must hold exactly one SPEC = None line")
    literal = json.dumps(json.dumps(spec, sort_keys=True, ensure_ascii=True), ensure_ascii=True)
    lines[marks[0]] = f"SPEC = json.loads({literal})  # written by spikes/kaggle_probe_kernel.py for one candidate\n"
    return "".join(lines)


def kernel_metadata(user, name):
    slug = f"pivotal-probe-{name.lower().replace('+', '-')}"
    return {
        "id": f"{user}/{slug}", "title": slug, "code_file": CODE_FILE, "language": "python", "kernel_type": "script",
        "is_private": True, "enable_gpu": True, "enable_internet": True, "machine_shape": MACHINE_SHAPE,
        "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": [],
    }


def generate(name, out, *, user, catalog_path, pins_path, now=None, token=None):
    """Write the kernel folder ``out`` for candidate ``name`` (or a duo, P1+P2). Every refusal is raised before the first write.
    Returns the folder and the run id."""
    if not (isinstance(user, str) and USER.fullmatch(user)):
        raise Refused("the Kaggle username is missing or malformed: pass --user NAME or set KAGGLE_USERNAME")
    names = candidate_names(name)
    catalog, pins, catalog_text, pins_text = load_inputs(catalog_path, pins_path)
    folder = Path(out)
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise Refused(f"{out} exists and is not an empty folder: nothing was written")
    bundle = bundle_files()
    bundle["kaggle/catalog.json"], bundle["kaggle/pins.json"] = catalog_text, pins_text  # the inputs, not the repo's copies
    run_id = make_run_id(name, now, token)
    if len(names) == 2:
        spec = build_duo_spec(catalog, pins, names, run_id, bundle)
    else:
        spec = build_spec(catalog, pins, names[0], run_id, bundle)
    source = kernel_source(spec)
    metadata = json.dumps(kernel_metadata(user, name), indent=1) + "\n"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kernel-metadata.json").write_text(metadata, encoding="utf-8")
    (folder / CODE_FILE).write_text(source, encoding="utf-8")
    return folder, spec["run_id"]


# --- apply: a result to the catalog edit --------------------------------------------------------------------------------


def read_result(path):
    """The result in ``path``: the JSON between the markers, or a bare JSON file. A symlink, a directory or a large file is refused."""
    try:
        info = os.lstat(path)
    except OSError:
        raise Refused("the result file is not there") from None
    if not stat.S_ISREG(info.st_mode):
        raise Refused("the result is not a regular file")
    if info.st_size > RESULT_MAX:
        raise Refused(f"the result is larger than {RESULT_MAX} bytes")
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise Refused("the result is not UTF-8 text") from None
    lines = text.splitlines()
    begins = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if begins or ends:
        if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
            raise Refused("the result needs exactly one BEGIN and one END marker, in that order")
        text = "\n".join(lines[begins[0] + 1:ends[0]])
    try:
        result = json.loads(text)
    except (ValueError, RecursionError):  # nesting too deep for the parser is a refusal too, not a traceback
        raise Refused("the result is not JSON") from None
    if not isinstance(result, dict):
        raise Refused("the result is not a JSON object")
    return result


def canonical(obj):
    """The catalog's own form: JSON, indented by two, one trailing newline (kaggle/catalog.json is written this way)."""
    return json.dumps(obj, indent=2) + "\n"


def plan_duo_edit(result, catalog, pins):
    """The catalog with a complete duo applied: both members measured under the duo's run id, and the duo result in ``probes``.
    Each member must be the catalog's candidate, and not measured already. The edit must pass probes.check_catalog."""
    if result["status"] != "complete":
        raise Refused(f"the duo result is failed at {result.get('failed_step')!r}: only a complete duo can mark its members measured")
    if not isinstance(catalog.get("probes"), list):
        raise Refused("probes must be a list in kaggle/catalog.json")
    edited = copy.deepcopy(catalog)
    for index, member_name in enumerate(probes.duo_names(result["duo"])):
        try:
            entry = probes.probe_candidate(catalog, member_name)
        except ValueError as err:
            raise Refused(str(err)) from None
        for key in ("model_id", "model", "quant", "shape"):
            if result["members"][index][key] != entry.get(key):
                raise Refused(f"the result's {key} is not {member_name}'s in kaggle/catalog.json")
        if entry.get("status") == "measured":
            raise Refused(f"{member_name} is already measured under run {entry.get('kaggle_run_id')}: edit the catalog by hand")
        target = probes.probe_candidate(edited, member_name)
        target["status"], target["kaggle_run_id"] = "measured", result["kaggle_run_id"]
    edited["probes"] = [*catalog["probes"], result]
    problems = probes.check_catalog(edited, pins)
    if problems:
        raise Refused("the catalog would not hold this result: " + "; ".join(problems[:3]))
    return edited


def plan_edit(result, catalog, pins):
    """The catalog with the result applied: the candidate measured under the result's run id, and the result in ``probes``.
    The edited catalog must pass probes.check_catalog, so a result that would not be accepted is refused here."""
    problems = probes.validate_result(result)
    if problems:
        raise Refused("the result does not validate: " + "; ".join(problems[:3]))
    if probes.is_duo(result):
        return plan_duo_edit(result, catalog, pins)
    name = result["candidate"]
    if result["status"] != "complete":
        raise Refused(f"the result is failed at {result.get('failed_step')!r}: only a complete result can mark {name} measured")
    try:
        entry = probes.probe_candidate(catalog, name)
    except ValueError as err:
        raise Refused(str(err)) from None
    for key in ("model_id", "model", "quant", "shape"):
        if result[key] != entry.get(key):
            raise Refused(f"the result's {key} is not {name}'s in kaggle/catalog.json")
    if entry.get("status") == "measured":
        raise Refused(f"{name} is already measured under run {entry.get('kaggle_run_id')}: edit the catalog by hand")
    if not isinstance(catalog.get("probes"), list):
        raise Refused("probes must be a list in kaggle/catalog.json")
    edited = copy.deepcopy(catalog)
    target = probes.probe_candidate(edited, name)
    target["status"], target["kaggle_run_id"] = "measured", result["kaggle_run_id"]
    edited["probes"] = [*catalog["probes"], result]
    problems = probes.check_catalog(edited, pins)
    if problems:
        raise Refused("the catalog would not hold this result: " + "; ".join(problems[:3]))
    return edited


def render_edit(catalog_text, edited):
    """The catalog edit as a unified diff. The file must already be in the catalog's canonical form, so the diff is exact."""
    try:
        current = json.loads(catalog_text)
    except ValueError:
        raise Refused("kaggle/catalog.json is not JSON") from None
    if canonical(current) != catalog_text:
        raise Refused("kaggle/catalog.json is not in the form apply writes (JSON indented by two): edit it by hand")
    diff = difflib.unified_diff(catalog_text.splitlines(keepends=True), canonical(edited).splitlines(keepends=True),
                                fromfile="a/kaggle/catalog.json", tofile="b/kaggle/catalog.json")
    return "".join(diff)


def apply_result(result_path, catalog_path, pins_path):
    """Validate the result and return the printed edit. Nothing is written: the owner applies the diff."""
    result = read_result(result_path)
    catalog, pins, catalog_text, _ = load_inputs(catalog_path, pins_path)
    edited = plan_edit(result, catalog, pins)
    diff = render_edit(catalog_text, edited)
    commit = result["llama_cpp"]["commit"][:8]
    if probes.is_duo(result):
        return (f"apply: duo {result['duo']} is complete under run {result['kaggle_run_id']}, llama.cpp {commit}. "
                f"Nothing was written. Apply this edit to kaggle/catalog.json\n"
                f"(git apply, or by hand; it sets both members to measured and appends the duo result to probes):\n{diff}")
    return (f"apply: {result['candidate']} ({result['model_id']}) is complete under run {result['kaggle_run_id']}, "
            f"llama.cpp {commit}. Nothing was written. Apply this edit to kaggle/catalog.json\n"
            f"(git apply, or by hand; it sets {result['candidate']} to measured and appends the result to probes):\n{diff}")


# --- the command line ---------------------------------------------------------------------------------------------------


def generate_main(argv, *, environ, now, token):
    parser = argparse.ArgumentParser(description="Write the Kaggle kernel folder for one probe candidate (offline).")
    parser.add_argument("candidate", help="a probe candidate in kaggle/catalog.json, for example P1, or a duo as P1+P2")
    parser.add_argument("--out", required=True, help="the folder to write; it must not exist or must be empty")
    parser.add_argument("--user", default=None, help="your Kaggle username (default: the KAGGLE_USERNAME environment variable)")
    parser.add_argument("--catalog", default=str(ROOT / "kaggle" / "catalog.json"))
    parser.add_argument("--pins", default=str(ROOT / "kaggle" / "pins.json"))
    args = parser.parse_args(argv)
    user = args.user if args.user is not None else environ.get("KAGGLE_USERNAME")  # the name only, never a key
    folder, run_id = generate(args.candidate, args.out, user=user, catalog_path=args.catalog, pins_path=args.pins,
                              now=now, token=token)
    print(f"kernel folder {folder} written for {args.candidate} (run id {run_id}); nothing was pushed or run.")
    print(f"push it with: kaggle kernels push -p {folder}")
    print("then save the JSON between the markers from the kernel output as result.json, and run:")
    print("  python3 spikes/kaggle_probe_kernel.py apply result.json")
    return 0


def apply_main(argv):
    parser = argparse.ArgumentParser(prog="kaggle_probe_kernel.py apply",
                                     description="Validate one probe result and print the kaggle/catalog.json edit (never writes).")
    parser.add_argument("result", help="the result file: the JSON between the markers, or a bare JSON object")
    parser.add_argument("--catalog", default=str(ROOT / "kaggle" / "catalog.json"))
    parser.add_argument("--pins", default=str(ROOT / "kaggle" / "pins.json"))
    args = parser.parse_args(argv)
    print(apply_result(args.result, args.catalog, args.pins), end="")
    return 0


def main(argv=None, *, environ=None, now=None, token=None):
    """Exit 0 written or printed; 2 refused, with nothing written and the reason on stderr."""
    argv = sys.argv[1:] if argv is None else list(argv)
    environ = os.environ if environ is None else environ
    try:
        if argv[:1] == ["apply"]:
            return apply_main(argv[1:])
        return generate_main(argv, environ=environ, now=now, token=token)
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
