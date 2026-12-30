"""The pivotal-data branch: job state, queues, tickets, run records and summary.json, all fixed-schema JSON (I10).

Reads use `git show` on a fetched ref. Writes go through `transact`: fetch the branch, apply a pure change to the fresh
state, commit, push; a rejected push starts again from the new tip, so concurrent runs merge instead of overwriting.
"""

import base64
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BRANCH = "pivotal-data"
ITEM_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._:-]{0,99}")
DATA_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
STATUSES = ("ok", "failed", "deferred", "needs-setup", "skipped")
KEEP_RUNS = 200


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def git_env(token: str | None) -> dict:
    """An environment that authenticates git over https with the token, without putting it in argv or a file."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
    if token:
        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraheader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {auth}"})
    return env


def git(cwd, *args, token=None, check=True, input_bytes=None) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=", *args], cwd=cwd,
                       capture_output=True, env=git_env(token), input=input_bytes)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r


def changes_of(git, base: str) -> tuple[list[dict], int]:
    """What `git diff --cached base` shows: each changed path with its new mode and the lines it cut, and the lines
    changed in all.
    git(*args) runs git where the index is and returns its stdout."""
    raw = git("diff", "--cached", "--raw", "-z", "--no-renames", base).split(b"\0")
    num = git("diff", "--cached", "--numstat", "-z", "--no-renames", base).split(b"\0")
    changes = [{"path": raw[i + 1].decode(), "mode": raw[i].decode().split()[1]} for i in range(0, len(raw) - 1, 2)]
    counts = {parts[2].decode(): parts[:2] for e in num if len(parts := e.split(b"\t")) == 3}
    for c in changes:
        cut = counts.get(c["path"], [b"-", b"-"])[1]  # "-" for a binary file: every line may be gone
        c["cut"], c["binary"] = (int(cut), False) if cut.isdigit() else (1, True)
    lines = sum(int(x) for both in counts.values() for x in both if x.isdigit())
    return changes, lines


def empty() -> dict:
    return {"jobs": {}, "queues": {}, "runs": [], "store": {"seq": 0}}


def read(remote: str, token: str | None) -> dict:
    """The current state, or the empty state when the branch does not exist yet. A file that exists but does not parse
    raises: a broken state is never treated as empty (I5)."""
    with tempfile.TemporaryDirectory() as d:
        git(d, "init", "-q")
        r = git(d, "fetch", "-q", "--depth=1", remote, f"refs/heads/{BRANCH}", token=token, check=False)
        if r.returncode != 0:
            if b"couldn't find remote ref" in r.stderr:
                return empty()
            raise RuntimeError("could not fetch the data branch: " + r.stderr.decode(errors="replace")[-200:])
        return load_tree(Path(d), "FETCH_HEAD")


def load_tree(repo: Path, ref: str) -> dict:
    def show(path):
        r = git(repo, "show", f"{ref}:{path}", check=False)
        return json.loads(r.stdout) if r.returncode == 0 else None
    st = empty()
    st["jobs"] = show("jobs.json") or {}
    names = git(repo, "ls-tree", "--name-only", f"{ref}:queues", check=False).stdout.decode().split()
    for n in names:
        if n.endswith(".json"):
            st["queues"][n[:-5]] = show(f"queues/{n}") or {}
    st["runs"] = show("runs.json") or []
    st["store"] = show("store.json") or {"seq": 0}
    validate(st)
    return st


def validate(st: dict) -> None:
    if not isinstance(st["jobs"], dict) or not isinstance(st["queues"], dict) or not isinstance(st["runs"], list):
        raise ValueError("data branch state has the wrong shape")
    seq = st["store"].get("seq") if isinstance(st.get("store"), dict) else None
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise ValueError("the data branch's store.json has the wrong shape")
    for js in st["jobs"].values():
        if not isinstance(js, dict) or not all(isinstance(js.get(k, {}), dict) for k in ("tickets", "fleets", "asked")) \
                or not all(isinstance(x, str) for x in js.get("missing", [])):
            raise ValueError("a job's state has the wrong shape")
        if not all(number(k) and isinstance(v, dict) and count(v.get("p"), 1) and v["p"] != int(k)
                   and v.get("s") in ("open", "done") and count(v.get("f"), 0) and count(v.get("g"), 1)
                   for k, v in js.get("tickets", {}).items()):
            raise ValueError("a job's tickets have the wrong shape")
        if not all(number(k) and count(v, 1) for k, v in js.get("fleets", {}).items()) or not all(
                number(k) and parse(v) for k, v in js.get("asked", {}).items()):
            raise ValueError("a job's fleets or issue times have the wrong shape")
    for q in st["queues"].values():
        if not isinstance(q, dict):
            raise ValueError("a queue file has the wrong shape")
        for k, item in q.items():
            if not ITEM_ID.fullmatch(k) or not isinstance(item, dict) or item.get("s") not in (
                    "pending", "done", "failed", "dead"):
                raise ValueError("a queue item has the wrong shape")


def summary(st: dict, spec_jobs: dict | None = None) -> dict:
    """What the dashboard reads: each job's state and queue counts, and the latest runs."""
    jobs = {}
    for name, js in st["jobs"].items():
        if name == "doctor" or (spec_jobs is not None and name not in spec_jobs):  # doctor reports in the inbox
            continue
        jobs[name] = {k: js.get(k) for k in ("last_start", "last_end", "last_status", "reason", "next_try", "every",
                                              "kind", "waiting")}
    for qname, q in st["queues"].items():
        counts = {}
        for item in q.values():
            kind = "given up" if item["s"] == "dead" and item.get("e") == "permanent" else item["s"]
            counts[kind] = counts.get(kind, 0) + 1
        for name, js in jobs.items():
            if spec_jobs and spec_jobs.get(name, {}).get("takes") == qname:
                js["queue"] = counts
    return {"schema": 1, "updated": iso(now()), "jobs": jobs, "runs": st["runs"][-50:]}


