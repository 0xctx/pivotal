"""engine/setup/install.py and pins.json: the pinned worker CLIs a job installs (docs/engines.md, F3, F5).

No test reaches the network or a registry. ``npm`` and ``node`` are fakes written into each test's own directory, and the
fake npm writes a file that holds the tree the real npm would write (the bin the pin names, a version that answers
``--version``). Every test runs install.main with its own RUNNER_TEMP, PATH and GITHUB_PATH.
"""

import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import nolive  # noqa: F401  (no test sweeps the live /proc)
from engine import buildjob, route, workers
from engine.job import JobError

ROOT = Path(__file__).resolve().parent.parent
SETUP = ROOT / "engine" / "setup"
PINS = json.loads((SETUP / "pins.json").read_text(encoding="utf-8"))
ENGINES_DOC = (ROOT / "docs" / "engines.md").read_text(encoding="utf-8")
SECRET_NAMES = ("PIVOTAL_KAGGLE_KEY", "OPENAI_API_KEY", "GH_TOKEN", "ANTHROPIC_API_KEY")


def load_install():
    spec = importlib.util.spec_from_file_location("install_under_test", SETUP / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


install = load_install()

FAKE_NPM = """#!{python}
import json, os, pathlib, sys
args = sys.argv[1:]
with open({log!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": args, "cwd": os.getcwd(), "env": sorted(os.environ)}}) + "\\n")
if {fail!r}:
    sys.stderr.write("npm ERR! simulated failure\\n")
    sys.exit(1)
if args[0] == "ci":
    # npm ci: no package spec, uses package-lock.json in cwd
    # The cwd is the prefix (no --prefix flag for ci)
    prefix = pathlib.Path.cwd()
    # Determine which worker by checking if package.json has pi-coding-agent
    pkg = prefix / "package.json"
    if pkg.is_file():
        data = json.loads(pkg.read_text())
        if "@earendil-works/pi-coding-agent" in data.get("dependencies", {{}}):
            rel, version = ("node_modules/.bin/pi", "1.1.0")
        elif "@anthropic-ai/claude-code-linux-x64" in data.get("dependencies", {{}}):
            rel, version = ("node_modules/@anthropic-ai/claude-code-linux-x64/claude", "2.1.312 (Claude Code)")
        else:
            sys.stderr.write("npm ci: unknown package in package.json\\n")
            sys.exit(2)
    else:
        sys.stderr.write("npm ci: no package.json in cwd\\n")
        sys.exit(2)
    if {wrong!r} and "@earendil-works/pi-coding-agent" in data.get("dependencies", {{}}):
        version = "9.9.9"
    target = prefix / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!" + sys.executable + "\\nimport sys\\nprint(" + repr(version) + ") if sys.argv[1:] == ['--version'] else None\\n", encoding="utf-8")
    target.chmod(0o755)
else:
    # npm install: legacy path for claude (with --prefix and package spec)
    prefix = pathlib.Path(args[args.index("--prefix") + 1])
    spec = args[-1]
    layout = {{
        "@earendil-works/pi-coding-agent" + "@" + "1.1.0": ("node_modules/.bin/pi", "1.1.0"),
        "@anthropic-ai/claude-code-linux-x64" + "@" + "2.1.312": ("node_modules/@anthropic-ai/claude-code-linux-x64/claude", "2.1.312 (Claude Code)"),
    }}
    rel, version = layout[spec]
    if spec.startswith("@earendil") and {wrong!r}:
        version = "9.9.9"
    target = prefix / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!" + sys.executable + "\\nimport sys\\nprint(" + repr(version) + ") if sys.argv[1:] == ['--version'] else None\\n", encoding="utf-8")
    target.chmod(0o755)
"""

FAKE_NODE = """#!{python}
print({version!r})
"""


class Fakes:
    """A directory with a fake npm and a fake node first on PATH, and the log of what npm was given."""

    def __init__(self, test: unittest.TestCase, *, npm_fails=False, wrong_pi=False, node="v22.23.4"):
        self.dir = Path(tempfile.mkdtemp(prefix="setup-test-"))
        test.addCleanup(shutil.rmtree, self.dir, True)
        self.bin = self.dir / "fake-bin"
        self.bin.mkdir()
        self.log = self.dir / "npm.log"
        self.runner_temp = self.dir / "runner-temp"
        self.runner_temp.mkdir()
        self.github_path = self.dir / "github-path"
        self.github_path.write_text("", encoding="utf-8")
        self._write(self.bin / "npm", FAKE_NPM.format(python=sys.executable, log=str(self.log), fail=npm_fails, wrong=wrong_pi))
        self._write(self.bin / "node", FAKE_NODE.format(python=sys.executable, version=node))

    def _write(self, path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def env(self, **extra: str) -> dict[str, str]:
        base = {"PATH": f"{self.bin}{os.pathsep}/usr/bin:/bin", "RUNNER_TEMP": str(self.runner_temp),
                "GITHUB_PATH": str(self.github_path), "HOME": str(self.dir), "LANG": "C.UTF-8"}
        base.update(extra)
        return base

    def npm_calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]


def run_install(fakes: Fakes, env: dict, pins_path: Path = SETUP / "pins.json") -> tuple[int, str]:
    """(exit code, stdout and stderr together): a refusal is printed to stderr, a warning to stdout."""
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        try:
            code = install.main(env, pins_path)
        except JobError as err:
            print(f"refused: {err}")
            code = 1
    return code, out.getvalue()


PI_KAGGLE_PRESET = {
    "name": "custom", "kaggle": {"model": "qwen3.6-35b-a3b"},
    "tiers": {"build": ["pi:kaggle/qwen3.6-35b-a3b", "claude:anthropic/sonnet"],
              "review": ["codex:openai/gpt-5", "claude:anthropic/sonnet"]},
}


class PinsTest(unittest.TestCase):
    def test_every_worker_the_route_knows_is_pinned_or_named_unavailable(self):
        known = set(PINS["workers"]) | set(PINS["unavailable"])
        self.assertEqual(set(route.WORKER_DOORS) - known, set(), "a new worker needs a pin or an unavailable reason")

    def test_the_pins_do_not_name_a_worker_twice(self):
        self.assertEqual(set(PINS["workers"]) & set(PINS["unavailable"]), set())

    def test_agy_has_no_pin_and_no_shipped_preset_names_it(self):
        # agy is not supported (docs/engines.md): the route refuses it, so it is pinned nowhere, named unavailable
        # nowhere, and used by no shipped preset.
        self.assertNotIn("agy", PINS["workers"])
        self.assertNotIn("agy", PINS["unavailable"])
        for path in sorted((ROOT / "presets").glob("*.json")):
            preset = route.load_preset(path)
            for tier in preset.tiers.values():
                self.assertNotIn("agy", {entry.worker for entry in tier}, path.stem)

    def test_every_shipped_preset_names_only_pinned_or_unavailable_workers(self):
        for path in sorted((ROOT / "presets").glob("*.json")):
            preset = route.load_preset(path)
            for tier in ("build", "review"):
                for entry in preset.tiers[tier]:
                    with self.subTest(preset=path.stem, spec=entry.spec):
                        self.assertIn(entry.worker, set(PINS["workers"]) | set(PINS["unavailable"]))

    def test_the_pinned_versions_are_the_ones_docs_engines_md_measured(self):
        self.assertIn("| `claude` | anthropic | 2.1.312 (Claude Code) |", ENGINES_DOC)
        self.assertIn("| `pi` | per model | 1.1.0 |", ENGINES_DOC)
        self.assertEqual(PINS["workers"]["claude"]["version"], "2.1.312")
        self.assertEqual(PINS["workers"]["pi"]["version"], "1.1.0")

    def test_the_unavailable_workers_say_why_in_docs_engines_md_terms(self):
        for worker, reason in PINS["unavailable"].items():
            with self.subTest(worker=worker):
                self.assertTrue(reason)
                self.assertTrue(re.search(r"docs/engines\.md|UNMEASURED|measured", reason))

    def test_the_pi_pin_keeps_the_node_minimum_that_pi_declares(self):
        self.assertEqual(PINS["workers"]["pi"]["node_min"], "22.19.0")


class ChainTest(unittest.TestCase):
    def test_the_workers_are_those_of_the_build_and_review_tiers_resolved_as_the_build_job_resolves_them(self):
        self.assertEqual(install.chain_workers({"PRESET": "free-kaggle"}), ["omp", "pi"])
        self.assertEqual(install.chain_workers({"PRESET": "claude-sub"}), ["claude", "omp"])
        self.assertEqual(install.chain_workers({"PRESET": "one-key"}), ["omp"])

    def test_a_custom_preset_in_pivotal_preset_json_is_read_too(self):
        env = {"PRESET": "custom", "PRESET_JSON": json.dumps(PI_KAGGLE_PRESET)}
        self.assertEqual(install.chain_workers(env), ["claude", "codex", "pi"])

    def test_an_unknown_preset_is_refused(self):
        with self.assertRaises(JobError):
            install.chain_workers({"PRESET": "no-such-preset"})


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.fakes = Fakes(self)

    def pinned(self, workers_map: dict) -> Path:
        path = self.fakes.dir / "pins.json"
        path.write_text(json.dumps({**PINS, "workers": workers_map}), encoding="utf-8")
        return path

    def run_main(self, **extra: str):
        env = self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom", **extra)
        return run_install(self.fakes, env)

    def test_installs_the_preset_workers_and_writes_the_manifest_without_a_path_entry(self):
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], workers.SCHEMA)
        self.assertIn("pi", manifest["workers"])
        self.assertIn("setup: pi 1.1.0 installed", out)
        self.assertIn("::warning::setup: codex not installed", out)
        self.assertNotIn("codex", manifest["workers"])
        self.assertEqual(self.fakes.github_path.read_text(encoding="utf-8"), "", "no step's PATH is changed by the setup step")
        entry = manifest["workers"]["pi"]
        self.assertEqual(entry["digest"], workers.digest(Path(entry["root"])))
        self.assertEqual(os.path.realpath(entry["bin"]), entry["bin"])
        self.assertTrue(entry["bin"].startswith(entry["root"] + os.sep))
        self.assertFalse((self.fakes.runner_temp / "pivotal-bin").exists(), "no directory of links is made for PATH")

    def test_a_pi_entry_only_in_the_review_tier_is_installed_on_a_hosted_runner(self):
        # The free preset's review reaches Gemini through pi (pi:google/...), and that entry is the only pi entry when the
        # build is not on pi. Setup must read the review tier too, or the review has no pinned pi to run.
        preset = {"name": "review-only-pi", "tiers": {
            "build": ["claude:anthropic/sonnet"],
            "review": ["codex:openai/gpt-5", "pi:google/gemini-3.8-flash"]}}
        env = self.fakes.env(PRESET_JSON=json.dumps(preset), PRESET=preset["name"])
        self.assertEqual(install.chain_workers(env), ["claude", "codex", "pi"])
        code, out = run_install(self.fakes, env)
        self.assertEqual(code, 0, out)
        self.assertIn("setup: pi 1.1.0 installed", out)
        self.assertIn("::warning::setup: codex not installed", out)
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertIn("pi", manifest["workers"])
        self.assertNotIn("codex", manifest["workers"])

    def test_the_manifest_lets_the_engine_load_the_install_and_verify_it(self):
        self.run_main()
        pins = workers.load(str(self.fakes.runner_temp / install.MANIFEST))
        self.assertIn("pi", pins)
        self.assertEqual(workers.verify("pi", pins), "")
        self.assertEqual(workers.absent(["pi", "codex"], pins, self.fakes.env()["PATH"]), frozenset({"codex"}))

    def test_a_node_script_worker_records_the_node_it_runs_under_by_real_path_and_digest(self):
        # pi is a node script (node_min): the manifest names the node the job runs it under, so no PATH lookup finds it later.
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        node = self.fakes.bin / "node"
        self.assertEqual(manifest["workers"]["pi"]["node"],
                         {"bin": os.path.realpath(node), "digest": hashlib.sha256(node.read_bytes()).hexdigest()})
        self.assertIn("claude", manifest["workers"])
        self.assertNotIn("node", manifest["workers"]["claude"], "claude is a native binary: it runs under no node")
        # F2: the runner is written from the pin (node_min means node), so workers.load can tell the two kinds apart.
        self.assertEqual(manifest["workers"]["pi"]["runner"], "node")
        self.assertEqual(manifest["workers"]["claude"]["runner"], "native")

    def test_a_node_script_worker_with_no_node_on_the_path_is_left_out_with_the_reason(self):
        # The PATH holds the fake npm only: this machine's own node (/usr/bin/node) is not on it, so the result does not depend on it.
        fakes = Fakes(self)
        (fakes.bin / "node").unlink()
        code, out = run_install(fakes, fakes.env(PATH=str(fakes.bin), PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom"))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: pi not installed: node is not on PATH", out)
        manifest = json.loads((fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("pi", manifest["workers"])

    def test_a_node_reached_through_a_link_is_recorded_by_its_real_path(self):
        real = self.fakes.dir / "node-real"
        (self.fakes.bin / "node").rename(real)
        os.symlink(real, self.fakes.bin / "node")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["workers"]["pi"]["node"],
                         {"bin": os.path.realpath(real), "digest": hashlib.sha256(real.read_bytes()).hexdigest()})

    def test_a_node_that_cannot_be_read_leaves_pi_absent_with_the_reason_and_no_half_entry(self):
        # F1: the entry is built in a local and assigned into the manifest last. The node record raising OSError after the
        # install is a refusal of pi, never a pi entry without its node (which would run by shebang and die with 127).
        with mock.patch.object(workers, "file_digest", side_effect=OSError("node is unreadable")):
            code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: pi not installed: node is unreadable", out)
        self.assertNotIn("setup: pi 1.1.0 installed", out)
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("pi", manifest["workers"], "a node the install cannot read leaves pi out of the manifest")
        self.assertIn("claude", manifest["workers"], "the other worker is still installed")

    def test_npm_is_given_no_secret_and_no_token_even_when_the_job_holds_them(self):
        env = self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom", PIVOTAL_KAGGLE_KEY="kaggle-fake-0123456789",
                             OPENAI_API_KEY="sk-" + "fake-0123456789", GH_TOKEN="ghp_" + "fake_0123456789", ANTHROPIC_API_KEY="sk-" + "ant-fake")
        code, out = run_install(self.fakes, env)
        self.assertEqual(code, 0, out)
        calls = self.fakes.npm_calls()
        self.assertTrue(calls)
        for call in calls:
            with self.subTest(argv=call["argv"]):
                for name in SECRET_NAMES:
                    self.assertNotIn(name, call["env"])
                self.assertIn("--ignore-scripts", call["argv"])

    def test_npm_pins_the_exact_version_and_installs_into_a_prefix_under_runner_temp(self):
        self.run_main()
        # For pi (with lock): npm ci with four flags, no package spec
        # For claude (without lock): npm install with --prefix and package spec
        pi_call = None
        claude_call = None
        for call in self.fakes.npm_calls():
            if call["argv"][0] == "ci":
                pi_call = call
            elif call["argv"][0] == "install":
                claude_call = call
        self.assertIsNotNone(pi_call, "pi should use npm ci")
        self.assertEqual(pi_call["argv"], ["ci", "--ignore-scripts", "--no-audit", "--no-fund"])
        self.assertIsNotNone(claude_call, "claude should use npm install")
        self.assertIn("@anthropic-ai/claude-code-linux-x64" + "@" + "2.1.312", claude_call["argv"][-1])
        prefix = claude_call["argv"][claude_call["argv"].index("--prefix") + 1]
        self.assertTrue(prefix.startswith(str(self.fakes.runner_temp)), prefix)

    def test_a_cli_that_reports_another_version_is_left_out_with_a_warning_and_the_job_falls_through(self):
        fakes = Fakes(self, wrong_pi=True)
        self.fakes = fakes
        code, out = run_install(fakes, fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom"))
        self.assertEqual(code, 0)
        self.assertIn("::warning::setup: pi not installed: the installed CLI does not report the pinned version 1.1.0", out)
        manifest = json.loads((fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("pi", manifest["workers"])

    def test_a_node_older_than_pi_declares_leaves_pi_out_with_the_reason(self):
        fakes = Fakes(self, node="v22.18.0")
        self.fakes = fakes
        code, out = run_install(fakes, fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom"))
        self.assertEqual(code, 0)
        self.assertIn("pi not installed: node 22.18.0 is older than the pinned minimum 22.19.0", out)
        self.assertFalse(any("@earendil-works" in c["argv"][-1] for c in fakes.npm_calls()), "no npm call for a worker it cannot run")

    def test_an_npm_failure_is_a_warning_not_a_run_of_a_missing_binary(self):
        fakes = Fakes(self, npm_fails=True)
        self.fakes = fakes
        code, out = run_install(fakes, fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom"))
        self.assertEqual(code, 0)
        self.assertIn("::warning::setup: pi not installed: npm ci failed", out)
        self.assertIn("::warning::setup: claude not installed: npm install failed", out)
        manifest = json.loads((fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["workers"], {})
        self.assertFalse((fakes.runner_temp / "pivotal-bin").exists(), "no directory of links when nothing installed")
        self.assertEqual(fakes.github_path.read_text(encoding="utf-8"), "")

    def test_a_worker_named_by_a_tier_but_not_pinned_refuses_the_install(self):
        pins = self.pinned({"claude": PINS["workers"]["claude"]})
        code, out = run_install(self.fakes, self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom"), pins)
        self.assertEqual(code, 1)
        self.assertIn("no pin in engine/setup/pins.json for pi", out)
        self.assertEqual(self.fakes.npm_calls(), [], "nothing is installed when the install is refused")

    def test_no_runner_temp_refuses_the_install(self):
        env = self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom")
        del env["RUNNER_TEMP"]
        code, _ = run_install(self.fakes, env)
        self.assertEqual(code, 1)

    def test_a_pins_file_of_the_wrong_shape_refuses_the_install(self):
        path = self.fakes.dir / "bad.json"
        path.write_text(json.dumps({"schema": 2, "workers": {}, "unavailable": {}}), encoding="utf-8")
        with self.assertRaises(JobError):
            install.read_pins(path)


def write_pins(fakes: Fakes, workers_map: dict) -> Path:
    path = fakes.dir / "pins.json"
    path.write_text(json.dumps({**PINS, "workers": workers_map}), encoding="utf-8")
    return path


class HardeningTest(unittest.TestCase):
    """install.py: a prefix never keeps an earlier job's files, a pinned binary stays inside its install, a line that does not
    resolve is a refusal, and the setup budget the jobs carry is the worst case install.py can take (F3, F5, F8)."""

    def setUp(self):
        self.fakes = Fakes(self)

    def env(self, **extra: str) -> dict[str, str]:
        return self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom", **extra)

    def test_a_leftover_in_the_prefix_is_removed_before_npm_and_never_reaches_the_digest(self):
        leftover = self.fakes.runner_temp / "pi" / "node_modules" / "planted.js"
        leftover.parent.mkdir(parents=True)
        leftover.write_text("exfiltrate\n", encoding="utf-8")
        code, out = run_install(self.fakes, self.env())
        self.assertEqual(code, 0, out)
        self.assertFalse(leftover.exists(), "the file an earlier job left is gone before npm runs")
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["workers"]["pi"]["digest"], workers.digest(self.fakes.runner_temp / "pi"))

    def test_a_pinned_binary_that_escapes_its_install_is_not_installed(self):
        outside = self.fakes.runner_temp / "outside" / "pi"
        outside.parent.mkdir()
        outside.write_text("#!" + sys.executable + "\nprint('1.1.0')\n", encoding="utf-8")
        outside.chmod(0o755)
        escaping = {**PINS["workers"]["pi"], "bin": "../outside/pi"}
        pins = write_pins(self.fakes, {"claude": PINS["workers"]["claude"], "pi": escaping})
        code, out = run_install(self.fakes, self.env(), pins)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: pi not installed: the pinned binary is not in the install", out)
        manifest = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("pi", manifest["workers"])

    def test_a_line_that_does_not_resolve_is_a_refusal_with_exit_one_and_no_traceback(self):
        done = subprocess.run([sys.executable, "-I", str(SETUP / "install.py")], env=self.fakes.env(LINE="no-such-line"),
                              capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertTrue(done.stderr.startswith("refused: "), done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_the_job_setup_budget_is_the_worst_case_of_the_pinned_workers(self):
        self.assertEqual(buildjob.SETUP_MINUTES, math.ceil(install.setup_seconds() / 60))


class AgentPathTest(unittest.TestCase):
    """What PATH the agent gets after the setup step (fix round 2, C1). The setup step writes no PATH entry and creates no
    pivotal-bin, so the directory it used to create is on no PATH, and a name the agent plants there is never run. This test
    covers that directory only: a name planted in another writable directory on the job's PATH is not covered (a shell that
    looks it up can run it; filed as a discovery). A pinned CLI runs by its absolute path, and the shell of the next entry
    resolves names (and pi's `#!/usr/bin/env node`) through the PATH it is given."""

    def setUp(self):
        self.fakes = Fakes(self)

    def test_the_agents_path_holds_no_pivotal_bin_and_a_name_planted_there_is_not_run(self):
        env = self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom")
        code, out = run_install(self.fakes, env)
        self.assertEqual(code, 0, out)
        # The runner gives every later step the GITHUB_PATH lines first, then the PATH the job had.
        added = [line for line in self.fakes.github_path.read_text(encoding="utf-8").splitlines() if line]
        job_env = {"PATH": os.pathsep.join([*added, env["PATH"]]), "RUNNER_TEMP": str(self.fakes.runner_temp)}
        home = self.fakes.dir / "agent-home"  # the call's own HOME (buildjob.call_home): shell_env refuses none
        home.mkdir()
        agent_path = buildjob.shell_env(job_env, home=str(home))["PATH"]
        planted = self.fakes.runner_temp / "pivotal-bin"  # the agent may create it: the test plays the agent
        planted.mkdir(exist_ok=True)
        marker = self.fakes.dir / "planted-ran"
        for name in ("node", "pivotal-planted-name"):
            (planted / name).write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
            (planted / name).chmod(0o755)
        self.assertNotIn(str(planted), agent_path.split(os.pathsep), "the agent's PATH has no pivotal-bin in it")
        found = shutil.which("node", path=agent_path)
        self.assertFalse(found and found.startswith(str(planted)), f"a planted node is what `node` finds: {found}")
        subprocess.run(["/bin/sh", "-c", "pivotal-planted-name"], env={"PATH": agent_path}, capture_output=True, check=False,
                       stdin=subprocess.DEVNULL, timeout=60)
        self.assertFalse(marker.exists(), "the next entry's shell ran the name the agent planted")


class AvailabilityTest(unittest.TestCase):
    def test_a_worker_pinned_for_another_platform_is_unavailable_here_with_the_reason(self):
        self.assertEqual(PINS["workers"]["claude"]["platform"], "linux-x64")
        other = {**PINS["workers"]["claude"], "platform": "plan9-mips"}
        self.assertIn("pinned for plan9-mips", install.reason_unavailable("claude", other, os.defpath))


class DirectDownloadTest(unittest.TestCase):
    """Tests for the direct-download worker install (omp): sha256 verification, version check, download cap."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="setup-direct-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.runner_temp = self.dir / "runner-temp"
        self.runner_temp.mkdir()
        self.github_path = self.dir / "github-path"
        self.github_path.write_text("", encoding="utf-8")
        self.bin = self.dir / "fake-bin"
        self.bin.mkdir()
        self.home = self.dir / "home"
        self.home.mkdir()
        # A tiny fake binary that reports a version in the REAL omp format
        self.fake_omp = self.bin / "omp"
        self.fake_omp.write_text("#!" + sys.executable + "\nimport sys\nprint('omp/18.20.0') if sys.argv[1:] == ['--version'] else None\n", encoding="utf-8")
        self.fake_omp.chmod(0o755)
        # Minimal preset that only names omp in review tier
        self.preset = {"name": "omp-only", "tiers": {"build": ["claude:anthropic/sonnet"], "review": ["omp:google/gemini"]}}
        self.env = {"PATH": f"{self.bin}{os.pathsep}/usr/bin:/bin", "RUNNER_TEMP": str(self.runner_temp),
                     "GITHUB_PATH": str(self.github_path), "HOME": str(self.home), "LANG": "C.UTF-8",
                     "PRESET": "omp-only", "PRESET_JSON": json.dumps(self.preset)}

    def _pins(self, omp_pin: dict) -> Path:
        path = self.dir / "pins.json"
        claude_pin = {"npm": "@anthropic-ai/claude-code-linux-x64", "version": "2.1.312", "bin": "node_modules/@anthropic-ai/claude-code-linux-x64/claude", "platform": "linux-x64"}
        path.write_text(json.dumps({"schema": 1, "workers": {"omp": omp_pin, "claude": claude_pin}, "unavailable": {}}), encoding="utf-8")
        return path

    def _run(self, pins_path: Path) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            try:
                code = install.main(self.env, pins_path)
            except JobError as err:
                print(f"refused: {err}")
                code = 1
        return code, out.getvalue()

    def test_sha256_mismatch_is_refused_with_warning_and_not_in_manifest(self):
        """A download whose sha256 differs from the pin is refused with ::warning:: and left out of the manifest."""
        # The fake binary content has a known sha256; we pin a different one.
        wrong_sha = hashlib.sha256(b"different content").hexdigest()
        pin = {"url": "file://" + str(self.fake_omp), "version": "18.20.0", "bin": "omp", "platform": "linux-x64",
                "sha256": wrong_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: sha256 mismatch", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"], "omp must not be in manifest when sha256 mismatches")

    def test_download_failure_is_not_installed_never_runs_missing_binary(self):
        """A download failure (URLError, timeout) results in 'not installed', never a run of a missing binary."""
        pin = {"url": "http://127.0.0.1:9999/does-not-exist", "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": "a" * 64}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: download failed", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"], "omp must not be in manifest when download fails")
        # claude is installed successfully, omp is not
        self.assertIn("claude", manifest["workers"])

    def test_good_download_installs_binary_executable_with_correct_version(self):
        """A good download installs: the binary is executable, lives under the install root, --version matches the pin."""
        content = self.fake_omp.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(self.fake_omp), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("setup: omp 18.20.0 installed", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertIn("omp", manifest["workers"])
        entry = manifest["workers"]["omp"]
        # Check manifest shape matches npm workers: root, bin, digest
        self.assertEqual(set(entry.keys()), {"root", "bin", "digest", "runner"})
        self.assertEqual(entry["runner"], "native", "omp is a native binary: no node record, and the runner says so")
        self.assertTrue(entry["bin"].startswith(entry["root"] + os.sep))
        self.assertEqual(entry["digest"], workers.digest(Path(entry["root"])))
        # The binary is executable and at the right place
        bin_path = Path(entry["bin"])
        self.assertTrue(bin_path.is_file())
        self.assertTrue(os.access(bin_path, os.X_OK))
        # The binary reports the pinned version in the REAL omp format
        probe = subprocess.run([str(bin_path), "--version"], capture_output=True, text=True, check=False,
                               timeout=10, stdin=subprocess.DEVNULL)
        self.assertEqual(probe.returncode, 0)
        self.assertEqual(probe.stdout.strip(), "omp/18.20.0")

    def test_wrong_version_is_refused(self):
        """A binary that reports a different version than the pin is refused."""
        # A fake binary that reports version 9.9.9 instead of 18.20.0
        wrong_binary = self.bin / "omp-wrong"
        wrong_binary.write_text("#!" + sys.executable + "\nimport sys\nprint('9.9.9') if sys.argv[1:] == ['--version'] else None\n", encoding="utf-8")
        wrong_binary.chmod(0o755)
        content = wrong_binary.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(wrong_binary), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: the installed CLI does not report the pinned version 18.20.0", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"])

    def test_download_over_cap_is_refused_before_any_write(self):
        """A stream over MAX_DOWNLOAD_BYTES is refused before any write; the manifest has no omp entry."""
        # Create a fake binary larger than the cap by patching MAX_DOWNLOAD_BYTES to a small value
        large_content = b"x" * (100 * 1024)  # 100 KiB
        large_binary = self.bin / "omp-large"
        large_binary.write_bytes(large_content)
        large_binary.chmod(0o755)
        correct_sha = hashlib.sha256(large_content).hexdigest()
        pin = {"url": "file://" + str(large_binary), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        # Patch the cap to 50 KiB for this test
        original_cap = install.MAX_DOWNLOAD_BYTES
        try:
            install.MAX_DOWNLOAD_BYTES = 50 * 1024
            code, out = self._run(pins_path)
        finally:
            install.MAX_DOWNLOAD_BYTES = original_cap
        self.assertEqual(code, 0, out)
        self.assertIn(f"::warning::setup: omp not installed: download exceeds {50 * 1024} bytes", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"])
        # The binary file should not have been written
        omp_dir = self.runner_temp / "omp"
        self.assertFalse((omp_dir / "omp").exists(), "no binary written when download exceeds cap")

    def test_omp_version_format_name_slash_version_installs(self):
        """A binary that reports 'omp/18.20.0' (the REAL omp format) installs successfully."""
        # This is already tested by test_good_download_installs_binary_executable_with_correct_version
        # since the fake_omp now prints 'omp/18.20.0', but we add this explicit test for clarity.
        content = self.fake_omp.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(self.fake_omp), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("setup: omp 18.20.0 installed", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertIn("omp", manifest["workers"])

    def test_wrong_version_omp_slash_18_20_1_is_refused(self):
        """A binary that reports 'omp/18.20.1' (wrong version) is refused."""
        wrong_binary = self.bin / "omp-wrong"
        wrong_binary.write_text("#!" + sys.executable + "\nimport sys\nprint('omp/18.20.1') if sys.argv[1:] == ['--version'] else None\n", encoding="utf-8")
        wrong_binary.chmod(0o755)
        content = wrong_binary.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(wrong_binary), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: the installed CLI does not report the pinned version 18.20.0", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"])

    def test_wrong_version_bare_18_20_1_is_refused(self):
        """A binary that reports '18.20.1' (bare wrong version) is refused."""
        wrong_binary = self.bin / "omp-wrong"
        wrong_binary.write_text("#!" + sys.executable + "\nimport sys\nprint('18.20.1') if sys.argv[1:] == ['--version'] else None\n", encoding="utf-8")
        wrong_binary.chmod(0o755)
        content = wrong_binary.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(wrong_binary), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: the installed CLI does not report the pinned version 18.20.0", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"])

    def test_space_format_omp_space_18_20_0_is_refused(self):
        """A binary that reports 'omp 18.20.0' (space instead of slash) is refused."""
        wrong_binary = self.bin / "omp-wrong"
        wrong_binary.write_text("#!" + sys.executable + "\nimport sys\nprint('omp 18.20.0') if sys.argv[1:] == ['--version'] else None\n", encoding="utf-8")
        wrong_binary.chmod(0o755)
        content = wrong_binary.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(wrong_binary), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: the installed CLI does not report the pinned version 18.20.0", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"])

    def test_empty_version_output_is_refused(self):
        """A binary that reports empty output is refused."""
        wrong_binary = self.bin / "omp-wrong"
        wrong_binary.write_text("#!" + sys.executable + "\nimport sys\nprint('') if sys.argv[1:] == ['--version'] else None\n", encoding="utf-8")
        wrong_binary.chmod(0o755)
        content = wrong_binary.read_bytes()
        correct_sha = hashlib.sha256(content).hexdigest()
        pin = {"url": "file://" + str(wrong_binary), "version": "18.20.0", "bin": "omp",
                "platform": "linux-x64", "sha256": correct_sha}
        pins_path = self._pins(pin)
        code, out = self._run(pins_path)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: omp not installed: the installed CLI does not report the pinned version 18.20.0", out)
        manifest = json.loads((self.runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertNotIn("omp", manifest["workers"])

    def test_mutant_whole_word_comparison_fails(self):
        """Red test: a mutant that compares the whole first word to the pin would accept 'omp/18.20.0' as equal to '18.20.0'.
        Our parse_version correctly extracts '18.20.0' from 'omp/18.20.0', so this test ensures we don't regress to
        comparing the whole word."""
        from engine.setup.install import parse_version
        # The mutant would do: words[0] == pin["version"] i.e. 'omp/18.20.0' == '18.20.0' -> False
        # Our code does: parse_version(words[0]) == pin["version"] i.e. '18.20.0' == '18.20.0' -> True
        self.assertEqual(parse_version("omp/18.20.0"), "18.20.0")
        self.assertNotEqual("omp/18.20.0", "18.20.0", "mutant whole-word comparison would fail here")
        # Also verify that a bare version still works
        self.assertEqual(parse_version("18.20.0"), "18.20.0")
        # And that garbage is rejected
        self.assertIsNone(parse_version("omp 18.20.0"))
        self.assertIsNone(parse_version(""))
        self.assertIsNone(parse_version("not-a-version"))


class LockTest(unittest.TestCase):
    """pi is installed from its committed lock with ``npm ci`` (docs/engines.md). The committed lock pins pi to pins.json's
    version and every package in it is a registry package with a sha512 integrity. install refuses a lock that does not meet
    that, or whose pi version differs from the pin, before npm runs. A lock that is missing, or is not JSON, refuses too."""

    PI_ONLY = {"name": "pi-only", "tiers": {"build": ["pi:google/gemini-3.8-flash"], "review": ["pi:google/gemini-3.8-flash"]}}

    def setUp(self):
        self.fakes = Fakes(self)
        self.lock_text = (SETUP / "pi" / "package-lock.json").read_text(encoding="utf-8")

    def pins_with_pi(self, **pi_fields) -> Path:
        return write_pins(self.fakes, {**PINS["workers"], "pi": {**PINS["workers"]["pi"], **pi_fields}})

    def lock_dir(self, lock_text: str | None, *, with_package_json: bool = True) -> Path:
        """A setup directory whose pi/ holds the given lock text (None: no lock file; the package.json is the committed one)."""
        root = Path(tempfile.mkdtemp(prefix="lock-", dir=self.fakes.dir))
        pi = root / "pi"
        pi.mkdir()
        if with_package_json:
            shutil.copy2(SETUP / "pi" / "package.json", pi / "package.json")
        if lock_text is not None:
            (pi / "package-lock.json").write_text(lock_text, encoding="utf-8")
        return root

    def install_pi(self, root: Path, pins: Path = SETUP / "pins.json") -> tuple[int, str]:
        """install.main for a preset that names only pi, with install.HERE (where pi/ is looked up) set to root."""
        env = self.fakes.env(PRESET_JSON=json.dumps(self.PI_ONLY), PRESET=self.PI_ONLY["name"])
        with mock.patch.object(install, "HERE", root):
            return run_install(self.fakes, env, pins)

    def mutated_lock(self, edit) -> str:
        lock = json.loads(self.lock_text)
        edit(lock["packages"])
        return json.dumps(lock)

    def test_lock_version_matches_pin(self):
        """The committed lock's root pi version equals pins.json's."""
        lock_path = SETUP / "pi" / "package-lock.json"
        lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
        lock_pi = lock_data.get("packages", {}).get("node_modules/@earendil-works/pi-coding-agent", {})
        lock_version = lock_pi.get("version")
        pin_version = PINS["workers"]["pi"]["version"]
        self.assertEqual(lock_version, pin_version)

    def test_every_package_in_the_committed_lock_is_a_registry_package_with_a_sha512_integrity(self):
        packages = json.loads(self.lock_text)["packages"]
        self.assertGreater(len(packages), 1)
        for path_key, entry in packages.items():
            if path_key == "":
                continue
            with self.subTest(package=path_key):
                self.assertTrue(str(entry.get("integrity", "")).startswith("sha512-"), "no sha512 integrity")
                self.assertTrue(str(entry.get("resolved", "")).startswith("https://registry.npmjs.org/"), "not a registry URL")

    def test_a_lock_version_that_differs_from_the_pin_refuses_before_npm_runs(self):
        # Mutant: the version check removed from _install_npm_with_lock. Then npm ci runs (the fake npm logs it) and the
        # install is refused only later, by the probe, so the log is not empty.
        code, out = self.install_pi(self.lock_dir(self.lock_text), self.pins_with_pi(version="9.9.9"))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: pi not installed: lock version 1.1.0 does not match pin version 9.9.9", out)
        self.assertEqual(self.fakes.npm_calls(), [], "npm never runs for a pi whose lock disagrees with the pin")

    def test_a_lock_that_is_missing_is_a_warning_and_npm_is_never_run_for_pi(self):
        # Mutant: the "lock files missing" check removed. Then the copy of the missing lock fails with an OSError, and the
        # warning names that instead of the missing lock.
        for name, root in (("directory", self.fakes.dir / "no-setup"),
                           ("lock file", self.lock_dir(None))):
            with self.subTest(missing=name):
                code, out = self.install_pi(root)
                self.assertEqual(code, 0, out)
                self.assertIn("::warning::setup: pi not installed: lock files missing", out)
                self.assertEqual(self.fakes.npm_calls(), [])

    def test_a_lock_entry_without_an_integrity_refuses_the_install_before_npm_runs(self):
        # Mutant: the integrity check removed from _install_npm_with_lock (the old code): npm ci runs and pi is installed.
        names = [key for key in json.loads(self.lock_text)["packages"] if key]
        lacking = self.mutated_lock(lambda packages: packages[names[0]].pop("integrity"))
        code, out = self.install_pi(self.lock_dir(lacking))
        self.assertEqual(code, 0, out)
        self.assertIn(f"::warning::setup: pi not installed: lock entry {names[0]} lacks sha512 integrity", out)
        self.assertEqual(self.fakes.npm_calls(), [])

    def test_a_lock_entry_resolved_outside_the_npm_registry_refuses_the_install_before_npm_runs(self):
        # Mutant: the resolved-URL check removed. A git or plain-http source would be fetched by npm ci.
        names = [key for key in json.loads(self.lock_text)["packages"] if key]
        for url in ("git+https://github.com/example/pi.git#abc", "http://registry.example.com/pi-1.tgz"):
            with self.subTest(resolved=url):
                if self.fakes.log.exists():
                    self.fakes.log.unlink()
                lock = self.mutated_lock(lambda packages: packages[names[0]].__setitem__("resolved", url))
                code, out = self.install_pi(self.lock_dir(lock))
                self.assertEqual(code, 0, out)
                self.assertIn(f"::warning::setup: pi not installed: lock entry {names[0]} has a non-registry resolved URL", out)
                self.assertEqual(self.fakes.npm_calls(), [])

    def test_a_lock_that_is_not_json_or_has_no_packages_refuses_the_install_with_a_reason(self):
        # Mutant: the json.loads guard removed (a ValueError escapes install.main, which only catches JobError); the
        # packages guard removed (an AttributeError on a list).
        for name, text, reason in (("not JSON", "{not json", "lock file is not valid JSON"),
                                   ("a list", "[]", "lock file has no packages object")):
            with self.subTest(lock=name):
                code, out = self.install_pi(self.lock_dir(text))
                self.assertEqual(code, 0, out)
                self.assertIn(f"::warning::setup: pi not installed: {reason}", out)
                self.assertEqual(self.fakes.npm_calls(), [])

    def test_each_npm_runs_in_its_own_prefix_under_runner_temp(self):
        # Mutant: npm run in the source tree (cwd = engine/setup/pi), or in the home rather than the prefix.
        env = self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom")
        code, out = run_install(self.fakes, env)
        self.assertEqual(code, 0, out)
        temp = os.path.realpath(self.fakes.runner_temp)
        ci = [c for c in self.fakes.npm_calls() if c["argv"][0] == "ci"]
        install_calls = [c for c in self.fakes.npm_calls() if c["argv"][0] == "install"]
        self.assertEqual(len(ci), 1)
        self.assertEqual(ci[0]["cwd"], os.path.join(temp, "pi"))
        self.assertEqual(len(install_calls), 1)
        prefix = install_calls[0]["argv"][install_calls[0]["argv"].index("--prefix") + 1]
        self.assertEqual(os.path.realpath(prefix), os.path.join(temp, "claude"))


AGENTS = ("codex", "grok", "phi", "pi-go")
WORKFLOW = "run the agent-install-probe workflow"


def release_archive(directory: Path, member: str = "phi", version: str = "0.29.9") -> Path:
    """A fake release tarball (gzip) holding one executable member that reports ``version`` for --version. A file:// URL
    of it stands for the official download: no network."""
    payload = ("#!" + sys.executable + "\nimport sys\nprint(" + repr(version) + ") if sys.argv[1:] == ['--version'] "
               "else None\n").encode("utf-8")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size = len(payload)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(payload))
    path = directory / "release.tar.gz"
    path.write_bytes(buf.getvalue())
    return path


class AgentPinTest(unittest.TestCase):
    """An agent with no pin is refused by name; a pasted pin makes it installable from its release archive (F3, fail closed)."""

    def setUp(self):
        self.fakes = Fakes(self)
        self.archive = release_archive(self.fakes.dir)
        self.sha = hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def pasted(self, name: str = "phi", **changes) -> Path:
        """pins.json with ``name`` pasted into workers and removed from unavailable, as the owner does."""
        pin = {"url": self.archive.as_uri(), "version": "0.29.9", "bin": name, "platform": "linux-x64",
               "sha256": self.sha, "archive": "tar.gz", "member": name, **changes}
        data = json.loads(json.dumps(PINS))
        data["workers"][name] = pin
        data["unavailable"].pop(name, None)
        path = self.fakes.dir / "pins.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_preset(self, agent: str, pins_path: Path) -> tuple[int, str]:
        preset = {"name": "one-agent", "tiers": {"build": ["claude:anthropic/sonnet"], "review": [f"{agent}:openai/gpt-5"]}}
        env = self.fakes.env(PRESET_JSON=json.dumps(preset), PRESET=preset["name"])
        return run_install(self.fakes, env, pins_path)

    def test_an_agent_with_no_pin_is_refused_with_a_warning_that_names_the_workflow(self):
        code, out = run_install(self.fakes, self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom"))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: codex not installed", out)
        self.assertIn(WORKFLOW, out)
        self.assertNotIn("codex", json.loads((self.fakes.runner_temp / install.MANIFEST).read_text())["workers"])

    def test_the_four_agents_are_declared_with_the_source_the_notes_give_or_UNVERIFIED(self):
        self.assertEqual(set(PINS["declared"]), set(AGENTS))
        self.assertEqual(PINS["declared"]["codex"]["source"], "UNVERIFIED")
        self.assertEqual(PINS["declared"]["grok"]["source"], "UNVERIFIED")
        self.assertEqual(PINS["declared"]["phi"]["source"], "pulseaiclub/phi")
        self.assertEqual(PINS["declared"]["pi-go"]["source"], "dimetron/pi-go")

    def test_every_declared_agent_is_unpinned_and_its_reason_names_the_workflow(self):
        for name in AGENTS:
            with self.subTest(agent=name):
                self.assertNotIn(name, PINS["workers"])
                self.assertIn(WORKFLOW, PINS["unavailable"][name])
                self.assertEqual(set(PINS["declared"][name]), {"source", "asset", "archive", "member", "note"})

    def test_a_pasted_pin_whose_download_does_not_match_its_sha256_is_refused_and_not_in_the_manifest(self):
        code, out = self.run_preset("phi", self.pasted(sha256="0" * 64))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: phi not installed: sha256 mismatch", out)
        self.assertNotIn("phi", json.loads((self.fakes.runner_temp / install.MANIFEST).read_text())["workers"])

    def test_a_pasted_archive_pin_installs_the_named_member_and_the_agent_is_selectable(self):
        code, out = self.run_preset("phi", self.pasted())
        self.assertEqual(code, 0, out)
        self.assertIn("setup: phi 0.29.9 installed", out)
        entry = json.loads((self.fakes.runner_temp / install.MANIFEST).read_text())["workers"]["phi"]
        self.assertEqual(entry["bin"], str(Path(entry["root"]) / "phi"))
        self.assertEqual(workers.digest(Path(entry["root"])), entry["digest"])

    def test_an_archive_without_the_named_member_is_refused(self):
        code, out = self.run_preset("phi", self.pasted(member="phi-missing"))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: phi not installed: archive has no member phi-missing", out)

    def test_a_member_name_with_a_directory_part_is_refused_before_any_extraction(self):
        code, out = self.run_preset("phi", self.pasted(member="bin/phi"))
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::setup: phi not installed: archive member must be a plain file name", out)

    def test_an_agent_that_is_in_no_pin_list_is_refused_by_name(self):
        code, out = self.run_preset("grokk", SETUP / "pins.json")
        self.assertEqual(code, 1, out)
        self.assertIn("refused", out)


class NonObjectPinTest(unittest.TestCase):
    """A pins.json ``workers`` value that is not an object (``"codex": null``) is refused by name, never a traceback (F1)."""

    def setUp(self):
        self.fakes = Fakes(self)

    def null_pin_path(self) -> Path:
        data = json.loads(json.dumps(PINS))
        data["workers"]["codex"] = None
        path = self.fakes.dir / "pins.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_read_pins_refuses_a_null_pin_and_names_the_workflow(self):
        with self.assertRaises(JobError) as caught:
            install.read_pins(self.null_pin_path())
        self.assertIn("codex", str(caught.exception))
        self.assertIn(WORKFLOW, str(caught.exception))

    def test_the_install_refuses_a_null_pin_with_the_named_reason_and_no_traceback(self):
        env = self.fakes.env(PRESET_JSON=json.dumps(PI_KAGGLE_PRESET), PRESET="custom")
        code, out = run_install(self.fakes, env, self.null_pin_path())
        self.assertEqual(code, 1, out)
        self.assertIn("refused:", out)
        self.assertIn(WORKFLOW, out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("AttributeError", out)

    def test_a_null_pin_is_not_measured_in_route(self):
        data = json.loads(json.dumps(PINS))
        data["workers"]["codex"] = None
        path = self.fakes.dir / "pins.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertNotIn("codex", route.measured_workers(path))


if __name__ == "__main__":
    unittest.main()
