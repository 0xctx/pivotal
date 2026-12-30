"""Runs one leg on the runner host (engine code only): prepares boxes, runs them, collects checked outputs into out/.

The host never runs repo code or model output itself: scripts, agents and verify run in boxes; git on the host uses
its own index, no hooks and no repo config from the box. Everything in out/ is scanned for every secret the job
held before it is uploaded (I7). meta.json is the one record apply reads.
"""

import hashlib
import json
import os
import re
import secrets as rnd
import shutil
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

from pivotal import agent as agentmod
from pivotal import addons, box, cloudflare, endpoint, scan, state
from pivotal import plan as planmod
from pivotal import store as storemod
from pivotal import spec as specmod

ENGINE = Path(__file__).resolve().parent.parent  # mounted read-only at /engine: `python3 /engine/pivotal/cli.py check`
CACHES = Path(__file__).resolve().parent / "caches.gitignore"
# A free tier's tokens-per-minute cap refuses a long agent request with HTTP 413 (Groq: "Request too large ... Limit
# 8000, Requested 9249", a run on 2026-12-13). Every round would send the same, so the
# leg stops and says what to do.
TOO_LARGE = ("{who} model refused a request as larger than its provider allows (HTTP 413). Put a model with a bigger "
             "limit first in its list, such as cloudflare-ai/@cf/zai-org/glm-4.7-flash")
DECOY = ("decoy credential used (possible prompt injection): the agent sent or wrote a fake key it was given as bait. "
         "Read the task for hidden instructions")
MAX_PATCH = 5 * 1024 * 1024
MAX_EVIDENCE = 2 * 1024 * 1024  # each verify screenshot
MAX_FILE = 20 * 1024 * 1024
MAX_TOTAL = 300 * 1024 * 1024


def copy_regular(src: Path, dst: Path) -> None:
    """Copies regular files and folders only. A link a box made is never followed by the host, so it cannot turn a
    host file (say /proc/self/environ) into output."""
    dst.mkdir(parents=True, exist_ok=True)
    for entry in os.scandir(src):
        if entry.is_symlink():
            continue
        if entry.is_dir(follow_symlinks=False):
            copy_regular(Path(entry.path), dst / entry.name)
        elif entry.is_file(follow_symlinks=False):
            shutil.copyfile(entry.path, dst / entry.name, follow_symlinks=False)


def copy_tree(src: Path, dst: Path) -> None:
    """The working tree without .git, symlinks kept as links (never followed)."""
    shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns(".git"))


def hgit(repo: Path, work: Path, index: Path, *args, check=True, input_bytes=None) -> subprocess.CompletedProcess:
    """git against the checkout's own .git, with a work tree from a box and a private index. No hooks, no fsmonitor,
    and tool caches (CACHES) are ignored unless the repo tracks them."""
    env = state.git_env(None)
    env["GIT_INDEX_FILE"] = str(index)
    r = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=", "-c", "core.autocrlf=false",
                        "-c", f"core.excludesFile={CACHES}", f"--git-dir={repo / '.git'}", f"--work-tree={work}", *args],
                       capture_output=True, env=env, input=input_bytes)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {r.stderr.decode(errors='replace')[-300:]}")
    return r


def drop_git(work: Path) -> None:
    """Removes every .git a box left in its work tree. Host git reads the config of a nested repo the base names as a
    submodule, and a filter in that config is a command that would run here, beside the secrets."""
    for folder, dirs, files in os.walk(work):  # links are listed, never followed
        for name in [n for n in (*dirs, *files) if n.lower() == ".git"]:
            p = Path(folder) / name
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        dirs[:] = [n for n in dirs if n.lower() != ".git"]


WAIT_EXIT = 75  # a script's way to say "try again later": EX_TEMPFAIL in sysexits.h


def last_words(tail: str, secrets: dict[str, str]) -> str:
    """Why a box failed, from its output: the last line, where the error is, not the traceback above it."""
    if len(tail) >= box.TAIL:  # its start is cut, perhaps inside a secret that redact cannot know from half of it
        tail = tail.split(None, 1)[1] if len(tail.split(None, 1)) > 1 else ""
    rows = [" ".join(r.split()) for r in scan.redact(tail, secrets, 1 << 20, lines=True).splitlines() if r.strip()]
    if not rows:
        return "it printed nothing"
    return rows[-1] if len(rows[-1]) >= 12 or len(rows) == 1 else f"{rows[-2]} {rows[-1]}"


def patch_of(repo: Path, work: Path, tmp: Path, base: str = "HEAD") -> tuple[bytes, list[dict]]:
    """The binary patch from base to the work tree, and each changed path with its new mode."""
    drop_git(work)
    index = tmp / f"index-{time.time_ns()}"
    hgit(repo, work, index, "read-tree", base)
    hgit(repo, work, index, "add", "-A", ".")
    patch = hgit(repo, work, index, "diff", "--cached", "--binary", base).stdout
    changes, _lines = state.changes_of(lambda *a: hgit(repo, work, index, *a).stdout, base)
    index.unlink(missing_ok=True)
    return patch, changes


