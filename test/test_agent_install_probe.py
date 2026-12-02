"""The agent-install-probe script (spikes/agent_install_probe.py) against a fake release: no network, no key.

The release JSON, the release archive and the checksum file are local (file:// URLs served through urllib), so the
script's whole path runs: the release lookup, the asset choice, the download, the sha256, the archive member, the
version, the headless flags, the smoke and the pin it prints. A pin it prints installs through engine/setup/install.py.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import nolive  # noqa: F401  (no test sweeps the live /proc)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spikes"))
import agent_install_probe as aip  # noqa: E402

PINS = json.loads((ROOT / "engine" / "setup" / "pins.json").read_text(encoding="utf-8"))
ASSET = "phi_0.29.9_linux_amd64.tar.gz"
API = "https://api.github.com/repos/pulseaiclub/phi/releases/latest"
CLI = """#!{python}
import json, os, sys
home = os.environ.get("HOME", "")
if home:
    with open(os.path.join(home, "env.json"), "w", encoding="utf-8") as fh:
        json.dump(sorted(os.environ), fh)
if sys.argv[1:] == ["--version"]:
    print({version!r})
elif sys.argv[1:] == ["--help"]:
    print({help!r})
else:
    sys.stderr.write("error: unknown flag\\n")
    sys.exit(2)
