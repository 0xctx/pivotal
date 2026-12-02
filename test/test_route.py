import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import door_cases
import fakecli
from engine import route as r

ROOT = Path(__file__).resolve().parent.parent
ALL_SECRETS = {name: "set" for names in r.DOOR_SECRETS.values() for name in names}


def entry(spec: str) -> r.Entry:
    return r.parse_entry(spec)


class AgentTest(unittest.TestCase):
    """The four agents without a pin yet (codex, grok, phi, pi-go): their doors, headless templates and measured set.
    A pasted pin in engine/setup/pins.json is the measurement: the measured set is the pinned set (no code change)."""

    PINS = Path(__file__).resolve().parent.parent / "engine" / "setup" / "pins.json"

    def test_phi_and_pi_go_parse_as_entries_with_their_doors(self):
        self.assertEqual(r.parse_entry("phi:openai/gpt-5").worker, "phi")
        self.assertEqual(r.parse_entry("pi-go:openai/gpt-5@high").spec, "pi-go:openai/gpt-5@high")
        with self.assertRaises(ValueError):
            r.parse_entry("pi-go:kaggle/qwen3.6-35b-a3b")  # no Kaggle door for pi-go: its endpoint is not configured here

    def test_every_worker_the_route_knows_has_a_headless_template(self):
        self.assertEqual(set(r.HEADLESS), set(r.WORKER_DOORS))

    def test_codex_runs_the_print_argv_as_on_main_and_it_is_unverified(self):
        self.assertEqual(r.worker_argv(r.parse_entry("codex:openai/gpt-5"), "P"), ["codex", "-p", "--model", "gpt-5", "P"])
        self.assertEqual(r.HEADLESS["codex"], r.HEADLESS["claude"])  # the same shape as main, declared not measured

    def test_the_measured_workers_are_the_pinned_ones(self):
        self.assertEqual(r.measured_workers(self.PINS), frozenset({"claude", "pi", "omp"}))
        self.assertEqual(r.MEASURED_WORKERS, r.measured_workers(self.PINS))

    def test_a_pasted_pin_makes_the_agent_measured_with_no_code_change(self):
        data = json.loads(self.PINS.read_text(encoding="utf-8"))
        data["workers"]["phi"] = {"url": "https://example.invalid/phi.tar.gz", "version": "0.29.9", "bin": "phi",
                                  "platform": "linux-x64", "sha256": "0" * 64, "archive": "tar.gz", "member": "phi"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pins.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertIn("phi", r.measured_workers(path))

    def test_a_null_pin_is_not_measured_and_is_not_a_traceback(self):  # F1: "codex": null is no measurement
        data = json.loads(self.PINS.read_text(encoding="utf-8"))
        data["workers"]["codex"] = None
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pins.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(r.measured_workers(path), frozenset({"claude", "pi", "omp"}))


class ReviewErrorClassifierTest(unittest.TestCase):
    """F4: a review-tier worker must have a provider-error classifier (reviewjob._check_agent_error), or a provider error
    is parsed as the verdict. A measured worker without one is refused by the preset check; a builder is not affected."""

    MEASURED = frozenset({"claude", "pi", "omp", "phi", "pi-go"})

    def preset(self, build, review):
        return {"name": "t", "tiers": {"build": build, "review": review}}

    def test_a_measured_worker_with_no_error_classifier_is_refused_in_review_and_the_reason_is_named(self):
        with mock.patch.object(r, "MEASURED_WORKERS", self.MEASURED):
            with self.assertRaises(ValueError) as caught:
                r.parse_preset(self.preset(["claude:anthropic/sonnet"], ["phi:openai/gpt-5", "claude:anthropic/sonnet"]))
        message = str(caught.exception)
        self.assertIn("phi:openai/gpt-5", message)
        self.assertIn("error classifier", message)
        self.assertIn("_check_agent_error", message)

    def test_pi_go_is_refused_in_review_too(self):
        with mock.patch.object(r, "MEASURED_WORKERS", self.MEASURED):
            with self.assertRaises(ValueError):
                r.parse_preset(self.preset(["claude:anthropic/sonnet"], ["pi-go:openai/gpt-5"]))

    def test_a_measured_worker_with_a_classifier_is_accepted_in_review(self):
        with mock.patch.object(r, "MEASURED_WORKERS", self.MEASURED):
            preset = r.parse_preset(self.preset(["pi:openai/gpt-5"], ["omp:openai/gpt-5", "claude:anthropic/sonnet"]))
        self.assertEqual([e.worker for e in preset.tiers["review"]], ["omp", "claude"])

    def test_a_measured_worker_without_a_classifier_is_accepted_in_the_build_tier(self):
        with mock.patch.object(r, "MEASURED_WORKERS", self.MEASURED):
            preset = r.parse_preset(self.preset(["phi:openai/gpt-5"], ["claude:anthropic/sonnet"]))
        self.assertEqual([e.worker for e in preset.tiers["build"]], ["phi"])

    def test_an_unmeasured_worker_keeps_its_own_refusal_and_is_not_reported_here(self):
        # presetcheck refuses an unmeasured worker as "unmeasured" (test_presets); this check does not change that message.
        with mock.patch.object(r, "MEASURED_WORKERS", frozenset({"claude", "pi", "omp"})):
            preset = r.parse_preset(self.preset(["claude:anthropic/sonnet"], ["phi:openai/gpt-5"]))
        self.assertEqual([e.worker for e in preset.tiers["review"]], ["phi"])

    def test_the_classifier_set_is_the_three_workers_reviewjob_reads(self):
        self.assertEqual(r.REVIEW_ERROR_WORKERS, frozenset({"claude", "pi", "omp"}))


class ClaudeJobArgsTest(unittest.TestCase):
    """claude's job flags (route.claude_tier_args): what the build and review tiers add in front of -p. The probe sends
    HEADLESS (no tier); the factory adds the tier's flags for claude only, so pi, omp and the rest keep their argv."""

    TASK = Path("/w/task")

    def test_the_build_tier_gives_claude_the_task_directory_accept_edits_and_three_tools(self):
        self.assertEqual(r.claude_tier_args("build", self.TASK), [
            "--add-dir", "/w/task", "--permission-mode", "acceptEdits", "--tools", "Read,Edit,Write,Grep,Glob",
            "--setting-sources", "user", "--strict-mcp-config"])

    def test_the_review_tier_gives_claude_read_tools_only_and_no_task_directory(self):
        self.assertEqual(r.claude_tier_args("review"), [
            "--tools", "Read,Grep,Glob", "--setting-sources", "user", "--strict-mcp-config"])

    def test_the_review_tier_refuses_a_task_directory_because_its_prompt_is_inline(self):
        with self.assertRaises(ValueError):
            r.claude_tier_args("review", self.TASK)

    def test_the_build_tier_refuses_no_task_directory(self):
        with self.assertRaises(ValueError):
            r.claude_tier_args("build")

    def test_both_tiers_pass_strict_mcp_config_and_never_an_mcp_config(self):
        # --strict-mcp-config with no --mcp-config: the pinned help's way to use no MCP server from any settings file;
        # whether claude loads none is UNMEASURED (docs/engines.md).
        for tier in ("build", "review"):
            task = self.TASK if tier == "build" else None
            with self.subTest(tier=tier):
                args = r.claude_tier_args(tier, task)
                self.assertIn("--strict-mcp-config", args)
                self.assertNotIn("--mcp-config", args)

    def test_no_tier_has_a_shell_and_the_review_has_no_edit_tool_or_accept_edits(self):
        for tier in ("build", "review"):
            task = self.TASK if tier == "build" else None
            self.assertNotIn("Bash", " ".join(r.claude_tier_args(tier, task)), tier)
            self.assertNotIn("--allowedTools", r.claude_tier_args(tier, task), tier)
        review = " ".join(r.claude_tier_args("review"))
        self.assertNotIn("Edit", review)
        self.assertNotIn("Write", review)
        self.assertNotIn("acceptEdits", review)

    def test_an_unknown_tier_is_refused(self):
        with self.assertRaises(ValueError):
            r.claude_tier_args("ultra", self.TASK)

    def test_a_tier_without_its_task_directory_is_refused_for_every_worker(self):
        for spec in ("claude:anthropic/opus", "pi:openrouter/qwen/qwen3"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                r.worker_argv(r.parse_entry(spec), "P", tier="build")

    def test_the_probe_argv_is_the_declared_call_without_a_tier(self):
        entry = r.parse_entry("claude:anthropic/opus")
        self.assertEqual(r.worker_argv(entry, "ok"), ["claude", "-p", "--model", "opus", "ok"])

    def test_a_claude_tier_puts_the_flags_before_p_and_the_prompt_last(self):
        entry = r.parse_entry("claude:anthropic/opus")
        argv = r.worker_argv(entry, "Read the file /w/task/prompt.md", tier="build", task_dir=self.TASK)
        self.assertEqual(argv, ["claude", *r.claude_tier_args("build", self.TASK), "-p", "--model", "opus",
                                "Read the file /w/task/prompt.md"])
        self.assertEqual(argv[-1], "Read the file /w/task/prompt.md")

    def test_the_other_workers_argv_does_not_change_with_a_tier(self):
        for spec in ("pi:openrouter/qwen/qwen3", "omp:groq/openai/gpt-oss-120b", "codex:openai/gpt-5", "grok:xai/grok-4",
                     "phi:openai/gpt-5", "pi-go:openai/gpt-5"):
            entry = r.parse_entry(spec)
            with self.subTest(spec=spec):
                self.assertEqual(r.worker_argv(entry, "P", tier="build", task_dir=self.TASK), r.worker_argv(entry, "P"))


class ParseTest(unittest.TestCase):
    def test_agy_is_refused_and_is_in_no_engine_table(self):  # mutant: agy restored to WORKER_DOORS, MEASURED_WORKERS or WORKER_VENDOR
        with self.assertRaises(ValueError):
            entry("agy:google/gemini")
        self.assertNotIn("agy", r.WORKER_DOORS)
        self.assertNotIn("agy", r.MEASURED_WORKERS)
        self.assertNotIn("agy", r.WORKER_VENDOR)

    def test_parses_worker_door_model_and_effort(self):
        e = entry("pi:kaggle/qwen3.6-35b-a3b@high")
        self.assertEqual((e.worker, e.door, e.model, e.effort), ("pi", "kaggle", "qwen3.6-35b-a3b", "high"))
        self.assertEqual(e.spec, "pi:kaggle/qwen3.6-35b-a3b@high")
        self.assertEqual(e.vendor, "alibaba")

    def test_rejects_malformed_and_unknown_entries(self):
        for bad in ["pi:kaggle/", "pi kaggle/x", "nope:kaggle/x", "pi:nowhere/x", "claude:openai/gpt-x"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                r.parse_entry(bad)

    def test_vendor_comes_from_worker_or_model_id(self):
        self.assertEqual(entry("claude:anthropic/sonnet").vendor, "anthropic")
        self.assertEqual(entry("pi:openrouter/anthropic/claude-x").vendor, "anthropic")
        self.assertEqual(entry("pi:groq/openai/gpt-oss-120b").vendor, "openai")
        self.assertEqual(entry("pi:google/gemini-3.8-flash").vendor, "google")
        self.assertIsNone(entry("pi:openrouter/mystery").vendor)

    def test_omp_takes_its_vendor_from_the_model_id_like_pi(self):
        self.assertEqual(entry("omp:kaggle/qwen3.6-35b-a3b@high").vendor, "alibaba")
        self.assertEqual(entry("omp:openrouter/anthropic/claude-x").vendor, "anthropic")
        self.assertEqual(entry("omp:groq/openai/gpt-oss-120b").vendor, "openai")
        self.assertEqual(entry("omp:google/gemini-3.8-flash").vendor, "google")
        self.assertIsNone(entry("omp:openrouter/mystery").vendor)

    def test_open_model_prefixes_map_to_their_vendors(self):
        # The open models the Kaggle probes try. Mutant: drop any one prefix from MODEL_VENDOR_PREFIXES, that row goes red.
        # Concrete specs, not a template: a repo scan reads this file, and a placeholder spec here is refused.
        for spec, vendor in (
            ("pi:kaggle/mellum-2.1-12b-a2.5b-thinking", "jetbrains"),
            ("pi:kaggle/lfm2.5-24b-a2b", "liquid"),
            ("pi:kaggle/laguna-xs-2.1", "poolside"),
            ("pi:kaggle/gemma-4-26b-a4b", "google"),
            ("pi:kaggle/bonsai-2-27b", "alibaba"),
        ):
            with self.subTest(spec=spec):
                self.assertEqual(entry(spec).vendor, vendor)

    def test_an_unknown_model_has_no_vendor_and_fails_the_cross_vendor_check(self):
        # Mutant: _vendor answers a placeholder vendor instead of None. Then the builder has a vendor, the reviewer differs
        # from it, and no problem is reported: the assertions below go red.
        self.assertIsNone(entry("pi:kaggle/zephyr-7b").vendor)
        unknown = r.parse_preset(
            {"name": "unknown", "tiers": {"build": ["pi:kaggle/zephyr-7b"], "review": ["pi:kaggle/gemma-4-26b-a4b"]}}
        )
        self.assertEqual(
            r.cross_vendor_problems(unknown),
            ["pi:kaggle/zephyr-7b: vendor unknown, so no reviewer can be shown to differ"],
        )


class ChainTest(unittest.TestCase):
    def test_same_model_through_another_door_comes_before_a_different_model(self):
        ordered = r.chain([entry("pi:kaggle/A"), entry("pi:google/B"), entry("pi:openrouter/A")])
        self.assertEqual([e.spec for e in ordered], ["pi:kaggle/A", "pi:openrouter/A", "pi:google/B"])


class RouteTest(unittest.TestCase):
    def test_first_runnable_entry_wins_with_no_fallback(self):
        chain = r.chain([entry("pi:kaggle/A"), entry("pi:openrouter/A")])
        result = r.route(chain, r.make_probe(ALL_SECRETS))
        self.assertEqual((result.status, result.entry.spec, result.fell_back), ("ok", "pi:kaggle/A", ()))

    def test_door_fallback_tries_the_same_model_through_another_door_and_says_so(self):
        chain = r.chain([entry("pi:kaggle/A"), entry("pi:google/B"), entry("pi:openrouter/A")])
        probe = r.make_probe(ALL_SECRETS, down=frozenset({"pi:kaggle/A"}))
        result = r.route(chain, probe)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.entry.spec, "pi:openrouter/A")
        self.assertEqual(
            [f.text for f in result.fell_back],
            ["fell_back: pi:kaggle/A → pi:openrouter/A (endpoint down)"],
        )

    def test_every_skipped_entry_is_listed_in_order(self):
        env = {k: v for k, v in ALL_SECRETS.items() if k != "PIVOTAL_KAGGLE_KEY"}
        chain = [entry("pi:kaggle/A"), entry("pi:openrouter/B"), entry("pi:google/C")]
        probe = r.make_probe(env, limited=frozenset({"pi:openrouter/B"}))
        result = r.route(chain, probe)
        self.assertEqual(result.entry.spec, "pi:google/C")
        self.assertEqual(
            [f.text for f in result.fell_back],
            [
                "fell_back: pi:kaggle/A → pi:openrouter/B (missing secret)",
                "fell_back: pi:openrouter/B → pi:google/C (rate-limited)",
            ],
        )

    def test_no_runnable_entry_is_no_route_never_empty(self):
        chain = [entry("pi:kaggle/A"), entry("pi:google/B")]
        result = r.route(chain, r.make_probe({}))
        self.assertEqual(result.status, "no_route")
        self.assertIsNone(result.entry)
        self.assertEqual(result.fell_back[-1].target, "no_route")

    def test_first_build_entry_without_its_secret_is_red_not_a_silent_fallback(self):
        env = {k: v for k, v in ALL_SECRETS.items() if k != "PIVOTAL_KAGGLE_KEY"}
        chain = [entry("pi:kaggle/A"), entry("pi:google/B")]
        strict = r.route(chain, r.make_probe(env), strict_first=True)
        self.assertEqual(strict.status, "red")
        self.assertIn("PIVOTAL_KAGGLE_KEY", strict.reason)
        lenient = r.route(chain, r.make_probe(env), strict_first=False)
        self.assertEqual(lenient.status, "ok")
        self.assertEqual(lenient.entry.spec, "pi:google/B")

    def test_secret_is_checked_by_name_and_value(self):
        probe = r.make_probe({"GEMINI_API_KEY": ""})
        self.assertEqual(probe(entry("pi:google/B")), "missing secret")
        self.assertIsNone(r.make_probe({"GEMINI_API_KEY": "x"})(entry("pi:google/B")))


class QuotaRouteTest(unittest.TestCase):
    """A refused Kaggle push (models-up's `quota`) skips the kaggle entries for the run, as a reason of
    its own, and never the entries of another door."""

    def test_quota_is_a_skip_reason_of_the_router(self):
        self.assertIn("quota", r.SKIP_REASONS)

    def test_quota_skips_only_kaggle_entries_and_says_quota(self):
        probe = r.make_probe(ALL_SECRETS, quota=True)
        self.assertEqual(probe(entry("pi:kaggle/A")), "quota")
        self.assertIsNone(probe(entry("pi:openrouter/A")))

    def test_without_quota_nothing_changes(self):
        self.assertIsNone(r.make_probe(ALL_SECRETS)(entry("pi:kaggle/A")))

    def test_a_missing_key_is_still_the_reason_before_quota(self):
        env = {k: v for k, v in ALL_SECRETS.items() if k != "PIVOTAL_KAGGLE_KEY"}
        self.assertEqual(r.make_probe(env, quota=True)(entry("pi:kaggle/A")), "missing secret")

    def test_quota_falls_through_to_free_keys_with_a_visible_line(self):
        chain = r.chain([entry("pi:kaggle/A"), entry("pi:openrouter/A")])
        result = r.route(chain, r.make_probe(ALL_SECRETS, quota=True))
        self.assertEqual((result.status, result.entry.spec), ("ok", "pi:openrouter/A"))
        self.assertEqual([f.text for f in result.fell_back], ["fell_back: pi:kaggle/A → pi:openrouter/A (quota)"])

    def test_quota_on_a_first_build_entry_is_not_red(self):
        chain = [entry("pi:kaggle/A"), entry("pi:openrouter/A")]
        result = r.route(chain, r.make_probe(ALL_SECRETS, quota=True), strict_first=True)
        self.assertEqual(result.status, "ok", "red is for a missing secret only, never for a refused quota")


class OutcomeTest(unittest.TestCase):
    def test_outcome_line_names_the_result(self):
        ok = r.route([entry("pi:openrouter/A")], r.make_probe(ALL_SECRETS))
        self.assertEqual(ok.outcome, "ok: pi:openrouter/A")
        none = r.route([entry("pi:kaggle/A")], r.make_probe({}))
        self.assertEqual(none.outcome, "failed: no_route")
        red = r.route([entry("pi:kaggle/A")], r.make_probe({}), strict_first=True)
        self.assertEqual(red.outcome, "red: first entry pi:kaggle/A has no secret: set PIVOTAL_KAGGLE_KEY")


class ReviewTest(unittest.TestCase):
    PRESET = r.parse_preset(
        {
            "name": "test-mixed",
            "tiers": {
                "build": ["pi:kaggle/qwen3.6-35b-a3b@high"],
                "review": [
                    "pi:groq/openai/gpt-oss-120b",
                    "pi:openrouter/qwen/qwen-coder",
                    "pi:google/gemini-3.8-flash",
                ],
            },
        }
    )

    def test_review_excludes_the_builders_vendor(self):
        builder = self.PRESET.tiers["build"][0]
        specs = [e.spec for e in r.review_chain(self.PRESET, builder)]
        self.assertEqual(specs, ["pi:groq/openai/gpt-oss-120b", "pi:google/gemini-3.8-flash"])
        self.assertTrue(all(e.vendor != "alibaba" for e in r.review_chain(self.PRESET, builder)))

    def test_unknown_builder_vendor_gets_no_reviewer(self):
        self.assertEqual(r.review_chain(self.PRESET, entry("pi:openrouter/mystery")), [])

    def test_review_excludes_the_builder_vendor_across_workers_and_doors(self):
        preset = r.parse_preset(
            {
                "name": "cross-worker",
                "tiers": {
                    "build": ["claude:anthropic/sonnet"],
                    "review": ["pi:openrouter/anthropic/claude-x", "omp:openrouter/anthropic/claude-y"],
                },
            }
        )
        self.assertEqual(r.review_chain(preset, preset.tiers["build"][0]), [])
        self.assertEqual(
            r.cross_vendor_problems(preset),
            ["no review entry outside anthropic for claude:anthropic/sonnet"],
        )

    def test_omp_builder_is_excluded_from_its_own_vendor_in_review(self):
        preset = r.parse_preset(
            {
                "name": "omp-mixed",
                "tiers": {
                    "build": ["omp:openrouter/anthropic/claude-x"],
                    "review": ["omp:openrouter/anthropic/claude-y", "pi:groq/openai/gpt-oss-120b"],
                },
            }
        )
        specs = [e.spec for e in r.review_chain(preset, preset.tiers["build"][0])]
        self.assertEqual(specs, ["pi:groq/openai/gpt-oss-120b"])
        self.assertEqual(r.cross_vendor_problems(preset), [])

    def test_cross_vendor_check_passes_when_each_build_entry_has_another_vendor(self):
        self.assertEqual(r.cross_vendor_problems(self.PRESET), [])

    def test_cross_vendor_check_fails_when_reviewers_share_the_builders_vendor(self):
        same = r.parse_preset(
            {
                "name": "same-vendor",
                "tiers": {"build": ["pi:kaggle/qwen3.6-35b-a3b"], "review": ["pi:openrouter/qwen/qwen-coder"]},
            }
        )
        problems = r.cross_vendor_problems(same)
        self.assertEqual(len(problems), 1)
        self.assertIn("outside alibaba", problems[0])

    def test_a_derivative_takes_its_base_models_vendor_so_it_cannot_review_the_base(self):
        # A fine-tune, merge or quantised derivative takes its base model's vendor. Bonsai is a ternary build of Qwen 3.8,
        # so it is alibaba: it cannot review Qwen's work, and a gemma (google) reviewer still can.
        # Mutant: bonsai as its own vendor (MODEL_VENDOR_PREFIXES ("bonsai", "bonsai")). The vendor and the first problem go red.
        self.assertEqual(entry("pi:kaggle/bonsai-2-27b").vendor, "alibaba")
        same_base = r.parse_preset(
            {"name": "bonsai-vs-qwen", "tiers": {"build": ["pi:kaggle/bonsai-2-27b"], "review": ["pi:kaggle/qwen3.8-27b"]}}
        )
        self.assertEqual(
            r.cross_vendor_problems(same_base),
            ["no review entry outside alibaba for pi:kaggle/bonsai-2-27b"],
        )
        other_base = r.parse_preset(
            {"name": "bonsai-vs-gemma", "tiers": {"build": ["pi:kaggle/bonsai-2-27b"], "review": ["pi:kaggle/gemma-4-26b-a4b"]}}
        )
        self.assertEqual(r.cross_vendor_problems(other_base), [])


class PresetTest(unittest.TestCase):
    def test_unknown_keys_and_tiers_are_rejected(self):
        base = {"name": "p", "tiers": {"build": ["pi:google/B"], "review": ["pi:groq/openai/gpt-oss-120b"]}}
        with self.assertRaises(ValueError):
            r.parse_preset({**base, "surprise": 1})
        with self.assertRaises(ValueError):
            r.parse_preset({**base, "tiers": {**base["tiers"], "deploy": ["pi:google/B"]}})
        with self.assertRaises(ValueError):
            r.parse_preset({"name": "p", "tiers": {"build": ["pi:google/B"]}})

    def test_the_experimental_flag_is_true_or_absent_and_needs_a_kaggle_model(self):  # mutant: 1 or no model is accepted -> red
        base = {"name": "p", "kaggle": {"model": "bonsai-2-27b"},
                "tiers": {"build": ["pi:kaggle/bonsai-2-27b"], "review": ["omp:groq/openai/gpt-oss-120b"]}}
        self.assertTrue(r.parse_preset({**base, "experimental": True}).experimental)
        self.assertFalse(r.parse_preset(base).experimental)
        self.assertFalse(r.parse_preset({**base, "experimental": False}).experimental)
        for bad in ("yes", 1, []):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                r.parse_preset({**base, "experimental": bad})
        no_model = {"name": "p", "tiers": {"build": ["pi:groq/openai/gpt-oss-120b"], "review": ["omp:groq/openai/gpt-oss-120b"]}}
        with self.assertRaises(ValueError):
            r.parse_preset({**no_model, "experimental": True})

    def test_load_preset_reads_a_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.json"
            path.write_text(
                '{"name": "p", "tiers": {"build": ["pi:google/B"], "review": ["pi:groq/openai/gpt-oss-120b"]}}',
                encoding="utf-8",
            )
            self.assertEqual(r.load_preset(path).name, "p")

    def test_a_preset_that_is_not_a_json_object_is_refused(self):
        for bad in ([], "free-kaggle", 3, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                r.parse_preset(bad)


class CliTest(unittest.TestCase):
    PRESET = json.dumps(
        {
            "name": "cli-test",
            "tiers": {
                "build": ["pi:kaggle/A", "pi:openrouter/A"],
                "review": ["pi:groq/openai/gpt-oss-120b", "pi:google/gemini-3.8-flash"],
            },
        }
    )

    def run_cli(self, *args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        # Only PATH and the names the test sets reach the router, so the runner's own keys never leak in.
        return subprocess.run(
            [sys.executable, "-m", "engine.route", *args],
            cwd=ROOT,
            env={"PATH": os.environ.get("PATH", ""), **env},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_first_build_secret_missing_is_red_and_names_the_secret(self):
        proc = self.run_cli(env={"PIVOTAL_PRESET_JSON": self.PRESET, "OPENROUTER_API_KEY": "set"})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            proc.stdout.strip(),
            "red: first entry pi:kaggle/A has no secret: set PIVOTAL_KAGGLE_KEY",
        )

    def test_skipped_review_entry_is_printed_before_the_outcome(self):
        env = {"PIVOTAL_PRESET_JSON": self.PRESET, "GEMINI_API_KEY": "set"}
        proc = self.run_cli("--tier", "review", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            [
                "fell_back: pi:groq/openai/gpt-oss-120b → pi:google/gemini-3.8-flash (missing secret)",
                "ok: pi:google/gemini-3.8-flash",
            ],
        )

    def test_no_runnable_entry_prints_failed_no_route(self):
        proc = self.run_cli("--tier", "review", env={"PIVOTAL_PRESET_JSON": self.PRESET})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            [
                "fell_back: pi:groq/openai/gpt-oss-120b → pi:google/gemini-3.8-flash (missing secret)",
                "fell_back: pi:google/gemini-3.8-flash → no_route (missing secret)",
                "failed: no_route",
            ],
        )

    def test_no_preset_at_all_is_a_failure_not_a_silent_default(self):
        proc = self.run_cli(env={})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("failed: no preset", proc.stdout)

    def test_review_with_a_builder_excludes_the_builders_vendor(self):
        preset = json.dumps(
            {
                "name": "builder-test",
                "tiers": {
                    "build": ["pi:kaggle/qwen3.6-35b-a3b@high"],
                    "review": ["pi:openrouter/qwen/qwen-coder", "pi:google/gemini-3.8-flash"],
                },
            }
        )
        env = {"PIVOTAL_PRESET_JSON": preset, "GEMINI_API_KEY": "set"}
        proc = self.run_cli("--tier", "review", "--builder", "pi:kaggle/qwen3.6-35b-a3b@high", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), ["ok: pi:google/gemini-3.8-flash"])

    def test_builder_only_applies_to_the_review_tier_and_needs_a_known_vendor(self):
        wrong_tier = self.run_cli("--builder", "pi:kaggle/A", env={"PIVOTAL_PRESET_JSON": self.PRESET})
        self.assertEqual(wrong_tier.returncode, 1, wrong_tier.stderr)
        self.assertEqual(wrong_tier.stdout.strip(), "failed: --builder only applies to --tier review")
        unknown = self.run_cli(
            "--tier", "review", "--builder", "pi:openrouter/mystery", env={"PIVOTAL_PRESET_JSON": self.PRESET}
        )
        self.assertEqual(unknown.returncode, 1, unknown.stderr)
        self.assertIn("failed: builder vendor unknown", unknown.stdout)

    def test_check_rejects_a_same_vendor_preset_and_names_the_entry(self):
        same = json.dumps(
            {
                "name": "same-vendor",
                "tiers": {
                    "build": ["pi:kaggle/qwen3.6-35b-a3b@high"],
                    "review": ["pi:openrouter/qwen/qwen-coder"],
                },
            }
        )
        proc = self.run_cli("--check", env={"PIVOTAL_PRESET_JSON": same})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            ["failed: no review entry outside alibaba for pi:kaggle/qwen3.6-35b-a3b@high"],
        )

    def test_check_passes_when_each_build_entry_has_a_cross_vendor_reviewer(self):
        ok = json.dumps(
            {
                "name": "cross-vendor",
                "tiers": {
                    "build": ["pi:kaggle/qwen3.6-35b-a3b@high"],
                    "review": ["pi:openrouter/qwen/qwen-coder", "pi:groq/openai/gpt-oss-120b"],
                },
            }
        )
        proc = self.run_cli("--check", env={"PIVOTAL_PRESET_JSON": ok})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), ["ok: every build entry has a review entry from another vendor"])

    def test_check_reports_every_build_entry_without_a_cross_vendor_reviewer(self):
        two = json.dumps(
            {
                "name": "two-builders",
                "tiers": {
                    "build": ["pi:kaggle/qwen3.6-35b-a3b", "pi:openrouter/mystery"],
                    "review": ["pi:openrouter/qwen/qwen-coder"],
                },
            }
        )
        proc = self.run_cli("--check", env={"PIVOTAL_PRESET_JSON": two})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            proc.stdout.splitlines(),
            [
                "failed: no review entry outside alibaba for pi:kaggle/qwen3.6-35b-a3b",
                "failed: pi:openrouter/mystery: vendor unknown, so no reviewer can be shown to differ",
            ],
        )

    def test_a_429_in_a_test_log_is_classified_as_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "test.log"
            log.write_text("test_api ... FAIL\nAssertionError: got HTTP 429\n", encoding="utf-8")
            proc = self.run_cli("--gate-log", str(log), env={})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "work")

    def test_a_gate_log_that_cannot_be_read_fails(self):
        proc = self.run_cli("--gate-log", "/nonexistent/test.log", env={})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertTrue(proc.stdout.startswith("failed: bad log:"), proc.stdout)


