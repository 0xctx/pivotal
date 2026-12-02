"""piv doctor: is everything OK?

Read-only. Every GitHub read is a GET through gh (``Gh.api_json``), and nothing is written. The local
probes read the operator's environment: a GET to the Kaggle endpoint (no key is sent), ``kaggle kernels
status``, and, only with ``--probe-claude``, one paid one-token POST to the Anthropic API with
ANTHROPIC_API_KEY. No secret value is printed.

Each check answers one of four things. ok passes. skipped is a configuration that does not apply (quiet,
no fix). unknown means the check could not be performed or read: it is named, it counts, and the exit
status is 3. problem means something is wrong, with one fix line, and the exit status is 1. A read that
fails is a problem for its own check, and the other checks still run.

After the checks, two verdict lines say whether the repo is ready for the factory: ``ready for prepare`` and ``ready for
land``, each yes or no with the reasons. They are computed by ``readiness`` from the findings, the preset's entries and the
repo's secret names, and they add no exit status. A no is caused by a finding that is already a problem or unknown, by a
missing preset or secret, or by the Trigger check, which prints no line: ``verdict_findings`` reads it for the verdict only.
Personal keys is a printed check: a personal key, or the Kaggle endpoint pair, on a repo you do not own is its one problem line. Each reason is named, and the reason names its line.
"""

import base64
import json
import re
import subprocess
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from email.message import Message
from pathlib import Path

from . import fleet, init
from .gh import ANSWER_NEXT_STEP, Gh, GhFailed, PivError

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
PROBE_MODEL = "claude-haiku-5-5"  # the smallest model; the probe asks for one token, so the choice barely matters
HTTP_TIMEOUT_SECONDS = 20
KAGGLE_TIMEOUT_SECONDS = 60
KERNEL = "pivotal-serve"  # one fixed private kernel per Kaggle account
KAGGLE_ENV = ("PATH", "HOME")  # kaggle gets these and its own KAGGLE_* variables, never a model key
# The secrets that let a preset build: any one model key. Derived from init's list, not copied.
MODEL_KEYS = tuple(name for name in init.SECRETS if name == "CLAUDE_CODE_OAUTH_TOKEN" or name.endswith("_API_KEY"))
# The secrets that are yours: piv init sets them only on a repo you own, so a repo you do not own must hold none of them.
# The Personal keys check reads init's list, the one list of personal names.
PERSONAL_SECRETS = init.PERSONAL_SECRETS
PERSONAL_HELD = init.PERSONAL_ALL  # the four, and each second and third account's login and key: all held to the same rule
# The Kaggle endpoint pair is held to the same rule: the Personal keys check names it with them, and init and piv kaggle set it
# only on a repo you own. A separate constant, so init's PERSONAL_SECRETS stays the four names.
ENDPOINT_SECRETS = init.ENDPOINT_SECRETS
ENDPOINT_REACHABLE = (200, 401, 403)  # what the Kaggle endpoint answers when it is up and serving (no key is sent)
KERNEL_STATUS = re.compile(r"status\W+(?:KernelWorkerStatus\.)?([A-Za-z]+)", re.IGNORECASE)
WORKFLOW = init.WORKFLOW_PATH
CHECK_HINT = "'<your check>'"
COMMENT = re.compile(r"(^|\s)#.*$")
# A pin on a `uses:` line, and the engine checkout's `repository:` with its `ref:` on the next line. The engine name
# is captured from the caller text, so a fork reads the same as the default.
USES_PIN = re.compile(r"^\s*(?:-\s+)?uses:\s*[\"']?([^/\s@\"']+/[^/\s@\"']+)/[^\s@\"']+@([^\s\"']+)", re.MULTILINE)
CHECKOUT_PIN = re.compile(r"repository:\s*([^/\s\"']+/[^/\s\"']+)\s+ref:\s*[\"']([^\"]*)[\"']")
PROBLEM_EXIT = 1
UNREAD_EXIT = 3  # a check could not be read; 2 is usage, as everywhere in piv
PRESETS = Path(__file__).resolve().parents[2] / "presets"  # the shipped presets, next to engine/ (cli.py's REPO_ROOT)
# The door and worker tables are engine/doors.json, read by init (the one piv reader of the file), not copied here.
DOOR_SECRETS = init.DOOR_SECRETS
WORKER_DOORS = init.WORKER_DOORS
WORKER_VENDOR = {"claude": "anthropic", "codex": "openai", "grok": "xai"}
KNOWN_VENDORS = frozenset({"alibaba", "anthropic", "deepseek", "google", "jetbrains", "liquid", "meta", "mistral", "openai", "poolside", "xai"})
MODEL_VENDOR_PREFIXES = (  # engine/route.py MODEL_VENDOR_PREFIXES (the derivative rule is stated there); a test holds them equal
    ("qwen", "alibaba"),
    ("bonsai", "alibaba"),
    ("mellum", "jetbrains"),
    ("lfm", "liquid"),
    ("laguna", "poolside"),
    ("gemma", "google"),
    ("gpt-", "openai"),
    ("gemini", "google"),
    ("claude", "anthropic"),
    ("grok", "xai"),
    ("deepseek", "deepseek"),
    ("llama", "meta"),
    ("meta-llama", "meta"),
    ("mistral", "mistral"),
    ("magistral", "mistral"),
    ("codestral", "mistral"),
    ("devstral", "mistral"),
    ("ministral", "mistral"),
)
DERIVATIVE_MARKERS = (  # engine/route.py DERIVATIVE_MARKERS (the rule is stated there, checked before the publisher head); a test holds them equal
    ("distill-llama", "meta"),
    ("distill-qwen", "alibaba"),
)
ENTRY = re.compile(r"(?P<worker>[a-z]+(?:-[a-z]+)*):(?P<door>[a-z]+)/(?P<model>[^@\s]+)(?:@(?P<effort>[a-z0-9]+))?")
# The preset grammar of engine/route.py parse_preset: doctor reads a preset the way the engine does, so a preset the engine
# refuses is unread here too. test_levels holds each copy to route.py, and read_preset to parse_preset on accepted and refused presets.
PRESET_KEYS = frozenset({"name", "summary", "kaggle", "tiers", "lines", "measured", "experimental"})
TIERS = ("build", "review")
REQUIRED_TIERS = ("build", "review")
SPEC_CHARS = "A-Za-z0-9._:+/-"
SPEC_SAFE = re.compile(rf"[a-z]+(?:-[a-z]+)*:[a-z]+/[{SPEC_CHARS}]{{1,100}}(?:@[a-z0-9]{{1,16}})?")
KAGGLE_MODEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
PRESET_UNSET = "PIVOTAL_PRESET is unset (piv preset REPO NAME sets it)"


@dataclass(frozen=True)
class Finding:
    status: str  # "ok", "skipped", "unknown" or "problem"
    text: str
    fix: str | None = None  # one line, and only for a problem


def ok(text: str) -> Finding:
    return Finding("ok", text)


def skipped(text: str) -> Finding:
    return Finding("skipped", text)


def unknown(text: str) -> Finding:
    return Finding("unknown", text)


def problem(text: str, fix: str) -> Finding:
    return Finding("problem", text, fix)


