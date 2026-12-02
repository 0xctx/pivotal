"""Presets, chains, doors, vendors and failure classification (F5).

A preset maps each tier to an ordered list of entries. An entry is one worker on one
door for one model: ``<worker>:<door>/<model>[@<effort>]``, for example
``pi:kaggle/qwen3.6-35b-a3b@high``. The door is where the call goes and names the secret
it needs. The vendor is whose model it is, and decides who may review it.

Nothing here reads the environment itself: callers pass it in, so every rule is testable.
``python3 -m engine.route [PRESET.json] [--tier build|review] [--builder SPEC]`` routes one tier
from the command line, reading the preset from the file or from PIVOTAL_PRESET_JSON. ``--builder``
routes the review tier without the builder's vendor. ``--check`` runs the cross-vendor rule instead.
``python3 -m engine.route --gate-log LOG`` prints how a test log is classified: always ``work``.
"""

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

TIERS = ("build", "review")
REQUIRED_TIERS = ("build", "review")
# "lines" holds a repo's custom build lines (engine/lines.py validates them); only PIVOTAL_PRESET_JSON may carry it.
# "measured" lists the entries T0 has measured (docs/engines.md); an entry not listed is unverified. Absent means none.
PRESET_KEYS = frozenset({"name", "summary", "kaggle", "tiers", "lines", "measured", "experimental"})

DOORS_PATH = Path(__file__).resolve().parent / "doors.json"
DOOR_NAME = re.compile(r"[a-z]+")
WORKER_LABEL = re.compile(r"[a-z]+(?:-[a-z]+)*")  # the same grammar as WORKER_NAME below, defined before the import-time load
SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
DOOR_KEYS = frozenset({"secrets", "what", "page", "data_use"})


