"""The Python lint: ruff with the pyflakes rules (F) only, pinned in ci.yml and named in AGENTS.md, and the tree is clean under it.

CI installs the pinned ruff before the unit tests, so the tree test runs there with ruff on the PATH and fails if it is missing.
Locally it runs when ruff is in .venv or on the PATH, and is skipped otherwise.
"""

import os
import re
import shutil
import subprocess
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
AGENTS = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
PIN = "0.17.6"  # the ruff version ci.yml installs and AGENTS.md names
PINNED = re.compile(rf"ruff=={re.escape(PIN)}(?![\w.])")  # the pin itself, not a longer version such as 0.17.60


def ruff_binary() -> str | None:
    local = ROOT / ".venv" / "bin" / "ruff"
    if local.is_file():
        return str(local)
    return shutil.which("ruff")


class PythonLintWiringTest(unittest.TestCase):
    def install_step(self) -> str:
        start = CI.index("- name: Install lint tools (pinned)")
        return CI[start:CI.index("- name: Unit tests", start)]

    def test_ci_installs_ruff_at_the_pin_and_nothing_unpinned(self):  # mutant: ruff without ==, or another version
        install = self.install_step()
        self.assertRegex(install, PINNED)
        self.assertIsNone(re.search(r"\bruff(?!==)", install), "ruff is installed without a pin")

    def test_ci_runs_ruff_check_on_the_tree_after_it_is_installed(self):  # mutant: the step is dropped, or runs before the install
        self.assertRegex(CI, r"(?m)^ +run: ruff check \.$")
        self.assertGreater(CI.index("run: ruff check ."), CI.index("- name: Install lint tools (pinned)"))

    def test_agents_names_the_same_ruff_pin_and_the_command_ci_runs(self):  # mutant: AGENTS drops the command or another pin
        self.assertRegex(AGENTS, PINNED)
        self.assertIn("`ruff check .`", AGENTS)


class PythonLintConfigTest(unittest.TestCase):
    def test_the_config_selects_the_pyflakes_rules_and_nothing_else(self):  # mutant: E or W selected, or an extend-select added
        config = tomllib.loads((ROOT / "ruff.toml").read_text(encoding="utf-8"))
        self.assertEqual(config, {"lint": {"select": ["F"]}})


class PythonLintTreeTest(unittest.TestCase):
    def test_the_tree_is_clean_under_the_pyflakes_rules(self):  # mutant: an unused import or an undefined name in an engine module
        binary = ruff_binary()
        if binary is None:
            if os.environ.get("CI"):
                self.fail("ruff is not on the PATH in CI: the lint install step did not put it there")
            self.skipTest("ruff is not installed here (CI installs it before the unit tests)")
        done = subprocess.run([binary, "check", "--no-cache", "--config", str(ROOT / "ruff.toml"), "--output-format", "concise",
                               str(ROOT)], cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
