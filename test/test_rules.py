"""The invariants that live in YAML and policy: permissions per job, pins, no ${{ }} in run, the merge conditions, the scan."""

import re
import unittest

from pathlib import Path

from helpers import ROOT

from pivotal import agent, apply, scan, spec

ENGINE = (ROOT / ".github" / "workflows" / "engine.yml").read_text()
CALLER = (ROOT / "templates" / "workflow" / "pivotal.yml").read_text()


def job_blocks(text: str) -> dict[str, str]:
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"\n  (?=[a-z][a-z0-9-]*:\n)", "\n" + body)
    return {p.split(":", 1)[0].strip(): p for p in parts if p.strip()}


class Workflow(unittest.TestCase):
    def test_the_caller_grants_every_permission_the_engine_asks_for(self):
        # A called workflow's job may not hold more than its caller grants: GitHub refuses to start the run
        # (startup_failure, pivotal-starter run 50341609784, when apply gained deployments: read).
        level = {"none": 0, "read": 1, "write": 2}
        top = CALLER.split("\npermissions:\n", 1)[1].split("\n\n", 1)[0]
        granted = dict(re.findall(r"^  ([a-z-]+): (read|write)\b", top, re.M))
        for name, block in job_blocks(ENGINE).items():
            for scope, want in re.findall(r"\n      ([a-z-]+): (read|write)\b", block):
                with self.subTest(job=name, scope=scope):
                    self.assertGreaterEqual(level[granted.get(scope, "none")], level[want])

    def test_write_permissions_only_in_apply_and_pages(self):
        blocks = job_blocks(ENGINE)
        self.assertEqual(set(blocks), {"plan", "gpu", "run", "store", "apply", "pages"})
        for name, block in blocks.items():
            writes = set(re.findall(r"\n      ([a-z-]+): write", block))
            with self.subTest(name):
                self.assertIn("permissions:", block)
                if name in ("plan", "gpu", "run", "store"):
                    self.assertEqual(writes, set())
        self.assertEqual(set(re.findall(r"\n      ([a-z-]+): write", blocks["pages"])), {"pages", "id-token"})
        self.assertIn("permissions: {}", ENGINE)

    def test_pages_deploy_is_pinned_retried_and_takes_only_what_apply_accepted(self):
        blocks = job_blocks(ENGINE)
        pages = blocks["pages"]
        self.assertIn("actions/upload-pages-artifact@fc324d3547104276b827a68afc52ff2a11cc49c9 # v5.0.0", pages)
        deploys = re.findall(r"uses: actions/deploy-pages@(\S+) # (\S+)", pages)
        self.assertEqual(deploys, [("368f82528645a54fb793d4d04e342629a3f51346", "v5.0.1")] * 2)
        first, second = pages.split("actions/deploy-pages@")[1:3]
        self.assertIn("continue-on-error: true", pages.split("actions/deploy-pages@")[0].rsplit("- ", 1)[1] + first)
        self.assertIn("sleep 30", first)
        self.assertNotIn("continue-on-error", second)
        self.assertIn("pages_leg: ${{ steps.apply.outputs.pages_leg }}", blocks["apply"])
        self.assertIn("needs.apply.outputs.pages_leg != ''", pages)
        self.assertIn("PAGES_LEG: ${{ needs.apply.outputs.pages_leg }}", pages)
        dash = (ROOT / ".github" / "workflows" / "dashboard.yml").read_text()
        self.assertEqual(len(re.findall(r"actions/deploy-pages@368f82528645a54fb793d4d04e342629a3f51346", dash)), 2)

    def test_store_files_leave_in_their_own_one_day_artifact(self):
        blocks = job_blocks(ENGINE)
        uploads = re.findall(r"upload-artifact@\S+ # \S+\n(?:        .*\n)+?        with:\n((?:          .*\n)+)", blocks["run"])
        out = next(u for u in uploads if "name: out-" in u)
        store = next(u for u in uploads if "name: store-" in u)
        self.assertIn("path: out/out-${{ matrix.leg.id }}\n", out)
        self.assertIn("path: out/stores\n", store)
        self.assertIn("retention-days: 1\n", store)
        self.assertIn("pattern: store-*", blocks["store"])
        self.assertIn("merge-multiple: true", blocks["store"])
        self.assertNotIn("store-*", blocks["apply"] + blocks["pages"])

    def test_no_expressions_inside_run(self):
        for text in (ENGINE, CALLER):
            for line in re.findall(r"run: (.*)", text):
                self.assertNotIn("${{", line)

    def test_actions_pinned_by_sha(self):
        for text in (ENGINE, CALLER):
            for ref in re.findall(r"uses: (\S+)", text):
                if ref.startswith("0xctx/pivotal/"):
                    self.assertTrue(ref.endswith("@PIVOTAL_ENGINE_SHA"))
                    continue
                self.assertRegex(ref, r"@[0-9a-f]{40}$")

    def test_checkouts_hold_no_credentials(self):
        self.assertEqual(ENGINE.count("actions/checkout@"), ENGINE.count("persist-credentials: false"))

    def test_secrets_only_in_run_step(self):
        self.assertEqual(ENGINE.count("toJSON(secrets)"), 1)
        self.assertIn("toJSON(secrets)", job_blocks(ENGINE)["run"])

    def test_store_job_holds_only_the_kaggle_key_and_apply_only_the_webhook_and_the_fork_token(self):
        blocks = job_blocks(ENGINE)
        named = set(re.findall(r"secrets\.([A-Z_]+)", ENGINE))
        gpu = {"KAGGLE_API_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY", "NGROK_AUTHTOKEN", "GPU_ENDPOINT_KEY",
               "MODAL_PROXY_KEY", "MODAL_PROXY_SECRET"}
        self.assertEqual(named, gpu | {"PIVOTAL_WEBHOOK", "CONTRIB_TOKEN"})
        self.assertEqual(set(re.findall(r"secrets\.([A-Z_]+)", blocks["gpu"])), gpu)  # the GPU secrets, nothing else
        self.assertEqual(set(re.findall(r"secrets\.([A-Z_]+)", blocks["store"])),
                         {"KAGGLE_API_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY"})
        self.assertEqual(set(re.findall(r"secrets\.([A-Z_]+)", blocks["apply"])), {"PIVOTAL_WEBHOOK", "CONTRIB_TOKEN"})
        for name, block in blocks.items():
            if name not in ("store", "apply", "gpu"):
                self.assertNotIn("secrets.", block.replace("toJSON(secrets)", ""))


