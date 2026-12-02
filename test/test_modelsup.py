"""models-up (engine/modelsup.py): reuse, the kernel status as the cross-repo lock, one push, a
12-minute poll, hostile endpoint answers, the grammar of what reaches argv, the keyless check and the secret scan.

Everything is a fake: test/fakekaggle.py's FakeKernel is a stateful `kaggle` executable (one kernel shared by every
caller, run as a real subprocess), and the endpoint is a local HTTP server. No test reaches Kaggle, ngrok or the network;
the real client is pointed at the local server with its `connect` parameter. The clock and sleep of the decision are injected.
"""

import contextlib
import http.client
import http.server
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import fakekaggle
import nolive  # noqa: F401  (no test sweeps the live /proc)

from engine import buildjob, job, modelsup, plan, route

ROOT = Path(__file__).resolve().parent.parent
KEY = "endpoint-key-0123456789abcdef"
KAGGLE_KEY = "kaggle-account-key-fedcba9876543210"
USER = "alice"
MODEL = "qwen3.6-35b-a3b"
URL = "https://pivotal-serve.ngrok-free.dev"
MODELS = json.dumps({"object": "list", "data": [{"id": "x.gguf"}]})


class KaggleApiTokenTest(unittest.TestCase):
    def test_an_api_token_is_also_passed_as_kaggle_api_token(self):
        token = "KGAT_" + "0123456789abcdef0123456789abcdef"
        self.assertEqual(modelsup.Kaggle("kaggle", {}, USER, token).env["KAGGLE_API_TOKEN"], token)

    def test_a_legacy_key_is_not_passed_as_an_api_token(self):
        self.assertNotIn("KAGGLE_API_TOKEN", modelsup.Kaggle("kaggle", {}, USER, KAGGLE_KEY).env)


class NeverPushedTest(unittest.TestCase):
    """kaggle's measured answer for a kernel that was never pushed is the one denial read as "none" (an idle kernel). Any
    other failure of a kernel status is "unknown", which pushes nothing."""

    def word(self, text: str) -> str:
        kaggle = modelsup.Kaggle("kaggle", {}, USER, KAGGLE_KEY)
        with mock.patch.object(kaggle, "run", return_value=(1, text)):
            return kaggle.word()

    def test_the_measured_never_pushed_sentence_is_none(self):
        self.assertEqual(self.word("Cannot access kernel 'alice/pivotal-serve' (Permission 'kernels.get' was denied). "
                                   "The most likely cause is a wrong kernel slug.\n"), "none")

    def test_another_permission_on_a_kernel_is_unknown_and_not_never_pushed(self):
        for text in ("Cannot access kernel 'alice/pivotal-serve' (Permission 'kernels.push' was denied)",
                     "Cannot access kernel 'alice/pivotal-serve' (Permission 'kernels.list' was denied)",
                     "Cannot access kernel 'alice/pivotal-serve'"):
            with self.subTest(text):
                self.assertEqual(self.word(text + "\n"), "unknown")

    def test_a_kernel_access_message_alone_is_unknown(self):
        self.assertEqual(self.word("Cannot access kernel\n"), "unknown")

    def test_a_permission_denial_that_is_not_about_a_kernel_is_unknown(self):
        for text in ("Permission 'kernels.get' was denied\n", "Permission 'datasets.get' was denied\n"):
            with self.subTest(text):
                self.assertEqual(self.word(text), "unknown")


class Endpoint:
    """A local model server. ``mode`` picks how /v1/models answers; ``kernel`` (a FakeKernel) makes it up only when the
    kernel's state file says so. Every request is recorded: (method, path, whether it carried the key)."""

    def __init__(self, mode: str = "down", kernel: fakekaggle.FakeKernel | None = None, other: "Endpoint | None" = None,
                 key: str = KEY):
        self.mode, self.kernel, self.other, self.key = mode, kernel, other, key
        self.requests: list[tuple[str, str, bool]] = []
        self.open_routes: set[str] = set()  # routes that answer 200 without the key (the keyless check must catch them)
        self.bytes_sent = 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def send_all(self, status, body=b"", headers=()):
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                keyed = self.headers.get("Authorization") == f"Bearer {outer.key}"
                outer.requests.append((self.command, self.path, keyed))
                if self.path == "/health":
                    return self.send_all(200, b'{"status":"ok"}')
                if self.path != "/v1/models" or self.command != "GET":
                    if keyed or self.path in outer.open_routes:
                        return self.send_all(200, b"{}")
                    return self.send_all(401, b'{"error":"key"}')
                mode = outer.mode
                if outer.kernel is not None:
                    mode = "live" if outer.kernel.read()["up"] else "down"
                if mode == "live":
                    return self.send_all(200, MODELS.encode()) if keyed else self.send_all(401, b"{}")
                if mode == "down":
                    return self.send_all(404, b"<html>ERR_NGROK_3200</html>")
                if mode == "loading":
                    return self.send_all(503, b'{"error":{"code":503,"message":"Loading model"}}')
                if mode == "unauthorized":
                    return self.send_all(401, b'{"error":"bad key"}')
                if mode == "forbidden":
                    return self.send_all(403, b"{}")
                if mode == "nonjson":
                    return self.send_all(200, b"<html>welcome</html>")
                if mode == "nodata":
                    return self.send_all(200, b'{"models": []}')
                if mode == "emptydata":
                    return self.send_all(200, b'{"data": []}')
                if mode == "deep":
                    return self.send_all(200, b"[" * 100000)
                if mode == "redirect":
                    target = f"http://127.0.0.1:{outer.other.port}/v1/models" if outer.other else "https://evil.example/"
                    return self.send_all(302, b"", [("Location", target)])
                if mode == "trickle":  # a valid 200 whose body arrives one byte at a time
                    self.send_response(200)
                    self.send_header("Content-Length", "100000")
                    self.end_headers()
                    try:
                        for _ in range(100000):
                            self.wfile.write(b"x")
                            self.wfile.flush()
                            time.sleep(0.005)
                    except OSError:
                        pass
                    return None
                if mode == "huge":
                    chunk = b"x" * 65536
                    self.send_response(200)
                    self.send_header("Content-Length", str(1 << 28))
                    self.end_headers()
                    try:
                        for _ in range(4096):
                            self.wfile.write(chunk)
                            outer.bytes_sent += len(chunk)
                    except OSError:
                        pass
                    return None
                return self.send_all(500, b"")

            do_GET = do_POST = handle_any

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def connect(self, _domain: str) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def keyed(self, path: str = "/v1/models") -> int:
        return sum(1 for _m, p, k in self.requests if p == path and k)


class Clock:
    """An injected clock: sleeping advances it, nothing else does."""

    def __init__(self):
        self.now = 1000.0
        self.slept = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kernel = fakekaggle.FakeKernel(self.root / "bin")
        self.out = self.root / "output"
        self.out.write_text("")
        self.servers: list[Endpoint] = []

    def endpoint(self, mode="down", kernel=None, other=None) -> Endpoint:
        server = Endpoint(mode, kernel, other)
        self.servers.append(server)
        self.addCleanup(server.close)
        return server

    def env(self, **over) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(self.root), "GITHUB_OUTPUT": str(self.out),
            "PIVOTAL_KAGGLE_URL": URL, "PIVOTAL_KAGGLE_KEY": KEY, "KAGGLE_USERNAME": USER, "KAGGLE_KEY": KAGGLE_KEY,
            "KAGGLE_MODEL": MODEL, "PIV_KAGGLE": str(self.kernel.path),
        }
        env.update(over)
        return {k: v for k, v in env.items() if v is not None}

    def run_job(self, endpoint: Endpoint, **over) -> tuple[dict[str, str], str]:
        """`modelsup.run` in-process against the local endpoint, with the waits made short. (outputs, what it printed)."""
        printed = io.StringIO()
        with mock.patch.object(modelsup, "POLL_SECONDS", 0.01), mock.patch.object(modelsup, "GRACE_SECONDS", 0.0), mock.patch.object(modelsup, "PROBE_SECONDS", 1.0), \
                mock.patch.object(modelsup, "WAIT_SECONDS", over.pop("wait", 3.0)), contextlib.redirect_stdout(printed):
            modelsup.run(self.env(**over), connect=endpoint.connect)
        return self.outputs(), printed.getvalue()

    def outputs(self) -> dict[str, str]:
        return dict(line.split("=", 1) for line in self.out.read_text().splitlines())

    def pushes(self) -> int:
        return len(self.kernel.pushes())

    def kaggle_reads(self) -> int:
        return sum(1 for c in self.kernel.calls() if c["argv"][:2] == ["kernels", "status"])


