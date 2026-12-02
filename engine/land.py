"""The land job (F1, F4, F5, F6): "land it" re-verifies the seal, then moves the base by the sealed commit only.

This job MOVES THE BASE BRANCH ON A HUMAN'S COMMAND, so every check fails closed and happens before the first write (`refused: ...`,
exit 1). It holds the repo token (`contents`, `pull-requests`, `issues` and `actions: write`; `checks: read`) and runs only git and
gh on data it validated: no repo code, no model output, no checkout of the repo. The engine pattern of engine/publish.py: run as
`exec python3 -I pivotal/engine/land.py run`, non-dumpable first, the step's environment taken into a dict and `os.environ` emptied,
every child (`gh`, `/usr/bin/git`) handed a fixed environment with only the token that call needs.

The gh lookups of steps 1 and 2 -- the hub client, `gh_env`, the artifact listing and download, the check suites and the seal
lookup -- live in `engine/hub.py`; this module keeps the job: its settings, the trigger, the base, the push, the re-read and
the answers.

THE STEPS (each is a function; the order is the plan's)

1. MAP THE TRIGGER (`resolve`). The caller's `trust` job decided before this job existed; this job asks `trust.decide` AGAIN on the
   event the caller passed on (`GITHUB_EVENT_PATH`), so a call that skipped the caller still lands nothing for a stranger. It must
   come out `trusted`, kind `land`, for the issue number the job was given. The level must not be `watch` (below). ``ISSUE`` is the
   issue: for a comment on a pull request, the issue the pull request closes (trust resolves it; the group is that issue's). The
   pull request's own number is the event's. If the comment is on a pull request, it must be OPEN, not a draft, from this
   repository, based on the default branch, from branch `pivotal/issue-<n>/stack`, and its body must say `Closes #<n>` on one
   line, exactly once, and that `n` must be ISSUE. If it is an issue, the open pull request on `pivotal/issue-<n>/stack` is the
   one (exactly one; a draft, none, two or a fork's is a refusal) and its body must say `Closes #<n>` too. Nothing here is a
   comment: a refusal is the log and a red job.
2. VERIFY THE SEAL (`hub.find_seal`, `engine/hub.py`; the seal's own rules in `engine/seal.py`). The sealed commit is the PR's head.
   The `pivotal/gate` check runs on it are read
   with `filter=all` (the default `latest` would let a newer check run of that name from another workflow hide the genuine one),
   paginated with `gh api --paginate --slurp`, unwrapped from `{"total_count", "check_runs"}` and refused unless the listing has
   exactly `total_count` items (a truncated listing is a refusal, never a smaller truth). Each candidate `external_id` (a run id)
   is checked in turn: the run (`repos/<repo>/actions/runs/<id>`), its artifacts (paginated and unwrapped the same way, exactly one
   `land` and one `gate-<id>` per slice of the prefix, not expired, of THAT run, within a size cap), then the artifacts are
   downloaded with `gh run download <id> --name <artifact> --dir <fresh dir>` into this job's work directory (one artifact per
   call, so each lands directly in its own directory), the directories are checked to hold only regular files of the expected
   names, and `seal.verify` decides (app `github-actions`, workflow path `.github/workflows/pivotal.yml`, the check run in the
   github-actions app's check suite for the sealed commit, read with `GET repos/<repo>/check-suites/<id>` before anything is
   downloaded, land.json and every gate confirming the commit, the sha256 of land.json in the seal). A check run from another
   app or workflow, for another SHA, with another conclusion, or naming another run is ignored or fails its own candidate; the job
   refuses only when NO candidate verifies. seal.py's docstring says what the suite rule does NOT prove (who created the seal);
   this job checks the artifacts and the run beside it, but THAT DOES NOT ESTABLISH WHO CREATED THE SEAL: a second pivotal.yml
   run with the same artifacts would pass every check here (test_land p3, a documented limitation). What keeps it out is
   the invariant that no job that runs repo code or model output holds `checks: write` (test_factory pins it; only the publish job
   does). A dedicated GitHub App slug is the operator's open decision. Land.json is hashed and compared with the seal's claim BEFORE it is
   parsed. The `land` artifact is the zip of land.json and the bundle; the job never reads the bundle, so an artifact over
   LAND_ARTIFACT_BYTES (64 MiB, engine/hub.py) is refused before it is downloaded. Then the commits are fetched from the
   repository (`refs/heads/pivotal/issue-<n>/stack`) into a scratch repository, and `publish.verify_branch` proves that the head is the
   sealed commit and that the chain base..head is exactly the commits of land.json up to it, in a straight line, none in `.github`.
3. THE BASE (`move`). The default branch's tip is read (`git ls-remote`). It must be `land.json`'s `base_sha` (the base the stack was
   built and gated on). Anything else is a MOVED base: nothing is pushed, a `repository_dispatch` of type `pivotal-regate` is
   sent (see "Re-gate" below) and the issue gets a comment that says so. Already at the sealed commit, or containing it, is landed
   already: no push. A base that is not `base_sha` but HOLDS the sealed commit (as the commit, on its first-parent chain, or as the second
   parent of a merge with the sealed tree) is landed already and is judged by step 5, not a re-gate.
4. THE PUSH (`move`). One plain `git push <sealed sha>:refs/heads/<default>` (`publish.push_args`: no `--force`, `+`, `--mirror`, `--delete`),
   at most once. If git refuses it, the branch is read again: at the sealed commit (the answer was lost), landed; moved (not at
   `base_sha`), a moved base as in 3; unchanged, and only then: `GET repos/<repo>/branches/<default>` (`is_protected`). A refused push
   is NOT evidence of protection (it may be transient), so unless the answer's `protected` is exactly true, the outcome is `rejected` and
   the operator decides. On a protected branch the pull request is merged through the API:
   `gh api --method PUT repos/<repo>/pulls/<n>/merge --raw-field sha=<sealed sha> --raw-field merge_method=merge`.
   `sha` pins the head: GitHub refuses (409) a pull request whose head moved (`--raw-field`: a sha of digits only must stay a string).
   `merge` (not squash or rebase) is the one method whose result CONTAINS the sealed commit. The merge commit is a commit no
   gate saw, so step 5 checks it (the answer's `sha`).
5. RE-READ (`check_base`). The default branch is FETCHED again into a ref of the scratch repository. Landed means: the base is the sealed
   commit, or holds it on its first-parent chain (somebody else's later work on top is fine), or holds it as the second parent of a merge
   whose tree IS the sealed tree; for the merge the API made, the commit its answer names must be on the base with parents exactly
   [the base read just before the merge, the sealed commit] and the sealed commit's tree. A base that holds the commit in any other way,
   or whose merge is not that commit, is `moved`: never "Landed". A merge answered as merged with no usable commit is `unverified`.
   Only if landed: a comment "Landed ...", the status label `pivotal:landed` instead of `pivotal:ready` (a failed removal of
   `pivotal:ready` is loud unless the issue no longer has it), and the issue closed (`PATCH repos/<repo>/issues/<n>` with `state=closed`).
   Otherwise the issue is left open and `ready`, and one comment says why, in fixed words: `rejected` (push and merge refused), `unprotected` (push refused, no
   evidence of protection, so no merge was tried), `queued` (the merge was accepted but the base does not contain the commit: a merge queue), `unknown` (the
   base could not be read), `missing` (a push that succeeded and a base without the commit), `moved` or `unverified` (above). The job is
   red for those. gh's own error text is never repeated anywhere (only the exit status is read; the one JSON read from a merge answer
   is `sha` and `merged`).
6. DEPLOY (`deploy_line`, only after "landed", before the land comment is written). The repo variable PIVOTAL_DEPLOY_WORKFLOWS
   (passed as DEPLOY_WORKFLOWS) lists up to five workflow file names, comma separated (`deploy_list`: each a plain `*.yml` or `*.yaml`
   file name, none twice, the whole value at most 512 characters; empty is none). Each listed file must be a workflow of THIS repo
   (`GET repos/<repo>/actions/workflows`, matched by path), and is then dispatched once with `workflow_dispatch` on the default
   branch: `POST repos/<repo>/actions/workflows/<file>/dispatches` with `ref=<default>`. GitHub's workflow dispatch takes a branch
   or tag for `ref`, never a sha, so the run builds the default branch's tip when it starts, not the sealed commit. The
   answer is one clause of the land comment, in fixed words: dispatched, not a workflow of this repo, not dispatched (the listing could
   not be read, or GitHub refused it), or may have been dispatched (no answer). A malformed variable is "not dispatched" with the
   reason, and the land goes on. Nothing here is fatal: the land has already happened, and a dispatch never un-lands it. The job
   logs the same line. NOT VERIFIED (nothing runs on real GitHub): that a workflow_dispatch made with the job's GITHUB_TOKEN starts the
   workflow, the one write this job makes beyond the land itself (`actions: write`, land.yml and the caller's `land` ceiling).

THE LEVEL. `ask`, `prepare` and `land` all let a HUMAN's "land it" land a sealed stack (at `ask` and `prepare` "you land it";
at `land` the pipeline lands by itself and a human command is still fine: publish's ready stack PR after a refused push is exactly
what this job lands). `watch` builds nothing, so there is nothing to land: refused. `job.level_allows` knows the kinds the
factory starts, and `land` is not one of them, so the rule is `job.may_land_by_hand` (every level that starts work). The seal
is what makes it safe: the land job lands nothing without a verified seal (`no_seal`, F4). Publish seals a full, trusted, READY
stack PR at `ask`, `prepare` and `land` when the run's effective level is not held (`engine/publish.py`, `Settings.may_seal`), so a
human's "land it" can land a stack sealed at `ask` or `prepare` as well as one the pipeline sealed at `land`. `watch` starts
nothing, so it seals nothing.

RE-GATE. "Re-dispatch the factory (a re-gate)" uses the caller's dispatch mechanism: `repository_dispatch`, type `pivotal-regate`,
built by `fix.regate_payload`, `fix.request` and `fix.dispatch_argv`: the keys of `trust.REGATE_KEYS` (issue, pin, branch, sealed_sha,
base_sha, sealed_run: the run id of the seal this job verified, as decimal text). Its `pin` is round 0's pin of the issue text,
which the land artifact carries (`carried_pin`, assemble's `issue_pin`), so the receiver replays the stack the run was trusted
on; with no pin NOTHING is dispatched and the comment says so (R16). The pin is never read from the issue's live title and body: the receiver would then take an edited text's pin for round 0's. The dispatch's
`branch` is the stack branch of the issue it names (`assemble.stack_branch`), which `trust.regate_payload_problem` accepts for that
issue and no other: a re-gate can never name another branch. `GITHUB_TOKEN` may trigger `repository_dispatch`. NOT VERIFIED: that
GitHub delivers a token-made dispatch at all. The factory's answer to it is built: the re-gate replays the stack, gates each replayed
head and seals it only when the old seal, the stack check and every gate hold (engine/regate.py, engine/publish.py, regate-publish-carry;
not verified on a real repo). The job stays RED (`land_outcome=regate`, exit 1) whatever the dispatch did: this job never claims the
landing, and the issue says what the re-gate did.

CONCURRENCY. land.yml serializes land jobs per repository (`cancel-in-progress: false`) and the push is a fast-forward from a base
that was read just before, so two lands cannot both pass; the second finds the base moved and re-gates.

Run with: GH_TOKEN, GH_REPO, ISSUE, LEVEL (PIVOTAL_LEVEL), DEPLOY_WORKFLOWS (PIVOTAL_DEPLOY_WORKFLOWS, optional), WORK_DIR (must not exist), GITHUB_OUTPUT, GITHUB_EVENT_NAME,
GITHUB_EVENT_PATH, GITHUB_SERVER_URL (the runner sets it), optionally PIV_GH (the tests' seam: an absolute path to a program
named `gh`; the workflow never sets it). Outputs: `land_outcome` (`landed`, `regate` or `not_landed`) and `sealed_sha`.

MEASURED (run 43646262167, 2026-11-14, the first land attempt on real GitHub): the check run's `app.slug` and `check_suite.id`, the
suite answer's `app.slug` and `head_sha`, the run's `path`, and the run's `check_suite_id` (which is NOT the seal's suite, so it is
not compared). Seal.py's docstring has the shapes. NOT VERIFIED (nothing here has run on real GitHub): that
`gh run download --name <n> --dir <d>` extracts one artifact directly into `<d>`, that `--paginate --slurp` and `total_count`
behave as read here on these endpoints, how branch protection and a merge queue answer a push and the merge API, and that the
merge endpoint accepts `merge_method=merge` on the repo. Each mismatch is a refusal or a "not landed", never a landing.
"""

