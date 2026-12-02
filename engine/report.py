"""The redacted summary of an agent run (F3b) and the report job.

The raw agent log is never uploaded. The one log-derived artifact is this summary: the last lines of
the log, with every held secret value replaced by [REDACTED:NAME]. The result is scanned again, and
if any form of a value survives (a wrapped base64 string, for one), the whole summary is withheld.

`python3 -m engine.report summary --log FILE --out FILE --secret NAME...` writes the summary. It
prints `ok` or `withheld`, or `failed: scan_incomplete` when a named secret is not set.

`python3 -I pivotal/engine/report.py post` is the factory's last job (F7: you hear about every run). It has
``issues: write``, runs no repo code and no model output, and holds no secret but the ntfy topic variable.
ack decides whether the run is quiet: when its ``quiet`` output (``QUIET``) is ``true`` this job prints one
line and writes nothing; the level is not read again. (A run trust refused never reaches the factory, so this
job does not run for it.) Otherwise it posts one outcome comment, sets the status labels (DELETE of the status
labels the issue holds, POST of the outcome label; never a whole-set PUT), sends one ntfy message, writes the
step summary, and exits red when the outcome is a failure or any of its own writes failed. A re-run does not post
an identical comment twice but still sends the message.

The outcome is decided by code from validated inputs, never by a model. ``ACK_RESULT`` and ``PLAN_RESULT``
are the ``needs.<job>.result`` values; anything but ``success`` is ``failed``. So are the later jobs' results,
``BUILD_RESULT``, ``REVIEW_RESULT``, ``ASSEMBLE_RESULT``, ``GATE_RESULT`` and ``PUBLISH_RESULT`` (``needs.<job>.result``) when the
workflow sets them (``MODELS_UP_RESULT`` and ``KAGGLE_WHY``, from the models-up job, add one fixed line and never change the outcome): a value that is present and not ``success`` is ``failed (<job>_failed)``. The build, review,
assemble, gate and publish jobs exist and are wired: the report job ``needs`` each and its env holds each ``*_RESULT``
(test_factory fails when a job exists without both). The publish job sets ``RESULT`` from its output. Nothing may be ``landed`` unless publish ran, and a failed gate job (a red slice) does not hide a landing publish made: see ``decide``. ``RESULT`` is one line of JSON (printable ASCII, so job.OUTPUT_RULES["result"] accepts it)
the pipeline's last job (publish) puts in its outputs, at most RESULT_MAX characters:

    {"status": "landed|ready|draft|failed", "why": "<token>", "built_by": "<worker:door/model[@effort]>",
     "reviewed_by": "<same>", "fell_back": [{"from": "<spec>", "to": "<spec>|no_route", "reason": "<skip reason>"}],
     "cost": "$1.25", "pr": 12, "sha": "<40 hex>"}

Every agent is a route spec (``route.clean_spec``: the grammar ``route.parse_entry`` accepts, so models with ``/``
pass) or ``none``. ``landed`` and ``ready`` need a ``built_by`` and a ``reviewed_by`` other than ``none``; ``ready``
needs a ``pr``; ``landed`` needs a ``pr`` or the landed ``sha``; a result without them is ``failed (bad_result)``.
``why`` is required for ``draft`` and ``failed`` and is one of WHY. An unknown key, status, why or shape, a
result that is missing, oversized or not JSON, is ``failed (no_result)`` or ``failed (bad_result)``: a result
that cannot be read is never landable (F5).

When ack or plan (or a later job) did not succeed the job never reads the issue and never prints its title: the
issue may have been edited after trust decided, which is why ack refused. It names ``issue #N`` and the fixed
table text, and sets labels by number. Only a run that got through ack and plan reads the title.

The message is the report's own, ``<repo> · <title> · <outcome> · built by X,
reviewed by Y[, fell back from Z (why)][, cost C] · <link>``, one line, built from the title (cleaned by
``job.clean_text``), the repo and numeric ids only; the next step comes from a fixed table and goes into the
comment and the summary. The link is the PR when the result names one, else the run.

The comment is not posted twice when a re-run (``RUN_ATTEMPT`` above 1) would post the same body the bot already
posted, and then no second message is sent either. Labels are set exactly: the issue's labels without the
four status labels, plus the one outcome label (landed, ready, or blocked for a draft or a failure).
The ntfy topic (``PIVOTAL_NTFY``) is never printed. Unset it is a logged skip; an invalid one or a failed send
is reported and makes the job red, and never stops the comment.
"""

import argparse
import bisect
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

if __package__ in (None, ""):  # run as a script under python3 -I
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import build, job, plan, route  # noqa: E402
from engine.job import JobError  # noqa: E402

SUMMARY_LINES = 200


@dataclass
class Summary:
    text: str
    withheld: bool = False


# A base64 run for the left edge of a match stops at "=" (padding ends a string); on the right it
# runs through it.
_LEFT_RUN = re.compile(rb"[A-Za-z0-9+/_-]+")
_RIGHT_RUN = re.compile(rb"[A-Za-z0-9+/_=-]+")


def _run_bounds(pattern: re.Pattern[bytes], log: bytes) -> tuple[list[int], list[int]]:
    spans = [m.span() for m in pattern.finditer(log)]
    return [a for a, _ in spans], [b for _, b in spans]


def _redact(log: bytes, values: Mapping[str, bytes]) -> bytes:
    """Replace every form of every value, and the whole base64 run around a base64 form, in one
    linear pass: find each needle, widen the span over its run, merge the spans, rewrite once."""
    left_starts, _ = _run_bounds(_LEFT_RUN, log)
    right_starts, right_ends = _run_bounds(_RIGHT_RUN, log)
    spans: list[tuple[int, int, str]] = []
    for name, value in values.items():
        for needle, kind in build.forms(value).items():
            at = log.find(needle)
            while at != -1:
                start, end = at, at + len(needle)
                if kind.startswith("base64"):
                    i = bisect.bisect_right(left_starts, start) - 1
                    if i >= 0:
                        start = min(start, left_starts[i])
                    j = bisect.bisect_right(right_starts, end - 1) - 1
                    if j >= 0:
                        end = max(end, right_ends[j])
                spans.append((start, end, name))
                at = log.find(needle, at + 1)
    merged: list[list] = []
    for start, end, name in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end, name])
    out = bytearray()
    pos = 0
    for start, end, name in merged:
        out += log[pos:start] + f"[REDACTED:{name}]".encode()
        pos = end
    out += log[pos:]
    return bytes(out)


def redacted_summary(
    log: bytes,
    values: Mapping[str, bytes],
    skipped: Sequence[str] = (),
    lines: int = SUMMARY_LINES,
) -> Summary:
    """The last `lines` lines of log with each held value replaced, or a withheld line."""
    redacted = _redact(log, values)
    leaks = build.leaks_in([redacted, build.squash(redacted)], values)
    if leaks:
        names = ", ".join(sorted({name for name, _ in leaks}))
        return Summary(f"summary withheld: {names} still appear in the log after redaction\n", True)
    text = redacted.decode("utf-8", errors="replace").splitlines()
    shown = text[-lines:]
    header = f"agent log: {len(text)} lines, last {len(shown)} shown; secrets redacted"
    if skipped:
        header += (
            f"; not redacted (shorter than {build.MIN_SECRET_BYTES} bytes): {', '.join(skipped)}"
        )
    return Summary("\n".join([header, *shown]) + "\n")


