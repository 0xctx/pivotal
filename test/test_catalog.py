import copy
import importlib.util
import json
import pathlib
import sys
import unittest

from engine import route

CATALOG = pathlib.Path(__file__).resolve().parent.parent / "kaggle" / "catalog.json"
PINS = CATALOG.with_name("pins.json")
sys.path.insert(0, str(CATALOG.parent))
import probes  # noqa: E402  the probe result schema and the MEASURED rule

# The seven probe candidates in probe order (.sysop/fable2/B-free-tier-map.md), with the files and byte sizes the
# Hugging Face tree API gave: P0 (the control, the served qwen3.6-35b-a3b file) on 2026-11-30, P1 to P6 on 2026-11-24.
# A test that changes one of these is a change to what gets downloaded.
PROBE_ORDER = [
    ("P0", "qwen3.6-35b-a3b", "unsloth/Qwen3.6-35B-A3B-GGUF/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf", 22134528992, "split"),
    ("P1", "bonsai-2-27b", "prism-ml/Ternary-Bonsai-2-27B-gguf/Ternary-Bonsai-2-27B-Q2_0.gguf", 7626008928, "single"),
    ("P2", "gemma-4-26b-a4b-ud-iq4-xs", "unsloth/gemma-4-26B-A4B-it-GGUF/gemma-4-26B-A4B-it-UD-IQ4_XS.gguf",
     13597177568, "single"),
    ("P3", "mellum-2.1-12b-a2.5b-thinking-q4km",
     "JetBrains/Mellum2.1-12B-A2.5B-Thinking-GGUF/Mellum2.1-12B-A2.5B-Thinking-Q4_K_M.gguf", 8071295264, "single"),
    ("P4", "lfm2.5-24b-a2b-q4-0", "LiquidAI/LFM2.5-24B-A2B-GGUF/LFM2.5-24B-A2B-Q4_0.gguf", 13578190912, "single"),
    ("P5", "laguna-xs-2.1-q4km", "poolside/Laguna-XS-2.1-GGUF/Laguna-XS-2.1-Q4_K_M.gguf", 20274300032, "split"),
    ("P6", "qwen3.8-27b-ud-iq4-xs", "unsloth/Qwen3.8-27B-GGUF/Qwen3.8-27B-UD-IQ4_XS.gguf", 14352911264, "split"),
]

sys.path.insert(0, str(CATALOG.parent.parent))

_spec = importlib.util.spec_from_file_location("kaggle_render_for_catalog_test", CATALOG.with_name("render.py"))
render = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(render)
MEASURED_FIELDS = ("model", "quant", "context", "vram_gb", "tok_s", "time_to_healthy_s", "vendor")


