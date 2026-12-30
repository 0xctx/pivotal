"""Template scripts meet limits, refusals and odd input without losing work, doubling a post or inventing data."""

import io
import json
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from helpers import PINS, ROOT
from test_templates import AUDIT, hf, load

from pivotal import run, spec

T = ROOT / "templates"
KB = T / "kb" / "kb" / "scripts"


def refused(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", code, "no", {}, io.BytesIO(b"{}"))


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)


class ExitWait(Tmp):
    def test_a_script_that_exits_75_waits_and_any_other_code_fails(self):
        sp = spec.check({"jobs": {"a": {"run": "x", "every": "1d", "net": "internet"}}}, PINS)
        for code, status in ((75, "deferred"), (1, "failed")):
            leg = run.Leg.__new__(run.Leg)
            leg.sp, leg.job, leg.leg, leg.tag, leg.secrets, leg.decoys = sp, sp["jobs"]["a"], {"id": "a-1"}, "t", {}, {}
            leg.repo, leg.tmp, leg.out, leg.repo_name = T / "social", self.tmp / str(code), self.tmp / f"o{code}", "o/r"
            leg.tmp.mkdir()
            leg.meta = {"status": "failed", "items": {}}
            leg.finish = lambda leg=leg: leg.meta
            with mock.patch.object(run.box, "run_box", return_value=(code, "GitHub's hourly limit is reached")):
                self.assertEqual(leg.script()["status"], status)
            self.assertIn("hourly limit", leg.meta["reason"])


class Kb(Tmp):
    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(KB))
        self.addCleanup(sys.path.remove, str(KB))
        self.t = load(KB / "transcribe.py", "kb_transcribe")
        self.store, self.out = self.tmp / "store", self.tmp / "out"
        self.store.mkdir()
        self.out.mkdir()

    def transcribe(self, answers, parts=3):
        """One run over one video of `parts` chunks; whisper gives these answers in turn. Returns (results, calls)."""
        calls = []

        def whisper(path, key):
            calls.append(path.name)
            a = answers[len(calls) - 1]
            if isinstance(a, Exception):
                raise a
            return {"segments": [{"start": 1, "text": a}]}
        shutil.rmtree(self.out)
        self.out.mkdir()
        q = self.tmp / "items.jsonl"
        q.write_text('{"id": "abcdefghijk", "data": {"title": "T"}}\n')
        env = {"PIVOTAL_STORE": str(self.store), "PIVOTAL_OUT": str(self.out), "PIVOTAL_ITEMS": str(q), "GROQ_API_KEY": "k"}
        with mock.patch.dict("os.environ", env), mock.patch.object(self.t, "setup", lambda: self.tmp), \
                mock.patch.object(self.t, "download", lambda *a: self.tmp / "a"), mock.patch.object(self.t, "whisper", whisper), \
                mock.patch.object(self.t, "chunks", lambda *a: [Path(f"part{i:03d}.mp3") for i in range(parts)]):
            self.assertEqual(self.t.main(), 0)
        return json.loads((self.out / "results.jsonl").read_text().splitlines()[0]), calls

    def test_a_long_video_finishes_over_several_runs(self):
        result, _ = self.transcribe(["one", self.t.Blocked("limit")])
        self.assertEqual(result, {"id": "abcdefghijk", "wait": True})
        result, calls = self.transcribe(["two", "three"])
        self.assertEqual((result["ok"], calls), (True, ["part001.mp3", "part002.mp3"]))  # part 0 is not sent again
        text = (self.store / "raw" / "abcdefghijk.md").read_text()
        self.assertIn("[00:00:01] one", text)
        self.assertIn(f"[{self.t.hms(2 * self.t.CHUNK + 1)}] three", text)
        self.assertEqual([p for p in self.store.rglob("*") if p.is_file()], [self.store / "raw" / "abcdefghijk.md"])

    def test_one_part_fits_an_hour_of_the_free_limit(self):
        self.assertLessEqual(self.t.CHUNK, 1500)

    def test_a_damaged_partial_is_started_again(self):
        (self.store / "partial").mkdir()
        for bad in ("nope", "[]", '{"chunk": 9, "parts": [[]]}', '{"chunk": 1500, "parts": [["x"]]}'):
            (self.store / "partial" / "abcdefghijk.json").write_text(bad)
            _, calls = self.transcribe(["one", "two", "three"])
            self.assertEqual(len(calls), 3, bad)
            shutil.rmtree(self.store / "raw")


