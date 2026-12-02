"""The re-gate replay (land-regate-replay): the sealed stack's commits replayed onto a moved base, compared slice by slice.

A ``pivotal-regate`` dispatch (engine/land.py) names the issue's own stack branch, the sealed commit, the base it was gated on
and ``sealed_run``, the run that made the seal. The base moved under the sealed stack, so the factory must not rebuild the
issue's request: the sealed stack comes from that run's ``land`` artifact (land.json and pivotal.bundle), and the engine replays
its commits from the old base onto the current base. Only if every slice's diff text is byte-for-byte the one the review
judged does it write a ``land`` artifact for the replayed stack (assemble's own writer) and the ``regate-<id>`` artifact that
names its head. The gate job then runs the repo's check on each replayed head (engine/gatejob.py), and publish seals it.

The job has two steps, each its own process (factory.yml, the regate job):

- ``fetch`` is the one step that holds GH_TOKEN. It downloads the sealed run's ``land`` artifact with the land job's checked
  download (engine/hub.py ``listed`` and ``download``) and nothing else. It is non-dumpable and empties os.environ first, as
  every step that holds a token does (engine/land.py ``main``). Actions read only.
- ``run`` holds no token and runs no repo code. The only program it starts is /usr/bin/git, on a scratch repository it made
  itself, with a clean configuration and no hooks, exactly as assemble does (engine/assemble.py ``Git``). Its objects come from
  the checkout (REPO_DIR, the default branch's full history) and from the downloaded bundle, never from origin.

THE RULE (the owner's): a change must not be rebuilt or re-reviewed just because an unrelated commit reached the default
branch. But a change is sealed ONLY if the patch the review judged is the patch that would land. So:

- the stack's commits (each one a slice's single commit, as assemble makes them) are replayed onto the current base with the
  same per-commit ``git am --3way`` and the same hardening assemble uses (engine/assemble.py ``apply_patch``), one slice at a
  time: no hook, no filter, a fixed identity, the `.github` and unsafe-path checks. A commit that does not apply is a refusal
  (``conflict``), never a merge. A slice whose change the new base already carries is a no-op git records no commit for, and
  its replayed diff is empty, which differs from the sealed slice's;
- each slice's change is ``git diff --binary <parent> <commit>``, its diff text with the context lines included, and a slice
  is unchanged only when that text is byte-identical to the sealed slice's after exactly two substitutions
  (``normalized_diff``): the blob ids on an ``index`` line become nothing (the rest of the line, a mode or nothing, stays)
  and the start numbers and the function context of an ``@@`` header become ``N``. Nothing else is touched, so a
  whitespace-only difference, a different mode, a missing ``\\ No newline at end of file`` marker, a different binary literal
  or a different context line is ``changed``.

Every slice is compared, never the stack's net change (two slices can cancel out). Equal diffs mean the replayed tree differs
from the new base by exactly the change the old base differed by: the review's verdict still describes it, and the new head is
safe to gate and seal. A different diff is ``changed`` with the 1-based position of the first slice that differs; nothing is
sealed and the issue gets the reason. A conflict is likewise never sealed. Nothing here writes to GitHub; the job only prints
and writes its outputs.
"""

import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

if __package__ in (None, ""):  # run as a script under python3 -I, which puts no directory on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import assemble, buildjob, hub, job, plan, publish, seal  # noqa: E402
from engine.assemble import Git, GitError, SliceFailure  # noqa: E402
from engine.job import JobError  # noqa: E402

# The fixed words a re-gate can end with. Every one is a named reason for the issue comment (F5), and the set is fixed for
# the whole re-gate: the replay's own refusals plus the words the later steps can end with (the gate on the replayed head, the
# seal it makes, the land.json and the bundle it reconstructs), so a downstream job never reads a word it does not know.
UNCHANGED = "unchanged"  # every slice's normalized diff is the sealed slice's: gate and seal the new head
CHANGED = "changed"  # a slice's diff text differs, first_changed names it: never sealed
OUTCOMES = ("unchanged", "changed", "conflict", "workflow_change", "internal", "bad_input",
            "sealed_mismatch", "drafts", "scored", "land_differs", "sealed_invalid", "bundle_mismatch", "download_failed")

# The ``regate-<id>`` artifact: one ``regate.json``, the hostile record of what the replay did (engine/gate.py schema
# style). The gate and publish jobs read it as untrusted input, so it is size-capped, regular-file-only and re-validated
# before use. ``unchanged`` and ``changed`` name the replayed head (the head the gate checks and publish seals), and
# ``first_changed`` names the first slice whose diff text differs (0 when none does); every refusal names neither, so a
# consumer can never gate a head a refusal named. ``base_sha`` is the new base the stack was replayed onto, ``sealed_sha``
# the previous seal and ``old_base_sha`` the base it was gated on (both for the new seal's body, engine/seal.py).
REGATE, REGATE_VERSION = "regate.json", 1
REGATE_KEYS = frozenset({"version", "issue", "outcome", "head", "first_changed",
                         "base_sha", "sealed_sha", "old_base_sha", "branch"})
