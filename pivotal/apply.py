"""The only writer: checks each leg's result and writes it (default branch, PR, merge, data branch, issues, dispatch).

Runs engine code only, with the write token. A missing or malformed result is recorded as failed and nothing of it
is written (I5). Paths are checked again here, not trusted from the run job (spec.refusal): a script writes only under
its writes and never a protected path; an agent's patch stays under its writes, out of .github/, with no symlink or
submodule, and goes to a pull request. Auto-merge only when every condition in may_merge holds (I8).
"""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from datetime import timedelta
from pathlib import Path

from pivotal import agent as agentmod
from pivotal import doctor
from pivotal import gh as ghmod
from pivotal.plan import LOGIN, writer
from pivotal import scan
from pivotal import spec as specmod
from pivotal import state
from pivotal import store as storemod

BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")
LABEL = "pivotal"
DEFER_LIMIT = timedelta(days=7)
RANK = {"failed": 4, "needs-setup": 3, "deferred": 2, "ok": 1, "skipped": 0}
LAND_TRIES = 3  # a ticket that conflicts with those landed before it fails for good on its third conflict
# What apply itself records on a result; a result that claims any of them has them dropped.
OWN = ("pr", "compare", "merged", "merge_note", "opened", "landed", "retry", "parent", "replaced", "gen", "upstream")
# A pull request the workflow token opened (docs.github.com/en/actions/concepts/security/github_token, read 2026-12-29).
CHECKS = "If this repo has its own checks, press **Approve workflows to run** below to start them on this pull request."
FOOTER = "<sub>Built by [⚡ Pivotal](https://github.com/0xctx/pivotal): your GitHub repo, on autopilot.</sub>"


def check_evidence(folder: Path, m: dict) -> str:
    """Empty when out/evidence holds exactly evidence-1..N.png, N = meta's evidence (0 to 5), each at most 2 MB and
    already in the form scan.png rebuilds; otherwise why not (C6)."""
    n = m.get("evidence", 0)
    if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 5:
        return "the result's evidence count is malformed"
    files = scan.tree(folder / "evidence")
    if sorted(files) != sorted(f"evidence-{k}.png" for k in range(1, n + 1)) or any(
            len(v) > 2 * 1024 * 1024 or (scan.png(v) or (b"",))[0] != v for v in files.values()):
        return "the result's evidence files are not the ones the run rebuilt"
    return ""


def check_meta(m, leg: dict, job: dict) -> str:
    """Empty when the result is well formed for this leg; otherwise why not."""
    if not isinstance(m, dict) or m.get("leg") != leg["id"] or m.get("job") != leg["job"]:
        return "the result does not belong to this leg"
    if m.get("kind") != job.get("kind"):
        return "the result's kind does not match the job"
    if m.get("status") not in state.STATUSES:
        return "the result has no valid status"
    if m.get("store") is not None and not (isinstance(m["store"], dict) and (
            storemod.has_changes(m["store"]) or not any(m["store"].values()))):
        return "the result's store changes are malformed"
    for key in ("files", "deleted"):
        v = m.get(key, [])
        if not isinstance(v, list) or not all(isinstance(p, str) for p in v):
            return f"the result's {key} is malformed"
        for p in v:
            if why := specmod.refusal(p, job.get("writes", [])):
                return f"the result names a path it may not change: {why}"
    items = m.get("items", {})
    if not isinstance(items, dict):
        return "the result's items are malformed"
    allowed = set(leg.get("items") or [])
    for key in ("ok", "permanent", "wait"):
        if not isinstance(items.get(key, []), list) or not set(items.get(key, [])) <= allowed:
            return "the result names items this leg did not take"
    if not isinstance(items.get("failed", {}), dict) or not set(items.get("failed", {})) <= allowed:
        return "the result names items this leg did not take"
    if m.get("issue") != leg.get("issue"):
        return "the result is for another issue"
    g = m.get("gpu")  # the endpoint note (endpoint.node): host names, paths and status codes, never a URL or prose
    if g is not None and not (isinstance(g, str) and re.fullmatch(r"[\w ./:;()\[\],-]{1,300}", g) and "//" not in g):
        return "the result's gpu note is malformed"
    if m.get("decoy") not in (None, True):
        return "the result's decoy flag is malformed"
    if m.get("missing") is not None and not (isinstance(m["missing"], list) and all(
            isinstance(x, str) and doctor.NEED.fullmatch(x) for x in m["missing"])):
        return "the result's missing secrets are malformed"
    if m.get("plan") is not None and not (isinstance(m["plan"], str) and len(m["plan"]) <= agentmod.MAX_PLAN):
        return "the result's plan is malformed"
    t = m.get("tickets")
    if t is not None and (leg.get("parent") or not leg.get("issue") or m.get("patch") or not isinstance(t, list)
                                    or not 2 <= len(t) <= (job.get("tickets") or 0) or not all(map(agentmod.ticket_ok, t))):
        return "the result's tickets are malformed"
    return ""


