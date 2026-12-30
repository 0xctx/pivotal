"""Decides what this workflow run does: the legs (job, items, issue) from the event, the spec and the state.

Pure apart from the permission lookup it is given. Untrusted text never enters a leg: a leg holds a job name, item
ids that match state.ITEM_ID, an issue number (for a ticket, also its parent's and its plan's), a comment time and
a model id checked against spec.MODEL.
"""

import re

from pivotal import spec as specmod
from pivotal import state as statemod

INBOX = "🧭 Pivotal inbox"  # doctor.TITLE; doctor imports run, so it is not imported here

MAX_LEGS = 20
WRITERS = ("admin", "maintain", "write")
TOLERANCE_MIN = 10  # the hourly tick drifts; a job due in the next 10 minutes runs now
LATE_H = 2  # a job due this many hours before its run started is named in the run summary


TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?")

def engine_drift(caller: str) -> str:
    """Why the installed workflow's engine lines disagree, or "" when they agree. The uses: line picks the workflow
    and engine_ref the engine code it checks out; a bump that edits one runs one engine's workflow with another's code.
    A local call (uses: ./...) runs this repo's own engine and is not checked."""
    uses = re.search(r"^\s*uses:\s*(\S+)/\.github/workflows/engine\.yml(?:@(\S+))?\s*(?:#.*)?$", caller, re.M)
    if uses and uses.group(1) == ".":
        return ""
    ref = re.search(r"""^\s*engine_ref:\s*["']?([^\s"']+)["']?\s*(?:#.*)?$""", caller, re.M)
    sha, want = uses.group(2) if uses else None, ref.group(1) if ref else None
    if sha and sha == want:
        return ""
    return (f"the workflow's uses: line names engine {sha or '(none)'} but engine_ref is {want or '(none)'}: set "
            f"engine_ref to {sha} in .github/workflows/, so the workflow and the engine code are one version")


def picked(job: dict, issue: dict) -> dict:
    """The model an issue asks for in its "### Model" field (what a GitHub issue form writes), when the job lets
    issues choose and the answer is exactly one of its choices. Anything else is ignored: the job's model is used."""
    choices = job.get("choose") or []
    m = re.search(r"^###\s*Model\s*\n+\s*([a-z][a-z0-9-]{0,39})\s*$", issue.get("body") or "", re.M)
    return {"model": m.group(1)} if m and m.group(1) in choices else {}


def push_touches(payload: dict, globs: list[str]) -> bool:
    """Whether a push to the default branch changed a path matching one of the globs. payload["files"] lists them
    (GH.pushed). A push whose list is unknown or may be incomplete (forced, creating the branch, or no commits) counts as
    touching everything. Pushes by the workflow token never start a run."""
    repo = payload.get("repository") or {}
    if payload.get("ref") != f"refs/heads/{repo.get('default_branch') or ''}" or payload.get("deleted"):
        return False
    files = payload.get("files")
    created = payload.get("created") or set(str(payload.get("before") or "x")) == {"0"}
    if payload.get("forced") or created or not payload.get("commits") or files is None:
        return True
    return any(specmod.match(g, f) for g in globs for f in files)


def push_legs(jobs: dict, payload: dict) -> list[dict]:
    """Jobs whose `changes` paths a push to the default branch touched."""
    return [{"job": j["name"]} for j in jobs.values() if j.get("changes") and push_touches(payload, j["changes"])]


def writer(login, permission) -> bool:
    if not login:
        return False
    try:
        return permission(login) in WRITERS
    except Exception:  # an API error starts nothing (I6)
        return False


def due_every(job: dict, js: dict, t, by_hand: bool = False) -> bool:
    if not job.get("every"):
        return False
    nt = statemod.parse(js.get("next_try"))
    if nt:  # it met a provider limit: it runs again when that wait ends, not an interval later
        return nt <= t
    last = statemod.parse(js.get("last_start"))
    gap = statemod.every_delta(job["every"])
    if js.get("last_status") == "needs-setup":  # it did no work: a weekly job tries again the day after, not a week on
        gap = min(gap, statemod.timedelta(days=0 if by_hand else 1))
    gap -= statemod.timedelta(minutes=TOLERANCE_MIN)
    return last is None or t - last >= gap


def due_items(queue: dict, t, by_hand=False) -> list[str]:
    """The items to work on: those that waited longest first, then those with fewer attempts. A run by hand skips the waits and
    starts with the dead items, except those the script called permanent."""
    out = []
    for item_id, it in sorted(queue.items(), key=lambda kv: (kv[1].get("t") or "", kv[1].get("a", 0), kv[0])):
        dead = it["s"] == "dead" and by_hand and it.get("e") != "permanent"
        if it["s"] not in ("pending", "failed") and not dead:
            continue
        nt = statemod.parse(it.get("t"))
        if by_hand or nt is None or nt <= t:
            out.append(item_id)
    return sorted(out, key=lambda i: queue[i]["s"] != "dead")


