"""piv now and piv digest (F7): what is going on across the managed repos, read through gh.

Nothing is kept between runs; each run reads GitHub afresh. A repo is read whole or not at all. When any of
its reads fails, or GitHub answers with something that cannot be read or counted, the repo is unreadable: its
items are dropped, it is named with the reason, and the command exits 1. So an unreadable repo is never shown
as quiet. The issues and pull requests of up to GRAPHQL_REPOS repos come in one GraphQL request; the runs come
from `gh run list`, one call per repo, because GitHub's GraphQL has no workflow-run field.

JSON is one document, printed with indent 2, whose "schema" is SCHEMA (2). piv now --json and piv digest --json
each print one. A field added, renamed, removed or retyped changes the document: SCHEMA moves on, and
test/test_status.py gets a new frozen field list for it. The old lists stay, so the change is visible in review.

piv digest --json:

    schema            int    SCHEMA
    repos_checked    int    repos read, readable or not
    repos_unreadable  int    repos that could not be read; their items are dropped
    unreadable        list   {repo: str, reason: str}, one per unreadable repo
    note              str    the search-lag note
    new_issues        list   item: issues opened within --since
    red_mains         list   item: the newest completed run of each workflow on the default branch, if it is red
    ready_prs         list   item: open, non-draft pivotal/ branches
    blocked           list   item: open pivotal:blocked issues
    watchdog          dict   no_run, building_without_run and queued_too_long, each a list of item
    runner_minutes    dict   note: str, the estimate's note; repos: list of minutes row, one per readable repo;
                             total: dict of minutes, hosted, self_hosted, runs and unfinished for the window

    minutes row       {repo: str, minutes: int, hosted: int, self_hosted: int, runs: int, unfinished: int}
    item              {repo: str, kind: str, number: int, title: str, url: str, detail: str}
                      kind is "issue", "pr" or "run"; number is an issue or pull request number, or a run's id

piv now --json: the counts of the headline and the repo line of the text, and the unreadable repos it names.

    schema            int    SCHEMA
    repos_checked     int    repos read, readable or not
    repos_unreadable  int    repos that could not be read
    unreadable        list   {repo: str, reason: str}, one per unreadable repo
    agents_working    int    in-progress pivotal runs: the headline's "agents working for you right now"
    ready             int    open pivotal:ready issues: the headline's "ready for you"
    landed_today      int    pivotal:landed issues closed on the UTC day: the headline's "landed today (UTC)"
    note              str    the search-lag note

When the preflight fails (a --since out of range, an owner or repo that is not valid, or a repo search that fails),
the document is instead {schema: int, repos_checked: 0, repos_unreadable: 0, unreadable: [], error: str}, and the
command exits non-zero. digest and now both print this document.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

from . import init
from .gh import ANSWER_NEXT_STEP, Gh, PivError

TOPIC = "pivotal"
LIMIT = 1000  # the most items one list call returns; a full page could be cut short, so it is refused
MAIN_RUNS = 100  # the newest runs on the default branch, read for the red-main check
WATCHDOG_MINUTES = 15  # F7: a pivotal issue with no run, a building label with no run, or a run queued that long
NEW_HOURS = 24  # the default window for "new issues" in the digest
SCHEMA = 2  # the version of the JSON documents (now and digest); their field lists are frozen in test_status.py
MAX_HOURS = 24 * 365  # the widest --since; a larger number overflows the date arithmetic
WORKFLOW = "pivotal"  # the caller's workflow name (templates/caller.yml); its run-name is pivotal-issue-N
RUN_TITLE = re.compile(r"pivotal-issue-(\d+)\Z")
PIVOTAL_RUNS = 200  # the newest pivotal runs read to tell whether an issue ever got a run
JOBS_PER_PAGE = 100  # the jobs of one run, in one answer: a run with more is refused (run-cost-line)
# The runner minutes rule is engine/report.py's (job_minutes, minutes_line): the two packages do not import each other, so
# the rule is written twice and test_status checks the two on the same answers. Change one, change both.
JOBS_MAX = 512 * 1024  # bytes of one jobs answer, as report.py reads it
JOB_NAME_MAX = 200
JOB_LABEL_MAX = 100
REPORT_JOB = "report"
HOSTED_RUNNER = "GitHub Actions"
JOB_MAX_TIME = timedelta(days=35)  # GitHub's longest run of one job: a longer one is not a real run, so the answer is unknown (F5)
HOSTED_LABEL = "ubuntu"
MINUTES_NOTE = ("estimated; excludes each run's report job; hosted minutes are the billed ones (each job rounded up to a whole "
                "minute), self-hosted minutes are not billed")
SEARCH_NOTE = (  # printed in both texts and kept as the JSON key "note"
    "note: issue and pull request lists are read from GitHub's GraphQL API; a repo found by --owner comes from a search, "
    "which can lag a few minutes"
)
STATUS_LABELS = frozenset({"pivotal:building", "pivotal:ready", "pivotal:landed", "pivotal:blocked"})
RED_CONCLUSIONS = ("failure", "timed_out", "startup_failure")
RUN_FIELDS = "databaseId,displayTitle,url,workflowName,conclusion,status,createdAt"
NOW_SECTIONS = ("building", "ready", "landed")
# GraphQL. Checked 2026-11-22 against the installed gh 2.87.3 binary, whose own queries use issues(states:),
# pullRequests(states:), labels(first:){nodes{name}}, defaultBranchRef{name}, hasNextPage, closedAt, headRefName and
# isDraft. Its queries reach a workflow run only as checkSuite{workflowRun{...}} under a check run, so GraphQL offers no
# repository-level run list to batch: the runs stay on `gh run list`. The orderBy argument and the labels filter are
# GitHub's public GraphQL schema as the author read it on that day; neither was re-read from a live endpoint.
GRAPHQL_REPOS = 50  # the repos one request reads, each under its own alias (r0, r1, ...)
PAGE = 100  # the first: of each issues and pullRequests connection; a page cut short is refused, never counted short
# The first: of an issue's labels, read for the status-label check. GitHub counts a nested connection as first x first:
# 50 repos x (100 issues + 100 x 50 labels) is 255,000 nodes, under its 500,000 limit; 100 labels would be 505,000.
LABEL_PAGE = 50
ISSUE_NODE = "number title url createdAt closedAt updatedAt"
DIGEST_SECTIONS = (
    "new_issues",
    "red_mains",
    "ready_prs",
    "blocked",
    "no_run",
    "building_without_run",
    "queued_too_long",
    "runner_minutes",
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Item:
    repo: str
    kind: str  # "issue", "pr" or "run"
    number: int  # an issue or pull request number, or a run's database id
    title: str
    url: str
    detail: str = ""


@dataclass(frozen=True)
class Unreadable:
    repo: str
    reason: str


@dataclass(frozen=True)
class Outcome:
    repos: list[str]
    unreadable: list[Unreadable]
    items: dict[str, list]  # section name to its items of the readable repos: an Item, or a RepoMinutes for runner_minutes


def managed(gh: Gh, owner: str | None, named: list[str]) -> list[str]:
    """The repos to read: every named repo, and the repos of OWNER with the pivotal topic.

    The input is checked before gh runs. The search can lag, so a named repo is read even when the search misses it.
    """
    for repo in named:
        if not init.valid_repo(repo):
            raise PivError(f"--repo must be OWNER/NAME, for example 0xctx/piv-sandbox, not {repo!r}", 2)
    if owner is not None and not init.OWNER.fullmatch(owner):
        raise PivError(f"--owner must be a GitHub login, not {owner!r}", 2)
    if owner is None and not named:
        raise PivError(
            "name the repos to read: --owner OWNER (the repos with the pivotal topic) or --repo OWNER/NAME", 2
        )
    found = {repo.casefold(): repo for repo in reversed(named)}
    if owner is not None:
        answer = gh.run(
            "search", "repos", "--owner", owner, "--topic", TOPIC, "--json", "fullName", "--limit", str(LIMIT)
        )
        rows = _parse(answer)
        if len(rows) >= LIMIT:
            raise PivError(f"{owner} has {LIMIT} or more repos with the {TOPIC} topic; name them with --repo instead")
        for row in rows:
            name = _text(row, "fullName")
            found.setdefault(name.casefold(), name)
    if not found:
        raise PivError(f"no managed repos: {owner} has none with the {TOPIC} topic, and no --repo was given")
    return sorted(found.values(), key=str.casefold)


def collect(repos: list[str], sections: tuple[str, ...], read: Callable[[str], dict[str, list[Item]]]) -> Outcome:
    """Read each repo. A repo whose read raises is unreadable, and nothing it read is kept."""
    items: dict[str, list[Item]] = {section: [] for section in sections}
    unreadable: list[Unreadable] = []
    for repo in repos:
        try:
            got = read(repo)
        except PivError as err:
            unreadable.append(Unreadable(repo, str(err)))
            continue
        except Exception as err:  # a repo whose read breaks in any way is unreadable, never lost or quiet
            unreadable.append(Unreadable(repo, f"unexpected {type(err).__name__} while reading"))
            continue
        for section in sections:
            items[section].extend(got[section])
    return Outcome(repos, unreadable, items)


def read_now(gh: Gh, repo: str, today: str, graph: Graph | PivError) -> dict[str, list[Item]]:
    found = _checked(graph)
    return {
        "building": [_run_item(repo, row) for row in _pivotal(_runs(gh, repo, "--status", "in_progress", *_WF))],
        "ready": [_item(repo, row) for row in _whole(found.pages["ready"], "pivotal:ready issues")],
        "landed": [_item(repo, row) for row in _landed_on(found.pages["landed"], today)],
    }


def read_digest(gh: Gh, repo: str, now: datetime, hours: int, graph: Graph | PivError) -> dict[str, list[Item]]:
    found = _checked(graph)
    since = now - timedelta(hours=hours)
    cutoff = now - timedelta(minutes=WATCHDOG_MINUTES)

    new = [
        _item(repo, row)
        for row in _newest_first(found.pages["new"], "createdAt", since, "open issues")
        if _when(row, "createdAt") >= since
    ]
    building = _whole(found.pages["building"], "pivotal:building issues")
    # Runs stay on gh run list: a workflow run reaches GraphQL only under a check run's check suite
    # (checked 2026-11-22).
    queued = _pivotal(_runs(gh, repo, "--status", "queued", *_WF))
    active = queued + _pivotal(_runs(gh, repo, "--status", "in_progress", *_WF))
    recent = _pivotal(_runs(gh, repo, *_WF, limit=PIVOTAL_RUNS))
    seen = _issue_numbers(active + recent)
    working = _issue_numbers(active)

    # An issue with the pivotal label and no status label is flagged when no pivotal run names it. updatedAt only
    # delays the flag (the label's own time is not in the list), so a comment can hide a stuck issue for 15 minutes.
    no_run = [
        _item(repo, row, f"no run started; last changed {row['updatedAt']}")
        for row in _whole(found.pages["pivotal"], "pivotal issues")
        if not _labels(row) & STATUS_LABELS and _int(row, "number") not in seen and _when(row, "updatedAt") <= cutoff
    ]
    building_without_run = [
        _item(repo, row, "no pivotal run in progress or queued for this issue")
        for row in building
        if _int(row, "number") not in working
    ]

    queued_too_long = []
    for run in queued:
        started = _when(run, "createdAt")
        if started <= cutoff:
            minutes = int((now - started).total_seconds() // 60)
            detail = f"queued {minutes} min"
            queued_too_long.append(_item(repo, run, detail, kind="run", number="databaseId", title="displayTitle"))

    ready = [
        _item(repo, row, f"branch {row['headRefName']}", kind="pr")
        for row in _open_pulls(found.pages["pulls"])
        if _flag(row, "isDraft") is False and _text(row, "headRefName").startswith("pivotal/")
    ]
    return {
        "new_issues": new,
        "red_mains": _red_mains(gh, repo, found.branch),
        "ready_prs": ready,
        "blocked": [_item(repo, row) for row in _whole(found.pages["blocked"], "pivotal:blocked issues")],
        "no_run": no_run,
        "building_without_run": building_without_run,
        "queued_too_long": queued_too_long,
        "runner_minutes": [_runner_minutes(gh, repo, recent, since)],
    }


@dataclass(frozen=True)
class RepoMinutes:
    repo: str
    hosted: int  # whole minutes of the hosted jobs of the window's runs (billed)
    self_hosted: int  # whole minutes of the self-hosted jobs (not billed)
    runs: int  # the pivotal runs created in the window
    unfinished: int  # jobs with no completed time: counted as 0 and named by report.py, counted here

    @property
    def minutes(self) -> int:
        return self.hosted + self.self_hosted


def _runner_minutes(gh: Gh, repo: str, recent: list[dict], since: datetime) -> RepoMinutes:
    """The runner minutes of the pivotal runs created in the window, from one jobs read per run in the window.

    Two sources were weighed; the jobs were chosen. The report comments would need an issue-comment read for every issue that
    had a run in the window, and runs from before the line existed would have no comment to read. The runs' own jobs cost one
    read per run in the window, bounded by PIVOTAL_RUNS, and they are exact. The run list is the newest PIVOTAL_RUNS runs: when
    its oldest run is still in the window, runs were not read, so the repo is refused rather than counted short.
    """
    if len(recent) >= PIVOTAL_RUNS and _when(recent[-1], "createdAt") >= since:
        raise PivError(
            f"more than {PIVOTAL_RUNS} pivotal runs in the window, so their runner minutes cannot all be counted: "
            "read a shorter --since"
        )
    window = [run for run in recent if _when(run, "createdAt") >= since]
    hosted = self_hosted = unfinished = 0
    for run in window:
        run_id = _int(run, "databaseId")
        found = _job_minutes(gh.run("api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page={JOBS_PER_PAGE}"))
        if found is None:
            raise PivError(f"the jobs of run {run_id} cannot be read, or they are cut short. {ANSWER_NEXT_STEP}")
        run_hosted, run_self, names = found
        hosted += run_hosted
        self_hosted += run_self
        unfinished += len(names)
    return RepoMinutes(repo, hosted, self_hosted, len(window), unfinished)


def _job_stamp(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("time")
    when = datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError("zone")
    return when


def _job_minutes(text: str) -> tuple[int, int, tuple[str, ...]] | None:
    """(hosted minutes, self-hosted minutes, unfinished job names) of one run's jobs, or None when the answer is unreadable or
    cut short. The same rule as engine/report.py job_minutes: a job with no completed time is 0 and named; a job that never got
    a runner or was skipped is not billed; each job rounds up to a whole minute on its own; the report job is excluded."""
    if len(text.encode("utf-8", errors="replace")) > JOBS_MAX:
        return None
    try:
        answer = json.loads(text)
        if not isinstance(answer, dict) or not set(answer) <= {"total_count", "jobs"}:
            return None
        jobs, total = answer.get("jobs"), answer.get("total_count")
        if not isinstance(jobs, list) or len(jobs) > JOBS_PER_PAGE:
            return None
        if isinstance(total, bool) or not isinstance(total, int) or total != len(jobs):
            return None
        hosted = self_hosted = 0
        unfinished: list[str] = []
        for entry in jobs:
            if not isinstance(entry, dict):
                return None
            name = entry.get("name")
            if not isinstance(name, str) or len(name) > JOB_NAME_MAX:
                return None
            if name == REPORT_JOB or name.endswith(f" / {REPORT_JOB}"):
                continue
            runner, labels = entry.get("runner_name"), entry.get("labels")
            if runner is not None and not isinstance(runner, str):
                return None
            if not isinstance(labels, list) or len(labels) > JOBS_PER_PAGE or not all(
                isinstance(label, str) and len(label) <= JOB_LABEL_MAX for label in labels
            ):
                return None
            started, completed = _job_stamp(entry.get("started_at")), _job_stamp(entry.get("completed_at"))
            if completed is None:
                unfinished.append(name)
                continue
            if entry.get("conclusion") == "skipped" or runner is None:
                continue  # never ran on a runner: not billed
            if started is None:
                return None  # a completed job that ran on a runner with no start: unknown, never 0 (F5)
            seconds = completed - started
            if seconds < timedelta(0) or seconds > JOB_MAX_TIME:
                return None
            minutes = -(-seconds // timedelta(minutes=1))
            if runner.startswith(HOSTED_RUNNER) or any(label.startswith(HOSTED_LABEL) for label in labels):
                hosted += minutes
            else:
                self_hosted += minutes
    except (ValueError, TypeError, RecursionError):  # a jobs file nested past the parser's depth is unknown, never a crash
        return None
    return hosted, self_hosted, tuple(unfinished)


def _minutes_total(rows: list[RepoMinutes]) -> dict[str, int]:
    keys = ("hosted", "self_hosted", "runs", "unfinished")
    total = {key: sum(getattr(row, key) for row in rows) for key in keys}
    return {"minutes": total["hosted"] + total["self_hosted"], **total}


def _minutes_row(row: RepoMinutes) -> dict[str, object]:
    return {"repo": row.repo, "minutes": row.minutes, "hosted": row.hosted, "self_hosted": row.self_hosted,
            "runs": row.runs, "unfinished": row.unfinished}


def _minutes_text(minutes: int, hosted: int, self_hosted: int, runs: int) -> str:
    over = "1 run" if runs == 1 else f"{runs} runs"
    return f"{minutes} min (hosted {hosted}, self-hosted {self_hosted}) over {over}"


def minutes_section(rows: list[RepoMinutes]) -> list[str]:
    """``runner minutes (window)``: one line per readable repo, then the total of the window."""
    lines = ["runner minutes (window): estimated; excludes each run's report job"]
    for row in rows:
        tail = ""
        if row.unfinished:
            tail = f"; {row.unfinished} job{'' if row.unfinished == 1 else 's'} not finished, counted as 0"
        lines.append(f"  {_clean(row.repo)}: {_minutes_text(row.minutes, row.hosted, row.self_hosted, row.runs)}{tail}")
    total = _minutes_total(rows)
    lines.append(f"  total: {_minutes_text(total['minutes'], total['hosted'], total['self_hosted'], total['runs'])}")
    return lines


def now_line(outcome: Outcome) -> str:
    building = len(outcome.items["building"])
    agents = "agent" if building == 1 else "agents"
    ready = len(outcome.items["ready"])
    landed = len(outcome.items["landed"])
    return f"⚡ {building} {agents} working for you right now · {ready} ready for you · {landed} landed today (UTC)"


def now_lines(outcome: Outcome) -> list[str]:
    """The headline, then the repo count: always, so a quiet headline is never read without what was checked."""
    if outcome.unreadable:
        return [*unreadable_lines(outcome), now_line(outcome), SEARCH_NOTE]
    return [now_line(outcome), f"{len(outcome.repos)} repos checked, 0 unreadable", SEARCH_NOTE]


def unreadable_lines(outcome: Outcome) -> list[str]:
    if not outcome.unreadable:
        return []
    head = f"{len(outcome.unreadable)} of {len(outcome.repos)} repos unreadable:"
    return [head, *(_clean(f"  {bad.repo}: {bad.reason}") for bad in outcome.unreadable)]


def digest_text(outcome: Outcome) -> list[str]:
    checked = f"digest: {len(outcome.repos)} repos checked, {len(outcome.unreadable)} unreadable"
    items = outcome.items
    return [
        checked,
        *unreadable_lines(outcome),
        *_section("new issues", items["new_issues"]),
        *_section("red mains", items["red_mains"]),
        *_section("ready PRs", items["ready_prs"]),
        *_section("blocked", items["blocked"]),
        "watchdog (F7):",
        *_section("no run after 15 min", items["no_run"], indent="  "),
        *_section("building with no active run", items["building_without_run"], indent="  "),
        *_section("queued over 15 min", items["queued_too_long"], indent="  "),
        *minutes_section(items["runner_minutes"]),
        SEARCH_NOTE,
    ]


def digest_json(outcome: Outcome) -> dict[str, object]:
    items = {section: [asdict(item) for item in found] for section, found in outcome.items.items()}
    rows = outcome.items["runner_minutes"]
    return {
        "schema": SCHEMA,
        "repos_checked": len(outcome.repos),
        "repos_unreadable": len(outcome.unreadable),
        "unreadable": [{"repo": bad.repo, "reason": bad.reason} for bad in outcome.unreadable],
        "note": SEARCH_NOTE,
        "new_issues": items["new_issues"],
        "red_mains": items["red_mains"],
        "ready_prs": items["ready_prs"],
        "blocked": items["blocked"],
        "watchdog": {
            "no_run": items["no_run"],
            "building_without_run": items["building_without_run"],
            "queued_too_long": items["queued_too_long"],
        },
        "runner_minutes": {
            "note": MINUTES_NOTE,
            "repos": [_minutes_row(row) for row in rows],
            "total": _minutes_total(rows),
        },
    }


def now_json(outcome: Outcome) -> dict[str, object]:
    """The counts that now_line and now_lines print, and the unreadable repos they name. No item is listed."""
    return {
        "schema": SCHEMA,
        "repos_checked": len(outcome.repos),
        "repos_unreadable": len(outcome.unreadable),
        "unreadable": [{"repo": bad.repo, "reason": bad.reason} for bad in outcome.unreadable],
        "agents_working": len(outcome.items["building"]),
        "ready": len(outcome.items["ready"]),
        "landed_today": len(outcome.items["landed"]),
        "note": SEARCH_NOTE,
    }


def failure_json(err: PivError) -> dict[str, object]:
    """The document a JSON consumer gets when the preflight fails: no repo was read."""
    return {"schema": SCHEMA, "repos_checked": 0, "repos_unreadable": 0, "unreadable": [], "error": str(err)}


def show_now(
    gh: Gh,
    owner: str | None,
    named: list[str],
    when: datetime,
    as_json: bool,
    say: Callable[[str], None],
) -> int:
    try:
        repos = managed(gh, owner, named)
    except PivError as err:
        if as_json:  # a JSON consumer gets a document, never an empty stream
            say(json.dumps(failure_json(err), indent=2))
        raise
    today = when.date().isoformat()
    graphs = fetch(gh, repos, NOW_LISTS, branch=False, prs=False)
    outcome = collect(repos, NOW_SECTIONS, lambda repo: read_now(gh, repo, today, graphs[repo]))
    if as_json:
        say(json.dumps(now_json(outcome), indent=2))
    else:
        for line in now_lines(outcome):
            say(line)
    return 1 if outcome.unreadable else 0


def show_digest(
    gh: Gh,
    owner: str | None,
    named: list[str],
    when: datetime,
    hours: int,
    as_json: bool,
    publish: str | None,
    say: Callable[[str], None],
    say_err: Callable[[str], None],
    publisher: Gh | None = None,
) -> int:
    try:
        if not 1 <= hours <= MAX_HOURS:
            raise PivError(f"--since must be between 1 and {MAX_HOURS} hours", 2)
        if publish is not None and not init.valid_repo(publish):
            raise PivError(f"--publish must be OWNER/NAME, for example 0xctx/piv-fleet, not {publish!r}", 2)
        repos = managed(gh, owner, named)
        if publish is not None and publish.lower() in {repo.lower() for repo in repos}:
            # Refused before any write: a fleet issue written into a repo this digest reads would be read back as a repo's activity.
            raise PivError(
                f"--publish names {publish}, which this digest reads: the fleet issue is never written into a managed repo. "
                "Name a fleet repo that is not one of the repos read.",
                2,
            )
    except PivError as err:
        if as_json:  # a JSON consumer gets a document, never an empty stream
            say(json.dumps(failure_json(err), indent=2))
        raise
    graphs = fetch(gh, repos, DIGEST_LISTS, branch=True, prs=True)
    outcome = collect(repos, DIGEST_SECTIONS, lambda repo: read_digest(gh, repo, when, hours, graphs[repo]))
    if as_json:
        say(json.dumps(digest_json(outcome), indent=2))
    else:
        for line in digest_text(outcome):
            say(line)
    if publish is not None:
        from . import fleet
        # With --json, stdout is the one JSON document, so the publish lines go to stderr.
        fleet.publish_fleet(gh, publish, outcome, when, say_err if as_json else say, writer=publisher)
    return 1 if outcome.unreadable else 0


_WF = ("--workflow", WORKFLOW)


def _runs(gh: Gh, repo: str, *flags: str, limit: int | None = None) -> list[dict]:
    if limit is not None:  # the newest few: a full page is expected, so it is not refused
        answer = gh.run("run", "list", "-R", repo, *flags, "--json", RUN_FIELDS, "--limit", str(limit))
        return _parse(answer)
    return _rows(gh, "run", repo, list(flags), RUN_FIELDS)


def _pivotal(runs: list[dict]) -> list[dict]:
    """The runs of the pivotal workflow. The workflow flag selects them; this keeps an unrelated run out regardless."""
    return [run for run in runs if _text(run, "workflowName").casefold() == WORKFLOW]


def _issue_numbers(runs: list[dict]) -> set[int]:
    """The issues the runs belong to, from the caller's run-name pivotal-issue-N."""
    found = set()
    for run in runs:
        match = RUN_TITLE.match(_text(run, "displayTitle"))
        if match:
            found.add(int(match.group(1)))
    return found