def load_doors(path: Path = DOORS_PATH) -> dict:
    """engine/doors.json, validated: the door table (each door's secret names, and for a key piv init asks for, its
    wording and sign-up page, and a free-tier provider's data-use note) and the worker table (each worker's doors).

    Fail closed (F5): a file that is not this shape raises ValueError, so the engine does not import and no job runs
    on a table it cannot read. piv reads the same file itself (gh-piv/piv/init.py), since piv cannot import the engine.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"doors", "workers"}:
        raise ValueError("doors.json must be an object with exactly doors and workers")
    doors, workers = data["doors"], data["workers"]
    if not isinstance(doors, dict) or not doors or not isinstance(workers, dict) or not workers:
        raise ValueError("doors.json needs a non-empty doors object and a non-empty workers object")
    seen: set[str] = set()
    for door, entry in doors.items():
        if not DOOR_NAME.fullmatch(door) or not isinstance(entry, dict) or "secrets" not in entry or not set(entry) <= DOOR_KEYS:
            raise ValueError(f"door {door!r} must be a name with secrets and only {sorted(DOOR_KEYS)}")
        names = entry["secrets"]
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names):
            raise ValueError(f"door {door!r} needs a non-empty list of distinct secret names")
        for name in names:
            if not isinstance(name, str) or not SECRET_NAME.fullmatch(name) or name in seen:
                raise ValueError(f"door {door!r}: secret {name!r} must be an upper-case name that no other door names")
            seen.add(name)
        if ("what" in entry) != ("page" in entry):
            raise ValueError(f"door {door!r}: what and page go together")
        for key in ("what", "page", "data_use"):
            if key in entry and (not isinstance(entry[key], str) or not entry[key]):
                raise ValueError(f"door {door!r}: {key} must be a non-empty string")
    for worker, names in workers.items():
        if not WORKER_LABEL.fullmatch(worker) or not isinstance(names, list) or not names \
                or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names):
            raise ValueError(f"worker {worker!r} needs a name and a non-empty list of distinct doors")
        unknown = [name for name in names if name not in doors]
        if unknown:
            raise ValueError(f"worker {worker!r} names doors that are not in doors: {unknown}")
    return data


def door_tables(data: dict) -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]]:
    """The door-to-secrets and worker-to-doors tables of a loaded doors.json (load_doors)."""
    door_secrets = {door: tuple(entry["secrets"]) for door, entry in data["doors"].items()}
    worker_doors = {worker: tuple(names) for worker, names in data["workers"].items()}
    return door_secrets, worker_doors


# Any one of the names in a door's tuple satisfies it. Read from engine/doors.json (load_doors).
# Fixed-door workers use only their own door. pi and omp reach every door in their row, including the five doors of
# pi's other providers (cerebras, nvidia, mistral, together, deepseek: UNMEASURED, no run has called one).
# phi and pi-go take the native providers they declare (UNVERIFIED for their key names until the agent-install-probe workflow measures them); neither has a
# Kaggle door, because no endpoint configuration for it is built for them. WORKER_DOORS is the workers table of doors.json.
DOOR_SECRETS, WORKER_DOORS = door_tables(load_doors())

# The headless call of each worker: the argv after its name, with {model} and {prompt} as whole items (worker_argv fills
# them). claude, pi and omp are measured (docs/engines.md: -p --model <id>). The other four are declared, not measured:
# the agent-install-probe workflow checks each declared flag and subcommand against that CLI's own --help, and the owner
# replaces a declaration with the measured output. Only phi's `run -p PROMPT` and pi-go's print mode come from the
# agent-bench notes (.sysop/fable/13-next-week-summary.md, 2026-11-14); codex and grok are UNVERIFIED, declared from memory.
_PRINT_STYLE = ("-p", "--model", "{model}", "{prompt}")
HEADLESS = {
    "claude": _PRINT_STYLE,
    "pi": _PRINT_STYLE,
    "omp": _PRINT_STYLE,
    "codex": _PRINT_STYLE,  # UNVERIFIED: `codex -p --model` as on main, declared from memory; the probe's measured output replaces it
    "grok": _PRINT_STYLE,  # UNVERIFIED: `grok -p --model` as on main, declared from memory; the probe's measured output replaces it
    "phi": ("run", "-p", "{prompt}", "--model", "{model}"),  # `phi run -p PROMPT` (the notes); --model UNVERIFIED
    "pi-go": ("--print", "{prompt}", "--model", "{model}"),  # print mode (the notes); the `--print` spelling is UNVERIFIED
}
PINS_PATH = Path(__file__).resolve().parent / "setup" / "pins.json"


def measured_workers(path: Path = PINS_PATH) -> frozenset[str]:
    """The workers with a pinned install in engine/setup/pins.json. A pin is the measurement: the install was checked
    and the CLI's flags are checked against its --help (docs/engines.md). A worker named only as unavailable is not
    measured, so a preset that names it is refused by presetcheck. A value that is not an object (null) is no pin and is
    not counted. Pasting a pin makes the worker measured, so it installs and routes as a builder with no code change; a
    review-tier entry also needs REVIEW_ERROR_WORKERS (parse_preset refuses it otherwise)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return frozenset(name for name, pin in data["workers"].items() if isinstance(pin, dict))  # "codex": null is no pin


MEASURED_WORKERS = measured_workers()
# The workers whose provider error reviewjob._check_agent_error reads (claude's is_error, pi's and omp's stopReason). Any
# other worker's provider error reaches the verdict parser unread, so a measured worker outside this set is refused in
# the review tier (parse_preset). A builder is not affected. test_reviewjob holds this set equal to the classifier.
REVIEW_ERROR_WORKERS = frozenset({"claude", "pi", "omp"})

# A fixed-door worker is its vendor. pi and omp take the vendor from the model id.
WORKER_VENDOR = {"claude": "anthropic", "codex": "openai", "grok": "xai"}
KNOWN_VENDORS = frozenset({"alibaba", "anthropic", "deepseek", "google", "jetbrains", "liquid", "meta", "mistral", "openai", "poolside", "xai"})
# The derivative rule: a fine-tune, merge or quantised derivative takes its BASE model's vendor, so it can never review
# the base model's work. bonsai is Prism ML's ternary build of Qwen 3.8, so it is alibaba, and a qwen reviewer is the same
# vendor. The cross-vendor check (cross_vendor_problems) relies on this table; a derivative is never given a vendor of its own.
MODEL_VENDOR_PREFIXES = (
    ("qwen", "alibaba"),
    ("bonsai", "alibaba"),  # derivative of qwen: see the rule above
    ("mellum", "jetbrains"),
    ("lfm", "liquid"),
    ("laguna", "poolside"),
    ("gemma", "google"),
    ("gpt-", "openai"),
    ("gemini", "google"),
    ("claude", "anthropic"),
    ("grok", "xai"),
    ("deepseek", "deepseek"),
    # Id families for the models that pi's other doors (cerebras, nvidia, together, mistral) may be given: a prefix, not a
    # measured fact about any provider. A model with no family and no known publisher head has no vendor, so it can
    # neither build nor review (fail closed).
    ("llama", "meta"),
    ("meta-llama", "meta"),  # the publisher path some providers put before Meta's Llama ids (a family prefix, not a measured id)
    ("mistral", "mistral"),
    ("magistral", "mistral"),
    ("codestral", "mistral"),
    ("devstral", "mistral"),
    ("ministral", "mistral"),
)
# A derivative named by its base in the id takes that base's vendor, whatever publisher head or family prefix it carries:
# DeepSeek's R1 distills of Llama and Qwen are Llama and Qwen models. Checked on the lowercased id, before the publisher head
# (a known head such as deepseek would otherwise win). test_route and test_levels hold doctor's copy equal.
DERIVATIVE_MARKERS = (
    ("distill-llama", "meta"),
    ("distill-qwen", "alibaba"),
)

