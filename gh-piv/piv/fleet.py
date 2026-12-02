"""Fleet publishing for piv digest --publish.

Renders the digest as a Markdown issue and keeps one pinned issue current in a fleet repo.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Callable
from datetime import datetime, timezone

from . import init
from .gh import ANSWER_NEXT_STEP, Gh, GhFailed, PivError
from .status import Outcome, RepoMinutes, _clean

# Constants
FLEET_ISSUE_TITLE = "Pivotal fleet"
FLEET_ISSUE_LABEL = "pivotal:fleet"
FLEET_BODY_MAX = 65536
FIND_PAGE = 100  # the most issues one listing answers; a full page may hide the fleet issue
TOKEN_EXPIRY_WARNING_DAYS = 7
TOKEN_EXPIRY_FORMAT = "%Y-%m-%d %H:%M:%S UTC"  # the header GitHub sends, for example 2026-11-01 12:00:00 UTC
WARNING = "⚠️"
ZWSP = "​"  # Zero-width space
GENERATED_LINE = re.compile(r"^_Generated [^\n]*\n", re.MULTILINE)
GITHUB_ISSUE_OR_PR = re.compile(
    r"https://github[.]com/[^/\s]+/[^/\s]+/(?:issues|pull)/[0-9]+(?:[/?#][^\s]*)?", re.IGNORECASE
)
HTML_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}
MARKDOWN_LINK = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(((?:[^()]|\([^()]*\))*)\)")
BARE_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s)]*")
WWW_LINK = re.compile(r"(?i)\bwww\.[^\s)]*")
PIN_MUTATION = "mutation($issueId: ID!) { pinIssue(input: {issueId: $issueId}) { issue { number } } }"

# piv fleet setup: the workflow it writes into a fleet repo (templates/fleet.yml, read from the engine at the pinned release).
FLEET_WORKFLOW_PATH = ".github/workflows/pivotal-fleet.yml"
FLEET_TEMPLATE_PATH = "templates/fleet.yml"
FLEET_TOKEN_SECRET = "PIVOTAL_FLEET_TOKEN"  # the fleet repo's secret: a fine-grained, read-only token for one owner
PUBLISH_TOKEN_ENV = "PIV_PUBLISH_TOKEN"  # the workflow's own token: the one write to the fleet repo (issue and pin)
DEFAULT_EVERY = "3h"
FLEET_MINUTE = 17  # off the top of the hour: scheduled runs start late there
EVERY = re.compile(r"([1-9][0-9]?)h")
EVERY_HOURS = (1, 2, 3, 4, 6, 8, 12, 24)  # each divides a day, so the schedule repeats every day at the same minutes
ENGINE_PLACEHOLDER = "__PIVOTAL_ENGINE__"
OWNER_PLACEHOLDER = "__OWNER__"
REPO_PLACEHOLDER = "__FLEET_REPO__"
PIN_PLACEHOLDER = "0" * 40
CRON_LINE = re.compile(r'^(\s*- cron: )"[^"\n]*"', re.MULTILINE)
LEFTOVER_PLACEHOLDER = re.compile(r"__[A-Z_]+__")


def _strip_links(text: str) -> str:
    """Keep a Markdown link only when its target is a GitHub issue or pull request; otherwise keep its label alone.

    Labels may nest brackets, and removing one link can expose another, so this repeats until nothing changes.
    """

    def judge(match: re.Match) -> str:
        label, target = match.group(1), match.group(2)
        if GITHUB_ISSUE_OR_PR.fullmatch(target):
            return f"[{_strip_links(label)}]({target})"
        return label

    while True:
        stripped = MARKDOWN_LINK.sub(judge, text)
        if stripped == text:
            return text
        text = stripped


def _keep_github_only(match: re.Match) -> str:
    return match.group(0) if GITHUB_ISSUE_OR_PR.fullmatch(match.group(0)) else ""


def _escape_untrusted(text: str) -> str:
    """Make untrusted text (a title, a reason, a URL) safe to put in the fleet issue body.

    Control, format and line-separator characters are shown as escapes first (status._clean), so no later step
    sees them. Then HTML special characters become entities; `@`, `#123` and `owner/repo#12` get a zero-width space
    so they neither mention nor link; each Markdown link keeps only its label unless its target is a GitHub issue or
    pull request; and each other URL (any scheme in any case, and www.) is removed unless it is one of those.
    """
    text = _clean(text)
    text = "".join(HTML_ESCAPES.get(ch, ch) for ch in text)
    text = text.replace("@", "@" + ZWSP)
    text = re.sub(r"(#)([0-9]+)", lambda m: m.group(1) + ZWSP + m.group(2), text)
    text = re.sub(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#)([0-9]+)", lambda m: m.group(1) + ZWSP + m.group(2), text)
    text = _strip_links(text)
    text = BARE_URL.sub(_keep_github_only, text)
    return WWW_LINK.sub("", text)


def _truncate_body(body: str, max_chars: int = FLEET_BODY_MAX) -> tuple[str, int]:
    """Truncate body to max_chars, appending a note about truncated repos."""
    if len(body) <= max_chars:
        return body, 0
    # Reserve space for the note
    note_template = "\n\n... and {} more repos: run `piv digest`"
    # Estimate max note length (for 99999 repos)
    max_note_len = len(note_template.format(99999))
    truncate_at = max_chars - max_note_len
    truncated = body[:truncate_at]
    last_newline = truncated.rfind("\n")
    if last_newline > truncate_at // 2:
        truncated = truncated[:last_newline]
    remaining = body[len(truncated):]
    repo_lines = sum(1 for line in remaining.split("\n") if line.strip() and not line.startswith((" ", "\t")))
    note = f"\n\n... and {repo_lines} more repos: run `piv digest`"
    result = truncated + note
    # Final safety check
    if len(result) > max_chars:
        # Cut at last newline before max_chars
        cut_at = result.rfind("\n", 0, max_chars)
        if cut_at > max_chars // 2:
            result = result[:cut_at]
        else:
            result = result[:max_chars]
    return result, repo_lines


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _content_key(body: str) -> str:
    """The part of a body the hash covers: the digest without its Generated line, so the same state at another time is the same."""
    return GENERATED_LINE.sub("", body, count=1)


def _body_with_hash(body: str) -> str:
    return f"{body}\n<!-- pivotal-fleet-hash:{_sha256_hex(_content_key(body))} -->"


# The hash comment is part of every posted body, so the body is cut to leave room for it.
HASH_RESERVE = len(_body_with_hash(""))


def _extract_hash(body: str) -> str | None:
    match = re.search(r"<!-- pivotal-fleet-hash:([a-f0-9]{64}) -->[ \t\n\r\f\v]*$", body)
    return match.group(1) if match else None


def _parse_expiry(value: str) -> datetime | None:
    """GitHub's token expiry: the header's own format, or ISO 8601. None when neither reads it."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(value, TOKEN_EXPIRY_FORMAT)
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _expiry_line(value: str, when: datetime) -> str | None:
    expiry = _parse_expiry(value)
    if expiry is None:
        return f"{WARNING} GitHub's token expiry header could not be read ({_escape_untrusted(value)}); check the token by hand"
    if expiry <= when:
        return f"{WARNING} GitHub token has expired ({value})"
    days_left = (expiry - when).days
    if days_left > TOKEN_EXPIRY_WARNING_DAYS:
        return None
    if days_left == 0:
        return f"{WARNING} GitHub token expires in under a day ({value})"
    return f"{WARNING} GitHub token expires in {days_left} day{'s' if days_left != 1 else ''} ({value})"