class DecisionTest(unittest.TestCase):
    """The logic of decide with scripted answers and an injected clock."""

    def deps(self, endpoint, kernel, clock=None, pushes=None):
        clock = clock or Clock()
        pushes = pushes if pushes is not None else []
        answers, words = iter(endpoint), iter(kernel)
        last = {"a": "down", "w": "complete"}

        def ask():
            last["a"] = next(answers, last["a"])
            return last["a"]

        def read(timeout=None):
            last["w"] = next(words, last["w"])
            return last["w"]

        return modelsup.Deps(ask, read, lambda: pushes.append(1), clock, clock.sleep, lambda _t: None), pushes, clock

    def test_a_live_session_is_reused_without_reading_or_pushing(self):
        deps, pushes, _ = self.deps(["up"], [])
        deps.kernel = mock.Mock(side_effect=AssertionError("kaggle must not be asked"))
        self.assertEqual(modelsup.decide(deps), ("live", False))
        self.assertEqual(pushes, [])

    def test_a_running_kernel_means_wait_without_pushing(self):
        deps, pushes, clock = self.deps(["down", "down", "down", "up"], ["running"])
        self.assertEqual(modelsup.decide(deps), ("waited", False))
        self.assertEqual(pushes, [])
        self.assertGreater(clock.slept, 0)

    def test_a_queued_kernel_means_wait_without_pushing(self):
        deps, pushes, _ = self.deps(["down", "down", "up"], ["queued"])
        self.assertEqual(modelsup.decide(deps), ("waited", False))
        self.assertEqual(pushes, [])

    def test_an_idle_kernel_and_a_down_endpoint_pushes_once_then_waits(self):
        for idle in ("complete", "error", "cancelled", "none"):
            with self.subTest(idle=idle):
                deps, pushes, _ = self.deps(["down", "down", "down", "up"], [idle, idle, "running"])
                self.assertEqual(modelsup.decide(deps), ("started", True))
                self.assertEqual(pushes, [1])

    def test_a_push_by_another_run_between_the_two_looks_is_not_duplicated(self):
        deps, pushes, _ = self.deps(["down", "down", "up"], ["complete", "queued", "running"])
        self.assertEqual(modelsup.decide(deps), ("waited", False))
        self.assertEqual(pushes, [])

    def test_a_session_that_came_up_between_the_two_looks_is_reused(self):
        deps, pushes, _ = self.deps(["down", "up"], ["complete"])
        self.assertEqual(modelsup.decide(deps), ("live", False))
        self.assertEqual(pushes, [])

    def test_the_poll_ends_at_twelve_minutes_with_the_reason_it_saw(self):
        for words, why in ((["running"], "not_answering"), (["queued"], "queued"), (["unknown"], "timeout")):
            with self.subTest(words=words):
                deps, pushes, clock = self.deps(["down"], words)
                got = modelsup.decide(deps)
                self.assertEqual(got, (why, False) if words != ["unknown"] else ("kernel_unreadable", False))
                if words == ["unknown"]:
                    continue
                self.assertEqual(pushes, [])
                self.assertGreaterEqual(clock.slept, modelsup.WAIT_SECONDS - modelsup.PROBE_SECONDS)
                self.assertLessEqual(clock.slept, modelsup.WAIT_SECONDS)
        self.assertEqual(modelsup.WAIT_SECONDS, 12 * 60)

    def test_the_whole_wait_including_the_last_look_and_a_hung_status_read_ends_by_twelve_minutes(self):
        # F5: the probe takes its 10 s and a status read hangs to whatever it is given (60 s at most); several poll
        # lengths, so some sleep and some status read straddles the end
        for poll in (20, 45, 7, 90, 33):
            with self.subTest(poll=poll), mock.patch.object(modelsup, "POLL_SECONDS", poll):
                clock = Clock()
                asked = []

                def endpoint(clock=clock):
                    clock.now += modelsup.PROBE_SECONDS
                    return "down"

                def kernel(timeout=modelsup.KAGGLE_SECONDS, clock=clock, asked=asked):
                    asked.append(timeout)
                    clock.now += min(timeout, modelsup.KAGGLE_SECONDS)
                    return "running"

                deps = modelsup.Deps(endpoint, kernel, lambda: None, clock, clock.sleep, lambda _t: None)
                start = clock.now
                # the looks before the wait are budgeted apart
                self.assertEqual(modelsup.wait(deps, False, "running"), ("not_answering", False))
                self.assertLessEqual(clock.now - start, modelsup.WAIT_SECONDS)
                self.assertGreater(clock.now - start, modelsup.WAIT_SECONDS - 2 * modelsup.PROBE_SECONDS - 2 * poll - 60)

    def test_our_own_session_that_stays_queued_is_reported_queued_after_one_push(self):
        deps, pushes, clock = self.deps(["down"], ["complete", "complete", "queued"])
        self.assertEqual(modelsup.decide(deps), ("queued", True))
        self.assertEqual(pushes, [1])
        self.assertLess(clock.slept, modelsup.WAIT_SECONDS + modelsup.POLL_SECONDS * 2)

    def test_a_kernel_that_stays_queued_to_the_end_is_queued_and_not_timeout(self):
        deps, pushes, _ = self.deps(["down"], ["queued"])
        self.assertEqual(modelsup.decide(deps), ("queued", False))
        self.assertEqual(pushes, [])

    def test_a_queued_read_then_only_unknown_reads_is_timeout_and_not_queued(self):
        # the job never read QUEUED after the first read: the unknown reads that follow are the last word it saw
        deps, pushes, _ = self.deps(["down"], ["queued", "unknown"])
        self.assertEqual(modelsup.decide(deps), ("timeout", False))
        self.assertEqual(pushes, [])

    def test_a_kernel_that_ends_before_the_endpoint_answers_is_failed_after_two_reads_and_the_grace(self):
        deps, pushes, clock = self.deps(["down"], ["complete", "complete", "error"])
        self.assertEqual(modelsup.decide(deps), ("failed", True))
        self.assertEqual(pushes, [1])
        self.assertGreaterEqual(clock.slept, modelsup.GRACE_SECONDS, "a status read right after the push may be the old run's")

    def test_a_refused_push_is_a_reason_and_not_a_retry(self):
        attempts = []

        def refuse():
            attempts.append(1)
            raise modelsup.Refused("quota")

        deps, _, clock = self.deps(["down"], ["complete"])
        deps.push = refuse
        self.assertEqual(modelsup.decide(deps), ("quota", False))
        self.assertEqual(attempts, [1])
        self.assertEqual(clock.slept, 0)

    def test_an_unreadable_kernel_status_is_never_a_reason_to_push(self):
        deps, pushes, _ = self.deps(["down"], ["unknown"])
        self.assertEqual(modelsup.decide(deps), ("kernel_unreadable", False))
        self.assertEqual(pushes, [])

    def test_without_a_kaggle_account_a_down_endpoint_is_a_reason(self):
        deps, _, _ = self.deps(["down"], [])
        deps.kernel = deps.push = None
        self.assertEqual(modelsup.decide(deps), ("no_credentials", False))

    def test_a_401_or_an_odd_answer_stops_at_once_with_no_kaggle_call(self):
        for answer, why in (("unauthorized", "rejected_key"), ("odd", "odd_answer")):
            with self.subTest(answer=answer):
                deps, pushes, _ = self.deps([answer], [])
                deps.kernel = mock.Mock(side_effect=AssertionError)
                self.assertEqual(modelsup.decide(deps), (why, False))
                self.assertEqual(pushes, [])

    def test_a_401_while_waiting_stops_the_wait(self):
        deps, _, clock = self.deps(["down", "unauthorized"], ["running"])
        self.assertEqual(modelsup.decide(deps), ("rejected_key", False))
        self.assertLess(clock.slept, modelsup.POLL_SECONDS * 3)

    def test_no_single_model_means_no_push(self):
        deps, pushes, _ = self.deps(["down"], ["complete"])
        self.assertEqual(modelsup.decide(deps, has_model=False), ("no_model", False))
        self.assertEqual(pushes, [])