# The one line a failed agent run shows (agent_line): at most this many characters, a cut marked by "...".
AGENT_LINE_MAX = 300
AGENT_LINE_NONE = "(no output line in the agent log)"
AGENT_LINE_WITHHELD = "withheld: a held secret is not set or is too short to check, so the line is not shown"


def _escape_char(ch: str) -> str:
    """A character as one printable piece: a backslash doubled, a printable character as it is, and anything else (a
    control, bidi or format character, a line or paragraph separator, an unassigned code point) as its escape."""
    if ch == "\\":
        return "\\\\"
    if ch.isprintable():
        return ch
    code = ord(ch)
    if code < 0x100:
        return f"\\x{code:02x}"
    if code < 0x10000:
        return f"\\u{code:04x}"
    return f"\\U{code:08x}"


def _fragments(values: Mapping[str, bytes]) -> dict[bytes, str]:
    """Every window of MIN_SECRET_BYTES consecutive bytes of every form of every held value (build.forms), mapped to the
    value's name. Built once per call: a held value is short, so this is a few thousand windows at most."""
    size = build.MIN_SECRET_BYTES
    found: dict[bytes, str] = {}
    for name, value in values.items():
        for needle in build.forms(value):
            for start in range(len(needle) - size + 1):
                found.setdefault(needle[start : start + size], name)
    return found


def _fragment_names(views: Sequence[bytes], values: Mapping[str, bytes]) -> set[str]:
    """The names of the held values with a fragment in one of the views: one lookup per byte position of each view, so the
    cost is the length of the views (the log is capped at the 4 MiB tail) times one slice and one set lookup."""
    fragments = _fragments(values)
    size = build.MIN_SECRET_BYTES
    names: set[str] = set()
    for view in views:
        for start in range(len(view) - size + 1):
            name = fragments.get(view[start : start + size])
            if name is not None:
                names.add(name)
    return names


def agent_line(log: bytes, values: Mapping[str, bytes], held_unreadable: bool = False) -> str:
    """The last non-empty line of an agent's log, for a failed run. The whole log is redacted first, and the line is taken
    from the redacted whole. The line is withheld when the redacted whole, or its squash, still holds a fragment of a held
    value: MIN_SECRET_BYTES (12) consecutive bytes of one of its forms (raw, hex, base64 at each alignment). A whole form is
    such a fragment too, and so is a secret split by an unrelated line, prefixed, or wrapped. A fragment shorter than 12
    bytes is not checked. Then escaped so that the text is one printable line with no control, bidi or format character and
    no separator that could start another line, and at most AGENT_LINE_MAX characters. "" when the log has no such line.
    ``held_unreadable`` (a held value is not set or is too short to hold) withholds the line whole: the redaction cannot be
    trusted. The line is agent output, so it is data (F2): nothing here reads it as an instruction."""
    if held_unreadable:
        return AGENT_LINE_WITHHELD
    whole = _redact(log, values)
    views = [whole, build.squash(whole)]
    names = _fragment_names(views, values)
    if names:
        return f"withheld: {', '.join(sorted(names))} still appear in the log after redaction"
    redacted = next((part for part in reversed(whole.split(b"\n")) if part.strip()), None)
    if redacted is None:
        return ""
    pieces: list[str] = []
    size = 0
    for ch in redacted.decode("utf-8", errors="replace"):
        piece = _escape_char(ch)
        if size + len(piece) > AGENT_LINE_MAX:
            while size > AGENT_LINE_MAX - 3:  # a cut takes whole pieces, so no escape is left half-written
                size -= len(pieces.pop())
            return "".join(pieces) + "..."
        pieces.append(piece)
        size += len(piece)
    return "".join(pieces)


# ---- the report job ----

RESULT_MAX = job.RESULT_MAX
TITLE_MAX = 80
BOT = "github-actions[bot]"
NTFY_URL = "https://ntfy.sh/"
NTFY_TOPIC = re.compile(r"[A-Za-z0-9_-]{1,64}")
NTFY_TIMEOUT_SECONDS = 30
COST = re.compile(r"\$[0-9]{1,6}(?:\.[0-9]{1,4})?")
RESULT_KEYS = frozenset({"status", "why", "built_by", "reviewed_by", "fell_back", "fell_back_more", "cost", "pr", "sha", "fix"})
# publish's note on the fix-round dispatches: only a failure is said (the outcome is what it was; the loop did not go on).
FIX_FAILED_NOTE = ("a fix round was not started: publish could not send the pivotal-fix dispatch (read the publish log); "
                   "re-running publish never sends it again, so comment /pivotal fix on the issue to start a new run")
FIX_UNKNOWN_NOTE = "a fix round may have been started: publish's pivotal-fix dispatch got no answer (look at the Actions tab before you re-run)"
FIX_RERUN_NOTE = ("a fix round may have been started by an earlier run of publish: this run sent none, because a re-run never sends "
                  "twice (check the Actions tab for a pivotal-fix run before you re-run)")
FIX_WORDS = ("failed", "unknown", "rerun")  # RESULT "fix": one or more of these, space-separated (publish.fix_result)
# Six slices (F8), each a build and a review that skipped two entries, is 24: the cap a RESULT carries. Items beyond it are
# counted in RESULT's fell_back_more, never dropped without a word.
FELL_BACK_MAX = 24
FELL_BACK_MORE_MAX = 9999
SHOWN_FELL_BACK = 3
# The words of a failed publish RESULT that reach the report as they are: publish's own tables (FAIL_WHY, WHY_OF, build_failed).
# Read lazily (module attribute ``PUBLISH_WHY``): publish imports buildjob, which imports this module.
def publish_why() -> frozenset:
    from engine import publish  # noqa: PLC0415 - a cycle otherwise

    return publish.PUBLISH_WHY


def __getattr__(name: str):
    if name == "PUBLISH_WHY":
        return publish_why()
    raise AttributeError(name)


# The jobs report waits for, in pipeline order. ack and plan exist; the rest are later tickets and are read from
# <NAME>_RESULT only when the workflow sets it.
STAGES = ("ack", "plan", "build", "review", "assemble", "gate", "publish")
# The words the plan job's ``plan_why`` output may carry (engine/plan.py): the refusals that name themselves instead of
# reading as ``plan_failed``. Every one is a key of WHY; any other word, and none, leaves the generic reason.
PLAN_WHY = frozenset({plan.REQUEST_TOO_LARGE, plan.REGATE_SCORED})
# A re-gate (kind regate) has its own stages: ack, plan and the replay (the ``regate`` job, its REGATE_RESULT and REGATE_OUTCOME),
# then the gate on the replayed head (GATE_RESULT), then publish, which seals or refuses it and says so in its RESULT (decided in
# _decide_regate). It never builds, reviews or assembles, so those stages must be skipped in it.
REGATE_KIND = "regate"
GO_STAGES_NOT_RUN = ("build", "review", "assemble")
# The regate.json words that refuse a re-gate: every word of engine/regate.py OUTCOMES but ``unchanged`` (test_report holds this).
REGATE_REFUSALS = frozenset({"changed", "conflict", "workflow_change", "internal", "bad_input", "sealed_mismatch", "drafts",
                             "scored", "land_differs", "sealed_invalid", "bundle_mismatch", "download_failed"})

