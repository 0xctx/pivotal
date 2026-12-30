"""Your own GPU endpoint ([gpu]) with fakes: the check, the router node, the gpu job, the Kaggle box, kernel, Modal app."""

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

from helpers import PINS, ROOT, needs_docker

from pivotal import endpoint, kgpu, spec
from pivotal import run as runmod

GPU = {"model": "qwen4-35b-a3b", "hosts": ["kaggle", "modal"], "wait": "8m",
       "kaggle": {"kernel": "someone/pivotal-gpu", "url": "https://calm-otter-12.ngrok-free.app"},
       "modal": {"workspace": "someone"}}
SECRETS = {"KAGGLE_API_TOKEN": "k" * 40, "NGROK_AUTHTOKEN": "n" * 40, "GPU_ENDPOINT_KEY": "e" * 43,
           "MODAL_PROXY_KEY": "wk-" + "a" * 20, "MODAL_PROXY_SECRET": "ws-" + "b" * 20, "GEMINI_API_KEY": "g" * 30}
MODEL = "qwen4-35b-a3b"


def sp(**gpu):
    return spec.check({"model": "coder", "review": "gemini/y", "models": {"coder": [f"gpu/{MODEL}", "gemini/a"]},
                       "gpu": dict(GPU, **gpu), "jobs": {"fix": {"agent": "omp", "issue": "pivotal",
                                                                 "writes": ["src/**"], "verify": "make test"}}}, PINS)


class Endpoint:
    """A fake endpoint per base URL: 'up' (keyed only), 'open' (no key needed), 'down', or 'cold' for n calls."""

    def __init__(self, **state):
        self.state, self.calls = state, []

    def __call__(self, method, address, headers, body=None, timeout=20):
        self.calls.append((method, address, dict(headers)))
        base = address.split("/v1/")[0]
        s = self.state.get(base, "down")
        if isinstance(s, int):  # cold: refuses keyless at once, serves the key after n keyed calls
            if "Authorization" not in headers:
                return 401, b""
            self.state[base] = s - 1 if s > 1 else "up"
            return 503, b""
        if s == "down":
            return 0, b""
        if s == "open" or "Authorization" in headers:
            return 200, json.dumps({"data": [{"id": MODEL}]}).encode()
        return 401, b""


KAGGLE, MODAL = "https://calm-otter-12.ngrok-free.app", "https://someone--pivotal-gpu.modal.run"


class Check(unittest.TestCase):
    def test_a_keyed_endpoint_passes_and_an_open_one_is_refused(self):
        s = sp()
        self.assertEqual(endpoint.check(s, "kaggle", SECRETS, Endpoint(**{KAGGLE: "up"})), "")
        self.assertIn("answers without the key", endpoint.check(s, "kaggle", SECRETS, Endpoint(**{KAGGLE: "open"})))
        self.assertIn("not answering", endpoint.check(s, "kaggle", SECRETS, Endpoint()))

    def test_the_router_node_carries_each_hosts_credential(self):
        s = sp()
        node, note = endpoint.node(s, SECRETS, Endpoint(**{KAGGLE: "up"}))
        self.assertEqual(node, {"prefix": "gpu", "baseUrl": KAGGLE + "/v1", "apiKey": SECRETS["GPU_ENDPOINT_KEY"],
                                "headers": {"ngrok-skip-browser-warning": "1"}})
        self.assertIn("served from kaggle", note)
        node, _ = endpoint.node(s, SECRETS, Endpoint(**{KAGGLE: "down", MODAL: "up"}))
        self.assertEqual(node["apiKey"], SECRETS["MODAL_PROXY_KEY"] + "." + SECRETS["MODAL_PROXY_SECRET"])
        self.assertEqual(node["baseUrl"], MODAL + "/v1")
        node, note = endpoint.node(s, SECRETS, Endpoint())
        self.assertIsNone(node)
        self.assertIn("the next model in the list served", note)
        self.assertNotIn(SECRETS["GPU_ENDPOINT_KEY"], note)

    def test_a_down_gpu_drops_out_of_every_list_so_the_next_model_serves(self):
        self.assertEqual(endpoint.without({"coder": [f"gpu/{MODEL}", "gemini/a"], "x": ["groq/b"]}),
                         {"coder": ["gemini/a"], "x": ["groq/b"]})


