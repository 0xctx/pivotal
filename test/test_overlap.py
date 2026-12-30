"""Work that overlaps or is refused half way: main moved during a run, a key is missing, a box prints odd bytes."""

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import test_reliability as rel
from helpers import PINS, ROOT, FakeGH, git
from test_fleet import Base as Fleet
from test_truth import Runs

from pivotal import agent, apply, box, plan, spec, state
from pivotal.gh import GHError


class MainMoved(Runs):
    """A script job started from one commit; someone pushed another before its files were written back."""
    LEG = {"id": "take-1", "job": "take", "items": ["x1"]}

    def push(self, name, text):
        git(self.r.checkout, "pull", "-q", "origin", "main")
        (self.r.checkout / name).write_text(text)
        git(self.r.checkout, "add", "-A")
        git(self.r.checkout, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "mine")
        git(self.r.checkout, "push", "-q", self.r.url, "HEAD:main")

    def start(self):
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.r.checkout, capture_output=True, text=True, check=True)
        return out.stdout.strip()

    def go_from(self, base, **kw):
        real = apply.Apply
        with mock.patch.object(apply, "Apply", lambda *a, **k: real(*a, base=base, **k)):
            return self.go(self.LEG, items={"ok": ["x1"]}, **kw)

    def test_a_newer_edit_is_kept_and_the_job_tries_again(self):
        base = self.start()
        self.push("docs/a.md", "a person's fix\n")
        m, st = self.go_from(base, files={"docs/a.md": "one\nauto\n"})
        self.assertEqual(self.r.show("main", "docs/a.md"), "a person's fix\n")
        self.assertEqual((m["status"], st["queues"]["q"]["x1"]["s"], st["queues"]["q"]["x1"]["a"]), ("deferred", "pending", 0))
        self.assertIn("docs/a.md", m["reason"])

    def test_a_newer_edit_elsewhere_changes_nothing(self):
        base = self.start()
        self.push("docs/b.md", "a person's page\n")
        m, _ = self.go_from(base, files={"docs/a.md": "auto\n"})
        self.assertEqual((m["status"], self.r.show("main", "docs/a.md"), self.r.show("main", "docs/b.md")),
                         ("ok", "auto\n", "a person's page\n"))

    def test_every_job_works_on_the_commit_the_plan_read(self):
        flow = (ROOT / ".github" / "workflows" / "engine.yml").read_text()
        parts = flow.split("          path: repo\n")
        self.assertIn("ref: ${{ github.ref }} ", parts[0].rsplit("- uses:", 1)[1])
        for before in parts[1:-1]:
            self.assertIn("ref: ${{ needs.plan.outputs.sha }}\n", before.rsplit("- uses:", 1)[1])

    def test_a_file_the_repo_ignores_is_still_saved(self):
        self.push(".gitignore", "*.json\n")
        self.go(self.LEG, items={"ok": ["x1"]}, files={"docs/n.json": "{}"})
        self.assertEqual(self.r.show("main", "docs/n.json"), "{}")


class Items(Runs):
    LEG = {"id": "take-1", "job": "take", "items": ["x1"]}

    def dead(self):
        def kill(st):
            st["queues"]["q"]["x1"] = {"s": "dead", "a": 3, "d": {}, "e": "HTTP 500"}
        state.transact(self.r.url, None, kill, self.sp["jobs"])

    def test_a_missing_key_costs_no_attempt(self):
        for _ in range(4):
            _, st = self.go(self.LEG, "needs-setup", reason="add the secret X", items={})
        self.assertEqual((st["queues"]["q"]["x1"]["s"], st["queues"]["q"]["x1"]["a"]), ("pending", 0))

    def test_a_dead_item_tried_by_hand_that_meets_a_limit_is_tried_again(self):
        self.dead()
        _, st = self.go(self.LEG, "deferred", reason="limit", items={"failed": {"x1": "limit"}})
        self.assertEqual([x["items"] for x in self.tick(st, "take", hours=8)], [["x1"]])

    def test_a_run_by_hand_takes_dead_items_first(self):
        q = {f"n{i}": {"s": "pending", "a": 0, "d": {}} for i in range(9)}
        q["old"] = {"s": "dead", "a": 3, "d": {}, "e": "x"}
        self.assertEqual(plan.due_items(q, state.now(), by_hand=True)[0], "old")
        self.assertNotIn("old", plan.due_items(q, state.now()))

    def test_an_error_that_reads_permanent_is_not_taken_for_the_scripts_word(self):
        for _ in range(3):
            _, st = self.go(self.LEG, items={"failed": {"x1": "permanent"}})
        self.assertIn("x1", apply.inbox(self.sp, st["jobs"], {}, [], "o/r", "u", st["queues"]))

    def test_the_dashboard_does_not_ask_for_a_person_over_items_given_up_on_purpose(self):
        st = {**state.empty(), "jobs": {"take": {}}, "queues": {"q": {
            "a": {"s": "dead", "a": 1, "d": {}, "e": "permanent"}, "b": {"s": "dead", "a": 3, "d": {}, "e": "x"}}}}
        self.assertEqual(state.summary(st, self.sp["jobs"])["jobs"]["take"]["queue"]["dead"], 1)

    def test_news_of_a_dead_item_is_said_once_when_the_save_is_retried(self):
        ap = apply.Apply(self.sp, [], self.r.dir, None, "o/r", self.r.url, "main", "u", "1", "p.yml", "", client=FakeGH())
        ap.store_status = ap.store_seq = ""
        ap.metas = [(self.LEG, {"job": "take", "status": "failed", "items": {"failed": {"x1": "e"}}, "_dir": "x"})]
        for _ in range(2):
            st = {**state.empty(), "queues": {"q": {"x1": {"s": "failed", "a": 2, "d": {}}}}}
            ap.record(st)
        self.assertEqual(len([n for n in ap.notes if "is dead" in n]), 1)