# The reasons a run is a draft or a failure, and the next step for each: the only text a message or comment
# carries about why. A token not in this table is a bad result.
WHY = {
    "gate_red": "open the draft PR, read the gate log, and fix it or close it",
    "review_rejected": "open the draft PR and read the review verdict before deciding",
    "conflict": "the change conflicts with the base or the stack: rebase the draft PR or re-run after merging; if a draft PR is open it is unchecked against the stack",
    "workflow_change": "the change edits workflow files, which Pivotal never lands: review and apply it yourself",
    "agent_no_output": "the agent printed nothing and changed nothing: check the entry's endpoint (for a Kaggle entry, the models-up job's session) and re-run",
    "score_low": "the score is below the target: raise it by hand or re-run with a clearer goal",
    "below_best": "this round met the target but an earlier round scored higher, so that one stays the draft PR: read it, then merge or close it yourself",
    "ready_failed": "the pull request holds the fix, but it could not be marked ready for review: mark it ready yourself, or re-run publish",
    "fix_round": "a fix round passed its gate and its review, and the draft PR now holds the fix: read it, then merge it or mark it ready; a fix round never lands by itself, and a stack conflict that started it is not rechecked",
    "stack_differs": "the patch applied on the base but makes another change on the stack, so it was not stacked: the draft PR holds it, read it and rebase it yourself",
    "multi_commit": "the patch is more than one commit, which the stack does not take: the draft PR holds it, read it, then merge or close it yourself",
    "gate_none": "no check ran on the change (the repo has none or it did not run), so it was not stacked: set PIVOTAL_CHECK, or read the draft PR and decide yourself",
    "verdict_missing": "the draft PR is open and its review left no verdict: read the draft PR, or re-run for a review",
    "verdict_invalid": "the draft PR is open and its review verdict could not be read: read the draft PR, or re-run for a review",
    "verdict_stale": "the draft PR is open and its review verdict is for another round or base: read the draft PR, or re-run for a review",
    "verdict_wrong_sha": "the draft PR is open and its review verdict is for another patch: read the draft PR, or re-run for a review",
    "verdict_files": "the draft PR is open and its review verdict names other files than the patch changes: read the draft PR, or re-run for a review",
    "verdict_wrong_builder": "the draft PR is open and the review verdict is for a patch of another builder: read the draft PR, or re-run for a review",
    "max_rounds": "the fix rounds ran out: open the best draft PR and finish it by hand",
    "secret_in_patch": "the agent put a secret into its patch and the patch was discarded: rotate that secret now",
    "no_route": "no model in the preset could run: check the secrets and the preset with piv doctor",
    "no_secret": "the first model of the preset has no secret in this repo: set it with piv init or fix the preset, and check with piv doctor",
    "agent_error": "the agent failed: read the run log and re-run",
    "no_stack": "the draft PR is open and nothing has reviewed or checked it: read it, then merge or close it yourself",
    "pr_closed": "the draft PR was closed or merged earlier and is not open: reopen it by hand; a new run cannot open another for the same commit",
    "branch_stale": "a closed PR left its branch pivotal/issue-<n>/<slice> at an older commit and Pivotal never forces: delete that branch, then re-run",
    "candidate_only": "a candidate outside any stack was found and nothing was published for it (a hand-made land.json): read the run log",
    "not_landable": "no slice of the stack passed the gate (a check, a review or the baseline): nothing was landed; the draft stack PR holds it, read the gate and review artifacts of the run",
    "partial_land": "only the first slices of the stack passed the gate and they are on the default branch: the rest did not pass, read the run log and re-run for them",
    "partial_land_ready": "the first slices of the stack are on the default branch and a READY stack PR at the tip holds the slices that did not pass the gate: mark it as a draft or close it before anyone merges it, then re-run for the rest",
    "partial_stack_ready": "the stack PR holds slices that did not pass the gate and is marked ready: mark it as a draft or close it before anyone merges it; whatever passed is on the default branch or in that PR",
    "partial_stack": "only the first slices of the stack passed the gate and the stack PR holds just those: merge it, then re-run for the rest",
    "untrusted_stack": "a stranger started this run, so the stack PR is a draft and nothing was landed or sealed: read it, then merge or close it yourself",
    "seal_failed": "the change was landed or opened but the pivotal/gate check could not be created: read the run log; the land job will not trust it without the seal",
    "stack_pr_draft": "the stack passed the gate but its PR exists as a draft: mark it ready for review yourself, then merge it",
    "pr_differs": "a pull request for the branch is already open at another commit than this run's (not Pivotal's): close it, then re-run",
    "branch_differs": "the branch pivotal/issue-<n>/<slice or stack> exists at another commit and Pivotal never forces: delete it or rename it away, then re-run",
    "push_rejected": "GitHub rejected the push of the branch (it appeared since the check, or a rule blocks it): look at the branch and the rules, delete a stale branch, then re-run",
    "gh_failed": "gh could not list or open the pull request: check the token's pull-requests permission and that GitHub is up, then re-run",
    "ff_unknown": "the push to the default branch got no answer and the branch could not be read afterwards: look at the default branch before anything else, then re-run",
    "baseline_red": "the base branch fails its own check: fix the base, then re-run",
    "already_green": "the repo's check passes on the base; the CI run that failed may be a different job and may still be red, so read this draft before closing the incident",
    "publish_failed": "the result could not be published: read the run log and re-run",
    "build_failed": "the build job did not finish: read the run log and re-run",
    "review_failed": "the review job did not finish: read the run log and re-run",
    "assemble_failed": "the patches could not be assembled: read the run log and re-run",
    "gate_failed": "the gate job did not finish: read the run log and re-run",
    "ack_failed": "the run was refused or broke at its start: read the run log",
    "plan_failed": "the run could not be planned: read the run log",
    # plan's own word for the one refusal that names itself (engine/plan.py ``plan_why``): anything else is plan_failed.
    "request_too_large": "the issue's title or body is too long for one slice: cut the body to at most 4000 characters (and the title to 72), then run again",
    # A re-gate (engine/regate.py OUTCOMES, shown as regate_<word>). Nothing is sealed or landed for any of them.
    "regate_changed": "a slice's diff differs on the new base, so the stack was not sealed: the regate artifact names the first changed slice; read it, then run the issue again as a new run",
    "regate_conflict": "the sealed stack conflicts with the new base, so nothing was sealed: resolve the conflict on the default branch, then run the issue again as a new run",
    "regate_workflow_change": "the replay would change a workflow file, which Pivotal never seals: review that change yourself, then merge it or run the issue again",
    "regate_internal": "the re-gate failed inside the engine before it could decide: read the run log and re-run",
    "regate_bad_input": "the stack or its old base cannot be replayed (the old base is not an ancestor of the new one, or the payload is malformed): read the run log, then run the issue again",
    "regate_sealed_mismatch": "the sealed commit is not the one the stack was sealed at: read the seal on the stack pull request, then run the issue again as a new run",
    "regate_drafts": "the sealed stack has a slice that never passed its gate, so it cannot be carried onto the new base: run the issue again as a new run",
    "regate_scored": "the issue's line or footer carries a score, and a re-gate cannot replay a hill-climb: run /pivotal go again",
    "regate_land_differs": "the replayed land.json differs from the sealed one in a field that must not change, so nothing was sealed: read the regate artifact, then run the issue again as a new run",
    "regate_sealed_invalid": "the sealed land.json or its bundle is not valid, so nothing can be replayed: read the run log of the land job that sealed it, then run the issue again as a new run",
    "regate_bundle_mismatch": "the bundle does not match the sealed land.json, so nothing was sealed: read the run log, then run the issue again as a new run",
    "regate_download_failed": "the sealed run's land artifact could not be downloaded, so nothing was replayed: re-run this re-gate",
    "regate_failed": "the re-gate job did not finish: read the run log and re-run",
    "regate_unfinished": "the stack replayed unchanged on the new base, but publish has not sealed it, so nothing was sealed or landed: read the run log",
    # publish's own words of a re-gate (publish.REGATE_WHY): the old seal, the dispatch, the stack branch and the gates of the replayed heads.
    "regate_seal_invalid": "the seal on the sealed commit does not verify, or it names another run, so nothing was pushed or sealed: read the seal on the stack pull request, then run the issue again as a new run",
    "regate_issue_mismatch": "the re-gate names another issue than the stack it replayed, so nothing was pushed or sealed: run the issue again as a new run",
    "regate_branch_moved": "the stack branch no longer holds the sealed commit, so the replayed stack was not pushed or sealed: read the stack pull request, then run the issue again as a new run",
    "gate_dirty": "the check on a replayed head changed the tree or its commit, so nothing was sealed: read the gate log, then re-run the issue",
    "gate_invalid": "a gate artifact of the stack is not the gate's own file for its head, so nothing was sealed: re-run the issue",
    "gate_missing": "a gate artifact of the stack is missing (its gate job did not finish), so nothing was sealed: re-run the issue",
    "gate_other": "a gate artifact names another slice than the one it is for, so nothing was sealed: re-run the issue",
    "cancelled": "the run was cancelled: re-run when ready",
    "no_result": "the pipeline gave no result: read the run log and re-run",
    "bad_result": "the pipeline's result could not be read: read the run log and re-run",
}
NEXT = {
    "landed": "nothing: it is on the default branch; check it when you like",
    "ready": "open the PR, check it, and land it",
}
LABEL = {"landed": "pivotal:landed", "ready": "pivotal:ready", "draft": "pivotal:blocked", "failed": "pivotal:blocked"}
STATUS_LABELS = ("pivotal:building", "pivotal:ready", "pivotal:landed", "pivotal:blocked")