class Up(unittest.TestCase):
    def clock(self):
        t = [0.0]
        return (lambda: t[0]), (lambda s: t.__setitem__(0, t[0] + s))

    def test_an_up_endpoint_is_reused_without_a_push(self):
        kicked = []
        notes = endpoint.up(sp(), SECRETS, kicked.append, Endpoint(**{KAGGLE: "up"}))
        self.assertEqual(notes, ["kaggle: up"])
        self.assertEqual(kicked, [])

    def test_a_kaggle_kernel_still_queued_falls_through_to_modal_then_the_next_model(self):
        clock, sleep = self.clock()
        jobs = []
        notes = endpoint.up(sp(), SECRETS, lambda j: jobs.append(j) or {"state": "queued"}, Endpoint(),
                            clock=clock, sleep=sleep)
        self.assertEqual(notes[0], "kaggle: queued after 8m")
        self.assertIn("modal: cold after 8m", notes)
        self.assertEqual(notes[-1], "the legs use the next model in each list")
        self.assertEqual(jobs, [{"kernel": "someone/pivotal-gpu", "url": KAGGLE, "wait": 480}])
        self.assertLessEqual(clock(), 480 + 10)  # the wait bounds the Modal wake-up

    def test_a_cold_modal_container_is_woken_by_keyed_requests(self):
        clock, sleep = self.clock()
        notes = endpoint.up(sp(hosts=["modal"]), SECRETS, None, Endpoint(**{MODAL: 3}), clock=clock, sleep=sleep)
        self.assertEqual(notes, ["modal: up after a start"])

    def test_a_started_endpoint_that_fails_the_check_says_why_not_up(self):
        # the kernel reports up, but the endpoint answers without the key: the note says so, never "up"
        notes = endpoint.up(sp(hosts=["kaggle"]), SECRETS, lambda j: {"state": "up"}, Endpoint(**{KAGGLE: "open"}))
        self.assertIn("answers without the key", notes[0])
        self.assertNotIn("up after", notes[0])

    def test_a_host_without_its_secrets_is_named_and_skipped(self):
        notes = endpoint.up(sp(), {"MODAL_PROXY_KEY": "x" * 20, "MODAL_PROXY_SECRET": "y" * 20}, None,
                            Endpoint(**{MODAL: "up"}))
        self.assertIn("kaggle: needs setup", notes[0])
        self.assertIn("NGROK_AUTHTOKEN (for gpu on kaggle)", notes[0])
        self.assertEqual(notes[1], "modal: up")


class NeedsSetup(unittest.TestCase):
    def test_a_job_that_names_gpu_lists_each_hosts_missing_secrets(self):
        s = sp()
        lacking = runmod.missing_secrets(s["jobs"]["fix"], s, {"GEMINI_API_KEY": "g" * 30})
        self.assertIn("GPU_ENDPOINT_KEY (for gpu on kaggle)", lacking)
        self.assertIn("MODAL_PROXY_SECRET (for gpu on modal)", lacking)
        self.assertEqual(runmod.missing_secrets(s["jobs"]["fix"], s, SECRETS), [])
        from pivotal import doctor
        self.assertTrue(all(doctor.NEED.fullmatch(x) for x in lacking))
        # gpu-deploy needs only the two Modal deploy tokens
        self.assertEqual(runmod.missing_secrets(s["jobs"]["gpu-deploy"], s, {}), ["MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"])