class TwoModelsWaitTest(unittest.TestCase):
    """models-up waits until BOTH models of a duo answer. The notebook's proxy lists a model only while every backend is
    healthy, and models-up's own rule (up = a keyed 200 with a model list) is unchanged. This runs the real proxy in
    front of two fake llama-servers on localhost, and the real decision."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "kaggle"))
        import lifecycle  # noqa: E402  the notebook's proxy: the same code the notebook runs

        self.healthy = {"a": True, "b": False}  # b is still loading
        servers = {name: self.health_server(name) for name in ("a", "b")}
        self.addCleanup(lambda: [(s.shutdown(), s.server_close()) for s in servers.values()])
        ports = {name: s.server_port for name, s in servers.items()}

        def probe(port):  # what the notebook's healthy(port) asks: a keyless GET /health
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/health")
                return conn.getresponse().status == 200
            except (OSError, http.client.HTTPException):
                return False
            finally:
                conn.close()

        served = {"qwen-a": ports["a"], "qwen-b": ports["b"]}
        self.proxy = lifecycle.make_proxy(KEY, served, lambda: all(probe(p) for p in ports.values()))
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.proxy.shutdown(), self.proxy.server_close()))

    def health_server(self, name):
        outer = self

        class Health(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):
                pass

            def do_GET(self):
                code = 200 if outer.healthy[name] else 503
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Health)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def test_models_up_takes_the_session_as_up_only_once_both_models_answer(self):
        port = self.proxy.server_address[1]

        def connect(_domain):
            return http.client.HTTPConnection("127.0.0.1", port, timeout=5)

        cfg = modelsup.Config(domain="pivotal-serve.ngrok-free.dev", key=KEY, user="", kaggle_key="", model="",
                              keyless=False, binary="kaggle")
        seen = []

        def endpoint():
            state = modelsup.endpoint_state(cfg, connect=connect)
            seen.append((state, dict(self.healthy)))
            return state

        clock = Clock()

        def sleep(seconds):
            clock.sleep(seconds)
            if clock.slept >= 40:  # b finishes loading after a couple of polls
                self.healthy["b"] = True

        pushes = []
        deps = modelsup.Deps(endpoint, lambda timeout=None: "running", lambda: pushes.append(1), clock, sleep, lambda _t: None)
        self.assertEqual(modelsup.decide(deps), ("waited", False))
        self.assertEqual(pushes, [])  # another run's kernel is running: nothing is pushed
        self.assertIn(("down", {"a": True, "b": False}), seen)  # while b loads, the session is not up
        ups = [health for state, health in seen if state == "up"]
        self.assertTrue(ups, "the session never came up")
        self.assertTrue(all(health["a"] and health["b"] for health in ups))

    def test_one_loading_model_is_not_up_and_a_model_list_names_both(self):
        port = self.proxy.server_address[1]
        cfg = modelsup.Config(domain="pivotal-serve.ngrok-free.dev", key=KEY, user="", kaggle_key="", model="",
                              keyless=False, binary="kaggle")

        def connect(_domain):
            return http.client.HTTPConnection("127.0.0.1", port, timeout=5)

        self.assertEqual(modelsup.endpoint_state(cfg, connect=connect), "down")
        self.healthy["b"] = True
        self.assertEqual(modelsup.endpoint_state(cfg, connect=connect), "up")


class RaceTest(Case):
    def test_serial_case_a_run_that_looks_after_the_first_pushed_starts_no_second_session(self):
        # What this proves: B looks after A pushed (the kernel is queued or running), so exactly one push. It does NOT prove
        # the concurrent case: see the next test and docs/engines.md (one push per start window).
        endpoint = self.endpoint(kernel=self.kernel)
        self.kernel.write(status="COMPLETE", up_after=4)
        results = {}

        def deps(name):
            kaggle = modelsup.Kaggle(str(self.kernel.path), self.env(), USER, KAGGLE_KEY)
            cfg = modelsup.read_config(self.env())
            clock = Clock()

            def sleep(seconds):
                clock.sleep(seconds)
                if name == "a" and "b" not in results and not started_b:  # run B starts while A waits for its session
                    started_b.append(1)
                    results["b"] = modelsup.decide(deps("b"))
            return modelsup.Deps(lambda: modelsup.endpoint_state(cfg, connect=endpoint.connect), kaggle.word,
                                 lambda: modelsup.push_notebook(kaggle, USER, MODEL), clock, sleep, lambda _t: None)

        started_b: list[int] = []
        results["a"] = modelsup.decide(deps("a"))
        self.assertEqual(results["a"], ("started", True))
        self.assertEqual(results["b"], ("waited", False))
        self.assertEqual(self.pushes(), 1, "one kernel push for two runs")

    def test_a_run_that_starts_after_a_session_is_up_reuses_it_and_reads_no_kernel(self):
        endpoint = self.endpoint(kernel=self.kernel)
        self.kernel.write(status="RUNNING", up=True)
        outputs, _ = self.run_job(endpoint)
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "live"})
        self.assertEqual((self.pushes(), self.kernel.calls()), (0, []))

    def test_concurrent_runs_each_push_at_most_once_and_all_end_with_a_session_without_claiming_one_push(self):
        # F2: check-then-push is not atomic and nothing serialises repos (the caller's concurrency is per issue), so two runs
        # that look in the same instant may BOTH push. The acceptance is "one push per start window; a duplicate push is
        # bounded by the notebook's bound-domain exit (live check needed)". This test asserts only that bound (at most one
        # push per run) and that every run ends with a session; it does not assert one push. The "<= runs" bound holds by
        # construction (decide() pushes at most once); the test proves it only for this wiring and does not show the race is closed.
        endpoint = self.endpoint(kernel=self.kernel)
        self.kernel.write(status="COMPLETE", up_after=3)
        outputs = []

        def one():
            kaggle = modelsup.Kaggle(str(self.kernel.path), self.env(), USER, KAGGLE_KEY)
            cfg = modelsup.read_config(self.env())
            deps = modelsup.Deps(lambda: modelsup.endpoint_state(cfg, connect=endpoint.connect), kaggle.word,
                                 lambda: modelsup.push_notebook(kaggle, USER, MODEL), sleep=lambda _s: time.sleep(0.01),
                                 say=lambda _t: None)
            outputs.append(modelsup.decide(deps)[0])

        threads = [threading.Thread(target=one) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertLessEqual(self.pushes(), len(threads), "at most one push per run")
        self.assertGreaterEqual(self.pushes(), 1)
        self.assertTrue(all(why in modelsup.OK_WHY for why in outputs), outputs)


class JobTest(Case):
    def test_endpoint_down_and_kernel_idle_pushes_the_rendered_notebook_once_and_succeeds(self):
        endpoint = self.endpoint(kernel=self.kernel)
        outputs, printed = self.run_job(endpoint)
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "started"})
        self.assertEqual(self.pushes(), 1)
        push = self.kernel.pushes()[0]
        meta = push["metadata"]
        self.assertEqual(meta["id"], f"{USER}/pivotal-serve")
        self.assertEqual((meta["is_private"], meta["enable_gpu"], meta["enable_internet"]), (True, True, True))
        self.assertEqual(meta["machine_shape"], "NvidiaTeslaT4")
        self.assertEqual(meta["dataset_sources"], [f"{USER}/pivotal-serve-secrets"])
        notebook = json.loads(push["notebook"])
        self.assertEqual(notebook["nbformat"], 4)
        self.assertIn(MODEL, push["notebook"])
        pushed = next(c for c in self.kernel.calls() if c["argv"][:2] == ["kernels", "push"])
        self.assertEqual(pushed["argv"][:3], ["kernels", "push", "-p"])
        self.assertFalse(Path(pushed["argv"][3]).exists(), "the folder is removed after the push")
        self.assertIn("models-up: ok (started)", printed)

    def test_a_running_kernel_is_waited_for_and_never_pushed_to(self):
        endpoint = self.endpoint(kernel=self.kernel)
        self.kernel.write(status="RUNNING", up_after=3, pushed_at_call=0)
        outputs, _ = self.run_job(endpoint)
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "waited"})
        self.assertEqual(self.pushes(), 0)

    def test_a_stuck_queue_ends_with_a_reason_that_names_the_owners_recovery(self):
        # Outcome: a kernel still queued after the full wait ends the job with `queued`, and the printed line names how the
        # owner recovers (the status read, the delete, the re-run, the docs section). Nothing is pushed or deleted here, and the
        # only Kaggle calls are the ones the wait already makes.
        endpoint = self.endpoint("down")
        self.kernel.write(status="QUEUED")
        outputs, printed = self.run_job(endpoint, wait=0.3)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "queued"})
        self.assertEqual(self.pushes(), 0)
        line = next(ln for ln in printed.splitlines() if ln.startswith("models-up: not ok (queued): "))
        for part in ("kaggle kernels status <you>/pivotal-serve", "kaggle kernels delete <you>/pivotal-serve", "/pivotal go",
                     "docs/TROUBLESHOOTING.md", "A stuck queue"):
            with self.subTest(part=part):
                self.assertIn(part, line)
        self.assertNotIn("\n", modelsup.WHY["queued"], "the reason is one line of the run summary")

    def test_the_poll_limit_skips_the_kaggle_entries_with_the_reason(self):
        endpoint = self.endpoint("down")
        self.kernel.write(status="QUEUED")
        outputs, printed = self.run_job(endpoint, wait=0.3)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "queued"})
        self.assertEqual(self.pushes(), 0)
        self.assertIn("::warning::models-up: the Kaggle entries are skipped (queued)", printed)
        self.kernel.write(status="RUNNING")
        outputs, _ = self.run_job(endpoint, wait=0.3)
        self.assertEqual(outputs["kaggle_why"], "not_answering")

    def test_a_quota_refusal_is_visible_and_pushes_nothing_twice(self):
        endpoint = self.endpoint("down")
        self.kernel.write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, printed = self.run_job(endpoint)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "quota"})
        self.assertEqual(self.pushes(), 1, "one attempt, no retry loop")
        self.assertIn("(quota)", printed)

    def test_any_other_push_failure_is_push_failed(self):
        endpoint = self.endpoint("down")
        self.kernel.write(push_error="500 Server Error", push_exit=1)
        self.assertEqual(self.run_job(endpoint)[0]["kaggle_why"], "push_failed")
        self.kernel.write(push_error="", push_exit=0)  # exit 0 without "successfully pushed" is not a push either
        self.assertEqual(self.pushes(), 1)

    def test_the_success_words_with_a_failing_exit_code_are_not_a_push(self):
        endpoint = self.endpoint("down")
        self.kernel.write(push_error="Kernel version 1 successfully pushed.", push_exit=1)
        self.assertEqual(self.run_job(endpoint)[0], {"kaggle_ok": "false", "kaggle_why": "push_failed"})
        self.assertEqual(self.pushes(), 1)

    def test_an_exit_zero_without_the_success_words_runs_the_job_and_is_push_failed(self):
        endpoint = self.endpoint("down")
        self.kernel.write(push_error="Kernel push error: something odd happened", push_exit=0)
        self.assertEqual(self.run_job(endpoint)[0], {"kaggle_ok": "false", "kaggle_why": "push_failed"})
        self.assertEqual(self.pushes(), 1)

    def test_only_quota_and_gpu_hours_wording_is_quota(self):
        for text, why in (("Maximum weekly GPU quota of 30 hours reached", "quota"), ("You have used all your GPU hours", "quota"),
                          ("429 rate limit exceeded", "push_failed"), ("file size limit exceeded", "push_failed"),
                          ("Kernel push error: title length limit", "push_failed")):
            with self.subTest(text=text):
                self.out.write_text("")
                endpoint = self.endpoint("down")
                self.kernel.write(push_error=text, push_exit=1)
                self.assertEqual(self.run_job(endpoint)[0]["kaggle_why"], why)

    def test_kaggle_printing_an_error_with_exit_zero_is_not_a_push(self):
        endpoint = self.endpoint("down")
        self.kernel.write(push_error="Kernel push error: Maximum weekly GPU quota reached", push_exit=0)
        self.assertEqual(self.run_job(endpoint)[0], {"kaggle_ok": "false", "kaggle_why": "quota"})

    def test_the_live_text_for_a_kernel_never_pushed_is_idle(self):
        endpoint = self.endpoint(kernel=self.kernel)
        self.kernel.write(status_error="Cannot access kernel 'alice/pivotal-serve' (Permission 'kernels.get' was denied). The most likely cause is a wrong kernel slug.")
        self.run_job(endpoint, wait=0.3)
        self.assertEqual(self.pushes(), 1)

    def test_a_kernel_that_was_never_pushed_is_idle(self):
        endpoint = self.endpoint(kernel=self.kernel)
        self.kernel.write(status_error="404 Client Error: Not Found for url: https://www.kaggle.com/api/v1/kernels/status")
        # after the push the fake still fails the status read: the first push has happened, the wait cannot see the kernel
        outputs, _ = self.run_job(endpoint, wait=0.3)
        self.assertEqual(self.pushes(), 1)
        self.assertEqual(outputs["kaggle_ok"], "false")

    def test_an_unreadable_kernel_status_pushes_nothing(self):
        endpoint = self.endpoint("down")
        self.kernel.write(status_error="403 Forbidden")
        self.assertEqual(self.run_job(endpoint)[0], {"kaggle_ok": "false", "kaggle_why": "kernel_unreadable"})
        self.assertEqual(self.pushes(), 0)
        self.kernel.write(status_error="")

    def test_an_unreadable_status_word_pushes_nothing(self):
        endpoint = self.endpoint("down")
        self.kernel.write(status="SOMETHING_NEW")
        self.assertEqual(self.run_job(endpoint)[0]["kaggle_why"], "kernel_unreadable")
        self.assertEqual(self.pushes(), 0)

    def test_an_untrusted_run_has_no_kaggle_account_and_only_reuses_a_live_session(self):
        endpoint = self.endpoint("down")
        outputs, _ = self.run_job(endpoint, KAGGLE_USERNAME=None, KAGGLE_KEY=None)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "no_credentials"})
        self.assertEqual(self.kernel.calls(), [])
        self.out.write_text("")
        live = self.endpoint("live")
        outputs, _ = self.run_job(live, KAGGLE_USERNAME=None, KAGGLE_KEY=None)
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "live"})
        self.assertEqual(self.kernel.calls(), [])

    def test_one_half_of_the_account_is_no_account(self):
        endpoint = self.endpoint("down")
        self.assertEqual(self.run_job(endpoint, KAGGLE_KEY=None)[0]["kaggle_why"], "no_credentials")

    def test_without_the_endpoint_secrets_there_is_nothing_to_probe(self):
        endpoint = self.endpoint("live")
        outputs, _ = self.run_job(endpoint, PIVOTAL_KAGGLE_URL=None, PIVOTAL_KAGGLE_KEY=None)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "no_endpoint"})
        self.assertEqual((endpoint.requests, self.kernel.calls()), ([], []))

    def test_no_model_in_the_plan_means_no_push(self):
        endpoint = self.endpoint("down")
        self.assertEqual(self.run_job(endpoint, KAGGLE_MODEL="")[0]["kaggle_why"], "no_model")
        self.assertEqual(self.pushes(), 0)

    def test_an_unmeasured_model_is_refused_by_the_renderer_and_never_pushed(self):
        endpoint = self.endpoint("down")
        outputs, printed = self.run_job(endpoint, KAGGLE_MODEL="not-in-the-catalog")
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "render_refused"})
        self.assertIn("render refused", printed)
        self.assertEqual(self.pushes(), 0)

    def test_a_null_pin_refuses_the_render_and_pushes_nothing(self):
        endpoint = self.endpoint("down")
        pins = json.loads((ROOT / "kaggle" / "pins.json").read_text())
        pins["ngrok"] = None
        fake_root = self.root / "root"
        shutil_tree = fake_root / "kaggle"
        shutil_tree.mkdir(parents=True)
        for name in ("catalog.json", "serve.ipynb.tmpl", "lifecycle.py", "render.py"):
            (shutil_tree / name).write_bytes((ROOT / "kaggle" / name).read_bytes())
        (shutil_tree / "pins.json").write_text(json.dumps(pins))
        os.symlink(ROOT / "gh-piv", fake_root / "gh-piv")
        with mock.patch.object(modelsup, "ROOT", fake_root):
            outputs, printed = self.run_job(endpoint)
        self.assertEqual(outputs["kaggle_why"], "render_refused")
        self.assertIn("ngrok", printed)
        self.assertEqual(self.pushes(), 0)

    def test_a_kernel_that_errors_after_our_push_ends_the_wait_as_failed(self):
        endpoint = self.endpoint("down")
        self.kernel.write(after_push=["QUEUED", "ERROR"], up_after=10**6)
        outputs, _ = self.run_job(endpoint, wait=5.0)
        self.assertEqual(outputs["kaggle_why"], "failed")
        self.assertEqual(self.pushes(), 1)


class NoBuildEntryTest(Case):
    """The keep-warm workflow (.github/workflows/kaggle-keep-warm.yml) runs this job with no plan and no build in front of it:
    its one planned input is KAGGLE_MODEL, from the dispatch. With only the endpoint, the account and the model set, the job
    starts a session and writes its outputs; without a model it pushes nothing; a malformed one is refused before anything
    is asked."""

    def warm_env(self, **over):
        # The variables the warm workflow's step gives modelsup, and nothing a plan or a build would add (no PRESET, ISSUE, RUN_ID).
        keep = ("PATH", "HOME", "GITHUB_OUTPUT", "PIVOTAL_KAGGLE_URL", "PIVOTAL_KAGGLE_KEY", "KAGGLE_USERNAME", "KAGGLE_KEY",
                "KAGGLE_MODEL", "PIV_KAGGLE")
        env = {name: value for name, value in self.env().items() if name in keep}
        env.update(over)
        return env

    def run_warm(self, endpoint, env):
        printed = io.StringIO()
        with mock.patch.object(modelsup, "POLL_SECONDS", 0.01), mock.patch.object(modelsup, "GRACE_SECONDS", 0.0), \
                mock.patch.object(modelsup, "PROBE_SECONDS", 1.0), mock.patch.object(modelsup, "WAIT_SECONDS", 3.0), \
                contextlib.redirect_stdout(printed):
            modelsup.run(env, connect=endpoint.connect)
        return self.outputs(), printed.getvalue()

    def test_the_model_alone_starts_a_session_on_an_idle_kernel_and_says_so(self):
        endpoint = self.endpoint(kernel=self.kernel)
        outputs, printed = self.run_warm(endpoint, self.warm_env())
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "started"})
        self.assertEqual(self.pushes(), 1)
        self.assertIn(MODEL, self.kernel.pushes()[0]["notebook"])
        self.assertIn("models-up: ok (started)", printed)

    def test_with_no_model_the_idle_kernel_is_not_pushed_and_the_reason_says_so(self):
        endpoint = self.endpoint("down", kernel=self.kernel)
        outputs, _ = self.run_warm(endpoint, self.warm_env(KAGGLE_MODEL=""))
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "no_model"})
        self.assertEqual(self.pushes(), 0)

    def test_a_malformed_model_is_refused_before_the_endpoint_or_kaggle_is_asked(self):
        endpoint = self.endpoint(kernel=self.kernel)
        with self.assertRaises(job.JobError):
            self.run_warm(endpoint, self.warm_env(KAGGLE_MODEL="Qwen/3B"))
        self.assertEqual(endpoint.requests, [])
        self.assertEqual(self.pushes(), 0)
        self.assertEqual(self.kaggle_reads(), 0)

    def test_the_budgets_the_warm_workflow_inherits_are_the_ones_the_factory_has(self):
        """timeout-minutes is JOB_MINUTES (38) and the wait is WAIT_SECONDS (12 minutes): this file's budget, not a new one."""
        self.assertEqual(modelsup.JOB_MINUTES, 38)
        self.assertEqual(modelsup.WAIT_SECONDS, 12 * 60)