def _red_mains(gh: Gh, repo: str, branch: str) -> list[Item]:
    """The newest completed run of each workflow on the default branch, when it concluded red.

    Only the newest MAIN_RUNS runs are read, so a workflow whose last run is older than that is not judged.
    """
    answer = gh.run("run", "list", "-R", repo, "--branch", branch, "--json", RUN_FIELDS, "--limit", str(MAIN_RUNS))
    newest: dict[object, dict] = {}
    for row in _parse(answer):
        if _text(row, "status") == "completed":
            newest.setdefault(row.get("workflowName"), row)
    red = []
    for row in newest.values():
        conclusion = _text(row, "conclusion")
        if conclusion in RED_CONCLUSIONS:
            detail = f"{row.get('workflowName')} on {branch} concluded {conclusion}"
            red.append(_item(repo, row, detail, kind="run", number="databaseId", title="displayTitle"))
    return red


def _rows(gh: Gh, kind: str, repo: str, flags: list[str], fields: str) -> list[dict]:
    answer = gh.run(kind, "list", "-R", repo, *flags, "--json", fields, "--limit", str(LIMIT))
    rows = _parse(answer)
    if len(rows) >= LIMIT:
        raise PivError(f"{kind} lists reached {LIMIT} items, so they cannot all be counted: check the {kind} list of the repo on GitHub, then run the command again")
    return rows