MAX_REGATE_BYTES = 8 * 1024
MAX_SLICES = assemble.MAX_COMMITS  # the stack's commits; apply_patch refuses a longer one


class RegateArtifactError(ValueError):
    """A regate.json breaks the schema. The message names the rule, never a value."""


class RegateError(ValueError):
    """The replay could not produce an unchanged stack. ``outcome`` and ``reason`` are the fixed words of a refusal."""

    def __init__(self, outcome: str, reason: str):
        super().__init__(f"{outcome}: {reason}")
        self.outcome, self.reason = outcome, reason


@dataclass
class Replay:
    """What the replay produced: the new stack's head, one replayed commit per slice (oldest first, a slice that was already on
    the new base keeps its parent) and the 1-based position of the first slice whose diff text differs from the sealed
    slice's, 0 when every slice is byte-identical."""
    head: str
    commits: list[str]
    first_changed: int

    @property
    def unchanged(self) -> bool:
        return self.first_changed == 0


def normalized_diff(git: Git, parent: str, head: str) -> bytes:
    """The diff text of ``parent..head`` (``git diff --binary --no-color --no-ext-diff --no-textconv``) after exactly two
    substitutions: the blob ids of an ``index`` line become nothing (the rest of the line, a mode or nothing, stays) and the
    start numbers and the function context of an ``@@`` header become ``N`` (``@@ -N,7 +N,7 @@``). Nothing else is touched:
    the context lines, the counts, the ``\\ No newline at end of file`` markers, the mode lines and a binary patch's literal
    are compared exactly as git printed them, so a whitespace-only difference, a different mode or a missing marker is a
    difference."""
    diff = git.run("diff", "--binary", "--no-color", "--no-ext-diff", "--no-textconv", parent, head).stdout
    d = re.sub(rb'^index [0-9a-f]+\.\.[0-9a-f]+', b'index', diff, flags=re.M)
    return re.sub(rb'^@@ -\d+((?:,\d+)?) \+\d+((?:,\d+)?) @@.*$', rb'@@ -N\1 +N\2 @@', d, flags=re.M)


def stack_commits(git: Git, old_base: str, sealed: str) -> list[str]:
    """The sealed stack's commits, oldest first: one per slice, as assemble makes them. The stack is a line of commits with
    exactly one parent each, and its first commit's parent is OLD_BASE_SHA; anything else (a merge, a stack that does not
    start on the old base) is bad_input, never a replay."""
    rows = [row.split() for row in git.out("rev-list", "--reverse", "--parents", f"{old_base}..{sealed}").splitlines()]
    if not rows:
        raise RegateError("bad_input", "the stack has no commits above OLD_BASE_SHA")
    if any(len(row) != 2 for row in rows):
        raise RegateError("bad_input", "the stack is not a line of single-parent commits")
    if rows[0][1] != old_base:
        raise RegateError("bad_input", "the stack's first commit is not on OLD_BASE_SHA")
    return [row[0] for row in rows]


def refusal(err: SliceFailure) -> RegateError:
    """The fixed word for a slice the replay cannot take: a workflow-file change is workflow_change, a patch that does not
    apply is conflict, and every other refusal of the patch (an unsafe path, a bad or oversized patch) is bad_input."""
    if err.outcome == "blocked":
        return RegateError("workflow_change", err.reason)
    if err.outcome == "conflict":
        return RegateError("conflict", err.reason)
    return RegateError("bad_input", err.reason)


def replay(git: Git, old_base: str, sealed: str, new_base: str, base_time: int) -> tuple[str, list[str]]:
    """(new head, one new commit per slice) of the stack replayed onto ``new_base``. Each slice is applied on its own with
    the same hardened per-commit ``git am --3way`` the first assemble run used (engine/assemble.py ``apply_patch``), so the
    replay is as deterministic as that run; a slice the new base already carries is a no-op git records no commit for, and
    the slice's head stays where it was, which the caller reads as an empty diff. A commit that does not apply is
    ``conflict``; a workflow-file change is ``workflow_change``; a patch the replay cannot take (an unsafe path, a bad or
    oversized patch) is ``bad_input``. The commits are recreated
    under the fixed identity and dates, so the re-gate is deterministic too."""
    old_commits = stack_commits(git, old_base, sealed)
    head, commits = new_base, []
    for position, old in enumerate(old_commits, start=1):
        parent = old_base if position == 1 else old_commits[position - 2]
        mailbox = git.run("format-patch", "--stdout", "--binary", "--no-ext-diff", "--no-textconv",
                          f"{parent}..{old}").stdout
        try:
            patches = assemble.scan_mails(git, mailbox)
        except SliceFailure as err:
            raise refusal(err) from None
        try:
            made, _files = assemble.apply_patch(git, mailbox, patches, base_time,
                                                onto=head, before=position - 1)
        except SliceFailure as err:
            # A slice whose change the new base already carries is a no-op: git am --3way succeeds (the three-way
            # merge finds the change already applied) but creates no commit. assemble.apply_patch treats an empty
            # commit list as "failed: bad_patch". For regate, the patches come from format-patch on real commits,
            # so this outcome reliably means a no-op. Treat it as such and continue without advancing the head.
            if err.outcome == "failed" and err.reason == "bad_patch":
                commits.append(head)
                continue
            raise refusal(err) from None
        if made:
            head = made[-1]
        commits.append(head)
    return head, commits