@dataclass(frozen=True)
class Outcome:
    status: str  # landed, ready, draft or failed
    why: str = ""
    built_by: str = "none"
    reviewed_by: str = "none"
    fell_back: tuple[tuple[str, str, str], ...] = ()
    fell_back_more: int = 0  # items beyond FELL_BACK_MAX that the RESULT could not list
    cost: str = ""
    pr: int = 0
    sha: str = ""
    fix_unknown: bool = False  # RESULT "fix": "unknown": the dispatch was made and its answer is not known
    fix_failed: bool = False  # RESULT "fix" "failed": a fix-round dispatch could not be sent; the outcome is unchanged
    fix_rerun: bool = False  # RESULT "fix" "rerun": a re-run found the fix round's PR and sent nothing: an earlier run may have
    note: str = ""  # a problem the outcome does not change but the report must show (the publish job failed after it moved the base)

    @property
    def phrase(self) -> str:
        return {"landed": "landed", "ready": "ready for you"}.get(self.status, f"{self.status} ({self.why})")

    @property
    def next_step(self) -> str:
        return NEXT.get(self.status) or WHY[self.why]

    @property
    def red(self) -> bool:
        return self.status == "failed"


def failed(why: str) -> Outcome:
    return Outcome("failed", why)


def parse_result(text: str, regate: bool = False) -> Outcome:
    """The Outcome of the RESULT line. Missing is ``no_result``, anything unreadable is ``bad_result``. ``regate`` reads a
    re-gate's publish RESULT, whose ready or landed stack may name no builder or reviewer (publish reads no verdicts of the sealed run)."""
    if not text.strip():
        return failed("no_result")
    if len(text) > RESULT_MAX:
        return failed("bad_result")
    try:
        data = json.loads(text)
    except ValueError:
        return failed("bad_result")
    try:
        return _read_result(data, regate)
    except (KeyError, TypeError, ValueError):
        return failed("bad_result")


def _agent(who: object, allow_none: bool = True) -> str:
    """A route spec re-emitted from route.parse_entry, or ``none``; anything else is a ValueError."""
    if who == "none" and allow_none:
        return who
    return route.clean_spec(who)


def _read_result(data: object, regate: bool = False) -> Outcome:
    if not isinstance(data, dict) or not set(data) <= RESULT_KEYS:
        raise ValueError("shape")
    status = data["status"]
    if status not in LABEL:
        raise ValueError("status")
    why = data.get("why", "")
    if status in ("draft", "failed"):
        if why not in WHY:
            raise ValueError("why")
    elif why != "":
        raise ValueError("why")
    built, reviewed = (_agent(data.get(key, "none")) for key in ("built_by", "reviewed_by"))
    cost = data.get("cost", "")
    if not isinstance(cost, str) or (cost and COST.fullmatch(cost) is None):
        raise ValueError("cost")
    pr = data.get("pr", 0)
    if isinstance(pr, bool) or not isinstance(pr, int) or not 0 <= pr <= 9_999_999_999:
        raise ValueError("pr")
    listed = data.get("fell_back", [])
    if not isinstance(listed, list) or len(listed) > FELL_BACK_MAX:
        raise ValueError("fell_back")
    more = data.get("fell_back_more", 0)
    if isinstance(more, bool) or not isinstance(more, int) or not 0 <= more <= FELL_BACK_MORE_MAX:
        raise ValueError("fell_back_more")
    fell = []
    for item in listed:
        if not isinstance(item, dict) or set(item) != {"from", "to", "reason"}:
            raise ValueError("fell_back item")
        src, dst, reason = item["from"], item["to"], item["reason"]
        src = _agent(src, allow_none=False)
        dst = dst if dst == "no_route" else _agent(dst, allow_none=False)
        if reason not in route.SKIP_REASONS:
            raise ValueError("fell_back reason")
        fell.append((src, dst, reason))
    sha = data.get("sha", "")
    if not isinstance(sha, str) or (sha and job.SHA.fullmatch(sha) is None):
        raise ValueError("sha")
    if status in ("landed", "ready"):
        if not regate and (built == "none" or reviewed == "none"):  # a re-gate's publish writes none for both: it reads no verdicts
            raise ValueError("no builder or reviewer")
        if not (pr or (sha and status == "landed")):
            raise ValueError("nothing to point at")
    fix = data.get("fix", "")
    words = fix.split(" ") if isinstance(fix, str) and fix else []
    if not isinstance(fix, str) or any(w not in FIX_WORDS for w in words) or len(set(words)) != len(words):
        raise ValueError("fix")
    return Outcome(status, why, built, reviewed, tuple(fell), more, cost, pr, sha, fix_failed="failed" in words,
                   fix_unknown="unknown" in words, fix_rerun="rerun" in words)