class ShapeRefusalTest(Case):
    """models-up reads the catalog's shape through the renderer: a candidate whose shape is not served is refused, and the
    kernel is never pushed. The fake root copies the real kaggle/ files, with one single-GPU candidate added to the catalog."""

    def test_a_single_gpu_candidate_is_refused_by_the_renderer_and_never_pushed(self):
        # mutant M7 (test_presets.py): render.pick serves every shape -> the partial single candidate renders and is pushed: red.
        endpoint = self.endpoint("down")
        fake_root = self.root / "root"
        kaggle = fake_root / "kaggle"
        kaggle.mkdir(parents=True)
        for name in ("serve.ipynb.tmpl", "lifecycle.py", "render.py", "pins.json"):
            (kaggle / name).write_bytes((ROOT / "kaggle" / name).read_bytes())
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text())
        qwen = next(c for c in catalog["single_model_both_t4"] if c["sysop_model_id"] == "qwen3.6-35b-a3b")
        single = json.loads(json.dumps(qwen))
        single.update(candidate="T", shape="single", sysop_model_id="qwen-one-gpu-test")
        catalog["single_model_one_t4"].append(single)
        (kaggle / "catalog.json").write_text(json.dumps(catalog))
        os.symlink(ROOT / "gh-piv", fake_root / "gh-piv")
        with mock.patch.object(modelsup, "ROOT", fake_root):
            outputs, printed = self.run_job(endpoint, KAGGLE_MODEL="qwen-one-gpu-test")
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "render_refused"})
        self.assertIn("split candidates only", printed)
        self.assertEqual(self.pushes(), 0)


class ExperimentalFlagTest(Case):
    """models-up names an UNMEASURED model only when plan says its preset is experimental (KAGGLE_EXPERIMENTAL=true), says so in
    its output, and refuses a malformed flag before anything is contacted. The flag is plan's output, never the model's."""

    def test_the_flag_reads_true_false_or_unset_and_refuses_anything_else(self):  # mutant: 1, yes or junk read as a flag -> red
        self.assertTrue(modelsup.experimental_flag({"KAGGLE_EXPERIMENTAL": "true"}))
        self.assertFalse(modelsup.experimental_flag({"KAGGLE_EXPERIMENTAL": "false"}))
        self.assertFalse(modelsup.experimental_flag({"KAGGLE_EXPERIMENTAL": ""}))
        self.assertFalse(modelsup.experimental_flag({}))
        for bad in ("1", "yes", "TRUE", " true"):
            with self.subTest(value=bad), self.assertRaises(job.JobError):
                modelsup.experimental_flag({"KAGGLE_EXPERIMENTAL": bad})

    def test_a_malformed_flag_is_refused_before_anything_is_contacted_or_written(self):  # mutant: the flag is read after the endpoint
        endpoint = self.endpoint("down")
        with self.assertRaises(job.JobError):
            self.run_job(endpoint, KAGGLE_MODEL="bonsai-2-27b", KAGGLE_EXPERIMENTAL="yes")
        self.assertEqual(self.pushes(), 0)

    def test_an_unmeasured_model_without_the_flag_is_refused_and_never_pushed(self):  # mutant: the flag is not read -> red
        endpoint = self.endpoint("down")
        outputs, printed = self.run_job(endpoint, KAGGLE_MODEL="bonsai-2-27b", KAGGLE_EXPERIMENTAL="false")
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "render_refused"})
        self.assertIn("only a preset marked", printed)
        self.assertNotIn("UNMEASURED", printed)
        self.assertEqual(self.pushes(), 0)

    def test_an_experimental_model_is_pushed_and_the_summary_says_unmeasured(self):  # mutant: the line is missing -> red
        endpoint = self.endpoint("down", kernel=self.kernel)
        outputs, printed = self.run_job(endpoint, KAGGLE_MODEL="bonsai-2-27b", KAGGLE_EXPERIMENTAL="true")
        self.assertEqual(outputs["kaggle_ok"], "true", printed)
        self.assertEqual(self.pushes(), 1)
        self.assertIn("models-up: UNMEASURED: the preset is experimental and serves bonsai-2-27b, which no probe has measured", printed)

    def test_a_measured_or_partial_model_prints_no_unmeasured_line(self):  # mutant: every run says UNMEASURED -> red
        endpoint = self.endpoint("down", kernel=self.kernel)
        outputs, printed = self.run_job(endpoint, KAGGLE_EXPERIMENTAL="false")
        self.assertEqual(outputs["kaggle_ok"], "true", printed)
        self.assertNotIn("UNMEASURED", printed)


