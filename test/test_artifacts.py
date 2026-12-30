"""A lone leg's artifact lands flat in arts/ (download-artifact with one match, live in 2026-12); every reader finds it."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pivotal import cli  # noqa: E402


class LoneArtifact(unittest.TestCase):
    def setUp(self):
        self.arts = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.arts)

    def test_flat_files_of_the_only_leg_move_into_its_folder(self):
        (self.arts / "meta.json").write_text(json.dumps({"leg": "doctor-1"}))
        (self.arts / "pages").mkdir()
        (self.arts / "pages" / "index.html").write_text("x")
        cli.leg_folders(self.arts, [{"job": "doctor", "id": "doctor-1"}])
        self.assertEqual(json.loads((self.arts / "out-doctor-1" / "meta.json").read_text())["leg"], "doctor-1")
        self.assertTrue((self.arts / "out-doctor-1" / "pages" / "index.html").is_file())
        self.assertEqual(sorted(p.name for p in self.arts.iterdir()), ["out-doctor-1"])

    def test_folders_already_in_place_are_left_alone(self):
        for i in ("a-1", "b-1"):
            (self.arts / f"out-{i}").mkdir()
            (self.arts / f"out-{i}" / "meta.json").write_text("{}")
        cli.leg_folders(self.arts, [{"job": "a", "id": "a-1"}, {"job": "b", "id": "b-1"}])
        self.assertEqual(sorted(p.name for p in self.arts.iterdir()), ["out-a-1", "out-b-1"])

    def test_nothing_downloaded_or_several_legs_flat_moves_nothing(self):
        cli.leg_folders(self.arts, [{"job": "a", "id": "a-1"}])
        self.assertEqual(list(self.arts.iterdir()), [])
        (self.arts / "meta.json").write_text("{}")
        cli.leg_folders(self.arts, [{"job": "a", "id": "a-1"}, {"job": "b", "id": "b-1"}])
        self.assertEqual([p.name for p in self.arts.iterdir()], ["meta.json"])

    def test_site_finds_a_lone_legs_pages(self):
        (self.arts / "meta.json").write_text(json.dumps({"leg": "g-1", "status": "ok", "pages": True}))
        (self.arts / "pages").mkdir()
        (self.arts / "pages" / "index.html").write_text("hi")
        dest = self.arts.parent / (self.arts.name + "-site")
        out = self.arts.parent / (self.arts.name + "-out")
        with mock.patch.dict(os.environ, {"LEGS": json.dumps([{"job": "g", "id": "g-1"}]), "GITHUB_OUTPUT": str(out),
                                          "PAGES_LEG": "g-1"}):
            cli.cmd_site(self.arts, dest)
        self.assertEqual((dest / "index.html").read_text(), "hi")
        self.assertIn("found=true", out.read_text())
        shutil.rmtree(dest)
        out.unlink()

    def test_site_deploys_only_the_leg_apply_accepted(self):
        for leg in ("g-1", "h-1"):
            (self.arts / f"out-{leg}" / "pages").mkdir(parents=True)
            (self.arts / f"out-{leg}" / "meta.json").write_text(json.dumps({"leg": leg, "status": "ok", "pages": True}))
            (self.arts / f"out-{leg}" / "pages" / "index.html").write_text(leg)
        legs = json.dumps([{"job": "g", "id": "g-1"}, {"job": "h", "id": "h-1"}])
        for accepted, found in (("", "found=false"), ("g-1", "found=true"), ("x-1", "found=false")):
            dest = self.arts.parent / (self.arts.name + "-site")
            out = self.arts.parent / (self.arts.name + "-out")
            with mock.patch.dict(os.environ, {"LEGS": legs, "GITHUB_OUTPUT": str(out), "PAGES_LEG": accepted}):
                cli.cmd_site(self.arts, dest)
            with self.subTest(accepted):
                self.assertIn(found, out.read_text())
                if accepted == "g-1":
                    self.assertEqual((dest / "index.html").read_text(), "g-1")
            shutil.rmtree(dest, ignore_errors=True)
            out.unlink()


if __name__ == "__main__":
    unittest.main()


class AbsolutePaths(unittest.TestCase):
    def test_every_folder_argument_becomes_absolute(self):
        """The workflow passes relative folders (repo, out/out-<leg>, arts). Docker reads a relative mount source as a
        volume name, and git runs inside temporary clones, so the steps must get absolute paths."""
        seen = []
        with mock.patch.object(cli, "cmd_run", lambda *a: seen.extend(a) or 0), \
                mock.patch.object(cli, "cmd_apply", lambda *a: seen.extend(a) or 0):
            cli.main(["cli.py", "run", "repo", "out/out-x-1", "/tmp/leg"])
            cli.main(["cli.py", "apply", "repo", "arts"])
        self.assertEqual(len(seen), 5)
        self.assertTrue(all(p.is_absolute() for p in seen), seen)