def _token_expiry_warning(gh: Gh, when: datetime) -> str | None:
    """The line for the top of the issue: a rejected read token, or an expiry that is soon, past or unreadable."""
    try:
        answer = gh.api("rate_limit", include=True)
    except GhFailed as err:
        if err.status in (401, 403):
            return f"{WARNING} GitHub rejected the read token (HTTP {err.status}): check the token that reads the managed repos"
        return None
    except PivError:
        return None
    for line in answer.split("\n"):
        if line.lower().startswith("github-authentication-token-expiration:"):
            return _expiry_line(line.split(":", 1)[1].strip(), when)
    return None


def _find_fleet_issue(gh: Gh, repo: str) -> dict | None:
    issues = gh.api_list(f"repos/{repo}/issues?state=all&labels={FLEET_ISSUE_LABEL}&per_page={FIND_PAGE}")
    for issue in issues:
        if isinstance(issue, dict) and issue.get("title") == FLEET_ISSUE_TITLE:
            return issue
    if len(issues) >= FIND_PAGE:
        # The fleet issue may be on a page this listing does not reach. Creating one now would make a duplicate.
        raise PivError(
            f"{repo} has {FIND_PAGE} issues labelled {FLEET_ISSUE_LABEL} and none on the first page is "
            f"{FLEET_ISSUE_TITLE!r}, so nothing was created. Close or relabel the old fleet issues, then run the command again."
        )
    return None


