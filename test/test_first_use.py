"""What a newcomer meets first: a source that blocks, a key with small limits, a draft too long, a demo deleted."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import timedelta
from pathlib import Path
from unittest import mock

from helpers import PINS, ROOT
from test_templates import AUDIT, PIV, T, deployable, load, piv_copy
from test_truth import Runs

from pivotal import apply, plan, spec, state

sys.path.insert(0, str(T / "kb" / "kb" / "scripts"))

import check as kbcheck  # noqa: E402
import extract  # noqa: E402
import feed  # noqa: E402
import kblib  # noqa: E402


def quiet():
    return contextlib.redirect_stdout(io.StringIO())


def whole(name: str) -> Path:
    d = Path(tempfile.mkdtemp()) / name
    shutil.copytree(T / name, d, ignore=shutil.ignore_patterns("__pycache__", "_site"))
    return d


class NothingFinished(Runs):
    """A queue job whose every item has to wait did no work: the inbox says so, and why."""
    LEG = {"id": "take-1", "job": "take", "items": ["x1"]}

    def at(self, day, **items):
        when = state.parse("2026-12-01T00:00:00Z") + timedelta(days=day)
        with mock.patch.object(state, "now", lambda: when):
            return self.go(self.LEG, items=items or {"wait": ["x1"]}, reason="" if items else "the site refused this server")[1]

    def body(self, st):
        return apply.inbox(self.sp, st["jobs"], {}, [], "o/r", "u", st["queues"])

    def test_the_inbox_says_it_waits_and_why(self):
        st = self.at(0)
        self.assertEqual(st["jobs"]["take"]["last_status"], "deferred")
        self.assertIn("the site refused this server", self.body(st))
        self.assertNotIn("`take`: ok", self.body(st))
        self.assertEqual(st["queues"]["q"]["x1"]["a"], 0)

    def test_a_week_with_nothing_finished_counts_as_failing(self):
        for day in (0, 3, 6):
            self.assertEqual(self.at(day)["jobs"]["take"]["last_status"], "deferred")
        st = self.at(8)
        self.assertEqual(st["jobs"]["take"]["last_status"], "failed")
        self.assertIn("the site refused this server", self.body(st).split("### 👀")[0])
        self.assertEqual(self.at(9)["jobs"]["take"]["last_status"], "failed")

    def test_one_finished_item_ends_the_wait(self):
        self.at(0)
        st = self.at(1, ok=["x1"])
        self.assertEqual((st["jobs"]["take"]["last_status"], st["jobs"]["take"]["defer_since"]), ("ok", None))


class Youtube(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)

    def test_deleting_the_demo_rebuilds_the_site(self):
        sp = spec.load(T / "kb" / "pivotal.toml", PINS)
        legs = plan.push_legs(sp["jobs"], {"commits": [{"removed": ["kb/sources/DEMO0000001.md"]}],
                                             "ref": "refs/heads/main", "repository": {"default_branch": "main"}})
        self.assertIn("site", [x["job"] for x in legs])

    def kb(self):
        shutil.copytree(T / "kb" / "kb", self.d / "kb")
        return mock.patch.object(kbcheck, "ROOT", self.d / "kb"), mock.patch.object(kblib, "ROOT", self.d / "kb")

    def test_a_made_up_quote_on_a_concept_page_is_refused(self):
        a, b = self.kb()
        head = '---\ntype: "concept"\ntitle: "Cures"\ndescription: "x"\n---\n\n# Cures\n\n'
        real = "Pivotal looks for new videos on a schedule and transcribes them with Whisper."
        with a, b:
            self.assertEqual(kbcheck.problems(), [])
            page = self.d / "kb" / "concepts" / "cures.md"
            page.write_text(f'{head}As the demo says, "{real}"\n')
            self.assertEqual(kbcheck.problems(), [])
            for line in ('- [00:00:07](https://x/watch?v=1&t=7s) "Pivotal cures every known disease by itself.": wow',
                         "It says “Pivotal cures every known disease by itself.”"):
                page.write_text(f"{head}{line}\n")
                self.assertIn("cures every known", " ".join(kbcheck.problems()))
            page.write_text(f'{head}The "pipeline" part.\n')  # a word in quotes quotes no one
            self.assertEqual(kbcheck.problems(), [])

    def test_pages_named_in_any_script_keep_their_own_address(self):
        a, _ = self.kb()
        folder = self.d / "kb" / "concepts"
        for name, title in (("機械学習", "ML"), ("量子計算", "QC"), ("node.js", "Node")):
            (folder / f"{name}.md").write_text(f'---\ntype: "concept"\ntitle: "{title}"\n---\n\nSee [node](node.js.md) and '
                                               "[ml](機械学習.md) and [gone](量子.md).\n")
        with a:
            self.assertEqual(sum("broken link to 量子.md" in p for p in kbcheck.problems()), 3)
        site = load(T / "kb" / "kb" / "scripts" / "build_site.py", "kb_site_first")
        with mock.patch.object(site, "ROOT", self.d / "kb"), mock.patch.object(site, "OUT", self.d / "_site"), quiet():
            site.build()
        out = self.d / "_site" / "concepts"
        self.assertEqual({p.name for p in out.iterdir()},
                         {"機械学習.html", "量子計算.html", "node.js.html", "verbatim-quotes.html"})
        page = (out / "node.js.html").read_text()
        for name in ("node.js.html", "機械学習.html"):
            self.assertIn(f'href="{urllib.parse.quote(name)}"', page)
        rows = json.loads((self.d / "_site" / "search.json").read_text())
        self.assertTrue(any("pipeline" in r["x"].lower() for r in rows if "DEMO" in r["u"]))
        self.assertFalse(any("watch?v" in r["x"] for r in rows))

    def test_a_quote_with_quotation_marks_in_it_passes_the_check(self):
        a, b = self.kb()
        line = 'he said "wow": yes we did it today and it worked'
        raw = self.d / "kb" / "raw" / "abcdefghijk.md"
        raw.write_text(f"---\nid: x\n---\n[00:00:01] {line}\n")
        page = extract.page({"id": "abcdefghijk", "url": "https://y/watch?v=abcdefghijk"},
                            {"quotes": [{"text": line, "why": "x"}]}, [(1, line)])
        (self.d / "kb" / "sources" / "abcdefghijk.md").write_text(page)
        with a, b:
            self.assertEqual(kbcheck.problems(), [])

    def test_a_channel_link_works_and_a_wrong_line_is_an_error(self):
        (self.d / "raw").mkdir()
        uc = "UC" + "a" * 22
        seen = []

        def fetch(url, timeout=0):
            seen.append(url)
            return io.BytesIO(b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
        with mock.patch.object(feed, "ROOT", self.d), mock.patch.object(feed.urllib.request, "urlopen", fetch), \
                mock.patch.dict(os.environ, {"PIVOTAL_OUT": str(self.d)}), quiet() as said:
            (self.d / "channels.txt").write_text(f"https://www.youtube.com/channel/{uc}\n")
            self.assertEqual(feed.main(), 0)
            self.assertIn(uc, seen[0])
            (self.d / "channels.txt").write_text("@someone\n")
            self.assertEqual(feed.main(), 1)
        self.assertIn("@someone", said.getvalue().splitlines()[-1])

    def test_a_long_video_is_read_in_parts_when_the_model_takes_small_requests(self):
        rows = [f"[{kblib.hms(i * 10)}] sentence number {i} says one more thing about the subject" for i in range(300)]
        sizes, waits, merged = [], [], []

        def post(url, body, *a, **k):
            text = body["messages"][0]["content"]
            sizes.append(len(text))
            if len(text) > 9000:
                return 413, {}
            if len(sizes) % 4 == 0:
                return 429, {}
            if "<notes" in text:
                merged.append(text)
                ans = {"summary": "the whole video", "topics": ["all"]}
            else:
                line = text.split("<transcript")[1].splitlines()[1][11:]
                ans = {"summary": f"part with {line}", "topics": ["part"], "quotes": [{"text": line, "why": "x"}]}
            return 200, {"choices": [{"message": {"content": json.dumps(ans)}}]}
        with mock.patch.object(extract, "post_json", post), mock.patch.object(extract.time, "sleep", waits.append), \
                mock.patch.dict(os.environ, {"PIVOTAL_GATE": "http://g", "PIVOTAL_MODEL": "m"}):
            ans = extract.read("A talk", "\n".join(rows))
        self.assertEqual((ans["summary"], len(merged)), ("the whole video", 1))
        page = extract.page({"id": "x", "url": "https://y/watch?v=x"}, ans, kblib.transcript_text("\n".join(rows)))
        stamps = [ln[3:11] for ln in page.splitlines() if ln.startswith("- [0")]
        self.assertGreaterEqual(len(stamps), 4)
        self.assertGreater(stamps[-1], "00:30:00")  # quotes come from the whole video, not its start
        self.assertTrue(waits)

    def test_a_limit_that_does_not_lift_makes_the_video_wait(self):
        with mock.patch.object(extract, "post_json", lambda *a, **k: (429, {})), \
                mock.patch.object(extract.time, "sleep", lambda s: None), \
                mock.patch.dict(os.environ, {"PIVOTAL_GATE": "http://g", "PIVOTAL_MODEL": "m"}):
            with self.assertRaises(extract.LimitError):
                extract.read("t", "[00:00:00] a b c d")


class Bluesky(unittest.TestCase):
    def setUp(self):
        self.post = load(T / "social" / "scripts" / "post.py", "social_post_first")
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)

    def test_a_draft_that_is_too_long_does_not_hold_up_the_next(self):
        (self.d / "2026-12-28.md").write_text("x" * 320)
        (self.d / "2026-12-29.md").write_text("a good one")
        made = []

        def call(method, body, token=""):
            made.append(body)
            return {"did": "did:x", "accessJwt": "j", "uri": "at://1"}
        with mock.patch.object(self.post, "call", call), mock.patch.object(self.post, "existing", lambda *a: None), quiet():
            self.assertEqual(self.post.post_next(self.d, self.d / "sent", "2026-12-29", "h", "p"), "2026-12-29.md")
            with self.assertRaises(SystemExit) as stop:  # nothing else is due: now the bad draft is the news
                self.post.post_next(self.d, self.d / "sent", "2026-12-29", "h", "p")
        self.assertIn("2026-12-28.md has 320 characters", str(stop.exception))
        self.assertEqual(len(made), 2)

    def test_blueskys_own_words_reach_the_log(self):
        no = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(
            b'{"error":"AuthenticationRequired","message":"Invalid identifier or password"}'))
        with mock.patch("urllib.request.urlopen", side_effect=no), self.assertRaises(SystemExit) as stop:
            self.post.call("com.atproto.server.createSession", {})
        self.assertIn("Invalid identifier or password", str(stop.exception))

    def test_links_are_marked_by_their_bytes(self):
        text = "Größe ✓ https://example.com/post, then (http://b.org/x_(y)) and https://c.io."
        raw = text.encode()
        got = {f["features"][0]["uri"]: raw[f["index"]["byteStart"]:f["index"]["byteEnd"]].decode()
               for f in self.post.facets(text)}
        self.assertEqual(got, {u: u for u in ("https://example.com/post", "http://b.org/x_(y)", "https://c.io")})
        self.assertEqual(self.post.facets("no links"), [])


class IssueToPr(unittest.TestCase):
    def test_the_guestbooks_table_is_open_to_the_pages_key(self):
        sql = (PIV / "db" / "migrations" / "0001_guestbook.sql").read_text()
        self.assertRegex(sql, r"grant select, insert on guestbook to anon")
        self.assertIn("grant", (PIV / "AGENTS.md").read_text())

    def test_a_function_with_a_body_is_a_migration_and_a_hidden_command_is_not(self):
        fine = ("create function touch() returns trigger language plpgsql as $$\nbegin\n  new.at = now();\n  return new;\n"
                "end;\n$$;",
                "do $body$\nbegin\n  perform 1;\nend\n$body$;", "insert into t values ('it''s; commit; \\ ok');",
                "select 1; -- commit;\n/* \\! id /* nested */ */ select 2;", "insert into t values (E'a\\'; commit; \\n');",
                "alter table t add column begin_at date;")
        bad = ("select 1 \\! env", "create table a(); commit; create table b();", "select '$$'; commit; select '$$';",
               "/* x */ begin;", "select 'a\\'; commit; select 'b';", "select 1;\nEND ;")
        for want, sqls in ((0, fine), (1, bad)):
            for sql in sqls:
                d = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, d)
                (d / "0002_x.sql").write_text(sql + "\n")
                r = subprocess.run(["sh", str(PIV / "db" / "migrate.sh"), "check"], capture_output=True, text=True,
                                   env={"PATH": "/usr/bin:/bin", "MIGRATIONS": str(d)})
                self.assertEqual(r.returncode, want, (sql, r.stderr))

    def test_the_lint_holds_the_whole_policy_and_every_script(self):
        lint = load(PIV / "scripts" / "check_site.py", "check_site_first")
        self.assertEqual(lint.problems(PIV / "site"), [])
        for old, new in (("script-src 'self'", "script-src 'self' 'unsafe-inline' https://evil.example"),
                         ("connect-src {{connect}}", "connect-src *")):
            d = piv_copy() / "site"
            (d / "index.html").write_text((d / "index.html").read_text().replace(old, new))
            self.assertTrue(lint.problems(d), new)
        for name in ("js/x.js", "y.mjs"):
            d = piv_copy() / "site"
            (d / name).parent.mkdir(exist_ok=True)
            (d / name).write_text("a.innerHTML = b;")
            self.assertTrue(lint.problems(d), name)

    def test_a_deleted_skill_and_a_misnamed_spec_are_named(self):
        skills = load(PIV / "scripts" / "check_skills.py", "check_skills_first")
        d = piv_copy()
        self.assertEqual(skills.problems(d), [])
        shutil.rmtree(d / "skills" / "plan")
        self.assertIn("skills/plan", " ".join(skills.problems(d)))
        run = [sys.executable, "scripts/check_prd.py"]
        self.assertEqual(subprocess.run(run, cwd=d, capture_output=True).returncode, 0)
        (d / "docs" / "prd" / "my idea.md").write_text((d / "docs" / "prd" / "1-guestbook.md").read_text())
        self.assertIn(b"my idea.md", subprocess.run(run, cwd=d, capture_output=True).stdout)

    def test_a_refused_key_or_table_is_not_called_asleep(self):
        mod = load(PIV / "scripts" / "db_health.py", "db_health_first")
        conf = {"supabase_url": "https://x.supabase.co", "publishable_key": "k"}
        self.assertIn("grant", mod.check(conf, lambda *a: 401)[1])
        self.assertIn("open the project", mod.check(conf, lambda *a: 0)[1])

    def test_the_browser_check_accepts_a_restyled_list(self):
        ran = load(PIV / "scripts" / "shot.py", "shot_first").RAN
        for html in ('<ul id="rows" class="notes"><li>', '<ul class="big" id="rows">\n <li class="today">'):
            self.assertRegex(html, ran)
        self.assertNotRegex('<ul id="rows" class="notes"></ul><ul><li>', ran)


class Profile(unittest.TestCase):
    def test_a_copied_now_line_is_not_the_new_owners(self):
        mod = load(T / "profile" / "profile" / "update.py", "profile_first")
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        for name in ("profile", "data"):
            (d / name).mkdir()
        (d / "profile" / "intro.md").write_text("hi {name}")
        (d / "profile" / "now.md").write_text("I am building Pivotal\nand more\n")
        (d / "data" / "profile.json").write_text(json.dumps({"login": "someone"}))
        answers = [lambda p: {"name": "Ada"} if p == "/users/ada" else []]

        def run():
            with mock.patch.object(mod, "ROOT", d), mock.patch.object(mod, "DATA", d / "data" / "profile.json"), \
                    mock.patch.object(mod, "get", answers[0]), mock.patch.dict(os.environ, {"PIVOTAL_REPO": "ada/ada"}), quiet():
                self.assertEqual(mod.main(), 0)
            return (d / "README.md").read_text()
        self.assertNotIn("building Pivotal", run())
        self.assertNotIn("building Pivotal", run())  # and not on the next run either
        (d / "profile" / "now.md").write_text("My own line")
        self.assertIn("My own line", run())
        self.assertIn("My own line", run())

    def test_a_repo_with_no_description_has_no_stray_dot(self):
        mod = load(T / "profile" / "profile" / "update.py", "profile_first2")
        data = {"name": "A", "login": "a", "bio": "", "stars": 0, "repos": 1, "days": [0] * 14, "pushes": 0, "pull_requests": 0,
                "issues": 0, "latest": [{"name": "r", "about": "", "language": "Python", "stars": 0}]}
        self.assertIn("| Python |", mod.render(data, "hi", "", False))


class Arcade(unittest.TestCase):
    def test_a_remix_outlives_the_game_it_came_from(self):
        lib = load(T / "arcade" / "arcade" / "lib.py", "arcade_lib_first")
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        shutil.copytree(T / "arcade" / "games" / "hyperlane", d / "again")
        meta = json.loads((d / "again" / "game.json").read_text())
        (d / "again" / "game.json").write_text(json.dumps({**meta, "remix_of": "gone"}))
        with mock.patch.object(lib, "GAMES", d):
            self.assertEqual(lib.problems(d / "again"), [])


class Starter(unittest.TestCase):
    def test_no_example_asks_for_a_weekday(self):
        for p in ("README.md", ".github/ISSUE_TEMPLATE/automate.yml"):
            self.assertNotRegex((T / "starter" / p).read_text(), r"(?i)every (mon|tues|wednes|thurs|fri|satur|sun)day")
        self.assertIn("weekday", (T / "starter" / "skills" / "pivotal-author" / "SKILL.md").read_text())

    @unittest.skipUnless(os.environ.get("PIVOTAL_DOCKER_TESTS") == "1", "needs Docker")
    def test_the_readme_pages_links_leave_for_the_repo(self):
        job = spec.load(T / "starter" / "pivotal.toml", PINS)["jobs"]["readme-site"]
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        shutil.copytree(T / "starter", d / "w")
        subprocess.run(["docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}", "-v",
                        f"{d / 'w'}:/work", "-w", "/work", "-e", "PIVOTAL_REPO=ada/bot", "--entrypoint", "sh", job["image"],
                        "-c", job["run"]], check=True, capture_output=True)
        page = (d / "w" / "_site" / "index.html").read_text()
        import re
        links = [x for x in re.findall(r'href="([^"]*)"', page) if not x.startswith(("https://", "#")) and x != "pivotal.css"]
        self.assertEqual(links, [])
        self.assertIn("https://github.com/ada/bot/blob/HEAD/pivotal.toml", page)
        self.assertIn("https://github.com/ada/bot/issues/new?template=automate.yml", page)


class Awesome(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        shutil.copytree(T / "awesome", self.d / "a")
        self.readme = self.d / "a" / "README.md"

    def page(self, entries):
        mod = load(self.d / "a" / "awesome" / "build.py", "awesome_build_first")
        (self.d / "a" / "data").mkdir(exist_ok=True)
        (self.d / "a" / "data" / "showcase.json").write_text(json.dumps(entries))
        with quiet():
            mod.build()
        return (self.d / "a" / "_site" / "index.html").read_text()

    def test_a_list_of_ones_own_does_not_speak_of_pivotal(self):
        self.readme.write_text("# Selfhost [![A](https://b.c/d.svg)](https://b.c)\n\n> Apps you [run](https://x.y) at home.\n\n"
                               "## Apps\n\nMost stars first.\n\n<!-- made-with-pivotal:start -->\n- old\n"
                               "<!-- made-with-pivotal:end -->\n\n## Notes\n\n- [N](https://n.o) - A note.\n")
        tags = [f"tag{chr(97 + i)}" for i in range(20)]
        page = self.page([{"repo": f"o/r{i}", "description": "d", "stars": 1, "features": [*tags, f"own{chr(97 + i)}"]}
                          for i in range(3)])
        self.assertIn("<title>Selfhost</title>", page)
        self.assertIn('content="Apps you run at home."', page)
        self.assertIn('id="apps">Apps</h2>', page)
        self.assertNotIn("Made with Pivotal", page)
        self.assertNotIn("built with Pivotal", page)
        self.assertEqual(page.count("data-tag="), 12)
        self.assertNotIn('data-tag="own', page)

    def test_no_section_is_lost_when_the_markers_move_into_another(self):
        text = self.readme.read_text()
        a, b = text.index("## Made with Pivotal"), text.index("<!-- made-with-pivotal:start -->")
        self.readme.write_text(text[:a] + text[b:])
        for entries in ([], [{"repo": "o/r", "description": "d", "stars": 1, "features": []}]):
            page = self.page(entries)
            self.assertIn("Git scraping", page)
            self.assertNotIn("@@", page)

    def test_the_get_listed_link_has_a_target(self):
        self.assertIn('id="made-with-pivotal"', self.page([{"repo": "o/r", "description": "d", "stars": 1, "features": []}]))

    def test_the_check_takes_any_language_and_refuses_what_hides_or_slips_past(self):
        mod = load(self.d / "a" / "awesome" / "check.py", "awesome_check_first")
        text = self.readme.read_text()
        self.assertEqual(mod.problems(text), [])
        spot = "\n## Made with Pivotal"
        for line in ("- [a](https://a.b/1) - iOS client for it.", "- [a](https://a.b/1) - Élégant et simple.",
                     "- [a](https://a.b/1) - 日本語の説明です。"):
            self.assertEqual(mod.problems(text.replace(spot, line + "\n" + spot)), [], line)
        for line in ("* [a](https://a.b/1) - Fine words.", "  - [a](https://a.b/1) - Fine words.", "<!-- ", "```",
                     "[a](http://a.b/1) is a link.", "![x](https://a.b/x.png)"):
            self.assertTrue(mod.problems(text.replace(spot, line + "\n" + spot)), line)

    def test_a_shortened_description_ends_once(self):
        mod = load(self.d / "a" / "awesome" / "discover.py", "awesome_discover_first")
        row = mod.markdown([{"repo": "o/r", "description": "inte…", "site": "", "stars": 1, "features": []}])
        self.assertIn("- inte… ★ 1", row)


class Contracts(unittest.TestCase):
    """Someone brings their own contracts to the audit template, and writes a proof on their own."""

    def setUp(self):
        self.scan = load(AUDIT / "scripts" / "scan.py", "audit_scan3")
        self.gate = load(AUDIT / "scripts" / "deploy.py", "audit_deploy3")
        self.check = load(AUDIT / "scripts" / "check_audit.py", "audit_check3")
        self.pinned = load(AUDIT / "scripts" / "pinned.py", "audit_pinned3")
        self.d = deployable()

    def seen(self, **change):
        f = self.d / "audit" / "findings.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "source": self.pinned.source_hash(self.d), **change}))

    def poc(self, name, more=""):
        old = next((self.d / "test" / "poc").glob("S-*.t.sol")).read_text()
        p = self.d / "test" / "poc" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(old.replace("function test_", more + "function test_", 1))

    def test_a_proof_that_never_failed_proves_no_fix(self):
        passing, mine = {"test/poc/M-owner.t.sol:P.test()": "pass"}, {"M-owner": "1" * 64}
        got = self.scan.pocs(passing, "fork", mine, [])[0]
        self.assertEqual(got["status"], "unproven")
        self.seen(pocs=[got])
        self.poc("M-owner.t.sol")
        self.assertIn("M-owner has never", " ".join(self.gate.blockers(self.d)))
        self.assertEqual(self.check.schema_problems(json.loads((self.d / "audit" / "findings.json").read_text())), [])
        failing = self.scan.pocs({"test/poc/M-owner.t.sol:P.test()": "exploited"}, "fork", mine, [got])
        self.assertEqual(self.scan.pocs(passing, "fork", mine, failing)[0]["status"], "fixed")
        broken = self.scan.pocs({"test/poc/M-owner.t.sol:P.test()": "error"}, "fork", mine, failing)
        self.assertEqual(self.scan.pocs(passing, "fork", mine, broken)[0]["status"], "fixed")  # it proved it once

    def test_two_flaws_of_one_kind_in_one_function_are_both_told(self):
        def hit(line, text):
            return {"check": "unchecked-transfer", "impact": "High", "confidence": "Medium", "description": text,
                    "elements": [{"type": "function", "name": "pay", "source_mapping": {
                        "filename_relative": "contracts/A.sol", "lines": [line]}}]}
        got = self.scan.findings({"success": True, "results": {"detectors": [hit(9, "ignores a"), hit(4, "ignores b")]}})
        self.assertEqual((len(got), got[0]["lines"]), (1, [4, 9]))
        self.assertIn("ignores a", got[0]["description"])
        self.assertIn("ignores b", got[0]["description"])

    def test_a_library_is_built_but_not_audited(self):
        lib = {"check": "x", "impact": "Low", "confidence": "Low", "description": "d", "elements": [
            {"type": "function", "name": "f", "source_mapping": {"filename_relative": "lib/a/src/A.sol", "lines": [1]}}]}
        self.assertEqual(self.scan.findings({"success": True, "results": {"detectors": [lib]}}), [])
        import tomllib
        self.assertEqual(tomllib.loads((AUDIT / "foundry.toml").read_text())["profile"]["default"]["libs"], ["lib"])
        self.assertIn("lib/**", spec.load(AUDIT / "pivotal.toml", PINS)["jobs"]["scan"]["changes"])

    def test_whatever_the_build_reads_makes_the_audit_old(self):
        for path in ("foundry.toml", "remappings.txt", "test/Vault.t.sol", "test/poc/helper.sol", "lib/x/A.sol"):
            before = self.pinned.source_hash(self.d)
            p = self.d / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text((p.read_text() if p.is_file() else "") + "\n// x\n")
            self.assertNotEqual(self.pinned.source_hash(self.d), before, path)

    def test_a_file_the_scan_would_not_run_is_refused_in_the_proofs_folder(self):
        for name in ("deep/M-owner.t.sol", "helper.sol", "M-owner.sol"):
            with self.subTest(name):
                self.d = deployable()
                self.poc(name)
                self.seen()
                self.assertIn(name, " ".join(self.gate.blockers(self.d)))
                self.assertIn(name, " ".join(self.check.problems(self.d)))

    def test_a_proof_uses_only_cheatcodes_that_stay_in_the_evm(self):
        name = next((self.d / "test" / "poc").glob("S-*.t.sol")).name
        for code in ('rpc("eth_x", "[]")', 'writeLine("a", "b")', 'writeJson("a", "b")', 'readLine("a")', 'createDir("a", true)',
                     'dumpState("a")'):
            with self.subTest(code):
                self.d = deployable()
                self.poc(name, f"function g() public {{ vm.{code}; }}\n    ")
                self.assertIn(code.split("(")[0], " ".join(self.check.problems(self.d)))
        self.d = deployable()
        self.poc(name, "function g() public { vm.prank(address(1)); vm.expectRevert(); vm.warp(5); }\n    ")
        self.assertEqual(self.check.problems(self.d), [])

    def test_a_demo_note_left_behind_says_what_to_delete(self):
        shutil.rmtree(self.d / "test" / "poc")
        self.seen(pocs=[])
        self.assertIn("delete audit/notes/S-reentrancy-eth-f8d39f47.md", " ".join(self.gate.blockers(self.d)))

    def test_only_a_contract_the_audit_read_is_deployed(self):
        self.assertEqual(self.gate.target_problem({"contract": "contracts/a/Token.sol:Token"}), "")
        for bad in ("lib/x/T.sol:T", "contracts/../test/T.sol:T", "Token", "", None, "--rpc-url", 5):
            self.assertTrue(self.gate.target_problem({"contract": bad}), bad)

    def test_a_deploy_that_hangs_never_shows_the_key(self):
        key = "ab" * 32

        def forge(argv, **kw):
            if "create" in argv:
                raise subprocess.TimeoutExpired(argv, 600)
            return subprocess.CompletedProcess(argv, 0, "", "")

        def odd(argv, **kw):
            return subprocess.CompletedProcess(argv, 0 if "build" in argv else 1, "", f"bad key {key}")

        def mute(argv, **kw):
            return subprocess.CompletedProcess(argv, 0, f"sent with {key}", "")
        for run in (forge, odd, mute):
            out, old = io.StringIO(), os.getcwd()
            os.chdir(self.d)
            try:
                with mock.patch.dict(os.environ, {"BASE_SEPOLIA_PRIVATE_KEY": "0x" + key}), contextlib.redirect_stdout(out), \
                        mock.patch.multiple(self.gate, rpc_at=lambda url: lambda m, p=None: "0x14a34", ready=lambda: None), \
                        mock.patch.object(self.gate.subprocess, "run", run):
                    self.assertEqual(self.gate.main(), 1)
            finally:
                os.chdir(old)
            self.assertNotIn(key, out.getvalue())
            if run is not odd:
                self.assertIn("sepolia.basescan.org", out.getvalue())  # it may be on the chain: look before trying again

    def test_a_proof_without_a_note_is_on_the_report(self):
        self.poc("M-owner.t.sol")
        got = {"id": "M-owner", "file": "test/poc/M-owner.t.sol", "status": "exploitable", "where": "fork"}
        self.seen(pocs=[got])
        subprocess.run([sys.executable, "-B", "scripts/build_site.py"], cwd=self.d, check=True, capture_output=True)
        page = (self.d / "_site" / "index.html").read_text()
        self.assertIn("M-owner", page)
        report = self.scan.report(json.loads((self.d / "audit" / "findings.json").read_text()))
        self.assertIn("M-owner", report)
        self.assertNotIn("found by the auditor", report)


class Gpu(unittest.TestCase):
    """The gpu template: only whole models proposed, honest speeds, and links that stay in the copy."""

    def setUp(self):
        self.scout = load(T / "lab" / "scripts" / "scout.py", "lab_scout3")
        self.bench = load(T / "lab" / "scripts" / "bench.py", "lab_bench3")

    def test_the_scout_never_takes_a_helper_file_for_a_model(self):
        def files(*names):
            return [{"rfilename": n, "size": 9, "lfs": {"sha256": "a" * 64}} for n in names]
        helpers = ("mtp-X-Q8_0.gguf", "dspark-X-Q8_0.gguf", "dflash-X.gguf", "X-draft-Q8.gguf", "X-lora-f16.gguf",
                   "imatrix.gguf", "X.imatrix.gguf", "sub/mtp-X.gguf")
        got = self.scout.quants(files("X-Q4_K_M.gguf", *helpers), "a/X-GGUF")
        self.assertEqual([f["path"] for v in got.values() for f in v], ["X-Q4_K_M.gguf"])
        got = self.scout.quants(files("Y-lora-merged-Q4.gguf"), "a/Y-LoRA-merged-GGUF")  # its name, not a helper
        self.assertEqual(len(got), 1)

    def test_speed_is_the_stream_s_own_never_the_whole_wait(self):
        ticks = iter([10.0, 12.0])  # the first and the last token
        lines = [b": keep-alive\n", b'data: {"model":"m","choices":[{"delta":{"role":"assistant","content":null}}]}\n',
                 b'data: {"model":"m","choices":[{"delta":{"reasoning_content":"a"}}]}\n', b"\n",
                 b'data: {"model":"m","choices":[{"delta":{"content":"b"}}]}\n',
                 b'data: {"model":"m","choices":[],"usage":{"completion_tokens":41}}\n', b"data: [DONE]\n"]
        answer = self.bench.gather(lines, lambda: next(ticks))
        row = self.bench.row("long", answer, 300.0, "m")
        self.assertEqual((row["ok"], row["decode_tps"], row["seconds"]), (True, 20.0, 300.0))
        for odd in ({}, {"span": 0.0}, {"span": 0.01}, {"span": None}):
            row = self.bench.row("chat", {"model": "m", "choices": [{}], "usage": {"completion_tokens": 40}, **odd}, 9.0, "m")
            self.assertIsNone(row["decode_tps"], odd)

    def test_a_streamed_tool_call_is_read_whole(self):
        def part(**f):
            return b"data: " + json.dumps({"model": "m", "choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": f}]}}]}).encode()
        got = self.bench.gather([part(name="get_weather", arguments=""), part(arguments='{"city":'),
                                 part(arguments='"Lisbon"}'),
                                 b'data: {"timings":{"predicted_per_second":50.5},"choices":[]}'], lambda: 1.0)
        row = self.bench.row("tool", got, 2.0, "m")
        self.assertEqual((row["tool_valid"], row["decode_tps"]), (True, 50.5))
        for bad in ([], [b"data: nope"], [b"data: [1]"], [b'data: {"error":{"message":"x"}}']):
            self.assertIsNone(self.bench.gather(bad, lambda: 1.0))

    def test_the_playground_links_the_copys_own_notebook(self):
        d = whole("lab")
        r = subprocess.run([sys.executable, "-B", "scripts/build_site.py"], cwd=d, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PIVOTAL_REPO": "ann/my-gpu"})
        self.assertEqual(r.returncode, 0, r.stderr)
        page = (d / "_site" / "playground.html").read_text()
        self.assertIn("https://github.com/ann/my-gpu/blob/main/kaggle/try.ipynb", page)
        self.assertNotIn("0xctx/pivotal-gpu/blob", page)
        self.assertIn('id="wait"', page)

    def test_serving_another_model_rebuilds_the_site(self):
        self.assertIn("pivotal.toml", spec.load(T / "lab" / "pivotal.toml", PINS)["jobs"]["site"]["changes"])

    def test_the_notebook_names_the_models_it_can_run(self):
        nb = json.loads((T / "lab" / "kaggle" / "try.ipynb").read_text())
        code = "".join(nb["cells"][2]["source"]).split("entry =")[1].split("files =")[0]
        catalog = {"models": {"a": {"hosts": {"kaggle": {"files": []}}}, "b": {"hosts": {"modal": {}}}}}
        req = mock.Mock()
        req.request.urlopen = lambda url: io.StringIO(json.dumps(catalog))
        for name in ("nope", "b"):
            with self.assertRaises(SystemExit) as e:
                exec("entry =" + code, {"json": json, "urllib": req, "CATALOG": "u", "MODEL": name})
            self.assertIn("a", str(e.exception).split("one of")[1])
        exec("entry =" + code, {"json": json, "urllib": req, "CATALOG": "u", "MODEL": "a"})


class Brain(unittest.TestCase):
    """The second brain keeps its promises: every loop with a day is shown, and a saved link is read by a person first."""

    def setUp(self):
        self.d = whole("brain")
        self.wiki = self.d / "wiki"
        self.checkin = load(T / "brain" / "scripts" / "checkin.py", "brain_checkin3")
        self.check = load(T / "brain" / "scripts" / "check_wiki.py", "brain_check3")

    def page(self, loops, index=True):
        (self.wiki / "people").mkdir(exist_ok=True)
        (self.wiki / "people" / "ada.md").write_text(
            f'---\ntype: person\ntitle: "Ada"\ndescription: x\n---\n\n## Facts\n\n- 2026-12-01: x\n\n'
            f'## Open loops\n\n{loops}\n')
        if index:
            i = self.wiki / "index.md"
            i.write_text(i.read_text().replace("## People\n", "## People\n\n- [Ada](people/ada.md)\n"))

    def test_a_capture_that_saves_a_link_waits_for_you(self):
        job = spec.load(self.d / "pivotal.toml", PINS)["jobs"]["file"]
        paths = job["auto"]["paths"]
        self.assertFalse(any(spec.match(g, "wiki/links.md") for g in paths), paths)
        self.assertFalse(any(spec.match(g, "wiki/SCHEMA.md") for g in paths), paths)
        for ok in ("wiki/people/ada.md", "wiki/projects/x.md", "wiki/ideas/y.md", "wiki/log.md", "wiki/index.md"):
            self.assertTrue(any(spec.match(g, ok) for g in paths), ok)

    def test_a_due_date_is_read_however_it_is_written(self):
        self.page("- [ ] call, due 2026-12-30\n- [ ] pay. Due: 2026-12-31\n- [ ] post (DUE 2027-01-01)")
        due = self.checkin.render(self.wiki, "2026-12-29", "").split("## 🔁")[0]
        for day in ("2026-12-30", "2026-12-31", "2027-01-01"):
            self.assertIn(f"- {day}:", due)

    def test_a_loop_with_a_day_but_no_date_asks_for_one(self):
        def due(loop):
            self.page(f"- [ ] {loop}\n- [x] done by Friday")
            return self.checkin.render(self.wiki, "2026-12-29", "").split("## 🔁")[0]
        for bad in ("call by Friday", "pay, due tomorrow", "send it by 5 January", "renew, due 12/30/2026", "call before Monday",
                    "ring Bob next week", "book it by Jan 5"):
            self.assertIn(f"needs a date (due YYYY-MM-DD): {bad}", due(bad))
        for good in ("call by phone, due 2027-02-01", "write to Ada by Friday, due 2027-02-01", "sort the May photos",
                     "ask who is due a refund", "write it down before it is forgotten"):
            self.assertIn("Nothing this week", due(good), good)

    def test_a_page_the_front_page_does_not_link_is_refused(self):
        self.page("- [ ] x", index=False)
        self.assertIn("index.md: no link to people/ada.md", self.check.problems(self.wiki))
        self.page("- [ ] x")
        self.assertEqual(self.check.problems(self.wiki), [])
        self.assertEqual(self.check.problems(self.d / "example" / "wiki"), [])

    def test_the_daily_page_comes_even_when_the_model_answers_oddly(self):
        import http.client
        for answer in ({"choices": [{"message": {"content": None}}]}, {"choices": None}, [],
                       {"choices": [{"message": {"content": [1]}}]}):
            r = mock.MagicMock()
            r.__enter__.return_value.read.return_value = json.dumps(answer).encode()
            with mock.patch.dict(os.environ, {"PIVOTAL_GATE": "http://g", "PIVOTAL_MODEL": "m"}), quiet(), \
                    mock.patch.object(self.checkin.urllib.request, "urlopen", return_value=r):
                self.assertEqual(self.checkin.ask("x"), "", answer)
        with mock.patch.dict(os.environ, {"PIVOTAL_GATE": "http://g", "PIVOTAL_MODEL": "m"}), quiet(), \
                mock.patch.object(self.checkin.urllib.request, "urlopen", side_effect=http.client.IncompleteRead(b"")):
            self.assertEqual(self.checkin.ask("x"), "")


class CutOff(unittest.TestCase):
    def test_a_reset_or_cut_answer_waits(self):
        for script in ("profile/profile/update.py", "arcade/arcade/votes.py", "awesome/awesome/discover.py"):
            mod = load(T / script, "cut_" + Path(script).stem)
            for bad in (ConnectionResetError("reset"), [io.BytesIO(b'{"items": [')]):
                with self.subTest(script), mock.patch.dict(os.environ, {"PIVOTAL_REPO": "ada/ada"}), quiet(), \
                        mock.patch("urllib.request.urlopen", side_effect=bad), \
                        mock.patch.object(mod, "games", lambda: [("a", {"issue": 3})], create=True):
                    self.assertEqual(mod.main(), 75)

    def test_a_reading_that_is_not_a_number_is_left_out(self):
        lib = load(T / "tracker" / "track" / "lib.py", "track_lib_first")
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        (d / "x.csv").write_text("time,value\n2026-12-28T00:00:00Z,1\n2026-12-29T00:00:00Z,nan\n2026-12-29T01:00:00Z,inf\n")
        with mock.patch.object(lib, "SERIES", d):
            self.assertEqual(lib.history("x"), [("2026-12-28T00:00:00Z", 1.0)])


class Copies(unittest.TestCase):
    def test_a_copied_repo_names_the_guide_by_its_full_address(self):
        import re
        for p in T.rglob("*"):
            if p.suffix in (".toml", ".sh", ".md", ".py") and p.is_file():
                for m in re.finditer(r"(?<![\w/])docs/(guide|gpu|security|omniroute|models|spec)\.md", p.read_text()):
                    self.fail(f"{p.relative_to(ROOT)} names {m.group(0)}, which only the engine repo has")


if __name__ == "__main__":
    unittest.main()