class HostileEndpointTest(Case):
    def state(self, endpoint: Endpoint, **over) -> str:
        cfg = modelsup.read_config(self.env(**over))
        return modelsup.endpoint_state(cfg, connect=endpoint.connect)

    def test_each_answer_is_reduced_to_one_state(self):
        cases = {"live": "up", "down": "down", "loading": "down", "unauthorized": "unauthorized", "forbidden": "unauthorized",
                 "nonjson": "odd", "nodata": "odd", "emptydata": "odd", "deep": "odd", "redirect": "odd", "huge": "odd"}
        for mode, expected in cases.items():
            with self.subTest(mode=mode):
                server = self.endpoint(mode)
                if mode == "live":
                    server.kernel = self.kernel
                    self.kernel.write(up=True)
                self.assertEqual(self.state(server), expected)

    def test_a_redirect_is_not_followed_and_the_key_goes_nowhere_else(self):
        other = self.endpoint("live")
        server = self.endpoint("redirect", other=other)
        outputs, _ = self.run_job(server)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "odd_answer"})
        self.assertEqual(other.requests, [], "the other host was never contacted")
        self.assertEqual(self.kernel.calls(), [])

    def test_a_401_stops_the_job_before_kaggle_is_asked(self):
        server = self.endpoint("unauthorized")
        outputs, _ = self.run_job(server)
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "rejected_key"})
        self.assertEqual((self.kernel.calls(), self.pushes()), ([], 0))

    def test_a_huge_body_is_cut_off_after_the_cap(self):
        server = self.endpoint("huge")
        self.assertEqual(self.state(server), "odd")
        time.sleep(0.2)
        self.assertLess(server.bytes_sent, 8 * 1024 * 1024, "the client stopped reading near the cap")

    def test_a_body_that_drips_past_the_time_cap_is_odd(self):
        ticks = iter(range(0, 100000, 20))  # each read of the clock is twenty seconds later
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        cfg = modelsup.read_config(self.env())
        got = modelsup.endpoint_state(cfg, connect=server.connect, clock=lambda: float(next(ticks)))
        self.assertEqual(got, "odd")

    def test_a_body_that_trickles_a_byte_at_a_time_ends_at_the_deadline_on_the_real_clock(self):
        # F3: read(4096) used to block until 4096 bytes arrived (about 20 s at 5 ms a byte against a 1 s cap).
        server = self.endpoint("trickle")
        cfg = modelsup.read_config(self.env())
        with mock.patch.object(modelsup, "PROBE_SECONDS", 1.0):
            started = time.monotonic()
            got = modelsup.endpoint_state(cfg, connect=server.connect)
            elapsed = time.monotonic() - started
        self.assertEqual(got, "odd")
        self.assertLess(elapsed, 3.0)

    def test_a_server_that_goes_silent_before_the_response_line_or_after_the_headers_ends_at_the_deadline_too(self):
        import socket
        for head, expected in ((b"", "down"), (b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n", "odd")):
            with self.subTest(sent=head[:12]):
                listener = socket.socket()
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                self.addCleanup(listener.close)
                port = listener.getsockname()[1]
                held = []

                def accept(listener=listener, head=head, held=held):
                    conn, _ = listener.accept()
                    held.append(conn)  # kept open and silent
                    conn.recv(65536)
                    if head:
                        conn.sendall(head)

                threading.Thread(target=accept, daemon=True).start()
                connect = lambda _d, port=port: http.client.HTTPConnection("127.0.0.1", port, timeout=30)  # noqa: E731 - long own timeout
                cfg = modelsup.read_config(self.env())
                with mock.patch.object(modelsup, "PROBE_SECONDS", 1.0):
                    started = time.monotonic()
                    got = modelsup.endpoint_state(cfg, connect=connect)
                    elapsed = time.monotonic() - started
                for conn in held:
                    conn.close()
                self.assertEqual(got, expected)
                self.assertLess(elapsed, 3.0)

    def trickle(self, lead: bytes, lines: list[bytes], gap: float):
        """A server that sends ``lead`` and then one chunk every ``gap`` seconds (a header or status-line trickle). Returns connect."""
        import socket
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        stop = threading.Event()
        self.addCleanup(stop.set)

        def accept():
            conn, _ = listener.accept()
            try:
                conn.recv(65536)
                conn.sendall(lead)
                for piece in lines:
                    if stop.wait(gap):
                        return
                    conn.sendall(piece)
            except OSError:
                pass
            finally:
                conn.close()

        threading.Thread(target=accept, daemon=True).start()
        # a long own socket timeout: only the total deadline can cut the exchange short
        return lambda _d: http.client.HTTPConnection("127.0.0.1", port, timeout=30)

    def timed_state(self, connect) -> tuple[str, float]:
        cfg = modelsup.read_config(self.env())
        with mock.patch.object(modelsup, "PROBE_SECONDS", 1.0):
            started = time.monotonic()
            got = modelsup.endpoint_state(cfg, connect=connect)
            return got, time.monotonic() - started

    def test_headers_that_trickle_one_line_at_a_time_end_at_the_total_deadline(self):
        # F1 (round 2): every receive arrives inside the per-receive timeout, so only a total deadline can stop it (was 50 s)
        connect = self.trickle(b"HTTP/1.1 200 OK\r\n", [b"X-A: 1\r\n"] * 60, 0.5)
        got, elapsed = self.timed_state(connect)
        self.assertIn(got, ("down", "odd"))
        self.assertLess(elapsed, 3.0)

    def test_a_status_line_that_trickles_a_byte_at_a_time_ends_at_the_total_deadline(self):
        # was 20 s: HTTP/1.1 200 OK\r\n one byte every 0.5 s
        connect = self.trickle(b"", [bytes([b]) for b in b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"], 0.5)
        got, elapsed = self.timed_state(connect)
        self.assertIn(got, ("down", "odd"))
        self.assertLess(elapsed, 3.0)

    def test_a_fast_answer_is_unaffected_by_the_total_deadline(self):
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        got, elapsed = self.timed_state(server.connect)
        self.assertEqual(got, "up")
        self.assertLess(elapsed, 1.0)

    def test_the_timer_is_cancelled_when_the_exchange_ends(self):
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        before = threading.active_count()
        self.timed_state(server.connect)
        time.sleep(0.1)
        self.assertLessEqual(threading.active_count(), before)

    def test_the_body_read_gets_only_what_is_left_of_the_deadline(self):
        # one byte arrives half way through the allowance, then silence: the read after it must end at the deadline
        # (2 s), not a whole allowance later
        import socket
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        held = []

        def accept():
            conn, _ = listener.accept()
            held.append(conn)
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
            time.sleep(1.0)
            conn.sendall(b"x")

        threading.Thread(target=accept, daemon=True).start()
        connect = lambda _d: http.client.HTTPConnection("127.0.0.1", port, timeout=30)  # noqa: E731
        cfg = modelsup.read_config(self.env())
        with mock.patch.object(modelsup, "PROBE_SECONDS", 2.0):
            started = time.monotonic()
            got = modelsup.endpoint_state(cfg, connect=connect)
            elapsed = time.monotonic() - started
        for conn in held:
            conn.close()
        self.assertEqual(got, "odd")
        self.assertLess(elapsed, 2.5)

    def test_a_non_json_answer_is_never_a_reason_to_push(self):
        server = self.endpoint("nonjson")
        self.assertEqual(self.run_job(server)[0]["kaggle_why"], "odd_answer")
        self.assertEqual(self.pushes(), 0)

    def test_an_unreachable_endpoint_is_down(self):
        dead = self.endpoint("down")
        port = dead.port
        dead.close()
        cfg = modelsup.read_config(self.env())
        got = modelsup.endpoint_state(cfg, connect=lambda _d: http.client.HTTPConnection("127.0.0.1", port, timeout=1))
        self.assertEqual(got, "down")

    def test_the_key_is_sent_only_as_a_bearer_header_to_the_domain(self):
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        self.run_job(server)
        self.assertEqual(server.requests, [("GET", "/v1/models", True)])


class GrammarTest(Case):
    def refused(self, **over):
        with self.assertRaises(job.JobError):
            modelsup.read_config(self.env(**over))

    def test_the_url_is_https_and_a_domain_only(self):
        for url in ("http://a.ngrok-free.dev", "https://a.ngrok-free.dev:8443", "https://u:p" + "@" + "a.ngrok-free.dev",
                    "https://a.ngrok-free.dev/v1", "https://a.ngrok-free.dev?x=1", "https://a.ngrok-free.dev#x",
                    "https://127.0.0.1", "https://169.254.169.254", "https://localhost", "https://[::1]", "https://a_b.dev",
                    "https://a.b.dev\nhttps://c.d", "https://-a.b.dev", "https://a.b.dev.", "https://" + "a" * 64 + ".dev",
                    "https://a.b.dev/..", "ftp://a.b.dev", "https://a.b.dev@evil.example", "https://a.b.d\x00ev"):
            with self.subTest(url=url):
                self.refused(PIVOTAL_KAGGLE_URL=url)

    def test_a_good_url_is_taken_in_lower_case_without_the_slash(self):
        cfg = modelsup.read_config(self.env(PIVOTAL_KAGGLE_URL="https://Pivotal-Serve.ngrok-free.dev/"))
        self.assertEqual(cfg.domain, "pivotal-serve.ngrok-free.dev")

    def test_the_kaggle_account_never_reaches_argv_unless_it_is_a_name(self):
        for user in ("a/b", "-rf", "a b", "a;b", "a\nb", "a" * 65, "$(x)", "a..b", "../x", "a%2fb"):
            with self.subTest(user=user):
                self.refused(KAGGLE_USERNAME=user)

    def test_keys_are_printable_and_one_line(self):
        for bad in ("short", "has space in it 123", "line\nbreak123456", "tab\t123456789", "x" * 301, "é" * 12):
            with self.subTest(bad=bad):
                self.refused(PIVOTAL_KAGGLE_KEY=bad)
                self.refused(KAGGLE_KEY=bad)

    def test_the_model_and_the_keyless_switch_are_checked(self):
        for model in ("Q/../x", "a b", "-x", "a" * 65, "x\n"):
            self.refused(KAGGLE_MODEL=model)
        for value in ("yes", "true", "2", " 1"):
            self.refused(PIVOTAL_KEYLESS_CHECK=value)

    def test_the_job_refuses_loudly_before_anything_is_written(self):
        env = {k: v for k, v in self.env(PIVOTAL_KAGGLE_URL="https://127.0.0.1").items() if k not in ("PIV_KAGGLE",)}
        done = subprocess.run([sys.executable, "-I", str(ROOT / "engine" / "modelsup.py")], env=env, capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn("refused: PIVOTAL_KAGGLE_URL", done.stderr)
        self.assertEqual(self.out.read_text(), "")
        self.assertNotIn(KEY, done.stdout + done.stderr)

    def test_the_script_runs_with_no_endpoint_and_says_why(self):
        env = {k: v for k, v in self.env(PIVOTAL_KAGGLE_URL=None, PIVOTAL_KAGGLE_KEY=None).items()}
        done = subprocess.run([sys.executable, "-I", str(ROOT / "engine" / "modelsup.py")], env=env, capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.outputs(), {"kaggle_ok": "false", "kaggle_why": "no_endpoint"})
        self.assertIn("::warning::models-up", done.stdout)

    def test_usage(self):
        self.assertEqual(modelsup.main(["modelsup.py", "extra"], {}), 2)


class KeylessCheckTest(Case):
    def live(self) -> Endpoint:
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        return server

    def test_it_is_off_by_default(self):
        server = self.live()
        self.run_job(server)
        self.assertEqual([r for r in server.requests if not r[2]], [])

    def test_when_on_every_route_but_health_is_requested_without_the_key_and_must_be_401(self):
        server = self.live()
        outputs, _ = self.run_job(server, PIVOTAL_KEYLESS_CHECK="1")
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "live"})
        keyless = [(m, p) for m, p, k in server.requests if not k]
        self.assertEqual(keyless, list(modelsup.KEYLESS_ROUTES))
        self.assertNotIn("/health", [p for _m, p, _k in server.requests])
        self.assertEqual([r for r in server.requests if r[2] is False and r[1] == "/v1/models"][0][:2], ("GET", "/v1/models"))

    def test_a_route_that_answers_without_the_key_fails_the_check(self):
        for route_ in ("/props", "/slots", "/metrics", "/v1/chat/completions"):
            with self.subTest(route=route_):
                self.out.write_text("")
                server = self.live()
                server.open_routes = {route_}
                outputs, printed = self.run_job(server, PIVOTAL_KEYLESS_CHECK="1")
                self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "keyless_open"})
                self.assertIn(route_, printed)

    def test_a_404_or_other_non_401_answer_is_not_closed(self):
        server = self.live()
        cfg = modelsup.read_config(self.env(PIVOTAL_KEYLESS_CHECK="1"))
        for status in (200, 403, 404, 500):
            with self.subTest(status=status):
                with mock.patch.object(modelsup, "request", return_value=(status, None)):
                    self.assertEqual(modelsup.keyless_open(cfg, connect=server.connect), [p for _m, p in modelsup.KEYLESS_ROUTES])
        with mock.patch.object(modelsup, "request", return_value=(401, None)):
            self.assertEqual(modelsup.keyless_open(cfg, connect=server.connect), [])

    def test_an_unreachable_route_is_not_shown_closed(self):
        server = self.live()
        cfg = modelsup.read_config(self.env(PIVOTAL_KEYLESS_CHECK="1"))
        dead = lambda _d: http.client.HTTPConnection("127.0.0.1", 1, timeout=1)  # noqa: E731
        self.assertEqual(modelsup.keyless_open(cfg, connect=dead), [p for _m, p in modelsup.KEYLESS_ROUTES])
        self.assertEqual(modelsup.keyless_open(cfg, connect=server.connect), [])

    def test_the_check_does_not_run_when_there_is_no_session(self):
        server = self.endpoint("unauthorized")
        self.run_job(server, PIVOTAL_KEYLESS_CHECK="1")
        self.assertEqual([r for r in server.requests if r[1] != "/v1/models"], [])


class SecretScanTest(Case):
    def test_no_key_is_in_argv_a_log_an_output_the_pushed_folder_or_the_wrong_environment(self):
        server = self.endpoint(kernel=self.kernel)
        self.kernel.write(push_error="", status="COMPLETE")
        outputs, printed = self.run_job(server)
        self.assertEqual(outputs["kaggle_ok"], "true")
        calls = self.kernel.calls()
        self.assertGreaterEqual(len(calls), 3)
        for call in calls:
            self.assertNotIn(KEY, json.dumps(call["argv"]))
            self.assertNotIn(KAGGLE_KEY, json.dumps(call["argv"]), "the account key is in kaggle's environment only")
            self.assertNotIn(KEY, json.dumps(call["env"]), "kaggle never gets the endpoint key")
            self.assertEqual(call["env"].get("KAGGLE_KEY"), KAGGLE_KEY)
            self.assertEqual(call["env"].get("KAGGLE_USERNAME"), USER)
            self.assertFalse({"GITHUB_OUTPUT", "PIVOTAL_KAGGLE_KEY", "PIVOTAL_KAGGLE_URL", "GH_TOKEN"} & set(call["env"]))
        pushed = self.kernel.pushes()[0]
        for secret in (KEY, KAGGLE_KEY):
            self.assertNotIn(secret, pushed["notebook"])
            self.assertNotIn(secret, json.dumps(pushed["metadata"]))
            self.assertNotIn(secret, printed)
            self.assertNotIn(secret, self.out.read_text())

    def test_what_kaggle_prints_is_never_echoed(self):
        server = self.endpoint("down")
        self.kernel.write(push_error=f"boom {KEY} {KAGGLE_KEY}", push_exit=1)
        _, printed = self.run_job(server)
        for secret in (KEY, KAGGLE_KEY, "boom"):
            self.assertNotIn(secret, printed)

    def test_the_outputs_are_the_validated_shape(self):
        self.assertEqual(set(job.OUTPUT_RULES) & {"kaggle_ok", "kaggle_why", "kaggle_model"}, {"kaggle_ok", "kaggle_why", "kaggle_model"})
        for why in modelsup.WHY:
            job.write_outputs(str(self.out), {"kaggle_ok": "false", "kaggle_why": why})
        for bad in ("a\nkaggle_ok=true", "Has Caps", "x" * 25, ""):
            with self.assertRaises(job.JobError):
                job.write_outputs(str(self.out), {"kaggle_why": bad})
        with self.assertRaises(job.JobError):
            job.write_outputs(str(self.out), {"kaggle_ok": "yes"})

    def test_a_planted_output_file_is_appended_to_not_trusted(self):
        # This step runs no model output and no repo code, so GITHUB_OUTPUT holds only the engine's own lines.
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        self.run_job(server)
        self.assertEqual(self.out.read_text().splitlines(), ["kaggle_ok=true", "kaggle_why=live"])


URL_B = "https://pivotal-serve-bob.ngrok-free.dev"
KEY_B = "endpoint-key-bob-0123456789abcdef"
KAGGLE_KEY_B = "kaggle-account-key-bob-0123456789ab"


class PoolCase(Case):
    """Two accounts behind one repo. Each account has its own fake kernel and its own endpoint with its own key. The fake kaggle
    the job runs is a dispatcher that runs the kernel of the KAGGLE_USERNAME it is given, and refuses any other account, so a push
    to an account the list does not give the repo is a visible failure, not a quiet one."""

    def setUp(self):
        super().setUp()
        self.kernels = {"alice": self.kernel, "bob": fakekaggle.FakeKernel(self.root / "bob")}
        targets = {user: str(kernel.path) for user, kernel in self.kernels.items()}
        self.dispatch = self.root / "dispatch" / "kaggle"
        self.dispatch.parent.mkdir(parents=True, exist_ok=True)
        self.dispatch.write_text(
            "#!" + sys.executable + "\n"
            "import os\nimport sys\n"
            f"TARGETS = {targets!r}\n"
            "target = TARGETS.get(os.environ.get('KAGGLE_USERNAME', ''))\n"
            "if target is None:\n"
            "    sys.stderr.write('fake kaggle: no kernel for this account\\n')\n"
            "    sys.exit(2)\n"
            "os.execv(target, [target, *sys.argv[1:]])\n", encoding="utf-8")
        self.dispatch.chmod(0o755)
        self.alice = self.endpoint("down", kernel=self.kernels["alice"])
        self.bob = Endpoint("down", kernel=self.kernels["bob"], key=KEY_B)
        self.servers.append(self.bob)
        self.addCleanup(self.bob.close)
        self.routes = {URL.partition("//")[2]: self.alice, URL_B.partition("//")[2]: self.bob}  # by domain, as connect gets it

    def pool_env(self, declared: str | None = "alice,bob", **over) -> dict[str, str]:
        env = self.env(PIV_KAGGLE=str(self.dispatch), PIVOTAL_KAGGLE_ACCOUNT=declared, KAGGLE_USERNAME_2="bob",
                       KAGGLE_KEY_2=KAGGLE_KEY_B, PIVOTAL_KAGGLE_URL_2=URL_B, PIVOTAL_KAGGLE_KEY_2=KEY_B)
        env.update(over)
        return {k: v for k, v in env.items() if v is not None}

    def run_pool(self, declared: str | None = "alice,bob", wait: float = 3.0, **over) -> tuple[dict[str, str], str]:
        printed = io.StringIO()
        patches = mock.patch.multiple(modelsup, POLL_SECONDS=0.01, GRACE_SECONDS=0.0, PROBE_SECONDS=1.0, WAIT_SECONDS=wait)
        with patches, contextlib.redirect_stdout(printed):
            modelsup.run(self.pool_env(declared, **over), connect=lambda domain: self.routes[domain].connect(domain))
        return self.outputs(), printed.getvalue()

    def pushed_as(self, user: str) -> int:
        return len(self.kernels[user].pushes())


class PoolTest(PoolCase):
    def test_a_quota_refusal_on_the_first_slot_falls_through_to_the_second_and_is_started_there(self):  # mutant: quota stops the walk
        self.kernels["alice"].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, printed = self.run_pool()
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "started", "kaggle_slot": "2"})
        self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (1, 1), "one push each, and none repeated")
        self.assertIn("models-up: account slot 1 (quota): trying the next slot", printed)
        self.assertEqual(self.kernels["bob"].pushes()[0]["metadata"]["dataset_sources"], ["bob/pivotal-serve-secrets"])
        self.assertGreater(self.bob.keyed(), 0, "the second slot's endpoint was asked with its own key")

    def test_quota_on_every_slot_is_quota_with_one_push_each_and_no_slot_is_named(self):  # mutant: the last slot's reason is reported
        for user in self.kernels:
            self.kernels[user].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, _ = self.run_pool()
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "quota", "kaggle_slot": ""})
        self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (1, 1))

    def test_a_slot_whose_login_is_not_its_declared_name_is_refused_and_its_kernel_is_never_pushed(self):  # mutant: the check is skipped
        self.kernels["alice"].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, printed = self.run_pool(KAGGLE_USERNAME_2="carol")
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "quota", "kaggle_slot": ""})
        self.assertEqual(self.pushed_as("bob"), 0, "bob's kernel is not pushed: slot 2 is refused")
        self.assertIn("models-up: account slot 2 is refused: the KAGGLE_USERNAME of account bob is not bob", printed)
        self.assertNotIn("carol", printed, "a login is never printed")
        for secret in (KAGGLE_KEY_B, KEY_B):
            self.assertNotIn(secret, printed, "a refused slot's key is never printed")
            self.assertNotIn(secret, self.out.read_text(), "a refused slot's key is never written to the outputs")

    def test_an_empty_slot_is_refused_and_never_pushed(self):  # mutant: the empty key is pushed with
        self.kernels["alice"].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, printed = self.run_pool(KAGGLE_KEY_2="")
        self.assertEqual(outputs["kaggle_why"], "quota")
        self.assertEqual(self.pushed_as("bob"), 0, "bob's kernel is not pushed: its key is empty")
        self.assertIn("models-up: account slot 2 is refused: the KAGGLE_KEY of account bob is not set", printed)

    def test_a_refused_slot_that_answers_live_is_reused_without_a_push_or_a_kernel_call(self):  # mutant: a refused slot is not asked
        self.bob.mode = "live"
        self.bob.kernel = None
        outputs, _ = self.run_pool(KAGGLE_USERNAME="eve")  # slot 1 is refused: its login is not alice
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "live", "kaggle_slot": "2"})
        self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (0, 0))
        self.assertEqual(self.kaggle_reads(), 0, "no kernel status is read for a refused slot")

    def test_a_refused_first_slot_with_a_live_endpoint_is_never_asked_nor_chosen_on_a_login_mismatch(self):  # mutant: the refusal comes after the endpoint look
        self.alice.mode = "live"
        self.alice.kernel = None
        self.kernels["bob"].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, printed = self.run_pool(KAGGLE_USERNAME="eve")  # slot 1 is refused: its login is not alice
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "quota", "kaggle_slot": ""})
        self.assertEqual(self.alice.requests, [], "the refused slot's endpoint is never asked: the refusal comes first")
        self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (0, 1))
        self.assertIn("models-up: account slot 1 is refused: the KAGGLE_USERNAME of account alice is not alice", printed)

    def test_a_refused_first_slot_with_a_live_endpoint_is_never_asked_nor_chosen_on_an_empty_key(self):  # mutant: the empty key is checked after the endpoint look
        self.alice.mode = "live"
        self.alice.kernel = None
        self.kernels["bob"].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        outputs, printed = self.run_pool(KAGGLE_KEY="")  # slot 1 is refused: its key is empty
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "quota", "kaggle_slot": ""})
        self.assertEqual(self.alice.requests, [], "the refused slot's endpoint is never asked: the refusal comes first")
        self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (0, 1))
        self.assertIn("models-up: account slot 1 is refused: the KAGGLE_KEY of account alice is not set", printed)

    def test_a_name_listed_twice_refuses_the_list_with_its_word_and_contacts_nothing(self):  # mutant: the duplicate is taken as two slots
        outputs, _ = self.run_pool("alice,alice")
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "accounts_refused", "kaggle_slot": ""})
        self.assertEqual((self.alice.requests, self.bob.requests), ([], []), "nothing is contacted")
        self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (0, 0))

    def test_a_list_that_is_not_a_list_of_account_names_refuses_the_list_with_its_word(self):  # mutant: the shape is not checked
        for bad in ("alice, bob", "alice,bob,carol,dave", "alice,,bob", "KGAT_" + "0123456789abcdef0123456789abcdef", "a/b", "-lead"):
            with self.subTest(declared=bad):
                outputs, _ = self.run_pool(bad)
                self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "accounts_refused", "kaggle_slot": ""})
                self.assertEqual((self.alice.requests, self.bob.requests), ([], []), "nothing is contacted")

    def test_a_declared_slot_with_malformed_secrets_refuses_the_whole_list_before_any_look(self):  # mutant: the bad slot is read after the first slot is tried
        for over in ({"PIVOTAL_KAGGLE_URL_2": "http://bob.example"}, {"PIVOTAL_KAGGLE_KEY_2": "short"}, {"KAGGLE_KEY_2": "short"}):
            with self.subTest(over=over):
                outputs, printed = self.run_pool(**over)
                self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "accounts_refused", "kaggle_slot": ""})
                self.assertIn("account slot 2 is refused", printed)
                self.assertEqual((self.alice.requests, self.bob.requests), ([], []), "nothing is contacted, not even the first slot")
                self.assertEqual((self.pushed_as("alice"), self.pushed_as("bob")), (0, 0))
                self.assertNotIn(KEY_B, printed)
                self.assertNotIn(KAGGLE_KEY_B, printed)

    def test_a_refused_list_reaches_build_and_review_as_a_word_that_skips_kaggle_with_no_probe(self):  # mutant: the word is not read as a refusal
        outputs, _ = self.run_pool("alice,alice")
        env = {"KAGGLE_WHY": outputs["kaggle_why"], "GROQ_API_KEY": "g" * 20, "PIVOTAL_KAGGLE_KEY": KEY}
        self.assertTrue(buildjob.kaggle_refused(env), "build and review skip kaggle on it, as on quota")
        # buildjob's own rule when the gate is up: no endpoint is probed, and every kaggle entry is skipped as quota.
        chain = [route.parse_entry("pi:kaggle/qwen"), route.parse_entry("pi:groq/llama")]
        chosen = route.route(chain, route.make_probe(env, quota=True), strict_first=True)
        self.assertEqual(chosen.entry.spec, "pi:groq/llama")
        self.assertEqual([f.text for f in chosen.fell_back], ["fell_back: pi:kaggle/qwen → pi:groq/llama (quota)"])

    def test_a_refused_first_slot_is_the_word_even_when_a_later_slot_stops_with_its_own_reason(self):  # mutant: the later slot's reason is written
        self.alice.mode = "live"
        self.alice.kernel = None
        self.kernels["bob"].write(push_error="boom", push_exit=1)  # slot 2's push fails: a reason that stops the walk
        outputs, _ = self.run_pool(KAGGLE_USERNAME="eve")  # slot 1 is refused: the build would be handed slot 1's pair
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "slot_refused", "kaggle_slot": ""})
        self.assertEqual(self.alice.requests, [], "the refused slot's endpoint is never asked")
        self.assertTrue(buildjob.kaggle_refused({"KAGGLE_WHY": outputs["kaggle_why"]}))

    def test_a_refused_first_slot_that_leaves_no_session_is_a_word_build_and_review_skip_kaggle_on(self):  # mutant: slot_refused is not a skip word
        outputs, _ = self.run_pool(KAGGLE_USERNAME="eve", PIVOTAL_KAGGLE_URL_2="")  # slot 1 refused, slot 2 has no endpoint
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "slot_refused", "kaggle_slot": ""})
        self.assertTrue(buildjob.kaggle_refused({"KAGGLE_WHY": "slot_refused"}), "slot 1's endpoint pair is never used by build")

    def test_a_refused_first_slot_with_a_second_slot_that_answers_without_the_key_is_slot_refused(self):  # mutant: the override runs before the keyless check
        self.alice.mode = "live"
        self.alice.kernel = None
        self.bob.mode = "live"
        self.bob.kernel = None
        self.bob.open_routes = {"/props"}  # slot 2 answers the keyless GET /props: the keyless check fails it, and slot 2 is not used
        outputs, printed = self.run_pool(KAGGLE_USERNAME="eve", PIVOTAL_KEYLESS_CHECK="1")  # slot 1 is refused: its login is not alice
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "slot_refused", "kaggle_slot": ""})
        self.assertIn("models-up: answered without the key: /props", printed)
        self.assertEqual(self.alice.requests, [], "the refused slot's endpoint is never asked")
        self.assertEqual(self.pushed_as("bob"), 0, "no push: slot 2's session is live already")
        self.assertTrue(buildjob.kaggle_refused({"KAGGLE_WHY": outputs["kaggle_why"]}), "slot 1's endpoint pair is never used by build")

    def test_a_quota_on_the_first_slot_then_a_keyless_failure_on_the_second_is_keyless_open_and_build_skips_kaggle(self):  # mutant: keyless_open is not a skip word
        self.kernels["alice"].write(push_error="Kernel push error: Maximum weekly GPU quota of 30.00 hours reached.", push_exit=1)
        self.bob.open_routes = {"/props"}  # slot 2 starts, then answers the keyless GET /props: no slot is used
        outputs, printed = self.run_pool(PIVOTAL_KEYLESS_CHECK="1")
        self.assertEqual(outputs, {"kaggle_ok": "false", "kaggle_why": "keyless_open", "kaggle_slot": ""})
        self.assertIn("models-up: account slot 1 (quota): trying the next slot", printed)
        self.assertIn("models-up: answered without the key: /props", printed)
        self.assertEqual(self.pushed_as("bob"), 1, "slot 2 was started, and its session is not used")
        self.assertTrue(buildjob.kaggle_refused({"KAGGLE_WHY": outputs["kaggle_why"]}), "build and review skip kaggle on it, with no probe")

    def test_one_declared_account_is_slot_one_and_the_output_names_it(self):  # mutant: the slot is not written for a declared list
        outputs, _ = self.run_pool("alice")
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "started", "kaggle_slot": "1"})

    def test_no_declared_list_writes_no_slot_output(self):  # mutant: kaggle_slot is written for the default account
        outputs, _ = self.run_pool(None)
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "started"})