import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

if __package__ in (None, ""):  # run as a script under python3 -I, which puts no directory on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import assemble, buildjob, fix, job, publish, trust  # noqa: E402
from engine.hub import Hub, Sealed, find_seal, gh_env  # noqa: E402
from engine.job import JobError  # noqa: E402

MERGE_METHOD = "merge"
REGATE_NOT_SENT = {  # the comment's reason when no dispatch was sent; the job is red either way
    "pin": "The re-gate was not dispatched: the land artifact carries no pin of the issue text that round 0 was trusted on, and the "
           "factory refuses a re-gate without one. Re-run the issue with /pivotal go trusted.",
    "dispatch": "The dispatch to re-gate the stack failed: re-run the issue with /pivotal go trusted.",
    "unknown": "The dispatch to re-gate the stack was made and GitHub's answer is not known, so a re-gate may have been started: look at "
               "the Actions tab before you re-run the issue with /pivotal go trusted.",
}
# The comment's word when the dispatch was accepted: it names the event and what the factory does with it (the replay, the gate and
# the seal, or a named refusal on the issue), so the issue never claims a landing.
REGATE_SENT = ("A re-gate was dispatched (a repository_dispatch of type pivotal-regate) to replay the stack on the new base. The factory "
               "replays each slice's commit onto the new base and compares its diff text with the sealed one. If every slice is unchanged, "
               "each replayed head is gated and, when every gate is green, the replayed stack is sealed; a refusal is named on this issue, "
               "and nothing is sealed or landed for it.")