def entries(catalog):
    yield from catalog["single_model_both_t4"]
    for entry in catalog["two_small_models"]:
        yield entry


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads(CATALOG.read_text())

    def test_has_two_to_three_single_model_candidates_and_one_pair(self):
        self.assertIn(len(self.catalog["single_model_both_t4"]), (2, 3))
        self.assertEqual(len(self.catalog["two_small_models"]), 1)

    def test_every_entry_says_whether_it_was_measured(self):
        for entry in entries(self.catalog):
            self.assertIn(entry["status"], ("unmeasured", "partial", "measured"), entry["candidate"])

    def test_unmeasured_entries_hold_no_numbers(self):
        for entry in entries(self.catalog):
            if entry["status"] != "unmeasured":
                continue
            self.assertIsNone(entry["measured_on"], entry["candidate"])
            self.assertIsNone(entry["time_to_healthy_s"], entry["candidate"])
            models = entry.get("models", [entry])
            for model in models:
                for field in ("model", "quant", "context", "vram_gb", "tok_s"):
                    self.assertIsNone(model[field], f"{entry['candidate']}.{field}")

    def test_partial_entries_are_timed_and_never_pass_off_a_sysop_speed_as_a_probe_speed(self):
        for entry in entries(self.catalog):
            if entry["status"] != "partial":
                continue
            self.assertIsNotNone(entry["measured_on"], entry["candidate"])
            self.assertIsNotNone(entry["time_to_healthy_s"], entry["candidate"])
            self.assertIsNone(entry["tok_s"], entry["candidate"])
            self.assertGreater(entry["tok_s_sysop"], 0, entry["candidate"])
            self.assertIn("not by spikes/kaggle_probe.py", entry["tok_s_source"], entry["candidate"])

    def test_second_session_answer_is_dated_or_unmeasured(self):
        second = self.catalog["second_session"]
        self.assertIn(second["status"], ("unmeasured", "measured"))
        if second["status"] == "measured":
            self.assertTrue(second["measured_on"] and second["answer"])

    def test_measured_entries_carry_every_field(self):
        for entry in entries(self.catalog):
            if entry["status"] != "measured":
                continue
            self.assertIsNotNone(entry["measured_on"], entry["candidate"])
            self.assertIsNotNone(entry["time_to_healthy_s"], entry["candidate"])
            for model in entry.get("models", [entry]):
                for field in MEASURED_FIELDS:
                    if field in model:
                        self.assertIsNotNone(model[field], f"{entry['candidate']}.{field}")
                self.assertGreater(model["tok_s"], 0, entry["candidate"])

    def test_every_rendered_candidate_carries_the_serve_configuration_it_was_measured_with(self):
        for entry in self.catalog["single_model_both_t4"]:
            if entry["status"] == "unmeasured":
                continue
            serve = entry["serve"]
            self.assertEqual(set(serve), {"slots", "ctx", "flags", "source"}, entry["candidate"])
            self.assertIsInstance(serve["slots"], int, entry["candidate"])
            self.assertIsInstance(serve["ctx"], int, entry["candidate"])
            self.assertTrue(serve["flags"] and all(isinstance(f, str) for f in serve["flags"]), entry["candidate"])
            self.assertIn("models.json", serve["source"], entry["candidate"])  # where the flags come from
            for flag in ("-ngl", "--split-mode", "--flash-attn", "-ctk", "-ctv"):
                self.assertIn(flag, serve["flags"], entry["candidate"])

    def test_every_served_context_is_one_an_agent_can_work_in(self):
        # pi's own system prompt is about 1600 tokens, and 4096 per slot refused the first live agent request (2026-11-11).
        for entry in self.catalog["single_model_both_t4"]:
            if entry["status"] == "unmeasured":
                continue
            self.assertGreaterEqual(entry["serve"]["ctx"], 16384, entry["candidate"])

    def test_the_35b_serves_the_agent_config_sysop_ran_and_each_served_config_says_what_is_unmeasured(self):
        for entry in self.catalog["single_model_both_t4"]:
            if entry["status"] == "unmeasured":
                continue
            source = entry["serve"]["source"]
            # time to healthy was taken with sysop's 2 x 32768 config (SERVE_SLOTS 2, SERVE_CTX 32768), for all three models
            self.assertIn("SERVE_CTX 32768", source, entry["candidate"])
            # tok/s was taken with the 8 x 4096 batch config, and that is named, not hidden
            self.assertIn("8 slots of 4096", source, entry["candidate"])
            self.assertIn("UNMEASURED", source, entry["candidate"])  # the served config has no speed in this repo
            if entry["sysop_model_id"] != "qwen3.6-35b-a3b":
                self.assertIn("no run of its own", source, entry["candidate"])  # 2 x 16384 is a pick, not a measurement
        qwen = next(e for e in self.catalog["single_model_both_t4"] if e["sysop_model_id"] == "qwen3.6-35b-a3b")
        self.assertEqual((qwen["serve"]["slots"], qwen["serve"]["ctx"]), (2, 32768))

    def test_the_pins_file_names_every_pin_and_a_model_revision_per_candidate(self):
        pins = json.loads(PINS.read_text())
        self.assertEqual(set(pins), {"schema", "note", "fetched", "confirmed_by_live_run", "ngrok", "huggingface_hub",
                                     "llama_cpp", "model_revisions"})
        self.assertEqual(set(pins["llama_cpp"]), {"tag", "commit", "sha256"})
        ids = {e["sysop_model_id"] for e in self.catalog["single_model_both_t4"]}
        ids |= {c["model_id"] for c in self.catalog["probe_candidates"]}  # the probe candidates' slots too
        self.assertEqual(set(pins["model_revisions"]), ids)

    def test_the_shipped_pins_say_plainly_they_are_current_on_a_date_and_not_confirmed_live(self):
        pins = json.loads(PINS.read_text())
        self.assertEqual(pins["fetched"], "2026-11-01")
        self.assertIs(pins["confirmed_by_live_run"], False)
        for words in ("CURRENT AS OF 2026-11-01", "NOT YET CONFIRMED BY A LIVE NOTEBOOK RUN", "models-up"):
            self.assertIn(words, pins["note"])

    def test_tok_s_cites_the_reference_models_json_and_its_dates_not_the_session_that_timed_the_start(self):
        for entry in self.catalog["single_model_both_t4"]:
            if entry["status"] == "unmeasured":
                continue
            who = entry["candidate"]
            self.assertEqual(entry["tok_s_measured_on"], "2026-10-06", who)  # sysop's models.json source line says so
            self.assertIn("models.json", entry["tok_s_source"], who)
            self.assertIn("2026-10-06", entry["tok_s_source"], who)
            self.assertNotIn("measured by sysop serve", entry["tok_s_source"], who)
            self.assertNotIn(f"measured by sysop serve (sysop.py serve up/list) on {entry['measured_on']}", entry["tok_s_source"], who)
            self.assertEqual(entry["measured_on"], "2026-11-01", who)  # time to healthy only
            self.assertIn(entry["measured_on"], entry["time_to_healthy_source"], who)

    def test_the_docs_date_the_tok_s_figures_to_models_json_and_keep_the_live_checks(self):
        text = (CATALOG.parent.parent / "docs" / "engines.md").read_text()
        self.assertIn("**tok/s was not measured on 2026-11-01.**", text)
        self.assertIn("2026-10-06", text)
        self.assertNotIn("tok/s is sysop's own recorded figure from `serve list`", text)
        self.assertIn("each of those five routes must return 401", text)

    def test_the_docs_say_which_config_each_timing_was_taken_with(self):
        # The two sentences of docs/engines.md that name the config behind each figure. The catalog's source lines say the
        # same; this pins the reader's document, which a revert to the old 8 x 4096 wording would otherwise leave unchecked.
        text = (CATALOG.parent.parent / "docs" / "engines.md").read_text()
        self.assertIn("The time to healthy figures were taken with sysop's 2 slots of 32768 config (`SERVE_SLOTS` 2, `SERVE_CTX` 32768), "
                      "for all three models.", text)
        self.assertIn("The tok/s figures were taken with sysop's 8 slots of 4096 throughput benchmark config, which refused any request "
                      "over 4096 tokens", text)

    def test_the_changelog_does_not_describe_two_slots_or_a_catalog_without_serve_settings(self):
        text = (CATALOG.parent.parent / "CHANGELOG.md").read_text()
        self.assertNotIn("--parallel 2", text)
        self.assertNotIn("never in the catalog", text)
        self.assertNotIn("slots (2)", text)

    def test_open_candidate_ids_are_unmeasured_and_the_router_parses_them_to_their_vendor(self):
        # Ids only: nothing is measured, every number is null, and each id is a pi:kaggle/<id> spec the router gives the
        # vendor the catalog names. Mutant: drop a prefix from route.MODEL_VENDOR_PREFIXES, that id's vendor goes None: red.
        # Mutant: a row's vendor is changed to one the router does not give its id: red.
        rows = {row["sysop_model_id"]: row for row in self.catalog["open_candidates"]}
        self.assertEqual(set(rows), {"mellum-2.1-12b-a2.5b-thinking", "lfm2.5-24b-a2b", "laguna-xs-2.1", "bonsai-2-27b"})
        for model, row in rows.items():
            with self.subTest(model=model):
                self.assertEqual(row["status"], "unmeasured")
                for field in ("model", "quant", "context", "vram_gb", "tok_s", "time_to_healthy_s", "measured_on"):
                    self.assertIsNone(row[field], field)
                # The id is catalog data, joined to the prefix at run time: no placeholder spec is written in this file.
                self.assertEqual(route.parse_entry("pi:kaggle/" + model).vendor, row["vendor"])

    def test_an_open_candidate_is_not_one_of_the_single_model_candidates(self):
        # test_presets reads only single_model_both_t4 as the Kaggle ids a shipped preset may name, so an open id is refused there.
        measured = {c["sysop_model_id"] for c in self.catalog["single_model_both_t4"]}
        for row in self.catalog["open_candidates"]:
            self.assertNotIn(row["sysop_model_id"], measured)



