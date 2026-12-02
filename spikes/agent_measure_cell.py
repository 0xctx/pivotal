#!/usr/bin/env python3
"""Measure one cell: one agent x model x endpoint on a fixed tiny task, and print one result line.

    agent_measure_cell.py install SPEC [--pins PATH]   (no secret: installs the pinned CLI of SPEC into RUNNER_TEMP)
    agent_measure_cell.py measure SPEC [--out DIR]     (the one door secret of SPEC only: runs the agent, prints the line)

SPEC is one entry the engine routes, ``worker:door/model`` (engine/route.py), e.g. ``pi:kaggle/qwen3.6-35b-a3b``. The
``agent-measure`` workflow runs it, one dispatch per cell (docs/MODELS.md, "Measuring"). Python stdlib only.

The task is fixed. It runs in a throwaway git repository made here, whose seed.txt holds ``alpha``:
  1. create measure/hello.txt holding exactly ``hello from the cell``;
  2. change the line ``alpha`` of seed.txt to ``beta``.

The agent is the one the build job would start: route.worker_argv with the pinned binary by its absolute path
(workers.command), the build's environment (buildjob.shell_env: the passthrough names, the safe PATH, a fresh HOME and
at most the one door secret), pi's agent directory (piagent.call_dir), and the build's three agent variables. The agent
runs in its own process group, which is killed when it ends. A reviewer's stray-process sweep and the engine's
checkout lock are not repeated here: the cell is a measurement on a throwaway repository (docs/MODELS.md, "Measuring").

The result line has these keys, in this order, and nothing else:
  agent-measure: agent=A model=M endpoint=D seconds=S applied=yes|no check=yes|no exit=WORD
  seconds: the wall time of the agent call. applied: the agent's edits, taken as a patch against the base, apply with
  git apply to a fresh copy of the base. check: that copy then holds exactly the two files, with the expected content,
  all regular files. exit: ok, timeout, error:N (the agent's exit status), endpoint_down or rejected_token (the Kaggle
  endpoint answered so, and no agent was started). The agent's output is never printed: it goes to OUT/agent.log.

Exit codes: 0 the cell passed (exit ok, applied yes, check yes); 1 measured and not passed, or the cell itself failed
(then a ``failed:`` line on stderr and no result line); 2 refused before any call (a SPEC that is not an entry, an agent
with no pin, a door with no secret, a Kaggle model the catalog does not serve).
"""

import argparse
import importlib.util
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))  # the engine package: the routing, the install manifest, the build's containment
from engine import buildjob, common, modelsup, piagent, route, workers  # noqa: E402
from engine.job import JobError  # noqa: E402

PINS = ROOT / "engine" / "setup" / "pins.json"
PRESET_NAME = "agent-measure"
AGENT_SECONDS = 900  # the agent call's cap: a cold Kaggle queue is the owner's wait, so it gets room
GIT_TIMEOUT = common.GIT_SECONDS
SEED = "alpha\n"
EXPECT = {"seed.txt": "beta\n", "measure/hello.txt": "hello from the cell\n"}
PROMPT = ("This directory is a git repository. Make exactly two edits and nothing else. 1) Create the file "
          "measure/hello.txt holding exactly one line: hello from the cell. 2) In seed.txt, change the line alpha to "
          "beta. Do not commit, and do not touch any other file.")
RESULT = "agent-measure: agent={agent} model={model} endpoint={endpoint} seconds={seconds} applied={applied} check={check} exit={exit}"
KAGGLE = "kaggle"
# The three variables run.sh gives every agent call (engine/run.sh agent_run): no updater, no version request, no telemetry.
AGENT_VARS = {"DISABLE_AUTOUPDATER": "1", "PI_SKIP_VERSION_CHECK": "1", "PI_TELEMETRY": "0"}
# The exit word of a Kaggle endpoint that answered unauthorized; any other answer that is not up is endpoint_down (the build's words).
ENDPOINT_WORDS = {"unauthorized": "rejected_token"}
KAGGLE_ENV = ("PIVOTAL_KAGGLE_URL", "PIVOTAL_KAGGLE_KEY")


class Refused(Exception):
    """Nothing was run: the SPEC, the pin, the secret or the catalog does not allow the cell. Exit 2."""


class Failed(Exception):
    """The cell itself failed (a tool missing, a git call that could not run). Exit 1; no result line."""


