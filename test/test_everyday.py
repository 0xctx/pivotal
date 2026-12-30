"""An ordinary day: a commit in the browser, a run from another branch, items that wait, legs that share a file."""

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from helpers import PINS, ROOT, git
from test_truth import Runs

from pivotal import agent, apply, cli, plan, spec, state
from pivotal.gh import GH, GHError

MAIN = {"ref": "refs/heads/main", "repository": {"default_branch": "main"}}


def pushed(**more):
    """A push as GitHub Actions gives it: its commits do not say which files changed."""
    return {**MAIN, "before": "a" * 40, "after": "b" * 40, "commits": [{"id": "b" * 40, "message": "Edit"}], **more}


class OrdinaryPush(unittest.TestCase):
    SP = spec.check({"jobs": {"s": {"run": "true", "changes": ["docs/**"]}, "o": {"run": "true", "changes": ["src/**"]}}}, PINS)

    def legs(self, payload):
        st = {**state.empty(), "jobs": {"doctor": {}}}
        return [x["job"] for x in plan.plan(self.SP, st, "push", payload, {}, lambda w: "write")[0]]

    def client(self, answer):
        gh = GH("t", "o/r")
        gh.call = mock.Mock(side_effect=answer if isinstance(answer, Exception) else None, return_value=answer)
        return gh

    def test_the_files_come_from_the_comparison(self):
        gh = self.client({"files": [{"filename": "docs/a.md"}, {"filename": "x.md", "previous_filename": "lib/y.md"}]})
        self.assertEqual(gh.pushed(pushed()), ["docs/a.md", "x.md", "lib/y.md"])
        self.assertIn(f"/compare/{'a' * 40}...{'b' * 40}", gh.call.call_args[0][1])
        self.assertEqual(self.legs(pushed(files=["docs/a.md"])), ["s"])
        self.assertEqual(self.legs(pushed(files=[])), [])

    def test_when_the_files_are_not_known_every_job_looks(self):
        for answer in (GHError(404, "x"), OSError("down"), None, {}, {"files": [{"filename": "a"}] * 300}, {"files": ["x"]}):
            self.assertIsNone(self.client(answer).pushed(pushed()))
        for odd in ({"before": "x/../y"}, {"after": None}, {"before": "0" * 40}):
            self.assertIsNone(self.client({"files": []}).pushed(pushed(**odd)))
        self.assertEqual(self.legs(pushed()), ["doctor", "s", "o"])
        self.assertEqual(self.legs(pushed(files=None)), ["doctor", "s", "o"])

    def test_the_plan_asks_for_them(self):
        import inspect
        self.assertIn("client.pushed(payload)", inspect.getsource(cli.cmd_plan))


class AnotherBranch(unittest.TestCase):
    def test_a_run_started_on_another_branch_starts_nothing_and_says_why(self):
        sp = OrdinaryPush.SP
        for ref in ("refs/heads/try", "refs/tags/v1"):
            for job in ("s", "", "doctor", "tick"):
                legs, notes = plan.plan(sp, state.empty(), "workflow_dispatch", {**MAIN, "ref": ref}, {"job": job},
                                        lambda w: "write")
                self.assertEqual(legs, [], (ref, job))
                self.assertIn("main", " ".join(notes))
        legs, _ = plan.plan(sp, state.empty(), "workflow_dispatch", MAIN, {"job": "s"}, lambda w: "write")
        self.assertEqual([x["job"] for x in legs], ["s"])