class Apply:
    def __init__(self, sp, legs, arts: Path, token, repo_name, remote, default_branch, run_url, run_id, workflow, pause,
                 client=None, event="", store=("", ""), webhook="", base=""):
        # absolute: git apply runs inside a temporary clone, and the workflow passes a relative folder
        self.sp, self.legs, self.arts = sp, legs, Path(arts).resolve()
        self.token, self.repo_name, self.remote = token, repo_name, remote
        self.branch, self.run_url, self.run_id, self.workflow = default_branch, run_url, run_id, workflow
        self.pause, self.event = pause, event
        self.store_status, self.store_seq = store
        self.gh = client or ghmod.GH(token, repo_name)
        self.metas: list[tuple[dict, dict]] = []
        self.notes: list[str] = []
        self.webhook = webhook
        self.base = base  # the commit the legs worked on; a file that changed since is not overwritten (place)
        self.checkup: dict | None = None  # the setup check's result, when this run made one
        self.landed: set[int] = set()  # tickets landed by this apply, for the fleet pull request's checklist
        self.news: list[str] = []  # what newly needs a person: a pull request, tickets (failures are added in record)
        self.pr_refused = False  # GitHub refused to open a pull request: the setting in the inbox is off
        self.pages_leg = ""  # the one leg whose site the Pages job may deploy: ok after its commit
        self.deploy: dict | None = None  # the last GitHub Pages deployment, read before recording

    def load(self) -> None:
        for leg in self.legs:
            if leg["job"] == "doctor":
                self.load_checkup(leg)
                continue
            job = self.sp["jobs"].get(leg["job"])
            folder = self.arts / f"out-{leg['id']}"
            try:
                m = json.loads((folder / "meta.json").read_text())
            except (OSError, ValueError):
                m = None
            why = (check_meta(m, leg, job) or check_evidence(folder, m)) if job else "unknown job"
            for k in OWN if isinstance(m, dict) else ():
                m.pop(k, None)
            if why or m is None:
                m = {"leg": leg["id"], "job": leg["job"], "kind": job["kind"] if job else "script", "status": "failed",
                     "reason": why or "the leg left no result", "issue": leg.get("issue"), "items": {
                         "failed": {i: "no result" for i in leg.get("items") or []}}}
            items = m.get("items") or {}
            if m["status"] == "ok" and leg.get("items") and len(items.get("failed") or {}) == len(leg["items"]):
                m.update(status="failed", reason="every item failed: " + str(next(iter(items["failed"].values())))[:150])
            m["_dir"] = str(folder)
            if leg.get("since"):
                m["_since"] = leg["since"]  # kept with the wait, so a resumed /pivotal run still checks for edits
            self.metas.append((leg, m))

    def load_checkup(self, leg: dict) -> None:
        try:
            m = json.loads((self.arts / f"out-{leg['id']}" / "meta.json").read_text())
        except (OSError, ValueError):
            return
        if isinstance(m, dict) and m.get("leg") == leg["id"] and m.get("kind") == "doctor" and doctor.valid(m, self.sp):
            self.checkup = m

    def post_inbox(self, st: dict) -> None:
        """Re-renders the one inbox issue from the state, and comments on it only when something new needs a person
        (a job that started failing, a new pull request or tickets), so each notification means something."""
        settings = doctor.read_settings(self.gh, self.sp)
        try:
            ours = [pr for pr in self.gh.open_prs() if str(pr["head"]["ref"]).startswith("pivotal/")]
            prs = [pr["number"] for pr in ours]
            opened = any((pr.get("user") or {}).get("login") == "github-actions[bot]" for pr in ours)
        except Exception:  # the list is a convenience; the rest of the inbox still renders
            prs, opened = None, False
        if "pull_requests" in settings:  # the workflow token may not read this one, but what it did answers it
            if self.pr_refused:
                settings["pull_requests"] = False
            elif settings["pull_requests"] is None and (opened or any(r.get("pr") for r in st["runs"])):
                settings["pull_requests"] = True
        body = inbox(self.sp, st["jobs"], settings, prs, self.repo_name, self.run_url.rsplit("/", 1)[0], st["queues"])
        existing = self.gh.find_issue(doctor.TITLE, LABEL)
        if existing:
            self.gh.update_issue(existing["number"], body)
        else:
            existing = self.gh.open_issue(doctor.TITLE, body, LABEL)
            try:
                self.gh.pin(existing)
            except Exception as e:  # pinning is a nicety: the issue is there either way
                print(f"could not pin the inbox: {e}"[:200])
        if self.news:
            self.gh.comment(existing["number"], f"New in [run {self.run_id}]({self.run_url}):\n\n"
                            + "\n".join(f"- {n}" for n in self.news[:30]))

    # ---- writes to the repo ------------------------------------------------------------------------------------
    def clone(self, d: Path, ref: str) -> None:
        state.git(d, "init", "-q")
        state.git(d, "config", "user.name", BOT[0])
        state.git(d, "config", "user.email", BOT[1])
        state.git(d, "fetch", "-q", "--depth=1", self.remote, ref, token=self.token)
        state.git(d, "checkout", "-q", "FETCH_HEAD")

    def commit_main(self) -> None:
        """One commit with every ok script leg's files (to = main). Retries from the new tip if the push is refused."""
        legs = [(leg, m) for leg, m in self.metas if m["status"] == "ok" and m["kind"] == "script"
                and self.sp["jobs"][leg["job"]].get("to", "main") == "main" and (m.get("files") or m.get("deleted"))]
        if not legs:
            return
        for _ in range(4):
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                self.clone(d, f"refs/heads/{self.branch}")
                legs = self.place(d, legs)
                state.git(d, "add", "-A", "-f")  # -f: a job's own files count even where .gitignore names them
                if not legs or state.git(d, "diff", "--cached", "--quiet", check=False).returncode == 0:
                    return
                jobs = sorted({leg["job"] for leg, _ in legs})
                state.git(d, "commit", "-q", "-m", f"pivotal: {', '.join(jobs)} (run {self.run_id})")
                if state.git(d, "push", "-q", self.remote, f"HEAD:refs/heads/{self.branch}", token=self.token,
                             check=False).returncode == 0:
                    return
        for _leg, m in legs:
            m.update(status="failed", reason="could not push to the default branch")

    def place(self, d: Path, legs) -> list:
        """Writes each leg's files and deletions into the clone at d. A leg is checked in full before any of its
        changes are written; a leg that fails a check is marked failed and left out, and the others go on. A leg that
        would overwrite what someone pushed while it ran waits instead, and starts again from the new commit."""
        moved = set()
        if self.base and state.git(d, "rev-parse", "HEAD").stdout.decode().strip() != self.base:
            state.git(d, "fetch", "-q", "--depth=1", self.remote, self.base, token=self.token)
            names = state.git(d, "diff", "--name-only", "--no-renames", "-z", self.base, "HEAD").stdout
            moved = {n.decode(errors="replace") for n in names.split(b"\0") if n}
        tracked_links = set()
        for entry in state.git(d, "ls-files", "-s", "-z").stdout.split(b"\0"):
            if entry.startswith((b"120000", b"160000")):
                tracked_links.add(entry.split(b"\t", 1)[1].decode())

        def guard(rel: str) -> None:
            parts = rel.split("/")
            if {"/".join(parts[:i]) for i in range(1, len(parts) + 1)} & tracked_links:
                raise RuntimeError(f"{rel} goes through a symlink or submodule in the repo")
            here = d
            for part in parts:
                here = here / part
                if here.is_symlink():
                    raise RuntimeError(f"{rel} goes through a symlink in the repo")
                if here.is_dir() if here == d / rel else here.is_file():
                    raise RuntimeError(f"{rel} would turn a file into a folder or a folder into a file")

        placed, taken = [], {}
        for leg, m in legs:
            now = {rel: self.content(m, rel) for rel in [*m.get("files", []), *m.get("deleted", [])]}
            if both := sorted(rel for rel, text in now.items() if taken.get(rel, text) != text):
                m.update(status="deferred", reason=f"another part of this run changed {both[0]} too; it starts again from the "
                                                   "new version"[:200])
                continue
            if newer := sorted(moved & {*m.get("files", []), *m.get("deleted", [])}):
                m.update(status="deferred", reason=f"{newer[0]} changed on {self.branch} while this ran; it starts again "
                                                   "from the new version"[:200])
                continue
            src = Path(m["_dir"]) / "files"
            try:
                for rel in m.get("files", []):
                    guard(rel)
                    if not (src / rel).is_file() or (src / rel).is_symlink():
                        raise RuntimeError(f"{rel} is missing from the result")
                for rel in m.get("deleted", []):
                    guard(rel)
            except RuntimeError as e:
                m.update(status="failed", reason=str(e)[:200])
                continue
            for rel in m.get("files", []):
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src / rel, d / rel)
            for rel in m.get("deleted", []):
                state.git(d, "rm", "-q", "--cached", "--ignore-unmatch", "--", rel)
                if (d / rel).is_file():
                    (d / rel).unlink()
            taken.update(now)
            placed.append((leg, m))
        return placed

    @staticmethod
    def content(m: dict, rel: str) -> str:
        """What a leg leaves at a path, as a hash; "" for a deleted or missing file."""
        p = Path(m["_dir"]) / "files" / rel
        return hashlib.sha256(p.read_bytes()).hexdigest() if rel in m.get("files", []) and p.is_file() \
            and not p.is_symlink() else ""

    def script_prs(self) -> None:
        for leg, m in self.metas:
            job = self.sp["jobs"][leg["job"]]
            changed = m.get("files") or m.get("deleted")
            if m["status"] != "ok" or job["kind"] != "script" or job.get("to") != "pr" or not changed:
                continue
            try:
                with tempfile.TemporaryDirectory() as td:
                    d = Path(td)
                    self.clone(d, f"refs/heads/{self.branch}")
                    if not self.place(d, [(leg, m)]):
                        continue
                    state.git(d, "add", "-A", "-f")
                    state.git(d, "commit", "-q", "-m", f"pivotal: {job['name']} (run {self.run_id})")
                    head = f"pivotal/{job['name']}"
                    if not self.push_own(d, head, leg, m):
                        continue
                    text = f"Changes from the `{job['name']}` job ([run]({self.run_url})).\n\n{CHECKS}"
                    if pr := self.gh.find_pr(head) or self.open_pr(head, f"pivotal: {job['name']}", text, job, m):
                        m["pr"] = pr["number"]
            except Exception as e:
                m.update(status="failed", reason=f"could not open the PR: {e}"[:200])

    def push_own(self, d: Path, head: str, leg, m, author: str = "") -> bool:
        """Pushes the clone's HEAD over the job's own branch. When a person has committed to its open pull request,
        nothing is pushed and the leg says so; its queue items wait. The lease refuses a commit made in between. The tip
        is Pivotal's own when the bot wrote and committed it with Pivotal's subject: an amended commit keeps its author,
        and another workflow's commit, which may cover a person's, has its own subject. With `author` the branch is for
        another project: Pivotal's own tip has that author and the bot as committer, and a person's commit is kept even
        with no pull request open here, because the project's may still show it."""
        ref, tip, own = f"refs/heads/{head}", "", True
        if state.git(d, "fetch", "-q", "--depth=1", self.remote, ref, token=self.token, check=False).returncode == 0:
            tip, *who = state.git(d, "log", "-1", "--format=%H%n%ae%n%ce%n%s", "FETCH_HEAD").stdout.decode().splitlines()
            own = who[:2] == [BOT[1]] * 2 and who[2:3] != [] and who[2].startswith("pivotal: ")
            own = own or bool(author) and who[:2] == [author, BOT[1]]
        if not own and author:
            m.update(status="skipped", reason=f"a person committed to the branch {head}, so it was left as it is. Delete the "
                     "branch to have it built again")
            return False
        if not own and (pr := self.gh.find_pr(head)):
            m.update(status="skipped", items={"wait": list(leg.get("items") or [])}, reason=f"a person edited pull request "
                     f"{pr['number']}, so it was left as it is. Merge or close it, then run this again")
            return False
        state.git(d, "push", "-q", f"--force-with-lease={ref}:{tip}", self.remote, f"HEAD:{ref}", token=self.token)
        return True

    def open_pr(self, head: str, title: str, body: str, job, m) -> dict | None:
        """Opens the pull request for a branch already pushed and says so in the news. When GitHub refuses, the work is
        not lost: the news and the issue link the page that opens it by hand."""
        try:
            pr = self.gh.open_pr(head, self.branch, title, body)
        except Exception as e:
            print(f"::warning title=Pivotal::could not open the pull request for {head}: {oneline(e, 200)}")
            self.pr_refused = self.pr_refused or getattr(e, "status", 0) == 403
            m["compare"] = f"https://github.com/{self.repo_name}/compare/{self.branch}...{head}?expand=1"
            self.news.append(f"👀 `{job['name']}` pushed `{head}`, but GitHub refused to open its pull request: "
                             f"[open it yourself]({m['compare']})")
            return None
        return pr

    def agent_prs(self, st_jobs: dict) -> None:
        for leg, m in self.metas:  # known before the first merge, whichever leg came first
            if m.get("decoy"):
                st_jobs.setdefault(leg["job"], {})["decoy"] = state.iso(state.now())
        for leg, m in self.metas:
            job = self.sp["jobs"][leg["job"]]
            if job["kind"] != "agent" or m["status"] != "ok":
                continue
            try:
                if m.get("tickets"):
                    self.file_tickets(leg, m, job, st_jobs.get(job["name"], {}))
                elif leg.get("parent"):
                    self.land(leg, m, job, st_jobs.get(job["name"], {}))
                else:
                    self.agent_pr(leg, m, job, st_jobs.setdefault(job["name"], {}))
            except Exception as e:
                m.update(status="failed", reason=f"could not open the PR: {e}"[:200])

    @staticmethod
    def patch_file(m) -> tuple[Path, str]:
        patch = Path(m["_dir"]) / "patch.diff"
        base = m.get("base", "")
        if not m.get("patch") or not patch.is_file() or not (len(base) == 40 and all(c in "0123456789abcdef" for c in base)):
            raise RuntimeError("the result has no patch or base")
        return patch, base

    @staticmethod
    def staged(d: Path, job) -> tuple[list[dict], int]:
        """The changes staged in the clone at d, each checked again against the job's writes, and their line count."""
        changes, lines = state.changes_of(lambda *a: state.git(d, *a).stdout, "HEAD")
        if bad := specmod.change_problems(changes, job["writes"]):
            raise RuntimeError(f"the patch changes a path it may not: {bad[0][:160]}")
        return changes, lines

    def agent_pr(self, leg, m, job, js) -> None:
        patch, base = self.patch_file(m)
        with tempfile.TemporaryDirectory() as td:
            d, author, name = Path(td), "", ""
            up = self.gh.upstream() if job.get("upstream") else None
            if job.get("upstream") and not up:
                raise RuntimeError("this repo is not a fork")
            self.clone(d, self.gh.fork_point(up, base) if up else base)
            r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "apply", "--index", "--whitespace=nowarn",
                                str(patch)], cwd=d, capture_output=True)
            if r.returncode != 0:
                raise RuntimeError("the change touches lines or files only your fork has" if up else
                                   "the patch does not apply to its base")
            changes, lines = self.staged(d, job)
            who = f"#{leg['issue']}" if leg.get("issue") else job.get("goal", "")
            if up:  # the project sees this commit: its author is the fork's owner, and it mentions no one and no issue
                name, author = BOT
                if up["owner"].get("type") == "User":
                    name = up["owner"]["login"]
                    author = f"{int(up['owner']['id'])}+{name}@users.noreply.github.com"
                state.git(d, "commit", "-q", f"--author={name} <{author}>", "-m", plain_subject(m.get("title")))
            else:
                state.git(d, "commit", "-q", "-m", f"pivotal: {job['name']} for {who}")
            head_sha = state.git(d, "rev-parse", "HEAD").stdout.decode().strip()
            head = state.work_branch(job["name"], leg["issue"]) if leg.get("issue") else f"pivotal/{job['name']}"
            if leg.get("issue") and (outsider := self.outsider(leg["issue"])):
                leg = {**leg, "outsider": outsider}  # named in the pull request, which then never merges on its own
            ok, why = may_merge(job, m, changes, lines, js, self.pause)
            if leg.get("outsider"):
                ok, why = False, "the task was written by someone without write access"
            if ok and leg.get("issue") and self.overtaken(patch, base):
                m.update(status="deferred", reason=f"{changes[0]['path']}, or another file it changes, changed on {self.branch} "
                         "while this was built, so it is built again"[:200])
                return
            if not self.push_own(d, head, leg, m, author):
                return
        if up:
            m["upstream"] = {"repo": up["repo"], "url": f"https://github.com/{up['repo']}/compare/{up['branch']}..."
                                                        f"{self.repo_name.split('/')[0]}:{head}?expand=1"}
        body = pr_body(job, m, leg, self.run_url)
        pr = self.gh.find_pr(head)
        if pr:
            self.gh.update_pr(pr["number"], body, pr_title(job, leg, m, changes))  # the same branch, a new day's file
        elif pr := self.open_pr(head, pr_title(job, leg, m, changes), body, job, m):
            m["new_pr"] = True
        else:
            return
        m["pr"] = pr["number"]
        m["merge_note"] = why
        if ok:
            try:
                self.gh.merge(pr["number"], head_sha)
            except Exception as e:  # say so and leave it open for a person, still announced as waiting
                m["merge_note"] = f"could not merge: {e}"[:200]
            else:
                m["merged"] = True
                count_merge(js)
        if m.pop("new_pr", False):  # told after the merge decision, so a merged one is not "waiting"
            self.news.append(pr_news(pr["number"], job["name"], merged=bool(m.get("merged"))))

    def overtaken(self, patch: Path, base: str) -> bool:
        """Whether the default branch has moved so that GitHub would find a conflict in this patch."""
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.clone(d, f"refs/heads/{self.branch}")
            state.git(d, "fetch", "-q", "--depth=1", self.remote, base, token=self.token)  # the patch's preimage
            return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "apply", "--3way", "--index",
                                   "--whitespace=nowarn", str(patch)], cwd=d, capture_output=True).returncode != 0

    def outsider(self, issue: int) -> str | None:
        """The issue's author when they cannot write to the repo (or GitHub cannot say), else None. Read from GitHub
        here, at the merge, so every way a run starts (a label, /pivotal, a retry after a limit, a run by hand) is
        held to it, and nothing a run reports can change the answer."""
        try:
            author = (self.gh.issue(issue).get("user") or {}).get("login") or ""
            return None if writer(author, self.gh.permission) else (author if LOGIN.fullmatch(author) else "unknown")
        except Exception:
            return "unknown"

    def file_tickets(self, leg, m, job, js) -> None:
        """An approved plan split into tickets: the fleet's branch starts at the default branch's tip, and each ticket
        becomes an issue with the job's label (a writer's /pivotal on it builds it again). The tickets are due now,
        so the run this apply starts builds them side by side. A new plan for the same issue replaces the old one:
        its open tickets are closed and forgotten."""
        parent = leg["issue"]
        gen = (js.get("fleets") or {}).get(str(parent), 0) + 1
        head = state.fleet_branch(job["name"], parent, gen)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.clone(d, f"refs/heads/{self.branch}")
            # Forced: a branch with this number is left from a plan that was never recorded, so nothing landed on it.
            state.git(d, "push", "-q", "-f", self.remote, f"HEAD:refs/heads/{head}", token=self.token)
        self.gh.ensure_label(job["issue"])
        n, opened = len(m["tickets"]), []
        try:
            for k, t in enumerate(m["tickets"], 1):
                title = f"{quiet(oneline(t['title'], 80))} ({k}/{n} for #{parent})"
                body = ticket_body(job, parent, head, k, n, t["goal"], m.get("plan") or "", self.run_url)
                opened.append(int(self.gh.open_issue(title, body, job["issue"])["number"]))
        except Exception:
            for num in opened:  # a plan is filed whole or not at all
                self.say(self.gh.close_issue, num)
            raise
        m.update(opened=opened, gen=gen)
        self.news.append(f"🧩 `{job['name']}` cut #{parent} into {n} tickets")
        m["replaced"] = [int(x) for x, t in (js.get("tickets") or {}).items() if t["p"] == parent and t["s"] == "open"]
        for num in m["replaced"]:
            self.say(self.gh.comment, num, f"A new plan for #{parent} replaces this ticket. [Run]({self.run_url})")
            self.say(self.gh.close_issue, num)

    def land(self, leg, m, job, js) -> None:
        """A ticket's change lands on its fleet's branch, on top of the tickets that landed before it (a three-way
        apply from the base it was built on), and the fleet's pull request opens or updates. A ticket that no longer
        applies is built again on the new branch, up to LAND_TRIES times."""
        parent, issue, gen = leg["parent"], leg["issue"], leg["gen"]
        head = state.fleet_branch(job["name"], parent, gen)
        patch, base = self.patch_file(m)
        if issue in self.landed or ((js.get("tickets") or {}).get(str(issue)) or {}).get("s") == "done" \
                or (self.gh.issue(issue) or {}).get("state") != "open":
            m.update(status="skipped", reason="this ticket has landed already, or its issue is closed")
            return
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.clone(d, f"refs/heads/{head}")
            state.git(d, "fetch", "-q", "--depth=1", self.remote, base, token=self.token)  # the patch's preimage
            r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "apply", "--3way", "--index",
                                "--whitespace=nowarn", str(patch)], cwd=d, capture_output=True)
            pushed = False
            if r.returncode == 0:
                self.staged(d, job)
                state.git(d, "commit", "-q", "-m", f"pivotal: {job['name']} ticket #{issue} for #{parent}")
                pushed = state.git(d, "push", "-q", self.remote, f"HEAD:refs/heads/{head}", token=self.token,
                                   check=False).returncode == 0
        if not pushed:
            m.update(status="failed", retry=True, reason="it no longer applies on top of the tickets that landed "
                     "first; it builds again on the new branch")
            return
        self.landed.add(issue)
        m.update(landed=True, parent=parent, gen=gen)  # recorded even if a GitHub call below fails
        tickets = {int(n): "done" if t["s"] == "done" or int(n) in self.landed else "open"
                   for n, t in (js.get("tickets") or {}).items() if t["p"] == parent and t["g"] == gen}
        tickets[issue] = "done"
        body = fleet_body(job, parent, tickets, self.run_url)
        pr = self.gh.find_pr(head)
        if pr:
            self.gh.update_pr(pr["number"], body)
        else:
            title = (self.gh.issue(parent) or {}).get("title") or ""
            pr = self.open_pr(head, pr_title(job, {"issue": parent}, {"title": title}), body, job, m)
            if pr:
                self.news.append(pr_news(pr["number"], job["name"], merged=False))
        if pr:
            m["pr"] = pr["number"]
        where = f"#{pr['number']}" if pr else f"[its branch]({m['compare']})"
        self.gh.close_issue(issue)
        if all(s == "done" for s in tickets.values()):
            self.gh.comment(parent, f"All {len(tickets)} tickets have landed: {where} is ready for your review. "
                                    f"[Run]({self.run_url})")

    # ---- the data branch ---------------------------------------------------------------------------------------
    def record(self, st: dict) -> None:
        t = state.now()
        self.failing: list[str] = []  # record may run again on a fresh state (transact), so these start empty
        self.notes = []
        if self.store_status == "ok" and self.store_seq.isdigit():
            st["store"] = {"seq": max(int(self.store_seq), st.get("store", {}).get("seq", 0))}
        per_job: dict[str, list[tuple[dict, dict]]] = {}
        for leg, m in self.metas:
            # as it was before this record, when the push of an earlier one was refused
            m["status"], m["reason"], m["retry"] = m.setdefault("_first", (m["status"], m.get("reason"), m.get("retry")))
            waits = sorted((m.get("items") or {}).get("wait") or [])
            if m["status"] == "ok" and waits and waits == sorted(leg.get("items") or []):
                m.update(status="deferred", reason=m.get("reason") or "every item has to wait")  # no work was done
            done = (m.get("items") or {}).get("ok") or (m.get("items") or {}).get("permanent")
            if m["status"] == "ok" and waits and not done and (bad := (m.get("items") or {}).get("failed")):
                m.update(status="failed", reason=f"nothing finished: {next(iter(bad.values()))}"[:200])
            per_job.setdefault(leg["job"], []).append((leg, m))
            job = self.sp["jobs"][leg["job"]]
            if job.get("takes"):
                self.items(st, job, leg, m, t)
            if job.get("emits") and m["status"] == "ok":
                q = st["queues"].setdefault(job["emits"], {})
                p = Path(m["_dir"]) / "items.jsonl"
                for line in (p.read_text().splitlines() if p.is_file() else [])[:2000]:
                    try:
                        it = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(it, dict) and isinstance(it.get("id"), str) and state.ITEM_ID.fullmatch(it["id"]) \
                            and it["id"] not in q:
                        q[it["id"]] = {"s": "pending", "a": 0, "d": state.clean_data(it.get("data"))}
            st["runs"].append({k: m.get(k) for k in ("leg", "job", "status", "start", "end", "issue", "pr", "merged",
                                                      "model", "review", "rounds", "verify", "verdict", "emitted")}
                              | {"run": self.run_id, "reason": (m.get("reason") or "")[:200],
                                 "gpu": m["gpu"][:200] if isinstance(m.get("gpu"), str) else None,
                                 "items_ok": len(m.get("items", {}).get("ok", [])),
                                 "items_failed": len(m.get("items", {}).get("failed", {}))})
        for name, ran in per_job.items():
            job = self.sp["jobs"][name]
            js = st["jobs"].setdefault(name, {})
            before = js.get("last_status")
            ms = [m for _, m in ran]
            worst = max(ms, key=lambda x: RANK[x["status"]])
            if worst["status"] == "failed" and js.get("last_status") != "failed":
                self.failing.append(f"❌ `{name}` started failing: {quiet(worst.get('reason') or '')}")
            elif worst["status"] == "needs-setup" and js.get("last_status") not in (None, "needs-setup"):
                self.failing.append(f"🛠 `{name}` needs setup again: {quiet(worst.get('reason') or '')}")
            js.update(kind=job["kind"], every=job.get("every"), last_status=worst["status"], run=self.run_id,
                      reason=(worst.get("reason") or "")[:200], last_end=state.iso(t))
            if timed := [m for m in ms if not (job.get("every") and m.get("issue"))]:  # an issue is not the schedule's run
                js["last_start"] = min((x.get("start") or state.iso(t)) for x in timed)
            waiting = js.setdefault("waiting", {})
            if any(m.get("decoy") for m in ms):
                js["decoy"] = state.iso(t)  # no auto-merge for this job for a week (may_merge)
            for m in ms:
                if m.get("merged"):
                    js.setdefault("merges", []).append(state.iso(t))
                    js["merges"] = js["merges"][-50:]
                issue = str(m["issue"]) if m.get("issue") else None
                if m["status"] == "deferred":
                    since = state.parse(js.get("defer_since")) or t
                    js["defer_since"] = state.iso(since)
                    js["defers"] = js.get("defers", 0) + 1
                    nxt = state.iso(t + state.backoff(js["defers"]))
                    if t - since > DEFER_LIMIT:
                        m.update(status="failed", reason=f"waited 7 days: {m.get('reason') or 'a provider limit'}"[:200])
                        js.update(last_status="failed", reason=m["reason"], defers=0)
                        if not job.get("takes"):  # a queue goes on failing until an item is finished
                            js["defer_since"] = None
                        waiting.pop(issue or "goal", None)
                        if not issue:
                            js["next_try"] = None
                        if before != "failed":
                            self.failing.append(f"❌ `{name}` started failing: {m['reason']}")
                    elif issue:
                        waiting[issue] = nxt
                    elif job.get("takes"):
                        pass  # its items hold their own times
                    elif job.get("every"):
                        js["next_try"] = nxt
                        waiting.pop("goal", None)  # one wait, not an older one that is due now
                    else:
                        waiting["goal"] = nxt  # a goal run started by hand retries on the tick too
                else:
                    waiting.pop(issue or "goal", None)
                    js.update(defers=0, defer_since=None)  # whatever else happened, no limit stopped it
                    if not issue:
                        js["next_try"] = None
                if issue and issue in waiting and m.get("_since"):
                    js.setdefault("asked", {})[issue] = m["_since"]
                elif issue:
                    (js.get("asked") or {}).pop(issue, None)
                self.ticket_record(js, m, issue, t)

        dep = self.deploy or {}
        for name, job in self.sp["jobs"].items():  # a deploy fails after its run was recorded ok: the next run says so
            js = st["jobs"].get(name) or {}
            if specmod.github_pages(job) and name not in per_job and dep.get("state") in ("failure", "error") \
                    and js.get("last_status") == "ok" and str(dep.get("time")) > (js.get("last_end") or ""):
                reason = f"the Pages deploy after run {js.get('run')} failed (deployment {dep.get('id')}); run the job again"
                self.failing.append(f"❌ `{name}` started failing: {reason}")
                js.update(last_status="failed", reason=reason)
        for name in self.after_jobs():
            st["jobs"].setdefault(name, {}).setdefault("waiting", {})["goal"] = state.iso(t)
        if self.checkup is not None:
            st["jobs"]["doctor"] = {"kind": "doctor", "last_end": state.iso(t), "last_status": "ok"}
            for name, need in self.checkup["missing"].items():
                st["jobs"].setdefault(name, {})["missing"] = need
        for name, ran in per_job.items():  # a run past the secret check had them all
            ms = [m for _, m in ran]
            lacking = next((m.get("missing") for m in ms if m["status"] == "needs-setup" and m.get("missing")), None)
            if lacking or any(m["status"] != "needs-setup" for m in ms):
                there = [] if lacking else st["jobs"][name].get("missing") or []
                st["jobs"][name]["missing"] = lacking or []
                for js in st["jobs"].values():  # what this job lacked before and has now, no other job lacks either
                    if js.get("missing") and there:
                        js["missing"] = [x for x in js["missing"] if x not in there]

    def ticket_record(self, js, m, issue, t) -> None:
        """Tickets filed (due now), landed (done) or to rebuild on the fleet's new branch (due now, or failed for good
        after LAND_TRIES). Only numbers and a state: the ticket's text lives in its issue (I10)."""
        tk, waiting = js.get("tickets") or {}, js.setdefault("waiting", {})
        if m.get("opened") and m["status"] == "ok":
            js["tickets"], parent = tk, int(m["issue"])
            js.setdefault("fleets", {})[str(parent)] = m["gen"]
            for n in m.get("replaced") or []:
                tk.pop(str(n), None)
                waiting.pop(str(n), None)
            for n in m["opened"]:
                tk[str(n)] = {"p": parent, "s": "open", "f": 0, "g": m["gen"]}
                waiting[str(n)] = state.iso(t)
        if issue in tk and m.get("landed"):
            tk[issue]["s"] = "done"
        if issue in tk and m.get("retry"):
            tk[issue]["f"] = tk[issue].get("f", 0) + 1
            if tk[issue]["f"] < LAND_TRIES:
                waiting[issue] = state.iso(t)
            else:
                m["retry"] = False  # nothing more to start
                m["reason"] = f"it conflicted with the tickets before it {LAND_TRIES} times; fix it by hand on the branch"
        for n in sorted(tk, key=int)[:-200] if tk else ():  # the newest 200 are plenty to tell a ticket from a plain issue
            del tk[n]

    def items(self, st, job, leg, m, t) -> None:
        q = st["queues"].setdefault(job["takes"], {})
        res = m.get("items", {})
        since = state.parse((st["jobs"].get(job["name"]) or {}).get("defer_since"))
        later = timedelta(days=1) if since and t - since > DEFER_LIMIT else state.backoff(1)  # failing: one red run a day
        for i in leg.get("items") or []:
            it = q.get(i)
            if it is None:
                continue
            if m["status"] in ("deferred", "needs-setup") or i in res.get("wait", []):
                it["t"] = state.iso(t + later)  # a limit or a missing key: try later, no attempt charged
                if it["s"] == "dead":  # a run by hand took it up again: the ticks go on with it
                    it["s"] = "failed"
            elif m["status"] == "ok" and i in res.get("ok", []):
                q[i] = {"s": "done", "a": it.get("a", 0) + 1, "d": it.get("d", {})}
            elif i in res.get("permanent", []):
                q[i] = {"s": "dead", "a": it.get("a", 0) + 1, "d": it.get("d", {}), "e": "permanent"}
            else:
                a = it.get("a", 0) + 1
                err = str(res.get("failed", {}).get(i) or m.get("reason") or "failed")[:200]
                if err == "permanent":  # the word apply keeps for items the script gave up on
                    err = "failed: permanent"
                if a >= job["attempts"]:
                    q[i] = {"s": "dead", "a": a, "d": it.get("d", {}), "e": err}
                    self.notes.append(f"{job['name']}: item {i} is dead after {a} attempts")
                else:
                    q[i] = {"s": "failed", "a": a, "d": it.get("d", {}), "e": err, "t": state.iso(t + state.backoff(a))}

    # ---- people ------------------------------------------------------------------------------------------------
    def tell(self) -> None:
        labels = {LABEL} | {j["issue"] for j in self.sp["jobs"].values() if j.get("issue")}
        for lb in sorted(labels):
            self.say(self.gh.ensure_label, lb)
        for leg, m in self.metas:
            if m.get("issue") and self.sp["jobs"][leg["job"]]["kind"] == "agent":
                if m["status"] == "deferred" and self.event == "schedule" and (self.before.get(leg["job"]) or {}).get("defers"):
                    continue  # said once when it first waited; retries stay quiet
                self.say(self.gh.comment, m["issue"], issue_comment(m, self.run_url))

    @staticmethod
    def say(write, *args) -> None:
        """One write that only tells people something. If GitHub refuses it (Issues may be switched off), the run says so
        and goes on: the state is recorded, and the follow-ups and the site must not wait for it."""
        try:
            write(*args)
        except Exception as e:
            print(f"::warning title=Pivotal::GitHub refused a follow-up (are Issues on?): {oneline(e, 200)}")

    def after_jobs(self) -> list[str]:
        """Jobs whose `after` job finished ok in this run (an agent job with `after` has a goal: spec)."""
        ok_jobs = {leg["job"] for leg, m in self.metas if m["status"] == "ok"}
        return sorted(j["name"] for j in self.sp["jobs"].values() if ok_jobs & set(j["after"]))

    def chain(self) -> None:
        """Starts one run for all follow-ups: they are due in the state (record), and queue items are in their queues,
        so whichever run comes next, this one or the hourly tick, picks them all up."""
        queued = any(m["status"] == "ok" and m.get("emitted") and self.sp["jobs"][leg["job"]].get("emits")
                     for leg, m in self.metas)
        tickets = any(m.get("opened") or m.get("retry") for _leg, m in self.metas)
        if self.after_jobs() or queued or tickets:
            self.gh.dispatch(self.workflow, self.branch, {"job": "tick"})

    def store_check(self) -> None:
        """A leg whose store changes were not published fails, so nothing it did is recorded as done (I5)."""
        for _leg, m in self.metas:
            if m["status"] == "ok" and storemod.has_changes(m.get("store")):
                if self.store_status != "ok" or not self.store_seq.isdigit():
                    m.update(status="failed", reason="its store changes were not saved to Kaggle (see the store job)")

    def drop_store_artifacts(self) -> None:
        """Deletes this run's store-* artifacts once the store job is done with them: store files are private, and a
        public repo's artifacts can be downloaded by anyone signed in for as long as they are kept (one day at most)."""
        if not any(self.sp["jobs"].get(leg["job"], {}).get("store") == "write" for leg in self.legs):
            return
        try:
            for a in self.gh.run_artifacts(self.run_id):
                if str(a.get("name", "")).startswith("store-"):
                    self.gh.delete_artifact(a["id"])
        except Exception as e:  # they expire after a day anyway
            print(f"could not delete the store artifacts: {e}"[:200])

    def go(self) -> list[dict]:
        self.load()
        self.store_check()
        self.drop_store_artifacts()
        current = state.read(self.remote, self.token)
        self.before = json.loads(json.dumps(current["jobs"]))
        try:
            self.commit_main()
        except Exception as e:  # recorded below as a failed leg, never lost
            for _leg, m in self.metas:
                if m["status"] == "ok" and m["kind"] == "script" and (m.get("files") or m.get("deleted")):
                    m.update(status="failed", reason=f"could not commit: {e}"[:200])
        self.script_prs()
        self.agent_prs(current["jobs"])
        if any(specmod.github_pages(j) for j in self.sp["jobs"].values()):
            try:
                self.deploy = self.gh.last_deploy()
            except Exception as e:  # a convenience: the next run reads it again
                print(f"could not read the last Pages deployment: {e}"[:200])
        st = state.transact(self.remote, self.token, self.record, self.sp["jobs"])
        self.news = self.failing + self.news + [n for n in self.notes if " is dead after " in n][:10]
        self.tell()
        self.say(self.post_inbox, st)
        notify(self.webhook, notify_message(self.news, self.repo_name, self.run_url))
        self.pages_leg = next((leg["id"] for leg, m in self.metas if m["status"] == "ok" and m.get("pages")), "")
        if self.pause != "1":
            self.say(self.chain)
        return [m for _, m in self.metas]