def run(
    repo: str | None,
    every: bool,
    gh: Gh,
    env: Mapping[str, str],
    say: Callable[[str], None],
    probe_claude: bool = False,
    mine: Sequence[str] = (),
    fleet_repo: str | None = None,
) -> int:
    """Check one repo, or every repo with the pivotal topic that the user owns, and the fleet repo when ``fleet_repo`` is named.

    ``mine`` names owners you also own (as init's --mine does): their repos count as yours for the Personal keys check.
    ``fleet_repo`` alone checks only that fleet repo (fleet_line). Returns 1 if any check is a problem, else 3 if any check
    could not be read, else 0.
    """
    if (repo is not None) == every and fleet_repo is None:
        raise PivError("give REPO or --all, not both and not neither", 2)
    for owner in mine:
        if not init.OWNER.fullmatch(owner):
            raise PivError("--mine must be a GitHub owner name, for example my-org", 2)
    if repo is not None:
        init.checked_repo(repo)
    if fleet_repo is not None:
        init.checked_repo(fleet_repo)
    tally: Counter[str] = Counter()
    releases = ReleaseList(gh)  # one read of the release list per invocation, reused for every repo (--all)
    account = Account(gh, mine)  # one read of your login per invocation, for the Personal keys check
    say("piv doctor: your environment")
    tally[_say(claude_probe(env, probe_claude), say)] += 1
    if fleet_repo is not None:
        say(f"piv doctor fleet {fleet_repo}")
        tally[_say(fleet_line(gh, fleet_repo), say)] += 1
    repos = [repo] if repo is not None else managed_repos(gh) if every else []
    if every and not repos:
        say("no repo carries the pivotal topic for your account")
    verdicts: list[tuple[Verdict, Verdict]] = []
    for name in repos:
        say(f"piv doctor {name}")
        findings = repo_findings(gh, name, env, releases, account)
        for finding in findings:
            tally[_say(finding, say)] += 1
        decided = findings + verdict_findings(gh, name)  # printed nowhere: Trigger decides the verdict only
        preset = preset_entries(gh, name)
        for spec in preset.unmeasured:  # informational: no line here changes a verdict or the exit status
            say(init.unmeasured_line(shown_spec(spec)))
        if preset.experimental is not None:  # the same: an experimental preset's model is UNMEASURED, and the line says so
            say(init.experimental_line(preset.experimental))
        verdict = readiness(decided, preset, secret_names_or_none(gh, name))
        verdicts.append(verdict)
        if repo is None:
            _say_readiness(verdict, say)
    problems, unreadable = tally["problem"], tally["unknown"]
    if problems:
        say(f"{problems} problem(s), each with a fix line above")
    if unreadable:
        say(f"{unreadable} check(s) could not be read; the [unknown] lines say why, so the state is not confirmed")
    if not problems and not unreadable:
        say("no problems")
    if repo is not None:
        _say_readiness(verdicts[0], say)  # the verdict lines are printed last
    elif verdicts:
        prepared = sum(prepare.ready for prepare, _land in verdicts)
        landed = sum(land.ready for _prepare, land in verdicts)
        say(f"{prepared} of {len(verdicts)} ready for prepare, {landed} for land")
    return PROBLEM_EXIT if problems else UNREAD_EXIT if unreadable else 0


def fleet_line(gh: Gh, repo: str) -> Finding:
    """The fleet repo's line: its scheduled workflow is installed, and its PIVOTAL_FLEET_TOKEN secret is set.

    Only the secret's name is read, never its value. A read that fails is unknown, not ok.
    """
    path = f"repos/{repo}/contents/{fleet.FLEET_WORKFLOW_PATH}"
    try:
        gh.api_json(path)
        installed = True
    except GhFailed as err:
        if err.status != 404:
            return unknown(f"fleet repo {repo}: could not read {fleet.FLEET_WORKFLOW_PATH} ({err})")
        installed = False
    try:
        has_token = fleet.FLEET_TOKEN_SECRET in fleet.fleet_secret_names(gh, repo)
    except PivError as err:
        return unknown(f"fleet repo {repo}: could not read its secret names ({err})")
    if installed and has_token:
        return ok(f"fleet repo {repo}: {fleet.FLEET_WORKFLOW_PATH} is installed and {fleet.FLEET_TOKEN_SECRET} is set")
    missing = []
    fix = f"gh piv fleet setup {repo}"
    if not installed:
        missing.append("the workflow is not installed")
    if not has_token:
        missing.append(f"{fleet.FLEET_TOKEN_SECRET} is not set")
        owner = repo.partition("/")[0]
        fix += (f"; then set {fleet.FLEET_TOKEN_SECRET} to a fine-grained, read-only token for {owner} with "
                "Metadata, Issues, Pull requests, Actions, Checks: read")
    return problem(f"fleet repo {repo}: {'; '.join(missing)}", fix)


def _say(finding: Finding, say: Callable[[str], None]) -> str:
    say(f"  [{finding.status}] {finding.text}")
    if finding.fix:
        say(f"      fix: {finding.fix}")
    return finding.status


def _say_readiness(verdict: tuple["Verdict", "Verdict"], say: Callable[[str], None]) -> None:
    prepare, land = verdict
    say(f"ready for prepare: {prepare.text()}")
    say(f"ready for land: {land.text()}")


def managed_repos(gh: Gh) -> list[str]:
    """The repos you own that carry the pivotal topic. The search index can lag, so this may miss one."""
    login = gh.api_json("user").get("login")
    if not isinstance(login, str) or not init.OWNER.fullmatch(login):
        raise PivError("gh api user gave no login to search by")
    answer = gh.api_json(f"search/repositories?q=topic%3A{init.TOPIC}+user%3A{login}&per_page=100")
    items = answer.get("items")
    if not isinstance(items, list):
        raise PivError("the repo search gave no list of repos")
    if answer.get("total_count", 0) > len(items):
        raise PivError("more than 100 repos carry the pivotal topic; doctor reads the first 100 only: check one repo with `piv doctor OWNER/REPO`")
    names = [item.get("full_name") for item in items if isinstance(item, dict)]
    return sorted(name for name in names if isinstance(name, str))


class ReleaseList:
    """The releases of an engine repo, read once per doctor invocation and reused for every repo.

    ``--all`` therefore reads the list once, not once per repo. A caller that pins a fork is checked against the
    fork's own releases, so the cache is keyed by engine.
    """

    def __init__(self, gh: Gh):
        self.gh = gh
        self._read: dict[str, list[tuple[str, str]] | PivError] = {}

    def for_engine(self, engine: str) -> list[tuple[str, str]]:
        """The engine's releases as ``(tag, commit sha)``, newest first. A read failure is raised again unchanged."""
        if engine not in self._read:
            try:
                self._read[engine] = release_pins(self.gh, engine)
            except PivError as err:
                self._read[engine] = err
        answer = self._read[engine]
        if isinstance(answer, PivError):
            raise answer
        return answer