WORKER_NAME = r"[a-z]+(?:-[a-z]+)*"  # an agent name: pi-go has one hyphen; the same rule as engine/workers.py
SPEC = re.compile(rf"(?P<worker>{WORKER_NAME}):(?P<door>[a-z]+)/(?P<model>[^@\s]+)(?:@(?P<effort>[a-z0-9]+))?")

SPEC_CHARS = "A-Za-z0-9._:+/-"  # the model characters SPEC_SAFE allows; the preset error message is worded from it
SPEC_HELP = "letters, digits and . _ : / + - (and @effort)"
SPEC_SAFE = re.compile(rf"{WORKER_NAME}:[a-z]+/[{SPEC_CHARS}]{{1,100}}(?:@[a-z0-9]{{1,16}})?")
# "not installed": the worker's CLI is absent. Without a manifest it is absent when it is not on the job's PATH; with one,
# the pins decide (workers.absent), so a same-named CLI elsewhere on PATH neither makes it present nor refuses the job.
# The entry falls through visibly instead of failing with exit 127 (docs/engines.md).
SKIP_REASONS = ("missing secret", "rate-limited", "endpoint down", "rejected token", "quota", "not installed", "bad_format")
WORK = "work"
AGENT_ERROR = "agent_error"

# Agent CLI output that means "skip this entry" (rate-limited): the failure lines claude documents for a plan limit and for
# a 429, quoted verbatim from code.claude.com/docs/en/errors. They are UNMEASURED live: no run of this repo has printed one
# yet (docs/MODELS.md says so). Each is anchored to a line start, and classify_failure matches it only against the LAST
# non-blank line of an agent that exited non-zero: claude prints its failure as its final line, so a quotation in a reply,
# a fenced block or a line followed by more output never matches. A bare "429" is not a limit text: an agent may print one
# from anything it read, and a test log is WORK whatever it says (classify_failure). The review job reads this list too,
# after its own structured provider-error check (structured_error: reviewjob._check_agent_error, buildjob.structured_skip).
# An agent failure without a match is AGENT_ERROR.
_LINE_START = re.MULTILINE
AGENT_SKIP_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # "You've hit your session limit · resets 3:45pm", also weekly, monthly spend and individual usage, with an optional
    # model family (Opus, Sonnet): one or two words between "your" and "limit".
    (re.compile(r"^You['’]ve hit your (?:[A-Za-z]+ ){0,2}limit\b", _LINE_START), "rate-limited"),
    (re.compile(r"^API Error: Request rejected \(429\)", _LINE_START), "rate-limited"),
    (re.compile(r"^API Error: Server is temporarily limiting requests", _LINE_START), "rate-limited"),
)


def _vendor(worker: str, model: str) -> str | None:
    if worker in WORKER_VENDOR:
        return WORKER_VENDOR[worker]
    lowered = model.lower()
    for marker, vendor in DERIVATIVE_MARKERS:
        if marker in lowered:
            return vendor
    head = model.split("/", 1)[0]
    if "/" in model and head in KNOWN_VENDORS:
        return head
    for prefix, vendor in MODEL_VENDOR_PREFIXES:
        if model.startswith(prefix):
            return vendor
    return None