def _stream(*messages: dict) -> bytes:
    """A pi/omp --mode json stream: one message_end per assistant or user message, one JSON object per line."""
    return b"".join(json.dumps({"type": "message_end", "message": m}).encode() + b"\n" for m in messages)


def _assistant(stop: str, error: str | None = None) -> dict:
    message = {"role": "assistant", "content": [{"type": "text", "text": "x"}], "stopReason": stop}
    if error is not None:
        message["errorMessage"] = error
    return message


class StructuredErrorTest(unittest.TestCase):
    """route.structured_error: the provider error of a pi or omp JSON stream (stopReason error, its status code) and of a
    claude result (is_error). One reader for the review tier and the build tier; nothing else is a provider error."""

    def test_a_pi_stream_ending_in_an_error_gives_its_status_code_and_message(self):
        raw = _stream(_assistant("stop"), _assistant("error", "This model is currently experiencing high demand (503)"))
        self.assertEqual(r.structured_error("pi", raw), ("agent_error:503", b"This model is currently experiencing high demand (503)"))

    def test_omp_reads_the_same_stream(self):
        self.assertEqual(r.structured_error("omp", _stream(_assistant("error", "rate limit (429)")))[0], "agent_error:429")

    def test_an_error_without_a_status_code_is_agent_error_with_its_text(self):
        self.assertEqual(r.structured_error("pi", _stream(_assistant("error", "network reset"))), ("agent_error", b"network reset"))

    def test_only_the_last_assistant_message_counts(self):
        raw = _stream(_assistant("error", "503"), _assistant("stop"))
        self.assertEqual(r.structured_error("pi", raw), ("", b""))

    def test_a_user_or_tool_message_is_not_a_provider_error(self):
        raw = _stream({"role": "toolResult", "stopReason": "error", "errorMessage": "503"})
        self.assertEqual(r.structured_error("pi", raw), ("", b""))

    def test_text_that_is_not_a_json_stream_is_no_structured_error(self):
        self.assertEqual(r.structured_error("pi", b"503 high demand\n"), ("", b""))
        self.assertEqual(r.structured_error("pi", _stream(_assistant("error", "503")) + b"not json\n"), ("", b""))

    def test_a_claude_result_is_read_by_its_is_error_flag(self):
        doc = json.dumps({"type": "result", "is_error": True, "result": "API Error: 529"}).encode()
        self.assertEqual(r.structured_error("claude", doc), ("agent_error", b"API Error: 529"))
        self.assertEqual(r.structured_error("claude", json.dumps({"is_error": False, "result": "ok"}).encode()), ("", b""))

    def test_other_workers_have_no_structured_error(self):
        self.assertEqual(r.structured_error("codex", _stream(_assistant("error", "503"))), ("", b""))

    def test_a_line_nested_too_deep_to_parse_reads_as_no_error_for_pi_and_claude(self):
        # json.loads raises RecursionError on this; the old reader's guard read it as no error, and so must this one.
        deep = b"[" * 10000 + b"]" * 10000
        self.assertEqual(r.structured_error("pi", deep + b"\n"), ("", b""))
        self.assertEqual(r.structured_error("omp", _stream(_assistant("error", "503")) + deep + b"\n"), ("", b""))
        self.assertEqual(r.structured_error("claude", deep), ("", b""))