def change(path, mode="100644"):
    return {"path": path, "mode": mode}


AUTO_JOB = {"agent": "omp", "auto": {"paths": ["docs/**"], "max_lines": 50, "max_files": 3, "per_day": 2}}
GOOD = {"verify": "pass", "verdict": "READY", "model": "groq/openai/gpt-oss-120b", "review": "gemini/gemini-3.8-flash"}


# Models their provider has shut down, each with its source. No template, doc or engine line may name one.
RETIRED = {"gemini/gemini-2.5-flash": "aistudio.google.com/docs/deprecations, read 2026-12-17: shutdown 2026-12-01"}


class Models(unittest.TestCase):
    def test_no_retired_model_is_named(self):
        roots = [ROOT / "templates", ROOT / "pivotal", ROOT / "tools", ROOT / "docs", ROOT / "README.md"]
        files = [f for r in roots for f in ([r] if r.is_file() else r.rglob("*"))
                 if f.is_file() and f.suffix in (".md", ".toml", ".py", ".js", ".html", ".yml") and f.name != "models.md"]
        for model in RETIRED:
            bare = re.compile(re.escape(model.split("/", 1)[1]) + r"(?![\w.-])")
            for f in files:
                with self.subTest(model=model, file=str(f.relative_to(ROOT))):
                    self.assertIsNone(bare.search(f.read_text(errors="replace")))


class Pins(unittest.TestCase):
    def test_every_pin_has_a_hash_or_digest(self):
        import json
        pins = json.loads((ROOT / "data" / "pins.json").read_text())
        for name, pin in pins.items():
            if name.startswith("_"):
                continue
            with self.subTest(name):
                if "image" in pin:
                    self.assertRegex(pin["image"], r"@sha256:[0-9a-f]{64}$")
                elif "url" in pin:
                    self.assertRegex(pin["sha256"], r"^[0-9a-f]{64}$")
                elif "requirements" in pin:
                    reqs = (ROOT / pin["requirements"]).read_text()
                    self.assertTrue(all("--hash=sha256:" in r for r in reqs.splitlines() if "==" in r))
                else:
                    lock = json.loads((ROOT / pin["lock"] / "package-lock.json").read_text())
                    pkgs = {k: v for k, v in lock["packages"].items() if k}
                    self.assertEqual(pkgs[f"node_modules/{name}"]["version"], pin["version"])
                    self.assertTrue(pkgs and all(v.get("integrity", "").startswith("sha512-") for v in pkgs.values()))
                self.assertIn("source", pin)