class Tracker(Tmp):
    def setUp(self):
        super().setUp()
        self.lib = load(T / "tracker" / "track" / "lib.py", "tracker_lib2")
        self.c = load(T / "tracker" / "track" / "collect.py", "tracker_collect")

    def test_infinity_is_not_a_reading(self):
        for v in ("inf", "-Infinity", float("inf"), "nan"):
            with self.assertRaises(self.lib.SourceError, msg=v):
                self.lib.reading({"id": "p", "title": "P", "value": "a"}, {"a": v})
        with self.assertRaises(self.lib.SourceError):
            self.lib.reading({"id": "p", "title": "P", "sum": "a", "field": ""}, {"a": [float("inf")]})

    def test_a_reading_keeps_every_digit(self):
        with mock.patch.object(self.lib, "SERIES", self.tmp):
            for v in (1234567.0, 0.000012345678, 258341.0, 3.5):
                self.lib.append("x", "2026-12-29T00:00:00Z", v)
            self.assertEqual([v for _, v in self.lib.history("x")], [1234567.0, 0.000012345678, 258341.0, 3.5])
            self.assertIn(",1234567\n", (self.tmp / "x.csv").read_text().replace("\r", ""))

    def test_an_alert_reads_like_a_number(self):
        text = self.lib.alerts({"title": "Stars", "alert": {"above": 1000000}}, 1, 1234567.0)[0]
        self.assertEqual(text, "Stars rose above 1,000,000: now 1,234,567")
        self.assertIn("now 0.0000123", self.lib.alerts({"title": "P", "alert": {"below": 1}}, 2, 0.0000123)[0])

    def collect(self, fetch, repos=("a/One", "b/two", "gone/x")):
        series = [{"id": r.split("/")[0], "title": r, "github_stars": r} for r in repos]
        with mock.patch.multiple(self.c, load=lambda: series, SERIES=self.tmp / "s", DATA=self.tmp, fetch=fetch,
                                 append=lambda sid, when, v: self.got.update({sid: v}), history=lambda sid: []), \
                mock.patch.object(self.c.time, "sleep", self.slept.append):
            return self.c.main()

    def test_every_star_count_comes_from_one_request(self):
        self.got, self.slept, urls = {}, [], []

        def fetch(url):
            urls.append(url)
            if "/search/" in url:
                return {"items": [{"full_name": "A/one", "stargazers_count": 5}, {"full_name": "b/two", "stargazers_count": 7}]}
            raise refused(404)
        self.assertEqual(self.collect(fetch), 0)
        self.assertEqual(self.got, {"a": 5.0, "b": 7.0})
        self.assertEqual(len(urls), 2)  # the search, then the one repo it did not return
        self.assertEqual(list(json.loads((self.tmp / "errors.json").read_text())["errors"]), ["gone"])

    def test_the_search_is_tried_again_after_a_minute(self):
        self.got, self.slept, answers = {}, [], [refused(403), {"items": [{"full_name": "a/One", "stargazers_count": 5}]}]

        def fetch(url):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        self.assertEqual(self.collect(fetch, repos=("a/One",)), 0)
        self.assertEqual((self.got, len(self.slept)), ({"a": 5.0}, 1))


class Awesome(Tmp):
    def setUp(self):
        super().setUp()
        self.d = load(T / "awesome" / "awesome" / "discover.py", "discover2")

    def test_a_limit_or_a_short_answer_waits_and_changes_nothing(self):
        before = (T / "awesome" / "README.md").read_text()
        for answer in (refused(403), refused(429), refused(503), b'{"incomplete_results": true, "items": []}'):
            with mock.patch.object(self.d, "get", side_effect=[answer]):
                self.assertEqual(self.d.main(), 75, answer)
        self.assertEqual((T / "awesome" / "README.md").read_text(), before)

    def test_a_deeply_nested_toml_is_not_a_pivotal_repo(self):
        for body in (b"a = " + b"[" * 5000 + b"]" * 5000, b"jobs = 1"):
            with mock.patch.object(self.d, "get", return_value=body):
                self.assertIsNone(self.d.entry({"full_name": "evil/x"}, set()))