def count_merge(js: dict) -> None:
    """Counts a merge made in this apply, so a later leg of the same run sees it against per_day."""
    js.setdefault("merges", []).append(state.iso(state.now()))


def pr_news(number: int, job: str, merged: bool) -> str:
    """The run-news line for a pull request a run opened."""
    if merged:
        return f"✅ #{number} from `{job}` merged on its own (its auto-merge rules held)"
    return f"👀 #{number} from `{job}` waits for your review"


def may_merge(job, m, changes, lines, js, pause) -> tuple[bool, str]:
    """Every condition below holds, or no merge (I8). The reason names the first that failed. Which models build and review is
    the owner's choice: the reviewer is a fresh session that sees only the task, the diff and the test result."""
    auto = job.get("auto")
    if not auto:
        return False, "auto-merge is off for this job"
    if pause == "1":
        return False, "PIVOTAL_PAUSE is 1"
    for c in changes:
        p = c["path"]
        if specmod.protected(p):
            return False, f"{p} is protected"
        if not any(specmod.match(g, p) for g in auto["paths"]):
            return False, f"{p} is outside auto.paths"
        if not p.lower().endswith(specmod.TEXT_EXT):
            return False, f"{p} is not a text file a verify command ignores"
        if c["mode"] != "100644":  # 000000 is a deletion: a person sees every file that goes
            return False, f"{p} has mode {c['mode']}"
        if c.get("binary"):
            return False, f"git cannot count the lines of {p}"
        if auto.get("add_only") and c.get("cut", 1):
            return False, f"it changes or removes a line of {p}, and auto.add_only lets only new lines merge"
    if len(changes) > auto["max_files"] or lines > auto["max_lines"]:
        return False, f"{len(changes)} files, {lines} lines is over the limit"
    if m.get("verify") != "pass" or m.get("verdict") != "READY":
        return False, "verify and review did not both pass"
    if m.get("review_cut"):
        return False, "the reviewer saw only part of the change or the task"
    t = state.now()
    if (state.parse(js.get("decoy")) or t - timedelta(days=8)) > t - timedelta(days=7):
        return False, "a decoy credential was used by this job in the last 7 days"
    recent = [x for x in js.get("merges", []) if (state.parse(x) or t) > t - timedelta(days=1)]
    if len(recent) >= auto["per_day"]:
        return False, f"already {len(recent)} auto-merges today"
    return True, "all auto-merge conditions hold"