class SlotRuleParityTest(unittest.TestCase):
    """engine/modelsup.account_names and piv's init.account_names are the same rule for the same list (they are two copies)."""

    def test_the_two_copies_agree_on_every_sample(self):
        sys_path = str(ROOT / "gh-piv")
        import sys as _sys
        if sys_path not in _sys.path:
            _sys.path.insert(0, sys_path)
        from piv import init
        for value in ("", "alice", "alice,bob", "alice,bob,carol", "alice,bob,carol,dave", "alice,alice", "alice, bob",
                      "alice,,bob", "KGAT_" + "0123456789abcdef0123456789abcdef", "a/b", "-lead", "x" * 65, "ok_name-1"):
            with self.subTest(value=value):
                try:
                    engine_answer = modelsup.account_names(value)
                except job.JobError:
                    engine_answer = None
                self.assertEqual(engine_answer, init.account_names(value))


class RecheckTest(Case):
    def test_a_build_recheck_is_one_probe_with_the_key(self):
        server = self.endpoint("live")
        server.kernel = self.kernel
        self.kernel.write(up=True)
        self.assertEqual(modelsup.recheck(self.env(), connect=server.connect), "up")
        self.assertEqual(server.requests, [("GET", "/v1/models", True)])
        self.assertEqual(self.kernel.calls(), [])

    def test_a_recheck_that_does_not_see_a_model_server_is_down(self):
        for mode in ("down", "unauthorized", "nonjson", "redirect", "loading"):
            with self.subTest(mode=mode):
                self.assertNotEqual(modelsup.recheck(self.env(), connect=self.endpoint(mode).connect), "up")
        server = self.endpoint("live")
        for over in ({"PIVOTAL_KAGGLE_URL": None}, {"PIVOTAL_KAGGLE_KEY": None}, {"PIVOTAL_KAGGLE_URL": "https://127.0.0.1"},
                     {"PIVOTAL_KAGGLE_KEY": "short"}):
            self.assertNotEqual(modelsup.recheck(self.env(**over), connect=server.connect), "up", over)
        self.assertEqual(server.requests, [])

    def test_a_recheck_names_what_it_saw(self):
        words = {"live": "up", "unauthorized": "unauthorized", "down": "down", "nonjson": "odd", "redirect": "odd"}
        for mode, word in words.items():
            with self.subTest(mode=mode):
                self.assertEqual(modelsup.recheck(self.env(), connect=self.endpoint(mode).connect), word)
        self.assertEqual(modelsup.recheck(self.env(PIVOTAL_KAGGLE_URL=None)), "down")

    def test_the_build_hook_asks_modelsup(self):
        entry = route.parse_entry("pi:kaggle/qwen")
        with mock.patch.object(modelsup, "recheck", return_value="down") as asked:
            self.assertEqual(buildjob.recheck_endpoint(entry, {"A": "b"}), "down")
        asked.assert_called_once_with({"A": "b"})
        with mock.patch.object(modelsup, "recheck", return_value="up"):
            self.assertEqual(buildjob.recheck_endpoint(entry, {}), "up")

    def test_a_build_with_no_endpoint_secret_falls_through_as_endpoint_down(self):
        entries = (route.parse_entry("pi:kaggle/qwen"), route.parse_entry("pi:groq/llama"))
        env = {"PIVOTAL_KAGGLE_KEY": KEY, "GROQ_API_KEY": "g" * 20}
        down, rejected = buildjob.kaggle_down(env, entries)
        chosen = route.route(list(entries), route.make_probe(env, down=down, rejected=rejected), strict_first=True)
        self.assertEqual(chosen.entry.spec, "pi:groq/llama")
        self.assertEqual([f.text for f in chosen.fell_back], ["fell_back: pi:kaggle/qwen → pi:groq/llama (endpoint down)"])