OUTCOMES = ("landed", "regate", "not_landed")
DEPLOY_MAX = 5  # workflow file names one land may start
DEPLOY_VALUE_MAX = 512  # characters of the whole variable
DEPLOY_NAME = re.compile(r"[A-Za-z0-9._-]+\.ya?ml")  # a plain file name: no path, no space, no character a shell or a URL reads
DEPLOY_PROBLEM = ("PIVOTAL_DEPLOY_WORKFLOWS is not a list of up to five plain workflow file names (such as pages.yml), "
                  "separated by commas")
WHY_NOT = {
    "rejected": "the push was refused and so was the merge through the API (branch protection, a required review or required checks)",
    "unprotected": "the push was refused and the branch is not shown to be protected, so no merge was tried through the API (the refusal may be transient)",
    "queued": "the merge was accepted, but the base does not contain the commit yet (is it in a merge queue?)",
    "unknown": "the base could not be read again, so nobody can say whether it moved",
    "missing": "the push was accepted, yet the base does not contain the commit",
    "moved": "the base moved while the merge was made, or holds a commit no gate saw: the merge is not the sealed commit joined to the base that was read. "
             "THE BASE MAY HOLD AN UNREVIEWED MERGE COMMIT: look at it, then revert it or re-gate the stack on it",
    "unverified": "the merge was accepted, but its answer named no commit that could be checked",
}