def notify_message(news: list[str], repo_name: str, run_url: str) -> str | None:
    """One short message with what newly needs a person: the inbox's new items, nothing when there are none."""
    if not news:
        return None
    text = f"Pivotal, {repo_name}\n" + "\n".join(news[:20]) + f"\n{run_url}"
    # no pings or Slack controls from text a job produced
    return text.replace("@", "@\u200b").replace("<", "‹").replace(">", "›")[:1900]


def notify_payload(text: str) -> dict:
    """Slack reads text, Discord reads content; Discord is told to ping no one."""
    return {"text": text, "content": text, "allowed_mentions": {"parse": []}}


def notify_request(url: str, text: str) -> tuple[bytes, dict]:
    """The body and headers for the webhook. ntfy (ntfy.sh, or a server named ntfy.*) takes the message as plain text
    with a Title header, at most 4,096 bytes before it becomes an attachment (docs.ntfy.sh/publish, read 2026-12-13);
    Slack, Discord and Slack-compatible chats take JSON."""
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or "").lower()
    if host == "ntfy.sh" or host.startswith("ntfy."):
        return text.encode()[:4096].decode(errors="ignore").encode(), {"title": "Pivotal", "user-agent": "pivotal"}
    return json.dumps(notify_payload(text)).encode(), {"content-type": "application/json", "user-agent": "pivotal"}