class ExperimentalListTest(unittest.TestCase):
    """The catalog's experimental list: the six unmeasured probe candidates, each with the probe's flags, in no served list."""

    def setUp(self):
        self.catalog = json.loads(CATALOG.read_text())

    def test_the_experimental_list_is_P1_to_P6_each_unmeasured_and_split_with_no_run_id(self):  # mutant: a measured or moved row is red
        rows = self.catalog["experimental"]
        probes = {p["candidate"]: p for p in self.catalog["probe_candidates"]}
        self.assertEqual([row["candidate"] for row in rows], ["P1", "P2", "P3", "P4", "P5", "P6"])
        for row in rows:
            with self.subTest(candidate=row["candidate"]):
                probe = probes[row["candidate"]]
                self.assertEqual(row["sysop_model_id"], probe["model_id"])
                self.assertEqual((row["status"], row["shape"], probe["status"]), ("unmeasured", "split", "unmeasured"))
                self.assertIsNone(probe["kaggle_run_id"])
                self.assertNotIn("kaggle_run_id", row)
                self.assertNotIn("measured_on", row)

    def test_no_experimental_model_is_on_a_served_list_or_in_a_duo(self):  # mutant: an experimental id added to a served list is red
        served = {c["sysop_model_id"] for key in ("single_model_both_t4", "single_model_one_t4") for c in self.catalog[key]}
        served |= {m["sysop_model_id"] for d in self.catalog["two_small_models"] for m in d["models"]}
        for row in self.catalog["experimental"]:
            self.assertNotIn(row["sysop_model_id"], served)

    def test_every_experimental_entry_serves_the_probe_flags_the_served_candidate_uses(self):  # mutant: flags drift from the probe's
        served_flags = self.catalog["single_model_both_t4"][0]["serve"]["flags"]
        for row in self.catalog["experimental"]:
            with self.subTest(candidate=row["candidate"]):
                self.assertEqual(row["serve"]["flags"], served_flags)
                self.assertGreaterEqual(row["serve"]["ctx"], render.MIN_AGENT_CTX)


