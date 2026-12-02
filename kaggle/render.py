"""Render kaggle/serve.ipynb.tmpl for one catalog candidate. Python stdlib only.

    python3 kaggle/render.py --model qwen3.6-35b-a3b > serve.ipynb

Two things are substituted, and only after they are checked:
  * ``__LIFECYCLE__``: the whole text of kaggle/lifecycle.py, so the notebook runs the code the tests run;
  * ``__SPEC__``: one Python string literal holding the spec as JSON (``json.dumps`` of ``json.dumps``, ASCII only).
The template is parsed as JSON first and the substitution happens inside the parsed cells, so no value can break
out of the notebook's JSON, and a value is data inside a string literal, so none can break out of the Python.

The catalog has one schema for three shapes (SHAPES): ``split`` (one model across both T4s, the only shape the single-model
notebook renders), ``single`` (one model on one T4) and ``duo`` (two models, one per T4, each with a role). ``pick`` refuses
every shape but split, by name, and ``shape_problems`` and ``duo_problems`` check the schema and the duo's vendor rule.

A duo (two models, one per T4, behind the proxy) renders only from a catalog ``duo`` record whose status is
``measured``; see ``render_duo``. The record's shape is provisional: this file
reads ``id``, ``status``, ``measured_on`` and ``models`` (exactly two ``sysop_model_id``s) and nothing else.

The catalog says what was measured. ``unmeasured`` is refused. ``partial`` and ``measured`` render, but a number the
catalog holds as null is never made up. The llama-server configuration (slots, per-slot context, flags) is the
catalog's ``serve`` field; a candidate without it is refused, and so is a per-slot context below ``MIN_AGENT_CTX``.
The time figures in the catalog were measured with an older configuration, not with ``serve`` (see each serve.source). A candidate that is ``measured`` renders only from a complete probe result (spikes/kaggle_probe.py probe) that carries its
Kaggle run id and the pinned llama.cpp commit (kaggle/probes.py ``measured_problems``): a measured number with no run id is refused.
The fetched things (ngrok, huggingface_hub, the llama.cpp commit and its sha256, the model revision) come from
kaggle/pins.json; a null pin refuses the render, so nothing unpinned reaches the process holding the keys.
"""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gh-piv"))

from piv import serve  # noqa: E402  the dataset and file names are piv kaggle setup's, not repeated here
sys.path.insert(0, str(HERE))
import probes  # noqa: E402  the MEASURED rule (kaggle/probes.py)

TEMPLATE = HERE / "serve.ipynb.tmpl"
LIFECYCLE = HERE / "lifecycle.py"
CATALOG = HERE / "catalog.json"

PINS = HERE / "pins.json"
MAX_SLOTS = 16
MAX_CTX = 1 << 20
# The least per-slot context an agent can work in. pi's own system prompt is about 1600 tokens, and 4096 per slot refused
# the first live agent request (2026-11-11): a served config below this floor is refused at render, not served silently.
MIN_AGENT_CTX = 16384
FLAG = re.compile(r"-{1,2}[A-Za-z][A-Za-z0-9-]{0,31}|[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
OWNED = {"-m", "--model", "--host", "--port", "--parallel", "-np", "-c", "--ctx-size", "--api-key", "--api-key-file",
         "--metrics", "--jinja", "--threads-http", "--path", "--ssl-key-file", "--ssl-cert-file"}  # the notebook's own
VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,3}")
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
DUO_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# The prebuilt engine's dataset: owner/name, the grammar of a Kaggle account name for each part (engine/modelsup.py holds the same).
ENGINE_PART = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
ENGINE_DATASET = re.compile(rf"({ENGINE_PART})/({ENGINE_PART})")