def item_legs(job: dict, st: dict, t, by_hand=False) -> list[dict]:
    ids = due_items(st["queues"].get(job["takes"], {}), t, by_hand)
    cap = job["batch"] * job["parallel"]
    ids = ids[:cap]
    return [{"job": job["name"], "items": ids[i:i + job["batch"]]} for i in range(0, len(ids), job["batch"])]


def plan(sp: dict, st: dict, event: str, payload: dict, inputs: dict, permission,
         t=None) -> tuple[list[dict], list[str]]:
    """Returns (legs, notes). Notes say why something did not start; they are shown in the run summary. The setup
    check (a leg with job "doctor") joins a repo's first run, a push that changes pivotal.toml, and a run by hand. A
    repo's first run also builds a GitHub Pages site that has never been built, so a new repo has its page at once."""
    main, ref = (payload.get("repository") or {}).get("default_branch"), str(payload.get("ref") or "")
    if event == "workflow_dispatch" and main and ref and ref not in (main, f"refs/heads/{main}"):
        return [], [f"started on {ref.removeprefix('refs/heads/')}: Pivotal works on the default branch only. Run it again "
                    f"with the branch {main}"]
    if event == "workflow_dispatch" and (inputs or {}).get("job") == "tick":
        event, inputs = "schedule", {}  # a follow-up run or an outside timer: what is due, as on GitHub's own schedule
    legs, notes = _plan(sp, st, event, payload, inputs, permission, t)
    wanted = (inputs or {}).get("job") or ""
    first = "doctor" not in st["jobs"] and event in ("schedule", "workflow_dispatch", "push")
    if first and not wanted:
        known = {leg["job"] for leg in legs} | set(st["jobs"])
        legs += [{"job": n} for n, j in sp["jobs"].items() if specmod.github_pages(j) and n not in known]
        legs = _ids([{k: v for k, v in leg.items() if k != "id"} for leg in legs])
    spec_push = event == "push" and push_touches(payload, ["pivotal.toml"])
    if (event == "workflow_dispatch" and wanted == "doctor") or ((first or spec_push) and not wanted):
        legs = _ids([{"job": "doctor"}, *legs][:MAX_LEGS])
        notes = [n for n in notes if "doctor" not in n]
    return legs, notes


def deploy(pages: bool, enabled: bool | None, jobs: list[str] = ()) -> tuple[bool, str]:
    """Whether to deploy a site this run built, and the note when not: Pages answered that it is off (None: the
    setting could not be read, so the deploy is tried and its result is reported)."""
    if pages and enabled is False:
        again = f"run the job {jobs[0]} (Actions > pivotal > Run workflow)" if jobs else "run the workflow again"
        return False, ("the site is built but not published: GitHub Pages is off. Fix: Settings > Pages > Source: "
                       f"GitHub Actions, then {again}")
    return pages, ""


