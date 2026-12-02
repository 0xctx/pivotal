"""piv upgrade: move many callers to one engine release (the release rule, F5).

The other way to move a caller is ``piv init REPO --check 'your check command' --update``, which asks for the check
command again and reads every variable on the way. This reads the caller each repo has, renders it at one release, and
writes it only when it differs: one line per repo, ``current``, ``updated <old sha12> -> <new sha12>``, ``pull request
#N opened`` (or ``already open``) or ``refused: <why>``, and exit 1 when any repo was refused. A second run prints
``current`` for every repo. With ``--owner`` the last line counts them: ``N updated, M pull requests opened, K failed``.

Nothing else is touched: no variable, no secret, no label, no topic. The release is resolved once
(``init.resolve_release``) and every caller is rendered by ``init.render_caller`` and planned by ``init.plan_caller``,
so a caller that cannot be fully pinned is refused before it is written, and the commit message names the pin it
replaced and the pin it wrote. The engine name of a caller comes from doctor's parse (``doctor.caller_flaw``), so a
fork keeps its own name and only its pin moves. The workflow names its red-main trigger watches are the ones the caller
already has (``init.caller_workflows``), not a fresh read of the repo, so a list an operator edited by hand survives.

A protected default branch (its protection answers 200) is not written to. Its change goes to a pull request from
``pivotal/upgrade-<sha12>``, the branch of the release's commit, and so does a write the default branch refuses with 403,
409 or 422. A pull request already open for that branch is reused. The branch is only ever moved forward by one commit,
never reset, and nothing is merged: the owner merges the pull request to finish the upgrade.

A repo is read and written one at a time: a repo that cannot be read, or whose caller is not Pivotal's, is refused by
name and the others still run. Nothing here is a cross-repo hub: it is a loop of per-repo writes from the operator's
shell, and no state is kept between runs.
"""

from collections.abc import Callable

from . import doctor, init, status
from .gh import Gh, GhFailed, PivError

BRANCH_PREFIX = "pivotal/upgrade-"  # the branch a change goes to, then the first twelve characters of the release's commit
REFUSED_WRITE = (403, 409, 422)  # what a protected branch, a ruleset or a token that cannot write answers a write with


def managed(repo: str | None, owner: str | None, gh: Gh) -> list[str]:
    """The repos to move: the one REPO named, or every repo of OWNER with the pivotal topic (``status.managed``).

    The input is checked before gh runs, so a call that names neither (or both) is a usage error (exit 2).
    """
    if (repo is None) == (owner is None):
        raise PivError("give REPO or --owner, not both and not neither", 2)
    if repo is not None:
        return [init.checked_repo(repo)]
    # The search's answers are not repo names until they are checked: every path below is built from one, and this
    # command writes.
    return [_repo_name(name) for name in status.managed(gh, owner, [])]


def _repo_name(name: str) -> str:
    """A repo name the topic search returned, in GitHub's shape. Anything else is a usage error (exit 2)."""
    if not init.valid_repo(name):
        raise PivError(f"--owner gave {name!r}, which is not owner/name; nothing was written", 2)
    return name


def upgrade(
    repos: list[str], release: str | None, gh: Gh, say: Callable[[str], None], *, summary: bool = False
) -> int:
    """Move every repo's caller to one release, one line per repo, and with ``summary`` a last line of counts.

    Returns 1 when any repo was refused. A pull request opened for a protected branch is not a refusal.
    """
    if release is not None and not init.REF.fullmatch(release):
        # The release's name is the title of each pull request, so only a ref name is taken (a usage error, no call).
        raise PivError(f"--release {release!r} is not a tag or commit name; nothing was written", 2)
    # The release's commit, resolved once and before the first repo, so no repo is half-moved by a bad release.
    ref, sha = init.resolve_release(gh, release)
    templates: dict[str, str] = {}  # one read of a caller template per engine, not per repo
    updated = opened = failed = 0
    for repo in repos:
        try:
            engine, pinned, current = read_caller(gh, repo)
            if engine not in templates:
                templates[engine] = gh.api_text(f"repos/{engine}/contents/{init.CALLER_PATH}?ref={sha}")
            # The repo's own workflow names are kept as its caller has them (a hand edit survives), not read again.
            text = init.decoded_text(current, f"repos/{repo}/contents/{init.WORKFLOW_PATH}")
            rendered = init.render_caller(templates[engine], sha, engine, workflows=init.complete_caller_workflows(text))
            write = init.plan_caller(repo, gh, rendered, sha, True, current)
            if write.state == "current":
                say(line(repo, "current", engine))
                continue
            if write.state != "updated":
                # "created": the caller read above was there, so this cannot happen unless it was deleted meanwhile.
                # A repo with no caller is not Pivotal's to write.
                raise PivError(f"{init.WORKFLOW_PATH} is missing in {repo}, so there is no caller to move")
            outcome, state = move(gh, repo, write, pinned, sha, ref)
            say(line(repo, state, engine))
            if outcome == "updated":
                updated += 1
            elif outcome == "opened":
                opened += 1
        except PivError as err:
            failed += 1
            say(line(repo, f"refused: {err}", None))
    if summary:
        say(f"{updated} updated, {opened} pull requests opened, {failed} failed")
    return 1 if failed else 0