def repo_findings(gh: Gh, repo: str, env: Mapping[str, str], releases: ReleaseList, account: "Account") -> list[Finding]:
    """The lines doctor prints for a repo, each a check's result: a problem here changes the exit status.

    Trigger is not among them: ``verdict_findings`` reads it for the verdict only.
    """
    checks: tuple[tuple[str, str, Callable[[], list[Finding]]], ...] = (
        ("Actions", "the Actions settings", lambda: [actions_enabled(gh, repo)]),
        ("Caller", "the caller file", lambda: [caller(gh, repo)]),
        ("Pin", "the engine's releases", lambda: [pin(gh, repo, releases)]),
        ("Level", "the PIVOTAL_LEVEL and PIVOTAL_CHECK variables", lambda: [level(gh, repo)]),
        ("Secrets", "the Actions secret names", lambda: secrets(gh, repo)),
        ("Personal keys", "the repo's owner and its Actions secret names", lambda: [personal_keys(gh, repo, account)]),
        ("Actions minutes", "the repo's visibility and owner", lambda: [minutes(gh, repo)]),
        ("Runner", "the self-hosted runner list and the runner variable", lambda: [runner(gh, repo)]),
        ("Kaggle", "the Actions secret names for the Kaggle check", lambda: kaggle(gh, repo, env)),
    )
    findings: list[Finding] = []
    for label, what, check in checks:
        try:
            findings += check()
        except PivError as err:
            findings.append(
                problem(
                    f"{label}: could not be read: {err}",
                    f"check that gh can read {what} for {repo} (gh auth status), then run piv doctor again",
                )
            )
    return findings


def verdict_findings(gh: Gh, repo: str) -> list[Finding]:
    """Trigger, for the verdict only. It prints no line and changes no exit status: a caller that watches no workflow reads
    no for both verdicts, with the reason that names its line. A read that fails is unknown, so the verdict is not confirmed.
    """
    try:
        return [trigger(gh, repo)]
    except PivError as err:
        return [unknown(f"Trigger: could not be read: {err}")]


def level(gh: Gh, repo: str) -> Finding:
    """The loop ladder as the engine will read it: engine/job.py ``read_level`` and ``standing`` decide, and test_levels
    holds this to them. The word must be exactly a level (unset is the default); anything else builds and lands nothing."""
    word = init.variable_value(gh, repo, init.VAR_LEVEL)
    chosen = word if word else init.DEFAULT_LEVEL
    if chosen not in init.LEVELS:
        return problem(
            f"Level: {init.VAR_LEVEL} is {ascii(word[:40])}, which is not a level, so every run is refused",
            f"gh variable set {init.VAR_LEVEL} --body {init.DEFAULT_LEVEL} --repo {repo} (one of {', '.join(init.LEVELS)})",
        )
    shown = f"{chosen} (the default)" if not word else chosen
    if chosen == "watch":
        return ok(f"Level: {shown}: nothing is built")
    check = init.variable_value(gh, repo, init.VAR_CHECK)
    if not init.check_present(check or ""):
        return problem(
            f"Level: {shown} needs a check command ({init.VAR_CHECK}), and none is set, so every run is refused",
            f"piv init {repo} --check '<your test command>'",
        )
    # doctor reads two variables: it cannot see the preset's reviewers or the base's check result, which are decided on each run.
    needs = {
        "ask": "",
        "prepare": ", and a change is ready only on a green base (the baseline is checked on each run, not by doctor)",
        "land": ", lands only with a green base and a cross-vendor reviewer (this line is static text: doctor checks neither the baseline nor the reviewer, each run checks both, and without a cross-vendor preset the run holds at prepare)",
    }
    return ok(f"Level: {shown}{needs[chosen]}")


def actions_enabled(gh: Gh, repo: str) -> Finding:
    enabled = gh.api_json(f"repos/{repo}/actions/permissions").get("enabled")
    if enabled is True:
        return ok("Actions: enabled")
    if enabled is False:
        return problem(
            f"Actions: disabled in {repo}",
            f"turn Actions on under Settings > Actions > General in {repo}, or let the organization's policy allow it",
        )
    raise PivError(f"gh api repos/{repo}/actions/permissions gave no enabled flag. {ANSWER_NEXT_STEP}")


def read_caller(gh: Gh, repo: str) -> tuple[str | None, str | None]:
    """The caller's text, and why it is unusable: ``"missing"`` (a 404), ``"not UTF-8 text"``, or None.

    A read failure other than 404 is raised: the Caller check turns it into its own problem.
    """
    path = f"repos/{repo}/contents/{WORKFLOW}"
    try:
        current = gh.api_json(path)
    except GhFailed as err:
        if err.status != 404:
            raise
        return None, "missing"
    content = current.get("content")
    try:
        text = base64.b64decode(content).decode("utf-8") if isinstance(content, str) else None
    except ValueError:
        text = None
    return (text, None) if text is not None else (None, "not UTF-8 text")


def caller(gh: Gh, repo: str) -> Finding:
    text, missing = read_caller(gh, repo)
    if missing == "missing":
        return problem(f"Caller: {WORKFLOW} is missing", f"run gh piv init {repo} --check {CHECK_HINT} to write it")
    if missing or text is None:
        return problem(
            f"Caller: {WORKFLOW} is not UTF-8 text",
            f"run gh piv init {repo} --check {CHECK_HINT} --update to write it",
        )
    flaw, sha, engine = caller_flaw(text)
    if flaw:
        return problem(
            f"Caller: {WORKFLOW} {flaw}",
            f"run gh piv init {repo} --check {CHECK_HINT} --update to write the pinned caller",
        )
    fork = "" if engine == init.ENGINE_REPO else " (a fork)"
    return ok(f"Caller: {WORKFLOW} structure checked (not validated as YAML), engine: {engine} pinned to {sha[:12]}{fork}")


def caller_flaw(text: str) -> tuple[str | None, str | None, str | None]:
    """What is wrong with a caller file, or None, the SHA it pins and the engine it pins.

    A structural check, not a YAML parse: the stdlib has no YAML parser, and actionlint lints the template in CI.
    Comments are removed first, so a commented-out key or pin counts for nothing.
    """
    code = "\n".join(COMMENT.sub("", line) for line in text.splitlines())
    if re.search(r"^\t", code, re.MULTILINE):
        return "uses a tab for indentation, which YAML does not allow", None, None
    for key in ("on", "jobs"):
        if not re.search(rf"^{key}:", code, re.MULTILINE):
            return f"has no top-level {key}: key", None, None
    if init.PIN_PLACEHOLDER in code:
        return "still has the template's placeholder pin", None, None
    if init.ENGINE_PLACEHOLDER in code:
        return "still has the template's engine placeholder", None, None
    if init.CI_PLACEHOLDER in code:
        return "still has the template's workflow placeholder, so its red-main trigger is unset", None, None
    pins = USES_PIN.findall(code) + CHECKOUT_PIN.findall(code)
    engines = {engine for engine, _ in pins}
    if len(engines) != 1:
        return "has a reference to an engine repo that is not pinned to one commit SHA on a uses: line", None, None
    (engine,) = engines
    repo_pins = init.ENGINE_REPO_LINE.findall(code)
    if any(value != engine for value in repo_pins):
        return "has an engine_repo that is not the engine it pins", None, None
    mentions = init.pivotal_reference(engine).findall(code)
    shas = [sha for _, sha in pins]
    if (
        not mentions
        or len(pins) + len(repo_pins) != len(mentions)
        or len(set(shas)) != 1
        or not init.SHA.fullmatch(shas[0])
    ):
        return "has a reference to an engine repo that is not pinned to one commit SHA on a uses: line", None, None
    return None, shas[0], engine