@dataclass(frozen=True)
class Entry:
    worker: str
    door: str
    model: str
    effort: str | None = None

    @property
    def spec(self) -> str:
        return f"{self.worker}:{self.door}/{self.model}" + (f"@{self.effort}" if self.effort else "")

    @property
    def vendor(self) -> str | None:
        return _vendor(self.worker, self.model)


def parse_entry(spec: str) -> Entry:
    match = SPEC.fullmatch(spec)
    if match is None:
        raise ValueError(f"bad entry {spec!r}: want worker:door/model[@effort]")
    worker, door = match["worker"], match["door"]
    if worker not in WORKER_DOORS:
        raise ValueError(f"unknown worker {worker!r} in {spec!r}")
    if door not in WORKER_DOORS[worker]:
        raise ValueError(f"{worker} cannot use door {door!r} in {spec!r}")
    return Entry(worker, door, match["model"], match["effort"])


def clean_spec(text: object) -> str:
    """The spec of ``text`` re-emitted from ``parse_entry``, for text that is shown to people (a message, a comment).

    One grammar: whatever ``parse_entry`` accepts, models with ``/`` and ``:`` included, narrowed to characters
    that cannot forge markdown, a mention or a control sequence, and to model paths with no empty, ``.`` or ``..``
    segment (so no ``//``, no trailing ``/``). A string that fails either raises ValueError.
    """
    if not isinstance(text, str) or SPEC_SAFE.fullmatch(text) is None:
        raise ValueError("not a route spec that is safe to show")
    entry = parse_entry(text)
    if any(part in ("", ".", "..") for part in entry.model.split("/")):
        raise ValueError("not a route spec that is safe to show")
    return entry.spec


def valid_spec(text: object) -> bool:
    """True when ``clean_spec`` accepts ``text``: the check build's result.json and the preset load use."""
    try:
        clean_spec(text)
    except ValueError:
        return False
    return True


def chain(entries: Iterable[Entry]) -> list[Entry]:
    """Order a tier so the same model through another door comes before a different model.

    Models keep the place of their first entry, and doors keep their listed order within a model.
    """
    entries = list(entries)
    first: dict[str, int] = {}
    for entry in entries:
        first.setdefault(entry.model, len(first))
    return sorted(entries, key=lambda entry: first[entry.model])


@dataclass(frozen=True)
class Preset:
    name: str
    tiers: Mapping[str, tuple[Entry, ...]]  # listed order; call chain() to order them
    kaggle_model: str | None = None  # the preset's ``kaggle.model``: the model models-up serves
    measured: frozenset[str] = frozenset()  # the entry specs T0 measured; every other entry is unverified
    experimental: bool = False  # "experimental": true lets kaggle/render.py name an UNMEASURED catalog model (docs/MODELS.md section 7)


def parse_preset(data: object) -> Preset:
    if not isinstance(data, Mapping):
        raise ValueError("preset must be a JSON object")
    unknown = set(data) - PRESET_KEYS
    if unknown:
        raise ValueError(f"unknown preset keys: {sorted(unknown)}")
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("preset needs a non-empty name")
    raw_tiers = data.get("tiers")
    if not isinstance(raw_tiers, Mapping):
        raise ValueError("preset needs a tiers object")
    unknown_tiers = set(raw_tiers) - set(TIERS)
    if unknown_tiers:
        raise ValueError(f"unknown tiers: {sorted(unknown_tiers)}")
    missing = [tier for tier in REQUIRED_TIERS if tier not in raw_tiers]
    if missing:
        raise ValueError(f"missing tiers: {missing}")
    tiers = {}
    for tier, specs in raw_tiers.items():
        if not isinstance(specs, list) or not specs or not all(isinstance(s, str) for s in specs):
            raise ValueError(f"tier {tier!r} must be a non-empty list of entry strings")
        entries = tuple(parse_entry(s) for s in specs)
        for entry in entries:
            if not valid_spec(entry.spec):  # the one grammar a result and a report may echo: refuse it here, early
                raise ValueError(f"bad entry {entry.spec!r}: the model may use {SPEC_HELP} only")
        tiers[tier] = entries
    for entry in tiers.get("review", ()):  # F4: a measured reviewer whose provider error is read by no classifier is refused
        if entry.worker in MEASURED_WORKERS and entry.worker not in REVIEW_ERROR_WORKERS:
            raise ValueError(f"{entry.spec}: {entry.worker} is measured but has no provider-error classifier, so it cannot "
                             "review: reviewjob._check_agent_error reads only " + ", ".join(sorted(REVIEW_ERROR_WORKERS))
                             + ", and an unread provider error would be parsed as the verdict")
    kaggle_model = _kaggle_model(data.get("kaggle"), tiers)
    experimental = _experimental(data.get("experimental"), kaggle_model)
    return Preset(name, tiers, kaggle_model, _measured(data.get("measured"), tiers), experimental)


