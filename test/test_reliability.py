"""A run keeps what it made when GitHub refuses a step, never overwrites a person, and tells the truth about its state."""

import json
import shutil
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from helpers import PINS, FakeGH, Remote, git

from pivotal import apply, cli, doctor, plan, run, spec, state
from pivotal.gh import GHError

TOML = """version = 1
model = "gemini/gemini-3.8-flash"
review = "gemini/gemini-3.8-flash"
[models]
fast = ["gemini/gemini-2.5-flash-lite"]
wild = ["gemini/gemini-3.8-flash"]
[jobs.site]
run = "true"
writes = ["_site/**"]
pages = "_site"
[jobs.after]
run = "true"
after = "news"
[jobs.news]
run = "true"
every = "1d"
to = "pr"
writes = ["docs/**"]
[jobs.fix]
agent = "omp"
issue = "fix"
choose = ["fast", "wild"]
writes = ["docs/**"]
verify = "true"
"""


class Refused(FakeGH):
    """GitHub with one thing switched off."""

    def __init__(self, *off):
        super().__init__({"alice": "admin"})
        self.off = off

    def _maybe(self, what):
        if what in self.off:
            raise GHError(403, f"GitHub refused: {what}")

    def open_pr(self, *a):
        self._maybe("prs")
        return super().open_pr(*a)

    def open_issue(self, *a):
        self._maybe("issues")
        return super().open_issue(*a)

    def comment(self, *a):
        self._maybe("issues")
        return super().comment(*a)

    def ensure_label(self, *a):
        self._maybe("issues")
        return super().ensure_label(*a)


class Base(unittest.TestCase):
    def setUp(self):
        self.remote = Remote({"pivotal.toml": TOML, "docs/a.md": "one\n"})
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        self.arts = Path(tempfile.mkdtemp(prefix="pv-arts-"))
        self.gh = FakeGH({"alice": "admin"})

    def tearDown(self):
        self.remote.close()
        shutil.rmtree(self.arts, ignore_errors=True)

    def go(self, job, text=None, run_id="1", **meta):
        shutil.rmtree(self.arts, ignore_errors=True)
        leg = {"id": f"{job}-1", "job": job, **({"issue": 7} if job == "fix" else {})}
        d = self.arts / f"out-{leg['id']}"
        d.mkdir(parents=True)
        kind = self.sp["jobs"][job]["kind"]
        m = {"leg": leg["id"], "job": job, "kind": kind, "status": "ok", "issue": leg.get("issue"), **meta}
        if text is not None and kind == "script":
            (d / "files" / "docs").mkdir(parents=True)
            (d / "files" / "docs" / "a.md").write_text(text)
            m["files"] = ["docs/a.md"]
        elif text is not None:
            (self.remote.checkout / "docs" / "a.md").write_text(text)
            (d / "patch.diff").write_text(git(self.remote.checkout, "diff"))
            m.update(patch=True, base=git(self.remote.checkout, "rev-parse", "HEAD").strip(), verify="pass", verdict="READY")
        (d / "meta.json").write_text(json.dumps(m))
        self.ap = apply.Apply(self.sp, [leg], self.arts, None, "o/r", self.remote.url, "main", "https://x/run/1", run_id,
                              "pivotal.yml", "", client=self.gh)
        (result,) = self.ap.go()
        return result

    def person_pushes(self, branch, text):
        d = Path(tempfile.mkdtemp(dir=self.remote.dir))
        subprocess.run(["git", "clone", "-q", "-b", branch, self.remote.url, str(d / "w")], check=True, capture_output=True)
        (d / "w" / "docs" / "a.md").write_text(text)
        git(d / "w", "-c", "user.name=alice", "-c", "user.email=alice", "commit", "-qam", "my edit")
        git(d / "w", "push", "-q", "origin", branch)

    def inbox(self):
        return next(i["body"] for i in self.gh.issues.values() if i["title"] == doctor.TITLE)


class PullRequests(Base):
    def test_a_refused_pull_request_keeps_the_branch_and_links_it(self):
        for job, branch in (("news", "pivotal/news"), ("fix", "pivotal/fix_7")):
            with self.subTest(job):
                self.gh = Refused("prs")
                m = self.go(job, "two\n")
                self.assertEqual(m["status"], "ok")
                self.assertEqual(self.remote.show(branch, "docs/a.md"), "two\n")
                link = f"https://github.com/o/r/compare/main...{branch}?expand=1"
                self.assertTrue(any(link in n for n in self.ap.news), self.ap.news)
                self.assertIn("❌ **Actions may open pull requests**", self.inbox())
                if job == "fix":
                    said = [c[2] for c in self.gh.calls if c[0] == "comment" and c[1] == 7]
                    self.assertIn(link, said[0])

    def test_a_persons_edits_on_an_open_pull_request_are_kept(self):
        for job, branch in (("news", "pivotal/news"), ("fix", "pivotal/fix_7")):
            with self.subTest(job):
                self.gh = FakeGH({"alice": "admin"})
                self.go(job, "two\n")
                self.person_pushes(branch, "mine\n")
                m = self.go(job, "three\n", run_id="2")
                self.assertEqual(self.remote.show(branch, "docs/a.md"), "mine\n")
                self.assertEqual(m["status"], "skipped")
                self.assertIn("edited", m["reason"])

    def test_pivotals_own_branch_is_updated_and_a_finished_one_reused(self):
        self.go("news", "two\n")
        self.go("news", "three\n", run_id="2")
        self.assertEqual(self.remote.show("pivotal/news", "docs/a.md"), "three\n")
        self.person_pushes("pivotal/news", "mine\n")
        self.gh.prs.clear()  # merged or closed: nothing of the person's is waiting there any more
        self.assertEqual(self.go("news", "four\n", run_id="3")["status"], "ok")
        self.assertEqual(self.remote.show("pivotal/news", "docs/a.md"), "four\n")

    def test_the_pull_request_setting_is_known_to_work_once_one_was_opened(self):
        self.go("after")
        self.assertIn("❓ **Actions may open pull requests**", self.inbox())
        self.go("news", "two\n", run_id="2")
        self.gh.prs.clear()
        self.go("after", run_id="3")
        self.assertNotIn("Actions may open pull requests", self.inbox())

    def test_the_body_says_how_the_repos_own_checks_start(self):
        self.go("fix", "two\n")
        self.assertIn("Approve workflows to run", self.gh.prs["pivotal/fix_7"]["body"])