def write_tree(root: Path, st: dict, spec_jobs: dict | None) -> None:
    (root / "queues").mkdir(exist_ok=True)
    (root / "jobs.json").write_text(json.dumps(st["jobs"], indent=1, sort_keys=True) + "\n")
    for q, items in st["queues"].items():
        (root / "queues" / f"{q}.json").write_text(json.dumps(items, indent=1, sort_keys=True) + "\n")
    (root / "store.json").write_text(json.dumps(st.get("store") or {"seq": 0}) + "\n")
    (root / "runs.json").write_text(json.dumps(st["runs"][-KEEP_RUNS:], indent=0) + "\n")
    (root / "summary.json").write_text(json.dumps(summary(st, spec_jobs), indent=1, sort_keys=True) + "\n")
    (root / "README.md").write_text("Pivotal state. Written only by the apply job; do not edit by hand.\n")


def transact(remote: str, token: str, change, spec_jobs: dict | None = None, tries: int = 6) -> dict:
    """Applies change(state) to the latest branch tip and pushes; retries from the new tip on a rejected push."""
    for _ in range(tries):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git(root, "init", "-q", "-b", BRANCH)
            git(root, "config", "user.name", "github-actions[bot]")
            git(root, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
            r = git(root, "fetch", "-q", "--depth=1", remote, f"refs/heads/{BRANCH}", token=token, check=False)
            if r.returncode == 0:
                git(root, "reset", "-q", "--hard", "FETCH_HEAD")
                st = load_tree(root, "HEAD")
            elif b"couldn't find remote ref" in r.stderr:
                st = empty()
            else:
                raise RuntimeError("could not fetch the data branch")
            change(st)
            validate(st)
            write_tree(root, st, spec_jobs)
            git(root, "add", "-A")
            if git(root, "diff", "--cached", "--quiet", check=False).returncode == 0:
                return st
            git(root, "commit", "-q", "-m", "pivotal: record runs")
            if git(root, "push", "-q", remote, f"HEAD:refs/heads/{BRANCH}", token=token, check=False).returncode == 0:
                return st
    raise RuntimeError("could not push the data branch after several tries")


def number(k) -> bool:
    """An issue number as a state key: ASCII digits only ("²".isdigit() is true too)."""
    return isinstance(k, str) and k.isascii() and k.isdigit()


def count(v, least: int) -> bool:
    return type(v) is int and v >= least


def work_branch(job: str, issue: int) -> str:
    """The branch of an agent job's pull request for an issue. A job name holds no "_", so no job's branch is
    another's (a job named fix-12 would have met the fix job's issue 12)."""
    return f"pivotal/{job}_{int(issue)}"


def fleet_branch(job: str, issue: int, gen: int) -> str:
    """The branch an issue's tickets land on: one per plan, so planning again never touches what landed before."""
    return f"pivotal/{job}_{int(issue)}_plan{int(gen)}"


def backoff(defers: int) -> timedelta:
    """30 minutes, doubling, at most 6 hours."""
    return timedelta(minutes=min(30 * 2 ** max(defers - 1, 0), 360))


def every_delta(every: str) -> timedelta:
    n, unit = int(every[:-1]), every[-1]
    return {"h": timedelta(hours=n), "d": timedelta(days=n)}[unit]


def clean_data(d) -> dict:
    """An emitted item's data: at most 10 short string fields, or nothing."""
    if not isinstance(d, dict):
        return {}
    out = {}
    for k, v in list(d.items())[:10]:
        if isinstance(k, str) and DATA_KEY.fullmatch(k) and isinstance(v, (str, int, float)) and not isinstance(v, bool):
            s = str(v)
            out[k] = "".join(c for c in s if c.isprintable())[:300]
    return out