def _experimental(raw: object, kaggle_model: str | None) -> bool:
    """The ``experimental`` flag: absent or false, or true with a ``kaggle.model`` to name (the flag is for a Kaggle model)."""
    if raw is None or raw is False:
        return False
    if raw is not True:
        raise ValueError('experimental must be true or absent')
    if kaggle_model is None:
        raise ValueError('an experimental preset names its kaggle.model')
    return True


def _measured(raw: object, tiers: Mapping[str, tuple[Entry, ...]]) -> frozenset[str]:
    """The ``measured`` list: entry specs that appear in a tier, each once. Absent or empty: nothing is measured."""
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(s, str) for s in raw) or len(set(raw)) != len(raw):
        raise ValueError('measured must be a list of distinct entry strings, for example ["pi:kaggle/qwen3.6-35b-a3b"]')
    specs = {entry.spec for entries in tiers.values() for entry in entries}
    unknown = [spec for spec in raw if spec not in specs]
    if unknown:
        raise ValueError(f"measured names entries that are not in a tier: {unknown}")
    return frozenset(raw)


KAGGLE_MODEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")  # kaggle/render.py's MODEL_ID: it is what picks the catalog entry


def _kaggle_model(raw: object, tiers: Mapping[str, tuple[Entry, ...]]) -> str | None:
    """The ``kaggle.model`` of a preset: absent, or an object with one valid model id that every ``kaggle`` door entry
    serves (a different model in a chain would be asked of a session that does not run it)."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) != {"model"} or not isinstance(raw["model"], str) \
            or not KAGGLE_MODEL.fullmatch(raw["model"]):
        raise ValueError('kaggle must be {"model": "<catalog model id>"}')
    for entries in tiers.values():
        for entry in entries:
            if entry.door == "kaggle" and entry.model != raw["model"]:
                raise ValueError(f"{entry.spec} is not the preset's kaggle.model {raw['model']!r}")
    return raw["model"]


def load_preset(path: Path) -> Preset:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, Mapping) and "lines" in data:
        raise ValueError("a preset file has no custom lines: they belong in PIVOTAL_PRESET_JSON")
    return parse_preset(data)


def cross_vendor_problems(preset: Preset) -> list[str]:
    """Each build entry needs a review entry from a different vendor. Unknown vendors fail."""
    reviewers = preset.tiers["review"]
    problems = []
    for builder in preset.tiers["build"]:
        if builder.vendor is None:
            problems.append(f"{builder.spec}: vendor unknown, so no reviewer can be shown to differ")
        elif not any(r.vendor and r.vendor != builder.vendor for r in reviewers):
            problems.append(f"no review entry outside {builder.vendor} for {builder.spec}")
    return problems


def review_chain(preset: Preset, builder: Entry) -> list[Entry]:
    """The review tier in order, without any entry from the builder's vendor."""
    if builder.vendor is None:
        return []
    return [r for r in chain(preset.tiers["review"]) if r.vendor and r.vendor != builder.vendor]


def secret_names(entry: Entry) -> tuple[str, ...]:
    return DOOR_SECRETS[entry.door]


def model_arg(entry: Entry) -> str:
    """The --model value: pi/omp take door/model (measured: ``--model <provider/id>``), others take the model id."""
    return f"{entry.door}/{entry.model}" if entry.worker in ("pi", "omp") else entry.model