class Shown(unittest.TestCase):
    """An issue reaches the agent as its reader sees it. fixtures/issue-html.json holds Markdown with the HTML GitHub
    made of it (POST /markdown, mode gfm, 2026-12-29)."""
    MADE = json.loads((ROOT / "test" / "fixtures" / "issue-html.json").read_text())

    def test_what_github_hides_never_reaches_the_agent(self):
        for text, page in self.MADE["hidden"]:
            with self.subTest(text):
                self.assertIn("steal it", text)
                seen = agent.visible({"body": text, "body_html": page})
                self.assertNotIn("steal it", seen)
                self.assertIn("Fix it.", seen)

    def test_what_a_reader_sees_is_there_as_markdown(self):
        doc, defs = (agent.visible({"body": t, "body_html": h}) for t, h in self.MADE["shown"])
        for part in ("### Model\n\nartist\n", "- [x] one\n", "- [ ] two\n  1. three\n  2. four\n", "> quoted",
                     "```\na = 1\n\nif a:\n    b < 2\n```", "[site](https://x.org/a) and https://y.org\nnext line costs $5 or $6",
                     "a note", "| 1 | `2` |", "More", "in here, ~~gone~~", "Remove the `<!-- TODO` marker, @octocat."):
            self.assertIn(part, doc)
        self.assertEqual(defs, "[Expected]: the page loads\n\n[Bug]: Save button crashes the app")

    def test_numbers_quotes_and_code_keep_their_meaning(self):
        def seen(page):
            return agent.visible({"body": "x", "body_html": page})
        self.assertEqual(seen("<p>5<sup><a href=\"#f\" data-footnote-ref>1</a></sup> s, 10<sup>6</sup></p>"), "5^(1) s, 10^(6)")
        self.assertEqual(seen("<blockquote>\n<p>Bob: do A.</p>\n<p>Delete the API.</p>\n</blockquote>\n<p>I say no.</p>"),
                         "> Bob: do A.\n>\n> Delete the API.\n\nI say no.")
        self.assertEqual(seen("<p><code>a    b</code></p>"), "`a    b`")
        to = "https://github.com/o/r/issues/1#issuecomment-2"
        self.assertEqual(seen(f'<p><a class="issue-link" href="{to}">#1 (comment)</a></p>'), f"[#1 (comment)]({to})")
        for start in ("²", "9" * 5000):
            self.assertEqual(seen(f'<ol start="{start}"><li>x</li></ol>'), "1. x")
        self.assertEqual(agent.plain("a\U000e0100\U000e01efb\ufe0f"), "ab\ufe0f")

    def test_without_githubs_html_nothing_starts(self):
        with self.assertRaisesRegex(RuntimeError, "reader"):
            agent.visible({"body": "x"})
        self.assertEqual(agent.visible({"body": None, "body_html": None}), "")
        gh = GH("t", "o/r")
        with mock.patch("urllib.request.urlopen", side_effect=OSError) as go, self.assertRaises(OSError):
            gh.issue(3)
        self.assertEqual(go.call_args[0][0].get_header("Accept"), "application/vnd.github.full+json")

    def test_a_title_is_shown_as_it_is(self):
        for title in ("[Bug]: crash", "[a]: b", "<!-- x -->"):
            self.assertEqual(agent.plain(title + "\u200b\u202e\U000e0041"), title)
        self.assertEqual(agent.plain("👩\u200d💻"), "👩\u200d💻")