# The GraphQL reads. A request holds GRAPHQL_REPOS repos; each repo has one alias, and each connection has one.
@dataclass(frozen=True)
class _List:
    """One connection a read needs: its alias, the states and labels it filters by, and its order (newest first by
    CREATED_AT, as gh lists them, unless the read needs UPDATED_AT)."""

    alias: str
    states: str
    labels: tuple[str, ...] = ()
    order: str = "CREATED_AT"
    label_names: bool = False  # the nodes carry their labels, for the status-label check


NOW_LISTS = (
    _List("ready", "OPEN", ("pivotal:ready",)),
    _List("landed", "CLOSED", ("pivotal:landed",), order="UPDATED_AT"),
)
DIGEST_LISTS = (
    _List("new", "OPEN"),
    _List("building", "OPEN", ("pivotal:building",)),
    _List("blocked", "OPEN", ("pivotal:blocked",)),
    _List("pivotal", "OPEN", ("pivotal",), label_names=True),
)
_PAGE_INFO = "pageInfo { hasNextPage }"
_NEWEST_FIRST = "orderBy: {field: CREATED_AT, direction: DESC}"  # the order gh lists pull requests in, as it lists issues


@dataclass(frozen=True)
class Page:
    nodes: list[dict]
    more: bool  # GitHub has rows past the first count, so this page is cut short