class ProbeCandidateTest(unittest.TestCase):
    """The probe candidates, the probes list and the MEASURED rule as the shipped catalog holds them."""

    def setUp(self):
        self.catalog = json.loads(CATALOG.read_text())
        self.pins = json.loads(PINS.read_text())

    def test_the_probe_candidates_are_the_seven_in_probe_order_with_their_files_and_sizes(self):  # mutant: one dropped, reordered or resized
        got = [(c["candidate"], c["model_id"], c["model"], c["bytes"], c["shape"]) for c in self.catalog["probe_candidates"]]
        self.assertEqual(got, PROBE_ORDER)

    def test_the_control_P0_is_first_unmeasured_and_no_render_takes_it(self):  # mutant: P0 moved out of first, or made measured, is red
        first = self.catalog["probe_candidates"][0]
        self.assertEqual((first["candidate"], first["order"], first["status"], first["kaggle_run_id"]), ("P0", 0, "unmeasured", None))
        self.assertEqual(first["model_id"], "qwen3.6-35b-a3b")  # the control is the served default's model, not a new one
        # render.py refuses an unmeasured candidate: the control, given a served entry's shape, is still refused
        served_shape = dict(self.catalog["single_model_both_t4"][0], status="unmeasured")
        with self.assertRaises(render.RenderError) as refused:
            render.spec_for(served_shape, self.pins)
        self.assertIn("unmeasured", str(refused.exception))
        # the probe candidates are in no served list: pick() resolves the served entry A, never P0
        self.assertEqual(render.pick(self.catalog, "qwen3.6-35b-a3b")["candidate"], "A")

    def test_each_probe_candidate_names_its_quant_licence_vendor_and_the_revision_it_saw(self):  # mutant: a field is dropped
        for entry in self.catalog["probe_candidates"]:
            for field in ("quant", "licence", "vendor", "vendor_source", "revision_seen", "status", "kaggle_run_id"):
                self.assertIn(field, entry, entry["candidate"])
            self.assertRegex(entry["revision_seen"]["sha"], r"^[0-9a-f]{40}$", entry["candidate"])

    def test_a_probe_candidate_is_unmeasured_until_a_complete_result_with_a_run_id_exists(self):  # mutant: the status is set without a result
        self.assertEqual(self.catalog["probes"], [])
        for entry in self.catalog["probe_candidates"]:
            self.assertEqual(entry["status"], "unmeasured", entry["candidate"])
            self.assertIsNone(entry["kaggle_run_id"], entry["candidate"])
        self.assertEqual(probes.check_catalog(self.catalog, self.pins), [])

    def test_the_catalog_refuses_measured_without_a_run_id_even_with_a_complete_result(self):  # mutant: check_catalog skips the rule
        cat = json.loads(CATALOG.read_text())
        probes.probe_candidate(cat, "P1").update(status="measured", kaggle_run_id=None)
        cat["probes"] = [dict(probe_result_for("P1", "123456"))]
        problems = probes.check_catalog(cat, self.pins)
        self.assertTrue(problems)
        self.assertIn("run id", " ".join(problems))
        cat = json.loads(CATALOG.read_text())
        cat["single_model_both_t4"][0].update(status="measured", kaggle_run_id=None)
        self.assertTrue(probes.check_catalog(cat, self.pins))

    def test_a_measured_probe_candidate_needs_a_matching_complete_result_on_the_pinned_llama_cpp(self):  # mutant: the run id is not matched
        cat = json.loads(CATALOG.read_text())
        probes.probe_candidate(cat, "P1").update(status="measured", kaggle_run_id="123456")
        cat["probes"] = [probe_result_for("P1", "123456")]
        self.assertEqual(probes.check_catalog(cat, self.pins), [])
        cat["probes"] = [probe_result_for("P1", "999999")]
        self.assertTrue(probes.check_catalog(cat, self.pins))

    def test_one_kaggle_session_cannot_measure_two_candidates(self):  # mutant M4: the run ids are compared only within one entry
        cat = json.loads(CATALOG.read_text())
        probes.probe_candidate(cat, "P1").update(status="measured", kaggle_run_id="123456")
        probes.probe_candidate(cat, "P2").update(status="measured", kaggle_run_id="123456")
        cat["probes"] = [probe_result_for("P1", "123456"), probe_result_for("P2", "123456")]
        problems = probes.check_catalog(cat, self.pins)
        self.assertTrue(problems)
        self.assertIn("one candidate per session", " ".join(problems))
        probes.probe_candidate(cat, "P2").update(kaggle_run_id="123457")
        cat["probes"][1] = probe_result_for("P2", "123457")
        self.assertEqual(probes.check_catalog(cat, self.pins), [])  # two sessions, two candidates: no problem

    def test_every_probe_candidate_is_pinned_at_the_commit_its_probe_saw_and_no_live_run_has_confirmed_it(self):  # mutant: a slot is missing, null or not the probe's commit
        self.assertIs(self.pins["confirmed_by_live_run"], False)
        self.assertIn("revision_seen", self.pins["note"])  # the note says these are the probe-seen commits
        for entry in self.catalog["probe_candidates"]:
            self.assertIn(entry["model_id"], self.pins["model_revisions"], entry["candidate"])
            self.assertRegex(self.pins["model_revisions"][entry["model_id"]], r"^[0-9a-f]{40}$", entry["candidate"])
            self.assertEqual(self.pins["model_revisions"][entry["model_id"]], entry["revision_seen"]["sha"], entry["candidate"])

    def test_the_probe_llama_cpp_pin_is_an_explicit_release_at_least_b11556(self):  # mutant: the tag is a name, not a build
        pin = probes.pinned_llama(self.pins)
        self.assertGreaterEqual(pin["build"], 11556)  # the Ternary-Bonsai Q2_0 card's minimum (stock llama.cpp >= b11556)
        self.assertEqual(pin["tag"], f"b{pin['build']}")