def _issue_ids(issue: dict) -> tuple[int, str]:
    number, node_id = issue.get("number"), issue.get("node_id")
    if not isinstance(number, int) or not isinstance(node_id, str) or not node_id:
        raise PivError(f"gh api answered without the fleet issue's number and node id. {ANSWER_NEXT_STEP}")
    return number, node_id


def _create_fleet_issue(gh: Gh, repo: str, body: str) -> dict:
    data = {"title": FLEET_ISSUE_TITLE, "body": body, "labels": [FLEET_ISSUE_LABEL]}
    return gh.api_json(f"repos/{repo}/issues", method="POST", body=data)


def _update_fleet_issue(gh: Gh, repo: str, number: int, body: str) -> dict:
    return gh.api_json(f"repos/{repo}/issues/{number}", method="PATCH", body={"body": body})


def _pin_issue(gh: Gh, node_id: str) -> None:
    """Pin through GraphQL, by the issue's node id. A GraphQL error, or an answer with no pinIssue result, is a failure."""
    answer = gh.graphql(PIN_MUTATION, {"issueId": node_id})
    data = answer.get("data")
    if answer.get("errors") or not isinstance(data, dict) or not isinstance(data.get("pinIssue"), dict):
        raise PivError("GitHub did not pin the fleet issue: the pinIssue mutation returned no issue")


def cron_for(every: str) -> str:
    """The schedule for ``--every``: every N hours at minute FLEET_MINUTE. A value that is not one of EVERY_HOURS is refused."""
    match = EVERY.fullmatch(every)
    hours = int(match.group(1)) if match else 0
    if hours not in EVERY_HOURS:
        names = ", ".join(f"{n}h" for n in EVERY_HOURS)
        raise PivError(f"--every must be one of {names}, not {every!r}", 2)
    hour_field = "0" if hours == 24 else f"*/{hours}"
    return f"{FLEET_MINUTE} {hour_field} * * *"


def render_workflow(template: str, sha: str, engine: str, owner: str, repo: str, cron: str) -> str:
    """The fleet workflow with its engine pin, owner, fleet repo and schedule written in.

    A template with no pin or repo placeholder is refused, and so is any placeholder left after rendering: an unpinned
    workflow is never written, and the refusal says to update piv.
    """
    if not init.SHA.fullmatch(sha):
        raise PivError(f"the engine release commit {sha!r} is not a full SHA; nothing was written")
    if any(part not in template for part in (PIN_PLACEHOLDER, ENGINE_PLACEHOLDER, OWNER_PLACEHOLDER, REPO_PLACEHOLDER)):
        raise PivError(
            f"{FLEET_TEMPLATE_PATH} at {sha[:12]} has no pin or repo placeholder; refusing to write an unpinned fleet "
            "workflow: update piv to the latest release, then run the command again"
        )
    rendered, lines = CRON_LINE.subn(lambda match: f'{match.group(1)}"{cron}"', template)
    if lines != 1:
        raise PivError(f"{FLEET_TEMPLATE_PATH} at {sha[:12]} has no schedule line; refusing to write it: update piv to the latest release")
    rendered = (
        rendered.replace(ENGINE_PLACEHOLDER, engine)
        .replace(PIN_PLACEHOLDER, sha)
        .replace(OWNER_PLACEHOLDER, owner)
        .replace(REPO_PLACEHOLDER, repo)
    )
    if PIN_PLACEHOLDER in rendered or LEFTOVER_PLACEHOLDER.search(rendered):
        raise PivError(f"{FLEET_TEMPLATE_PATH} at {sha[:12]} still has a placeholder after rendering; refusing to write it")
    return rendered


