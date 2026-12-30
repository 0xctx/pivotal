"""The 2026-12-12 review fixes: chained jobs, one Pages site, Claude settings, PR titles, the check list, Cloudflare."""

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import PINS, FakeGH, Remote

from pivotal import apply, cli, cloudflare, plan, spec, state
from pivotal import run as runmod

AGENT = {"agent": "omp", "issue": "pivotal", "writes": ["src/**"], "verify": "true"}
SITE = {"run": "true", "writes": ["_site/**"], "pages": "_site"}


def check(**jobs):
    return spec.check({"model": "groq/x", "review": "groq/y", "models": {"big": ["groq/z"]}, "jobs": jobs}, PINS)


class Chain(unittest.TestCase):
    TOML = """version = 1
[jobs.a]
run = "true"
[jobs.b]
run = "true"
after = "a"
[jobs.c]
run = "true"
after = "a"
"""

    def setUp(self):
        self.remote = Remote({"pivotal.toml": self.TOML})
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        self.arts = Path(tempfile.mkdtemp(prefix="pv-arts-"))
        self.gh = FakeGH({})

    def tearDown(self):
        self.remote.close()
        shutil.rmtree(self.arts, ignore_errors=True)

    def test_followups_are_recorded_due_and_one_run_starts(self):
        # one dispatch per follow-up raced in one concurrency group, where GitHub keeps one waiting run and cancels
        # the rest; now each follow-up is due in the state and a single run picks them all up
        leg = {"id": "a-1", "job": "a"}
        d = self.arts / "out-a-1"
        d.mkdir()
        (d / "meta.json").write_text(json.dumps({"leg": "a-1", "job": "a", "kind": "script", "status": "ok"}))
        apply.Apply(self.sp, [leg], self.arts, None, "o/r", self.remote.url, "main", "u", "1", "pivotal.yml", "",
                    client=self.gh).go()
        dispatches = [c for c in self.gh.calls if c[0] == "dispatch"]
        self.assertEqual(len(dispatches), 1)
        self.assertEqual(dispatches[0][3], {"job": "tick"})
        st = state.read(self.remote.url, None)
        legs, _ = plan.plan(self.sp, st, "workflow_dispatch", {}, {"job": ""}, lambda _: "none")
        self.assertEqual(sorted(x["job"] for x in legs if x["job"] != "doctor"), ["b", "c"])


class Settings(unittest.TestCase):
    def test_one_github_pages_site(self):
        with self.assertRaises(spec.SpecError) as e:
            check(one=SITE, two=SITE)
        self.assertIn("one job", str(e.exception))

    def test_claude_code_job_refuses_choose(self):
        with self.assertRaises(spec.SpecError):
            check(a={**AGENT, "agent": "claude", "model": "claude-haiku-5-5", "choose": ["big"]})

    def test_claude_code_job_refuses_a_non_claude_model_input(self):
        sp = check(a={**AGENT, "agent": "claude", "model": "claude-haiku-5-5"})
        legs, notes = plan.plan(sp, state.empty(), "workflow_dispatch", {}, {"job": "a", "issue": "3",
                                                                            "model": "groq/x"}, lambda _: "admin")
        self.assertEqual(legs, [])
        self.assertIn("Claude model", notes[0])
        legs, _ = plan.plan(sp, state.empty(), "workflow_dispatch", {}, {"job": "a", "issue": "3",
                                                                        "model": "claude-sonnet-5-5"}, lambda _: "admin")
        self.assertEqual(legs[0]["model"], "claude-sonnet-5-5")

    def test_check_lists_changes_triggers(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / "pivotal.toml").write_text('[jobs.site]\nrun = "true"\nchanges = ["docs/**"]\n')
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.cmd_check(d), 0)
            self.assertIn("changes=['docs/**']", out.getvalue())
        finally:
            shutil.rmtree(d)


class Titles(unittest.TestCase):
    def test_pr_title_names_the_task(self):
        job = {"name": "factory", "goal": None}
        self.assertEqual(apply.pr_title(job, {"issue": 12}, {"title": "Add slugify"}), "factory: Add slugify (#12)")
        self.assertEqual(apply.pr_title({"name": "hello", "goal": "goals/hello.md"}, {}, {}), "hello: goals/hello.md")
        messy = {"title": "x‮\n" + "y" * 200}
        self.assertLessEqual(len(apply.pr_title(job, {"issue": 1}, messy)), 100)
        self.assertNotIn("\n", apply.pr_title(job, {"issue": 1}, messy))

    def test_pr_body_links_pivotal(self):
        body = apply.pr_body({"name": "f", "agent": "omp", "verify": "true"}, {"verdict": "READY"}, {}, "u")
        self.assertIn("https://github.com/0xctx/pivotal", body)


class PrNews(unittest.TestCase):
    def test_an_auto_merged_pull_request_is_not_announced_as_waiting(self):
        self.assertEqual(apply.pr_news(4, "docs", merged=False), "👀 #4 from `docs` waits for your review")
        self.assertEqual(apply.pr_news(4, "docs", merged=True), "✅ #4 from `docs` merged on its own (its auto-merge rules held)")