# The RESULTs that stand over a red job: the base moved ("moved") or a pull request was opened and the base did not ("opened").
def _stands(kept: Outcome) -> str:
    """"moved", "opened" or "": landed, ready, the draft `partial_land` and `partial_land_ready` say the base moved (the last
    also names a READY PR at the tip), `partial_stack_ready` says a READY PR was opened and nothing landed. Any other draft
    or failure says nothing moved."""
    if kept.status == "landed" or (kept.status == "draft" and kept.why in ("partial_land", "partial_land_ready")):
        return "moved"
    if kept.status == "ready" or (kept.status == "draft" and kept.why == "partial_stack_ready"):
        return "opened"
    return ""


def _stand_note(kept: Outcome, gate_failed: bool, publish_failed: bool) -> str:
    what = "it moved the base" if _stands(kept) == "moved" else "it opened a pull request (the base did not move)"
    if gate_failed and publish_failed:
        return (f"the gate job failed (a slice's gate was red or it did not finish) and the publish job failed after {what} "
                "(a draft or the seal was not made): read the gate log and the publish log")
    if gate_failed:
        return f"the gate job failed (a slice's gate was red or it did not finish), and publish went on (after {what}): read the gate log"
    return f"the publish job failed after {what} (a draft or the seal was not made): read its log"


def decide(upstream: Mapping[str, str | None], result: str, has_stack: str = "", plan_why: str = "", kind: str = "go",
           regate_outcome: str = "") -> Outcome:
    """The outcome of ``_decide``, with the fix-round words of the RESULT carried over whichever outcome it is (R25): a
    dispatch publish sent, or could not send, is true whatever the run then came to."""
    outcome = _decide(upstream, result, has_stack, plan_why, kind, regate_outcome)
    kept = parse_result(result, regate=kind == REGATE_KIND)
    return replace(outcome, fix_failed=outcome.fix_failed or kept.fix_failed,
                   fix_unknown=outcome.fix_unknown or kept.fix_unknown, fix_rerun=outcome.fix_rerun or kept.fix_rerun)


def _decide_regate(upstream: Mapping[str, str | None], result: str, plan_why: str, outcome: str) -> Outcome:
    """A re-gate's outcome: ack and plan as for any run, then the replay (``regate``, with REGATE_OUTCOME), then the gate on the
    replayed head, then publish. The stages a re-gate never runs must be skipped (a stage that ran is a bad_result). A replay
    that is not unchanged is a refusal named by its word. An unchanged replay that publish ran is decided by publish's RESULT,
    read as a re-gate reads it (publish.publish_regate: a ready or landed stack, or a refusal word of publish's own); a failed
    publish keeps only a word publish named, and an unreadable one is a bad_result. An unchanged replay that publish did not run
    says nothing was sealed."""
    for name in ("ack", "plan"):
        value = upstream.get(name)
        if value == "cancelled":
            return failed("cancelled")
        if value != "success":
            if name == "plan" and plan_why in PLAN_WHY:
                return failed(plan_why)
            return failed(f"{name}_failed")
    for name in GO_STAGES_NOT_RUN:
        if upstream.get(name) not in (None, "skipped"):
            return failed("bad_result")
    replay = upstream.get("regate")
    if replay == "cancelled":
        return failed("cancelled")
    if replay != "success":  # failure, skipped (a re-gate whose replay did not run) or no value: never a pass
        return failed(f"regate_{outcome}" if outcome in REGATE_REFUSALS else "regate_failed")
    if outcome != "unchanged":  # the job succeeded only for an unchanged replay (engine/regate.py): anything else is unreadable
        return failed("bad_result")
    # The gate checks the replayed head: green, or a red or cancelled gate, which nothing may seal. A gate that did not run
    # (skipped) or was not read is not a pass: nothing here reads a success from it.
    gate = upstream.get("gate")
    if gate == "cancelled":
        return failed("cancelled")
    if gate == "failure":  # publish still runs on a red replayed gate and refuses the stack with its own word: that word, if it named one
        if upstream.get("publish") == "failure":
            kept = parse_result(result, regate=True)
            if kept.status == "failed" and kept.why in publish_why():
                return kept
        return failed("gate_failed")
    if gate not in (None, "skipped", "success"):
        return failed("bad_result")
    publish = upstream.get("publish")
    if publish == "cancelled":
        return failed("cancelled")
    if publish == "failure":  # publish refused the re-gate or failed after it moved the base: only a word it named is shown
        kept = parse_result(result, regate=True)
        if _stands(kept):
            return replace(kept, note=_stand_note(kept, False, True))
        if kept.status == "failed" and (kept.why == "publish_failed" or kept.why in publish_why()):
            return kept
        return failed("bad_result")
    if publish == "success":  # publish ran and wrote its RESULT: an empty or unreadable one is not a result
        if not result.strip():
            return failed("bad_result")
        return parse_result(result, regate=True)
    if publish not in (None, "skipped"):  # a value none of the job results is: never a pass
        return failed("bad_result")
    if not result.strip():  # publish did not run: nothing was sealed
        return failed("regate_unfinished")
    return parse_result(result, regate=True)


def _decide(upstream: Mapping[str, str | None], result: str, has_stack: str = "", plan_why: str = "", kind: str = "go",
            regate_outcome: str = "") -> Outcome:
    """The outcome from the upstream job results and the RESULT line.

    ``upstream`` maps a stage name to its ``needs.<job>.result``; ack and plan are always there, the others only when
    the workflow wired them (None is not wired). A job that did not succeed fails the run, whatever the result says.
    The one exception: the gate job is skipped when assemble stacked nothing, so ``gate`` may be ``skipped`` when
    ``upstream["assemble"]`` is exactly ``success`` (checked here, not inferred from STAGES order, where an assemble
    that is not wired would pass) and it reported ``has_stack`` as exactly ``false``; any other value (empty, ``true``,
    garbage) keeps a skipped gate a failure. The second: a publish job that failed AFTER it moved the base (or opened the
    PR) writes its RESULT first, so a RESULT of `landed`, `ready`, `partial_land`, `partial_land_ready` or `partial_stack_ready` stands over the job's failure (the
    issue must not be labelled blocked while the default branch has moved), with ``Outcome.note`` saying that the job
    failed. Any other result, or a failure of any other job, keeps the failure.

    ``plan_why`` is the plan job's ``plan_why`` output: a word of its own for the one refusal that must name itself
    (``request_too_large``, ``regate_scored``) instead of reading as ``plan_failed``. Any other word, and none at all, is ``plan_failed``.
    A ``regate`` kind is decided by ``_decide_regate`` instead (its own stages).
    """
    if kind == REGATE_KIND:
        return _decide_regate(upstream, result, plan_why, regate_outcome)
    for name in STAGES:
        value = upstream.get(name)
        if value is None and name not in ("ack", "plan"):
            continue
        if value == "cancelled":
            return failed("cancelled")
        if name == "gate" and value == "skipped" and has_stack == "false" and upstream.get("assemble") == "success":
            continue
        if name == "gate" and value == "failure" and upstream.get("publish") in ("success", "failure"):
            # A red slice makes the gate job red by design, and publish still lands the green prefix: a RESULT that says
            # the base moved or a pull request was opened stands over the gate's failure. Without one it is gate_failed.
            kept = parse_result(result)
            if _stands(kept):
                return replace(kept, note=_stand_note(kept, True, upstream.get("publish") == "failure"))
        if name == "publish" and value == "failure":
            kept = parse_result(result)  # the base may have moved before a later step of the job failed: the result says so
            if _stands(kept):
                return replace(kept, note=_stand_note(kept, False, True))
            if kept.status == "failed" and kept.why in publish_why():  # publish said what went wrong: that word, not a generic one
                return kept
        if value != "success":  # failure, skipped, empty, or a value that is none of the four
            if name == "plan" and plan_why in PLAN_WHY:
                return failed(plan_why)
            return _refine(failed(f"{name}_failed"), name, result)
    return parse_result(result)