MODEL_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
# The catalog's one schema for three shapes. The list a candidate sits in is its shape; an entry's "shape" must agree.
SHAPES = {"single_model_both_t4": "split", "single_model_one_t4": "single", "two_small_models": "duo"}
SERVED_SHAPES = ("split",)  # what the serve notebook renders: one model across both T4s
# The unmeasured candidates a preset marked ``"experimental": true`` may name (kaggle/catalog.json ``experimental``). Each names
# its probe candidate (the file and quant come from there; the revision is pinned in kaggle/pins.json) and holds its serve
# configuration. Nothing here is measured.
EXPERIMENTAL = "experimental"
STATUSES = ("unmeasured", "partial", "measured")
ROLES = ("build", "review")
HF_OWNER = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
HF_FILE = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
MODEL_PATH = re.compile(rf"({HF_OWNER}/{HF_OWNER})/((?:{HF_FILE}/)*{HF_FILE}\.gguf)")
FIELDS = {  # what each status must hold; anything else is null by the catalog's own rule
    "partial": ("model", "sysop_model_id", "time_to_healthy_s", "measured_on", "vendor"),
    "measured": ("model", "sysop_model_id", "quant", "context", "vram_gb", "tok_s", "time_to_healthy_s",
                 "measured_on", "vendor"),
}


class RenderError(Exception):
    """A refusal. Nothing is rendered."""


def members(catalog: object) -> list[tuple[str, dict]]:
    """(shape, candidate) for everything a preset can name: each entry of a one-model list, and each model of a duo."""
    if not isinstance(catalog, dict):
        return []
    found = []
    for key, shape in SHAPES.items():
        rows = catalog.get(key)
        if not isinstance(rows, list):
            continue
        for entry in rows:
            if not isinstance(entry, dict):
                continue
            if shape == "duo":
                models = entry.get("models")
                found += [("duo", model) for model in (models if isinstance(models, list) else []) if isinstance(model, dict)]
            else:
                found.append((shape, entry))
    return found


