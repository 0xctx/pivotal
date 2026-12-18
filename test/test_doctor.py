"""The setup check and the inbox: when the check runs, what it finds missing, and the one issue kept up to date."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import PINS, FakeGH, Remote

from pivotal import apply, doctor, plan, spec, state

TOML = """version = 1
model = "groq/openai/gpt-oss-120b"
review = "groq/llama-3.3-70b-versatile"
[jobs.hello]
run = "true"
[jobs.agent]
agent = "omp"
goal = "goals/a.md"
writes = ["docs/**"]
verify = "true"
[jobs.site]
run = "true"
pages = "_site"
cloudflare = { name = "my-site" }
"""


class When(unittest.TestCase):
    def setUp(self):
        self.sp = spec.check({"jobs": {"hello": {"run": "true", "every": "1d"}}}, PINS)

    def jobs(self, st, event="schedule", payload=None, inputs=None):
        legs, _ = plan.plan(self.sp, st, event, payload or {}, inputs or {}, lambda _: "admin")
        return [x["job"] for x in legs]

    def test_first_run_checks_once(self):
        self.assertIn("doctor", self.jobs(state.empty()))
        done = state.empty()
        done["jobs"]["doctor"] = {"last_end": "2026-12-12T00:00:00Z"}
        self.assertNotIn("doctor", self.jobs(done))

    def test_by_hand_and_when_the_spec_changes(self):
        done = state.empty()
        done["jobs"]["doctor"] = {"last_end": "2026-12-12T00:00:00Z"}
        self.assertEqual(self.jobs(done, "workflow_dispatch", inputs={"job": "doctor"}), ["doctor"])
        push = {"ref": "refs/heads/main", "repository": {"default_branch": "main"},
                "commits": [{"modified": ["pivotal.toml"]}]}
        self.assertEqual(self.jobs(done, "push", push), ["doctor"])
        push["commits"] = [{"modified": ["README.md"]}]
        self.assertEqual(self.jobs(done, "push", push), [])

    def test_doctor_is_a_reserved_name(self):
        with self.assertRaises(spec.SpecError):
            spec.check({"jobs": {"doctor": {"run": "true"}}}, PINS)


class Finds(unittest.TestCase):
    def test_missing_per_job(self):
        sp = spec.check(__import__("tomllib").loads(TOML), PINS)
        miss = doctor.missing(sp, {"GROQ_API_KEY": "k", "CLOUDFLARE_API_TOKEN": ""})
        self.assertEqual(miss["hello"], [])
        self.assertEqual(miss["agent"], [])
        self.assertEqual(miss["site"], ["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"])
        self.assertEqual(doctor.missing(sp, {})["agent"], ["GROQ_API_KEY"])


class PagesRead(unittest.TestCase):
    def test_pages_enabled(self):
        from pivotal.gh import GHError
        gh = FakeGH({})
        gh.settings = {"/repos/{repo}/pages": {"build_type": "workflow"}}
        self.assertIs(doctor.pages_enabled(gh), True)
        gh.settings = {"/repos/{repo}/pages": {"build_type": "legacy"}}
        self.assertIs(doctor.pages_enabled(gh), False)

        def off(path):
            raise GHError(404, "Not Found")
        gh.setting = off
        self.assertIs(doctor.pages_enabled(gh), False)


class Inbox(unittest.TestCase):
    """The one pinned "🧭 Pivotal inbox" issue: re-rendered every run, a comment only when something new needs you."""

    def setUp(self):
        self.remote = Remote({"pivotal.toml": TOML, "goals/a.md": "x"})
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        self.arts = Path(tempfile.mkdtemp(prefix="pv-arts-"))
        self.gh = FakeGH({})
        self.run = 0

    def tearDown(self):
        self.remote.close()
        shutil.rmtree(self.arts, ignore_errors=True)

    def go(self, metas, settings=None):
        """One apply over the given leg results (job -> meta fields); the doctor's result when job is doctor."""
        self.run += 1
        shutil.rmtree(self.arts, ignore_errors=True)
        legs = []
        for job, fields in metas.items():
            leg = {"id": f"{job}-1", "job": job}
            d = self.arts / f"out-{job}-1"
            d.mkdir(parents=True)
            kind = "doctor" if job == "doctor" else self.sp["jobs"][job]["kind"]
            (d / "meta.json").write_text(json.dumps({"leg": leg["id"], "job": job, "kind": kind, "issue": None,
                                                     "items": {}, **fields}))
            legs.append(leg)
        self.gh.settings = settings or {}
        self.ap = apply.Apply(self.sp, legs, self.arts, None, "o/r", self.remote.url, "main",
                              f"https://github.com/o/r/actions/runs/{self.run}", str(self.run), "pivotal.yml", "",
                              client=self.gh)
        self.ap.go()
        (n, issue), = [(n, i) for n, i in self.gh.issues.items() if i["title"] == doctor.TITLE]
        return n, issue

    def comments(self, n):
        return [c for c in self.gh.calls if c[0] == "comment" and c[1] == n]

    def test_setup_lists_missing_secrets_and_settings_and_never_nags(self):
        n, issue = self.go({"doctor": {"status": "ok", "missing": {"hello": [], "agent": ["GROQ_API_KEY"], "site": []}}})
        self.assertIn("❌ `agent`: add the secret GROQ_API_KEY", issue["body"])
        self.assertIn("https://github.com/o/r/settings/secrets/actions/new", issue["body"])
        self.assertIn("❓", issue["body"])  # the settings it could not read
        for _ in range(3):
            n2, issue = self.go({"agent": {"status": "needs-setup", "reason": "add the secret GROQ_API_KEY",
                                           "missing": ["GROQ_API_KEY"]}})
        self.assertEqual(n2, n)
        self.assertEqual(len([i for i in self.gh.issues.values() if i["title"] == doctor.TITLE]), 1)
        self.assertEqual(self.comments(n), [])
        self.assertNotIn(("open_issue", "pivotal: agent needs attention"), self.gh.calls)
        self.assertIn("❌ `agent`: add the secret GROQ_API_KEY", issue["body"])
        self.assertTrue(state.read(self.remote.url, None)["jobs"]["doctor"]["last_end"])

    def test_a_new_failure_comments_once_and_a_recovery_is_quiet(self):
        n, _ = self.go({"hello": {"status": "ok"}})
        self.assertEqual(self.comments(n), [])
        n, issue = self.go({"hello": {"status": "failed", "reason": "exit 1: boom @alice #3"}})
        self.assertEqual(len(self.comments(n)), 1)
        self.assertIn("`hello`", self.comments(n)[0][2])
        body = issue["body"]
        failing = body.split("### ❌ Failing")[1].split("###")[0]
        self.assertIn("`hello`: exit 1: boom @\u200balice #\u200b3", failing)
        self.assertIn("https://github.com/o/r/actions/runs/2", failing)
        n, issue = self.go({"hello": {"status": "failed", "reason": "exit 1: boom again"}})
        self.assertEqual(len(self.comments(n)), 1)  # still failing: nothing new to say
        n, issue = self.go({"hello": {"status": "ok"}})
        self.assertEqual(len(self.comments(n)), 1)
        healthy = issue["body"].split("### ✅ Healthy")[1]
        self.assertIn("`hello`", healthy)
        self.assertNotIn("`hello`", issue["body"].split("### ❌ Failing")[1].split("###")[0])

    def test_pages_off_is_under_set_up(self):
        from pivotal.gh import GHError

        def off(path):
            if path.endswith("/pages"):
                raise GHError(404, "Not Found")
            return None
        self.gh.setting = off
        del self.sp["jobs"]["site"]["cloudflare"]  # a GitHub Pages site
        n, issue = self.go({"hello": {"status": "ok"}})
        setup = issue["body"].split("### 🛠 Set up")[1].split("###")[0]
        self.assertIn("❌ **Pages publishes from GitHub Actions**", setup)
        self.assertIn("Settings > Pages", setup)

    def test_a_queue_leg_whose_every_item_failed_is_failed(self):
        sp = spec.check({"jobs": {"feed": {"run": "x", "emits": "q"}, "work": {"run": "x", "takes": "q"}}}, PINS)
        d = self.arts / "out-work-1"
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps({"leg": "work-1", "job": "work", "kind": "script", "status": "ok",
                                                 "issue": None, "items": {"ok": [], "failed": {"a": "HTTP 500"}}}))
        ap = apply.Apply(sp, [{"id": "work-1", "job": "work", "items": ["a"]}], self.arts, None, "o/r", self.remote.url,
                         "main", "u", "1", "pivotal.yml", "", client=self.gh)
        ap.load()
        self.assertEqual(ap.metas[0][1]["status"], "failed")
        self.assertIn("HTTP 500", ap.metas[0][1]["reason"])

    def test_pages_leg_is_the_accepted_site_and_a_failed_deploy_fails_the_site_job(self):
        del self.sp["jobs"]["site"]["cloudflare"]  # a GitHub Pages site
        (self.arts / "x").mkdir(parents=True, exist_ok=True)
        self.go({"site": {"status": "ok", "pages": True}})
        self.assertEqual(self.ap.pages_leg, "site-1")
        self.go({"site": {"status": "failed", "reason": "exit 1", "pages": False}})
        self.assertEqual(self.ap.pages_leg, "")
        n, issue = self.go({"site": {"status": "ok", "pages": True}})
        self.gh.deploy = {"id": 77, "state": "failure", "time": "2099-01-01T00:00:00Z"}
        n, issue = self.go({"hello": {"status": "ok"}})
        failing = issue["body"].split("### ❌ Failing")[1].split("###")[0]
        self.assertIn("`site`: the Pages deploy", failing)
        self.assertTrue(any("`site` started failing" in c[2] for c in self.comments(n)))
        self.gh.deploy = {"id": 78, "state": "success", "time": "2099-01-02T00:00:00Z"}
        n, issue = self.go({"site": {"status": "ok", "pages": True}})
        self.assertNotIn("`site`", issue["body"].split("### ❌ Failing")[1].split("###")[0])

    def test_a_malformed_report_posts_nothing_but_the_inbox(self):
        n, issue = self.go({"doctor": {"status": "ok", "missing": {"nope": ["X"], "agent": "GROQ_API_KEY"}}})
        self.assertNotIn("nope", issue["body"])


if __name__ == "__main__":
    unittest.main()


class InboxSkipped(unittest.TestCase):
    def test_a_job_with_nothing_to_do_reads_healthy_with_its_reason(self):
        sp = spec.check({"version": 1, "model": "gemini/gemini-3.8-flash", "review": "groq/openai/gpt-oss-120b",
                         "jobs": {"auditor": {"agent": "omp", "goal": "g.md", "every": "7d",
                                                             "writes": ["a/**"], "verify": "true"}}}, PINS)
        body = apply.inbox(sp, {"auditor": {"last_status": "skipped", "last_end": "2026-12-17T10:00:00Z",
                                            "reason": "nothing to change: the agent finished and changed no file"}},
                           {}, [], "o/r", "https://github.com/o/r/actions/runs")
        healthy = body.split("### ✅ Healthy")[1]
        self.assertIn("`auditor`: nothing to do at 2026-12-17T10:00:00Z", healthy)
        self.assertNotIn("auditor", body.split("### ❌ Failing")[1].split("### 👀")[0])
