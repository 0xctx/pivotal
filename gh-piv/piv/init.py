"""piv init: set one repo up for Pivotal (F2b, F3b).

Input is checked, and the release, the caller file and the variables are read, before the first
write, so a refusal writes nothing. Then the config goes in (variables, secrets, labels, topic, the
Actions setting), and the caller file goes last: no run can start before its config exists. Each
step is idempotent, so a re-run finishes what a failed one left.

A secret's value comes from the environment, goes to gh on stdin, and never reaches an argument, an
output line or an error. A secret that is absent or blank is skipped and named. A personal secret (PERSONAL_SECRETS) on a
repo whose owner is neither you nor a --mine owner is skipped and named too, unless --allow-personal-keys. The Kaggle
endpoint pair (ENDPOINT_SECRETS) is skipped the same way, unless --allow-shared-kaggle. A repo marked for a Kaggle account
(PIVOTAL_KAGGLE_ACCOUNT) keeps its Kaggle names, every account slot's (MARKED_SECRETS): init writes none of them, whatever the
environment holds. The second and third account slots' secrets are optional: init does not name them as missing. ``piv doctor`` (doctor.py) is where a missing one is reported as a problem; init does not run it.
"""

import base64
import difflib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .gh import ANSWER_NEXT_STEP, Gh, GhFailed, PivError

# The engine repo's name. piv init's --engine can point at a fork; every reference to the engine is built from
# the name at call time, never from a literal (the layout names the engine repo you/pivotal).
ENGINE_REPO = "0xctx/pivotal"
LEGACY_ENGINE = "you/pivotal"
CALLER_PATH = "templates/caller.yml"
WORKFLOW_PATH = ".github/workflows/pivotal.yml"
# The caller template's engine placeholder (templates/caller.yml). piv init replaces it with the engine name.
ENGINE_PLACEHOLDER = "__PIVOTAL_ENGINE__"
# The template's pin (templates/caller.yml). piv init replaces every occurrence with the release SHA.
PIN_PLACEHOLDER = "0" * 40
# The template's workflow_run filter (templates/caller.yml). piv init replaces it with the repo's workflow names, quoted.
CI_PLACEHOLDER = "__PIVOTAL_CI_WORKFLOWS__"
CI_NAME_MAX = 200  # the longest workflow name the caller's filter takes
# The template's whole red-main trigger: the workflow_run key, its filter line and its types line (templates/caller.yml).
# With no names it is removed, so the caller has no workflow_run at all. Its one line must be there exactly once.
RED_MAIN_BLOCK = re.compile(
    rf"^  workflow_run:[^\n]*\n    workflows: \[{re.escape(CI_PLACEHOLDER)}\][^\n]*\n    types: \[completed\]\n", re.MULTILINE
)
# An empty workflows list in a caller piv writes. GitHub refuses it (the file is rejected, and no job runs).
EMPTY_WORKFLOWS = re.compile(r"^\s*workflows:\s*\[\s*\]", re.MULTILINE)
TOPIC = "pivotal"
# Every variable name Pivotal uses, defined once: init's writer and VARIABLES both take them from here.
VAR_CHECK = "PIVOTAL_CHECK"
VAR_SETUP = "PIVOTAL_SETUP"
VAR_PRESET = "PIVOTAL_PRESET"
VAR_PRESET_JSON = "PIVOTAL_PRESET_JSON"  # a repo's own preset (and its custom lines); engine/plan.py load_preset
VAR_LEVEL = "PIVOTAL_LEVEL"
# The Kaggle account whose endpoint pair a repo holds: the account's name, never a key or a username. Unset means the default
# account. piv kaggle setup and rotate write it and read it (serve.py).
KAGGLE_ACCOUNT_VARIABLE = "PIVOTAL_KAGGLE_ACCOUNT"
# The shape of a Kaggle account name and of an account mark. piv kaggle (serve.py) checks both with it, and init prints a mark
# only when it matches.
KAGGLE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# A Kaggle API token starts with this. kaggle reads it only as KAGGLE_API_TOKEN, so it is never an account name or a mark.
API_TOKEN_PREFIX = "KGAT_"
# The value of "Actions can open pull requests" that init replaced ("false"), so piv remove can put it back.
VAR_PRIOR_APPROVE = "PIVOTAL_PRIOR_CAN_APPROVE_PRS"
# The level a repo had before `piv stop --all` set it to watch, so `piv resume` can put it back (control.py). It exists only
# between a stop and a resume, and piv remove deletes it.
VAR_PRIOR_LEVEL = "PIVOTAL_PRIOR_LEVEL"
UNTRUSTED_PRESET = "PIVOTAL_UNTRUSTED_PRESET"  # read by the caller's factory-untrusted job; init does not set it yet
# Every variable Pivotal uses. init writes the first five and VAR_PRIOR_APPROVE; piv remove deletes any of them that are set.
VARIABLES = (
    VAR_CHECK,
    VAR_SETUP,
    VAR_PRESET,
    VAR_LEVEL,
    VAR_PRIOR_APPROVE,
    VAR_PRIOR_LEVEL,
    UNTRUSTED_PRESET,
    VAR_PRESET_JSON,
    KAGGLE_ACCOUNT_VARIABLE,
    "PIVOTAL_RUNNER",
    "PIVOTAL_RUNNER_PUBLIC",
)
LEVELS = ("watch", "ask", "prepare", "land")
DEFAULT_LEVEL = "prepare"  # the default level
_BLANK_COMMENT = re.compile(r"(^|[ \t\n\v\f\r;&])#.*$", re.MULTILINE)
_BLANK_SEPARATORS = re.compile(r"[ \t\n\v\f\r;&:]")


def check_present(text: str) -> bool:
    """Whether PIVOTAL_CHECK runs a command: engine/job.py ``check_present``, which is engine/run.sh's ``_blank_check`` negated.
    piv cannot import the engine, so this is a copy and test/test_levels.py holds it to both."""
    return bool(_BLANK_SEPARATORS.sub("", _BLANK_COMMENT.sub("", text)))
CHANGES_SHOWN = 10  # lines of a differing caller that a refusal names

# The Kaggle endpoint's two secrets. KAGGLE_KEY here is the endpoint's key, not the account's KAGGLE_KEY below.
KAGGLE_URL = "PIVOTAL_KAGGLE_URL"
KAGGLE_KEY = "PIVOTAL_KAGGLE_KEY"
RUNNER_VARIABLE = "PIVOTAL_RUNNER"  # a repo variable: "self-hosted" runs the factory on your own machine

# The Kaggle account slots. A repo holds up to MAX_ACCOUNTS accounts, in the order its PIVOTAL_KAGGLE_ACCOUNT lists them, and
# slot n keeps the four names below with SLOT_SUFFIXES[n]. Slot 1 has no suffix, so a repo with one account, or none, has the
# names it always had. GitHub reads a secret only by a name a workflow writes down, which is why the slots are fixed names.
MAX_ACCOUNTS = 3
SLOT_SUFFIXES = ("", "_2", "_3")


def slot_secrets(suffix: str) -> tuple[str, str, str, str]:
    """The four names of one account slot: the account's login and key (personal), and the endpoint pair it serves."""
    return (f"KAGGLE_USERNAME{suffix}", f"KAGGLE_KEY{suffix}", f"{KAGGLE_URL}{suffix}", f"{KAGGLE_KEY}{suffix}")


# Slots 2 and 3. They are optional: a repo with one account has none of them, and init and piv var do not name them as missing.
OPTIONAL_SLOT_SECRETS = tuple(name for suffix in SLOT_SUFFIXES[1:] for name in slot_secrets(suffix))