# The stages whose failure is a failed slice, which publish names in RESULT: the job is red by design (build, review) or
# because it carried the failure on (assemble, gate), so its own word says less than publish's.
SLICE_STAGES = ("build", "review", "assemble", "gate")
# The reasons publish gives a failed slice (engine/publish.py WHY_OF and FAIL_WHY, bar the generic build_failed): the only
# ones that may replace ``<stage>_failed``. candidate_only and publish_failed say less about the slice, not more.
SLICE_FAILURE_WHY = frozenset({
    "workflow_change", "conflict", "secret_in_patch", "no_route", "no_secret", "gate_red", "baseline_red", "branch_stale",
    "agent_no_output",
})


def _refine(outcome: Outcome, stage: str, result: str) -> Outcome:
    """A failed slice stage keeps the reason publish found (secret_in_patch, no_secret, ...) instead of ``<stage>_failed``.

    Only ever a failure for another failure, and only by a reason in SLICE_FAILURE_WHY: a result that is a draft, landed,
    ready, unreadable, generic or `candidate_only` leaves ``<stage>_failed`` as it is, and a failure of ack or plan is never refined, so a result can not make a run green or
    hide that it never got going. The fall-through items of the RESULT are kept for every stage, publish included."""
    found = parse_result(result)
    if stage not in SLICE_STAGES or found.status != "failed" or found.why not in SLICE_FAILURE_WHY:
        # The reason stays, the facts of the run do not: the fall-through that led here is shown beside it (R5).
        return replace(outcome, fell_back=found.fell_back, fell_back_more=found.fell_back_more)
    return found


def outcome_line(o: Outcome) -> str:
    """``<outcome> · built by X, reviewed by Y[, fell back from Z (why)][, cost C]``, the part after the title."""
    who = f"built by {o.built_by}, reviewed by {o.reviewed_by}"
    for src, _dst, reason in o.fell_back[:SHOWN_FELL_BACK]:
        who += f", fell back from {src} ({reason})"
    unseen = max(len(o.fell_back) - SHOWN_FELL_BACK, 0) + o.fell_back_more
    if unseen:
        who += f", and {unseen} more fell back"
    if o.cost:
        who += f", cost {o.cost}"
    return f"{o.phrase} · {who}"


def link_of(repo: str, o: Outcome, run: str) -> str:
    """The PR when the outcome names one, else the landed commit, else the run: always built from validated parts."""
    if o.pr:
        return f"{job.ROOT_LINK}{repo}/pull/{o.pr}"
    if o.sha:
        return f"{job.ROOT_LINK}{repo}/commit/{o.sha}"
    return run


def message_text(repo: str, title: str, o: Outcome, link: str) -> str:
    return f"{repo} · {title} · {outcome_line(o)} · {link}"


def kaggle_line(env: Mapping[str, str]) -> str:
    """One fixed line about the models-up job, or "" when it did not run (skipped or not wired).

    ``MODELS_UP_RESULT`` is ``needs.models-up.result`` and ``KAGGLE_WHY`` its ``kaggle_why`` output. Only a word of
    ``modelsup.WHY`` is ever printed (its fixed text, never the value), so the output cannot carry text from anywhere else;
    an empty or unknown word (the up step died before it wrote one) says so. This line informs: it never changes the
    outcome, so nothing becomes landed or green by a word here (decide() does not see it).
    """
    result = env.get("MODELS_UP_RESULT", "")
    if result in ("", "skipped"):
        return ""
    from engine import modelsup  # noqa: PLC0415 - modelsup imports job

    word = env.get("KAGGLE_WHY", "")
    if word in modelsup.WHY:
        # "ok" only when the job itself succeeded: a word left by a job that then failed or was cancelled is not ok.
        good = result == "success" and word in modelsup.OK_WHY
        line = f"kaggle: {'ok' if good else 'not ok'} ({word}): {modelsup.WHY[word]}"
        if result != "success":
            line += f" [the models-up job ended {result}]"
        if good:
            line += " [the keyless route check is off by default: ok means a server answered with the key]"
        return line
    ended = f"with {result}" if result in ("success", "failure", "cancelled") else "unclear"
    return f"kaggle: the models-up job ended {ended} and recorded no reason; each build checked the endpoint again"


FIX_LINE = "fix: "


def without_fix_lines(body: str) -> str:
    """A comment body without its fix-round lines and its runner minutes line: a re-run of the same outcome is the same comment,
    whatever fix words the first run and the re-run came to (the first run sent the round, the re-run found it sent), and whatever
    jobs the re-run's attempt holds (the minutes line of a re-run counts that attempt's jobs only)."""
    return "\n".join(line for line in body.splitlines() if not line.startswith((FIX_LINE, MINUTES_PREFIX)))


# ---- the runner minutes line ----
#
# GitHub bills a hosted job's run time in whole minutes, each job rounded up on its own (a job of 61 seconds is 2 minutes):
# https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-actions/about-billing-for-github-actions
# Self-hosted runners are not billed. Their minutes are shown beside the hosted ones, so the line is the run's job time, not a bill.
# The jobs are read by the report job's own step, into JOBS_FILE: the REST answer of repos/{repo}/actions/runs/{id}/jobs, which
# carries the runner name and labels the hosted split needs. ``gh run view --json jobs`` does not (gh 2.87.3 exports no runner).
# The report job is excluded: a job cannot time its own end. A re-run reads the latest attempt's jobs only.
JOBS_MAX = 512 * 1024  # bytes: a page of 100 jobs is far below this, and a larger file is never read
JOBS_PER_PAGE = 100
JOB_NAME_MAX = 200
JOB_LABEL_MAX = 100
REPORT_JOB = "report"  # this job's name in factory.yml; a job of a caller that wraps it is named "<caller job> / report"
HOSTED_RUNNER = "GitHub Actions"  # the name of a hosted runner ("GitHub Actions 1000001")
JOB_MAX_TIME = timedelta(days=35)  # GitHub's longest run of one job: a longer one is not a real run, so the answer is unknown (F5)
HOSTED_LABEL = "ubuntu"  # a hosted label: ubuntu-24.04 and the like
MINUTES_PREFIX = "runner minutes:"
MINUTES_NAMED_MAX = 3  # the names of unfinished jobs the line prints, then "and N more"
UNKNOWN_MINUTES = "runner minutes: unknown (could not read the run's jobs)"