class ClassifyTest(unittest.TestCase):
    def test_a_429_inside_a_test_log_is_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            bins = fakecli.FakeBin(Path(tmp) / "bin")
            bins.add(
                "check",
                stdout="test_api ... FAIL\n",
                stderr="AssertionError: got HTTP 429\n",
                code=1,
            )
            proc = bins.run("check")
        log = proc.stdout + proc.stderr
        self.assertIn("429", log)
        self.assertEqual(r.classify_failure("gate", log), r.WORK)

    def test_agent_text_is_a_skip_only_when_a_known_pattern_matches(self):
        pattern = ((re.compile(r"429"), "rate-limited"),)
        text = "Error: 429 too many requests"
        self.assertEqual(r.classify_failure("agent", text, pattern), "rate-limited")
        self.assertEqual(r.classify_failure("agent", text), r.AGENT_ERROR)

    def test_unknown_source_is_refused(self):
        with self.assertRaises(ValueError):
            r.classify_failure("planner", "anything")

    def test_a_gate_log_is_work_even_when_an_agent_pattern_would_match(self):
        pattern = ((re.compile(r"429"), "rate-limited"),)
        self.assertEqual(r.classify_failure("gate", "HTTP 429", pattern), r.WORK)

    def test_the_documented_limit_texts_are_rate_limits_when_they_start_a_line(self):  # the texts route.py ships
        # Verbatim from code.claude.com/docs/en/errors (the usage-limit and 429 entries). Unmeasured live.
        for text in (
            "You've hit your session limit · resets 3:45pm",
            "You've hit your weekly limit",
            "You've hit your Opus weekly limit · resets Dec 1",
            "You’ve hit your individual usage limit",
            "You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage?from=cc_cli_limit_message",
            "API Error: Request rejected (429) · this may be a temporary capacity issue.",
            "API Error: Server is temporarily limiting requests (not your usage limit)",
        ):
            with self.subTest(text=text):
                self.assertEqual(r.classify_failure("agent", text), "rate-limited")
                self.assertEqual(r.classify_failure("agent", "some output\n" + text + "\n"), "rate-limited")
        self.assertEqual(r.classify_failure("gate", "You've hit your session limit"), r.WORK)

    def test_a_429_a_quote_mid_line_and_overload_are_not_limit_texts(self):  # the unrecognized cases stay work failures
        for text in (
            "Error: 429 too many requests",  # a bare 429 is not a documented text
            "the agent said: You've hit your session limit",  # mid-line: a quotation, not the CLI's failure line
            "API Error: Repeated 529 Overloaded errors",  # overload is not a usage limit
            "Credit balance is too low",  # billing, not a rate limit
            "",
        ):
            with self.subTest(text=text):
                self.assertEqual(r.classify_failure("agent", text), r.AGENT_ERROR)