def decide(git: Git, old_base: str, sealed: str, new_base: str, base_time: int) -> Replay:
    """Replay the stack onto ``new_base`` and compare each slice's diff text with the sealed slice's. Raises RegateError
    (``conflict``, ``workflow_change``, ``bad_input``, ``internal``) when the replay itself fails; a replay that succeeds but differs is a
    ``Replay`` whose ``first_changed`` names the first slice that differs (0 when none does), never an exception, so the
    caller decides what to do with it."""
    old_commits = stack_commits(git, old_base, sealed)
    head, commits = replay(git, old_base, sealed, new_base, base_time)
    if len(commits) != len(old_commits):
        raise RegateError("internal", "commit_count")
    first = 0
    for position, (old, new) in enumerate(zip(old_commits, commits), start=1):
        old_parent = old_base if position == 1 else old_commits[position - 2]
        new_parent = new_base if position == 1 else commits[position - 2]
        if normalized_diff(git, old_parent, old) != normalized_diff(git, new_parent, new):
            first = position
            break
    return Replay(head, commits, first)


# ------------------------------------------------------------------------------------------------- the stack check
#
# check_stack is the trust decision of a re-gate (the RULE in the docstring above): the replayed stack is the sealed one only
# when each of the sealed run's candidates is carried unchanged and nothing else of the two land.json files differs. It does
# I/O only through git, on the scratch repository. ``round`` is not checked: it is not a land.json key.

OK = "ok"  # check_stack: the replayed stack is the sealed one; Verdict.slices are its candidates, in stack order
BAD_INPUT, SEALED_MISMATCH, DRAFTS, SCORED, LAND_DIFFERS, CHANGED = (
    "bad_input", "sealed_mismatch", "drafts", "scored", "land_differs", "changed")  # refusals: words of OUTCOMES

LAND_SKIP = frozenset({"base_sha", "bundle"})  # the top-level keys a replay changes by design
SLICE_SKIP = frozenset({"head", "commits"})  # a slice's head and commits: the replay's own commits, compared by their diffs


@dataclass(frozen=True)
class Verdict:
    """check_stack's answer. ``outcome`` is ``OK`` (``slices`` are the confirmed candidates, in stack order) or the first
    refusal that applies (``reason``: a fixed rule text, which names a slice where a slice is at fault)."""
    outcome: str
    reason: str = ""
    slices: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.outcome == OK


def _replayed_land_is_readable(data: object) -> bool:
    """Whether a replayed land.json has the schema's keys and names its heads and commits as SHAs. Every other rule is the
    comparison's: a difference is land_differs, never a refusal to read (a commit list of any length is compared, not read)."""
    if not isinstance(data, dict) or set(data) != assemble.LAND_KEYS or not _is_sha(data["base_sha"]):
        return False
    if not isinstance(data["slices"], list):
        return False
    for item in data["slices"]:
        if not isinstance(item, dict) or set(item) != assemble.SLICE_KEYS:
            return False
        head = item["head"]
        if (head is None and item["outcome"] == "candidate") or (head is not None and not _is_sha(head)):
            return False
        if not isinstance(item["commits"], list) or not all(_is_sha(commit) for commit in item["commits"]):
            return False
    return True


