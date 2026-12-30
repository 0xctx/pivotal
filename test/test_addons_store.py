"""The store (Kaggle faked) and the add-ons (skills by commit, MCP servers), with no network and no docker."""

import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import PINS, needs_docker

from pivotal import addons, apply, spec
from pivotal import run as runmod
from pivotal import store


def tar_with(entries) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, kind, data in entries:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            else:
                info.type, info.linkname = tarfile.SYMTYPE, data
                tf.addfile(info)
    return buf.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="pv-as-"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)


class Store(Tmp):
    def test_round_trip_and_changes(self):
        src = self.d / "src"
        (src / "raw").mkdir(parents=True)
        (src / "raw" / "a.md").write_text("a")
        (src / "link").symlink_to("/etc/passwd")
        store.pack(src, 3, self.d / "s.tar.gz")
        out = self.d / "out"
        self.assertEqual(store.unpack(self.d / "s.tar.gz", out), 3)
        self.assertEqual(store.files(out), ["raw/a.md"])  # the link was never packed
        before = store.digests(out)
        (out / "raw" / "a.md").write_text("changed")
        (out / "raw" / "b.md").write_text("new")
        delta = store.changes(before, out, self.d / "leg")
        self.assertEqual(delta, {"files": ["raw/a.md", "raw/b.md"], "deleted": []})
        self.assertTrue(store.has_changes(delta))

    def test_unpack_refuses_links_and_traversal(self):
        for entries in ([(".pivotal-store.json", "file", b'{"seq":1}'), ("x", "link", "/etc/passwd")],
                        [(".pivotal-store.json", "file", b'{"seq":1}'), ("../evil", "file", b"x")],
                        [("a", "file", b"x")]):  # no manifest
            (self.d / "t.tar.gz").write_bytes(tar_with(entries))
            with self.assertRaises(store.StoreError):
                store.unpack(self.d / "t.tar.gz", self.d / "u")

    def test_merge_applies_legs_in_order_and_reports_clashes(self):
        base = self.d / "base"
        base.mkdir()
        (base / "old.md").write_text("old")
        legs = []
        for n, text in ((1, "one"), (2, "two")):
            f = self.d / f"leg{n}"
            (f / "store").mkdir(parents=True)
            (f / "store" / "x.md").write_text(text)
            legs.append(({"files": ["x.md"], "deleted": ["old.md"] if n == 2 else []}, f))
        self.assertEqual(store.merge(base, legs), ["x.md"])
        self.assertEqual((base / "x.md").read_text(), "two")
        self.assertFalse((base / "old.md").exists())

    def test_pull_is_empty_only_before_the_first_publish(self):
        def fake(cmd, dataset, folder, *a):
            return {"missing": True}
        with mock.patch.object(store, "kaggle", fake):
            self.assertEqual(store.pull("me/kb-store", 0, self.d / "s", PINS, self.d, {}), 0)
            with self.assertRaises(store.StoreError):
                store.pull("me/kb-store", 2, self.d / "s2", PINS, self.d, {})

    def test_pull_refuses_a_stale_version(self):
        def fake(cmd, dataset, folder, *a):
            store.pack(self.d / "empty", 1, folder / store.FILE)
            return {"ok": True}
        (self.d / "empty").mkdir()
        with mock.patch.object(store, "kaggle", fake):
            with self.assertRaises(store.StoreStale):
                store.pull("me/kb-store", 2, self.d / "s", PINS, self.d, {})

    def test_creds_need_a_token_or_the_pair(self):
        self.assertEqual(store.creds({"KAGGLE_KEY": "k"}), {})
        self.assertEqual(set(store.creds({"KAGGLE_USERNAME": "u", "KAGGLE_KEY": "k", "OTHER": "x"})),
                         {"KAGGLE_USERNAME", "KAGGLE_KEY"})


