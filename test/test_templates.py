"""The arcade, tracker, awesome and social templates' scripts with fakes: game checks, safe pages, readings, alerts, posts."""

import importlib.util
import json
import os
import re
import shutil
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT

T = ROOT / "templates"


def load(path: Path, name: str):
    """Import a template script by path, with its folder first on sys.path for its own `lib` import."""
    import sys
    sys.path.insert(0, str(path.parent))
    sys.dont_write_bytecode = True  # no __pycache__ in a template: test_e2e copies the starter as text
    try:
        for m in ("lib", "build"):
            sys.modules.pop(m, None)
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.pop(0)


GOOD = {"title": "Train Snake", "by": "alice", "issue": 7, "model": "wild", "style": "pixel", "engine": "kit",
        "twist": "tracks flip", "about": "A snake that is a train.", "controls": "Arrows", "remix_of": ""}


def fake_engine_tarball(files: dict[str, bytes]) -> bytes:
    """An npm-style .tgz holding the given package/... members, as the gallery downloads one."""
    import io
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Arcade(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(T / "arcade", self.tmp / "arcade", ignore=shutil.ignore_patterns("_site", "__pycache__"))
        self.lib = load(self.tmp / "arcade" / "arcade" / "lib.py", "arcade_lib")
        self.three = self.fake_three()
        env = mock.patch.dict(os.environ, {"ARCADE_ENGINE_CACHE": str(self.tmp / "engines")})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def fake_three(self, tamper=b""):
        """A stand-in three.js tarball in the engine folder builds read (never the network), pinned in the copy's
        engines.json, so hyperlane builds offline. With tamper, the module no longer matches its pin."""
        import hashlib
        files = {"package/build/three.module.js": b"export const A = 1;", "package/build/three.core.js": b"export const B = 2;",
                 "package/LICENSE": b"MIT License"}
        path = self.tmp / "arcade" / "arcade" / "engines.json"
        pins = json.loads(path.read_text())
        sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
        pins["three"]["files"] = {name.rsplit("/", 1)[1]: [name, sha(data)] for name, data in files.items() if "build" in name}
        pins["three"]["license"] = ["package/LICENSE", sha(files["package/LICENSE"])]
        path.write_text(json.dumps(pins))
        files["package/build/three.module.js"] += tamper
        (self.tmp / "engines").mkdir(exist_ok=True)
        (self.tmp / "engines" / "three-0.187.0.tgz").write_bytes(fake_engine_tarball(files))
        return files

    def game(self, slug, meta, js='Arcade.run({ setup(k) {}, update(k, dt) {}, draw(k) { k.clear(); } });'):
        d = self.tmp / "arcade" / "games" / slug
        d.mkdir()
        (d / "game.json").write_text(json.dumps(meta))
        (d / "game.js").write_text(js)
        return d

    def test_a_good_game_passes_and_the_demos_pass(self):
        self.assertEqual(self.lib.problems(self.game("train-snake", GOOD)), [])
        demos = sorted(p.name for p in (self.tmp / "arcade" / "games").iterdir() if p.name != "train-snake")
        for slug in demos:  # the demos were built by an AI model too: each names it, like a requested game
            meta = json.loads((self.tmp / "arcade" / "games" / slug / "game.json").read_text())
            self.assertRegex(meta["model"], r"^claude-", slug)
        self.assertEqual(demos, ["crypt-door", "hyperlane", "starhop"])
        for slug in demos:
            self.assertEqual(self.lib.problems(self.tmp / "arcade" / "games" / slug), [], slug)

    def test_a_game_names_a_known_engine_and_starts_the_way_it_says(self):
        found = " ".join(self.lib.problems(self.game("odd-one", {**GOOD, "engine": "unity"})))
        self.assertIn("engine must be one of kaplay, kit, littlejs, phaser, three", found)
        found = " ".join(self.lib.problems(self.game("no-over", {**GOOD, "engine": "phaser"}, "new Phaser.Game({});")))
        self.assertIn("calls Arcade.over(score)", found)
        found = " ".join(self.lib.problems(self.game("no-run", GOOD, "let x = 1;")))
        self.assertIn("a kit game starts with Arcade.run", found)
        phaser = ("class Play extends Phaser.Scene {\n  constructor() { super('play'); }\n}\n"
                  "new Phaser.Game({ canvas: Arcade.screen, scene: Play }); Arcade.over(1);")
        self.assertEqual(self.lib.problems(self.game("scene-class", {**GOOD, "engine": "phaser"}, phaser)), [])
        for js in ("x['constructor']", "x . constructor", "`constructor`"):
            with self.subTest(js=js):
                self.assertTrue(self.lib.problems(self.game("c" + str(abs(hash(js)) % 10**6), GOOD,
                                                            "Arcade.run({});\n" + js)))

    def test_every_style_and_engine_the_form_offers_is_real(self):
        import re
        form = (T / "arcade" / ".github" / "ISSUE_TEMPLATE" / "new-game.yml").read_text()
        kit = (T / "arcade" / "arcade" / "kit.js").read_text()
        families = set(re.findall(r"^    (\w+): +\{ bg:", kit, re.M))
        self.assertIn("ansi", families)

        def options(field):
            block = form[form.index(f"id: {field}"):]
            block = block[:block.index("validations")]
            return re.findall(r"^        - (.+)$", block, re.M)
        styles = options("style")
        self.assertEqual(styles[0], "as in my idea")  # the default, so an idea or remix link keeps its style
        for style in styles:
            if style not in ("as in my idea", "surprise me"):
                self.assertIn(style.split(" ")[0], families, style)
                self.assertLessEqual(len(style), 40, style)  # it is copied into game.json's style
        self.assertEqual(len(styles) - 2, len(families))  # every family is offered
        names = {v["name"].lower(): k for k, v in json.loads((T / "arcade" / "arcade" / "engines.json").read_text()).items()
                 if not k.startswith("_")} | {"kit": "kit"}
        engines = options("engine")
        self.assertEqual(engines[0], "let the AI pick")
        self.assertEqual({names[e.split(" ")[0].lower()] for e in engines[1:]}, self.lib.ENGINES)
        skill = (T / "arcade" / "skills" / "game-maker" / "SKILL.md").read_text()
        for label in re.findall(r"^      label: (.+)$", form, re.M):
            self.assertIn(f"`### {label}`", skill)

    def test_a_cover_is_a_drawing_and_nothing_else(self):
        ok = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 9"><rect width="16" height="9" fill="url(#g)"/></svg>'
        self.assertEqual(self.lib.cover_problems(ok), [])
        bad = {b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>': "<script>",
               b'<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>': "onload",
               b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://x/y.png"/></svg>': "<image>",
               b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://x)"/></svg>': "fill",
               b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink"><use x:href="https://x#a"/>'
               b'</svg>': "href",
               b'<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg>&a;</svg>': "DOCTYPE",
               b"<html/>": "root element", b"<svg": "not valid XML", b"<svg/>" + b" " * 40_001: "limit",
               '<?xml-stylesheet href="https://x/y.css"?><svg xmlns="http://www.w3.org/2000/svg"/>'.encode("utf-16"):
                   "UTF-8",
               b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill:\\75rl(https://x/p.png)"/></svg>': "backslash"}
        for data, word in bad.items():
            with self.subTest(word=word):
                self.assertIn(word, " ".join(self.lib.cover_problems(data)))
        d = self.game("with-cover", GOOD)
        (d / "cover.svg").write_bytes(ok)
        self.assertEqual(self.lib.problems(d), [])
        (d / "cover.svg").write_bytes(b"<svg><foreignObject/></svg>")
        self.assertIn("cover.svg", " ".join(self.lib.problems(d)))

    def test_a_game_that_reaches_out_is_refused(self):
        for js in ("fetch('/x')", "window['fe'+'tch']", "globalThis.x", "document.body", "localStorage.x=1",
                   "k.ctx.canvas.ownerDocument", "k.ctx.canvas", "import('x')", "new Function('a')",
                   "x.constructor.constructor"):
            with self.subTest(js=js):
                d = self.game("g" + str(abs(hash(js)) % 10**6), GOOD, "Arcade.run({});\n" + js)
                found = self.lib.problems(d)
                self.assertTrue(found, js)
                shutil.rmtree(d)

    def test_metadata_is_checked(self):
        bad = {**GOOD, "by": "@alice<script>", "issue": "7", "title": "x" * 41, "extra": 1}
        found = " ".join(self.lib.problems(self.game("bad-one", bad)))
        for word in ("by must", "issue must", "title must", "unknown fields"):
            self.assertIn(word, found)
        (self.tmp / "arcade" / "games" / "bad-one" / "notes.txt").write_text("x")
        self.assertIn("exactly game.js and game.json", " ".join(self.lib.problems(self.tmp / "arcade" / "games" / "bad-one")))

    def build(self, name, tarballs=None):
        """Builds the gallery with engines read from fake tarballs (url basename -> bytes); never the network."""
        build = load(self.tmp / "arcade" / "arcade" / "build.py", name)
        tarballs = tarballs or {}

        def get(url):
            name = url.rsplit("/", 1)[1]
            return tarballs[name] if name in tarballs else build.download(url)  # else the offline engine folder
        with mock.patch.object(build, "REPO", "o/arcade"), mock.patch.object(build, "GH", "https://github.com/o/arcade"):
            self.assertEqual(build.build(get), 0)
        return build

    def test_an_engine_is_served_only_when_its_files_match_their_pins(self):
        import hashlib
        build = load(self.tmp / "arcade" / "arcade" / "build.py", "arcade_build_pins")
        spec = build.ENGINES["three"]
        module, core = b"export const A = 1;", b"export const B = 2;"
        pins = {"three.module.js": ["package/build/three.module.js", hashlib.sha256(module).hexdigest()],
                "three.core.js": ["package/build/three.core.js", hashlib.sha256(core).hexdigest()]}
        good = fake_engine_tarball({"package/build/three.module.js": module, "package/build/three.core.js": core,
                                    "package/LICENSE": b"MIT License"})
        with mock.patch.dict(spec, {"files": pins, "license": ["package/LICENSE", hashlib.sha256(b"MIT License").hexdigest()]}):
            files = build.engine_files("three", lambda url: good)
            self.assertEqual(files["three.module.js"], module)
            self.assertEqual(files["LICENSE.txt"], b"MIT License")
            self.assertIn(b"self.THREE = engine", files["boot.js"])
            tampered = fake_engine_tarball({"package/build/three.module.js": module + b"//evil",
                                            "package/build/three.core.js": core, "package/LICENSE": b"MIT"})
            with self.assertRaisesRegex(ValueError, "does not match its pinned sha256"):
                build.engine_files("three", lambda url: tampered)
            relicensed = fake_engine_tarball({"package/build/three.module.js": module,
                                              "package/build/three.core.js": core, "package/LICENSE": b"Proprietary"})
            with self.assertRaisesRegex(ValueError, "LICENSE does not match its pinned sha256"):
                build.engine_files("three", lambda url: relicensed)
        with self.assertRaisesRegex(ValueError, "only from registry.npmjs.org"):
            build.download("https://evil.example/three.tgz")

    def test_a_game_whose_engine_does_not_match_its_pin_is_left_out_and_unlinked(self):
        self.build("arcade_build_offline")  # the pinned stand-in: hyperlane builds, with its engine and loader
        site = self.tmp / "arcade" / "_site"
        self.assertEqual((site / "engines" / "three" / "three.core.js").read_bytes(), b"export const B = 2;")
        self.assertIn('type="module" src="../../engines/three/boot.js"',
                      (site / "games" / "hyperlane" / "play.html").read_text())
        self.fake_three(tamper=b"//evil")
        self.game("hyper-remix", {**GOOD, "remix_of": "hyperlane"})
        self.build("arcade_build_left_out")
        self.assertFalse((site / "games" / "hyperlane").exists())
        self.assertTrue((site / "games" / "starhop" / "play.html").is_file())
        self.assertNotIn("Hyperlane", (site / "index.html").read_text())
        self.assertFalse((site / "engines").exists())
        self.assertNotIn("../hyperlane/", (site / "games" / "hyper-remix" / "index.html").read_text())

    def test_npm_down_keeps_the_live_gallery(self):
        build = load(self.tmp / "arcade" / "arcade" / "build.py", "arcade_build_down")

        def down(url):
            raise OSError("network is unreachable")
        self.assertEqual(build.build(down), 75)  # the job waits and tries again; the last published gallery stays

    def test_the_play_frame_loads_its_engine_and_keeps_scripts_and_network_shut(self):
        import hashlib
        build = load(self.tmp / "arcade" / "arcade" / "build.py", "arcade_build_frame")
        spec = build.ENGINES["phaser"]
        js = b"var Phaser = {};"
        self.game("box-run", {**GOOD, "engine": "phaser"}, "new Phaser.Game({ canvas: Arcade.screen }); Arcade.over(0);")
        tar = fake_engine_tarball({"package/dist/phaser.min.js": js, "package/LICENSE.md": b"MIT"})
        with mock.patch.dict(spec, {"files": {"phaser.min.js": ["package/dist/phaser.min.js",
                                                                hashlib.sha256(js).hexdigest()]},
                                    "license": ["package/LICENSE.md", hashlib.sha256(b"MIT").hexdigest()]}), \
                mock.patch.object(build, "REPO", "o/arcade"), \
                mock.patch.object(build, "GH", "https://github.com/o/arcade"):
            self.assertEqual(build.build(lambda url: tar if "phaser" in url else build.download(url)), 0)
        site = self.tmp / "arcade" / "_site"
        play = (site / "games" / "box-run" / "play.html").read_text()
        self.assertLess(play.index('src="../../engines/phaser/phaser.min.js"'), play.index('src="../../kit.js"'))
        self.assertEqual((site / "engines" / "phaser" / "phaser.min.js").read_bytes(), js)
        self.assertIn("LICENSE.txt", [p.name for p in (site / "engines" / "phaser").iterdir()])
        for page in site.rglob("*.html"):
            html = page.read_text()
            self.assertNotIn("unsafe-eval", html, page)
            self.assertIn("script-src 'self'", html, page)
            if page.name == "play.html":
                self.assertIn("connect-src 'none'", html)
            else:
                self.assertNotIn("unsafe-inline", html, page)  # only the sandboxed frame lets engines style
        game = (site / "games" / "box-run" / "index.html").read_text()
        self.assertIn('sandbox="allow-scripts"', game)
        self.assertIn("frame-src 'self'", game)  # the frame cannot be sent to another site
        self.assertIn('id="share" class="share" hidden', game)
        self.assertIn('src="../../page.js"', game)
        self.assertIn("with Phaser", game)
        star = (site / "games" / "starhop" / "play.html").read_text()
        self.assertNotIn("engines/", star)  # a kit game loads no engine

    def test_pages_escape_everything_and_credit_the_requester(self):
        self.game("train-snake", {**GOOD, "about": '<img src=x onerror=alert(1)> "quoted"'})
        build = load(self.tmp / "arcade" / "arcade" / "build.py", "arcade_build")
        with mock.patch.object(build, "REPO", "o/arcade"), mock.patch.object(build, "GH", "https://github.com/o/arcade"):
            self.assertEqual(build.build(), 0)
        page = (self.tmp / "arcade" / "_site" / "games" / "train-snake" / "index.html").read_text()
        self.assertNotIn("<img src=x", page)
        self.assertIn('href="https://github.com/alice"', page)
        self.assertIn('href="https://github.com/o/arcade/issues/7"', page)
        self.assertIn("script-src 'self'", page)
        self.assertIn("remix=train-snake", page)
        index = (self.tmp / "arcade" / "_site" / "index.html").read_text()
        self.assertLess(index.index("Train Snake"), index.index("Starhop"))  # newest request first
        self.assertNotIn("each asked for in a GitHub issue", index)  # the demos were not
        demo = (self.tmp / "arcade" / "_site" / "games" / "starhop" / "index.html").read_text()
        self.assertIn("Built by the model <b>claude-opus-5-5</b>", demo)
        self.assertIn("Start from an idea", index)
        self.assertIn("idea=A+BBS+door+game", index)


    def test_votes_count_reactions_and_rank_models(self):
        votes = load(self.tmp / "arcade" / "arcade" / "votes.py", "arcade_votes")
        issues = [{"number": 7, "reactions": {"+1": 3, "heart": 1, "-1": 1}},
                  {"number": 8, "reactions": {"+1": 1}}, {"number": 9, "pull_request": {}, "reactions": {"+1": 9}},
                  {"number": 10, "reactions": "odd"}]
        self.assertEqual(votes.tally(issues, {7, 8, 9, 10}), {"7": 3, "8": 1, "10": 0})
        self.assertEqual(votes.tally(issues, {7}), {"7": 3})  # only issues a game was built from; no label needed
        self.game("train-snake", GOOD)
        self.game("quiet-one", {**GOOD, "title": "Quiet One", "issue": 8, "model": "artist"})
        data = self.tmp / "arcade" / "data"
        data.mkdir()
        (data / "votes.json").write_text(json.dumps({"votes": {"7": 3, "8": 1, "99": "x"}}))
        build = load(self.tmp / "arcade" / "arcade" / "build.py", "arcade_build2")
        self.assertEqual(build.build(), 0)
        index = (self.tmp / "arcade" / "_site" / "index.html").read_text()
        board = index[index.index('id="leaderboard"'):]
        self.assertLess(board.index("Train Snake"), board.index("Quiet One"))  # most loved first
        self.assertLess(board.index(">wild<"), board.index(">artist<"))  # more votes per game first
        game = (self.tmp / "arcade" / "_site" / "games" / "train-snake" / "index.html").read_text()
        self.assertIn("Vote with a", game)
        (data / "votes.json").write_text("not json")
        self.assertEqual(build.build(), 0)  # a broken votes file counts as no votes

class Tracker(unittest.TestCase):
    def setUp(self):
        self.lib = load(T / "tracker" / "track" / "lib.py", "tracker_lib")

    def test_the_demo_sources_load(self):
        self.assertGreaterEqual(len(self.lib.load()), 3)

    def test_readings(self):
        models = {"data": [{"id": "a", "pricing": {"prompt": "0", "completion": "0"}},
                           {"id": "b", "pricing": {"prompt": "0.1", "completion": "0"}}]}
        free = {"id": "f", "title": "F", "count": "data", "where": {"pricing.prompt": "0"}}
        self.assertEqual(self.lib.reading(free, models), 1.0)
        self.assertEqual(self.lib.reading({"id": "p", "title": "P", "value": "bitcoin.usd"}, {"bitcoin": {"usd": 5.5}}), 5.5)
        self.assertEqual(self.lib.reading({"id": "s", "title": "S", "github_stars": "o/r"}, {"stargazers_count": 3}), 3.0)
        with self.assertRaises(self.lib.SourceError):
            self.lib.reading({"id": "p", "title": "P", "value": "a.b"}, {"a": {"b": True}})

    def test_alerts_fire_on_crossing_and_moves(self):
        s = {"title": "BTC", "unit": "USD", "alert": {"above": 100, "change_pct": 5}}
        self.assertEqual(len(self.lib.alerts(s, 99, 101)), 1)
        self.assertEqual(self.lib.alerts(s, 101, 102), [])
        self.assertIn("fell 10.0%", self.lib.alerts({**s, "alert": {"change_pct": 5}}, 100, 90)[0])

    def test_bad_sources_are_refused(self):
        for body in ('[[series]]\nid = "x"\ntitle = "t"\nurl = "http://insecure"\nvalue = "a"',
                     '[[series]]\nid = "x"\ntitle = "t"\ngithub_stars = "o/r"\nvalue = "a"',
                     '[[series]]\nid = "X Y"\ntitle = "t"\ngithub_stars = "o/r"'):
            with self.subTest(body=body), tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
                f.write(body)
                f.flush()
                with self.assertRaises(self.lib.SourceError):
                    self.lib.load(Path(f.name))


    def test_a_sum_adds_a_field_over_a_list_or_its_top_items(self):
        doc = {"chains": [{"name": "a", "tvl": 5}, {"name": "b", "tvl": 50}, {"name": "c", "tvl": "x"},
                          {"name": "d", "tvl": 20}, {"name": "e"}]}
        self.assertEqual(self.lib.reading({"id": "t", "title": "T", "sum": "chains", "field": "tvl"}, doc), 75.0)
        self.assertEqual(self.lib.reading({"id": "t", "title": "T", "sum": "chains", "field": "tvl", "top": 2}, doc), 70.0)
        where = {"id": "t", "title": "T", "sum": "chains", "field": "tvl", "where": {"name": "d"}}
        self.assertEqual(self.lib.reading(where, doc), 20.0)
        with self.assertRaises(self.lib.SourceError):  # nothing to add up is an error, not a zero on the chart
            self.lib.reading({"id": "t", "title": "T", "sum": "chains", "field": "nope"}, doc)
        for body in ('[[series]]\nid = "x"\ntitle = "t"\nurl = "https://a.example"\nsum = "a"',
                     '[[series]]\nid = "x"\ntitle = "t"\nurl = "https://a.example"\nsum = "a"\nfield = "b"\ntop = 0',
                     '[[series]]\nid = "x"\ntitle = "t"\nurl = "https://a.example"\nvalue = "a"\nfield = "b"'):
            with self.subTest(body=body), tempfile.NamedTemporaryFile("w", suffix=".toml") as f:
                f.write(body)
                f.flush()
                with self.assertRaises(self.lib.SourceError):
                    self.lib.load(Path(f.name))

    def test_the_onchain_pulse_is_keyless_and_sourced(self):
        ids = {s["id"]: s for s in self.lib.load()}
        for sid, host in (("stablecoin-supply", "https://stablecoins.llama.fi/"), ("top5-chain-tvl", "https://api.llama.fi/"),
                          ("top5-protocol-fees", "https://api.llama.fi/")):
            self.assertTrue(ids[sid]["url"].startswith(host), sid)
        readme = (T / "tracker" / "README.md").read_text()
        self.assertIn("AI × Onchain pulse", readme)
        for url in ("api.llama.fi/v2/chains", "stablecoins.llama.fi/stablecoins", "api.llama.fi/overview/fees"):
            self.assertIn(url, readme)

    def test_the_warehouse_recipe_needs_its_secret_and_passes_values_as_variables(self):
        import subprocess
        sh = (T / "tracker" / "track" / "warehouse.sh").read_text()
        self.assertIn("-v id=\"$id\" -v at=\"$at\" -v value=\"$value\"", sh)
        self.assertIn("values (:'id', :'at', :'value')", sh)
        r = subprocess.run(["sh", str(T / "tracker" / "track" / "warehouse.sh")], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin"}, cwd=tempfile.mkdtemp())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("DATABASE_URL", r.stderr)
        toml = (T / "tracker" / "pivotal.toml").read_text()
        for line in ('# [jobs.warehouse]', '# run = "sh track/warehouse.sh"', '# secrets = ["DATABASE_URL"]',
                     '# image = "postgres@sha256:'):
            self.assertIn(line, toml)
        self.assertIn("## 🗄 Copy the readings into any PostgreSQL", (T / "tracker" / "README.md").read_text())

    def test_every_database_job_takes_one_postgres_url_from_any_provider(self):
        for toml in sorted(T.glob("*/pivotal.toml")):
            text = toml.read_text()
            self.assertNotRegex(text, r"SUPABASE_DB_URL|AIVEN_DATABASE_URL", toml.parent.name)
            if "postgres@sha256:" in text:
                self.assertIn('# secrets = ["DATABASE_URL"]', text, toml.parent.name)
        for sh in [*T.glob("*/db/migrate.sh"), T / "tracker" / "track" / "warehouse.sh"]:
            self.assertRegex(sh.read_text(), r'url="\$\{DATABASE_URL:\?', sh)
        guide = (ROOT / "docs" / "guide.md").read_text()
        self.assertIn("## 🗄 Any PostgreSQL", guide)
        for word in ("Supabase", "Aiven", "Shared pooler", "Quick connect"):
            self.assertIn(word, guide)
        for folder in ("piv", "tracker"):
            self.assertRegex((T / folder / "README.md").read_text(), r"docs/guide\.md#-any-postgresql", folder)

class Review(unittest.TestCase):
    """The 2026-12-13 review of the templates: each test reproduces one finding."""

    def test_a_concept_links_to_a_source_page_that_exists(self):
        import re
        import subprocess
        import sys
        tmp = Path(tempfile.mkdtemp())
        shutil.copytree(T / "kb", tmp / "kb", ignore=shutil.ignore_patterns("_site", "__pycache__"))
        with (tmp / "kb" / "kb" / "concepts" / "verbatim-quotes.md").open("a") as f:
            f.write("\n- [Demo](../sources/DEMO0000001.md)\n")  # as curate links each idea to its videos
        subprocess.run([sys.executable, str(tmp / "kb" / "kb" / "scripts" / "build_site.py")], cwd=tmp / "kb",
                       check=True, capture_output=True)
        site = tmp / "kb" / "_site"
        pages = list(site.rglob("*.html"))
        hrefs = {(p, h) for p in pages for h in re.findall(r'href="(\.\./[^"#?]+\.html)"', p.read_text())}
        self.assertTrue(any("source" in h for _, h in hrefs))
        for page, href in hrefs:
            self.assertTrue((page.parent / href).resolve().is_file(), f"{page.relative_to(site)} -> {href}")

    def test_one_bad_channel_leaves_the_others_and_the_backfill(self):
        import io
        import urllib.error
        tmp = Path(tempfile.mkdtemp())
        (tmp / "channels.txt").write_text("UCaaaaaaaaaaaaaaaaaaaaaa\nUCbbbbbbbbbbbbbbbbbbbbbb\n")
        (tmp / "backfill.txt").write_text("https://www.youtube.com/watch?v=abcdefghijk\n")
        feed = load(T / "kb" / "kb" / "scripts" / "feed.py", "kb_feed")
        got = []

        def gone(url, timeout=0):
            if "UCbbb" in url:
                return io.BytesIO(b'<feed xmlns="http://www.w3.org/2005/Atom"><title>B</title></feed>')
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())
        with mock.patch.object(feed, "ROOT", tmp), mock.patch.object(feed.urllib.request, "urlopen", gone), \
                mock.patch.object(feed, "out", lambda name, rows: got.extend(rows)), \
                mock.patch.object(feed, "raw_path", lambda vid: tmp / "none" / vid):
            self.assertEqual(feed.main(), 0)
        self.assertEqual([r["id"] for r in got], ["abcdefghijk"])

    def test_every_channel_failing_waits(self):
        import urllib.error
        tmp = Path(tempfile.mkdtemp())
        (tmp / "channels.txt").write_text("UCaaaaaaaaaaaaaaaaaaaaaa\nUCbbbbbbbbbbbbbbbbbbbbbb\n")
        feed = load(T / "kb" / "kb" / "scripts" / "feed.py", "kb_feed")
        got = []

        def down(url, timeout=0):
            raise urllib.error.URLError("network is unreachable")
        with mock.patch.object(feed, "ROOT", tmp), mock.patch.object(feed.urllib.request, "urlopen", down), \
                mock.patch.object(feed, "out", lambda name, rows: got.extend(rows)), \
                mock.patch.object(feed, "raw_path", lambda vid: tmp / "none" / vid):
            self.assertEqual(feed.main(), 75)  # nobody to blame but the network: later
        self.assertEqual(got, [])

    def test_a_topic_cannot_add_lines_to_a_source_page(self):
        extract = load(T / "kb" / "kb" / "scripts" / "extract.py", "kb_extract")
        rows = [(5, "Today we talk about fair value gaps,")]
        ans = {"summary": "S", "topics": ['ok\n- [00:00:01](x) "not in the transcript"'],
               "quotes": [{"text": "Today we talk about fair value gaps", "why": "intro"}]}
        page = extract.page({"id": "abcdefghijk", "title": "T", "url": "https://www.youtube.com/watch?v=abcdefghijk"},
                            ans, rows)
        self.assertNotIn("\n- [00:00:01](x)", page)

    def test_the_generated_block_is_checked_too(self):
        c = load(T / "awesome" / "awesome" / "check.py", "awesome_check2")
        readme = (T / "awesome" / "README.md").read_text()
        start, end = c.START, c.END
        for bad in ("<img src=x onerror=alert(1)>", "- [bad](javascript:alert(1)) lowercase"):
            text = readme.split(start)[0] + start + "\n" + bad + "\n" + end + readme.split(end)[1]
            self.assertTrue(c.problems(text), bad)
        good = "- [a/b](https://github.com/a/b) - Thing. ★ 2 `agent`"
        self.assertEqual(c.problems(readme.split(start)[0] + start + "\n" + good + "\n" + end + readme.split(end)[1]), [])

    def test_a_draft_must_be_named_for_its_day(self):
        check = load(T / "social" / "scripts" / "check_post.py", "social_check2")
        d = Path(tempfile.mkdtemp())
        (d / "tomorrow.md").write_text("fine")
        (d / "2026-12-14.txt").write_text("fine")
        (d / "2026-12-15.md").write_text("fine")
        (d / ".gitkeep").write_text("")
        self.assertEqual(len(check.problems(d)), 2)

    def test_the_now_line_waits_for_the_profile_data(self):
        check = load(T / "profile" / "profile" / "check.py", "profile_check2")
        tmp = Path(tempfile.mkdtemp())
        (tmp / "profile").mkdir()
        (tmp / "profile" / "now.md").write_text("Building a game about trains.")
        self.assertTrue(check.main(tmp))
        (tmp / "data").mkdir()
        (tmp / "data" / "profile.json").write_text("{}")
        self.assertFalse(check.main(tmp))

    def test_votes_reach_old_games(self):
        import io
        votes = load(T / "arcade" / "arcade" / "votes.py", "arcade_votes2")
        pages = [[{"number": n, "reactions": {"+1": 1}} for n in range(1000 - 100 * k, 900 - 100 * k, -1)] for k in range(9)]
        seen = []

        def fake(req, timeout=0):
            page = int(req.full_url.rsplit("page=", 1)[1])
            seen.append(page)
            return io.BytesIO(json.dumps(pages[page - 1]).encode())
        with mock.patch.object(votes.urllib.request, "urlopen", fake):
            got = votes.tally(votes.fetch("o/r", {950, 205}), {950, 205})
        self.assertEqual(got, {"950": 1, "205": 1})
        self.assertEqual(seen, list(range(1, 9)))

    def test_a_game_without_a_requester_names_none(self):
        build = load(T / "arcade" / "arcade" / "build.py", "arcade_build2")
        meta = json.loads((T / "arcade" / "games" / "starhop" / "game.json").read_text())
        self.assertEqual(meta["issue"], 0)
        self.assertNotIn("Asked for by @", build.game_page("starhop", meta))


class Awesome(unittest.TestCase):
    def setUp(self):
        self.d = load(T / "awesome" / "awesome" / "discover.py", "awesome_discover")
        self.c = load(T / "awesome" / "awesome" / "check.py", "awesome_check")

    def test_the_site_shows_bold_and_keeps_a_badge_inside_a_code_block(self):
        b = load(T / "awesome" / "awesome" / "build.py", "awesome_build")
        md = ("**[Browse](https://x.example/)** and **<b>bold</b>**\n\n[![Badge](https://img/b)](https://x/)\n\n"
              "```markdown\n[![Made](https://img/b)](https://x/)\n```\n")
        html = b.markdown(md)
        self.assertIn('<strong><a href="https://x.example/">Browse</a></strong>', html)
        self.assertIn("<strong>&lt;b&gt;bold&lt;/b&gt;</strong>", html)
        self.assertNotIn("**", html)
        self.assertIn("<pre><code>[![Made](https://img/b)](https://x/)</code></pre>", html)
        self.assertNotIn("https://img/b)](https://x/)</p>", html)  # a badge outside code is still dropped

    def test_a_listed_repo_needs_a_pivotal_toml_and_gets_clean_text(self):
        toml = b'[jobs.a]\nagent = "omp"\nissue = "x"\n[jobs.b]\nrun = "x"\npages = "_site"\n'
        repo = {"full_name": "alice/arcade", "description": "Games [click](javascript:x) <b>now</b>",
                "stargazers_count": 5, "homepage": "https://alice.github.io/arcade/"}
        with mock.patch.object(self.d, "get", return_value=toml):
            e = self.d.entry(repo, set())
        self.assertEqual(e["features"], ["agent", "issues", "pages"])
        self.assertNotIn("[", e["description"])
        self.assertNotIn("<", e["description"])
        self.assertIsNone(self.d.entry({**repo, "full_name": "evil/x"}, {"evil/x"}))

    def test_only_a_404_means_not_pivotal_and_a_site_is_listed_only_when_it_answers(self):
        import io
        import urllib.error
        repo = {"full_name": "alice/arcade", "homepage": "https://alice.github.io/arcade/"}

        def answer(toml_error=None, site_error=None):
            def get(url, limit=0):
                err = toml_error if "pivotal.toml" in url else site_error
                if err:
                    raise err
                return b'[jobs.a]\nrun = "x"\n'
            return get
        nf = urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO())
        with mock.patch.object(self.d, "get", answer(toml_error=nf)):
            self.assertIsNone(self.d.entry(repo, set()))
        with mock.patch.object(self.d, "get", answer(toml_error=urllib.error.URLError("down"))):
            with self.assertRaises(OSError):
                self.d.entry(repo, set())
        with mock.patch.object(self.d, "get", answer(site_error=nf)):
            self.assertEqual(self.d.entry(repo, set())["site"], "")
        with mock.patch.object(self.d, "get", answer()):
            self.assertEqual(self.d.entry(repo, set())["site"], "https://alice.github.io/arcade/")

    def test_a_network_error_leaves_the_readme_unchanged(self):
        import urllib.error
        before = (T / "awesome" / "README.md").read_text()
        with mock.patch.object(self.d, "get", side_effect=urllib.error.URLError("rate limited")):
            self.assertEqual(self.d.main(), 75)
        self.assertEqual((T / "awesome" / "README.md").read_text(), before)

    def test_the_generated_block_replaces_only_its_markers_and_the_readme_stays_valid(self):
        readme = (T / "awesome" / "README.md").read_text()
        block = self.d.markdown([{"repo": "a/b", "description": "Thing", "stars": 2, "site": "", "jobs": 1,
                                  "features": ["agent"]}])
        out = self.d.splice(readme, block)
        self.assertIn("- [a/b](https://github.com/a/b) - Thing. ★ 2 `agent`", out)
        self.assertEqual(out.split(self.d.START)[0], readme.split(self.d.START)[0])
        self.assertEqual(self.c.problems(out), [])

    def test_the_list_check_refuses_bad_entries(self):
        readme = (T / "awesome" / "README.md").read_text()
        self.assertEqual(self.c.problems(readme), [])
        dup = readme.replace("## Recipes\n", "## Recipes\n\n- [Again](https://github.com/anthropics/skills) - Twice.\n")
        self.assertTrue(any("twice" in p for p in self.c.problems(dup)))
        bad = readme.replace("## Recipes\n", "## Recipes\n\n- [X](http://x.y) - insecure\n")
        self.assertTrue(self.c.problems(bad))


if __name__ == "__main__":
    unittest.main()


class Social(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.post = load(T / "social" / "scripts" / "post.py", "social_post")
        self.check = load(T / "social" / "scripts" / "check_post.py", "social_check")

    def test_one_post_per_run_so_a_failure_never_loses_the_record_of_one_already_posted(self):
        drafts, sent = self.tmp / "drafts", self.tmp / "sent"
        drafts.mkdir()
        for day in ("2026-12-01", "2026-12-02", "2026-12-30"):
            (drafts / f"{day}.md").write_text(f"post for {day}")
        calls = []

        def fake(method, body, token=""):
            calls.append(method)
            return {"did": "did:x", "accessJwt": "j"} if method.endswith("createSession") else {"uri": "at://1"}
        with mock.patch.object(self.post, "call", fake), mock.patch.object(self.post, "existing", lambda *a: None):
            self.assertEqual(self.post.post_next(drafts, sent, "2026-12-10", "h", "p"), "2026-12-01.md")
            self.assertEqual(self.post.post_next(drafts, sent, "2026-12-10", "h", "p"), "2026-12-02.md")
            self.assertIsNone(self.post.post_next(drafts, sent, "2026-12-10", "h", "p"))  # the 30th is not due
        self.assertEqual(calls.count("com.atproto.repo.createRecord"), 2)
        self.assertEqual(sorted(p.name for p in sent.iterdir()), ["2026-12-01.json", "2026-12-02.json"])

    def test_drafts_are_checked(self):
        d = self.tmp / "d"
        d.mkdir()
        (d / "2026-12-01.md").write_text("fine")
        (d / "2026-12-02.md").write_text("x" * 301)
        (d / "2026-12-03.md").write_text("")
        self.assertEqual(len(self.check.problems(d)), 2)


class Profile(unittest.TestCase):
    """The profile template: GitHub's answers become a profile README; text from GitHub cannot add markup."""

    def setUp(self):
        import datetime as dt
        self.up = load(T / "profile" / "profile" / "update.py", "profile_update")
        self.today = dt.date(2026, 12, 13)
        user = {"name": "Ada <b>L</b>", "bio": "Builds [things](javascript:x) | ![i](http://x/i.png)"}
        repos = [{"name": "engine", "description": "A <script>x</script> | table breaker", "language": "Python",
                  "stargazers_count": 1200, "pushed_at": "2026-12-12T00:00:00Z"},
                 {"name": "old", "description": None, "language": None, "stargazers_count": 3,
                  "pushed_at": "2026-01-01T00:00:00Z"},
                 {"name": "fork", "fork": True, "stargazers_count": 999, "pushed_at": "2026-12-13T00:00:00Z"},
                 {"name": "ada", "stargazers_count": 5, "pushed_at": "2026-12-13T00:00:00Z"},  # the profile repo
                 {"name": "../evil", "stargazers_count": 1}, "junk"]
        events = [{"type": "PushEvent", "created_at": "2026-12-13T10:00:00Z"},
                  {"type": "PushEvent", "created_at": "2026-12-12T10:00:00Z"},
                  {"type": "PullRequestEvent", "created_at": "2026-12-01T10:00:00Z"},
                  {"type": "PushEvent", "created_at": "2026-10-01T10:00:00Z"}, {"created_at": None}]
        self.data = self.up.summarize("ada", user, repos, events, self.today)

    def test_summary_keeps_own_repos_and_the_window(self):
        d = self.data
        self.assertEqual([r["name"] for r in d["latest"]], ["engine", "old"])
        self.assertEqual((d["stars"], d["repos"], d["languages"]), (1203, 2, ["Python"]))
        self.assertEqual((sum(d["days"]), d["pushes"], d["pull_requests"], d["days"][-1]), (3, 2, 1, 1))

    def test_text_from_github_shows_as_typed(self):
        page = self.up.render(self.data, "### Hi, I'm {name}\n\n{bio}\n", "Shipping a <i>thing</i>", False, self.today)
        for raw in ("<b>L", "<script>", "](javascript", "![i]", "<i>thing"):
            self.assertNotIn(raw, page)
        self.assertIn("A \\<script\\>x\\</script\\> \\| table breaker · Python | 1,200 |", page)
        self.assertIn("[**engine**](https://github.com/ada/engine)", page)
        self.assertIn("> 🗒️ **Now:** Shipping a \\<i\\>thing\\</i\\>", page)
        self.assertIn("Updated 2026-12-13", page)
        self.assertIn("**3** public events in the last 14 days: 2 pushes, 1 pull request\n", page)

    def test_the_picture_is_drawn_from_the_same_facts(self):
        import xml.etree.ElementTree as ET
        svg = self.up.picture(self.data, self.today)
        ET.fromstring(svg)
        self.assertNotIn("<b>L", svg)
        self.assertIn("1,203", svg)
        self.assertEqual(svg.count('class="day"'), 14)
        self.assertIn('<img src="data/profile.svg" width="480"', self.up.render(self.data, "{name}", "", False, self.today))
        ET.fromstring(self.up.picture({**self.data, "days": [0] * 14, "languages": []}, self.today))

    def test_the_setup_is_folded_on_a_profile_and_open_elsewhere(self):
        on_profile = self.up.render(self.data, "{name}", "", False, self.today)
        on_template = self.up.render(self.data, "{name}", "", True, self.today)
        self.assertNotIn("<details", on_profile)  # a person's profile carries one credit line, not our instructions
        self.assertNotIn("Star Pivotal", on_profile)
        self.assertEqual(on_profile.count("pivotal-profile"), 1)
        self.assertIn("<details open><summary>", on_template)
        self.assertIn("keeps itself up to date**", on_template)
        self.assertIn("https://github.com/0xctx/pivotal-profile", on_profile)  # every profile links back

    def test_the_shipped_readme_is_the_page_before_the_first_run(self):
        self.assertEqual((T / "profile" / "README.md").read_text(), self.up.render(None, "", "", True))

    def test_the_now_line_is_checked(self):
        check = load(T / "profile" / "profile" / "check.py", "profile_check")
        self.assertEqual(check.problems("Building a tiny sync engine and a game about trains."), [])
        self.assertEqual(len(check.problems("x" * 281)), 1)
        for bad in ("see https://x.io", "a [link](y)", "", "**bold**"):
            with self.subTest(bad):
                self.assertTrue(check.problems(bad))


class SharedLook(unittest.TestCase):
    """E: every page a template builds links the engine's pivotal.css (which the run copies into the site root),
    shows the "runs itself" badge and the footer link to Pivotal, and has no inline style or script."""

    BUILDERS = {"arcade": "arcade/build.py", "tracker": "track/build.py", "kb": "kb/scripts/build_site.py",
                "awesome": "awesome/build.py", "piv": "scripts/build.py",
                "audit": "scripts/build_site.py", "lab": "scripts/build_site.py"}

    def test_every_built_page(self):
        import subprocess
        import sys
        for name, script in self.BUILDERS.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                repo = Path(d) / name
                shutil.copytree(T / name, repo)
                shutil.rmtree(repo / "games" / "hyperlane", ignore_errors=True)  # its engine would need the network
                env = {**os.environ, "ARCADE_ENGINE_CACHE": d}  # the arcade's engines: none here, so no network
                r = subprocess.run([sys.executable, str(repo / script)], cwd=repo, capture_output=True, text=True,
                                   timeout=120, env=env)
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                site = repo / "_site"
                pages = sorted(site.rglob("*.html"))
                self.assertTrue(pages)
                for page in pages:
                    html = page.read_text()
                    depth = len(page.relative_to(site).parts) - 1
                    where = f"{name}/{page.relative_to(site)}"
                    self.assertIn(f'<link rel="stylesheet" href="{"../" * depth}pivotal.css">', html, where)
                    if '<body class="play"' not in html:  # an arcade game's canvas, framed inside its page
                        self.assertIn('<span class="badge">⚡ runs itself</span>', html, where)
                        self.assertRegex(html, r'<footer class="pv-foot">.*made with Pivotal.*'
                                               r'href="https://github.com/0xctx/pivotal">⭐ 0xctx/pivotal</a>', where)
                    self.assertNotIn("<style", html, where)
                    self.assertNotRegex(html, r"\sstyle=", where)
                    for tag in re.findall(r"<script\b[^>]*>", html):
                        self.assertTrue("src=" in tag or 'type="application/json"' in tag, f"{where}: {tag}")
                    self.assertIn("style-src 'self'", html, where)

    def test_the_starter_readme_page_uses_the_repo_template(self):
        page = (T / "starter" / "site" / "readme.html").read_text()
        self.assertIn('<link rel="stylesheet" href="pivotal.css">', page)
        self.assertIn('<span class="badge">⚡ runs itself</span>', page)
        self.assertIn('href="https://github.com/0xctx/pivotal">⭐ 0xctx/pivotal</a>', page)
        self.assertIn("style-src 'self'", page)
        self.assertNotIn("<style", page)
        self.assertNotIn("<script", page)
        toml = (T / "starter" / "pivotal.toml").read_text()
        self.assertEqual(toml.count("--template site/readme.html"), 1)
        self.assertEqual(toml.count("-s --columns 100000"), 1)
        self.assertNotIn("unsafe-inline", toml)


class Starter(unittest.TestCase):
    """The starter's first minute needs no key, one key runs the rest, and the migration script (issue-to-pr's) refuses
    what it must before it connects."""

    def setUp(self):
        from helpers import PINS
        from pivotal import spec
        self.sp = spec.load(T / "starter" / "pivotal.toml", PINS)

    def test_the_first_push_runs_hello_stats_and_the_site_with_no_key(self):
        from pivotal import plan, state
        from pivotal import run as runmod
        created = {"ref": "refs/heads/main", "repository": {"default_branch": "main"}, "created": True,
                   "before": "0" * 40, "commits": [{"id": "a"}]}
        legs, _ = plan.plan(self.sp, state.empty(), "push", created, {}, lambda _login: "admin")
        jobs = {leg["job"] for leg in legs}
        self.assertLessEqual({"doctor", "hello", "stats", "readme-site"}, jobs)
        for name in ("hello", "stats", "readme-site"):
            self.assertEqual(runmod.missing_secrets(self.sp["jobs"][name], self.sp, {}), [], name)
        self.assertEqual(self.sp["jobs"]["stats"]["net"], "none")
        self.assertTrue(self.sp["jobs"]["stats"].get("every"))

    def test_big_work_lives_in_piv_now(self):
        self.assertNotIn("epic", self.sp["jobs"])
        self.assertFalse((T / "starter" / ".github" / "ISSUE_TEMPLATE" / "epic.yml").exists())
        readme = (T / "starter" / "README.md").read_text()
        self.assertIn("https://github.com/0xctx/pivotal-issue-to-pr", readme)
        for name in self.sp["jobs"]:  # every job that needs a key says so where it is defined
            if name not in ("hello", "stats", "readme-site"):
                block = (T / "starter" / "pivotal.toml").read_text().split(f"[jobs.{name}]")[0].rsplit("\n\n", 1)[-1]
                self.assertIn("needs", block.lower(), name)

    def test_stats_counts_files_and_lines_by_kind(self):
        d = Path(tempfile.mkdtemp())
        (d / "a.py").write_text("x = 1\ny = 2\n")
        (d / "docs").mkdir()
        (d / "docs" / "b.md").write_text("# hi\n")
        (d / ".git").mkdir()
        (d / ".git" / "HEAD").write_text("ref\n")
        mod = load(T / "starter" / "scripts" / "stats.py", "stats")
        rows = mod.count(d)
        self.assertEqual(rows, {".py": [1, 2], ".md": [1, 1]})
        page = mod.render(rows, "2026-12-17")
        self.assertIn("| `.py` | 1 | 2 |", page)
        self.assertIn("2026-12-17", page)

    def test_one_model_key_sets_up_every_job(self):
        # a stranger's first inbox: with Cloudflare's or Gemini's key added, nothing here still asks for a secret
        from pivotal import run as runmod
        for keys in ({"CLOUDFLARE_AI_API_KEY": "k", "CLOUDFLARE_ACCOUNT_ID": "a"}, {"GEMINI_API_KEY": "k"}):
            for name, job in self.sp["jobs"].items():
                self.assertEqual(runmod.missing_secrets(job, self.sp, keys), [], name)

    def test_migrate_refuses_before_it_connects(self):
        import subprocess
        for name, body in (("0001_x.sql", "select 1;\n\\! id\n"), ("0001_x.sql", "  \\copy t from 'f'\n"),
                           ("0001_x.sql", "create table t (i int);\ncommit;\n"), ("0001 x.sql", "select 1;\n")):
            d = Path(tempfile.mkdtemp())
            (d / "db" / "migrations").mkdir(parents=True)
            shutil.copy(T / "piv" / "db" / "migrate.sh", d / "db")
            (d / "db" / "migrations" / name).write_text(body)
            r = subprocess.run(["sh", "db/migrate.sh"], cwd=d, capture_output=True, text=True,
                               env={"PATH": "/usr/bin:/bin", "DATABASE_URL": "postgresql://nobody@127.0.0.1:1/x"})
            self.assertEqual(r.returncode, 1, (name, body, r.stderr))
            self.assertIn("refused:", r.stderr)
            self.assertNotIn("psql", r.stderr.replace("a psql command", ""))  # it never got as far as connecting

    def test_a_shipped_migration_passes_the_checks(self):
        files = sorted((T / "piv" / "db" / "migrations").glob("*.sql"))
        self.assertTrue(files)
        for f in files:
            self.assertNotRegex(f.read_text(), r"(?m)^\s*\\")


PIV = T / "piv"
GOOD_PRD = """# A guestbook that shows who visited

## Who

People who open the demo page after watching the video.

## The one problem

They cannot leave a short note that the next visitor sees.

## Later

- Avatars: nobody who signs a guestbook misses one.

## Done when

- A note typed in the form shows at the top of the list.
"""


def piv_copy() -> Path:
    """A copy of the piv template in a temp folder, as verify sees it."""
    d = Path(tempfile.mkdtemp()) / "piv"
    shutil.copytree(PIV, d, ignore=shutil.ignore_patterns("__pycache__", "_site"))
    return d


class Piv(unittest.TestCase):
    """pivotal-issue-to-pr: a focused PRD, a planned build in tickets checked by validate.sh, a weekly learn, a guestbook."""

    def setUp(self):
        from helpers import PINS
        from pivotal import spec
        self.spec = spec
        self.sp = spec.load(PIV / "pivotal.toml", PINS)

    def test_the_jobs_are_wired_as_the_plan_says(self):
        jobs, spec = self.sp["jobs"], self.spec
        self.assertEqual(jobs["prd"]["issue"], "prd")
        self.assertEqual(jobs["prd"]["writes"], ["docs/prd/**"])
        piv = jobs["piv"]
        self.assertEqual((piv["issue"], piv["tickets"], piv["cross"], piv["verify"]), ("piv", 4, True, "sh scripts/validate.sh"))
        self.assertTrue(piv["image"].startswith("mcr.microsoft.com/playwright/python@sha256:"))
        self.assertEqual(spec.cross_problem(piv, self.sp["router"]["combos"]), "")
        learn = jobs["learn"]
        self.assertEqual(learn["every"], "7d")
        self.assertTrue(any(spec.match(g, "AGENTS.md") for g in learn["writes"]))
        self.assertTrue(any(spec.match(g, "skills/learn/SKILL.md") for g in learn["writes"]))
        for name, job in jobs.items():  # nothing that builds may weaken its own check
            if job["kind"] == "agent":
                self.assertFalse(any(spec.match(g, "scripts/validate.sh") for g in job["writes"]), name)
        self.assertEqual(jobs["site"]["pages"], "_site")

    def test_the_first_push_publishes_the_page_with_no_key(self):
        from pivotal import plan, state
        from pivotal import run as runmod
        created = {"ref": "refs/heads/main", "repository": {"default_branch": "main"}, "created": True,
                   "before": "0" * 40, "commits": [{"id": "a"}]}
        legs, _ = plan.plan(self.sp, state.empty(), "push", created, {}, lambda _login: "admin")
        self.assertIn("site", {leg["job"] for leg in legs})
        self.assertEqual(runmod.missing_secrets(self.sp["jobs"]["site"], self.sp, {}), [])

    def test_a_prd_starts_with_who_the_one_problem_and_later(self):
        mod = load(PIV / "scripts" / "check_prd.py", "check_prd")
        self.assertEqual(mod.problems(GOOD_PRD), [])
        self.assertTrue(mod.problems(GOOD_PRD.replace("## Later", "## Someday")))
        swapped = GOOD_PRD.replace("## Who", "## X").replace("## The one problem", "## Who").replace("## X", "## The one problem")
        self.assertTrue(mod.problems(swapped))
        self.assertTrue(mod.problems(GOOD_PRD.replace("- Avatars", "Avatars")))  # Later holds bullets only
        self.assertTrue(mod.problems(GOOD_PRD + "\n".join(["line"] * 200)))

    def test_the_build_puts_only_a_matching_supabase_address_in_the_page_policy(self):
        mod = load(PIV / "scripts" / "build.py", "build")
        page = (PIV / "site" / "index.html").read_text()
        html, conf = mod.render(page, {"supabase_url": "", "publishable_key": ""})
        self.assertIn("connect-src 'self';", html)
        self.assertEqual(json.loads(conf.split("=", 1)[1].rstrip(";\n")), {"url": "", "key": ""})
        good = {"supabase_url": "https://abcdefghij0123456789.supabase.co", "publishable_key": "sb_publishable_" + "x1" * 12}
        html, conf = mod.render(page, good)
        self.assertIn("connect-src 'self' https://abcdefghij0123456789.supabase.co;", html)
        self.assertIn("script-src 'self'", html)
        for bad in ({**good, "supabase_url": "https://ABCDEFGHIJ0123456789.supabase.co"},
                    {**good, "supabase_url": "https://abcdefghij0123456789.supabase.co.evil.example"},
                    {**good, "supabase_url": "https://short.supabase.co"},
                    {**good, "publishable_key": "sb_secret_" + "x1" * 12},
                    {**good, "publishable_key": 'sb_publishable_x"; alert(1)'}):
            with self.assertRaises(SystemExit):
                mod.render(page, bad)

    def test_the_page_never_writes_html_from_data(self):
        mod = load(PIV / "scripts" / "check_site.py", "check_site")
        self.assertEqual(mod.problems(PIV / "site"), [])
        d = piv_copy()
        (d / "site" / "app.js").write_text((d / "site" / "app.js").read_text() + "\nrows.innerHTML = name;\n")
        self.assertTrue(mod.problems(d / "site"))
        d = piv_copy()
        page = (d / "site" / "index.html").read_text()
        (d / "site" / "index.html").write_text(page.replace("</body>", "<script>x()</script></body>"))
        self.assertTrue(mod.problems(d / "site"))

    def test_the_sql_advice_names_risky_statements_and_never_fails(self):
        mod = load(PIV / "scripts" / "sql_lint.py", "sql_lint")
        sql = ("drop table guestbook;\nalter table t disable row level security;\ngrant all on t to\nauthenticated, anon;\n"
               "create function f() returns int language sql security definer as $$ select 1 $$;\ntruncate t;\n")
        self.assertEqual(len(mod.advice(sql)), 5)
        self.assertEqual(mod.advice((PIV / "db" / "migrations" / "0001_guestbook.sql").read_text()), [])

    def test_validate_passes_on_the_template_and_fails_on_a_planted_defect(self):
        import subprocess
        env = {"PATH": "/usr/bin:/bin", "HOME": tempfile.mkdtemp(), "PIVOTAL_EVIDENCE": tempfile.mkdtemp(),
               "PIVOTAL_NO_BROWSER": "1"}
        r = subprocess.run(["sh", "scripts/validate.sh"], cwd=piv_copy(), capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = piv_copy()
        (d / "site" / "app.js").write_text((d / "site" / "app.js").read_text().replace("textContent", "innerHTML"))
        r = subprocess.run(["sh", "scripts/validate.sh"], cwd=d, capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)

    def test_db_health_does_one_read_and_waits_quietly_when_not_set_up(self):
        mod = load(PIV / "scripts" / "db_health.py", "db_health")
        self.assertEqual(mod.check({"supabase_url": "", "publishable_key": ""}, None), (0, mod.NOT_SET))
        seen = []

        def fetch(url, headers):
            seen.append((url, headers))
            return 200
        conf = {"supabase_url": "https://abcdefghij0123456789.supabase.co", "publishable_key": "sb_publishable_k"}
        self.assertEqual(mod.check(conf, fetch)[0], 0)
        self.assertEqual(seen[0][0], "https://abcdefghij0123456789.supabase.co/rest/v1/guestbook?select=id&limit=1")
        self.assertEqual(seen[0][1]["apikey"], "sb_publishable_k")
        self.assertEqual(mod.check(conf, lambda u, h: 503)[0], 1)

    def test_skills_are_pivotals_own(self):
        # the owner's rule (2026-12-18): no third-party credits or quotes in the templates; the skills are
        # independent rewrites (no 8-word run shared with any public skill set they were compared against)
        for name in ("one-problem-prd", "prime", "plan", "validate", "learn"):
            text = (PIV / "skills" / name / "SKILL.md").read_text()
            self.assertRegex(text, rf"(?s)^---\nname: {name}\ndescription: .+\n---\n")
            self.assertNotRegex(text, r"(?i)rewritten for pivotal from|\bcredits?\b")
        readme = (PIV / "README.md").read_text()
        self.assertIn("label the issue `piv`", readme)
        for f in (PIV / "README.md", T / "kb" / "kb" / "SCHEMA.md"):
            self.assertNotRegex(f.read_text(), r"(?i)rewritten for pivotal from|## .*credits|channel kb uses", f)

    @unittest.skipUnless(__import__("os").environ.get("PIVOTAL_DOCKER_TESTS") == "1", "set PIVOTAL_DOCKER_TESTS=1")
    def test_validate_screenshots_the_page_in_the_pinned_image_with_no_network(self):
        import os

        from pivotal import box, scan
        d, ev = piv_copy(), Path(tempfile.mkdtemp())
        os.chmod(ev, 0o777)
        rc, tail = box.run_box(self.sp["jobs"]["piv"]["image"], ["sh", "-c", "sh scripts/validate.sh"], network="none",
                               mounts=[(str(d), "/work", "rw"), (str(ROOT), "/engine", "ro"), (str(ev), "/evidence", "rw")],
                               env={"PIVOTAL_EVIDENCE": "/evidence"}, timeout_s=600, name="pv-test-piv-validate")
        self.assertEqual(rc, 0, tail)
        shots = sorted(ev.glob("*.png"))
        self.assertTrue(shots, tail)
        self.assertIsNotNone(scan.png(shots[0].read_bytes()))


def kb_copy() -> Path:
    tmp = Path(tempfile.mkdtemp())
    shutil.copytree(T / "kb", tmp / "kb", ignore=shutil.ignore_patterns("_site", "__pycache__"))
    return tmp / "kb"


def kb_check(repo: Path):
    import subprocess
    import sys
    return subprocess.run([sys.executable, "-B", "check.py"], cwd=repo / "kb" / "scripts", capture_output=True, text=True)


class Kb(unittest.TestCase):
    """The kb rework: a demo site on the first push, the Open Knowledge Format layout (index, entities), Kaggle."""

    def test_the_first_push_builds_the_demo_site_with_no_key(self):
        from helpers import PINS
        from pivotal import plan, spec, state
        from pivotal import run as runmod
        sp = spec.load(T / "kb" / "pivotal.toml", PINS)
        created = {"ref": "refs/heads/main", "repository": {"default_branch": "main"}, "created": True,
                   "before": "0" * 40, "commits": [{"id": "a"}]}
        legs, _ = plan.plan(sp, state.empty(), "push", created, {}, lambda _login: "admin")
        self.assertIn("site", {leg["job"] for leg in legs})
        self.assertEqual(runmod.missing_secrets(sp["jobs"]["site"], sp, {}), [])
        for glob in ("kb/entities/**", "kb/index.md"):
            self.assertIn(glob, sp["jobs"]["curate"]["writes"])
            self.assertIn(glob, sp["jobs"]["site"]["changes"])

    def test_the_shipped_kb_passes_and_entities_follow_the_same_rules(self):
        repo = kb_copy()
        self.assertEqual(kb_check(repo).returncode, 0, kb_check(repo).stdout)
        ent = repo / "kb" / "entities"
        (ent / "bad.md").write_text('---\ntype: "concept"\ntitle: "Bad"\n---\n\n- [x](../sources/NOPE.md)\n')
        out = kb_check(repo).stdout
        self.assertIn("bad.md: frontmatter needs type: entity and title", out)
        self.assertIn("bad.md: broken link to ../sources/NOPE.md", out)

    def test_the_top_index_links_only_pages_that_exist(self):
        repo = kb_copy()
        index = repo / "kb" / "index.md"
        self.assertIn("entities/", index.read_text())
        index.write_text(index.read_text() + "\n- [Gone](concepts/gone.md)\n")
        self.assertIn("index.md: broken link to concepts/gone.md", kb_check(repo).stdout)

    def test_the_site_shows_entities(self):
        import subprocess
        import sys
        repo = kb_copy()
        subprocess.run([sys.executable, "-B", str(repo / "kb" / "scripts" / "build_site.py")], cwd=repo, check=True,
                       capture_output=True)
        self.assertTrue((repo / "_site" / "entities" / "whisper.html").is_file())
        self.assertIn("<h2>People and things (1)</h2>", (repo / "_site" / "index.html").read_text())

    def test_deleting_the_two_demo_files_leaves_no_broken_link(self):
        import subprocess
        import sys
        repo = Path(tempfile.mkdtemp()) / "kb"
        shutil.copytree(T / "kb", repo)
        for d in ("sources", "raw"):
            (repo / "kb" / d / "DEMO0000001.md").unlink()
        r = subprocess.run([sys.executable, "-B", str(repo / "kb" / "scripts" / "check.py")], cwd=repo,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_the_made_up_demo_video_shows_no_broken_picture(self):
        import subprocess
        import sys
        repo = Path(tempfile.mkdtemp()) / "kb"
        shutil.copytree(T / "kb", repo)
        subprocess.run([sys.executable, "-B", str(repo / "kb" / "scripts" / "build_site.py")], cwd=repo, check=True,
                       capture_output=True)
        self.assertNotIn("i.ytimg.com/vi/", (repo / "_site" / "sources" / "DEMO0000001.html").read_text())

    def test_the_readme_says_kaggle_is_required_and_how(self):
        readme = (T / "kb" / "README.md").read_text()
        self.assertIn("## 🗃 Kaggle: your free private storage", readme)
        self.assertNotIn("every six hours", (T / "kb" / "kb" / "raw" / "DEMO0000001.md").read_text())


BRAIN = T / "brain"


def brain_copy() -> Path:
    d = Path(tempfile.mkdtemp()) / "brain"
    shutil.copytree(BRAIN, d, ignore=shutil.ignore_patterns("__pycache__"))
    return d


class Brain(unittest.TestCase):
    """pivotal-brain: capture to a wiki by issue, archive linked pages to the private store, a weekly review, TODAY.md."""

    def setUp(self):
        from helpers import PINS
        from pivotal import spec
        self.spec = spec
        self.sp = spec.load(BRAIN / "pivotal.toml", PINS)

    def test_the_jobs_are_wired_as_the_plan_says(self):
        jobs = self.sp["jobs"]
        f = jobs["file"]
        self.assertEqual((f["issue"], f["writes"]), ("capture", ["wiki/**"]))
        self.assertEqual(f["verify"], "python3 scripts/check_wiki.py")
        snap = jobs["snapshot"]
        self.assertEqual((snap["every"], snap["net"], snap["store"], snap["writes"]), ("6h", "internet", "write", []))
        review = jobs["review"]
        self.assertEqual((review["every"], review["store"], review.get("auto")), ("7d", "read", None))
        check = jobs["checkin"]
        self.assertEqual((check["every"], check["net"], check["writes"]), ("1d", "models", ["TODAY.md"]))
        self.assertFalse([n for n, j in jobs.items() if j.get("pages") or j.get("cloudflare")])  # no site at all
        self.assertIn('# secrets = ["BRAIN_WEBHOOK"]', (BRAIN / "pivotal.toml").read_text())

    def test_the_shipped_wiki_passes_and_the_rules_bite(self):
        mod = load(BRAIN / "scripts" / "check_wiki.py", "check_wiki")
        self.assertEqual(mod.problems(BRAIN / "wiki"), [])
        self.assertEqual(mod.problems(BRAIN / "example" / "wiki"), [])
        for path, change in (("people/ada.md", lambda t: t.replace("- 2026-", "- someday ", 1)),
                             ("people/ada.md", lambda t: t.replace('type: "person"', 'type: "idea"')),
                             ("ideas/tiny-tools.md", lambda t: t + "\n- 2026-12-17: see [x](../people/nobody.md)\n"),
                             ("log.md", lambda t: t + "\nundated line\n"),
                             ("links.md", lambda t: t + "\n- javascript:alert(1)\n")):
            with self.subTest(path):
                d = brain_copy()
                page = d / "example" / "wiki" / path
                page.write_text(change(page.read_text()))
                self.assertTrue(mod.problems(d / "example" / "wiki"))

    def test_snapshot_keeps_page_text_and_only_new_web_links(self):
        mod = load(BRAIN / "scripts" / "snapshot.py", "snapshot")
        html = ("<html><head><style>x{}</style><script>evil()</script><title>T</title></head>"
                "<body><p>Hello <b>there</b></p></body></html>")
        text = mod.text_of(html)
        self.assertIn("Hello there", text)
        self.assertNotIn("evil", text)
        links = "- <https://a.example/1> note\n- <http://b.example/2>\n- <file:///etc/passwd>\n- <https://a.example/1> again\n"
        self.assertEqual(mod.new_links(links, {mod.key("https://a.example/1")}), ["http://b.example/2"])

    def test_checkin_lists_open_loops_due_items_and_what_changed(self):
        mod = load(BRAIN / "scripts" / "checkin.py", "checkin")
        page = mod.render(BRAIN / "example" / "wiki", "2026-12-17", "One line from a model.\nwith a second line @someone")
        self.assertIn("## 🔁 Open loops", page)
        self.assertIn("## 📅 Due", page)
        self.assertIn("## 📝 What changed", page)
        self.assertIn("One line from a model. with a second line @​someone", page)
        self.assertNotIn("One line from a model.\n", page)
        self.assertIn("2026-12-16", mod.render(BRAIN / "example" / "wiki", "2026-12-17", ""))

    def test_the_readme_says_make_it_private_and_counts_minutes(self):
        readme = (BRAIN / "README.md").read_text()
        self.assertIn("make your copy private", readme.lower())
        self.assertIn('"17 */6 * * *"', readme)
        self.assertIn("not advised for private content", " ".join(readme.split()))


AUDIT = T / "audit"
SLITHER = {"success": True, "error": None, "results": {"detectors": [
    {"check": "solc-version", "impact": "Informational", "confidence": "High", "description": "Version constraint\n ^0.8.20",
     "elements": [{"type": "pragma", "name": "^0.8.20", "source_mapping": {"filename_relative": "contracts/Vault.sol",
                                                                          "lines": [3]}}]},
    {"check": "reentrancy-eth", "impact": "High", "confidence": "Medium", "description": "Reentrancy in Vault.withdraw",
     "elements": [{"type": "function", "name": "withdraw", "source_mapping": {"filename_relative": "contracts/Vault.sol",
                                                                             "lines": [17, 18, 19, 20, 21, 22, 23]}},
                  {"type": "contract", "name": "Vault", "source_mapping": {}}]}]}}
FORGE = json.dumps({
    "test/poc/S-a-1.t.sol:P": {"test_results": {"test_x()": {"status": "Failure", "reason": "exploited: drained"}}},
    "test/poc/S-b-2.t.sol:P": {"test_results": {"test_x()": {"status": "Success", "reason": None}}},
    "test/poc/S-c-3.t.sol:P": {"test_results": {"test_x()": {"status": "Failure", "reason": "EvmError: Revert"}}},
    "test/Vault.t.sol:VaultTest": {"test_results": {"test_y()": {"status": "Success", "reason": None}}}})


def audit_copy() -> Path:
    d = Path(tempfile.mkdtemp()) / "audit"
    shutil.copytree(AUDIT, d, ignore=shutil.ignore_patterns("__pycache__", "_site", "out", "cache"))
    return d


class Audit(unittest.TestCase):
    """pivotal-audit: a weekly scan of Solidity on Base Sepolia rules, an AI triage with PoCs, a fix on request, a site."""

    def setUp(self):
        from helpers import PINS
        from pivotal import spec
        self.spec = spec
        self.sp = spec.load(AUDIT / "pivotal.toml", PINS)
        self.scan = load(AUDIT / "scripts" / "scan.py", "audit_scan")
        self.check = load(AUDIT / "scripts" / "check_audit.py", "check_audit")

    def test_the_jobs_are_wired_as_the_plan_says(self):
        jobs = self.sp["jobs"]
        scan = jobs["scan"]
        self.assertEqual((scan["every"], scan["net"], scan["secrets"]), ("7d", "internet", []))
        self.assertTrue({"contracts/**", "test/**"} <= set(scan["changes"]))
        self.assertEqual(sorted(scan["writes"]), ["audit/findings.json", "audit/report.md"])
        self.assertTrue(scan["image"].startswith("ghcr.io/crytic/slither@sha256:"))
        auditor = jobs["auditor"]
        self.assertEqual((auditor["after"], auditor.get("auto")), (["scan"], None))
        self.assertEqual(sorted(auditor["writes"]), ["audit/notes/**", "test/poc/**"])
        self.assertEqual((jobs["fix"]["issue"], jobs["fix"]["writes"], jobs["fix"].get("auto")), ("fix", ["contracts/**"], None))
        for name, job in jobs.items():  # nothing that builds or triages may rewrite the findings or its own check
            if job["kind"] == "agent":
                for path in ("audit/findings.json", "scripts/check_audit.py", "scripts/scan.py"):
                    self.assertFalse(any(self.spec.match(g, path) for g in job["writes"]), (name, path))
        self.assertEqual(jobs["site"]["pages"], "_site")
        self.assertEqual(jobs["site"]["after"], ["scan", "deploy"])  # the report shows each audit and each deploy
        deploy = jobs["deploy"]
        self.assertEqual((deploy["secrets"], deploy["writes"], deploy["net"]),
                         (["BASE_SEPOLIA_PRIVATE_KEY"], ["deployments/base-sepolia.json"], "internet"))
        self.assertFalse(any(deploy.get(k) for k in ("every", "changes", "issue", "after")))  # only Run workflow
        self.assertEqual(deploy["image"], scan["image"])

    def test_the_foundry_settings_follow_base_and_fork_base_sepolia(self):
        import tomllib
        conf = tomllib.loads((AUDIT / "foundry.toml").read_text())
        self.assertEqual(conf["profile"]["default"]["hardfork"], "base:Denim")
        self.assertFalse(conf["profile"]["default"]["ffi"])
        self.assertEqual(conf["rpc_endpoints"]["base_sepolia"], "https://sepolia.base.org")
        self.assertEqual((self.scan.CHAIN["id"], self.scan.CHAIN["rpc"]), (84532, "https://sepolia.base.org"))

    def test_findings_have_a_fixed_schema_with_stable_ids_most_severe_first(self):
        found = self.scan.findings(SLITHER)
        self.assertEqual([f["check"] for f in found], ["reentrancy-eth", "solc-version"])
        self.assertEqual(set(found[0]), {"id", "tool", "check", "impact", "confidence", "file", "lines", "description"})
        self.assertEqual(found[0]["lines"], [17, 23])
        self.assertRegex(found[0]["id"], r"^S-reentrancy-eth-[0-9a-f]{8}$")
        moved = json.loads(json.dumps(SLITHER))
        moved["results"]["detectors"][1]["elements"][0]["source_mapping"]["lines"] = [30, 31]
        self.assertEqual(self.scan.findings(moved)[0]["id"], found[0]["id"])  # an edit above it keeps the id
        self.assertEqual(self.check.schema_problems({"version": 1, "chain": {}, "tools": {}, "tests": {},
                                                     "findings": found, "pocs": []}), [])
        with self.assertRaises(SystemExit):
            self.scan.findings({"success": False, "error": "solc failed"})

    def test_a_poc_counts_as_proof_only_when_it_fails_with_its_own_exploited_message(self):
        got = {p["id"]: p["status"] for p in self.scan.pocs(self.scan.outcomes(FORGE), "fork", None, [
            {"id": "S-b-2", "status": "exploitable", "proved": True}])}
        self.assertEqual(got, {"S-a-1": "exploitable", "S-b-2": "fixed", "S-c-3": "broken"})

    def test_the_shipped_findings_and_notes_pass_the_check(self):
        self.assertEqual(self.check.problems(AUDIT), [])
        data = json.loads((AUDIT / "audit" / "findings.json").read_text())
        self.assertIn("reentrancy-eth", {f["check"] for f in data["findings"]})
        self.assertEqual(data["chain"]["id"], 84532)

    def test_the_check_refuses_bad_notes_and_pocs(self):
        d = audit_copy()
        rid = next(p.stem for p in (d / "audit" / "notes").glob("S-*.md"))
        note = d / "audit" / "notes" / f"{rid}.md"
        good = note.read_text()
        for bad in (good.replace("verdict: real", "verdict: maybe"), good.replace(f"id: {rid}", "id: S-nope-00000000"),
                    good.replace("severity: high", "severity: huge")):
            note.write_text(bad)
            self.assertTrue(self.check.problems(d), bad[:120])
        note.write_text(good)
        poc = d / "test" / "poc" / f"{rid}.t.sol"
        text = poc.read_text()
        poc.write_text(text.replace('"exploited:', '"drained:'))
        self.assertTrue(self.check.problems(d))  # a PoC must say exploited when it proves the flaw
        poc.write_text(text.replace("function test_", "function f() public { vm.ffi(new string[](0)); }\n    function test_"))
        self.assertTrue(self.check.problems(d))
        poc.unlink()
        self.assertTrue(self.check.problems(d))  # a real finding needs its PoC
        (d / "test" / "poc" / "S-orphan-12345678.t.sol").write_text(text)
        self.assertTrue(self.check.problems(d))

    def test_the_report_and_site_show_each_finding_with_its_poc_and_escape_code(self):
        d = audit_copy()
        report = (d / "audit" / "report.md").read_text()
        self.assertIn("reentrancy-eth", report)
        self.assertIn("exploitable", report)
        vault = d / "contracts" / "Vault.sol"
        vault.write_text(vault.read_text().replace("contract Vault {", "contract Vault { // </code><script>x()</script>"))
        import subprocess
        import sys
        r = subprocess.run([sys.executable, str(d / "scripts" / "build_site.py")], cwd=d, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        page = (d / "_site" / "index.html").read_text()
        self.assertNotIn("<script>x()", page)
        self.assertIn("exploitable", page)
        self.assertIn("Base Sepolia", page)
        self.assertIn("issues/new?template=fix.yml", page)

    @unittest.skipUnless(__import__("os").environ.get("PIVOTAL_DOCKER_TESTS") == "1"
                         and __import__("os").environ.get("PIVOTAL_TEST_AUDIT_TOOLS"),
                         "set PIVOTAL_DOCKER_TESTS=1 and PIVOTAL_TEST_AUDIT_TOOLS to a folder with the pinned downloads")
    def test_scan_finds_the_reentrancy_and_proves_its_poc_in_the_pinned_image_offline(self):
        import os

        from pivotal import box
        d = audit_copy()
        (d / "audit" / "findings.json").unlink()
        rc, tail = box.run_box(self.sp["jobs"]["scan"]["image"], ["sh", "-c", self.sp["jobs"]["scan"]["run"]],
                               network="none", mounts=[(str(d), "/work", "rw"),
                                                       (os.environ["PIVOTAL_TEST_AUDIT_TOOLS"], "/tools", "ro")],
                               env={"AUDIT_TOOLS": "/tools"}, timeout_s=900, name="pv-test-audit-scan")
        self.assertEqual(rc, 0, tail)
        data = json.loads((d / "audit" / "findings.json").read_text())
        self.assertIn("reentrancy-eth", {f["check"] for f in data["findings"]})
        self.assertEqual({p["status"] for p in data["pocs"]}, {"exploitable"})
        self.assertEqual(data["tests"]["failed"], 0)
        self.assertEqual(self.check.problems(d), [])


KEY = "0x" + "ab" * 32  # a made-up key, shaped like a real one


def deployable() -> Path:
    """A copy of the audit template whose vault is fixed and whose findings say so, as after the tutorial's step 4."""
    d = audit_copy()
    v = d / "contracts" / "Vault.sol"
    v.write_text(v.read_text().replace('''        (bool ok,) = msg.sender.call{value: amount}("");
        require(ok, "send failed");
        balanceOf[msg.sender] = balance - amount;''', '''        balanceOf[msg.sender] = balance - amount;
        (bool ok,) = msg.sender.call{value: amount}("");
        require(ok, "send failed");'''))
    pinned = load(AUDIT / "scripts" / "pinned.py", "audit_pinned")
    f = d / "audit" / "findings.json"
    data = json.loads(f.read_text())
    data.update(source=pinned.source_hash(d), pocs=[{**p, "status": "fixed"} for p in data["pocs"]],
                findings=[x for x in data["findings"] if x["check"] != "reentrancy-eth"])
    f.write_text(json.dumps(data))
    return d


class AuditDeploy(unittest.TestCase):
    """The tutorial's deploy to Base Sepolia: only after the audit, only to chain 84532, only with a real-shaped key."""

    def setUp(self):
        self.deploy = load(AUDIT / "scripts" / "deploy.py", "audit_deploy")

    def test_the_shipped_demo_is_refused_until_its_proven_flaw_is_fixed(self):
        why = self.deploy.blockers(AUDIT)
        self.assertTrue(any("exploitable" in w for w in why), why)
        self.assertEqual(self.deploy.blockers(deployable()), [])

    def test_a_stale_audit_or_a_broken_poc_is_refused(self):
        d = deployable()
        v = d / "contracts" / "Vault.sol"
        v.write_text(v.read_text() + "\n// changed after the scan\n")
        self.assertTrue(any("scan" in w for w in self.deploy.blockers(d)))
        d = deployable()
        f = d / "audit" / "findings.json"
        data = json.loads(f.read_text())
        data["pocs"][0]["status"] = "broken"
        f.write_text(json.dumps(data))
        self.assertTrue(self.deploy.blockers(d))

    def test_the_key_reaches_forge_only_as_an_argument_never_in_its_environment(self):
        env = self.deploy.forge_env({"PATH": "/bin", "BASE_SEPOLIA_PRIVATE_KEY": KEY, "HOME": "/tmp"})
        self.assertNotIn(KEY, env.values())
        self.assertEqual(env["FOUNDRY_FFI"], "false")
        argv = self.deploy.create_argv({"contract": "contracts/Vault.sol:Vault", "args": ["1", "x"]}, "http://r", KEY)
        self.assertEqual(argv[argv.index("--private-key") + 1], KEY)
        self.assertEqual(argv[argv.index("--constructor-args") + 1:argv.index("--constructor-args") + 3], ["1", "x"])
        self.assertIn("--broadcast", argv)

    def test_only_base_sepolia_and_only_a_raw_hex_key(self):
        self.assertEqual(self.deploy.chain_problem(lambda m: "0x14a34"), "")  # 84532
        self.assertIn("84532", self.deploy.chain_problem(lambda m: "0x2105"))  # Base mainnet, 8453
        self.assertTrue(self.deploy.chain_problem(lambda m: (_ for _ in ()).throw(OSError("down"))))
        self.assertEqual(self.deploy.key_problem(KEY), "")
        self.assertEqual(self.deploy.key_problem(KEY[2:]), "")
        for bad in ("", "0x12", "word " * 12, KEY + "00"):
            why = self.deploy.key_problem(bad)
            self.assertTrue(why)
            self.assertNotIn(bad.strip() or "x" * 99, why)  # never echoes the value

    def test_the_record_keeps_only_public_facts(self):
        out = {"deployer": "0x" + "d" * 40, "deployedTo": "0x5FbDB2315678afecb367f032d93F642f64180aa3",
               "transactionHash": "0x" + "1" * 64}
        rec = self.deploy.record("contracts/Vault.sol:Vault", out, {"blockNumber": "0x2a"}, "f" * 64, True)
        self.assertEqual(set(rec), {"chain", "contract", "address", "tx", "block", "source", "verified", "explorer"})
        self.assertEqual((rec["chain"], rec["block"], rec["verified"]), (84532, 42, True))
        self.assertEqual(rec["explorer"], "https://sepolia.basescan.org/address/0x5FbDB2315678afecb367f032d93F642f64180aa3")
        with self.assertRaises(SystemExit):
            self.deploy.record("contracts/Vault.sol:Vault", {"deployedTo": "nope"}, {}, "f" * 64, False)

    def test_the_site_shows_the_deployment(self):
        import subprocess
        import sys
        d = deployable()
        (d / "deployments").mkdir(exist_ok=True)
        (d / "deployments" / "base-sepolia.json").write_text(json.dumps(self.deploy.record(
            "contracts/Vault.sol:Vault", {"deployedTo": "0x" + "a" * 40, "transactionHash": "0x" + "1" * 64},
            {"blockNumber": "0x10"}, "f" * 64, False)))
        r = subprocess.run([sys.executable, str(d / "scripts" / "build_site.py")], cwd=d, capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        page = (d / "_site" / "index.html").read_text()
        self.assertIn("https://sepolia.basescan.org/address/0x" + "a" * 40, page)

    @unittest.skipUnless(__import__("os").environ.get("PIVOTAL_DOCKER_TESTS") == "1"
                         and __import__("os").environ.get("PIVOTAL_TEST_AUDIT_TOOLS"),
                         "set PIVOTAL_DOCKER_TESTS=1 and PIVOTAL_TEST_AUDIT_TOOLS to a folder with the pinned downloads")
    def test_scan_then_deploy_to_a_local_chain_posing_as_base_sepolia(self):
        import os

        from helpers import PINS
        from pivotal import box, spec
        job = spec.load(AUDIT / "pivotal.toml", PINS)["jobs"]["deploy"]
        d = deployable()
        # anvil's first well-known development key: public, funded only on a local anvil chain
        dev = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
        cmd = ("tar xzf /tools/foundry.tar.gz -C /tmp anvil && (/tmp/anvil --chain-id 84532 --silent &) && sleep 2 && "
               "python3 scripts/scan.py && " + job["run"])
        rc, tail = box.run_box(job["image"], ["sh", "-c", cmd], network="none",
                               mounts=[(str(d), "/work", "rw"), (os.environ["PIVOTAL_TEST_AUDIT_TOOLS"], "/tools", "ro")],
                               env={"AUDIT_TOOLS": "/tools", "AUDIT_RPC": "http://127.0.0.1:8545",
                                    "BASE_SEPOLIA_PRIVATE_KEY": dev}, timeout_s=900, name="pv-test-audit-deploy")
        self.assertEqual(rc, 0, tail)
        rec = json.loads((d / "deployments" / "base-sepolia.json").read_text())
        self.assertEqual((rec["chain"], rec["contract"]), (84532, "Vault"))
        self.assertRegex(rec["address"], r"^0x[0-9a-fA-F]{40}$")
        self.assertNotIn(dev[2:], (d / "deployments" / "base-sepolia.json").read_text())
        self.assertNotIn(dev[2:], tail)


class PullRequestTitle(unittest.TestCase):
    def test_a_goal_job_that_adds_one_file_names_it(self):
        from pivotal import apply
        job = {"name": "draft", "goal": "goals/draft.md"}
        one = [{"path": "posts/drafts/2026-12-30.md", "mode": "100644"}]
        self.assertEqual(apply.pr_title(job, {}, {}, one), "draft: posts/drafts/2026-12-30.md")
        self.assertEqual(apply.pr_title(job, {}, {}, one * 2), "draft: goals/draft.md")
        self.assertEqual(apply.pr_title(job, {"issue": 4}, {"title": "Add x"}, one), "draft: Add x (#4)")


class UseThisTemplate(unittest.TestCase):
    def test_a_readme_with_links_into_the_copy_says_to_read_on_there(self):
        from tools.release import TEMPLATES
        for folder in TEMPLATES:
            text = (T / folder / "README.md").read_text()
            if "../../issues/new" in text and folder != "awesome":
                self.assertIn("its links open your repo", " ".join(text.split()), folder)

    def test_the_build_reads_the_approved_spec(self):
        self.assertIn("docs/prd/<issue number>-", (T / "piv" / "skills" / "prime" / "SKILL.md").read_text())
        self.assertIn("## Later", (T / "piv" / "skills" / "plan" / "SKILL.md").read_text())

    def test_each_template_readme_leads_with_a_use_this_template_link_to_the_original(self):
        from tools.release import TEMPLATES
        for folder, repo in TEMPLATES.items():
            if folder in ("awesome", "profile"):  # a list, and a README that becomes the owner's profile
                continue
            head = "\n".join((T / folder / "README.md").read_text().splitlines()[:6])
            self.assertIn(f"(https://github.com/0xctx/{repo}/generate)", head, folder)

    def test_each_readme_says_what_it_does_first_and_starts_in_at_most_four_steps(self):
        from tools.release import TEMPLATES
        for folder in TEMPLATES:
            if folder in ("awesome", "profile"):
                continue
            text = (T / folder / "README.md").read_text()
            title = text.splitlines()[0]
            start = text.split("\n## Start", 1)[1].split("\n## ", 1)[0]
            with self.subTest(folder):
                self.assertNotIn("Pivotal", title)  # the result, not the product
                self.assertLessEqual(len(re.findall(r"(?m)^\d+\. ", start)), 4)
                self.assertLessEqual(len(list((T / folder).rglob("*.png"))), 1)


class GpuBlock(unittest.TestCase):
    def test_the_starters_commented_gpu_block_loads_when_uncommented(self):
        from helpers import PINS
        from pivotal import spec
        text = (T / "starter" / "pivotal.toml").read_text()
        head, rest = text.split("# coder = [\"gpu/", 1)
        block, tail = rest.split("\n\n", 1)
        lines = ("# coder = [\"gpu/" + block).splitlines()
        head = "\n".join(x for x in head.splitlines() if not x.startswith("coder = "))
        sp = spec.check(tomllib.loads(head + "\n" + "\n".join(x[2:] for x in lines) + "\n\n" + tail), PINS)
        self.assertEqual(sp["gpu"]["model"], "gpt-oss-20b")
        self.assertIn("gpu-deploy", sp["jobs"])
        for t in ("piv", "audit"):
            self.assertIn('"gpu/qwen4-35b-a3b", ', (T / t / "pivotal.toml").read_text())


LAB = T / "lab"


def hf(repo, *, sha="c" * 40, licence="apache-2.0", tag="text-generation", downloads=5000, likes=50, sizes=(9e9,)):
    """A fake Hugging Face model record as the keyless API returns it with blobs=true."""
    sib = [{"rfilename": f"m-Q{i}.gguf", "size": int(n), "lfs": {"sha256": f"{i:x}" * 64}} for i, n in enumerate(sizes, 1)]
    sib.append({"rfilename": "mmproj-f16.gguf", "size": 1, "lfs": {"sha256": "e" * 64}})
    return {"id": repo, "sha": sha, "pipeline_tag": tag, "downloads": downloads, "likes": likes,
            "cardData": {"license": licence} if licence else {}, "tags": [], "siblings": sib}


class Lab(unittest.TestCase):
    """pivotal-gpu: a weekly scout of open GGUF models by PR, a bench of the served model, a site with a playground."""

    def test_the_lab_ships_the_engines_catalog_as_its_official_models(self):
        lab = json.loads((LAB / "models.json").read_text())["models"]
        engine = json.loads((ROOT / "data" / "gpu-models.json").read_text())["models"]
        self.assertEqual({n: {k: v for k, v in m.items() if k not in ("tier", "labels")} for n, m in lab.items()}, engine)
        self.assertEqual({m["tier"] for m in lab.values()}, {"official"})

    def setUp(self):
        from helpers import PINS
        from pivotal import spec
        self.spec = spec
        self.sp = spec.load(LAB / "pivotal.toml", PINS)
        self.scout = load(LAB / "scripts" / "scout.py", "lab_scout")
        self.bench = load(LAB / "scripts" / "bench.py", "lab_bench")
        self.doc = json.loads((LAB / "models.json").read_text())

    def test_the_jobs_serve_from_the_repos_own_catalog_and_the_scout_only_proposes(self):
        jobs = self.sp["jobs"]
        self.assertEqual((jobs["scout"]["to"], jobs["scout"]["net"], jobs["scout"]["secrets"]), ("pr", "internet", []))
        self.assertEqual(sorted(jobs["scout"]["writes"]), ["models.json", "scout/**"])
        self.assertEqual((jobs["bench"]["net"], jobs["bench"]["model"], jobs["bench"]["writes"]),
                         ("models", "lab", ["bench/results.json"]))
        self.assertEqual((jobs["site"]["pages"], jobs["site"]["after"]), ("_site", ["bench"]))
        self.assertIn("gpu-deploy", jobs)
        self.assertEqual(self.sp["gpu"]["entry"], self.doc["models"][self.sp["gpu"]["model"]])
        self.assertEqual(self.doc["models"][self.sp["gpu"]["model"]]["tier"], "official")
        for name, e in self.doc["models"].items():
            self.spec.gpu_entry(name, e, "models.json")

    def test_scout_drops_what_fails_a_check_and_says_why(self):
        s = self.doc["settings"]
        cases = {"bartowski/Evil-Model-GGUF": (hf("bartowski/Evil-Model-GGUF"), "denied name"),
                 "unsloth/NoLicence-GGUF": (hf("unsloth/NoLicence-GGUF", licence=""), "no licence declared"),
                 "unsloth/Huge-GGUF": (hf("unsloth/Huge-GGUF", sizes=(40e9, 33e9)), "no GGUF quant fits"),
                 "unsloth/Embed-GGUF": (hf("unsloth/Embed-GGUF", tag="feature-extraction"), "not a text model"),
                 "unsloth/New-GGUF": (hf("unsloth/New-GGUF", downloads=3), "too few downloads"),
                 "unsloth/Moving-GGUF": (hf("unsloth/Moving-GGUF", sha="main"), "no revision")}
        doc = {"settings": {**s, "deny": ["evil"]}, "models": {}}
        doc, added, skipped = self.scout.scout(doc, list(cases), lambda r: cases[r][0])
        self.assertEqual((added, doc["models"]), ([], {}))
        for repo, (_, why) in cases.items():
            self.assertTrue(any(repo in line and why in line for line in skipped), (repo, skipped))
        only = {"settings": {**s, "community": False}, "models": {}}
        _, added, skipped = self.scout.scout(only, ["someone/Cool-GGUF"], lambda r: hf(r))
        self.assertEqual(added, [])
        self.assertIn("not an official publisher", skipped[0])

    def test_scout_pins_each_entry_by_revision_size_and_sha256_and_labels_community_variants(self):
        doc = {"settings": self.doc["settings"], "models": {}}
        repos = ["unsloth/Fresh-9B-GGUF", "someone/Fresh-9B-Abliterated-GGUF"]
        doc, added, _ = self.scout.scout(doc, repos, lambda r: hf(r, sizes=(9e9, 30e9, 22e9)))
        self.assertEqual(len(added), 2)
        a, b = doc["models"]["fresh-9b"], doc["models"]["fresh-9b-abliterated"]
        self.assertEqual((a["tier"], a["labels"], b["tier"], b["labels"]),
                         ("official", [], "community", ["abliterated"]))
        self.assertEqual(a["revision"], "c" * 40)
        self.assertEqual(a["hosts"]["modal"]["files"], [{"path": "m-Q1.gguf", "size": 9000000000, "sha256": "1" * 64}])
        self.assertEqual(a["hosts"]["kaggle"]["files"][0]["path"], "m-Q3.gguf")  # the largest under 24 GB
        self.assertNotIn("mmproj", json.dumps(a))
        for name, e in doc["models"].items():
            self.spec.gpu_entry(name, e, "models.json")  # what the scout writes, [gpu] accepts
        _, again, _ = self.scout.scout(doc, repos, lambda r: hf(r))
        self.assertEqual(again, [])  # already in the catalog

    def test_bench_keeps_numbers_and_ids_only_and_marks_a_fallback(self):
        good = {"model": "gpt-oss-20b", "choices": [{"message": {"tool_calls": [{"function": {
            "name": "get_weather", "arguments": '{"city": "Lisbon"}'}}]}}],
            "timings": {"prompt_per_second": 406.8, "predicted_per_second": 125.79}}
        r = self.bench.row("tool", good, 1.5, "gpt-oss-20b")
        self.assertEqual(r, {"prompt": "tool", "model": "gpt-oss-20b", "ok": True, "fallback": False, "seconds": 1.5,
                             "prompt_tps": 406.8, "decode_tps": 125.79, "tool_valid": True})
        prose = {"model": "Sure! Here is the answer you asked for, friend.", "choices": [{"message": {"content": "x"}}],
                 "timings": {"predicted_per_second": "fast"}}
        r = self.bench.row("tool", prose, 2.0, "gpt-oss-20b")
        self.assertEqual((r["model"], r["decode_tps"], r["tool_valid"], r["fallback"]), (None, None, False, True))
        r = self.bench.row("chat", {"model": "gemini-3.8-flash", "choices": [{}], "usage": {"completion_tokens": 41},
                                    "span": 2.0}, 3.0, "gpt-oss-20b")
        self.assertEqual((r["fallback"], r["decode_tps"]), (True, 20.0))
        # the router may name the model with its provider prefix: still the GPU, never the fallback
        self.assertFalse(self.bench.row("chat", {**good, "model": "gpu/gpt-oss-20b"}, 1, "gpt-oss-20b")["fallback"])
        self.assertTrue(self.bench.row("chat", {**good, "model": "gemini/gemini-3.8-flash"}, 1, "gpt-oss-20b")["fallback"])
        self.assertFalse(self.bench.row("long", None, 600, "x")["ok"])
        for r in (self.bench.row(p, good, 1, "gpt-oss-20b") for p in self.bench.PROMPTS):
            self.assertTrue(all(isinstance(v, (int, float, bool, type(None))) for k, v in r.items()
                                if k not in ("prompt", "model")))

    def test_the_leaderboard_never_credits_a_fallback_row(self):
        site = load(LAB / "scripts" / "build_site.py", "lab_site")
        runs = [{"date": "d1", "gpu": "a", "rows": [{"prompt": "chat", "ok": True, "fallback": False, "decode_tps": 9}]},
                {"date": "d2", "gpu": "b", "rows": [{"prompt": "chat", "ok": True, "fallback": True, "decode_tps": 99}]}]
        self.assertEqual(list(site.best(runs)), ["a"])

    def test_the_playground_keeps_the_key_in_memory_only(self):
        js = (LAB / "site" / "lab.js").read_text()
        for word in ("localStorage", "sessionStorage", "indexedDB", "document.cookie", "setAttribute", "location",
                     "history.pushState", "innerHTML", "eval("):
            self.assertNotIn(word, js)
        self.assertIn('credentials: "omit"', js)
        form = (LAB / "site" / "playground.html").read_text()
        self.assertIn('id="key" type="password"', form)
        self.assertIn('autocomplete="off"', form)
        self.assertNotIn("<script", form)

    def test_the_notebook_loads_runs_only_pinned_files_and_holds_no_secret(self):
        nb = json.loads((LAB / "kaggle" / "try.ipynb").read_text())
        code = "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")
        import ast
        for c in nb["cells"]:
            if c["cell_type"] == "code":
                ast.parse("".join(c["source"]))
                self.assertEqual(c["outputs"], [])
        pins = json.loads((ROOT / "data" / "pins.json").read_text())["llama"]
        settings = {}
        exec("".join(nb["cells"][1]["source"]), {}, settings)  # the settings cell: plain assignments
        self.assertEqual((settings["LLAMA"], settings["SOURCE"]), (pins["kaggle"], pins["archive"]))  # the engine's pins
        self.assertIn("sha256 mismatch", code)
        import re
        from pivotal.gpu import kaggle_serve
        built = re.search(r'\["cmake", "-S", src,(.*?)\]', code, re.S).group(1)
        self.assertEqual(sorted(re.findall(r'"(-D[^"]+)"', built)),  # the engine's configure, which built on a T4
                         sorted(x for x in kaggle_serve.cmake_argv("src") if x.startswith("-D")))
        for word in ("ngrok", "KAGGLE_KEY", "UserSecretsClient", "api_key", "Authorization"):
            self.assertNotIn(word, code)


class Polished(unittest.TestCase):
    """The owner's rule (2026-12-18): published docs read as finished guidance, with no test-status notes."""

    def test_no_published_file_carries_test_status_wording(self):
        import re
        import subprocess
        files = subprocess.run(["git", "ls-files", "*.md", "*.toml", "*.html", "*.json", "*.ipynb"], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout.split()
        bad = re.compile(r"UNMEASURED|tested with fakes|what has run|what-has-run|no run id|no live (run|build)|"
                         r"not yet (run|on GitHub)", re.I)
        found = [f for f in files if not f.startswith("test/") and bad.search((ROOT / f).read_text(errors="ignore"))]
        self.assertEqual(found, [])