def _workflow_state(repo: str, gh: Gh, text: str, update: bool) -> tuple[str, str | None]:
    """What to do with the workflow file, decided before any write: ("created", None), ("current", None) or
    ("updated", blob sha). A file that differs needs ``update``, so a hand edit is never replaced by accident."""
    path = f"repos/{repo}/contents/{FLEET_WORKFLOW_PATH}"
    try:
        current = gh.api_json(path)
    except GhFailed as err:
        if err.status != 404:
            raise
        return "created", None
    content = current.get("content")
    if not isinstance(content, str):
        raise PivError(f"gh api {path} gave no file content. {ANSWER_NEXT_STEP}")
    try:
        existing = base64.b64decode(content).decode("utf-8")
    except ValueError:
        raise PivError(f"{FLEET_WORKFLOW_PATH} in {repo} is not UTF-8 text, so it cannot be compared; nothing was written") from None
    if existing == text:
        return "current", None
    blob = current.get("sha")
    if not isinstance(blob, str):
        raise PivError(f"gh api {path} gave no file sha to update. {ANSWER_NEXT_STEP}")
    if not update:
        raise PivError(
            f"{FLEET_WORKFLOW_PATH} in {repo} differs from the workflow this release writes; nothing was written. "
            "Run again with --update to replace it"
        )
    return "updated", blob


def _has_fleet_token(gh: Gh, repo: str) -> bool:
    """True when the fleet repo has the PIVOTAL_FLEET_TOKEN secret. Only the name is read, never a value."""
    return FLEET_TOKEN_SECRET in fleet_secret_names(gh, repo)


def fleet_secret_names(gh: Gh, repo: str) -> set[str]:
    """The names of the repo's Actions secrets. A list cut short is refused, so a name past the first page is never read as absent."""
    answer = gh.api_json(f"repos/{repo}/actions/secrets?per_page=100")
    listed = answer.get("secrets")
    if not isinstance(listed, list):
        raise PivError(f"gh api repos/{repo}/actions/secrets gave no secret list. {ANSWER_NEXT_STEP}")
    if answer.get("total_count", 0) > len(listed):
        raise PivError(f"{repo} has {answer['total_count']} secrets and only the first {len(listed)} can be read here; check the repo's secrets on GitHub")
    return {item.get("name") for item in listed if isinstance(item, dict)}


