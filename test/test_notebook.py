"""The Kaggle serve notebook (T4): the template, its renderer and the exit logic.

Nothing here starts Kaggle, ngrok, llama-server or a network connection. The rendered notebook's own cells are run
with a fake world (clock, tunnel, server, metrics), so the code under test is the code that would run on Kaggle.
What this cannot show is in docs/engines.md: a live session.
"""

import contextlib
import hashlib
import http.server
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "kaggle"))

import lifecycle  # noqa: E402
import render  # noqa: E402
from piv import serve  # noqa: E402  (render put gh-piv on the path)
import probe_fixture  # noqa: E402  (a complete probe result for the measured fixture)

CATALOG = json.loads((ROOT / "kaggle" / "catalog.json").read_text())
KEY = "k3yAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"  # 51 chars: token_urlsafe-shaped
TOKEN = "2ngrokTOKENvalue_1234567890abcdef"
DOMAIN = "pivotal-serve.ngrok-free.app"
MODEL = "qwen3.6-35b-a3b"
PINS = {  # test values: never the shipped kaggle/pins.json (those are 2026-11-01 public values, unconfirmed live)
    "ngrok": "1.4.0", "huggingface_hub": "0.30.2",
    "llama_cpp": {"commit": "a" * 40, "sha256": "b" * 64},
    "model_revisions": {"qwen3.6-35b-a3b": "c" * 40, "qwen3.8-27b": "d" * 40, "gemma-4-26b-a4b": "e" * 40},
}


def measured_catalog():
    """A measured candidate with the Kaggle run id and the complete probe result that carries it (kaggle/probes.py)."""
    cat = json.loads(json.dumps(CATALOG))
    entry = cat["single_model_both_t4"][0]
    entry.update(status="measured", context=65536, vram_gb=30.5, tok_s=100.0, kaggle_run_id="123456")  # 2 slots x 32768
    cat["probes"] = [probe_fixture.complete_result(entry["candidate"], "123456", commit=PINS["llama_cpp"]["commit"])]
    return cat


def notebook_namespace(model=MODEL, engine=None):
    """Run every code cell but the last (which calls main) the way the kernel would, and return the namespace. ``engine`` is the
    prebuilt (owner/name, sha256) pair the renderer takes, or None for the build from the pinned archive."""
    cells = [c for c in render.render(CATALOG, model, PINS, engine)["cells"] if c["cell_type"] == "code"]
    ns: dict = {"__name__": "notebook"}
    for cell in cells[:-1]:
        exec(compile("".join(cell["source"]), "<cell>", "exec"), ns)
    return ns, cells


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.last = self.t

    def now(self):
        assert self.t >= self.last, "the injected clock must be monotonic"
        self.last = self.t
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class IdleClockTest(unittest.TestCase):
    def dog(self, **kw):
        self.clock = Clock()
        return lifecycle.Watchdog(self.clock.now, **kw)

    def test_idle_exit_comes_at_exactly_twenty_minutes_without_a_request(self):
        dog = self.dog()
        dog.ready()
        self.clock.t += 20 * 60 - 1
        self.assertIsNone(dog.verdict())
        self.clock.t += 1
        self.assertEqual(dog.verdict(), "idle")

    def test_a_request_resets_the_idle_clock_and_a_running_one_holds_it_off(self):
        dog = self.dog()
        dog.ready()
        dog.observe((10, False))  # baseline
        self.clock.t += 19 * 60
        dog.observe((11, False))  # a request was served
        self.clock.t += 19 * 60
        self.assertIsNone(dog.verdict())
        dog.observe((11, True))  # one is running
        self.clock.t += 19 * 60
        self.assertIsNone(dog.verdict())
        self.clock.t += 2 * 60
        self.assertEqual(dog.verdict(), "idle")

    def test_an_unreadable_sample_is_not_use(self):
        dog = self.dog()
        dog.ready()
        for _ in range(10):
            self.clock.t += 130
            dog.observe(None)
        self.assertEqual(dog.verdict(), "idle")

    def test_hard_exit_at_eleven_hours_even_while_busy(self):
        dog = self.dog()
        dog.ready()
        reason = lifecycle.watch(dog, lambda: (1, True), self.clock.sleep)
        self.assertEqual(reason, "hard")
        self.assertEqual(self.clock.t - dog.start, 11 * 3600)

    def test_hard_exit_counts_from_the_start_not_from_ready(self):
        dog = self.dog()
        self.clock.t += 3600  # an hour of loading
        dog.ready()
        reason = lifecycle.watch(dog, lambda: (1, True), self.clock.sleep)
        self.assertEqual(reason, "hard")
        self.assertEqual(self.clock.t - dog.start, 11 * 3600)

    def test_the_load_verdict_is_none_before_the_launch(self):
        dog = self.dog()
        self.clock.t += lifecycle.LOAD_S * 3  # a long build or download: not the server's load
        self.assertIsNone(dog.verdict())
        dog.launched()
        self.clock.t += lifecycle.LOAD_S
        self.assertEqual(dog.verdict(), "load")

    def test_a_dead_server_after_ready_is_an_error_not_idle(self):
        dog = self.dog()
        dog.ready()
        alive = iter([True, True, False])
        reason = lifecycle.watch(dog, lambda: (5, False), self.clock.sleep, alive=lambda: next(alive))
        self.assertEqual(reason, "error")
        self.assertLess(self.clock.t - dog.start, 60)  # at the next poll, not at twenty minutes

    def test_a_server_that_stays_alive_still_ends_idle(self):
        dog = self.dog()
        dog.ready()
        self.assertEqual(lifecycle.watch(dog, lambda: (5, False), self.clock.sleep, alive=lambda: True), "idle")

    def test_a_server_that_never_becomes_ready_is_a_load_failure_not_an_idle_exit(self):
        dog = self.dog()
        dog.launched()
        self.clock.t += lifecycle.LOAD_S - 1
        self.assertIsNone(dog.verdict())
        self.clock.t += 1
        self.assertEqual(dog.verdict(), "load")

    def test_watch_with_an_idle_server_ends_after_twenty_minutes_and_does_not_loop_again(self):
        dog = self.dog()
        dog.ready()
        calls = []
        reason = lifecycle.watch(dog, lambda: calls.append(1) or (5, False), self.clock.sleep)
        self.assertEqual(reason, "idle")
        self.assertAlmostEqual(self.clock.t - dog.start, 20 * 60, delta=lifecycle.POLL_S)

    def test_a_request_that_starts_just_before_the_deadline_keeps_the_session_up(self):
        dog = self.dog()
        dog.ready()
        start = self.clock.t
        busy_from = start + lifecycle.IDLE_S - 1  # begins one second before the idle deadline, runs for 4 s

        def sample():
            return (5, busy_from <= self.clock.t < busy_from + 4 + lifecycle.POLL_S)

        reason = lifecycle.watch(dog, sample, self.clock.sleep)
        self.assertEqual(reason, "idle")
        self.assertGreater(self.clock.t - start, lifecycle.IDLE_S + 1)  # the request pushed the exit out

    def test_a_counter_that_flips_between_two_values_does_not_keep_the_session_up(self):
        dog = self.dog()
        dog.ready()
        flip = iter(range(10**6))
        reason = lifecycle.watch(dog, lambda: (100 if next(flip) % 2 else 0, False), self.clock.sleep)
        self.assertEqual(reason, "idle")
        self.assertAlmostEqual(self.clock.t - dog.start, 20 * 60, delta=2 * lifecycle.POLL_S)

    def test_a_client_that_decodes_nothing_does_not_keep_the_session_up(self):
        dog = self.dog()
        dog.ready()
        self.assertEqual(lifecycle.watch(dog, lambda: (7, False), self.clock.sleep), "idle")  # GET /v1/models moves no counter

    def test_limits_are_the_planned_ones(self):
        self.assertEqual((lifecycle.IDLE_S, lifecycle.HARD_S), (1200, 39600))


class ParseTest(unittest.TestCase):
    METRICS = (
        "# HELP llamacpp:prompt_tokens_total x\n# TYPE llamacpp:prompt_tokens_total counter\n"
        "llamacpp:prompt_tokens_total 120\nllamacpp:tokens_predicted_total 30\nllamacpp:n_decode_total 7\n"
        "llamacpp:requests_processing 1\nllamacpp:requests_deferred 0\n"
    )

    def test_counters_and_busy(self):
        self.assertEqual(lifecycle.parse_activity(self.METRICS), (157, True))
        self.assertEqual(lifecycle.parse_activity(self.METRICS.replace("processing 1", "processing 0")), (157, False))

    def test_anything_else_is_none(self):
        for text in ("", "garbage", "llamacpp:requests_processing 1\n", "llamacpp:n_decode_total nan\n",
                     "llamacpp:n_decode_total -3\n", "<html>502</html>"):
            self.assertIsNone(lifecycle.parse_activity(text), text)

    def test_domain_bound_messages(self):
        for text in ("failed to start tunnel: ERR_NGROK_334", "The endpoint 'https://x.ngrok-free.app' is already online.",
                     "domain already bound"):
            self.assertTrue(lifecycle.domain_bound(text), text)
        for text in ("ERR_NGROK_105 authentication failed", "connection reset", ""):
            self.assertFalse(lifecycle.domain_bound(text), text)

    def test_redact_masks_every_form_and_leaves_short_values(self):
        out = lifecycle.redact(f"a {KEY} b {KEY[:5]} c %s" % "x", [KEY, "short"])
        self.assertNotIn(KEY, out)
        self.assertIn("short", lifecycle.redact("short", ["short"]))
        odd = "ab cd/ef+gh" * 3
        self.assertNotIn("ab%20cd", lifecycle.redact("ab%20cd%2Fef%2Bgh" * 3, [odd]))
        self.assertNotIn("ab+cd", lifecycle.redact("ab+cd%2Fef%2Bgh" * 3, [odd]))