def release_pins(gh: Gh, engine: str) -> list[tuple[str, str]]:
    """The engine's releases as ``(tag, commit sha)``, newest first, drafts and prereleases left out.

    The list is one read (``gh api repos/O/R/releases?per_page=100``); each release's tag is resolved to its commit
    with one more, because the list's ``target_commitish`` is a branch name, not a SHA. The first entry is the
    release ``init.resolve_release`` pins as the latest.
    """
    listed = gh.api_list(f"repos/{engine}/releases?per_page=100")
    pins: list[tuple[str, str]] = []
    for item in listed:
        if not isinstance(item, dict):
            raise PivError(f"gh api repos/{engine}/releases gave a list with something other than an object")
        if item.get("draft") or item.get("prerelease"):
            continue
        tag = item.get("tag_name")
        if not isinstance(tag, str) or not init.REF.fullmatch(tag):
            raise PivError(f"a release of {engine} has no usable tag name")
        sha = gh.api_json(f"repos/{engine}/commits/{tag}").get("sha")
        if not isinstance(sha, str) or not init.SHA.fullmatch(sha):
            raise PivError(f"the tag {tag} of {engine} is not a commit")
        pins.append((tag, sha))
    return pins


def pin(gh: Gh, repo: str, releases: ReleaseList) -> Finding:
    """The caller's pin against its engine's releases: the latest one, an older one, or none of them.

    A caller that is missing or not pinned is the Caller check's finding, so this check says it skipped rather than
    reporting the same problem twice. A release list that cannot be read is unknown, because the pin is not confirmed.
    """
    try:
        text, missing = read_caller(gh, repo)
    except PivError:
        return skipped("pin: the caller could not be read, so the pin is not compared (see the Caller line)")
    if missing or text is None:
        return skipped("pin: the caller has no pin to compare (see the Caller line)")
    flaw, sha, engine = caller_flaw(text)
    if flaw or not sha or not engine:
        return skipped("pin: the caller has no pin to compare (see the Caller line)")
    try:
        pins = releases.for_engine(engine)
    except PivError as err:
        detail = f" (HTTP {err.status})" if isinstance(err, GhFailed) and err.status else ""
        return unknown(f"pin: the releases of {engine} could not be read{detail}, so the pin is not compared")
    if not pins:
        return unknown(f"pin: {engine} has no release, so the pin is not compared")
    latest_tag, latest_sha = pins[0]
    shown = sha[:12]
    if sha == latest_sha:
        return ok(f"pin: {shown} (release {latest_tag})")
    if any(released == sha for _, released in pins[1:]):
        return problem(
            f"pin: {shown} (behind: latest is {latest_tag} at {latest_sha[:12]}; run piv upgrade {repo})",
            f"gh piv upgrade {repo}",
        )
    return problem(f"pin: {shown} (not a release commit)", f"gh piv upgrade {repo}")


# The names a caller's workflow_run watches: read by init, which writes them, so the two cannot disagree on the syntax.
workflow_run_watches = init.caller_workflows


def trigger(gh: Gh, repo: str) -> Finding:
    """The red-main trigger: the caller's workflow_run must watch at least one workflow, or a red main starts no incident."""
    try:
        text, missing = read_caller(gh, repo)
    except PivError:
        return skipped("Trigger: the caller could not be read, so the red-main trigger is not checked (see the Caller line)")
    if missing or text is None or caller_flaw(text)[0]:
        return skipped("Trigger: the caller is not usable, so the red-main trigger is not checked (see the Caller line)")
    try:
        watched = workflow_run_watches(text)
    except PivError as err:
        # A list piv cannot read is a problem, never an empty list: the trigger may watch a workflow this reading cannot see.
        return problem(f"Trigger: {err}", f"edit the workflow_run list in {init.WORKFLOW_PATH}, then run gh piv doctor {repo} again")
    if not watched:
        return problem(
            "Trigger: the caller's workflow_run watches no workflow, so a red main starts no incident",
            f"run gh piv init {repo} --check {CHECK_HINT} --update after adding your CI workflow, or --no-ci to leave the trigger off",
        )
    # One read of the repo's workflows: a name the caller watches that the repo does not have starts no incident either.
    existing = init.ci_workflows(gh, repo)
    absent = [name for name in watched if name not in existing]
    if absent:
        return problem(
            f"Trigger: the red-main trigger names a workflow that does not exist: {', '.join(shown(name) for name in absent)}",
            f"run gh piv init {repo} --check {CHECK_HINT} --update to write the names of the repo's workflows",
        )
    return ok(f"Trigger: the red-main trigger watches {', '.join(shown(name) for name in watched)}")


class Account:
    """Your login and the owners you named with --mine, read once per doctor invocation: the Personal keys check compares
    each repo's owner with them, through init.foreign, the comparison init uses too."""

    def __init__(self, gh: Gh, mine: Sequence[str] = ()):
        self.gh = gh
        self.mine = tuple(mine)
        self._login: str | None = None

    def login(self) -> str:
        if self._login is None:
            self._login = init.login_of(self.gh)
        return self._login


def personal_keys(gh: Gh, repo: str, account: Account) -> Finding:
    """A repo you do not own must hold none of your personal keys: piv init sets them only on a repo you own (or --mine).

    A repo you own is skipped: the check does not apply to it. The owner's login is compared without case, as GitHub does.
    """
    login, _kind = owner_of(gh, repo)
    if not init.foreign(login, account.login(), account.mine):
        return skipped(f"Personal keys: {repo} is yours, so the personal keys do not apply")
    names = secret_names(gh, repo)  # one listing, then the comprehensions read it
    personal = [name for name in PERSONAL_HELD if name in names]
    endpoint = [name for name in ENDPOINT_SECRETS if name in names]
    held = personal + endpoint
    if held:
        return problem(
            f"Personal keys: {repo} belongs to {login}, not you, and holds your secrets ({', '.join(held)})",
            _held_fix(repo, personal, endpoint),
        )
    return ok(f"Personal keys: {repo} belongs to {login}, not you, and holds none of your secrets")


def _held_fix(repo: str, personal: list[str], endpoint: list[str]) -> str:
    """The fix for a foreign repo holding yours: rotate what was exposed, remove init's secrets, and set them again only with
    the flag that allows it. The endpoint pair is replaced by piv kaggle rotate, which never writes a repo you do not own."""
    rotate = f"rotate {', '.join(personal)}, " if personal else ""
    replace = "piv kaggle rotate for the endpoint key, " if endpoint else ""
    flags = " or ".join(
        flag for flag, names in (("--allow-personal-keys", personal), ("--allow-shared-kaggle", endpoint)) if names
    )
    return f"{rotate}{replace}then piv remove {repo} --yes and piv init without {flags}"


def secret_names(gh: Gh, repo: str) -> set[str]:
    """The repo's secret names. A list cut short is refused: a personal name past the first page would read as absent."""
    answer = gh.api_json(f"repos/{repo}/actions/secrets?per_page=100")
    listed = answer.get("secrets")
    if not isinstance(listed, list):
        raise PivError(f"gh api repos/{repo}/actions/secrets gave no secret list. {ANSWER_NEXT_STEP}")
    if answer.get("total_count", 0) > len(listed):
        raise PivError(
            f"{repo} has {answer['total_count']} secrets, and doctor reads the first {len(listed)} only, so it cannot tell "
            "whether one of your personal keys is among the rest: check the repo's secrets on GitHub, then run piv doctor again"
        )
    return {item.get("name") for item in listed if isinstance(item, dict)}