class LimitLineTest(unittest.TestCase):
    """I1: a limit is a skip only when the agent exited non-zero and its FINAL non-blank line is the limit text. A quotation
    in a reply, a limit line that is not last, and any limit text in a reply that exits 0 are work failures (AGENT_ERROR)."""

    LIMIT = "You've hit your session limit"

    def test_a_limit_quoted_in_a_fenced_block_before_the_work_is_a_work_failure(self):
        text = f"I read it:\n```\n{self.LIMIT}\n```\nthen the work\n"
        self.assertEqual(r.classify_failure("agent", text, exit_ok=False), r.AGENT_ERROR)

    def test_the_same_limit_line_as_the_last_line_with_exit_1_is_rate_limited(self):
        self.assertEqual(r.classify_failure("agent", f"I read it:\n{self.LIMIT}\n", exit_ok=False), "rate-limited")

    def test_the_last_line_with_exit_0_is_not_a_skip(self):
        self.assertEqual(r.classify_failure("agent", f"I read it:\n{self.LIMIT}\n", exit_ok=True), r.AGENT_ERROR)

    def test_blank_lines_after_the_limit_line_do_not_move_it_off_the_last_line(self):
        self.assertEqual(r.classify_failure("agent", f"{self.LIMIT}\n\n  \n", exit_ok=False), "rate-limited")

    def test_a_limit_line_followed_by_other_output_is_a_work_failure(self):
        self.assertEqual(r.classify_failure("agent", f"{self.LIMIT}\nthen more\n", exit_ok=False), r.AGENT_ERROR)

    def test_an_indented_limit_line_as_the_last_line_is_not_the_cli_failure_line(self):
        self.assertEqual(r.classify_failure("agent", f"  {self.LIMIT}\n", exit_ok=False), r.AGENT_ERROR)

    def test_an_empty_log_is_a_work_failure(self):
        self.assertEqual(r.classify_failure("agent", "", exit_ok=False), r.AGENT_ERROR)


