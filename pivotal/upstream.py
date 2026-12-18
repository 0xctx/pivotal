"""Agent work on someone else's public repo (target = "upstream"): the plan's checks, the pinned checkout, the house
rules, and apply's push to your own fork with a compare link on your control issue. Nothing is ever posted upstream:
no pull request, comment, assignment or issue reference that would show on the upstream issue.
"""

import re
import subprocess
import tempfile
from pathlib import Path

from pivotal import state
from pivotal.gh import GHError

REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
FIELD = r"^###\s*{}\s*\n+\s*(\S+)\s*$"
WEEK_S = 7 * 86400
# The project's rule files, in its root, .github/ or docs/, any case, with or without .md, .rst or .txt.
POLICY = re.compile(r"(contributing|agents|code[_-]of[_-]conduct|(ai[_-]?policy))(\.(md|rst|txt))?", re.I)
AI = r"\b(?:AI|A\.I\.|LLMs?|ChatGPT|Copilot|Claude|GPT|machine[- ]generated|generative|language models?)\b"
NOT = r"(?:do not|don't|does not|doesn't|won't|will not|cannot|can't|must not|may not|should not|no longer)"
OUT = r"(?:strictly\s+)?(?:banned|prohibited|forbidden|closed|rejected)|not\s+(?:accepted|allowed|welcome|permitted)"
BAN = re.compile(rf"(?:{NOT}\s+(?:accept|allow|merge|take|review|submit|send|open|use|contribute)"
                 rf"|not accepted|(?:are|is|be)\s+(?:{OUT})|\bno\b)"
                 rf"[^.\n]{{0,80}}?{AI}|{AI}[^.\n]{{0,80}}?(?:will be|are|is)\s+(?:{OUT})", re.I)
HOUSE = ("Before you change anything, read the project's CONTRIBUTING, AGENTS.md, AI policy and code of conduct in "
         "/work if they exist, and follow their style, test and commit rules. Make the smallest change that fixes the "
         "issue. If the project asks for no AI-assisted contributions, change nothing and say so.")


def fields(body: str) -> tuple[str, int] | None:
    """(owner/repo, issue number) from the control issue's two plain form fields, or None. A URL or owner/repo#n is
    refused: either would put a reference on the upstream issue's timeline."""
    r = re.search(FIELD.format("Upstream repository"), body or "", re.M)
    n = re.search(FIELD.format("Upstream issue number"), body or "", re.M)
    if not (r and n and REPO.fullmatch(r.group(1)) and n.group(1).isdigit() and 0 < int(n.group(1)) < 10**7):
        return None
    return r.group(1), int(n.group(1))


def fork_finder(gh, login: str):
    """Your fork of an upstream repo, under its own name, read with the workflow's token: its push URL, or None."""
    def find(repo: str) -> str | None:
        name = repo.split("/")[1]
        try:
            info = gh.call("GET", f"/repos/{login}/{name}")
        except GHError as e:  # only "no such repo" means no fork; any other error fails the leg with its cause
            if e.status == 404:
                return None
            raise
        parent = ((info or {}).get("parent") or {}).get("full_name", "")
        return f"https://github.com/{login}/{name}.git" if info.get("fork") and parent.lower() == repo.lower() else None
    return find


def notes(body: str) -> str:
    """The control issue form's Notes answer, or "" when it was left empty."""
    m = re.search(r"^###\s*Notes\s*\n+(.*?)(?=^###|\Z)", body, re.M | re.S)
    text = m.group(1).strip() if m else ""
    return "" if text in ("", "_No response_") else text[:4000]


def reader(gh):
    """The plan's lookup with the workflow's read token: the repo, the issue and the default branch's commit."""
    def read(repo: str, n: int) -> dict:
        info = gh.call("GET", f"/repos/{repo}")
        issue = gh.call("GET", f"/repos/{repo}/issues/{n}")
        sha = gh.call("GET", f"/repos/{repo}/commits/{info.get('default_branch')}").get("sha")
        return {"repo": info, "issue": issue, "sha": sha}
    return read


def this_week(js: dict, t) -> list[str]:
    """The fixes prepared in the 7 days before t, which count against per_week."""
    return [p for p in js.get("prepared") or [] if (w := state.parse(p)) and (t - w).total_seconds() < WEEK_S]


