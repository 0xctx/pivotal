import contextlib
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spikes"))
sys.path.insert(0, str(ROOT / "kaggle"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kaggle_probe  # noqa: E402
import probe_fixture  # noqa: E402
import probes  # noqa: E402

KEY = "test-key-123"


class FakeServe(BaseHTTPRequestHandler):
    """Answers 503 on /v1/models for the first `not_ready` polls, then 200."""

    not_ready = 0
    polls = 0

    def log_message(self, *args):
        pass

    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self):
        return self.headers.get("Authorization") == f"Bearer {KEY}"

    def do_GET(self):
        if not self._authorised():
            return self._send(401, {"error": "bad key"})
        if self.path == "/v1/models":
            FakeServe.polls += 1
            if FakeServe.polls <= FakeServe.not_ready:
                return self._send(503, {"error": "loading"})
            return self._send(200, {"data": [{"id": "fake"}]})
        self._send(404, {})

    def do_POST(self):
        if not self._authorised():
            return self._send(401, {"error": "bad key"})
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        if self.path == "/v1/chat/completions":
            return self._send(200, {"usage": {"completion_tokens": 40}})
        self._send(404, {})


class KaggleProbeTest(unittest.TestCase):
    def setUp(self):
        FakeServe.not_ready = 2
        FakeServe.polls = 0
        self.server = HTTPServer(("127.0.0.1", 0), FakeServe)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_wait_healthy_counts_polls_until_200(self):
        ticks = iter([0.0, 5.0, 10.0, 15.0])
        seconds = kaggle_probe.wait_healthy(
            self.base, KEY, timeout=60, poll=5.0,
            clock=lambda: next(ticks), sleep=lambda _s: None,
        )
        self.assertEqual(seconds, 15.0)
        self.assertEqual(FakeServe.polls, 3)

    def test_wait_healthy_times_out(self):
        FakeServe.not_ready = 10**6
        ticks = iter([0.0, 5.0, 10.0, 15.0])
        with self.assertRaises(TimeoutError):
            kaggle_probe.wait_healthy(
                self.base, KEY, timeout=10, poll=5.0,
                clock=lambda: next(ticks), sleep=lambda _s: None,
            )

    def test_wrong_key_fails_at_once(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            kaggle_probe.wait_healthy(
                self.base, "wrong", timeout=60, poll=5.0,
                clock=lambda: 0.0, sleep=lambda _s: None,
            )
        self.assertEqual(ctx.exception.code, 401)
        self.assertEqual(FakeServe.polls, 0)

    def test_measure_divides_reported_tokens_by_request_time(self):
        ticks = iter([100.0, 104.0])
        result = kaggle_probe.measure(
            self.base, KEY, "fake", 64, clock=lambda: next(ticks),
        )
        self.assertEqual(result, {"completion_tokens": 40, "seconds": 4.0, "tok_s": 10.0})

    def test_main_reads_key_from_named_env_var_and_prints_json(self):
        out = []
        with mock.patch.dict(os.environ, {"SPIKE_TEST_KEY": KEY}), \
                mock.patch("builtins.print", side_effect=lambda s: out.append(s)), \
                mock.patch.object(kaggle_probe, "wait_healthy", return_value=12.3), \
                mock.patch.object(kaggle_probe, "measure", return_value={"completion_tokens": 40, "seconds": 4.0, "tok_s": 10.0}):
            code = kaggle_probe.main(["--base-url", self.base, "--key-env", "SPIKE_TEST_KEY", "--model", "fake"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out[0]), {
            "model": "fake", "time_to_healthy_s": 12.3,
            "completion_tokens": 40, "seconds": 4.0, "tok_s": 10.0,
        })
        self.assertNotIn(KEY, out[0])

    def test_main_refuses_when_key_env_is_unset(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("sys.stderr"):
            code = kaggle_probe.main(["--base-url", self.base, "--key-env", "SPIKE_MISSING", "--model", "fake"])
        self.assertEqual(code, 2)


def fake_vram():
    """Two GPUs, the first one holding a model: what nvidia-smi reports, in GB, by physical index."""
    return {0: 13.4, 1: 0.0}


class ProbeRunTest(unittest.TestCase):
    """The probe against a fake llama-server (a real subprocess). Each test names the mutant it is red against."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="probe-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.llama = probe_fixture.make_llama(self.dir)
        self.gguf = probe_fixture.make_gguf(self.dir)
        self.out = pathlib.Path(self.dir) / "result.json"
        self.pins = json.loads((ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        self.started = []
        self.addCleanup(self._stop_every_server)

    def _stop_every_server(self):
        for proc in self.started:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def probe(self, **changes):
        kwargs = dict(candidate=probe_fixture.candidate(size=self.gguf.stat().st_size), gguf=self.gguf,
                      llama=self.llama, run_id="123456", out=self.out, pins=self.pins, ladder=(32768, 16384),
                      timeout=20, poll=0.05, sampler=fake_vram, on_start=self.started.append)
        kwargs.update(changes)
        return kaggle_probe.run_probe(**kwargs)

    def test_a_complete_probe_writes_one_result_that_validates(self):  # mutant: the concurrency-4 run is dropped
        result = self.probe()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(probes.validate_result(result), [])
        self.assertEqual(json.loads(self.out.read_text(encoding="utf-8")), result)
        self.assertEqual(set(result["tok_s"]), {"1", "2", "4"})
        self.assertEqual(result["largest_ctx_started"], 32768)

    def test_a_result_with_a_missing_tok_s_field_does_not_validate(self):  # mutant: the validator ignores the tok/s keys
        result = probe_fixture.complete_result()
        self.assertEqual(probes.validate_result(result), [])
        del result["tok_s"]["4"]
        self.assertTrue(probes.validate_result(result))

    def test_a_result_with_an_extra_key_or_a_gpu_list_of_the_wrong_length_does_not_validate(self):  # mutant: no length check
        self.assertTrue(probes.validate_result(probe_fixture.complete_result(api_key="x")))
        self.assertTrue(probes.validate_result(probe_fixture.complete_result(gpus=2, shape="split")))

    def test_a_failed_result_names_its_step_and_validates(self):
        failed = {key: value for key, value in probe_fixture.complete_result().items()
                  if key in probes.FAILED_KEYS}
        failed.update(status="failed", failed_step="prompt 32768", reason="exceed_context_size_error")
        self.assertEqual(probes.validate_result(failed), [])

    def test_the_key_is_in_no_result_no_output_and_no_argv(self):  # mutant: the result carries the key
        key_log = pathlib.Path(self.dir) / "key.log"
        start_log = pathlib.Path(self.dir) / "start.log"
        candidate = probe_fixture.candidate(size=self.gguf.stat().st_size)
        catalog = pathlib.Path(self.dir) / "catalog.json"
        catalog.write_text(json.dumps({"probe_candidates": [candidate], "probes": []}), encoding="utf-8")
        env = {"FAKE_KEY_LOG": str(key_log), "FAKE_START_LOG": str(start_log)}
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(stdout):
            code = kaggle_probe.probe_main(
                ["--candidate", "T1", "--gguf", str(self.gguf), "--llama-server", str(self.llama),
                 "--run-id", "123456", "--out", str(self.out), "--catalog", str(catalog),
                 "--pins", str(ROOT / "kaggle" / "pins.json"), "--ladder", "32768", "--timeout", "20"],
                sampler=fake_vram)
        self.assertEqual(code, 0)
        key = key_log.read_text(encoding="utf-8").strip()
        self.assertTrue(len(key) >= 20)
        self.assertNotIn(key, stdout.getvalue())
        self.assertNotIn(key, self.out.read_text(encoding="utf-8"))
        self.assertNotIn(key, start_log.read_text(encoding="utf-8"))

    def test_the_server_is_stopped_when_the_probe_is_done(self):  # mutant: the stop in the finally is removed
        self.probe()
        self.assertTrue(self.started)
        for proc in self.started:
            self.assertIsNotNone(proc.poll(), "a llama-server is still running after the probe finished")

    def test_the_largest_context_that_starts_is_the_one_recorded(self):  # mutant: the ladder is tried smallest first
        with mock.patch.dict(os.environ, {"FAKE_MAX_SLOT_CTX": "32768"}):
            result = self.probe(ladder=(65536, 32768, 16384))
        self.assertEqual(result["largest_ctx_started"], 32768)
        self.assertEqual(result["ctx_attempts"], [{"ctx": 65536, "started": False}, {"ctx": 32768, "started": True}])
        self.assertEqual(result["status"], "complete")

    def test_a_llama_server_that_is_not_the_pinned_build_is_refused_before_any_start(self):  # mutant: check_pin is skipped
        for version in ("version: 11559 (8642541b)", "version: 11960 (00000000)", "no version here"):
            with mock.patch.dict(os.environ, {"FAKE_LLAMA_VERSION": version}), self.assertRaises(kaggle_probe.ProbeRefused):
                self.probe()
        self.assertEqual(self.started, [])
        self.assertFalse(self.out.exists())

    def test_a_gguf_that_is_not_the_catalog_file_is_refused_before_any_start(self):  # mutant: check_gguf is skipped
        size = self.gguf.stat().st_size
        with self.assertRaises(kaggle_probe.ProbeRefused):
            self.probe(candidate=probe_fixture.candidate(size=size + 1))
        with self.assertRaises(kaggle_probe.ProbeRefused):
            self.probe(candidate=probe_fixture.candidate(size=size, name="Other.gguf"))
        self.assertEqual(self.started, [])
        self.assertFalse(self.out.exists())

    def test_shape_single_pins_the_probe_to_gpu_zero_and_split_leaves_both_visible(self):  # mutant: shape is ignored
        start_log = pathlib.Path(self.dir) / "start.log"
        with mock.patch.dict(os.environ, {"FAKE_START_LOG": str(start_log)}):
            self.probe()
            os.environ.pop("CUDA_VISIBLE_DEVICES", None)
            result = self.probe(candidate=probe_fixture.candidate(size=self.gguf.stat().st_size, shape="split"),
                                sampler=lambda: {0: 13.4, 1: 12.9})
        lines = [json.loads(line) for line in start_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines[0]["cuda"], "0")
        self.assertIsNone(lines[-1]["cuda"])
        self.assertEqual(result["gpus"], 2)
        self.assertEqual(len(result["vram_gb_per_gpu"]), 2)

    def test_a_32k_prompt_that_does_not_start_is_a_failed_result_not_a_complete_one(self):  # mutant: the failure is swallowed
        with mock.patch.dict(os.environ, {"FAKE_MAX_SLOT_CTX": "16384"}):
            result = self.probe(ladder=(16384,))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failed_step"], "prompt 32768")
        self.assertEqual(result["largest_ctx_started"], 16384)
        self.assertEqual(probes.validate_result(result), [])

    def test_the_tool_call_is_valid_only_for_a_correct_read_file_call(self):  # mutant: tool_call is always valid
        self.assertTrue(self.probe()["tool_call"]["valid"])
        with mock.patch.dict(os.environ, {"FAKE_TOOL": "bad"}):
            result = self.probe()
        self.assertEqual(result["status"], "complete")
        self.assertFalse(result["tool_call"]["valid"])

    def test_the_verdict_format_is_checked_by_the_engines_parse(self):  # mutant: the engine's parse is skipped
        self.assertTrue(self.probe()["verdict_format"]["valid"])
        with mock.patch.dict(os.environ, {"FAKE_VERDICT": "bad"}):
            result = self.probe()
        self.assertFalse(result["verdict_format"]["valid"])
        self.assertEqual(result["verdict_format"]["reason"], "no_verdict")

    def test_a_verdict_reply_that_is_not_utf8_text_is_a_failed_verdict_format_step_not_an_escape(self):  # mutant I3: the encode is not wrapped
        with mock.patch.dict(os.environ, {"FAKE_VERDICT": "surrogate"}):
            result = self.probe()  # must return, not raise UnicodeEncodeError out of run_probe
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failed_step"], "verdict_format")
        self.assertTrue(result["reason"].startswith("verdict_format: "), result["reason"])
        self.assertEqual(probes.validate_result(result), [])
        self.assertEqual(json.loads(self.out.read_text(encoding="utf-8")), result)
        for proc in self.started:
            self.assertIsNotNone(proc.poll(), "a llama-server is still running after a failed probe")

    def test_the_build_test_needs_the_typo_fixed_by_one_edit(self):  # mutant: build_test is always valid
        self.assertTrue(self.probe()["build_test"]["valid"])
        with mock.patch.dict(os.environ, {"FAKE_EDIT": "bad"}):
            result = self.probe()
        self.assertFalse(result["build_test"]["valid"])

    def test_a_vram_sample_that_fails_is_a_failed_step_not_a_zero(self):  # mutant: a failed sample is recorded as 0 GB
        def broken():
            raise kaggle_probe.ProbeError("vram: nvidia-smi is not on PATH")

        result = self.probe(sampler=broken)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failed_step"], "vram")
        self.assertIn("nvidia-smi", result["reason"])  # the reason is the failed sample, not a 0 GB reading

    def test_a_gpu_that_holds_no_model_is_a_failed_step_not_a_complete_result(self):  # mutant: a 0 GB reading is kept
        result = self.probe(sampler=lambda: {0: 0.0, 1: 0.0})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failed_step"], "vram")
        self.assertEqual(probes.validate_result(result), [])

    def test_without_nvidia_smi_the_sampler_refuses_and_names_it(self):  # mutant: the missing tool reads as 0 GB
        with mock.patch.dict(os.environ, {"PATH": self.dir}), self.assertRaisesRegex(kaggle_probe.ProbeError, "nvidia-smi"):
            kaggle_probe.sample_vram_gb()

    def test_the_cli_exit_codes_are_0_complete_1_failed_2_refused(self):  # mutant: a failed run exits 0
        catalog = pathlib.Path(self.dir) / "catalog.json"
        candidate = probe_fixture.candidate(size=self.gguf.stat().st_size)
        catalog.write_text(json.dumps({"probe_candidates": [candidate], "probes": []}), encoding="utf-8")
        base = ["--candidate", "T1", "--gguf", str(self.gguf), "--llama-server", str(self.llama),
                "--run-id", "123456", "--out", str(self.out), "--catalog", str(catalog),
                "--pins", str(ROOT / "kaggle" / "pins.json"), "--timeout", "20"]
        with mock.patch.dict(os.environ, {"FAKE_MAX_SLOT_CTX": "16384"}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(kaggle_probe.probe_main(base + ["--ladder", "16384"], sampler=fake_vram), 1)
        with mock.patch.dict(os.environ, {"FAKE_LLAMA_VERSION": "version: 1 (abc)"}), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(kaggle_probe.probe_main(base + ["--ladder", "32768"], sampler=fake_vram), 2)
        self.out.unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(kaggle_probe.probe_main(base + ["--ladder", "32768"], sampler=fake_vram), 0)


class ProbeCatalogRuleTest(unittest.TestCase):
    """A candidate is MEASURED only from a complete result with its run id (the rule test_catalog and render hold)."""

    def test_a_measured_candidate_with_no_run_id_is_a_problem(self):  # mutant: measured_problems ignores the run id
        entry = {"candidate": "A", "status": "measured", "kaggle_run_id": None}
        problems = probes.measured_problems(entry, [probe_fixture.complete_result()])
        self.assertTrue(problems)
        self.assertIn("run id", problems[0])

    def test_a_result_for_another_candidate_or_run_does_not_measure_this_one(self):  # mutant: any result matches
        entry = {"candidate": "A", "status": "measured", "kaggle_run_id": "123456"}
        self.assertEqual(probes.measured_problems(entry, [probe_fixture.complete_result("A", "123456")]), [])
        self.assertTrue(probes.measured_problems(entry, [probe_fixture.complete_result("B", "123456")]))
        self.assertTrue(probes.measured_problems(entry, [probe_fixture.complete_result("A", "999")]))

    def test_a_failed_result_with_the_run_id_does_not_measure_the_candidate(self):  # mutant: the status is not checked
        entry = {"candidate": "A", "status": "measured", "kaggle_run_id": "123456"}
        failed = {key: value for key, value in probe_fixture.complete_result().items() if key in probes.FAILED_KEYS}
        failed.update(status="failed", failed_step="vram", reason="no GPU")
        self.assertTrue(probes.measured_problems(entry, [failed]))

    def test_a_result_without_a_valid_kaggle_run_id_does_not_validate(self):  # mutant M1: the run-id check is removed
        for run_id in (None, "", "has a space", "x" * 65, 123456):
            problems = probes.validate_result(probe_fixture.complete_result(run_id=run_id))
            self.assertTrue(problems, repr(run_id))
            self.assertIn("kaggle_run_id is missing or malformed", problems, repr(run_id))

    def test_a_failed_result_without_a_kaggle_run_id_does_not_validate(self):  # mutant M1: the check runs for complete results only
        failed = {key: value for key, value in probe_fixture.complete_result().items() if key in probes.FAILED_KEYS}
        failed.update(status="failed", failed_step="vram", reason="no GPU", kaggle_run_id=None)
        self.assertIn("kaggle_run_id is missing or malformed", probes.validate_result(failed))

    def test_a_result_with_no_kaggle_run_id_key_does_not_validate(self):  # mutant M1: the key is not required
        result = probe_fixture.complete_result()
        del result["kaggle_run_id"]
        problems = probes.validate_result(result)
        self.assertIn("missing keys: kaggle_run_id", problems)
        self.assertIn("kaggle_run_id is missing or malformed", problems)

    def test_probe_candidate_refuses_a_duplicate_or_an_unknown_name(self):  # mutant M4: the one-match check is loosened
        one = {"candidate": "P1", "model_id": "a"}
        self.assertIs(probes.probe_candidate({"probe_candidates": [one]}, "P1"), one)
        with self.assertRaises(ValueError):
            probes.probe_candidate({"probe_candidates": [one, dict(one)]}, "P1")
        with self.assertRaises(ValueError):
            probes.probe_candidate({"probe_candidates": [one]}, "P9")
        with self.assertRaises(ValueError):
            probes.probe_candidate({}, "P1")

    def test_the_result_must_carry_the_pinned_llama_cpp_commit(self):  # mutant: the commit is not compared
        entry = {"candidate": "A", "status": "measured", "kaggle_run_id": "123456"}
        pins = {"llama_cpp": {"tag": "b11960", "commit": probe_fixture.PINNED_COMMIT, "sha256": "f" * 64}}
        other = probe_fixture.complete_result(commit="0" * 40)
        self.assertTrue(probes.measured_problems(entry, [other], pins))



class DuoResultRuleTest(unittest.TestCase):
    """A duo result: one JSON, two member single results, and the rule that a duo's members are measured only through it."""

    def setUp(self):
        self.pins = json.loads((ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        self.pins["llama_cpp"]["commit"] = probe_fixture.PINNED_COMMIT

    def entry(self, candidate, run_id="123456", status="measured"):
        return {"candidate": candidate, "status": status, "kaggle_run_id": run_id if status == "measured" else None,
                "model_id": f"fake-{candidate.lower()}-model", "shape": "single"}

    def catalog(self, duo=None, extra=()):
        probes_list = [] if duo is None else [duo]
        return {"probe_candidates": [self.entry("A"), self.entry("B"), *extra], "probes": probes_list}

    def test_a_complete_duo_validates(self):  # mutant: validate_result ignores the duo kind and rejects the keys
        self.assertEqual(probes.validate_result(probe_fixture.complete_duo()), [])

    def test_a_failed_duo_with_a_failed_member_validates(self):  # mutant: a failed member is refused in a failed duo
        self.assertEqual(probes.validate_result(probe_fixture.failed_duo()), [])

    def test_a_complete_duo_needs_both_members_complete(self):  # mutant: the member status is not checked
        result = probe_fixture.complete_duo()
        result["members"][1] = probe_fixture.failed_member("B")
        self.assertIn("a complete duo needs both members complete", probes.validate_duo(result))

    def test_a_complete_duo_needs_the_concurrent_phase_and_the_proxy_checks(self):  # mutant: complete ignores concurrent
        without = probe_fixture.complete_duo()
        del without["concurrent"]
        self.assertTrue(probes.validate_result(dict(without, status="complete")))
        unproven = probe_fixture.complete_duo(proxy={"key_refused": True, "unknown_model_refused": False})
        self.assertTrue(any("proxy" in p for p in probes.validate_result(unproven)))

    def test_the_members_must_be_the_duos_pair_in_order_under_one_run_and_commit(self):  # mutant: members are not paired
        swapped = probe_fixture.complete_duo()
        swapped["members"].reverse()
        self.assertTrue(any("is not A" in p for p in probes.validate_result(swapped)))
        other_run = probe_fixture.complete_duo()
        other_run["members"][0]["kaggle_run_id"] = "999999"
        self.assertTrue(any("another Kaggle run id" in p for p in probes.validate_result(other_run)))
        other_commit = probe_fixture.complete_duo()
        other_commit["members"][1]["llama_cpp"]["commit"] = "0" * 40
        self.assertTrue(any("another llama.cpp build" in p for p in probes.validate_result(other_commit)))

    def test_a_duo_of_one_candidate_or_a_split_member_does_not_validate(self):  # mutant: the pair or the shape is unchecked
        self.assertTrue(probes.validate_result(probe_fixture.complete_duo("A", "A")))
        split = probe_fixture.complete_duo()
        split["members"][0]["shape"], split["members"][0]["gpus"] = "split", 2
        self.assertTrue(any("single-GPU" in p for p in probes.validate_result(split)))

    def test_a_failed_duo_names_its_step_and_takes_no_extra_keys(self):  # mutant: failed_step is optional
        result = probe_fixture.failed_duo(step="")
        self.assertTrue(probes.validate_result(result))
        self.assertEqual(probes.validate_result(dict(probe_fixture.complete_duo(), kaggle_key="x")), [
            "unknown keys: kaggle_key"])

    def test_a_duo_measures_both_members_when_it_is_complete(self):  # mutant: measured_members ignores complete duos
        duo = probe_fixture.complete_duo()
        self.assertEqual(probes.measured_problems(self.entry("A"), [duo], self.pins), [])
        self.assertEqual(probes.measured_problems(self.entry("B"), [duo], self.pins), [])

    def test_a_failed_duo_measures_neither_member(self):  # mutant: a failed duo's complete member is still measured
        duo = probe_fixture.failed_duo()
        self.assertTrue(probes.measured_problems(self.entry("A"), [duo], self.pins))

    def test_a_member_measured_under_another_run_does_not_count(self):  # mutant: the run id is not compared
        duo = probe_fixture.complete_duo(run_id="654321")
        self.assertTrue(probes.measured_problems(self.entry("A", "123456"), [duo], self.pins))

    def test_the_catalog_accepts_two_members_measured_under_one_complete_duo(self):  # mutant: the one-candidate rule is kept
        cat = self.catalog(probe_fixture.complete_duo())
        self.assertEqual(probes.check_catalog(cat, self.pins), [])

    def test_a_third_candidate_under_a_duo_run_is_refused(self):  # mutant: a duo's run accepts any candidate
        cat = self.catalog(probe_fixture.complete_duo(), extra=(self.entry("C", "123456"),))
        problems = probes.check_catalog(cat, self.pins)
        self.assertIn("are measured on Kaggle run id 123456, a duo's run that is not theirs", " ".join(problems))

    def test_two_candidates_under_one_run_without_a_complete_duo_are_refused(self):  # mutant: the duo exemption is unconditional
        cat = self.catalog(probe_fixture.failed_duo())
        self.assertIn("one candidate per session", " ".join(probes.check_catalog(cat, self.pins)))

    def test_a_measured_member_with_no_complete_duo_is_a_problem_in_the_catalog(self):  # mutant: members measured with no duo
        cat = self.catalog()
        self.assertTrue(probes.check_catalog(cat, self.pins))

    def test_a_malformed_member_of_a_duo_is_refused_by_the_catalog(self):  # mutant: check_catalog does not validate duos
        bad = probe_fixture.complete_duo()
        bad["members"][0]["tok_s"] = {"1": 1.0}
        self.assertTrue(probes.check_catalog(self.catalog(bad), self.pins))


def duo_candidate(name, size):
    """A probe candidate for one duo member: its own name, model id and file, in the catalog's single shape."""
    cand = probe_fixture.candidate(size=size, shape="single", name=f"Fake-{name}.gguf")
    cand.update(candidate=name, model_id=f"fake-{name.lower()}-model")
    return cand


def fake_duo_vram():
    """Both T4s hold a model: what nvidia-smi reports for a duo, in GB, by physical index."""
    return {0: 13.4, 1: 13.1}


class DuoRunTest(unittest.TestCase):
    """The duo probe against two fake llama-servers (real subprocesses) behind the real proxy. Each test names its mutant."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="probe-duo-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.llama = probe_fixture.make_llama(self.dir)
        self.ggufs = {name: probe_fixture.make_gguf(self.dir, name=f"Fake-{name}.gguf", size=1024) for name in ("A", "B")}
        self.cands = [duo_candidate("A", 1024), duo_candidate("B", 1024)]
        self.out = pathlib.Path(self.dir) / "duo.json"
        self.pins = json.loads((ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        self.pins["llama_cpp"]["commit"] = probe_fixture.PINNED_COMMIT
        self.started = []
        self.addCleanup(self._stop_every_server)
        self.start_log = pathlib.Path(self.dir) / "starts.jsonl"
        self.key_log = pathlib.Path(self.dir) / "keys.txt"

    def _stop_every_server(self):
        for proc in self.started:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def duo(self, cands=None, ggufs=None, **changes):
        kwargs = dict(candidates=cands or self.cands, ggufs=ggufs or [self.ggufs["A"], self.ggufs["B"]],
                      llama=self.llama, run_id="123456", out=self.out, pins=self.pins, ladder=(32768, 16384),
                      timeout=20, poll=0.05, sampler=fake_duo_vram, on_start=self.started.append)
        kwargs.update(changes)
        return kaggle_probe.run_duo(**kwargs)

    def test_a_complete_duo_writes_one_result_with_both_members_and_the_proxy_checks(self):  # mutant: the proxy phase is dropped
        with mock.patch.dict(os.environ, {"FAKE_START_LOG": str(self.start_log), "FAKE_KEY_LOG": str(self.key_log)}):
            result = self.duo()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(probes.validate_result(result), [])
        self.assertEqual([m["candidate"] for m in result["members"]], ["A", "B"])
        self.assertTrue(all(m["status"] == "complete" for m in result["members"]))
        self.assertEqual([m["vram_gb_per_gpu"] for m in result["members"]], [[13.4], [13.1]])
        self.assertEqual(result["proxy"], {"key_refused": True, "unknown_model_refused": True})
        self.assertGreater(result["concurrent"]["tok_s"], 0)
        self.assertEqual(set(result["concurrent"]["completion_tokens"]), {"A", "B"})
        self.assertEqual(json.loads(self.out.read_text(encoding="utf-8")), result)  # ONE JSON, written where --out says

    def test_each_member_runs_on_its_own_gpu_with_its_own_log(self):  # mutant: both members are pinned to GPU 0
        with mock.patch.dict(os.environ, {"FAKE_START_LOG": str(self.start_log)}):
            self.duo()
        cuda = [json.loads(line)["cuda"] for line in self.start_log.read_text().splitlines()]
        self.assertIn("0", cuda)
        self.assertIn("1", cuda)

    def test_each_backend_is_started_with_the_alias_of_its_own_model_and_the_single_probe_is_not(self):  # mutant: no --alias
        with mock.patch.dict(os.environ, {"FAKE_START_LOG": str(self.start_log)}):
            self.duo()
        starts = [json.loads(line) for line in self.start_log.read_text().splitlines()]
        aliases = {s["cuda"]: s["argv"][s["argv"].index("--alias") + 1] for s in starts}
        self.assertEqual(aliases, {"0": "fake-a-model", "1": "fake-b-model"})
        single = kaggle_probe.server_argv(self.llama, self.ggufs["A"], 8080, self.dir + "/key", 32768)
        self.assertNotIn("--alias", single)

    def test_a_swapped_route_fails_the_duo_at_the_routing_step_and_a_normal_duo_completes(self):  # mutant: the reply's model is not checked
        real_make_proxy = kaggle_probe.lifecycle.make_proxy

        def swapped(key, served, healthy, port=0):  # the proxy sends member A's request to B's backend, and B's to A's
            first, second = (cand["model_id"] for cand in self.cands)
            return real_make_proxy(key, {first: served[second], second: served[first]}, healthy, port=port)

        with mock.patch.object(kaggle_probe.lifecycle, "make_proxy", side_effect=swapped):
            swapped_result = self.duo()
        self.assertEqual(swapped_result["status"], "failed")
        self.assertEqual(swapped_result["failed_step"], "routing")
        self.assertNotIn("concurrent", swapped_result)
        self.assertEqual(probes.validate_result(swapped_result), [])
        self.assertTrue(all(m["status"] == "complete" for m in swapped_result["members"]))
        self.assertEqual(json.loads(self.out.read_text(encoding="utf-8")), swapped_result)
        normal = self.duo()
        self.assertEqual(normal["status"], "complete")
        self.assertEqual(probes.validate_result(normal), [])

    def test_the_key_is_in_no_duo_result_and_no_argv(self):  # mutant: the key is written into the result
        with mock.patch.dict(os.environ, {"FAKE_START_LOG": str(self.start_log), "FAKE_KEY_LOG": str(self.key_log)}):
            self.duo()
        keys = [k for k in self.key_log.read_text().split() if k]
        self.assertTrue(keys)
        text = self.out.read_text(encoding="utf-8")
        for key in keys:
            self.assertNotIn(key, text)
            self.assertNotIn(key, self.start_log.read_text())

    def test_a_duo_where_no_member_loads_is_failed_at_the_first_load_and_still_validates(self):  # mutant: a failed load is complete
        with mock.patch.dict(os.environ, {"FAKE_MAX_SLOT_CTX": "8192"}):  # 65536 over 4 slots is 16384 each: none starts
            result = self.duo(ladder=(65536,))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(probes.validate_result(result), [])
        self.assertEqual(result["failed_step"], "A: load")
        self.assertTrue(all(m["status"] == "failed" for m in result["members"]))

    def test_a_refused_duo_writes_nothing_and_starts_no_server(self):  # mutant: a refusal starts a server first
        cases = [
            ("a member's GGUF is not the catalog file", dict(ggufs=[self.ggufs["B"], self.ggufs["A"]])),
            ("a member is split", dict(cands=[duo_candidate("A", 1024), dict(duo_candidate("B", 1024), shape="split")])),
            ("both members name one model", dict(cands=[duo_candidate("A", 1024), duo_candidate("A", 1024)])),
            ("the run id is malformed", dict(run_id="bad id!")),
            ("the out folder is missing", dict(out=pathlib.Path(self.dir) / "missing" / "duo.json")),
        ]
        for label, changes in cases:
            with self.subTest(label), self.assertRaises(kaggle_probe.ProbeRefused):
                self.duo(**changes)
            self.assertEqual(self.started, [], label)
            self.assertFalse(self.out.exists(), label)

    def test_the_gguf_files_are_matched_to_the_members_by_name(self):  # mutant: the files are taken in argument order
        a, b = self.ggufs["A"], self.ggufs["B"]
        self.assertEqual(kaggle_probe.match_ggufs(self.cands, [b, a]), [a, b])
        with self.assertRaises(kaggle_probe.ProbeRefused):
            kaggle_probe.match_ggufs(self.cands, [a, a])  # two files for one member
        with self.assertRaises(kaggle_probe.ProbeRefused):
            kaggle_probe.match_ggufs(self.cands, [a])  # one file for two members

    def test_the_cli_runs_a_duo_and_exits_0_complete_and_refuses_a_bad_pair_with_2(self):  # mutant: the duo flag is ignored
        catalog = {"probe_candidates": self.cands}
        cat_path = pathlib.Path(self.dir) / "catalog.json"
        cat_path.write_text(json.dumps(catalog), encoding="utf-8")
        pins_path = pathlib.Path(self.dir) / "pins.json"
        pins_path.write_text(json.dumps(self.pins), encoding="utf-8")
        base = ["--duo", "A,B", "--llama-server", str(self.llama), "--run-id", "123456", "--out", str(self.out),
                "--catalog", str(cat_path), "--pins", str(pins_path), "--ladder", "32768,16384", "--timeout", "20"]
        with mock.patch.object(kaggle_probe, "sample_vram_gb", fake_duo_vram), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = kaggle_probe.probe_main(base + ["--gguf", str(self.ggufs["A"]), "--gguf", str(self.ggufs["B"])],
                                           sampler=fake_duo_vram)
        self.assertEqual(code, 0)
        self.assertEqual(probes.validate_result(json.loads(self.out.read_text(encoding="utf-8"))), [])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(kaggle_probe.probe_main(["--duo", "A,A", "--gguf", str(self.ggufs["A"]), "--llama-server",
                                                      str(self.llama), "--run-id", "1", "--out", str(self.out),
                                                      "--catalog", str(cat_path), "--pins", str(pins_path)]), 2)
            self.assertEqual(kaggle_probe.probe_main(base + ["--gguf", str(self.ggufs["A"])]), 2)  # one file for a duo


class ModelFlagTest(unittest.TestCase):
    """``probe --model ID`` runs the candidate whose model_id is exactly ID, and prints the catalog result to paste."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="probe-model-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.llama = probe_fixture.make_llama(self.dir)
        self.gguf = probe_fixture.make_gguf(self.dir)
        self.catalog = pathlib.Path(self.dir) / "catalog.json"
        candidate = probe_fixture.candidate(size=self.gguf.stat().st_size)
        self.catalog.write_text(json.dumps({"probe_candidates": [candidate], "probes": []}), encoding="utf-8")
        self.out = pathlib.Path(self.dir) / "result.json"

    def argv(self, *extra):
        return ["--gguf", str(self.gguf), "--llama-server", str(self.llama), "--run-id", "123456", "--out", str(self.out),
                "--catalog", str(self.catalog), "--pins", str(ROOT / "kaggle" / "pins.json"), "--timeout", "20",
                "--ladder", "32768", *extra]

    def test_the_model_id_selects_the_one_candidate_with_that_exact_id(self):  # mutant: a prefix or a case-fold matches
        catalog = json.loads(self.catalog.read_text(encoding="utf-8"))
        self.assertEqual(probes.probe_candidate_by_model(catalog, "fake-probe-model")["candidate"], "T1")
        for near in ("Fake-Probe-Model", "fake-probe", "fake-probe-model "):
            with self.subTest(model=near), self.assertRaises(ValueError):
                probes.probe_candidate_by_model(catalog, near)

    def test_an_unknown_model_id_is_refused_before_any_server_starts(self):  # mutant: the lookup is skipped
        def never(*_args):
            raise AssertionError("a sample was taken: the probe started")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = kaggle_probe.probe_main(self.argv("--model", "no-such-model"), sampler=never)
        self.assertEqual(code, 2)
        self.assertIn("no-such-model", err.getvalue())
        self.assertFalse(self.out.exists())

    def test_candidate_and_model_together_are_refused(self):  # mutant: both are accepted and one is ignored
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
            kaggle_probe.probe_main(self.argv("--candidate", "T1", "--model", "fake-probe-model"), sampler=fake_vram)
        self.assertEqual(caught.exception.code, 2)

    def test_a_complete_run_prints_the_catalog_result_to_paste(self):  # mutant: nothing is printed for the catalog
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = kaggle_probe.probe_main(self.argv("--model", "fake-probe-model"), sampler=fake_vram)
        self.assertEqual(code, 0)
        text = buf.getvalue()
        self.assertIn("paste into kaggle/catalog.json probes", text)
        block, _ = json.JSONDecoder().raw_decode(text[text.index("{", text.index("paste into")):])
        self.assertEqual(block["status"], "complete")
        self.assertEqual(block["model_id"], "fake-probe-model")
        self.assertEqual(probes.validate_result(block), [])

if __name__ == "__main__":
    unittest.main()