class RateLimitRunTest(unittest.TestCase):
    # The CLI's rate-limit text is UNMEASURED (docs/engines.md), so these tests inject a pattern.
    # They prove the mechanism only: the text comes from a fake agent's output, not from a test log.
    PATTERN = ((re.compile(r"429"), "rate-limited"),)

    def test_rate_limit_text_from_the_agent_cli_skips_the_entry_for_the_rest_of_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            bins = fakecli.FakeBin(Path(tmp) / "bin")
            bins.add("agent", stderr="Error: 429 too many requests\n", code=1)
            proc = bins.run("agent")
        reason = r.classify_failure("agent", proc.stdout + proc.stderr, self.PATTERN)
        self.assertEqual(reason, "rate-limited")
        limited = frozenset({"pi:openrouter/A"})
        result = r.route(
            [entry("pi:openrouter/A"), entry("pi:google/B")], r.make_probe(ALL_SECRETS, limited=limited)
        )
        self.assertEqual(result.entry.spec, "pi:google/B")
        self.assertEqual(
            [f.text for f in result.fell_back], ["fell_back: pi:openrouter/A → pi:google/B (rate-limited)"]
        )

class FellBackShapeTest(unittest.TestCase):
    """A fall-through is one structured item ({from, to, reason}) in every result file and verdict: the text line is only
    what a person reads, rendered from the item by `FellBack.text`, the one format every consumer prints."""

    ITEM = {"from": "pi:kaggle/A", "to": "pi:google/B", "reason": "endpoint down"}

    def test_an_item_renders_as_the_one_text_line_and_round_trips_as_a_dict(self):
        fell = r.FellBack.from_dict(self.ITEM)
        self.assertEqual(fell, r.FellBack("pi:kaggle/A", "pi:google/B", "endpoint down"))
        self.assertEqual(fell.as_dict(), self.ITEM)
        self.assertEqual(fell.text, "fell_back: pi:kaggle/A → pi:google/B (endpoint down)")

    def test_a_list_of_items_is_checked_and_returned_as_items(self):
        self.assertEqual(
            r.check_fell_back([self.ITEM, {**self.ITEM, "to": "no_route"}], 32),
            (r.FellBack("pi:kaggle/A", "pi:google/B", "endpoint down"), r.FellBack("pi:kaggle/A", "no_route", "endpoint down")),
        )
        self.assertEqual(r.check_fell_back([], 32), ())

    def test_a_string_line_or_an_unknown_key_or_reason_or_spec_is_refused(self):
        bad = [
            "fell_back: pi:kaggle/A → pi:google/B (endpoint down)",
            {**self.ITEM, "extra": "x"},
            {"from": "pi:kaggle/A", "to": "pi:google/B"},
            {**self.ITEM, "reason": "bored"},
            {**self.ITEM, "from": "none"},
            {**self.ITEM, "to": "pi:google/B" + "\n@everyone"},  # built at run time: no spec-shaped text with a newline in this file
            {**self.ITEM, "from": None},
        ]
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                r.check_fell_back([item], 32)

    def test_the_list_has_a_limit_and_is_a_list(self):
        with self.assertRaises(ValueError):
            r.check_fell_back([self.ITEM] * 33, 32)
        for bad in ("x", {"from": "pi:kaggle/A"}, None):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                r.check_fell_back(bad, 32)