def move(gh: Gh, repo: str, write: init.CallerWrite, pinned: str, sha: str, ref: str) -> tuple[str, str]:
    """Move one repo's caller, and say what became of it: ``("updated", state)``, ``("opened", state)`` or ``("reused", state)``.

    A protected default branch is not written to: the change goes to a pull request. Otherwise the default branch is
    written, and a write it refuses (403, 409 or 422) goes to a pull request too. A refusal of any other kind is raised.
    A pull request that cannot be opened is a refusal, and names the refused write it followed.
    """
    default = default_branch(gh, repo)
    refusal: GhFailed | None = None
    if not protected(gh, repo, default):
        try:
            init.write_caller_file(repo, gh, write, message=f"Update the Pivotal caller from {pinned[:12]} to {sha[:12]}")
            return "updated", f"updated {pinned[:12]} -> {sha[:12]}"
        except GhFailed as err:
            if err.status not in REFUSED_WRITE:
                raise
            refusal = err
    try:
        return pull_request(gh, repo, write, pinned, sha, ref, default)
    except PivError as err:
        if refusal is None:
            raise
        raise PivError(
            f"HTTP {refusal.status} writing {init.WORKFLOW_PATH} to {repo}, so the change needs a pull request, "
            f"and that failed: {err}"
        ) from err


def default_branch(gh: Gh, repo: str) -> str:
    """The repo's default branch: the one a write without a branch goes to, and the base of a pull request."""
    name = gh.api_json(f"repos/{repo}").get("default_branch")
    if not isinstance(name, str) or not valid_branch(name):
        raise PivError(f"{repo} names no default branch that piv can use")
    return name


def valid_branch(name: str) -> bool:
    """A branch name that is safe in a URL path and in a ref: GitHub's shape, with no empty or parent segment."""
    return init.REF.fullmatch(name) is not None and ".." not in name and "//" not in name and not name.endswith("/")


def protected(gh: Gh, repo: str, branch: str) -> bool:
    """Whether ``branch`` is protected: GitHub answers 200 for a protected branch and 404 for one that is not.

    Any other failure to read the protection is not evidence either way, so the write decides instead (a refused write
    goes to a pull request). A timeout or a gh that cannot run is raised by ``gh`` and refuses the repo.
    """
    try:
        gh.api(f"repos/{repo}/branches/{branch}/protection")
    except GhFailed:
        return False
    return True


def pull_request(
    gh: Gh, repo: str, write: init.CallerWrite, pinned: str, sha: str, ref: str, default: str
) -> tuple[str, str]:
    """The change on the pin's branch and a pull request for it: ``("opened", state)``, or ``("reused", state)``.

    A pull request already open from that branch is reused, so a second run does not open a second one. Otherwise the
    branch is made or moved on by one commit, and the pull request is opened against the default branch.
    """
    branch = f"{BRANCH_PREFIX}{sha[:12]}"
    owner = repo.split("/")[0]
    for pull in gh.api_list(f"repos/{repo}/pulls?state=open&head={owner}:{branch}"):
        if isinstance(pull, dict) and isinstance(pull.get("head"), dict) and pull["head"].get("ref") == branch:
            return "reused", f"pull request #{_number(pull)} already open for {pinned[:12]} -> {sha[:12]} (branch {branch})"
    make_branch(gh, repo, branch, default)
    write_branch(gh, repo, write, branch, pinned, sha)
    body = {
        "title": f"Pivotal: move the caller to {ref}",
        "head": branch,
        "base": default,
        "body": pr_body(pinned, sha),
    }
    opened = gh.api_json(f"repos/{repo}/pulls", method="POST", body=body)
    return "opened", f"pull request #{_number(opened)} opened for {pinned[:12]} -> {sha[:12]} (branch {branch})"