class Limited(Tmp):
    def test_a_github_limit_makes_profile_and_votes_wait(self):
        up = load(T / "profile" / "profile" / "update.py", "profile_update2")
        votes = load(T / "arcade" / "arcade" / "votes.py", "arcade_votes2")
        for mod in (up, votes):
            for code, want in ((403, 75), (429, 75), (503, 75)):
                with mock.patch.dict("os.environ", {"PIVOTAL_REPO": "ada/ada"}), \
                        mock.patch("urllib.request.urlopen", side_effect=refused(code)), \
                        mock.patch.object(votes, "games", lambda: [("a", {"issue": 3})]):
                    self.assertEqual(mod.main(), want)


class Bluesky(Tmp):
    def test_a_post_that_timed_out_after_it_was_made_is_recorded_not_repeated(self):
        post = load(T / "social" / "scripts" / "post.py", "social_post2")
        drafts, sent, live = self.tmp / "d", self.tmp / "s", {}
        drafts.mkdir()
        (drafts / "2026-12-01.md").write_text("hello")

        def call(method, body, token=""):
            if method.endswith("createSession"):
                return {"did": "did:plc:x", "accessJwt": "j"}
            live[body["rkey"]] = body["record"]
            raise TimeoutError("the answer never came")

        def existing(did, rkey):
            return {"uri": f"at://{did}/{rkey}", "value": live[rkey]} if rkey in live else None
        with mock.patch.object(post, "call", call), mock.patch.object(post, "existing", existing):
            with self.assertRaises(TimeoutError):
                post.post_next(drafts, sent, "2026-12-10", "h", "p")
            self.assertEqual(post.post_next(drafts, sent, "2026-12-10", "h", "p"), "2026-12-01.md")
        self.assertEqual(len(live), 1)
        self.assertRegex(next(iter(live)), r"^[234567abcdefghij][234567abcdefghijklmnopqrstuvwxyz]{12}$")
        self.assertIn(next(iter(live)), (sent / "2026-12-01.json").read_text())

    def test_only_record_not_found_means_it_was_not_posted(self):
        post = load(T / "social" / "scripts" / "post.py", "social_post3")
        gone = urllib.error.HTTPError("u", 400, "no", {}, io.BytesIO(b'{"error":"RecordNotFound"}'))
        with mock.patch("urllib.request.urlopen", side_effect=gone):
            self.assertIsNone(post.existing("did:plc:x", "2222222222222"))
        with mock.patch("urllib.request.urlopen", side_effect=refused(502)):
            with self.assertRaises(OSError):
                post.existing("did:plc:x", "2222222222222")


class Brain(Tmp):
    def test_a_date_that_does_not_exist_is_shown_not_fatal(self):
        mod = load(T / "brain" / "scripts" / "checkin.py", "checkin2")
        (self.tmp / "areas").mkdir()
        (self.tmp / "areas" / "a.md").write_text('title: "A"\n- [ ] pay rent due 2026-02-30\n- [ ] call due 2026-12-30\n')
        due = mod.render(self.tmp, "2026-12-29", "").split("## 🔁")[0]
        self.assertIn("⚠️ no such date 2026-02-30: pay rent", due)
        self.assertIn("- 2026-12-30: call", due)


class Audit(Tmp):
    def test_a_poc_with_no_result_is_broken_never_absent(self):
        scan = load(AUDIT / "scripts" / "scan.py", "audit_scan2")
        got = scan.pocs({}, "local", {"S-a-1": "1" * 64})
        self.assertEqual([(p["id"], p["status"]) for p in got], [("S-a-1", "broken")])
        self.assertEqual(scan.outcomes("Compiler run failed"), {})

    def test_failing_tests_block_a_deploy(self):
        deploy = load(AUDIT / "scripts" / "deploy.py", "audit_deploy2")
        d = self.tmp / "audit"
        shutil.copytree(AUDIT, d, ignore=shutil.ignore_patterns("__pycache__", "_site", "out", "cache"))
        f = d / "audit" / "findings.json"
        data = json.loads(f.read_text())
        data["tests"], data["pocs"] = {"passed": 3, "failed": 1, "failing": ["x"]}, []
        f.write_text(json.dumps(data))
        self.assertTrue(any("1 test failed" in w for w in deploy.blockers(d)))