class MergePolicy(unittest.TestCase):
    def merge(self, changes=None, lines=10, m=None, js=None, pause="", job=None):
        return apply.may_merge(job or AUTO_JOB, m or GOOD, changes or [change("docs/a.md")], lines, js or {}, pause)

    def test_all_conditions(self):
        self.assertEqual(self.merge()[0], True)
        cases = {
            "off": self.merge(job={"agent": "omp"}),
            "pause": self.merge(pause="1"),
            "outside": self.merge(changes=[change("src/a.md")]),
            "code": self.merge(changes=[change("docs/a.py")]),
            "protected": self.merge(changes=[change("AGENTS.md")]),
            "exec": self.merge(changes=[change("docs/a.md", "100755")]),
            "link": self.merge(changes=[change("docs/a.md", "120000")]),
            "delete": self.merge(changes=[change("docs/a.md", "000000")]),
            "size": self.merge(lines=51),
            "files": self.merge(changes=[change(f"docs/{i}.md") for i in range(4)]),
            "verify": self.merge(m={**GOOD, "verify": "fail"}),
            "review": self.merge(m={**GOOD, "verdict": "NEEDS FIXES"}),
        }
        for name, (ok, why) in cases.items():
            with self.subTest(name):
                self.assertFalse(ok, why)

    def test_any_reviewer_may_auto_merge(self):
        # the reviewer is a fresh session with no memory of the build, so the same model, or another from the same
        # maker, is the owner's choice; the other conditions still all hold
        for review in ("groq/openai/gpt-oss-120b", "openrouter/openai/gpt-4o", "groq/mystery-1"):
            with self.subTest(review):
                self.assertEqual(self.merge(m={**GOOD, "review": review})[0], True)
        claude = {"agent": "claude", "auto": AUTO_JOB["auto"]}
        self.assertEqual(self.merge(job=claude, m={**GOOD, "model": "claude-haiku-5-5", "review": "claude-haiku-5-5"})[0],
                         True)

    def test_no_auto_merge_for_a_week_after_a_decoy(self):
        from pivotal import state
        recent = {"decoy": state.iso(state.now() - __import__("datetime").timedelta(days=6))}
        ok, why = self.merge(js=recent)
        self.assertFalse(ok)
        self.assertIn("decoy", why)
        old = {"decoy": state.iso(state.now() - __import__("datetime").timedelta(days=8))}
        self.assertTrue(self.merge(js=old)[0])

    def test_per_day(self):
        from pivotal import state
        js = {"merges": [state.iso(state.now())] * 2}
        self.assertFalse(self.merge(js=js)[0])

    def test_verdict_fails_closed(self):
        self.assertEqual(agent.verdict('{"verdict": "READY", "findings": []}')[0], "READY")
        self.assertEqual(agent.verdict('Sure! {"verdict": "READY"}')[0], "READY")
        for text in ("READY", '{"verdict": "ready"}', "{not json}", '{"verdict": ["READY"]}', ""):
            self.assertEqual(agent.verdict(text)[0], "NEEDS FIXES", text)


class Scan(unittest.TestCase):
    SECRET = {"K": "gsk_abcdefghijklmnop1234"}

    def test_forms_found(self):
        import base64
        v = self.SECRET["K"].encode()
        for blob in (v, v.hex().encode(), base64.b64encode(b"x" + v), b"gsk_abcdefgh\n  ijklmnop1234"):
            self.assertEqual(scan.leaks({"f": b"pre " + blob + b" post"}, self.SECRET), ["K"], blob)
        self.assertEqual(scan.leaks({"a": b"gsk_abcdefghij", "b": b"klmnop1234"}, self.SECRET), ["K"])
        self.assertEqual(scan.leaks({"f": b"nothing here"}, self.SECRET), [])

    def test_redact(self):
        self.assertNotIn("gsk_", scan.redact("key gsk_abcdefghijklmnop1234 used", self.SECRET))
        self.assertLessEqual(len(scan.redact("x" * 500, {})), 200)