@dataclass(frozen=True)
class Graph:
    """One repo's GraphQL answer: its default branch (when the read asks for it) and each connection's page by alias."""

    branch: str
    pages: dict[str, Page]


def fetch(
    gh: Gh, repos: list[str], lists: tuple[_List, ...], *, branch: bool, prs: bool
) -> dict[str, Graph | PivError]:
    """Each repo's GraphQL answer, GRAPHQL_REPOS repos to a request. One repo's failure is its own, not the rest's."""
    got: dict[str, Graph | PivError] = {}
    for start in range(0, len(repos), GRAPHQL_REPOS):
        chunk = repos[start:start + GRAPHQL_REPOS]
        try:
            answer = gh.graphql(_query(chunk, lists, branch=branch, prs=prs))
        except PivError as err:
            got.update((repo, err) for repo in chunk)
            continue
        got.update(_answers(chunk, answer, lists, branch=branch, prs=prs))
    return got


def _query(names: list[str], lists: tuple[_List, ...], *, branch: bool, prs: bool) -> str:
    """The query for NAMES. The owner and name go into the query text, so each must be the shape init checks."""
    blocks = []
    for index, repo in enumerate(names):
        if not init.valid_repo(repo):
            raise PivError(f"{repo!r} is not OWNER/NAME: check the repo name, then run the command again")
        owner, _, name = repo.partition("/")
        fields = ["defaultBranchRef { name }"] if branch else []
        fields += [_connection(spec) for spec in lists]
        if prs:
            fields.append(
                f"pulls: pullRequests(first: {PAGE}, states: OPEN, {_NEWEST_FIRST}) {{ {_PAGE_INFO} "
                "nodes { number title url isDraft headRefName } }"
            )
        blocks.append(f'r{index}: repository(owner: "{owner}", name: "{name}") {{ {" ".join(fields)} }}')
    return "query { " + " ".join(blocks) + " }"