def experimental_rows(catalog: object) -> list:
    """The catalog's ``experimental`` entries (dicts only), or [] when there is no such list."""
    rows = catalog.get(EXPERIMENTAL) if isinstance(catalog, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _experimental_source(catalog: dict, row: dict) -> tuple[str, str, str]:
    """(repo, file, quant) of an experimental entry, from the probe candidate it names: the file and the quant. Its revision is
    not read here: pins_for takes it from kaggle/pins.json, which test_catalog holds to the commit read from Hugging Face metadata
    (``revision_seen.sha``, checked here as a commit). RenderError when the probe does not hold these, or is not unmeasured:
    a probe that is measured or partial leaves the experimental list (its candidate is then served from a list of its own)."""
    name = row.get("candidate")
    probes_list = catalog.get("probe_candidates") if isinstance(catalog.get("probe_candidates"), list) else []
    found = [p for p in probes_list if isinstance(p, dict) and p.get("candidate") == name]
    if len(found) != 1:
        raise RenderError(f"{name}: there must be exactly one probe candidate of that name in probe_candidates")
    probe = found[0]
    if probe.get("model_id") != row.get("sysop_model_id"):
        raise RenderError(f"{name}: the probe candidate's model_id is not {row.get('sysop_model_id')!r}")
    if probe.get("status") != "unmeasured":
        raise RenderError(f"{name}: the probe candidate is {probe.get('status')!r}: only an unmeasured probe candidate is "
                          "experimental (a measured or partial one is served from its own list)")
    path = MODEL_PATH.fullmatch(probe["model"]) if isinstance(probe.get("model"), str) else None
    if not path or ".." in probe["model"].split("/"):
        raise RenderError(f"{name}: the probe's model must be owner/repo/file.gguf with plain names")
    quant = probe.get("quant")
    if not isinstance(quant, str) or not probes.QUANT.fullmatch(quant):
        raise RenderError(f"{name}: the probe's quant must be a plain word such as Q4_K_M")
    seen = probe.get("revision_seen")
    revision = seen.get("sha") if isinstance(seen, dict) else None
    if not isinstance(revision, str) or not HEX40.fullmatch(revision):
        raise RenderError(f"{name}: the probe's revision_seen.sha must be a 40-character commit")
    return path.group(1), path.group(2), quant


def experimental_problems(catalog: dict) -> list[str]:
    """The experimental list's own rules: each entry is unmeasured, split, serves a valid configuration and names a probe
    candidate whose file, quant and revision hold; no model id is on two candidates. Empty when it holds."""
    rows = catalog.get(EXPERIMENTAL)
    if not isinstance(rows, list):
        return [f"{EXPERIMENTAL} must be a list (the unmeasured candidates a preset marked experimental may name)"]
    problems = []
    for row in rows:
        if not isinstance(row, dict):
            problems.append(f"{EXPERIMENTAL} holds an entry that is not an object")
            continue
        name = str(row.get("candidate", "?"))[:20]
        if row.get("status") != "unmeasured":
            problems.append(f"{name}: an experimental entry is unmeasured; a measured or partial candidate is served from its own list")
        if row.get("shape") != "split":
            problems.append(f"{name}: an experimental entry is served split (one model across both T4s)")
        if not isinstance(row.get("sysop_model_id"), str) or not MODEL_ID.fullmatch(row["sysop_model_id"]):
            problems.append(f"{name}: sysop_model_id must be lowercase letters, digits, '.', '_' or '-'")
            continue
        try:
            _experimental_source(catalog, row)
            serve_for(row)
        except RenderError as err:
            problems.append(str(err))
    ids = [c["sysop_model_id"] for _, c in members(catalog) if isinstance(c.get("sysop_model_id"), str)]
    ids += [row["sysop_model_id"] for row in experimental_rows(catalog) if isinstance(row.get("sysop_model_id"), str)]
    problems += [f"sysop_model_id {dup} is on more than one candidate" for dup in sorted({i for i in ids if ids.count(i) > 1})]
    return problems


def shape_problems(catalog: object) -> list[str]:
    """Every way the catalog breaks its one schema for the three shapes. Empty when it holds. This is structure and ids only;
    a duo's vendor rule is duo_problems, which takes the engine's list of vendors. The experimental list is checked here too."""
    if not isinstance(catalog, dict):
        return ["the catalog is not an object"]
    problems = experimental_problems(catalog)
    for key, shape in SHAPES.items():
        rows = catalog.get(key)
        if not isinstance(rows, list):
            problems.append(f"{key} must be a list (the {shape} shape)")
            continue
        for entry in rows:
            if not isinstance(entry, dict):
                problems.append(f"{key} holds an entry that is not an object")
                continue
            name = str(entry.get("candidate", "?"))[:20]
            if entry.get("shape", shape) != shape:
                problems.append(f"{name}: shape {str(entry.get('shape'))[:20]!r} is listed under {key}, which is {shape}")
            if entry.get("status") not in STATUSES:
                problems.append(f"{name}: status must be one of {', '.join(STATUSES)}")
            if shape == "duo":
                problems += _duo_structure(name, entry)
    ids = [c["sysop_model_id"] for _, c in members(catalog) if isinstance(c.get("sysop_model_id"), str)]
    problems += [f"sysop_model_id {dup} is on more than one candidate" for dup in sorted({i for i in ids if ids.count(i) > 1})]
    return problems


def _duo_structure(name: str, entry: dict) -> list[str]:
    models = entry.get("models")
    if not isinstance(models, list) or len(models) != 2 or not all(isinstance(model, dict) for model in models):
        return [f"{name}: a duo holds exactly two models, each an object"]
    problems = []
    for index, model in enumerate(models, 1):
        role = model.get("role")
        if role not in ROLES and not (role is None and entry.get("status") == "unmeasured"):
            problems.append(f"{name}: model {index} needs a role, build or review (null only while the duo is unmeasured)")
    return problems


def duo_problems(catalog: object, known_vendors) -> list[str]:
    """The vendor rule of a duo: route's cross-vendor rule, with the derivative rule. A model's lineage vendor is its base_vendor
    when it is a derivative, else its vendor. Each lineage must be a known vendor (engine/route.py), and the two must differ:
    a duo of one lineage is one vendor serving both roles. A model of a duo that is not unmeasured must name a vendor."""
    if not isinstance(catalog, dict) or not isinstance(catalog.get("two_small_models"), list):
        return []
    problems = []
    for entry in catalog["two_small_models"]:
        if not isinstance(entry, dict):
            continue
        models = entry.get("models")
        if not isinstance(models, list) or len(models) != 2 or not all(isinstance(model, dict) for model in models):
            continue  # shape_problems names it
        name = str(entry.get("candidate", "?"))[:20]
        lineages = []
        for model in models:
            base, vendor = model.get("base_vendor"), model.get("vendor")
            lineage = base if base is not None else vendor
            if lineage is None:
                if entry.get("status") != "unmeasured":
                    problems.append(f"{name}: a model of a {entry.get('status')} duo names no vendor")
                lineages.append(None)
            elif not isinstance(lineage, str) or lineage not in known_vendors:
                problems.append(f"{name}: vendor {str(lineage)[:30]!r} is not a known vendor (engine/route.py): "
                                "no reviewer can be shown to differ")
                lineages.append(None)
            else:
                lineages.append(lineage)
        if lineages[0] is not None and lineages[0] == lineages[1]:
            problems.append(f"{name}: both models are {lineages[0]}: a duo needs two vendors "
                            "(a derivative counts as its base_vendor)")
    return problems


def pick(catalog: dict, model_id: str) -> dict:
    """The one candidate the preset's model names, when its shape is served. Only split renders: a single-GPU candidate and a
    duo's model are refused by shape, never served by accident."""
    if not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id):
        raise RenderError("the model id must be lowercase letters, digits, '.', '_' or '-' (the preset's kaggle.model)")
    found = [(shape, c) for shape, c in members(catalog) if c.get("sysop_model_id") == model_id]
    if not found and any(row.get("sysop_model_id") == model_id for row in experimental_rows(catalog)):
        raise RenderError(f"{model_id} is an unmeasured experimental candidate: only a preset marked \"experimental\": true may name it")
    if not found:
        known = ", ".join(sorted(c["sysop_model_id"] for _, c in members(catalog) if isinstance(c.get("sysop_model_id"), str)))
        raise RenderError(f"{model_id} is not in the catalog's candidates ({known})")
    if len(found) > 1:
        raise RenderError(f"{model_id} is in the catalog more than once")
    shape, entry = found[0]
    if shape not in SERVED_SHAPES:
        waits = " (a duo waits for kaggle-duo-serve)" if shape == "duo" else ""
        raise RenderError(f"{model_id} has shape {shape}: the serve notebook renders split candidates only "
                          f"(one model across both T4s){waits}")
    return entry


