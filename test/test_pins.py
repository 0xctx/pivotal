"""R5: the engine's own weekly pins job (tools/pins.py) against fake release JSON: hashes, checks and the report."""

import base64
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT

_spec = importlib.util.spec_from_file_location("pivotal_pins_tool", ROOT / "tools" / "pins.py")
pinsmod = importlib.util.module_from_spec(_spec)  # by path: tools/ on sys.path would shadow other tests' `check`
_spec.loader.exec_module(pinsmod)

OMP, CLAUDE, NODE = b"omp-binary-19.99.0", b"claude-tgz-2.1.400", b"node-tar-24.25.0"
DIGEST = "sha256:" + "a" * 64


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fake(overrides=None):
    web = {
        "https://api.github.com/repos/can1357/oh-my-pi/releases/latest": json.dumps({"tag_name": "v19.99.0"}).encode(),
        "https://github.com/can1357/oh-my-pi/releases/download/v19.99.0/omp-linux-x64": OMP,
        "https://github.com/can1357/oh-my-pi/releases/download/v19.99.0/SHA256SUMS.txt":
            f"{sha(OMP)}  omp-linux-x64\n{'b' * 64}  omp-darwin-arm64\n".encode(),
        "https://registry.npmjs.org/@anthropic-ai/claude-code/latest": json.dumps({"version": "2.1.400"}).encode(),
        "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/2.1.400": json.dumps({"dist": {
            "integrity": "sha512-" + base64.b64encode(hashlib.sha512(CLAUDE).digest()).decode()}}).encode(),
        "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-2.1.400.tgz": CLAUDE,
        "https://nodejs.org/dist/index.json": json.dumps([
            {"version": "v26.1.0", "lts": False}, {"version": "v24.25.0", "lts": "Krypton"},
            {"version": "v24.24.0", "lts": "Krypton"}]).encode(),
        "https://nodejs.org/dist/v24.25.0/node-v24.25.0-linux-x64.tar.xz": NODE,
        "https://nodejs.org/dist/v24.25.0/SHASUMS256.txt": f"{sha(NODE)}  node-v24.25.0-linux-x64.tar.xz\n".encode(),
        "https://hub.docker.com/v2/repositories/library/python/tags/3.12-slim-bookworm":
            json.dumps({"digest": DIGEST}).encode(),
        "https://hub.docker.com/v2/repositories/cheaperinference/omniroute/tags?page_size=100":
            json.dumps({"results": [{"name": "latest", "digest": "sha256:" + "c" * 64},
                                    {"name": "3.9.0", "digest": "sha256:" + "d" * 64},
                                    {"name": "3.8.55", "digest": "sha256:" + "e" * 64}]}).encode(),
        "https://registry.npmjs.org/wrangler/latest": json.dumps({"version": "4.180.0"}).encode(),
        "https://pypi.org/pypi/kaggle/json": json.dumps({"info": {"version": "2.2.5"}}).encode(),
    }
    web.update(overrides or {})

    def fetch(url):
        if url not in web:
            raise OSError(f"no fake for {url}")
        return web[url]
    return fetch