def _connection(spec: _List) -> str:
    args = [f"first: {PAGE}", f"states: {spec.states}"]
    if spec.labels:
        args.append("labels: [" + ", ".join(f'"{label}"' for label in spec.labels) + "]")
    args.append(f"orderBy: {{field: {spec.order}, direction: DESC}}")
    fields = ISSUE_NODE
    if spec.label_names:
        fields += f" labels(first: {LABEL_PAGE}) {{ pageInfo {{ hasNextPage }} nodes {{ name }} }}"
    return f"{spec.alias}: issues({', '.join(args)}) {{ {_PAGE_INFO} nodes {{ {fields} }} }}"


def _answers(chunk: list[str], answer: dict, lists: tuple[_List, ...], *, branch: bool, prs: bool) -> dict:
    """Split one request's answer by repo. An error that names an alias fails that repo; an error that names
    none fails every repo of the request."""
    aliases = {f"r{index}": repo for index, repo in enumerate(chunk)}
    failed: dict[str, list[str]] = {repo: [] for repo in chunk}
    unnamed: list[str] = []
    for error in answer.get("errors", []):
        path = error.get("path")
        head = path[0] if isinstance(path, list) and path and isinstance(path[0], str) else None
        if head in aliases:
            failed[aliases[head]].append(_message(error))
        else:
            unnamed.append(_message(error))
    data = answer.get("data")
    got: dict[str, Graph | PivError] = {}
    for alias, repo in aliases.items():
        try:
            if unnamed:
                raise PivError(f"gh answered with an error that names no repo: {unnamed[0]}. {ANSWER_NEXT_STEP}")
            if failed[repo]:
                raise PivError(f"gh answered with an error for this repo: {failed[repo][0]}. {ANSWER_NEXT_STEP}")
            if not isinstance(data, dict):
                raise PivError(f"gh answered without data. {ANSWER_NEXT_STEP}")
            got[repo] = _graph(data.get(alias), lists, branch=branch, prs=prs)
        except PivError as err:
            got[repo] = err
        except Exception as err:  # a repo whose answer breaks in any way is unreadable, never lost or quiet
            got[repo] = PivError(f"unexpected {type(err).__name__} while reading. {ANSWER_NEXT_STEP}")
    return got