def secrets(gh: Gh, repo: str) -> list[Finding]:
    """Names only: GitHub never returns a secret's value, so this says which are set, not what they hold."""
    names = secret_names(gh, repo)
    model = [name for name in MODEL_KEYS if name in names]
    findings = []
    if model:
        findings.append(ok(f"Secrets: a model key is set ({', '.join(model)})"))
    else:
        findings.append(org_model_key(gh, repo))
    if (init.KAGGLE_URL in names) != (init.KAGGLE_KEY in names):
        present, absent = (
            (init.KAGGLE_URL, init.KAGGLE_KEY) if init.KAGGLE_URL in names else (init.KAGGLE_KEY, init.KAGGLE_URL)
        )
        findings.append(
            problem(
                f"Secrets: {present} is set but {absent} is not",
                f"set {absent} in your environment, then run gh piv init {repo} --check {CHECK_HINT}",
            )
        )
    return findings


MODEL_KEY_FIX = (
    "export a model key such as CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY, "
    "then run gh piv init {repo} --check {hint}"
)


def org_model_key(gh: Gh, repo: str) -> Finding:
    """The fallback when the repo has no model key of its own: an organization secret the repo can read counts.

    If the organization's secrets cannot be read, that is unknown, because a key may be there.
    """
    login, kind = owner_of(gh, repo)
    fix = MODEL_KEY_FIX.format(repo=repo, hint=CHECK_HINT)
    if kind != "Organization":
        return problem("Secrets: no repo-level model key is set, so no preset can build", fix)
    try:
        visible = organization_model_keys(gh, login, repo)
    except PivError as err:
        detail = f" (HTTP {err.status})" if isinstance(err, GhFailed) and err.status else ""
        return unknown(
            f"Secrets: no repo-level model key is set, and the organization's secrets could not be read{detail}, "
            "so an organization key is not ruled out"
        )
    if visible:
        return ok(f"Secrets: a model key is set at the organization ({', '.join(visible)}), which {repo} can use")
    return problem(f"Secrets: no repo-level model key is set, and no organization model key is visible to {repo}", fix)


def owner_of(gh: Gh, repo: str) -> tuple[str, object]:
    owner = gh.api_json(f"repos/{repo}").get("owner")
    if not isinstance(owner, dict) or not isinstance(owner.get("login"), str):
        raise PivError(f"gh api repos/{repo} gave no owner. {ANSWER_NEXT_STEP}")
    if not init.OWNER.fullmatch(owner["login"]):
        raise PivError(f"gh api repos/{repo} gave an owner name this check will not put in a path")
    return owner["login"], owner.get("type")


def organization_model_keys(gh: Gh, org: str, repo: str) -> list[str]:
    """The organization's model keys this repo can read. A "selected" secret counts only if the repo is in its list."""
    listed = gh.api_json(f"orgs/{org}/actions/secrets?per_page=100")
    items = listed.get("secrets")
    if not isinstance(items, list):
        raise PivError(f"gh api orgs/{org}/actions/secrets gave no secret list")
    if listed.get("total_count", 0) > len(items):
        raise PivError(f"{org} has more than 100 secrets, and doctor reads the first 100 only: set the model key on the repo, or check the organization's secrets on GitHub, then run `piv doctor OWNER/REPO` again")
    visible = []
    for item in items:
        if not isinstance(item, dict) or item.get("name") not in MODEL_KEYS:
            continue
        name, visibility = item["name"], item.get("visibility")
        selected = visibility == "selected" and repo.lower() in selected_repos(gh, org, name)
        if visibility in ("all", "private") or selected:
            visible.append(name)
        elif visibility != "selected":
            raise PivError(f"{org} has a secret with a visibility this check does not know")
    return visible


def selected_repos(gh: Gh, org: str, name: str) -> set[str]:
    """The lower-cased full names of the repos an organization secret is selected for."""
    path = f"orgs/{org}/actions/secrets/{name}/repositories?per_page=100"
    answer = gh.api_json(path)
    listed = answer.get("repositories")
    if not isinstance(listed, list):
        raise PivError(f"gh api {path} gave no repository list")
    if answer.get("total_count", 0) > len(listed):
        raise PivError("more than 100 repos are selected for an organization secret; doctor reads the first 100")
    return {str(item.get("full_name") or "").lower() for item in listed if isinstance(item, dict)}


def minutes(gh: Gh, repo: str) -> Finding:
    info = gh.api_json(f"repos/{repo}")
    if info.get("private") is not True:
        return skipped("Actions minutes: public repo, so runs are free")
    owner = info.get("owner")
    if not isinstance(owner, dict) or not isinstance(owner.get("login"), str):
        raise PivError(f"gh api repos/{repo} gave no owner. {ANSWER_NEXT_STEP}")
    kind = "orgs" if owner.get("type") == "Organization" else "users"
    try:
        answer = gh.api_json(f"{kind}/{owner['login']}/settings/billing/actions")
    except PivError as err:
        detail = f" (HTTP {err.status})" if isinstance(err, GhFailed) and err.status else ""
        return unknown(
            f"Actions minutes: could not be read{detail}; the billing endpoint is unverified, "
            "so minutes are not checked"
        )
    included, used = answer.get("included_minutes"), answer.get("total_minutes_used")
    if not (isinstance(included, int) and isinstance(used, int)):
        return unknown(
            "Actions minutes: the billing answer has no minute counts; the billing endpoint is unverified, "
            "so minutes are not checked"
        )
    if included - used <= 0:
        return problem(
            f"Actions minutes: none included left ({used} of {included} used; the billing endpoint is unverified)",
            "add minutes or a spending limit in GitHub billing, or run the factory on your own runner "
            f"({init.RUNNER_VARIABLE}=self-hosted)",
        )
    return ok(f"Actions minutes: {included - used} of {included} included minutes left (billing endpoint unverified)")


def runner(gh: Gh, repo: str) -> Finding:
    if init.variable_value(gh, repo, init.RUNNER_VARIABLE) != "self-hosted":
        return skipped(f"Runner: GitHub-hosted runners ({init.RUNNER_VARIABLE} is not self-hosted)")
    # engine/where.py: a public repo uses the runner only for trusted work, and only with PIVOTAL_RUNNER_PUBLIC=trusted-only.
    if gh.api_json(f"repos/{repo}").get("private") is not True and (
        init.variable_value(gh, repo, "PIVOTAL_RUNNER_PUBLIC") != "trusted-only"
    ):
        return skipped(
            f"Runner: GitHub-hosted runners (the repo is public and PIVOTAL_RUNNER_PUBLIC is not trusted-only, "
            f"so {init.RUNNER_VARIABLE} is not used)"
        )
    listed = gh.api_json(f"repos/{repo}/actions/runners?per_page=100").get("runners")
    if not isinstance(listed, list):
        raise PivError(f"gh api repos/{repo}/actions/runners gave no runner list")
    online = [item for item in listed if isinstance(item, dict) and item.get("status") == "online"]
    if online:
        return ok(f"Runner: {len(online)} self-hosted runner online")
    return problem(
        f"Runner: no self-hosted runner is online for {repo}, so its jobs would wait",
        f"start the self-hosted runner service on the machine that serves {repo}",
    )


ACCOUNT_USERNAME = "KAGGLE_USERNAME"  # the repo's own Kaggle account: its name and its key, both secrets
ACCOUNT_KEY = "KAGGLE_KEY"  # the account's key, not the endpoint's (init.KAGGLE_KEY is PIVOTAL_KAGGLE_KEY)