# The door table, read as data from engine/doors.json: the file route.py reads, so the engine and piv cannot disagree. piv
# cannot import the engine. A checkout has the file beside gh-piv/ (engine/doors.json); the gh-piv release tree ships it as
# piv/doors.json (tools/release.py). The first one found is read; with neither, piv refuses to start (fail closed).
DOORS_CANDIDATES = (Path(__file__).resolve().parents[2] / "engine" / "doors.json", Path(__file__).resolve().parent / "doors.json")
KAGGLE_DOOR = "kaggle"  # the door whose secret is the Kaggle endpoint key, named apart from the model keys below
# The rules engine/route.py's load_doors checks, copied because piv cannot import the engine (test/door_cases.py holds both to the same files).
DOOR_NAME = re.compile(r"[a-z]+")
WORKER_NAME = re.compile(r"[a-z]+(?:-[a-z]+)*")
SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
DOOR_KEYS = frozenset({"secrets", "what", "page", "data_use"})


def read_doors(candidates: Sequence[Path] = DOORS_CANDIDATES) -> dict:
    """The door table: the first candidate that exists, read and checked. The checks are route.load_doors's (the same
    refusals, for the same malformed files), and one more: a table with no kaggle door, which init's Kaggle names need.
    A refusal is a ValueError that names the file; no candidate at all is a FileNotFoundError."""
    for path in candidates:
        if path.is_file():
            return _checked_doors(path)
    raise FileNotFoundError("engine/doors.json is not beside piv (run piv from a checkout, or from the gh-piv release tree)")


def _checked_doors(path: Path) -> dict:
    def refuse(problem: str) -> ValueError:
        return ValueError(f"{path}: {problem}")

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise refuse(f"not readable JSON ({error})") from error
    if not isinstance(data, dict) or set(data) != {"doors", "workers"}:
        raise refuse("needs an object with exactly doors and workers")
    doors, workers = data["doors"], data["workers"]
    if not isinstance(doors, dict) or not doors or not isinstance(workers, dict) or not workers:
        raise refuse("needs a non-empty doors object and a non-empty workers object")
    if KAGGLE_DOOR not in doors:
        raise refuse(f"needs a {KAGGLE_DOOR!r} door, whose secret is the Kaggle endpoint key")
    seen: set[str] = set()
    for door, entry in doors.items():
        if not DOOR_NAME.fullmatch(door) or not isinstance(entry, dict) or "secrets" not in entry or not set(entry) <= DOOR_KEYS:
            raise refuse(f"door {door!r} must be a lower-case name with secrets and only {sorted(DOOR_KEYS)}")
        names = entry["secrets"]
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names):
            raise refuse(f"door {door!r} needs a non-empty list of distinct secret names")
        for name in names:
            if not SECRET_NAME.fullmatch(name) or name in seen:
                raise refuse(f"door {door!r}: secret {name!r} must be an upper-case name that no other door names")
            seen.add(name)
        if ("what" in entry) != ("page" in entry):
            raise refuse(f"door {door!r}: what and page go together")
        for key in ("what", "page", "data_use"):
            if key in entry and (not isinstance(entry[key], str) or not entry[key]):
                raise refuse(f"door {door!r}: {key} must be a non-empty string")
    for worker, names in workers.items():
        if not WORKER_NAME.fullmatch(worker) or not isinstance(names, list) or not names \
                or not all(isinstance(n, str) for n in names) or len(set(names)) != len(names):
            raise refuse(f"worker {worker!r} needs a name and a non-empty list of distinct doors")
        unknown = [name for name in names if name not in doors]
        if unknown:
            raise refuse(f"worker {worker!r} names doors that are not in doors: {unknown}")
    return data


DOORS = read_doors()
DOOR_SECRETS = {door: tuple(entry["secrets"]) for door, entry in DOORS["doors"].items()}
WORKER_DOORS = {worker: tuple(names) for worker, names in DOORS["workers"].items()}
# The free-tier providers a door's data-use note names, in the table's order (the PRESET_DATA_USE mirror names one of them).
DATA_USE_PROVIDERS = tuple(dict.fromkeys(entry["data_use"] for entry in DOORS["doors"].values() if "data_use" in entry))
# What each key the prompt asks for is for, and its sign-up page: name to (what it is for, page). A door with a page is asked for.
KEY_HELP = {name: (entry["what"], entry["page"]) for entry in DOORS["doors"].values() if "page" in entry for name in entry["secrets"]}
# The model keys, in the table's order: every door's secrets but the Kaggle door's, which the endpoint pair below names.
MODEL_SECRETS = tuple(name for door, names in DOOR_SECRETS.items() if door != KAGGLE_DOOR for name in names)

# Every secret Pivotal uses, in the caller's order (the table's door order, then the Kaggle names). The test binds this to the caller.
SECRETS = (
    *MODEL_SECRETS,
    KAGGLE_URL,
    *DOOR_SECRETS[KAGGLE_DOOR],
    "KAGGLE_USERNAME",
    "KAGGLE_KEY",
    *OPTIONAL_SLOT_SECRETS,
)
# The secrets that are yours, not the repo's: your subscription token and your Kaggle account. A repo runs on its owner's
# keys, so init sets these only on a repo you own (or an owner you name with --mine). doctor.py reads this same list.
PERSONAL_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "KAGGLE_KEY", "KAGGLE_USERNAME")
# A Kaggle account's login and key in slots 2 and 3: personal, held to the rule above with PERSONAL_SECRETS.
PERSONAL_SLOT_SECRETS = tuple(name for name in OPTIONAL_SLOT_SECRETS if name.startswith(("KAGGLE_USERNAME", "KAGGLE_KEY")))
PERSONAL_ALL = PERSONAL_SECRETS + PERSONAL_SLOT_SECRETS
# The Kaggle endpoint pair: the one key a repo uses to reach your Kaggle serve. It is set only on a repo you own (or --mine),
# unless --allow-shared-kaggle, because Kaggle's terms are personal, non-commercial use. piv kaggle uses the same rule.
ENDPOINT_SECRETS = (KAGGLE_URL, KAGGLE_KEY) + tuple(name for name in OPTIONAL_SLOT_SECRETS if name.startswith("PIVOTAL_"))
# The names a repo marked for a Kaggle account keeps: every slot's login and endpoint pair. init writes none of them to such a
# repo, since the environment may hold another account's values (piv kaggle setup and rotate --account set them).
MARKED_SECRETS = slot_secrets("") + OPTIONAL_SLOT_SECRETS
KAGGLE_TERMS = 'Kaggle\'s terms are personal, non-commercial use: "commercial apps and client repos use API keys, not Kaggle"'

# The labels init writes: name, colour (hex, no '#'), description.
LABELS = (
    ("pivotal", "5319e7", "A labelled issue starts a Pivotal run"),
    ("pivotal:building", "fbca04", "A Pivotal run is building this issue"),
    ("pivotal:ready", "0e8a16", "A Pivotal change is ready for you to land"),
    ("pivotal:landed", "1d76db", "A Pivotal change has landed"),
    ("pivotal:blocked", "b60205", "A Pivotal run is blocked and needs you"),
    # The trigger labels for the build lines. engine/trust.py reads these as triggers.
    ("pivotal:build", "0075ca", "A Pivotal run on the build line"),
    ("pivotal:incident", "d93f0b", "A Pivotal run on the incident line"),
    ("pivotal:docs", "bfdadc", "A Pivotal run on the docs line"),
)
# The build lines, each with its trigger label in LABELS. piv do takes its --line from here.
LINES = ("build", "incident", "docs")

OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
PRESET = re.compile(r"[a-z][a-z0-9-]{0,39}")
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
SHA = re.compile(r"[0-9a-f]{40}")
# The caller's workflow_run filter, read back by caller_workflows. A name is one YAML scalar: double-quoted (backslash and
# quote escaped), single-quoted or bare. A comment starts at a # outside a name, after white space.
_NAME = r"\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\s,\[\]{}\"'#][^,\[\]{}#]*[^\s,\[\]{}#]|[^\s,\[\]{}\"'#]"
_TAIL = r"(?:\s+#.*)?\s*"
_WORKFLOW_RUN = re.compile(rf"\s*workflow_run:{_TAIL}")
_WORKFLOWS_LINE = re.compile(r"\s*workflows:")
_WORKFLOWS_KEY = re.compile(rf"\s*workflows:{_TAIL}")
_FLOW_LIST = re.compile(rf"\s*workflows:\s*\[\s*((?:{_NAME})(?:\s*,\s*(?:{_NAME}))*)?\s*\]{_TAIL}")
_FLOW_NAME = re.compile(rf"(?:^|,)\s*({_NAME})\s*(?=,|$)")
_BLOCK_ITEM = re.compile(rf"\s*-\s+({_NAME}){_TAIL}")
_OTHER_KEY = re.compile(r"\s*[A-Za-z_][\w-]*:(?:\s.*)?")
_ESCAPED = re.compile(r"\\(.)")


def pivotal_reference(engine: str) -> re.Pattern[str]:
    """Every mention of the engine repo, built from the name at call time (not a module literal)."""
    return re.compile(rf"(?<![\w.-]){re.escape(engine)}(?![\w.-])")


def pinned_reference(engine: str) -> re.Pattern[str]:
    """A pin of the engine: a ``uses:`` path of it at its ref, or its checkout's ``ref:`` after ``repository:``."""
    return re.compile(
        rf"(?<![\w.-]){re.escape(engine)}/[^\s@\"']+@([^\s\"']+)"
        rf"|repository:\s*{re.escape(engine)}\s+ref:\s*\"([^\"]*)\""
    )


# Every engine-shaped pin in a caller, whatever the repo. init's own check uses it to fail closed on a leftover
# literal or a second engine; the other readers derive the engine name from the same shapes.
ANY_USES = re.compile(
    r"^\s*(?:-\s+)?uses:\s*[\"']?([^/\s@\"']+/[^/\s@\"']+)/[^\s@\"']+@([^\s\"']+)", re.MULTILINE
)
ANY_CHECKOUT = re.compile(r"repository:\s*([^/\s\"']+/[^/\s\"']+)\s+ref:\s*[\"']([^\"]*)[\"']")
# The caller's engine_repo input (templates/caller.yml): the engine name, not a SHA. It is a mention that is pinned
# to the engine, so init counts it with the uses/checkout pins rather than calling it unpinned.
ENGINE_REPO_LINE = re.compile(r'^\s*engine_repo:\s*[\"\']?([^\"\'\s#]*)[\"\']?\s*$', re.MULTILINE)
# The engine_sha input the caller passes factory.yml: the same release SHA as the `uses:` pins.
ENGINE_SHA_LINE = re.compile(r"^\s*engine_sha:\s*\"?([^\s\"#]*)\"?\s*$", re.MULTILINE)


def valid_repo(repo: str) -> bool:
    """True for OWNER/NAME in GitHub's shape. Only the shape is checked; a repo that does not exist fails at gh."""
    owner, _, name = repo.partition("/")
    return bool(OWNER.fullmatch(owner) and NAME.fullmatch(name) and name not in (".", ".."))


@dataclass(frozen=True)
class Request:
    repo: str
    check: str
    setup: str | None
    preset: str | None
    level: str | None  # None: keep the repo's level, or the default when it has none
    release: str | None
    update: bool  # replace a caller file that differs from the one this release writes
    engine: str = ENGINE_REPO  # the engine repo the caller pins (a fork, or the default)
    mine: tuple[str, ...] = ()  # owners you also own, such as an organization you run: their repos keep your personal keys
    allow_personal: bool = False  # set the personal keys even on a repo you do not own
    allow_shared: bool = False  # set the Kaggle endpoint pair even on a repo you do not own (--allow-shared-kaggle)
    no_ci: bool = False  # write no workflow name: the red-main trigger is off for the repo


@dataclass(frozen=True)
class VariableWrite:
    name: str
    value: str
    was: str | None  # None when the variable is unset


@dataclass(frozen=True)
class CallerWrite:
    text: str
    sha: str
    blob: str | None  # the file's blob sha, when it exists and must be replaced
    state: str  # "created", "updated" or "current"


def gh_environment(env: Mapping[str, str]) -> dict[str, str]:
    """The environment gh runs in: every Pivotal secret removed, so only ``secret set`` ever sees one."""
    return {key: value for key, value in env.items() if key not in SECRETS}


# The preset with no --preset: the measured free one (docs/engines.md). free-api is the default only once one of its rows is
# MEASURED, and none is (its L0 live run was red), so free-kaggle is. test/test_piv.py derives the same rule from the docs.
DEFAULT_PRESET = "free-kaggle"

# DATA_USE_PROVIDERS (above, from engine/doors.json) names the providers whose free tier may train on the prompts it answers
# or let human reviewers read them (docs/engines.md "Data use"): a free Gemini key (google) or an OpenRouter `:free` model
# (openrouter). Groq has no data_use in the table on purpose: its data use is UNCONFIRMED, and no claim is made the sources do not support.

# The experimental presets (presets/*.json "experimental": true) and the one Kaggle model each names. Such a preset may name an
# UNMEASURED catalog model (kaggle/render.py experimental_spec). init prints UNMEASURED for each; a mirror, as PRESET_UNMEASURED is:
# test/test_presets.py holds it to the engine's own reading of each preset.
EXPERIMENTAL_PRESETS = {
    "experimental-laguna": "laguna-xs-2.1-q4km",
    "experimental-gemma": "gemma-4-26b-a4b-ud-iq4-xs",
    "experimental-bonsai": "bonsai-2-27b",
    "experimental-mellum": "mellum-2.1-12b-a2.5b-thinking-q4km",
    "experimental-lfm": "lfm2.5-24b-a2b-q4-0",
    "experimental-qwen": "qwen3.8-27b-ud-iq4-xs",
}


# The data-use provider each shipped preset reaches (presets/*.json), so init can warn on a private repo without reading
# the engine's preset files at the release. piv cannot import the engine; this mirror is small, and a preset not listed
# here gets no note, so every shipped preset that reaches a free training tier must appear here.
PRESET_DATA_USE = {
    "free-kaggle": "Google",   # reviews run the Gemini free tier (omp:google/gemini-*) and an OpenRouter fallback
    "free-api": "Google",      # the build runs the Gemini free tier (pi:google/gemini-*); the review is Groq, which is UNCONFIRMED
    "one-key": "OpenRouter",   # build and review both run through OpenRouter
    "claude-sub": "Google",    # reviews run the Gemini free tier (omp:google/gemini-*)
    "kaggle-haiku": "Google",  # reviews are free-kaggle's: the Gemini free tier (omp:google/gemini-*) and an OpenRouter fallback
    "recommended": "Google",   # the Gemini build (pi:google/gemini-*) is the second build entry; the reviews include omp:google/gemini-*
    **{name: "Google" for name in EXPERIMENTAL_PRESETS},  # reviews are free-kaggle's, as kaggle-haiku's are
}

