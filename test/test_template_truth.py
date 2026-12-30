"""The templates tell the truth on messy input: a proof that is missing, a date that is odd, an answer that is cut."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_templates import AUDIT, T, deployable, load


class AuditGate(unittest.TestCase):
    def setUp(self):
        self.gate = load(AUDIT / "scripts" / "deploy.py", "audit_deploy")
        self.check = load(AUDIT / "scripts" / "check_audit.py", "audit_check")
        self.d = deployable()

    def findings(self, **change):
        f = self.d / "audit" / "findings.json"
        data = {**json.loads(f.read_text()), **change}
        data["source"] = load(AUDIT / "scripts" / "pinned.py", "audit_pinned").source_hash(self.d)
        f.write_text(json.dumps(data))

    def test_a_deleted_proof_of_a_real_flaw_blocks_the_deploy(self):
        next((self.d / "test" / "poc").glob("*.sol")).unlink()
        self.findings(pocs=[])
        self.assertIn("real", " ".join(self.gate.blockers(self.d)))

    def test_a_proof_the_scan_has_not_run_blocks_the_deploy(self):
        (self.d / "test" / "poc" / "M-anyone-is-owner.t.sol").write_text("contract X {}")
        self.assertTrue(self.gate.blockers(self.d))
        self.findings()  # even when the hash is right
        self.assertIn("M-anyone-is-owner", " ".join(self.gate.blockers(self.d)))

    def test_a_proof_edited_after_the_scan_blocks_the_deploy(self):
        poc = next((self.d / "test" / "poc").glob("*.sol"))
        poc.write_text(poc.read_text() + "\n// now it passes\n")
        self.assertTrue(self.gate.blockers(self.d))

    def test_a_findings_file_without_its_parts_blocks_the_deploy(self):
        for missing in ({"tests": None}, {"pocs": None}, {"tests": {}}, {"pocs": ["x"]}):
            with self.subTest(missing):
                self.d = deployable()
                self.findings(**missing)
                self.assertTrue(self.gate.blockers(self.d))

    def test_the_shipped_note_still_passes_after_the_tutorials_fix(self):
        self.assertEqual(self.check.problems(self.d), [])

    def test_the_report_shows_the_fixed_flaw_as_fixed(self):
        subprocess.run([sys.executable, "-B", str(self.d / "scripts" / "build_site.py")], cwd=self.d, check=True,
                       capture_output=True)
        page = (self.d / "_site" / "index.html").read_text()
        self.assertIn("poc-fixed", page)
        self.assertIn("S-reentrancy-eth-f8d39f47", page)
        self.assertRegex(page, r'sev-high"><b>0</b>')  # a fixed flaw is not an open one
        scan = load(AUDIT / "scripts" / "scan.py", "audit_scan")
        data = json.loads((self.d / "audit" / "findings.json").read_text())
        self.assertNotIn("found by the auditor", scan.report(data))

    def test_ask_for_a_fix_fills_in_the_finding(self):
        site = load(AUDIT / "scripts" / "build_site.py", "audit_site")
        self.assertIn("&amp;finding=S-x-00000000", site.card({
            "id": "S-x-00000000", "title": "x", "file": "contracts/Vault.sol", "lines": [1, 2], "severity": "high",
            "verdict": "real", "reason": "r", "poc": None, "by": "Slither"}))

    def test_a_deploy_is_recorded_even_when_the_receipt_does_not_come(self):
        out = json.dumps({"deployedTo": "0x" + "a" * 40, "transactionHash": "0x" + "1" * 64})

        def rpc(method, params=None):
            if method == "eth_chainId":
                return "0x14a34"
            raise OSError("HTTP Error 429")

        def forge(argv, **kw):
            if "verify-contract" in argv:
                raise subprocess.TimeoutExpired(argv, 300)
            return subprocess.CompletedProcess(argv, 0, out if "create" in argv else "", "")
        old = os.getcwd()
        os.chdir(self.d)
        self.addCleanup(os.chdir, old)
        with mock.patch.dict(os.environ, {"BASE_SEPOLIA_PRIVATE_KEY": "ab" * 32}), \
                mock.patch.multiple(self.gate, rpc_at=lambda url: rpc, ready=lambda: None), \
                mock.patch.object(self.gate.subprocess, "run", forge), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.gate.main(), 0)
        rec = json.loads(Path("deployments/base-sepolia.json").read_text())
        self.assertEqual((rec["address"], rec["block"], rec["verified"]), ("0x" + "a" * 40, None, False))


def run_at(d: Path, script: str, *args, **env):
    """One template script in its own process, in a copy of the template."""
    return subprocess.run([sys.executable, "-B", script, *args], cwd=d, capture_output=True, text=True, timeout=60,
                          env={**os.environ, **env})


def copy(name: str) -> Path:
    d = Path(tempfile.mkdtemp()) / name
    shutil.copytree(T / name, d, ignore=shutil.ignore_patterns("__pycache__", "_site"))
    return d


class Youtube(unittest.TestCase):
    def setUp(self):
        self.lib = load(T / "kb/kb/scripts/kblib.py", "kblib")

    def test_a_quote_in_any_script_is_found(self):
        rows = [(5, "今日は注文ブロックについて詳しく説明します"), (9, "Сегодня мы говорим о рынке и цене"),
                (12, "one two three four")]
        self.assertEqual(self.lib.find_quote("注文ブロックについて詳しく", rows), 5)
        self.assertEqual(self.lib.find_quote("мы говорим о рынке", rows), 9)
        self.assertIsNone(self.lib.find_quote("注文", rows))  # too short to prove anything
        self.assertIsNone(self.lib.find_quote("two three", rows))
        self.assertIsNone(self.lib.find_quote("これは誰も言っていない言葉です", rows))

    def test_topics_in_any_script_keep_their_own_name(self):
        mod = load(T / "kb/kb/scripts/extract.py", "kb_extract")
        self.assertNotEqual(mod.slug("注文ブロック"), mod.slug("市場構造"))
        self.assertEqual(mod.slug("Order blocks!"), "order-blocks")

    def test_an_answer_with_nulls_still_makes_its_page(self):
        mod = load(T / "kb/kb/scripts/extract.py", "kb_extract")
        rows = [(1, "one two three four five")]
        meta = {"id": "abcdefghijk", "url": "https://www.youtube.com/watch?v=abcdefghijk"}
        page = mod.page(meta, {"summary": None, "topics": None, "quotes": [
            {"text": "one two three four", "why": None}]}, rows)
        self.assertNotIn("None", page)
        self.assertIsNone(mod.page(meta, {"quotes": None}, rows))

    def test_the_extract_call_leaves_the_temperature_to_the_model(self):
        self.assertNotIn("temperature", (T / "kb/kb/scripts/extract.py").read_text())

    def test_a_premiere_waits_alone_and_a_number_in_an_error_is_not_a_limit(self):
        mod = load(T / "kb/kb/scripts/transcribe.py", "kb_transcribe")

        def says(err):
            with mock.patch.object(mod.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", err)):
                mod.download(Path("/x"), "abcdefghijk", Path(tempfile.mkdtemp()))
        for err in ("ERROR: Premieres in 3 days", "ERROR: This live event will begin in 5 hours."):
            with self.assertRaises(mod.NotYet):
                says(err)
        with self.assertRaises(mod.Blocked):
            says("ERROR: unable to download: HTTP Error 429: Too Many Requests")
        with self.assertRaises(RuntimeError):
            says("ERROR: [youtube] x429abcdefg: Requested format is not available")

    def batch(self, make, clock):
        """main() over two videos with made-up tools (make(module) gives the download); returns the results by id."""
        mod = load(T / "kb/kb/scripts/transcribe.py", "kb_transcribe")
        d = Path(tempfile.mkdtemp())
        (d / "items.json").write_text(json.dumps([{"id": "aaaaaaaaaaa"}, {"id": "bbbbbbbbbbb"}]))
        got = []
        with mock.patch.multiple(mod, setup=lambda: d, download=make(mod), chunks=lambda v, a, f: [a], items=lambda: [
                {"id": "aaaaaaaaaaa"}, {"id": "bbbbbbbbbbb"}], raw_path=lambda vid, write=False: d / f"{vid}.md",
                whisper=lambda p, k: {"segments": [{"start": 0, "text": "hello"}]},
                out=lambda name, rows: got.extend(rows) if name == "results.jsonl" else None), \
                mock.patch.object(mod.time, "monotonic", side_effect=clock), contextlib.redirect_stdout(io.StringIO()):
            mod.main()
        return {r["id"]: r for r in got}

    def test_one_premiere_does_not_hold_up_the_next_video(self):
        def make(mod):
            def download(venv, vid, folder):
                if vid[0] == "a":
                    raise mod.NotYet("premieres in 3 days")
                return folder / "a.mp3"
            return download
        got = self.batch(make, lambda: 0)
        self.assertTrue(got["aaaaaaaaaaa"].get("wait"))
        self.assertTrue(got["bbbbbbbbbbb"].get("ok"))

    def test_a_batch_stops_in_time_to_keep_what_it_finished(self):
        clock = [0]

        def make(mod):
            def download(venv, vid, folder):
                clock[0] += 3601  # one very long video
                return folder / "a.mp3"
            return download
        got = self.batch(make, lambda: clock[0])
        self.assertTrue(got["aaaaaaaaaaa"].get("ok"))
        self.assertTrue(got["bbbbbbbbbbb"].get("wait"))

    def test_a_title_written_as_a_list_still_builds(self):
        d = copy("kb")
        page = next((d / "kb" / "sources").glob("*.md"))
        page.write_text(re.sub(r"^title: .*$", 'title: ["a", "b"]', page.read_text(), count=1, flags=re.M))
        r = run_at(d / "kb" / "scripts", "build_site.py")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])


class Charts(unittest.TestCase):
    def setUp(self):
        self.d = copy("tracker")
        self.sid = sorted((self.d / "data" / "series").glob("*.csv"))[0]

    def test_a_row_with_an_odd_time_is_skipped_everywhere(self):
        with self.sid.open("a") as f:
            f.write("2026-12-20,5\nsoon,6\n")
        (self.d / "data" / "alerts.csv").write_text("time,series,text\n2026-12-20,x,odd\n2026-12-20T00:00:00Z,x,good\n")
        for script in ("picture.py", "build.py"):
            r = run_at(self.d / "track", script)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertNotIn("odd", (self.d / "_site" / "alerts.xml").read_text())

    def test_two_alerts_at_once_are_two_feed_entries(self):
        b = load(T / "tracker/track/build.py", "track_build")
        same = [{"time": "2026-12-20T00:00:00Z", "series": "a", "text": x} for x in ("rose", "fell")]
        self.assertEqual(len(set(re.findall(r"<guid[^>]*>(.*?)</guid>", b.rss(same, "t")))), 2)

    def test_a_reading_never_joins_the_line_before_it(self):
        lib = load(T / "tracker/track/lib.py", "track_lib")
        folder = Path(tempfile.mkdtemp())
        with mock.patch.object(lib, "SERIES", folder):
            (folder / "a.csv").write_text("time,value\n2026-12-20T00:00:00Z,5")
            lib.append("a", "2026-12-21T00:00:00Z", 6.0)
            self.assertEqual([v for _, v in lib.history("a")], [5, 6])

    def test_a_top_ten_of_three_is_not_a_reading(self):
        lib = load(T / "tracker/track/lib.py", "track_lib")
        s = {"id": "a", "sum": "", "field": "v", "top": 10}
        with self.assertRaises(lib.SourceError):
            lib.reading(s, [{"v": 1}, {"v": 2}, {"v": 3}, {"x": 1}])
        self.assertEqual(lib.reading({**s, "top": 2}, [{"v": 1}, {"v": 2}, {"v": 3}]), 5)

    def test_short_numbers_and_wide_titles_fit(self):
        pic = load(T / "tracker/track/picture.py", "track_picture")
        self.assertEqual([pic.short(v) for v in (999600, 999.96e6, 350e9, 161234, 42)], ["1M", "1B", "350B", "161k", "42"])
        self.assertLessEqual(len(pic.cut("価" * 60, 60)), 30)
        self.assertEqual(pic.cut("Bitcoin price", 60), "Bitcoin price")

    def test_a_long_history_draws_few_points_and_keeps_its_peak(self):
        pic = load(T / "tracker/track/picture.py", "track_picture")
        pts = [(f"2026-{1 + i // 720:02d}-{1 + i // 24 % 28:02d}T{i % 24:02d}:00:00Z", 1.0 + (i == 3333)) for i in range(7000)]
        svg = pic.draw([{"title": "x", "unit": "", "points": pts}])
        line = re.search(r'class="line" d="([^"]+)"', svg).group(1)
        self.assertLess(line.count("L"), 400)
        self.assertIn(" 60.0", line)  # the one peak still reaches the top


class SmallAnswers(unittest.TestCase):
    """GitHub and other hosts answer oddly: each job waits or skips, and keeps what it has."""

    def test_no_network_means_later_for_the_keyless_jobs(self):
        import http.client
        import urllib.error
        for name, script in (("profile", "profile/update.py"), ("arcade", "arcade/votes.py"),
                             ("awesome", "awesome/discover.py")):
            for err in (urllib.error.URLError("down"), TimeoutError("slow"), http.client.IncompleteRead(b"")):
                with self.subTest(name=name, err=type(err).__name__):
                    d = copy(name)
                    mod = load(d / script, f"odd_{name}")
                    if name == "arcade":
                        mock.patch.object(mod, "games", lambda: [(None, {"issue": 3})]).start()
                    with mock.patch("urllib.request.urlopen", side_effect=err), contextlib.redirect_stdout(io.StringIO()), \
                            mock.patch.dict(os.environ, {"PIVOTAL_REPO": "o/r"}):
                        self.assertEqual(mod.main(), 75)
            mock.patch.stopall()

    def test_the_profile_counts_every_repo_past_the_first_hundred(self):
        mod = load(T / "profile/profile/update.py", "profile_update")
        pages = {1: [{"name": f"r{i}"} for i in range(100)], 2: [{"name": "last"}]}
        with mock.patch.object(mod, "get", lambda path: pages[int(path.rsplit("=", 1)[1])]):
            self.assertEqual(len(mod.repos_of("o")), 101)

    def test_the_scout_skips_a_model_whose_answer_is_odd(self):
        mod = load(T / "lab/scripts/scout.py", "lab_scout")
        doc = json.loads((T / "lab" / "models.json").read_text())
        for odd in (None, [], {"id": None}, {"id": "a/b", "cardData": [], "siblings": None, "downloads": None}):
            with self.subTest(odd=odd):
                _, added, skipped = mod.scout(json.loads(json.dumps(doc)), ["a/b"], lambda repo, o=odd: o)
                self.assertEqual((added, len(skipped)), ([], 1))
        self.assertEqual(mod.ids([{"id": "a/b"}, None, {"x": 1}, {"id": 5}]), ["a/b"])
        self.assertEqual(mod.ids({"error": "busy"}), [])

    def test_a_forge_suite_with_no_results_is_not_a_crash(self):
        mod = load(AUDIT / "scripts" / "scan.py", "audit_scan")
        self.assertEqual(mod.outcomes('{"test/a.t.sol:A": {"test_results": null}, "test/b.t.sol:B": null}'), {})


class Notebook(unittest.TestCase):
    def test_a_server_that_stopped_shows_its_log_and_never_says_serving(self):
        nb = json.loads((T / "lab" / "kaggle" / "try.ipynb").read_text())
        cell = next("".join(c["source"]) for c in nb["cells"] if "server.log" in "".join(c["source"]))
        tail = cell[cell.index("up = False"):] if "up = False" in cell else cell[cell.index("for _ in range(600)"):]
        d = Path(tempfile.mkdtemp())
        (d / "server.log").write_text("out of memory")
        proc = mock.Mock(poll=lambda: 1)
        fake = mock.Mock()
        fake.request.urlopen.side_effect = OSError("refused")
        said = io.StringIO()
        with contextlib.redirect_stdout(said), self.assertRaises(SystemExit):
            exec(tail, {"proc": proc, "urllib": fake, "TMP": str(d), "MODEL": "m", "time": mock.Mock()})
        self.assertIn("out of memory", said.getvalue())
        self.assertNotIn("serving", said.getvalue())


class Catalog(unittest.TestCase):
    def test_speeds_show_only_once_something_was_measured(self):
        d = copy("lab")
        self.assertEqual(run_at(d, "scripts/build_site.py").returncode, 0)
        self.assertNotIn("tok/s", (d / "_site" / "index.html").read_text())


class List(unittest.TestCase):
    def setUp(self):
        self.d = load(T / "awesome/awesome/discover.py", "awesome_discover")
        self.c = load(T / "awesome/awesome/check.py", "awesome_check")
        self.readme = (T / "awesome" / "README.md").read_text()

    def test_what_discover_writes_passes_the_check(self):
        block = self.d.markdown([{"repo": "a/b", "description": "Thing", "stars": 2, "site": "https://a.github.io/b/", "jobs": 1,
                                  "features": ["pages"]}])
        self.assertEqual(self.c.problems(self.d.splice(self.readme, block)), [])

    def test_your_own_topic_lists_repos_that_are_not_pivotal_repos(self):
        import urllib.error
        repo = {"full_name": "alice/tool", "description": "A tool", "stargazers_count": 3, "topics": ["cli", "rust", "mytopic"]}
        gone = urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO())
        with mock.patch.object(self.d, "get", side_effect=gone), mock.patch.object(self.d, "TOPIC", "mytopic"):
            e = self.d.entry(repo, set())
            self.assertEqual((e["repo"], e["features"]), ("alice/tool", ["cli", "rust"]))
            self.assertIn("mytopic", self.d.markdown([]))

    def test_your_own_sections_pass_the_check(self):
        own = re.sub(r"^## Recipes$", "## Tools I like", self.readme, flags=re.M)
        self.assertEqual(self.c.problems(own), [])

    def test_a_suggestion_merges_on_its_own_only_when_it_adds(self):
        from helpers import PINS
        from pivotal import spec
        self.assertTrue(spec.load(T / "awesome" / "pivotal.toml", PINS)["jobs"]["suggest"]["auto"]["add_only"])
        self.assertTrue(spec.load(T / "brain" / "pivotal.toml", PINS)["jobs"]["file"]["auto"]["add_only"])


class Bluesky(unittest.TestCase):
    def test_an_impossible_date_is_named_and_does_not_stop_the_others(self):
        check = load(T / "social/scripts/check_post.py", "check_post")
        post = load(T / "social/scripts/post.py", "social_post")
        d = Path(tempfile.mkdtemp())
        (d / "2026-02-30.md").write_text("no such day")
        (d / "2026-03-01.md").write_text("fine")
        self.assertIn("2026-02-30.md", " ".join(check.problems(d)))
        drafts, odd = post.due(d, d / "sent", "2026-12-29")
        self.assertEqual([p.name for p in drafts], ["2026-03-01.md"])
        self.assertIn("2026-02-30.md", " ".join(odd))

    def test_another_post_under_the_same_key_is_not_taken_for_this_one(self):
        post = load(T / "social/scripts/post.py", "social_post")
        d = Path(tempfile.mkdtemp())
        (d / "2026-03-01.md").write_text("the new words")
        there = {"uri": "at://x/1", "value": {"text": "older words"}}
        with mock.patch.object(post, "call", return_value={"did": "did:x", "accessJwt": "j"}), \
                mock.patch.object(post.urllib.request, "urlopen", return_value=io.BytesIO(json.dumps(there).encode())):
            with self.assertRaises(SystemExit) as stop:
                post.post_next(d, d / "sent", "2026-12-29", "h", "p")
        self.assertIn("different", str(stop.exception))
        self.assertFalse((d / "sent").exists())


class SecondBrain(unittest.TestCase):
    def test_the_example_is_apart_from_your_own_wiki(self):
        checkin = load(T / "brain/scripts/checkin.py", "checkin")
        check = load(T / "brain/scripts/check_wiki.py", "check_wiki")
        d = copy("brain")
        self.assertFalse([p for f in ("people", "projects", "ideas") for p in (d / "wiki" / f).glob("*.md")])
        shown = (d / "example" / "TODAY.md").read_text()
        said = re.search(r"^> (.*)$", shown, re.M).group(1)
        self.assertEqual(checkin.render(d / "example" / "wiki", "2026-12-17", said), shown)
        shutil.rmtree(d / "example")
        self.assertEqual(check.problems(d / "wiki"), [])


if __name__ == "__main__":
    unittest.main()