def kaggle_account(repo: str, names: set[str]) -> Finding:
    """Which Kaggle account the repo holds, by presence of its two secrets. GitHub returns no value, so the name is never
    shown: a repo with both has an account, and the line says so. A repo with neither has none, and says so plainly."""
    user, key = ACCOUNT_USERNAME in names, ACCOUNT_KEY in names
    if user and key:
        return ok(f"Kaggle account: {repo} has its own Kaggle account ({ACCOUNT_USERNAME} and {ACCOUNT_KEY} are set; "
                  "their values are secrets and are not shown)")
    if user or key:
        # Said plainly, not as a problem: the Secrets and Personal keys checks already hold a lone one of these two names
        # to their own rules, and a repo with one still has no account that models-up can use.
        present, absent = (ACCOUNT_USERNAME, ACCOUNT_KEY) if user else (ACCOUNT_KEY, ACCOUNT_USERNAME)
        return skipped(f"Kaggle account: {present} is set but {absent} is not, so {repo} has no usable Kaggle account "
                       "(models-up needs both)")
    if init.KAGGLE_URL in names:
        return skipped(f"Kaggle account: {repo} has none ({ACCOUNT_USERNAME} and {ACCOUNT_KEY} are not set), so its "
                       "models-up job can reuse a live kernel but cannot start one")
    return skipped(f"Kaggle account: {repo} has none ({ACCOUNT_USERNAME} and {ACCOUNT_KEY} are not set), and it uses no "
                   "Kaggle endpoint")


def kaggle(gh: Gh, repo: str, env: Mapping[str, str]) -> list[Finding]:
    """The account line for every repo. The endpoint is checked only for a repo that has the endpoint secret, and its
    quota is not readable, so that is unknown. The kernel is the environment's account's, so it is checked only for a
    repo that holds its own account: a kernel of another account says nothing about this repo's models-up job."""
    names = secret_names(gh, repo)
    account = kaggle_account(repo, names)
    if init.KAGGLE_URL not in names:
        return [account]
    user = env.get("KAGGLE_USERNAME", "").strip()
    if ACCOUNT_USERNAME not in names:
        status = unknown(f"Kaggle: {repo} holds no {ACCOUNT_USERNAME}, so its kernel is not checked (models-up starts the "
                         "kernel with the repo's own account)")
    elif user:
        status = kernel_status(f"{user}/{KERNEL}", env)
    else:
        status = unknown(f"Kaggle: {ACCOUNT_USERNAME} is not in your environment, so the kernel's name is unknown")
    return [
        account,
        status,
        unknown("Kaggle quota: the Kaggle CLI shows no GPU quota; a refused push shows in the run report"),
        endpoint_probe(env),
    ]


def kernel_status(kernel: str, env: Mapping[str, str]) -> Finding:
    """The kernel's state, read from kaggle's output by its word.

    Nothing kaggle prints is echoed, and the kernel is named only as KERNEL of the KAGGLE_USERNAME account: its name is
    the environment's value, a secret's value, so no finding shows it.
    """
    binary = env.get("PIV_KAGGLE") or "kaggle"
    kaggle_env = {key: value for key, value in env.items() if key in KAGGLE_ENV or key.startswith("KAGGLE")}
    what = f"the {KERNEL} kernel of the {ACCOUNT_USERNAME} account"
    try:
        done = subprocess.run(
            [binary, "kernels", "status", kernel],
            capture_output=True,
            text=True,
            check=False,
            env=kaggle_env,
            timeout=KAGGLE_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return unknown("Kaggle: kaggle is not installed here, so the kernel is not checked")
    except (OSError, subprocess.TimeoutExpired):
        return problem(
            f"Kaggle: could not run kaggle for {what}",
            "check that kaggle runs here, then run piv doctor again",
        )
    if done.returncode != 0:
        return problem(
            f"Kaggle: could not read the kernel (exit {done.returncode})",
            "check KAGGLE_USERNAME and KAGGLE_KEY in your environment, and that the kernel exists on kaggle.com, "
            "then run piv doctor again",
        )
    match = KERNEL_STATUS.search(done.stdout + done.stderr)
    state = match.group(1).lower() if match else ""
    if state in ("queued", "running"):
        return ok(f"Kaggle: {what} is {state} (another run may be using it)")
    if state == "complete":
        return ok(f"Kaggle: {what} is complete, so it is idle")
    if state == "error":
        return problem(
            f"Kaggle: {what} ended in error",
            "open the kernel's log on kaggle.com; the next Kaggle run can start it again",
        )
    return problem(
        f"Kaggle: {what} has a status this check does not expect",
        f"run kaggle kernels status <your {ACCOUNT_USERNAME}>/{KERNEL} and read its output",
    )


def claude_probe(env: Mapping[str, str], enabled: bool) -> Finding:
    """One request with max_tokens 1, for the local ANTHROPIC_API_KEY, and only when asked: it is a paid call.

    The stored value is never readable, so this probes the local one. Redirects are refused (see http_answer).
    """
    if not enabled:
        return unknown(
            "Claude token: not probed (pass --probe-claude for one paid one-token call with ANTHROPIC_API_KEY)"
        )
    key = env.get("ANTHROPIC_API_KEY", "")
    if not key.strip():
        if env.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip():
            return unknown(
                "Claude token: CLAUDE_CODE_OAUTH_TOKEN is not probed from here "
                "(a subscription token belongs to Claude Code)"
            )
        return unknown("Claude token: no ANTHROPIC_API_KEY in your environment to probe")
    body = {"model": PROBE_MODEL, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]}
    request = urllib.request.Request(
        ANTHROPIC_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"content-type": "application/json", "anthropic-version": ANTHROPIC_VERSION, "x-api-key": key},
        method="POST",
    )
    answer = http_answer(request)
    if answer is None:
        return unknown("Claude API: could not reach the Claude API, so the key was not tested")
    if answer.status == 200:
        return ok("Claude API key accepted (the local value, one-token probe)")
    if answer.status in (401, 403):
        return problem(
            f"Claude API key rejected (HTTP {answer.status}): the local value",
            "make a key at console.anthropic.com, export it as ANTHROPIC_API_KEY, "
            f"then run gh piv init REPO --check {CHECK_HINT}",
        )
    if answer.status == 404:
        return unknown(
            f"Claude token: probe model {PROBE_MODEL} was not found (HTTP 404), so the key was not tested; "
            "the probe model in piv may be out of date"
        )
    return unknown(f"Claude token: the probe answered HTTP {answer.status}, not 200, so the key was not confirmed")


def endpoint_probe(env: Mapping[str, str]) -> Finding:
    """The Kaggle endpoint (an ngrok domain), probed with a GET and no key. Only a repo with that secret asks."""
    url = env.get(init.KAGGLE_URL, "").strip()
    if not url:
        return unknown(
            f"Endpoint: {init.KAGGLE_URL} is not in your environment, so the Kaggle endpoint is not probed "
            "(GitHub does not show secrets)"
        )
    if not url.startswith(("https://", "http://")):
        return problem(
            f"Endpoint: {init.KAGGLE_URL} in your environment is not an http(s) URL",
            f"set {init.KAGGLE_URL} to the ngrok domain's URL, then run piv doctor again",
        )
    answer = http_answer(urllib.request.Request(url.rstrip("/") + "/v1/models"))
    if answer is None:
        return problem(
            "Endpoint: the ngrok domain did not answer",
            "check the Kaggle kernel's status above, then run piv doctor again",
        )
    if answer.headers.get("ngrok-error-code") or answer.status == 404 or answer.status >= 500:
        return problem(
            f"Endpoint: the tunnel is up but the Kaggle kernel is not serving (HTTP {answer.status})",
            "check the kernel's log on kaggle.com, then run piv doctor again",
        )
    if answer.status in ENDPOINT_REACHABLE:
        return ok(f"Endpoint: answered HTTP {answer.status} (no key was sent)")
    return problem(
        f"Endpoint: answered HTTP {answer.status}, which is not a served API answer",
        f"check that {init.KAGGLE_URL} in your environment is the kernel's ngrok domain, then run piv doctor again",
    )