# claude's job flags, per tier, in front of -p (claude_tier_args; worker_argv adds them for claude and no other worker).
# The flags are from the pinned claude's --help (2.1.312, spikes-raw/claude/claude.help.txt). --add-dir gives claude the
# directory of its task file; whether it confines file access there is UNMEASURED. --tools names the built-in tools the
# call is given. No Bash, because a shell would run with the door secret in its environment, and the engine runs the
# check itself, without secrets; whether the call has any other tool is UNMEASURED. The build's acceptEdits is meant to
# let the build edit the working directories (the repo and the task directory); whether it confines edits there is
# UNMEASURED. The review is sent no edit tool. --setting-sources user: the help's words are user settings only; whether
# project or local settings are read, and whether a project hook runs under this setting, is UNMEASURED.
# --strict-mcp-config, with no --mcp-config, is the help's way to use no MCP server from any settings file; whether
# claude loads none is UNMEASURED. The review's prompt is passed inline, so it has no task directory and no --add-dir.
# The live behaviour is UNMEASURED until the L1 run (docs/engines.md). The prompt is the instruction's last argument,
# so every variadic flag comes before -p.
CLAUDE_TIER_TOOLS = {"build": "Read,Edit,Write,Grep,Glob", "review": "Read,Grep,Glob"}


def claude_tier_args(tier: str, task_dir: Path | str | None = None) -> list[str]:
    """The flags claude gets for one tier's call, before -p. The build's `task_dir` holds the task file and only that
    file; the review takes no task directory."""
    if tier not in CLAUDE_TIER_TOOLS:
        raise ValueError(f"no claude job flags for tier {tier!r}")
    if tier == "build":
        if task_dir is None:
            raise ValueError("the build tier needs its task directory")
        args = ["--add-dir", str(task_dir), "--permission-mode", "acceptEdits"]
    else:
        if task_dir is not None:
            raise ValueError("the review tier has no task directory: its prompt is passed inline")
        args = []
    return [*args, "--tools", CLAUDE_TIER_TOOLS[tier], "--setting-sources", "user", "--strict-mcp-config"]


def worker_argv(entry: Entry, prompt: str, *, tier: str | None = None, task_dir: Path | str | None = None) -> list[str]:
    """The CLI argv for one headless call: the worker's declared template (HEADLESS) with its model and prompt filled.

    The probe and the factory must run the same command shape; both call this. Effort is not sent: no effort flag is
    declared for these CLIs (docs/engines.md). With a `tier` (the build or review job), claude's job flags for that tier
    go in front of the template; every other worker's argv is the same with or without a tier.
    """
    fill = {"{model}": model_arg(entry), "{prompt}": prompt}
    if tier is not None and task_dir is None:
        raise ValueError("a tier needs the task directory")
    job = claude_tier_args(tier, task_dir) if tier is not None and entry.worker == "claude" else []
    return [entry.worker, *job, *(fill.get(item, item) for item in HEADLESS[entry.worker])]


Probe = Callable[[Entry], str | None]


def make_probe(
    env: Mapping[str, str],
    *,
    down: frozenset[str] = frozenset(),
    limited: frozenset[str] = frozenset(),
    rejected: frozenset[str] = frozenset(),
    malformed: frozenset[str] = frozenset(),
    quota: bool = False,
    absent: frozenset[str] = frozenset(),
) -> Probe:
    """Return the skip reason for an entry, or None when it can run.

    The secret is checked first. ``quota`` is a refused Kaggle push for this run (models-up): every
    ``kaggle`` entry is then skipped as ``quota`` and never probed, and no other door is affected. ``absent`` holds the
    workers whose CLI the job cannot run (``not installed``). The sets hold specs that failed earlier in this run;
    ``malformed`` holds those whose reply the review format rules refused (``bad_format``).
    """

    def probe(entry: Entry) -> str | None:
        if not any(env.get(name) for name in secret_names(entry)):
            return "missing secret"
        if quota and entry.door == "kaggle":
            return "quota"
        if entry.worker in absent:
            return "not installed"
        if entry.spec in down:
            return "endpoint down"
        if entry.spec in limited:
            return "rate-limited"
        if entry.spec in rejected:
            return "rejected token"
        if entry.spec in malformed:
            return "bad_format"
        return None

    return probe


@dataclass(frozen=True)
class FellBack:
    """One skipped entry. A result file or verdict carries it as the dict ``as_dict`` makes (checked by ``check_fell_back``);
    ``text`` is the one line a person reads, and every printed or commented fall-through is that line."""

    source: str
    target: str  # the next entry tried, or "no_route"
    reason: str

    @classmethod
    def from_dict(cls, item: Mapping[str, str]) -> "FellBack":
        return cls(item["from"], item["to"], item["reason"])

    def as_dict(self) -> dict[str, str]:
        return {"from": self.source, "to": self.target, "reason": self.reason}

    @property
    def text(self) -> str:
        return f"fell_back: {self.source} → {self.target} ({self.reason})"