def target(job: dict, issue: dict, js: dict, t, read) -> tuple[dict | None, str]:
    """The leg's pinned target, or None and why nothing starts."""
    name = job["name"]
    if len(this_week(js, t)) >= job["per_week"]:
        return None, f"{name}: {job['per_week']} a week prepared already (per_week); it waits"
    got = fields(issue.get("body") or "")
    if not got:
        return None, f"{name}: fill in the issue's Upstream repository (owner/name) and Upstream issue number fields"
    repo, n = got
    try:
        f = read(repo, n)
    except Exception as e:  # an API error starts nothing (I4)
        return None, f"{name}: could not read {repo}: {type(e).__name__}"
    info, it, sha = f.get("repo") or {}, f.get("issue") or {}, f.get("sha")
    branch = info.get("default_branch")
    why = ("the upstream repo is archived" if info.get("archived") else
           "the upstream repo is private" if info.get("private") else
           "the upstream number is a pull request" if it.get("pull_request") is not None else
           "the upstream issue is not open" if it.get("state") != "open" else
           "the upstream issue is assigned to someone" if it.get("assignees") or it.get("assignee") else
           "no default branch commit to pin" if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha)
                                                    and isinstance(branch, str) and BRANCH.fullmatch(branch)) else "")
    if why:
        return None, f"{name}: {why}: nothing starts"
    return {"repo": repo, "issue": n, "sha": sha, "branch": branch}, ""


def fetch(repo_dir: Path, url: str, sha: str, branch: str) -> None:
    """The pinned commit into repo_dir's objects, public and without credentials. When the host will not serve a
    commit by id, the branch is fetched and must still be at it."""
    if state.git(repo_dir, "fetch", "-q", "--depth=1", url, sha, check=False).returncode == 0:
        return
    r = state.git(repo_dir, "fetch", "-q", "--depth=1", url, f"refs/heads/{branch}", check=False)
    if r.returncode != 0:
        raise RuntimeError(f"could not fetch the upstream repo: {r.stderr.decode(errors='replace').strip()[:150]}")
    got = state.git(repo_dir, "rev-parse", "FETCH_HEAD", check=False).stdout.decode().strip()
    if got != sha:
        raise RuntimeError("the upstream branch moved since the plan: label the issue again to start on the new commit")


def checkout(repo_dir: Path, tmp: Path, tgt: dict, url: str | None = None) -> Path:
    """The upstream tree at the planned commit (tracked files, no .git), for the rounds and verify."""
    url = url or f"https://github.com/{tgt['repo']}.git"
    fetch(repo_dir, url, tgt["sha"], tgt["branch"])
    src = tmp / "upstream"
    src.mkdir(parents=True)
    from pivotal.run import hgit
    hgit(repo_dir, src, tmp / "upstream-index", "read-tree", tgt["sha"])
    hgit(repo_dir, src, tmp / "upstream-index", "checkout-index", "-a", "-f")
    return src


def ai_ban(src: Path) -> bool:
    """Whether the project's own rules refuse AI-assisted contributions. A policy file that cannot be read, or an
    AI_POLICY file at all, counts as a refusal: the leg stops when in doubt."""
    for folder in (src, src / ".github", src / "docs"):
        try:
            names = sorted(x.name for x in folder.iterdir()) if folder.is_dir() and not folder.is_symlink() else []
        except OSError:
            return True
        for name in names:
            if not (hit := POLICY.fullmatch(name)):
                continue
            p = folder / name
            if hit.group(2) or p.is_symlink():
                return True
            if p.is_file() and policy_bans(p):  # a folder such as docs/contributing/ is not a rule file
                return True
    return False


def policy_bans(p: Path) -> bool:
    try:
        return bool(BAN.search(p.read_text(errors="replace")[:200000]))
    except OSError:
        return True


def unlink(text: str) -> str:
    """Text with no issue or pull request reference GitHub would link back to (URLs, owner/repo#n, GH-n, #n)."""
    text = re.sub(r"https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)/(?:issues|pull|discussions)/(\d+)\S*",
                  r"\1/\2 issue \3", text)
    text = re.sub(r"\b([\w.-]+/[\w.-]+)#(\d+)", r"\1 issue \2", text)
    text = re.sub(r"\bGH-(\d+)", r"issue \1", text, flags=re.I)
    return re.sub(r"#(\d+)", r"issue \1", text)


def safe(text: str, most: int) -> str:
    """Untrusted text for inside the prepared code block: one line, no backticks, no mentions, no links back."""
    return unlink(" ".join(str(text or "").split()))[:most].replace("`", "'").replace("@", "@\u200b")


