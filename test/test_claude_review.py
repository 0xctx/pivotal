"""Claude Code as reviewer: every builder/reviewer pairing validates, needs only its own secrets, and fails closed."""

import json
import unittest

from helpers import PINS

from pivotal import agent as agentmod
from pivotal import run, spec

AGENT = {"issue": "pivotal", "writes": ["src/**"], "verify": "make test"}
CLAUDE_ONLY = {"jobs": {"a": {**AGENT, "agent": "claude", "model": "claude-haiku-5-5",
                              "reviewer": "claude", "review": "claude-sonnet-5-5"}}}


class Pairings(unittest.TestCase):
    def test_all_claude_needs_no_router_key(self):
        sp = spec.check(CLAUDE_ONLY, PINS)
        self.assertEqual(sp["router"]["keys"], [])
        job = sp["jobs"]["a"]
        self.assertEqual(run.missing_secrets(job, sp, {"CLAUDE_CODE_OAUTH_TOKEN": "t"}), [])
        self.assertEqual(run.missing_secrets(job, sp, {}), ["CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY"])

    def test_claude_builds_and_omniroute_reviews(self):
        sp = spec.check({"review": "groq/llama-3.3-70b-versatile",
                         "jobs": {"a": {**AGENT, "agent": "claude", "model": "claude-haiku-5-5"}}}, PINS)
        job = sp["jobs"]["a"]
        self.assertEqual(job["reviewer"], "omniroute")
        self.assertEqual(sp["router"]["keys"], ["GROQ_API_KEY"])
        self.assertEqual(run.missing_secrets(job, sp, {"CLAUDE_CODE_OAUTH_TOKEN": "t"}), ["GROQ_API_KEY"])
        self.assertEqual(run.missing_secrets(job, sp, {"CLAUDE_CODE_OAUTH_TOKEN": "t", "GROQ_API_KEY": "k"}), [])

    def test_omp_builds_and_claude_reviews(self):
        sp = spec.check({"model": "groq/openai/gpt-oss-120b",
                         "jobs": {"a": {**AGENT, "agent": "omp", "reviewer": "claude",
                                        "review": "claude-sonnet-5-5"}}}, PINS)
        job = sp["jobs"]["a"]
        self.assertEqual(sp["router"]["keys"], ["GROQ_API_KEY"])
        self.assertEqual(run.missing_secrets(job, sp, {"GROQ_API_KEY": "k"}),
                         ["CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY"])
        self.assertEqual(run.missing_secrets(job, sp, {"GROQ_API_KEY": "k", "ANTHROPIC_API_KEY": "a"}), [])

    def test_claude_reviewer_takes_a_claude_model_name(self):
        for bad in ("groq/llama-3.3-70b-versatile", "checker", "gpt-5"):
            with self.subTest(bad), self.assertRaises(spec.SpecError) as e:
                spec.check({"models": {"checker": ["groq/x"]},
                            "jobs": {"a": {**AGENT, "agent": "claude", "model": "claude-haiku-5-5",
                                           "reviewer": "claude", "review": bad}}}, PINS)
            self.assertIn("review", str(e.exception))

    def test_reviewer_is_for_agent_jobs_only(self):
        with self.assertRaises(spec.SpecError):
            spec.check({"jobs": {"s": {"run": "true", "writes": ["o/**"], "reviewer": "claude"}}}, PINS)


class ClaudeReview(unittest.TestCase):
    def test_command_reads_only_the_review_file(self):
        cmd = agentmod.claude_review_command("claude-sonnet-5-5")
        self.assertEqual(cmd[0], "sh")
        line = cmd[-1]
        self.assertIn("--model claude-sonnet-5-5", line)
        self.assertIn("--tools Read", line)
        self.assertIn("--output-format json", line)
        self.assertIn("> /out/review.json", line)

    def test_prompt_holds_the_rules_and_the_data(self):
        from types import SimpleNamespace
        seen = []
        leg = SimpleNamespace(job={"reviewer": "claude"}, meta={},
                              claude_review=lambda st, rdir, text: seen.append(text) or ("READY", []))
        data = agentmod.review_data("make it blue", "+blue", "ok")
        self.assertEqual(run.Leg.judge(leg, None, None, agentmod.REVIEW_SYSTEM, data), ("READY", []))
        text = seen[0]
        self.assertTrue(text.startswith(agentmod.REVIEW_SYSTEM))
        self.assertIn("<diff>\n+blue", text)

    def test_verdict_from_claude_output(self):
        ok = json.dumps({"type": "result", "is_error": False,
                         "result": '{"verdict": "READY", "findings": []}'})
        self.assertEqual(agentmod.claude_verdict(ok), ("READY", []))

    def test_claude_output_fails_closed(self):
        for text in ("", "not json", json.dumps({"result": 3}),
                     json.dumps({"is_error": True, "result": '{"verdict": "READY", "findings": []}'})):
            with self.subTest(text):
                self.assertEqual(agentmod.claude_verdict(text)[0], "NEEDS FIXES")


if __name__ == "__main__":
    unittest.main()
