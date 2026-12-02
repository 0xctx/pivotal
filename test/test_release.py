"""tools/release.py: the release trees from HEAD are checked before anything is written, and the tool prints the commands
for the owner to run, never runs them (CONTRIBUTING.md "Releases and pins").

Every fixture is a git repository this test makes in its own temp directory. The tool runs as a subprocess with a clean
environment (HOME and the git config are the fixture's own), with no network and no real remote. The strings the scan
refuses are built at run time, so this file holds none of them and the scan of the tree stays clean of it.
"""

import importlib.util
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "release.py"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"


def _tool_module():
    spec = importlib.util.spec_from_file_location("release_tool", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AUTHOR_EMAIL = _tool_module().RELEASE_EMAIL  # the one address the tool allows; read from the tool, not repeated here
OLD_EMAIL = "old-author" + "@gmail.com"  # a real-looking domain: a reserved name passes the scan, see the exemption tests
HOME_PATH = "/" + "home/someone/work"
PLACEHOLDER = "__PIVOTAL_" + "ENGINE__"
# A token of each shape the scan names, built so that no literal in this file matches the scan.
SECRET_SHAPES = (
    "KGA" + "T_0123456789abcdef0123",
    "gh" + "p_0123456789abcdefgh",
    "github_" + "pat_0123456789abcdefgh",
    "s" + "k-0123456789abcdefgh",
    "g" + "sk_0123456789abcdefgh",
    "AI" + "za0123456789abcdefgh",
)
AUTHOR_COMMIT = f'git -c user.name=0xctx -c user.email={AUTHOR_EMAIL} commit -q -m "Pivotal v2"'
CLEAN = {
    "README.md": "# Pivotal\n\nA clean tree.\n",
    "CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n- a change not yet released\n\n## v2\n\n- The first fresh root.\n",
    "docs/AUTHORS.md": f"Release author: {AUTHOR_EMAIL}\n",
    "templates/caller.yml": f"repository: {PLACEHOLDER}\n",
    "starter/README.md": "# Starter\n",
    "tools/render_starter.py": "print('render')\n",
    "gh-piv/README.md": "# gh-piv\n",
    "gh-piv/piv/__init__.py": "VERSION = 2\n",
    "engine/doors.json": '{"doors": {}, "workers": {}}\n',  # the v2 gh-piv tree carries it as piv/doors.json
}
# The printed text, golden: OUT is the --out directory, SHA12 the first twelve characters of HEAD.
STAGING_GOLDEN = "\n".join([
    "staging: HEAD SHA12, 9 files, scanned clean, in OUT",
    "Run these yourself, in order. This tool runs none of them.",
    "",
    "cd OUT",
    "git init -q -b main",
    "git add -A",
    AUTHOR_COMMIT,
    "git remote add origin https://github.com/0xctx/pivotal-next.git",
    "git push --force origin HEAD:main",
]) + "\n"
V2_GOLDEN = "\n".join([
    "v2: HEAD SHA12, pivotal 9 files, gh-piv 3 files, scanned clean, in OUT",
    "release notes: OUT/release-notes-v2.md (the CHANGELOG's ## v2 section)",
    "Run these yourself, in order. This tool runs none of them.",
    "",
    "cd OUT/pivotal",
    "git init -q -b main",
    "git add -A",
    AUTHOR_COMMIT,
    "git remote add origin https://github.com/0xctx/pivotal.git",
    "git push --force origin HEAD:main",
    "git tag v2",
    "git push origin v2",
    'gh release create v2 --repo 0xctx/pivotal --title "Pivotal v2" --notes-file OUT/release-notes-v2.md',
    "",
    "cd OUT/gh-piv",
    "git init -q -b main",
    "git add -A",
    AUTHOR_COMMIT,
    "git remote add origin https://github.com/0xctx/gh-piv.git",
    "git push --force origin HEAD:main",
    "git tag v2",
    "git push origin v2",
    'gh release create v2 --repo 0xctx/gh-piv --title "Pivotal v2" --notes-file OUT/release-notes-v2.md',
    "",
    "# the starter is rendered for the pushed v2 commit, then pushed as a new repo",
    'SHA=$(git -C OUT/pivotal rev-parse HEAD)',
    'python3 OUT/pivotal/tools/render_starter.py "$SHA" OUT/starter',
    "cd OUT/starter",
    "git init -q -b main",
    "git add -A",
    'git -c user.name=0xctx -c user.email=' + AUTHOR_EMAIL + ' commit -q -m "Pivotal v2 starter"',
    "git remote add origin https://github.com/0xctx/pivotal-starter.git",
    "git push origin HEAD:main",
    "",
    "# the sandbox is re-pinned to the v2 tag (piv init pins the commit the tag points at)",
    "gh piv init 0xctx/piv-sandbox-private --check 'test -s README.md' --preset free-kaggle --level prepare --release v2 --update",
]) + "\n"
CLEANUP_GOLDEN = "\n".join([
    "cleanup: the public repos end fully fresh, with v2 as the only commit and the only tag.",
    "Run these yourself, after the final live run. This tool runs none of them.",
    "",
    "# check the tags first; this is safe only because the sandbox is already on v2 (its pin is the v2 commit)",
    "git ls-remote --tags https://github.com/0xctx/pivotal.git",
    "git ls-remote --tags https://github.com/0xctx/gh-piv.git",
    "",
    "gh release delete v1 --repo 0xctx/pivotal --cleanup-tag --yes",
    "gh release delete v1.1 --repo 0xctx/pivotal --cleanup-tag --yes",
    "gh release delete v1 --repo 0xctx/gh-piv --cleanup-tag --yes",
    "gh release delete v1.1 --repo 0xctx/gh-piv --cleanup-tag --yes",
    "",
    "# only for a v1 or v1.1 tag that ls-remote still lists and that has no release left:",
    "git push --delete https://github.com/0xctx/pivotal.git refs/tags/v1",
    "git push --delete https://github.com/0xctx/pivotal.git refs/tags/v1.1",
    "git push --delete https://github.com/0xctx/gh-piv.git refs/tags/v1",
    "git push --delete https://github.com/0xctx/gh-piv.git refs/tags/v1.1",
    "",
    "gh repo delete 0xctx/pivotal-next --yes",
]) + "\n"


def _flat(text: str) -> str:
    return " ".join(text.split())


class ReleaseToolTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.repo = self.base / "repo"
        self.out = self.base / "out"
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home),
                    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}

    def tearDown(self):
        self.temp.cleanup()

    def make_repo(self, files=None, links=None):
        files = CLEAN if files is None else files
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        for name, target in (links or {}).items():
            os.symlink(target, self.repo / name)
        self.git("add", "-A")
        self.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "commit", "-q", "-m", "fixture")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, env=self.env)

    def tool(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=str(cwd or self.repo), env=env or self.env,
                              capture_output=True, text=True, check=False)

    def normal(self, text, out):
        text = text.replace(str(out.resolve()), "OUT")
        return re.sub(r"HEAD [0-9a-f]{12}", "HEAD SHA12", text)

    def assertRefused(self, result, *needles):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "", "a refusal prints no commands")
        self.assertIn("refused", result.stderr)
        for needle in needles:
            self.assertIn(needle, result.stderr)
        self.assertFalse(self.out.exists(), "a refusal writes nothing")