class ApplyStore(Tmp):
    def test_unsaved_store_changes_fail_the_leg(self):
        ap = apply.Apply({"jobs": {}}, [], Path("."), None, "o/r", "", "main", "", "1", "w", "", client=object(),
                         store=("failed", ""))
        m = {"status": "ok", "store": {"files": ["raw/a.md"], "deleted": []}}
        ap.metas = [({"job": "t"}, m)]
        ap.store_check()
        self.assertEqual(m["status"], "failed")

    def test_apply_deletes_the_runs_store_artifacts(self):
        class GH:
            deleted = []

            def run_artifacts(self, run_id):
                return [{"id": 5, "name": "store-snap-1"}, {"id": 6, "name": "out-snap-1"}]

            def delete_artifact(self, aid):
                self.deleted.append(aid)
        sp = {"jobs": {"snap": {"kind": "script", "store": "write"}}}
        ap = apply.Apply(sp, [{"id": "snap-1", "job": "snap"}], Path("."), None, "o/r", "", "main", "", "42", "w", "",
                         client=GH(), store=("ok", "3"))
        ap.drop_store_artifacts()
        self.assertEqual(GH.deleted, [5])

    def test_store_job_reads_each_legs_folder_from_the_merged_download(self):
        from pivotal import cli
        legs = [{"id": "snap-1", "job": "snap"}]
        arts, stores = self.d / "arts", self.d / "stores"
        (arts / "out-snap-1").mkdir(parents=True)
        (arts / "out-snap-1" / "meta.json").write_text(json.dumps({
            "leg": "snap-1", "job": "snap", "kind": "script", "status": "ok", "issue": None, "items": {},
            "store": {"files": ["raw/a.md"], "deleted": []}}))
        (stores / "snap-1" / "store" / "raw").mkdir(parents=True)
        (stores / "snap-1" / "store" / "raw" / "a.md").write_text("x")
        (self.d / "repo").mkdir()
        (self.d / "repo" / "pivotal.toml").write_text('[store]\nkaggle = "me/kb-store"\n[jobs.snap]\nrun = "x"\n'
                                                     'store = "write"\nwrites = ["x/**"]\n')
        seen = []
        with mock.patch.dict(os.environ, {"LEGS": json.dumps(legs), "KAGGLE_API_TOKEN": "t"}), \
                mock.patch.object(cli.state, "read", lambda *a: {"store": {"seq": 1}}), \
                mock.patch("pivotal.store.publish", lambda ds, floor, found, *a: seen.extend(found) or (2, [])):
            cli.cmd_store(self.d / "repo", arts, self.d / "work", stores)
        self.assertEqual(seen, [({"files": ["raw/a.md"], "deleted": []}, stores / "snap-1")])

    def test_meta_with_bad_store_paths_is_refused(self):
        leg, job = {"id": "t-1", "job": "t"}, {"kind": "script", "writes": []}
        m = {"leg": "t-1", "job": "t", "kind": "script", "status": "ok", "store": {"files": ["../x"]}}
        self.assertIn("store", apply.check_meta(m, leg, job))


class Outsider(unittest.TestCase):
    def test_pr_body_warns_and_names_the_author(self):
        body = apply.pr_body({"name": "fix", "agent": "omp", "verify": "true"}, {}, {"issue": 3, "outsider": "stranger"}, "u")
        self.assertIn("@stranger", body)
        self.assertIn("Auto-merge is off", body)

    def test_goal_refuses_an_issue_edited_after_the_comment(self):
        leg = runmod.Leg({"id": "fix-3-1", "job": "fix", "issue": 3, "since": "2026-12-11T10:00:00Z"},
                         {"jobs": {"fix": {"name": "fix", "kind": "agent"}}}, PINS, Path("."), Path("."), Path("."), {},
                         "", "", "o/r")

        class FakeGH:
            def __init__(self, *a):
                pass

            def issue(self, n):
                return {"number": n, "state": "open", "title": "t", "body": "b", "body_html": "<p>b</p>"}

            def edited_after(self, n, since):
                return True
        with mock.patch("pivotal.gh.GH", FakeGH):
            self.assertIsNone(leg.goal())
        self.assertEqual(leg.meta["status"], "skipped")
        self.assertIn("/pivotal", leg.meta["reason"])