def _same_json(a: object, b: object) -> bool:
    """Whether two parsed JSON values are the same value of the same type. Python's == calls 1, 1.0 and True equal, so a
    replayed land.json whose types drifted (score 1 -> 1.0, has_stack true -> 1) would pass a plain comparison."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _land_difference(old: Mapping, new: Mapping) -> str:
    """"" when the replayed land.json equals the sealed one everywhere the replay changes nothing by design, else the rule text
    of the first difference. Equal means the same JSON value of the same type (``_same_json``). A slice is named by its 1-based
    position, never by a value read from the replayed file."""
    for key in sorted(assemble.LAND_KEYS - LAND_SKIP - {"slices"}):
        if not _same_json(old[key], new[key]):
            return f"{key} differs"
    if len(old["slices"]) != len(new["slices"]):
        return "the number of slices differs"
    for position, (before, after) in enumerate(zip(old["slices"], new["slices"]), start=1):
        for key in sorted(assemble.SLICE_KEYS - SLICE_SKIP):
            if not _same_json(before[key], after[key]):
                return f"slice {position} {key} differs"
        if after["commits"] != [after["head"]]:
            return f"slice {position} commits are not exactly its head"
    return ""


def check_stack(git: Git, old_land: Mapping, new_land: Mapping, sealed_sha: str, old_base: str) -> Verdict:
    """The replayed stack is the sealed one, or the first refusal that applies (the words are regate's OUTCOMES).

    ``old_land`` is the sealed run's land.json (already read by assemble.read_land), ``new_land`` the replayed stack's,
    ``sealed_sha`` and ``old_base`` the dispatch's values, and ``git`` the scratch repository that holds both stacks' commits.
    The checks, in this order:

    - ``sealed_mismatch``: sealed_sha is not the last candidate's head, or old_base is not old_land's base_sha;
    - ``drafts``: a slice of the sealed run is not a stack candidate (a draft or a failure: its head sits on the old base);
    - ``scored``: a candidate has a score target, which a re-gate cannot reproduce;
    - ``land_differs``: the lands differ anywhere but base_sha, bundle, and each slice's head and commits, or a new slice's
      commits are not exactly its head;
    - ``changed``: a candidate's normalized_diff (against its parent in the stack) differs between the stacks; the reason
      names the slice.

    ``new_land["base_sha"]`` is trusted as the replayed stack's base: it is not compared with the sealed base (it is
    LAND_SKIP), and the replayed commits are read on it. Only the caller knows the base the dispatch names, so the caller
    (publish) must compare ``new_land["base_sha"]`` with the dispatch's BASE_SHA before it seals; this function does not.

    Anything unreadable, or a stack the scratch repository does not hold as the lands say, is ``bad_input``, never ``ok``
    (F5). Only ``ok`` is landable: ``Verdict.slices`` are the candidates the replayed stack carries."""
    try:
        old = assemble.check_land(old_land)
    except assemble.LandError as err:
        return Verdict(BAD_INPUT, f"the sealed land.json is not valid: {err}")
    if not _replayed_land_is_readable(new_land):
        return Verdict(BAD_INPUT, "the replayed land.json does not have the schema's keys and SHAs")
    stack = [s for s in old["slices"] if s["outcome"] == "candidate"]
    if not stack or sealed_sha != stack[-1]["head"] or old_base != old["base_sha"]:
        return Verdict(SEALED_MISMATCH, "the sealed sha is not the last candidate's head on the base the stack was gated on")
    if any(s["outcome"] != "candidate" for s in old["slices"]):
        return Verdict(DRAFTS, "a slice of the sealed run is not a stack candidate, so its head cannot be carried")
    if any(s["target"] for s in stack):
        return Verdict(SCORED, "a candidate carries a score target, which a re-gate cannot reproduce")
    difference = _land_difference(old, new_land)
    if difference:
        return Verdict(LAND_DIFFERS, difference)
    old_heads = [s["head"] for s in stack]
    new_heads = [s["head"] for s in new_land["slices"] if s["outcome"] == "candidate"]
    try:
        # Each stack must be the line of commits its land.json names, on its own base (a stack the repository does not hold
        # as its land says is refused, not compared).
        if stack_commits(git, old_base, sealed_sha) != old_heads:
            return Verdict(BAD_INPUT, "the sealed stack is not the candidates' commits on OLD_BASE_SHA")
        if stack_commits(git, new_land["base_sha"], new_heads[-1]) != new_heads:
            return Verdict(BAD_INPUT, "the replayed stack is not the replayed land's candidates on its base")
        for position, (sealed_slice, new_head) in enumerate(zip(stack, new_heads)):
            old_parent = old_base if position == 0 else old_heads[position - 1]
            new_parent = new_land["base_sha"] if position == 0 else new_heads[position - 1]
            if normalized_diff(git, old_parent, old_heads[position]) != normalized_diff(git, new_parent, new_head):
                return Verdict(CHANGED, f"slice {sealed_slice['id']} differs from the sealed slice's diff")
    except (RegateError, GitError):
        return Verdict(BAD_INPUT, "a commit of the two stacks could not be read from the scratch repository")
    return Verdict(OK, slices=tuple(s["id"] for s in stack))


def sealed_land(s: "Settings") -> dict:
    """The sealed run's land.json, checked, and its bundle, checked against it (assemble's readers, not copies). Each refusal
    is a fixed word: sealed_invalid (the land.json is not a land), bad_input (it is another issue's), sealed_mismatch (the run
    gated no stack on OLD_BASE_SHA) and bundle_mismatch (the bundle is not the one it describes). Nothing is trusted past these."""
    land_dir = Path(s.land_dir)
    try:
        old = assemble.read_land(land_dir / assemble.LAND)
    except assemble.LandError:
        raise RegateError("sealed_invalid", "the sealed run's land.json is not a valid land") from None
    if old["issue"] != s.issue:
        raise RegateError("bad_input", "the sealed land is for another issue")
    if old["bundle"] is None or old["base_sha"] != s.old_base:
        raise RegateError("sealed_mismatch", "the sealed run gated no stack on OLD_BASE_SHA")
    try:
        assemble.check_bundle(old, land_dir / assemble.BUNDLE)
    except assemble.LandError:
        raise RegateError("bundle_mismatch", "the sealed run's bundle is not the one its land.json describes") from None
    return old


def replayed_land(old: Mapping, base: str, commits: Sequence[str]) -> dict:
    """The replayed stack's land.json, shaped as assemble writes it on the new base: the sealed land's keys copied verbatim,
    except ``base_sha`` (the new base) and ``bundle`` (None here: write_land makes the bundle, and check_stack skips the key),
    and each candidate's ``head`` and ``commits``, which are its replayed commit and nothing else (assemble's one_commit).
    ``commits`` is one replayed commit per sealed candidate, in stack order; a different count is bad_input."""
    candidates = [entry for entry in old["slices"] if entry["outcome"] == "candidate"]
    if len(candidates) != len(commits):
        raise RegateError("bad_input", "the replayed stack is not the sealed candidates")
    replayed = iter(commits)
    slices = []
    for entry in old["slices"]:
        item = dict(entry)
        if entry["outcome"] == "candidate":
            item["head"] = next(replayed)
            item["commits"] = [item["head"]]
        slices.append(item)
    return {**old, "base_sha": base, "bundle": None, "slices": slices}


# ----------------------------------------------------------------------------------- the regate.json artifact


def _is_sha(value: object) -> bool:
    return isinstance(value, str) and job.SHA.fullmatch(value) is not None


def valid_branch(value: object) -> bool:
    """A branch ref a re-gate may fetch: ``refs/heads/…``, not an option, no ``..`` or ``+`` (which fetch reads specially)."""
    return (isinstance(value, str) and value.startswith("refs/heads/") and not value.startswith("refs/heads/-")
            and ".." not in value and "+" not in value)


def check_regate(data: object) -> dict:
    """The regate.json of a regate job, if it follows the schema exactly; else RegateArtifactError. ``unchanged`` and
    ``changed`` carry the replayed head (and ``first_changed``, 0 only for ``unchanged``); every refusal carries neither, so a
    consumer can never gate a head a refusal named (F5)."""
    if not isinstance(data, dict) or set(data) != REGATE_KEYS:
        raise RegateArtifactError("regate.json keys are not exactly the schema's")
    version = data["version"]
    if not isinstance(version, int) or isinstance(version, bool) or version != REGATE_VERSION:
        raise RegateArtifactError(f"version must be {REGATE_VERSION}")
    issue = data["issue"]
    if not isinstance(issue, int) or isinstance(issue, bool) or not 1 <= issue <= 9999999999:
        raise RegateArtifactError("issue must be a positive number")
    if data["outcome"] not in OUTCOMES:
        raise RegateArtifactError("outcome is not a fixed word")
    first = data["first_changed"]
    if not isinstance(first, int) or isinstance(first, bool) or not 0 <= first <= MAX_SLICES:
        raise RegateArtifactError("first_changed must be a slice position, 0 for none")
    if data["head"] != "" and not _is_sha(data["head"]):
        raise RegateArtifactError("head must be a commit SHA or empty")
    for name in ("base_sha", "sealed_sha", "old_base_sha"):
        if not _is_sha(data[name]):
            raise RegateArtifactError(f"{name} must be a commit SHA")
    if not valid_branch(data["branch"]):
        raise RegateArtifactError("branch is not a branch ref")
    if data["outcome"] == UNCHANGED and (not data["head"] or first):
        raise RegateArtifactError("an unchanged replay names the head and no differing slice")
    if data["outcome"] == CHANGED and (not data["head"] or first < 1):
        raise RegateArtifactError("a changed replay names the head and the first differing slice")
    if data["outcome"] not in (UNCHANGED, CHANGED) and (data["head"] or first):
        raise RegateArtifactError("a refused replay names no head and no differing slice")
    return data


def regate_text(artifact: Mapping) -> bytes:
    """The bytes of regate.json: validated, ASCII, fixed key order."""
    check_regate(artifact)
    return (json.dumps(artifact, indent=2, ensure_ascii=True) + "\n").encode("ascii")


def read_regate(path: Path, dir_fd: int | None = None) -> dict:
    """regate.json from a downloaded artifact: a regular file within the cap, JSON without duplicate keys, then
    ``check_regate``. For the gate and publish jobs. Anything else is a RegateArtifactError."""
    try:
        data = assemble.read_regular(Path(path), MAX_REGATE_BYTES, dir_fd)
    except assemble.ArtifactError as err:
        raise RegateArtifactError(f"regate.json is unreadable: {err}") from None
    try:
        parsed = json.loads(data.decode("utf-8"), object_pairs_hook=plan._no_duplicate_keys)
    except (ValueError, RecursionError):
        raise RegateArtifactError("regate.json is not valid JSON") from None
    return check_regate(parsed)


def write_artifact(out_dir: Path, artifact: Mapping) -> None:
    """Make ``out_dir`` and write the one ``regate.json`` into it, atomically and no-follow (the artifact is the only
    file, and nothing else can appear in it)."""
    out_dir.mkdir(mode=0o755)
    fd = os.open(out_dir / REGATE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(regate_text(artifact))


def _artifact(s: "Settings", outcome: str, result: "Replay | None" = None) -> dict:
    """The regate.json for this run: the replay's head and the first differing slice when there is one, and the base and
    sealed shas the new seal names regardless."""
    return {
        "version": REGATE_VERSION, "issue": s.issue, "outcome": outcome,
        "head": result.head if result else "", "first_changed": result.first_changed if result else 0,
        "base_sha": s.new_base, "sealed_sha": s.sealed, "old_base_sha": s.old_base, "branch": s.branch,
    }


# ----------------------------------------------------------------------------------------------- the job


@dataclass
class Settings:
    issue: int
    new_base: str  # BASE_SHA: the moved base, the regate job's checkout tip
    sealed: str  # SEALED_SHA: the stack's sealed head, from the dispatch
    old_base: str  # OLD_BASE_SHA: the base the stack was gated on, from the dispatch
    branch: str  # BRANCH: the issue's stack branch, from the dispatch (its ref names the bundle's stack)
    repo_dir: str  # REPO_DIR: the checkout of the default branch, with its full history: the only source of the bases
    land_dir: str  # LAND_DIR: the sealed run's land artifact, as the fetch step left it (absent when the fetch failed)
    fetched: bool  # FETCH_OUTCOME is success: the artifact was fetched; anything else refuses download_failed
    work_dir: str  # WORK_DIR: the scratch repository, which must not exist
    out_dir: str  # OUT_DIR: regate.json, which must not exist
    land_out: str  # LAND_OUT_DIR: the replayed stack's land artifact, written only when check_stack is ok; must not exist
    output: str


def _path(env: Mapping[str, str], name: str, fresh: bool) -> str:
    """An absolute path from the environment; when ``fresh``, one that does not exist yet (the job makes it)."""
    value = env.get(name, "")
    if not value or "\0" in value or not os.path.isabs(value):
        raise JobError(f"{name} must be an absolute path")
    if fresh and os.path.lexists(value):
        raise JobError(f"{name} already exists")
    return value


def read_settings(env: Mapping[str, str]) -> Settings:
    """Every input, checked; nothing is written. Anything wrong is a JobError (bad_input)."""
    issue = job.read_number(env.get("ISSUE", ""), "ISSUE")
    new_base = env.get("BASE_SHA", "")
    sealed = env.get("SEALED_SHA", "")
    old_base = env.get("OLD_BASE_SHA", "")
    for name, value in (("BASE_SHA", new_base), ("SEALED_SHA", sealed), ("OLD_BASE_SHA", old_base)):
        if job.SHA.fullmatch(value) is None:
            raise JobError(f"{name} is not a commit SHA")
    branch = env.get("BRANCH", "")
    if not valid_branch(branch):
        raise JobError("BRANCH is not a branch ref")
    return Settings(
        issue, new_base, sealed, old_base, branch,
        repo_dir=_path(env, "REPO_DIR", fresh=False), land_dir=_path(env, "LAND_DIR", fresh=False),
        fetched=env.get("FETCH_OUTCOME", "") == "success",
        work_dir=_path(env, "WORK_DIR", fresh=True), out_dir=_path(env, "OUT_DIR", fresh=True),
        land_out=_path(env, "LAND_OUT_DIR", fresh=True), output=job.read_output_path(env))


@dataclass
class Fetch:
    """What the fetch step reads: the repository, the sealed run, the one token and the directories. It is the ``Settings``
    of engine/hub.py (repo, server, token, gh), so the hub's lookups take it unchanged."""
    repo: str
    run_id: int
    token: str
    server: str
    gh: str
    land_dir: Path
    work_dir: Path