class TheTreesAndTheCommands(ReleaseToolTest):
    def test_staging_writes_the_tree_and_prints_the_commands_golden(self):
        self.make_repo()
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.normal(result.stdout, self.out), STAGING_GOLDEN)
        self.assertEqual((self.out / "README.md").read_text(encoding="utf-8"), CLEAN["README.md"])
        self.assertFalse((self.out / ".git").exists(), "the tree is the archive, not a checkout")

    def test_v2_writes_both_trees_and_the_notes_and_prints_the_commands_golden(self):
        self.make_repo()
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.normal(result.stdout, self.out), V2_GOLDEN)
        self.assertTrue((self.out / "pivotal" / "README.md").is_file())
        self.assertTrue((self.out / "gh-piv" / "piv" / "__init__.py").is_file())
        notes = (self.out / "release-notes-v2.md").read_text(encoding="utf-8")
        self.assertIn("## v2", notes)
        self.assertIn("The first fresh root.", notes)
        self.assertNotIn("## Unreleased", notes, "only the v2 section goes into the release notes")

    def test_a_tree_with_a_mode_bit_keeps_it(self):  # mutant: the executable bit is not restored
        self.make_repo()
        script = self.repo / "tools" / "run.sh"
        script.write_text("#!/bin/sh\n", encoding="utf-8")
        script.chmod(0o755)
        self.git("add", "-A")
        self.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.com", "commit", "-q", "-m", "mode")
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.access(self.out / "tools" / "run.sh", os.X_OK))

    def test_staging_needs_an_out_directory(self):  # mutant: the --out check is skipped, the tool runs and fails in build
        self.make_repo()
        result = self.tool("--target", "staging")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_non_empty_out_directory_refuses_and_is_left_alone(self):  # mutant: no check, the tool writes into it
        self.make_repo()
        self.out.mkdir()
        (self.out / "keep.txt").write_text("mine\n", encoding="utf-8")
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("new or empty directory", result.stderr)
        self.assertEqual([p.name for p in self.out.iterdir()], ["keep.txt"])