class Issues(Base):
    def test_issues_switched_off_still_chains_and_publishes(self):
        self.gh = Refused("issues")
        self.go("news", "two\n")
        self.assertTrue([c for c in self.gh.calls if c[0] == "dispatch"])
        self.assertEqual(state.read(self.remote.url, None)["jobs"]["news"]["last_status"], "ok")
        self.go("site", pages=True, run_id="2")
        self.assertEqual(self.ap.pages_leg, "site-1")

    def test_a_job_that_loses_its_key_is_news_once(self):
        lost = {"status": "needs-setup", "reason": "add the secret GEMINI_API_KEY", "missing": ["GEMINI_API_KEY"]}
        self.go("fix", **lost)
        self.assertEqual(self.ap.news, [])  # a first setup is in the inbox already
        self.go("fix", "two\n", run_id="2")
        self.go("fix", run_id="3", **lost)
        self.assertTrue(any("GEMINI_API_KEY" in n for n in self.ap.news), self.ap.news)
        self.go("fix", run_id="4", **lost)
        self.assertEqual(self.ap.news, [])


class Schedule(Base):
    def due(self, t):
        legs, _ = plan.plan(self.sp, state.read(self.remote.url, None), "schedule", {}, {}, lambda _: "none", t)
        return [x["job"] for x in legs if x["job"] == "news"]

    def test_a_deferred_job_runs_again_after_its_wait(self):
        now = state.now()
        self.go("news", status="deferred", reason="a limit", start=state.iso(now))
        self.assertEqual(self.due(now + timedelta(minutes=5)), [])
        self.assertEqual(self.due(now + timedelta(minutes=40)), ["news"])
        for status in ("failed", "needs-setup"):  # the wait is over: back to its own interval
            self.go("news", status=status, reason="x", start=state.iso(now), run_id="2")
            self.assertEqual(self.due(now + timedelta(minutes=40)), [], status)

    def test_a_first_run_builds_the_github_page_only(self):
        sp = spec.check({"jobs": {"here": {"run": "true", "writes": ["_site/**"], "pages": "_site"},
                                  "there": {"run": "true", "writes": ["_out/**"], "pages": "_out",
                                            "cloudflare": {"name": "x"}}}}, PINS)
        legs, _ = plan.plan(sp, state.empty(), "workflow_dispatch", {}, {}, lambda _: "none")
        self.assertEqual([x["job"] for x in legs], ["doctor", "here"])


class Results(Base):
    def test_a_lone_surviving_leg_is_read(self):
        d = self.arts / "arts"
        d.mkdir()
        (d / "meta.json").write_text('{"leg": "b-1"}')
        cli.leg_folders(d, [{"id": "a-1"}, {"id": "b-1"}])
        self.assertTrue((d / "out-b-1" / "meta.json").is_file())

    def test_loose_files_that_name_no_planned_leg_are_left_alone(self):
        for text in ('{"leg": "../x"}', '["b-1"]', "nope"):
            d = Path(tempfile.mkdtemp(dir=self.arts))
            (d / "meta.json").write_text(text)
            cli.leg_folders(d, [{"id": "a-1"}, {"id": "b-1"}])
            self.assertEqual([p.name for p in d.iterdir()], ["meta.json"])

    def test_the_summary_drops_a_job_the_spec_no_longer_has(self):
        st = state.empty()
        st["jobs"] = {"old": {"last_status": "failed"}, "news": {"last_status": "ok"}}
        self.assertEqual(list(state.summary(st, self.sp["jobs"])["jobs"]), ["news"])

    def test_a_queue_item_may_start_like_a_youtube_id(self):
        st = state.empty()
        st["queues"] = {"q": {"-abcdefghi1": {"s": "pending"}, "_abcdefghi1": {"s": "pending"}}}
        state.validate(st)
        for bad in ("", ".hidden", "../x", "a/b", "a b"):
            self.assertIsNone(state.ITEM_ID.fullmatch(bad), bad)


class Chosen(Base):
    def test_a_retry_builds_with_the_model_the_issue_chose(self):
        issue = {"number": 7, "state": "open", "title": "t", "body": "### Model\n\nfast\n",
                 "body_html": "<h3>Model</h3><p>fast</p>", "user": {"login": "alice"}}
        leg = run.Leg.__new__(run.Leg)
        leg.leg, leg.job, leg.meta, leg.token, leg.repo_name = {"issue": 7}, self.sp["jobs"]["fix"], {}, "", "o/r"
        with mock.patch("pivotal.gh.GH") as gh:
            gh.return_value.issue.return_value = issue
            self.assertIn("built with the model fast", leg.goal())
        self.assertEqual(leg.leg["model"], "fast")


if __name__ == "__main__":
    unittest.main()