class PinsJob(unittest.TestCase):
    def setUp(self):
        self.pins = json.loads((ROOT / "data" / "pins.json").read_text())

    def test_newer_releases_are_hashed_checked_and_reported(self):
        new, report = pinsmod.check(self.pins, fake(), templates=[])
        self.assertEqual(new["omp"]["version"], "19.99.0")
        self.assertEqual(new["omp"]["sha256"], sha(OMP))
        self.assertEqual(new["claude"]["version"], "2.1.400")
        self.assertEqual(new["claude"]["sha256"], sha(CLAUDE))
        self.assertEqual(new["node"]["version"], "24.25.0")  # newest LTS of the pinned major, not 26
        self.assertEqual(new["node"]["sha256"], sha(NODE))
        self.assertEqual(new["box"]["image"], "python@" + DIGEST)
        self.assertEqual(new["router"]["version"], "3.9.0")
        self.assertEqual(new["router"]["image"], "cheaperinference/omniroute@sha256:" + "d" * 64)
        self.assertEqual(new["wrangler"], self.pins["wrangler"])  # a lockfile pin is reported, never rewritten
        text = "\n".join(report)
        self.assertIn("wrangler 4.180.0", text)
        self.assertIn("tools/omnimodels.py", text)  # a new router needs its model catalog read again
        self.assertNotIn("kaggle", text)  # unchanged

    def test_a_hash_that_disagrees_with_the_published_sums_is_refused(self):
        bad = {"https://github.com/can1357/oh-my-pi/releases/download/v19.99.0/omp-linux-x64": b"tampered"}
        new, report = pinsmod.check(self.pins, fake(bad), templates=[])
        self.assertEqual(new["omp"], self.pins["omp"])
        self.assertIn("omp: the download does not match SHA256SUMS.txt", "\n".join(report))
        bad = {"https://registry.npmjs.org/@anthropic-ai/claude-code-linux-x64/-/claude-code-linux-x64-2.1.400.tgz": b"x"}
        new, report = pinsmod.check(self.pins, fake(bad), templates=[])
        self.assertEqual(new["claude"], self.pins["claude"])
        self.assertIn("claude: the download does not match npm's integrity", "\n".join(report))

    def test_an_unreachable_source_keeps_the_pin_and_says_so(self):
        new, report = pinsmod.check(self.pins, fake({"https://nodejs.org/dist/index.json": None}), templates=[])
        self.assertEqual(new["node"], self.pins["node"])
        self.assertTrue(any(line.startswith("- node: could not check") for line in report))

    def test_nothing_newer_changes_nothing(self):
        now = {n: self.pins[n]["version"] for n in ("omp", "claude", "router")}
        same = {"https://api.github.com/repos/can1357/oh-my-pi/releases/latest": json.dumps(
                    {"tag_name": "v" + now["omp"]}).encode(),
                "https://registry.npmjs.org/@anthropic-ai/claude-code/latest": json.dumps({"version": now["claude"]}).encode(),
                "https://nodejs.org/dist/index.json": json.dumps([{"version": "v24.24.0", "lts": "Krypton"}]).encode(),
                "https://hub.docker.com/v2/repositories/library/python/tags/3.12-slim-bookworm": json.dumps(
                    {"digest": self.pins["box"]["image"].split("@")[1]}).encode(),
                "https://hub.docker.com/v2/repositories/cheaperinference/omniroute/tags?page_size=100": json.dumps(
                    {"results": [{"name": now["router"], "digest": "sha256:" + "e" * 64}]}).encode(),
                "https://registry.npmjs.org/wrangler/latest": json.dumps({"version": "4.175.0"}).encode()}
        new, report = pinsmod.check(self.pins, fake(same), templates=[])
        self.assertEqual(new, self.pins)
        self.assertEqual(report, [])

    def test_a_template_model_the_catalog_does_not_list_is_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            toml = Path(d) / "pivotal.toml"
            toml.write_text('model = ["gemini/gemini-0.1-gone", "gemini/gemini-3.8-flash"]\n[jobs.a]\nrun = "x"\n'
                            'review = "groq/openai/gpt-oss-120b"\n')
            _, report = pinsmod.check(self.pins, fake(), templates=[toml])
        flagged = [line for line in report if "not in the pinned OmniRoute catalog" in line]
        self.assertEqual(len(flagged), 1)
        self.assertIn("gemini/gemini-0.1-gone", flagged[0])

    def test_the_engine_runs_it_on_itself(self):
        from helpers import PINS
        from pivotal import spec
        sp = spec.load(ROOT / "pivotal.toml", PINS)
        job = sp["jobs"]["pins"]
        self.assertEqual((job["every"], job["net"], job["to"]), ("7d", "internet", "pr"))
        self.assertIn("tools/pins.py", job["run"])
        caller = (ROOT / ".github" / "workflows" / "pivotal.yml").read_text()
        self.assertIn("uses: ./.github/workflows/engine.yml", caller)
        self.assertIn("engine_ref: ${{ github.sha }}", caller)
