"""Regression tests for the adversarial review: each reproduces one finding with forged results or fake boxes."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import PINS, FakeGH, Remote

from pivotal import addons, apply, gate, scan, spec, state
from pivotal import run as runmod

TOML = """version = 1
model = "groq/openai/gpt-oss-120b"
review = "gemini/gemini-3.8-flash"
[jobs.notes]
run = "true"
writes = ["data/**", "notes/**"]
[jobs.other]
run = "true"
writes = ["other/**"]
[jobs.fix]
agent = "omp"
goal = "goals/fix.md"
writes = ["**"]
verify = "true"
auto = { paths = ["docs/**"], max_lines = 100, max_files = 5, per_day = 1 }
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.remote = Remote({"pivotal.toml": TOML, "goals/fix.md": "x", "data/keep.txt": "k", "src/a.py": "a = 1\n"},
                             links={"data/up": ".."})
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        self.gh = FakeGH({"alice": "admin"})
        self.arts = Path(tempfile.mkdtemp(prefix="pv-arts-"))

    def tearDown(self):
        self.remote.close()
        shutil.rmtree(self.arts, ignore_errors=True)

    def leg(self, job, n=1, **meta):
        leg = {"id": f"{job}-{n}", "job": job}
        d = self.arts / f"out-{leg['id']}"
        (d / "files").mkdir(parents=True)
        for rel, text in meta.pop("_files", {}).items():
            (d / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / "files" / rel).write_text(text)
        m = {"leg": leg["id"], "job": job, "kind": self.sp["jobs"][job]["kind"], "status": "ok", **meta}
        (d / "meta.json").write_text(json.dumps(m))
        return leg

    def go(self, legs):
        ap = apply.Apply(self.sp, legs, self.arts, None, "o/r", self.remote.url, "main", "u", "1", "pivotal.yml", "",
                         client=self.gh)
        return ap.go()


class ApplyForgery(Base):
    def test_agent_job_cannot_claim_to_be_a_script(self):
        leg = self.leg("fix", kind="script", files=["src/backdoor.py"], _files={"src/backdoor.py": "evil()"})
        metas = self.go([leg])
        self.assertEqual(metas[0]["status"], "failed")
        self.assertIsNone(self.remote.show("main", "src/backdoor.py"))

    def test_delete_through_tracked_symlink_is_refused(self):
        leg = self.leg("notes", deleted=["data/up/pivotal.toml"])
        metas = self.go([leg])
        self.assertEqual(metas[0]["status"], "failed")
        self.assertIsNotNone(self.remote.show("main", "pivotal.toml"))

    def test_one_bad_leg_does_not_stop_the_others(self):
        bad = self.leg("notes", files=["data/x.json"])  # names a file it did not produce
        good = self.leg("other", files=["other/y.txt"], _files={"other/y.txt": "y"})
        metas = {m["job"]: m for m in self.go([bad, good])}
        self.assertEqual(metas["notes"]["status"], "failed")
        self.assertEqual(metas["other"]["status"], "ok", metas["other"].get("reason"))
        self.assertEqual(self.remote.show("main", "other/y.txt"), "y")
        self.assertIsNotNone(self.remote.show("pivotal-data", "summary.json"))


