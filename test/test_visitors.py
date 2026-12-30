"""What round 3's first-time visitors tripped over: their own number, an existing repo, a key added later, a local picture."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from helpers import PINS
from test_templates import ROOT, T, load

from pivotal import cli, kgpu, kstore, plan, spec, state


def legs(sp, st, event, job="", payload=None, t=None):
    got, _ = plan.plan(sp, st, event, payload or {}, {"job": job}, lambda _: "none", t)
    return [leg["job"] for leg in got]


class OwnNumber(unittest.TestCase):
    def test_a_new_series_is_read_when_it_is_committed(self):
        sp = spec.load(T / "tracker" / "pivotal.toml", PINS)
        st = state.empty()
        st["jobs"]["doctor"] = {}
        push = {"ref": "refs/heads/main", "repository": {"default_branch": "main"}, "commits": [{}],
                "files": ["track/sources.toml"]}
        self.assertIn("collect", legs(sp, st, "push", payload=push))


class ExistingRepo(unittest.TestCase):
    def test_check_names_the_files_a_job_needs_and_the_repo_lacks(self):
        d = Path(tempfile.mkdtemp())
        (d / "pivotal.toml").write_text((T / "starter" / "pivotal.toml").read_text())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.cmd_check(d), 1)
        self.assertIn("goals/hello.md", out.getvalue())
        self.assertIn("skills/pivotal-author", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_check(T / "starter"), 0)

    def test_the_guide_gives_an_existing_repo_a_file_that_works_alone(self):
        text = (ROOT / "docs" / "guide.md").read_text().split("**An existing repo works too.**")[1]
        block = text.split("```toml\n", 1)[1].split("```", 1)[0]
        import tomllib
        jobs = spec.check(tomllib.loads(block), PINS)["jobs"]
        self.assertEqual(list(jobs), ["hello"])
        self.assertTrue(plan.push_touches({"ref": "refs/heads/main", "repository": {"default_branch": "main"}, "commits": [1],
                                           "before": "a", "files": [".github/workflows/pivotal.yml"]}, jobs["hello"]["changes"]))
        self.assertNotIn("scripts/", block)


class KeyLater(unittest.TestCase):
    """A job with no key waits a day between tries, except when a person starts a run."""

    def setUp(self):
        self.sp = spec.load(T / "tracker" / "pivotal.toml", PINS)
        self.st = state.empty()
        t0 = state.parse("2026-12-01T00:00:00Z")
        self.t = t0 + timedelta(minutes=15)
        for name in ("doctor", "collect", "site", "note"):
            self.st["jobs"][name] = {"last_start": state.iso(t0), "last_status": "ok"}
        self.st["jobs"]["note"]["last_status"] = "needs-setup"

    def test_a_tick_leaves_it_and_a_person_starts_it(self):
        self.assertEqual(legs(self.sp, self.st, "workflow_dispatch", "tick", t=self.t), [])
        self.assertEqual(legs(self.sp, self.st, "schedule", t=self.t), [])
        self.assertEqual(legs(self.sp, self.st, "workflow_dispatch", "", t=self.t), ["note"])

    def test_the_timers_send_a_tick(self):
        self.assertIn('{"ref":"main","inputs":{"job":"tick"}}', (ROOT / "recipes" / "tick" / "README.md").read_text())


class NewKaggleDataset(unittest.TestCase):
    """Kaggle answers 403, not 404, for a dataset that does not exist: the first run makes it, and never guesses."""

    def api(self, refs, error="403 Client Error: Forbidden"):
        api = mock.Mock()
        api.dataset_status.side_effect = [RuntimeError(error), '{"status": "ready"}']
        api.dataset_download_file.side_effect = RuntimeError(error)
        api.dataset_list.side_effect = refs if isinstance(refs, Exception) else None
        api.dataset_list.return_value = None if isinstance(refs, Exception) else [mock.Mock(ref=r) for r in refs]
        return api

    def test_missing_is_told_from_refused(self):
        for mod in (kstore, kgpu):
            for refs, error, want in (([], "403 Forbidden", True), (["me/other"], "403 Forbidden", True),
                                      (["Me/Store"], "403 Forbidden", False), (RuntimeError("401"), "403 Forbidden", False),
                                      ([], "404 Not Found", True), ([], "500 Server Error", False),
                                      ([], "401 Unauthorized", False)):
                with self.subTest(mod=mod.__name__, refs=refs, error=error):
                    self.assertIs(mod.missing(self.api(refs, error), "me/store", RuntimeError(error)), want)

    def test_the_first_gpu_start_makes_its_dataset(self):
        api = self.api([])
        kgpu.push_dataset(api, Path(tempfile.mkdtemp()), "me/pivotal")
        api.dataset_create_new.assert_called_once()

    def test_the_first_store_pull_is_empty_and_the_push_makes_it(self):
        import sys
        import types
        for cmd in ("pull", "push"):
            api, d = self.api([]), Path(tempfile.mkdtemp())
            mod = types.ModuleType("kaggle.api.kaggle_api_extended")
            mod.KaggleApi = lambda api=api: api
            fakes = {"kaggle": types.ModuleType("kaggle"), "kaggle.api": types.ModuleType("kaggle.api"), mod.__name__: mod}
            with mock.patch.dict(sys.modules, fakes):
                kstore.main(["kstore.py", cmd, "me/store", str(d)])
            got = json.loads((d / "result.json").read_text())
            self.assertTrue(got.get("missing") if cmd == "pull" else got.get("ok"), got)
        api.dataset_create_new.assert_called_once()


class Readmes(unittest.TestCase):
    def test_the_pull_request_setting_is_saved(self):
        import re
        for p in [ROOT / "README.md", *T.glob("*/README.md"), T / "profile" / "profile" / "update.py"]:
            text = " ".join(p.read_text().replace("**", "").split())
            for m in re.finditer("Allow GitHub Actions to create and approve pull requests", text):
                self.assertIn("Save", text[m.end():m.end() + 40], p)

    @unittest.skipUnless(__import__("shutil").which("pandoc"), "needs pandoc")
    def test_a_picture_in_the_repo_shows_on_the_page(self):
        md = "![a](docs/a.png) ![b](./b.png) ![c](https://x.org/c.png) [![d](d.png)](docs/d.md)"
        page = subprocess.run(["pandoc", "-f", "markdown", "--lua-filter", str(T / "starter/site/links.lua")], input=md,
                              capture_output=True, text=True, env={**os.environ, "PIVOTAL_REPO": "ann/app"}).stdout
        raw = "https://raw.githubusercontent.com/ann/app/HEAD/"
        for src in (raw + "docs/a.png", raw + "b.png", "https://x.org/c.png", raw + "d.png"):
            self.assertIn(f'src="{src}"', page)
        self.assertIn('href="https://github.com/ann/app/blob/HEAD/docs/d.md"', page)

    def test_a_link_in_a_bio_still_opens(self):
        m = load(T / "profile" / "profile" / "update.py", "profile_update3")
        self.assertEqual(m.md("see https://x.com/my_name *now*"), r"see https://x.com/my_name \*now\*")
        self.assertNotIn("<", m.md("https://x.com/<script>").replace(r"\<", ""))
        self.assertIn(r"\|", m.md("https://x.com/a|b"))
        got = m.summarize("a", {}, [{"name": "r", "description": "word " * 40}], [], __import__("datetime").date.today())
        self.assertTrue(got["latest"][0]["about"].endswith("word …"))
        self.assertLessEqual(len(got["latest"][0]["about"]), 120)


if __name__ == "__main__":
    unittest.main()