def probe_result_for(candidate, run_id):
    """A complete probe result that validates, for a candidate and run id: the shape the probe writes."""
    return {
        "schema": 1, "status": "complete", "candidate": candidate, "model_id": "fake-probe-model",
        "model": "owner/repo/Fake-Probe-Q2_0.gguf", "quant": "Q2_0", "shape": "single", "gpus": 1,
        "llama_cpp": {"build": 11960, "commit": "8642541b255bfb5dc39cd351a178be09013a55d6"}, "kaggle_run_id": run_id,
        "finished_on": "2026-11-24", "time_to_healthy_s": 95.2, "largest_ctx_started": 32768,
        "ctx_attempts": [{"ctx": 32768, "started": True}], "vram_gb_per_gpu": [13.4],
        "tok_s": {"1": 30.5, "2": 41.0, "4": 52.3}, "prompt_tok_s": {"8192": 610.2, "32768": 402.9},
        "prompt_tokens": {"8192": 7936, "32768": 32512}, "tool_call": {"valid": True, "reason": ""},
        "verdict_format": {"valid": True, "reason": ""}, "build_test": {"valid": True, "reason": "", "seconds": 4.2},
    }


def duo_model(role, vendor, base=None, model_id=None):
    """One model of a duo, unmeasured: every number null, the lineage named."""
    return {"role": role, "sysop_model_id": model_id, "model": None, "quant": None, "context": None, "vram_gb": None,
            "tok_s": None, "vendor": vendor, "base_vendor": base}


