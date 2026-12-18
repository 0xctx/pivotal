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


if __name__ == "__main__":
    unittest.main()
