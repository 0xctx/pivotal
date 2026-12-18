"""The page's build and the PRD check, with no network: the tests validate.sh runs, and that piv's agents extend."""

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Page(unittest.TestCase):
    def test_demo_mode_reaches_only_its_own_origin(self):
        html, conf = load("build").render((ROOT / "site" / "index.html").read_text(), {})
        self.assertIn("connect-src 'self';", html)
        self.assertIn('"url": ""', conf)

    def test_a_secret_key_is_refused(self):
        with self.assertRaises(SystemExit):
            load("build").render("", {"supabase_url": "https://abcdefghij0123456789.supabase.co",
                                      "publishable_key": "sb_secret_abcdefghijkl"})

    def test_the_shipped_prds_pass(self):
        check = load("check_prd")
        for p in sorted((ROOT / "docs" / "prd").glob("*.md")):
            self.assertEqual(check.problems(p.read_text()), [], p.name)


if __name__ == "__main__":
    unittest.main()