def _graph(raw: object, lists: tuple[_List, ...], *, branch: bool, prs: bool) -> Graph:
    if not isinstance(raw, dict):
        raise PivError(f"gh answered without this repo. {ANSWER_NEXT_STEP}")
    name = ""
    if branch:
        ref = raw.get("defaultBranchRef")
        if not isinstance(ref, dict) or not isinstance(ref.get("name"), str):
            raise PivError(f"gh answered without a default branch. {ANSWER_NEXT_STEP}")
        name = ref["name"]
    pages = {spec.alias: _page(raw.get(spec.alias), spec.alias) for spec in lists}
    if prs:
        pages["pulls"] = _page(raw.get("pulls"), "pulls")
    return Graph(name, pages)


def _page(raw: object, what: str) -> Page:
    if not isinstance(raw, dict):
        raise PivError(f"gh answered without a usable {what} list. {ANSWER_NEXT_STEP}")
    info = raw.get("pageInfo")
    more = info.get("hasNextPage") if isinstance(info, dict) else None
    nodes = raw.get("nodes")
    if not isinstance(more, bool) or not isinstance(nodes, list) or not all(_node(node) for node in nodes):
        raise PivError(f"gh answered with a {what} list that cannot be read. {ANSWER_NEXT_STEP}")
    return Page(nodes, more)