@dataclass
class Settings:
    repo: str
    number: int
    level: str
    server: str
    work_dir: Path
    output: str
    token: str
    event_name: str
    event_path: str
    gh: str = "gh"


@dataclass
class Pr:
    number: int
    state: str
    draft: bool
    merged: bool
    body: str
    head_ref: str
    head_sha: str
    head_repo: str
    base_ref: str
    base_repo: str


# ------------------------------------------------------------------------------------------------ settings


def read_settings(env: Mapping[str, str]) -> Settings:
    repo = job.read_repo(env)
    number = job.read_number(env.get("ISSUE", ""), "ISSUE")
    level = job.read_level(env.get("LEVEL", ""))
    token = env.get("GH_TOKEN", "")
    if publish.TOKEN.fullmatch(token) is None:
        raise JobError("GH_TOKEN is not set or is not printable ASCII up to 4096 characters")
    server = env.get("GITHUB_SERVER_URL") or publish.DEFAULT_SERVER
    if publish.SERVER.fullmatch(server) is None:
        raise JobError("GITHUB_SERVER_URL is not an https URL")
    work_dir = publish._path(env, "WORK_DIR")
    if os.path.lexists(work_dir):
        raise JobError("WORK_DIR already exists")
    binary = env.get("PIV_GH", "gh")  # the test seam of every gh caller; the workflow never sets it
    if binary != "gh" and (not os.path.isabs(binary) or "\0" in binary or os.path.basename(binary) != "gh"):
        raise JobError("PIV_GH must be an absolute path to a program named gh")
    event_path = env.get("GITHUB_EVENT_PATH", "")
    if not event_path or "\0" in event_path:
        raise JobError("GITHUB_EVENT_PATH is not set")
    return Settings(repo, number, level, server.rstrip("/"), work_dir, job.read_output_path(env), token,
                    env.get("GITHUB_EVENT_NAME", ""), event_path, binary)


# ------------------------------------------------------------------------------------------------ 1. the trigger


def check_trust(s: Settings, env: Mapping[str, str]) -> None:
    """The caller's trust decision, asked again on the event it passed on."""
    lookup = dict(env)
    if s.gh != "gh":
        lookup["PATH"] = f"{os.path.dirname(s.gh)}:{publish.SAFE_PATH}"
    decision = trust.decide(s.event_name, trust._read_event(s.event_path), s.repo, env=lookup)
    if not (decision.trusted and decision.kind == "land" and decision.issue == s.number):
        raise JobError(f"not a trusted /pivotal land for #{s.number}: {decision.reason}")
    print(f"trust: {decision.reason}")


def read_pr(hub: Hub, s: Settings, number: int) -> Pr:
    data = hub.json("api", f"repos/{s.repo}/pulls/{number}")

    def dig(*path: str) -> object:
        cursor: object = data
        for key in path:
            cursor = cursor.get(key) if isinstance(cursor, dict) else None
        return cursor

    fields = {
        "state": dig("state"), "draft": dig("draft"), "merged": dig("merged"), "body": dig("body") or "",
        "head_ref": dig("head", "ref"), "head_sha": dig("head", "sha"), "head_repo": dig("head", "repo", "full_name"),
        "base_ref": dig("base", "ref"), "base_repo": dig("base", "repo", "full_name"),
    }
    if (
        not isinstance(data, dict) or dig("number") != number or type(number) is not int
        or not all(isinstance(fields[k], str) for k in ("state", "body", "head_ref", "head_sha", "head_repo", "base_ref", "base_repo"))
        or not isinstance(fields["draft"], bool) or not isinstance(fields["merged"], bool)
        or job.SHA.fullmatch(fields["head_sha"]) is None
    ):
        raise JobError(f"#{number} is not a pull request of the shape the REST API answers")
    return Pr(number, **fields)


def check_pr(s: Settings, pr: Pr, default: str) -> int:
    """The issue the pull request closes, if it is the OPEN, READY stack pull request of that issue (else JobError)."""
    closes = trust.CLOSES.findall(pr.body)
    if len(closes) != 1:
        raise JobError(f"pull request #{pr.number} must say Closes #<issue> on one line, exactly once: check the description, then comment `/pivotal land` on the issue again")
    issue = int(closes[0])
    if pr.head_ref != assemble.stack_branch(issue):
        raise JobError(f"pull request #{pr.number} is not from {assemble.stack_branch(issue)}: only a stack pull request lands: check that the pull request the issue names is the stack, then run `/pivotal land` again")
    if pr.head_repo != s.repo or pr.base_repo != s.repo:
        raise JobError(f"pull request #{pr.number} is not from and into this repository: check that it is not from a fork, then run `/pivotal land` again")
    if pr.base_ref != default:
        raise JobError(f"pull request #{pr.number} is not based on the default branch: retarget it to the default branch, then run `/pivotal land` again")
    if pr.state != "open" or pr.merged:
        raise JobError(f"pull request #{pr.number} is not open: check the pull request, since a closed or merged one cannot land")
    if pr.draft:
        raise JobError(f"pull request #{pr.number} is a draft: a draft is never landable: mark it ready for review, then run `/pivotal land` again")
    return issue