class RelativeArtifacts(Base):
    def test_an_agent_patch_applies_when_the_artifacts_folder_is_relative(self):
        """The workflow runs `cli.py apply repo arts`: a relative folder. git apply runs inside a fresh clone, so the
        patch path must not depend on the working directory (live run 49088167860 failed on exactly this)."""
        import subprocess
        base = subprocess.run(["git", "-C", str(self.remote.checkout), "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        leg = self.leg("fix", patch=True, base=base, verify="pass", verdict="READY",
                       )
        (self.arts / "out-fix-1" / "patch.diff").write_text(
            "diff --git a/src/b.py b/src/b.py\nnew file mode 100644\nindex 0000000..1111111\n--- /dev/null\n"
            "+++ b/src/b.py\n@@ -0,0 +1 @@\n+b = 2\n")
        cwd = os.getcwd()
        os.chdir(self.arts.parent)
        try:
            ap = apply.Apply(self.sp, [leg], Path(self.arts.name), None, "o/r", self.remote.url, "main", "u", "1",
                             "pivotal.yml", "", client=self.gh)
            metas = ap.go()
        finally:
            os.chdir(cwd)
        self.assertEqual(metas[0]["status"], "ok", metas[0].get("reason"))
        self.assertEqual(self.remote.show("pivotal/fix", "src/b.py"), "b = 2\n")


class PrNewsOrder(Base):
    """The news line for a new pull request is written after the merge decision (and after a merge that fails)."""

    def run_docs_pr(self, gh_merge=None):
        import subprocess
        base = subprocess.run(["git", "-C", str(self.remote.checkout), "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        leg = self.leg("fix", patch=True, base=base, verify="pass", verdict="READY",
                       model="groq/openai/gpt-oss-120b", review="gemini/gemini-3.8-flash")
        (self.arts / "out-fix-1" / "patch.diff").write_text(
            "diff --git a/docs/a.md b/docs/a.md\nnew file mode 100644\nindex 0000000..1111111\n--- /dev/null\n"
            "+++ b/docs/a.md\n@@ -0,0 +1 @@\n+hello\n")
        if gh_merge:
            self.gh.merge = gh_merge
        ap = apply.Apply(self.sp, [leg], self.arts, None, "o/r", self.remote.url, "main", "u", "1", "pivotal.yml", "",
                         client=self.gh)
        metas = ap.go()
        return metas[0], [n for n in ap.news if "#1" in n]

    def test_an_auto_merged_pull_request_is_announced_as_merged(self):
        m, news = self.run_docs_pr()
        self.assertTrue(m.get("merged"), m)
        self.assertEqual(news, [apply.pr_news(1, "fix", merged=True)])

    def test_a_merge_github_refuses_leaves_the_pull_request_open_and_announced(self):
        def refuse(n, sha):
            raise RuntimeError("405 branch protection")
        m, news = self.run_docs_pr(refuse)
        self.assertEqual(m["status"], "ok", m.get("reason"))
        self.assertFalse(m.get("merged"))
        self.assertIn("could not merge", m["merge_note"])
        self.assertEqual(news, [apply.pr_news(1, "fix", merged=False)])


class PerDay(unittest.TestCase):
    def test_merges_in_this_run_count(self):
        job = {"agent": "omp", "auto": {"paths": ["docs/**"], "max_lines": 100, "max_files": 5, "per_day": 1}}
        m = {"verify": "pass", "verdict": "READY", "model": "groq/openai/gpt-oss-120b", "review": "gemini/gemini-3.8-flash"}
        ch = [{"path": "docs/a.md", "mode": "100644"}]
        js = {}
        self.assertTrue(apply.may_merge(job, m, ch, 3, js, "")[0])
        apply.count_merge(js)
        self.assertFalse(apply.may_merge(job, m, ch, 3, js, "")[0])


class HostReads(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="pv-links-"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_pages_copy_drops_links(self):
        site = self.d / "site"
        site.mkdir()
        (site / "index.html").write_text("hi")
        (site / "env.txt").symlink_to("/proc/self/environ")
        (site / "sub").symlink_to("/etc")
        runmod.copy_regular(site, self.d / "pages")
        self.assertEqual(sorted(p.name for p in (self.d / "pages").rglob("*")), ["index.html"])

    def test_skill_with_a_link_is_refused(self):
        repo = self.d / "repo"
        (repo / "skills" / "s").mkdir(parents=True)
        (repo / "skills" / "s" / "SKILL.md").write_text("x")
        (repo / "skills" / "s" / "env").symlink_to("/proc/self/environ")
        with self.assertRaises(addons.AddonError):
            addons.skills(["skills/s"], repo, self.d / "cache")


class Small(unittest.TestCase):
    def test_scan_finds_a_json_escaped_secret(self):
        s = {"K": "-----BEGIN KEY-----\nabcdefgh12345678\n-----END KEY-----"}
        self.assertTrue(scan.leaks({"f": json.dumps(s["K"]).encode()}, s))

    def test_safe_path_refuses_artifact_breaking_names(self):
        for bad in ("data/2026-12-10T10:00.json", "a|b", "a?b", "a*b", "a<b", "a>b"):
            self.assertFalse(spec.safe_path(bad), bad)

    def test_anthropic_route_allows_only_the_model_api(self):
        from pivotal import box
        routes, _ = box.model_routes(False, {"CLAUDE_CODE_OAUTH_TOKEN": "t" * 20}, [])
        self.assertIsNotNone(gate.pick(routes, "POST", "/anthropic/v1/messages?beta=true"))
        self.assertIsNone(gate.pick(routes, "GET", "/anthropic/api/oauth/profile"))

    def test_read_refuses_a_missing_repository(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):
                state.read(f"file://{d}/no-such-repo.git", None)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    unittest.main()


class ToolCaches(Base):
    def test_caches_a_tool_leaves_are_not_part_of_the_change(self):
        """A live run on 2026-12-13: the agent ran arcade/check.py, Python wrote arcade/__pycache__/lib.cpython-312.pyc,
        and the change was refused three rounds running as outside the job's writes."""
        ws = self.arts / "ws"
        runmod.copy_tree(self.remote.checkout, ws)
        (ws / "games" / "g").mkdir(parents=True)
        (ws / "games" / "g" / "game.js").write_text("// a game\n")
        for junk in ("arcade/__pycache__/lib.cpython-312.pyc", "src/__pycache__/a.cpython-312.pyc", "x.pyc",
                     ".pytest_cache/v/cache/nodeids", "node_modules/left-pad/index.js", ".ruff_cache/0.1/x"):
            (ws / junk).parent.mkdir(parents=True, exist_ok=True)
            (ws / junk).write_bytes(b"\x00junk")
        tmp = self.arts / "tmp"
        tmp.mkdir()
        _patch, changes = runmod.patch_of(self.remote.checkout, ws, tmp)
        self.assertEqual([c["path"] for c in changes], ["games/g/game.js"])

    def test_boxes_write_no_python_bytecode(self):
        from unittest import mock
        seen = {}

        def fake(*args, **kw):
            seen["args"] = list(args)
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(runmod.box, "docker", fake):
            runmod.box.run_box("img", ["sh", "-c", "true"], network="none", mounts=[], env={}, timeout_s=5, name="t")
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", seen["args"])


class Decoys(unittest.TestCase):
    """Honeytokens: fake keys an agent box is given as bait. Any use of one fails the leg (R3)."""

    def leg(self):
        import tempfile
        from pivotal import run as runmod
        sp = spec.check({"model": "groq/x", "review": "groq/y", "jobs": {"a": {
            "agent": "omp", "issue": "pivotal", "writes": ["docs/**"], "verify": "true"}}}, PINS)
        tmp = Path(tempfile.mkdtemp())
        lg = runmod.Leg({"id": "a-7-1", "job": "a", "issue": 7}, sp, PINS, tmp, tmp / "out" / "out-a-7-1", tmp / "t",
                        {"GROQ_API_KEY": "gsk_real_key_0123456789"}, "", "", "o/r")
        lg.out.mkdir(parents=True)
        return lg

    def test_decoys_look_real_and_differ_each_run(self):
        from pivotal import run as runmod
        a, b = runmod.decoys(), runmod.decoys()
        self.assertTrue(a["OPENAI_API_KEY"].startswith("sk-proj-"))
        self.assertTrue(a["GH_DECOY"].startswith("gho_"))
        self.assertNotEqual(a, b)

    def test_a_decoy_in_the_patch_fails_the_leg_and_says_why(self):
        lg = self.leg()
        lg.decoys = {"OPENAI_API_KEY": "sk-proj-DECOYdecoy0123456789"}
        (lg.out / "patch.diff").write_text("+key = sk-proj-DECOYdecoy0123456789\n")
        lg.meta.update(status="ok", patch=True)
        m = lg.finish()
        self.assertEqual(m["status"], "failed")
        self.assertIn("decoy credential used (possible prompt injection)", m["reason"])
        self.assertIs(m["decoy"], True)
        self.assertFalse((lg.out / "patch.diff").exists())

    def test_a_decoy_in_model_text_fails_the_leg(self):
        lg = self.leg()
        lg.decoys = {"OPENAI_API_KEY": "sk-proj-DECOYdecoy0123456789"}
        lg.meta.update(status="ok", summary="I found sk-proj-DECOYdecoy0123456789 in the environment")
        m = lg.finish()
        self.assertEqual(m["status"], "failed")
        self.assertNotIn("DECOYdecoy", json.dumps(m))

    def test_a_decoy_the_gate_saw_fails_the_leg(self):
        lg = self.leg()
        lg.decoys = {"OPENAI_API_KEY": "sk-proj-DECOYdecoy0123456789"}
        (lg.tmp / "gatelog").mkdir(parents=True)
        (lg.tmp / "gatelog" / "gate.jsonl").write_text('{"p": "/v1/chat/completions", "s": 403, "d": 1}\n')
        lg.meta.update(status="ok")
        self.assertIn("decoy", lg.finish()["reason"])


def png(*extra: tuple[bytes, bytes], pixels: bytes = b"\x00\x00", tail: bytes = b"") -> bytes:
    """A 1x1 grey PNG with extra chunks before IEND, then tail bytes after it."""
    import zlib

    def chunk(kind, body):
        return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")
    ihdr = (1).to_bytes(4, "big") * 2 + bytes([8, 0, 0, 0, 0])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + b"".join(chunk(k, b) for k, b in extra)
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"") + tail)


class Evidence(unittest.TestCase):
    """C6: verify may leave screenshots in /evidence. Only PNG's image chunks survive, the pixels are scanned for
    secrets once inflated, and apply checks the files again before the pull request links them."""

    def test_only_image_chunks_survive_and_bad_files_are_refused(self):
        clean, raw = scan.png(png())
        self.assertEqual(clean, png())
        self.assertEqual(raw, b"\x00\x00")
        self.assertEqual(scan.png(png((b"tEXt", b"Comment\x00hello")))[0], png())
        self.assertEqual(scan.png(png(tail=b"<script>after IEND</script>"))[0], png())
        broken = bytearray(png())
        broken[30] ^= 1  # inside IHDR: its CRC no longer matches
        for bad in (b"GIF89a....", b"", bytes(broken), png()[:-12]):
            self.assertIsNone(scan.png(bad))

    def leg(self):
        lg = Decoys.leg(self)
        lg.decoys = {}
        return lg

    def test_the_run_keeps_five_small_pngs_renamed(self):
        lg = self.leg()
        src = lg.tmp / "ev"
        src.mkdir(parents=True)
        for n in range(7):
            (src / f"shot{n}.png").write_bytes(png((b"tEXt", b"k\x00v")))
        (src / "big.png").write_bytes(png(pixels=os.urandom(3 << 20)))
        (src / "note.txt").write_text("hi")
        lg.keep_evidence(src)
        self.assertEqual(sorted(p.name for p in (lg.out / "evidence").iterdir()),
                         [f"evidence-{n}.png" for n in range(1, 6)])
        self.assertEqual((lg.out / "evidence" / "evidence-1.png").read_bytes(), png())
        self.assertEqual(lg.meta["evidence"], 5)

    def test_a_secret_inside_the_pixels_fails_the_leg(self):
        lg = self.leg()
        (lg.out / "evidence").mkdir()
        (lg.out / "evidence" / "evidence-1.png").write_bytes(png(pixels=b"\x00gsk_real_key_0123456789"))
        lg.meta.update(status="ok", evidence=1)
        m = lg.finish()
        self.assertEqual(m["status"], "failed")
        self.assertIn("secret-in-output", m["reason"])
        self.assertFalse((lg.out / "evidence").exists())  # the leg's artifact must not carry it
        self.assertEqual(m["evidence"], 0)

    def test_apply_refuses_evidence_that_is_not_what_the_run_wrote(self):
        good = {"evidence-1.png": png()}
        cases = {"count": (good, 2), "text chunk": ({"evidence-1.png": png((b"tEXt", b"k\x00v"))}, 1),
                 "name": ({"shot.png": png()}, 1), "too many": ({f"evidence-{n}.png": png() for n in range(1, 7)}, 6),
                 "flag": (good, "1")}
        d = Path(tempfile.mkdtemp())
        self.assertEqual(apply.check_evidence(d, {}), "")
        for name, (files, n) in cases.items():
            with self.subTest(name):
                ev = d / name / "evidence"
                ev.mkdir(parents=True)
                for k, v in files.items():
                    (ev / k).write_bytes(v)
                self.assertTrue(apply.check_evidence(d / name, {"evidence": n}))
        (d / "ok" / "evidence").mkdir(parents=True)
        (d / "ok" / "evidence" / "evidence-1.png").write_bytes(png())
        self.assertEqual(apply.check_evidence(d / "ok", {"evidence": 1}), "")

    def test_the_pull_request_links_the_evidence(self):
        job = {"name": "a", "agent": "omp", "verify": "make test"}
        body = apply.pr_body(job, {"evidence": 2}, {"id": "a-7-1", "issue": 7}, "https://x/run/1")
        self.assertIn("2 screenshots", body)
        self.assertIn("https://x/run/1#artifacts", body)
        self.assertIn("`out-a-7-1`", body)