def read_fetch(env: Mapping[str, str]) -> Fetch:
    """Every input of the fetch step, checked before anything is downloaded. The token is read here and nowhere else."""
    repo = job.read_repo(env)
    run_id = job.read_number(env.get("SEALED_RUN", ""), "SEALED_RUN", job.RUN_ID_DIGITS)
    token = env.get("GH_TOKEN", "")
    if publish.TOKEN.fullmatch(token) is None:
        raise JobError("GH_TOKEN is not set or is not printable ASCII up to 4096 characters")
    server = (env.get("GITHUB_SERVER_URL") or publish.DEFAULT_SERVER).rstrip("/")
    if publish.SERVER.fullmatch(server) is None:
        raise JobError("GITHUB_SERVER_URL is not an https URL")
    gh = env.get("PIV_GH", "gh")  # the test seam of every gh caller; the workflow never sets it
    if gh != "gh" and (not os.path.isabs(gh) or "\0" in gh or os.path.basename(gh) != "gh"):
        raise JobError("PIV_GH must be an absolute path to a program named gh")
    return Fetch(repo, run_id, token, server, gh, Path(_path(env, "LAND_DIR", fresh=True)),
                 Path(_path(env, "WORK_DIR", fresh=True)))


FETCH = ("-c", "transfer.fsckObjects=true", "fetch", "-q", "--no-tags", "--no-recurse-submodules")


