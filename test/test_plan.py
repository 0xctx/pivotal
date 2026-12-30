"""plan: what each event starts, who may start it, and how queues batch."""

import unittest
from datetime import timedelta

from helpers import PINS, ROOT

from pivotal import plan, spec, state

T = state.parse("2026-12-10T12:17:00Z")
SP = spec.check({"model": "groq/x", "review": "gemini/y", "jobs": {
    "pull": {"run": "x", "every": "6h", "writes": ["data/**"]},
    "feed": {"run": "x", "every": "1h", "emits": "videos"},
    "transcribe": {"run": "x", "takes": "videos", "batch": 2, "parallel": 2},
    "fix": {"agent": "omp", "issue": "pivotal", "writes": ["**"], "verify": "true"},
}}, PINS)


def st(**jobs):
    """An established repo's state: its first-run setup check is done (test_doctor covers that check)."""
    s = state.empty()
    s["jobs"] = {"doctor": {"last_end": "2026-12-01T00:00:00Z"}, **jobs}
    return s


def perm(table):
    return lambda login: table.get(login, "none")


def labeled(sender="alice", author="alice", label="pivotal", sender_type="User"):
    return {"action": "labeled", "label": {"name": label}, "sender": {"login": sender, "type": sender_type},
            "issue": {"number": 7, "user": {"login": author}, "labels": [{"name": label}]}}