"""
HELP = "usage: phi run -p PROMPT --model MODEL [--jsonl]"


def load_install():
    spec = importlib.util.spec_from_file_location("install_for_probe_test", ROOT / "engine" / "setup" / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


install = load_install()


class Release:
    """A fake release of phi in one scratch directory: the tarball, optionally a checksum file, and the API answer."""

    def __init__(self, test, *, version="0.29.9", help_text=HELP, asset=ASSET, member="phi", checksum=None,
                 extra_assets=()):
        self.dir = Path(tempfile.mkdtemp(prefix="aip-release-"))
        test.addCleanup(shutil.rmtree, self.dir, True)
        payload = CLI.format(python=sys.executable, version=version, help=help_text).encode("utf-8")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo(member)
            info.size = len(payload)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(payload))
        self.archive = self.dir / asset
        self.archive.write_bytes(buf.getvalue())
        self.sha = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        assets = [self._asset(asset, self.archive)]
        for name in extra_assets:
            path = self.dir / name
            path.write_bytes(b"not the agent")
            assets.append(self._asset(name, path))
        if checksum is not None:
            sums = self.dir / "checksums.txt"
            sums.write_text(checksum(self.sha, asset), encoding="utf-8")
            assets.append(self._asset("checksums.txt", sums))
        self.release = {"tag_name": "v0.29.9", "assets": assets}
        self.calls = []

    @staticmethod
    def _asset(name, path):
        return {"name": name, "browser_download_url": path.as_uri(), "size": path.stat().st_size}

    def api_get(self, url):
        self.calls.append(url)
        if url != API:
            raise AssertionError(f"unexpected API call {url}")
        return self.release

    def download(self, url):
        self.calls.append(url)
        with urllib.request.urlopen(url) as response:  # file:// only: a local fake of the release download
            return response.read()


def pins_file(test, asset_pattern=r"phi_[0-9.]+_linux_amd64\.tar\.gz", **declared_changes) -> Path:
    data = json.loads(json.dumps(PINS))
    data["declared"]["phi"] = {**data["declared"]["phi"], "asset": asset_pattern, "archive": "tar.gz", **declared_changes}
    path = Path(tempfile.mkdtemp(prefix="aip-pins-"))
    test.addCleanup(shutil.rmtree, path, True)
    out = path / "pins.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    return out


def run(test, release, argv, pins_path=None, env=None):
    """(exit code, stdout+stderr) of the probe's main with the fake release."""
    out_dir = Path(tempfile.mkdtemp(prefix="aip-out-"))
    test.addCleanup(shutil.rmtree, out_dir, True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = aip.main(["phi", "--out", str(out_dir / "run"), *argv], env=env or {}, api_get=release.api_get,
                        download=release.download, pins_path=pins_path or pins_file(test))
    return code, buf.getvalue(), out_dir / "run"


def printed_pin(text: str, name: str = "phi") -> dict:
    """The pins.json entry the probe printed: the object after its marker, decoded."""
    start = text.index("pins.json entry:")
    decoded, _ = json.JSONDecoder().raw_decode(text[text.index("{", start):])
    return decoded[name]


class RefusalTest(unittest.TestCase):
    """Each refusal stops the probe before any download, or names the step that failed (exit 1), and prints no pin."""

    def test_an_unknown_agent_is_refused_before_any_network_call(self):
        release = Release(self)
        with mock.patch.object(release, "api_get", side_effect=AssertionError("no call")):
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                code = aip.main(["grokk", "--out", str(Path(tempfile.gettempdir()) / "aip-unused")], env={},
                                api_get=release.api_get, download=release.download, pins_path=pins_file(self))
        self.assertEqual(code, 2)
        self.assertIn("grokk is not an agent", buf.getvalue())
        self.assertEqual(release.calls, [])

    def test_an_agent_whose_official_source_is_not_shown_is_refused_before_any_call(self):
        release = Release(self)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = aip.main(["codex", "--out", str(Path(tempfile.gettempdir()) / "aip-unused")], env={},
                            api_get=release.api_get, download=release.download, pins_path=pins_file(self))
        self.assertEqual(code, 2)
        self.assertIn("UNVERIFIED", buf.getvalue())
        self.assertEqual(release.calls, [])

    def test_no_declared_asset_pattern_lists_the_release_assets_and_downloads_nothing(self):
        release = Release(self, extra_assets=("phi_0.29.9_linux_arm64.tar.gz",))
        code, text, _ = run(self, release, [], pins_path=pins_file(self, asset_pattern=None))
        self.assertEqual(code, 1, text)
        self.assertIn(ASSET, text)
        self.assertIn("phi_0.29.9_linux_arm64.tar.gz", text)
        self.assertNotIn("pins.json entry:", text)
        self.assertEqual([c for c in release.calls if c != API], [])

    def test_an_asset_pattern_that_matches_two_assets_is_refused(self):
        release = Release(self, extra_assets=("phi_0.29.9_linux_amd64.tar.gz.sig",))
        code, text, _ = run(self, release, [], pins_path=pins_file(self, asset_pattern=r"phi_.*amd64\.tar\.gz.*"))
        self.assertEqual(code, 1, text)
        self.assertIn("matches 2", text)
        self.assertNotIn("pins.json entry:", text)

    def test_a_checksum_file_that_names_another_digest_is_refused_and_no_pin_is_printed(self):
        release = Release(self, checksum=lambda sha, name: f"{'0' * 64}  {name}\n")
        code, text, _ = run(self, release, [])
        self.assertEqual(code, 1, text)
        self.assertIn("checksum file names sha256", text)
        self.assertNotIn("pins.json entry:", text)

    def test_a_cli_whose_version_is_not_a_version_gets_no_pin(self):
        release = Release(self, version="phi dev build")
        code, text, _ = run(self, release, [])
        self.assertEqual(code, 1, text)
        self.assertIn("does not report a version", text)
        self.assertNotIn("pins.json entry:", text)

    def test_a_headless_flag_missing_from_the_help_text_is_refused_and_named(self):
        release = Release(self, help_text="usage: phi run -p PROMPT")  # no --model in the CLI's own help
        code, text, _ = run(self, release, [])
        self.assertEqual(code, 1, text)
        self.assertIn("--model", text)
        self.assertNotIn("pins.json entry:", text)


class HeadlessCheckTest(unittest.TestCase):
    """F2: the declared flags and subcommand must be whole tokens of the CLI's --help, so "-p" is not found in "--plan"."""

    def test_a_short_flag_is_not_found_inside_a_longer_flag(self):  # "-p" in "--plan" is not "-p"
        help_text = "usage: claude [options]\n  --plan     Start in plan mode\n  --model <id>  The model\n"
        with self.assertRaises(aip.Failed) as caught:
            aip.headless_check("claude", help_text)
        self.assertIn("does not name -p:", str(caught.exception))

    def test_a_short_flag_on_its_own_is_found(self):
        help_text = "usage: claude [options]\n  -p, --print  Print and exit\n  --model <id>  The model\n"
        self.assertEqual(aip.headless_check("claude", help_text), ["-p", "--model"])

    def test_a_subcommand_is_not_found_inside_a_longer_word(self):  # "run" in "runner" is not "run" (phi's declared subcommand)
        with self.assertRaises(aip.Failed) as caught:
            aip.headless_check("phi", "usage: phi <command>\n  runner  Run a task\n  -p, --print PROMPT\n  --model <id>\n")
        self.assertIn("run", str(caught.exception))

    def test_a_flag_is_not_found_inside_a_hyphenated_longer_flag(self):  # "--model" in "--model-id" is not "--model"
        help_text = "usage: claude [options]\n  -p  Print\n  --model-id <id>  The model\n"
        with self.assertRaises(aip.Failed) as caught:
            aip.headless_check("claude", help_text)
        self.assertIn("--model", str(caught.exception))


class HappyPathTest(unittest.TestCase):
    """A fake release probed end to end: the pin printed is the one engine/setup/install.py installs."""

    def test_the_probe_prints_the_pin_it_measured_and_records_the_run(self):
        release = Release(self)
        code, text, out = run(self, release, [])
        self.assertEqual(code, 0, text)
        pin = printed_pin(text)
        self.assertEqual(pin["sha256"], release.sha)
        self.assertEqual(pin["version"], "0.29.9")
        self.assertEqual(pin["archive"], "tar.gz")
        self.assertEqual(pin["member"], "phi")
        self.assertEqual(pin["bin"], "phi")
        self.assertEqual(pin["platform"], "linux-x64")
        self.assertEqual(pin["url"], release.archive.as_uri())
        record = json.loads((out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(record["pin"], pin)
        for key in ("install_seconds", "asset_bytes", "help_bytes", "headless_flags", "smoke", "tag", "source"):
            self.assertIn(key, record)
        self.assertEqual(record["tag"], "v0.29.9")

    def test_the_printed_pin_installs_through_setup_and_the_agent_is_selectable(self):
        release = Release(self)
        code, text, _ = run(self, release, [])
        self.assertEqual(code, 0, text)
        pin = printed_pin(text)
        pins = json.loads(json.dumps(PINS))
        pins["workers"]["phi"] = pin
        pins["unavailable"].pop("phi")
        pins_path = Path(tempfile.mkdtemp(prefix="aip-setup-"))
        self.addCleanup(shutil.rmtree, pins_path, True)
        (pins_path / "pins.json").write_text(json.dumps(pins), encoding="utf-8")
        runner_temp = pins_path / "runner-temp"
        runner_temp.mkdir()
        env = {"PATH": "/usr/bin:/bin", "RUNNER_TEMP": str(runner_temp), "HOME": str(pins_path), "LANG": "C.UTF-8",
               "PRESET": "phi-only", "PRESET_JSON": json.dumps({"name": "phi-only", "tiers": {
                   "build": ["phi:openai/gpt-5"], "review": ["phi:anthropic/claude-sonnet-5-5"]}})}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(install.main(env, pins_path / "pins.json"), 0)
        self.assertIn("setup: phi 0.29.9 installed", out.getvalue())
        manifest = json.loads((runner_temp / install.MANIFEST).read_text(encoding="utf-8"))
        self.assertIn("phi", manifest["workers"])

    def test_the_headless_smoke_runs_the_downloaded_cli_with_no_key_and_no_key_reaches_its_environment(self):
        release = Release(self)
        secret = "sk-" + "probe-test-not-a-key"  # built from parts, so the tree holds no API key shape
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": secret, "XAI_API_KEY": secret}):
            code, text, out = run(self, release, [])
        self.assertEqual(code, 0, text)
        self.assertNotIn(secret, text, "a key value is never printed")
        seen = json.loads((out / "home" / "env.json").read_text(encoding="utf-8"))
        self.assertNotIn("OPENAI_API_KEY", seen)
        self.assertNotIn("XAI_API_KEY", seen)
        smoke = (out / "smoke" / "phi.version.txt").read_text(encoding="utf-8")
        self.assertIn("0.29.9", smoke)
        record = json.loads((out / "result.json").read_text(encoding="utf-8"))
        self.assertTrue(any(line.startswith("phi unknown_flag exit=2") for line in record["smoke"]), record["smoke"])


if __name__ == "__main__":
    unittest.main()