@dataclass(frozen=True)
class PresetEntry:
    spec: str
    vendor: str | None
    secrets: tuple[str, ...]  # any one of these names is the entry's door's key
    door: str = ""
    model: str = ""


class Refused(ValueError):
    """A preset route.parse_preset would refuse. The reason names no key, tier or spec of the preset: that text is the repo's."""


def shown_spec(spec: str) -> str:
    """A model spec as a verdict line may print it: as it is when SPEC_SAFE allows it, else ascii(), so no control or bidi character reaches the terminal."""
    return spec if SPEC_SAFE.fullmatch(spec) else ascii(spec)


def shown(text: str) -> str:
    """Any other name a line prints (a workflow name): as it is when it is printable ASCII, else ascii()."""
    return text if text.isascii() and text.isprintable() else ascii(text)


@dataclass(frozen=True)
class PresetEntries:
    """A preset's build and review entries, or ``unread``: why there is no preset doctor can read."""

    build: tuple[PresetEntry, ...] = ()
    review: tuple[PresetEntry, ...] = ()
    unread: str | None = None
    unmeasured: tuple[str, ...] = ()  # the entry specs the preset's measured list does not name, build first, each once
    experimental: str | None = None  # an experimental preset's Kaggle model (UNMEASURED); None for every other preset


@dataclass(frozen=True)
class Verdict:
    reasons: tuple[str, ...] = ()  # empty when ready

    @property
    def ready(self) -> bool:
        return not self.reasons

    def text(self) -> str:
        return "yes" if self.ready else f"no ({'; '.join(self.reasons)})"


def vendor_of(worker: str, model: str) -> str | None:
    """engine/route.py ``_vendor``: a fixed-door worker is its vendor, and pi and omp take the vendor from the model id."""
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


def preset_entry(spec: object) -> PresetEntry | None:
    """A tier entry as route.parse_entry and valid_spec read it, or None for a spec the engine would refuse."""
    match = ENTRY.fullmatch(spec) if isinstance(spec, str) else None
    if match is None or SPEC_SAFE.fullmatch(spec) is None:
        return None
    worker, door, model = match["worker"], match["door"], match["model"]
    if worker not in WORKER_DOORS or door not in WORKER_DOORS[worker]:
        return None
    if any(part in ("", ".", "..") for part in model.split("/")):
        return None
    return PresetEntry(spec, vendor_of(worker, model), DOOR_SECRETS[door], door, model)


def read_preset(data: object) -> dict[str, tuple[PresetEntry, ...]]:
    """The tiers of a parsed preset, checked in route.parse_preset's order: Refused, with the reason, when the engine refuses it."""
    if not isinstance(data, dict):
        raise Refused("it is not a JSON object")
    if set(data) - PRESET_KEYS:
        raise Refused("it has a key the engine does not read")
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise Refused("it needs a non-empty name")
    raw_tiers = data.get("tiers")
    if not isinstance(raw_tiers, dict):
        raise Refused("it needs a tiers object")
    if set(raw_tiers) - set(TIERS):
        raise Refused("it has a tier the engine does not read")
    if any(tier not in raw_tiers for tier in REQUIRED_TIERS):
        raise Refused("it is missing its build or review tier")
    tiers: dict[str, tuple[PresetEntry, ...]] = {}
    for tier, specs in raw_tiers.items():
        if not isinstance(specs, list) or not specs or not all(isinstance(spec, str) for spec in specs):
            raise Refused(f"its {tier} tier is not a non-empty list of entry strings")
        entries = [preset_entry(spec) for spec in specs]
        if any(entry is None for entry in entries):
            raise Refused(f"its {tier} tier has an entry the engine would refuse")
        tiers[tier] = tuple(entry for entry in entries if entry is not None)
    raw_kaggle = data.get("kaggle")
    if raw_kaggle is not None:
        if (
            not isinstance(raw_kaggle, dict)
            or set(raw_kaggle) != {"model"}
            or not isinstance(raw_kaggle["model"], str)
            or not KAGGLE_MODEL.fullmatch(raw_kaggle["model"])
        ):
            raise Refused('its kaggle is not an object with one valid model id, "model"')
        if any(entry.door == "kaggle" and entry.model != raw_kaggle["model"] for entries in tiers.values() for entry in entries):
            raise Refused("a kaggle entry is not the preset's kaggle model")
    raw_experimental = data.get("experimental")
    if raw_experimental is not None and not isinstance(raw_experimental, bool):
        raise Refused("its experimental is not true or false")
    if raw_experimental and raw_kaggle is None:
        raise Refused("an experimental preset names its kaggle model")
    raw_measured = data.get("measured")
    if raw_measured is not None:
        if (
            not isinstance(raw_measured, list)
            or not all(isinstance(spec, str) for spec in raw_measured)
            or len(set(raw_measured)) != len(raw_measured)
        ):
            raise Refused("its measured is not a list of distinct entry strings")
        specs = {entry.spec for entries in tiers.values() for entry in entries}
        if any(spec not in specs for spec in raw_measured):
            raise Refused("its measured names an entry that is not in a tier")
    return tiers


def preset_entries_of(data: object, source: str = "the preset file") -> PresetEntries:
    """The build and review entries of a parsed preset. A preset the engine would refuse is unread, and the reason names its source."""
    try:
        tiers = read_preset(data)
    except Refused as err:
        return PresetEntries(unread=f"{source} is not a preset the engine reads: {err}")
    measured = frozenset(data.get("measured") or ())  # read_preset has checked it: a list of entry specs in a tier
    specs = dict.fromkeys(entry.spec for tier in TIERS for entry in tiers[tier])
    experimental = data.get("kaggle", {}).get("model") if data.get("experimental") is True else None  # read_preset checked both
    return PresetEntries(tiers["build"], tiers["review"], unmeasured=tuple(spec for spec in specs if spec not in measured),
                         experimental=experimental)