def _node(node: object) -> bool:
    """A connection's node carries what the query asks for: a number, a title and a URL. Checked for every node, so a
    node no item is built from is refused too, rather than dropped quietly."""
    if not isinstance(node, dict):
        return False
    number = node.get("number")
    return isinstance(number, int) and not isinstance(number, bool) and isinstance(node.get("title"), str) and isinstance(node.get("url"), str)


def _message(error: dict) -> str:
    message = error.get("message")
    return message if isinstance(message, str) else "an error that cannot be read"


def _checked(graph: Graph | PivError) -> Graph:
    if isinstance(graph, PivError):
        raise graph
    return graph


def _whole(page: Page, what: str) -> list[dict]:
    """A list read whole, or refused: a page GitHub cut short is never counted as the whole."""
    if page.more:
        raise PivError(f"{what} have more than {PAGE} items, so they cannot all be read: check the {what} on GitHub, then run the command again")
    return page.nodes


def _open_pulls(page: Page) -> list[dict]:
    """The open pull requests of a repo, read whole. piv has no paging yet, so a repo with more than PAGE open pull
    requests (any branch) is refused: a cut list is never counted as the whole."""
    if page.more:
        raise PivError(
            f"this repo has more than {PAGE} open pull requests (any branch), and piv reads at most {PAGE} a repo and has "
            "no paging yet. Check the count on GitHub, then close or merge some pull requests, or wait for paging; "
            "running the command again will not change this"
        )
    return page.nodes