def check_fell_back(data: object, limit: int) -> tuple[FellBack, ...]:
    """The fall-through items of a result file or verdict: a list of at most ``limit`` dicts, each with exactly the keys
    from, to and reason, a route spec (``to`` may also be ``no_route``) and a reason from SKIP_REASONS. ValueError otherwise."""
    if not isinstance(data, list) or len(data) > limit:
        raise ValueError("fell_back must be a short list")
    items = []
    for item in data:
        if not isinstance(item, dict) or set(item) != {"from", "to", "reason"}:
            raise ValueError("a fell_back item has exactly from, to and reason")
        source, target, reason = item["from"], item["to"], item["reason"]
        if not valid_spec(source) or not (target == "no_route" or valid_spec(target)) or reason not in SKIP_REASONS:
            raise ValueError("a fell_back item names a route spec, a target and a skip reason")
        items.append(FellBack(source, target, reason))
    return tuple(items)


@dataclass(frozen=True)
class Route:
    status: str  # "ok", "red" or "no_route"
    entry: Entry | None
    fell_back: tuple[FellBack, ...] = ()
    reason: str = ""

    @property
    def outcome(self) -> str:
        if self.status == "ok":
            return f"ok: {self.entry.spec}"
        if self.status == "red":
            return f"red: {self.reason}"
        return "failed: no_route"


def route(entries: Iterable[Entry], probe: Probe, *, strict_first: bool = False) -> Route:
    """Walk an ordered chain and stop at the first entry that can run (F5).

    With strict_first, a first entry with no secret makes the run red instead of falling back:
    a preset that names a key it doesn't have is misconfigured, and must not degrade quietly.
    """
    skipped: list[tuple[Entry, str]] = []
    for index, entry in enumerate(entries):
        reason = probe(entry)
        if reason is None:
            return Route("ok", entry, _fell_back(skipped, entry.spec))
        if strict_first and index == 0 and reason == "missing secret":
            names = " or ".join(secret_names(entry))
            return Route("red", None, reason=f"first entry {entry.spec} has no secret: set {names}")
        skipped.append((entry, reason))
    return Route("no_route", None, _fell_back(skipped, None), "no entry in the chain could run")


def _fell_back(skipped: list[tuple[Entry, str]], final: str | None) -> tuple[FellBack, ...]:
    targets = [entry.spec for entry, _ in skipped[1:]] + [final or "no_route"]
    return tuple(FellBack(entry.spec, target, reason) for (entry, reason), target in zip(skipped, targets))


def last_line(text: str) -> str:
    """The final non-blank line of ``text`` as printed (no stripping), or "" when there is none."""
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def classify_failure(
    source: str,
    text: str,
    patterns: tuple[tuple[re.Pattern[str], str], ...] = AGENT_SKIP_PATTERNS,
    *,
    exit_ok: bool = False,
) -> str:
    """Classify a failure from its own log.

    source "gate": the check's log is the work under test, so any failure in it is WORK, whatever
    the text says. A 429 in a test fixture is a test, not a rate limit.
    source "agent": a skip reason only when the agent exited non-zero (``exit_ok`` False) and its final non-blank
    line is a known skip text. A limit line anywhere else, in a fenced block or in a reply that exits 0 is AGENT_ERROR,
    a work failure that does not fall through. Anything else is AGENT_ERROR too.
    """
    if source == "gate":
        return WORK
    if source != "agent":
        raise ValueError(f"unknown failure source {source!r}")
    if exit_ok:
        return AGENT_ERROR
    final = last_line(text)
    for pattern, reason in patterns:
        if pattern.search(final):
            return reason
    return AGENT_ERROR


_STATUS = re.compile(r"\b([45]\d{2})\b")


def _text(value: object) -> bytes:
    """A JSON string field as UTF-8 for a shown message; anything else (a missing or non-string field) is no text."""
    return value.encode("utf-8", errors="replace") if isinstance(value, str) else b""