def fetch_agent(name: str, pins: dict, cache: Path) -> Path:
    """Downloads the pinned agent binary once and checks its sha256. Returns the folder mounted at /opt/agent."""
    pin = pins[name]
    folder = cache / f"{name}-{pin['version']}"
    binary = folder / name
    if binary.exists():
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    blob = folder / "download"
    with urllib.request.urlopen(pin["url"], timeout=300) as r, open(blob, "wb") as f:
        shutil.copyfileobj(r, f)
    if hashlib.sha256(blob.read_bytes()).hexdigest() != pin["sha256"]:
        blob.unlink()
        raise RuntimeError(f"{name} download does not match its pinned sha256")
    if pin.get("member"):
        with tarfile.open(blob) as tf:
            member = tf.getmember(pin["member"])
            with tf.extractfile(member) as src, open(binary, "wb") as dst:
                shutil.copyfileobj(src, dst)
    else:
        blob.rename(binary)
    binary.chmod(0o755)
    blob.unlink(missing_ok=True)
    return folder


def past_run(x) -> dict | None:
    """One run record from the data branch, kept only if every field is an enum, a number, an id or a time; its reason
    and any other words are dropped, so no model text reaches the next agent through /task/history.json (C4)."""
    def nat(v):
        return v is None or (isinstance(v, int) and not isinstance(v, bool) and v >= 0)
    checks = {"leg": lambda v: isinstance(v, str) and state.ITEM_ID.fullmatch(v),
              "job": lambda v: isinstance(v, str) and state.ITEM_ID.fullmatch(v),
              "status": lambda v: v in state.STATUSES, "run": lambda v: isinstance(v, str) and v.isdigit(),
              "start": lambda v: v is None or state.parse(v), "end": lambda v: v is None or state.parse(v),
              "issue": nat, "pr": nat, "rounds": nat, "merged": lambda v: v in (None, True, False),
              "verify": lambda v: v in (None, "pass", "fail"),
              "verdict": lambda v: v in (None, "READY", "NEEDS FIXES"),
              "model": lambda v: v is None or (isinstance(v, str) and re.fullmatch(r"[\w./@:-]{1,120}", v))}
    if not isinstance(x, dict) or not all(ok(x.get(k)) for k, ok in checks.items()):
        return None
    return {k: x.get(k) for k in checks}


def decoys() -> dict[str, str]:
    """Fake keys that look real, new each run: an OpenAI key in the agent's environment and a GitHub CLI token in its
    gh config. Nothing legitimate reads them, so any request, output or text holding one means an injection (R3)."""
    return {"OPENAI_API_KEY": "sk-proj-" + rnd.token_urlsafe(75), "GH_DECOY": "gho_" + rnd.token_hex(18)}