class Plan(unittest.TestCase):
    def test_schedule_due_and_not_due(self):
        legs, _ = plan.plan(SP, st(), "schedule", {}, {}, perm({}), T)
        self.assertEqual({leg["job"] for leg in legs}, {"pull", "feed"})
        recent = st(pull={"last_start": state.iso(T - timedelta(hours=2))},
                    feed={"last_start": state.iso(T - timedelta(minutes=55))})
        legs, _ = plan.plan(SP, recent, "schedule", {}, {}, perm({}), T)
        self.assertEqual([leg["job"] for leg in legs], ["feed"])  # inside the 10-minute tolerance

    def test_late_tick_is_noted(self):
        late = st(pull={"last_start": state.iso(T - timedelta(hours=9))}, feed={"last_start": state.iso(T)})
        _, notes = plan.plan(SP, late, "schedule", {}, {}, perm({}), T)
        self.assertTrue(any("pull" in n and "3 h" in n and "guide.md#schedule" in n for n in notes), notes)
        on_time = st(pull={"last_start": state.iso(T - timedelta(hours=6, minutes=30))}, feed={"last_start": state.iso(T)})
        _, notes = plan.plan(SP, on_time, "schedule", {}, {}, perm({}), T)
        self.assertFalse(any("late" in n for n in notes), notes)

    def test_engine_drift_is_refused(self):
        a, b = "a" * 40, "b" * 40
        caller = "    uses: 0xctx/pivotal/.github/workflows/engine.yml@{}\n    with:\n      engine_ref: {}\n"
        self.assertEqual(plan.engine_drift(caller.format(a, a)), "")
        for quoted in (f'"{a}"', f"'{a}'"):  # the same YAML value, quoted
            self.assertEqual(plan.engine_drift(caller.format(a, quoted)), "")
        self.assertIn(f"set engine_ref to {a}", plan.engine_drift(caller.format(a, b)))
        self.assertIn("engine_ref", plan.engine_drift("uses: 0xctx/pivotal/.github/workflows/engine.yml@" + a))
        local = "    uses: ./.github/workflows/engine.yml\n    with:\n      engine_ref: ${{ github.sha }}\n"
        self.assertEqual(plan.engine_drift(local), "")
        commented = caller.format(a + "  # v1 # zizmor: ignore[x]", a + "  # the same")
        self.assertEqual(plan.engine_drift(commented), "")  # a comment after either line changes nothing
        own = (ROOT / ".github" / "workflows" / "pivotal.yml").read_text()
        self.assertEqual(plan.engine_drift(own), "")  # the engine's own caller runs

    def test_waiting_after_a_limit(self):
        s = st(pull={"next_try": state.iso(T + timedelta(minutes=30))})
        legs, _ = plan.plan(SP, s, "schedule", {}, {}, perm({}), T)
        self.assertNotIn("pull", [leg["job"] for leg in legs])

    def test_queue_batches_and_backoff(self):
        s = st(pull={"last_start": state.iso(T)}, feed={"last_start": state.iso(T)})
        s["queues"]["videos"] = {f"v{i}": {"s": "pending", "a": 0} for i in range(7)}
        s["queues"]["videos"]["v5"] = {"s": "failed", "a": 1, "t": state.iso(T + timedelta(hours=1))}
        s["queues"]["videos"]["v6"] = {"s": "done", "a": 1}
        legs, _ = plan.plan(SP, s, "schedule", {}, {}, perm({}), T)
        self.assertEqual([leg["items"] for leg in legs], [["v0", "v1"], ["v2", "v3"]])
        self.assertEqual([leg["id"] for leg in legs], ["transcribe-1", "transcribe-2"])

    def test_issue_label_needs_writers(self):
        writers = perm({"alice": "write", "bob": "read"})
        legs, _ = plan.plan(SP, st(), "issues", labeled(), {}, writers, T)
        self.assertEqual(legs, [{"job": "fix", "issue": 7, "id": "fix-7-1"}])
        self.assertEqual(plan.plan(SP, st(), "issues", labeled(sender="bob"), {}, writers, T)[0], [])
        self.assertEqual(plan.plan(SP, st(), "issues", labeled(author="bob"), {}, writers, T)[0], [])
        self.assertEqual(plan.plan(SP, st(), "issues", labeled(sender_type="Bot"), {}, writers, T)[0], [])
        self.assertEqual(plan.plan(SP, st(), "issues", labeled(label="other"), {}, writers, T)[0], [])

    def test_permission_error_starts_nothing(self):
        def broken(login):
            raise OSError("api down")
        self.assertEqual(plan.plan(SP, st(), "issues", labeled(), {}, broken, T)[0], [])

    def test_comment(self):
        p = labeled()
        p["comment"] = {"body": "/pivotal", "created_at": "2026-12-11T10:00:00Z"}
        legs, _ = plan.plan(SP, st(), "issue_comment", p, {}, perm({"alice": "admin"}), T)
        self.assertEqual([leg["job"] for leg in legs], ["fix"])
        self.assertEqual(legs[0]["since"], "2026-12-11T10:00:00Z")
        self.assertNotIn("outsider", legs[0])
        p["comment"] = {"body": "looks good"}
        self.assertEqual(plan.plan(SP, st(), "issue_comment", p, {}, perm({"alice": "admin"}), T)[0], [])
        p["comment"] = {"body": "/pivotal"}
        p["issue"]["pull_request"] = {}
        self.assertEqual(plan.plan(SP, st(), "issue_comment", p, {}, perm({"alice": "admin"}), T)[0], [])

    def test_the_inbox_issue_is_never_a_task(self):
        # the inbox carries the label "pivotal", which the starter's factory job also listens for
        p = labeled()
        p["issue"]["title"] = "🧭 Pivotal inbox"
        p["comment"] = {"body": "/pivotal", "created_at": "2026-12-11T10:00:00Z"}
        self.assertEqual(plan.plan(SP, st(), "issue_comment", p, {}, perm({"alice": "admin"}), T)[0], [])
        del p["comment"]
        self.assertEqual(plan.plan(SP, st(), "issues", p, {}, perm({"alice": "admin"}), T)[0], [])
        from pivotal import doctor
        self.assertEqual(plan.INBOX, doctor.TITLE)

    def test_comment_on_an_outsiders_issue(self):
        p = labeled(author="stranger")
        p["comment"] = {"body": "/pivotal", "created_at": "2026-12-11T10:00:00Z"}
        legs, _ = plan.plan(SP, st(), "issue_comment", p, {}, perm({"alice": "admin"}), T)
        self.assertEqual((legs[0]["issue"], legs[0]["since"]), (p["issue"]["number"], "2026-12-11T10:00:00Z"))
        # a writer may build it; apply asks GitHub about the author before any merge (test_fleet.Outsiders)
        p["comment"] = {"body": "/pivotal"}  # no time: fail closed
        self.assertEqual(plan.plan(SP, st(), "issue_comment", p, {}, perm({"alice": "admin"}), T)[0], [])
        p = labeled(author="stranger")
        legs, _ = plan.plan(SP, st(), "issues", p, {}, perm({"alice": "admin"}), T)
        self.assertEqual(legs, [])  # a label still needs a writer as the author

    def test_issue_form_picks_a_model_from_the_choices(self):
        sp = spec.check({"model": "artist", "review": "gemini/y", "models": {
            "artist": ["gemini/gemini-3.8-flash"], "wild": ["openrouter/qwen/qwen3-coder:free"]}, "jobs": {
            "game": {"agent": "omp", "issue": "game", "choose": ["artist", "wild"], "writes": ["games/**"],
                     "verify": "true"}}}, PINS)
        p = labeled(label="game")
        p["issue"]["body"] = "### Game idea\n\nA snake that is a train\n\n### Model\n\nwild\n\n### Style\n\nneon"
        legs, _ = plan.plan(sp, st(), "issues", p, {}, perm({"alice": "admin"}), T)
        self.assertEqual(legs[0]["model"], "wild")
        for body in ("### Model\n\nwild; rm -rf /", "### Model\n\nanthropic/claude", "Model: wild"):
            p["issue"]["body"] = body
            legs, _ = plan.plan(sp, st(), "issues", p, {}, perm({"alice": "admin"}), T)
            self.assertNotIn("model", legs[0], body)

    def test_push_to_default_branch_runs_jobs_whose_paths_changed(self):
        sp = spec.check({"model": "groq/x", "review": "gemini/y", "jobs": {
            "gallery": {"run": "x", "changes": ["games/**"], "pages": "_site"},
            "other": {"run": "x", "changes": ["docs/**"]}}}, PINS)
        p = {"ref": "refs/heads/main", "repository": {"default_branch": "main"},
             "commits": [{}], "files": ["games/snake/index.html"]}
        legs, _ = plan.plan(sp, st(), "push", p, {}, perm({}), T)
        self.assertEqual([x["job"] for x in legs], ["gallery"])
        self.assertEqual(plan.plan(sp, st(), "push", {**p, "ref": "refs/heads/feature"}, {}, perm({}), T)[0], [])
        legs, _ = plan.plan(sp, st(), "push", {**p, "commits": [], "forced": True}, {}, perm({}), T)
        # a forced push may have changed anything, pivotal.toml included, so the setup check runs too
        self.assertEqual(sorted(x["job"] for x in legs), ["doctor", "gallery", "other"])

    def test_first_run_publishes_every_site(self):
        sp = spec.check({"jobs": {"readme-site": {"run": "x", "changes": ["README.md"], "pages": "_site"},
                                  "other": {"run": "x", "changes": ["docs/**"]}}}, PINS)
        created = {"ref": "refs/heads/main", "repository": {"default_branch": "main"}, "created": True,
                   "before": "0" * 40, "commits": [{"id": "a"}]}
        legs, _ = plan.plan(sp, st(), "push", created, {}, perm({}), T)  # it may change pivotal.toml too
        self.assertEqual(sorted(x["job"] for x in legs), ["doctor", "other", "readme-site"])
        zero = {**created, "created": False}
        self.assertEqual(sorted(x["job"] for x in plan.plan(sp, st(), "push", zero, {}, perm({}), T)[0]),
                         ["doctor", "other", "readme-site"])
        legs, _ = plan.plan(sp, state.empty(), "schedule", {}, {}, perm({}), T)
        self.assertEqual([x["job"] for x in legs], ["doctor", "readme-site"])
        legs, _ = plan.plan(sp, st(**{"readme-site": {"last_status": "ok"}}), "schedule", {}, {}, perm({}), T)
        self.assertEqual(legs, [])

    def test_a_weekly_job_that_waited_for_a_key_is_tried_again_the_next_day_not_the_next_week(self):
        sp = {"jobs": {"now": {"every": "7d"}, "often": {"every": "6h"}}}
        ago = lambda h: state.iso(T - timedelta(hours=h))  # noqa: E731
        lacked = {"last_start": ago(25), "last_status": "needs-setup"}
        self.assertTrue(plan.due_every(sp["jobs"]["now"], lacked, T))
        self.assertFalse(plan.due_every(sp["jobs"]["now"], {**lacked, "last_start": ago(5)}, T))
        self.assertFalse(plan.due_every(sp["jobs"]["now"], {**lacked, "last_status": "ok"}, T))
        self.assertTrue(plan.due_every(sp["jobs"]["often"], {**lacked, "last_start": ago(7)}, T))

    def test_pages_off_builds_but_does_not_deploy(self):
        self.assertEqual(plan.deploy(True, True), (True, ""))
        self.assertEqual(plan.deploy(True, None), (True, ""))  # unreadable: try, and a failed deploy says so
        on, note = plan.deploy(True, False, ["readme-site"])
        self.assertIn("run the job readme-site", note)  # a blank run would not plan it again
        self.assertFalse(on)
        self.assertIn("Settings > Pages", note)
        self.assertEqual(plan.deploy(False, False), (False, ""))

    def test_dispatch(self):
        legs, _ = plan.plan(SP, st(), "workflow_dispatch", {}, {"job": "pull"}, perm({}), T)
        self.assertEqual([leg["job"] for leg in legs], ["pull"])
        legs, _ = plan.plan(SP, st(), "workflow_dispatch", {}, {"job": "fix", "issue": "12", "model": "gemini/z"}, perm({}), T)
        self.assertEqual(legs, [{"job": "fix", "issue": 12, "model": "gemini/z", "id": "fix-12-1"}])
        legs, notes = plan.plan(SP, st(), "workflow_dispatch", {}, {"job": "fix", "model": "bad model;rm"}, perm({}), T)
        self.assertEqual(legs, [])
        legs, notes = plan.plan(SP, st(), "workflow_dispatch", {}, {"job": "nope"}, perm({}), T)
        self.assertEqual(legs, [])

    def test_deferred_issue_retries_on_tick(self):
        s = st(pull={"last_start": state.iso(T)}, feed={"last_start": state.iso(T)},
               fix={"waiting": {"7": state.iso(T - timedelta(minutes=1)), "8": state.iso(T + timedelta(hours=1))}})
        legs, _ = plan.plan(SP, s, "schedule", {}, {}, perm({}), T)
        self.assertEqual([(leg["job"], leg.get("issue")) for leg in legs], [("fix", 7)])


if __name__ == "__main__":
    unittest.main()