def _fetch(git: Git, s: Settings) -> None:
    """The objects of the replay, from the checkout and the bundle only (nothing is fetched from origin). The two bases come
    from REPO_DIR, whose history is whole (the regate job's checkout has fetch-depth 0): the replay must see whether
    OLD_BASE_SHA is on the new base (``_replay_stack``). The sealed stack comes from the bundle, which requires OLD_BASE_SHA
    (check_bundle) and so is fetched after it. A bundle whose stack branch is not SEALED_SHA is ``bundle_mismatch`` (F5)."""
    for sha in (s.new_base, s.old_base):
        git.run(*FETCH, s.repo_dir, sha)
    if git.out("cat-file", "-t", s.new_base) != "commit":
        raise RegateError("bad_input", "new_base_is_not_a_commit")
    try:  # fsck on: a stack git will not take (a `.git` entry, say) is refused here, as a stack the replay cannot take
        git.run(*FETCH, str(Path(s.land_dir) / assemble.BUNDLE), s.branch)
    except GitError:
        raise RegateError("bad_input", "the sealed stack could not be read from the sealed run's bundle") from None
    if git.run("rev-parse", "--verify", "-q", "FETCH_HEAD^{commit}", check=False).stdout.decode().strip() != s.sealed:
        raise RegateError("bundle_mismatch", "the bundle's stack branch is not SEALED_SHA")