class RenderTest(unittest.TestCase):
    def test_renders_a_partial_candidate_with_the_serve_configuration_not_a_made_up_measurement(self):
        nb = render.render(CATALOG, MODEL, PINS)
        self.assertEqual(nb["nbformat"], 4)
        text = "\n".join("".join(c["source"]) for c in nb["cells"])
        self.assertNotIn("__SPEC__", text)
        self.assertNotIn("__LIFECYCLE__", text)
        spec = render.spec_for(CATALOG["single_model_both_t4"][0], PINS)
        self.assertEqual(spec["repo"], "unsloth/Qwen3.6-35B-A3B-GGUF")
        self.assertEqual(spec["file"], "Qwen3.6-35B-A3B-UD-Q4_K_M.gguf")
        serve_cfg = CATALOG["single_model_both_t4"][0]["serve"]
        self.assertEqual((spec["slots"], spec["ctx"], spec["flags"]), (serve_cfg["slots"], serve_cfg["ctx"], serve_cfg["flags"]))
        self.assertIsNone(CATALOG["single_model_both_t4"][0]["context"])  # the catalog is not edited to fit

    def test_a_measured_candidate_renders_and_its_serve_ctx_is_the_per_slot_context(self):
        cat = measured_catalog()
        slots = cat["single_model_both_t4"][0]["serve"]["slots"]
        cat["single_model_both_t4"][0]["serve"]["ctx"] = 16384
        cat["single_model_both_t4"][0]["context"] = 16384 * slots
        spec = render.spec_for(cat["single_model_both_t4"][0], PINS)
        self.assertEqual(spec["ctx"], 16384)
        self.assertIn("16384", "".join(render.render(cat, MODEL, PINS)["cells"][2]["source"]))

    def test_every_candidate_serves_an_agent_sized_context_and_the_notebook_starts_with_it(self):
        for entry in CATALOG["single_model_both_t4"]:
            model = entry["sysop_model_id"]
            ns, _ = notebook_namespace(model)
            spec = ns["SPEC"]
            self.assertGreaterEqual(spec["ctx"], render.MIN_AGENT_CTX, model)
            argv = ns["server_argv"]("/b/llama-server", "/m.gguf", "/k/key", spec)
            self.assertEqual(argv[argv.index("--parallel") + 1], str(entry["serve"]["slots"]), model)
            self.assertEqual(argv[argv.index("-c") + 1], str(entry["serve"]["slots"] * entry["serve"]["ctx"]), model)

    def test_a_per_slot_context_below_the_agent_floor_is_refused_and_named(self):
        for ctx in (4096, render.MIN_AGENT_CTX - 1):
            cat = json.loads(json.dumps(CATALOG))
            cat["single_model_both_t4"][0]["serve"]["ctx"] = ctx
            with self.assertRaisesRegex(render.RenderError, "below"):
                render.render(cat, MODEL, PINS)
        cat = json.loads(json.dumps(CATALOG))
        cat["single_model_both_t4"][0]["serve"]["ctx"] = render.MIN_AGENT_CTX
        render.render(cat, MODEL, PINS)  # the floor itself is served

    def test_every_catalog_partial_candidate_renders_and_every_code_cell_compiles(self):
        for entry in CATALOG["single_model_both_t4"]:
            nb = render.render(CATALOG, entry["sysop_model_id"], PINS)
            for cell in nb["cells"]:
                if cell["cell_type"] == "code":
                    compile("".join(cell["source"]), entry["candidate"], "exec")

    def test_the_rendered_server_argv_carries_the_catalogs_measured_flags_and_slots(self):
        ns, _ = notebook_namespace()
        spec = ns["SPEC"]
        argv = ns["server_argv"]("/b/llama-server", "/m.gguf", "/k/key", spec)
        flags = CATALOG["single_model_both_t4"][0]["serve"]["flags"]
        start = argv.index(flags[0])
        self.assertEqual(argv[start:start + len(flags)], flags)
        self.assertEqual(argv[argv.index("--parallel") + 1], str(spec["slots"]))
        self.assertEqual(argv[argv.index("-c") + 1], str(spec["slots"] * spec["ctx"]))
        for flag in ("-ngl", "--split-mode", "--flash-attn", "-ctk", "-ctv"):
            self.assertIn(flag, argv)
        self.assertNotIn("999", argv)

    def test_the_serve_field_has_a_source_and_is_validated(self):
        for change in ({"flags": None}, {"flags": []}, {"flags": ["-ngl", "99; id"]}, {"flags": ["--api-key", "x"]},
                       {"flags": ["--host", "0.0.0.0"]}, {"flags": ["-c", "5"]}, {"slots": 0}, {"slots": True},
                       {"slots": 99}, {"source": ""}, {"source": None}):
            cat = json.loads(json.dumps(CATALOG))
            cat["single_model_both_t4"][0]["serve"].update(change)
            with self.assertRaises(render.RenderError, msg=str(change)):
                render.render(cat, MODEL, PINS)
        cat = json.loads(json.dumps(CATALOG))
        del cat["single_model_both_t4"][0]["serve"]
        with self.assertRaisesRegex(render.RenderError, "serve"):
            render.render(cat, MODEL, PINS)

    def test_a_measured_context_must_be_what_is_served_and_url_style_flags_are_refused(self):
        cat = measured_catalog()
        entry = cat["single_model_both_t4"][0]
        slots, ctx = entry["serve"]["slots"], entry["serve"]["ctx"]
        self.assertEqual(entry["context"], slots * ctx)
        render.render(cat, MODEL, PINS)
        entry["context"] = 16384  # says 16384, serves 2 x 32768
        with self.assertRaisesRegex(render.RenderError, "context"):
            render.render(cat, MODEL, PINS)
        for flags in (["-hf", "evil/repo"], ["-mu", "https://evil.example/m.gguf"], ["https://evil.example/m.gguf"],
                      ["-ngl", "99", "--hf-repo", "x/y"]):
            cat = json.loads(json.dumps(CATALOG))
            cat["single_model_both_t4"][0]["serve"]["flags"] = flags
            with self.assertRaises(render.RenderError, msg=str(flags)):
                render.render(cat, MODEL, PINS)

    def test_a_null_context_no_longer_falls_back_to_an_invented_number(self):
        cat = json.loads(json.dumps(CATALOG))
        self.assertIsNone(cat["single_model_both_t4"][0]["context"])
        self.assertFalse(hasattr(render, "CTX") or hasattr(render, "SLOTS"))

    def test_a_null_or_malformed_pin_refuses_the_render_and_names_the_pin(self):
        def with_pins(**change):
            pins = json.loads(json.dumps(PINS))
            for dotted, value in change.items():
                node = pins
                *path, last = dotted.split("__")
                for part in path:
                    node = node[part]
                node[last] = value
            return pins

        bad = [("ngrok", None), ("huggingface_hub", None), ("llama_cpp__commit", None), ("llama_cpp__sha256", None),
               ("model_revisions__qwen3.6-35b-a3b", None), ("ngrok", "latest"), ("ngrok", "1.4.0; id"), ("huggingface_hub", ""),
               ("llama_cpp__commit", "master"), ("llama_cpp__commit", "A" * 40), ("llama_cpp__sha256", "b" * 63),
               ("model_revisions__qwen3.6-35b-a3b", "main"), ("model_revisions__qwen3.6-35b-a3b", 7)]
        for name, value in bad:
            with self.assertRaises(render.RenderError, msg=f"{name}={value!r}"):
                render.render(CATALOG, MODEL, with_pins(**{name: value}))
        with self.assertRaises(render.RenderError):
            render.render(CATALOG, MODEL, None)
        with self.assertRaisesRegex(render.RenderError, "model_revisions.qwen3.6-35b-a3b"):
            render.render(CATALOG, MODEL, with_pins(**{"model_revisions__qwen3.6-35b-a3b": None}))

    def test_the_shipped_pins_render_every_candidate_and_are_not_the_test_values(self):
        shipped = json.loads((ROOT / "kaggle" / "pins.json").read_text())
        for entry in CATALOG["single_model_both_t4"]:
            nb = render.render(CATALOG, entry["sysop_model_id"], shipped)
            spec = render.spec_for(entry, shipped)
            self.assertEqual(spec["pins"]["revision"], shipped["model_revisions"][entry["sysop_model_id"]])
            self.assertTrue(nb["cells"])
        self.assertNotEqual(shipped["ngrok"], PINS["ngrok"])
        self.assertNotEqual(shipped["llama_cpp"]["commit"], PINS["llama_cpp"]["commit"])
        # and a null in the shipped file would still refuse
        shipped["llama_cpp"]["sha256"] = None
        with self.assertRaisesRegex(render.RenderError, "null"):
            render.render(CATALOG, MODEL, shipped)

    def test_the_engine_pin_reaches_the_spec_and_a_malformed_pair_is_refused_by_the_renderer(self):
        ns, _ = notebook_namespace(engine=("aa0008/sysop-llama-cuda", "f" * 64))
        self.assertEqual(ns["SPEC"]["engine"], {"dataset": "aa0008/sysop-llama-cuda", "owner": "aa0008",
                                                "slug": "sysop-llama-cuda", "sha256": "f" * 64})
        ns, _ = notebook_namespace()
        self.assertIsNone(ns["SPEC"]["engine"])
        bad = (("aa0008", "f" * 64), ("aa0008/a/b", "f" * 64), ("aa 0008/x", "f" * 64), ("-aa/x", "f" * 64),
               ("aa0008/x", "F" * 64), ("aa0008/x", "f" * 63), ("aa0008/x", "f" * 65), ("aa0008/x", None), ("aa0008/x",),
               "aa0008/x")
        for engine in bad:
            with self.subTest(engine=engine), self.assertRaises(render.RenderError):
                render.render(CATALOG, MODEL, PINS, engine)

    def test_the_pins_reach_the_notebook_and_nothing_is_fetched_unpinned(self):
        ns, cells = notebook_namespace()
        self.assertEqual(ns["SPEC"]["pins"], {"ngrok": "1.4.0", "huggingface_hub": "0.30.2", "llama_commit": "a" * 40,
                                              "llama_sha256": "b" * 64, "revision": "c" * 40})
        text = "".join(cells[2]["source"])
        for unpinned in ("refs/heads/master", "master.tar.gz", "--depth 1"):
            self.assertNotIn(unpinned, text)
        self.assertIn("revision=sys.argv[3]", text)

    def test_refuses_unmeasured_and_the_unshipped_pair_and_unknown_ids(self):
        cat = json.loads(json.dumps(CATALOG))
        cat["single_model_both_t4"][0]["status"] = "unmeasured"
        with self.assertRaisesRegex(render.RenderError, "unmeasured"):
            render.render(cat, MODEL, PINS)
        for bad in ("S", "nope", "", None, "Qwen", "a b"):
            with self.assertRaises(render.RenderError):
                render.render(CATALOG, bad, PINS)

    def test_refuses_a_partial_or_measured_candidate_with_a_null_field_it_needs(self):
        for field in ("model", "sysop_model_id", "time_to_healthy_s", "measured_on", "vendor"):
            cat = json.loads(json.dumps(CATALOG))
            entry = cat["single_model_both_t4"][0]
            entry[field] = None
            with self.assertRaises(render.RenderError, msg=field):
                render.spec_for(entry, PINS)
        cat = measured_catalog()
        cat["single_model_both_t4"][0]["tok_s"] = None
        with self.assertRaisesRegex(render.RenderError, "tok_s"):
            render.render(cat, MODEL, PINS)

    def test_a_hostile_catalog_value_cannot_break_out_of_the_json_or_the_python_string(self):
        hostile = [
            'unsloth/x/f"); import os; os.system("id"); ("a.gguf',
            "unsloth/x/f\n__import__('os').system('id')#.gguf",
            "unsloth/x/f'''; boom; '''.gguf",
            "unsloth/x/a.gguf import os",
            "unsloth/x/__SPEC__.gguf",
            "unsloth/x/../../etc/a.gguf",
            "unsloth/x/f\\\".gguf",
            "unsloth/x/{{ x }}.gguf",
            "unsloth/x/é.gguf",
            "/x/y.gguf",
            "unsloth/x/a.bin",
            "unsloth/x/" + "a" * 300 + ".gguf",
        ]
        for model in hostile:
            cat = json.loads(json.dumps(CATALOG))
            cat["single_model_both_t4"][0]["model"] = model
            with self.assertRaises(render.RenderError, msg=model):
                render.render(cat, MODEL, PINS)
        for ctx in ("32768", True, 1.5, 10, 10**9, [1], {"a": 1}):
            for where in ("context", "serve.ctx"):
                cat = json.loads(json.dumps(CATALOG))
                target = cat["single_model_both_t4"][0]
                (target["serve"] if where == "serve.ctx" else target)[where.split(".")[-1]] = ctx
                with self.assertRaises(render.RenderError, msg=f"{where} {ctx!r}"):
                    render.render(cat, MODEL, PINS)

    def test_the_literal_survives_any_string_and_runs_as_data(self):
        for text in ('"; import os #', "'''", "\\", "\n", " ", "é\U0001F600", "__SPEC__", "\x00"):
            literal = render._literal({"x": text})
            self.assertTrue(literal.isascii() and "\n" not in literal)
            ns: dict = {}
            exec(f"import json\nv = json.loads({literal})", ns)
            self.assertEqual(ns["v"], {"x": text})

    def test_the_other_cells_are_unchanged_by_a_value_that_looks_like_a_placeholder(self):
        cat = json.loads(json.dumps(CATALOG))
        cat["single_model_both_t4"][0]["notes"] = "__LIFECYCLE__ __SPEC__"
        nb = render.render(cat, MODEL, PINS)
        self.assertEqual(sum("".join(c["source"]).count("__SPEC__") for c in nb["cells"]), 0)

    def test_the_template_has_each_placeholder_once_and_the_lifecycle_cell_is_the_module(self):
        raw = (ROOT / "kaggle" / "serve.ipynb.tmpl").read_text()
        self.assertEqual(raw.count("__SPEC__"), 1)
        self.assertEqual(raw.count("__LIFECYCLE__"), 1)
        nb = render.render(CATALOG, MODEL, PINS)
        self.assertEqual("".join(nb["cells"][1]["source"]), (ROOT / "kaggle" / "lifecycle.py").read_text())

    def test_the_cli_prints_a_notebook_with_the_llama_server_and_exit_logic_and_refuses_cleanly(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            pins_file = Path(tmp) / "pins.json"
            pins_file.write_text(json.dumps(PINS))
            self.assertEqual(render.main(["--model", MODEL, "--pins", str(pins_file)], out), 0)
            err = io.StringIO()
            null_file = Path(tmp) / "null.json"
            null_file.write_text(json.dumps(dict(PINS, ngrok=None)))
            with contextlib.redirect_stderr(err):  # a null pin refuses
                self.assertEqual(render.main(["--model", MODEL, "--pins", str(null_file)], io.StringIO()), 2)
            self.assertIn("pin ngrok is null", err.getvalue())
            self.assertEqual(render.main(["--model", MODEL], io.StringIO()), 0)  # the shipped pins render
        text = "".join("".join(c["source"]) for c in json.loads(out.getvalue())["cells"])
        for needle in ("llama-server", "--api-key-file", "--parallel", "--split-mode", "--flash-attn", "q8_0", "IDLE_S = 20 * 60",
                       "HARD_S = 11 * 3600", "ngrok.forward", "domain_bound"):
            self.assertIn(needle, text)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(render.main(["--model", "nope"], io.StringIO()), 2)
        self.assertIn("render:", err.getvalue())

    def test_the_notebook_reads_the_file_and_names_piv_kaggle_setup_writes(self):
        written = {}

        class Capture:
            def run(self, *args, **kw):
                folder = args[args.index("-p") + 1]
                written.update(json.loads((Path(folder) / serve.SERVE_FILE).read_text()))

        req = serve.Request("ada", "https://" + DOMAIN, TOKEN, None)
        serve._publish(Capture(), "ada/" + serve.DATASET, req, KEY, create=True)
        ns, _ = notebook_namespace()
        self.assertEqual(ns["SPEC"]["serve_file"], serve.SERVE_FILE)
        self.assertEqual(ns["parse_secrets"](json.dumps(written)), (DOMAIN, KEY, TOKEN))


class FakeWorld:
    """A world for notebook.Io: no network, no process, a clock that only moves when the notebook sleeps."""

    def __init__(self, ns, *, tunnel_error=None, samples=None, healthy_after=0, leak=None, setup_s=0, exit_early=False, tunnel_s=0, die_at=None):
        self.clock = Clock()
        self.setup_s, self.exit_early, self.tunnel_s, self.die_at = setup_s, exit_early, tunnel_s, die_at
        self.calls, self.argv, self.key_file_seen = [], None, None
        self.tunnel_error, self.samples, self.healthy_after, self.leak = tunnel_error, samples, healthy_after, leak
        outer = self

        class World(ns["Io"]):
            def now(self):
                return outer.clock.now()

            def sleep(self, seconds):
                outer.clock.sleep(seconds)

            def read_secrets(self):
                return DOMAIN, KEY, TOKEN

            def open_tunnel(self, port, token, domain):
                outer.calls.append("tunnel")
                outer.clock.t += outer.tunnel_s
                if outer.tunnel_error:
                    raise RuntimeError(outer.tunnel_error)

            def close_tunnel(self):
                outer.calls.append("close")

            def engine(self):
                outer.calls.append("engine")
                outer.clock.t += outer.setup_s  # a cold llama.cpp build takes 29 minutes
                return "/x/llama-server"

            def download(self, repo, file):
                outer.calls.append("download")
                return "/x/model.gguf"

            def launch(self, argv):
                outer.calls.append("launch")
                outer.argv = list(argv)
                path = argv[argv.index("--api-key-file") + 1]
                outer.key_file_seen = (Path(path).read_text(), stat.S_IMODE(os.stat(path).st_mode),
                                       stat.S_IMODE(os.stat(Path(path).parent).st_mode))
                outer.key_dir = Path(path).parent
                return outer.Proc(outer.exit_early, outer)

            def log_tail(self):
                return outer.leak or "server log"

            def healthy(self, port):
                outer.healthy_after -= 1
                return outer.healthy_after < 0

            def gpu_memory(self):
                return [7000, 7000]

            def sample(self, port, key):
                if callable(outer.samples):
                    return outer.samples(outer.clock.now())
                return outer.samples

        self.io = World(ns["SPEC"])

    class Proc:
        terminated = False

        def __init__(self, exited=False, world=None):
            self.exited, self.world = exited, world

        def poll(self):
            if self.world is not None and self.world.die_at is not None and self.world.clock.t >= self.world.die_at:
                return 137
            return 1 if self.exited else (None if not self.terminated else 0)

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.terminated = True


class MeasuredRenderTest(unittest.TestCase):
    """A candidate renders as MEASURED only from a complete probe result with its Kaggle run id (kaggle/probes.py)."""

    def test_a_measured_candidate_with_a_matching_complete_result_renders(self):  # mutant: the rule refuses everything
        render.render(measured_catalog(), MODEL, PINS)

    def test_a_measured_candidate_with_no_kaggle_run_id_is_refused_by_the_render(self):  # mutant: render skips the probe rule
        cat = measured_catalog()
        cat["single_model_both_t4"][0]["kaggle_run_id"] = None
        with self.assertRaisesRegex(render.RenderError, "run id"):
            render.render(cat, MODEL, PINS)

    def test_a_result_for_another_candidate_or_run_does_not_measure_this_one(self):  # mutant: render skips the probe rule
        for change in ({"candidate": "B"}, {"kaggle_run_id": "999999"}):
            cat = measured_catalog()
            cat["probes"][0].update(change)
            with self.assertRaises(render.RenderError, msg=str(change)):
                render.render(cat, MODEL, PINS)

    def test_a_result_on_another_llama_cpp_commit_does_not_measure_it(self):  # mutant: the commit is not compared
        cat = measured_catalog()
        cat["probes"][0]["llama_cpp"]["commit"] = "0" * 40
        with self.assertRaisesRegex(render.RenderError, "pinned one"):
            render.render(cat, MODEL, PINS)

    def test_a_probes_list_that_is_not_a_list_is_refused(self):  # mutant: the probes value is read as anything
        cat = measured_catalog()
        cat["probes"] = "A complete result"
        with self.assertRaisesRegex(render.RenderError, "must be a list"):
            render.render(cat, MODEL, PINS)


EXPERIMENTAL = [row["sysop_model_id"] for row in CATALOG["experimental"]]


def with_catalog(edit):
    """A copy of the shipped catalog with ``edit(copy)`` applied: the change is the test's, the file is never written."""
    cat = json.loads(json.dumps(CATALOG))
    edit(cat)
    return cat


class ExperimentalRenderTest(unittest.TestCase):
    """An unmeasured candidate renders only for a preset marked experimental, from its probe candidate's file, quant and the
    revision its probe saw, with the probe's own flags (kaggle/render.py experimental_spec). Nothing else changes."""

    def probe(self, candidate):
        return next(p for p in CATALOG["probe_candidates"] if p["candidate"] == candidate)

    def pins_at_probe(self):
        """The test pins, with each experimental candidate's pin at the commit its probe saw (kaggle/pins.json holds the same)."""
        seen = {row["sysop_model_id"]: self.probe(row["candidate"])["revision_seen"]["sha"] for row in CATALOG["experimental"]}
        return dict(PINS, model_revisions={**PINS["model_revisions"], **seen})

    def test_each_experimental_candidate_renders_from_its_probe_candidate_split_across_both_t4s(self):  # mutant: wrong file or revision
        pins = self.pins_at_probe()
        for row in CATALOG["experimental"]:
            model = row["sysop_model_id"]
            probe = self.probe(row["candidate"])
            with self.subTest(model=model):
                spec = render.spec_of(CATALOG, model, pins, experimental=True)
                self.assertEqual(f"{spec['repo']}/{spec['file']}", probe["model"])
                self.assertEqual(spec["pins"]["revision"], probe["revision_seen"]["sha"])
                self.assertEqual(spec["quant"], probe["quant"])
                self.assertEqual(spec["flags"], CATALOG["single_model_both_t4"][0]["serve"]["flags"])  # the probe's flags are the served flags
                self.assertEqual((spec["slots"], spec["ctx"]), (row["serve"]["slots"], row["serve"]["ctx"]))
                self.assertTrue(spec["experimental"])
                nb = render.render(CATALOG, model, pins, experimental=True)
                self.assertIn(spec["file"], "".join("".join(c["source"]) for c in nb["cells"]))

    def test_without_the_flag_an_experimental_candidate_is_refused_and_named(self):  # mutant: the flag is ignored -> red
        for model in EXPERIMENTAL:
            with self.subTest(model=model):
                with self.assertRaisesRegex(render.RenderError, "only a preset marked"):
                    render.render(CATALOG, model, PINS)
                with self.assertRaisesRegex(render.RenderError, "only a preset marked"):
                    render.spec_of(CATALOG, model, PINS, experimental=False)

    def test_a_partial_candidate_renders_the_same_with_or_without_the_flag(self):  # mutant: the flag changes a served model -> red
        self.assertEqual(render.render_text(CATALOG, "qwen3.6-35b-a3b", PINS),
                         render.render_text(CATALOG, "qwen3.6-35b-a3b", PINS, experimental=True))
        with self.assertRaisesRegex(render.RenderError, "only a partial or measured candidate renders"):  # the flag is not a way in
            render.render(with_catalog(lambda c: c["single_model_both_t4"][0].update(status="unmeasured")), "qwen3.6-35b-a3b",
                          PINS, experimental=True)

    def test_a_model_on_no_list_is_refused_with_the_flag_too(self):  # mutant: the flag admits any id -> red
        with self.assertRaisesRegex(render.RenderError, "not in the catalog's candidates"):
            render.render(CATALOG, "not-in-the-catalog", PINS, experimental=True)

    def test_a_duo_cannot_name_an_experimental_model(self):  # mutant: a duo member is picked from the experimental list -> red
        def duo(cat):
            cat["duo"] = [{"id": "x", "status": "measured", "measured_on": "2026-12-01", "models": [
                {"sysop_model_id": "bonsai-2-27b"}, {"sysop_model_id": "qwen3.6-35b-a3b"}]}]
        with self.assertRaises(render.RenderError):
            render.render_duo(with_catalog(duo), "x", PINS)

    def test_a_probe_candidate_that_is_partial_or_measured_is_refused_as_experimental(self):  # mutant: the status is not read -> red
        for status in ("partial", "measured"):
            def edit(cat, status=status):
                next(p for p in cat["probe_candidates"] if p["candidate"] == "P1")["status"] = status
            with self.subTest(status=status), self.assertRaisesRegex(render.RenderError, "only an unmeasured probe candidate"):
                render.render(with_catalog(edit), "bonsai-2-27b", PINS, experimental=True)

    def test_a_probe_without_a_commit_for_its_revision_is_refused(self):  # mutant: a branch name is taken as a revision -> red
        def edit(cat):
            next(p for p in cat["probe_candidates"] if p["candidate"] == "P2")["revision_seen"]["sha"] = "main"
        with self.assertRaisesRegex(render.RenderError, "revision_seen.sha must be a 40-character commit"):
            render.render(with_catalog(edit), "gemma-4-26b-a4b-ud-iq4-xs", PINS, experimental=True)

    def test_the_revision_is_the_pins_file_and_nothing_else(self):  # mutant: the probe's commit overrides the pin -> red
        probe = self.probe("P1")["revision_seen"]["sha"]
        other = dict(PINS, model_revisions={"bonsai-2-27b": "f" * 40})
        self.assertEqual(render.spec_of(CATALOG, "bonsai-2-27b", other, experimental=True)["pins"]["revision"], "f" * 40)
        same = dict(PINS, model_revisions={"bonsai-2-27b": probe})
        self.assertEqual(render.spec_of(CATALOG, "bonsai-2-27b", same, experimental=True)["pins"]["revision"], probe)

    def test_a_null_pin_for_any_of_the_six_refuses_its_experimental_render_even_with_the_flag(self):  # mutant: the probe's commit replaces a null pin -> red
        shipped = json.loads((ROOT / "kaggle" / "pins.json").read_text())
        for row in CATALOG["experimental"]:
            model = row["sysop_model_id"]
            with self.subTest(model=model):
                self.assertEqual(render.spec_of(CATALOG, model, shipped, experimental=True)["pins"]["revision"],
                                 self.probe(row["candidate"])["revision_seen"]["sha"])  # the shipped pin is the probe's commit
                nulled = json.loads(json.dumps(shipped))
                nulled["model_revisions"][model] = None
                with self.assertRaisesRegex(render.RenderError, "model_revisions\\." + model + " is null"):
                    render.render(CATALOG, model, nulled, experimental=True)

    def test_an_experimental_row_that_is_measured_or_names_a_served_model_is_a_catalog_problem(self):  # mutant: the list is unchecked
        def measured(cat):
            cat["experimental"][0]["status"] = "measured"
        def served(cat):
            cat["experimental"][0]["sysop_model_id"] = "qwen3.6-35b-a3b"
        self.assertTrue(render.shape_problems(with_catalog(measured)))
        self.assertTrue(any("more than one" in p for p in render.shape_problems(with_catalog(served))))
        with self.assertRaises(render.RenderError):
            render.render(with_catalog(served), "qwen3.6-35b-a3b", PINS, experimental=True)

    def test_an_experimental_serve_below_the_agent_floor_or_with_an_owned_flag_is_refused(self):  # mutant: serve_for skipped for experimental
        def small(cat):
            cat["experimental"][0]["serve"]["ctx"] = 8192
        def owned(cat):
            cat["experimental"][0]["serve"]["flags"].extend(["--parallel", "4"])
        with self.assertRaisesRegex(render.RenderError, "below"):
            render.render(with_catalog(small), "bonsai-2-27b", PINS, experimental=True)
        with self.assertRaisesRegex(render.RenderError, "may not set"):
            render.render(with_catalog(owned), "bonsai-2-27b", PINS, experimental=True)

    def test_the_experimental_list_must_be_a_list(self):  # mutant: a non-list is read as no entries -> red
        with self.assertRaisesRegex(render.RenderError, "must be a list"):
            render.render(with_catalog(lambda c: c.update(experimental="P1")), "bonsai-2-27b", PINS, experimental=True)


class NotebookRunTest(unittest.TestCase):
    def run_main(self, **kw):
        ns, cells = notebook_namespace()
        world = FakeWorld(ns, **kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            reason = ns["main"](world.io)
        return reason, world, out.getvalue(), ns, cells

    def test_a_bound_domain_exits_at_once_before_any_engine_model_or_server(self):
        for text in ("ERR_NGROK_334", "The endpoint 'https://x' is already online."):
            reason, world, out, *_ = self.run_main(tunnel_error=text)
            self.assertEqual(reason, "bound")
            self.assertEqual(world.calls, ["tunnel", "close"])
            self.assertEqual(world.clock.t, 1000.0)  # not one second slept
            self.assertIn("EXIT bound", out)

    def test_any_other_tunnel_failure_is_an_error_not_a_bound_exit(self):
        reason, world, out, *_ = self.run_main(tunnel_error="ERR_NGROK_105 bad authtoken " + TOKEN)
        self.assertEqual(reason, "error")
        self.assertNotIn("launch", world.calls)
        self.assertNotIn(TOKEN, out)

    def test_an_idle_session_exits_after_twenty_minutes_and_stops_the_server(self):
        reason, world, out, *_ = self.run_main(samples=(5, False), healthy_after=3)
        self.assertEqual(reason, "idle")
        self.assertEqual(world.calls.count("launch"), 1)  # nothing restarts it
        self.assertEqual(world.calls[-1], "close")
        self.assertIn("EXIT idle", out)
        # healthy_after 3 polls x 3 s of loading, then twenty minutes
        self.assertAlmostEqual(world.clock.t - 1000.0, 9 + 1200, delta=10)

    def test_requests_keep_it_up_and_it_still_leaves_at_eleven_hours(self):
        counter = lambda t: (int((t - 1000) // 600), False)  # a request every ten minutes
        reason, world, out, *_ = self.run_main(samples=counter)
        self.assertEqual(reason, "hard")
        self.assertAlmostEqual(world.clock.t - 1000.0, 11 * 3600, delta=10)
        self.assertEqual(world.calls.count("launch"), 1)

    def test_a_cold_build_longer_than_the_load_budget_still_reaches_ready_then_idle(self):
        reason, world, out, *_ = self.run_main(samples=(5, False), setup_s=1740, healthy_after=3)
        self.assertEqual(reason, "idle")
        self.assertIn("READY", out)
        self.assertNotIn("EXIT load", out)

    def test_the_load_budget_counts_from_the_launch_not_from_the_start(self):
        reason, world, out, *_ = self.run_main(setup_s=1740, healthy_after=10**9)
        self.assertEqual(reason, "load")
        self.assertAlmostEqual(world.clock.t - 1000.0, 1740 + lifecycle.LOAD_S, delta=10)

    def test_a_server_that_dies_after_ready_is_an_error_with_a_masked_tail_not_an_idle_exit(self):
        leak = f"srv: killed {KEY}"
        reason, world, out, ns, cells = self.run_main(samples=(5, False), healthy_after=1, die_at=1000.0 + 300, leak=leak)
        self.assertEqual(reason, "error")
        self.assertIn("EXIT error", out)
        self.assertNotIn("EXIT idle", out)
        self.assertNotIn(KEY, out)
        self.assertIn("killed", out)
        self.assertLess(world.clock.t - 1000.0, 400)  # not twenty minutes later
        self.assertEqual(world.calls[-1], "close")

    def test_the_hard_limit_is_checked_right_after_the_tunnel_too(self):
        reason, world, out, *_ = self.run_main(tunnel_s=lifecycle.HARD_S + 1)
        self.assertEqual(reason, "hard")
        self.assertEqual(world.calls, ["tunnel", "close"])  # no engine, no download, no server

    def test_the_hard_limit_is_checked_between_setup_steps_not_only_after_launch(self):
        reason, world, out, *_ = self.run_main(setup_s=lifecycle.HARD_S + 1)
        self.assertEqual(reason, "hard")
        self.assertEqual(world.calls, ["tunnel", "engine", "close"])  # no download, no server
        self.assertIn("EXIT hard", out)

    def test_a_server_that_exits_while_loading_prints_a_masked_log_tail(self):
        leak = f"srv: api_keys: {KEY}\nAuthorization: Bearer {KEY}"
        reason, world, out, *_ = self.run_main(exit_early=True, healthy_after=10**9, leak=leak)
        self.assertEqual(reason, "error")
        self.assertIn("llama-server exited", out)
        self.assertNotIn(KEY, out)
        self.assertIn(lifecycle.MASK, out)

    def test_a_server_that_never_gets_healthy_fails_at_the_load_limit(self):
        reason, world, out, *_ = self.run_main(healthy_after=10**9)
        self.assertEqual(reason, "load")
        self.assertAlmostEqual(world.clock.t - 1000.0, lifecycle.LOAD_S, delta=10)

    def test_the_key_is_in_no_log_line_no_argv_and_only_in_a_private_file_removed_at_the_end(self):
        leak = f"srv: api_keys: {KEY}\nAuthorization: Bearer {KEY}\ntoken {TOKEN}"
        for samples, healthy in (((1, False), 0), (None, 10**9)):  # a clean exit and a failed start both print the log
            reason, world, out, *_ = self.run_main(samples=samples, healthy_after=healthy, leak=leak)
            for secret in (KEY, TOKEN):
                self.assertNotIn(secret, out)
                self.assertNotIn(secret, " ".join(world.argv))
        self.assertIn("--api-key-file", world.argv)
        self.assertNotIn("--api-key", [a for a in world.argv if a != "--api-key-file"])
        self.assertEqual(world.key_file_seen, (KEY, 0o600, 0o700))
        self.assertFalse(world.key_dir.exists())

    def test_an_exception_that_carries_the_key_is_printed_masked(self):
        ns, _ = notebook_namespace()
        world = FakeWorld(ns)

        def boom(argv):
            raise RuntimeError(f"cannot start with {KEY} and {TOKEN}")

        world.io.launch = boom
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ns["main"](world.io), "error")
        self.assertIn("EXIT error", out.getvalue())
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertIn(lifecycle.MASK, out.getvalue())

    def test_the_real_say_masks_what_was_hidden(self):
        ns, _ = notebook_namespace()
        real = ns["Io"](ns["SPEC"])
        real.hide(KEY)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            real.say(f"x {KEY} y")
        self.assertEqual(out.getvalue().strip(), f"x {lifecycle.MASK} y")

    def test_a_cpu_fallback_is_an_error_not_a_session(self):
        ns, _ = notebook_namespace()
        world = FakeWorld(ns, samples=(1, False))
        world.io.gpu_memory = lambda: [0, 0]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ns["main"](world.io), "error")

    def test_server_argv_splits_across_gpus_with_parallel_slots_and_never_carries_the_key(self):
        ns, _ = notebook_namespace()
        flags = CATALOG["single_model_both_t4"][0]["serve"]["flags"]
        argv = ns["server_argv"]("/b/llama-server", "/m.gguf", "/k/key", {"slots": 2, "ctx": 32768, "flags": flags})
        self.assertEqual(argv[argv.index("--parallel") + 1], "2")
        self.assertEqual(argv[argv.index("-c") + 1], str(2 * 32768))
        self.assertEqual(argv[argv.index("--split-mode") + 1], "layer")
        self.assertEqual(argv[argv.index("--host") + 1], "127.0.0.1")  # only ngrok reaches it
        self.assertIn("--api-key-file", argv)

    def test_malformed_secret_files_name_no_value(self):
        ns, _ = notebook_namespace()
        good = {"endpoint_url": "https://" + DOMAIN, "endpoint_key": KEY, "ngrok_authtoken": TOKEN}
        cases = [dict(good, endpoint_key="short" + KEY[:3]), dict(good, ngrok_authtoken=None),
                 dict(good, endpoint_url="http://" + DOMAIN), dict(good, endpoint_url="https://a/b; rm"), [1], "x"]
        for case in cases:
            with self.assertRaises(ns["Failure"]) as ctx:
                ns["parse_secrets"](json.dumps(case))
            self.assertNotIn(KEY, str(ctx.exception))
        with self.assertRaises(ns["Failure"]):
            ns["parse_secrets"]("{not json " + KEY)

    def test_the_last_cell_fails_the_kernel_on_a_failed_exit_and_not_on_a_planned_one(self):
        ns, cells = notebook_namespace()
        last = "".join(cells[-1]["source"])
        for reason, raises in (("idle", False), ("hard", False), ("bound", False), ("load", True), ("error", True)):
            ns["main"] = lambda reason=reason: reason
            if raises:
                with self.assertRaises(RuntimeError):
                    exec(last, ns)
            else:
                exec(last, ns)

    def test_the_notebook_runs_no_agent_git_or_test_command(self):
        text = "\n".join("".join(c["source"]) for c in render.render(CATALOG, MODEL, PINS)["cells"])
        for word in ("git clone", "git push", "git commit", "git pull", "unittest", "pytest", "claude", "codex", "apt-get", "crontab", "systemd"):
            self.assertNotIn(word, text)


@contextlib.contextmanager
def fd_capture():
    """Point the process's real fds 1 and 2 at a file: shows what native code (the ngrok SDK) writes behind print."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved = os.dup(1), os.dup(2)
    with tempfile.TemporaryFile() as fh:
        os.dup2(fh.fileno(), 1)
        os.dup2(fh.fileno(), 2)
        box = types.SimpleNamespace(text="")
        try:
            yield box
        finally:
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            os.close(saved[0])
            os.close(saved[1])
            fh.seek(0)
            box.text = fh.read().decode("utf-8", "replace")


def tarball(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "link":
                info.type, info.linkname = tarfile.SYMTYPE, "/etc"
                tar.addfile(info)
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class RealIoTest(unittest.TestCase):
    """The real Io methods, with the process, the network and the clock replaced at the edge."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.ns, _ = notebook_namespace()
        self.root, self.tmp = Path(self.dir.name) / "kaggle", Path(self.dir.name) / "tmp"
        self.tmp.mkdir()
        self.io = self.ns["Io"](dict(self.ns["SPEC"]), root=str(self.root), tmp=str(self.tmp))
        self.io.hide(KEY, TOKEN)

    def completed(self, rc=0, out="", err=""):
        return subprocess.CompletedProcess([], rc, out, err)

    def test_the_tunnel_is_installed_pinned_and_native_output_is_masked(self):
        calls = []
        fake = types.ModuleType("ngrok")

        def forward(port, authtoken, domain):
            os.write(1, f"native stdout {authtoken}\n".encode())
            os.write(2, f"native stderr {authtoken}\n".encode())
            print("python print", authtoken)
            threads.append(threading.current_thread())
            return listener

        class Listener:
            def url(self):
                return "https://" + DOMAIN

        listener, threads = Listener(), []
        fake.forward = forward
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", lambda argv, **kw: calls.append((argv, kw)) or self.completed()), \
                mock.patch.dict(sys.modules, {"ngrok": fake}), fd_capture() as fds, contextlib.redirect_stdout(out):
            self.io.open_tunnel(8080, TOKEN, DOMAIN)
        self.assertNotIn(TOKEN, fds.text)  # nothing reached the real fds
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertIn(lifecycle.MASK, out.getvalue())
        self.assertIn("native stdout", out.getvalue())
        self.assertIn("ngrok==1.4.0", calls[0][0])
        self.assertIs(self.io.tunnel, listener)
        self.assertIsNot(threads[0], threading.main_thread())  # no running event loop there (measured live)

    def test_a_forward_that_returns_a_task_is_not_an_open_tunnel(self):
        fake = types.ModuleType("ngrok")
        fake.forward = lambda port, authtoken, domain: object()  # an un-awaited asyncio Task has no url()
        with mock.patch.object(subprocess, "run", lambda argv, **kw: self.completed()), \
                mock.patch.dict(sys.modules, {"ngrok": fake}):
            with self.assertRaises(self.ns["Failure"]):
                self.io.open_tunnel(8080, TOKEN, DOMAIN)

    def test_an_error_from_forward_reaches_the_caller(self):
        fake = types.ModuleType("ngrok")

        def forward(port, authtoken, domain):
            raise RuntimeError("ERR_NGROK_334 the endpoint is already online")

        fake.forward = forward
        with mock.patch.object(subprocess, "run", lambda argv, **kw: self.completed()), \
                mock.patch.dict(sys.modules, {"ngrok": fake}):
            with self.assertRaises(RuntimeError):
                self.io.open_tunnel(8080, TOKEN, DOMAIN)

    def test_a_forward_that_outlasts_the_wait_is_a_failure_and_not_a_hang(self):
        release = threading.Event()
        self.addCleanup(release.set)  # lets the daemon thread finish once the test has seen its failure
        fake = types.ModuleType("ngrok")

        class Listener:
            def url(self):
                return "https://" + DOMAIN

        def forward(port, authtoken, domain):
            release.wait(10)  # longer than the wait the test allows: a join with no bound would wait this out
            return Listener()

        fake.forward = forward
        with mock.patch.object(subprocess, "run", lambda argv, **kw: self.completed()), \
                mock.patch.dict(sys.modules, {"ngrok": fake}), mock.patch.dict(self.ns, {"NGROK_S": 0.2}):
            with self.assertRaises(self.ns["Failure"]) as caught:
                self.io.open_tunnel(8080, TOKEN, DOMAIN)
        self.assertEqual(str(caught.exception), "ngrok did not return an open tunnel")

    def test_the_archive_download_runs_in_a_subprocess_with_the_time_limit(self):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw))
            Path(argv[-1]).write_bytes(b"archive")  # the child writes the file
            return self.completed()

        with mock.patch.object(subprocess, "run", run):
            data = self.io.fetch("https://example.invalid/a.tar.gz", 123)
        self.assertEqual(data, b"archive")
        self.assertEqual(calls[0][1]["timeout"], 123)
        self.assertIn("https://example.invalid/a.tar.gz", calls[0][0])
        self.assertFalse((self.tmp / "llama.tar.gz").exists())  # removed afterwards

    def test_a_server_that_trickles_is_cut_at_the_limit_and_a_fast_one_is_read(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()
                if self.path == "/fast":
                    self.wfile.write(b"x" * 100000)
                    return
                try:
                    for _ in range(100000):
                        self.wfile.write(b"y")
                        self.wfile.flush()
                        threading.Event().wait(0.1)  # a byte every tenth of a second
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        self.assertEqual(len(self.io.fetch(base + "/fast", 30)), 100000)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.io.fetch(base + "/slow", 2)
        self.assertFalse((self.tmp / "llama.tar.gz").exists())

    def test_closing_the_tunnel_is_masked_too(self):
        fake = types.ModuleType("ngrok")

        def kill():
            os.write(1, f"native bye {TOKEN}\n".encode())
            print("py bye", TOKEN)

        fake.kill = kill
        out = io.StringIO()
        with mock.patch.dict(sys.modules, {"ngrok": fake}), fd_capture() as fds, contextlib.redirect_stdout(out):
            self.io.close_tunnel()
        self.assertNotIn(TOKEN, fds.text)
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertIn("native bye", out.getvalue())

    def test_a_failed_setup_command_shows_a_masked_tail_cut_after_masking(self):
        text = KEY + "y" * 1980  # the key sits across the 2000-character cut
        with mock.patch.object(subprocess, "run", lambda *a, **kw: self.completed(2, "", text)):
            with self.assertRaises(self.ns["Failure"]) as ctx:
                self.io.run(["cmake", "--build"], 10)
        self.assertNotIn(KEY[-20:], str(ctx.exception))
        self.assertIn("exited 2", str(ctx.exception))

    def failure_text(self, rc, out, err):
        with mock.patch.object(subprocess, "run", lambda *a, **kw: self.completed(rc, out, err)):
            with self.assertRaises(self.ns["Failure"]) as ctx:
                self.io.run(["cmake", "--build"], 10)
        return str(ctx.exception)

    def test_a_failed_setup_command_shows_the_last_200_lines_of_each_stream_labelled(self):
        err = "\n".join(f"err line {i}" for i in range(300))
        out = "\n".join(f"out line {i}" for i in range(300))
        lines = self.failure_text(2, out, err).splitlines()
        self.assertIn("err line 100", lines)  # the 200 last: 100 through 299
        self.assertNotIn("err line 99", lines)
        self.assertIn("err line 299", lines)
        self.assertIn("out line 100", lines)
        self.assertNotIn("out line 99", lines)
        self.assertIn("stderr (last 200 lines):", lines)
        self.assertIn("stdout (last 200 lines):", lines)

    def test_a_cmake_error_on_stderr_is_not_pushed_out_by_a_long_stdout(self):  # the L1 run: the error was cut off
        err = "CMake Error at scripts/ui-assets.cmake:137 (message):\n  UI: missing required asset(s):\n"
        out = "".join(f"-- UI: line {i}\n" for i in range(5000))
        text = self.failure_text(2, out, err)
        self.assertIn("CMake Error at scripts/ui-assets.cmake:137 (message):", text)
        self.assertIn("UI: missing required asset(s):", text)

    def test_the_failed_setup_tail_is_masked_before_it_is_cut_and_bounded_in_both_streams(self):
        err = "\n".join(["x" * 10000] * 200 + [KEY])  # the key on the last line of stderr
        out = "\n".join(["y" * 10000 + TOKEN] * 200)  # the token inside every long stdout line
        text = self.failure_text(2, out, err)
        for secret in (KEY, TOKEN, KEY[:20], KEY[-20:]):
            self.assertNotIn(secret, text)
        self.assertLess(len(text), 100000)
        self.assertIn("x" * 100, text)

    def test_a_key_that_straddles_the_40000_character_cut_is_masked_on_each_stream(self):
        # The 40000-character cut begins inside KEY here. Cut before the mask, the key's tail is left in the failure text.
        text = "P" * 5000 + KEY + "Q" * 39980
        for err, out in ((text, ""), ("", text)):  # stderr, then stdout
            failure = self.failure_text(2, out, err)
            self.assertNotIn(KEY[-20:], failure)
            self.assertNotIn(KEY[31:], failure)
            self.assertIn("Q" * 100, failure)  # the tail is shown: the cut was taken, not the whole stream dropped

    def test_the_server_log_tail_is_masked_before_it_is_cut(self):
        (self.tmp / "server.log").write_text("z" * 5000 + KEY + "y" * 1980)
        tail = self.io.log_tail()
        self.assertNotIn(KEY[-20:], tail)
        self.assertNotIn(KEY[:20], tail)
        self.assertLessEqual(len(tail), 2000)
        self.assertEqual(self.ns["Io"](self.ns["SPEC"], root="/nope", tmp="/nope").log_tail(), "")

    def test_every_setup_step_has_a_time_limit(self):
        data = tarball([("llama.cpp-x/", b"", "dir"), ("llama.cpp-x/CMakeLists.txt", b"project()", "file")])
        self.io.spec["pins"] = dict(self.io.spec["pins"], llama_sha256=hashlib.sha256(data).hexdigest())
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw))
            return self.completed(0, "/tmp/model/f.gguf\n")

        self.io.fetch = lambda url, limit: data if "/archive/" + "a" * 40 + ".tar.gz" in url and limit > 0 else b""
        with mock.patch.object(subprocess, "run", run):
            self.io.engine()
            path = self.io.download("owner/repo", "f.gguf")
        self.assertEqual(path, "/tmp/model/f.gguf")
        self.assertTrue(calls)
        for argv, kw in calls:
            self.assertIsInstance(kw.get("timeout"), int, argv)
            self.assertGreater(kw["timeout"], 0)
        self.assertTrue((self.tmp / "llama.cpp" / "CMakeLists.txt").exists())
        download = calls[-1][0]
        self.assertEqual(download[-3:-1], ["f.gguf", "c" * 40])  # the revision is passed
        self.assertIn("huggingface_hub==0.30.2", calls[-2][0])

    def test_an_archive_that_does_not_match_its_pin_is_refused_before_anything_is_built(self):
        calls = []
        self.io.fetch = lambda url, limit: tarball([("x/f", b"data", "file")])
        with mock.patch.object(subprocess, "run", lambda *a, **kw: calls.append(a) or self.completed()):
            with self.assertRaisesRegex(self.ns["Failure"], "sha256"):
                self.io.engine()
        self.assertEqual(calls, [])
        self.assertFalse((self.tmp / "llama.cpp").exists())

    def test_the_configure_turns_the_web_ui_off_so_the_build_fetches_nothing_and_keeps_the_cuda_flags(self):
        # L1 run 46567233104: the build downloaded the unpinned "latest" UI bundle from Hugging Face and failed on it.
        data = tarball([("llama.cpp-x/", b"", "dir"), ("llama.cpp-x/CMakeLists.txt", b"project()", "file")])
        self.io.spec["pins"] = dict(self.io.spec["pins"], llama_sha256=hashlib.sha256(data).hexdigest())
        self.io.fetch = lambda url, limit: data
        calls = []
        with mock.patch.object(subprocess, "run", lambda argv, **kw: calls.append(argv) or self.completed()):
            self.io.engine()
        configure = next(argv for argv in calls if argv[:2] == ["cmake", "-S"])
        self.assertIn("-DLLAMA_USE_PREBUILT_UI=OFF", configure)  # no HF bucket download at build time
        self.assertIn("-DLLAMA_BUILD_UI=OFF", configure)  # and no npm build of the UI
        self.assertIn("-DGGML_CUDA=ON", configure)  # the CUDA flags stay: a CPU build is not the serve build
        self.assertIn("-DCMAKE_CUDA_ARCHITECTURES=75", configure)
        self.assertIn("-DGGML_CUDA_NO_VMM=ON", configure)
        self.assertIn("-DLLAMA_CURL=OFF", configure)
        self.assertIn("-DBUILD_SHARED_LIBS=OFF", configure)  # a static build: engine() caches only the binary
        self.assertIn("-DCMAKE_LIBRARY_PATH=/usr/local/cuda/lib64/stubs", configure)

    def test_an_archive_cannot_write_outside_its_directory_or_plant_a_link(self):
        evil = tarball([("top/../../escape.txt", b"x", "file")])
        with self.assertRaises(self.ns["Failure"]):
            self.ns["unpack"](evil, str(self.tmp / "a"))
        self.assertFalse((self.tmp / "escape.txt").exists())
        link = tarball([("top/ok.txt", b"ok", "file"), ("top/etc", b"", "link"), ("top/etc/passwd", b"x", "file")])
        dest = self.tmp / "b"
        dest.mkdir()
        try:
            self.ns["unpack"](link, str(dest))
        except self.ns["Failure"]:
            pass
        self.assertTrue((dest / "ok.txt").exists())
        self.assertFalse((dest / "etc").is_symlink())

    def pin_engine(self, owner, slug, data):
        """Pin the prebuilt engine the way models-up does (render.engine_spec), with the sha256 of the bytes ``data``."""
        sha = hashlib.sha256(data).hexdigest()
        self.io.spec["engine"] = render.engine_spec((f"{owner}/{slug}", sha))
        return sha

    def mount_engine(self, data, owner="aa0008", slug="sysop-llama-cuda", name="llama-server"):
        """Put a file in the engine dataset's own mount, the Kaggle layout of this version (/kaggle/input/datasets/<owner>/<slug>)."""
        path = self.root / "input" / "datasets" / owner / slug / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def fake_build(self):
        """subprocess.run for the build from the pinned archive: the build writes its engine where the notebook looks for it."""
        def run(argv, **kw):
            if argv[1] == "--build":
                built = Path(argv[2]) / "bin" / "llama-server"
                built.parent.mkdir(parents=True, exist_ok=True)
                built.write_bytes(b"built engine")
            return self.completed()
        return run

    def test_a_prebuilt_engine_with_the_pinned_hash_is_used_and_the_build_is_skipped(self):
        sha = self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        self.mount_engine(b"binary")
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no build")), contextlib.redirect_stdout(out):
            path = self.io.engine()
        self.assertEqual(Path(path).read_bytes(), b"binary")
        self.assertTrue(os.access(path, os.X_OK))
        self.assertEqual(out.getvalue(), f"engine: prebuilt llama-server from aa0008/sysop-llama-cuda, sha256 {sha}\n")

    def test_the_engine_that_runs_is_the_hashed_copy_in_the_temp_dir_and_never_the_source_file(self):
        # The bytes that were hashed are the bytes that run: the path is the copy prebuilt() made under the temp dir, not the mount.
        sha = self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        source = self.mount_engine(b"binary")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no build")), contextlib.redirect_stdout(io.StringIO()):
            path = Path(self.io.engine())
        self.assertEqual(path.parent.parent, self.tmp)  # <tmp>/prebuilt-<n>/llama-server
        self.assertEqual(path.name, "llama-server")
        self.assertNotEqual(path.resolve(), source.resolve())
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sha)  # the file that runs has the pinned hash

    def test_the_older_mount_layout_is_searched_by_the_slug_too(self):
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        flat = self.root / "input" / "sysop-llama-cuda" / "llama-server"
        flat.parent.mkdir(parents=True)
        flat.write_bytes(b"binary")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no build")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Path(self.io.engine()).read_bytes(), b"binary")

    def test_among_the_copies_in_the_engine_dataset_the_one_with_the_pinned_hash_is_used(self):
        self.pin_engine("aa0008", "sysop-llama-cuda", b"right")
        self.mount_engine(b"wrong", name="a/llama-server")
        self.mount_engine(b"right", name="b/llama-server")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no build")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Path(self.io.engine()).read_bytes(), b"right")

    def test_a_copy_with_the_wrong_hash_is_never_run_and_the_build_is_used_with_a_visible_line(self):
        self.pinned_archive()
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        self.mount_engine(b"tampered")
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(out):
            path = self.io.engine()
        self.assertEqual(Path(path).read_bytes(), b"built engine")
        self.assertEqual(out.getvalue().splitlines()[0], "fell_back: no llama-server in the engine dataset has the pinned sha256: "
                                                         "building llama-server from the pinned archive")
        self.assertEqual(list(self.tmp.glob("prebuilt-*")), [])  # the rejected copy is removed, not left to be run

    def test_a_missing_engine_dataset_falls_back_to_the_build_visibly(self):
        self.pinned_archive()
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(out):
            self.assertEqual(Path(self.io.engine()).read_bytes(), b"built engine")
        self.assertTrue(out.getvalue().startswith("fell_back: the engine dataset is not attached: "))

    def test_a_mounted_engine_dataset_without_a_llama_server_falls_back_visibly(self):
        self.pinned_archive()
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        self.mount_engine(b"binary", name="README.txt")
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(out):
            self.io.engine()
        self.assertTrue(out.getvalue().startswith("fell_back: the engine dataset holds no llama-server: "))

    def test_a_symlink_or_a_directory_named_llama_server_is_not_a_prebuilt_engine(self):
        self.pinned_archive()
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        real = self.tmp / "elsewhere"
        real.write_bytes(b"binary")  # the hash matches, so only the link check keeps it out
        mount = self.root / "input" / "datasets" / "aa0008" / "sysop-llama-cuda"
        mount.mkdir(parents=True)
        os.symlink(real, mount / "llama-server")
        for name in ("link", "dir"):
            with self.subTest(case=name):
                if name == "dir":
                    (mount / "llama-server").unlink()
                    (mount / "llama-server").mkdir()
                out = io.StringIO()
                with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(out):
                    self.assertEqual(Path(self.io.engine()).read_bytes(), b"built engine")
                self.assertTrue(out.getvalue().startswith("fell_back: the engine dataset holds no llama-server: "))

    def test_a_symlinked_directory_in_the_engine_mount_that_leads_out_of_it_is_not_a_prebuilt_engine(self):
        # The engine dataset holds sub -> the secrets dataset's mount, and that mount holds a llama-server with the pinned hash.
        # The search follows the directory link, so only the real path shows the copy is outside the engine dataset's mount.
        self.pinned_archive()
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        secrets = self.root / "input" / "datasets" / "aa0008" / "pivotal-serve-secrets"
        secrets.mkdir(parents=True)
        (secrets / "llama-server").write_bytes(b"binary")
        mount = self.root / "input" / "datasets" / "aa0008" / "sysop-llama-cuda"
        mount.mkdir(parents=True)
        os.symlink(secrets, mount / "sub")
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(out):
            path = self.io.engine()
        self.assertEqual(Path(path).read_bytes(), b"built engine")
        self.assertEqual(out.getvalue().splitlines()[0], "fell_back: the engine dataset holds no llama-server: "
                                                         "building llama-server from the pinned archive")

    def test_a_symlinked_directory_in_the_engine_mount_that_stays_inside_it_is_searched(self):
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")
        mount = self.root / "input" / "datasets" / "aa0008" / "sysop-llama-cuda"
        (mount / "real").mkdir(parents=True)
        (mount / "real" / "llama-server").write_bytes(b"binary")
        os.symlink(mount / "real", mount / "sub")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("no build")), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Path(self.io.engine()).read_bytes(), b"binary")

    def test_a_binary_in_the_secrets_dataset_is_never_used_even_with_the_pinned_hash(self):
        self.pinned_archive()
        self.pin_engine("aa0008", "sysop-llama-cuda", b"binary")  # the engine dataset is not attached
        for layout in (("input", "datasets", "aa0008", "pivotal-serve-secrets"), ("input", "pivotal-serve-secrets")):
            with self.subTest(layout=layout):
                secrets = self.root.joinpath(*layout, "llama-server")
                secrets.parent.mkdir(parents=True, exist_ok=True)
                secrets.write_bytes(b"binary")
                with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(Path(self.io.engine()).read_bytes(), b"built engine")

    def test_without_a_pin_a_binary_anywhere_under_input_is_ignored_and_the_archive_is_built(self):
        self.pinned_archive()
        stray = self.root / "input" / "engine" / "llama-server"  # an unhashed binary: never run
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"unhashed")
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", self.fake_build()), contextlib.redirect_stdout(out):
            path = self.io.engine()
        self.assertEqual(Path(path).read_bytes(), b"built engine")
        self.assertEqual(out.getvalue(), "engine: built from the pinned archive (no engine dataset is pinned)\n"
                                         "saved engine to output\n")

    def test_the_notebook_has_no_search_of_input_for_a_binary(self):
        text = "".join("".join(c["source"]) for c in notebook_namespace()[1] if c["cell_type"] == "code")
        self.assertNotIn("input/**/llama-server", text)
        self.assertIn("datasets", text)  # the engine dataset's own mount is the only one searched for a binary

    def pinned_archive(self):
        """A tiny llama.cpp archive that matches the test pin, and a fetch that hands it back."""
        data = tarball([("llama.cpp-x/", b"", "dir"), ("llama.cpp-x/CMakeLists.txt", b"project()", "file")])
        self.io.spec["pins"] = dict(self.io.spec["pins"], llama_sha256=hashlib.sha256(data).hexdigest())

        def fetch(url, limit):
            return data if "/archive/" + "a" * 40 + ".tar.gz" in url and limit > 0 else b""

        self.io.fetch = fetch

    def test_a_built_engine_is_saved_to_the_working_folder_and_says_so(self):
        # The kernel's working folder is its output: one harvested copy removes the build from every later cold start.
        self.pinned_archive()

        def run(argv, **kw):
            if argv[1] == "--build":
                built = Path(argv[2]) / "bin" / "llama-server"  # the build directory is argv[2]
                built.parent.mkdir(parents=True, exist_ok=True)
                built.write_bytes(b"built engine")
            return self.completed()

        out = io.StringIO()
        with mock.patch.object(subprocess, "run", run), contextlib.redirect_stdout(out):
            path = self.io.engine()
        self.assertEqual(Path(path).read_bytes(), b"built engine")  # the session still serves the build it made
        saved = self.root / "working" / "llama-server"
        self.assertEqual(saved.read_bytes(), b"built engine")
        self.assertEqual(out.getvalue(), "engine: built from the pinned archive (no engine dataset is pinned)\n"
                                         "saved engine to output\n")

    def test_a_copy_that_fails_does_not_fail_a_session_with_an_engine(self):
        # Best effort: a session that built an engine must serve it even when the working folder cannot be written.
        self.pinned_archive()

        def run(argv, **kw):
            if argv[1] == "--build":
                built = Path(argv[2]) / "bin" / "llama-server"
                built.parent.mkdir(parents=True, exist_ok=True)
                built.write_bytes(b"built engine")
            return self.completed()

        self.root.mkdir(parents=True)
        (self.root / "working").write_bytes(b"a file where the folder must go")  # makedirs refuses
        out = io.StringIO()
        with mock.patch.object(subprocess, "run", run), contextlib.redirect_stdout(out):
            self.assertEqual(Path(self.io.engine()).read_bytes(), b"built engine")
        self.assertEqual(out.getvalue(), "engine: built from the pinned archive (no engine dataset is pinned)\n")  # the copy failed quietly

    def test_read_secrets_wants_exactly_one_serve_file(self):
        with self.assertRaises(self.ns["Failure"]):
            self.io.read_secrets()
        first = self.root / "input" / "ds" / self.io.spec["serve_file"]
        first.parent.mkdir(parents=True)
        first.write_text(json.dumps({"endpoint_url": "https://" + DOMAIN, "endpoint_key": KEY, "ngrok_authtoken": TOKEN}))
        self.assertEqual(self.io.read_secrets(), (DOMAIN, KEY, TOKEN))
        second = self.root / "input" / "ds2" / self.io.spec["serve_file"]
        second.parent.mkdir()
        second.write_text(first.read_text())  # a valid second copy: the count is what must refuse it
        with self.assertRaises(self.ns["Failure"]):
            self.io.read_secrets()

    def test_the_server_process_sees_the_inherited_library_path_and_the_cuda_runtime(self):
        # Behavioural: the child process reads LD_LIBRARY_PATH itself, so the inherited value and the CUDA directory
        # must both be in what it gets (launch passes its environment; a bare Popen would lose the CUDA directory).
        with mock.patch.dict(os.environ, {"LD_LIBRARY_PATH": "/inherited/lib"}):
            proc = self.io.launch([sys.executable, "-c", "import os;print(os.environ['LD_LIBRARY_PATH'])"])
            self.assertEqual(proc.wait(timeout=30), 0)
        self.io.log.close()
        seen = (self.tmp / "server.log").read_text(encoding="utf-8")
        self.assertIn("/inherited/lib", seen)
        self.assertIn("/usr/local/cuda/lib64", seen)

    def test_launch_health_and_metrics_against_a_local_server(self):
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen["auth"] = self.headers.get("Authorization")
                if self.path == "/health":
                    code, body = 200, b"ok"
                elif self.path == "/metrics" and self.headers.get("Authorization") == f"Bearer {KEY}":
                    code, body = 200, TestMetrics.encode()
                else:
                    code, body = 401, b"no"
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        TestMetrics = ParseTest.METRICS
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        self.assertTrue(self.io.healthy(port))
        self.assertEqual(self.io.sample(port, KEY), (157, True))
        self.assertIsNone(self.io.sample(port, "wrong" * 5))
        free = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        dead = free.server_address[1]
        free.server_close()
        self.assertFalse(self.io.healthy(dead))
        self.assertIsNone(self.io.sample(dead, KEY))
        proc = self.io.launch([sys.executable, "-c", "print('server says hi')"])
        self.assertEqual(proc.wait(timeout=30), 0)
        self.io.log.close()
        self.assertIn("server says hi", self.io.log_tail())