class Merging(unittest.TestCase):
    def test_a_file_git_cannot_count_is_not_merged(self):
        d = Path(tempfile.mkdtemp())
        git(d, "init", "-q")
        (d / ".gitattributes").write_text("*.md -diff\n")
        (d / "a.md").write_text("x\n")
        git(d, "add", "-A")
        git(d, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "s")
        (d / "a.md").write_text("line\n" * 50000)
        git(d, "add", "-A")
        changes, lines = state.changes_of(lambda *a: state.git(d, *a).stdout, "HEAD")
        job = {"auto": {"paths": ["*.md"], "max_files": 5, "max_lines": 200, "per_day": 5}}
        ok, why = apply.may_merge(job, {"verify": "pass", "verdict": "READY"}, changes, lines, {}, "")
        self.assertFalse(ok)
        self.assertIn("a.md", why)

    def test_instruction_and_owner_files_are_protected_in_any_folder(self):
        for p in ("docs/AGENTS.md", "a/b/CLAUDE.md", "docs/CODEOWNERS", "AGENTS.md", "x/.gitattributes"):
            self.assertTrue(spec.protected(p), p)
        self.assertFalse(spec.protected("docs/agents.md.txt"))


class Tickets(Fleet):
    def test_a_refusal_while_filing_does_not_block_the_next_plan(self):
        real, calls = self.gh.open_issue, []

        def refuse(*a):
            calls.append(a)
            if len(calls) == 2:
                raise GHError(403, "secondary rate limit")
            return real(*a)
        with mock.patch.object(self.gh, "open_issue", refuse):
            with self.assertRaises(AssertionError):
                self.file()
        shutil.rmtree(self.arts / "out-build-7-1")
        d = self.remote.checkout
        git(d, "pull", "-q", "origin", "main")
        (d / "new.md").write_text("x")
        git(d, "add", "-A")
        git(d, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "more")
        git(d, "push", "-q", self.remote.url, "HEAD:main")
        self.assertEqual(len(self.file()), 2)

    def test_an_old_ticket_that_is_gone_does_not_lose_the_new_ones(self):
        self.file()
        with mock.patch.object(self.gh, "comment", side_effect=GHError(410, "gone")):
            self.file()
        tickets = state.read(self.remote.url, None)["jobs"]["build"]["tickets"]
        self.assertEqual({t["g"] for t in tickets.values()}, {2})


class AfterTheSave(rel.Base):
    def test_a_refused_follow_up_still_publishes_the_site(self):
        with mock.patch.object(apply.Apply, "chain", side_effect=GHError(502, "bad gateway")):
            self.go("site", pages=True)
        self.assertTrue(self.ap.pages_leg)

    def test_a_malformed_webhook_ends_nothing(self):
        for url in ("https://ntfy.sh/my topic", "https://ntfy.sh/tëst"):
            with contextlib.redirect_stdout(io.StringIO()) as said:
                apply.notify(url, "news")
            self.assertIn("not sent", said.getvalue())


class Boxes(unittest.TestCase):
    def test_bytes_that_are_not_text_do_not_fail_the_leg(self):
        d = Path(tempfile.mkdtemp())
        (d / "docker").write_text("#!/bin/sh\nprintf 'caf\\351 ok'\n")
        (d / "docker").chmod(0o755 | stat.S_IXUSR)
        with mock.patch.dict(os.environ, {"PATH": f"{d}:{os.environ['PATH']}"}):
            self.assertIn("ok", box.docker("run").stdout)

    def test_the_host_does_not_follow_a_link_the_agent_left(self):
        d = Path(tempfile.mkdtemp())
        (d / "real").write_text(json.dumps({"type": "result", "result": "secret"}))
        (d / "stream.jsonl").symlink_to(d / "real")
        self.assertEqual(agent.claude_stream(d / "stream.jsonl", []), ("", ""))


class Specs(unittest.TestCase):
    def test_a_job_that_starts_with_nothing_to_work_on_is_refused(self):
        a = {"agent": "omp", "issue": "a", "writes": ["a/**"], "verify": "true", "model": "groq/x", "review": "groq/x"}
        for extra in ({"every": "1d"}, {"changes": ["docs/**"]}, {"after": "s"}):
            with self.subTest(extra), self.assertRaisesRegex(spec.SpecError, "goal"):
                spec.check({"jobs": {"a": {**a, **extra}, "s": {"run": "true", "every": "1d"}}}, PINS)
        for extra in ({"changes": ["docs/**"]}, {"after": "s"}):
            with self.subTest(extra), self.assertRaisesRegex(spec.SpecError, "queue"):
                spec.check({"jobs": {"s": {"run": "true", "emits": "q", "every": "1d"},
                                     "t": {"run": "true", "takes": "q", **extra}}}, PINS)

    def test_an_issue_number_may_carry_its_hash(self):
        sp = spec.check({"jobs": {"a": {"agent": "omp", "issue": "a", "goal": "g.md", "writes": ["a/**"], "verify": "true",
                                        "model": "groq/x", "review": "groq/x"}}}, PINS)
        legs, _ = plan.plan(sp, {**state.empty(), "jobs": {"doctor": {}}}, "workflow_dispatch", {}, {"job": "a", "issue": "#12"},
                            lambda w: "write", state.now() + timedelta(0))
        self.assertEqual([x.get("issue") for x in legs], [12])


if __name__ == "__main__":
    unittest.main()