def pins_for(pins: dict, model_id: str) -> dict:
    """The validated pins, or a RenderError that names the one that is null or malformed. This is the one place a model's
    revision comes from, for a served model and an experimental one alike."""
    if not isinstance(pins, dict):
        raise RenderError("pins must be an object (kaggle/pins.json)")
    llama = pins.get("llama_cpp") if isinstance(pins.get("llama_cpp"), dict) else {}
    revisions = pins.get("model_revisions") if isinstance(pins.get("model_revisions"), dict) else {}
    wanted = (("ngrok", pins.get("ngrok"), VERSION), ("huggingface_hub", pins.get("huggingface_hub"), VERSION),
              ("llama_cpp.commit", llama.get("commit"), HEX40), ("llama_cpp.sha256", llama.get("sha256"), HEX64),
              (f"model_revisions.{model_id}", revisions.get(model_id), HEX40))
    for name, value, shape in wanted:
        if value is None:
            raise RenderError(f"pin {name} is null in kaggle/pins.json: confirm it on a live run (models-up) and set it")
        if not isinstance(value, str) or not shape.fullmatch(value):
            raise RenderError(f"pin {name} is malformed")
    return {"ngrok": pins["ngrok"], "huggingface_hub": pins["huggingface_hub"], "llama_commit": llama["commit"],
            "llama_sha256": llama["sha256"], "revision": revisions[model_id]}