class FakeBackend:
    """A local stand-in for one llama-server: /health (keyless, 503 while ``healthy`` is False), a chat route that checks
    the key itself (as --api-key-file does), and a streamed answer. Every request it gets is recorded."""

    def __init__(self, name, key=KEY):
        self.name, self.key, self.healthy, self.requests = name, key, True, []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                self.route(b"")

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.route(self.rfile.read(length))

            def route(self, body):
                outer.requests.append((self.command, self.path, self.headers.get("Authorization"), body))
                if self.path == "/health":
                    return self.reply(200 if outer.healthy else 503, b'{"status":"ok"}')
                if self.headers.get("Authorization") != f"Bearer {outer.key}":
                    return self.reply(401, b'{"error":"key"}')
                if self.path == "/v1/chat/completions":
                    data = json.loads(body or b"{}")
                    if data.get("stream"):
                        return self.stream()
                    return self.reply(200, json.dumps({"served_by": outer.name, "model": data.get("model")}).encode())
                return self.reply(404, b"{}")

            def reply(self, code, body):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def stream(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for piece in (b"data: one\n\n", b"data: two\n\n"):
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
                self.wfile.write(b"0\r\n\r\n")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def probe_health(port):
    """What the notebook's healthy(port) does: a keyless GET /health on the local backend."""
    import urllib.request
    try:
        return urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).status == 200
    except Exception:  # noqa: BLE001 - not healthy
        return False