def resolve(hub: Hub, s: Settings, default: str) -> tuple[int, Pr]:
    """(issue, the ready stack pull request). A comment on a pull request is the pull request's (its number is the event's, and
    ISSUE, the issue trust resolved from its Closes line, must be the issue it closes); a comment on an issue is the issue's."""
    event = trust._read_event(s.event_path)
    if trust._dig(event, "issue", "pull_request") is not None:
        number = trust._number(trust._dig(event, "issue", "number"))
        if number is None:
            raise JobError("the pull request of the comment has no number")
        pr = read_pr(hub, s, number)
        issue = check_pr(s, pr, default)
        if issue != s.number:
            raise JobError(f"pull request #{number} closes #{issue}, not the issue #{s.number} the job was given")
        return issue, pr
    data = hub.json("api", f"repos/{s.repo}/issues/{s.number}")
    if not isinstance(data, dict) or data.get("number") != s.number:
        raise JobError(f"#{s.number} is not an issue or pull request of {s.repo}")
    if "pull_request" in data:
        raise JobError(f"#{s.number} is a pull request, but the comment's event is not")
    branch = assemble.stack_branch(s.number)
    listed = [x for x in publish.list_prs(hub.env, s, branch) if x["state"] == "OPEN"]  # type: ignore[arg-type]
    if len(listed) != 1:
        raise JobError(f"issue #{s.number} has {len(listed)} open pull requests on {branch}: land needs exactly one")
    pr = read_pr(hub, s, listed[0]["number"])
    issue = check_pr(s, pr, default)
    if issue != s.number:
        raise JobError(f"the pull request on {branch} closes another issue")
    return issue, pr


# ------------------------------------------------------------------------------------------------ 3. to 5. the base


def fetch_stack(s: Settings, work: Path, found: Sealed) -> publish.Remote:
    """A scratch repository with the stack branch as the repository has it, proven to be the sealed prefix and nothing else."""
    land = found.land
    git = publish.Remote(work / "git", land["base_sha"], s.server, s.repo, s.token)
    (work / "git").mkdir(mode=0o700)
    branch = assemble.stack_branch(land["issue"])
    commits = [c for ident in found.prefix for c in next(x for x in land["slices"] if x["id"] == ident)["commits"]]
    try:
        git.init()
        git.network("fetch", "-q", "--no-tags", "--no-recurse-submodules", git.url, f"+refs/heads/{branch}:refs/heads/{branch}")
    except assemble.GitError as err:
        raise JobError(f"the stack branch could not be fetched: {err}") from None
    publish.verify_branch(git, {"branch": branch, "head": found.sha, "commits": commits})
    return git


def base_tip(git: publish.Remote, ref: str) -> str:
    """The sha of the remote branch ('' when there is none). JobError when it cannot be read."""
    try:
        tip = publish.remote_tip(git, ref)
    except publish.PublishError:
        raise JobError("the default branch cannot be read") from None
    if tip and (len(tip) != 2 or tip[1] != ref or job.SHA.fullmatch(tip[0]) is None):
        raise JobError("the default branch answered something that is not a commit")
    return tip[0] if tip else ""


def reread(git: publish.Remote, default: str, sha: str, ref: str | None = None) -> bool | None:
    """Fetch the default branch afresh (into ``ref``) and say whether it contains ``sha`` (None: it could not be read)."""
    ref = ref or f"refs/piv/base-{os.urandom(4).hex()}"
    try:
        git.network("fetch", "-q", "--no-tags", "--no-recurse-submodules", git.url, f"+refs/heads/{default}:{ref}")
        done = git.run("merge-base", "--is-ancestor", sha, ref, check=False)
    except assemble.GitError:
        return None
    return {0: True, 1: False}.get(done.returncode)


@dataclass
class Merge:
    """What the merge endpoint answered: whether it says merged, and the merge commit it names ('' when none usable). ``before``
    is the base the job read just before the merge: the merge commit's first parent must be it."""
    merged: bool
    commit: str
    before: str


def merge_through_api(hub: Hub, s: Settings, pr: Pr, sha: str, before: str) -> Merge | None:
    """Merge the pull request with its head pinned to ``sha``. None when GitHub refused (exit not 0)."""
    try:
        out = hub.run("api", "--method", "PUT", f"repos/{s.repo}/pulls/{pr.number}/merge", "--raw-field", f"sha={sha}",
                      "--raw-field", f"merge_method={MERGE_METHOD}")
    except JobError:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    commit = data.get("sha")
    # Only an explicit "merged": false is a merge that has not happened (a queue). An accepted call whose answer says nothing
    # else is taken as merged, and then it must name a commit that checks out.
    return Merge(data.get("merged") is not False, commit if isinstance(commit, str) and job.SHA.fullmatch(commit) else "", before)