class Addons(Tmp):
    def make_repo(self):
        src = self.d / "upstream"
        (src / "skills" / "write").mkdir(parents=True)
        (src / "skills" / "write" / "SKILL.md").write_text("---\nname: write\n---\nWrite well.\n")
        (src / "skills" / "write" / "leak").symlink_to("/etc/passwd")
        run = lambda *a: subprocess.run(["git", *a], cwd=src, check=True, capture_output=True, text=True)  # noqa: E731
        run("init", "-q", "-b", "main")
        run("-c", "user.name=t", "-c", "user.email=t@example.com", "add", "-A")
        run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "s")
        run("config", "uploadpack.allowAnySHA1InWant", "true")
        sha = run("rev-parse", "HEAD").stdout.strip()
        (self.d / "o").mkdir()
        (self.d / "o" / "upstream").symlink_to(src)
        return sha

    def test_remote_skill_by_commit_keeps_regular_files_only(self):
        sha = self.make_repo()
        ref = f"github:o/upstream/skills/write@{sha}"
        self.assertTrue(spec.SKILL.fullmatch(ref))
        folder = addons.remote_skill(ref, self.d / "cache", base=f"file://{self.d}")
        self.assertEqual(folder.name, "write")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["SKILL.md"])

    def test_remote_skill_needs_a_full_commit(self):
        with self.assertRaises(addons.AddonError):
            addons.remote_skill("github:o/r/skills/x@main", self.d)

    def test_npm_bin_reads_package_json(self):
        pkg = self.d / "node_modules" / "@scope" / "srv"
        pkg.mkdir(parents=True)
        (pkg / "package.json").write_text(json.dumps({"bin": {"srv": "./dist/index.js", "other": "x.js"}}))
        self.assertEqual(addons.npm_bin(self.d, "@scope/srv@1.2.3", None), "node_modules/@scope/srv/dist/index.js")
        self.assertEqual(addons.npm_bin(self.d, "@scope/srv@1.2.3", "other"), "node_modules/@scope/srv/x.js")
        (pkg / "package.json").write_text(json.dumps({"bin": "../../../../etc/passwd"}))
        with self.assertRaises(addons.AddonError):
            addons.npm_bin(self.d, "@scope/srv@1.2.3", None)

    def test_installed_servers_become_commands_and_mounts(self):
        folder = self.d / "pipsrv"
        (folder / "bin").mkdir(parents=True)
        (folder / "bin" / "mcp-server-fetch").write_text("#!python")
        with mock.patch.object(addons, "install", lambda s, p, c: folder):
            servers, mounts = addons.mcp([{"name": "fetch", "pip": "mcp-server-fetch==2025.4.7"},
                                          {"name": "remote", "url": "https://mcp.example.com/mcp"}], PINS, self.d)
        self.assertEqual(servers[0]["command"], ["python3", "/mcp/fetch/bin/mcp-server-fetch"])
        self.assertEqual(servers[0]["env"], {"PYTHONPATH": "/mcp/fetch"})
        self.assertEqual(servers[1]["url"], "https://mcp.example.com/mcp")
        self.assertEqual(mounts, [(str(folder), "/mcp/fetch", "ro")])

    def test_spec_forms(self):
        ok = [{"name": "a", "npm": "@modelcontextprotocol/server-memory@2026.1.1", "args": ["--x"]},
              {"name": "b", "pip": "mcp-server-fetch==2025.4.7", "bin": "mcp-server-fetch"},
              {"name": "c", "url": "https://mcp.example.com/mcp", "secret": "C_TOKEN"},
              {"name": "d", "command": ["python3", "tools/srv.py"]}]
        for v in ok:
            spec._mcp(v, "x")
        for bad in ({"name": "a", "npm": "left-pad"},  # no exact version
                    {"name": "a", "npm": "x@1.2.3", "secret": "K"},  # a box server gets no secret
                    {"name": "a", "pip": "x>=1"},
                    {"name": "a", "npm": "x@1.2.3", "url": "https://a.b"}):
            with self.assertRaises(spec.SpecError):
                spec._mcp(bad, "x")


if __name__ == "__main__":
    unittest.main()


@needs_docker
class PinnedNode(Tmp):
    def test_pinned_node_runs_in_the_box_image(self):
        # Node 26's linux build needs libatomic, which the slim box image lacks: every npm MCP server failed to start
        from pivotal import box
        folder = addons.node(PINS, self.d / "cache")
        rc, tail = box.run_box(PINS["box"]["image"], ["/opt/node/bin/node", "-e", "console.log('node ok')"],
                               network="none", mounts=[(str(folder), "/opt/node", "ro")], env={}, timeout_s=60,
                               name="pv-nodetest", workdir="/tmp")
        self.assertEqual((rc, tail.strip()), (0, "node ok"))