class ProxyFixture:
    """The real proxy on 127.0.0.1 in front of two FakeBackends, serving qwen-a and qwen-b. Its health check asks each
    backend's /health, as the notebook does."""

    def __init__(self, key=KEY):
        self.a, self.b = FakeBackend("a"), FakeBackend("b")
        served = {"qwen-a": self.a.port, "qwen-b": self.b.port}
        self.key = key
        self.proxy = lifecycle.make_proxy(key, served, lambda: all(probe_health(p) for p in served.values()))
        self.port = self.proxy.server_address[1]
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()

    def close(self):
        self.proxy.shutdown()
        self.proxy.server_close()
        self.a.close()
        self.b.close()

    def send(self, method, path, body=None, auth="bearer", raw_headers=None):
        """(status, body bytes, headers). ``auth`` is "bearer" (the key), None (no header) or a header value."""
        import http.client
        headers = dict(raw_headers or {})
        if auth == "bearer":
            headers["Authorization"] = f"Bearer {self.key}"
        elif auth is not None:
            headers["Authorization"] = auth
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(method, path, body=body, headers=headers)
            res = conn.getresponse()
            return res.status, res.read(), res.headers
        finally:
            conn.close()

    def chat(self, model, **extra):
        return self.send("POST", "/v1/chat/completions", json.dumps(dict(model=model, **extra)).encode())


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.fx = ProxyFixture()
        self.addCleanup(self.fx.close)

    def test_a_wrong_or_missing_key_is_refused_before_any_backend_sees_the_request(self):
        body = json.dumps({"model": "qwen-a"}).encode()
        for auth in (None, "Bearer " + KEY[:-1], "Bearer " + KEY + "x", "bearer " + KEY, "Basic " + KEY, "Bearer "):
            with self.subTest(auth=auth[:12] if auth else auth):
                status, answer, _ = self.fx.send("POST", "/v1/chat/completions", body, auth=auth)
                self.assertEqual(status, 401)
                self.assertNotIn(KEY.encode(), answer)
        for method, path in (("GET", "/v1/models"), ("GET", "/props"), ("GET", "/slots"), ("GET", "/metrics")):
            with self.subTest(route=path):
                self.assertEqual(self.fx.send(method, path, auth=None)[0], 401)
        self.assertEqual(self.fx.a.requests, [])
        self.assertEqual(self.fx.b.requests, [])

    def test_the_health_check_is_keyless_and_follows_every_backend(self):
        self.assertEqual(self.fx.send("GET", "/health", auth=None)[0], 200)
        self.fx.b.healthy = False
        self.assertEqual(self.fx.send("GET", "/health", auth=None)[0], 503)
        self.fx.b.healthy = True
        self.assertEqual(self.fx.send("GET", "/health", auth=None)[0], 200)

    def test_a_request_goes_to_the_backend_its_model_names_and_only_that_one(self):
        status, answer, _ = self.fx.chat("qwen-b")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(answer)["served_by"], "b")
        self.assertEqual(len(self.fx.b.requests), 1)
        self.assertEqual(self.fx.a.requests, [])
        self.assertEqual(json.loads(self.fx.chat("qwen-a")[1])["served_by"], "a")
        self.assertEqual(len(self.fx.a.requests), 1)

    def test_an_unknown_or_absent_model_is_a_404_with_a_fixed_message_and_no_backend_sees_it(self):
        cases = [b'{"model": "nope"}', b'{"messages": []}', b'{"model": 7}', b'{"model": ["qwen-a"]}', b"[1, 2]", b"not json"]
        for body in cases:
            with self.subTest(body=body):
                status, answer, _ = self.fx.send("POST", "/v1/chat/completions", body)
                self.assertEqual(status, 404)
                self.assertEqual(answer, lifecycle.NOT_SERVED)
        self.assertEqual(self.fx.a.requests + self.fx.b.requests, [])

    def test_v1_models_lists_both_models_only_while_every_backend_is_healthy(self):
        self.fx.b.healthy = False
        status, answer, _ = self.fx.send("GET", "/v1/models")
        self.assertEqual(status, 503)  # one backend loading is not a session that is up
        self.assertNotIn(b"qwen-a", answer)
        self.fx.b.healthy = True
        status, answer, _ = self.fx.send("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(m["id"] for m in json.loads(answer)["data"]), ["qwen-a", "qwen-b"])

    def test_a_streamed_completion_reaches_the_client_intact(self):
        status, answer, _ = self.fx.chat("qwen-a", stream=True)
        self.assertEqual(status, 200)
        self.assertEqual(answer, b"data: one\n\ndata: two\n\n")

    def test_an_oversize_or_unlengthed_body_is_refused_and_never_forwarded(self):
        status, _, _ = self.fx.send("POST", "/v1/chat/completions", b"x", raw_headers={"Content-Length": str(lifecycle.REQUEST_MAX + 1)})
        self.assertEqual(status, 413)
        status, _, _ = self.fx.send("POST", "/v1/chat/completions", b"x", raw_headers={"Transfer-Encoding": "chunked"})
        self.assertEqual(status, 411)
        self.assertEqual(self.fx.a.requests + self.fx.b.requests, [])

    def test_a_backend_that_is_down_is_a_502_that_names_no_secret(self):
        self.fx.a.close()
        status, answer, _ = self.fx.chat("qwen-a")
        self.assertEqual(status, 502)
        self.assertNotIn(KEY.encode(), answer)

    def test_the_proxy_listens_on_localhost_only(self):
        self.assertEqual(self.fx.proxy.server_address[0], "127.0.0.1")  # the host is not a parameter: nothing can widen it

    def test_the_key_check_is_exact_and_constant_time_in_form(self):
        self.assertTrue(lifecycle.key_matches("Bearer " + KEY, KEY))
        for header in (None, "", "Bearer", "Bearer " + KEY[:-1], "Bearer " + KEY + " ", 5):
            self.assertFalse(lifecycle.key_matches(header, KEY))
        self.assertFalse(lifecycle.key_matches("Bearer ", ""))
        self.assertFalse(lifecycle.key_matches("Bearer ", None))

    def test_route_model_names_one_backend_or_none(self):
        served = {"qwen-a": 1, "qwen-b": 2}
        self.assertEqual(lifecycle.route_model(b'{"model":"qwen-b"}', served), 2)
        self.assertIsNone(lifecycle.route_model(b'{"model":"qwen"}', served))
        self.assertIsNone(lifecycle.route_model(b'{"model":null}', served))
        self.assertIsNone(lifecycle.route_model(b"\xff\xfe", served))
        self.assertIsNone(lifecycle.route_model(b"[" * 100000, served))  # deep nesting: no backend, no crash

    def test_combined_activity_adds_the_counters_and_is_busy_if_either_is(self):
        self.assertEqual(lifecycle.combine_activity([(5, False), (7, True)]), (12, True))
        self.assertEqual(lifecycle.combine_activity([(5, False), (7, False)]), (12, False))
        self.assertEqual(lifecycle.combine_activity([None, (3, False)]), (3, False))
        self.assertIsNone(lifecycle.combine_activity([None, None]))
        self.assertIsNone(lifecycle.combine_activity([]))


DUO_PORTS = (8081, 8082)


def duo_catalog(status="measured"):
    """The shipped catalog plus one duo record: qwen3.6-35b-a3b on GPU 0 and gemma-4-26b-a4b on GPU 1."""
    cat = json.loads(json.dumps(CATALOG))
    cat["duo"] = [{"id": "D1", "status": status, "measured_on": "2026-12-01" if status == "measured" else None,
                   "models": [{"sysop_model_id": "qwen3.6-35b-a3b"}, {"sysop_model_id": "gemma-4-26b-a4b"}]}]
    return cat


def duo_namespace(catalog=None):
    """Run every code cell but the last of the duo notebook the way the kernel would, and return the namespace."""
    cells = [c for c in render.render_duo(catalog or duo_catalog(), "D1", PINS)["cells"] if c["cell_type"] == "code"]
    ns: dict = {"__name__": "notebook"}
    for cell in cells[:-1]:
        exec(compile("".join(cell["source"]), "<cell>", "exec"), ns)
    return ns, cells


class DuoProc:
    """A fake llama-server process. It dies with code 137 at ``die_at`` on the fake clock when ``dies`` is set."""

    def __init__(self, world, dies):
        self.world, self.dies, self.terminated = world, dies, False

    def poll(self):
        if self.dies and self.world.clock.t >= self.world.die_at:
            return 137
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


class DuoWorld:
    """A world for the duo flow: two fake servers (one per GPU), a fake proxy that records whether both were healthy
    when it started, and a clock that only the notebook moves. No process, network or Kaggle."""

    def __init__(self, ns, *, healthy_after=(0, 0), samples=None, dies_slot=None, die_at=None, gpus=(7000, 7000),
                 tunnel_error=None):
        self.clock = Clock()
        self.calls, self.launched, self.procs = [], [], []
        self.die_at = die_at
        self.healthy_after = dict(zip(DUO_PORTS, healthy_after))
        self.proxy_all_healthy = None
        self.proxy_served = None
        self.proxy_stopped = False
        outer = self

        class Proxy:
            def shutdown(self):
                outer.proxy_stopped = True

            def server_close(self):
                pass

        class World(ns["Io"]):
            def now(self):
                return outer.clock.now()

            def sleep(self, seconds):
                outer.clock.sleep(seconds)

            def read_secrets(self):
                return DOMAIN, KEY, TOKEN

            def open_tunnel(self, port, token, domain):
                outer.calls.append("tunnel")
                if tunnel_error:
                    raise RuntimeError(tunnel_error)

            def close_tunnel(self):
                outer.calls.append("close")

            def engine(self):
                outer.calls.append("engine")
                return "/x/llama-server"

            def download(self, repo, file, revision=None, slot=0):
                outer.calls.append(("download", repo, revision, slot))
                return f"/x/model-{slot}.gguf"

            def launch(self, argv, gpu=None, slot=0):
                port = int(argv[argv.index("--port") + 1])
                outer.launched.append({"port": port, "gpu": gpu, "argv": list(argv)})
                proc = DuoProc(outer, dies=(slot == dies_slot))
                outer.procs.append(proc)
                return proc

            def healthy(self, port):
                outer.healthy_after[port] -= 1
                return outer.healthy_after[port] < 0

            def gpu_memory(self):
                return list(gpus)

            def sample(self, port, key):
                if callable(samples):
                    return samples(port, outer.clock.now())
                return samples

            def proxy(self, port, key, served, healthy):
                outer.calls.append("proxy")
                outer.proxy_served = dict(served)
                outer.proxy_all_healthy = all(outer.healthy_after[p] < 0 for p in DUO_PORTS)
                return Proxy()

            def log_tail(self, slot=0):
                return f"log of slot {slot}"

        self.io = World(ns["SPEC"])

    def run(self, ns):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            reason = ns["main"](self.io)
        return reason, out.getvalue()


class DuoFlowTest(unittest.TestCase):
    def run_duo(self, ns=None, **kw):
        ns = ns or duo_namespace()[0]
        world = DuoWorld(ns, **kw)
        reason, out = world.run(ns)
        return reason, world, out, ns

    def test_each_model_is_downloaded_at_its_own_revision_and_each_server_gets_its_own_gpu_and_port(self):
        reason, world, out, ns = self.run_duo(samples=(5, False))
        self.assertEqual(reason, "idle")
        downloads = [c for c in world.calls if isinstance(c, tuple) and c[0] == "download"]
        self.assertEqual([(c[2], c[3]) for c in downloads], [(PINS["model_revisions"]["qwen3.6-35b-a3b"], 0),
                                                              (PINS["model_revisions"]["gemma-4-26b-a4b"], 1)])
        self.assertEqual([(s["port"], s["gpu"]) for s in world.launched], [(8081, 0), (8082, 1)])
        self.assertEqual([s["argv"][s["argv"].index("-m") + 1] for s in world.launched], ["/x/model-0.gguf", "/x/model-1.gguf"])
        self.assertEqual(ns["SPEC"]["backends"][1]["gpu"], 1)

    def test_the_proxy_starts_only_after_both_servers_are_healthy_and_then_the_duo_says_ready(self):
        reason, world, out, _ = self.run_duo(healthy_after=(0, 3), samples=(5, False))
        self.assertEqual(reason, "idle")
        self.assertTrue(world.proxy_all_healthy, "the proxy must not listen while one model is still loading")
        self.assertEqual(world.proxy_served, {"qwen3.6-35b-a3b": 8081, "gemma-4-26b-a4b": 8082})
        self.assertLess(out.index("gpu memory"), out.index("READY"))

    def test_an_idle_duo_stops_both_servers_not_only_the_first(self):
        reason, world, out, _ = self.run_duo(samples=(5, False))
        self.assertEqual(reason, "idle")
        self.assertEqual([p.terminated for p in world.procs], [True, True])
        self.assertTrue(world.proxy_stopped)
        self.assertEqual(world.calls[-1], "close")
        self.assertIn("EXIT idle", out)

    def test_use_of_either_server_keeps_the_duo_up_until_the_hard_limit(self):
        def samples(port, now):  # only the second model is used, a request every ten minutes
            return (int((now - 1000) // 600), False) if port == DUO_PORTS[1] else (5, False)

        reason, world, out, _ = self.run_duo(samples=samples)
        self.assertEqual(reason, "hard")
        self.assertAlmostEqual(world.clock.t - 1000.0, 11 * 3600, delta=10)
        self.assertEqual([p.terminated for p in world.procs], [True, True])

    def test_one_server_that_dies_is_an_error_and_both_are_stopped(self):
        reason, world, out, _ = self.run_duo(samples=(5, False), dies_slot=1, die_at=1000.0 + 300, healthy_after=(0, 0))
        self.assertEqual(reason, "error")
        self.assertIn("EXIT error", out)
        self.assertNotIn("EXIT idle", out)
        self.assertTrue(world.procs[0].terminated)  # the live one is stopped; the dead one has already exited
        self.assertLess(world.clock.t - 1000.0, 400)  # not twenty minutes later

    def test_a_model_that_does_not_reach_its_own_gpu_is_an_error_not_a_session(self):
        reason, world, out, _ = self.run_duo(samples=(5, False), gpus=(7000, 0))
        self.assertEqual(reason, "error")
        self.assertIn("did not reach GPU 1", out)
        self.assertNotIn("READY", out)

    def test_a_bound_domain_exits_before_any_download_or_server(self):
        reason, world, out, _ = self.run_duo(samples=(5, False), tunnel_error="ERR_NGROK_334")
        self.assertEqual(reason, "bound")
        self.assertEqual(world.calls, ["tunnel", "close"])
        self.assertEqual(world.launched, [])

    def test_the_key_is_in_no_argv_or_output_and_each_server_reads_it_from_a_file_removed_at_the_end(self):
        reason, world, out, _ = self.run_duo(samples=(5, False))
        self.assertNotIn(KEY, out)
        for launched in world.launched:
            self.assertNotIn(KEY, " ".join(launched["argv"]))
            self.assertIn("--api-key-file", launched["argv"])
        key_files = {s["argv"][s["argv"].index("--api-key-file") + 1] for s in world.launched}
        self.assertEqual(len(key_files), 1)  # one private file in one private folder, shared by both servers
        self.assertFalse(Path(next(iter(key_files))).exists())

    def test_a_duo_is_refused_unless_it_names_exactly_two_models(self):
        ns = duo_namespace()[0]
        ns["SPEC"]["backends"] = ns["SPEC"]["backends"][:1]
        reason, world, out, _ = self.run_duo(ns=ns, samples=(5, False))
        self.assertEqual(reason, "error")
        self.assertIn("exactly two models", out)
        self.assertEqual(world.launched, [])

    def test_the_duo_notebook_runs_no_agent_git_or_test_command(self):
        text = "\n".join("".join(c["source"]) for c in render.render_duo(duo_catalog(), "D1", PINS)["cells"])
        for word in ("git clone", "git push", "git commit", "git pull", "unittest", "pytest", "claude", "codex", "apt-get"):
            self.assertNotIn(word, text)

    def test_the_real_io_proxy_listens_on_localhost_and_stops(self):
        ns, _ = notebook_namespace()
        real = ns["Io"](ns["SPEC"])
        server = real.proxy(0, KEY, {"qwen-a": 1}, lambda: True)
        try:
            self.assertEqual(server.server_address[0], "127.0.0.1")
        finally:
            server.shutdown()
            server.server_close()


class DuoRenderTest(unittest.TestCase):
    """The duo render rule: only a measured duo record renders, and it renders one backend per GPU. The duo record's
    shape is provisional (kaggle-catalog-shapes defines it); these tests pin what this file reads from it."""

    def test_a_measured_duo_renders_two_backends_one_per_gpu_with_its_own_revision_and_serve(self):
        spec = render.duo_spec(duo_catalog(), "D1", PINS)
        self.assertEqual(spec["shape"], "duo")
        self.assertEqual([b["gpu"] for b in spec["backends"]], [0, 1])
        self.assertEqual([b["id"] for b in spec["backends"]], ["qwen3.6-35b-a3b", "gemma-4-26b-a4b"])
        self.assertEqual([b["revision"] for b in spec["backends"]],
                         [PINS["model_revisions"]["qwen3.6-35b-a3b"], PINS["model_revisions"]["gemma-4-26b-a4b"]])
        for backend in spec["backends"]:
            self.assertGreaterEqual(backend["ctx"], render.MIN_AGENT_CTX)
            self.assertTrue(backend["flags"])
        self.assertNotIn("revision", spec["pins"])  # each backend carries its own
        self.assertEqual(spec["pins"]["llama_commit"], PINS["llama_cpp"]["commit"])
        ns, _cells = duo_namespace()
        self.assertEqual(ns["SPEC"], spec)  # the notebook runs the spec it was rendered from

    def test_an_unmeasured_or_partial_duo_is_refused_and_named(self):
        for status in ("unmeasured", "partial", None):
            with self.subTest(status=status):
                with self.assertRaises(render.RenderError) as ctx:
                    render.duo_spec(duo_catalog(status), "D1", PINS)
                self.assertIn("only a measured duo renders", str(ctx.exception))

    def test_a_measured_duo_needs_its_date_two_distinct_models_and_known_models(self):
        cases = {
            "no date": lambda c: c["duo"][0].update(measured_on=None),
            "one model": lambda c: c["duo"][0].update(models=[{"sysop_model_id": "qwen3.6-35b-a3b"}]),
            "same model twice": lambda c: c["duo"][0].update(models=[{"sysop_model_id": "qwen3.6-35b-a3b"}] * 2),
            "unknown model": lambda c: c["duo"][0]["models"].__setitem__(1, {"sysop_model_id": "nope"}),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                cat = duo_catalog()
                change(cat)
                with self.assertRaises(render.RenderError):
                    render.duo_spec(cat, "D1", PINS)

    def test_a_duo_model_whose_revision_pin_is_null_refuses_the_render_and_names_the_pin(self):
        pins = json.loads(json.dumps(PINS))
        pins["model_revisions"]["gemma-4-26b-a4b"] = None
        with self.assertRaises(render.RenderError) as ctx:
            render.render_duo(duo_catalog(), "D1", pins)
        self.assertIn("model_revisions.gemma-4-26b-a4b", str(ctx.exception))

    def test_a_measured_duo_member_needs_the_probe_evidence_a_single_model_needs(self):  # mutant: duo_spec skips the probe gate
        cat = measured_catalog()  # qwen3.6-35b-a3b measured, with its complete probe result
        cat["duo"] = duo_catalog()["duo"]
        self.assertEqual(render.duo_spec(cat, "D1", PINS)["backends"][0]["id"], "qwen3.6-35b-a3b")
        cat["probes"] = []
        with self.assertRaisesRegex(render.RenderError, "run id"):
            render.duo_spec(cat, "D1", PINS)

    def test_a_catalog_without_duo_records_refuses_every_duo_and_the_id_is_checked(self):
        cat = json.loads(json.dumps(CATALOG))  # the shipped catalog has no duo record
        with self.assertRaises(render.RenderError):
            render.duo_spec(cat, "D1", PINS)
        for bad in ("../D1", "", "D 1", None):
            with self.subTest(id=bad), self.assertRaises(render.RenderError):
                render.duo_spec(duo_catalog(), bad, PINS)

    def test_the_cli_renders_a_measured_duo_and_refuses_an_unmeasured_one_with_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            pins_path = Path(tmp) / "pins.json"
            pins_path.write_text(json.dumps(PINS), encoding="utf-8")
            for status, code in (("measured", 0), ("unmeasured", 2)):
                cat_path = Path(tmp) / f"catalog-{status}.json"
                cat_path.write_text(json.dumps(duo_catalog(status)), encoding="utf-8")
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stderr(err):
                    got = render.main(["--duo", "D1", "--catalog", str(cat_path), "--pins", str(pins_path)], out=out)
                self.assertEqual(got, code, err.getvalue())
                if code == 0:
                    self.assertIn('"cells"', out.getvalue())
                else:
                    self.assertIn("render: duo D1 is 'unmeasured'", err.getvalue())
                    self.assertEqual(out.getvalue(), "")

    def test_the_cli_takes_a_model_or_a_duo_and_not_both(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            render.main(["--model", MODEL, "--duo", "D1"], out=io.StringIO())


class TunnelInNotebookTest(unittest.TestCase):
    def test_the_tunnel_is_opened_in_a_plain_thread_and_must_be_a_listener(self):
        # Measured live: in a notebook session ngrok.forward returns an un-awaited asyncio Task, not a listener.
        text = (Path(__file__).resolve().parent.parent / "kaggle" / "serve.ipynb.tmpl").read_text(encoding="utf-8")
        opening = text.split("def open_tunnel", 1)[1].split("def close_tunnel", 1)[0]
        self.assertIn("threading.Thread(target=open_it", opening)
        self.assertIn("ngrok did not return an open tunnel", opening)
        self.assertIn("import threading", text)


class LaunchEnvironmentTest(unittest.TestCase):
    def test_the_server_is_launched_with_the_cuda_runtime_on_the_library_path(self):
        # Measured live: libcudart.so.12 was not found in a notebook session's environment.
        text = (Path(__file__).resolve().parent.parent / "kaggle" / "serve.ipynb.tmpl").read_text(encoding="utf-8")
        launch = text.split("def launch", 1)[1].split("def log_tail", 1)[0]
        self.assertIn("/usr/local/cuda/lib64", launch)
        self.assertIn("dist-packages/nvidia/*/lib", launch)


if __name__ == "__main__":
    unittest.main()