class Config(unittest.TestCase):
    def test_each_host_gets_pinned_files_from_the_revision_and_no_secret(self):
        s = sp()
        k, m = endpoint.config(s, PINS, "kaggle"), endpoint.config(s, PINS, "modal")
        rev = spec.gpu_catalog()[MODEL]["revision"]
        for c in (k, m):
            self.assertTrue(all(f["url"].startswith(f"https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/{rev}/")
                                and len(f["sha256"]) == 64 for f in c["files"]))
            self.assertEqual(c["flags"], ["-ot", "per_layer_token_embd=CPU"])
        self.assertEqual(k["llama"], PINS["llama"]["kaggle"])
        self.assertEqual(m["image"], PINS["llama"]["image"])
        self.assertGreater(m["memory"], 8192 + 10_000)  # the 11.5 GB n-gram table stays in RAM
        text = json.dumps([k, m])
        self.assertFalse(any(v in text for v in SECRETS.values()))

    def test_the_catalog_is_complete_and_owns_no_flag_the_hosts_set(self):
        owned = {"-m", "--model", "--alias", "--host", "--port", "-c", "--ctx-size", "--api-key", "--api-key-file",
                 "-ngl", "--n-gpu-layers"}
        for name, m in spec.gpu_catalog().items():
            with self.subTest(name):
                self.assertRegex(m["revision"], r"^[0-9a-f]{40}$")
                self.assertIn("read 2026-12-18", m["source"])
                self.assertEqual(set(m["hosts"]), {"modal", "kaggle"})
                for h in m["hosts"].values():
                    self.assertTrue(h["files"] and all(len(f["sha256"]) == 64 and f["size"] > 0 for f in h["files"]))
                    self.assertFalse(owned & set(h["flags"]))
                # the first file is the one that loads onto the GPU: it must fit beside an agent's context
                self.assertLess(m["hosts"]["modal"]["files"][0]["size"], 19.5e9)  # Modal L4: 24 GB
                self.assertLess(m["hosts"]["kaggle"]["files"][0]["size"], 24e9)  # Kaggle T4 x2: 2 x 15 GB


class FakeKaggle:
    def __init__(self, status="queued", existing=None):
        self.status, self.pushed, self.datasets, self.existing = status, [], [], existing

    def dataset_status(self, ds, format=None):
        if format:
            return json.dumps({"status": "ready"})
        if not self.existing:
            raise RuntimeError("404 not found")
        return "ready"

    def dataset_create_version(self, folder, *a, **kw):
        self.datasets.append(sorted(p.name for p in Path(folder).iterdir()))

    def dataset_create_new(self, folder, **kw):
        self.datasets.append(sorted(p.name for p in Path(folder).iterdir()))

    def kernels_push(self, folder):
        self.pushed.append(json.loads((Path(folder) / "kernel-metadata.json").read_text()))

    def kernels_status(self, kernel):
        return types.SimpleNamespace(status=f"KernelWorkerStatus.{self.status.upper()}")