class NotInstalledTest(unittest.TestCase):
    """A worker whose CLI the job cannot run is a skip with the reason `not installed`, checked after the secret and the quota
    and before any endpoint, and it falls through visibly (F5)."""

    def test_not_installed_is_one_of_the_skip_reasons_a_result_may_carry(self):
        self.assertIn("not installed", r.SKIP_REASONS)

    def test_the_probe_says_not_installed_for_an_absent_worker_only(self):
        probe = r.make_probe(ALL_SECRETS, absent=frozenset({"pi"}))
        self.assertEqual(probe(entry("pi:groq/qwen3-32b")), "not installed")
        self.assertIsNone(probe(entry("claude:anthropic/sonnet")))

    def test_the_secret_is_still_checked_first(self):
        probe = r.make_probe({}, absent=frozenset({"pi"}))
        self.assertEqual(probe(entry("pi:groq/qwen3-32b")), "missing secret")

    def test_an_absent_worker_falls_through_to_the_next_entry_and_the_fall_back_names_it(self):
        chain = [entry("pi:groq/qwen3-32b"), entry("claude:anthropic/sonnet")]
        result = r.route(chain, r.make_probe(ALL_SECRETS, absent=frozenset({"pi"})))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.entry.spec, "claude:anthropic/sonnet")
        self.assertEqual([f.as_dict() for f in result.fell_back],
                         [{"from": "pi:groq/qwen3-32b", "to": "claude:anthropic/sonnet", "reason": "not installed"}])
        self.assertEqual(result.fell_back[0].text, "fell_back: pi:groq/qwen3-32b → claude:anthropic/sonnet (not installed)")

    def test_a_result_that_names_not_installed_validates_and_a_made_up_reason_does_not(self):
        ok = [{"from": "pi:groq/qwen3-32b", "to": "claude:anthropic/sonnet", "reason": "not installed"}]
        self.assertEqual(len(r.check_fell_back(ok, 8)), 1)
        with self.assertRaises(ValueError):
            r.check_fell_back([{**ok[0], "reason": "not there"}], 8)