def preset_entries(gh: Gh, repo: str) -> PresetEntries:
    """The repo's preset as the engine reads it (engine/plan.py load_preset): PIVOTAL_PRESET_JSON when it is set, else presets/NAME.json.

    The engine parses a non-empty PIVOTAL_PRESET_JSON before it looks at the name, so a refused one is refused whatever its
    name: it is unread, and there is no fallback. A valid one of another name is not used, and the file is read.
    Two repo variables are read here. A read that fails is unread (a reason for the verdict), never a problem line.
    """
    try:
        name = init.variable_value(gh, repo, init.VAR_PRESET)
        custom = init.variable_value(gh, repo, init.VAR_PRESET_JSON) if name else None
    except PivError:
        return PresetEntries(unread="the preset variables could not be read")
    if not name:
        return PresetEntries(unread=PRESET_UNSET)
    if init.PRESET.fullmatch(name) is None:
        return PresetEntries(unread=f"{init.VAR_PRESET} is not a preset name")
    if custom:
        try:
            candidate = json.loads(custom)
        except (ValueError, RecursionError):
            return PresetEntries(unread=f"{init.VAR_PRESET_JSON} is not valid JSON, so the engine refuses every run")
        read = preset_entries_of(candidate, init.VAR_PRESET_JSON)
        if read.unread or candidate["name"] == name:
            return read
    try:
        data = json.loads((PRESETS / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return PresetEntries(
            unread=f"no preset named {name}: {init.VAR_PRESET_JSON} has none and presets/{name}.json is not shipped"
        )
    if isinstance(data, dict) and "lines" in data:
        return PresetEntries(unread=f"presets/{name}.json has lines, which belong in {init.VAR_PRESET_JSON}")
    return preset_entries_of(data, f"presets/{name}.json")


def secret_names_or_none(gh: Gh, repo: str) -> frozenset[str] | None:
    """The repo's secret names for the verdict, or None when they cannot be read (the verdict then says so)."""
    try:
        return frozenset(secret_names(gh, repo))
    except PivError:
        return None


def _find(findings: Sequence[Finding], label: str) -> Finding | None:
    """The finding a check printed, by its label: a line starts ``Label:`` (a read failure keeps the label too)."""
    prefix = label.lower() + ":"
    return next((finding for finding in findings if finding.text.lower().startswith(prefix)), None)


def _passes(findings: Sequence[Finding], label: str) -> bool:
    line = _find(findings, label)
    return line is not None and line.status == "ok"


def _check_reasons(findings: Sequence[Finding]) -> list[str]:
    """What the checks say is missing. Only an ok line passes: a skipped, unknown or absent line is not confirmed, except
    Personal keys, where skipped is the owned repo's pass (the check does not apply to a repo you own)."""
    reasons = []
    if not _passes(findings, "Caller"):
        reasons.append("no caller pinned to an engine release, see Caller")
    if not _passes(findings, "Pin"):
        reasons.append("the caller's pin is not confirmed as a release, see Pin")
    if not _passes(findings, "Actions"):
        reasons.append("Actions is not confirmed enabled, see Actions")
    level = _find(findings, "Level")
    if level is None or level.status != "ok":
        if level is not None and level.status == "problem" and "needs a check command" in level.text:
            reasons.append(f"{init.VAR_CHECK} is not set, see Level")
        else:
            reasons.append("the level is not confirmed, see Level")
    elif level.text.startswith("Level: watch"):
        reasons.append(f"{init.VAR_CHECK} is not read at level watch, so it is not confirmed, see Level")
    if not _passes(findings, "Trigger"):
        trigger_line = _find(findings, "Trigger")
        if trigger_line is not None and trigger_line.status == "problem" and "does not exist" in trigger_line.text:
            reasons.append("the red-main trigger names a workflow that does not exist, see Trigger")
        elif trigger_line is not None and trigger_line.status == "problem" and "piv cannot read" in trigger_line.text:
            reasons.append("the red-main trigger's workflow_run list is not one piv can read, see Trigger")
        elif trigger_line is not None and trigger_line.status == "problem":
            reasons.append("the red-main trigger watches no workflow, see Trigger")
        else:
            reasons.append("the red-main trigger is not confirmed, see Trigger")
    # Personal keys is the owner check too: skipped means the repo is yours, and ok means it holds none of your keys.
    personal = _find(findings, "Personal keys")
    if personal is None or personal.status not in ("ok", "skipped"):
        if personal is not None and personal.status == "problem" and "holds your secrets" in personal.text:
            reasons.append("your secret is set on a repo you do not own, see Personal keys")
        else:
            reasons.append("the repo's owner is not confirmed, see Personal keys")
    return reasons


def _preset_reasons(preset: PresetEntries, secret_set: frozenset[str] | None) -> list[str]:
    if preset.unread:
        return [preset.unread]
    if secret_set is None:
        return ["the repo's secret names could not be read"]
    first = preset.build[0]
    if not set(first.secrets) & secret_set:
        return [f"the first build entry {shown_spec(first.spec)} has no secret set in the repo (one of {', '.join(first.secrets)})"]
    return []


def _reviewer_reasons(preset: PresetEntries, secret_set: frozenset[str] | None) -> list[str]:
    """The land rule, as engine/route.py cross_vendor_problems holds it: EVERY build entry needs a review entry of another
    vendor, with its secret in the repo. A preset with one build entry keeps the first-entry wording."""
    if preset.unread or secret_set is None:
        return []  # the prepare reasons already say so
    reasons = []
    for builder in preset.build:
        if builder.vendor is None:
            who = "the first build entry" if len(preset.build) == 1 else "build entry"
            reasons.append(f"{who} {shown_spec(builder.spec)} has no known vendor, so no reviewer can be shown to differ")
        elif not any(r.vendor and r.vendor != builder.vendor and set(r.secrets) & secret_set for r in preset.review):
            # one reviewer of another vendor serves every builder of this vendor, so the reason names the vendor once
            reasons.append(f"no review entry of another vendor than {builder.vendor} has its secret set in the repo")
    return list(dict.fromkeys(reasons))


def readiness(
    findings: Sequence[Finding], preset: PresetEntries, secret_set: frozenset[str] | None
) -> tuple[Verdict, Verdict]:
    """(ready for prepare, ready for land), each with the reasons it is no. Pure: no read happens here.

    prepare needs every ok line the checks print for the caller, the pin, Actions, the level with PIVOTAL_CHECK, the red-main
    trigger and the owner, no other problem line, and a preset whose first build entry has its secret set in the repo. land
    needs all of that and a reviewer of another vendor for every build entry (the reviewer rule above). Nothing is probed,
    so a model is never called.
    """
    prepare = _check_reasons(findings) + _problem_reasons(findings) + _preset_reasons(preset, secret_set)
    land = prepare + _reviewer_reasons(preset, secret_set)
    return Verdict(tuple(prepare)), Verdict(tuple(land))


# The labels _check_reasons already reads. Any other problem line adds its own reason, so a problem is never a yes.
RULE_LABELS = frozenset({"Actions", "Caller", "Level", "Personal keys", "Pin", "Trigger"})


def _problem_reasons(findings: Sequence[Finding]) -> list[str]:
    """One reason per other problem line, named by its label: Runner, Secrets, Kaggle and the rest decide no for both verdicts."""
    labels = dict.fromkeys(label for label in (_label(f) for f in findings if f.status == "problem") if label not in RULE_LABELS)
    return [f"{label} has a problem, see {label}" for label in labels]


def _label(finding: Finding) -> str:
    """The label a check prints before its colon: every check line starts ``Label:``."""
    return finding.text.split(":", 1)[0]


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Message


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not a place to follow: a key header must never reach another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


def http_answer(request: urllib.request.Request) -> Answer | None:
    """The status and headers of the HTTP answer, or None when no answer came. The body is never read."""
    try:
        with _OPENER.open(request, timeout=HTTP_TIMEOUT_SECONDS) as answer:
            return Answer(answer.status, answer.headers)
    except urllib.error.HTTPError as err:
        return Answer(err.code, err.headers)
    except (urllib.error.URLError, OSError, ValueError):
        return None