def _install_module():
    """engine/setup/install.py: the one installer the build and review jobs use (the probe loads it the same way)."""
    spec = importlib.util.spec_from_file_location("install_for_measure", ROOT / "engine" / "setup" / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse(spec: object) -> route.Entry:
    """The route entry of SPEC, refused with the router's own reason (an unknown worker, a door it cannot use), and refused
    when its text is not one the reports may echo (route.valid_spec)."""
    if not isinstance(spec, str):
        raise Refused("the spec is not text: want worker:door/model, e.g. pi:kaggle/qwen3.6-35b-a3b")
    try:
        entry = route.parse_entry(spec)
    except ValueError as err:
        raise Refused(str(err)) from None
    if not route.valid_spec(spec):
        raise Refused(f"{spec!r} is not a route spec that is safe to show: want worker:door/model, e.g. pi:kaggle/qwen3.6-35b-a3b")
    return entry


def preset_for(entry: route.Entry) -> dict:
    """The preset the install step reads: the one entry in both tiers, so install.py installs exactly that worker."""
    preset = {"name": PRESET_NAME, "tiers": {"build": [entry.spec], "review": [entry.spec]}}
    if entry.door == KAGGLE:
        preset["kaggle"] = {"model": entry.model}
    return preset


def secret_for(entry: route.Entry, env: dict) -> str:
    """The one secret name of the entry's door that this job holds. A door with none refuses: the cell asked for it."""
    for name in route.DOOR_SECRETS[entry.door]:
        if env.get(name):
            return name
    raise Refused(f"{entry.door} has no secret in this job: set {' or '.join(route.DOOR_SECRETS[entry.door])}")


def pinned(entry: route.Entry, env: dict) -> dict:
    """The manifest's pins, and the entry's worker must be in them: a worker with no pin (an `unavailable` agent, or one the
    install skipped) is refused before any call. A changed install is refused too."""
    try:
        pins = workers.load(env.get(workers.MANIFEST_ENV, ""))
    except JobError as err:
        raise Refused(str(err)) from None
    if pins is None:
        raise Refused(f"no install manifest ({workers.MANIFEST_ENV}): run the install step for this SPEC first")
    if entry.worker not in pins:
        raise Refused(f"{entry.worker} has no pin in engine/setup/pins.json (unavailable): no call is made. Probe it with "
                      "agent-install-probe, pin it, then run this cell again (docs/MODELS.md, Measuring)")
    state = workers.verify(entry.worker, pins)
    if state:
        raise Refused(f"{entry.worker}: its install is {state}: refusing before any call")
    return pins


def endpoint_word(env: dict, recheck) -> str | None:
    """None when the Kaggle endpoint answers up, else the exit word of the skipped call (one probe, no agent)."""
    word = recheck({name: env.get(name, "") for name in KAGGLE_ENV})
    if word == "up":
        return None
    return ENDPOINT_WORDS.get(word, "endpoint_down")


def served(entry: route.Entry, catalog) -> int:
    """The served context of a Kaggle model, from kaggle/catalog.json. Refused when the catalog does not serve it."""
    if catalog is None:
        raise Refused("kaggle/catalog.json cannot be read: no served context for the kaggle model")
    try:
        return piagent.served_context(catalog, entry.model)
    except JobError as err:
        raise Refused(str(err)) from None


def git_env(home: Path) -> dict[str, str]:
    """The environment of every git call of the cell: the build's fixed PATH, a scratch HOME, no global or system config."""
    return {"PATH": common.SAFE_PATH, "HOME": str(home), "LANG": "C.UTF-8", "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_REPLACE_OBJECTS": "1"}


def git(args: list[str], cwd: Path, home: Path) -> subprocess.CompletedProcess:
    """One git call with the build's safe options (no hooks, no fsmonitor, no signing) and a fixed identity."""
    try:
        return subprocess.run([buildjob.SYSTEM_TOOLS["git"], *buildjob.GIT_SAFE, *common.IDENTITY_ARGS, *args], cwd=str(cwd),
                              env=git_env(home), capture_output=True, check=False, timeout=GIT_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as err:
        raise Failed(f"git could not run: {type(err).__name__}") from None


def make_base(path: Path, home: Path) -> None:
    """The throwaway repository: one commit holding seed.txt."""
    path.mkdir()
    (path / "seed.txt").write_text(SEED, encoding="utf-8")
    for args in (["init", "-q"], ["add", "seed.txt"], ["commit", "-q", "-m", "base"]):
        done = git(args, path, home)
        if done.returncode != 0:
            raise Failed(f"git {args[0]} failed on the base repository")


def new_file(path: Path, data: bytes) -> None:
    """A new regular file, made O_EXCL and O_NOFOLLOW: a name that exists, a link included, is refused."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def take_patch(work: Path, home: Path) -> bytes:
    """The agent's edits as one patch against the base. The agent may have changed .git, so its config, hooks and info are
    replaced first (the engine's lock_git), and a .git that is not a real directory yields no patch at all."""
    gitdir = work / ".git"
    if gitdir.is_symlink() or not gitdir.is_dir():
        return b""
    for name in ("hooks", "info"):
        path = gitdir / name
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    config = gitdir / "config"
    if config.is_symlink() or config.exists():
        config.unlink()
    new_file(config, buildjob.KNOWN_GOOD_CONFIG.encode("utf-8"))
    if git(["add", "-A"], work, home).returncode != 0:
        return b""
    done = git(["diff", "--cached", "--binary", "--no-color", "--no-ext-diff", "--no-textconv", "HEAD"], work, home)
    return done.stdout if done.returncode == 0 else b""


def apply_patch(patch: bytes, scratch: Path, home: Path) -> Path | None:
    """The fresh copy of the base with the patch applied, or None when there is no patch, it is over the cap, or it does not
    apply. A patch is hostile data: git apply runs with the safe options above, and its path checks are git's own."""
    if not patch or len(patch) > common.MAX_PATCH_BYTES:
        return None
    copy = scratch / "verify"
    make_base(copy, home)
    patch_file = scratch / "patch.diff"
    new_file(patch_file, patch)
    done = git(["apply", str(patch_file)], copy, home)
    return copy if done.returncode == 0 else None


def check_tree(root: Path) -> bool:
    """True when the tree holds exactly the expected files (regular files, expected content) and no other entry, except .git."""
    seen = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        if here == root and ".git" in dirnames:
            dirnames.remove(".git")
        for name in dirnames + filenames:
            path = here / name
            mode = os.lstat(path).st_mode
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                return False
            seen.add(path.relative_to(root).as_posix())
    if seen != set(EXPECT):
        return False
    return all((root / rel).read_bytes() == text.encode("utf-8") for rel, text in EXPECT.items())  # bytes: a binary file is no match, not an error


def exit_word(rc: int) -> str:
    return "ok" if rc == 0 else f"error:{abs(rc)}"


def run_agent(argv: list[str], cwd: Path, env: dict, log: Path, seconds: int) -> tuple[str, float]:
    """The agent call, in its own session. Returns (exit word, wall seconds). Its output goes to LOG, created 0600."""
    started = time.monotonic()
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        try:
            proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=fh,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as err:
            raise Failed(f"the agent could not start: {type(err).__name__}") from None
        try:
            word = exit_word(proc.wait(timeout=seconds))
        except subprocess.TimeoutExpired:
            word = "timeout"
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # the group: whatever the agent left running
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
    return word, round(time.monotonic() - started, 2)


def agent_env(env: dict, secret: str, home: Path) -> dict[str, str]:
    """The agent's environment: the build's shell_env (the passthrough names, the safe PATH, this call's HOME and at most the
    one door secret), then the three variables run.sh gives every agent call."""
    base = buildjob.shell_env(env, secret, home=str(home))
    base.update(AGENT_VARS)
    return base


def write_layout(entry: route.Entry, env: dict, catalog, home: Path) -> str:
    """The provider config the agent reads, for a Kaggle entry. pi: a models.json in its agent directory (piagent.call_dir,
    the measured layout). omp: a models.yml under HOME/.omp/agent. omp's custom-endpoint layout is UNMEASURED: the docs
    name this path (docs/MODELS.md), and the cell records which layout it wrote. JSON is YAML, so the same document serves."""
    cfg = modelsup.read_config(env, need_kaggle=False)
    document = piagent.models_config(cfg.domain, entry.model, served(entry, catalog))
    directory = home / ".omp" / "agent"
    directory.mkdir(parents=True)
    new_file(directory / "models.yml", (json.dumps(document, indent=2) + "\n").encode("utf-8"))
    return "omp-home-models-yml (UNMEASURED layout)"


def measure(spec: object, out: Path, *, env: dict, recheck, agent_seconds: int = AGENT_SECONDS,
            catalog=None, scratch_root: Path | None = None) -> int:
    entry = parse(spec)
    pins = pinned(entry, env)  # the pin first: a worker with no pin is refused whatever keys the job holds
    secret = secret_for(entry, env)
    if entry.door == KAGGLE:
        served(entry, catalog)  # refused before any call when the catalog does not serve the model
    if out.exists():
        raise Refused(f"{out} already exists: give the cell a new --out")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.mkdir()
    scratch = Path(tempfile.mkdtemp(prefix="agent-measure-", dir=scratch_root))
    try:
        home = scratch / "home"
        home.mkdir()
        word = endpoint_word(env, recheck) if entry.door == KAGGLE else None
        if word is not None:
            return report(entry, out, word=word, seconds=0.0, applied=False, check=False, layout="none")
        layout = "none"
        extra: dict[str, str] = {}
        if entry.worker == "omp" and entry.door == KAGGLE:
            layout = write_layout(entry, env, catalog, home)
        base_env = agent_env(env, secret, home)
        argv = workers.command(route.worker_argv(entry, PROMPT), pins)
        work = scratch / "work"
        make_base(work, home)
        with piagent.call_dir(entry, env, catalog) as agent_dir:
            if agent_dir is not None:
                layout = "pi-agent-dir (models.json)" if entry.door == KAGGLE else "pi-agent-dir (settings.json)"
                extra["PI_CODING_AGENT_DIR"] = str(agent_dir)
            base_env.update(extra)
            word, seconds = run_agent(argv, work, base_env, out / "agent.log", agent_seconds)
        patch = take_patch(work, home)
        new_file(out / "patch.diff", patch)  # the patch as the agent left it, kept for the owner
        verify = apply_patch(patch, scratch, home)
        applied = verify is not None
        check = applied and check_tree(verify)
        return report(entry, out, word=word, seconds=seconds, applied=applied, check=check, layout=layout)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def report(entry: route.Entry, out: Path, *, word: str, seconds: float, applied: bool, check: bool, layout: str) -> int:
    line = RESULT.format(agent=entry.worker, model=entry.model, endpoint=entry.door, seconds=f"{seconds:.2f}",
                         applied="yes" if applied else "no", check="yes" if check else "no", exit=word)
    record = {"spec": entry.spec, "agent": entry.worker, "model": entry.model, "endpoint": entry.door, "seconds": seconds,
              "applied": applied, "check": check, "exit": word, "layout": layout}
    new_file(out / "result.json", (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    print(line)
    print(f"layout: {layout}")
    return 0 if (word == "ok" and applied and check) else 1


def install_step(spec: object, env: dict, pins_path: Path = PINS) -> int:
    entry = parse(spec)
    install = _install_module()
    step_env = {"PATH": env.get("PATH", common.SAFE_PATH), "RUNNER_TEMP": env.get("RUNNER_TEMP", ""),
                "LANG": "C.UTF-8", "PRESET": PRESET_NAME, "PRESET_JSON": json.dumps(preset_for(entry))}
    return install.main(step_env, pins_path)


def cli(argv: list[str], env: dict, *, recheck=None, agent_seconds: int = AGENT_SECONDS, catalog=None) -> int:
    parser = argparse.ArgumentParser(description="Measure one agent x model x endpoint cell (one result line).")
    parser.add_argument("step", choices=("install", "measure"))
    parser.add_argument("spec", help="worker:door/model, e.g. pi:kaggle/qwen3.6-35b-a3b")
    parser.add_argument("--out", type=Path, help="where the cell's files go (default: RUNNER_TEMP/agent-measure/<worker>-<door>)")
    args = parser.parse_args(argv)
    try:
        if args.step == "install":
            return install_step(args.spec, env)
        base = Path(env.get("RUNNER_TEMP") or tempfile.gettempdir()) / "agent-measure"
        entry = parse(args.spec)
        out = args.out or base / f"{entry.worker}-{entry.door}"
        return measure(args.spec, out, env=env, recheck=recheck or modelsup.recheck, agent_seconds=agent_seconds,
                       catalog=catalog if catalog is not None else piagent.read_catalog(ROOT))
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    except (Failed, JobError, OSError, subprocess.SubprocessError, ValueError) as err:
        print(f"failed: the cell could not finish: {type(err).__name__}", file=sys.stderr)
        return 1


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "measure":
        # The secret holder: the engine is not dumpable and empties its environment before any agent starts (F4).
        try:
            buildjob.make_unreadable()
        except JobError as err:
            print(f"refused: {err}", file=sys.stderr)
            return 2
        env = buildjob.take_environment(os.environ)
    else:
        env = dict(os.environ)
    return cli(sys.argv[1:], env)


if __name__ == "__main__":
    sys.exit(main())