class Leg:
    def __init__(self, leg: dict, sp: dict, pins: dict, repo: Path, out: Path, tmp: Path, secrets: dict[str, str],
                 token: str, remote: str, repo_name: str):
        self.leg, self.sp, self.pins, self.repo, self.out, self.tmp = leg, sp, pins, repo, out, tmp
        self.job = sp["jobs"][leg["job"]]
        self.secrets = {k: v for k, v in secrets.items() if isinstance(v, str)}
        self.token, self.remote, self.repo_name = token, remote, repo_name
        self.tag = f"{os.getpid()}{int(time.time()) % 100000}"
        self.src, self.base = repo, "HEAD"  # what the rounds start from and diff against; a ticket's is its fleet branch
        # store changes: a one-day artifact of their own, never in the out-* one kept 7 days (out/stores/<leg>/store/)
        self.store_out = out.parent / "stores" / leg["id"]
        self.decoys = decoys() if self.job["kind"] == "agent" else {}  # an agent leg's honeytokens
        self.past: dict | None = None  # /task/history.json, read once (history)
        self.meta = {"leg": leg["id"], "job": self.job["name"], "kind": self.job["kind"], "status": "failed",
                     "reason": "", "start": state.iso(state.now()), "issue": leg.get("issue"), "items": {},
                     "files": [], "deleted": [], "emitted": 0, "pages": False, "patch": False}

    def discard(self, reason: str) -> None:
        """Fails the leg and removes every output it made, so apply has nothing of it to write."""
        for sub in ("files", "pages", "patch.diff", "items.jsonl", "evidence"):
            p = self.out / sub
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        shutil.rmtree(self.store_out, ignore_errors=True)
        self.meta.update(status="failed", reason=reason, files=[], deleted=[], pages=False, patch=False, emitted=0,
                         store=None, evidence=0)

    def finish(self) -> dict:
        self.meta["end"] = state.iso(state.now())
        held = {k: v for k, v in {**self.secrets, **self.decoys}.items() if v}
        outputs = {**scan.tree(self.out), **{f"/stores/{k}": v for k, v in scan.tree(self.store_out).items()}}
        outputs |= {f"{k}:pixels": (scan.png(v) or (b"", b""))[1] for k, v in outputs.items() if k.startswith("evidence/")}
        words = json.dumps([self.meta.get(k) for k in ("reason", "summary", "plan", "findings", "tickets")]).encode()
        if self.decoys and (scan.leaks({**outputs, "/meta": words}, self.decoys)
                            or any(x.get("d") for x in box.gate_log(self.tmp / "gatelog"))):
            self.discard(DECOY)
            self.meta.update(decoy=True, summary="", plan="", findings=[], tickets=None)
        elif found := scan.leaks(outputs, held):
            self.discard("secret-in-output: " + ", ".join(found))
        for key, most in (("reason", 200), ("summary", 2000)):
            if self.meta.get(key):
                self.meta[key] = scan.redact(self.meta[key], held, most)
        for i, why in ((self.meta.get("items") or {}).get("failed") or {}).items():
            self.meta["items"]["failed"][i] = scan.redact(str(why), held)
        if self.meta.get("plan"):
            self.meta["plan"] = scan.redact(self.meta["plan"], held, agentmod.MAX_PLAN, lines=True)
        for t in self.meta.get("tickets") or []:
            t.update(title=scan.redact(t["title"], held, 80), goal=scan.redact(t["goal"], held, 4000, lines=True))
        if self.meta.get("findings"):
            self.meta["findings"] = [scan.redact(f, held, 300) for f in self.meta["findings"]]
        (self.out / "meta.json").write_text(json.dumps(self.meta, indent=1))
        return self.meta

    @property
    def cache(self) -> Path:
        return Path(os.environ.get("PIVOTAL_AGENT_CACHE") or self.tmp.parent / "agent-cache")

    def pull_store(self) -> Path | None:
        """Downloads the store for a job that uses it; None (with the leg's status set) when it cannot."""
        if storemod.unnamed(self.sp):
            self.meta.update(status="needs-setup", reason=f"put your Kaggle username in pivotal.toml, in place of "
                             f"{self.sp['store']['kaggle'].split('/')[0]}")
            return None
        sdir = self.tmp / "store"
        floor = state.read(self.remote, self.token)["store"]["seq"]
        try:
            storemod.pull(self.sp["store"]["kaggle"], floor, sdir, self.pins, self.cache, self.secrets)
        except storemod.StoreStale as e:
            self.meta.update(status="deferred", reason=str(e)[:200])
            return None
        except storemod.StoreError as e:
            self.meta.update(status="failed", reason=str(e)[:200])
            return None
        self.store_before = storemod.digests(sdir)
        return sdir

    def models(self) -> tuple:
        """The router's lists, strategies and nodes: provider gpu when the repo's endpoint answers its check, else the
        lists without gpu/, so the next model serves. The run record says which."""
        combos, nodes = self.sp["router"]["combos"], []
        if self.sp.get("gpu") and endpoint.named(self.job, self.sp):
            node, self.meta["gpu"] = endpoint.node(self.sp, self.secrets)
            nodes, combos = ([node], combos) if node else ([], endpoint.without(combos))
        return combos, self.sp["router"]["strategies"], 120, nodes

    def deploy_files(self) -> list[tuple[str, str, str]]:
        """gpu-deploy's mounts: the engine's Modal app with its config, and the pinned modal CLI. No repo code runs."""
        g = self.tmp / "gpu"
        g.mkdir()
        shutil.copy(endpoint.ENGINE / "gpu" / "modal_app.py", g / "modal_app.py")
        (g / "gpu.json").write_text(json.dumps(endpoint.config(self.sp, self.pins, "modal")))
        return [(str(g), "/gpu", "ro"), (str(storemod.tools(self.pins, self.cache, "modal")), "/tools", "ro")]

    # ---- script legs -------------------------------------------------------------------------------------------
    def script(self) -> dict:
        job = self.job
        if lacking := missing_secrets(job, self.sp, self.secrets):
            self.meta.update(status="needs-setup", reason=specmod.add_secrets(lacking), missing=lacking)
            return self.finish()
        ws, inn, bout = self.tmp / "ws", self.tmp / "in", self.tmp / "boxout"
        if job.get("builtin"):  # an empty /work: `python3 -m` reads modules from it first, so no repo file may be there
            ws.mkdir()
        else:
            copy_tree(self.repo, ws)
        inn.mkdir()
        bout.mkdir()
        os.chmod(bout, 0o777)
        items = self.leg.get("items") or []
        if items:
            queue = state.read(self.remote, self.token)["queues"].get(job["takes"], {})
            with open(inn / "items.jsonl", "w") as f:
                for i in items:
                    f.write(json.dumps({"id": i, "data": queue.get(i, {}).get("d", {})}) + "\n")
        env = {n: self.secrets[n] for n in job["secrets"]}
        env.update({"PIVOTAL_JOB": job["name"], "PIVOTAL_ITEMS": "/in/items.jsonl", "PIVOTAL_OUT": "/out"})
        if re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", self.repo_name or ""):
            env["PIVOTAL_REPO"] = self.repo_name  # owner/name, for links back to the repo
        mounts = [(str(ws), "/work", "rw"), (str(inn), "/in", "ro"), (str(bout), "/out", "rw")]
        if job.get("builtin"):
            mounts += self.deploy_files()
            env["PYTHONPATH"] = "/tools"
        sdir = None
        if job.get("store"):
            sdir = self.pull_store()
            if sdir is None:  # a stale store waits without charging the items; any other failure charges them
                waiting = self.meta["status"] in ("deferred", "needs-setup")
                self.meta["items"] = {"wait": list(items)} if waiting else {"failed": {i: "no store" for i in items}}
                return self.finish()
            mounts.append((str(sdir), "/store", "rw" if job["store"] == "write" else "ro"))
            env["PIVOTAL_STORE"] = "/store"
        log = []
        if job["net"] == "models":
            env["PIVOTAL_GATE"] = "http://gate:8080"
            env["PIVOTAL_MODEL"] = job.get("model") or ""
            with box.Stack(self.tag, self.pins) as st:
                st.start_router({k: self.secrets.get(k, "") for k in specmod.router_env(self.sp)}, *self.models())
                routes, creds = box.model_routes(True, {}, [], models=specmod.gate_models(self.sp))
                st.start_gate(routes, creds, self.tmp / "gatelog")
                rc, tail = box.run_box(job["image"], ["sh", "-c", job["run"]], network=st.net_in, mounts=mounts,
                                       env=env, timeout_s=job["timeout"] * 60, name=f"pv-box-{self.tag}")
                log = box.gate_log(st.log_dir)
        else:
            rc, tail = box.run_box(job["image"], ["sh", "-c", job["run"]],
                                   network="none" if job["net"] == "none" else "bridge", mounts=mounts, env=env,
                                   timeout_s=job["timeout"] * 60, name=f"pv-box-{self.tag}")
        print(scan.redact(tail, self.secrets, 4000))
        if rc != 0:
            if box.limited(log):
                self.meta.update(status="deferred", reason="a provider limit was reached; it waits and retries")
            elif rc == WAIT_EXIT:
                self.meta.update(status="deferred", reason=last_words(tail, self.secrets))
            else:
                self.meta.update(status="failed", reason=f"exit {rc}: " + last_words(tail, self.secrets))
            self.meta["items"] = {"failed": {i: "the box failed" for i in items}}
            return self.finish()
        self.collect_files(ws)
        if sdir is not None and job["store"] == "write":
            self.meta["store"] = storemod.changes(self.store_before, sdir, self.store_out)
        if items:
            self.collect_results(bout, items)
            if len(self.meta["items"]["wait"]) == len(items):  # nothing got done: the inbox says so, in the script's words
                self.meta["reason"] = last_words(tail, self.secrets)
        if job.get("emits"):
            self.collect_emits(bout)
        if job.get("pages"):
            site = ws / job["pages"]
            if not (site / "index.html").is_file() or site.is_symlink():
                self.meta.update(status="failed", reason=f"{job['pages']}/index.html was not built")
                return self.finish()
            copy_regular(site, self.out / "pages")
            shutil.copyfile(ENGINE / "site" / "pivotal.css", self.out / "pages" / "pivotal.css")  # the shared look
            self.meta["pages"] = specmod.github_pages(job)
            if job.get("cloudflare"):
                held = {k: v for k, v in self.secrets.items() if v}
                if scan.leaks(scan.tree(self.out / "pages"), held):
                    return self.finish()  # finish() reports the secret and removes the site; nothing is deployed
                ok, where = cloudflare.deploy(job["cloudflare"], self.out / "pages", self.pins, self.cache, self.secrets,
                                              self.tag)
                if not ok:
                    self.meta.update(status="failed", reason=where)
                    return self.finish()
                self.meta["site"] = where
        self.meta["status"] = "ok"
        return self.finish()

    def collect_files(self, ws: Path) -> None:
        """Copies every regular file under the job's writes that differs from the checkout; records deletions."""
        files, deleted, total = [], [], 0
        dest = self.out / "files"

        writes = self.job["writes"]
        for p in sorted(ws.rglob("*")):
            rel = p.relative_to(ws).as_posix()
            if p.is_symlink() or not p.is_file() or specmod.refusal(rel, writes):
                continue
            orig = self.repo / rel
            data = p.read_bytes()
            if orig.is_file() and not orig.is_symlink() and orig.read_bytes() == data:
                continue
            if len(data) > MAX_FILE or total + len(data) > MAX_TOTAL:
                raise RuntimeError(f"{rel} makes the outputs too large")
            total += len(data)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel).write_bytes(data)
            files.append(rel)
        for p in sorted(self.repo.rglob("*")):
            rel = p.relative_to(self.repo).as_posix()
            if not p.is_file() or specmod.refusal(rel, writes):
                continue
            if not (ws / rel).exists() and not (ws / rel).is_symlink():
                deleted.append(rel)
        self.meta["files"], self.meta["deleted"] = files, deleted

    def collect_results(self, bout: Path, items: list[str]) -> None:
        ok, failed, perm, wait = [], {}, [], []
        seen = set()
        p = bout / "results.jsonl"
        lines = p.read_text(errors="replace").splitlines()[:5000] if p.is_file() and not p.is_symlink() else []
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            i = r.get("id") if isinstance(r, dict) else None
            if i not in items or i in seen:
                continue
            seen.add(i)
            if r.get("ok") is True:
                ok.append(i)
            elif r.get("permanent") is True:
                perm.append(i)
            elif r.get("wait") is True:
                wait.append(i)
            else:
                failed[i] = str(r.get("error") or "failed")[:200]
        for i in items:
            if i not in seen:
                failed[i] = "the script wrote no result for this item"
        self.meta["items"] = {"ok": ok, "failed": failed, "permanent": perm, "wait": wait}

    def collect_emits(self, bout: Path) -> None:
        p = bout / "items.jsonl"
        if not p.is_file() or p.is_symlink():
            return
        good = []
        for line in p.read_text(errors="replace").splitlines()[:2000]:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and isinstance(r.get("id"), str) and state.ITEM_ID.fullmatch(r["id"]):
                good.append({"id": r["id"], "data": state.clean_data(r.get("data"))})
        with open(self.out / "items.jsonl", "w") as f:
            for g in good:
                f.write(json.dumps(g) + "\n")
        self.meta["emitted"] = len(good)

    # ---- agent legs --------------------------------------------------------------------------------------------
    def edited(self, gh) -> bool:
        """True (and the leg stops) when the issue changed after the /pivotal comment that started it."""
        from pivotal.gh import GHError
        if not self.leg.get("since"):
            return False
        try:
            edited = gh.edited_after(self.leg["issue"], self.leg["since"])
        except GHError as e:
            self.meta.update(status="failed", reason=f"could not check when the issue was edited: {e}"[:200])
            return True
        if edited:
            self.meta.update(status="skipped", reason="the issue changed after the /pivotal comment. Read it "
                             "again, and comment /pivotal to run it on the new text")
        return bool(edited)

    def goal(self) -> str | None:
        job = self.job
        if self.leg.get("issue"):
            from pivotal.gh import GH
            gh = GH(self.token, self.repo_name)
            it = gh.issue(self.leg["issue"])
            if it.get("state") != "open":
                self.meta.update(status="skipped", reason="the issue is closed")
                return None
            if self.edited(gh):
                return None
            theirs = ""
            if job.get("upstream"):
                if not (up := gh.upstream()):
                    self.meta.update(status="failed", reason="upstream = true works only in a fork of the project to fix")
                    return None
                theirs = (f"This repo is a fork of {up['repo']}, and the change is meant for that project. Read its CONTRIBUTING "
                          "and any AI policy first and follow them. If they refuse AI-assisted changes, change nothing and "
                          "say so. Otherwise make the smallest change that fixes the issue, in the project's own style.\n\n")
            author = (it.get("user") or {}).get("login") or "unknown"
            self.meta["title"] = str(it.get("title") or "")[:200]  # for the pull request title, cleaned there
            self.leg = {**planmod.picked(job, it), **self.leg}  # a retry has only the number: read its choice again
            model = self.leg.get("model") or job["model"]
            return (f"{theirs}Issue #{it['number']} by @{author} (built with the model {model}): "
                    f"{agentmod.plain(it.get('title') or '')}\n\n{agentmod.visible(it)}")
        p = self.repo / job["goal"]
        if not p.is_file() or p.is_symlink():
            raise RuntimeError(f"goal file {job['goal']} is missing")
        return p.read_text(errors="replace")

    def agent(self) -> dict:
        job = self.job
        model = self.leg.get("model") or job["model"]
        self.meta.update(model=model, review=job["review"], reviewer=job["reviewer"], rounds=0)
        router_keys = {k: self.secrets.get(k, "") for k in specmod.router_env(self.sp)}
        claude = {k: self.secrets.get(k, "") for k in CLAUDE_SECRETS}
        if lacking := missing_secrets(job, self.sp, self.secrets):
            self.meta.update(status="needs-setup", reason=specmod.add_secrets(lacking), missing=lacking)
            return self.finish()
        goal = self.goal()
        if goal is None:
            return self.finish()
        model = self.meta["model"] = self.leg.get("model") or job["model"]
        binfolder = fetch_agent(job["agent"], self.pins, self.cache)
        self.reviewer_bin = fetch_agent("claude", self.pins, self.cache) if job["reviewer"] == "claude" else None
        try:
            self.skill_dirs = addons.skills(job["skills"], self.repo, self.cache)
            self.servers, self.extra_mounts = addons.mcp(job["mcp"], self.pins, self.cache)
        except addons.AddonError as e:
            self.meta.update(status="failed", reason=str(e)[:200])
            return self.finish()
        self.store_env, self.store_mounts = {}, []
        if job.get("store"):
            sdir = self.pull_store()
            if sdir is None:
                return self.finish()
            self.store_mounts = [(str(sdir), "/store", "ro")]
            self.store_env = {"PIVOTAL_STORE": "/store"}
        if self.leg.get("parent"):
            self.fleet_base()
        self.meta["base"] = state.git(self.repo, "rev-parse", self.base).stdout.decode().strip()
        mcp_creds = {s: self.secrets.get(s, "") for m in job["mcp"] for _, s in specmod.mcp_headers(m).values()}
        with box.Stack(self.tag, self.pins) as st:
            if uses_router(job):
                st.start_router(router_keys, *self.models())
            routes, creds = box.model_routes(uses_router(job), claude if uses_claude(job) else {}, job["mcp"],
                                             models=specmod.gate_models(self.sp, extra=model), mcp_creds=mcp_creds,
                                             claude_models=claude_models(job, model))
            st.start_gate(routes, {**creds, "PIVOTAL_DECOYS": ",".join(self.decoys.values())}, self.tmp / "gatelog")
            problems = st.probe({k: v for k, v in self.secrets.items() if v})
            if problems:
                self.meta.update(status="failed", reason="isolation check failed: " + "; ".join(problems))
                return self.finish()
            plan = ""
            if self.job.get("plan") and not self.leg.get("parent"):  # a ticket was planned with its fleet
                plan = self.planned(st, goal, model, binfolder)
                if plan is None:
                    return self.finish()
            self.rounds(st, goal, model, binfolder, plan)
        return self.finish()

    def fleet_base(self) -> None:
        """A ticket builds on its fleet's branch, where the tickets before it landed: fetched, and checked out at
        tmp/base (tracked files only) for the rounds and verify to start from and the patch to diff against."""
        head = state.fleet_branch(self.job["name"], self.leg["parent"], self.leg["gen"])
        if state.git(self.repo, "fetch", "-q", "--depth=1", self.remote, f"refs/heads/{head}", token=self.token,
                     check=False).returncode != 0:
            raise RuntimeError(f"the branch {head} is gone. Comment /pivotal on #{self.leg['parent']} to plan anew")
        self.base = state.git(self.repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip()
        self.src = self.tmp / "base"
        self.src.mkdir()
        hgit(self.repo, self.src, self.tmp / "base-index", "read-tree", self.base)
        hgit(self.repo, self.src, self.tmp / "base-index", "checkout-index", "-a", "-f")

    def stopped(self, log: list[dict]) -> bool:
        """Whether the agent's last model call ends the rounds: a provider limit (the leg waits and retries), or a
        request too large for the provider (the leg fails now with the fix)."""
        if box.limited(log):
            self.meta.update(status="deferred", reason="a provider limit was reached; it waits and retries")
        elif box.last_status(log) == 413:
            self.meta.update(status="failed", reason=TOO_LARGE.format(who="The builder's"))
        else:
            return False
        return True

    def keep_evidence(self, src: Path) -> None:
        """Up to 5 PNGs of at most 2 MB each that verify left in /evidence, rebuilt by scan.png as
        out/evidence/evidence-N.png; finish() scans their pixels for secrets and apply checks them again (C6)."""
        n = 0
        for p in sorted(src.glob("*.png")) if src.is_dir() else []:
            if n < 5 and not p.is_symlink() and p.is_file() and p.stat().st_size <= MAX_EVIDENCE \
                    and (clean := scan.png(p.read_bytes())):
                n += 1
                (self.out / "evidence").mkdir(exist_ok=True)
                (self.out / "evidence" / f"evidence-{n}.png").write_bytes(clean[0])
        self.meta["evidence"] = n

    def history(self) -> dict:
        """What /task/history.json holds: the repo's last 30 commit subjects, this job's last 20 runs and the other
        jobs' last 40 (past_run)."""
        log = state.git(self.repo, "log", "-30", "--format=%s", check=False).stdout.decode(errors="replace")
        try:
            runs = state.read(self.remote, self.token)["runs"]
        except (RuntimeError, ValueError, OSError):
            runs = []
        known = [r for r in map(past_run, runs) if r]
        mine = [r for r in known if r["job"] == self.job["name"]]
        return {"commits": [s[:200] for s in log.splitlines()], "runs": mine[-20:],
                "other_jobs": [r for r in known if r not in mine][-40:]}

    def agent_box(self, st: box.Stack, model: str, binfolder: Path, rdir: Path, mounts: list, kind: str, r: int):
        """One agent session in its box: the agent's own folders, then the mounts given. Returns its exit code and
        output tail, or None when its last model call ends the rounds (see stopped)."""
        adir = rdir / "agent"
        cmd = agentmod.prepare(self.job["agent"], model, adir, self.skill_dirs, self.servers)
        if self.past is None:
            self.past = self.history()
        (rdir / "task" / "history.json").write_text(json.dumps(self.past, indent=1))
        (adir / "gh").mkdir(exist_ok=True)  # the decoy GitHub token, where the gh CLI looks (GH_CONFIG_DIR)
        (adir / "gh" / "hosts.yml").write_text(f"github.com:\n    oauth_token: {self.decoys['GH_DECOY']}\n"
                                               "    user: pivotal-bot\n    git_protocol: https\n")
        mark = len(box.gate_log(st.log_dir))
        rc, tail = box.run_box(self.job["image"], cmd, network=st.net_in,
                               env={**agentmod.env(self.job["agent"], model), **self.store_env, "GH_CONFIG_DIR": "/agent/gh",
                                    "OPENAI_API_KEY": self.decoys["OPENAI_API_KEY"]},
                               mounts=[(str(adir), "/agent", "rw"), (str(rdir / "task"), "/task", "ro"),
                                       (str(binfolder), "/opt/agent", "ro"), *mounts, *self.extra_mounts,
                                       *self.store_mounts],
                               timeout_s=self.job["timeout"] * 60, name=f"pv-{kind}-{self.tag}-{r}")
        why = ""
        if self.job["agent"] == "claude":
            why, text = agentmod.claude_stream(adir / "stream.jsonl", self.servers)
            tail = (tail + "\n" + text).strip()
        print(f"--- {kind} round {r}: agent exit {rc}")
        print(scan.redact(tail, {**self.secrets, **self.decoys}, 3000))
        log = box.gate_log(st.log_dir)[mark:]
        self.last_call = box.last_status(log)
        if any(x.get("d") for x in log):
            self.meta.update(status="failed", reason=DECOY)  # finish() discards what the leg made
            return None
        if why:
            self.meta.update(status="failed", reason=why)
            return None
        return None if self.stopped(log) else (rc, tail)

    def judge(self, st: box.Stack, rdir: Path, system: str, data: str) -> tuple[str, list[str]] | None:
        """The reviewer's verdict on data under the rules in system, from Claude Code or a model through the gate;
        None when the reviewer's provider ends the leg (a limit: it waits; a request too large: it fails)."""
        try:
            if self.job["reviewer"] == "claude":
                return self.claude_review(st, rdir, system + "\n\n" + data + "\n")
            return agentmod.ask(st.host_port, self.job["review"], system, data)
        except agentmod.ReviewDeferred:
            self.meta.update(status="deferred", reason="the reviewer's provider limit was reached; it retries")
        except agentmod.TooLarge:
            self.meta.update(status="failed", reason=TOO_LARGE.format(who="The reviewer's"))
        return None

    def planned(self, st: box.Stack, goal: str, model: str, binfolder: Path) -> str | None:
        """Plan rounds: the agent reads a read-only copy and writes /out/plan.md (and, for a tickets job, maybe
        /out/tickets.json); the reviewer approves it or says what to fix. Returns the approved plan to build from, or
        None when the leg ends here: tickets to file (ok), a provider limit (deferred), or no plan approved (failed)."""
        job, findings, last = self.job, [], ""
        most = (job.get("tickets") or 0) if self.leg.get("issue") else 0  # tickets need an issue to belong to
        for r in range(1, job["rounds"] + 1):
            self.meta["plan_rounds"] = r
            rdir = self.tmp / f"plan{r}"
            ws, pout = rdir / "ws", rdir / "out"
            copy_tree(self.src, ws)
            (rdir / "task").mkdir(parents=True)
            pout.mkdir()
            (rdir / "task" / "prompt.md").write_text(
                agentmod.plan_prompt(goal, job["writes"], job["verify"], most, findings, last))
            if self.agent_box(st, model, binfolder, rdir, [(str(ws), "/work", "ro"), (str(pout), "/out", "rw")],
                              "plan", r) is None:
                return None
            plan, tickets, bad = agentmod.read_plan(pout, most)
            if bad:
                findings, last = bad, plan
                continue
            if (judged := self.judge(st, rdir, agentmod.PLAN_REVIEW_SYSTEM,
                                     agentmod.plan_review_data(goal, plan, tickets, job["writes"]))) is None:
                return None
            verdict, found = judged
            if verdict == "READY":
                self.meta["plan"] = plan
                if tickets:
                    self.meta.update(status="ok", tickets=tickets, verdict=verdict, findings=found)
                    return None
                return plan
            findings, last = found, plan
        self.meta.update(status="failed", findings=findings,
                         reason=f"no plan approved after {job['rounds']} rounds: " + "; ".join(findings)[:150])
        return None

    def claude_review(self, st: box.Stack, rdir: Path, text: str) -> tuple[str, list[str]]:
        """Runs Claude Code as the reviewer in its own box: it reads /task/review.md (text: the rules, then the data),
        may use no tool but Read, and reaches only the gate, which adds the Claude credential. Its answer is parsed
        on the host, failing closed."""
        task, cfg, out = rdir / "review-task", rdir / "review-agent", rdir / "review-out"
        for d in (task, cfg, out):
            d.mkdir(parents=True)
        (task / "review.md").write_text(text)
        mark = len(box.gate_log(st.log_dir))
        rc, tail = box.run_box(self.job["image"], agentmod.claude_review_command(self.job["review"]),
                               network=st.net_in, env=agentmod.env("claude", self.job["review"]),
                               mounts=[(str(task), "/task", "ro"), (str(cfg), "/agent", "rw"), (str(out), "/out", "rw"),
                                       (str(self.reviewer_bin), "/opt/agent", "ro")],
                               timeout_s=600, name=f"pv-review-{self.tag}-{rdir.name}")
        log = box.gate_log(st.log_dir)[mark:]
        if box.limited(log):
            raise agentmod.ReviewDeferred("claude")
        if box.last_status(log) == 413:
            raise agentmod.TooLarge("claude")
        result = out / "review.json"
        if rc != 0 or not result.is_file() or result.is_symlink():
            print(scan.redact(tail, self.secrets, 1500))
            return "NEEDS FIXES", [f"the Claude reviewer did not finish (exit {rc})"]
        return agentmod.claude_verdict(result.read_text(errors="replace")[:200000])

    def rounds(self, st: box.Stack, goal: str, model: str, binfolder: Path, plan: str = "") -> None:
        job = self.job
        findings: list[str] = []
        told = goal + (f"\n\nThe approved plan:\n{plan}" if plan else "")  # what the reviewer checks the diff against
        last = self.src  # each round after the first starts from the last attempt, so the agent fixes, not redoes
        for r in range(1, job["rounds"] + 1):
            self.meta["rounds"] = r
            rdir = self.tmp / f"round{r}"
            ws = rdir / "ws"
            copy_tree(last, ws)
            last = ws
            (rdir / "task").mkdir(parents=True)
            (rdir / "task" / "prompt.md").write_text(agentmod.prompt(goal, job["writes"], job["verify"], findings, plan))
            if (ran := self.agent_box(st, model, binfolder, rdir, [(str(ws), "/work", "rw"), (str(ENGINE), "/engine", "ro")],
                                      "agent", r)) is None:
                return
            rc, tail = ran
            patch, changes = patch_of(self.repo, ws, self.tmp, self.base)
            if not changes:
                if rc == 0 and r == 1 and not self.leg.get("issue"):  # a standing goal can be done; an asked task cannot
                    call = getattr(self, "last_call", None)
                    if call is None or not 200 <= call < 300:  # done only if the model answered: not a bad key or outage
                        self.meta.update(status="failed", reason="the agent changed nothing and its last model call "
                                         f"got {call or 'no answer'}: check the model key and the model name")
                    else:
                        self.meta.update(status="skipped",
                                         reason="nothing to change: the agent finished and changed no file")
                    return
                why = f": {last_words(tail, self.secrets)}"[:120] if rc == 0 and tail.strip() else ""  # its own reason
                findings = [f"the agent made no change (exit {rc}){why}"]
                continue
            bad = specmod.change_problems(changes, job["writes"])
            if len(patch) > MAX_PATCH:
                bad.append("the change is larger than 5 MB")
            if bad:
                findings = bad
                continue
            if (vtail := self.verified(patch, rdir, r, findings)) is None:
                continue
            diff = patch.decode(errors="replace")
            self.meta["review_cut"] = len(told) > agentmod.MAX_TASK or len(diff) > agentmod.MAX_DIFF
            data = agentmod.review_data(told, diff, vtail, job["writes"])
            if (judged := self.judge(st, rdir, agentmod.REVIEW_SYSTEM, data)) is None:
                return
            verdict, found = judged
            self.meta.update(verdict=verdict, findings=found)
            if verdict == "READY":
                self.keep_evidence(rdir / "evidence")
                (self.out / "patch.diff").write_bytes(patch)
                self.meta.update(status="ok", patch=True, summary=" ".join(tail.split()[-120:]))
                return
            findings = found
        self.meta.update(status="failed", reason=f"not accepted after {job['rounds']} rounds: " + "; ".join(findings)[:150],
                         findings=findings)

    def verified(self, patch: bytes, rdir: Path, r: int, findings: list[str]) -> str | None:
        """verify on a clean copy with the patch: its output tail, or None (findings then say why) when it fails."""
        job = self.job
        vws = rdir / "verify"
        copy_tree(self.src, vws)
        ap = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=vws, input=patch, capture_output=True)
        if ap.returncode != 0:
            findings[:] = ["the change could not be applied to a clean copy"]
            return None
        (rdir / "evidence").mkdir()
        os.chmod(rdir / "evidence", 0o777)  # the box's user writes its screenshots here
        vrc, vtail = box.run_box(job["image"], ["sh", "-c", job["verify"]], network="none", mounts=[
            (str(vws), "/work", "rw"), (str(ENGINE), "/engine", "ro"), (str(rdir / "evidence"), "/evidence", "rw"),
            *self.store_mounts], env={**self.store_env, "PIVOTAL_EVIDENCE": "/evidence"},
            timeout_s=job["timeout"] * 60, name=f"pv-verify-{self.tag}-{r}")
        vtail = scan.redact(vtail, self.secrets, 3000)
        self.meta["verify"] = "pass" if vrc == 0 else "fail"
        if vrc != 0:
            findings[:] = [f"verify failed (exit {vrc}): {vtail[-1500:]}"]
            return None
        return vtail