class Meta(unittest.TestCase):
    def test_check_meta(self):
        job = {"writes": ["data/**"]}
        leg = {"id": "j-1", "job": "j", "items": ["a"]}
        good = {"leg": "j-1", "job": "j", "status": "ok", "files": ["data/x.json"], "items": {"ok": ["a"]}}
        self.assertEqual(apply.check_meta(good, leg, job), "")
        for bad in ({**good, "status": "great"}, {**good, "leg": "k-1"}, {**good, "files": ["pivotal.toml"]},
                    {**good, "files": ["../x"]}, {**good, "files": ["src/x"]}, {**good, "items": {"ok": ["b"]}}, None,
                    {**good, "gpu": "see https://evil.example/x?k=" + "a" * 30}, {**good, "gpu": ["modal"]}):
            self.assertNotEqual(apply.check_meta(bad, leg, job), "", bad)
        ok = "modal: not answering (502); kaggle: the key did not open /v1/models (401); the next model in the list served"
        self.assertEqual(apply.check_meta({**good, "gpu": ok}, leg, job), "")
        self.assertEqual(apply.check_meta({**good, "gpu": "gpu/gpt-oss-20b served from modal"}, leg, job), "")

    def test_a_target_run_that_reached_review_stays_in_the_history(self):
        from pivotal import run as runmod
        row = {"leg": "c-1", "job": "c", "status": "ok", "run": "1", "verify": "not run", "verdict": "READY"}
        self.assertIsNotNone(runmod.past_run(row))

    def test_text_ext_is_text(self):
        self.assertNotIn(".py", spec.TEXT_EXT)
        self.assertNotIn(".sql", spec.TEXT_EXT)  # a migration changes a live database: a person merges it

    def test_the_release_scan_refuses_a_supabase_secret_key(self):
        import importlib.util
        import tempfile
        from pathlib import Path
        sp = importlib.util.spec_from_file_location("release_tool", ROOT / "tools" / "release.py")
        release = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(release)
        d = Path(tempfile.mkdtemp())
        (d / "page.js").write_text('const k = "sb_secret_' + "N7x" * 10 + '";')
        (d / "ok.js").write_text('const k = "sb_publishable_' + "N7x" * 10 + '";')  # meant for pages
        self.assertEqual(release.scan(d), ["page.js: secret-shaped token"])

    def test_the_release_scan_refuses_an_attribution_address(self):
        import importlib.util
        import tempfile
        from pathlib import Path
        sp = importlib.util.spec_from_file_location("release_tool", ROOT / "tools" / "release.py")
        release = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(release)
        d = Path(tempfile.mkdtemp())
        (d / "NOTES.md").write_text("Co-Authored-By: Claude <noreply" + "@" + "anthropic.com>\n")  # built, so this file passes
        (d / "ok.yml").write_text("email: 41898282+github-actions[bot]@users.noreply.github.com\n")
        self.assertEqual(release.scan(d), ["NOTES.md: email address"])


if __name__ == "__main__":
    unittest.main()


class OnTime(unittest.TestCase):
    """D: one recipe for outside ticks in the engine; the templates with timed jobs link it and copy nothing."""

    def test_templates_with_timed_jobs_link_the_recipe(self):
        url = "https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md"
        self.assertTrue((ROOT / "recipes" / "tick" / "worker.js").is_file())
        for name in ("social", "tracker", "starter", "brain"):
            readme = ROOT / "templates" / name / "README.md"
            with self.subTest(name):
                self.assertIn(url, readme.read_text())
                self.assertFalse(list((ROOT / "templates" / name).rglob("worker.js")))


