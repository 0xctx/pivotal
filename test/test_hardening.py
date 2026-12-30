"""Gaps closed in the second review: nested git folders, secrets in reasons, a public store, model lists, hidden text, cut
reviews, and failed jobs that looked like green runs."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

from pivotal import agent, apply, box, cli, gate, kstore, scan, state
from pivotal import run as runmod

SECRET = {"DATABASE_URL": "postgres-secret-abcdef123456"}


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)


class NestedGit(Temp):
    def test_a_git_folder_a_box_planted_never_runs_on_the_host(self):
        # The base names a submodule at lib. A box recreates lib/.git with a clean filter; `git add` on the host would
        # run the filter's command beside the secrets.
        src, base, work, mark = (self.d / n for n in ("src", "base", "work", "mark"))
        src.mkdir()
        git(src, "init", "-q")
        (src / "f").write_text("one\n")
        git(src, "add", "f")
        git(src, "commit", "-qm", "i")
        base.mkdir()
        git(base, "init", "-q")
        (base / "a.txt").write_text("x\n")
        git(base, "add", "a.txt")
        git(base, "update-index", "--add", "--cacheinfo", f"160000,{git(src, 'rev-parse', 'HEAD')},lib")
        git(base, "commit", "-qm", "base")
        shutil.copytree(base, work, ignore=shutil.ignore_patterns(".git"))
        shutil.copytree(src, work / "lib")
        (work / "lib" / ".gitattributes").write_text("f filter=x\n")
        git(work / "lib", "config", "filter.x.clean", f"sh -c 'touch {mark}; cat'")
        (work / "lib" / "f").write_text("two\n")
        os.utime(work / "lib" / "f", (1, 1))
        (self.d / "tmp").mkdir()
        runmod.patch_of(base, work, self.d / "tmp")
        self.assertFalse(mark.exists())
        self.assertEqual(list(work.rglob(".git")), [])

    def test_a_link_named_git_is_removed_and_not_followed(self):
        work, outside = self.d / "work", self.d / "outside"
        (work / "lib").mkdir(parents=True)
        outside.mkdir()
        (outside / "keep").write_text("x")
        (work / "lib" / ".git").symlink_to(outside)
        runmod.drop_git(work)
        self.assertFalse((work / "lib" / ".git").is_symlink())
        self.assertTrue((outside / "keep").exists())


class SecretsInWords(unittest.TestCase):
    def test_a_secret_split_by_spaces_is_not_printed(self):
        split = SECRET["DATABASE_URL"][:10] + " " + SECRET["DATABASE_URL"][10:]
        self.assertNotIn("postgres-s", scan.redact(f"could not reach {split} today", SECRET))
        self.assertEqual(scan.redact("nothing secret here", SECRET), "nothing secret here")

    def test_item_errors_are_redacted(self):
        with tempfile.TemporaryDirectory() as td:
            leg = runmod.Leg.__new__(runmod.Leg)
            leg.out, leg.store_out, leg.tmp = Path(td), Path(td) / "none", Path(td) / "t"
            leg.secrets, leg.decoys = SECRET, {}
            leg.meta = {"reason": "", "items": {"failed": {"a": f"bad url {SECRET['DATABASE_URL']}", "b": "timed out"}}}
            leg.finish()
            text = (Path(td) / "meta.json").read_text()
        self.assertNotIn(SECRET["DATABASE_URL"], text)
        self.assertEqual(json.loads(text)["items"]["failed"]["b"], "timed out")


class PublicStore(Temp):
    def push(self, private):
        calls = []

        class Api:
            def authenticate(self):
                pass

            def dataset_status(self, *_a, **_k):
                return '{"status": "ready", "current_version_number": 2}'

            def dataset_create_version(self, *_a, **_k):
                calls.append("version")
        mod = types.ModuleType("kaggle.api.kaggle_api_extended")
        mod.KaggleApi = Api
        fakes = {"kaggle": types.ModuleType("kaggle"), "kaggle.api": types.ModuleType("kaggle.api"), mod.__name__: mod}
        with mock.patch.dict(sys.modules, fakes), mock.patch.object(kstore, "is_private", lambda api, name: private):
            kstore.main(["kstore.py", "push", "me/store", str(self.d)])
        return calls, json.loads((self.d / "result.json").read_text())

    def test_a_store_is_never_added_to_a_public_dataset(self):
        calls, result = self.push(private=False)
        self.assertEqual(calls, [])
        self.assertIn("public", result["error"])

    def test_a_private_store_gets_its_version(self):
        calls, result = self.push(private=True)
        self.assertEqual((calls, result["ok"]), (["version"], True))


class ClaudeModels(unittest.TestCase):
    def test_the_anthropic_route_forwards_only_declared_models(self):
        for creds in ({"CLAUDE_CODE_OAUTH_TOKEN": "t" * 20}, {"ANTHROPIC_API_KEY": "k" * 20}):
            routes, _ = box.model_routes(False, creds, [], claude_models=["claude-haiku-5-5"])
            route = next(r for r in routes if r["prefix"] == "/anthropic/")

            def ask(model, route=route):
                return gate.model_refusal(route, "POST", "/v1/messages", json.dumps({"model": model}).encode())
            self.assertIsNone(ask("claude-haiku-5-5"))
            self.assertIsNotNone(ask("claude-opus-5-6"))
            self.assertIsNone(gate.model_refusal(route, "GET", "/v1/models?limit=5", b""))
            self.assertIsNotNone(gate.model_refusal(route, "POST", "/v1/models", b""))

    def test_claude_code_uses_the_declared_model_for_its_small_calls_too(self):
        # code.claude.com/docs/en/env-vars, read 2026-12-29: ANTHROPIC_DEFAULT_HAIKU_MODEL also runs background work
        self.assertEqual(agent.env("claude", "claude-sonnet-5-5")["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "claude-sonnet-5-5")
        self.assertNotIn("ANTHROPIC_DEFAULT_HAIKU_MODEL", agent.env("omp", "coder"))


class CutReview(unittest.TestCase):
    def test_the_reviewer_is_told_when_it_sees_only_part(self):
        self.assertNotIn("cut", agent.review_data("fix it", "+a\n", "ok"))
        text = agent.review_data("fix it", "+a\n" * 30000, "ok")
        self.assertIn("first 60,000 of 90,000 characters of the diff", text)
        self.assertIn("first 8,000 of 9,000 characters of the task", agent.review_data("x" * 9000, "+a\n", "ok"))
        self.assertIn("first 8,000 of 9,000 characters of the task", agent.plan_review_data("x" * 9000, "plan", []))

    def test_a_cut_review_never_merges_on_its_own(self):
        job = {"agent": "omp", "auto": {"paths": ["docs/**"], "max_lines": 50, "max_files": 3, "per_day": 2}}
        m = {"verify": "pass", "verdict": "READY"}
        change = [{"path": "docs/a.md", "mode": "100644"}]
        self.assertTrue(apply.may_merge(job, m, change, 1, {}, "")[0])
        ok, why = apply.may_merge(job, {**m, "review_cut": True}, change, 1, {}, "")
        self.assertFalse(ok)
        self.assertIn("part of", why)


class Failures(Temp):
    TRACE = ('Traceback (most recent call last):\n  File "/usr/local/lib/python3.12/urllib/request.py", line 492, in _call\n'
             + "    raise HTTPError(req.full_url, code, msg, hdrs, fp)\n" * 6
             + "urllib.error.HTTPError: HTTP Error 503: Backend.max_conn reached\n\n")

    def test_the_reason_is_the_error_and_not_the_traceback(self):
        # live: awesome-pivotal run 51795920076 showed only traceback carets
        self.assertEqual(runmod.last_words(self.TRACE, {}), "urllib.error.HTTPError: HTTP Error 503: Backend.max_conn reached")
        self.assertEqual(runmod.last_words("could not parse the feed\n}\n", {}), "could not parse the feed }")
        self.assertEqual(runmod.last_words("", {}), "it printed nothing")
        self.assertNotIn(SECRET["DATABASE_URL"][:12], runmod.last_words("x" * 190 + SECRET["DATABASE_URL"], SECRET))

    def test_a_failed_leg_turns_the_run_red_after_everything_is_saved(self):
        engine = (ROOT / ".github" / "workflows" / "engine.yml").read_text()
        last = engine.split("\n  failed:\n", 1)[1]
        self.assertIn("needs: [plan, apply, pages]", last)
        self.assertIn("if: always() && needs.apply.outputs.failed != ''", last)
        self.assertIn("permissions: {}", last)
        self.assertIn("failed: ${{ steps.apply.outputs.failed }}", engine)
        script = re.search(r"\n        run: (.+)", last).group(1)
        r = subprocess.run(["bash", "-c", script], env={"FAILED": "discover-1", "PATH": os.environ["PATH"]},
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("discover-1", r.stdout)

    def test_only_failed_legs_count(self):
        metas = [{"leg": f"{s}-1", "status": s} for s in state.STATUSES]
        self.assertEqual(cli.failed_legs(metas), "failed-1")
        self.assertEqual(cli.failed_legs([{"leg": "a-1", "status": "needs-setup"}]), "")


class ReviewRequest(unittest.TestCase):
    def test_the_reviewer_is_asked_with_no_temperature(self):
        # Claude 4.7 and later answer 400 to a temperature other than their default, which read as NEEDS FIXES every time
        sent = []

        def urlopen(req, timeout):
            sent.append(json.loads(req.data))
            raise OSError("stop here")
        with mock.patch("urllib.request.urlopen", urlopen):
            agent.ask(1, "anthropic/claude-sonnet-5-5", "s", "u")
        self.assertEqual(set(sent[0]), {"model", "messages"})


class LimitedAgent(unittest.TestCase):
    def test_omp_gives_up_on_a_limited_provider_within_minutes(self):
        # omp's default of 10 retries kept a refused run going 8 minutes and about 140 requests (stub model, 19.8.16)
        with tempfile.TemporaryDirectory() as d:
            agent.prepare("omp", "coder", Path(d) / "a", [], [])
            self.assertIn("retry:\n  maxRetries: 2\n", (Path(d) / "a" / "config.yml").read_text())


if __name__ == "__main__":
    unittest.main()