# The secrets each shipped preset reaches through its tier entries (engine/route.py secret_names). A mirror, as PRESET_DATA_USE
# is: test/test_presets.py holds each one to the engine's own reading of the preset. init asks only for the keys KEY_HELP has
# a sign-up page for, and names the others with the one line that says what to do.
# These two stay mirrors because the gh-piv release tree ships no presets/ (tools/release.py archives HEAD:gh-piv), so init
# cannot derive them from the presets without a packaging decision: ship presets/ with gh-piv, then derive them through
# engine/doors.json. Until then the door table above is read from the file and these two are the only preset copies here.
PRESET_KEYS = {
    "free-kaggle": ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", KAGGLE_KEY),
    "free-api": ("GEMINI_API_KEY", "GROQ_API_KEY"),
    "one-key": ("OPENROUTER_API_KEY",),
    "claude-sub": ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "GEMINI_API_KEY", "OPENROUTER_API_KEY"),
    "kaggle-haiku": ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", KAGGLE_KEY, "ANTHROPIC_API_KEY",
                     "CLAUDE_CODE_OAUTH_TOKEN"),
    "recommended": ("GROQ_API_KEY", "GEMINI_API_KEY", KAGGLE_KEY),
    **{name: ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", KAGGLE_KEY) for name in EXPERIMENTAL_PRESETS},
}
# The entries each shipped preset does not mark measured (presets/*.json "measured"; docs/engines.md "Live record"). init prints one
# "unmeasured entry" line for each, so the owner knows which entries are unproven. A mirror, as PRESET_DATA_USE is:
# test/test_presets.py holds each one to the engine's own reading of the preset.
PRESET_UNMEASURED = {
    "free-kaggle": ("omp:openrouter/google/gemini-3-flash-preview",),
    "kaggle-haiku": ("claude:anthropic/haiku", "omp:openrouter/google/gemini-3-flash-preview"),
    "claude-sub": ("claude:anthropic/sonnet", "claude:anthropic/opus", "omp:openrouter/google/gemini-3-flash-preview"),
    "free-api": ("pi:google/gemini-3.6-flash", "omp:groq/openai/gpt-oss-120b"),
    "one-key": ("omp:openrouter/deepseek/deepseek-v4-flash", "omp:openrouter/google/gemini-3-flash-preview"),
    "recommended": ("pi:google/gemini-3.6-flash",),
    **{name: (f"pi:kaggle/{model}", "omp:openrouter/google/gemini-3-flash-preview") for name, model in EXPERIMENTAL_PRESETS.items()},
}
def unmeasured_line(spec: str) -> str:
    """The line init and doctor print for a preset entry its measured list does not mark."""
    return f"unmeasured entry: {spec} is not in the preset's measured list (docs/engines.md)"


def experimental_line(model: str) -> str:
    """The line init, doctor and models-up print for an experimental preset: its Kaggle model is UNMEASURED."""
    return f"UNMEASURED: this preset is experimental and serves {model}, which no probe has measured (docs/MODELS.md, section 7)"


# KEY_HELP (above, from engine/doors.json) is what the prompt prints one line per key: a key without a page is never asked for.
KEY_PROMPT_INTRO = (
    "piv init asks for each key its preset needs that is not in your environment. Each is hidden as you type and goes to "
    "gh on stdin only; press Enter to skip one. To set keys by hand instead, see docs/QUICKSTART.md, "
    "\"Without `piv init`, in the browser\"."
)


def request(
    repo: str,
    *,
    check: str | None,
    setup: str | None = None,
    preset: str | None = None,
    level: str | None = None,
    release: str | None = None,
    update: bool = False,
    engine: str | None = None,
    mine: Sequence[str] = (),
    allow_personal: bool = False,
    allow_shared: bool = False,
    no_ci: bool = False,
) -> Request:
    """The checked request. Every refusal is a usage error (exit 2), and none of them calls gh."""
    checked_repo(repo)
    if engine is None:
        engine = ENGINE_REPO
    if not valid_repo(engine):
        raise PivError("--engine must be owner/name, for example 0xctx/pivotal", 2)
    checked_repo(repo)
    for owner in mine:
        if not OWNER.fullmatch(owner):
            raise PivError("--mine must be a GitHub owner name, for example my-org", 2)
    if check is None or not check_present(check):
        raise PivError("--check is required: the command that gates each change, for example --check 'npm test'", 2)
    for flag, value in (("--check", check), ("--setup", setup)):
        if value is not None:
            one_line(flag, value)
    if level is not None and level not in LEVELS:
        raise PivError(f"--level must be one of {', '.join(LEVELS)}", 2)
    if preset is not None and not PRESET.fullmatch(preset):
        raise PivError("--preset must be a lowercase name such as free-kaggle", 2)
    if release is not None and (not REF.fullmatch(release) or ".." in release):
        raise PivError(f"--release must be a tag or a commit SHA of {engine}", 2)
    if preset is None:
        preset = DEFAULT_PRESET
    return Request(repo, check, setup, preset, level, release, update, engine, tuple(mine), allow_personal, allow_shared, no_ci)


def checked_repo(repo: str) -> str:
    """REPO as owner/name, or a usage error (exit 2). Shared by every piv command that names a repo."""
    if not valid_repo(repo):
        raise PivError("REPO must be owner/name, for example 0xctx/piv-sandbox", 2)
    return repo


def one_line(flag: str, value: str) -> None:
    """A value that must be one non-empty line of UTF-8 text (a command, or a variable's value)."""
    if not value.strip() or _has_control(value):
        raise PivError(f"{flag} must be one non-empty line", 2)
    if not _is_text(value):
        raise PivError(f"{flag} must be UTF-8 text", 2)