def notify(url: str, text: str | None) -> None:
    if not text or not url.startswith("https://"):
        return
    import urllib.request
    try:
        data, headers = notify_request(url, text)
        req = urllib.request.Request(url, data=data, method="POST", headers=headers)
        urllib.request.urlopen(req, timeout=20).close()
    except Exception as e:  # a malformed address too: the issue and the run record still say it all
        print(f"notification not sent: {type(e).__name__}")


def oneline(text, most: int) -> str:
    """Text as one printable line of at most `most` characters."""
    return " ".join("".join(c for c in str(text or "") if c.isprintable()).split())[:most]


def quiet(text: str) -> str:
    """Model text for an issue or pull request: an @name pings no one, and "closes #12" closes nothing."""
    return text.replace("@", "@\u200b").replace("#", "#\u200b")


def plain_subject(title) -> str:
    """A commit subject for another project: no @name, no issue number and no link, each of which would show there."""
    text = oneline(re.sub(r"[@#]|\S+://\S+", "", str(title or "")), 72)
    return text or "Proposed fix"


def details(summary: str, text: str) -> list[str]:
    return ["", f"<details><summary>{summary}</summary>", "", quiet(text), "", "</details>"]


def ticket_body(job, parent: int, head: str, k: int, n: int, goal: str, plan: str, run_url: str) -> str:
    lines = [f"Ticket {k} of {n} for #{parent}, cut from the plan the reviewer approved ([run]({run_url})). Pivotal "
             f"builds it on the branch `{head}` with its own verify and review, and closes this issue when it lands "
             f"there. To build it again, comment `/pivotal {job['name']}`.", "", "## Goal", "", quiet(goal)]
    return "\n".join(lines + (details("The whole plan", plan) if plan else []) + ["", FOOTER])