def serve_for(entry: dict) -> dict:
    """slots, per-slot context and flags from the catalog's ``serve`` field, validated."""
    serve_cfg = entry.get("serve")
    if not isinstance(serve_cfg, dict):
        raise RenderError(f"candidate {entry.get('candidate')} has no serve field (slots, ctx, flags with their source)")
    slots, ctx, flags = serve_cfg.get("slots"), serve_cfg.get("ctx"), serve_cfg.get("flags")
    if isinstance(slots, bool) or not isinstance(slots, int) or not 1 <= slots <= MAX_SLOTS:
        raise RenderError(f"serve.slots must be a whole number from 1 to {MAX_SLOTS}")
    if isinstance(ctx, bool) or not isinstance(ctx, int) or not 256 <= ctx <= MAX_CTX:
        raise RenderError("serve.ctx must be a whole number of tokens between 256 and 1048576")
    if ctx < MIN_AGENT_CTX:
        raise RenderError(f"serve.ctx {ctx} is below {MIN_AGENT_CTX} tokens per slot: an agent's first request is about 1600 "
                          "tokens of system prompt before the task and the files it reads")
    if not isinstance(serve_cfg.get("source"), str) or not serve_cfg["source"].strip():
        raise RenderError("serve.source (where the flags were measured) is required")
    if not isinstance(flags, list) or not flags or len(flags) > 40 or not all(isinstance(f, str) and FLAG.fullmatch(f) for f in flags):
        raise RenderError("serve.flags must be a list of plain llama-server flags and values")
    if OWNED.intersection(flags):
        raise RenderError(f"serve.flags may not set {', '.join(sorted(OWNED.intersection(flags)))}: the notebook sets those")
    return {"slots": slots, "ctx": ctx, "flags": list(flags)}


def engine_spec(engine) -> dict | None:
    """The prebuilt engine the notebook looks for, or None. ``engine`` is (``owner/name``, sha256) or None: the dataset that holds a
    llama-server and the sha256 that file must have. A malformed pair is a RenderError; nothing is rendered from it."""
    if engine is None:
        return None
    if not isinstance(engine, (tuple, list)) or len(engine) != 2:
        raise RenderError("the engine is an (owner/name, sha256) pair, or nothing")
    dataset, sha = engine
    found = ENGINE_DATASET.fullmatch(dataset) if isinstance(dataset, str) else None
    if not found:
        raise RenderError("the engine dataset must be owner/name: letters, digits, '_' or '-' in each part, one slash")
    if not isinstance(sha, str) or not HEX64.fullmatch(sha):
        raise RenderError("the engine sha256 must be 64 lowercase hex digits")
    return {"dataset": dataset, "owner": found.group(1), "slug": found.group(2), "sha256": sha}


def spec_for(entry: dict, pins: dict, engine=None) -> dict:
    """The validated spec for one candidate, or a RenderError that names the field."""
    status = entry.get("status")
    if status == "unmeasured" or status not in FIELDS:
        raise RenderError(f"candidate {entry.get('candidate')} is {status!r}: only a partial or measured candidate renders")
    missing = [name for name in FIELDS[status] if entry.get(name) is None]
    if missing:
        raise RenderError(f"candidate {entry.get('candidate')} is {status} but lacks {', '.join(missing)}")
    path = MODEL_PATH.fullmatch(entry["model"]) if isinstance(entry["model"], str) else None
    if not path or ".." in entry["model"].split("/"):
        raise RenderError("model must be owner/repo/file.gguf with plain names")
    if entry.get("context") is not None and (isinstance(entry["context"], bool) or not isinstance(entry["context"], int)
                                              or not 256 <= entry["context"] <= MAX_CTX):
        raise RenderError("context must be a whole number of tokens between 256 and 1048576")
    cfg = serve_for(entry)
    if entry.get("context") is not None and entry["context"] != cfg["ctx"] * cfg["slots"]:
        raise RenderError(f"context {entry['context']} is not serve.ctx x serve.slots ({cfg['ctx']} x {cfg['slots']}): "
                          "the figure must describe what is served")
    return {
        "id": entry["sysop_model_id"],
        "repo": path.group(1),
        "file": path.group(2),
        "slots": cfg["slots"],
        "ctx": cfg["ctx"],
        "flags": cfg["flags"],
        "pins": pins_for(pins, entry["sysop_model_id"]),
        "serve_file": serve.SERVE_FILE,
        "engine": engine_spec(engine),  # None: the notebook builds llama-server from the pinned archive, as it always did
    }


def _literal(spec: dict) -> str:
    """A Python string literal that json.loads turns back into the spec. ASCII only: every non-ASCII character is a
    \\uXXXX escape, which is a valid escape in both JSON and Python."""
    return json.dumps(json.dumps(spec, ensure_ascii=True, sort_keys=True), ensure_ascii=True)