class PlanOutputTest(unittest.TestCase):
    def preset(self, **extra):
        return route.parse_preset({"name": "p", "tiers": {"build": ["pi:kaggle/qwen3.6-35b-a3b@high", "pi:groq/x"],
                                                          "review": ["pi:groq/y"]}, **extra})

    def test_the_presets_kaggle_model_is_kept(self):
        self.assertEqual(self.preset(kaggle={"model": "qwen3.6-35b-a3b"}).kaggle_model, "qwen3.6-35b-a3b")
        self.assertIsNone(self.preset().kaggle_model)

    def test_a_malformed_or_inconsistent_kaggle_key_is_refused(self):
        for bad in ("qwen", {}, {"model": 3}, {"model": "A/B"}, {"model": "qwen3.6-35b-a3b", "x": 1}, {"model": "gemma"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preset(kaggle=bad)

    def test_plan_names_the_model_from_the_preset_or_the_one_kaggle_entry(self):
        self.assertEqual(plan.kaggle_model(self.preset(kaggle={"model": "qwen3.6-35b-a3b"})), "qwen3.6-35b-a3b")
        self.assertEqual(plan.kaggle_model(self.preset()), "qwen3.6-35b-a3b")
        mixed = route.parse_preset({"name": "m", "tiers": {"build": ["pi:kaggle/a", "pi:kaggle/b"], "review": ["pi:groq/y"]}})
        self.assertEqual(plan.kaggle_model(mixed), "", "two models and no kaggle.model: models-up never guesses")
        none = route.parse_preset({"name": "n", "tiers": {"build": ["pi:groq/a"], "review": ["pi:groq/y"]}})
        self.assertEqual(plan.kaggle_model(none), "")

    def test_the_budget_is_twelve_minutes_of_poll_inside_the_job_timeout(self):
        self.assertGreaterEqual(modelsup.JOB_MINUTES * 60, modelsup.WAIT_SECONDS + modelsup.PUSH_SECONDS)


if __name__ == "__main__":
    unittest.main()


ENGINE_DATASET_VAR = "PIVOTAL_KAGGLE_ENGINE_DATASET"
ENGINE_SHA_VAR = "PIVOTAL_KAGGLE_ENGINE_SHA256"


def pair_env(dataset, sha):
    return {ENGINE_DATASET_VAR: dataset, ENGINE_SHA_VAR: sha}


class EnginePinTest(unittest.TestCase):
    """PIVOTAL_KAGGLE_ENGINE_DATASET and PIVOTAL_KAGGLE_ENGINE_SHA256: both or neither, each one checked (engine_pin)."""

    SHA = "ab" * 32

    def test_unset_or_empty_is_no_prebuilt_engine(self):
        self.assertIsNone(modelsup.engine_pin({}))
        self.assertIsNone(modelsup.engine_pin(pair_env("", "")))

    def test_a_valid_pair_is_the_dataset_and_the_sha256_in_lower_case(self):
        self.assertEqual(modelsup.engine_pin(pair_env("aa0008/sysop-llama-cuda", self.SHA.upper())),
                         ("aa0008/sysop-llama-cuda", self.SHA))

    def test_one_of_the_pair_alone_is_refused(self):
        for env in (pair_env("aa0008/sysop-llama-cuda", ""), pair_env("", self.SHA), {ENGINE_SHA_VAR: self.SHA}):
            with self.subTest(env=sorted(env)), self.assertRaisesRegex(job.JobError, "set together or not at all"):
                modelsup.engine_pin(env)

    def test_a_name_that_is_not_owner_slash_name_is_refused(self):
        for name in ("aa0008", "aa0008/x/y", "aa 0008/x", "-aa/x", "aa0008/", "/x", "aa0008/x.y", "aa0008/x ", "aa0008/" + "x" * 65,
                     "aa0008/\u00e9"):
            with self.subTest(name=name), self.assertRaisesRegex(job.JobError, "is not owner/name"):
                modelsup.engine_pin(pair_env(name, self.SHA))

    def test_the_serve_secrets_dataset_is_never_the_engine(self):
        for name in (f"{USER}/pivotal-serve-secrets", "other/pivotal-serve-secrets"):
            with self.subTest(name=name), self.assertRaisesRegex(job.JobError, "serve secrets dataset"):
                modelsup.engine_pin(pair_env(name, self.SHA))

    def test_a_sha256_that_is_not_64_hex_digits_is_refused(self):
        for sha in ("ab" * 31, "ab" * 33, "zz" * 32, "ab" * 31 + "a ", "sha256:" + "ab" * 32):
            with self.subTest(sha=sha), self.assertRaisesRegex(job.JobError, "is not 64 hex digits"):
                modelsup.engine_pin(pair_env("aa0008/sysop-llama-cuda", sha))


class EngineJobTest(Case):
    """models-up attaches the engine dataset beside the secrets dataset only for a valid pair, and refuses the job, before anything
    is contacted or written, for anything else."""

    ENGINE = "aa0008/sysop-llama-cuda"
    SHA = "cd" * 32

    def test_a_valid_pair_is_attached_beside_the_secrets_dataset_and_its_hash_is_in_the_notebook(self):
        endpoint = self.endpoint(kernel=self.kernel)
        outputs, printed = self.run_job(endpoint, **pair_env(self.ENGINE, self.SHA))
        self.assertEqual(outputs, {"kaggle_ok": "true", "kaggle_why": "started"})
        push = self.kernel.pushes()[0]
        self.assertEqual(push["metadata"]["dataset_sources"], [f"{USER}/pivotal-serve-secrets", self.ENGINE])
        self.assertIn(self.SHA, push["notebook"])
        self.assertIn(self.ENGINE, push["notebook"])

    def test_without_a_pair_the_notebook_attaches_the_secrets_dataset_alone(self):
        endpoint = self.endpoint(kernel=self.kernel)
        self.run_job(endpoint)
        self.assertEqual(self.kernel.pushes()[0]["metadata"]["dataset_sources"], [f"{USER}/pivotal-serve-secrets"])
        self.assertNotIn(self.SHA, self.kernel.pushes()[0]["notebook"])

    def test_a_malformed_pair_refuses_the_job_before_anything_is_contacted_or_written(self):
        bad = (pair_env("not a name", self.SHA), pair_env(self.ENGINE, "xyz"), {ENGINE_DATASET_VAR: self.ENGINE},
               pair_env(f"{USER}/pivotal-serve-secrets", self.SHA))
        for over in bad:
            endpoint = self.endpoint("down", kernel=self.kernel)
            with self.subTest(over=sorted(over.items())), self.assertRaises(job.JobError):
                self.run_job(endpoint, **over)
            self.assertEqual(endpoint.requests, [])
            self.assertEqual(self.out.read_text(), "")
        self.assertEqual(self.pushes(), 0)
        self.assertEqual(self.kaggle_reads(), 0)

    def test_the_job_entry_point_refuses_a_malformed_pair_with_exit_one_and_no_output(self):
        env = self.env(**pair_env("nope", self.SHA))
        done = subprocess.run([sys.executable, "-I", str(ROOT / "engine" / "modelsup.py")], env=env, capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"refused: {ENGINE_DATASET_VAR} is not owner/name", done.stderr)
        self.assertEqual(self.out.read_text(), "")


class EngineGrammarParityTest(unittest.TestCase):
    """The engine dataset's grammar is written in engine/modelsup.py and in kaggle/render.py (the renderer the notebook comes from).
    The two must accept the same names."""

    def test_the_two_copies_accept_the_same_names(self):
        spec = importlib.util.spec_from_file_location("pivotal_kaggle_render_parity", ROOT / "kaggle" / "render.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(modelsup.ENGINE_DATASET.pattern, module.ENGINE_DATASET.pattern)
        samples = ("aa0008/sysop-llama-cuda", "a/b", "A1_-x/Y-2_z", "-x/y", "x/", "/y", "x/y/z", "x y/z", "a/" + "b" * 64,
                   "a/" + "b" * 63, "\u00e9/x", "x/y\n")
        for name in samples:
            with self.subTest(name=name):
                self.assertEqual(bool(modelsup.ENGINE_DATASET.fullmatch(name)), bool(module.ENGINE_DATASET.fullmatch(name)))