def fleet_body(job, parent: int, tickets: dict[int, str], run_url: str) -> str:
    lines = [f"Made by the `{job['name']}` job for #{parent} in {len(tickets)} tickets. Each was built, verified "
             f"(`{job['verify']}`, no network, no secrets) and reviewed on its own, then landed here one at a time "
             f"([latest run]({run_url})).", ""]
    lines += [f"- [{'x' if s == 'done' else ' '}] #{n}" for n, s in sorted(tickets.items())]
    lines += ["", "Auto-merge is off for tickets: read the whole change before you merge.", "", CHECKS, "", FOOTER]
    return "\n".join(lines)


def pr_title(job, leg, m, changes=()) -> str:
    """The job and what it was asked: the issue's title (cleaned, cut short) and number; for a goal, the one file it
    changed, or the goal file."""
    if leg.get("issue"):
        task = oneline(m.get("title"), 80)
        return f"{job['name']}: {task or 'issue'} (#{leg['issue']})"
    return f"{job['name']}: {oneline(changes[0]['path'], 80) if len(changes) == 1 else job.get('goal') or 'goal'}"


def pr_body(job, m, leg, run_url) -> str:
    lines = [f"Made by the `{job['name']}` job" + (f" for #{leg['issue']}" if leg.get("issue") else "") + f" ([run]({run_url})).",
             "", f"- Builder: `{job['agent']}` with `{m.get('model', '')}`",
             f"- Reviewer ({job.get('reviewer', 'omniroute')}, a fresh session): `{m.get('review', '')}`: "
             f"**{m.get('verdict', '')}**",
             f"- Verify (`{job['verify']}`, no network, no secrets): **{m.get('verify', '')}**", f"- Rounds: {m.get('rounds')}"]
    if up := m.get("upstream"):
        lines[1:1] = ["", f"**A preview of a fix for {up['repo']}. Do not merge it here.** Read it, run the project's own tests, "
                      f"then [open the pull request there]({up['url']}) and say in it that AI helped. Keep this branch until "
                      "the project has decided."]
    if m.get("review_cut"):
        lines.append("- The change or the task was too long for the reviewer, which saw only the first part: read it all")
    if leg.get("outsider"):
        lines += ["", f"The task is issue text by @{leg['outsider']}, who cannot write to this repo; a writer started "
                  "it with /pivotal. Auto-merge is off for this pull request. Read the change before you merge."]
    if m.get("evidence"):
        lines.append(f"- Verify left {m['evidence']} screenshots: `evidence/` in the run's `out-{leg['id']}` artifact "
                     f"([download]({run_url}#artifacts))")
    if m.get("findings"):
        lines += ["", "Reviewer notes:"] + [f"- {quiet(f)}" for f in m["findings"][:10]]
    if m.get("plan"):
        lines += details("The plan the reviewer approved before the build", m["plan"])
    if m.get("summary"):
        lines += ["", "Agent's last words:", "", "> " + quiet(m["summary"][:1500].replace("\n", " "))]
    lines += ["", CHECKS, "", FOOTER]
    return "\n".join(lines)


