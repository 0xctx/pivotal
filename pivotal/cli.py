"""The one entry the workflow calls: `python3 -I <engine>/pivotal/cli.py plan|run|apply|site|check`."""

import json
import os
import subprocess
import sys
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ENGINE))

from pivotal import spec as specmod  # noqa: E402
from pivotal import state  # noqa: E402

PINS = json.loads((ENGINE / "data" / "pins.json").read_text())


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def output(**kv) -> None:
    path = env("GITHUB_OUTPUT")
    lines = "".join(f"{k}={v}\n" for k, v in kv.items())
    if path:
        with open(path, "a") as f:
            f.write(lines)
    else:
        print(lines, end="")


WORDS = {"deferred": "waiting"}  # a status as people read it, where the word differs


def summary(text: str) -> None:
    path = env("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")
    print(text)


def remote() -> str:
    return f"{env('GITHUB_SERVER_URL', 'https://github.com')}/{env('GITHUB_REPOSITORY')}.git"


def load_spec(repo: Path) -> dict:
    return specmod.load(repo / "pivotal.toml", PINS)


def head(repo: Path) -> str:
    """The commit this checkout is at: the plan names it, every other job checks it out, and apply compares with it."""
    return state.git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def cmd_plan(repo: Path) -> int:
    from pivotal import plan as planmod
    from pivotal.gh import GH
    sp = load_spec(repo)
    payload = json.loads(Path(env("GITHUB_EVENT_PATH")).read_text()) if env("GITHUB_EVENT_PATH") else {}
    token = env("GITHUB_TOKEN")
    st = state.read(remote(), token)
    client = GH(token, env("GITHUB_REPOSITORY"))
    inputs = {"job": env("INPUT_JOB"), "issue": env("INPUT_ISSUE"), "model": env("INPUT_MODEL")}
    caller = repo / ".github" / "workflows" / (env("GITHUB_WORKFLOW_REF").split("@")[0].rsplit("/", 1)[-1] or "pivotal.yml")
    drift = planmod.engine_drift(caller.read_text() if caller.is_file() else "")
    if env("PIVOTAL_PAUSE") == "1":
        legs, notes = [], ["PIVOTAL_PAUSE is 1: nothing runs"]
    elif drift:
        legs, notes = [], [drift]
    else:
        if env("GITHUB_EVENT_NAME") == "push":
            payload["files"] = client.pushed(payload)
        legs, notes = planmod.plan(sp, st, env("GITHUB_EVENT_NAME"), payload, inputs, client.permission)
    jobs = [sp["jobs"][leg["job"]] for leg in legs if leg["job"] in sp["jobs"]]  # the setup check is not a spec job
    sites = [leg["job"] for leg in legs if leg["job"] in sp["jobs"] and specmod.github_pages(sp["jobs"][leg["job"]])]
    pages = bool(sites)
    if pages:
        from pivotal import doctor
        pages, note = planmod.deploy(True, doctor.pages_enabled(client), sites)
        notes += [note] if note else []
    store = any(j.get("store") == "write" for j in jobs)
    from pivotal import endpoint
    gpu = bool(sp.get("gpu")) and any(endpoint.named(j, sp) for j in jobs)
    output(sha=head(repo), legs=json.dumps(legs, separators=(",", ":")), any="true" if legs else "false",
           pages="true" if pages else "false", store="true" if store else "false", gpu="true" if gpu else "false")
    summary("### Pivotal plan\n" + ("\n".join(f"- {leg['id']}" for leg in legs) or "- nothing is due"))
    for n in notes:
        summary(f"- note: {n}")
    return 1 if drift else 0  # nothing can run until the two engine lines agree: a red run says so


def more_secrets(raw: str) -> dict[str, str]:
    """The secrets a repo passes under names of its own: NAME=value lines. Raises ValueError on anything else."""
    out = {}
    for line in raw.splitlines():
        name, eq, value = line.strip().partition("=")
        if not line.strip():
            continue
        if not eq or not specmod.SECRET.fullmatch(name):
            raise ValueError("not NAME=value")
        out[name] = value
    return out