def duo_pick(catalog: dict, duo_id: str) -> dict:
    """The one duo record with this id. A catalog without a ``duo`` list has none."""
    if not isinstance(duo_id, str) or not DUO_ID.fullmatch(duo_id):
        raise RenderError("the duo id must be letters, digits, '.', '_' or '-'")
    records = catalog.get("duo") if isinstance(catalog.get("duo"), list) else []
    found = [d for d in records if isinstance(d, dict) and d.get("id") == duo_id]
    if not found:
        raise RenderError(f"{duo_id} is not in the catalog's duo records")
    if len(found) > 1:
        raise RenderError(f"{duo_id} is in the catalog's duo records more than once")
    return found[0]


def duo_spec(catalog: dict, duo_id: str, pins: dict) -> dict:
    """The spec for a measured duo: one backend per T4 (gpu 0 and 1), each with its own model, serve configuration and
    revision. A duo that is not measured, or does not name two different single-model candidates, is a RenderError."""
    problems = shape_problems(catalog)
    if problems:
        raise RenderError(problems[0])
    record = duo_pick(catalog, duo_id)
    if record.get("status") != "measured":
        raise RenderError(f"duo {duo_id} is {record.get('status')!r}: only a measured duo renders (two models served "
                          "together on two T4s, measured by the owner's live run)")
    if not isinstance(record.get("measured_on"), str) or not record["measured_on"].strip():
        raise RenderError(f"duo {duo_id} is measured but has no measured_on date")
    models = record.get("models")
    if not isinstance(models, list) or len(models) != 2 or not all(isinstance(m, dict) for m in models):
        raise RenderError(f"duo {duo_id} must name exactly two models")
    ids = [m.get("sysop_model_id") for m in models]
    if ids[0] == ids[1]:
        raise RenderError(f"duo {duo_id} names the same model twice: a duo serves two different models")
    backends = []
    for gpu, model_id in enumerate(ids):
        entry = pick(catalog, model_id)
        _probe_gate(catalog, entry, pins)  # a measured member needs the same probe evidence as a single model
        spec = spec_for(entry, pins)  # the single-model rules: pins, serve, minimum context
        backends.append({"id": spec["id"], "repo": spec["repo"], "file": spec["file"], "slots": spec["slots"],
                         "ctx": spec["ctx"], "flags": spec["flags"], "revision": spec["pins"]["revision"], "gpu": gpu})
    shared = {name: value for name, value in pins_for(pins, ids[0]).items() if name != "revision"}  # each backend has its own
    return {"shape": "duo", "id": f"{ids[0]} + {ids[1]}", "backends": backends, "pins": shared,
            "serve_file": serve.SERVE_FILE, "engine": None}  # a duo takes no prebuilt engine (kaggle-duo-serve)


def _probe_gate(catalog: dict, entry: dict, pins: dict) -> None:
    """A measured candidate renders only from the probe evidence that MEASURED requires (kaggle/probes.py)."""
    if entry.get("status") == "measured":
        results = catalog.get("probes")
        if not isinstance(results, list):
            raise RenderError("probes must be a list in kaggle/catalog.json")
        problems = probes.measured_problems(entry, results, pins)
        if problems:
            raise RenderError(problems[0])


def experimental_pick(catalog: dict, model_id: str) -> dict:
    """The one experimental entry with this id (its sysop_model_id). RenderError when there is none or more than one."""
    found = [row for row in experimental_rows(catalog) if row.get("sysop_model_id") == model_id]
    if not found:
        raise RenderError(f"{model_id} is not in the catalog's experimental candidates")
    if len(found) > 1:
        raise RenderError(f"{model_id} is in the catalog's experimental candidates more than once")
    return found[0]


def experimental_spec(catalog: dict, model_id: str, pins: dict, engine=None) -> dict:
    """The spec for an unmeasured experimental candidate: the probe candidate's file and quant, the revision pins_for takes from
    kaggle/pins.json, and the entry's serve configuration (the probe's own flags). Served split across both T4s, as every Kaggle
    model is. Nothing here is measured."""
    if not isinstance(model_id, str) or not MODEL_ID.fullmatch(model_id):
        raise RenderError("the model id must be lowercase letters, digits, '.', '_' or '-' (the preset's kaggle.model)")
    row = experimental_pick(catalog, model_id)
    repo, file, quant = _experimental_source(catalog, row)
    cfg = serve_for(row)
    return {
        "id": model_id,
        "repo": repo,
        "file": file,
        "slots": cfg["slots"],
        "ctx": cfg["ctx"],
        "flags": cfg["flags"],
        "pins": pins_for(pins, model_id),
        "serve_file": serve.SERVE_FILE,
        "engine": engine_spec(engine),
        "experimental": True,  # the notebook ignores it; the spec says what was rendered
        "quant": quant,
    }