class HostedRunnerReviewTest(unittest.TestCase):
    """The free preset's review on a GitHub-hosted runner: omp is installed (engine/setup/pins.json), agy is not and no
    preset names it, the repo holds no Claude secret, and only PIVOTAL_KAGGLE_KEY and GEMINI_API_KEY are set. The review
    must reach Gemini through omp, the first entry it can run."""

    BUILDER = "pi:kaggle/qwen3.6-35b-a3b"

    def review(self, env):
        # `absent` is built from pins.json "unavailable" directly, not from workers.absent.
        preset = r.load_preset(ROOT / "presets" / "free-kaggle.json")
        unavailable = json.loads((ROOT / "engine" / "setup" / "pins.json").read_text(encoding="utf-8"))["unavailable"]
        chain = r.review_chain(preset, entry(self.BUILDER))
        absent = frozenset(e.worker for e in chain if e.worker in unavailable)
        return chain, r.route(chain, r.make_probe(env, absent=absent))

    def test_with_only_the_two_keys_the_review_routes_to_gemini_through_omp(self):
        env = {"PIVOTAL_KAGGLE_KEY": "set", "GEMINI_API_KEY": "set"}
        chain, result = self.review(env)
        self.assertEqual(result.outcome, "ok: omp:google/gemini-3.6-flash")
        self.assertEqual(result.entry.vendor, "google", "a different vendor from the alibaba builder")
        self.assertEqual([f.as_dict() for f in result.fell_back],
                         [{"from": "omp:groq/openai/gpt-oss-120b", "to": "omp:google/gemini-3.6-flash",
                           "reason": "missing secret"}])

    def test_without_the_gemini_key_no_entry_runs_and_every_skip_is_named(self):
        env = {"PIVOTAL_KAGGLE_KEY": "set"}
        chain, result = self.review(env)
        self.assertEqual(result.status, "no_route")
        self.assertEqual(result.outcome, "failed: no_route")
        self.assertEqual([f.as_dict() for f in result.fell_back], [
            {"from": "omp:groq/openai/gpt-oss-120b", "to": "omp:google/gemini-3.6-flash", "reason": "missing secret"},
            {"from": "omp:google/gemini-3.6-flash", "to": "omp:google/gemini-3-flash-preview", "reason": "missing secret"},
            {"from": "omp:google/gemini-3-flash-preview", "to": "omp:openrouter/google/gemini-3-flash-preview",
             "reason": "missing secret"},
            {"from": "omp:openrouter/google/gemini-3-flash-preview", "to": "no_route", "reason": "missing secret"},
        ])

    def test_no_review_entry_of_the_free_preset_is_agy_or_claude(self):
        preset = r.load_preset(ROOT / "presets" / "free-kaggle.json")
        self.assertEqual({e.worker for e in preset.tiers["review"]}, {"omp"})


class FreeApiRouteTest(unittest.TestCase):
    """The free-api preset (Gemini builds through pi, Groq reviews through omp) with only its two keys: the build tier runs on
    the Gemini key, the review tier needs the Groq key, and a missing key is a visible no_route or red, never a silent pass."""

    BUILDER = "pi:google/gemini-3.6-flash"

    def preset(self):
        return r.load_preset(ROOT / "presets" / "free-api.json")

    def test_the_google_builder_is_reviewed_by_groq_only(self):  # mutant: a google reviewer for free-api -> the review chain is empty
        chain = r.review_chain(self.preset(), entry(self.BUILDER))
        self.assertEqual([e.spec for e in chain], ["omp:groq/openai/gpt-oss-120b"])

    def test_with_only_the_groq_key_the_review_routes_to_groq_and_the_build_is_red(self):  # mutant: no strict_first -> build falls back
        env = {"GROQ_API_KEY": "set"}
        build = r.route(r.chain(self.preset().tiers["build"]), r.make_probe(env), strict_first=True)
        self.assertEqual(build.status, "red")
        self.assertEqual(build.outcome, "red: first entry pi:google/gemini-3.6-flash has no secret: set GEMINI_API_KEY")
        review = r.route(r.review_chain(self.preset(), entry(self.BUILDER)), r.make_probe(env))
        self.assertEqual(review.outcome, "ok: omp:groq/openai/gpt-oss-120b")

    def test_with_only_the_gemini_key_the_build_runs_and_the_review_is_no_route_with_a_visible_reason(self):
        # mutant: a free-api review that also names a Gemini entry would route here instead of failing visibly
        env = {"GEMINI_API_KEY": "set"}
        build = r.route(r.chain(self.preset().tiers["build"]), r.make_probe(env), strict_first=True)
        self.assertEqual(build.outcome, "ok: pi:google/gemini-3.6-flash")
        review = r.route(r.review_chain(self.preset(), entry(self.BUILDER)), r.make_probe(env))
        self.assertEqual(review.outcome, "failed: no_route")
        self.assertEqual([f.as_dict() for f in review.fell_back],
                         [{"from": "omp:groq/openai/gpt-oss-120b", "to": "no_route", "reason": "missing secret"}])


class DoorTableTest(unittest.TestCase):
    """The door and worker tables are engine/doors.json, read as data. The engine refuses a file it cannot read (F5)."""

    SHIPPED = json.loads((Path(__file__).resolve().parent.parent / "engine" / "doors.json").read_text(encoding="utf-8"))

    def write(self, data) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "doors.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def edited(self, change) -> dict:
        return door_cases.edited(self.SHIPPED, change)

    def test_the_tables_are_the_shipped_file(self):  # mutant: a table typed back into route.py, or a door's secrets changed
        self.assertEqual(r.DOOR_SECRETS, {door: tuple(e["secrets"]) for door, e in self.SHIPPED["doors"].items()})
        self.assertEqual(r.WORKER_DOORS, {worker: tuple(names) for worker, names in self.SHIPPED["workers"].items()})

    def test_pi_and_omp_reach_every_door(self):  # mutant: a new door is added to doors.json and pi or omp is not given it
        for worker in ("pi", "omp"):
            with self.subTest(worker=worker):
                self.assertEqual(set(r.WORKER_DOORS[worker]), set(r.DOOR_SECRETS))

    def test_the_loader_reads_the_path_it_is_given(self):  # mutant: the loader ignores its path and reads the shipped file
        self.assertEqual(r.load_doors(self.write(self.SHIPPED)), self.SHIPPED)
        changed = self.edited(lambda d: d["doors"]["xai"].update(secrets=["XAI_ALT"]))
        self.assertEqual(r.load_doors(self.write(changed)), changed)

    def test_the_tables_are_derived_from_the_loaded_file(self):  # mutant: the tables ignore the file's secrets or workers
        loaded = r.load_doors(self.write(self.edited(lambda d: d["doors"]["xai"].update(secrets=["XAI_ALT"]))))
        door_secrets, _ = r.door_tables(loaded)
        self.assertEqual(door_secrets["xai"], ("XAI_ALT",))
        _, worker_doors = r.door_tables(loaded)
        self.assertEqual(worker_doors["claude"], ("anthropic",))

    def test_a_malformed_file_is_refused_with_no_table(self):  # mutant: a bad table is loaded, and a job runs on it
        for label, data in door_cases.malformed(self.SHIPPED).items():
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    r.load_doors(self.write(data))

    def test_a_missing_file_is_refused_not_replaced(self):  # mutant: a missing table becomes a one-door table, and a job runs on it
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                r.load_doors(Path(directory) / "doors.json")


# The five free providers pi supports, each a door with its one secret (UNMEASURED: no run has called one). The secret names
# are pi 1.1.0's env names, read by `pi auth check` with a placeholder (local, no model call); the door names are its provider names.
NEW_DOORS = {
    "cerebras": "CEREBRAS_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "together": "TOGETHER_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}