def mask(secrets: dict[str, str]) -> None:
    """Tells the runner to hide each value in the log: for MORE_SECRETS it knows the whole line, not the value in it."""
    for v in secrets.values():
        if v.strip():
            print("::add-mask::" + v.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A"), flush=True)


def cmd_run(repo: Path, out: Path, tmp: Path) -> int:
    from pivotal import run as runmod
    if "MORE_SECRETS" in os.environ:
        # Run again without the secrets in the environment: a process's starting environment stays readable at
        # /proc/self/environ after os.environ changes. The child reads them from stdin instead.
        named = {n: os.environ.pop(f"SECRET_{n}", "") for n in specmod.PASSED}
        try:
            secrets = {**more_secrets(os.environ.pop("MORE_SECRETS")), **{n: v for n, v in named.items() if v}}
        except ValueError:
            print("MORE_SECRETS in .github/workflows/pivotal.yml: write each line as NAME=${{ secrets.NAME }}. A secret of "
                  "several lines does not fit there: save it as one line, for example in base64")
            return 1
        secrets["github_token"] = os.environ.pop("GITHUB_TOKEN", "")  # this job's own, which can only read
        mask(secrets)
        child_env = {**os.environ, "PIVOTAL_SECRETS_STDIN": "1"}
        return subprocess.run([sys.executable, "-I", __file__, *sys.argv[1:]], env=child_env,
                              input=json.dumps(secrets).encode()).returncode
    leg = json.loads(env("LEG"))
    secrets = json.loads(sys.stdin.read() or "{}") if env("PIVOTAL_SECRETS_STDIN") == "1" else {}
    sp = load_spec(repo)
    secrets = {k: v for k, v in secrets.items() if isinstance(v, str)}
    if leg.get("job") == "doctor":
        from pivotal import doctor
        out.mkdir(parents=True, exist_ok=True)
        meta = {"leg": leg["id"], "job": "doctor", "kind": "doctor", "status": "ok", "missing": doctor.missing(sp, secrets)}
        (out / "meta.json").write_text(json.dumps(meta, indent=1))
        summary("### Setup check\n" + "\n".join(f"- {j}: {', '.join(v) or 'ready'}" for j, v in meta["missing"].items()))
        return 0
    if leg.get("job") not in sp["jobs"]:
        print("unknown job in leg")
        return 1
    token = secrets.get("github_token", "")
    meta = runmod.run(leg, sp, PINS, repo, out, tmp, secrets, token, remote(), env("GITHUB_REPOSITORY"))
    summary(f"### {meta['leg']}: {WORDS.get(meta['status'], meta['status'])}\n{meta.get('reason') or ''}"
            + (f"\nPublished to Cloudflare: {meta['site']}" if meta.get("site") else ""))
    return 0


def leg_folders(arts: Path, legs: list) -> None:
    """Puts each leg's files in arts/out-<leg id>/. download-artifact unpacks a lone matching artifact straight into
    arts/ (a live pivotal-starter run in 2026-12: "Starting download of artifact to: .../arts"), and one folder
    per artifact when there are several."""
    if not legs or not arts.is_dir():
        return
    lone = legs[0]["id"]
    if len(legs) > 1:  # several were planned and one left a result: its own meta.json says which
        try:
            lone = json.loads((arts / "meta.json").read_text())["leg"]
        except (OSError, ValueError, TypeError, KeyError):
            return
        if lone not in [leg["id"] for leg in legs]:
            return
    home = arts / f"out-{lone}"
    loose = [p for p in arts.iterdir() if p != home]
    if home.exists() or not loose:
        return
    home.mkdir()
    for p in loose:
        p.rename(home / p.name)


def cmd_gpu(repo: Path, work: Path) -> int:
    """The gpu job, before the legs: wakes the first [gpu] host it can within wait. It holds only the GPU secrets
    (engine.yml) and always exits 0: each leg checks the endpoint again and falls through on its own."""
    from pivotal import endpoint
    sp = load_spec(repo)
    secrets = {k: os.environ[k] for k in (*{n for h in specmod.GPU_HOSTS.values() for n in h}, "KAGGLE_USERNAME",
                                          "KAGGLE_KEY") if os.environ.get(k)}
    notes = endpoint.up(sp, secrets, lambda job: endpoint.kaggle_box(sp, PINS, secrets, work / "cache", work / "k", job))
    summary("### Your GPU endpoint\n" + "\n".join(f"- {n}" for n in notes))
    return 0


def cmd_store(repo: Path, arts: Path, work: Path, stores: Path) -> int:
    """Publishes the store changes of this run's ok writing legs as one new version. Always exits 0: the outcome is
    the status output (ok, none or failed), which apply reads; a crash leaves no status, which apply treats as failed.
    stores holds every store-<leg> artifact merged: one folder per leg (Leg.store_out), kept out of the out-* ones."""
    from pivotal import apply as applymod
    from pivotal import state
    from pivotal import store as storemod
    sp = load_spec(repo)
    legs = json.loads(env("LEGS") or "[]")
    leg_folders(arts, legs)
    found = []
    for leg in legs:
        job = sp["jobs"].get(leg.get("job"))
        if not job or job.get("store") != "write":
            continue
        folder = arts / f"out-{leg['id']}"
        try:
            m = json.loads((folder / "meta.json").read_text())
        except (OSError, ValueError):
            continue
        if not applymod.check_meta(m, leg, job) and m["status"] == "ok" and storemod.has_changes(m.get("store")):
            found.append((m["store"], stores / leg["id"]))
    if not found:
        output(status="none", seq="")
        return 0
    secrets = {k: os.environ.get(k, "") for k in storemod.KEYS}
    try:
        floor = state.read(remote(), env("GITHUB_TOKEN"))["store"]["seq"]
        seq, clash = storemod.publish(sp["store"]["kaggle"], floor, found, work, PINS, work / "cache", secrets)
    except (storemod.StoreError, RuntimeError, OSError) as e:
        output(status="failed", seq="")
        summary(f"### Store not saved\n{str(e)[:300]}")
        return 0
    output(status="ok", seq=str(seq))
    summary(f"### Store version {seq} published" + (f"\nChanged by two legs (the later won): {', '.join(clash[:20])}"
                                                    if clash else ""))
    return 0


def failed_legs(metas: list[dict]) -> str:
    """The legs that failed, for the workflow's last job, which turns the run red. A missing key or a provider limit is
    not a failure: the inbox says what to do, and the job waits."""
    return " ".join(m["leg"] for m in metas if m["status"] == "failed")


def cmd_apply(repo: Path, arts: Path) -> int:
    from pivotal import apply as applymod
    sp = load_spec(repo)
    legs = json.loads(env("LEGS") or "[]")
    leg_folders(arts, legs)
    payload = json.loads(Path(env("GITHUB_EVENT_PATH")).read_text()) if env("GITHUB_EVENT_PATH") else {}
    branch = (payload.get("repository") or {}).get("default_branch")
    if not branch:  # not every event payload names it; the API always does
        from pivotal.gh import GH
        branch = GH(env("GITHUB_TOKEN"), env("GITHUB_REPOSITORY")).call("GET", "/repos/{repo}")["default_branch"]
    event = env("GITHUB_EVENT_NAME")
    if event == "workflow_dispatch" and (payload.get("inputs") or {}).get("job") == "tick":
        event = "schedule"  # an outside timer or a follow-up: it retries as quietly as GitHub's own tick
    run_id = env("GITHUB_RUN_ID")
    run_url = f"{env('GITHUB_SERVER_URL', 'https://github.com')}/{env('GITHUB_REPOSITORY')}/actions/runs/{run_id}"
    workflow = env("GITHUB_WORKFLOW_REF").split("@")[0].rsplit("/", 1)[-1] or "pivotal.yml"
    ap = applymod.Apply(sp, legs, arts, env("GITHUB_TOKEN"), env("GITHUB_REPOSITORY"), remote(), branch, run_url,
                        run_id, workflow, env("PIVOTAL_PAUSE"), event=event,
                        store=(env("STORE_STATUS"), env("STORE_SEQ")), webhook=env("PIVOTAL_WEBHOOK"), base=head(repo))
    metas = ap.go()
    output(pages_leg=ap.pages_leg, failed=failed_legs(metas))
    lines = []
    for m in metas:
        pr = f" (PR #{m['pr']})" if m.get("pr") else ""
        why = f": {m['reason']}" if m.get("reason") else ""
        lines.append(f"- {m['leg']}: {WORDS.get(m['status'], m['status'])}{pr}{why}")
    if any(leg.get("job") == "doctor" for leg in legs):
        lines.append("- setup check: " + ("shown in the inbox issue" if ap.checkup is not None else "its result was "
                                          "missing or malformed, so the inbox shows the last one"))
    summary("### Pivotal apply\n" + "\n".join(lines))
    return 0  # failures are reported in issues and the run record; a non-zero exit here means the engine broke


def cmd_site(arts: Path, dest: Path) -> int:
    """Copies the pages of the one leg apply accepted (PAGES_LEG) into dest, for the Pages deploy. Nothing else is
    published: a leg apply refused, or whose commit failed, never goes live."""
    import shutil
    leg, found = env("PAGES_LEG"), False
    leg_folders(arts, [{"id": leg}] if leg else [])  # the job downloads only that leg's artifact, which lands flat
    folder = arts / f"out-{leg}"
    if leg and specmod.NAME.fullmatch(leg.rsplit("-", 1)[0]) and leg.rsplit("-", 1)[-1].isdigit():
        try:
            m = json.loads((folder / "meta.json").read_text())
        except (OSError, ValueError):
            m = {}
        found = m.get("status") == "ok" and bool(m.get("pages")) and (folder / "pages" / "index.html").is_file()
    if found:
        shutil.copytree(folder / "pages", dest, symlinks=False)
    output(found="true" if found else "false")
    return 0


def cmd_check(repo: Path) -> int:
    """Checks pivotal.toml and prints the jobs. For people and agents editing the spec."""
    try:
        sp = load_spec(repo)
    except specmod.SpecError as e:
        print(f"pivotal.toml: {e}")
        return 1
    for name, j in sp["jobs"].items():
        trig = ", ".join(f"{k}={j[k]}" for k in ("every", "after", "changes", "issue", "takes") if j.get(k)) or "manual"
        print(f"{name}: {j['kind']} ({trig})")
    lacking = sorted({f"{name}: {p} is missing" for name, j in sp["jobs"].items()
                      for p in ([j["goal"]] if j.get("goal") else []) + [x for x in j.get("skills", []) if "@" not in x]
                      if not (repo / p).exists()})
    print("\n".join(lacking), end="\n" if lacking else "")
    for m in unlisted_models(sp):
        print(f"warning: {m} is not in OmniRoute's model list (data/omniroute-models.json), so it may not work")
    return 1 if lacking else 0


def unlisted_models(sp: dict) -> list[str]:
    """provider/model names in the spec that the pinned OmniRoute does not list. A warning only: a provider may serve
    a model newer than the catalog."""
    data = json.loads((ENGINE / "data" / "omniroute-models.json").read_text())
    known = {m for ms in data["providers"].values() for m in ms}
    combos = sp["router"]["combos"]
    names = {m for ms in combos.values() for m in ms}
    for j in sp["jobs"].values():
        for m in (j.get("model"), j.get("review"), *j.get("choose", [])):
            if m and m not in combos and "/" in m:
                names.add(m)
    return sorted(m for m in names - known if not m.startswith("gpu/"))  # gpu/ is the repo's own endpoint


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    # absolute: docker reads a relative mount source as a volume name, and git runs inside temporary clones
    cmd, args = argv[1], [Path(a).resolve() for a in argv[2:]]
    try:
        if cmd == "plan":
            return cmd_plan(args[0])
        if cmd == "run":
            return cmd_run(*args[:3])
        if cmd == "store":
            return cmd_store(*args[:4])
        if cmd == "gpu":
            return cmd_gpu(*args[:2])
        if cmd == "apply":
            return cmd_apply(*args[:2])
        if cmd == "site":
            return cmd_site(*args[:2])
        if cmd == "check":
            return cmd_check(args[0] if args else Path("."))
    except specmod.SpecError as e:
        summary(f"pivotal.toml: {e}")
        return 1
    print(f"unknown command {cmd!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