class Lab(Tmp):
    def test_the_scout_proposes_only_what_the_engine_accepts(self):
        scout = load(T / "lab" / "scripts" / "scout.py", "lab_scout2")
        settings = json.loads((T / "lab" / "models.json").read_text())["settings"]

        def shards(n, of):
            return [{"rfilename": f"m-Q8-{i:05d}-of-{of:05d}.gguf", "size": 10**9, "lfs": {"sha256": "a" * 64}}
                    for i in range(1, n + 1)]
        cases = {"twelve shards": shards(12, 12), "a missing shard": shards(2, 3),
                 "an odd path": [{"rfilename": "a/b/m Q8.gguf", "size": 10**9, "lfs": {"sha256": "a" * 64}}]}
        for name, files in cases.items():
            entry, why = scout.judge({**hf("unsloth/X-GGUF"), "siblings": files}, settings)
            self.assertIsNone(entry, name)
            self.assertIn("GGUF", why)
        entry, _ = scout.judge({**hf("unsloth/X-GGUF"), "siblings": shards(3, 3)}, settings)
        spec.gpu_entry("x", entry, "models.json")


class Arcade(Tmp):
    def test_an_escaped_name_is_read_as_the_name_it_spells(self):
        lib = load(T / "arcade" / "arcade" / "lib.py", "arcade_lib2")
        g = self.tmp / "game"
        g.mkdir()
        meta = json.loads((T / "arcade" / "games" / "starhop" / "game.json").read_text())
        (g / "game.json").write_text(json.dumps({**meta, "engine": "kit"}))
        for body in (r"\u0066etch('x')", r"\u{66}etch('x')", r"k['\x63onstructor']"):
            (g / "game.js").write_text("Arcade.run({});\n" + body)
            self.assertTrue(any("game.js:2" in p for p in lib.problems(g)), body)
        (g / "game.js").write_text("Arcade.run({});\nconst wall = '\\u2588';")
        self.assertEqual(lib.problems(g), [])

    def test_a_cover_may_quote_its_own_gradient(self):
        lib = load(T / "arcade" / "arcade" / "lib.py", "arcade_lib3")
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url({})"/></svg>'
        for ok in ("#g", "'#g'", " #g "):
            self.assertEqual(lib.cover_problems(svg.format(ok).encode()), [], ok)
        for bad in ("https://x.example/a", "'//x.example/a'", " x"):
            self.assertTrue(lib.cover_problems(svg.format(bad).encode()), bad)


class Picture(unittest.TestCase):
    """The charts template draws its own README picture from its readings on each run."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(T / "tracker", self.tmp / "t", ignore=shutil.ignore_patterns("__pycache__"))
        sys.path.insert(0, str(self.tmp / "t" / "track"))
        self.addCleanup(sys.path.remove, str(self.tmp / "t" / "track"))
        for name in ("lib", "picture"):
            sys.modules.pop(name, None)
            self.addCleanup(sys.modules.pop, name, None)
        import picture
        self.pic = picture

    def test_four_charts_with_the_newest_value_and_safe_text(self):
        import xml.etree.ElementTree as ET
        rows = [("2026-12-18T00:00:00Z", 1.0), ("2026-12-29T00:00:00Z", 3.5e11)]
        svg = self.pic.draw([{"title": f"<b>{i}</b> & co", "unit": "USD", "points": rows} for i in range(6)])
        ET.fromstring(svg)
        self.assertEqual(svg.count("<path class=\"line\""), 4)
        self.assertIn("350B", svg)
        self.assertNotIn("<b>", svg)

    def test_one_reading_or_a_flat_line_still_draws(self):
        import xml.etree.ElementTree as ET
        ET.fromstring(self.pic.draw([{"title": "A", "unit": "", "points": [("2026-12-18T00:00:00Z", 5.0)]},
                                     {"title": "B", "unit": "", "points": [("2026-12-18T00:00:00Z", 5.0),
                                                                           ("2026-12-19T00:00:00Z", 5.0)]},
                                     {"title": "C", "unit": "", "points": []}]))

    def test_a_panel_names_its_lowest_and_highest_value(self):
        days = [(f"2026-12-{18 + i}T00:00:00Z", v) for i, v in enumerate((159615.0, 160834.0))]
        svg = self.pic.panel({"title": "x", "unit": "stars", "points": days})
        self.assertIn("low 159,615 · high 160,834", svg)

    def test_the_shipped_picture_is_the_one_its_readings_draw_and_the_job_may_write_it(self):
        self.assertEqual((T / "tracker" / "data" / "charts.svg").read_text(), self.pic.current())
        self.assertIn('"data/*.svg"', (T / "tracker" / "pivotal.toml").read_text())
        self.assertIn("(data/charts.svg)", (T / "tracker" / "README.md").read_text())


if __name__ == "__main__":
    unittest.main()
