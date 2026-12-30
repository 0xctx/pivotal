"""A provider that needs more than its key (Cloudflare Workers AI needs CLOUDFLARE_ACCOUNT_ID) gets it, and says so."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pivotal import doctor, run, spec  # noqa: E402

PINS = json.loads((ROOT / "data" / "pins.json").read_text())
CF = "cloudflare-ai/@cf/qwen/qwen2.5-coder-32b-instruct"


def sp_with(models):
    return spec.check({"model": "m", "review": "m", "models": {"m": models}, "jobs": {
        "s": {"run": "true", "net": "models"},
        "a": {"agent": "omp", "issue": "x", "writes": ["x/**"], "verify": "true"}}}, PINS)


class Companions(unittest.TestCase):
    def test_router_gets_the_account_id_with_the_workers_ai_key(self):
        sp = sp_with([CF, "groq/openai/gpt-oss-120b"])
        self.assertEqual(sp["router"]["keys"], ["CLOUDFLARE_AI_API_KEY", "GROQ_API_KEY"])
        self.assertEqual(spec.router_env(sp), ["CLOUDFLARE_AI_API_KEY", "GROQ_API_KEY", "CLOUDFLARE_ACCOUNT_ID"])

    def test_a_key_without_its_companion_is_named_as_missing(self):
        sp = sp_with([CF])
        self.assertEqual(run.router_lacking(sp, {}), ["CLOUDFLARE_AI_API_KEY"])
        self.assertEqual(run.router_lacking(sp, {"CLOUDFLARE_AI_API_KEY": "t"}), ["CLOUDFLARE_ACCOUNT_ID"])
        self.assertEqual(run.router_lacking(sp, {"CLOUDFLARE_AI_API_KEY": "t", "CLOUDFLARE_ACCOUNT_ID": "i"}), [])
        self.assertEqual(run.missing_secrets(sp["jobs"]["a"], sp, {"CLOUDFLARE_AI_API_KEY": "t"}),
                         ["CLOUDFLARE_ACCOUNT_ID"])
        self.assertEqual(doctor.missing(sp, {"CLOUDFLARE_AI_API_KEY": "t"})["s"], ["CLOUDFLARE_ACCOUNT_ID"])

    def test_another_provider_key_is_enough_on_its_own(self):
        sp = sp_with([CF, "groq/openai/gpt-oss-120b"])
        self.assertEqual(run.router_lacking(sp, {"GROQ_API_KEY": "g"}), [])
        self.assertEqual(run.router_lacking(sp, {}), ["CLOUDFLARE_AI_API_KEY or GROQ_API_KEY"])


CLOUDFLARE = {"CLOUDFLARE_AI_API_KEY": "t", "CLOUDFLARE_ACCOUNT_ID": "i"}


class EveryRoleHasAModel(unittest.TestCase):
    """Setup is ready only when each list a job uses has a model whose key is set, not when any provider key is."""

    def spec(self, build, review, **job):
        return spec.check({"models": {"b": build, "r": review}, "model": "b", "review": "r", "jobs": {"a": {
            "agent": "omp", "issue": "x", "writes": ["docs/**"], "verify": "true", **job}}}, PINS)

    def lacking(self, sp, secrets):
        return run.missing_secrets(sp["jobs"]["a"], sp, secrets)

    def test_a_reviewer_without_a_key_is_named(self):
        sp = self.spec(["groq/openai/gpt-oss-120b"], ["gemini/gemini-3.8-flash"])
        self.assertEqual(self.lacking(sp, {"GROQ_API_KEY": "g"}), ["GEMINI_API_KEY"])
        self.assertEqual(self.lacking(sp, {}), ["GROQ_API_KEY", "GEMINI_API_KEY"])
        self.assertEqual(self.lacking(sp, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "m"}), [])

    def test_one_key_that_serves_every_role_is_the_one_asked_for(self):
        sp = self.spec(["groq/openai/gpt-oss-120b", "gemini/gemini-3.8-flash"], ["gemini/gemini-3.8-flash"])
        self.assertEqual(self.lacking(sp, {}), ["GEMINI_API_KEY"])

    def test_a_list_an_issue_may_choose_counts(self):
        sp = spec.check({"models": {"b": ["gemini/gemini-3.8-flash"], "w": ["groq/openai/gpt-oss-120b"]}, "model": "b",
                         "review": "b", "jobs": {"a": {"agent": "omp", "issue": "x", "writes": ["docs/**"],
                                                       "verify": "true", "choose": ["b", "w"]}}}, PINS)
        self.assertEqual(self.lacking(sp, {"GEMINI_API_KEY": "m"}), ["GROQ_API_KEY"])

    def test_a_cloudflare_key_alone_runs_every_agent_job_of_every_template(self):
        for f in sorted((ROOT / "templates").glob("*/pivotal.toml")):
            sp = spec.load(f, PINS)
            for name, job in sp["jobs"].items():
                if job["kind"] == "agent" and run.uses_router(job):
                    with self.subTest(template=f.parent.name, job=name):
                        self.assertEqual([x for x in run.missing_secrets(job, sp, CLOUDFLARE) if "KAGGLE" not in x], [])

    def test_no_template_builds_or_reviews_with_groq(self):
        # its free per-minute limit is smaller than one agent request (docs/omniroute.md): the run stops with a 413
        for f in sorted((ROOT / "templates").glob("*/pivotal.toml")):
            sp = spec.load(f, PINS)
            for name, job in sp["jobs"].items():
                if job["kind"] == "agent":
                    used = [m for x in (job["model"], job["review"], *job.get("choose", []))
                            for m in sp["router"]["combos"].get(x, [x])]
                    self.assertEqual([m for m in used if m.startswith("groq/")], [], f"{f.parent.name} {name}")


if __name__ == "__main__":
    unittest.main()