class TheChecks(ReleaseToolTest):
    def test_each_secret_shape_refuses_and_its_value_is_not_printed(self):  # mutant: the secret check is skipped
        for shape in SECRET_SHAPES:
            with self.subTest(shape=shape[:4]):
                self.make_repo({**CLEAN, "notes/leak.txt": f"token {shape} here\n"})
                result = self.tool("--target", "staging", "--out", str(self.out))
                self.assertRefused(result, "notes/leak.txt:1")
                self.assertNotIn(shape, result.stdout + result.stderr)
                shutil.rmtree(self.repo)

    def test_a_secret_split_across_a_line_break_refuses(self):  # mutant: the whitespace-squashed view is not scanned
        shape = SECRET_SHAPES[0]
        self.make_repo({**CLEAN, "notes/wrapped.txt": f"{shape[:6]}\n{shape[6:]}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "split across whitespace")
        self.assertNotIn(shape, result.stdout + result.stderr)

    def test_a_key_prefix_inside_a_longer_word_is_not_a_secret(self):  # mutant: the word boundary is dropped
        self.make_repo({**CLEAN, "notes/words.txt": "a task-management-system-tool and a risk-based plan\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_email_other_than_the_release_authors_refuses(self):  # mutant: the email check is skipped
        self.make_repo({**CLEAN, "notes/contact.txt": f"reach {OLD_EMAIL}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "notes/contact.txt:1", "an email address other than the release author's")
        self.assertNotIn(OLD_EMAIL, result.stdout + result.stderr)

    def test_an_email_on_a_bare_host_refuses(self):  # mutant: the domain needs a dot, so an address on a bare host publishes unflagged
        bare = "dev" + "@localhost"
        self.make_repo({**CLEAN, "notes/local.txt": f"commit as {bare}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "notes/local.txt:1", "an email address other than the release author's")
        self.assertNotIn(bare, result.stdout + result.stderr)

    def test_an_email_on_this_machine_refuses_by_its_name_and_its_short_name(self):  # mutant: only localhost is a bare host
        name = socket.gethostname().lower()
        short = name.split(".")[0]
        self.make_repo({**CLEAN, "notes/full.txt": f"commit as dev@{name}\n", "notes/short.txt": f"commit as dev@{short}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "notes/full.txt:1", "notes/short.txt:1")
        self.assertNotIn(f"dev@{name}", result.stderr)
        self.assertNotIn(f"dev@{short}", result.stderr)

    def _an_address_passes(self, address):
        self.make_repo({**CLEAN, "notes/fixture.txt": f"reach {address}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_address_on_example_com_passes(self):  # mutant: a reserved name is refused like any other domain
        self._an_address_passes("someone@example.com")

    def test_an_address_on_example_org_passes(self):  # mutant: example.org is not in the reserved names
        self._an_address_passes("someone@example.org")

    def test_an_address_on_example_net_passes(self):  # mutant: example.net is not in the reserved names
        self._an_address_passes("someone@example.net")

    def test_a_plus_tagged_address_on_a_reserved_name_passes(self):  # mutant: the local part with a '+' is refused
        self._an_address_passes("1+someone@example.com")

    def test_the_engine_identity_passes(self):  # mutant: the engine's own address is refused like any other
        self._an_address_passes("pivotal@users.noreply.github.com")

    def test_a_numbered_noreply_address_of_a_real_account_refuses(self):  # mutant: the whole noreply domain is exempt
        # Built with the '@' apart, so this file holds no address that the scan would read.
        address = "12345+jane" + "@users.noreply.github.com"
        self.make_repo({**CLEAN, "notes/contact.txt": f"reach {address}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "notes/contact.txt:1")
        self.assertNotIn(address, result.stdout + result.stderr)

    def test_an_address_on_an_invalid_name_passes(self):  # mutant: the .invalid suffix is not exempt
        self._an_address_passes("someone@mail.invalid")

    def test_an_address_on_a_test_name_passes(self):  # mutant: the .test suffix is not exempt
        self._an_address_passes("someone@mail.test")

    def test_an_address_on_an_example_name_passes(self):  # mutant: the .example suffix is not exempt
        self._an_address_passes("someone@mail.example")

    def test_a_real_looking_address_and_a_near_miss_of_a_reserved_name_refuse(self):  # mutant: the match is a prefix
        # Built with the '@' apart, so this file holds no address that the scan would read.
        near_misses = ("someone" + "@example.com.au", "someone" + "@myexample.com", "someone" + "@mail.invalid.net",
                       "someone" + "@users.noreply.github.com.evil.net")
        for number, address in enumerate((OLD_EMAIL, *near_misses)):
            with self.subTest(address=number):
                self.make_repo({**CLEAN, "notes/contact.txt": f"reach {address}\n"})
                result = self.tool("--target", "staging", "--out", str(self.out))
                self.assertRefused(result, "notes/contact.txt:1")
                self.assertNotIn(address, result.stdout + result.stderr)
                shutil.rmtree(self.repo)

    def test_a_pinned_action_ref_does_not_refuse(self):  # mutant: any word@word is an address, so a pinned ref refuses
        ref = "uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n"
        self.make_repo({**CLEAN, ".github/workflows/ci.yml": f"steps:\n  - {ref}"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_branch_ref_in_code_does_not_refuse(self):  # mutant: any word@word is an address, so score@head refuses
        self.make_repo({**CLEAN, "engine/hill.py": "best = score@head\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_dotless_ref_after_a_path_is_not_an_address(self):  # mutant: the path character before the local part is ignored
        self.make_repo({**CLEAN, "notes/ref.txt": "uses: owner/repo@localhost\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_path_under_home_refuses(self):  # mutant: the home-directory check is skipped
        self.make_repo({**CLEAN, "notes/where.txt": f"run in {HOME_PATH}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "notes/where.txt:1", "a path under " + HOME_PATH.split("someone")[0])

    def test_a_sysop_or_archive_path_refuses(self):  # mutant: the special-path check is skipped
        for name in (".sysop/plan.md", "docs/.archive/old.md"):
            with self.subTest(path=name):
                self.make_repo({**CLEAN, name: "plan\n"})
                result = self.tool("--target", "staging", "--out", str(self.out))
                self.assertRefused(result, f"{name}: a .sysop or .archive path")
                shutil.rmtree(self.repo)

    def test_the_placeholder_refuses_outside_templates_and_starter(self):  # mutant: the placeholder check is skipped
        self.make_repo({**CLEAN, "engine/leak.py": f"ENGINE = '{PLACEHOLDER}'\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "engine/leak.py:1", f"the {PLACEHOLDER} placeholder outside templates/ and starter/")

    def test_the_placeholder_is_allowed_in_starter(self):  # mutant: starter/ is dropped from PLACEHOLDER_DIRS
        self.make_repo({**CLEAN, "starter/caller.yml": f"repository: {PLACEHOLDER}\n"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_placeholder_is_allowed_in_the_docs_step_and_the_two_piv_modules(self):  # mutant: the allowed list is dropped
        files = {path: f"engine: {PLACEHOLDER}\n" for path in ("docs/QUICKSTART.md", "gh-piv/piv/fleet.py", "gh-piv/piv/init.py")}
        self.make_repo({**CLEAN, **files})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_placeholder_still_refuses_in_another_doc_or_piv_module(self):  # mutant: the allowed list matches more
        for path in ("docs/EXAMPLES.md", "gh-piv/piv/other.py"):
            with self.subTest(path=path):
                self.make_repo({**CLEAN, path: f"engine: {PLACEHOLDER}\n"})
                result = self.tool("--target", "staging", "--out", str(self.out))
                self.assertRefused(result, f"{path}:1", f"the {PLACEHOLDER} placeholder outside templates/ and starter/")
                shutil.rmtree(self.repo)

    def test_v2_allows_the_placeholder_in_the_piv_modules_of_the_gh_piv_tree(self):  # mutant: the allowed paths are matched within the tree
        files = {"gh-piv/piv/init.py": f"ENGINE = '{PLACEHOLDER}'\n", "gh-piv/piv/fleet.py": f"ENGINE = '{PLACEHOLDER}'\n"}
        self.make_repo({**CLEAN, **files})
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_v2_still_refuses_the_placeholder_elsewhere_in_the_gh_piv_tree(self):  # mutant: the whole gh-piv tree is exempt
        self.make_repo({**CLEAN, "gh-piv/piv/other.py": f"ENGINE = '{PLACEHOLDER}'\n"})
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertRefused(result, "gh-piv/piv/other.py:1", f"the {PLACEHOLDER} placeholder outside templates/ and starter/")

    def test_a_tree_shaped_like_the_fixed_files_passes(self):  # the fixed shapes, each as the fixed file writes it
        files = {
            "docs/QUICKSTART.md": f"Replace {PLACEHOLDER} with the release.\n",
            "gh-piv/piv/runner.py": 'HOME = "/" + "home/" + USER\n',
            "test/test_token.py": 'value = "ghp_" + "0123456789abcdefgh"\n',
            "test/test_pin.py": 'ref = "land.yml" + "@" + "v1.0.0"\nurl = "https://user:pw" + "@" + "github.com/x"\n',
            "test/test_mail.py": 'sender = "someone" + "@example.com"\n',
            "test/test_unit.py": 'unit = "pv-runner" + "@" + "1.service"\n',
        }
        self.make_repo({**CLEAN, **files})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_symlink_refuses_and_is_not_dropped(self):  # mutant: the symlink is dropped without a refusal
        self.make_repo(links={"latest.md": "README.md"})
        result = self.tool("--target", "staging", "--out", str(self.out))
        self.assertRefused(result, "latest.md: not a regular file")

    def test_v2_refuses_without_the_starter_and_writes_nothing(self):  # mutant: the starter check is skipped
        files = {name: text for name, text in CLEAN.items() if not name.startswith("starter/")
                 and name != "tools/render_starter.py"}
        self.make_repo(files)
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertRefused(result, "v2 needs starter/ and tools/render_starter.py at HEAD")

    def test_v2_ships_the_door_table_into_gh_piv_byte_for_byte(self):  # mutant: the gh-piv tree has no piv/doors.json, or another copy
        self.make_repo()
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertEqual(result.returncode, 0, result.stderr)
        shipped = (self.out / "gh-piv" / "piv" / "doors.json").read_bytes()
        self.assertEqual(shipped, CLEAN["engine/doors.json"].encode("utf-8"))
        self.assertEqual(shipped, (self.out / "pivotal" / "engine" / "doors.json").read_bytes())

    def test_v2_refuses_without_the_door_table_and_writes_nothing(self):  # mutant: the door table is not checked, gh-piv ships without it
        files = {name: text for name, text in CLEAN.items() if name != "engine/doors.json"}
        self.make_repo(files)
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertRefused(result, "v2 needs engine/doors.json at HEAD")

    def test_v2_refuses_a_gh_piv_tree_that_already_holds_a_door_table(self):  # mutant: the release copy overwrites a second file
        self.make_repo({**CLEAN, "gh-piv/piv/doors.json": "{}\n"})
        result = self.tool("--target", "v2", "--out", str(self.out))
        self.assertRefused(result, "already has piv/doors.json")

    def test_v2_refuses_without_a_non_empty_v2_section(self):  # mutant: the CHANGELOG section check is skipped
        for changelog in ("# Changelog\n\n## Unreleased\n\n- x\n", "# Changelog\n\n## v2\n\n## Unreleased\n"):
            with self.subTest(changelog=changelog[-20:]):
                self.make_repo({**CLEAN, "CHANGELOG.md": changelog})
                result = self.tool("--target", "v2", "--out", str(self.out))
                self.assertRefused(result, "## v2")
                shutil.rmtree(self.repo)


class TheCleanupAndThePrintedCommands(ReleaseToolTest):
    def test_cleanup_refuses_without_after_final_run_and_prints_nothing(self):  # mutant: it prints the deletes anyway
        result = self.tool("--target", "cleanup", cwd=self.base)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("--after-final-run", result.stderr)

    def test_cleanup_prints_the_deletes_after_the_final_run_golden(self):
        result = self.tool("--target", "cleanup", "--after-final-run", cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, CLEANUP_GOLDEN)

    def test_cleanup_takes_no_out_directory(self):
        result = self.tool("--target", "cleanup", "--after-final-run", "--out", str(self.out), cwd=self.base)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_no_printed_command_deletes_or_moves_v2(self):  # mutant: a printed line deletes or force-moves the v2 tag
        self.make_repo()
        outputs = [
            self.tool("--target", "staging", "--out", str(self.out)).stdout,
            self.tool("--target", "cleanup", "--after-final-run", cwd=self.base).stdout,
        ]
        out2 = self.base / "out2"
        outputs.append(self.tool("--target", "v2", "--out", str(out2)).stdout)
        forbidden = (
            re.compile(r"\btag\b.*(\s-f\b|--force\b|\s-d\b|--delete\b)"),
            re.compile(r"\brelease\s+delete\s+v2\b"),
            re.compile(r"(--delete|:)\S*\bv2\b"),
            re.compile(r"\bpush\b.*(\s-f\b|--force\b).*\bv2\b"),
        )
        for text in outputs:
            for line in text.splitlines():
                if line.lstrip().startswith("#"):
                    continue
                for pattern in forbidden:
                    self.assertIsNone(pattern.search(line), f"a printed command touches v2: {line}")
        self.assertIn("git tag v2", outputs[2])
        self.assertIn("git push origin v2", outputs[2])

    def test_the_tool_runs_no_push_tag_release_or_delete(self):  # mutant: the tool runs gh or pushes itself
        self.make_repo()
        bindir = self.base / "bin"
        bindir.mkdir()
        log = self.base / "calls.log"
        real_git = shutil.which("git", path=self.env["PATH"])
        (bindir / "git").write_text(f'#!/bin/sh\necho "git $*" >> "{log}"\nexec "{real_git}" "$@"\n', encoding="utf-8")
        (bindir / "gh").write_text(f'#!/bin/sh\necho "gh $*" >> "{log}"\nexit 97\n', encoding="utf-8")
        for name in ("git", "gh"):
            (bindir / name).chmod(0o755)
        env = {**self.env, "PATH": f"{bindir}{os.pathsep}{self.env['PATH']}"}
        self.assertEqual(self.tool("--target", "staging", "--out", str(self.out), env=env).returncode, 0)
        self.assertEqual(self.tool("--target", "v2", "--out", str(self.base / "out2"), env=env).returncode, 0)
        self.assertEqual(self.tool("--target", "cleanup", "--after-final-run", cwd=self.base, env=env).returncode, 0)
        calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        self.assertTrue(calls, "the git wrapper saw the archive and rev-parse calls")
        for call in calls:
            words = call.split()
            self.assertTrue(words[0] == "git", f"no gh call may run: {call}")
            rest = words[1:]
            if rest[:1] == ["-C"]:
                rest = rest[2:]
            self.assertIn(rest[0], ("archive", "rev-parse"), f"the tool runs only archive and rev-parse: {call}")


class ContributingOneTimeException(unittest.TestCase):
    def test_contributing_keeps_the_rule_and_names_no_future_cleanup(self):  # mutant: a future cleanup sentence comes back
        section = CONTRIBUTING.read_text(encoding="utf-8").split("## Releases and pins", 1)[1].split("\n## ", 1)[0]
        flat = _flat(section)
        self.assertIn("never moved, deleted or force-pushed", flat)
        self.assertNotIn("one-time", flat)
        self.assertNotIn("From v2 on, tags are never deleted.", flat)


if __name__ == "__main__":
    unittest.main()