def _has_control(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _is_text(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def resolve_release(gh: Gh, release: str | None, engine: str = ENGINE_REPO) -> tuple[str, str]:
    """The release's tag or ref, and the full commit SHA it points to.

    With no ``release``, this is the latest release of the engine repo. A repo with no release yet
    says so, and asks for one to be named.
    """
    if release is None:
        try:
            ref = gh.api_json(f"repos/{engine}/releases/latest").get("tag_name")
        except GhFailed as err:
            if err.status != 404:
                raise
            raise PivError(f"{engine} has no release yet; pass --release REF to pin one") from None
        if not isinstance(ref, str) or not REF.fullmatch(ref):
            raise PivError(f"the latest release of {engine} has no usable tag name")
    else:
        ref = release
    sha = gh.api_json(f"repos/{engine}/commits/{ref}").get("sha")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise PivError(f"--release {ref} is not a commit of {engine}")
    return ref, sha


def render_caller(template: str, sha: str, engine: str = ENGINE_REPO, *, workflows: Sequence[str]) -> str:
    """The caller with its engine name, its pin and its workflow names replaced. A template without a placeholder is refused.

    ``workflows`` are the names the red-main trigger watches (the repo's workflows, or none). Each is checked and written as
    a quoted scalar by ``workflow_flow``; the pins are checked again after the names go in, so a name cannot pass as a pin.
    With no names the trigger is off, so its whole ``workflow_run`` block goes (``_with_red_main``): GitHub refuses a
    caller whose ``workflows`` list is empty. A caller that still holds an empty list is refused here, whatever wrote it.
    """
    if PIN_PLACEHOLDER not in template:
        raise PivError(f"{CALLER_PATH} at {sha[:12]} has no pin placeholder; refusing to write an unpinned caller: update piv to the latest release, then run the command again")
    if CI_PLACEHOLDER not in template:
        raise PivError(f"{CALLER_PATH} at {sha[:12]} has no workflow placeholder, so its red-main trigger cannot be set; refusing to write it: update piv to the latest release, then run the command again")
    rendered = template.replace(ENGINE_PLACEHOLDER, engine).replace(PIN_PLACEHOLDER, sha)
    _check_pins(rendered, sha, engine)
    rendered = _with_red_main(rendered, workflows, sha)
    _check_pins(rendered, sha, engine)
    if EMPTY_WORKFLOWS.search(rendered):
        raise PivError(f"{CALLER_PATH} at {sha[:12]} renders a workflows list with no names, which GitHub refuses; nothing was written")
    return rendered


def _with_red_main(text: str, workflows: Sequence[str], sha: str) -> str:
    """The template with the names in its red-main trigger, or, with no names, with the trigger's whole block removed.

    The block is the template's ``workflow_run`` key, its one ``workflows`` line and its ``types`` line. It must be there
    exactly once, or nothing is removed and the caller is refused: a template piv cannot change is never written.
    """
    if workflows:
        return text.replace(CI_PLACEHOLDER, workflow_flow(workflows))
    text, count = RED_MAIN_BLOCK.subn("", text)
    if count != 1 or CI_PLACEHOLDER in text:
        raise PivError(
            f"{CALLER_PATH} at {sha[:12]} has no red-main trigger block piv can remove, so it cannot be written with no "
            "workflow names; refusing to write it: update piv to the latest release, then run the command again"
        )
    return text


def render_legacy_caller(template: str, sha: str, engine: str = ENGINE_REPO) -> str:
    """The caller from a template with no workflow placeholder (a release before piv wrote the names): its engine and pin replaced.

    Its workflow_run line stays as the template has it. Only remove reads this, to compare a caller with the template it came
    from, and it compares the two without that line (``without_workflows_line``).
    """
    if PIN_PLACEHOLDER not in template:
        raise PivError(f"{CALLER_PATH} at {sha[:12]} has no pin placeholder; refusing to write an unpinned caller: update piv to the latest release, then run the command again")
    rendered = template.replace(ENGINE_PLACEHOLDER, engine).replace(PIN_PLACEHOLDER, sha)
    _check_pins(rendered, sha, engine)
    return rendered


def render_empty_list_caller(template: str, sha: str, engine: str = ENGINE_REPO) -> str:
    """The caller a release from before the no-names fix wrote with --no-ci: its workflows list empty, its block kept.

    That release filled the placeholder with nothing, so the list reads ``workflows: []`` with the template's comment and
    the rest of the workflow_run block. GitHub refuses that file, so render_caller never writes it. Only remove reads this,
    to recognise such a caller that is already in a repo; nothing writes it.
    """
    if PIN_PLACEHOLDER not in template:
        raise PivError(f"{CALLER_PATH} at {sha[:12]} has no pin placeholder; refusing to write an unpinned caller: update piv to the latest release, then run the command again")
    rendered = template.replace(ENGINE_PLACEHOLDER, engine).replace(PIN_PLACEHOLDER, sha)
    _check_pins(rendered, sha, engine)
    rendered = rendered.replace(CI_PLACEHOLDER, workflow_flow([]))
    _check_pins(rendered, sha, engine)
    return rendered


def without_workflows_line(text: str) -> str:
    """The text with its one ``workflows:`` line removed. A text with no such line, or with two, has no single line to remove."""
    lines = text.splitlines(keepends=True)
    found = [line for line in lines if _WORKFLOWS_LINE.match(line)]
    if len(found) != 1:
        raise PivError(f"the caller has {len(found)} workflows lines, not one, so it cannot be compared with its template")
    return "".join(line for line in lines if not _WORKFLOWS_LINE.match(line))


def checked_workflow_name(name: str) -> str:
    """A workflow name the caller's workflow_run filter can carry, or a refusal (exit 1) that shows it with ascii().

    The name goes into the caller as one double-quoted YAML scalar, so it must stay one scalar: printable text (no control
    character, no line break, no bidi or format character), at most CI_NAME_MAX characters, and none of the flow-list and
    comment characters, an expression, a piv placeholder or a pin. Nothing is written when a name is refused.
    """
    bad = (
        not name
        or len(name) > CI_NAME_MAX
        or not name.isprintable()
        or any(mark in name for mark in ("[", "]", ",", "#", "${{", "__PIVOTAL_", PIN_PLACEHOLDER))
    )
    if bad:
        raise PivError(
            f"the workflow name {ascii(name[:CI_NAME_MAX])} cannot go in the caller's workflow_run filter, so nothing was "
            "written: a name has no control or bidi character, no [ ] , or #, no ${{ and is at most "
            f"{CI_NAME_MAX} characters. Rename the workflow, or pass --no-ci to leave the red-main trigger off"
        )
    return name


def workflow_flow(names: Sequence[str]) -> str:
    """The names as the inside of a flow list: each one a double-quoted scalar, with ``\\`` and ``"`` escaped, joined by ``, ``."""
    return ", ".join('"' + checked_workflow_name(name).replace("\\", "\\\\").replace('"', '\\"') + '"' for name in names)


def caller_workflows(text: str) -> list[str]:
    """The workflow names a caller's ``workflow_run`` watches: a red run of one of them starts an incident.

    The list is read in one of the forms piv writes, or a hand edit of them: a one-line flow list (``workflows: ["CI", "Build"]``,
    or ``[]`` for none) or a block of ``- name`` items under ``workflows:``. A caller with no ``workflow_run``, or with one
    that has no list, watches nothing ([]). A list in any other form, or a name piv would not write, raises a PivError that
    names the line: such a list is never read as empty, since that would turn the red-main trigger off without saying so.
    """
    return _read_workflows(text)[1] or []


def complete_caller_workflows(text: str) -> list[str]:
    """``caller_workflows`` for a caller piv is about to rewrite: a ``workflow_run`` with no list is refused as well.

    The rewrite puts a list in, so a missing one must not become an empty one (which would turn the trigger off silently).
    """
    found, names = _read_workflows(text)
    if found and names is None:
        raise PivError(
            f"the workflow_run in {WORKFLOW_PATH} has no workflows list, so piv cannot tell which workflows it watches: "
            'add one line such as workflows: ["CI"], or workflows: [] to turn the red-main trigger off, then run the command again'
        )
    return names or []


def _read_workflows(text: str) -> tuple[bool, list[str] | None]:
    """(whether there is a workflow_run, its names or None when it has no list). A list in an unhandled form raises."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if _WORKFLOW_RUN.fullmatch(line)), None)
    if start is None:
        return False, None
    indent = _leading(lines[start])
    names: list[str] | None = None  # None until the workflows key is read
    child: int | None = None  # the depth of the keys under workflow_run
    in_block = False  # the last key was a workflows: with no value on its line, so the deeper lines are its items
    for number, line in enumerate(lines[start + 1 :], start + 2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "\t" in line[: len(line) - len(line.lstrip())]:
            raise _unhandled(number, line)  # YAML indents with spaces only; a tab is not a form piv reads
        depth = _leading(line)
        if depth <= indent:
            break
        if child is None:
            child = depth
        item = _BLOCK_ITEM.fullmatch(line)
        if in_block and depth >= child and item:
            names.append(_readable(item.group(1), number, line))
        elif depth == child:
            in_block = False
            if _WORKFLOWS_LINE.match(line):
                if names is not None:
                    raise _unhandled(number, line)  # a second workflows list
                flow = _FLOW_LIST.fullmatch(line)
                if flow:
                    names = _flow_names(flow.group(1) or "", number, line)
                elif _WORKFLOWS_KEY.fullmatch(line):
                    names, in_block = [], True
                else:
                    raise _unhandled(number, line)
            elif not _OTHER_KEY.fullmatch(line):
                raise _unhandled(number, line)
        elif depth > child and in_block:
            raise _unhandled(number, line)  # under workflows: but not an item
        elif depth < child:
            raise _unhandled(number, line)
        # Deeper lines under another key are that key's own, and are not read here.
    return True, names


def _leading(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _flow_names(inner: str, number: int, line: str) -> list[str]:
    return [_readable(raw, number, line) for raw in _FLOW_NAME.findall(inner)]


def _readable(raw: str, number: int, line: str) -> str:
    """The name one scalar stands for, or a refusal when piv would not write that name (a ``#``, a bracket, a placeholder)."""
    if raw.startswith('"'):
        name = _ESCAPED.sub(r"\1", raw[1:-1])
    elif raw.startswith("'"):
        name = raw[1:-1]
    else:
        name = raw
    try:
        checked_workflow_name(name)
    except PivError:
        raise _unhandled(number, line) from None
    return name


def _unhandled(number: int, line: str) -> PivError:
    return PivError(
        f"line {number} of {WORKFLOW_PATH} is in the caller's workflow_run list, which piv cannot read ({ascii(line.strip()[:120])}): "
        'edit the list to one line such as workflows: ["CI", "Build"], or to workflows: [] to turn the red-main trigger off, '
        "then run the command again"
    )


def ci_workflows(gh: Gh, repo: str) -> list[str]:
    """The names of the repo's workflows except the Pivotal caller: the names a red-main trigger may watch. One read.

    A listing that does not hold every workflow (more than one page) is refused, so no workflow is missing from the names.
    """
    path = f"repos/{repo}/actions/workflows?per_page=100"
    answer = gh.api_json(path)
    listed, total = answer.get("workflows"), answer.get("total_count")
    if not isinstance(listed, list) or not isinstance(total, int) or total > len(listed):
        raise PivError(f"gh api {path} gave no complete list of workflows")
    names: set[str] = set()
    for item in listed:
        name = item.get("name") if isinstance(item, dict) else None
        file = item.get("path") if isinstance(item, dict) else None
        if not isinstance(name, str) or not isinstance(file, str):
            raise PivError(f"gh api {path} gave a workflow with no name or path")
        if file != WORKFLOW_PATH:
            names.add(name)
    return sorted(names)


def _check_pins(text: str, sha: str, engine: str) -> None:
    """Every mention of the engine must be a pin to ``sha``: a ``uses:`` path or the engine checkout's ref.

    A leftover placeholder, a leftover old literal, or a mention that is not one of those pins cannot be checked,
    so it counts as unpinned and the caller is refused. A second engine is refused too: the caller must pin one.
    """
    if ENGINE_PLACEHOLDER in text:
        raise PivError(f"{CALLER_PATH} still has the {ENGINE_PLACEHOLDER} placeholder; refusing to write it: update piv to the latest release, then run the command again")
    if engine != LEGACY_ENGINE and re.search(rf"(?<![\w.-]){re.escape(LEGACY_ENGINE)}(?![\w.-])", text):
        raise PivError(f"{CALLER_PATH} has a leftover {LEGACY_ENGINE} reference; refusing to write it: update piv to the latest release, then run the command again")
    repo_pins = ENGINE_REPO_LINE.findall(text)
    if any(value != engine for value in repo_pins):
        raise PivError(f"{CALLER_PATH} has an engine_repo that is not {engine}; refusing to write it: check --engine, then run the command again")
    mentions = len(pivotal_reference(engine).findall(text))
    uses = ANY_USES.findall(text) + ANY_CHECKOUT.findall(text)
    engines = {name for name, _ in uses}
    shas = [sha for _, sha in uses]
    engine_shas = ENGINE_SHA_LINE.findall(text)
    if (
        engines != {engine}
        or len(uses) + len(repo_pins) != mentions
        or any(pin != sha for pin in shas + engine_shas)
    ):
        raise PivError(
            f"{CALLER_PATH} has a reference to {engine} that is not pinned to {sha[:12]}; refusing to write it"
        )


def login_of(gh: Gh) -> str:
    """Your GitHub login, from ``gh api user``. A login that is missing or not a GitHub owner name refuses, so piv never
    guesses whose repo this is. init and doctor and the Kaggle setup all read it here."""
    login = gh.api_json("user").get("login")
    if not isinstance(login, str) or not OWNER.fullmatch(login):
        raise PivError("gh api user gave no login, so piv cannot tell whose repo this is")
    return login


def foreign(owner: str, login: str, mine: Iterable[str]) -> bool:
    """Whether an owner is neither your login nor one you named with --mine. The one comparison of ownership: init, doctor
    and the Kaggle setup all call it. Compared without case, as GitHub compares owners."""
    return owner.casefold() not in {login.casefold(), *(name.casefold() for name in mine)}


def is_foreign(req: Request, gh: Gh) -> bool:
    """Whether the repo belongs to neither you nor an owner named with --mine. Read before any write: a failed read refuses."""
    return foreign(req.repo.partition("/")[0], login_of(gh), req.mine)


def init(
    req: Request, gh: Gh, env: Mapping[str, str], say: Callable[[str], None], ask: Callable[[str], str] | None = None
) -> None:
    foreign = is_foreign(req, gh)
    ref, sha = resolve_release(gh, req.release, req.engine)
    template = gh.api_text(f"repos/{req.engine}/contents/{CALLER_PATH}?ref={sha}")
    workflows = _trigger_names(req, gh)
    caller = plan_caller(req.repo, gh, render_caller(template, sha, req.engine, workflows=workflows), sha, req.update)
    variables = _plan_variables(req, gh)
    # The account mark is read before any write: a marked repo keeps the Kaggle names of the account it is marked for.
    # Assumption: a 404 on this read means the variable is unset, so the repo is unmarked (variable_value returns None
    # for it). Any other failure (a 500, a 403) raises here, before the first write, so nothing is written on a failed read.
    mark = variable_value(gh, req.repo, KAGGLE_ACCOUNT_VARIABLE) or ""
    # The data-use note is decided from a read (the repo's visibility), before any write, so a lookup failure writes
    # nothing. It prints at most once, and only for a private repo whose preset reaches a free training tier.
    note = _data_use_note(req, gh)
    say(f"piv init {req.repo}: release {ref} (commit {sha[:12]}), check {req.check!r}")
    say(trigger_line(workflows))
    if note is not None:
        say(note)
    for spec in PRESET_UNMEASURED.get(req.preset, ()):
        say(unmeasured_line(spec))
    if req.preset in EXPERIMENTAL_PRESETS:
        say(experimental_line(EXPERIMENTAL_PRESETS[req.preset]))
    # The keys are read before the first write, so a cancelled prompt leaves the repo as it was.
    try:
        typed = key_prompts(req, env, foreign, say, ask)
    except KeyboardInterrupt:
        raise PivError("piv init: the key prompt was cancelled, so nothing was written. Run it again to answer the prompts.") from None
    _set_variables(req.repo, gh, variables, say)
    # init has no value for the untrusted preset, so it names the gap rather than inventing one.
    say(
        f"variable {UNTRUSTED_PRESET}: not set by piv init, which has no value for it yet; "
        "untrusted issues need it set by hand"
    )
    _set_secrets(req.repo, gh, {**env, **typed}, say, foreign, req.allow_personal, req.allow_shared, mark)
    _set_labels(req.repo, gh, say)
    _add_topic(req.repo, gh, say)
    _allow_actions_prs(req.repo, gh, say)
    _write_caller(req.repo, gh, caller, say)
    say(f"doctor: not run by init; check the repo with gh piv doctor {req.repo}")
    say("baseline run: not run by init")


def _trigger_names(req: Request, gh: Gh) -> list[str]:
    """The workflow names the red-main trigger watches: the repo's workflows, or none with --no-ci. A repo with none is refused."""
    if req.no_ci:
        return []
    names = ci_workflows(gh, req.repo)
    if not names:
        raise PivError(
            f"{req.repo} has no workflow besides the Pivotal caller, so a red main would start no incident; nothing was "
            "written. Add your CI workflow to the repo and run again, or pass --no-ci to leave the red-main trigger off"
        )
    return names


def trigger_line(workflows: Sequence[str]) -> str:
    """What the caller's red-main trigger watches, as init says it: the names, or that the trigger is off."""
    if not workflows:
        return "red-main trigger: off (--no-ci): a red main starts no incident in this repo"
    return f"red-main trigger: watching {', '.join(workflows)}"


def data_use_provider(preset: str) -> str | None:
    """The free-tier provider a preset's reviews may train on, or None when none of its entries reaches one."""
    provider = PRESET_DATA_USE.get(preset)
    return provider if provider in DATA_USE_PROVIDERS else None


def repo_visibility(gh: Gh, repo: str) -> str:
    """The repo's visibility ("private", "public" or "internal") from ``gh repo view --json visibility``.

    gh answers in uppercase ("PRIVATE"), so the value is read in any case and returned lowercased. A value piv does not
    know, or an answer that is not JSON, fails closed: init will not set up a repo whose visibility it cannot read. The
    call is a read, so it never carries a secret.
    """
    answer = gh.run("repo", "view", repo, "--json", "visibility")
    try:
        data = json.loads(answer)
    except ValueError:
        raise PivError(f"gh repo view {repo} did not answer with JSON. {ANSWER_NEXT_STEP}") from None
    visibility = data.get("visibility") if isinstance(data, dict) else None
    if not isinstance(visibility, str) or visibility.lower() not in ("private", "public", "internal"):
        raise PivError(f"gh repo view {repo} gave no visibility piv knows. {ANSWER_NEXT_STEP}")
    return visibility.lower()


def _data_use_note(req: Request, gh: Gh) -> str | None:
    """The one-line data-use warning, or None.

    Printed only for a private repo whose preset reaches a free tier that may train on the code it reviews. The visibility
    is read before any write, so a lookup failure aborts init with nothing written. A public or internal repo, or a preset
    that reaches no free training tier, gets no note.
    """
    provider = data_use_provider(req.preset)
    if provider is None:
        return None
    if repo_visibility(gh, req.repo) != "private":
        return None
    return (f"Note: {provider}'s free tier may use the code it reviews to improve its products and humans may read it; "
            "use a paid key or the Kaggle path for code you must keep private.")


def variable_value(gh: Gh, repo: str, name: str) -> str | None:
    """The variable's value, or None when it is unset (a 404). Any other failure is raised."""
    path = f"repos/{repo}/actions/variables/{name}"
    try:
        value = gh.api_json(path).get("value")
    except GhFailed as err:
        if err.status == 404:
            return None
        raise
    if not isinstance(value, str):
        raise PivError(f"gh api {path} gave no value")
    return value


def _plan_variables(req: Request, gh: Gh) -> list[VariableWrite]:
    """Each variable to set, with its value now. ``PIVOTAL_LEVEL`` keeps the repo's level unless --level says so."""
    wanted = [
        (VAR_CHECK, req.check),
        (VAR_SETUP, req.setup),
        (VAR_PRESET, req.preset),
    ]
    writes = [
        VariableWrite(name, value, variable_value(gh, req.repo, name)) for name, value in wanted if value is not None
    ]
    level_now = variable_value(gh, req.repo, VAR_LEVEL)
    if req.level is not None:
        level = req.level
    elif level_now is not None:
        level = level_now
    else:
        level = DEFAULT_LEVEL
    writes.append(VariableWrite(VAR_LEVEL, level, level_now))
    return writes


def _set_variables(repo: str, gh: Gh, writes: list[VariableWrite], say: Callable[[str], None]) -> None:
    for write in writes:
        if write.was == write.value:
            say(f"variable {write.name}: unchanged ({write.value})")
            continue
        gh.run("variable", "set", write.name, "--repo", repo, stdin=write.value)
        say(f"variable {write.name}: was {write.was or 'unset'}, now {write.value}")


def secret_refusal(name: str, repo: str, foreign: bool, allow_personal: bool, allow_shared: bool) -> str | None:
    """The line that says why init will not set ``name`` on ``repo``, or None when it may. This is the one tenant rule: a personal
    key, or the Kaggle endpoint pair, on a repo that is neither yours nor an owner named with --mine is refused unless its flag
    is given. Every secret init sets passes it, whether its value came from the environment or from the prompt."""
    owner = repo.partition("/")[0]
    if foreign and name in PERSONAL_ALL and not allow_personal:
        return f"secret {name}: not set: {owner} is not you (pass --allow-personal-keys to set it anyway)"
    if foreign and name in ENDPOINT_SECRETS and not allow_shared:
        return f"secret {name}: not set: {owner} is not you ({KAGGLE_TERMS}; pass --allow-shared-kaggle to set it anyway)"
    return None


def key_prompts(
    req: Request, env: Mapping[str, str], foreign: bool, say: Callable[[str], None], ask: Callable[[str], str] | None
) -> dict[str, str]:
    """The keys the preset needs that the environment lacks, read from the terminal: name to value, for the secrets to set.

    ``ask`` is None when stdin is not a terminal. Then nothing is read: each missing key is named with its fix, and init
    goes on as it did before the prompt. A key with a sign-up page (KEY_HELP) is asked for, after the tenant rule, and a blank
    answer skips it. The Kaggle endpoint key is named with ``piv kaggle setup``, which makes it, and is never asked for.
    Everything here runs before the first write, so a cancelled prompt writes nothing.
    """
    missing = [name for name in PRESET_KEYS.get(req.preset, ()) if not env.get(name, "").strip()]
    asked: dict[str, str] = {}
    if ask is not None and any(name in KEY_HELP for name in missing):
        say(KEY_PROMPT_INTRO)
    for name in missing:
        if name == KAGGLE_KEY:
            say(f"secret {name}: not in the environment: run `piv kaggle setup` to make the Kaggle endpoint; init does not ask for it")
        elif name not in KEY_HELP:
            say(f"secret {name}: not in the environment: export {name}, then run piv init again")
        elif ask is None:
            page = KEY_HELP[name][1]
            say(f"secret {name}: not in the environment: export {name} (get one at {page}), then run piv init again, "
                "or run it in a terminal to be asked for it")
        else:
            refusal = secret_refusal(name, req.repo, foreign, req.allow_personal, req.allow_shared)
            if refusal is not None:
                say(refusal)
                continue
            what, page = KEY_HELP[name]
            say(f"{name}: {what}. Sign-up page: {page}")
            value = _read_key(ask, name)
            if value.strip():
                asked[name] = value
            else:
                say(f"secret {name}: left blank, skipped")
    return asked


def _read_key(ask: Callable[[str], str], name: str) -> str:
    """One answer to the prompt for ``name``: a blank one at the end of the input counts as skipped."""
    try:
        return ask(f"{name} (input hidden, Enter to skip): ")
    except EOFError:
        return ""
    except UnicodeError:
        # The decode error names the byte and its position, and the byte is part of the secret: say neither.
        raise PivError(
            f"secret {name}: the answer was not UTF-8 text, so nothing was written; run piv init again and type it as UTF-8"
        ) from None


def account_name(value: str) -> bool:
    """Whether ``value`` is an account name: the shape of KAGGLE_NAME, and not a Kaggle API token. Only a name is ever shown."""
    return bool(KAGGLE_NAME.fullmatch(value)) and not value.startswith(API_TOKEN_PREFIX)


def account_names(value: str) -> tuple[str, ...] | None:
    """The accounts a repo holds, in slot order: the comma-separated names of PIVOTAL_KAGGLE_ACCOUNT. "" holds none. None for a
    value that is not a list of up to MAX_ACCOUNTS distinct account names (a name repeated is not a list); nothing of it is shown."""
    if value == "":
        return ()
    names = tuple(value.split(","))
    if len(names) > MAX_ACCOUNTS or len(set(names)) != len(names) or not all(account_name(name) for name in names):
        return None
    return names


def mark_line(repo: str, mark: str) -> str:
    """The one line that names the accounts a repo is marked for, and the Kaggle names init kept off it. The names are shown only
    when the mark is a list of account names; any other value (a Kaggle API token included) is said to be not one."""
    names = ", ".join(slot_secrets("")[:-1]) + " and " + slot_secrets("")[-1]
    held = account_names(mark)
    whose = (f"is marked for account{'s' if len(held) > 1 else ''} {', '.join(held)}" if held
             else "has a mark that is not an account name")
    return (f"secrets {names} (and their _2 and _3 for a second and third account): not set, {repo} {whose}; piv init keeps "
            "another account's Kaggle secrets. To change them, run piv kaggle setup or rotate with --account NAME")


def _set_secrets(
    repo: str, gh: Gh, env: Mapping[str, str], say: Callable[[str], None], foreign: bool, allow_personal: bool,
    allow_shared: bool = False, mark: str = "",
) -> None:
    """Each secret in the environment goes on the repo, unless ``secret_refusal`` refuses it for this repo. A repo with a
    non-empty account mark gets none of MARKED_SECRETS, and one line names the mark."""
    if mark:
        say(mark_line(repo, mark))
    for name in SECRETS:
        if mark and name in MARKED_SECRETS:
            continue
        value = env.get(name, "")
        if not value.strip():
            if name not in OPTIONAL_SLOT_SECRETS:  # a second or third account is optional: its absence is not news
                say(f"secret {name}: not in the environment, skipped")
            continue
        refusal = secret_refusal(name, repo, foreign, allow_personal, allow_shared)
        if refusal is not None:
            say(refusal)
            continue
        personal = foreign and name in PERSONAL_ALL
        shared = foreign and name in ENDPOINT_SECRETS
        # echo_stderr is off: a failed write must not show gh's message, in case it repeats the value.
        gh.run("secret", "set", name, "--repo", repo, stdin=value, echo_stderr=False)
        if personal:
            say(f"secret {name}: set on a repo you do not own (your token is readable by its writers)")
        elif shared:
            say(f"secret {name}: set on a repo you do not own ({KAGGLE_TERMS})")
        else:
            say(f"secret {name}: set")


def _set_labels(repo: str, gh: Gh, say: Callable[[str], None]) -> None:
    for label, colour, text in LABELS:
        gh.run("label", "create", label, "--repo", repo, "--color", colour, "--description", text, "--force")
        say(f"label {label}: created or updated")


def _add_topic(repo: str, gh: Gh, say: Callable[[str], None]) -> None:
    gh.run("repo", "edit", repo, "--add-topic", TOPIC)
    say(f"topic {TOPIC}: added")


def _allow_actions_prs(repo: str, gh: Gh, say: Callable[[str], None]) -> None:
    """Read, change if needed, then read back and fail if the setting did not stick (read-modify-verify).

    The value replaced (off) is written to the repo variable VAR_PRIOR_APPROVE before the change, over any value already
    there, so piv remove can restore it. A re-run finds the setting on and writes nothing. A setting that was already on records nothing: there is nothing to restore.
    """
    path = f"repos/{repo}/actions/permissions/workflow"
    before = gh.api_json(path)
    if before.get("can_approve_pull_request_reviews") is True:
        say("Actions can open pull requests: already allowed")
    else:
        # Always "false", even over a value already there: the setting is not on, so off is what remove must restore, and a
        # variable someone planted (true, garbage) must not decide it.
        gh.run("variable", "set", VAR_PRIOR_APPROVE, "--repo", repo, stdin="false")
        body = {"can_approve_pull_request_reviews": True}
        if "default_workflow_permissions" in before:
            body["default_workflow_permissions"] = before["default_workflow_permissions"]
        gh.api(path, method="PUT", body=body)
        say("Actions can open pull requests: set")
    after = gh.api_json(path).get("can_approve_pull_request_reviews")
    if after is not True:
        raise PivError(
            f"Actions could not be allowed to open pull requests in {repo}: the setting did not stick "
            f"(it reads back as {after!r}). Check the repo's and the organization's Actions settings."
        )


def plan_caller(repo: str, gh: Gh, text: str, sha: str, update: bool, current: dict | None = None) -> CallerWrite:
    """What to do with the caller file, decided before any write. A differing file needs ``--update``.

    Shared by piv init and piv upgrade, which moves many callers to one release and so decides the same thing per repo.
    ``current`` is the contents API answer for the file when the caller has already read it (piv upgrade reads it to
    learn the engine name), so one repo's caller is read once, not twice.
    """
    path = f"repos/{repo}/contents/{WORKFLOW_PATH}"
    if current is None:
        try:
            current = gh.api_json(path)
        except GhFailed as err:
            if err.status != 404:
                raise
            return CallerWrite(text, sha, None, "created")
    existing = decoded_text(current, path)
    if existing == text:
        return CallerWrite(text, sha, None, "current")
    blob = current.get("sha")
    if not isinstance(blob, str):
        raise PivError(f"gh api {path} gave no file sha to update")
    if not update:
        raise PivError(
            f"{WORKFLOW_PATH} in {repo} differs from the caller this release writes; "
            f"nothing was written. Run again with --update to replace it:\n{_changes(existing, text)}"
        )
    return CallerWrite(text, sha, blob, "updated")


def _write_caller(repo: str, gh: Gh, write: CallerWrite, say: Callable[[str], None]) -> None:
    short = write.sha[:12]
    if write.state == "current":
        say(f"caller {WORKFLOW_PATH}: already current")
        return
    if write.state == "created":
        message = f"Add the Pivotal caller at {short}"
    else:
        message = f"Update the Pivotal caller to {short}"
    put_caller(
        repo,
        gh,
        write,
        message=message,
        # A protected default branch refuses a direct commit with 403 or 409. The config is already in.
        advice=(
            f"Secrets and variables are already set. Open a pull request that adds {WORKFLOW_PATH} pinned to "
            f"{short}; piv init does not open one yet."
        ),
    )
    say(f"caller {WORKFLOW_PATH}: committed ({write.state}), pinned to {short}")


def write_caller_file(repo: str, gh: Gh, write: CallerWrite, *, message: str, branch: str | None = None) -> None:
    """One PUT of the rendered caller, with the blob sha of the file it replaces, to ``branch`` or the default branch.

    A refused write raises the ``GhFailed`` gh gave, with its status, for the caller to decide what a refusal costs.
    """
    body: dict[str, str] = {"message": message, "content": _b64(write.text)}
    if write.blob is not None:
        body["sha"] = write.blob
    if branch is not None:
        body["branch"] = branch
    gh.api(f"repos/{repo}/contents/{WORKFLOW_PATH}", method="PUT", body=body)


def put_caller(repo: str, gh: Gh, write: CallerWrite, *, message: str, advice: str) -> None:
    """The write of the caller file: one PUT of the rendered caller, with the blob sha of the file it replaces.

    ``message`` is the commit message, which names what the caller did. A protected default branch, or a token that
    cannot write, refuses the write with 403 or 409: that is a refusal with ``advice`` (the caller's own next step),
    never a success. Every other failure is raised as it came.
    """
    try:
        write_caller_file(repo, gh, write, message=message)
    except GhFailed as err:
        if err.status not in (403, 409):
            raise
        raise PivError(
            f"HTTP {err.status} writing {WORKFLOW_PATH} to {repo}: the default branch is probably protected "
            f"(or the token cannot write it), so the caller needs a pull request. {advice}"
        ) from err


def _changes(existing: str, text: str) -> str:
    """The first lines that differ, as a diff. The two file headers are dropped; they name nothing."""
    diff = list(difflib.unified_diff(existing.splitlines(), text.splitlines(), lineterm="", n=0))[2:]
    shown = [f"  {line}" for line in diff[:CHANGES_SHOWN]]
    if len(diff) > CHANGES_SHOWN:
        shown.append(f"  ... and {len(diff) - CHANGES_SHOWN} more")
    return "\n".join(shown)


def decoded_text(current: dict, path: str) -> str:
    """The text of a contents API answer. Shared by piv init and piv event, which reads the same caller file."""
    content = current.get("content", "")
    if not isinstance(content, str):
        raise PivError(f"gh api {path} gave no file content")
    try:
        return base64.b64decode(content).decode("utf-8")
    except ValueError:
        raise PivError(f"{WORKFLOW_PATH} is not UTF-8 text, so it cannot be compared; it was not written") from None


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")
