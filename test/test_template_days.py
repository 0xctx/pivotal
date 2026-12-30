"""The templates in ordinary use: a draft with an odd name, a list with a new section, a renamed contract, a busy provider."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from unittest import mock

from helpers import PINS
from test_templates import AUDIT, T, audit_copy, deployable, load

from pivotal import doctor, run, spec


def http(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "no", Message(), io.BytesIO(b"{}"))


def said(f, *a, **k):
    """(what f returned, what it printed)"""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        got = f(*a, **k)
    return got, out.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)


class Posts(Tmp):
    def setUp(self):
        super().setUp()
        self.check = load(T / "social/scripts/check_post.py", "check_post")
        with mock.patch.dict("sys.modules", {"check_post": self.check}):
            self.post = load(T / "social/scripts/post.py", "social_post_days")

    def draft(self, name, text="hello"):
        (self.d / name).write_bytes(text if isinstance(text, bytes) else text.encode())

    def send(self):
        with mock.patch.object(self.post, "call", lambda m, *a: {"did": "d", "accessJwt": "t", "uri": "at://x"}), \
                mock.patch.object(self.post, "existing", return_value=None):
            return said(self.post.post_next, self.d, self.d / "sent", "2026-12-29", "h", "p")[0]

    def test_a_draft_not_named_for_a_day_is_not_forgotten(self):
        self.draft("launch.md")
        self.draft("2026-12-28.md")
        self.assertEqual(self.send(), "2026-12-28.md")
        with self.assertRaisesRegex(SystemExit, "launch.md"):
            self.send()

    def test_a_draft_that_is_not_utf8_does_not_hold_up_the_next(self):
        self.draft("2026-12-27.md", b"caf\xe9")
        self.draft("2026-12-28.md")
        self.assertTrue(self.check.problems(self.d))
        self.assertEqual(self.send(), "2026-12-28.md")

    def test_a_draft_with_another_ending_is_named(self):
        post = load(T / "social/scripts/post.py", "post_ending")
        for name in ("2026-12-30", "2026-12-30.txt", ".gitkeep"):
            self.draft(name)
        todo, odd = post.due(self.d, self.d / "sent", "2026-12-31")
        self.assertEqual((todo, len(odd)), ([], 2))

    def test_the_agents_draft_is_judged_by_itself(self):
        noon = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
        self.draft("launch.md")
        self.draft("2026-12-01.md", "x" * 900)
        self.draft("2026-12-29.md")  # today's, merged yesterday
        bad, notes = self.check.verdict(self.d, noon)
        self.assertIn("2026-12-30.md", bad[0])  # the one it was asked for is not there
        self.assertEqual(len(notes), 2)
        self.assertEqual(self.check.verdict(self.d, noon.replace(hour=0))[0], [])  # drafted just before midnight
        self.draft("2026-12-31.md", "x" * 900)
        self.assertTrue(self.check.verdict(self.d, noon.replace(hour=0))[0])
        self.assertNotIn("12-31", self.check.verdict(self.d, noon)[0][0])  # someone's own, for later
        (self.d / "2026-12-31.md").unlink()
        self.draft("2026-12-30.md")
        self.assertEqual(self.check.verdict(self.d, noon)[0], [])
        self.draft("2026-12-30.md", "x" * 900)
        self.assertTrue(self.check.verdict(self.d, noon)[0])

    def test_a_link_ends_at_full_width_punctuation(self):
        for text in ("見て https://example.com/a。読んでね", "（https://example.com/a）"):
            self.assertEqual(self.post.facets(text)[0]["features"][0]["uri"], "https://example.com/a")

    def test_a_handle_may_carry_its_at_sign(self):
        with mock.patch.dict("os.environ", {"BLUESKY_HANDLE": " @me.bsky.social ", "BLUESKY_APP_PASSWORD": "p"}), \
                mock.patch.object(self.post, "post_next", return_value=None) as go:
            said(self.post.main)
        self.assertEqual(go.call_args[0][3], "me.bsky.social")


class Channel(Tmp):
    def test_a_limit_on_the_session_is_not_the_end_of_a_video(self):
        tr = load(T / "kb/kb/scripts/transcribe.py", "kb_transcribe_days")
        for err in ("ERROR: Video unavailable. This content isn't available, try again later. The current session has been "
                    "rate-limited by YouTube for up to an hour.", "ERROR: This content isn't available, try again later."):
            with mock.patch.object(tr.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", err)), \
                    self.assertRaises(tr.Blocked):
                tr.download(self.d, "abcdefghijk", self.d)
        gone = subprocess.CompletedProcess([], 1, "", "ERROR: Video unavailable. This video has been removed")
        with mock.patch.object(tr.subprocess, "run", return_value=gone), self.assertRaises(tr.Permanent):
            tr.download(self.d, "abcdefghijk", self.d)

    def test_a_long_video_keeps_its_good_quotes_and_its_ending(self):
        ex = load(T / "kb/kb/scripts/extract.py", "kb_extract_days")
        body = "\n".join(f"[{n // 3600:02}:{n // 60 % 60:02}:{n % 60:02}] this is spoken line number {n} of the whole talk"
                         for n in range(1600))
        rows = ex.transcript_text(body)
        self.assertTrue(rows)
        sent = []

        def ask(prompt):
            if "<notes" in prompt:
                sent.append(prompt)
                return {"summary": "all", "topics": ["a"]}
            if len(prompt) > 6000:
                raise ex.TooLarge("x")
            n = prompt.split("line number ")[1].split()[0]
            return {"summary": f"PART{n}. " + "s" * 1200, "topics": ["t"], "quotes": [
                {"text": "words nobody said here at all"}, {"text": f"this is spoken line number {n} of the whole talk"}]}
        with mock.patch.object(ex, "ask", ask):
            ans = ex.read("t", body)
        self.assertEqual(len(ans["quotes"]), ex.QUOTES)
        self.assertTrue(all("spoken line" in q["text"] for q in ans["quotes"]))
        parts = [int(x.split(".")[0]) for x in sent[0].split("PART")[1:]]
        self.assertGreater(len(parts), 8)
        self.assertGreater(max(parts), 1400)  # the last part's note is there too
        self.assertLess(len(sent[0]), 11_000)

    def feed(self, channels="", backfill="", answer=None):
        fe = load(T / "kb/kb/scripts/feed.py", "kb_feed_days")
        (self.d / "channels.txt").write_text(channels)
        (self.d / "backfill.txt").write_text(backfill)
        got = []
        with mock.patch.object(fe, "ROOT", self.d), mock.patch.object(fe, "out", lambda n, rows: got.extend(rows)), \
                mock.patch.object(fe, "raw_path", lambda i: self.d / "raw" / i), \
                mock.patch.object(fe.urllib.request, "urlopen", side_effect=answer or (lambda *a, **k: io.BytesIO(
                    b'<feed xmlns="http://www.w3.org/2005/Atom"/>'))):
            return *said(fe.main), [g["id"] for g in got]

    def test_a_line_that_is_no_video_or_channel_stops_the_feed_and_is_named(self):
        good, ch = "https://youtu.be/abcdefghijk?t=3", "UC" + "a" * 22
        for v in (good, "https://www.youtube.com/watch?v=abcdefghijk&list=PLxyzxyzxyz", "https://www.youtube.com/watch?list=PLx&v="
                  "abcdefghijk", "abcdefghijk", "https://www.youtube.com/live/abcdefghijk", "https://music.youtube.com/watch?v=abcdefghijk",
                  "youtube.com/watch/?v=abcdefghijk", "youtube.com/v/abcdefghijk", "https://www.youtube-nocookie.com/embed/abcdefghijk"):
            rc, _, ids = self.feed(backfill=v)
            self.assertEqual((rc, ids), (0, ["abcdefghijk"]), v)
        for bad in ("https://www.youtube.com/playlist?list=PLabcdefghijkl", "https://www.youtube.com/@somebody",
                    "youtube.com/c/x"):
            rc, text, ids = self.feed(backfill=f"{bad}\n{good}")
            self.assertEqual((rc, ids), (1, []), bad)
            self.assertIn("backfill.txt", text)
            rc, text, ids = self.feed(channels=f"{bad}\n{ch}", backfill=good)
            self.assertEqual((rc, ids), (1, []), bad)
            self.assertIn("channels.txt", text)

    def test_a_channel_that_does_not_answer_leaves_the_backfill(self):
        ch = "UC" + "a" * 22
        self.assertEqual(self.feed(ch, "abcdefghijk", http(500))[::2], (0, ["abcdefghijk"]))
        self.assertEqual(self.feed(ch, "", http(500))[0], 75)  # YouTube is down: later
        self.assertEqual(self.feed(ch, "", OSError("x"))[0], 75)
        self.assertEqual(self.feed(ch, "", http(404))[0], 1)  # a wrong id

    def test_the_notes_of_a_long_video_keep_their_topics(self):
        ex = load(T / "kb/kb/scripts/extract.py", "kb_extract_days2")
        sent = []
        with mock.patch.object(ex, "parts", return_value=[{"summary": "s" * 1300, "topics": ["tides"]}] * 8), \
                mock.patch.object(ex, "ask", lambda p: sent.append(p) or {"summary": "all"}):
            ex.read("t", "x")
        self.assertEqual(sent[0].count("tides"), 8)

    def test_without_the_credit_the_invitation_goes_too(self):
        bs = load(T / "kb/kb/scripts/build_site.py", "kb_site_days")
        for credit, there in (("true", True), ("false", False)):
            with mock.patch.object(bs, "OUT", self.d / "_site"), \
                    mock.patch.object(bs, "settings", lambda c=credit: {"credit": c}):
                said(bs.build)
            self.assertEqual("Make one for your channel" in (self.d / "_site" / "index.html").read_text(), there)


class Numbers(unittest.TestCase):
    def test_a_renamed_field_is_an_error_not_a_crash_to_zero(self):
        lib = load(T / "tracker/track/lib.py", "track_lib_days")
        s = {"count": "items", "where": {"free": "true"}}
        self.assertEqual(lib.reading(s, {"items": [{"free": True}, {"free": False}, {"free": "true"}, {}]}), 2.0)
        self.assertEqual(lib.reading({**s, "where": {"free": True}}, {"items": [{"free": True}]}), 1.0)
        self.assertEqual(lib.reading(s, {"items": [{"free": False}]}), 0.0)
        self.assertEqual(lib.reading(s, {"items": []}), 0.0)
        with self.assertRaisesRegex(lib.SourceError, "free"):
            lib.reading(s, {"items": [{"gratis": True}] * 300})


class Showcase(Tmp):
    def build(self, change):
        d = self.d / "awesome"
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(T / "awesome", d)
        (d / "README.md").write_text(change((d / "README.md").read_text()))
        (d / "data" / "showcase.json").write_text(json.dumps([{"repo": "a/b", "description": "x", "features": []}]))
        said(load(d / "awesome" / "build.py", "awesome_build_days").build)
        return (d / "_site" / "index.html").read_text()

    def test_the_cards_are_there_wherever_the_markers_stand(self):
        s, e = "<!-- made-with-pivotal:start -->", "<!-- made-with-pivotal:end -->"
        for change in (lambda t: t.replace(s, "Text right above.\n" + s), lambda t: t.replace(e, e + "\nText right below."),
                       lambda t: t.replace(s, "- a list\n" + s), lambda t: "# Mine\n\n> About.\n\n" + s + "\nx\n" + e + "\n"):
            page = self.build(change)
            self.assertNotIn("@@list@@", page)
            self.assertEqual(page.count('class="card"'), 1)

    def test_the_check_reads_every_entry(self):
        check = load(T / "awesome/awesome/check.py", "awesome_check_days")
        text = (T / "awesome/README.md").read_text()

        def add(line):
            return check.problems(text.replace("\n## License", f"\n## More\n\n{line}\n\n## License", 1))
        self.assertEqual(add("- [Foo](https://en.wikipedia.org/wiki/Foo_(bar)) - A page about foo."), [])
        self.assertEqual(add("- [Up](#license)"), [])
        self.assertTrue(add("- [x](https://example.com/it's) - The page would show it without a link."))
        self.assertTrue(add("- [x](https://example.com/skills) buy now [up](#recipes)"))
        self.assertTrue(add("- [x](ftp://example.com) - A file, see [up](#recipes)."))
        site = load(T / "awesome/awesome/build.py", "awesome_build_days2")
        self.assertIn('href="https://en.wikipedia.org/wiki/Foo_(bar)"', site.inline("[F](https://en.wikipedia.org/wiki/Foo_(bar))"))


class Wiki(Tmp):
    def test_a_page_may_have_an_accent_or_a_space_in_its_name(self):
        check = load(T / "brain/scripts/check_wiki.py", "wiki_check_days")
        for k in check.KINDS:
            (self.d / k).mkdir()
        page = "---\ntype: person\ntitle: José\n---\n\nSee [the site](https://x.org/a.md).\n"
        (self.d / "people" / "josé.md").write_text(page)
        (self.d / "people" / "ann lee.md").write_text(page)
        for a, b in (("people/josé.md", "<people/ann lee.md>"), ("people/jos%C3%A9.md", "people/ann%20lee.md#facts")):
            (self.d / "index.md").write_text(f"- [José]({a})\n- [Ann]({b})\n")
            self.assertEqual(check.problems(self.d), [], a)
        (self.d / "index.md").write_text("- [J](people/josé.md)\n- [A](people/ann%20lee.md)\n- [B](people/bö.md)\n")
        self.assertEqual(len(check.problems(self.d)), 1)

    def test_every_dated_loop_is_in_due_and_its_links_work(self):
        ck = load(T / "brain/scripts/checkin.py", "wiki_checkin_days")
        (self.d / "ideas").mkdir()
        (self.d / "ideas" / "a.md").write_text(
            "---\ntitle: A\n---\n## Open loops\n\n- [ ] book the venue by Friday for the 2027-03-01 launch\n- [ ] read "
            "[notes](2026-12-01-trip.md)\n- [ ] pay the invoice by 2026-12-30\n- [ ] send the 2026-12-28 notes, due "
            "2027-03-01\n- [ ] file taxes at the end of the month\n- [ ] ask [Ada](../people/ada.md) and [me](b.md), see "
            "[x](https://x.org/a.md)\n- [ ] answer the letter from 2026-12-01\n")
        (self.d / "log.md").write_text("- 2026-12-29 10:00: filed [Ada](people/ada.md) (#3)\n")
        page = ck.render(self.d, "2026-12-29", "")
        due = page.split("## 📅 Due")[1].split("## 🔁")[0]
        self.assertIn("2026-12-30: pay the invoice", due)
        self.assertIn("file taxes", due)
        self.assertIn("needs a date (due YYYY-MM-DD): book the venue", due)
        for text in ("Pay rent on Friday 2027-01-01", "Call Bob due Friday 2027-01-01", "Dentist this Friday, 2027-01-01",
                     "Trip next month (2027-01-01)"):
            (self.d / "ideas" / "a.md").write_text(f"---\ntitle: A\n---\n## Open loops\n\n- [ ] {text}\n")
            self.assertIn(f"- 2027-01-01: {text}", ck.render(self.d, "2026-12-29", "").split("## 🔁")[0])
        self.assertNotIn("notes", due)
        self.assertNotIn("letter", due)
        for link in ("](wiki/people/ada.md) and", "](wiki/ideas/b.md)", "](https://x.org/a.md)",
                     "filed [Ada](wiki/people/ada.md)"):
            self.assertIn(link, page)


    def test_a_page_ends_with_a_newline_so_the_next_capture_only_adds(self):
        check = load(T / "brain/scripts/check_wiki.py", "wiki_check_days2")
        (self.d / "index.md").write_text("# Index\n")
        (self.d / "log.md").write_text("# Log\n\n- 2026-12-29 10:00: filed (#1)")
        self.assertIn("log.md", " ".join(check.problems(self.d)))
        (self.d / "log.md").write_text("# Log\n\n- 2026-12-29 10:00: filed (#1)\n")
        self.assertEqual(check.problems(self.d), [])


class Audits(unittest.TestCase):
    def setUp(self):
        self.pinned = load(AUDIT / "scripts" / "pinned.py", "pinned")
        self.scan = load(AUDIT / "scripts" / "scan.py", "audit_scan_days")
        self.check = load(AUDIT / "scripts" / "check_audit.py", "check_audit")
        self.deploy = load(AUDIT / "scripts" / "deploy.py", "audit_deploy_days")

    def test_code_outside_the_three_folders_is_part_of_the_audit(self):
        d = deployable()
        self.assertEqual(self.deploy.blockers(d), [])
        (d / "shared").mkdir()
        (d / "shared" / "Math.sol").write_text("library M {}\n")
        self.assertIn("changed since the last scan", " ".join(self.deploy.blockers(d)))
        d = deployable()
        pins = d / "scripts" / "pinned.py"
        pins.write_text(pins.read_text().replace("v0.8.39", "v0.8.20"))  # the README's way to another compiler
        self.assertIn("changed since the last scan", " ".join(self.deploy.blockers(d)))
        self.assertEqual(load(pins, "audit_pins_changed").TOOLS["solc"], "0.8.20")
        sp = spec.load(AUDIT / "pivotal.toml", PINS)
        for path in ("scripts/pinned.py", "shared/Math.sol", "Top.sol", "lib/x/remappings.txt", "test/data.json"):
            self.assertTrue(any(spec.match(g, path) for g in sp["jobs"]["scan"]["changes"]), path)

    def test_a_rewritten_poc_has_to_prove_the_flaw_again(self):
        res = {"test/poc/M-x.t.sol:A.test()": "pass"}
        for sha, status in (("1" * 64, "fixed"), ("2" * 64, "unproven")):
            before = [{"id": "M-x", "status": "exploitable", "proved": True, "sha256": "1" * 64}]
            got, = self.scan.pocs(res, "fork", {"M-x": sha}, before)
            self.assertEqual((got["status"], got["sha256"]), (status, sha))
        shipped = json.loads((AUDIT / "audit" / "findings.json").read_text())["pocs"]
        import hashlib
        for p in shipped:
            self.assertEqual(p["sha256"], hashlib.sha256((AUDIT / p["file"]).read_bytes()).hexdigest())

    def test_a_skipped_test_is_no_failure_and_no_proof(self):
        doc = json.dumps({"test/A.t.sol:A": {"test_results": {"a()": {"status": "Skipped"}, "b()": {"status": "Success"}}}})
        self.assertEqual(self.scan.outcomes(doc), {"test/A.t.sol:A.a()": "skipped", "test/A.t.sol:A.b()": "pass"})
        self.assertEqual(self.scan.tally(self.scan.outcomes(doc)), {"passed": 1, "failed": 0, "failing": []})
        got, = self.scan.pocs({"test/poc/M-x.t.sol:A.test()": "skipped"}, "fork", {"M-x": "1" * 64}, ())
        self.assertEqual(got["status"], "broken")

    def test_a_note_without_a_verdict_stops_the_deploy(self):
        d = deployable()
        note = next((d / "audit" / "notes").glob("*.md"))
        note.write_text(note.read_text().replace("verdict: real", "verdict: Real!"))
        self.assertIn("verdict", " ".join(self.deploy.blockers(d)))

    def test_a_note_on_a_contract_that_is_gone_is_history(self):
        d = audit_copy()
        note = ("---\nid: M-old-one\nverdict: real\nseverity: low\nfile: contracts/Old.sol\nlines: 1-2\n"
                "poc: test/poc/M-old-one.t.sol\n---\nAnyone could take the funds of this one.\n")
        (d / "audit" / "notes" / "M-old-one.md").write_text(note)
        (d / "test" / "poc" / "M-old-one.t.sol").write_text(
            'import "../../contracts/Old.sol";\ncontract P { function test_a() public { require(false, "exploited: x"); } }\n')
        got, text = said(self.check.problems, d)
        self.assertEqual(got, [])
        self.assertIn("contracts/Old.sol", text)

    def test_a_poc_that_does_not_compile_is_broken_and_stops_nothing_else(self):
        d = audit_copy()
        poc = d / "test" / "poc"
        (poc / "M-bad-one.t.sol").write_text("nonsense")
        names = sorted(p.name for p in poc.iterdir())

        def forge(*args):
            bad = args[0] == "build" and (poc / "M-bad-one.t.sol").exists()
            text = "Error: Compiler run failed:\nError (7576): No such name.\n --> test/poc/M-bad-one.t.sol:1:1:\n  |\n  | ^^^^\n"
            text = text if bad else ""
            return subprocess.CompletedProcess(args, int(bad), text, "")
        with contextlib.chdir(d), mock.patch.object(self.scan, "forge", forge):
            (ok, aside), text = said(self.scan.build)
            self.assertTrue(ok)
            self.assertEqual([p.name for p in aside], ["M-bad-one.t.sol"])
            self.assertIn("Error (7576)", text)
            self.assertEqual(sorted(p.name for p in poc.iterdir()), [n for n in names if n != "M-bad-one.t.sol"])
            self.scan.back(aside)
        self.assertEqual(sorted(p.name for p in poc.iterdir()), names)

        text = "Error: Compiler run failed:\nError (2314): Expected ';'\n --> contracts/Vault.sol:9:1:\n  |\n  | ^^^^\n"
        broken = subprocess.CompletedProcess([], 1, text, "")
        with contextlib.chdir(d), mock.patch.object(self.scan, "forge", lambda *a: broken):
            (ok, _), text = said(self.scan.build)
        self.assertFalse(ok)
        self.assertEqual(text.strip().splitlines()[-1], "Error (2314): Expected ';' --> contracts/Vault.sol:9:1:")
        self.assertEqual(sorted(p.name for p in poc.iterdir()), names)

    def test_a_flaw_that_is_not_real_has_a_way_out(self):
        d = deployable()
        doc = json.loads((d / "audit" / "findings.json").read_text())
        doc["pocs"] = [{"id": "M-not-real", "status": "unproven"}]  # the shipped note has lost its PoC too
        (d / "audit" / "findings.json").write_text(json.dumps(doc))
        self.assertIn("verdict: false-positive", " ".join(self.deploy.blockers(d)))
        (d / "audit" / "notes" / "M-no-poc.md").write_text("---\nid: M-no-poc\nverdict: real\n---\nx\n")
        self.assertEqual(" ".join(self.deploy.blockers(d)).count("verdict: false-positive"), 3)

    def test_a_fork_that_stops_answering_breaks_no_proof(self):
        def told(status, reason):
            result = {"test_x()": {"status": status, "reason": reason}}
            return json.dumps({"test/poc/M-x.t.sol:P": {"test_results": result}})
        slither = Path("/tmp/slither.json")
        for local, status in ((told("Failure", "exploited: x"), "exploitable"), (told("Failure", "bad index"), "broken")):
            d = audit_copy()
            fork = told("Failure", "Max retries exceeded HTTP error 429")

            def forge(*a, local=local, fork=fork):
                return subprocess.CompletedProcess(a, 0, "" if a[0] == "build" else "{}" if "--no-match-path" in a else
                                                   fork if "--fork-url" in a else local, "")
            with contextlib.chdir(d), mock.patch.object(self.scan, "forge", forge), mock.patch.object(self.scan, "ready"), \
                    mock.patch.object(self.scan, "fork_block", return_value=5), \
                    mock.patch.dict("os.environ", {"FOUNDRY_OFFLINE": "true"}), \
                    mock.patch.object(self.scan.subprocess, "run", lambda *a, **k: slither.write_text('{"success": true}')):
                self.assertEqual(said(self.scan.main)[0], 0)
            slither.unlink()
            got = {p["id"]: p["status"] for p in json.loads((d / "audit" / "findings.json").read_text())["pocs"]}
            self.assertEqual(got["M-x"], status)

    def test_the_fix_job_is_judged_by_what_it_may_change(self):
        d = audit_copy()
        (d / "audit" / "notes" / "S-reentrancy-eth-f8d39f47.md").unlink()  # a proof without a note is not its to mend
        self.assertTrue(self.check.problems(d))
        self.assertEqual(self.check.fix_problems(d), [])
        (d / "contracts" / "Vault.sol").rename(d / "contracts" / "Bank.sol")
        self.assertIn("contracts/Vault.sol", " ".join(self.check.fix_problems(d)))
        self.assertIn("check_audit.py fix", spec.load(AUDIT / "pivotal.toml", PINS)["jobs"]["fix"]["verify"])

    def test_verified_means_sourcify_says_so(self):
        for answer, told in (({"match": "exact_match"}, True), ({"match": None}, False), (["x"], False)):
            with mock.patch.object(self.deploy.urllib.request, "urlopen", side_effect=lambda *a, x=answer, **k: io.BytesIO(
                    json.dumps(x).encode())), mock.patch.object(self.deploy.time, "sleep"):
                self.assertIs(self.deploy.matched("0x" + "a" * 40), told)
        with mock.patch.object(self.deploy.urllib.request, "urlopen", side_effect=OSError), \
                mock.patch.object(self.deploy.time, "sleep"):
            self.assertIs(self.deploy.matched("0x" + "a" * 40), False)

    def test_a_test_chain_never_reaches_sourcify(self):
        d, ran = deployable(), []

        def run_(argv, **k):
            ran.append(argv[1])
            told = {"deployedTo": "0x" + "a" * 40, "transactionHash": "0x" + "b" * 64}
            return subprocess.CompletedProcess(argv, 0, json.dumps(told), "")
        env = {self.deploy.KEY_NAME: "1" * 64, "AUDIT_RPC": "http://127.0.0.1:1"}
        rpc = {"eth_chainId": hex(self.pinned.CHAIN["id"])}
        with contextlib.chdir(d), mock.patch.dict("os.environ", env), \
                mock.patch.object(self.deploy, "rpc_at", lambda url: lambda m, p=None: rpc.get(m)), \
                mock.patch.object(self.deploy, "ready"), mock.patch.object(self.deploy.subprocess, "run", run_):
            self.assertEqual(said(self.deploy.main)[0], 0)
        self.assertEqual(ran, ["build", "create"])

    def test_an_answer_cut_short_loses_no_address(self):
        d = deployable()
        good = {"deployedTo": "0x" + "a" * 40, "transactionHash": "0x" + "b" * 64}
        ran = subprocess.CompletedProcess([], 0, json.dumps(good), "")
        for odd in (IncompleteRead(b"x"), TypeError("x")):
            def rpc(method, params=None, odd=odd):
                if method == "eth_chainId":
                    return hex(self.pinned.CHAIN["id"])
                raise odd
            with contextlib.chdir(d), mock.patch.dict("os.environ", {self.deploy.KEY_NAME: "1" * 64}), \
                    mock.patch.object(self.deploy, "rpc_at", lambda url, r=rpc: r), mock.patch.object(self.deploy, "ready"), \
                    mock.patch.object(self.deploy, "matched", return_value=False), \
                    mock.patch.object(self.deploy.subprocess, "run", return_value=ran):
                rc, text = said(self.deploy.main)
            self.assertEqual(rc, 0)
            self.assertIn("0x" + "a" * 40, text)
        with mock.patch.object(self.scan, "rpc", side_effect=IncompleteRead(b"x")):
            self.assertIsNone(said(self.scan.fork_block)[0])


class Busy(Tmp):
    def test_the_scout_waits_when_hugging_face_is_busy(self):
        sc = load(T / "lab/scripts/scout.py", "lab_scout_days")
        (self.d / "models.json").write_text((T / "lab/models.json").read_text())
        before = (self.d / "models.json").read_text()

        def one(url):
            if "sort=trending" in url:
                return [{"id": "new/model-GGUF"}]
            if "author=" in url:
                return []
            raise http(429)
        for get in (mock.Mock(side_effect=http(429)), mock.Mock(side_effect=http(503)), mock.Mock(side_effect=OSError("x")), one):
            with contextlib.chdir(self.d), mock.patch.object(sc, "get", get):
                self.assertEqual(said(sc.main)[0], 75)
            self.assertEqual((self.d / "models.json").read_text(), before)

    def test_one_odd_answer_does_not_cost_the_scout_its_run(self):
        sc = load(T / "lab/scripts/scout.py", "lab_scout_days2")
        (self.d / "models.json").write_text((T / "lab/models.json").read_text())

        def one(url, odd):
            if "sort=trending" in url:
                return [{"id": f"new/model{n}-GGUF"} for n in range(5)]
            if "author=" in url:
                raise IncompleteRead(b"")
            if "model0" in url:
                raise odd
            return {}
        for odd in (IncompleteRead(b""), OSError("timed out"), ValueError("not JSON")):
            with contextlib.chdir(self.d), mock.patch.object(sc, "get", lambda u, o=odd: one(u, o)):
                self.assertEqual(said(sc.main)[0], 0)
            self.assertIn("model0", (self.d / "scout" / "last.md").read_text())
        for odd in (IncompleteRead(b""), ValueError("not JSON")):
            with contextlib.chdir(self.d), mock.patch.object(sc, "get", side_effect=odd):
                self.assertEqual(said(sc.main)[0], 75)

    def test_a_download_cut_half_way_waits(self):
        build = load(T / "arcade/arcade/build.py", "arcade_build_days")
        with mock.patch.object(build, "OUT", self.d / "_site"):
            self.assertEqual(said(build.build, mock.Mock(side_effect=IncompleteRead(b"")))[0], 75)

    def test_the_notebook_stops_the_model_it_served_before(self):
        cells = json.loads((T / "lab/kaggle/try.ipynb").read_text())["cells"]
        serve = next("".join(c["source"]) for c in cells if "subprocess.Popen" in "".join(c["source"]))
        self.assertLess(serve.index("proc.terminate()"), serve.index("proc = subprocess.Popen"))

    def test_the_scout_proposes_only_names_the_catalog_takes(self):
        sc = load(T / "lab/scripts/scout.py", "lab_scout_names")
        doc = json.loads((T / "lab/models.json").read_text())
        self.assertIn("name", sc.judge({"id": "bob/_Foo_"}, doc["settings"])[1])
        entry = {"tier": "community", "labels": [], "hosts": {}, "repo": "x"}
        with mock.patch.object(sc, "judge", lambda info, s: (dict(entry), "")):
            before = len(doc["models"])
            doc, added, skipped = sc.scout(doc, ["bob/Foo-GGUF", "bob/foo_gguf", "bob/Foo"], lambda r: {})
        self.assertEqual((len(added), len(doc["models"]) - before, len(skipped)), (2, 2, 1))

    def test_an_error_in_the_stream_is_no_answer(self):
        b = load(T / "lab/scripts/bench.py", "lab_bench_days")
        role = b'data: {"model":"m","choices":[{"delta":{"role":"assistant"}}]}'
        self.assertIsNone(b.gather([role, b'data: {"error":{"message":"out of memory"}}']))
        self.assertIsNone(b.gather([role]))
        text = b'data: {"model":"m","choices":[{"delta":{"content":"hi"}}]}'
        self.assertIsNone(b.gather([role, text, b'data: {"error":{"message":"out of memory"}}']))
        self.assertTrue(b.gather([role, text]))


class Pages(Tmp):
    def test_a_weaker_page_policy_is_refused(self):
        ck = load(T / "piv/scripts/check_site.py", "piv_site_days")
        page = (T / "piv/site/index.html").read_text()
        rule = page.split('Content-Security-Policy" content="')[1].split('"')[0]
        tag = f'<meta http-equiv="Content-Security-Policy" content="{rule}">'
        self.assertIn(tag, page)
        for bad in (page.replace(rule, rule + "; script-src-elem * 'unsafe-inline'"), page.replace(tag, f"<!-- {tag} -->"),
                    page.replace(rule, "script-src *; " + rule), page.replace(tag, f"<!-- {tag}"),
                    page.replace(tag, "").replace("<main", f"<head>{tag}</head><main", 1),
                    page.replace("<head>", "Hello<head>"), page.replace("<head>", "<head></head><head>"),
                    page.replace(tag, "").replace("<main", f"{tag}<main", 1), page.replace(tag, "<p>x</p>" + tag),
                    page.replace(tag, '<script src="https://evil.example/x.js"></script>' + tag)):
            (self.d / "index.html").write_text(bad)
            self.assertTrue(ck.problems(self.d))
        (self.d / "index.html").write_text(page)
        self.assertEqual(ck.problems(self.d), [])

    def test_what_a_check_builds_is_never_part_of_the_change(self):
        for name in ("arcade", "awesome", "kb", "lab", "piv", "starter", "tracker"):
            self.assertIn("_site/", (T / name / ".gitignore").read_text().splitlines(), name)
        self.assertIn("out/", (T / "piv" / ".gitignore").read_text().splitlines())

    @unittest.skipUnless(shutil.which("pandoc"), "needs pandoc")
    def test_a_badge_with_a_relative_address_is_whole(self):
        page = subprocess.run(["pandoc", "-f", "markdown", "--lua-filter", str(T / "starter/site/links.lua")], text=True,
                              input="![ci](../../actions/workflows/ci.yml/badge.svg)", capture_output=True, check=True,
                              env={"PATH": "/usr/bin:/bin:/usr/local/bin", "PIVOTAL_REPO": "o/r"}).stdout
        self.assertIn('src="https://github.com/o/r/actions/workflows/ci.yml/badge.svg"', page)

    def test_the_profiles_last_line_can_be_deleted_as_its_readme_says(self):
        src = (T / "profile/profile/update.py").read_text().splitlines()
        self.assertEqual(sum("<sub>⚡" in x for x in src), 1)
        compile("\n".join(x for x in src if "<sub>⚡" not in x), "update.py", "exec")

    def test_a_profile_text_never_becomes_a_picture(self):
        up = load(T / "profile/profile/update.py", "profile_days")
        self.assertNotIn("(![", up.md("https://(![x](//evil.example/i.png)"))
        self.assertEqual(up.md("see https://x.org/a_b"), "see https://x.org/a_b")

    def test_a_wrapped_bullet_is_one_bullet(self):
        ck = load(T / "piv/scripts/check_prd.py", "piv_prd_days")
        text = "## Who\n\nx\n\n## The one problem\n\nx\n\n## Later\n\n- one idea that\n  goes on\n- two\n"
        self.assertEqual(ck.problems(text), [])
        self.assertTrue(ck.problems(text.replace("- one idea that\n  goes", "one idea that\n  goes")))
        self.assertTrue(ck.problems(text + "loose text\n"))

    def test_a_twist_ends_in_one_full_stop(self):
        text = (T / "arcade/arcade/build.py").read_text()
        self.assertIn('Twist: {E(meta["twist"].rstrip("."))}.', text)


class Username(unittest.TestCase):
    def test_a_placeholder_for_the_kaggle_username_is_named(self):
        for name in ("kb", "brain"):
            sp = spec.load(T / name / "pivotal.toml", PINS)
            self.assertIn("Kaggle username", "\n".join(doctor.setup(sp, {}, {}, "o/r")))
            sp["store"]["kaggle"] = "me/kb-store"
            self.assertNotIn("Kaggle username", "\n".join(doctor.setup(sp, {}, {}, "o/r")))
        sp = spec.load(T / "kb" / "pivotal.toml", PINS)
        with tempfile.TemporaryDirectory() as td:
            m = run.run({"id": "feed-1", "job": "feed"}, sp, PINS, T / "kb", Path(td) / "out", Path(td) / "tmp",
                        {"KAGGLE_API_TOKEN": "x" * 20}, "", "https://x", "o/r")
        self.assertEqual(m["status"], "needs-setup")
        self.assertIn("your-kaggle-username", m["reason"])

    def test_a_name_in_capitals_is_explained(self):
        with self.assertRaisesRegex(spec.SpecError, "small letters"):
            spec.check({"store": {"kaggle": "MyName/kb-store"}, "jobs": {"a": {"run": "true"}}}, PINS)


class Readmes(unittest.TestCase):
    def test_each_says_what_its_first_visitor_needs(self):
        for name, words in {"piv": ("`writes`", "daily"), "arcade": ("daily", "http.server"), "kb": ("skips Shorts",),
                            "awesome": ("/pivotal suggest",),
                            "audit": ("^0.8",), "profile": ("someone else's profile",),
                             "lab": ("`https://`",), "social": ("named for its day",)}.items():
            text = " ".join((T / name / "README.md").read_text().split())
            for w in words:
                self.assertIn(w, text, name)


if __name__ == "__main__":
    unittest.main()