def setup(repo: str, *, every: str, public: bool, update: bool, gh: Gh, say: Callable[[str], None]) -> None:
    """Install the scheduled fleet workflow in FLEET_REPO, pinned to the engine's latest release (piv fleet setup).

    Every read and every check comes before the one write, so a refusal writes nothing. The fleet token's value is never
    read: only its name is checked, and a missing token is named with the scopes it needs.
    """
    init.checked_repo(repo)
    cron = cron_for(every)
    owner = repo.partition("/")[0]
    if init.repo_visibility(gh, repo) == "public" and not public:
        raise PivError(
            f"{repo} is public. A fleet repo lists every repo you watch, so keep it private; "
            "to set up a public one, run the command again with --public",
            2,
        )
    ref, sha = init.resolve_release(gh, None)
    try:
        template = gh.api_text(f"repos/{init.ENGINE_REPO}/contents/{FLEET_TEMPLATE_PATH}?ref={sha}")
    except GhFailed as err:
        if err.status != 404:
            raise
        raise PivError(
            f"{init.ENGINE_REPO} at {ref} has no {FLEET_TEMPLATE_PATH}, so the fleet workflow cannot be pinned to it. "
            "The workflow ships in a later release of the engine. Nothing was written"
        ) from err
    text = render_workflow(template, sha, init.ENGINE_REPO, owner, repo, cron)
    state, blob = _workflow_state(repo, gh, text, update)
    has_token = _has_fleet_token(gh, repo)
    short = sha[:12]
    if state == "current":
        say(f"fleet {FLEET_WORKFLOW_PATH} in {repo}: already current, pinned to {short}")
    else:
        message = f"Add the Pivotal fleet workflow at {short}" if state == "created" else f"Update the Pivotal fleet workflow to {short}"
        body = {"message": message, "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}
        if blob is not None:
            body["sha"] = blob
        try:
            gh.api(f"repos/{repo}/contents/{FLEET_WORKFLOW_PATH}", method="PUT", body=body)
        except GhFailed as err:
            if err.status not in (403, 409):
                raise
            # A protected default branch refuses a direct commit: the workflow needs a pull request, and nothing else changed.
            raise PivError(
                f"HTTP {err.status} writing {FLEET_WORKFLOW_PATH} to {repo}: the default branch is probably protected "
                "(or the token cannot write it), so the workflow needs a pull request. Open one that adds the file"
            ) from err
        say(f"fleet {FLEET_WORKFLOW_PATH} in {repo}: {state}, pinned to {ref} ({short}), runs at minute {FLEET_MINUTE}")
    if not has_token:
        say(
            f"{FLEET_TOKEN_SECRET} is not set on {repo}. Set it to a fine-grained, read-only token for {owner} with "
            "Metadata, Issues, Pull requests, Actions, Checks: read. The workflow fails until it is set"
        )
    say(f"next: gh piv doctor --fleet {repo} checks the workflow and the token")


def render_fleet(outcome: Outcome, when: datetime) -> str:
    """Render the digest outcome as a Markdown string for the fleet issue."""
    lines = []
    items = outcome.items

    lines.append("# Pivotal Fleet Digest")
    lines.append(f"_Generated {when.strftime('%Y-%m-%d %H:%M UTC')}_")
    lines.append("")

    needs_you = []

    ready_prs = items.get("ready_prs", [])
    if ready_prs:
        needs_you.append(f"### Ready PRs ({len(ready_prs)})")
        for item in ready_prs:
            needs_you.append(f"- {_escape_untrusted(item.repo)} #{item.number}: {_escape_untrusted(item.title)} ({_escape_untrusted(item.url)})")
        needs_you.append("")

    blocked = items.get("blocked", [])
    if blocked:
        needs_you.append(f"### Blocked Issues ({len(blocked)})")
        for item in blocked:
            needs_you.append(f"- {_escape_untrusted(item.repo)} #{item.number}: {_escape_untrusted(item.title)} ({_escape_untrusted(item.url)})")
        needs_you.append("")

    red_mains = items.get("red_mains", [])
    if red_mains:
        needs_you.append(f"### Red Mains ({len(red_mains)})")
        for item in red_mains:
            needs_you.append(f"- {_escape_untrusted(item.repo)}: {_escape_untrusted(item.title)} ({_escape_untrusted(item.url)})")
        needs_you.append("")

    no_run = items.get("no_run", [])
    if no_run:
        needs_you.append(f"### No Run After 15 Minutes ({len(no_run)})")
        for item in no_run:
            needs_you.append(f"- {_escape_untrusted(item.repo)} #{item.number}: {_escape_untrusted(item.title)} ({_escape_untrusted(item.url)})")
        needs_you.append("")

    unreadable = outcome.unreadable
    if unreadable:
        needs_you.append(f"### Unreadable Repos ({len(unreadable)})")
        for bad in unreadable:
            needs_you.append(f"- {_escape_untrusted(bad.repo)}: {_escape_untrusted(bad.reason)}")
        needs_you.append("")

    if needs_you:
        lines.append("## Needs You")
        lines.append("")
        lines.extend(needs_you)

    repo_items: dict[str, list[str]] = {}
    for section in ("new_issues", "red_mains", "ready_prs", "blocked", "no_run", "building_without_run", "queued_too_long"):
        for item in items.get(section, []):
            repo_items.setdefault(item.repo, []).append(f"  - {_escape_untrusted(item.title)} ({_escape_untrusted(item.url)})")

    if repo_items:
        lines.append("## Repos with Activity")
        lines.append("")
        for repo in sorted(repo_items.keys()):
            lines.append(f"### {_escape_untrusted(repo)}")
            lines.extend(repo_items[repo])
            lines.append("")

    runner_minutes = items.get("runner_minutes", [])
    if runner_minutes:
        lines.append("## Runner Minutes (Window)")
        lines.append("")
        total_hosted = total_self_hosted = total_runs = 0
        for row in runner_minutes:
            if isinstance(row, RepoMinutes):
                hosted, self_hosted, runs = row.hosted, row.self_hosted, row.runs
            else:
                hosted, self_hosted, runs = row.get("hosted", 0), row.get("self_hosted", 0), row.get("runs", 0)
            total_hosted += hosted
            total_self_hosted += self_hosted
            total_runs += runs
            lines.append(f"- {_escape_untrusted(row.repo if isinstance(row, RepoMinutes) else row.get('repo', ''))}: {hosted + self_hosted} min (hosted {hosted}, self-hosted {self_hosted}) over {runs} run{'s' if runs != 1 else ''}")

        lines.append("")
        lines.append(f"**Total: {total_hosted + total_self_hosted} min (hosted {total_hosted}, self-hosted {total_self_hosted}) over {total_runs} runs**")
        lines.append("")
        lines.append("_Hosted minutes are free on public repos and count against the plan's private minutes on private repos. Self-hosted minutes are not billed._")
        lines.append("")

    return "\n".join(lines)


def publish_fleet(
    gh: Gh, fleet_repo: str, outcome: Outcome, when: datetime, say: Callable[[str], None], writer: Gh | None = None
) -> None:
    """Publish the fleet digest to the fleet repo as a pinned issue.

    ``gh`` reads (the managed repos, and the fleet issue). The create, the update and the pin are writes, and go through
    ``writer`` when it is given: the fleet workflow's own token, so the read token never writes.
    """
    write = writer or gh
    if not init.valid_repo(fleet_repo):
        raise PivError(f"--publish must be OWNER/NAME, for example 0xctx/piv-fleet, not {fleet_repo!r}", 2)

    warning = _token_expiry_warning(gh, when)
    body = render_fleet(outcome, when)
    if warning:
        body = f"{warning}\n\n{body}"

    body, truncated_count = _truncate_body(body, FLEET_BODY_MAX - HASH_RESERVE)
    if truncated_count:
        say(f"fleet: truncated {truncated_count} repo lines to fit in {FLEET_BODY_MAX} characters")

    body_with_hash = _body_with_hash(body)

    existing = _find_fleet_issue(gh, fleet_repo)
    if existing is None:
        say(f"fleet: creating issue in {fleet_repo}")
        number, node_id = _issue_ids(_create_fleet_issue(write, fleet_repo, body_with_hash))
        try:
            _pin_issue(write, node_id)
        except PivError as err:
            say(f"fleet: created issue #{number} but could not pin: {err}")
        else:
            say(f"fleet: created and pinned issue #{number} in {fleet_repo}")
        return

    number, node_id = _issue_ids(existing)
    if _extract_hash(existing.get("body") or "") == _sha256_hex(_content_key(body)):
        say(f"fleet: issue #{number} in {fleet_repo} unchanged, no update")
        return
    say(f"fleet: updating issue #{number} in {fleet_repo}")
    _update_fleet_issue(write, fleet_repo, number, body_with_hash)
    try:
        _pin_issue(write, node_id)
    except PivError as err:
        say(f"fleet: updated issue #{number} but could not pin: {err}")
    else:
        say(f"fleet: updated and pinned issue #{number} in {fleet_repo}")