class Look(unittest.TestCase):
    """E: one stylesheet, site/pivotal.css, for every generated page: readable contrast, and no motion, scanlines or
    glow for people who ask their system for less."""

    CSS = ROOT / "site" / "pivotal.css"

    @staticmethod
    def luminance(hexcolor: str) -> float:
        def chan(c):
            c = int(c, 16) / 255
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        h = hexcolor.lstrip("#")
        r, g, b = (chan(h[i:i + 2]) for i in (0, 2, 4))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    def test_every_declared_pair_is_readable(self):
        import re
        css = self.CSS.read_text()
        tokens = dict(re.findall(r"--([a-z]+):\s*(#[0-9a-fA-F]{6})", css))
        pairs = re.search(r"contrast pairs.*?\):(.*?)\*/", css, re.S).group(1).split()
        self.assertGreaterEqual(len(pairs), 10)
        for pair in pairs:
            fg, bg = pair.split("/")
            a, b = sorted((self.luminance(tokens[fg]), self.luminance(tokens[bg])), reverse=True)
            with self.subTest(pair):
                self.assertGreaterEqual((a + 0.05) / (b + 0.05), 4.5)

    def test_motion_scanlines_and_glow_can_be_turned_off(self):
        css = self.CSS.read_text()
        self.assertIn("pointer-events: none", css)
        reduced = css.split("@media (prefers-reduced-motion: reduce)")[1].split("}\n}")[0]
        self.assertIn("animation: none", reduced)
        calm = css.split("@media (prefers-contrast: more), (forced-colors: active)")[1].split("}\n}")[0]
        self.assertIn("body::after { display: none; }", calm)
        self.assertIn("text-shadow: none", calm)
        self.assertIn(":focus-visible", css)
        self.assertIn("font: bold 0.95rem/1.6 var(--text)", css)  # the owner's type rule: body in bold Tahoma

    def test_a_built_site_gets_the_stylesheet(self):
        import tempfile
        from unittest import mock

        from helpers import PINS, Remote
        from pivotal import run as runmod
        from pivotal import spec
        remote = Remote({"pivotal.toml": 'version = 1\n[jobs.site]\nrun = "x"\npages = "_site"\n'})
        tmp = Path(tempfile.mkdtemp())
        try:
            sp = spec.load(remote.checkout / "pivotal.toml", PINS)

            def run_box(image, cmd, *, mounts, **kw):
                work = Path({dst: src for src, dst, _m in mounts}["/work"])
                (work / "_site").mkdir()
                (work / "_site" / "index.html").write_text('<link rel="stylesheet" href="pivotal.css">')
                (work / "_site" / "pivotal.css").write_text("an old copy")
                return 0, ""
            with mock.patch.object(runmod.box, "run_box", run_box):
                m = runmod.run({"id": "site-1", "job": "site"}, sp, PINS, remote.checkout, tmp / "out", tmp / "t", {},
                               "", remote.url, "o/r")
            self.assertEqual(m["status"], "ok", m.get("reason"))
            self.assertEqual((tmp / "out" / "pages" / "pivotal.css").read_text(), self.CSS.read_text())
        finally:
            remote.close()

    def test_the_dashboard_uses_it(self):
        html = (ROOT / "dashboard" / "index.html").read_text()
        self.assertIn('<link rel="stylesheet" href="pivotal.css">', html)
        wf = (ROOT / ".github" / "workflows" / "dashboard.yml").read_text()
        self.assertIn("cp site/pivotal.css dashboard/", wf)
        self.assertIn("site/**", wf)


class WalletKeys(unittest.TestCase):
    """W1, owner 2026-12-17: one wallet key in all the templates, the audit's testnet deployer, in a job only a person
    starts, whose script refuses any chain but Base Sepolia."""

    def test_only_the_audits_manual_deploy_job_holds_a_wallet_key(self):
        from helpers import PINS
        holders = []
        for toml in sorted((ROOT / "templates").glob("*/pivotal.toml")):
            for name, job in spec.load(toml, PINS)["jobs"].items():
                for secret in job.get("secrets", []):
                    if re.search(r"PRIVATE|MNEMONIC|SEED|WALLET|DEPLOYER|SIGNER", secret):
                        holders.append((toml.parent.name, name, secret))
                        self.assertFalse(any(job.get(k) for k in ("every", "changes", "issue", "after", "takes")),
                                         f"{toml.parent.name}.{name} must start only by hand")
        self.assertEqual(holders, [("audit", "deploy", "BASE_SEPOLIA_PRIVATE_KEY")])
        deploy = (ROOT / "templates" / "audit" / "scripts" / "deploy.py").read_text()
        self.assertIn('CHAIN["id"]', deploy)