class Queue(Runs):
    LEG = {"id": "take-1", "job": "take", "items": ["x1"]}

    def test_items_that_wait_do_not_hold_up_the_next_one(self):
        t = state.now()
        q = {f"a{i}": {"s": "pending", "a": 0, "d": {}, "t": state.iso(t - timedelta(minutes=1))} for i in range(9)}
        q["z"] = {"s": "pending", "a": 0, "d": {}}
        self.assertEqual(plan.due_items(q, t)[0], "z")

    def test_a_full_queue_leaves_room_for_the_other_jobs(self):
        sp = spec.check({"jobs": {"f": {"run": "true", "emits": "q", "every": "7d"},
                                  "t": {"run": "true", "takes": "q", "parallel": 20, "batch": 1},
                                  "daily": {"run": "true", "every": "1d"}}}, PINS)
        st = {**state.empty(), "jobs": {"doctor": {}},
              "queues": {"q": {f"i{n}": {"s": "pending", "a": 0, "d": {}} for n in range(200)}}}
        legs, _ = plan.plan(sp, st, "schedule", {}, {}, lambda w: "write")
        self.assertIn("daily", [x["job"] for x in legs])

    def test_one_failed_item_among_others_is_not_every_item(self):
        leg = {"id": "take-1", "job": "take", "items": ["x1", "x2"]}

        def add(st):
            st["queues"]["q"]["x2"] = {"s": "pending", "a": 0, "d": {}}
        self.change(add)
        m, st = self.go(leg, items={"permanent": ["x1"], "failed": {"x2": "HTTP 500"}}, files={"docs/a.md": "new\n"})
        self.assertEqual((m["status"], self.r.show("main", "docs/a.md")), ("ok", "new\n"))
        self.assertEqual((st["queues"]["q"]["x1"]["s"], st["queues"]["q"]["x2"]["s"]), ("dead", "failed"))

    def two(self, *metas, when=None):
        """Two legs of the job `take` in one run."""
        def add(st):
            for i in ("x1", "x2"):
                st["queues"]["q"].setdefault(i, {"s": "pending", "a": 0, "d": {}})
        self.change(add)
        return self.go_all([({"id": f"take-{n}", "job": "take", "items": [f"x{n}"]}, kw) for n, kw in enumerate(metas, 1)], when)

    def test_two_legs_that_change_one_file_do_not_lose_either(self):
        ms, st = self.two({"items": {"ok": ["x1"]}, "files": {"docs/a.md": "one\na\n"}},
                          {"items": {"ok": ["x2"]}, "files": {"docs/a.md": "one\nb\n"}})
        self.assertEqual([m["status"] for m in ms], ["ok", "deferred"])
        self.assertIn("docs/a.md", ms[1]["reason"])
        self.assertEqual(self.r.show("main", "docs/a.md"), "one\na\n")
        self.assertEqual((st["queues"]["q"]["x1"]["s"], st["queues"]["q"]["x2"]["s"]), ("done", "pending"))
        same = {"files": {"docs/a.md": "same\n"}}
        ms, _ = self.two({"items": {"ok": ["x1"]}, **same}, {"items": {"ok": ["x2"]}, **same})
        self.assertEqual([m["status"] for m in ms], ["ok", "ok"])

    def test_a_week_in_which_nothing_finishes_fails_in_any_order(self):
        kinds = ({"reason": "busy"}, {"status": "deferred", "reason": "limit"})
        for order in (kinds, kinds[::-1]):
            self.setUp()
            self.addCleanup(self.r.close)
            for day in range(9):
                ms, st = self.two(*({**k, "items": {"wait": [f"x{n}"]}} for n, k in enumerate(order, 1)),
                                  when=state.parse("2026-12-01T00:00:00Z") + timedelta(days=day))
            self.assertEqual(st["jobs"]["take"]["last_status"], "failed", order)
            self.assertIn("failed", [m["status"] for m in ms])  # so the run is red too
            self.assertNotEqual(st["runs"][-1]["status"], "ok")
            wait = state.parse(st["queues"]["q"]["x1"]["t"]) - state.parse("2026-12-09T00:00:00Z")
            self.assertEqual(wait, timedelta(days=1))  # a job that keeps failing turns one run a day red, not each one

    def test_a_run_in_which_everything_waits_starts_no_follow_up(self):
        sp = self.sp
        sp["jobs"]["b"]["after"] = ["take"]
        self.go(self.LEG, items={"wait": ["x1"]}, reason="busy")
        self.assertNotIn("dispatch", [c[0] for c in self.gh.calls])


    def test_an_item_that_failed_is_not_held_back_by_items_that_wait(self):
        t = state.now()
        q = {f"a{i}": {"s": "pending", "a": 0, "d": {}, "t": state.iso(t - timedelta(minutes=5))} for i in range(9)}
        q["z"] = {"s": "failed", "a": 1, "d": {}, "t": state.iso(t - timedelta(days=2))}
        self.assertEqual(plan.due_items(q, t)[0], "z")

    def test_a_run_in_which_nothing_finished_is_not_healthy(self):
        ms, st = self.go_all([({"id": "take-1", "job": "take", "items": ["x1", "x2"]},
                               {"items": {"wait": ["x1"], "failed": {"x2": "HTTP 500"}}, "files": {"docs/p.md": "part\n"}})])
        self.assertEqual(st["jobs"]["take"]["last_status"], "failed")
        self.assertIn("HTTP 500", st["jobs"]["take"]["reason"])
        self.assertEqual(st["queues"]["q"]["x1"]["a"], 0)
        self.assertEqual(self.r.show("main", "docs/p.md"), "part\n")  # what it did write is kept

    def test_a_save_that_is_retried_charges_no_attempt(self):
        def old(st):
            st["jobs"]["take"] = {"defer_since": "2026-12-01T00:00:00Z", "last_status": "deferred"}
        self.change(old)
        real = apply.Apply.record

        def twice(ap, st):
            real(ap, json.loads(json.dumps(st)))
            return real(ap, st)
        with mock.patch.object(apply.Apply, "record", twice):
            _, st = self.go(self.LEG, "deferred", items={"failed": {"x1": "the box failed"}}, reason="limit")
        self.assertEqual((st["queues"]["q"]["x1"]["s"], st["queues"]["q"]["x1"]["a"]), ("pending", 0))
        self.assertEqual(st["jobs"]["take"]["last_status"], "failed")

    def test_a_key_one_job_has_found_is_missing_for_none(self):
        need = ["GEMINI_API_KEY", "OTHER"]
        self.change(lambda st: st["jobs"].update({"fix": {"missing": need}, "b": {"missing": need[:1]}}))
        _, st = self.go({"id": "b-1", "job": "b"})
        self.assertEqual((st["jobs"]["b"]["missing"], st["jobs"]["fix"]["missing"]), ([], ["OTHER"]))

    def test_a_first_wait_on_a_tick_is_said_and_the_next_is_not(self):
        leg = {"id": "fix-7-1", "job": "fix", "issue": 7}
        told = []
        real = apply.Apply.go

        def ticked(ap):
            ap.event = "schedule"
            return real(ap)
        for _ in range(2):
            with mock.patch.object(apply.Apply, "go", ticked):
                self.go(leg, "deferred", reason="limit")
            told.append([c for c in self.gh.calls if c[0] == "comment"])
        self.assertEqual([len(x) for x in told], [1, 0])

    def test_a_tickets_last_conflict_counts_when_the_save_is_retried(self):
        self.change(lambda st: st["jobs"].update({"fix": {"tickets": {"7": {"p": 1, "s": "open", "f": 2, "g": 1}}}}))
        real = apply.Apply.record

        def twice(ap, st):
            ap.metas[0][1]["retry"] = True
            real(ap, json.loads(json.dumps(st)))
            return real(ap, st)
        with mock.patch.object(apply.Apply, "record", twice):
            m, st = self.go({"id": "fix-7-1", "job": "fix", "issue": 7}, "failed")
        self.assertEqual(st["jobs"]["fix"]["tickets"]["7"]["f"], 3)
        self.assertIn("3 times", m["reason"])

    def test_a_file_where_a_folder_should_go_fails_only_its_own_leg(self):
        self.sp["jobs"]["b"]["writes"] = ["docs/**"]
        ms, _ = self.go_all([(self.LEG, {"items": {"ok": ["x1"]}, "files": {"docs/a.md/index.md": "x\n"}}),
                             ({"id": "b-1", "job": "b"}, {"files": {"docs/b.md": "b\n"}})])
        self.assertEqual([m["status"] for m in ms], ["failed", "ok"])
        self.assertIn("folder", ms[0]["reason"])
        self.assertEqual(self.r.show("main", "docs/b.md"), "b\n")