class Cloudflare(unittest.TestCase):
    def test_spec(self):
        sp = check(site={**SITE, "cloudflare": {"name": "my-site", "domain": "kb.example.com"}}, gh=SITE)
        self.assertFalse(spec.github_pages(sp["jobs"]["site"]))
        self.assertTrue(spec.github_pages(sp["jobs"]["gh"]))
        for bad in ({"name": "-x"}, {"name": "ok", "domain": "not a domain"}, {"name": "ok", "zone": "x"}, "my-site"):
            with self.subTest(bad), self.assertRaises(spec.SpecError):
                check(site={**SITE, "cloudflare": bad})
        with self.assertRaises(spec.SpecError):
            check(site={"run": "true", "cloudflare": {"name": "x"}})  # needs pages

    def test_needs_both_secrets(self):
        job = check(site={**SITE, "cloudflare": {"name": "my-site"}})["jobs"]["site"]
        self.assertEqual(runmod.script_secrets(job), ["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"])

    def test_config_holds_only_the_site(self):
        cfg = cloudflare.config({"name": "my-site", "domain": "kb.example.com"})
        self.assertEqual(cfg["name"], "my-site")
        self.assertEqual(cfg["assets"], {"directory": "/site"})
        self.assertNotIn("main", cfg)  # no Worker code: the repo cannot ship a script to Cloudflare
        self.assertTrue(cfg["workers_dev"])
        self.assertEqual(cfg["routes"], [{"pattern": "kb.example.com", "custom_domain": True}])
        self.assertNotIn("routes", cloudflare.config({"name": "my-site"}))

    def test_a_single_page_app_gets_index_html_for_every_unknown_path(self):
        # assets.not_found_handling = "single-page-application" serves /index.html with 200 for navigation requests
        # (developers.cloudflare.com/workers/static-assets/routing/single-page-application/, read 2026-12-18)
        job = check(site={**SITE, "cloudflare": {"name": "my-app", "spa": True}})["jobs"]["site"]
        self.assertEqual(job["cloudflare"], {"name": "my-app", "spa": True})
        cfg = cloudflare.config(job["cloudflare"])
        self.assertEqual(cfg["assets"], {"directory": "/site", "not_found_handling": "single-page-application"})
        self.assertNotIn("main", cfg)  # still no Worker code
        self.assertNotIn("spa", check(site={**SITE, "cloudflare": {"name": "x"}})["jobs"]["site"]["cloudflare"])
        with self.assertRaises(spec.SpecError):
            check(site={**SITE, "cloudflare": {"name": "x", "spa": "yes"}})

    def test_the_guides_single_page_app_example_is_a_valid_job(self):
        import re
        import tomllib
        guide = (Path(__file__).resolve().parent.parent / "docs" / "guide.md").read_text()
        blocks = [b for b in re.findall(r"```toml\n(.*?)```", guide, re.S) if "spa = true" in b]
        self.assertEqual(len(blocks), 1, "one toml example with spa = true in docs/guide.md")
        jobs = tomllib.loads(blocks[0])["jobs"]
        job = check(**jobs)["jobs"]["app"]
        self.assertEqual(job["cloudflare"]["spa"], True)
        self.assertEqual(job["net"], "internet")  # npm ci needs the registry
        self.assertRegex(job["image"], r"^node@sha256:[0-9a-f]{64}$")

    def test_url_from_wrangler_output(self):
        out = "Uploaded my-site\nDeployed my-site triggers\n  https://my-site.alice.workers.dev\n  kb.example.com\n"
        self.assertEqual(cloudflare.url(out), "https://my-site.alice.workers.dev")
        self.assertEqual(cloudflare.url("nothing"), "")


if __name__ == "__main__":
    unittest.main()


class Notify(unittest.TestCase):
    def test_message_says_only_what_newly_needs_a_person(self):
        news = ["👀 #4 from `a` waits for your review", "❌ `b` started failing: exit 1: boom @everyone <!channel>"]
        msg = apply.notify_message(news, "o/r", "https://run")
        self.assertIn("#4 from `a`", msg)
        self.assertIn("`b` started failing", msg)
        self.assertNotIn("@everyone", msg)
        self.assertNotIn("<!channel>", msg)
        self.assertIn("https://run", msg)
        self.assertIsNone(apply.notify_message([], "o/r", "u"))

    def test_payload_works_for_slack_and_discord_without_pings(self):
        body = apply.notify_payload("hi")
        self.assertEqual((body["text"], body["content"]), ("hi", "hi"))
        self.assertEqual(body["allowed_mentions"], {"parse": []})

    def test_ntfy_gets_plain_text_with_a_title_and_chat_services_get_json(self):
        data, headers = apply.notify_request("https://ntfy.sh/pv-x7q2", "Pivotal, o/r\n❌ b: failed\n" + "é" * 3000)
        self.assertEqual(headers["title"], "Pivotal")
        self.assertTrue(data.decode().startswith("Pivotal, o/r\n❌ b: failed"))  # the body is the message
        self.assertLessEqual(len(data), 4096)  # ntfy turns a longer message into an attachment
        self.assertEqual(apply.notify_request("https://ntfy.example.org/t", "hi")[0], b"hi")  # self-hosted ntfy
        for url in ("https://hooks.slack.com/services/T/B/x", "https://discord.com/api/webhooks/1/x"):
            data, headers = apply.notify_request(url, "hi")
            self.assertEqual(headers["content-type"], "application/json")
            self.assertEqual(json.loads(data)["content"], "hi")