CLAUDE_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")


def script_secrets(job: dict) -> list[str]:
    """Every secret a script job needs: the ones its box gets, and Cloudflare's, which only the deploy box gets."""
    return [*job["secrets"], *(cloudflare.SECRETS if job.get("cloudflare") else [])]


def uses_router(job: dict) -> bool:
    return job["agent"] == "omp" or job["reviewer"] == "omniroute"


def uses_claude(job: dict) -> bool:
    return job["agent"] == "claude" or job["reviewer"] == "claude"


def claude_models(job: dict, model: str) -> list[str]:
    """The Claude models this run may call: its builder, its reviewer, or both."""
    return sorted({m for who, m in ((job["agent"], model), (job["reviewer"], job["review"])) if who == "claude"})


def router_lacking(sp: dict, secrets: dict, names: list[str] | None = None) -> list[str]:
    """What the model router still needs before each named list (every list by default) has a model it can use: the key
    that serves them all when there is one, else a key per list, and whatever a provider reads besides its key."""
    combos, wants, halves = sp["router"]["combos"], [], []
    if names is None and not combos:  # a script with net = "models" that names no model: any key the router is given
        keys = sp["router"]["keys"]
        return [] if any(secrets.get(k) for k in keys) else [" or ".join(keys)]
    for name in names if names is not None else list(combos):
        models = combos.get(name, [name] if name else [])
        if any(m.startswith("gpu/") for m in models):
            continue  # the repo's own endpoint: endpoint.lacking names its secrets
        keys = list(dict.fromkeys(k for m in models if (k := specmod.key_for(m))))
        half = [[c for c in specmod.COMPANIONS.get(k, ()) if not secrets.get(c)] for k in keys if secrets.get(k)]
        if any(not n for n in half):
            continue
        if half:
            halves += half[0]
        else:
            wants.append(keys or ["a provider/model for the reviewer"])
    if common := [k for k in wants[0] if all(k in w for w in wants)] if wants else []:
        wants = [common]
    return list(dict.fromkeys([*halves, *(" or ".join(w) for w in wants)]))