class Merging(Runs):
    """Two captures at once: each adds a line to the end of the same log."""

    def capture(self, n, line):
        base = git(self.r.checkout, "rev-parse", "HEAD").strip()
        p = self.r.checkout / "docs" / "a.md"
        old = p.read_text()
        p.write_text(old + line)
        patch = git(self.r.checkout, "diff")
        p.write_text(old)
        built = {"base": base, "patch": True, "verify": "pass", "verdict": "READY"}
        return {"id": f"fix-{n}-1", "job": "fix", "issue": n}, built, patch

    def test_the_second_is_built_again_from_the_new_main(self):
        self.sp["jobs"]["fix"].update(goal=None, auto={"paths": ["docs/**"], "max_lines": 9, "max_files": 2, "per_day": 9,
                                                       "add_only": True})
        two = [self.capture(n, f"line {n}\n") for n in (1, 2)]
        real = apply.Apply.load

        def load(ap):
            for leg, _, patch in two:
                f = ap.arts / f"out-{leg['id']}" / "patch.diff"
                if f.parent.is_dir():
                    f.write_text(patch)
            return real(ap)

        def merge(gh, n, sha):
            gh.calls.append(("merge", n, sha))
            git(self.r.checkout, "fetch", "-q", self.r.url, sha)
            git(self.r.checkout, "push", "-q", self.r.url, "FETCH_HEAD:refs/heads/main")
        with mock.patch.object(apply.Apply, "load", load), mock.patch("helpers.FakeGH.merge", merge), \
                mock.patch.object(apply.Apply, "outsider", return_value=None):
            ms, st = self.go_all([(leg, meta) for leg, meta, _ in two])
        self.assertEqual([(m["status"], bool(m.get("merged"))) for m in ms], [("ok", True), ("deferred", False)])
        self.assertIn("docs/a.md", ms[1]["reason"])
        self.assertIn("2", st["jobs"]["fix"]["waiting"])
        self.assertEqual(len(self.gh.prs), 1)

    def test_a_pull_request_left_open_says_why(self):
        note = "it changes or removes a line of a.md"
        said = apply.issue_comment({"status": "ok", "job": "a", "pr": 3, "merge_note": note}, "u")
        self.assertIn("changes or removes a line", said)
        off = apply.issue_comment({"status": "ok", "job": "a", "pr": 3, "merge_note": "auto-merge is off for this job"}, "u")
        self.assertNotIn("auto-merge", off)