def _plan(sp: dict, st: dict, event: str, payload: dict, inputs: dict, permission,
          t=None) -> tuple[list[dict], list[str]]:
    t = t or statemod.now()
    jobs = sp["jobs"]
    legs, notes = [], []
    model = (inputs or {}).get("model") or ""
    if model and not specmod.MODEL.fullmatch(model):
        return [], ["the model input is not a model id"]

    def add(leg):
        job = jobs[leg["job"]]
        ticket = (st["jobs"].get(job["name"], {}).get("tickets") or {}).get(str(leg.get("issue")))
        if ticket:  # an issue Pivotal filed from an approved plan: it builds on its fleet's branch
            if ticket["s"] == "done":
                notes.append(f"{job['name']}: ticket #{leg['issue']} has landed already")
                return
            leg.update(parent=ticket["p"], gen=ticket["g"])
        if model and job["kind"] == "agent":
            if job["agent"] == "claude" and not specmod.CLAUDE_MODEL.fullmatch(model):
                notes.append(f"{job['name']}: Claude Code takes a Claude model name such as claude-sonnet-5-5, "
                             f"not {model!r}")
                return
            if job.get("cross") and (why := specmod.cross_problem(job, sp["router"]["combos"], model)):
                notes.append(f"{job['name']}: not built with {model}: {why} (cross = true)")
                return
            leg["model"] = model
        legs.append(leg)

    if event in ("issues", "issue_comment"):
        sender = payload.get("sender") or {}
        issue = payload.get("issue") or {}
        if not sender or sender.get("type") == "Bot":
            return [], ["started by a bot or no sender: nothing runs"]
        if "pull_request" in issue:
            return [], ["comments on pull requests start nothing"]
        if issue.get("title") == INBOX:  # it carries the label "pivotal", which an agent job may also use
            return [], ["the 🧭 Pivotal inbox is not a task: nothing runs"]
        labels = {lb.get("name") for lb in issue.get("labels", []) if isinstance(lb, dict)}
        if event == "issues":
            if payload.get("action") != "labeled":
                return [], []
            label = (payload.get("label") or {}).get("name")
            targets = [j for j in jobs.values() if j.get("issue") == label]
            if not targets:
                return [], []
            if not writer(sender.get("login"), permission):
                return [], ["the person who added the label cannot write to this repo: nothing runs"]
            if not writer((issue.get("user") or {}).get("login"), permission):
                return [], ["the issue author cannot write to this repo: nothing runs"]
        else:
            body = ((payload.get("comment") or {}).get("body") or "").strip()
            if not body.startswith("/pivotal"):
                return [], []
            words = body.split()
            name = words[1] if len(words) > 1 else ""
            targets = [j for j in jobs.values() if j.get("issue") and (j["name"] == name if name else j["issue"] in labels)]
            if not targets:
                return [], ["/pivotal: no agent job matches this issue (add its label, or name the job)"]
            if not writer(sender.get("login"), permission):
                return [], ["the commenter cannot write to this repo: nothing runs"]
            since = (payload.get("comment") or {}).get("created_at") or ""
            if not TIME.fullmatch(since):
                return [], ["the comment has no valid time: nothing runs"]
            for j in targets:
                add({"job": j["name"], "issue": int(issue["number"]), "since": since, **picked(j, issue)})
            return _ids(legs), notes
        for j in targets:
            add({"job": j["name"], "issue": int(issue["number"]), **picked(j, issue)})
        return _ids(legs), notes

    if event == "push":
        return _ids(push_legs(jobs, payload)[:MAX_LEGS]), notes

    wanted = (inputs or {}).get("job") or ""
    if event == "workflow_dispatch" and wanted:
        if wanted not in jobs:
            return [], [f"no job named {wanted!r}"]
        j = jobs[wanted]
        issue = str((inputs or {}).get("issue") or "").strip().removeprefix("#")
        if j.get("takes"):
            for leg in item_legs(j, st, t, by_hand=True):
                add(leg)
            if not legs:
                notes.append(f"{wanted}: its queue has nothing to do")
        elif j["kind"] == "agent" and issue.isdigit():
            add({"job": wanted, "issue": int(issue)})
        elif j["kind"] == "agent" and not j.get("goal"):
            notes.append(f"{wanted}: give an issue number to run it by hand")
        else:
            add({"job": wanted})
        return _ids(legs[:MAX_LEGS]), notes

    if event not in ("schedule", "workflow_dispatch"):
        return [], []
    for j in sorted(jobs.values(), key=lambda j: bool(j.get("takes"))):  # a long queue leaves room for the others
        js = st["jobs"].get(j["name"], {})
        if j.get("takes"):
            for leg in item_legs(j, st, t):
                add(leg)
        elif due_every(j, js, t, event == "workflow_dispatch"):
            add({"job": j["name"]})
            last = statemod.parse(js.get("last_start"))
            late = int((t - last - statemod.every_delta(j["every"])).total_seconds() // 3600) if last else 0
            if late >= LATE_H:
                notes.append(f"{j['name']} was due {late} h ago: GitHub started this scheduled run late "
                             "(docs/guide.md#schedule)")
        for num, when in sorted((js.get("waiting") or {}).items()):
            w = statemod.parse(when)
            if not (w and w <= t):
                continue
            if j["kind"] == "agent" and str(num).isdigit():
                asked = (js.get("asked") or {}).get(num)  # a /pivotal run that waited keeps its edit check
                add({"job": j["name"], "issue": int(num), **({"since": asked} if asked else {})})
            elif num == "goal" and not due_every(j, js, t, event == "workflow_dispatch"):
                add({"job": j["name"]})
    if len(legs) > MAX_LEGS:
        notes.append(f"{len(legs) - MAX_LEGS} legs wait for the next tick")
    return _ids(legs[:MAX_LEGS]), notes


def _ids(legs: list[dict]) -> list[dict]:
    seen = {}
    for leg in legs:
        base = leg["job"] + (f"-{leg['issue']}" if leg.get("issue") else "")
        seen[base] = seen.get(base, 0) + 1
        leg["id"] = f"{base}-{seen[base]}"
    return legs