def make_branch(gh: Gh, repo: str, branch: str, default: str) -> None:
    """Make ``branch`` from the default branch's head, when it does not exist. An existing branch is left as it is."""
    try:
        gh.api_json(f"repos/{repo}/git/ref/heads/{branch}")
        return
    except GhFailed as err:
        if err.status != 404:
            raise
    head = gh.api_json(f"repos/{repo}/git/ref/heads/{default}").get("object")
    commit = head.get("sha") if isinstance(head, dict) else None
    if not isinstance(commit, str) or not init.SHA.fullmatch(commit):
        raise PivError(f"{repo} gave no commit for its default branch, so {branch} was not made")
    gh.api(f"repos/{repo}/git/refs", method="POST", body={"ref": f"refs/heads/{branch}", "sha": commit})


def write_branch(gh: Gh, repo: str, write: init.CallerWrite, branch: str, pinned: str, sha: str) -> None:
    """Put the pinned caller on ``branch`` as one commit on top of it, when the branch's file is not already that.

    The write names the branch's own file by its blob sha, so it is a fast-forward: nothing is forced.
    """
    path = f"repos/{repo}/contents/{init.WORKFLOW_PATH}"
    on_branch = gh.api_json(f"{path}?ref={branch}")
    if init.decoded_text(on_branch, path) == write.text:
        return
    blob = on_branch.get("sha")
    if not isinstance(blob, str):
        raise PivError(f"gh api {path} gave no file sha to update on {branch}")
    replace = init.CallerWrite(write.text, write.sha, blob, "updated")
    init.write_caller_file(
        repo, gh, replace, message=f"Update the Pivotal caller from {pinned[:12]} to {sha[:12]}", branch=branch
    )


def pr_body(pinned: str, sha: str) -> str:
    """The pull request's body: the pin it replaces and the pin it moves to, and what to do. Nothing else is in it."""
    return (
        f"piv upgrade moves the Pivotal caller in {init.WORKFLOW_PATH} from one pin to another.\n\n"
        f"Old pin: {pinned}\n"
        f"New pin: {sha}\n\n"
        "The default branch is protected, or it refused the change, so the change is here. "
        "Review it, then merge to finish the upgrade."
    )


def _number(pull: dict) -> int:
    """A pull request's number, from GitHub's answer. An answer without one is a failure, never a guess (fail closed)."""
    number = pull.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise PivError("GitHub answered a pull request without its number, so it is not known which one it was")
    return number


def read_caller(gh: Gh, repo: str) -> tuple[str, str, dict]:
    """The repo's caller: the engine it pins, the commit it pins, and the contents API answer it came from.

    A repo with no caller, or a caller that is not Pivotal's (doctor's parse says what is wrong with it), is refused:
    nothing is written for it. The pin is the one the caller carries, so the line can name what was replaced, and the
    answer goes to ``init.plan_caller`` so the file is not read twice.
    """
    path = f"repos/{repo}/contents/{init.WORKFLOW_PATH}"
    try:
        current = gh.api_json(path)
    except GhFailed as err:
        if err.status == 404:
            raise PivError(f"{init.WORKFLOW_PATH} is missing in {repo}, so it is not set up by piv init") from None
        raise
    flaw, pinned, engine = doctor.caller_flaw(init.decoded_text(current, path))
    if flaw is not None or pinned is None or engine is None:
        raise PivError(f"caller {init.WORKFLOW_PATH} in {repo} {flaw or 'pins no engine to one commit'}")
    return engine, pinned, current


def line(repo: str, state: str, engine: str | None) -> str:
    """One line for one repo: the state, and the fork's name when the caller pins one, since a fork keeps its engine."""
    fork = "" if engine is None or engine == init.ENGINE_REPO else f" (fork: {engine})"
    return f"piv upgrade {repo}: {state}{fork}"
