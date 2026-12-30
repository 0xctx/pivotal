"""`upstream = true`: a fix built on a fork, on a branch that holds the fix alone, for a person to send to the project."""

import re
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from helpers import PINS, ROOT, FakeGH, Remote, git

from pivotal import apply, spec
from pivotal.gh import GH
from pivotal.run import Leg

JOB = '[jobs.fix]\nagent = "omp"\nissue = "fix"\nupstream = true\nverify = "true"\nwrites = ["**"]\n'
TOP = 'version = 1\nmodel = "gemini/a"\nreview = "gemini/b"\n'
ME = {"login": "me", "id": 7, "type": "User"}
UP = {"repo": "proj/tool", "branch": "main", "owner": ME}


def load(text):
    with tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
        f.write(text if text.startswith("version") else TOP + text)
        f.flush()
        return spec.load(Path(f.name), PINS)


class Spec(unittest.TestCase):
    def test_what_goes_with_it(self):
        self.assertTrue(load(JOB)["jobs"]["fix"]["upstream"])
        for extra in ("tickets = 3\n", 'auto = { paths = ["docs/**"] }\n', 'goal = "g.md"\n'):
            with self.assertRaisesRegex(spec.SpecError, "upstream"):
                load(JOB + extra)
        with self.assertRaisesRegex(spec.SpecError, "upstream"):
            load(JOB.replace('issue = "fix"', 'goal = "g.md"'))


    def test_the_guides_job_loads(self):
        part = (ROOT / "docs" / "guide.md").read_text().split("### 🍴")[1]
        sample = re.search(r"```toml\n(.*?)   ```", part, re.S)[1]
        self.assertTrue(load(textwrap.dedent(sample))["jobs"]["fix"]["upstream"])


class Fork(FakeGH):
    up, point = UP, ""

    def upstream(self):
        return self.up

    def fork_point(self, up, base):
        self.calls.append(("fork_point", up["repo"], base))
        return self.point