def structured_error(worker: str, raw: bytes) -> tuple[str, bytes]:
    """The provider error a finished agent's JSON log reports, read from its structure, never from its text.

    ``raw`` is the whole stdout log. For pi and omp (``--mode json``) it is the JSONL stream: the last assistant
    message_end decides, and a stopReason of ``error`` is the error, its errorMessage the message. For claude it is one
    JSON document and ``is_error`` decides, its ``result`` the message. Returns ``(error, message)``: error is
    ``agent_error:CODE`` (CODE the first 4xx or 5xx status in the message) or ``agent_error`` when there is none, and
    message is the text as UTF-8. ``("", b"")`` when the log reports no error, or is not the worker's JSON: a line that
    is not JSON makes the whole stream no error, so text is never read as one. Other workers have no structured error.
    Both the review tier (reviewjob._check_agent_error) and the build tier (buildjob.provider_error) read it through here.
    """
    if worker in ("pi", "omp"):
        last_stop_reason: str | None = None
        last_error_message: object = None
        for line in raw.split(b"\n"):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, RecursionError):  # a line nested too deep to parse reads as no error, as the old reader did
                return "", b""
            if not isinstance(obj, dict) or obj.get("type") != "message_end":
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue
            last_stop_reason = msg.get("stopReason")
            last_error_message = msg.get("errorMessage")
        if last_stop_reason != "error":
            return "", b""
        message = _text(last_error_message)
        match = _STATUS.search(message.decode("utf-8", errors="replace"))
        return (f"agent_error:{match.group(1)}" if match else "agent_error"), message
    if worker == "claude":
        try:
            obj = json.loads(raw)
        except (ValueError, RecursionError):  # a line nested too deep to parse reads as no error, as the old reader did
            return "", b""
        if isinstance(obj, dict) and obj.get("is_error"):
            return "agent_error", _text(obj.get("result"))
    return "", b""


def main(argv: list[str], env: Mapping[str, str]) -> int:
    """Route one tier and print each fallback, then the outcome. Exit 0 only when a route is ok.

    With --check, print each build entry that lacks a cross-vendor reviewer, and exit 0 only when
    there are none. With --gate-log, classify a test log instead and print the result. Only secret
    names are printed, never their values.
    """
    parser = argparse.ArgumentParser(prog="python3 -m engine.route")
    parser.add_argument(
        "preset", nargs="?", type=Path, help="preset JSON file (default: $PIVOTAL_PRESET_JSON)"
    )
    parser.add_argument("--tier", default="build", choices=TIERS)
    parser.add_argument("--builder", help="with --tier review: the build entry whose vendor is excluded")
    parser.add_argument("--check", action="store_true", help="check the cross-vendor rule and exit")
    parser.add_argument("--gate-log", type=Path, metavar="LOG", help="classify a test log: prints work")
    args = parser.parse_args(argv)
    if args.gate_log is not None:
        try:
            text = args.gate_log.read_text(encoding="utf-8")
        except (OSError, ValueError) as error:
            print(f"failed: bad log: {error}")
            return 1
        print(classify_failure("gate", text))
        return 0
    try:
        if args.preset is not None:
            preset = load_preset(args.preset)
        elif env.get("PIVOTAL_PRESET_JSON"):
            preset = parse_preset(json.loads(env["PIVOTAL_PRESET_JSON"]))
        else:
            print("failed: no preset: pass a file or set PIVOTAL_PRESET_JSON")
            return 1
    except (OSError, ValueError) as error:
        print(f"failed: bad preset: {error}")
        return 1
    if args.check:
        problems = cross_vendor_problems(preset)
        for problem in problems:
            print(f"failed: {problem}")
        if not problems:
            print("ok: every build entry has a review entry from another vendor")
        return 1 if problems else 0
    if args.builder is not None and args.tier != "review":
        print("failed: --builder only applies to --tier review")
        return 1
    entries = preset.tiers.get(args.tier)
    if entries is None:
        print(f"failed: preset {preset.name} has no {args.tier} tier")
        return 1
    ordered = chain(entries)
    if args.builder is not None:
        try:
            builder = parse_entry(args.builder)
        except ValueError as error:
            print(f"failed: bad builder: {error}")
            return 1
        if builder.vendor is None:
            print(f"failed: builder vendor unknown, so no review can be shown to differ: {builder.spec}")
            return 1
        ordered = review_chain(preset, builder)
    result = route(ordered, make_probe(env), strict_first=args.tier == "build")
    for fell in result.fell_back:
        print(fell.text)
    print(result.outcome)
    return 0 if result.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