def is_protected(hub: Hub, s: Settings, default: str) -> bool:
    """Evidence that the default branch is protected: ``protected`` is true in ``GET repos/<repo>/branches/<branch>``. Anything
    else (a failed read, a missing or odd field) is no evidence."""
    try:
        data = hub.json("api", f"repos/{s.repo}/branches/{quote(default, safe='/')}")
    except JobError:
        return False
    return isinstance(data, dict) and data.get("protected") is True


def check_base(git: publish.Remote, default: str, sha: str, merge: Merge | None = None) -> str:
    """Fetch the default branch afresh and judge it: "landed" (it holds the sealed commit as the commit itself or on its
    first-parent chain, or as the second parent of a merge whose tree IS the sealed tree; for a merge the API made, that merge
    commit: named by the answer, on the base, parents exactly [the base read before the merge, the sealed commit], and the
    sealed tree), "absent" (it does not contain the commit), "moved" (it holds the commit, or the answer named a merge, in a
    way that is none of those: a commit no gate saw may be on the base) or "unknown" (it could not be read), or "unverified"
    (the API said merged and named no commit to check)."""
    if merge is not None and merge.merged and not merge.commit:
        return "unverified"
    ref = f"refs/piv/base-{os.urandom(4).hex()}"
    contained = reread(git, default, sha, ref)
    if contained is None:
        return "unknown"
    try:
        tip = git.out("rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
        if merge is not None and merge.merged:
            return "landed" if merge_is_sealed(git, ref, merge, sha) else "moved"
        if not contained:
            return "absent"
        if tip == sha:
            return "landed"
        chain = [line.split() for line in git.out("rev-list", "--first-parent", "--parents", ref, f"^{sha}").splitlines()]
        for fields in chain:
            if fields[1:2] == [sha]:
                return "landed"  # the sealed commit was fast-forwarded; what is on top of it is somebody else's later work
            if len(fields) == 3 and fields[2] == sha:
                return "landed" if tree_of(git, fields[0]) == tree_of(git, sha) else "moved"
    except assemble.GitError:
        return "unknown"
    return "moved"


def tree_of(git: publish.Remote, commit: str) -> str:
    return git.out("rev-parse", "--verify", "-q", f"{commit}^{{tree}}")


def merge_is_sealed(git: publish.Remote, ref: str, merge: Merge, sha: str) -> bool:
    """The merge commit the API named is on the fetched base, joins the base read before the merge to the sealed commit (in
    that order, nothing else) and has the sealed commit's tree."""
    if git.run("merge-base", "--is-ancestor", merge.commit, ref, check=False).returncode != 0:
        return False
    fields = git.out("rev-list", "--parents", "-n1", merge.commit).split()
    return fields == [merge.commit, merge.before, sha] and tree_of(git, merge.commit) == tree_of(git, sha)


@dataclass
class Moved:
    """The base is no longer where the stack was gated: how it was found. ``unread``: whether it holds the sealed commit could
    not be read, so it is a re-gate by default and the comment says that, not that the base is known to have moved without it."""
    tip: str
    unread: bool = False


def moved_or_held(git: publish.Remote, default: str, sha: str, tip: str) -> Moved | str:
    """The base is at ``tip``, which is not where the stack was gated: ``"pushed"`` when it already holds the sealed commit (the
    re-read judges it), else Moved (``unread`` when git could not say)."""
    verdict = check_base(git, default, sha)
    return Moved(tip, verdict == "unknown") if verdict in ("absent", "unknown") else "pushed"


def move(git: publish.Remote, hub: Hub, s: Settings, pr: Pr, found: Sealed, default: str) -> str | Moved | Merge:
    """Steps 3 and 4. Returns "pushed" (the base is at the commit or holds it: pushed now, or already there; the re-read decides),
    "unprotected" (the push was refused and there is no evidence of protection: no merge was tried), "rejected" (the merge API refused), "unknown" (the branch
    could not be read after a refused push), a Merge (the API accepted a merge) or Moved. Nothing is retried."""
    ref = f"refs/heads/{default}"
    tip, sha, base = base_tip(git, ref), found.sha, found.land["base_sha"]
    if tip == sha:
        return "pushed"
    if tip != base:
        # A base that is not where the stack was gated may still HOLD the stack (it landed, or was merged): that is not a re-gate.
        return moved_or_held(git, default, sha, tip)
    try:
        git.network(*publish.push_args(git.url, sha, ref))
        return "pushed"
    except ValueError:
        return "rejected"
    except assemble.GitError:
        pass
    try:  # the answer may have been lost: judge by the branch
        again = base_tip(git, ref)
    except JobError:
        return "unknown"
    if again == sha:
        return "pushed"
    if again != base:  # the same question as above: a base that holds the sealed commit is landed, not re-gated
        return moved_or_held(git, default, sha, again)
    if not is_protected(hub, s, default):
        return "unprotected"  # a refused push is not evidence of protection: no merge commit where a fast-forward was planned
    return merge_through_api(hub, s, pr, sha, again) or "rejected"


# ------------------------------------------------------------------------------------------------ the answers


def deploy_list(value: str) -> tuple[list[str], str]:
    """The workflow file names PIVOTAL_DEPLOY_WORKFLOWS lists, and "" or, when the value is malformed, the reason (names is then
    empty, so nothing is started). Empty, or only spaces, is none. Each name is a plain file name, at most DEPLOY_MAX, none
    listed twice, and the value is at most DEPLOY_VALUE_MAX characters. The reason never repeats the value."""
    if len(value) > DEPLOY_VALUE_MAX:
        return [], DEPLOY_PROBLEM
    if not value.strip():
        return [], ""
    names = [part.strip() for part in value.split(",")]
    if len(names) > DEPLOY_MAX or len(set(names)) != len(names) or not all(DEPLOY_NAME.fullmatch(name) for name in names):
        return [], DEPLOY_PROBLEM
    return names, ""


def deploy_line(hub: Hub, s: Settings, default: str, names: list[str], problem: str) -> str:
    """The one clause the land comment says about the deploy workflows: "" when none is named, else what each dispatch did. It
    never raises: each outcome is one of the fixed words, so a dispatch cannot undo or fail a land that has happened."""
    if problem:
        return f"Deploy on {default}: not dispatched: {problem}."
    if not names:
        return ""
    try:
        listed = {w.get("path") for w in hub.pages(f"repos/{s.repo}/actions/workflows?per_page=100", "workflows") if isinstance(w, dict)}
    except JobError:
        listed = None
    words = []
    for name in names:
        if listed is None:
            words.append(f"`{name}` was not dispatched (the workflows of the repo could not be read)")
        elif f".github/workflows/{name}" not in listed:
            words.append(f"`{name}` is not a workflow of this repo")
        else:
            try:
                hub.run("api", "--method", "POST", f"repos/{s.repo}/actions/workflows/{name}/dispatches", "--raw-field", f"ref={default}")
                words.append(f"`{name}` dispatched")
            except job.GhRefused:
                words.append(f"`{name}` was not dispatched (GitHub refused it)")
            except JobError:
                words.append(f"`{name}` may have been dispatched (GitHub's answer is not known)")
    return f"Deploy on {default}: " + "; ".join(words) + "."


def comment(hub: Hub, s: Settings, issue: int, text: str) -> None:
    hub.run("api", "--method", "POST", f"repos/{s.repo}/issues/{issue}/comments", "--raw-field", f"body={text}")


def land_labels(hub: Hub, s: Settings, issue: int) -> None:
    ready, landed = job.label_name("pivotal:ready"), job.label_name("pivotal:landed")
    failed: JobError | None = None
    try:
        hub.run("api", "--method", "DELETE", f"repos/{s.repo}/issues/{issue}/labels/{quote(ready, safe='')}")
    except JobError as err:
        # gh's error text is not read, so a 404 (not there: nothing to remove) is told from any other failure (a 403, a 5xx) by
        # asking whether the issue still has the label: if it does, or that cannot be read, the failure is real.
        try:
            names = [x.get("name") for page in hub.json("api", "--paginate", "--slurp", f"repos/{s.repo}/issues/{issue}/labels?per_page=100")
                     if isinstance(page, list) for x in page if isinstance(x, dict)]
            still = ready in names
        except JobError:
            still = True
        if still:
            failed = err
    hub.run("api", "--method", "POST", f"repos/{s.repo}/issues/{issue}/labels", "--raw-field", f"labels[]={landed}")
    if failed is not None:
        raise JobError(f"the label {ready} could not be removed: {failed}")


def close_issue(hub: Hub, s: Settings, issue: int) -> None:
    hub.run("api", "--method", "PATCH", f"repos/{s.repo}/issues/{issue}", "--raw-field", "state=closed",
            "--raw-field", "state_reason=completed")


def carried_pin(found: Sealed) -> str:
    """Round 0's pin of the issue text, as the land artifact carries it (assemble's `issue_pin`), or "". It is never
    minted from the live title and body (R16): an edited text's pin would pass for round 0's."""
    pin = found.land.get("issue_pin")
    return pin if isinstance(pin, str) else ""


def regate(hub: Hub, s: Settings, issue: int, found: Sealed, work: Path, pin: str) -> str:
    """Dispatch the factory again (see the module docstring), built as the land job's re-gate: ``fix.regate_payload``,
    ``fix.request`` with ``fix.REGATE_EVENT`` and ``fix.dispatch_argv``, so the keys are the receiver's ``trust.REGATE_KEYS``:
    the issue, round 0's pin, the issue's own stack branch, the sealed sha, the base it was gated on and the run id of the seal
    that verified (``found.run_id``, as decimal text: the run the re-gate's factory reads the sealed artifacts from). "" when GitHub
    accepted the dispatch, else the reason it was not sent: ``pin`` (no round-0 pin) or ``dispatch``, or ``unknown`` (the answer
    is not known)."""
    if fix.ISSUE_PIN.fullmatch(pin) is None:
        return "pin"
    body = fix.request(fix.regate_payload(
        issue=issue, branch=assemble.stack_branch(issue), sealed_sha=found.sha, base_sha=found.land["base_sha"], issue_pin=pin,
        sealed_run=str(found.run_id)),
        fix.REGATE_EVENT)
    if fix.leaks(body, s.token):
        return "dispatch"
    path = work / "dispatch.json"
    assemble.write_new(path, body)
    try:
        hub.run(*fix.dispatch_argv(s.repo, str(path)))
    except job.GhRefused:
        return "dispatch"  # nothing was started
    except JobError:
        return "unknown"  # the request may have been made (a timeout, a failure with no HTTP status)
    return ""


def finish(env: Mapping[str, str], s: Settings, outcome: str, sha: str) -> None:
    job.write_outputs(s.output, {"land_outcome": outcome, "sealed_sha": sha})


def land(env: Mapping[str, str]) -> None:
    s = read_settings(env)
    if not job.may_land_by_hand(s.level):
        raise JobError(f"the level is {s.level}, which builds nothing, so there is nothing to land")
    deploy_names, deploy_problem = deploy_list(env.get("DEPLOY_WORKFLOWS", ""))  # read before any write; a malformed one starts nothing
    s.work_dir.mkdir(mode=0o700)
    home = s.work_dir / "home"
    home.mkdir(mode=0o700)
    genv = gh_env(s, home)
    hub = Hub(s, genv)
    check_trust(s, genv)
    info = hub.json("api", f"repos/{s.repo}")
    default = publish.read_default_branch(info.get("default_branch") if isinstance(info, dict) and isinstance(info.get("default_branch"), str) else "")
    issue, pr = resolve(hub, s, default)
    sha = pr.head_sha
    found = find_seal(hub, s, default, issue, sha, s.work_dir)
    git = fetch_stack(s, s.work_dir, found)
    print(f"seal: run {found.run_id} sealed {sha} ({len(found.prefix)} slice(s): {', '.join(found.prefix)}); pull request #{pr.number}")
    # Every check is above this line. From here the job writes.
    result = move(git, hub, s, pr, found, default)
    problems: list[str] = []
    if isinstance(result, Moved):
        failure = regate(hub, s, issue, found, s.work_dir, carried_pin(found))
        sent = failure == ""
        text = (
            f"Not landed: {default} is at {result.tip or 'a state that cannot be read'}, not at {found.land['base_sha']} where "
            f"{sha} was gated, " + (
                "and whether it holds the sealed commit could not be read; " if result.unread else "so it moved after the seal; ") +
            "nothing was pushed. " + (
                REGATE_SENT if sent else REGATE_NOT_SENT[failure])
        )
        try:
            comment(hub, s, issue, text)
        except JobError as err:
            problems.append(str(err))
        finish(env, s, "regate", sha)
        print(f"land: {default} moved; re-gate " + ("dispatched" if sent else "not dispatched (" + failure + ")"))
        # Red either way: the job did not land. The factory replays the stack on its own (publish's re-gate), so a green job here
        # would claim a landing this job has not seen.
        raise JobError(("the base moved; a re-gate was dispatched to replay the stack on it (the factory replays, gates and seals it, "
                        "or names its refusal on the issue)" if sent
                        else "the base moved and the re-gate could not be dispatched: read the comment on the issue, then run `/pivotal go trusted` again")
                       + (f"; and the comment failed: {problems[0]}" if problems else ""))
    verdict = check_base(git, default, sha, result if isinstance(result, Merge) else None)
    if verdict == "landed":
        print(f"land: {default} contains {sha}")
        deploy = deploy_line(hub, s, default, deploy_names, deploy_problem)  # after the base holds the commit; never fatal
        if deploy:
            print(f"land: {deploy}")
        text = f"Landed {sha} on {default}: the base contains the sealed commit." + (f" {deploy}" if deploy else "")
        for step in (lambda: comment(hub, s, issue, text),
                     lambda: land_labels(hub, s, issue), lambda: close_issue(hub, s, issue)):
            try:
                step()
            except JobError as err:
                problems.append(str(err))
        finish(env, s, "landed", sha)
        if problems:
            raise JobError("landed, but: " + "; ".join(problems))
        return
    if verdict in ("unknown", "moved", "unverified"):
        word = verdict
    else:  # "absent": the sealed commit is not on the base
        word = "queued" if isinstance(result, Merge) else result if result in WHY_NOT else "missing"
    try:
        comment(hub, s, issue, f"Not landed: {word} ({WHY_NOT[word]}). The issue stays ready; the sealed commit is {sha}.")
    except JobError as err:
        problems.append(str(err))
    finish(env, s, "not_landed", sha)
    raise JobError(f"not landed: {word}" + (f"; and the comment failed: {problems[0]}" if problems else ""))


JOBS = {"run": land}


def main(argv: Sequence[str], environ) -> int:
    if len(argv) != 1 or argv[0] not in JOBS:
        print(f"usage: land.py {{{'|'.join(JOBS)}}}", file=sys.stderr)
        return 2
    try:  # before anything else: this process holds the write token
        buildjob.make_unreadable()
    except JobError as err:
        print(f"refused: {err}", file=sys.stderr)
        return 1
    return job.run_job(JOBS[argv[0]], buildjob.take_environment(environ))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