class Sending(unittest.TestCase):
    """main holds the project's commit and, on top of it, a commit that adds Pivotal's files."""

    def setUp(self):
        self.r = Remote({"tool.py": "one\n", "README.md": "tool\n"})
        self.addCleanup(self.r.close)
        self.point = git(self.r.checkout, "rev-parse", "HEAD").strip()
        self.commit({"pivotal.toml": TOP + JOB})
        git(self.r.checkout, "push", "-q", self.r.url, "HEAD:main")
        self.base = git(self.r.checkout, "rev-parse", "HEAD").strip()
        self.gh = Fork({"alice": "admin"})
        self.gh.point = self.point

    def commit(self, files):
        for name, text in files.items():
            (self.r.checkout / name).write_text(text)
        git(self.r.checkout, "add", "-A")
        git(self.r.checkout, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "mine")

    def send(self, change, title="Fix the @tool, see #12"):
        for name, text in change.items():
            (self.r.checkout / name).write_text(text)
        out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, out, True)
        (out / "patch.diff").write_text(git(self.r.checkout, "diff", "HEAD"))
        git(self.r.checkout, "checkout", "-q", "--", ".")
        m = {"job": "fix", "kind": "agent", "status": "ok", "patch": True, "base": self.base, "_dir": str(out), "title": title,
             "verify": "pass", "verdict": "READY", "rounds": 1, "issue": 3}
        leg = {"id": "fix-3", "job": "fix", "issue": 3}
        ap = apply.Apply(load(JOB), [], self.r.dir, None, "me/tool", self.r.url, "main", "u", "1", "p.yml", "", client=self.gh)
        ap.metas = [(leg, m)]
        ap.agent_prs({})
        return m

    def branch(self):
        return next(h for h in self.gh.prs)

    def test_the_branch_holds_the_fix_alone_on_the_projects_own_commit(self):
        m = self.send({"tool.py": "two\n"})
        self.assertEqual(m["status"], "ok", m.get("reason"))
        b = self.branch()
        self.assertEqual(git(self.r.bare, "rev-parse", f"{b}^").strip(), self.point)
        self.assertEqual(git(self.r.bare, "diff", "--name-only", self.point, b).split(), ["tool.py"])
        self.assertIsNone(self.r.show(b, "pivotal.toml"))
        self.assertIsNotNone(self.r.show("main", "pivotal.toml"))

    def test_the_commit_is_yours_and_points_at_nothing(self):
        self.send({"tool.py": "two\n"})
        who, text = git(self.r.bare, "log", "-1", "--format=%an <%ae>%x00%B", self.branch()).split("\0")
        self.assertEqual((who, text.strip()), ("me <7+me@users.noreply.github.com>", "Fix the tool, see 12"))

    def test_a_person_opens_it_on_the_project(self):
        m = self.send({"tool.py": "two\n"})
        link = f"https://github.com/proj/tool/compare/main...me:{self.branch()}?expand=1"
        self.assertIn(link, self.gh.prs[self.branch()]["body"])
        self.assertIn("not merge", self.gh.prs[self.branch()]["body"])
        self.assertIn(link, apply.issue_comment(m, "u"))
        self.assertNotIn("merge", [c[0] for c in self.gh.calls])

    def test_when_github_refuses_the_preview_the_link_is_still_said(self):
        self.gh.open_pr = mock.Mock(side_effect=RuntimeError("403"))
        m = self.send({"tool.py": "two\n"})
        self.assertIn("github.com/proj/tool/compare/main...me:", apply.issue_comment(m, "u"))

    def test_an_organizations_fork_commits_as_the_bot(self):
        self.gh.up = {**UP, "owner": {**ME, "type": "Organization"}}
        for change in ("two\n", "three\n"):
            self.assertEqual(self.send({"tool.py": change})["status"], "ok")
        self.assertIn("[bot]", git(self.r.bare, "log", "-1", "--format=%an", self.branch()))

    def test_a_second_try_replaces_the_first_and_never_a_persons_commit(self):
        self.send({"tool.py": "two\n"})
        self.assertEqual(self.send({"tool.py": "three\n"})["status"], "ok")
        b = self.branch()
        self.assertEqual(self.r.show(b, "tool.py"), "three\n")
        git(self.r.checkout, "fetch", "-q", self.r.url, b)
        git(self.r.checkout, "checkout", "-q", "FETCH_HEAD")
        self.commit({"tool.py": "by hand\n"})
        git(self.r.checkout, "push", "-q", self.r.url, f"HEAD:{b}")
        git(self.r.checkout, "checkout", "-q", self.base)
        self.gh.prs.clear()  # closed on the fork once it was sent: the project's pull request still shows the branch
        m = self.send({"tool.py": "four\n"})
        self.assertEqual((m["status"], self.r.show(b, "tool.py")), ("skipped", "by hand\n"))
        self.assertIn(b, m["reason"])

    def test_a_change_to_a_file_only_the_fork_has_says_so(self):
        m = self.send({"pivotal.toml": TOP + JOB + "# more\n"})
        self.assertEqual((m["status"], self.gh.prs), ("failed", {}))
        self.assertIn("only your fork has", m["reason"])


class Task(unittest.TestCase):
    def goal(self, up):
        leg = Leg.__new__(Leg)
        leg.job, leg.leg, leg.meta = {**load(JOB)["jobs"]["fix"]}, {"id": "a", "issue": 3}, {}
        leg.token, leg.repo_name = "t", "me/tool"
        gh = Fork()
        gh.up = up
        with mock.patch("pivotal.gh.GH", lambda *a: gh):
            return leg.goal(), leg.meta

    def test_the_agent_is_told_whose_rules_hold(self):
        text, _ = self.goal(UP)
        self.assertIn("proj/tool", text)
        self.assertIn("CONTRIBUTING", text)
        self.assertIn("docs/hello.md", text)

    def test_a_repo_that_is_no_fork_stops_before_any_model_call(self):
        text, meta = self.goal(None)
        self.assertEqual((text, meta["status"]), (None, "failed"))
        self.assertIn("fork", meta["reason"])


class Api(unittest.TestCase):
    def ask(self, answer):
        gh = GH("t", "me/tool")
        gh.call = mock.Mock(return_value=answer)
        return gh

    def test_the_project_and_the_commit_both_share(self):
        parent = {"full_name": "proj/tool", "default_branch": "main"}
        self.assertEqual(self.ask({"fork": True, "parent": parent, "owner": ME}).upstream(), UP)
        self.assertIsNone(self.ask({"fork": False, "owner": ME}).upstream())
        gh = self.ask({"merge_base_commit": {"sha": "a" * 40}})
        self.assertEqual(gh.fork_point(UP, "b" * 40), "a" * 40)
        self.assertIn(f"/compare/proj:main...{'b' * 40}", gh.call.call_args.args[1])
        with self.assertRaises(KeyError):
            self.ask({}).fork_point(UP, "b" * 40)


if __name__ == "__main__":
    unittest.main()