def duo_entry(first, second, candidate="D"):
    return {"candidate": candidate, "shape": "duo", "family": "test duo", "status": "unmeasured", "vendor": None,
            "vendor_source": None, "models": [first, second], "time_to_healthy_s": None, "measured_on": None, "notes": "test"}


class ShapeSchemaTest(unittest.TestCase):
    """The catalog's one schema for three shapes (kaggle/render.py SHAPES): split, single, duo. Nothing here makes a candidate
    MEASURED, and every fixture is a copy of the real catalog or an unmeasured duo."""

    def setUp(self):
        self.catalog = json.loads(CATALOG.read_text())

    def test_the_three_shapes_validate(self):
        # mutant M4: shape_problems refuses every duo ("a duo is not a shape yet") -> the valid duo below is refused, red
        self.assertEqual(render.shape_problems(self.catalog), [])
        single = copy.deepcopy(self.catalog["single_model_both_t4"][0])
        single.update(candidate="T", shape="single", sysop_model_id="single-test")
        catalog = copy.deepcopy(self.catalog)
        catalog["single_model_one_t4"].append(single)
        self.assertEqual(render.shape_problems(catalog), [])
        catalog["two_small_models"] = [duo_entry(duo_model("build", "alibaba"), duo_model("review", "google"))]
        self.assertEqual(render.shape_problems(catalog), [])
        self.assertEqual(render.duo_problems(catalog, route.KNOWN_VENDORS), [])

    def test_a_duo_whose_models_share_a_vendor_is_refused_including_a_derivative_of_it(self):
        # mutant M1: duo_problems never compares the two lineages -> both cases below pass unrefused, red.
        # mutant M2: duo_problems ignores base_vendor (lineage = vendor) -> the bonsai-like derivative reads as "prismml",
        #            which is no known vendor, so the same-vendor reason is never given, red.
        same = self._duo_problems(duo_model("build", "alibaba"), duo_model("review", "alibaba"))
        self.assertIn("both models are alibaba", " ".join(same))
        derivative = self._duo_problems(duo_model("build", "alibaba", model_id="qwen-test"),
                                        duo_model("review", "prismml", "alibaba", model_id="bonsai-test"))
        self.assertIn("both models are alibaba", " ".join(derivative))
        # the derivative counts as its base's vendor, not its publisher's: a derivative of another vendor is a different duo
        other = self._duo_problems(duo_model("build", "alibaba"), duo_model("review", "prismml", "google"))
        self.assertEqual(other, [])

    def test_a_duo_model_names_a_known_vendor_or_the_duo_is_refused(self):
        # mutant M5: duo_problems skips the known-vendor check -> an unknown lineage is not refused, red.
        problems = self._duo_problems(duo_model("build", "alibaba"), duo_model("review", "mystery-lab"))
        self.assertTrue(any("not a known vendor" in p for p in problems), problems)

    def test_a_candidate_listed_under_another_shape_is_refused(self):
        # mutant M6: shape_problems ignores an entry's "shape" field -> the mislisted candidate is not named, red.
        catalog = copy.deepcopy(self.catalog)
        catalog["single_model_both_t4"][0]["shape"] = "single"
        problems = render.shape_problems(catalog)
        self.assertTrue(any("is listed under single_model_both_t4, which is split" in p for p in problems), problems)

    def test_the_current_qwen_entry_stays_a_valid_split_candidate_and_stays_unmeasured_by_this_schema(self):
        # mutant M8: pick refuses the split shape too ("serving is off") -> the Qwen entry no longer resolves, red.
        entry = render.pick(self.catalog, "qwen3.6-35b-a3b")
        self.assertEqual((entry["candidate"], entry["shape"], entry["status"]), ("A", "split", "partial"))

    def test_a_model_id_on_two_candidates_is_refused(self):
        # mutant M10: shape_problems skips the duplicate-id check -> two candidates answer to one kaggle.model: red.
        catalog = copy.deepcopy(self.catalog)
        single = copy.deepcopy(catalog["single_model_both_t4"][0])
        single.update(candidate="T", shape="single", sysop_model_id=catalog["single_model_both_t4"][0]["sysop_model_id"])
        catalog["single_model_one_t4"].append(single)
        problems = render.shape_problems(catalog)
        self.assertTrue(any("is on more than one candidate" in p for p in problems), problems)

    def test_a_duo_model_needs_a_role_once_the_duo_is_not_unmeasured(self):
        # mutant M11: shape_problems does not check duo roles -> a partial duo with no role passes the schema: red.
        catalog = copy.deepcopy(self.catalog)
        partial = duo_entry(duo_model(None, "alibaba"), duo_model("review", "google"))
        partial["status"] = "partial"
        catalog["two_small_models"] = [partial]
        problems = render.shape_problems(catalog)
        self.assertTrue(any("needs a role" in p for p in problems), problems)

    def test_a_status_the_schema_does_not_know_is_refused(self):
        # mutant M12: shape_problems does not check status -> an invented status ("approved") passes the schema: red.
        catalog = copy.deepcopy(self.catalog)
        catalog["single_model_both_t4"][0]["status"] = "approved"
        problems = render.shape_problems(catalog)
        self.assertTrue(any("status must be one of" in p for p in problems), problems)

    def _duo_problems(self, first, second):
        catalog = copy.deepcopy(self.catalog)
        catalog["two_small_models"] = [duo_entry(first, second)]
        self.assertEqual(render.shape_problems(catalog), [], "the duo is structurally valid; only its vendors are judged")
        return render.duo_problems(catalog, route.KNOWN_VENDORS)


if __name__ == "__main__":
    unittest.main()
