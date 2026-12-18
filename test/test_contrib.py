"""Agent work on someone else's public repo (target = "upstream"): planned against a pinned upstream commit, built on
it, and pushed only to your own fork, with a compare link on your control issue. Nothing is ever posted upstream."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import PINS, FakeGH, Remote, git

from pivotal import apply, spec, upstream
from pivotal import plan as planmod
from pivotal import state as statemod

SHA = "a" * 40
JOB = {"agent": "omp", "model": "gemini/gemini-3.8-flash", "review": "groq/openai/gpt-oss-120b", "issue": "contrib",
       "target": "upstream", "writes": ["**"]}
BODY = "### Upstream repository\n\nsomeone/tool\n\n### Upstream issue number\n\n42\n\n### Notes\n\nkeep it small"


def sp(**job):
    return spec.check({"jobs": {"contrib": {**JOB, **job}}}, PINS)


def facts(**kw):
    return {"repo": {"archived": False, "default_branch": "main", "fork": False, "private": False},
            "issue": {"state": "open", "assignees": [], "pull_request": None}, "sha": SHA, **kw}


def labeled(body=BODY):
    return {"action": "labeled", "label": {"name": "contrib"}, "sender": {"login": "alice", "type": "User"},
            "issue": {"number": 7, "body": body, "user": {"login": "alice"}, "labels": [{"name": "contrib"}]}}


class Spec(unittest.TestCase):
    def test_a_target_job_needs_an_issue_label_and_caps_its_week(self):
        job = sp()["jobs"]["contrib"]
        self.assertEqual((job["target"], job["per_week"], job.get("verify")), ("upstream", 5, None))
        self.assertEqual(sp(per_week=2)["jobs"]["contrib"]["per_week"], 2)
        for bad in ({"per_week": 6}, {"per_week": 0}, {"goal": "g.md"}, {"auto": {"paths": ["**"]}},
                    {"plan": True}, {"store": "read"}, {"target": "anything"}, {"every": "1d"},
                    {"changes": ["src/**"]}):
            with self.subTest(bad), self.assertRaises(spec.SpecError):
                sp(**bad)
        with self.assertRaises(spec.SpecError):  # no issue label
            spec.check({"jobs": {"x": {**{k: v for k, v in JOB.items() if k != "issue"}, "goal": "g.md"}}}, PINS)
        with self.assertRaises(spec.SpecError):
            spec.check({"jobs": {"x": {**{k: v for k, v in JOB.items() if k != "target"}, "per_week": 2,
                                       "verify": "true"}}}, PINS)  # per_week is only for target jobs


class Doctor(unittest.TestCase):
    def test_a_target_job_does_not_ask_for_the_pull_request_setting(self):
        # it pushes a branch to your fork and opens no pull request in the control repo
        from pivotal import doctor
        self.assertNotIn("pull_requests", doctor.wanted(sp()))
        both = sp()
        both["jobs"]["fix"] = {"kind": "agent"}  # an ordinary agent job beside it still needs the setting
        self.assertIn("pull_requests", doctor.wanted(both))


class Fields(unittest.TestCase):
    def test_the_form_fields_are_read_strictly(self):
        self.assertEqual(upstream.fields(BODY), ("someone/tool", 42))
        for body in (BODY.replace("someone/tool", "https://github.com/someone/tool"),
                     BODY.replace("someone/tool", "someone/tool#42"), BODY.replace("42", "4 2"),
                     BODY.replace("42", "0"), "", "### Upstream repository\n\nsomeone/tool"):
            self.assertIsNone(upstream.fields(body), body)


class Plan(unittest.TestCase):
    def legs(self, reader, st=None, payload=None, event="issues"):
        st = st or statemod.empty()
        return planmod.plan(sp(), st, event, payload or labeled(), {}, lambda login: "admin",
                            t=statemod.parse("2026-12-18T10:00:00Z"), upstream=reader)

    def test_a_writer_labels_the_control_issue_and_the_leg_pins_the_upstream_commit(self):
        asked = []
        legs, notes = self.legs(lambda repo, n: asked.append((repo, n)) or facts())
        self.assertEqual(asked, [("someone/tool", 42)])
        self.assertEqual(legs[0]["target"], {"repo": "someone/tool", "issue": 42, "sha": SHA, "branch": "main"})
        self.assertEqual((legs[0]["issue"], notes), (7, []))

    def test_a_closed_assigned_archived_or_unreadable_target_starts_nothing(self):
        def boom(repo, n):
            raise OSError("rate limited")
        for reader, why in (
                (lambda r, n: facts(issue={"state": "closed", "assignees": []}), "not open"),
                (lambda r, n: facts(issue={"state": "open", "assignees": [{"login": "bob"}]}), "assigned"),
                (lambda r, n: facts(repo={"archived": True, "default_branch": "main", "private": False}), "archived"),
                (lambda r, n: facts(issue={"state": "open", "assignees": [], "pull_request": {}}), "pull request"),
                (lambda r, n: facts(sha="main"), "commit"),
                (boom, "could not read")):
            legs, notes = self.legs(reader)
            self.assertEqual(legs, [], why)
            self.assertTrue(any(why in n for n in notes), (why, notes))
        legs, notes = self.legs(lambda r, n: facts(), payload=labeled("no fields here"))
        self.assertEqual(legs, [])
        self.assertIn("Upstream repository", notes[0])

    def test_the_weekly_cap_stops_planning(self):
        st = statemod.empty()
        st["jobs"]["contrib"] = {"prepared": ["2026-12-17T10:00:00Z"] * 5}
        legs, notes = self.legs(lambda r, n: facts(), st=st)
        self.assertEqual(legs, [])
        self.assertIn("5 a week", notes[0])
        st["jobs"]["contrib"] = {"prepared": ["2026-12-10T09:00:00Z"] * 5}  # older than a week: free again
        self.assertEqual(len(self.legs(lambda r, n: facts(), st=st)[0]), 1)

    def test_a_target_job_never_starts_by_hand_or_from_a_wait(self):
        legs, notes = planmod.plan(sp(), statemod.empty(), "workflow_dispatch", {}, {"job": "contrib", "issue": "7"},
                                   lambda login: "admin", upstream=lambda r, n: facts())
        self.assertEqual(legs, [])
        self.assertIn("label", notes[0])
        st = statemod.empty()
        st["jobs"]["contrib"] = {"waiting": {"7": "2026-12-18T09:00:00Z"}}
        legs, notes = planmod.plan(sp(), st, "schedule", {}, {}, lambda login: "admin",
                                   t=statemod.parse("2026-12-18T10:00:00Z"), upstream=lambda r, n: facts())
        self.assertEqual([leg for leg in legs if leg["job"] == "contrib"], [])


class Policy(unittest.TestCase):
    def tree(self, files):
        d = Path(tempfile.mkdtemp(prefix="pv-up-"))
        self.addCleanup(shutil.rmtree, d, True)
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text)
        return d

    def test_a_project_that_refuses_ai_contributions_stops_the_leg(self):
        for rel, text in (("CONTRIBUTING.md", "We do not accept AI-generated contributions."),
                          (".github/CONTRIBUTING.md", "Pull requests written with LLMs will be closed."),
                          ("AI_POLICY.md", "No AI-assisted code, please."),
                          ("AGENTS.md", "This project does not accept contributions made with AI tools."),
                          ("docs/CONTRIBUTING.md", "Contributions generated by ChatGPT or Copilot are banned."),
                          ("CONTRIBUTING.md", "Do not submit AI-generated pull requests."),
                          ("CONTRIBUTING.md", "Use of AI tools is strictly prohibited."),
                          ("CONTRIBUTING.md", "AI-generated contributions are not permitted."),
                          ("CONTRIBUTING.md", "You must not use ChatGPT or similar tools."),
                          ("CONTRIBUTING.md", "Please don't use AI tools to write your contribution."),
                          ("contributing.md", "We do not accept AI-generated contributions."),
                          ("CONTRIBUTING.txt", "We do not accept AI-generated contributions."),
                          (".github/CODE_OF_CONDUCT.md", "We do not accept AI-generated contributions."),
                          ("docs/contributing.md", "We do not accept AI-generated contributions."),
                          ("ai-policy.md", "")):
            with self.subTest(rel):
                self.assertTrue(upstream.ai_ban(self.tree({rel: text})))
        for text in ("Run the tests before you open a pull request.", "Disclose AI assistance in the PR body.",
                     "We use AI to triage issues.", "We do not accept pull requests that fail CI.",
                     "No maintainer will review a draft."):
            self.assertFalse(upstream.ai_ban(self.tree({"CONTRIBUTING.md": text})), text)
        self.assertTrue(upstream.ai_ban(self.tree({"CONTRIBUTING.md": "x" * 10, "AI_POLICY.md": ""})))  # unread: stop


class Run(unittest.TestCase):
    def test_the_workspace_is_the_pinned_upstream_commit(self):
        up = Remote({"README.md": "tool\n", "CONTRIBUTING.md": "Run make test.\n"})
        mine = Remote({"pivotal.toml": "version = 1\n"})
        self.addCleanup(up.close)
        self.addCleanup(mine.close)
        sha = git(up.bare, "rev-parse", "main").strip()
        seed = up.dir / "seed"
        (seed / "README.md").write_text("moved on\n")
        git(seed, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "later")
        git(seed, "push", "-q", up.url, "main")
        tmp = Path(tempfile.mkdtemp(prefix="pv-run-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        src = upstream.checkout(mine.checkout, tmp, {"repo": "someone/tool", "sha": sha, "branch": "main"}, url=up.url)
        self.assertEqual((src / "README.md").read_text(), "tool\n")  # the planned commit, not the moved branch
        self.assertFalse((src / ".git").exists())
        self.assertEqual(git(mine.checkout, "cat-file", "-t", sha).strip(), "commit")  # in the control repo's objects
        with self.assertRaises(RuntimeError):
            upstream.checkout(mine.checkout, tmp / "x", {"repo": "someone/tool", "sha": "b" * 40, "branch": "main"},
                              url=up.url)


class LegSide(unittest.TestCase):
    def leg(self):
        from pivotal import run as runmod
        tmp = Path(tempfile.mkdtemp(prefix="pv-leg-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        return runmod.Leg({"id": "contrib-7-1", "job": "contrib", "issue": 7, "target": {
            "repo": "someone/tool", "issue": 42, "sha": SHA, "branch": "main"}}, sp(), PINS, tmp, tmp / "out", tmp, {},
            "", "", "alice/control"), tmp

    def test_a_project_banning_ai_help_stops_before_any_box(self):
        from unittest import mock
        leg, tmp = self.leg()
        tree = tmp / "up"
        tree.mkdir()
        (tree / "CONTRIBUTING.md").write_text("We do not accept AI-generated pull requests.")
        with mock.patch.object(upstream, "checkout", lambda *a, **k: tree):
            self.assertFalse(leg.upstream_tree())
        self.assertEqual(leg.meta["status"], "skipped")
        self.assertIn("does not accept AI-assisted contributions", leg.meta["reason"])
        (tree / "CONTRIBUTING.md").write_text("Run make test.")
        with mock.patch.object(upstream, "checkout", lambda *a, **k: tree):
            self.assertTrue(leg.upstream_tree())
        self.assertEqual((leg.src, leg.base), (tree, SHA))

    def test_the_task_is_the_upstream_issue_read_again_with_the_house_rules(self):
        from unittest import mock
        leg, _ = self.leg()
        seen = []

        class GH:
            def __init__(self, token, repo):
                seen.append(repo)

            def issue(self, n):
                if n == 7:  # the control issue, with the form's notes
                    return {"number": 7, "state": "open", "body": BODY}
                return {"number": n, "state": "open", "assignees": [], "title": "Crash on empty input",
                        "body": "Steps: run it with no args", "user": {"login": "carol"}}
        with mock.patch("pivotal.gh.GH", GH):
            goal = leg.goal()
        self.assertEqual(seen[0], "someone/tool")
        self.assertIn("Crash on empty input", goal)
        self.assertIn("CONTRIBUTING", goal)
        self.assertIn("keep it small", goal)  # the asker's notes from the control issue form
        self.assertEqual(leg.meta["title"], "Crash on empty input")

        class Taken(GH):
            def issue(self, n):
                return {"number": n, "state": "open", "assignees": [{"login": "dave"}], "title": "t", "body": ""}
        with mock.patch("pivotal.gh.GH", Taken):
            self.assertIsNone(leg.goal())
        self.assertIn("assigned", leg.meta["reason"])


    def test_notes_edited_after_the_pivotal_comment_stop_the_leg(self):
        from unittest import mock
        leg, _ = self.leg()
        leg.leg["since"] = "2026-12-18T10:00:00Z"

        class GH:
            def __init__(self, token, repo):
                pass

            def issue(self, n):
                return {"number": n, "state": "open", "assignees": [], "title": "t", "body": BODY}

            def edited_after(self, n, since):
                return n == 7
        with mock.patch("pivotal.gh.GH", GH):
            self.assertIsNone(leg.goal())
        self.assertEqual(leg.meta["status"], "skipped")
        self.assertIn("changed after", leg.meta["reason"])


class Apply(unittest.TestCase):
    def setUp(self):
        self.up = Remote({"README.md": "tool\n", "src/a.py": "a = 1\n"})
        self.fork = Remote({"README.md": "tool\n"})
        git(self.fork.bare, "fetch", "-q", self.up.url, "+main:main")  # a fork holds the upstream's history
        self.mine = Remote({"pivotal.toml": "version = 1\n"})
        for r in (self.up, self.fork, self.mine):
            self.addCleanup(r.close)
        self.sha = git(self.up.bare, "rev-parse", "main").strip()
        self.arts = Path(tempfile.mkdtemp(prefix="pv-arts-"))
        self.addCleanup(shutil.rmtree, self.arts, True)
        self.gh = FakeGH({"alice": "admin"})
        self.leg = {"id": "contrib-7-1", "job": "contrib", "issue": 7,
                    "target": {"repo": "someone/tool", "issue": 42, "sha": self.sha, "branch": "main"}}

    def result(self, **meta):
        edit = self.up.dir / "edit"
        subprocess.run(["git", "clone", "-q", self.up.url, str(edit)], check=True, capture_output=True)
        (edit / "src" / "a.py").write_text("a = 2  # fixes someone/tool#42, see https://github.com/someone/tool/issues/42\n")
        git(edit, "add", "-A")
        patch = subprocess.run(["git", "diff", "--cached", "--binary"], cwd=edit, check=True, capture_output=True).stdout
        d = self.arts / f"out-{self.leg['id']}"
        d.mkdir()
        (d / "patch.diff").write_bytes(patch)
        m = {"leg": self.leg["id"], "job": "contrib", "kind": "agent", "status": "ok", "issue": 7, "patch": True,
             "base": self.sha, "verdict": "READY", "verify": "not run", "model": "gemini/gemini-3.8-flash",
             "review": "groq/openai/gpt-oss-120b", "title": "Crash on empty input (see someone/tool#42)",
             "summary": "Fixed it. Closes #42 and someone/other#9.", **meta}
        (d / "meta.json").write_text(json.dumps(m))

    def go(self, secrets=None, fork=True, spec_=None):
        env = {"CONTRIB_TOKEN": "tok-123"} if secrets is None else secrets
        ap = apply.Apply(spec_ or sp(), [self.leg], self.arts, None, "alice/control", self.mine.url, "main", "https://x/run/1",
                         "1", "pivotal.yml", "", client=self.gh, contrib=upstream.Contrib(
                             env.get("CONTRIB_TOKEN", ""), "alice", 1234,
                             fork_url=(lambda name: self.fork.url) if fork else (lambda name: None),
                             upstream_url=lambda repo: self.up.url))
        return ap.go()

    def comments(self):
        return [c[2] for c in self.gh.calls if c[0] == "comment"]

    def test_the_fix_goes_to_your_fork_and_your_control_issue_never_upstream(self):
        self.result()
        self.go()
        head = git(self.fork.bare, "rev-parse", "refs/heads/pivotal/42").strip()
        self.assertEqual(git(self.fork.bare, "rev-parse", f"{head}^").strip(), self.sha)
        msg = git(self.fork.bare, "log", "-1", "--format=%an <%ae>%n%B", head)
        self.assertTrue(msg.startswith("alice <1234+alice@users.noreply.github.com>"), msg)
        self.assertNotIn("#", msg)
        self.assertNotIn("Co-Authored-By", msg)
        self.assertFalse([c for c in self.gh.calls if c[0] in ("open_pr", "merge")])  # no pull request anywhere
        body = self.comments()[0]
        self.assertIn("https://github.com/someone/tool/compare/main...alice:pivotal/42?expand=1", body)
        self.assertIn("AI-assisted, reviewed by @alice", body)
        self.assertIn("Tests: not run here", body)
        outside = body.split("```")[0] + body.split("```")[-1]  # the prepared text sits in a code block
        for ref in ("someone/tool#42", "someone/other#9", "github.com/someone/tool/issues/42", "#42"):
            self.assertNotIn(ref, outside)
        self.assertIn("Fixes #42", body.split("```")[1])  # pasted upstream, it links the issue there
        st = statemod.read(self.mine.url, None)
        self.assertEqual(len(st["jobs"]["contrib"]["prepared"]), 1)  # counts against per_week

    def test_a_fork_behind_the_planned_commit_still_gets_the_branch(self):
        self.fork = Remote({"README.md": "old\n"})  # holds none of the upstream's history
        self.addCleanup(self.fork.close)
        self.result()
        self.go()
        head = git(self.fork.bare, "rev-parse", "refs/heads/pivotal/42").strip()
        self.assertEqual(git(self.fork.bare, "rev-parse", f"{head}^").strip(), self.sha)

    def job(self):
        return statemod.read(self.mine.url, None)["jobs"]["contrib"]

    def test_no_token_or_no_fork_prepares_nothing_and_says_what_to_do(self):
        self.result()
        self.go(secrets={})
        self.assertIn("CONTRIB_TOKEN", self.comments()[0])
        self.assertEqual(self.job()["last_status"], "needs-setup")  # the inbox's Set up, never Healthy
        self.assertEqual(git(self.fork.bare, "branch", "--list", "pivotal/*").strip(), "")
        self.gh.calls.clear()
        ap = apply.Apply(sp(), [self.leg], self.arts, None, "alice/control", self.mine.url, "main", "u", "1",
                         "pivotal.yml", "", client=self.gh, contrib=upstream.Contrib("tok", "alice", 0,
                                                                                      fork_url=lambda r: self.fork.url))
        ap.go()  # no owner id: no author address to put on the commit
        self.assertIn("owner", self.comments()[0])
        self.assertEqual(git(self.fork.bare, "branch", "--list", "pivotal/*").strip(), "")
        self.gh.calls.clear()
        self.go(fork=False)
        self.assertEqual(self.job()["last_status"], "failed")
        self.assertIn("Fork", self.comments()[0])
        self.assertIn("https://github.com/someone/tool/fork", self.comments()[0])

    def test_a_provider_limit_fails_the_leg_in_the_record_too(self):
        # a target leg never waits and retries, so the record, the inbox and the comment all say failed
        self.result(status="deferred", patch=False, reason="429 from the provider")
        self.go()
        st = statemod.read(self.mine.url, None)
        self.assertEqual((st["jobs"]["contrib"]["last_status"], st["runs"][-1]["status"]), ("failed", "failed"))
        self.assertFalse(st["jobs"]["contrib"].get("waiting"))
        self.assertIn("Failed", self.comments()[0])

    def test_a_failure_reason_carries_no_upstream_link(self):
        self.result(status="failed", patch=False,
                    reason="not accepted: see https://github.com/someone/tool/issues/42#issuecomment-1 and someone/tool#42")
        self.go()
        for text in [*self.comments(), statemod.read(self.mine.url, None)["runs"][-1]["reason"]]:
            self.assertNotIn("/issues/42", text)
            self.assertNotIn("tool#42", text)

    def test_the_weekly_cap_holds_when_two_issues_were_planned_together(self):
        self.result()
        now = statemod.iso(statemod.now())
        statemod.transact(self.mine.url, None, lambda st: st["jobs"].setdefault("contrib", {}).update(
            kind="agent", prepared=[now] * 5))
        self.go()
        self.assertEqual(git(self.fork.bare, "branch", "--list", "pivotal/*").strip(), "")
        self.assertIn("per_week", self.comments()[0])

    def test_a_passing_verify_names_its_command(self):
        self.result(verify="pass")
        self.go(spec_=sp(verify="python3 -m pytest -q"))
        self.assertIn("passed (`python3 -m pytest -q`", self.comments()[0])

    def test_a_result_built_on_another_commit_is_refused(self):
        self.result(base="b" * 40)
        self.go()
        self.assertIn("another upstream commit", self.comments()[0])
        self.assertEqual(git(self.fork.bare, "branch", "--list", "pivotal/*").strip(), "")


class Errors(unittest.TestCase):
    def test_an_api_error_is_not_mistaken_for_a_missing_fork(self):
        from pivotal.gh import GHError

        class GH:
            def __init__(self, status):
                self.status = status

            def call(self, method, path):
                raise GHError(self.status, "x")
        self.assertIsNone(upstream.fork_finder(GH(404), "alice")("someone/tool"))
        with self.assertRaises(GHError):  # a 502 fails the leg with its cause, not "fork it once"
            upstream.fork_finder(GH(502), "alice")("someone/tool")

    def test_an_unreachable_upstream_is_not_reported_as_a_moved_branch(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        git(d, "init", "-q")
        with self.assertRaises(RuntimeError) as c:
            upstream.fetch(d, str(d / "nowhere"), SHA, "main")
        self.assertIn("could not fetch", str(c.exception))


class Words(unittest.TestCase):
    def test_upstream_references_lose_their_link_form(self):
        text = "see someone/tool#42, GH-42, #42 and https://github.com/someone/tool/issues/42 or https://github.com/someone/tool/pull/3"
        out = upstream.unlink(text)
        for ref in ("someone/tool#42", "GH-42", " #42", "github.com/someone/tool/issues/42", "pull/3"):
            self.assertNotIn(ref, out)
        self.assertIn("someone/tool", out)


if __name__ == "__main__":
    unittest.main()