def base_time(git: Git, ref: str) -> int:
    try:
        return int(git.out("show", "-s", "--format=%ct", ref))
    except GitError:
        raise RegateError("bad_input", "base_time") from None


def _replay_stack(git: Git, s: Settings) -> Replay:
    """Fetch, check the three shas' relations, then replay and compare. Every refusal is a RegateError (never unchanged)."""
    try:
        _fetch(git, s)
    except GitError:
        raise RegateError("bad_input", "the bases could not be fetched from REPO_DIR") from None
    # The dispatch's sealed sha must be the stack branch's head: trust pinned the payload, and a stack that moved on since
    # is a re-gate for a stack that no longer exists.
    if git.run("merge-base", "--is-ancestor", s.old_base, s.sealed, check=False).returncode != 0:
        raise RegateError("bad_input", "OLD_BASE_SHA is not an ancestor of SEALED_SHA")
    # The stack must start where the sealed stack was gated, and that base is on the moved base. A first slice named as
    # OLD_BASE_SHA is not on the new base, so it is refused here (stack_commits alone cannot tell it from a base).
    if git.run("merge-base", "--is-ancestor", s.old_base, s.new_base, check=False).returncode != 0:
        raise RegateError("bad_input", "OLD_BASE_SHA is not an ancestor of BASE_SHA")
    return decide(git, s.old_base, s.sealed, s.new_base, base_time(git, s.new_base))


def _refuse(s: Settings, outcome: str, reason: str) -> NoReturn:
    """Write the refusal's regate.json and outputs, then fail the job. Named as the refusal, so a consumer reads the word; the
    reason is a fixed rule text, never a value from the source. Never returns."""
    write_artifact(Path(s.out_dir), _artifact(s, outcome))
    job.write_outputs(s.output, {"replayed": "false", "head": "", "outcome": outcome, "published": "true"})
    raise JobError(f"the stack does not replay unchanged: {outcome}: {reason}")