def _newest_first(page: Page, key: str, since: datetime, what: str) -> list[dict]:
    """Rows newest first by KEY, for a read of the window from SINCE. A page cut short is complete when its last row is
    older than SINCE, since every row after it is older still. Otherwise a row in the window may lie past the page:
    refused."""
    if page.more and (not page.nodes or _when(page.nodes[-1], key) >= since):
        raise PivError(f"{what} reach past the first {PAGE} in the window, so they cannot all be read: check the {what} on GitHub, then run the command again")
    return page.nodes


def _landed_on(page: Page, today: str) -> list[dict]:
    """The landed issues closed on TODAY (a UTC date). Read newest first by updatedAt, which is never before closedAt,
    so the window is the start of the day; the closedAt check keeps the answer true."""
    start = datetime.fromisoformat(today).replace(tzinfo=timezone.utc)
    rows = _newest_first(page, "updatedAt", start, "landed issues")
    return [row for row in rows if _text(row, "closedAt").startswith(today)]


def _parse(answer: str) -> list[dict]:
    try:
        rows = json.loads(answer)
    except ValueError:
        raise PivError(f"gh answered with something other than JSON. {ANSWER_NEXT_STEP}") from None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise PivError(f"gh answered with something other than a list of objects. {ANSWER_NEXT_STEP}")
    return rows


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str):
        raise PivError(f"gh answered without a usable {key}. {ANSWER_NEXT_STEP}")
    return value


def _flag(row: dict, key: str) -> bool:
    value = row.get(key)
    if not isinstance(value, bool):
        raise PivError(f"gh answered without a usable {key}. {ANSWER_NEXT_STEP}")
    return value


def _int(row: dict, key: str) -> int:
    value = row.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise PivError(f"gh answered without a usable {key}. {ANSWER_NEXT_STEP}")
    return value


def _when(row: dict, key: str) -> datetime:
    try:
        when = datetime.fromisoformat(row.get(key))
    except (TypeError, ValueError):
        raise PivError(f"gh answered with a {key} that cannot be read. {ANSWER_NEXT_STEP}") from None
    if when.tzinfo is None:
        raise PivError(f"gh answered with a {key} that has no time zone. {ANSWER_NEXT_STEP}")
    return when


def _labels(row: dict) -> set[str]:
    """The label names of an issue, one page of LABEL_PAGE. A page cut short is refused: a status label may follow."""
    labels = row.get("labels")
    if not isinstance(labels, dict):
        raise PivError(f"gh answered with labels that cannot be read. {ANSWER_NEXT_STEP}")
    info, nodes = labels.get("pageInfo"), labels.get("nodes")
    more = info.get("hasNextPage") if isinstance(info, dict) else None
    if not isinstance(more, bool) or not isinstance(nodes, list):
        raise PivError(f"gh answered with labels that cannot be read. {ANSWER_NEXT_STEP}")
    if more:
        raise PivError(f"an issue has more than {LABEL_PAGE} labels, so its status labels cannot all be read: check the issue's labels on GitHub, then run the command again")
    if not all(isinstance(label, dict) and isinstance(label.get("name"), str) for label in nodes):
        raise PivError(f"gh answered with labels that cannot be read. {ANSWER_NEXT_STEP}")
    return {label["name"] for label in nodes}


def _item(
    repo: str,
    row: dict,
    detail: str = "",
    *,
    kind: str = "issue",
    number: str = "number",
    title: str = "title",
) -> Item:
    value = row.get(number)
    if not isinstance(value, int) or isinstance(value, bool):
        raise PivError(f"gh answered with an item that has no usable {number}")
    return Item(repo, kind, value, _text(row, title), _text(row, "url"), detail)


def _section(title: str, items: list[Item], indent: str = "") -> list[str]:
    lines = [f"{indent}{title} ({len(items)})"]
    if not items:
        return [*lines, f"{indent}  none"]
    return [*lines, *(f"{indent}  {_line(item)}" for item in items)]


def _run_item(repo: str, row: dict) -> Item:
    return _item(repo, row, "in progress", kind="run", number="databaseId", title="displayTitle")


def _clean(text: str) -> str:
    """Escape control, format and line-separator characters, so GitHub text cannot move the cursor or forge a line."""
    return "".join(
        ch.encode("unicode_escape").decode() if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch
        for ch in text
    )


def _line(item: Item) -> str:
    ref = f"run {item.number}" if item.kind == "run" else f"#{item.number}"
    tail = f" ({item.detail})" if item.detail else ""
    return _clean(f"{item.repo} {ref} {item.title} {item.url}{tail}")