@dataclass(frozen=True)
class JobMinutes:
    hosted: int  # whole minutes of the hosted jobs
    self_hosted: int  # whole minutes of the self-hosted jobs (not billed)
    unfinished: tuple[str, ...]  # the names of jobs with no completed time: 0 minutes, and named


def _stamp(value: object) -> datetime | None:
    """A job time, or None when the job has none. Anything that is not a zoned time is a ValueError."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("time")
    when = datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError("zone")
    return when


def job_minutes(text: str) -> JobMinutes | None:
    """The billed minutes of a run's jobs from the REST answer, or None when the answer cannot be read or is cut short.

    The answer is one page of at most JOBS_PER_PAGE jobs, and its total_count must equal the jobs it holds: a partial answer
    is never counted short (F5). Each job is checked by shape and length before a time is read. A job with no completed time
    counts 0 and is named; a job that never got a runner or was skipped costs nothing. Hosted means a runner named by GitHub
    or a label starting ubuntu. ``ceil`` on a timedelta is exact: a minute is 60 seconds, never a float.
    """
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
            started, completed = _stamp(entry.get("started_at")), _stamp(entry.get("completed_at"))
            if completed is None:
                unfinished.append(name)
                continue
            if entry.get("conclusion") == "skipped" or runner is None:
                continue  # never ran on a runner: not billed
            if started is None:
                return None  # a completed job that ran on a runner with no start: its minutes are unknown, never 0 (F5)
            seconds = completed - started
            if seconds < timedelta(0) or seconds > JOB_MAX_TIME:
                return None
            minutes = -(-seconds // timedelta(minutes=1))  # ceil: 60 seconds is 1 minute, 61 is 2
            if runner.startswith(HOSTED_RUNNER) or any(label.startswith(HOSTED_LABEL) for label in labels):
                hosted += minutes
            else:
                self_hosted += minutes
    except (ValueError, TypeError, RecursionError):  # a jobs file nested past the parser's depth is unknown, never a crash
        return None
    return JobMinutes(hosted, self_hosted, tuple(unfinished))


def minutes_line(found: JobMinutes | None) -> str:
    """``runner minutes: T (hosted: H, self-hosted: S); estimated; excludes the report job itself``, then the unfinished jobs
    named, or the unknown line when the jobs could not be read. It never changes the outcome or a label."""
    if found is None:
        return UNKNOWN_MINUTES
    line = (f"{MINUTES_PREFIX} {found.hosted + found.self_hosted} (hosted: {found.hosted}, self-hosted: {found.self_hosted}); "
            "estimated; excludes the report job itself")
    if found.unfinished:
        names = [job.clean_text(name, "a job", JOB_NAME_MAX) for name in found.unfinished[:MINUTES_NAMED_MAX]]
        more = len(found.unfinished) - MINUTES_NAMED_MAX
        tail = ", ".join(names) + (f" and {more} more" if more > 0 else "")
        line += f"; not finished, counted as 0: {tail}"
    return line


def read_jobs(env: Mapping[str, str]) -> JobMinutes | None:
    """The run's jobs from JOBS_FILE, or None when it is unset, not a regular file of at most JOBS_MAX bytes, or not readable.

    The file is opened without following a link and without blocking on a FIFO, and it is checked after it is open, so a symlink
    or a device is never read (the file is gh's answer, and still a file the job did not write itself: F2, F5).
    """
    path = env.get("JOBS_FILE", "")
    if not path:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > JOBS_MAX:
            return None
        data = os.read(fd, JOBS_MAX + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > JOBS_MAX:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return job_minutes(text)


def comment_body(run_number: int, o: Outcome, run: str, pr_link: str, kaggle: str = "", minutes: str = "") -> str:
    lines = [f"🏁 run #{run_number} {outcome_line(o)}"]
    lines += [route.FellBack(src, dst, reason).text for src, dst, reason in o.fell_back]  # the one line route.py prints
    if o.fell_back_more:
        lines.append(f"{o.fell_back_more} more fell back and are not listed")
    if kaggle:
        lines.append(kaggle)
    if minutes:
        lines.append(minutes)
    lines += [f"{FIX_LINE}{note}" for flag, note in ((o.fix_failed, FIX_FAILED_NOTE), (o.fix_unknown, FIX_UNKNOWN_NOTE),
                                                 (o.fix_rerun, FIX_RERUN_NOTE)) if flag]
    lines.append(f"next: {o.next_step}")
    if pr_link:
        lines.append(f"pr: {pr_link}")
    lines.append(f"run: {run}")
    return "\n".join(lines)


def summary_text(title: str, o: Outcome, comment: str, problems: Sequence[str]) -> str:
    out = [f"## {o.phrase}", "", f"**{title}**", ""]
    out += [f"- {line}" for line in comment.splitlines()[1:]]
    out += [f"- problem: {p}" for p in problems if p not in comment]  # a fix note is already a line of the comment
    return "\n".join(out) + "\n"


def already_posted(env: Mapping[str, str], repo: str, number: int, body: str) -> bool:
    """True when the bot already posted exactly this body on the issue (a re-run of the same outcome). Reading only."""
    out = job.gh(
        env, "api", "--paginate", f"repos/{repo}/issues/{number}/comments?per_page=100",
        "--jq", ".[] | {login: .user.login, body}",
    )
    for line in out.splitlines():
        try:
            comment = json.loads(line)
        except ValueError:
            raise JobError("the comment list is not JSON") from None
        if isinstance(comment, dict) and comment.get("login") == BOT and isinstance(comment.get("body"), str) \
                and without_fix_lines(comment["body"]) == without_fix_lines(body):
            return True
    return False


def notify(env: Mapping[str, str], message: str) -> str | None:
    """Send the message to the ntfy topic. None when sent or skipped, else the problem (never naming the topic).

    The topic goes to curl through a config on stdin and the message through a file, so neither is in argv.
    """
    topic = env.get("PIVOTAL_NTFY", "")
    if not topic:
        print("ntfy: PIVOTAL_NTFY is not set; no push message", file=sys.stderr)
        return None
    if NTFY_TOPIC.fullmatch(topic) is None:
        return "ntfy: PIVOTAL_NTFY is not a valid topic name"
    clean_env = {k: v for k, v in env.items() if k not in ("GH_TOKEN", "PIVOTAL_NTFY")}
    try:
        with tempfile.TemporaryDirectory(dir=env.get("RUNNER_TEMP") or None) as tmp:
            path = Path(tmp) / "message"
            path.write_text(message, encoding="utf-8")
            # curl is a bare name on purpose: the report job pins no curl path and passes its own environment on (minus the token
            # and the topic), so curl is found on that PATH. An absolute path would bypass the fake curl that the tests put on PATH.
            done = subprocess.run(
                ["curl", "-q", "--silent", "--show-error", "--fail", "--max-time", "20", "--proto", "=https",
                 "--config", "-", "--data-binary", f"@{path}"],
                input=f'url = "{NTFY_URL}{topic}"\n', capture_output=True, text=True, check=False,
                timeout=NTFY_TIMEOUT_SECONDS, env=clean_env,
            )
    except (OSError, ValueError, subprocess.SubprocessError):
        return "ntfy: curl could not run"
    if done.returncode != 0:
        return f"ntfy: curl failed with exit {done.returncode}"
    return None


def set_labels(env: Mapping[str, str], repo: str, number: int, label: str) -> None:
    """Delete the status labels the issue holds except the outcome label, then add the outcome label.

    Only the issue's label names are read (not its title); a label a person added meanwhile is never touched,
    because nothing replaces the whole set.
    """
    job.require_label(env, repo, label)
    held = job.gh(env, "api", "--paginate", f"repos/{repo}/issues/{number}/labels?per_page=100", "--jq", ".[].name")
    names = held.splitlines()
    for name in STATUS_LABELS:
        if name in names and name != label:
            job.gh(env, "api", "-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{quote(name, safe='')}")
    job.gh(env, "api", "-X", "POST", f"repos/{repo}/issues/{number}/labels", "-f", f"labels[]={label}")


def read_quiet(env: Mapping[str, str]) -> bool:
    """ack's ``quiet`` output: ``true``, ``false``, or empty when ack never wrote it (it failed first)."""
    value = env.get("QUIET", "")
    if value not in ("", "true", "false"):
        raise JobError("QUIET must be true or false")
    return value == "true"


def read_upstream(env: Mapping[str, str]) -> dict[str, str | None]:
    """Each stage's job result from ``<STAGE>_RESULT``: ack and plan always, the later stages only when set."""
    found: dict[str, str | None] = {}
    for name in STAGES:
        found[name] = env.get(f"{name.upper()}_RESULT")
        if found[name] is None and name in ("ack", "plan"):
            found[name] = ""
    found["regate"] = env.get("REGATE_RESULT")  # the re-gate's replay: read by _decide_regate, and a go run's is "skipped"
    return found


def report(env: Mapping[str, str]) -> int:
    repo = job.read_repo(env)
    kind, _trusted = job.read_kind(env)
    quiet = read_quiet(env)
    job.read_engine_sha(env)
    if quiet:
        print("quiet: ack found the level starts no run of this kind", file=sys.stderr)
        return 0
    run_number = job.read_number(env.get("RUN_NUMBER", ""), "run number")
    attempt = job.read_number(env.get("RUN_ATTEMPT", "1"), "run attempt")
    run_id = job.read_number(env.get("RUN_ID", ""), "run id", job.RUN_ID_DIGITS)
    run = f"{job.ROOT_LINK}{repo}/actions/runs/{run_id}"
    for label in STATUS_LABELS:
        job.label_name(label)
    upstream = read_upstream(env)
    outcome = decide(upstream, env.get("RESULT", ""), env.get("HAS_STACK", ""), env.get("PLAN_WHY", ""), kind=kind,
                     regate_outcome=env.get("REGATE_OUTCOME", ""))
    # A run that never got going (ack or plan did not succeed) may be one ack refused because the issue was
    # edited: its title is never read or printed, only the number and the fixed text.
    got_going = upstream["ack"] == "success" and upstream["plan"] == "success"
    try:
        number = job.read_number(env.get("ISSUE", ""), "issue")
    except JobError:
        number = 0
    problems: list[str] = [outcome.note] if outcome.note else []
    if outcome.fix_failed:
        problems.append(FIX_FAILED_NOTE)
    if outcome.fix_unknown:
        problems.append(FIX_UNKNOWN_NOTE)
    # A note is shown and never makes the job red: a re-run that sent nothing is the normal case (R19).
    notes: list[str] = [FIX_RERUN_NOTE] if outcome.fix_rerun else []
    title = f"issue #{number}" if number else "no issue"
    if number and got_going:
        try:
            data = job.gh_json(env, "api", f"repos/{repo}/issues/{number}")
            if isinstance(data, dict) and isinstance(data.get("title"), str) and "pull_request" not in data:
                title = job.clean_text(data["title"], title, TITLE_MAX)
        except JobError as err:
            problems.append(f"the issue could not be read: {err}")
    target = link_of(repo, outcome, run)
    pr_link = "" if target == run else target
    minutes = minutes_line(read_jobs(env))  # a read that fails says unknown; it never changes the outcome
    comment = comment_body(run_number, outcome, run, pr_link, kaggle_line(env), minutes)
    message = message_text(repo, title, outcome, target)
    print(f"outcome: {message}", file=sys.stderr)
    if number:
        try:
            if attempt > 1 and already_posted(env, repo, number, comment):
                print("this outcome is already commented; not posting it twice", file=sys.stderr)
            else:
                job.gh(env, "api", "-X", "POST", f"repos/{repo}/issues/{number}/comments", "-f", f"body={comment}")
        except JobError as err:
            problems.append(f"the comment was not posted: {err}")
        try:
            set_labels(env, repo, number, LABEL[outcome.status])
        except JobError as err:
            problems.append(f"the labels were not set: {err}")
    else:
        print("no issue to comment on or label", file=sys.stderr)
    problem = notify(env, message)
    if problem:
        problems.append(problem)
    path = env.get("GITHUB_STEP_SUMMARY", "")
    if path:
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(summary_text(title, outcome, comment, problems + notes))
        except OSError:
            problems.append("the step summary could not be written")
    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    for problem in problems:
        print(f"problem: {problem}", file=sys.stderr)
    return 1 if outcome.red or problems else 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m engine.report")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("post", help="the report job: one comment, one message, the labels, the step summary")
    summary = commands.add_parser("summary", help="write the redacted summary of an agent log")
    summary.add_argument("--log", required=True, type=Path, help="the raw agent log")
    summary.add_argument("--out", required=True, type=Path, help="the summary file to write")
    summary.add_argument(
        "--secret", required=True, action="append", type=build.env_name, metavar="NAME",
        help="a secret the agent held, by environment name; repeat for more",
    )
    args = parser.parse_args(argv)
    if args.command == "post":
        code = 1
        try:
            code = report(os.environ if env is None else env)
        except JobError as err:
            print(f"refused: {err}", file=sys.stderr)
        return code

    held = build.held_values(args.secret, os.environb)
    if held.problem:
        print("failed: scan_incomplete")
        print(f"problem: {held.problem}")
        return 1
    try:
        log = args.log.read_bytes()
    except OSError:
        print("failed: scan_incomplete")
        print("problem: the agent log cannot be read")
        return 1
    result = redacted_summary(log, held.values, held.skipped)
    args.out.write_text(result.text, encoding="utf-8")
    print("withheld" if result.withheld else "ok")
    for name in held.skipped:
        print(f"skipped: {name} (shorter than {build.MIN_SECRET_BYTES} bytes, not redacted)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