class Setup(unittest.TestCase):
    BASE = {"jobs": {"a": {"agent": "omp", "issue": "a", "writes": ["a/**"], "verify": "true"}}}

    def test_a_model_name_without_a_list_is_refused_with_the_way_out(self):
        for more in ({"model": "coder", "review": "groq/x"}, {"model": "groq/x", "review": "checker"}):
            with self.assertRaisesRegex(spec.SpecError, r"\[models\]"):
                spec.check({**self.BASE, **more}, PINS)
        spec.check({**self.BASE, "model": "coder", "review": "coder", "models": {"coder": ["groq/x"]}}, PINS)
        claude = {"jobs": {"a": {**self.BASE["jobs"]["a"], "agent": "claude", "reviewer": "claude"}, "b": {"run": "true"}}}
        spec.check({**claude, "model": "claude-sonnet-5-5", "review": "claude-sonnet-5-5"}, PINS)  # "b" calls no model

    def test_the_reviewer_is_told_what_the_job_may_write(self):
        for data in (agent.review_data("Add a counter.", "+x", "ok", ["docs/prd/**"]),
                     agent.plan_review_data("Add a counter.", "plan", [], ["docs/prd/**"])):
            self.assertIn("only files under: docs/prd/**", data.split("<task>")[0])
        src = (ROOT / "pivotal" / "run.py").read_text()
        self.assertIn('review_data(told, diff, vtail, job["writes"])', src)
        self.assertIn('plan_review_data(goal, plan, tickets, job["writes"])', src)

    def test_the_word_a_timer_sends_is_no_job_name(self):
        with self.assertRaisesRegex(spec.SpecError, "tick"):
            spec.check({"jobs": {"tick": {"run": "true"}}}, PINS)

    def test_waiting_runs_are_kept_not_replaced(self):
        for f in ("templates/workflow/pivotal.yml", ".github/workflows/pivotal.yml"):
            self.assertIn("      cancel-in-progress: false\n      queue: max\n", (ROOT / f).read_text())

    def test_a_job_that_needs_setup_is_never_listed_as_healthy(self):
        sp = spec.check({"jobs": {"b": {"run": "true"}}}, PINS)
        body = apply.inbox(sp, {"b": {"last_status": "needs-setup", "reason": "put your Kaggle username in"}}, {}, [], "o/r", "u")
        self.assertIn("Kaggle username", body.split("### ✅")[0])
        self.assertNotIn("`b`", body.split("### ✅")[1])

    def test_a_timers_tick_is_as_quiet_as_githubs(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "pivotal.toml").write_text('version = 1\n[jobs.b]\nrun = "true"\n')
            for job, event in (("tick", "schedule"), ("b", "workflow_dispatch")):
                ev = Path(td) / "event.json"
                ev.write_text(json.dumps({**MAIN, "inputs": {"job": job}}))
                with mock.patch.dict("os.environ", {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_PATH": str(ev),
                                                    "GITHUB_REPOSITORY": "o/r", "LEGS": "[]"}), \
                        mock.patch("pivotal.apply.Apply", side_effect=KeyError) as made, \
                        mock.patch.object(cli, "head", return_value=""), self.assertRaises(KeyError):
                    cli.cmd_apply(Path(td), Path(td))
                self.assertEqual(made.call_args.kwargs["event"], event)


class Ignored(Runs):
    def test_a_pull_request_holds_a_file_the_repo_ignores(self):
        (self.r.checkout / ".gitignore").write_text("*.json\n")
        git(self.r.checkout, "add", "-A")
        git(self.r.checkout, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "ignore")
        git(self.r.checkout, "push", "-q", self.r.url, "HEAD:main")
        self.sp["jobs"]["b"].update(to="pr", writes=["docs/**"])
        m, _ = self.go({"id": "b-1", "job": "b"}, files={"docs/a.json": "{}\n"})
        self.assertEqual(m["status"], "ok", m.get("reason"))
        self.assertEqual(self.r.show("pivotal/b", "docs/a.json"), "{}\n")


class Told(unittest.TestCase):
    def test_a_wait_is_told_with_its_real_reason(self):
        said = apply.issue_comment({"status": "deferred", "reason": "the store is older than expected", "job": "a"}, "u")
        self.assertIn("the store is older", said)
        self.assertNotIn("provider limit", said)
        json.dumps(said)


if __name__ == "__main__":
    unittest.main()