def issue_comment(m, run_url) -> str:
    s = m["status"]
    if s == "ok" and m.get("opened"):
        refs = ", ".join(f"#{n}" for n in m["opened"])
        head = state.fleet_branch(m["job"], m["issue"], m["gen"])
        return "\n".join([f"The plan is approved and cut into {len(m['opened'])} tickets: {refs}. They build side by side "
                          f"and land one at a time on the branch `{head}`; its pull request opens when the first lands. "
                          f"[Run]({run_url})"] + details("The plan", m.get("plan") or ""))
    if s == "ok" and m.get("landed"):
        where = f"in #{m['pr']}" if m.get("pr") else f"but GitHub refused to open its pull request: [open it]({m.get('compare')})"
        return f"Landed on `{state.fleet_branch(m['job'], m['parent'], m['gen'])}`, {where}. [Run]({run_url})"
    if s == "ok" and (up := m.get("upstream")):
        where = f"in #{m['pr']}. Do not merge it here" if m.get("pr") else f"[here]({m.get('compare')})"
        return (f"The fix is ready to read {where}. When you are happy with it, "
                f"[open it on {up['repo']}]({up['url']}). [Run]({run_url})")
    if s == "ok" and m.get("compare"):
        return f"The change is ready, but GitHub refused to open its pull request: [open it]({m['compare']}). [Run]({run_url})"
    if s == "ok":
        merged = " and merged it (auto-merge conditions held)." if m.get("merged") else "."
        note = m.get("merge_note") or ""
        if m.get("merged") or not note or note.startswith("auto-merge is off"):
            return f"Opened #{m.get('pr')}{merged} [Run]({run_url})"
        return f"Opened #{m.get('pr')}. It waits for your review: {quiet(note)}. [Run]({run_url})"
    if s == "deferred":
        why = quiet(m.get("reason") or "a provider limit was reached")
        return f"It waits: {why}. Pivotal retries on its own, so no new comment is needed. [Run]({run_url})"
    if s == "needs-setup":
        return f"Setup needed: {quiet(m.get('reason') or '')}. [Run]({run_url})"
    if s == "skipped":
        return f"Skipped: {quiet(m.get('reason') or '')}."
    return f"Failed: {quiet(m.get('reason') or '')}. [Run]({run_url})"