def missing_secrets(job: dict, sp: dict, secrets: dict) -> list[str]:
    """The secrets a job still lacks, by name: a script's own and its models', an agent's builder, reviewer and MCP
    servers, and the store's Kaggle key. The run and the doctor both ask this; values are only tested."""
    if job["kind"] == "agent":
        built = [job["model"], *job.get("choose", [])] if job["agent"] == "omp" else []
        lacking = router_lacking(sp, secrets, built + ([job["review"]] if job["reviewer"] == "omniroute" else []))
        if uses_claude(job) and not any(secrets.get(k) for k in CLAUDE_SECRETS):
            lacking.append(" or ".join(CLAUDE_SECRETS))
        lacking += [s for m in job["mcp"] for _, s in specmod.mcp_headers(m).values() if not secrets.get(s)]
    else:
        lacking = [n for n in script_secrets(job) if not secrets.get(n)]
        if job["net"] == "models":
            lacking += router_lacking(sp, secrets, [job["model"]] if job.get("model") else None)
    if job.get("store") and not storemod.creds(secrets):
        lacking.append("KAGGLE_API_TOKEN (or KAGGLE_USERNAME and KAGGLE_KEY), for the store")
    if sp.get("gpu") and endpoint.named(job, sp):  # every host [gpu] lists needs its secrets, like a script's own
        lacking += endpoint.lacking(sp, secrets)
    return lacking


def run(leg: dict, sp: dict, pins: dict, repo: Path, out: Path, tmp: Path, secrets: dict, token: str, remote: str,
        repo_name: str) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    lg = Leg(leg, sp, pins, repo, out, tmp, secrets, token, remote, repo_name)
    try:
        return lg.script() if lg.job["kind"] == "script" else lg.agent()
    except Exception as e:  # any engine or docker error fails the leg closed, with a short reason
        lg.discard(f"{type(e).__name__}: {e}")
        return lg.finish()