class NewDoorsTest(unittest.TestCase):
    """The five new doors: pi and omp may use each, no other worker may, a missing secret is refused by name, a door's
    probe takes only its own secret, the family of a model on each door is its vendor, and no shipped preset or line names one."""

    def test_each_new_door_has_its_one_secret_and_pi_and_omp_reach_it(self):  # mutant: a door with another secret, or pi left out
        for door, secret in NEW_DOORS.items():
            with self.subTest(door=door):
                self.assertEqual(r.DOOR_SECRETS[door], (secret,))
                for worker in ("pi", "omp"):
                    self.assertIn(door, r.WORKER_DOORS[worker])
                    self.assertEqual(entry(f"{worker}:{door}/some-model").door, door)

    def test_no_other_worker_may_use_a_new_door(self):  # mutant: a new door added to claude, codex, grok, phi or pi-go
        for worker in ("claude", "codex", "grok", "phi", "pi-go"):
            for door in NEW_DOORS:
                with self.subTest(worker=worker, door=door):
                    with self.assertRaisesRegex(ValueError, "cannot use door"):
                        entry(f"{worker}:{door}/some-model")

    def test_a_missing_secret_is_refused_by_name(self):  # mutant: a new door whose missing key is not a named refusal
        for door, secret in NEW_DOORS.items():
            spec = f"pi:{door}/some-model"
            with self.subTest(door=door):
                self.assertEqual(r.make_probe({})(entry(spec)), "missing secret")
                red = r.route([entry(spec)], r.make_probe({}), strict_first=True)
                self.assertEqual(red.status, "red")
                self.assertEqual(red.outcome, f"red: first entry {spec} has no secret: set {secret}")
                self.assertIsNone(r.make_probe({secret: "set"})(entry(spec)))

    def test_a_new_door_probe_takes_only_its_own_secret(self):  # mutant: a door's probe accepts another door's key
        probe = r.make_probe({"CEREBRAS_API_KEY": "set"})
        self.assertIsNone(probe(entry("pi:cerebras/some-model")))
        for door in NEW_DOORS:
            if door != "cerebras":
                with self.subTest(door=door):
                    self.assertEqual(probe(entry(f"pi:{door}/some-model")), "missing secret")

    def test_a_missing_new_door_key_falls_through_visibly_to_the_next_entry(self):  # mutant: a missing key ends the chain, not the next entry
        chain = [entry("pi:mistral/mistral-large-latest"), entry("pi:cerebras/llama3.1-8b")]
        found = r.route(chain, r.make_probe({"CEREBRAS_API_KEY": "set"}), strict_first=False)
        self.assertEqual(found.outcome, "ok: pi:cerebras/llama3.1-8b")
        self.assertEqual(found.fell_back[0].text,
                         "fell_back: pi:mistral/mistral-large-latest → pi:cerebras/llama3.1-8b (missing secret)")

    def test_models_on_the_new_doors_take_their_family_vendor(self):  # mutant: a family prefix or a publisher head dropped
        for spec, vendor in (
            ("pi:cerebras/llama3.1-8b", "meta"),
            ("pi:cerebras/gpt-oss-120b", "openai"),
            ("pi:cerebras/qwen-3-32b", "alibaba"),
            ("pi:mistral/mistral-large-latest", "mistral"),
            ("pi:mistral/codestral-latest", "mistral"),
            ("pi:mistral/devstral-small", "mistral"),
            ("pi:mistral/magistral-medium", "mistral"),
            ("pi:together/meta-llama/Llama-3.3-70B-Instruct-Turbo", "meta"),
            ("pi:together/deepseek-ai/DeepSeek-V3", "deepseek"),
            ("pi:deepseek/deepseek-chat", "deepseek"),
            ("pi:nvidia/meta/llama-3.1-8b-instruct", "meta"),
            ("omp:nvidia/nvidia/llama-3.1-nemotron-70b-instruct", None),  # nvidia is no known head: no vendor, fail closed
            ("omp:together/mistralai/Mistral-7B-Instruct-v0.3", "mistral"),
        ):
            with self.subTest(spec=spec):
                self.assertEqual(entry(spec).vendor, vendor)
        self.assertIsNone(entry("pi:cerebras/mystery-7b").vendor)  # no family: unknown, so it never reviews or builds

    def test_a_new_door_builder_needs_a_reviewer_from_another_vendor(self):  # mutant: a new-door model counted as its reviewer's vendor
        same = r.parse_preset({"name": "x", "tiers": {"build": ["pi:cerebras/llama3.1-8b"],
                                                      "review": ["omp:together/meta-llama/Llama-3.3-70B-Instruct-Turbo"]}})
        self.assertEqual(r.cross_vendor_problems(same),
                         ["no review entry outside meta for pi:cerebras/llama3.1-8b"])
        other = r.parse_preset({"name": "x", "tiers": {"build": ["pi:cerebras/llama3.1-8b"],
                                                       "review": ["omp:groq/openai/gpt-oss-120b"]}})
        self.assertEqual(r.cross_vendor_problems(other), [])

    def test_a_publisher_head_does_not_make_a_llama_reviewer_another_vendor(self):  # mutant: nvidia a known head, so Nemotron reviews Llama
        # nvidia/nvidia/llama-3.1-nemotron is Llama lineage. A publisher head that is a known vendor would make it nvidia and let it
        # review a Llama builder. Refused, or fail closed (no vendor), never accepted as a different vendor.
        preset = r.parse_preset({"name": "x", "tiers": {
            "build": ["pi:together/meta-llama/Llama-3.3-70B-Instruct-Turbo"],
            "review": ["omp:nvidia/nvidia/llama-3.1-nemotron-70b-instruct"]}})
        self.assertNotEqual(r.cross_vendor_problems(preset), [], "a Llama builder must not pass with a Nemotron reviewer")
        self.assertIsNone(entry("omp:nvidia/nvidia/llama-3.1-nemotron-70b-instruct").vendor)

    def test_a_llama_derivative_is_meta_and_cannot_review_a_llama_builder(self):  # mutant: the distill-llama marker removed, the pair passes as deepseek
        same = r.parse_preset({"name": "x", "tiers": {
            "build": ["pi:together/meta-llama/Llama-3.3-70B-Instruct-Turbo"],
            "review": ["omp:together/deepseek-ai/DeepSeek-R1-Distill-Llama-70B"]}})
        self.assertEqual(entry("omp:together/deepseek-ai/DeepSeek-R1-Distill-Llama-70B").vendor, "meta")
        self.assertEqual(r.cross_vendor_problems(same),
                         ["no review entry outside meta for pi:together/meta-llama/Llama-3.3-70B-Instruct-Turbo"])

    def test_a_qwen_derivative_is_alibaba_and_cannot_review_a_qwen_builder(self):  # mutant: the distill-qwen marker removed, the publisher head deepseek wins
        same = r.parse_preset({"name": "x", "tiers": {
            "build": ["pi:openrouter/qwen/qwen-2.5-72b-instruct"],
            "review": ["omp:openrouter/deepseek/deepseek-r1-distill-qwen-32b"]}})
        self.assertEqual(entry("omp:openrouter/deepseek/deepseek-r1-distill-qwen-32b").vendor, "alibaba")
        self.assertEqual(r.cross_vendor_problems(same),
                         ["no review entry outside alibaba for pi:openrouter/qwen/qwen-2.5-72b-instruct"])

    def test_no_shipped_preset_or_line_names_a_new_door(self):  # mutant: a new door put in a shipped file before it is measured
        root = Path(__file__).resolve().parent.parent
        for path in [*sorted((root / "presets").glob("*.json")), *sorted((root / "lines").glob("*.json"))]:
            text = path.read_text(encoding="utf-8")
            for door in NEW_DOORS:
                with self.subTest(file=path.name, door=door):
                    self.assertIsNone(re.search(rf'"[a-z-]+:{door}/', text))


if __name__ == "__main__":
    unittest.main()