def spec_of(catalog: dict, model_id: str, pins: dict, engine=None, experimental: bool = False) -> dict:
    """The validated spec one model renders from. ``experimental`` is a preset's ``"experimental": true``: it lets the catalog's
    experimental list name a model. Every other model, and every model for a preset without the flag, is judged exactly as before."""
    if experimental and any(row.get("sysop_model_id") == model_id for row in experimental_rows(catalog)):
        return experimental_spec(catalog, model_id, pins, engine)
    entry = pick(catalog, model_id)
    _probe_gate(catalog, entry, pins)
    return spec_for(entry, pins, engine)


def render(catalog: dict, model_id: str, pins: dict, engine=None, experimental: bool = False) -> dict:
    """The notebook (a dict, ready for json.dumps) for the preset's model. ``engine`` is the prebuilt engine's (owner/name, sha256)
    pair, or None: see engine_spec. ``experimental`` is the preset's flag (see spec_of).

    A catalog that breaks the shape schema is refused whole, before any candidate is picked."""
    problems = shape_problems(catalog)
    if problems:
        raise RenderError(problems[0])
    return notebook_for(spec_of(catalog, model_id, pins, engine, experimental))


def render_duo(catalog: dict, duo_id: str, pins: dict) -> dict:
    """The notebook (a dict) for a measured duo: the same template, a two-backend spec."""
    return notebook_for(duo_spec(catalog, duo_id, pins))


def notebook_for(spec: dict) -> dict:
    """The template filled from one validated spec (single or duo)."""
    notebook = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    lifecycle = LIFECYCLE.read_text(encoding="utf-8")
    used = {"__SPEC__": 0, "__LIFECYCLE__": 0}
    for cell in notebook["cells"]:
        if cell["cell_type"] != "code":
            continue
        text = "".join(cell["source"])
        if text.strip() == "__LIFECYCLE__":
            text = lifecycle
            used["__LIFECYCLE__"] += 1
        elif "__SPEC__" in text:
            text = text.replace("__SPEC__", _literal(spec))
            used["__SPEC__"] += 1
        cell["source"] = text.splitlines(keepends=True)
    if used != {"__SPEC__": 1, "__LIFECYCLE__": 1}:
        raise RenderError(f"the template must hold each placeholder exactly once, found {used}")
    return notebook


def render_text(catalog: dict, model_id: str, pins: dict, engine=None, experimental: bool = False) -> str:
    return json.dumps(render(catalog, model_id, pins, engine, experimental), indent=1) + "\n"


def render_duo_text(catalog: dict, duo_id: str, pins: dict) -> str:
    return json.dumps(render_duo(catalog, duo_id, pins), indent=1) + "\n"


def main(argv: list[str] | None = None, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description="Render the Kaggle serve notebook for a catalog model")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--model", help="the preset's kaggle.model, for example qwen3.6-35b-a3b")
    which.add_argument("--duo", help="a measured duo's id in the catalog's duo records (two models, one per T4)")
    parser.add_argument("--experimental", action="store_true",
                        help="the preset is marked experimental: an unmeasured candidate of the catalog's experimental list may be named")
    parser.add_argument("--catalog", default=str(CATALOG))
    parser.add_argument("--pins", default=str(PINS), help="the pinned versions, commit and revisions (default kaggle/pins.json)")
    args = parser.parse_args(argv)
    try:
        catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
        pins = json.loads(Path(args.pins).read_text(encoding="utf-8"))
        if args.duo and args.experimental:
            raise RenderError("--experimental names a model (--model), not a duo")
        text = render_text(catalog, args.model, pins, experimental=args.experimental) if args.model else render_duo_text(catalog, args.duo, pins)
    except (RenderError, OSError, ValueError) as err:
        print(f"render: {err}", file=sys.stderr)
        return 2
    out.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
