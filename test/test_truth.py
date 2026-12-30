"""The record matches what happened: queue items, waits, tickets, merges and reviews after a run that went wrong."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import test_reliability as rel
from helpers import PINS, FakeGH, Remote, git

from pivotal import agent, apply, doctor, plan, run, spec, state

QUEUES = """version = 1
model = "gemini/gemini-3.8-flash"
review = "gemini/gemini-3.8-flash"
[store]
kaggle = "some-owner/some-store"
[jobs.feed]
run = "true"
emits = "q"
every = "1d"
[jobs.take]
run = "true"
takes = "q"
store = "write"
writes = ["docs/**"]
[jobs.b]
run = "true"
every = "7d"
after = "feed"
[jobs.fix]
agent = "omp"
issue = "fix"
goal = "docs/a.md"
every = "1d"
writes = ["docs/**"]
verify = "true"
"""


class DeadItems(unittest.TestCase):
    """An item that used up its attempts: the inbox names it, and running the job by hand tries it again."""

    def setUp(self):
        r = Remote({"pivotal.toml": QUEUES, "docs/a.md": "one\n"})
        self.addCleanup(r.close)
        self.sp = spec.load(r.checkout / "pivotal.toml", PINS)
        q = {"x1": {"s": "dead", "a": 3, "d": {}, "e": "HTTP 500 from @host"},
             "gone": {"s": "dead", "a": 1, "d": {}, "e": "permanent"}, "ok1": {"s": "done", "a": 1, "d": {}}}
        self.st = {**state.empty(), "queues": {"q": q},
                   "jobs": {"doctor": {"kind": "doctor"}, "take": {"last_status": "failed"}}}

    def items(self, event, inputs):
        legs, _ = plan.plan(self.sp, self.st, event, {}, inputs, lambda who: "write")
        return [i for leg in legs if leg["job"] == "take" for i in leg.get("items", [])]

    def test_a_run_by_hand_tries_it_again_and_a_tick_does_not(self):
        self.assertEqual(self.items("workflow_dispatch", {"job": "take"}), ["x1"])
        self.assertEqual(self.items("workflow_dispatch", {}), [])
        self.assertEqual(self.items("schedule", {}), [])

    def test_the_inbox_names_it_and_the_way_back(self):
        body = apply.inbox(self.sp, self.st["jobs"], {}, [], "o/r", "u", self.st["queues"])
        self.assertIn("x1", body)
        self.assertIn("HTTP 500 from @\u200bhost", body)
        self.assertIn("run `take` by hand", body)
        self.assertNotIn("gone", body)
        self.assertNotIn("by hand", apply.inbox(self.sp, self.st["jobs"], {}, [], "o/r", "u", {}))


class Runs(unittest.TestCase):
    def setUp(self):
        self.r = Remote({"pivotal.toml": QUEUES, "docs/a.md": "one\n"})
        self.sp = spec.load(self.r.checkout / "pivotal.toml", PINS)

        def seed(st):
            st["queues"] = {"q": {"x1": {"s": "pending", "a": 0, "d": {}}}}
            st["jobs"]["doctor"] = {"kind": "doctor"}
        state.transact(self.r.url, None, seed, self.sp["jobs"])

    def tearDown(self):
        self.r.close()

    def go(self, leg, status="ok", files=None, stored=("", ""), **meta):
        (m,), st = self.go_all([(leg, {"status": status, "files": files, **meta})], stored=stored)
        return m, st

    def go_all(self, results, when=None, stored=("", "")):
        """One run whose legs left these results: [(leg, {status, files: {path: text}, ...})]."""
        arts = Path(tempfile.mkdtemp(dir=self.r.dir))
        for leg, meta in results:
            d, files = arts / f"out-{leg['id']}", meta.get("files") or {}
            d.mkdir()
            for name, text in files.items():
                (d / "files" / name).parent.mkdir(parents=True, exist_ok=True)
                (d / "files" / name).write_text(text)
            (d / "meta.json").write_text(json.dumps({
                "leg": leg["id"], "job": leg["job"], "kind": self.sp["jobs"][leg["job"]]["kind"], "status": "ok",
                "issue": leg.get("issue"), **meta, "files": sorted(files)}))
        self.gh = FakeGH()
        ap = apply.Apply(self.sp, [leg for leg, _ in results], arts, None, "o/r", self.r.url, "main", "https://x/run/1", "1",
                         "pivotal.yml", "", client=self.gh, store=stored)
        with contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(state, "now", (lambda: when) if when else state.now):
            ms = ap.go()
        return ms, state.read(self.r.url, None)

    def change(self, how):
        state.transact(self.r.url, None, how, self.sp["jobs"])

    def tick(self, st, job, **later):
        legs, _ = plan.plan(self.sp, st, "schedule", {}, {}, lambda _: "none", state.now() + timedelta(**later))
        return [x for x in legs if x["job"] == job]


class Queue(Runs):
    LEG = {"id": "take-1", "job": "take", "items": ["x1"]}

    def test_an_item_whose_result_was_not_saved_is_tried_again(self):
        m, st = self.go(self.LEG, items={"ok": ["x1"]}, store={"files": ["raw/a"], "deleted": []}, stored=("failed", ""))
        self.assertEqual((m["status"], st["queues"]["q"]["x1"]["s"]), ("failed", "failed"))
        self.assertIn("store", st["queues"]["q"]["x1"]["e"])

    def test_an_item_whose_commit_was_refused_is_tried_again(self):
        real = state.git

        def refused(cwd, *a, **k):
            if a[0] == "push" and a[-1].endswith("refs/heads/main"):
                return subprocess.CompletedProcess(a, 1, b"", b"")
            return real(cwd, *a, **k)
        with mock.patch.object(state, "git", refused):
            m, st = self.go(self.LEG, items={"ok": ["x1"]}, files={"docs/n.md": "n"})
        self.assertEqual((m["status"], st["queues"]["q"]["x1"]["s"]), ("failed", "failed"))

    def test_a_queue_job_that_waits_starts_once_with_its_items(self):
        _, st = self.go(self.LEG, "deferred", items={"failed": {"x1": "limit"}})
        self.assertEqual([x.get("items") for x in self.tick(st, "take", minutes=45)], [["x1"]])

    def test_a_queue_job_cannot_open_a_pull_request_since_the_next_one_would_replace_it(self):
        with self.assertRaisesRegex(spec.SpecError, 'to = "pr"'):
            spec.check({"jobs": {"f": {"run": "true", "emits": "q", "every": "1d"},
                                 "t": {"run": "true", "takes": "q", "to": "pr", "writes": ["a/**"]}}}, PINS)


class Waits(Runs):
    def test_an_issue_leaves_the_goals_own_retry_alone(self):
        self.go({"id": "fix-1", "job": "fix"}, "deferred", reason="limit")
        _, st = self.go({"id": "fix-7-1", "job": "fix", "issue": 7}, "skipped", reason="the issue is closed")
        self.assertEqual(len(self.tick(st, "fix", minutes=40)), 1)

    def test_an_issue_does_not_move_the_goals_schedule(self):
        with mock.patch.object(state, "now", lambda: state.parse("2026-12-01T00:00:00Z")):
            self.go({"id": "fix-1", "job": "fix"}, "skipped", reason="nothing to change")
        with mock.patch.object(state, "now", lambda: state.parse("2026-12-01T20:00:00Z")):
            _, st = self.go({"id": "fix-7-1", "job": "fix", "issue": 7}, "skipped", reason="the issue is closed")
        self.assertEqual(st["jobs"]["fix"]["last_start"], "2026-12-01T00:00:00Z")

    def test_a_job_that_follows_another_still_waits_longer_after_each_limit(self):
        self.go({"id": "b-1", "job": "b"})
        self.go({"id": "feed-1", "job": "feed"})
        for _ in range(4):
            _, st = self.go({"id": "b-1", "job": "b"}, "deferred", reason="limit")
        self.assertEqual(self.tick(st, "b", minutes=1), [])
        self.assertEqual(len(self.tick(st, "b", hours=5)), 1)

    def test_run_workflow_by_hand_tries_a_job_that_lacked_a_key_at_once(self):
        _, st = self.go({"id": "b-1", "job": "b"}, "needs-setup", reason="add the secret X")
        st["jobs"]["feed"] = {"last_start": state.iso(state.now()), "last_status": "ok"}
        legs, _ = plan.plan(self.sp, st, "workflow_dispatch", {}, {}, lambda _: "none", state.now() + timedelta(minutes=5))
        self.assertIn("b", [x["job"] for x in legs])
        self.assertNotIn("feed", [x["job"] for x in legs])


class Limits(rel.Base):
    def at(self, day, **kw):
        when = self.start + timedelta(days=day)
        with mock.patch.object(state, "now", lambda: when):
            return self.go("news", run_id=str(day + 1), **kw)

    def setUp(self):
        super().setUp()
        self.start = state.now()

    def test_healthy_runs_with_nothing_to_change_end_an_old_wait(self):
        self.at(0, status="deferred", reason="limit")
        for day in range(1, 8):
            self.at(day, status="skipped", reason="nothing to change")
        self.assertEqual(self.at(8, status="deferred", reason="limit")["status"], "deferred")

    def test_seven_days_of_waiting_is_said_once_and_the_count_starts_again(self):
        for day in (0, 4):
            self.at(day, status="deferred", reason="limit")
        self.assertEqual(self.at(8, status="deferred", reason="limit")["status"], "failed")
        self.assertIn("started failing: waited 7 days", " ".join(self.ap.news))
        self.assertEqual(self.at(9, status="deferred", reason="limit")["status"], "deferred")


class Edited(rel.Base):
    def clone(self):
        d = Path(tempfile.mkdtemp(dir=self.remote.dir)) / "w"
        subprocess.run(["git", "clone", "-q", "-b", "pivotal/news", self.remote.url, str(d)], check=True, capture_output=True)
        (d / "docs" / "a.md").write_text("mine\n")
        return d

    def check_kept(self):
        m = self.go("news", "three\n", run_id="2")
        self.assertEqual((self.remote.show("pivotal/news", "docs/a.md"), m["status"]), ("mine\n", "skipped"))

    def test_a_person_who_amends_pivotals_commit_keeps_the_edit(self):
        self.go("news", "two\n")
        d = self.clone()
        git(d, "-c", "user.name=alice", "-c", "user.email=alice", "commit", "-qa", "--amend", "--no-edit")
        git(d, "push", "-q", "-f", "origin", "pivotal/news")
        self.check_kept()

    def test_an_edit_under_another_workflows_commit_is_kept(self):
        self.go("news", "two\n")
        d = self.clone()
        git(d, "-c", "user.name=alice", "-c", "user.email=alice", "commit", "-qam", "my edit")
        (d / "docs" / "b.md").write_text("x\n")
        git(d, "add", "docs/b.md")
        git(d, "-c", "user.name=bot", "-c", f"user.email={apply.BOT[1]}", "commit", "-qm", "format")
        git(d, "push", "-q", "origin", "pivotal/news")
        self.check_kept()


class Inbox(rel.Base):
    def test_a_pull_request_a_person_opened_does_not_prove_that_actions_may(self):
        self.gh = rel.Refused("prs")
        self.go("news", "two\n")
        self.gh.prs["pivotal/news"] = {"number": 9, "title": "t", "body": "", "user": {"login": "alice"}}
        self.go("after", run_id="2")
        self.assertIn("Actions may open pull requests", self.inbox())  # still asked for

    def test_a_removed_jobs_tickets_are_not_waiting(self):
        gone = {"gone": {"last_status": "ok", "tickets": {"12": {"p": 3, "s": "open", "f": 0, "g": 1}}}}
        self.assertNotIn("#12", apply.inbox(self.sp, gone, {}, [], "o/r", "u"))

    def test_a_landed_ticket_without_a_pull_request_links_the_page_that_opens_one(self):
        said = apply.issue_comment({"status": "ok", "landed": True, "job": "fix", "parent": 3, "gen": 1, "issue": 8,
                                    "compare": "https://github.com/o/r/compare/x"}, "https://x/run/1")
        self.assertNotIn("None", said)
        self.assertIn("https://github.com/o/r/compare/x", said)

    def test_a_long_list_of_missing_keys_is_still_a_setup_message(self):
        need = " or ".join(f"SOME_LONG_PROVIDER_NAME_{i}_API_KEY" for i in range(12))
        self.assertTrue(doctor.NEED.fullmatch(need))


class Merge(unittest.TestCase):
    def test_a_decoy_used_in_this_run_stops_the_other_legs_merge(self):
        r = Remote({"pivotal.toml": rel.TOML.replace('verify = "true"\n', 'verify = "true"\nauto = { paths = ["docs/**"] }\n'),
                    "docs/a.md": "one\n"})
        self.addCleanup(r.close)
        arts, legs = Path(tempfile.mkdtemp(dir=r.dir)), []
        base = git(r.checkout, "rev-parse", "HEAD").strip()
        for n, more in ((7, {"status": "failed", "decoy": True, "reason": run.DECOY}),
                        (8, {"status": "ok", "patch": True, "base": base, "verify": "pass", "verdict": "READY"})):
            leg = {"id": f"fix-{n}-1", "job": "fix", "issue": n}
            legs.append(leg)
            d = arts / f"out-{leg['id']}"
            d.mkdir()
            (d / "meta.json").write_text(json.dumps({"leg": leg["id"], "job": "fix", "kind": "agent", "issue": n, **more}))
        (r.checkout / "docs" / "a.md").write_text("two\n")
        (d / "patch.diff").write_text(git(r.checkout, "diff"))
        ap = apply.Apply(spec.load(r.checkout / "pivotal.toml", PINS), legs, arts, None, "o/r", r.url, "main",
                         "https://x/run/1", "1", "pivotal.yml", "", client=FakeGH({"alice": "admin"}))
        with contextlib.redirect_stdout(io.StringIO()):
            ms = ap.go()
        self.assertFalse(ms[1].get("merged"))
        self.assertIn("decoy", ms[1]["merge_note"])


class Reviewer(unittest.TestCase):
    def test_the_plan_reviewer_sees_every_ticket_or_is_told(self):
        most = [{"title": f"t{i}", "goal": "é\n" * 2000} for i in range(8)]
        data = agent.plan_review_data("goal", "plan", most)
        self.assertTrue(all(f'"title": "t{i}"' in data for i in range(8)))
        with mock.patch.object(agent, "MAX_TICKETS", 1000):
            self.assertIn("You see only the first 1,000", agent.plan_review_data("goal", "plan", most))


class Secrets(unittest.TestCase):
    def test_a_script_that_calls_models_but_names_none_still_needs_a_key(self):
        sp = spec.check({"jobs": {"s": {"run": "true", "every": "1d", "net": "models"},
                                  "a": {"agent": "omp", "issue": "a", "writes": ["a/**"], "verify": "true",
                                        "model": "groq/x", "review": "groq/x"}}}, PINS)
        self.assertTrue(run.missing_secrets(sp["jobs"]["s"], sp, {}))
        self.assertEqual(run.missing_secrets(sp["jobs"]["s"], sp, {"GROQ_API_KEY": "k"}), [])

    def test_a_secret_cut_in_two_does_not_reach_the_inbox(self):
        secret = "sk-" + "Q7" * 20
        line = f"url=https://x/?a={secret}&n=1 " + "error " * 700
        for k in range(len(line)):
            tail = line[k:k + 4000]
            if len(tail) < 4000:
                break
            self.assertNotIn("Q7Q7", run.last_words(tail, {"K": secret}))


if __name__ == "__main__":
    unittest.main()
