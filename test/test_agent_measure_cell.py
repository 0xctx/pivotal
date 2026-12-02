"""The agent-measure cell (spikes/agent_measure_cell.py) against fake agent CLIs: no network, no key, no real model.

The fake agent is a real subprocess, installed where the install manifest points (PIVOTAL_WORKERS), so the cell's whole path
runs: the spec, the pin, the secret, the endpoint check (injected), the agent call, the patch, the check and the result line.
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import nolive  # noqa: F401  (no test sweeps the live /proc)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spikes"))
sys.path.insert(0, str(ROOT))
import agent_measure_cell as cell  # noqa: E402
from engine import route, workers  # noqa: E402

KAGGLE_KEY = "pivotal-kaggle-fixture-key"  # a fixture value, not a key shape
GEMINI_KEY = "gemini-fixture-key-000"
URL = "https://fixture.example.test"
CATALOG = {"alibaba": [{"sysop_model_id": "qwen3.6-35b-a3b", "serve": {"ctx": 32768}}]}
LINE = re.compile(r"^agent-measure: agent=(\S+) model=(\S+) endpoint=(\S+) seconds=(\d+\.\d\d) applied=(yes|no) "
                  r"check=(yes|no) exit=(\S+)$", re.MULTILINE)  # anchored per line: a word after exit= is no match
LAYOUT = re.compile(r"^layout: .+$", re.MULTILINE)

# One fake agent per behaviour. It runs in the cell's work repository, with the cell's environment, and gets the prompt last.
BODY = '''import json, os, shutil, sys, time
mode = {mode!r}
home = os.environ.get("HOME", "")


def edit(hello):
    os.makedirs("measure", exist_ok=True)
    with open("measure/hello.txt", "w", encoding="utf-8") as fh:
        fh.write(hello)
    with open("seed.txt", encoding="utf-8") as fh:
        seed = fh.read()
    with open("seed.txt", "w", encoding="utf-8") as fh:
        fh.write(seed.replace("alpha", "beta"))


if mode == "dump":
    print("ENV " + json.dumps(sorted(os.environ)))
    cfg = os.path.join(home, ".omp", "agent", "models.yml")
    if os.path.exists(cfg):
        print("OMP_MODELS " + open(cfg, encoding="utf-8").read())
    agent_dir = os.environ.get("PI_CODING_AGENT_DIR", "")
    if agent_dir and os.path.exists(os.path.join(agent_dir, "models.json")):
        print("PI_MODELS " + open(os.path.join(agent_dir, "models.json"), encoding="utf-8").read())
    edit("hello from the cell\\n")
elif mode == "edit":
    edit("hello from the cell\\n")
elif mode == "wrong":
    edit("hi\\n")
elif mode == "symlink":
    edit("hello from the cell\\n")
    os.symlink("/etc/hostname", "measure/link")
elif mode == "poison":
    with open(".git/config", "w", encoding="utf-8") as fh:
        fh.write("[core]\\n\\thooksPath = /nonexistent\\n[diff \\"x\\"]\\n\\tcommand = /bin/false\\n")
    edit("hello from the cell\\n")
elif mode == "dotgit":
    shutil.rmtree(".git")
    os.symlink("/tmp", ".git")
elif mode == "noop":
    pass
elif mode == "exit3":
    sys.exit(3)
elif mode == "sleep":
    time.sleep(60)
sys.exit(0)
'''


def fake_manifest(test, runner: Path, workers_to_bin: dict) -> Path:
    """An install manifest for fake CLIs: one directory per worker, a script named after it, and the digest install writes."""
    entries = {}
    for worker, mode in workers_to_bin.items():
        root = runner / "install" / worker
        root.mkdir(parents=True)
        script = root / worker
        script.write_text(f"#!{sys.executable}\n" + BODY.format(mode=mode), encoding="utf-8")
        script.chmod(0o755)
        entries[worker] = {"root": str(root), "bin": str(script), "digest": workers.digest(root), "runner": "native"}
    manifest = runner / "pivotal-workers.json"
    manifest.write_text(json.dumps({"schema": workers.SCHEMA, "workers": entries}), encoding="utf-8")
    return manifest


class Cell(unittest.TestCase):
    def setUp(self):
        self.runner = Path(tempfile.mkdtemp(prefix="measure-runner-"))
        self.addCleanup(shutil.rmtree, self.runner, True)
        self.scratch = Path(tempfile.mkdtemp(prefix="measure-scratch-"))
        self.addCleanup(shutil.rmtree, self.scratch, True)
        self.out = self.scratch / "out"

    def env(self, manifest: Path, **extra) -> dict:
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "RUNNER_TEMP": str(self.runner),
               workers.MANIFEST_ENV: str(manifest), "PIVOTAL_KAGGLE_URL": URL, "PIVOTAL_KAGGLE_KEY": KAGGLE_KEY,
               "GEMINI_API_KEY": GEMINI_KEY}
        env.update(extra)
        return env

    def run_cell(self, argv_tail, env, *, recheck=lambda _env: "up", agent_seconds=cell.AGENT_SECONDS):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = cell.cli(["measure", *argv_tail, "--out", str(self.out)], dict(env), recheck=recheck,
                            agent_seconds=agent_seconds, catalog=CATALOG)
        return code, buf.getvalue()

    def result(self, text: str) -> dict:
        match = LINE.search(text)
        self.assertIsNotNone(match, text)
        agent, model, endpoint, seconds, applied, check, word = match.groups()
        return {"agent": agent, "model": model, "endpoint": endpoint, "seconds": float(seconds), "applied": applied,
                "check": check, "exit": word}


class ResultLineTest(Cell):
    def test_a_passing_cell_prints_the_fixed_result_line_and_exits_0(self):
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 0, text)
        lines = text.splitlines()
        self.assertGreaterEqual(len(lines), 2, text)
        match = LINE.fullmatch(lines[0])
        self.assertIsNotNone(match, lines[0])
        self.assertEqual(lines[0], f"agent-measure: agent=pi model=qwen3.6-35b-a3b endpoint=kaggle seconds={match.group(4)} "
                                   "applied=yes check=yes exit=ok")
        self.assertRegex(lines[1], LAYOUT)
        got = self.result(text)
        self.assertEqual({key: got[key] for key in ("agent", "model", "endpoint", "applied", "check", "exit")},
                         {"agent": "pi", "model": "qwen3.6-35b-a3b", "endpoint": "kaggle", "applied": "yes", "check": "yes",
                          "exit": "ok"})
        record = json.loads((self.out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(record["spec"], "pi:kaggle/qwen3.6-35b-a3b")
        self.assertTrue((self.out / "patch.diff").read_bytes(), "the patch the agent left is kept for the owner")

    def test_a_wrong_edit_applies_but_does_not_check(self):
        manifest = fake_manifest(self, self.runner, {"omp": "wrong"})
        code, text = self.run_cell(["omp:google/gemini-3.6-flash"], self.env(manifest))
        self.assertEqual(code, 1, text)
        got = self.result(text)
        self.assertEqual((got["endpoint"], got["applied"], got["check"], got["exit"]), ("google", "yes", "no", "ok"))

    def test_an_agent_that_changes_nothing_is_not_applied(self):
        manifest = fake_manifest(self, self.runner, {"omp": "noop"})
        code, text = self.run_cell(["omp:google/gemini-3.6-flash"], self.env(manifest))
        self.assertEqual(code, 1, text)
        got = self.result(text)
        self.assertEqual((got["applied"], got["check"]), ("no", "no"))

    def test_an_exit_status_is_the_error_word_and_the_cell_does_not_pass(self):
        manifest = fake_manifest(self, self.runner, {"pi": "exit3"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 1, text)
        self.assertEqual(self.result(text)["exit"], "error:3")

    def test_an_agent_over_its_cap_is_killed_and_reported_as_timeout(self):
        manifest = fake_manifest(self, self.runner, {"omp": "sleep"})
        started = time.monotonic()
        code, text = self.run_cell(["omp:google/gemini-3.6-flash"], self.env(manifest), agent_seconds=1)
        self.assertEqual(code, 1, text)
        self.assertEqual(self.result(text)["exit"], "timeout")
        self.assertLess(time.monotonic() - started, 30, "the sleeping agent's group is killed, not waited for")

    def test_a_symlink_in_the_agent_edit_is_never_checked(self):
        manifest = fake_manifest(self, self.runner, {"pi": "symlink"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 1, text)
        self.assertEqual(self.result(text)["check"], "no")

    def test_an_agent_that_plants_its_own_git_config_is_reset_and_the_patch_still_checks(self):
        manifest = fake_manifest(self, self.runner, {"pi": "poison"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 0, text)
        self.assertEqual((self.result(text)["applied"], self.result(text)["check"]), ("yes", "yes"))

    def test_a_git_directory_the_agent_replaced_gives_no_patch(self):
        manifest = fake_manifest(self, self.runner, {"pi": "dotgit"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 1, text)
        self.assertEqual((self.result(text)["applied"], self.result(text)["check"]), ("no", "no"))


class EndpointTest(Cell):
    def test_an_endpoint_that_is_down_is_measured_without_any_call(self):
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest), recheck=lambda _e: "down")
        self.assertEqual(code, 1, text)
        got = self.result(text)
        self.assertEqual((got["exit"], got["applied"], got["check"], got["seconds"]), ("endpoint_down", "no", "no", 0.0))
        self.assertFalse((self.out / "agent.log").exists(), "no agent was started")

    def test_a_key_the_endpoint_refuses_is_rejected_token(self):
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest), recheck=lambda _e: "unauthorized")
        self.assertEqual(self.result(text)["exit"], "rejected_token", text)

    def test_the_endpoint_check_gets_only_the_kaggle_url_and_key(self):
        seen = {}
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})

        def recheck(env):
            seen.update(env)
            return "down"

        self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest), recheck=recheck)
        self.assertEqual(seen, {"PIVOTAL_KAGGLE_URL": URL, "PIVOTAL_KAGGLE_KEY": KAGGLE_KEY})


class SecretAndLayoutTest(Cell):
    def test_the_agent_gets_the_one_door_secret_and_no_other(self):
        manifest = fake_manifest(self, self.runner, {"pi": "dump"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 0, text)
        log = (self.out / "agent.log").read_text(encoding="utf-8")
        names = json.loads(re.search(r"ENV (\[.*\])", log).group(1))
        self.assertIn("PIVOTAL_KAGGLE_KEY", names)
        self.assertNotIn("GEMINI_API_KEY", names, "another door's secret never reaches the call")
        self.assertNotIn("RUNNER_TEMP", names)
        self.assertIn("DISABLE_AUTOUPDATER", names)
        self.assertNotIn(KAGGLE_KEY, text, "a key value is never printed")
        self.assertNotIn(KAGGLE_KEY, (self.out / "result.json").read_text(encoding="utf-8"))

    def test_pi_on_kaggle_reads_its_models_json_with_the_key_by_name(self):
        manifest = fake_manifest(self, self.runner, {"pi": "dump"})
        code, text = self.run_cell(["pi:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 0, text)
        log = (self.out / "agent.log").read_text(encoding="utf-8")
        models = json.loads(log.split("PI_MODELS ", 1)[1])
        provider = models["providers"]["kaggle"]
        self.assertEqual(provider["baseUrl"], "https://fixture.example.test/v1")
        self.assertEqual(provider["apiKey"], "$PIVOTAL_KAGGLE_KEY")
        self.assertIn("pi-agent-dir (models.json)", text)

    def test_omp_on_kaggle_writes_its_models_yml_under_home_and_says_the_layout_is_unmeasured(self):
        manifest = fake_manifest(self, self.runner, {"omp": "dump"})
        code, text = self.run_cell(["omp:kaggle/qwen3.6-35b-a3b"], self.env(manifest))
        self.assertEqual(code, 0, text)
        log = (self.out / "agent.log").read_text(encoding="utf-8")
        document = json.loads(log.split("OMP_MODELS ", 1)[1])
        self.assertEqual(document["providers"]["kaggle"]["apiKey"], "$PIVOTAL_KAGGLE_KEY")
        self.assertIn("omp-home-models-yml (UNMEASURED layout)", text)


class RefusalTest(Cell):
    """Each refusal is loud, exits 2, and happens before the out directory exists: no call is made."""

    def refused(self, argv_tail, env):
        code, text = self.run_cell(argv_tail, env)
        self.assertEqual(code, 2, text)
        self.assertIn("refused:", text)
        self.assertFalse(self.out.exists(), "no out directory, so no call was made")
        return text

    def test_an_unknown_agent_is_refused(self):
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        self.refused(["grokk:openai/gpt-x"], self.env(manifest))

    def test_a_spec_that_is_not_a_route_entry_is_refused(self):
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        self.refused(["pi:kaggle/"], self.env(manifest))
        self.refused(["pi:kaggle/bad model"], self.env(manifest))

    def test_a_door_the_worker_cannot_use_is_refused(self):
        manifest = fake_manifest(self, self.runner, {"pi-go": "edit"})
        self.refused(["pi-go:kaggle/qwen3.6-35b-a3b"], self.env(manifest))

    def test_a_null_pin_is_refused_before_any_call(self):  # codex is `unavailable`: the manifest holds no entry for it
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        text = self.refused(["codex:openai/gpt-x"], self.env(manifest, OPENAI_API_KEY="openai-fixture-key-000"))
        self.assertIn("no pin", text)

    def test_no_manifest_is_refused(self):
        self.refused(["pi:kaggle/qwen3.6-35b-a3b"], self.env(self.runner / "absent.json"))

    def test_a_door_with_no_secret_is_refused(self):
        manifest = fake_manifest(self, self.runner, {"omp": "edit"})
        env = self.env(manifest)
        del env["GEMINI_API_KEY"]
        text = self.refused(["omp:google/gemini-3.6-flash"], env)
        self.assertIn("GEMINI_API_KEY", text)

    def test_a_kaggle_model_the_catalog_does_not_serve_is_refused(self):
        manifest = fake_manifest(self, self.runner, {"pi": "edit"})
        self.refused(["pi:kaggle/not-in-the-catalog"], self.env(manifest))


class PinAndPresetTest(Cell):
    def test_the_install_step_pins_nothing_for_an_unavailable_agent_and_the_cell_refuses(self):
        env = {"PATH": "/usr/bin:/bin", "RUNNER_TEMP": str(self.runner)}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cell.install_step("codex:openai/gpt-x", env), 0)
        self.assertIn("codex not installed", buf.getvalue())
        manifest = json.loads((self.runner / "pivotal-workers.json").read_text(encoding="utf-8"))
        self.assertNotIn("codex", manifest["workers"])

    def test_the_preset_the_install_reads_is_a_valid_route_preset(self):
        for spec in ("pi:kaggle/qwen3.6-35b-a3b", "omp:google/gemini-3.6-flash"):
            preset = route.parse_preset(cell.preset_for(route.parse_entry(spec)))
            self.assertEqual(preset.tiers["build"][0].spec, spec)

    def test_an_agent_that_is_not_an_entry_is_refused_by_parse(self):
        with self.assertRaises(cell.Refused):
            cell.parse("omp:google/")


class PatchAndTreeTest(unittest.TestCase):
    def test_a_patch_over_the_cap_is_not_applied(self):
        scratch = Path(tempfile.mkdtemp(prefix="measure-cap-"))
        self.addCleanup(shutil.rmtree, scratch, True)
        home = scratch / "home"
        home.mkdir()
        self.assertIsNone(cell.apply_patch(b"x" * (cell.common.MAX_PATCH_BYTES + 1), scratch, home))
        self.assertIsNone(cell.apply_patch(b"", scratch, home))

    def test_a_tree_with_an_extra_file_or_a_symlink_or_wrong_content_fails_the_check(self):
        root = Path(tempfile.mkdtemp(prefix="measure-tree-"))
        self.addCleanup(shutil.rmtree, root, True)
        (root / "seed.txt").write_text("beta\n", encoding="utf-8")
        (root / "measure").mkdir()
        (root / "measure" / "hello.txt").write_text("hello from the cell\n", encoding="utf-8")
        self.assertTrue(cell.check_tree(root))
        (root / "extra.txt").write_text("x", encoding="utf-8")
        self.assertFalse(cell.check_tree(root))
        (root / "extra.txt").unlink()
        (root / "measure" / "hello.txt").unlink()
        os.symlink("/etc/hostname", root / "measure" / "hello.txt")
        self.assertFalse(cell.check_tree(root))
        (root / "measure" / "hello.txt").unlink()
        (root / "measure" / "hello.txt").write_text("hi\n", encoding="utf-8")
        self.assertFalse(cell.check_tree(root))
        (root / "measure" / "hello.txt").write_bytes(b"\xff\xfe hello from the cell\n")  # a binary file: no match, not a crash
        self.assertFalse(cell.check_tree(root))


if __name__ == "__main__":
    unittest.main()