def fetch(env: Mapping[str, str]) -> None:
    """The fetch step: the sealed run's ``land`` artifact, downloaded with the land job's checked client (engine/hub.py: the
    artifact is one of the run's, not expired, within its cap, and holds only land.json and pivotal.bundle). It reads the
    artifact list and downloads one artifact, and writes nothing else. A refusal is a JobError; the replay step then records
    it as download_failed (FETCH_OUTCOME)."""
    f = read_fetch(env)
    f.work_dir.mkdir(mode=0o700)
    home = f.work_dir / "home"
    home.mkdir(mode=0o700)
    client = hub.Hub(f, hub.gh_env(f, home))
    try:
        artifacts = client.pages(f"repos/{f.repo}/actions/runs/{f.run_id}/artifacts?{hub.ARTIFACT_QUERY}", "artifacts")
        hub.listed(artifacts, hub.LAND_ARTIFACT, f.run_id, hub.LAND_ARTIFACT_BYTES)
        hub.download(client, f, f.run_id, hub.LAND_ARTIFACT, f.land_dir, frozenset({assemble.LAND, assemble.BUNDLE}))
    except seal.SealError as err:
        raise JobError(f"the sealed run's land artifact is refused: {err}") from None
    print(f"fetched the land artifact of run {f.run_id}")


def run(env: Mapping[str, str]) -> None:
    """The re-gate replay. See the module docstring. Makes ``OUT_DIR`` and writes the one ``regate.json`` (the outcome, the
    replayed head and the first differing slice) and the ``replayed``, ``head``, ``outcome`` and ``published`` outputs. Every
    refusal, from the fetch to the replay, writes both and then fails the job (a non-zero exit through a JobError), so the
    refusal is on record and the upload step runs; only the input checks in read_settings run before any write.

    An unchanged replay is then checked as a whole (check_stack) before anything is written for the new stack: only an ok
    verdict writes the ``land`` artifact (``LAND_OUT_DIR``, assemble's own writer, so the bundle is the new base's) and the
    outputs the gate and publish read (positions, gate_matrix, has_stack, land_sha256, assembled, base_sha)."""
    s = read_settings(env)
    git = Git(s.work_dir, s.new_base)
    os.makedirs(s.work_dir, mode=0o700)
    try:
        git.init()
        if not s.fetched:
            raise RegateError("download_failed", "the sealed run's land artifact was not fetched")
        old = sealed_land(s)
        result = _replay_stack(git, s)
    except RegateError as err:
        _refuse(s, err.outcome, err.reason)
    except GitError:
        _refuse(s, "internal", "git failed on the scratch repository")
    if not result.unchanged:
        # F5: a changed patch is never sealed. The job fails so no later job can seal it; the artifact records the reason.
        write_artifact(Path(s.out_dir), _artifact(s, CHANGED, result))
        job.write_outputs(s.output, {"replayed": "false", "head": result.head, "outcome": CHANGED, "published": "true"})
        raise JobError("the replayed change differs from the sealed stack's: the patch was not reused")
    branch = assemble.stack_branch(s.issue)
    try:
        land = replayed_land(old, s.new_base, result.commits)
        if land["base_sha"] != s.new_base:  # check_stack trusts this as the replayed base (its docstring): BASE_SHA, or nothing
            raise RegateError("internal", "the replayed base is not BASE_SHA")
        verdict = check_stack(git, old, land, s.sealed, s.old_base)
        if not verdict.ok:  # F5: no land artifact unless check_stack is ok; the regate.json names the refusal's word
            raise RegateError("internal" if verdict.outcome == CHANGED else verdict.outcome, verdict.reason)
        git.run("update-ref", f"refs/heads/{branch}", result.head, "0" * 40)
        landed = assemble.write_land(git, Path(s.land_out), issue=old["issue"], base=s.new_base, baseline=old["baseline"],
                                     pin=old["issue_pin"], slices=land["slices"], positions=old["positions"], branches=[branch])
    except RegateError as err:
        _refuse(s, err.outcome, err.reason)
    except GitError:
        _refuse(s, "internal", "git failed while the replayed land was made")
    write_artifact(Path(s.out_dir), _artifact(s, UNCHANGED, result))
    job.write_outputs(s.output, {
        "replayed": "true", "head": result.head, "outcome": UNCHANGED, "published": "true", "base_sha": s.new_base, **landed,
    })


JOBS = {"fetch": fetch, "run": run}


def main(argv: Sequence[str], environ: Mapping[str, str]) -> int:
    if len(argv) != 1 or argv[0] not in JOBS:
        print(f"usage: regate.py {{{'|'.join(JOBS)}}}", file=sys.stderr)
        return 2
    if argv[0] == "fetch":  # the one step that holds GH_TOKEN: unreadable first, then its environment taken (engine/land.py main)
        try:
            buildjob.make_unreadable()
        except JobError as err:
            print(f"refused: {err}", file=sys.stderr)
            return 1
        return job.run_job(fetch, buildjob.take_environment(environ))
    return job.run_job(JOBS[argv[0]], environ)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))