def inbox(sp: dict, jobs: dict, settings: dict, prs: list[int] | None, repo: str, runs_url: str,
          queues: dict | None = None) -> str:
    """The inbox issue's body: what to set up, what is failing, what waits on you, and what is healthy."""
    miss = {name: (jobs.get(name) or {}).get("missing") for name in sp["jobs"]}
    failing, healthy, other, later = [], [], [], []
    for name in sp["jobs"]:
        js = jobs.get(name) or {}
        run = f" ([run]({runs_url}/{js['run']}))" if str(js.get("run") or "").isdigit() else ""
        s = js.get("last_status")
        if s == "failed":
            failing.append(f"- `{name}`: {quiet(js.get('reason') or 'failed')}{run}")
        elif s == "ok":
            healthy.append(f"- `{name}`: ok at {js.get('last_end') or '?'}{run}")
        elif s == "skipped":
            why = js.get("reason") or ""
            what = "nothing to do" if why.startswith("nothing to change") else f"skipped ({quiet(why)})"
            healthy.append(f"- `{name}`: {what} at {js.get('last_end') or '?'}{run}")
        elif s == "deferred":
            later.append(f"- `{name}`: {quiet(js.get('reason') or 'a provider limit was reached')}{run}")
        elif s == "needs-setup" and not miss.get(name):
            failing.append(f"- `{name}`: {quiet(js.get('reason') or 'needs setup')}{run}")
        elif not miss.get(name):
            other.append(f"- `{name}`: {s or 'not run yet'}{run}")
        dead = [(i, it) for i, it in sorted(((queues or {}).get(sp["jobs"][name].get("takes")) or {}).items())
                if it.get("s") == "dead" and it.get("e") != "permanent"]
        if dead:
            some = "; ".join(f"`{oneline(i, 60)}` ({quiet(oneline(it.get('e') or 'failed', 120))})" for i, it in dead[:5])
            failing.append(f"- `{name}`: {len(dead)} item(s) used up their attempts: {some}{'; …' if len(dead) > 5 else ''}. "
                           f"Fix the cause, then run `{name}` by hand to try them again.")
    tickets = [f"- #{n}: ticket for #{t['p']}" for name in sp["jobs"]
               for n, t in ((jobs.get(name) or {}).get("tickets") or {}).items() if t.get("s") == "open"]
    waiting = [f"- #{n}" for n in (prs or [])[:30]] + tickets[:30]
    if prs is None:
        waiting.append("- (the open pull requests could not be read this run)")
    return "\n".join([
        "What Pivotal needs from you, rewritten on every run. A comment here means something new.", "",
        "### 🛠 Set up", *doctor.setup(sp, miss, settings, repo), "",
        "### ❌ Failing", *(failing or ["- Nothing."]), "",
        "### 👀 Waiting on you", *(waiting or ["- Nothing."]), "",
        *(["### ⏳ Trying again later, on its own", *later, ""] if later else []),
        "### ✅ Healthy", *(healthy or ["- Nothing yet."]), *other, "",
        "<sub>[⚡ Pivotal](https://github.com/0xctx/pivotal) · [🩹 When things go wrong]"
        "(https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)</sub>"])