class KaggleBox(unittest.TestCase):
    JOB = {"kernel": "someone/pivotal-gpu", "url": KAGGLE, "wait": 480, "config": {"alias": MODEL}, "source": "print(1)"}

    def test_a_kernel_that_stays_queued_is_reported_within_wait(self):
        t = [0.0]
        api, work = FakeKaggle(), Path(tempfile.mkdtemp())
        kgpu.answers = lambda url, key, model: False
        out = kgpu.up(api, self.JOB, work, SECRETS, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        self.assertEqual(out["state"], "queued")
        self.assertLessEqual(t[0], 480 + kgpu.POLL_S)
        meta = api.pushed[0]
        self.assertEqual((meta["machine_shape"], meta["is_private"], meta["enable_internet"]), ("NvidiaTeslaT4", True, True))
        self.assertEqual(meta["dataset_sources"], ["someone/pivotal-gpu-secrets"])
        self.assertIn("secrets.json", api.datasets[0])
        self.assertFalse((work / "ds" / "secrets.json").exists())  # removed after the upload
        nb = json.loads((work / "kernel" / "serve.ipynb").read_text())
        self.assertEqual(nb["cells"][0]["source"], "print(1)")
        self.assertNotIn(SECRETS["GPU_ENDPOINT_KEY"], json.dumps(nb) + json.dumps(meta))

    def test_an_endpoint_that_answers_is_reused_and_nothing_is_pushed(self):
        api = FakeKaggle()
        kgpu.answers = lambda url, key, model: True
        self.assertEqual(kgpu.up(api, self.JOB, Path(tempfile.mkdtemp()), SECRETS), {"state": "up", "pushed": False})
        self.assertEqual(api.pushed, [])

    def test_an_endpoint_serving_another_model_is_not_reused(self):
        import io
        from unittest import mock
        body = json.dumps({"data": [{"id": "laguna-xs-2.1"}]}).encode()

        class R(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        with mock.patch.object(kgpu.urllib.request, "urlopen", lambda req, timeout=0: R(body)):
            self.assertFalse(type(self).real(KAGGLE, "e" * 43, MODEL))
            self.assertTrue(type(self).real(KAGGLE, "e" * 43, "laguna-xs-2.1"))

    def test_the_secrets_never_go_into_a_dataset_that_is_public(self):
        kgpu.answers = lambda url, key, model: False
        for existing, uploads in (("private", 1), ("public", 0)):
            with self.subTest(existing):
                api, work = FakeKaggle(existing=existing), Path(tempfile.mkdtemp())
                kgpu.is_private = lambda api, ds: api.existing == "private"
                def run(api=api, work=work):
                    return kgpu.up(api, self.JOB, work, SECRETS, sleep=lambda s: None,
                                   clock=iter(range(0, 10**6, 600)).__next__)
                if uploads:
                    run()
                else:
                    with self.assertRaisesRegex(PermissionError, "public"):
                        run()
                    self.assertEqual(api.pushed, [])
                self.assertEqual(len(api.datasets), uploads)
                self.assertFalse((work / "ds" / "secrets.json").exists())

    def test_a_kernel_that_errors_stops_the_wait(self):
        kgpu.answers = lambda url, key, model: False
        out = kgpu.up(FakeKaggle("error"), self.JOB, Path(tempfile.mkdtemp()), SECRETS, sleep=lambda s: None)
        self.assertEqual(out["state"], "error")

    def tearDown(self):
        kgpu.answers, kgpu.is_private = type(self).real, type(self).private

    real, private = staticmethod(kgpu.answers), staticmethod(kgpu.is_private)


def load(path: Path, name: str):
    s = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


class Kernel(unittest.TestCase):
    k = load(ROOT / "pivotal" / "gpu" / "kaggle_serve.py", "kaggle_serve")

    def dog(self):
        t = [0.0]
        return t, self.k.Watchdog(lambda: t[0])

    def test_it_leaves_after_20_idle_minutes_and_use_keeps_it(self):
        t, d = self.dog()
        d.launched()
        d.ready()
        d.observe((10, False))
        t[0] = 19 * 60
        d.observe((25, False))  # a completion: use
        t[0] = 38 * 60
        self.assertIsNone(d.verdict())
        d.observe((25, False))  # nothing new
        t[0] = 39 * 60 + 1
        self.assertEqual(d.verdict(), "idle")

    def test_a_counter_that_falls_back_is_not_use(self):
        t, d = self.dog()
        d.ready()
        d.observe((30, False))
        d.observe((5, False))
        t[0] = 10
        d.observe((30, False))
        t[0] = 20 * 60 + 1
        self.assertEqual(d.verdict(), "idle")

    def test_hard_limit_and_load_limit(self):
        t, d = self.dog()
        d.ready()
        d.observe((1, True))
        t[0] = 11 * 3600
        self.assertEqual(d.verdict(), "hard")
        t, d = self.dog()
        d.launched()
        t[0] = 15 * 60
        self.assertEqual(d.verdict(), "load")

    def test_a_dead_server_is_an_error_and_a_bound_domain_is_seen(self):
        t, d = self.dog()
        self.assertEqual(self.k.watch(d, lambda: None, lambda s: None, alive=lambda: False), "error")
        msg = "ERR_NGROK_334: The endpoint 'https://calm-otter-12.ngrok-free.app' is already online."
        self.assertTrue(self.k.BOUND.search(msg))
        self.assertFalse(self.k.BOUND.search("ERR_NGROK_4018: authentication failed"))

    def test_metrics_parsing_and_redaction(self):
        text = "# HELP x\nllamacpp:prompt_tokens_total 12\nllamacpp:tokens_predicted_total 3\nllamacpp:requests_processing 1\n"
        self.assertEqual(self.k.parse_activity(text), (15, True))
        self.assertIsNone(self.k.parse_activity("garbage"))
        self.assertEqual(self.k.redact("key " + "e" * 43, ["e" * 43]), "key [hidden]")

    def test_the_prebuilt_runs_only_on_glibc_2_38_and_newer_and_older_ones_build_from_source(self):
        self.assertTrue(self.k.prebuilt_ok("glibc 2.39"))
        self.assertTrue(self.k.prebuilt_ok("glibc 2.38"))
        self.assertFalse(self.k.prebuilt_ok("glibc 2.35"))
        self.assertFalse(self.k.prebuilt_ok(""))
        self.assertFalse(self.k.prebuilt_ok("musl"))
        argv = self.k.cmake_argv("/s")
        self.assertIn("-DCMAKE_CUDA_ARCHITECTURES=75", argv)  # Kaggle's T4 (v2's live build)
        self.assertIn("-DGGML_CUDA=ON", argv)
        self.assertEqual(endpoint.config(sp(), PINS, "kaggle")["archive"], PINS["llama"]["archive"])

    def test_the_server_command_reads_the_key_from_a_file(self):
        argv = self.k.server_argv({"alias": MODEL, "ctx": 32768, "flags": ["-ot", "per_layer_token_embd=CPU"]},
                                  "/b/llama-server", "/m/a.gguf", "/tmp/pivotal/key")
        self.assertEqual(argv[argv.index("--api-key-file") + 1], "/tmp/pivotal/key")
        self.assertEqual(argv[argv.index("--host") + 1], "127.0.0.1")  # only ngrok reaches it
        self.assertEqual(argv[-2:], ["-ot", "per_layer_token_embd=CPU"])

    def test_a_download_that_times_out_is_tried_again(self):
        import hashlib
        from unittest import mock
        d = Path(tempfile.mkdtemp())
        src = d / "src.bin"
        src.write_bytes(b"weights")
        real, calls = self.k.urllib.request.urlopen, []

        def flaky(req, timeout=0):
            calls.append(1)
            if len(calls) < 3:
                raise self.k.urllib.error.URLError("_ssl.c:994: The handshake operation timed out")
            return real(req, timeout=timeout)
        with mock.patch.object(self.k.urllib.request, "urlopen", flaky), mock.patch.object(self.k.time, "sleep"):
            self.k.fetch(src.as_uri(), hashlib.sha256(b"weights").hexdigest(), str(d / "m.gguf"))
        self.assertEqual(len(calls), 3)
        with mock.patch.object(self.k.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("down"))), \
                mock.patch.object(self.k.time, "sleep"), self.assertRaises(OSError):
            self.k.fetch(src.as_uri(), "1" * 64, str(d / "n.gguf"))

    def test_a_download_with_the_wrong_hash_is_refused(self):
        d = Path(tempfile.mkdtemp())
        src = d / "src.bin"
        src.write_bytes(b"weights")
        with self.assertRaises(RuntimeError):
            self.k.fetch(src.as_uri(), "0" * 64, str(d / "out" / "m.gguf"))
        self.assertFalse((d / "out" / "m.gguf").exists())
        import hashlib
        good = hashlib.sha256(b"weights").hexdigest()
        self.assertEqual(self.k.fetch(src.as_uri(), good, str(d / "out" / "m.gguf")), str(d / "out" / "m.gguf"))


class ModalApp(unittest.TestCase):
    def test_the_app_serves_behind_proxy_auth_on_an_l4_and_scales_to_zero(self):
        seen = {}

        class Img:
            def __getattr__(self, name):
                return lambda *a, **kw: seen.setdefault(name, (a, kw)) and self or self

        class App:
            def __init__(self, name):
                seen["app"] = name

            def function(self, **kw):
                def wrap(f):
                    seen.setdefault("functions", {})[f.__name__] = kw
                    return f
                return wrap

        fake = types.SimpleNamespace(
            App=App, Image=types.SimpleNamespace(from_registry=lambda ref, **kw: seen.setdefault("image", ref) and Img()),
            Volume=types.SimpleNamespace(from_name=lambda n, **kw: seen.setdefault("volume", n)),
            web_server=lambda port, **kw: (seen.setdefault("web", (port, kw)), lambda f: f)[1])
        d = Path(tempfile.mkdtemp())
        (d / "modal_app.py").write_text((ROOT / "pivotal" / "gpu" / "modal_app.py").read_text())
        (d / "gpu.json").write_text(json.dumps(endpoint.config(sp(), PINS, "modal")))
        sys.modules["modal"] = fake
        try:
            m = load(d / "modal_app.py", "modal_app_test")
        finally:
            del sys.modules["modal"]
        self.assertEqual(seen["app"], "pivotal-gpu")
        self.assertEqual(seen["image"], PINS["llama"]["image"])
        port, kw = seen["web"]
        self.assertEqual((port, kw["requires_proxy_auth"], kw["label"]), (8080, True, "pivotal-gpu"))
        serve = seen["functions"]["serve"]
        self.assertEqual((serve["gpu"], serve["scaledown_window"], serve["max_containers"]), ("L4", 300, 1))
        self.assertNotIn("gpu", seen["functions"]["fetch"])  # downloads run on CPU
        self.assertIn("per_layer_token_embd=CPU", m.argv())
        self.assertTrue(m.argv()[2].endswith("-00001-of-00002.gguf"))


class Deploy(unittest.TestCase):
    def test_gpu_deploy_runs_engine_files_with_only_the_two_modal_tokens(self):
        from unittest import mock

        from helpers import Remote
        toml = ('version = 1\nmodel = "coder"\nreview = "gemini/y"\n[models]\ncoder = ["gpu/gpt-oss-20b", "gemini/a"]\n'
                '[gpu]\nmodel = "gpt-oss-20b"\nhosts = ["modal"]\n[gpu.modal]\nworkspace = "someone"\n'
                '[jobs.fix]\nagent = "omp"\nissue = "pivotal"\nwrites = ["src/**"]\nverify = "make test"\n')
        remote, tmp = Remote({"pivotal.toml": toml}), Path(tempfile.mkdtemp())
        seen = {}
        try:
            s = spec.load(remote.checkout / "pivotal.toml", PINS)

            def run_box(image, cmd, *, mounts, env, **kw):
                seen.update(image=image, cmd=cmd, env=dict(env), mounts={d: Path(src) for src, d, _ in mounts})
                seen["files"] = sorted(x.name for x in Path(seen["mounts"]["/gpu"]).iterdir())
                seen["conf"] = json.loads((seen["mounts"]["/gpu"] / "gpu.json").read_text())
                seen["work"] = sorted(x.name for x in Path(seen["mounts"]["/work"]).iterdir())
                return 0, ""
            tools = tmp / "modal-tools"
            tools.mkdir()
            # python3 -m puts the working directory first on sys.path: a repo's modal.py would run with the tokens
            (remote.checkout / "modal.py").write_text("print('repo code')\n")
            with mock.patch.object(runmod.box, "run_box", run_box), \
                    mock.patch.object(runmod.storemod, "tools", lambda pins, cache, name="kaggle": tools):
                m = runmod.run({"id": "gpu-deploy-1", "job": "gpu-deploy"}, s, PINS, remote.checkout, tmp / "out",
                               tmp / "t", SECRETS | {"MODAL_TOKEN_ID": "ak-" + "c" * 20, "MODAL_TOKEN_SECRET": "as-" + "d" * 20},
                               "", remote.url, "o/r")
        finally:
            remote.close()
        self.assertEqual(m["status"], "ok", m.get("reason"))
        secrets_seen = {k for k in seen["env"] if not k.startswith("PIVOTAL_")} - {"PYTHONPATH"}
        self.assertEqual(secrets_seen, {"MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"})
        self.assertEqual(seen["image"], PINS["box"]["image"])
        self.assertIn("modal deploy /gpu/modal_app.py", seen["cmd"][-1])
        self.assertEqual(seen["files"], ["gpu.json", "modal_app.py"])
        self.assertEqual(seen["mounts"]["/tools"], tools)
        self.assertEqual(seen["conf"]["alias"], "gpt-oss-20b")
        self.assertEqual(seen["work"], [], "gpu-deploy runs in an empty /work: no repo file can shadow the modal CLI")


class SpecCheck(unittest.TestCase):
    def test_the_spec_check_does_not_call_gpu_models_unknown(self):
        from pivotal import cli
        self.assertNotIn(f"gpu/{MODEL}", cli.unlisted_models(sp()))


class Workflow(unittest.TestCase):
    def test_only_the_gpu_run_and_store_jobs_hold_the_kaggle_key(self):
        wf = (ROOT / ".github" / "workflows" / "engine.yml").read_text()
        import re
        jobs = re.split(r"\n  (?=[a-z][a-z-]*:\n)", wf.split("\njobs:\n", 1)[1])
        holders = [j.split(":")[0] for j in jobs if "secrets.KAGGLE_API_TOKEN" in j]
        self.assertEqual(sorted(holders), ["gpu", "run", "store"])
        gpu = next(j for j in jobs if j.startswith("gpu:"))
        self.assertNotIn("toJSON(secrets)", gpu)
        self.assertNotIn("GITHUB_TOKEN", gpu)
        self.assertIn("contents: read", gpu)


@needs_docker
class RealRouter(unittest.TestCase):
    def test_the_pinned_router_serves_gpu_from_the_node_and_falls_through_when_it_is_down(self):
        from pivotal import box
        stub = ("import json,os,sys\nfrom http.server import BaseHTTPRequestHandler as B, HTTPServer as S\n"
                "class H(B):\n def log_message(s,*a): pass\n"
                " def _w(s,c,o):\n  b=json.dumps(o).encode();s.send_response(c);s.send_header('content-type','application/json');"
                "s.send_header('content-length',str(len(b)));s.end_headers();s.wfile.write(b)\n"
                " def do_GET(s): s._w(200,{'object':'list','data':[{'id':'m'}]})\n"
                " def do_POST(s):\n  n=int(s.headers.get('content-length') or 0);s.rfile.read(n)\n"
                "  if sys.argv[1]=='down':\n   return s._w(503,{'error':{'message':'down'}})\n"
                "  ok=s.headers.get('authorization')=='Bearer '+sys.argv[2]\n"
                "  ok=ok and s.headers.get('ngrok-skip-browser-warning')=='1'\n"
                "  s._w(200 if ok else 401,{'id':'x','object':'chat.completion','model':'m','choices':[{'index':0,"
                "'finish_reason':'stop','message':{'role':'assistant','content':sys.argv[1]}}],"
                "'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2}})\n"
                "S(('0.0.0.0',9000),H).serve_forever()\n")
        call = ("fetch('http://127.0.0.1:20128/v1/chat/completions',{method:'POST',headers:{'content-type':"
                "'application/json'},body:JSON.stringify({model:'coder',messages:[{role:'user',content:'hi'}]})})"
                ".then(r=>r.json()).then(j=>console.log(j.choices[0].message.content))")
        for mode, want in (("gpu", "gpu"), ("down", "alt")):
            with self.subTest(mode), box.Stack(f"g{os.getpid()}{mode[0]}", PINS) as st:
                for name, arg in (("stub", mode), ("alt", "alt")):
                    c = f"pv-{name}-{st.tag}"
                    box.docker("run", "-d", "--name", c, "--network", st.net_out, "--network-alias", name,
                               PINS["box"]["image"], "python3", "-c", stub, arg, "k" * 43)
                    st.made.append(("container", c))
                nodes = [{"prefix": "gpu", "baseUrl": "http://stub:9000/v1", "apiKey": "k" * 43,
                          "headers": {"ngrok-skip-browser-warning": "1"}},
                         {"prefix": "alt", "baseUrl": "http://alt:9000/v1", "apiKey": "k" * 43,
                          "headers": {"ngrok-skip-browser-warning": "1"}}]
                st.start_router({}, {"coder": ["gpu/m", "alt/m"]}, nodes=nodes)
                out = box.docker("exec", st.router, "node", "-e", call, timeout=180).stdout.strip()
                self.assertEqual(out, want)


if __name__ == "__main__":
    unittest.main()