class Contrib:
    """What apply needs to prepare a fix: CONTRIB_TOKEN (apply's only extra secret), your login and user id (for the
    noreply author), and where your fork and the upstream are."""

    def __init__(self, token: str, login: str, user_id: int, fork_url=None, upstream_url=None):
        self.token, self.login, self.user_id = token, login, user_id
        self.fork_url = fork_url or (lambda name: None)
        self.upstream_url = upstream_url or (lambda repo: f"https://github.com/{repo}.git")

    def prepare(self, leg: dict, m: dict, patch: Path, staged) -> str:
        """Pushes the change to pivotal/<n> on your fork and returns the control issue comment."""
        tgt = leg["target"]
        name, n = tgt["repo"].split("/")[1], tgt["issue"]
        fork_page = f"https://github.com/{tgt['repo']}/fork"
        if not self.token:
            m.update(status="needs-setup", reason="add the secret CONTRIB_TOKEN", missing=["CONTRIB_TOKEN"])
            return ("Setup needed: add the secret CONTRIB_TOKEN (a fine-grained token with Contents: read and write on "
                    "your repositories; the README says how). Nothing was prepared.")
        if not (self.user_id > 0 and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", self.login or "")):
            m.update(status="failed", reason="the control repo's owner is not a personal account")
            return ("The control repo's owner must be a personal account (its login and id author the commit, with "
                    "GitHub's noreply address). Nothing was prepared.")
        fork = self.fork_url(tgt["repo"])
        if not fork:
            m.update(status="failed", reason=f"no fork of {tgt['repo']} named {name} under {self.login}")
            return (f"Fork `{tgt['repo']}` once ({fork_page}, keeping the name `{name}`), then label this issue "
                    "again. Nothing was prepared.")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            state.git(d, "init", "-q")
            fetch(d, self.upstream_url(tgt["repo"]), tgt["sha"], tgt["branch"])
            state.git(d, "checkout", "-q", tgt["sha"])
            r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "apply", "--index", "--whitespace=nowarn",
                                str(patch)], cwd=d, capture_output=True)
            if r.returncode != 0:
                raise RuntimeError("the patch does not apply to the upstream commit")
            changes, lines = staged(d)
            title = re.sub(r"[#@`]", "", unlink(" ".join(str(m.get("title") or "the upstream issue").split())))[:60]
            state.git(d, "-c", f"user.name={self.login}", "-c",
                      f"user.email={self.user_id}+{self.login}@users.noreply.github.com",
                      "commit", "-q", "-m", f"Fix: {title}".strip())
            branch = f"pivotal/{n}"
            push = ("push", "-q", "--force", fork, f"HEAD:refs/heads/{branch}")
            if state.git(d, *push, token=self.token, check=False).returncode != 0:
                # A fork lacking the planned commit refuses a shallow push: send the whole history then.
                state.git(d, "fetch", "-q", "--unshallow", self.upstream_url(tgt["repo"]), check=False)
                state.git(d, *push, token=self.token)
        m["prepared"] = True
        tests = (f"passed (`{m.get('verify_cmd')}`, no network)" if m.get("verify") == "pass" else
                 "not run here (the build box has no network to install the project's dependencies): run them "
                 "before you open the pull request")
        compare = (f"https://github.com/{tgt['repo']}/compare/{tgt['branch']}...{self.login}:{branch}?expand=1")
        text = "\n".join([
            safe(m.get("title") or "Fix", 120), "", f"Fixes #{n}", "", safe(m.get("summary") or "", 1500), "",
            f"AI-assisted, reviewed by @{self.login}. Tests: {tests.split(' (')[0]}."])
        return "\n".join([
            f"Prepared a fix for upstream issue {n} in `{tgt['repo']}` on your fork: branch `{branch}`, "
            f"{len(changes)} file(s), {lines} line(s), on commit `{tgt['sha'][:12]}`.",
            "", f"- Builder: `{m.get('model', '')}`; reviewer `{m.get('review', '')}`: **{m.get('verdict', '')}**",
            f"- Tests: {tests}", "- Nothing was posted upstream. Read the change, then open the pull request yourself:",
            "", f"**[Compare and open the pull request]({compare})**", "",
            "Prepared description (edit it, then paste it into the pull request):", "", "```text", text, "```"])
