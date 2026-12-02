"""piv init (F3b): every write goes through gh, and gh is a fake here.

The fake gh (test/fakegh.py) logs each call, so a test can check what was sent and where, not only
what came back. No test reaches GitHub: PIV_GH always names the fake.
"""

import argparse
import base64
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import door_cases
import fakegh

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gh-piv"))

from piv import cli, init, runner  # noqa: E402
from engine import trust  # noqa: E402

CALLER = (ROOT / "templates" / "caller.yml").read_text(encoding="utf-8")
SHA = "1234567890abcdef1234567890abcdef12345678"
OLD = "abcdef1234567890abcdef1234567890abcdef12"  # the pin a caller carries before piv upgrade moves it
OTHER_OLD = "0987654321fedcba0987654321fedcba09876543"  # a second repo, on its own older pin
OTHER = "0xctx/piv-other"  # a second managed repo
FORK = "a/b"  # an engine a caller may pin instead of the default one
OWNER = "0xctx"
BROKEN = "0xctx/piv-broken"  # a third managed repo, whose caller cannot be read
BRANCH = f"pivotal/upgrade-{SHA[:12]}"  # the branch a protected repo's change goes to: one per release pin
HEAD = "fe" * 20  # the default branch's head, which a new pull request branch starts from
ZEROS = "0" * 40
REPO = "0xctx/piv-sandbox"
WORKFLOW = f"repos/{REPO}/contents/.github/workflows/pivotal.yml"
PERMISSIONS = f"repos/{REPO}/actions/permissions/workflow"
LABELS = {
    "pivotal", "pivotal:building", "pivotal:ready", "pivotal:landed", "pivotal:blocked",
    "pivotal:build", "pivotal:incident", "pivotal:docs",
}
VARIABLES = init.VARIABLES  # every variable Pivotal uses, so each read below has an answer

# The first screen of `piv --help`: four commands, then one `advanced:` line. Held here as its own list, on purpose:
# cli.FIRST and this table must agree, and a mutant that lists them all or drops one is red below, not silent.
FIRST_SCREEN = ("init", "do", "land", "now")

# Every command piv has, with an argv that parses. A command hidden from the parser (or renamed) is missing here and
# red: a command gone from cli.build_parser() fails its own subtest, and `piv help advanced` no longer lists it.
COMMANDS = {
    "init": ["init", REPO, "--check", "npm test"],
    "upgrade": ["upgrade"],
    "demo": ["demo"],
    "do": ["do", REPO, "add a CSV export"],
    "land": ["land", REPO],
    "fix": ["fix", REPO, "#12"],
    "stop": ["stop", REPO],
    "resume": ["resume"],
    "event": ["event", REPO, "--kind", "event", "--title", "T",
              "--link", f"https://github.com/{REPO}/actions/runs/1"],
    "doctor": ["doctor", REPO],
    "remove": ["remove", REPO],
    "preset": ["preset", REPO, "one-key"],
    "level": ["level", REPO, "watch"],
    "now": ["now"],
    "digest": ["digest"],
    "fleet": ["fleet", "setup", REPO],
    "kaggle": ["kaggle", "rotate"],
    "runner": ["runner", "add"],
    "help": ["help"],
}


def first_screen_problems(screen: str, names: set[str]) -> list[str]:
    """Why a `piv --help` first screen is wrong, or [] when it is right.

    It shows exactly FIRST_SCREEN before one `advanced:` line, each with a description and an example of its own, and
    that line names every other command in ``names`` and no word that is not one.
    """
    lines = screen.splitlines()
    at = next((i for i, line in enumerate(lines) if line.startswith("advanced:")), None)
    if at is None:
        return ["there is no `advanced:` line naming the other commands"]
    head, tail = "\n".join(lines[:at]), lines[at]
    problems = [] if "(piv help advanced)" in tail else ["the `advanced:` line does not say `piv help advanced`"]
    listed = re.findall(r"[a-z]+", tail.split("(")[0])  # the parenthetical is the hint, not a command
    for name in FIRST_SCREEN:
        if not re.search(rf"^\s+{name}\s+\S", head, re.MULTILINE):
            problems.append(f"{name} is not shown with a description before the `advanced:` line")
        if not re.search(rf"^\s+piv {name}\b", head, re.MULTILINE):
            problems.append(f"{name} has no example of its own before the `advanced:` line")
    for name in sorted(names - set(FIRST_SCREEN)):
        if re.search(rf"^\s+{name}\s", head, re.MULTILINE):
            problems.append(f"{name} is listed before the `advanced:` line, so the first screen shows more than four")
        if name not in listed:
            problems.append(f"the `advanced:` line does not name {name}")
    for word in sorted(set(listed) - names - {"advanced", "piv"}):
        problems.append(f"the `advanced:` line names {word}, which is not a command")
    return problems


def variable_now(value: str) -> dict:
    return fakegh.ok(json.dumps({"value": value}))


def assert_value_on_stdin(test: unittest.TestCase, call: dict) -> None:
    """A value goes to gh on stdin: no ``--body`` or ``-b`` flag, since gh reads the value from stdin then."""
    for arg in call["args"]:
        test.assertFalse(arg.startswith("--body") or arg == "-b", f"{call['args']} passes a value as a flag")
    test.assertNotIn("--body-file", call["args"])


LISTING = f"api repos/{REPO}/actions/workflows"  # gh api: the repo's workflows
WORKFLOW_NAMES = ("CI", "pivotal")  # the repo's workflows: the caller's own name is listed, and is never watched


def workflows(names, *, total: int | None = None, files: dict | None = None) -> dict:
    """gh api repos/O/R/actions/workflows: each name at its file, the caller's file named pivotal.yml."""
    listed = [
        {"name": name, "path": (files or {}).get(name, ".github/workflows/pivotal.yml" if name == "pivotal" else f".github/workflows/{name.lower()}.yml")}
        for name in names
    ]
    return fakegh.ok(json.dumps({"total_count": len(listed) if total is None else total, "workflows": listed}))


def permission(*, can_open_prs: bool) -> str:
    return json.dumps(
        {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": can_open_prs}
    )


# The workflow_run key of a caller (not the word: the template's zizmor comment names it too).
RED_MAIN_KEY = re.compile(r"^\s*workflow_run:", re.MULTILINE)


def assert_no_empty_workflows_list(test: unittest.TestCase, text: str) -> None:
    """No caller piv writes holds an empty ``workflows:`` list: GitHub refuses the file, with 0 jobs run."""
    test.assertIsNone(re.search(r"^\s*workflows:\s*\[\s*\]", text, re.MULTILINE), text)
    test.assertNotRegex(text, r"(?m)^\s*workflows:\s*$")


class PivTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.gh = fakegh.FakeGh(self.root / "bin")
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self._tmp.cleanup()

    def piv(self, *args: str, env: dict[str, str] | None = None) -> int:
        # Never a terminal here: a run from a real terminal must not prompt (KeyPromptTest answers its own prompts).
        return cli.main(["init", *args], self.gh.env() if env is None else env, self.out, self.err, terminal=lambda: False)

    def happy_path(self, *, existing: str | None = None, permissions=(False, True), replace=None):
        """Routes for a clean run: the latest release resolves to SHA, and every write succeeds.

        ``permissions`` gives the Actions setting's answers in order (the last one repeats), and
        ``replace`` maps an exact needle to the answers that replace its default, so one step can
        fail without a second copy of the others.
        """
        if existing is None:
            caller_now = fakegh.not_found()
        else:
            blob = {"sha": "b10b", "content": base64.b64encode(existing.encode()).decode()}
            caller_now = fakegh.ok(json.dumps(blob))
        answers = {
            f"api repos/{init.ENGINE_REPO}/releases/latest": [fakegh.ok(json.dumps({"tag_name": "v1.0.0"}))],
            f"api repos/{init.ENGINE_REPO}/commits/v1.0.0": [fakegh.ok(json.dumps({"sha": SHA}))],
            f"templates/caller.yml?ref={SHA}": [fakegh.ok(CALLER)],
            f"api {WORKFLOW}": [caller_now],
            f"api -X PUT {WORKFLOW}": [fakegh.ok("{}")],
            f"api -X PUT {PERMISSIONS}": [fakegh.ok("{}")],
            f"api repos/{REPO}/actions/workflows": [workflows(WORKFLOW_NAMES)],
            "variable set": [fakegh.ok()],
            "secret set": [fakegh.ok()],
            "label create": [fakegh.ok()],
            "repo edit": [fakegh.ok()],
            # A public repo by default, so init prints no data-use note; a test overrides this with `replace`.
            "repo view": [fakegh.ok(json.dumps({"visibility": "PUBLIC"}))],
            f"api repos/{REPO}/actions/permissions/workflow": [
                fakegh.ok(permission(can_open_prs=value)) for value in permissions
            ],
            **{f"api repos/{REPO}/actions/variables/{name}": [fakegh.not_found()] for name in VARIABLES},
        }
        answers.update(replace or {})
        for needle, values in answers.items():
            self.gh.route(needle, *values)
        # init reads your login before any write: this operator owns OWNER, so REPO is yours (exact: "api user" is in no other path)
        self.gh.route("api user", fakegh.ok(json.dumps({"login": OWNER})), exact=True)

    def calls(self, *words: str) -> list[dict]:
        """The calls whose argv begins with ``words``."""
        return [c for c in self.gh.calls() if c["args"][: len(words)] == list(words)]

    def caller_put(self) -> dict:
        puts = [c for c in self.gh.calls() if c["args"][:3] == ["api", "-X", "PUT"] and WORKFLOW in c["args"][3]]
        self.assertEqual(len(puts), 1, "expected exactly one write of the caller file")
        return json.loads(puts[0]["stdin"])


class RunnerLoginLinesTest(unittest.TestCase):
    def test_no_login_line_the_runner_prints_names_agy(self):  # mutant: an agy login line restored to runner.LOGIN_LINES
        for line in runner.LOGIN_LINES:
            self.assertFalse(line.strip().startswith("agy"), line)


class InitWritesTest(PivTest):
    def test_writes_the_caller_pinned_to_the_release_with_no_placeholder_left(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        body = self.caller_put()
        written = base64.b64decode(body["content"]).decode("utf-8")
        expected = CALLER.replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO).replace(ZEROS, SHA).replace(
            init.CI_PLACEHOLDER, '"CI"'
        )
        self.assertEqual(written, expected)
        self.assertNotIn(ZEROS, written)
        self.assertNotIn(init.ENGINE_PLACEHOLDER, written)
        self.assertNotIn("sha", body)  # a new file carries no blob sha

    def test_an_existing_caller_is_updated_by_its_blob_sha_when_update_is_given(self):
        self.happy_path(existing="old: caller\n")
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--update"), 0, self.err.getvalue())
        self.assertEqual(self.caller_put()["sha"], "b10b")

    def test_an_identical_caller_is_not_rewritten(self):
        existing = CALLER.replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO).replace(ZEROS, SHA).replace(
            init.CI_PLACEHOLDER, '"CI"'
        )
        self.happy_path(existing=existing)
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])
        self.assertIn("already current", self.out.getvalue())

    def test_sets_the_labels_the_plan_names_with_force(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        created = self.calls("label", "create")
        self.assertEqual({c["args"][2] for c in created}, LABELS)
        for call in created:
            self.assertIn("--force", call["args"])
            self.assertEqual(call["args"][call["args"].index("--repo") + 1], REPO)

    def test_the_untrusted_preset_is_named_as_not_set_because_init_has_no_value_for_it(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertIn("PIVOTAL_UNTRUSTED_PRESET: not set", self.out.getvalue())
        self.assertNotIn("PIVOTAL_UNTRUSTED_PRESET: was", self.out.getvalue())
        self.assertEqual([c for c in self.calls("variable", "set") if c["args"][2] == "PIVOTAL_UNTRUSTED_PRESET"], [])

    def test_adds_the_pivotal_topic(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertEqual(self.calls("repo", "edit")[0]["args"], ["repo", "edit", REPO, "--add-topic", "pivotal"])

    def test_sets_check_setup_preset_and_level_as_variables_read_from_stdin(self):
        self.happy_path()
        args = ["--check", "npm test", "--setup", "npm ci",
                "--preset", "claude-sub", "--level", "ask"]
        self.assertEqual(self.piv(REPO, *args), 0, self.err.getvalue())
        values = {c["args"][2]: c["stdin"] for c in self.calls("variable", "set")}
        self.assertEqual(values, {
            "PIVOTAL_CHECK": "npm test",
            "PIVOTAL_SETUP": "npm ci",
            "PIVOTAL_PRESET": "claude-sub",
            "PIVOTAL_LEVEL": "ask",
            "PIVOTAL_PRIOR_CAN_APPROVE_PRS": "false",  # the value init replaced, kept for piv remove
        })
        for call in self.calls("variable", "set"):
            assert_value_on_stdin(self, call)

    def test_start_flag_is_refused(self):
        self.happy_path()
        with contextlib.redirect_stderr(io.StringIO()) as stderr:  # argparse writes its refusal to stderr itself
            rc = self.piv(REPO, "--check", "npm test", "--start", "npm start")
        self.assertEqual(rc, 2)
        self.assertIn("unrecognized arguments: --start", stderr.getvalue())

    def test_level_defaults_to_prepare_and_unset_optional_inputs_are_not_written(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        values = {c["args"][2]: c["stdin"] for c in self.calls("variable", "set")}
        self.assertEqual(values, {
            "PIVOTAL_CHECK": "npm test", "PIVOTAL_PRESET": "free-kaggle", "PIVOTAL_LEVEL": "prepare",
            "PIVOTAL_PRIOR_CAN_APPROVE_PRS": "false",
        })

    def test_a_failed_step_stops_the_run_and_leaves_the_caller_unwritten(self):
        self.happy_path(replace={"label create": [fakegh.fail("gh: HTTP 500\n")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("label", self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT"), [])
        self.assertEqual(self.calls("api", PERMISSIONS), [])


class UnmeasuredLineInitTest(PivTest):
    """piv init prints one "unmeasured entry" line for each entry of the preset that its measured list does not mark
    (presets/*.json "measured"; docs/engines.md). A measured entry gets no line."""

    SUFFIX = " is not in the preset's measured list (docs/engines.md)"

    def unmeasured_lines(self) -> list[str]:
        return [line for line in self.out.getvalue().splitlines() if line.startswith("unmeasured entry: ")]

    def test_one_key_prints_one_line_for_each_of_its_two_unmeasured_entries(self):  # mutant: no lines are printed -> red
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "one-key"), 0, self.err.getvalue())
        self.assertEqual(self.unmeasured_lines(), [
            "unmeasured entry: omp:openrouter/deepseek/deepseek-v4-flash" + self.SUFFIX,
            "unmeasured entry: omp:openrouter/google/gemini-3-flash-preview" + self.SUFFIX,
        ])

    def test_recommended_prints_one_line_for_its_gemini_build_only(self):  # mutant: the Gemini build is marked, or no line prints -> red
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "recommended"), 0, self.err.getvalue())
        self.assertEqual(self.unmeasured_lines(), [
            "unmeasured entry: pi:google/gemini-3.6-flash" + self.SUFFIX,
        ])

    def test_free_kaggle_prints_no_line_for_its_measured_entries(self):  # mutant: every entry gets a line -> red
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "free-kaggle"), 0, self.err.getvalue())
        self.assertEqual(self.unmeasured_lines(), [
            "unmeasured entry: omp:openrouter/google/gemini-3-flash-preview" + self.SUFFIX,
        ])
        self.assertFalse(any("gpt-oss-120b" in line or "pi:kaggle" in line for line in self.unmeasured_lines()))


class ExperimentalLineInitTest(PivTest):
    """piv init prints UNMEASURED for an experimental preset and names its Kaggle model (docs/MODELS.md, section 7); a preset
    without the flag prints no such line."""

    def test_an_experimental_preset_prints_unmeasured_and_names_its_model(self):  # mutant: no line is printed -> red
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "experimental-bonsai"), 0, self.err.getvalue())
        self.assertIn("UNMEASURED: this preset is experimental and serves bonsai-2-27b, which no probe has measured "
                      "(docs/MODELS.md, section 7)", self.out.getvalue().splitlines())

    def test_a_preset_without_the_flag_prints_no_experimental_line(self):  # mutant: every preset says UNMEASURED -> red
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "free-kaggle"), 0, self.err.getvalue())
        self.assertNotIn("UNMEASURED: this preset", self.out.getvalue())


class DefaultPresetTest(PivTest):
    """With no --preset, init names the measured free default. docs/engines.md decides it: free-api is the default only
    when one of its rows says MEASURED, and otherwise free-kaggle is (the free-api rows are UNMEASURED, so free-kaggle)."""

    def expected_default(self) -> str:
        rows = (ROOT / "docs" / "engines.md").read_text(encoding="utf-8").splitlines()
        free_api = [row for row in rows if row.startswith("| `free-api` |")]
        measured = [row for row in free_api if re.search(r"(?<!UN)MEASURED", row)]
        return "free-api" if measured else "free-kaggle"

    def test_the_default_preset_is_the_one_the_docs_allow(self):  # mutant: DEFAULT_PRESET = "one-key" -> red
        self.assertEqual(init.DEFAULT_PRESET, self.expected_default())
        self.assertEqual(init.request(REPO, check="npm test").preset, self.expected_default())

    def test_init_without_a_preset_writes_the_default_as_pivotal_preset(self):  # mutant: the default is one-key -> red
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        values = {c["args"][2]: c["stdin"] for c in self.calls("variable", "set")}
        self.assertEqual(values["PIVOTAL_PRESET"], self.expected_default())

    def test_the_preset_help_names_the_default(self):  # mutant: the help still says one-key or names no default -> red
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["init", "--help"])
        helped = " ".join(out.getvalue().split())
        self.assertIn(f"--preset PRESET the model preset (default: {self.expected_default()}", helped)


class DataUseNoteTest(PivTest):
    """piv init warns once, on a private repo whose preset reaches a free tier that may train on the code it reviews
    (docs/engines.md "Data use"; .sysop B-free-tier-map.md)."""

    NOTE = "free tier may use the code it reviews"

    def test_a_private_repo_on_free_kaggle_prints_the_note_once(self):  # mutant: the note never prints -> red
        self.happy_path(replace={"repo view": [fakegh.ok(json.dumps({"visibility": "PRIVATE"}))]})
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "free-kaggle"), 0, self.err.getvalue())
        out = self.out.getvalue()
        self.assertEqual(out.count(self.NOTE), 1, out)

    def test_a_public_repo_prints_no_note(self):  # mutant: the note always prints -> red
        self.happy_path(replace={"repo view": [fakegh.ok(json.dumps({"visibility": "PUBLIC"}))]})
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "free-kaggle"), 0, self.err.getvalue())
        self.assertNotIn(self.NOTE, self.out.getvalue())


class RepoVisibilityAnswerTest(PivTest):
    """gh repo view --json visibility answers in uppercase (PRIVATE, PUBLIC, INTERNAL), as gh 2.87.3 does. The fakes
    used to answer lowercase, so piv init failed on the real gh and the suite never saw it (live finding L1)."""

    def visibility(self) -> str:
        return init.repo_visibility(init.Gh(str(self.gh.path), self.gh.env()), REPO)

    def test_the_real_gh_uppercase_answers_are_read_lowercased(self):  # mutant: the case-sensitive compare -> red
        for answer, expected in (("PRIVATE", "private"), ("PUBLIC", "public"), ("INTERNAL", "internal"), ("Private", "private")):
            with self.subTest(answer=answer):
                self.gh.route("repo view", fakegh.ok(json.dumps({"visibility": answer})), first=True)
                self.assertEqual(self.visibility(), expected)
                self.gh.routes.clear()

    def test_piv_init_on_a_private_repo_answered_in_uppercase_prints_the_note(self):  # the live finding, end to end
        self.happy_path(replace={"repo view": [fakegh.ok(json.dumps({"visibility": "PRIVATE"}))]})
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--preset", "free-kaggle"), 0, self.err.getvalue())
        self.assertEqual(self.out.getvalue().count(DataUseNoteTest.NOTE), 1, self.out.getvalue())

    def test_an_unknown_visibility_still_fails_closed_with_the_same_message(self):  # mutant: any value accepted -> red
        self.gh.route("repo view", fakegh.ok(json.dumps({"visibility": "SOMETHING-NEW"})), first=True)
        with self.assertRaisesRegex(init.PivError, r"gave no visibility piv knows"):
            self.visibility()

    def test_a_non_string_visibility_fails_closed_not_with_a_crash(self):  # mutant: .lower() on a non-string -> red
        self.gh.route("repo view", fakegh.ok(json.dumps({"visibility": 5})), first=True)
        with self.assertRaisesRegex(init.PivError, r"gave no visibility piv knows"):
            self.visibility()


class SecretsTest(PivTest):
    def test_sets_only_declared_secrets_that_are_present_and_non_empty(self):
        self.happy_path()
        env = self.gh.env(
            CLAUDE_CODE_OAUTH_TOKEN="claude-token-value",
            PIVOTAL_KAGGLE_KEY="kaggle-key-value",
            OPENAI_API_KEY="",
            NOT_DECLARED_TOKEN="unrelated-value",
        )
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 0, self.err.getvalue())
        set_calls = self.calls("secret", "set")
        values = {c["args"][2]: c["stdin"] for c in set_calls}
        self.assertEqual(values, {
            "CLAUDE_CODE_OAUTH_TOKEN": "claude-token-value",
            "PIVOTAL_KAGGLE_KEY": "kaggle-key-value",
        })
        self.assertIn("OPENAI_API_KEY", self.out.getvalue())  # named as skipped, never valued

    def test_a_secret_value_is_never_on_a_command_line(self):
        self.happy_path()
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN="claude-token-value")
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 0, self.err.getvalue())
        for call in self.gh.calls():
            self.assertNotIn("claude-token-value", " ".join(call["args"]))

    def test_a_secret_goes_in_on_stdin_with_no_body_flag(self):
        self.happy_path()
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN="claude-token-value")
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 0, self.err.getvalue())
        sets = self.calls("secret", "set")
        self.assertEqual(len(sets), 1)
        assert_value_on_stdin(self, sets[0])
        self.assertEqual(sets[0]["stdin"], "claude-token-value")

    def test_no_output_carries_a_secret_value_even_when_gh_echoes_it(self):
        secret = "SUPER-SECRET-TOKEN-7731"
        self.happy_path(replace={"secret set": [fakegh.fail(f"gh: bad request, got {secret}\n")]})
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN=secret)
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 1)
        self.assertNotIn(secret, self.out.getvalue())
        self.assertNotIn(secret, self.err.getvalue())
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", self.err.getvalue())

    def test_success_output_carries_no_secret_value(self):
        self.happy_path()
        secret = "SUPER-SECRET-TOKEN-4242"
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN=secret, KAGGLE_KEY=secret)
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 0, self.err.getvalue())
        self.assertNotIn(secret, self.out.getvalue())
        self.assertNotIn(secret, self.err.getvalue())

    def test_gh_runs_without_the_pivotal_secrets_in_its_environment(self):
        env = {"PATH": "/usr/bin", "GH_TOKEN": "a-token-gh-needs", "KAGGLE_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "c"}
        scrubbed = init.gh_environment(env)
        self.assertEqual(scrubbed, {"PATH": "/usr/bin", "GH_TOKEN": "a-token-gh-needs"})

    def test_a_secret_that_is_not_utf8_text_is_named_and_not_sent_and_its_position_is_not_given(self):
        self.happy_path()
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN="ab\udcffcd")
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 1, self.err.getvalue())
        message = self.err.getvalue()
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", message)
        self.assertNotIn("position", message)
        self.assertNotIn("\udcff", message)
        self.assertEqual(self.calls("secret", "set"), [], "gh is not run with a value it cannot take")

    def test_the_secret_names_match_the_caller_and_nothing_else(self):
        declared = set(re.findall(r"secrets\.([A-Z][A-Z0-9_]*)", CALLER))
        self.assertEqual(set(init.SECRETS), declared)

    def test_the_secret_names_are_in_the_callers_order_as_the_door_table_derives_them(self):  # mutant: the door order changes SECRETS
        in_order = list(dict.fromkeys(re.findall(r"secrets\.([A-Z][A-Z0-9_]*)", CALLER)))
        self.assertEqual(list(init.SECRETS), in_order)


class KeyPromptTest(PivTest):
    """On a terminal, piv init asks for each key its preset needs that is not in the environment (docs/QUICKSTART.md, step 4).

    The key is read by getpass, hidden as it is typed, and goes to gh on stdin only. These tests answer the prompt from a
    dict, so none of them reads a terminal; the one that patches getpass checks that the hidden reader is the one used.
    """

    def run_on_terminal(self, answers: dict[str, str], *flags: str, env: dict | None = None, login: str | None = None) -> int:
        """init from a terminal, every prompt answered from ``answers`` (a missing name is a blank answer)."""
        self.happy_path()
        if login is not None:
            self.gh.route("api user", fakegh.ok(json.dumps({"login": login})), first=True, exact=True)
        self.asked: list[str] = []

        def reader(prompt: str) -> str:
            name = prompt.split(" ", 1)[0]
            self.asked.append(name)
            return answers.get(name, "")

        return cli.main(["init", REPO, "--check", "npm test", *flags], self.gh.env() if env is None else env,
                        self.out, self.err, terminal=lambda: True, ask=reader)

    def value_of(self, name: str) -> list[dict]:
        return [c for c in self.calls("secret", "set") if c["args"][2] == name]

    def line_starting(self, start: str) -> str:
        return next(line for line in self.out.getvalue().splitlines() if line.startswith(start))

    def test_a_terminal_session_asks_for_the_missing_key_and_sends_it_on_stdin_only(self):  # mutant: the value goes in argv -> red
        secret = "gemini-value-7731"
        self.assertEqual(self.run_on_terminal({"GEMINI_API_KEY": secret}), 0, self.err.getvalue())
        self.assertIn("GEMINI_API_KEY", self.asked)
        sets = self.value_of("GEMINI_API_KEY")
        self.assertEqual(len(sets), 1)
        assert_value_on_stdin(self, sets[0])
        self.assertEqual(sets[0]["stdin"], secret)
        for call in self.gh.calls():
            self.assertNotIn(secret, " ".join(call["args"]))
        self.assertNotIn(secret, self.out.getvalue())
        self.assertNotIn(secret, self.err.getvalue())

    def test_the_key_is_read_by_getpass_and_never_by_input(self):  # mutant: input() reads the key, which is then echoed -> red
        self.happy_path()
        typed = {"GEMINI_API_KEY": "gemini-value-typed"}
        with mock.patch("getpass.getpass", side_effect=lambda prompt: typed.get(prompt.split(" ", 1)[0], "")) as hidden, \
                mock.patch("builtins.input", side_effect=AssertionError("the key was read by input(), which echoes it")):
            rc = cli.main(["init", REPO, "--check", "npm test"], self.gh.env(), self.out, self.err, terminal=lambda: True)
        self.assertEqual(rc, 0, self.err.getvalue())
        prompted = [call.args[0].split(" ", 1)[0] for call in hidden.call_args_list]
        self.assertIn("GEMINI_API_KEY", prompted)
        self.assertEqual(self.value_of("GEMINI_API_KEY")[0]["stdin"], "gemini-value-typed")

    def test_a_key_already_in_the_environment_is_not_asked_for(self):  # mutant: every key is asked for -> red
        env = self.gh.env(GEMINI_API_KEY="gemini-from-environment")
        self.assertEqual(self.run_on_terminal({"GEMINI_API_KEY": "typed-instead"}, env=env), 0, self.err.getvalue())
        self.assertNotIn("GEMINI_API_KEY", self.asked)
        self.assertEqual(self.value_of("GEMINI_API_KEY")[0]["stdin"], "gemini-from-environment")

    def test_a_non_terminal_session_never_prompts_and_names_each_missing_key_with_its_fix(self):  # mutant: prompts without a terminal -> red
        self.happy_path()

        def never(prompt: str) -> str:
            raise AssertionError(f"a session with no terminal prompted: {prompt}")

        rc = cli.main(["init", REPO, "--check", "npm test"], self.gh.env(), self.out, self.err, terminal=lambda: False, ask=never)
        self.assertEqual(rc, 0, self.err.getvalue())
        gemini = self.line_starting("secret GEMINI_API_KEY: not in the environment")
        self.assertIn("export GEMINI_API_KEY", gemini)
        self.assertIn("aistudio.google.com/apikey", gemini)
        self.assertIn("then run piv init again", gemini)
        self.assertIn("`piv kaggle setup`", self.line_starting("secret PIVOTAL_KAGGLE_KEY: not in the environment"))

    def test_each_prompt_names_what_the_key_is_for_and_its_sign_up_page(self):  # mutant: a wrong or missing page -> red
        self.run_on_terminal({})
        pages = {
            "GROQ_API_KEY": "console.groq.com/keys",
            "GEMINI_API_KEY": "aistudio.google.com/apikey",
            "OPENROUTER_API_KEY": "openrouter.ai/keys",
        }
        for name, page in pages.items():
            with self.subTest(key=name):
                self.assertIn(page, self.line_starting(f"{name}: "))
        self.assertIn("docs/QUICKSTART.md", self.out.getvalue())  # the by-hand path, for a user who would rather not type here

    def test_a_blank_answer_skips_the_key_and_says_so(self):  # mutant: a blank answer is sent as an empty secret -> red
        self.assertEqual(self.run_on_terminal({}), 0, self.err.getvalue())
        self.assertEqual(self.value_of("GEMINI_API_KEY"), [])
        self.assertIn("secret GEMINI_API_KEY: left blank, skipped", self.out.getvalue().splitlines())

    def test_the_kaggle_endpoint_key_is_named_with_piv_kaggle_setup_and_never_asked_for(self):  # mutant: the endpoint key is asked -> red
        self.run_on_terminal({})
        self.assertNotIn("PIVOTAL_KAGGLE_KEY", self.asked)
        self.assertIn("`piv kaggle setup`", self.line_starting("secret PIVOTAL_KAGGLE_KEY: not in the environment"))

    def test_a_key_with_no_sign_up_page_is_named_with_its_fix_and_not_asked_for(self):  # mutant: every preset key is asked -> red
        self.assertEqual(self.run_on_terminal({}, "--preset", "claude-sub"), 0, self.err.getvalue())
        self.assertNotIn("ANTHROPIC_API_KEY", self.asked)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", self.asked)
        self.assertIn("export ANTHROPIC_API_KEY", self.line_starting("secret ANTHROPIC_API_KEY: not in the environment"))

    def test_the_tenant_rule_applies_to_a_key_the_prompt_would_ask_for(self):  # mutant: the prompt skips the tenant rule -> red
        preset = (*init.PRESET_KEYS["free-kaggle"], "CLAUDE_CODE_OAUTH_TOKEN")
        with mock.patch.dict(init.PRESET_KEYS, {"free-kaggle": preset}), \
                mock.patch.dict(init.KEY_HELP, {"CLAUDE_CODE_OAUTH_TOKEN": ("your Claude plan", "claude.ai/settings")}):
            rc = self.run_on_terminal({"CLAUDE_CODE_OAUTH_TOKEN": "claude-token-value-9"}, login=OPERATOR)
        self.assertEqual(rc, 0, self.err.getvalue())
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", self.asked)
        self.assertEqual(self.value_of("CLAUDE_CODE_OAUTH_TOKEN"), [])
        self.assertIn(
            f"secret CLAUDE_CODE_OAUTH_TOKEN: not set: {OWNER} is not you (pass --allow-personal-keys to set it anyway)",
            self.out.getvalue().splitlines(),
        )

    def test_a_cancelled_prompt_writes_nothing(self):  # mutant: the prompts come after the first write -> red
        self.happy_path()

        def cancelled(prompt: str) -> str:
            raise KeyboardInterrupt

        rc = cli.main(["init", REPO, "--check", "npm test"], self.gh.env(), self.out, self.err, terminal=lambda: True, ask=cancelled)
        self.assertEqual(rc, 1)
        self.assertIn("cancelled", self.err.getvalue())
        for words in (("variable", "set"), ("secret", "set"), ("label", "create"), ("repo", "edit")):
            self.assertEqual(self.calls(*words), [], words)
        self.assertEqual([c for c in self.gh.calls() if c["args"][:2] == ["api", "-X"]], [], "a PUT was sent")

    def test_a_non_utf8_answer_is_refused_with_no_byte_or_position_and_nothing_is_written(self):  # mutant: UnicodeError escapes as a traceback -> red
        self.happy_path()

        def not_utf8(prompt: str) -> str:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

        rc = cli.main(["init", REPO, "--check", "npm test"], self.gh.env(), self.out, self.err, terminal=lambda: True, ask=not_utf8)
        self.assertEqual(rc, 1, self.err.getvalue())
        self.assertRegex(self.err.getvalue(), r"^piv: secret [A-Z][A-Z0-9_]*: the answer was not UTF-8 text, so nothing was written; "
                         r"run piv init again and type it as UTF-8\n$")
        for seen in (self.out.getvalue(), self.err.getvalue()):
            self.assertNotIn("0xff", seen)
            self.assertNotIn("\xff", seen)
            self.assertNotIn("position", seen)
        for words in (("variable", "set"), ("secret", "set"), ("label", "create")):
            self.assertEqual(self.calls(*words), [], words)


PERSONAL ={"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "KAGGLE_KEY", "KAGGLE_USERNAME"}
# The same rule for a second and third Kaggle account's login and key (init.PERSONAL_SLOT_SECRETS), named here by hand.
PERSONAL_ALL = PERSONAL | {"KAGGLE_USERNAME_2", "KAGGLE_KEY_2", "KAGGLE_USERNAME_3", "KAGGLE_KEY_3"}
OPERATOR = "someone-else"  # the login the fake gh answers in the foreign tests: REPO belongs to OWNER, not to this login
# Placeholder values for every Pivotal secret, so each one has a value the test can see on stdin (never a credential).
PLACEHOLDERS = {name: f"placeholder-{name.lower()}" for name in init.SECRETS}


class PersonalKeysTest(PivTest):
    """Your personal keys go only on a repo you own, or an owner you name with --mine (the Secrets rule in docs/SECURITY.md)."""

    def login_is(self, login: str) -> None:
        self.gh.route("api user", fakegh.ok(json.dumps({"login": login})), first=True, exact=True)

    def run_init(self, *flags: str) -> int:
        self.happy_path()
        return self.piv(REPO, "--check", "npm test", *flags, env=self.gh.env(**PLACEHOLDERS))

    def set_names(self) -> list[str]:
        return [c["args"][2] for c in self.calls("secret", "set")]

    def test_a_foreign_owner_skips_the_personal_names_with_the_line_and_sets_the_rest(self):  # mutant: every secret set regardless of owner
        self.login_is(OPERATOR)
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        self.assertEqual(sorted(self.set_names()), sorted(set(init.SECRETS) - PERSONAL_ALL - set(init.ENDPOINT_SECRETS)))
        lines = self.out.getvalue().splitlines()
        for name in sorted(PERSONAL_ALL):
            self.assertIn(
                f"secret {name}: not set: {OWNER} is not you (pass --allow-personal-keys to set it anyway)", lines
            )
        for call in self.calls("secret", "set"):
            self.assertEqual(call["stdin"], PLACEHOLDERS[call["args"][2]])

    def test_a_mine_owner_is_not_foreign_so_its_repo_keeps_the_personal_keys(self):  # mutant: --mine is read but never compared
        self.login_is(OPERATOR)
        self.assertEqual(self.run_init("--mine", OWNER.upper()), 0, self.err.getvalue())  # the owner is compared without case
        self.assertEqual(sorted(self.set_names()), sorted(init.SECRETS))
        self.assertFalse([line for line in self.out.getvalue().splitlines() if "not set:" in line])

    def test_allow_personal_keys_sets_them_on_a_foreign_repo_with_the_warning_line(self):  # mutant: the flag is ignored
        self.login_is(OPERATOR)
        self.assertEqual(self.run_init("--allow-personal-keys", "--allow-shared-kaggle"), 0, self.err.getvalue())
        self.assertEqual(sorted(self.set_names()), sorted(init.SECRETS))
        lines = self.out.getvalue().splitlines()
        for name in sorted(PERSONAL_ALL):
            self.assertIn(
                f"secret {name}: set on a repo you do not own (your token is readable by its writers)", lines
            )
        self.assertNotIn(PLACEHOLDERS["CLAUDE_CODE_OAUTH_TOKEN"], self.out.getvalue())

    def test_a_foreign_owner_gets_no_kaggle_endpoint_pair_unless_allow_shared_kaggle(self):  # mutant: the endpoint pair is set on every repo
        self.login_is(OPERATOR)
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        self.assertEqual(sorted(self.set_names()), sorted(set(init.SECRETS) - PERSONAL_ALL - set(init.ENDPOINT_SECRETS)))
        lines = self.out.getvalue().splitlines()
        for name in init.ENDPOINT_SECRETS:
            self.assertTrue(any(line.startswith(f"secret {name}: not set: {OWNER} is not you (Kaggle's terms are personal") for line in lines), name)
        self.assertTrue(any("pass --allow-shared-kaggle to set it anyway" in line for line in lines))

    def test_allow_shared_kaggle_sets_the_endpoint_pair_on_a_foreign_repo(self):  # mutant: the flag is ignored
        self.login_is(OPERATOR)
        self.assertEqual(self.run_init("--allow-shared-kaggle"), 0, self.err.getvalue())
        self.assertEqual(sorted(self.set_names()), sorted(set(init.SECRETS) - PERSONAL_ALL))

    def test_a_failed_login_read_refuses_before_any_write(self):  # mutant: the login is read after the variables are written
        self.happy_path()
        self.gh.route("api user", fakegh.fail("gh: Server Error (HTTP 500)\n"), first=True, exact=True)
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=self.gh.env(**PLACEHOLDERS)), 1, self.err.getvalue())
        self.assertEqual(self.calls("secret", "set"), [], "a secret was written after a failed login read")
        self.assertEqual(self.calls("variable", "set"), [], "a variable was written after a failed login read")
        self.assertEqual(self.calls("label", "create"), [])
        self.assertEqual([c for c in self.gh.calls() if c["args"][:2] == ["api", "-X"]], [], "a PUT was sent")

    def test_a_login_that_is_missing_or_not_a_name_refuses_before_any_write(self):  # mutant: a missing login is read as yours
        for answer in ('{}', '{"login": 7}', '{"login": "bad login"}'):
            with self.subTest(answer=answer):
                self.tearDown()
                self.setUp()
                self.happy_path()
                self.gh.route("api user", fakegh.ok(answer), first=True, exact=True)
                self.assertEqual(self.piv(REPO, "--check", "npm test", env=self.gh.env(**PLACEHOLDERS)), 1, self.err.getvalue())
                self.assertIn("gh api user gave no login", self.err.getvalue())
                self.assertEqual(self.calls("secret", "set"), [])
                self.assertEqual(self.calls("variable", "set"), [])

    def test_an_owned_repo_sets_every_secret_including_the_personal_ones(self):  # mutant: the personal names are skipped on every repo
        self.login_is(OWNER)
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        self.assertEqual(sorted(self.set_names()), sorted(init.SECRETS))
        self.assertFalse([line for line in self.out.getvalue().splitlines() if "not set:" in line])


class AccountMarkTest(PivTest):
    """A repo marked for a Kaggle account keeps that account's four Kaggle names: init writes none of them, whatever the environment
    holds, and says which mark it kept and how to change the pair (piv kaggle setup or rotate --account). Unmarked, init sets them."""

    KAGGLE_FOUR = (init.KAGGLE_URL, init.KAGGLE_KEY, "KAGGLE_USERNAME", "KAGGLE_KEY")  # the first account's, which the mark line names
    # every slot's names: a marked repo gets none of them from the environment
    KAGGLE_ALL = KAGGLE_FOUR + ("KAGGLE_USERNAME_2", "KAGGLE_KEY_2", "PIVOTAL_KAGGLE_URL_2", "PIVOTAL_KAGGLE_KEY_2",
                                "KAGGLE_USERNAME_3", "KAGGLE_KEY_3", "PIVOTAL_KAGGLE_URL_3", "PIVOTAL_KAGGLE_KEY_3")

    def mark(self, value: str) -> None:
        answer = fakegh.ok(json.dumps({"name": init.KAGGLE_ACCOUNT_VARIABLE, "value": value}))
        self.gh.route(f"api repos/{REPO}/actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}", answer, first=True)

    def run_init(self) -> int:
        self.happy_path()  # the login is OWNER, so REPO is yours and nothing else is skipped
        return self.piv(REPO, "--check", "npm test", env=self.gh.env(**PLACEHOLDERS))

    def set_names(self) -> list[str]:
        return [c["args"][2] for c in self.calls("secret", "set")]

    def test_a_marked_repo_gets_none_of_the_four_kaggle_names_from_another_accounts_env(self):  # mutant: the mark is not read, so the four are written
        self.mark("work")
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        self.assertEqual(set(self.set_names()) & set(self.KAGGLE_ALL), set(), "a Kaggle name was written to a repo marked for another account")
        self.assertEqual(sorted(self.set_names()), sorted(set(init.SECRETS) - set(self.KAGGLE_ALL)))
        for name in self.KAGGLE_ALL:
            self.assertNotIn(PLACEHOLDERS[name], (self.out.getvalue() + self.err.getvalue()), "a value was printed")

    def test_the_marked_repo_line_names_the_mark_and_says_how_to_change_the_pair(self):  # mutant: the line is not printed
        self.mark("work")
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        lines = [line for line in self.out.getvalue().splitlines() if "marked for account" in line]
        self.assertEqual(len(lines), 1, self.out.getvalue())
        line = lines[0]
        self.assertIn(f"{REPO} is marked for account work", line)
        self.assertIn("piv kaggle setup or rotate with --account", line)
        for name in self.KAGGLE_FOUR:
            self.assertIn(name, line)

    def test_a_mark_that_is_not_an_account_name_is_said_so_and_never_shown(self):  # mutant: the raw value of the mark is printed
        self.mark("not a name!")
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        self.assertIn(f"{REPO} has a mark that is not an account name", self.out.getvalue())
        self.assertNotIn("not a name!", (self.out.getvalue() + self.err.getvalue()))
        self.assertEqual(set(self.set_names()) & set(self.KAGGLE_ALL), set())

    def failed_mark_read(self, status: int) -> int:
        self.happy_path()
        self.gh.route(f"api repos/{REPO}/actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}",
                      fakegh.fail(f"gh: Server Error (HTTP {status})\n"), first=True)
        return self.piv(REPO, "--check", "npm test", env=self.gh.env(**PLACEHOLDERS))

    def test_a_mark_read_that_fails_with_500_exits_nonzero_and_writes_nothing(self):  # mutant: a failed read is taken as unmarked
        self.assertNotEqual(self.failed_mark_read(500), 0, self.out.getvalue())
        self.assertEqual(self.calls("secret", "set"), [], "a secret was set on a read that failed")
        self.assertEqual(self.calls("variable", "set"), [], "a variable was set on a read that failed")
        self.assertEqual(self.calls("api", "-X", "PUT"), [], "the caller was written on a read that failed")

    def test_a_mark_read_that_fails_with_403_exits_nonzero_and_writes_nothing(self):  # mutant: a failed read is taken as unmarked
        self.assertNotEqual(self.failed_mark_read(403), 0, self.out.getvalue())
        self.assertEqual(self.calls("secret", "set"), [], "a secret was set on a read that failed")
        self.assertEqual(self.calls("variable", "set"), [], "a variable was set on a read that failed")
        self.assertEqual(self.calls("api", "-X", "PUT"), [], "the caller was written on a read that failed")

    def test_a_mark_that_is_a_kaggle_token_is_said_not_a_name_and_never_shown(self):  # mutant: a token is taken as a name and printed
        self.mark("KGAT_" + "0123456789abcdef0123456789abcdef")
        self.assertEqual(self.run_init(), 0, self.err.getvalue())
        self.assertIn(f"{REPO} has a mark that is not an account name", self.out.getvalue())
        self.assertNotIn("KGAT_", self.out.getvalue() + self.err.getvalue())

    def test_an_unmarked_repo_gets_the_four_kaggle_names_and_no_mark_line(self):  # mutant: every repo is treated as marked
        self.assertEqual(self.run_init(), 0, self.err.getvalue())  # the variable is unset (404), so the repo is unmarked
        self.assertEqual(sorted(self.set_names()), sorted(init.SECRETS))
        self.assertNotIn("marked for account", (self.out.getvalue() + self.err.getvalue()))


class PersonalSecretsDefinitionTest(unittest.TestCase):
    def test_the_personal_secrets_are_the_four_names_and_each_is_an_init_secret(self):  # mutant: a fifth name, or one not in SECRETS
        self.assertEqual(init.PERSONAL_SECRETS, ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "KAGGLE_KEY", "KAGGLE_USERNAME"))
        self.assertTrue(set(init.PERSONAL_SECRETS) <= set(init.SECRETS))


class DoorTableReadTest(unittest.TestCase):
    """init.read_doors reads engine/doors.json as data. piv cannot import the engine, so it holds the engine's refusals
    (route.load_doors): every malformed file door_cases makes is refused here too, by a ValueError that names the file."""

    SHIPPED_PATH = ROOT / "engine" / "doors.json"
    SHIPPED = json.loads(SHIPPED_PATH.read_text(encoding="utf-8"))

    def write(self, data) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "doors.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def test_the_shipped_file_is_read_as_it_is(self):  # mutant: read_doors rewrites or drops a key of the shipped table
        self.assertEqual(init.read_doors((self.SHIPPED_PATH,)), self.SHIPPED)

    def test_each_malformed_file_is_refused_by_a_value_error_that_names_the_file(self):  # mutant: a shape read_doors does not check
        for label, data in door_cases.malformed(self.SHIPPED).items():
            with self.subTest(label):
                path = self.write(data)
                with self.assertRaisesRegex(ValueError, re.escape(str(path))):
                    init.read_doors((path,))

    def test_a_table_with_no_kaggle_door_is_refused_by_a_value_error_that_names_the_file(self):  # mutant: init reads a table with no kaggle door
        def without_kaggle(d):
            d["doors"].pop(init.KAGGLE_DOOR)
            for names in d["workers"].values():
                names[:] = [name for name in names if name != init.KAGGLE_DOOR]

        path = self.write(door_cases.edited(self.SHIPPED, without_kaggle))
        with self.assertRaisesRegex(ValueError, rf"{re.escape(str(path))}.*{init.KAGGLE_DOOR}"):
            init.read_doors((path,))

    def test_no_candidate_file_is_a_file_not_found_error(self):  # mutant: a missing table becomes a one-door table, and piv runs on it
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                init.read_doors((Path(directory) / "a.json", Path(directory) / "b.json"))


class ActionsPermissionTest(PivTest):
    def test_reads_sets_and_reads_back_the_pr_setting(self):
        self.happy_path(permissions=(False, True))
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        puts = self.calls("api", "-X", "PUT", PERMISSIONS)
        self.assertEqual(len(puts), 1)
        self.assertEqual(json.loads(puts[0]["stdin"]),
                         {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": True})
        self.assertEqual(len(self.calls("api", PERMISSIONS)), 2)  # before, and read back

    def test_already_allowed_is_read_back_and_not_written(self):
        self.happy_path(permissions=(True,))
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", PERMISSIONS), [])
        self.assertIn("can open pull requests", self.out.getvalue())

    def test_the_value_replaced_is_kept_in_a_variable_before_the_setting_is_written(self):
        self.happy_path(permissions=(False, True))
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        names = [c["args"][2] if c["args"][0] == "variable" else "PUT" for c in self.gh.calls()
                 if c["args"][0] == "variable" or c["args"][:3] == ["api", "-X", "PUT"] and PERMISSIONS in c["args"][3]]
        self.assertLess(names.index("PIVOTAL_PRIOR_CAN_APPROVE_PRS"), names.index("PUT"))

    def test_a_planted_value_is_overwritten_with_false_before_the_setting_is_turned_on(self):
        """Round 2, R3: init records false whatever the variable held (true, garbage), so remove can not be misled."""
        self.happy_path(
            permissions=(False, True),
            replace={f"api repos/{REPO}/actions/variables/PIVOTAL_PRIOR_CAN_APPROVE_PRS": [variable_now("true")]},
        )
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        sets = [c for c in self.calls("variable", "set") if c["args"][2] == "PIVOTAL_PRIOR_CAN_APPROVE_PRS"]
        self.assertEqual([c["stdin"] for c in sets], ["false"])

    def test_a_setting_that_was_already_on_records_nothing(self):
        self.happy_path(permissions=(True,))
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertNotIn("PIVOTAL_PRIOR_CAN_APPROVE_PRS", [c["args"][2] for c in self.calls("variable", "set")])

    def test_a_setting_that_does_not_stick_fails_loudly_and_writes_no_caller(self):
        self.happy_path(permissions=(False, False))
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("did not stick", self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])

    def test_a_refused_read_fails_loudly_and_writes_no_caller(self):
        self.happy_path(replace={f"api repos/{REPO}/actions/permissions/workflow": [fakegh.fail("gh: Forbidden (HTTP 403)\n")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("403", self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])


class InputTest(PivTest):
    def assertRefused(self, *args: str, message: str):
        self.assertEqual(self.piv(*args), 2, self.err.getvalue())
        self.assertIn(message, self.err.getvalue())
        self.assertEqual(self.gh.calls(), [], "a refused request makes no gh call")

    def test_a_missing_check_exits_2_with_a_clear_message(self):
        self.assertRefused(REPO, message="--check is required")

    def test_a_mine_that_is_not_an_owner_name_is_refused_before_any_call(self):  # mutant: --mine is not validated
        for bad in ("bad owner", "a/b", "under_score"):
            with self.subTest(bad=bad):
                self.tearDown()
                self.setUp()
                self.assertRefused(REPO, "--check", "npm test", "--mine", bad, message="--mine must be a GitHub owner name")

    def test_an_empty_or_multiline_check_is_refused(self):
        self.assertRefused(REPO, "--check", "   ", message="--check")
        self.assertRefused(REPO, "--check", "npm test\nrm -rf", message="--check")

    def test_a_check_that_runs_nothing_is_refused_before_any_call(self):
        """F1: the same predicate as the engine and run.sh: a check of ':', ';', '&' or only a comment gates nothing."""
        for check in (":", ";", "&", "# x", ": ; &", "# none yet"):
            with self.subTest(check=check):
                self.assertRefused(REPO, "--check", check, message="--check")

    def test_a_malformed_repo_is_refused(self):
        for bad in ("my-app", "a/b/c", "../x", "owner/..", "owner/a b", "-o/r"):
            with self.subTest(repo=bad):
                self.assertRefused(bad, "--check", "npm test", message="owner/name")

    def test_a_check_that_is_not_utf8_text_is_refused_before_any_call(self):
        self.assertRefused(REPO, "--check", "npm\udcff test", message="--check must be UTF-8 text")

    def test_an_unknown_level_is_refused(self):
        self.assertRefused(REPO, "--check", "npm test", "--level", "fly", message="--level")

    def test_a_malformed_preset_is_refused(self):
        self.assertRefused(REPO, "--check", "npm test", "--preset", "Bad Preset", message="--preset")

    def test_a_malformed_release_is_refused(self):
        self.assertRefused(REPO, "--check", "npm test", "--release", "../etc", message="--release")

    def test_a_malformed_engine_is_refused(self):
        self.assertRefused(REPO, "--check", "npm test", "--engine", "nope", message="--engine")

    def test_an_unknown_command_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):  # argparse writes its usage to stderr itself
            self.assertEqual(cli.main(["destroy", REPO], self.gh.env(), self.out, self.err), 2)
        self.assertEqual(self.gh.calls(), [])


class ReleaseTest(PivTest):
    def test_defaults_to_the_latest_release_of_pivotal(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertEqual(len(self.calls("api", f"repos/{init.ENGINE_REPO}/releases/latest")), 1)
        self.assertIn("v1.0.0", self.out.getvalue())

    def test_an_explicit_tag_is_resolved_to_a_commit(self):
        self.happy_path(replace={f"api repos/{init.ENGINE_REPO}/commits/v0.9.0": [fakegh.ok(json.dumps({"sha": SHA}))]})
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--release", "v0.9.0"), 0, self.err.getvalue())
        self.assertEqual(self.calls("api", f"repos/{init.ENGINE_REPO}/releases/latest"), [])

    def test_a_release_that_is_not_a_commit_fails_before_any_write(self):
        self.happy_path(replace={f"api repos/{init.ENGINE_REPO}/commits/v1.0.0": [fakegh.ok("{}")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertEqual(self.calls("variable", "set"), [])

    def test_an_explicit_engine_is_resolved_and_every_mention_pins_to_it(self):
        engine = "a/b"
        self.happy_path(replace={
            f"api repos/{engine}/releases/latest": [fakegh.ok(json.dumps({"tag_name": "v1.0.0"}))],
            f"api repos/{engine}/commits/v1.0.0": [fakegh.ok(json.dumps({"sha": SHA}))],
        })
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--engine", engine), 0, self.err.getvalue())
        written = base64.b64decode(self.caller_put()["content"]).decode("utf-8")
        self.assertNotIn(init.ENGINE_PLACEHOLDER, written)
        self.assertNotIn(init.ENGINE_REPO, written)
        pins = init.ANY_USES.findall(written) + init.ANY_CHECKOUT.findall(written)
        self.assertEqual({name for name, _ in pins}, {engine})
        self.assertEqual({sha for _, sha in pins}, {SHA})

    def test_a_template_with_no_placeholder_is_refused_before_any_write(self):
        self.happy_path(replace={f"templates/caller.yml?ref={SHA}": [fakegh.ok("name: no pins here\n")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("placeholder", self.err.getvalue())
        self.assertEqual(self.calls("variable", "set"), [])


class RenderTest(unittest.TestCase):
    """Every reference to the pivotal repo in the caller is the release's SHA, or the caller is not written."""

    def test_a_reference_left_unpinned_is_refused(self):
        template = CALLER.replace(f"land.yml@{ZEROS}", "land.yml" + "@" + "v1.0.0")
        with self.assertRaisesRegex(init.PivError, "not pinned"):
            init.render_caller(template, SHA, workflows=["CI"])

    def test_a_reference_pinned_to_another_commit_is_refused(self):
        template = CALLER.replace(f"factory.yml@{ZEROS}", f"factory.yml@{'f' * 40}", 1)
        with self.assertRaisesRegex(init.PivError, "not pinned"):
            init.render_caller(template, SHA, workflows=["CI"])

    def test_a_mention_of_the_repo_that_is_not_a_pin_is_refused(self):
        template = CALLER + f"\n# see {init.ENGINE_REPO} for the release notes\n"
        with self.assertRaisesRegex(init.PivError, "not pinned"):
            init.render_caller(template, SHA, workflows=["CI"])

    def test_a_leftover_old_engine_literal_is_refused(self):
        template = CALLER + f"\n# see {init.LEGACY_ENGINE} for the release notes\n"
        with self.assertRaisesRegex(init.PivError, "leftover"):
            init.render_caller(template, SHA, workflows=["CI"])

    def test_an_unreplaced_engine_placeholder_is_refused(self):
        # render_caller replaces the placeholder, so the gate is checked directly: a rendered caller must never carry it.
        text = CALLER.replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO).replace(ZEROS, SHA)
        text += f"\n  extra: {init.ENGINE_PLACEHOLDER}\n"
        with self.assertRaisesRegex(init.PivError, "placeholder"):
            init._check_pins(text, SHA, init.ENGINE_REPO)

    def test_an_unpinned_reference_is_refused_when_rendered_with_a_custom_engine(self):
        template = CALLER.replace(f"land.yml@{ZEROS}", "land.yml" + "@" + "v1.0.0")
        with self.assertRaisesRegex(init.PivError, "not pinned"):
            init.render_caller(template, SHA, "a/b", workflows=["CI"])

    def test_an_engine_sha_pinned_to_another_commit_is_refused(self):
        template = CALLER.replace(f'engine_sha: "{ZEROS}"', f'engine_sha: "{"f" * 40}"', 1)
        with self.assertRaisesRegex(init.PivError, "not pinned"):
            init.render_caller(template, SHA, workflows=["CI"])

    def test_a_caller_with_every_reference_pinned_renders(self):
        expected = CALLER.replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO).replace(ZEROS, SHA).replace(
            init.CI_PLACEHOLDER, '"CI"'
        )
        self.assertEqual(init.render_caller(CALLER, SHA, workflows=["CI"]), expected)
        self.assertNotIn(init.ENGINE_PLACEHOLDER, expected)

    def test_every_mention_of_the_default_engine_is_pinned(self):
        rendered = init.render_caller(CALLER, SHA, workflows=["CI"])
        pins = init.ANY_USES.findall(rendered) + init.ANY_CHECKOUT.findall(rendered)
        repo_pins = init.ENGINE_REPO_LINE.findall(rendered)
        self.assertEqual({engine for engine, _ in pins}, {init.ENGINE_REPO})
        self.assertEqual({sha for _, sha in pins}, {SHA})
        self.assertEqual(len(init.pivotal_reference(init.ENGINE_REPO).findall(rendered)), len(pins) + len(repo_pins))

    def test_every_mention_of_a_custom_engine_is_pinned_to_it(self):
        rendered = init.render_caller(CALLER, SHA, "a/b", workflows=["CI"])
        self.assertNotIn(init.ENGINE_PLACEHOLDER, rendered)
        self.assertNotIn(init.LEGACY_ENGINE, rendered)
        pins = init.ANY_USES.findall(rendered) + init.ANY_CHECKOUT.findall(rendered)
        repo_pins = init.ENGINE_REPO_LINE.findall(rendered)
        self.assertEqual({engine for engine, _ in pins}, {"a/b"})
        self.assertEqual({sha for _, sha in pins}, {SHA})
        self.assertEqual(len(init.pivotal_reference("a/b").findall(rendered)), len(pins) + len(repo_pins))


class ExistingCallerTest(PivTest):
    def test_an_existing_caller_that_is_not_utf8_is_refused_without_a_write(self):
        raw = base64.b64encode(b"\xff\xfe\x00").decode()
        self.happy_path(replace={f"api {WORKFLOW}": [fakegh.ok(json.dumps({"sha": "b10b", "content": raw}))]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("not UTF-8", self.err.getvalue())
        self.assertEqual(self.calls("variable", "set"), [])


class UnpinnedCallerTest(PivTest):
    def test_an_unpinned_caller_is_refused_before_any_write(self):
        template = CALLER.replace(f"land.yml@{ZEROS}", "land.yml" + "@" + "v1.0.0")
        self.happy_path(replace={f"templates/caller.yml?ref={SHA}": [fakegh.ok(template)]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("not pinned", self.err.getvalue())
        writes = [
            c for c in self.gh.calls()
            if c["args"][0] in ("secret", "variable", "label", "repo") or "-X" in c["args"]
        ]
        self.assertEqual(writes, [])


class LauncherTest(PivTest):
    """The extension entry point, run as gh runs it: a subprocess, with the fake as PIV_GH."""

    LAUNCHER = ROOT / "gh-piv" / "gh-piv"

    def run_launcher(self, *args: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(self.LAUNCHER), *args], cwd=cwd, env=env, capture_output=True, text=True, check=False
        )

    def test_the_launcher_is_executable(self):
        self.assertTrue(os.access(self.LAUNCHER, os.X_OK))

    def test_user_visible_check_prints_the_steps_and_exits_0(self):
        self.happy_path()
        work = self.root / "work"
        work.mkdir()
        done = self.run_launcher("init", REPO, "--check", "npm test", cwd=work, env=self.gh.env())
        self.assertEqual(done.returncode, 0, done.stderr)
        for step in ("variable PIVOTAL_CHECK", "label pivotal", "topic pivotal", "caller", "not run"):
            self.assertIn(step, done.stdout)

    def test_a_missing_check_exits_non_zero_with_a_clear_message(self):
        done = self.run_launcher("init", REPO, cwd=self.root, env=self.gh.env())
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--check is required", done.stderr)

    def test_init_writes_nothing_to_the_working_directory(self):
        self.happy_path()
        work = self.root / "work"
        work.mkdir()
        done = self.run_launcher("init", REPO, "--check", "npm test", cwd=work, env=self.gh.env())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list(work.iterdir()), [])

    def test_a_gh_binary_that_does_not_exist_fails_with_a_message(self):
        done = self.run_launcher("init", REPO, "--check", "npm test", cwd=self.root,
                                 env=self.gh.env(PIV_GH="/nonexistent/gh"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("cannot run /nonexistent/gh", done.stderr)


class RerunTest(PivTest):
    """A second run must not undo what someone changed: a caller file that differs, or a level already set."""

    def test_a_differing_caller_is_refused_without_update_and_nothing_is_written(self):
        self.happy_path(existing="old: caller\n")
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("--update", self.err.getvalue())
        self.assertIn("old: caller", self.err.getvalue())  # what differs is named
        self.assertEqual(self.calls("variable", "set"), [])
        self.assertEqual(self.calls("secret", "set"), [])
        self.assertEqual(self.calls("label", "create"), [])
        self.assertEqual(self.calls("api", "-X", "PUT"), [])

    def test_the_existing_level_is_kept_when_no_level_is_given(self):
        self.happy_path(replace={f"api repos/{REPO}/actions/variables/PIVOTAL_LEVEL": [variable_now("watch")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertNotIn("PIVOTAL_LEVEL", [c["args"][2] for c in self.calls("variable", "set")])
        self.assertIn("variable PIVOTAL_LEVEL: unchanged", self.out.getvalue())

    def test_an_explicit_level_replaces_an_existing_one_and_says_was_and_now(self):
        self.happy_path(replace={f"api repos/{REPO}/actions/variables/PIVOTAL_LEVEL": [variable_now("watch")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--level", "ask"), 0, self.err.getvalue())
        levels = [c for c in self.calls("variable", "set") if c["args"][2] == "PIVOTAL_LEVEL"]
        self.assertEqual([c["stdin"] for c in levels], ["ask"])
        self.assertIn("variable PIVOTAL_LEVEL: was watch, now ask", self.out.getvalue())

    def test_a_changed_variable_prints_was_and_now(self):
        self.happy_path(replace={f"api repos/{REPO}/actions/variables/PIVOTAL_CHECK": [variable_now("npm run old")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertIn("variable PIVOTAL_CHECK: was npm run old, now npm test", self.out.getvalue())

    def test_a_variable_not_yet_set_says_it_was_unset(self):
        self.happy_path()
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertIn("variable PIVOTAL_CHECK: was unset, now npm test", self.out.getvalue())
        self.assertIn("variable PIVOTAL_LEVEL: was unset, now prepare", self.out.getvalue())

    def test_an_unchanged_variable_is_not_written_again(self):
        self.happy_path(replace={f"api repos/{REPO}/actions/variables/PIVOTAL_CHECK": [variable_now("npm test")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertNotIn("PIVOTAL_CHECK", [c["args"][2] for c in self.calls("variable", "set")])
        self.assertIn("variable PIVOTAL_CHECK: unchanged", self.out.getvalue())


class ProtectedBranchTest(PivTest):
    """A protected default branch refuses the caller after the config is in, so the run says what is left."""

    def assert_refused_caller_write(self, status: int) -> None:
        self.happy_path(replace={
            f"api -X PUT {WORKFLOW}": [fakegh.fail(f"gh: Repository rule violations (HTTP {status})\n")],
        })
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN="claude-token-value")
        self.assertEqual(self.piv(REPO, "--check", "npm test", env=env), 1)
        message = self.err.getvalue()
        self.assertIn(f"HTTP {status}", message)
        self.assertIn("pull request", message)
        self.assertIn("Secrets and variables are already set", message)
        self.assertEqual(len(self.calls("secret", "set")), 1, "the config was written before the caller")
        self.assertNotIn("claude-token-value", message)

    def test_a_protected_branch_refusal_409_says_the_secrets_are_set_and_a_pull_request_is_needed(self):
        self.assert_refused_caller_write(409)

    def test_a_refusal_403_says_the_same(self):
        self.assert_refused_caller_write(403)

    def test_any_other_failure_writing_the_caller_is_reported_as_is(self):
        self.happy_path(replace={f"api -X PUT {WORKFLOW}": [fakegh.fail("gh: Server Error (HTTP 500)\n")]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("HTTP 500", self.err.getvalue())
        self.assertNotIn("pull request", self.err.getvalue())


class UpgradeTest(PivTest):
    """piv upgrade (the release rule): one line per repo, and a caller is written only when it differs.

    The fake gh is the one the init tests use, so every call is checked against the flags the real gh has. A repo
    whose caller cannot be read, or is not Pivotal's, or whose branch refuses the write, is refused by name and the
    others still run. No variable, secret or label is ever touched.
    """

    def setUp(self):
        super().setUp()
        # Each repo's default branch, and that it is not protected (404). A test that needs protection routes it with
        # protect(), which goes ahead of these.
        for repo in (REPO, OTHER, BROKEN):
            self.gh.route(f"api repos/{repo}", fakegh.ok(json.dumps({"default_branch": "main"})), exact=True)
            self.gh.route(f"api repos/{repo}/branches/main/protection", fakegh.fail("gh: Branch not protected (HTTP 404)\n"))

    def protect(self, repo: str) -> None:
        """The repo's default branch is protected: its protection answers 200."""
        self.gh.route(f"api repos/{repo}/branches/main/protection", fakegh.ok("{}"), first=True)

    def route_pull_request(
        self, repo: str, *, open_number: int | None = None, branch_exists: bool = False,
        branch_text: str | None = None, pull: dict | None = None,
    ) -> None:
        """The answers of the pull request path for ``repo``, at the pin's branch.

        ``open_number`` is an open pull request already for the branch, ``branch_exists`` a branch already made for it
        (its caller file is ``branch_text``, which defaults to the old pin), and ``pull`` the answer to opening one.
        These routes go ahead of the others, so the branch's own caller file is not the default branch's.
        """
        owner = repo.split("/")[0]
        listed = [] if open_number is None else [{"number": open_number, "head": {"ref": BRANCH}}]
        self.gh.route(f"api repos/{repo}/pulls?state=open&head={owner}:{BRANCH}", fakegh.ok(json.dumps(listed)), first=True)
        head = fakegh.ok(json.dumps({"object": {"sha": HEAD}}))
        self.gh.route(f"api repos/{repo}/git/ref/heads/{BRANCH}", head if branch_exists else fakegh.not_found(), first=True)
        self.gh.route(f"api repos/{repo}/git/ref/heads/main", head, first=True)
        self.gh.route(f"api -X POST repos/{repo}/git/refs", fakegh.ok("{}"), first=True)
        blob = {"sha": "b10bb", "content": base64.b64encode((branch_text or self.pin()).encode()).decode()}
        self.gh.route(f"api repos/{repo}/contents/{init.WORKFLOW_PATH}?ref={BRANCH}", fakegh.ok(json.dumps(blob)), first=True)
        self.gh.route(f"api -X PUT repos/{repo}/contents/{init.WORKFLOW_PATH}", fakegh.ok("{}"))  # the branch's commit
        answer = fakegh.ok(json.dumps({"number": 7, "head": {"ref": BRANCH}}))
        self.gh.route(f"api -X POST repos/{repo}/pulls", pull or answer, first=True)

    def pulls_opened(self, repo: str) -> list[dict]:
        """Every pull request opened on ``repo``, as the body gh was given."""
        return [json.loads(call["stdin"]) for call in self.calls("api", "-X", "POST", f"repos/{repo}/pulls")]

    def upgrade(self, *args: str, env: dict[str, str] | None = None) -> int:
        return cli.main(["upgrade", *args], self.gh.env() if env is None else env, self.out, self.err)

    def text(self) -> str:
        return self.out.getvalue() + self.err.getvalue()

    def pin(self, engine: str = init.ENGINE_REPO, sha: str = OLD) -> str:
        """A caller file as init writes it, pinned to ``sha`` of ``engine``."""
        return init.render_caller(CALLER, sha, engine, workflows=["CI"])

    def route_release(self, *, sha: str = SHA, tag: str = "v1.0.0", engine: str = init.ENGINE_REPO) -> None:
        self.gh.route(f"api repos/{engine}/releases/latest", fakegh.ok(json.dumps({"tag_name": tag})))
        self.gh.route(f"api repos/{engine}/commits/{tag}", fakegh.ok(json.dumps({"sha": sha})))

    def route_template(self, engine: str = init.ENGINE_REPO, template: str = CALLER) -> None:
        self.gh.route(f"repos/{engine}/contents/{init.CALLER_PATH}?ref={SHA}", fakegh.ok(template))

    def route_caller(self, repo: str, *texts: str) -> None:
        """The repo's caller file, answered in order: a second answer is what a write left behind."""
        blobs = [
            {"sha": f"b10b{n}", "content": base64.b64encode(text.encode()).decode()}
            for n, text in enumerate(texts)
        ]
        self.gh.route(
            f"api repos/{repo}/contents/{init.WORKFLOW_PATH}",
            *(fakegh.ok(json.dumps(blob)) for blob in blobs),
        )

    def reads(self, repo: str) -> list[dict]:
        """The reads of one repo's caller file (a write of it is not a read)."""
        path = f"repos/{repo}/contents/{init.WORKFLOW_PATH}"
        return [
            call for call in self.gh.calls()
            if call["args"][:1] == ["api"] and "-X" not in call["args"] and path in call["args"]
        ]

    def api_calls(self, needle: str) -> list[dict]:
        """The gh api calls with ``needle`` in one of their arguments."""
        return [
            call for call in self.gh.calls()
            if call["args"][:1] == ["api"] and any(needle in arg for arg in call["args"])
        ]

    def route_put(self, repo: str, *answers: dict) -> None:
        self.gh.route(f"api -X PUT repos/{repo}/contents/{init.WORKFLOW_PATH}", *answers)

    def route_owner(self, owner: str, *repos: str) -> None:
        self.gh.route(
            f"search repos --owner {owner} --topic {init.TOPIC}",
            fakegh.ok(json.dumps([{"fullName": name} for name in repos])),
        )

    def puts(self) -> list[dict]:
        """Every write of a caller file, in order."""
        return [
            json.loads(call["stdin"])
            for call in self.gh.calls()
            if call["args"][:2] == ["api", "-X"] and init.WORKFLOW_PATH in " ".join(call["args"])
        ]

    def written(self, body: dict) -> str:
        return base64.b64decode(body["content"]).decode()

    def test_a_caller_already_pinned_to_the_release_is_current_and_is_not_written(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin(sha=SHA))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(self.out.getvalue().splitlines(), [f"piv upgrade {REPO}: current"])
        self.assertEqual(self.puts(), [], "a caller that is already on the release is not rewritten")

    def test_each_caller_is_read_once_and_then_compared(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin(sha=SHA))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(len(self.reads(REPO)), 1, "the caller is read once, not once to parse it and again to compare")

    def test_a_caller_pinned_to_an_older_release_is_updated_and_the_commit_names_both_pins(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(
            self.out.getvalue().splitlines(), [f"piv upgrade {REPO}: updated {OLD[:12]} -> {SHA[:12]}"]
        )
        body = self.puts()[0]
        self.assertEqual(body["message"], f"Update the Pivotal caller from {OLD[:12]} to {SHA[:12]}")
        self.assertEqual(body["sha"], "b10b0", "the write replaces the file it read, by its blob sha")
        written = self.written(body)
        self.assertEqual(written, self.pin(sha=SHA), "every pin is the release's commit")
        self.assertNotIn(init.PIN_PLACEHOLDER, written)

    def test_a_protected_default_branch_gets_a_pull_request_and_the_default_branch_is_not_written(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.protect(REPO)
        self.route_pull_request(REPO)
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [f"piv upgrade {REPO}: pull request #7 opened for {OLD[:12]} -> {SHA[:12]} (branch {BRANCH})"],
        )
        writes = self.puts()
        self.assertEqual([w for w in writes if "branch" not in w], [], "the default branch is never written")
        self.assertEqual(len(writes), 1, "the change is written once, to the pull request's branch")
        self.assertEqual(writes[0]["branch"], BRANCH)
        self.assertEqual(self.written(writes[0]), self.pin(sha=SHA), "the branch's caller is pinned to the release")
        (pull,) = self.pulls_opened(REPO)
        self.assertEqual(pull["head"], BRANCH)
        self.assertEqual(pull["base"], "main")
        self.assertEqual(pull["title"], "Pivotal: move the caller to v1.0.0")
        for needle in (OLD, SHA, "merge to finish the upgrade"):
            self.assertIn(needle, pull["body"], "the body names both pins and says to merge")
        merges = [call for call in self.gh.calls() if any("merge" in arg for arg in call["args"])]
        self.assertEqual(merges, [], "piv upgrade never merges the pull request it opens")

    def test_a_409_on_the_push_opens_a_pull_request_instead_of_giving_up(self):
        self.refused_push_opens_a_pull_request("gh: Repository rule violations (HTTP 409)\n", "HTTP 409")

    def test_a_403_on_the_push_opens_a_pull_request_instead_of_giving_up(self):
        self.refused_push_opens_a_pull_request("gh: Resource not accessible by integration (HTTP 403)\n", "HTTP 403")

    def test_a_422_on_the_push_opens_a_pull_request_instead_of_giving_up(self):
        self.refused_push_opens_a_pull_request("gh: Unprocessable Entity (HTTP 422)\n", "HTTP 422")

    def refused_push_opens_a_pull_request(self, stderr: str, status: str) -> None:
        """A write the default branch refuses goes to a pull request on the pin's branch, and the run passes."""
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.fail(stderr), fakegh.ok("{}"))  # the default branch's write, then the branch's
        self.route_pull_request(REPO)
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [f"piv upgrade {REPO}: pull request #7 opened for {OLD[:12]} -> {SHA[:12]} (branch {BRANCH})"],
            status,
        )
        self.assertEqual(len(self.pulls_opened(REPO)), 1)

    def test_a_pull_request_that_cannot_be_opened_after_a_refused_push_is_refused_by_name(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.fail("gh: Repository rule violations (HTTP 409)\n"), fakegh.ok("{}"))
        self.route_pull_request(REPO, pull=fakegh.fail("gh: Validation Failed (HTTP 422)\n"))
        self.assertEqual(self.upgrade(REPO), 1, self.text())
        lines = self.out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"piv upgrade {REPO}: refused: HTTP 409 writing"), lines)
        self.assertIn("pull request", lines[0])
        self.assertEqual(len(self.pulls_opened(REPO)), 1, "the pull request was tried")

    def test_a_protection_read_that_fails_is_not_taken_for_protection_and_the_write_decides(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.gh.route(
            f"api repos/{REPO}/branches/main/protection", fakegh.fail("gh: Server Error (HTTP 500)\n"), first=True
        )
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(self.out.getvalue().splitlines(), [f"piv upgrade {REPO}: updated {OLD[:12]} -> {SHA[:12]}"])
        self.assertEqual(self.pulls_opened(REPO), [])

    def test_an_open_pull_request_for_the_same_pin_is_reused_and_not_duplicated(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.protect(REPO)
        self.route_pull_request(REPO, open_number=5)
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [f"piv upgrade {REPO}: pull request #5 already open for {OLD[:12]} -> {SHA[:12]} (branch {BRANCH})"],
        )
        self.assertEqual(self.pulls_opened(REPO), [], "no second pull request for the same pin")
        self.assertEqual(self.puts(), [], "nothing is written for a pull request that is already open")

    def test_an_existing_branch_for_the_pin_gets_one_commit_on_top_and_is_never_reset(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.protect(REPO)
        # A branch from an earlier run whose pull request was closed: its caller is a different pin.
        self.route_pull_request(REPO, branch_exists=True, branch_text=self.pin(sha=OTHER_OLD))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(len(self.pulls_opened(REPO)), 1)
        (write,) = self.puts()
        self.assertEqual(write["branch"], BRANCH)
        self.assertEqual(write["sha"], "b10bb", "the write replaces the branch's own file, by its blob sha")
        self.assertEqual(self.calls("api", "-X", "POST", f"repos/{REPO}/git/refs"), [], "the branch is not made again")
        forced = [
            call for call in self.gh.calls()
            if "PATCH" in call["args"] or any("force" in arg for arg in call["args"]) or "force" in call["stdin"]
        ]
        self.assertEqual(forced, [], "a branch is never reset or force-moved")

    def test_a_repo_whose_caller_cannot_be_read_is_refused_and_fails_the_run(self):
        self.route_release()
        self.route_template()
        self.gh.route(
            f"api repos/{REPO}/contents/{init.WORKFLOW_PATH}", fakegh.fail("gh: Server Error (HTTP 500)\n")
        )
        self.assertEqual(self.upgrade(REPO), 1)
        self.assertIn(f"piv upgrade {REPO}: refused:", self.out.getvalue())
        self.assertIn("HTTP 500", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a repo that could not be read is not written")

    def test_a_repo_with_no_caller_is_refused_because_it_is_not_set_up_by_init(self):
        self.route_release()
        self.route_template()
        self.gh.route(f"api repos/{REPO}/contents/{init.WORKFLOW_PATH}", fakegh.not_found())
        self.assertEqual(self.upgrade(REPO), 1)
        self.assertIn("is missing", self.out.getvalue())
        self.assertIn("not set up by piv init", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a caller is never created for a repo that has none")

    def test_a_caller_that_is_not_pivotal_s_is_refused_and_left_alone(self):
        self.route_release()
        self.route_template()
        theirs = "name: someone else's workflow\non: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
        self.route_caller(REPO, theirs)
        self.assertEqual(self.upgrade(REPO), 1)
        self.assertIn(f"piv upgrade {REPO}: refused: caller {init.WORKFLOW_PATH} in {REPO}", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a caller that is not Pivotal's is never replaced")

    def test_a_caller_that_pins_a_fork_keeps_its_engine_name(self):
        self.route_release()
        self.route_template(FORK)
        self.route_caller(REPO, self.pin(engine=FORK))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [f"piv upgrade {REPO}: updated {OLD[:12]} -> {SHA[:12]} (fork: {FORK})"],
        )
        written = self.written(self.puts()[0])
        self.assertEqual(written, self.pin(engine=FORK, sha=SHA), "a fork keeps its name and takes the new pin")
        self.assertNotIn(init.ENGINE_REPO, written)

    def test_a_fork_that_does_not_have_the_release_is_refused_and_left_alone(self):
        # The fork's template is read at the release's commit: one without it cannot be re-rendered, so it is refused.
        self.route_release()
        self.route_caller(REPO, self.pin(engine=FORK))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 1, self.text())
        self.assertIn(f"piv upgrade {REPO}: refused:", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a caller that cannot be re-rendered is never written")

    def test_a_second_run_prints_current_for_every_repo(self):
        self.route_release()
        self.route_template()
        # The first run reads the old pin and writes the new one, so the second run reads the new pin: current.
        self.route_caller(REPO, self.pin(), self.pin(sha=SHA))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(self.out.getvalue().splitlines(), [f"piv upgrade {REPO}: updated {OLD[:12]} -> {SHA[:12]}"])
        self.assertEqual(len(self.reads(REPO)), 1, "the first run reads the caller once")
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertEqual(self.out.getvalue().splitlines(), [f"piv upgrade {REPO}: current"])
        self.assertEqual(len(self.reads(REPO)), 2, "the second run reads it once too")
        self.assertEqual(len(self.puts()), 1, "the second run writes nothing")

    def test_a_template_that_cannot_be_fully_pinned_is_refused_before_any_write(self):
        self.route_release()
        self.route_template(template=CALLER.replace(f"factory.yml@{init.PIN_PLACEHOLDER}", "factory.yml" + "@" + "v1.0.0"))
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 1)
        self.assertIn("not pinned", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a caller that is not fully pinned is never written")

    def test_a_refused_repo_does_not_stop_the_others_and_the_run_fails(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_caller(OTHER, self.pin(sha=OTHER_OLD))
        self.route_put(REPO, fakegh.fail("gh: Repository rule violations (HTTP 409)\n"), fakegh.ok("{}"))
        self.route_pull_request(REPO, pull=fakegh.fail("gh: Validation Failed (HTTP 422)\n"))
        self.route_put(OTHER, fakegh.ok("{}"))
        self.route_owner(OWNER, REPO, OTHER)
        self.assertEqual(self.upgrade("--owner", OWNER), 1)
        lines = self.out.getvalue().splitlines()
        self.assertEqual(len(lines), 3, "one line per repo, and the summary")
        self.assertTrue(lines[0].startswith(f"piv upgrade {OTHER}: updated {OTHER_OLD[:12]} -> {SHA[:12]}"), lines)
        self.assertTrue(lines[1].startswith(f"piv upgrade {REPO}: refused: HTTP 409"), lines)
        self.assertEqual(lines[2], "1 updated, 0 pull requests opened, 1 failed")

    def test_an_owner_run_ends_with_one_summary_line_counting_updated_opened_and_failed_repos(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.route_caller(OTHER, self.pin(sha=OTHER_OLD))
        self.protect(OTHER)
        self.route_pull_request(OTHER)
        self.gh.route(f"api repos/{BROKEN}/contents/{init.WORKFLOW_PATH}", fakegh.fail("gh: Server Error (HTTP 500)\n"))
        self.route_owner(OWNER, REPO, OTHER, BROKEN)
        self.assertEqual(self.upgrade("--owner", OWNER), 1, self.text())
        lines = self.out.getvalue().splitlines()
        self.assertEqual(len(lines), 4, "one line per repo, and the summary")
        self.assertIn(f"piv upgrade {REPO}: updated {OLD[:12]} -> {SHA[:12]}", lines)
        self.assertIn(f"piv upgrade {OTHER}: pull request #7 opened for {OTHER_OLD[:12]} -> {SHA[:12]} (branch {BRANCH})", lines)
        self.assertTrue(any(line.startswith(f"piv upgrade {BROKEN}: refused:") for line in lines), lines)
        self.assertEqual(lines[-1], "1 updated, 1 pull requests opened, 1 failed", "the summary is the last line")

    def test_an_owner_run_that_only_opens_pull_requests_exits_zero(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.protect(REPO)
        self.route_pull_request(REPO)
        self.route_owner(OWNER, REPO)
        self.assertEqual(self.upgrade("--owner", OWNER), 0, self.text())
        self.assertEqual(self.out.getvalue().splitlines()[-1], "0 updated, 1 pull requests opened, 0 failed")

    def test_a_release_that_is_not_a_ref_name_is_a_usage_error_before_any_call(self):
        # The release's name goes into the pull request's title, so only a ref name is taken.
        self.assertEqual(self.upgrade(REPO, "--release", "v1 evil"), 2)
        self.assertEqual(self.gh.calls(), [], "a usage error calls gh for nothing")

    def test_no_variable_secret_or_label_is_touched(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        touched = [
            call["args"]
            for call in self.gh.calls()
            if call["args"][:1] in ("variable", "secret", "label") or call["args"][:2] == ["repo", "edit"]
        ]
        self.assertEqual(touched, [], "piv upgrade moves a pin, and nothing else")

    def test_the_release_is_resolved_once_and_the_callers_move_after_it(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_caller(OTHER, self.pin(sha=OTHER_OLD))
        self.route_put(REPO, fakegh.ok("{}"))
        self.route_put(OTHER, fakegh.ok("{}"))
        self.route_owner(OWNER, REPO, OTHER)
        self.assertEqual(self.upgrade("--owner", OWNER), 0, self.text())
        self.assertEqual(len(self.api_calls(f"repos/{init.ENGINE_REPO}/releases/latest")), 1)
        self.assertEqual(
            len(self.api_calls(f"repos/{init.ENGINE_REPO}/contents/{init.CALLER_PATH}?ref={SHA}")),
            1,
            "one template read for many repos, not one per repo",
        )

    def test_an_explicit_release_tag_is_resolved_and_the_latest_release_is_not_read(self):
        self.gh.route(f"api repos/{init.ENGINE_REPO}/commits/v1.1", fakegh.ok(json.dumps({"sha": SHA})))
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO, "--release", "v1.1"), 0, self.text())
        self.assertEqual(self.api_calls("releases/latest"), [])
        self.assertEqual(
            self.out.getvalue().splitlines(), [f"piv upgrade {REPO}: updated {OLD[:12]} -> {SHA[:12]}"]
        )

    def test_an_engine_with_no_release_fails_before_any_repo_is_written(self):
        self.gh.route(f"api repos/{init.ENGINE_REPO}/releases/latest", fakegh.not_found())
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 1)
        self.assertIn("has no release yet", self.err.getvalue())
        self.assertEqual(self.puts(), [], "a release that cannot be resolved moves nothing")

    def test_a_call_that_names_neither_repo_nor_owner_is_a_usage_error(self):
        self.assertEqual(self.upgrade(), 2)
        self.assertIn("not both and not neither", self.err.getvalue())
        self.assertEqual(self.gh.calls(), [], "a usage error calls gh for nothing")

    def test_a_call_that_names_both_repo_and_owner_is_a_usage_error(self):
        self.assertEqual(self.upgrade(REPO, "--owner", OWNER), 2)
        self.assertIn("not both and not neither", self.err.getvalue())
        self.assertEqual(self.gh.calls(), [])

    def test_a_malformed_repo_is_a_usage_error_before_any_call(self):
        self.assertEqual(self.upgrade("not-a-repo"), 2)
        self.assertIn("REPO must be owner/name", self.err.getvalue())
        self.assertEqual(self.gh.calls(), [])

    def test_a_repo_name_the_search_returns_is_checked_before_anything_is_written(self):
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.pin())
        self.route_put(REPO, fakegh.ok("{}"))
        self.route_owner(OWNER, REPO, "you/../../evil")
        self.assertEqual(self.upgrade("--owner", OWNER), 2)
        self.assertIn("not owner/name", self.err.getvalue())
        self.assertEqual(self.puts(), [], "a name that is not owner/name is never written to")

    def test_a_malformed_owner_is_a_usage_error_before_any_call(self):
        self.assertEqual(self.upgrade("--owner", "not an owner"), 2)
        self.assertIn("--owner must be a GitHub login", self.err.getvalue())


    # The names a caller already watches are kept, and the repo's workflows are not read again.
    def test_upgrade_keeps_the_names_the_caller_already_watches_and_reads_no_workflow(self):  # mutant: upgrade re-reads the repo's workflows
        self.route_release()
        self.route_template()
        existing = init.render_caller(CALLER, OLD, init.ENGINE_REPO, workflows=["Build Test", "Lint"])
        self.route_caller(REPO, existing)
        self.route_put(REPO, fakegh.ok("{}"))
        self.gh.route(LISTING, workflows(["CI", "Release"]))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        written = self.written(self.puts()[0])
        self.assertIn('    workflows: ["Build Test", "Lint"] # piv init', written)
        self.assertEqual(self.api_calls("actions/workflows"), [])

    def test_upgrade_keeps_a_trigger_that_is_off(self):  # mutant: upgrade writes the template's default names
        self.route_release()
        self.route_template()
        self.route_caller(REPO, init.render_caller(CALLER, OLD, init.ENGINE_REPO, workflows=[]))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        written = self.written(self.puts()[0])
        self.assertIsNone(RED_MAIN_KEY.search(written), written)
        self.assertIsNone(re.search(r"^\s*workflows:", written, re.MULTILINE), written)

    def test_upgrade_takes_the_empty_list_an_earlier_release_wrote_and_drops_the_trigger(self):  # mutant: the empty list is kept, and GitHub refuses the caller
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.caller_with_list(["    workflows: []"]))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        written = self.written(self.puts()[0])
        self.assertIsNone(RED_MAIN_KEY.search(written), written)
        self.assertNotIn("workflows: []", written)
        assert_no_empty_workflows_list(self, written)

    def caller_with_list(self, lines: list[str]) -> str:
        """The caller at the old pin, its workflow_run list replaced by ``lines``: the list as a hand edit left it."""
        out = []
        for line in self.pin().splitlines():
            if line.lstrip().startswith("workflows:"):
                out.extend(lines)
            else:
                out.append(line)
        return "\n".join(out) + "\n"

    def assert_list_refused(self, text: str, offending: str) -> None:
        """piv upgrade refuses the repo, names the line it cannot read, and writes nothing to the caller."""
        number = text.splitlines().index(offending) + 1
        self.route_release()
        self.route_template()
        self.route_caller(REPO, text)
        self.assertEqual(self.upgrade(REPO), 1, self.text())
        self.assertIn(f"piv upgrade {REPO}: refused:", self.out.getvalue())
        self.assertIn(f"line {number}", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a list piv cannot read is never rewritten, so the trigger is never turned off by a parse")

    def test_a_multi_line_flow_list_is_refused_and_nothing_is_written(self):  # mutant: the list parses to [], and upgrade writes workflows: []
        self.assert_list_refused(
            self.caller_with_list(['    workflows: ["CI",', '      "Build"] # a hand edit']),
            '    workflows: ["CI",',
        )

    def test_a_flow_list_that_breaks_after_the_bracket_is_refused_and_nothing_is_written(self):  # mutant: the list parses to [], and upgrade writes workflows: []
        self.assert_list_refused(
            self.caller_with_list(["    workflows: [", '      "CI", "Build"]']),
            "    workflows: [",
        )

    def test_a_tab_indented_block_list_is_refused_and_nothing_is_written(self):  # mutant: a tab is not indentation, so the block ends before its first item
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.caller_with_list(["    workflows:", '\t- "CI"']))
        self.assertEqual(self.upgrade(REPO), 1, self.text())
        self.assertIn(f"piv upgrade {REPO}: refused:", self.out.getvalue())
        self.assertIn("tab", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a tab-indented list is never rewritten")

    def test_a_hash_inside_a_quoted_name_is_refused_and_nothing_is_written(self):  # mutant: the comment is cut inside the quotes, and the name is read as CI
        self.assert_list_refused(
            self.caller_with_list(['    workflows: ["CI #2"]']),
            '    workflows: ["CI #2"]',
        )

    def test_a_workflow_run_with_no_list_is_refused_and_nothing_is_written(self):  # mutant: the missing list is rewritten as workflows: []
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.caller_with_list([]))
        self.assertEqual(self.upgrade(REPO), 1, self.text())
        self.assertIn(f"piv upgrade {REPO}: refused:", self.out.getvalue())
        self.assertIn("has no workflows list", self.out.getvalue())
        self.assertEqual(self.puts(), [], "a missing list is never written as an empty one")

    def test_a_block_list_of_names_is_read_and_rewritten_as_the_flow_form(self):  # guard: a block list is a handled form, so the names survive
        self.route_release()
        self.route_template()
        self.route_caller(REPO, self.caller_with_list(["    workflows:", '      - "CI"', "      - Build"]))
        self.route_put(REPO, fakegh.ok("{}"))
        self.assertEqual(self.upgrade(REPO), 0, self.text())
        self.assertIn('    workflows: ["CI", "Build"] # piv init', self.written(self.puts()[0]))


class WorkflowNamesInitTest(PivTest):
    """init writes the names of the repo's workflows, but the caller's own file, into the red-main trigger's filter."""

    def test_init_watches_each_workflow_of_the_repo_but_the_callers_own_file(self):  # mutant: the caller's file is watched, or the names are fixed to CI
        self.happy_path(replace={LISTING: [workflows(["Release", "CI", "pivotal"])]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        written = base64.b64decode(self.caller_put()["content"]).decode("utf-8")
        self.assertIn('    workflows: ["CI", "Release"] # piv init writes', written)
        self.assertNotIn('"pivotal"', written)

    def test_init_says_which_workflows_the_trigger_watches(self):  # mutant: the trigger line is not printed
        self.happy_path(replace={LISTING: [workflows(["Release", "CI"])]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 0, self.err.getvalue())
        self.assertIn("red-main trigger: watching CI, Release", self.out.getvalue())

    def test_a_repo_with_no_workflow_besides_the_caller_is_refused_before_any_write(self):  # mutant: an empty list is written
        self.happy_path(replace={LISTING: [workflows(["pivotal"])]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("has no workflow besides the Pivotal caller, so a red main would start no incident", self.err.getvalue())
        self.assertIn("--no-ci", self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])
        assert_no_empty_workflows_list(self, self.out.getvalue() + self.err.getvalue())
        self.assertEqual(self.calls("variable", "set"), [], "nothing was written before the refusal")

    def test_no_ci_writes_a_caller_with_no_workflow_run_reads_no_workflow_and_says_the_trigger_is_off(self):  # mutant: --no-ci writes workflows: [] (GitHub refuses it)
        self.happy_path(replace={LISTING: [workflows(["CI"])]})
        self.assertEqual(self.piv(REPO, "--check", "npm test", "--no-ci"), 0, self.err.getvalue())
        written = base64.b64decode(self.caller_put()["content"]).decode("utf-8")
        self.assertIsNone(RED_MAIN_KEY.search(written), written)
        assert_no_empty_workflows_list(self, written)
        self.assertEqual([c for c in self.gh.calls() if "actions/workflows" in " ".join(c["args"])], [])
        self.assertIn("red-main trigger: off (--no-ci)", self.out.getvalue())

    def test_a_name_that_cannot_be_one_quoted_scalar_is_refused_with_the_name_shown_and_nothing_is_written(self):
        # mutant: checked_workflow_name lets the name through, and the caller is written with it
        names = ("Build]", "Ci\nx", "a,b", "x#y", "bad\u202eorder", "${{ github.token }}", "__PIVOTAL_CI_WORKFLOWS__", "0" * 40)
        for number, name in enumerate(names):
            with self.subTest(name=name):
                self.gh = fakegh.FakeGh(self.root / f"bin{number}")
                self.out, self.err = io.StringIO(), io.StringIO()
                self.happy_path(replace={LISTING: [workflows([name])]})
                self.assertEqual(self.piv(REPO, "--check", "npm test"), 1, self.out.getvalue())
                self.assertIn(ascii(name), self.err.getvalue())
                self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])

    def test_a_listing_that_does_not_hold_every_workflow_is_refused_before_any_write(self):  # mutant: the first page is taken as all of them
        self.happy_path(replace={LISTING: [workflows(["CI"], total=101)]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("no complete list of workflows", self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])

    def test_a_workflow_with_no_name_or_path_is_refused_before_any_write(self):  # mutant: an entry without its path is taken as a name
        bad = fakegh.ok(json.dumps({"total_count": 1, "workflows": [{"name": "CI"}]}))
        self.happy_path(replace={LISTING: [bad]})
        self.assertEqual(self.piv(REPO, "--check", "npm test"), 1)
        self.assertIn("no name or path", self.err.getvalue())
        self.assertEqual(self.calls("api", "-X", "PUT", WORKFLOW), [])


class WorkflowNamesRenderTest(unittest.TestCase):
    """Each name is one double-quoted YAML scalar: quotes and backslashes escaped, and nothing that breaks the scalar."""

    def test_quotes_and_backslashes_are_escaped_as_yaml_data(self):  # mutant: a quote or a backslash goes in unescaped
        rendered = init.render_caller(CALLER, SHA, workflows=['Lint "fast"', "back\\slash", "Build: x"])
        self.assertIn('    workflows: ["Lint \\"fast\\"", "back\\\\slash", "Build: x"] # piv init', rendered)

    def test_the_names_read_back_from_the_rendered_caller_are_the_names_written(self):  # mutant: the read does not undo the escapes
        names = ["Build Test", 'Lint "fast"', "back\\slash", "it's", "Build: x"]
        rendered = init.render_caller(CALLER, SHA, workflows=names)
        self.assertEqual(init.caller_workflows(rendered), names)

    def test_a_template_without_the_workflow_placeholder_is_refused(self):  # mutant: no placeholder check, so no name is written
        template = CALLER.replace(init.CI_PLACEHOLDER, "CI")
        with self.assertRaisesRegex(init.PivError, "workflow placeholder"):
            init.render_caller(template, SHA, workflows=["CI"])

    def test_the_pins_are_checked_again_once_the_names_are_in(self):  # mutant: the names are inserted after the only pin check
        with self.assertRaisesRegex(init.PivError, "not pinned"):
            init.render_caller(CALLER, SHA, workflows=[f"{init.ENGINE_REPO} other"])

    def test_an_empty_list_renders_the_trigger_off_by_removing_its_whole_block(self):  # mutant: an empty list is written as workflows: []
        rendered = init.render_caller(CALLER, SHA, workflows=[])
        self.assertIsNone(RED_MAIN_KEY.search(rendered), rendered)
        self.assertNotIn("types: [completed]", rendered)
        self.assertNotIn(init.CI_PLACEHOLDER, rendered)
        self.assertNotRegex(rendered, r"(?m)^\s*workflows:")
        self.assertIn("  workflow_dispatch:\n\npermissions: {}", rendered)
        assert_no_empty_workflows_list(self, rendered)

    def test_no_caller_it_renders_holds_an_empty_workflows_list(self):  # mutant: any path that writes workflows: [] (a generic check)
        for names in ([], ["CI"], ["Build Test", "Lint"], ['Lint "fast"']):
            with self.subTest(names=names):
                assert_no_empty_workflows_list(self, init.render_caller(CALLER, SHA, workflows=names))

    def test_a_template_whose_red_main_block_cannot_be_removed_is_refused_with_no_names(self):  # mutant: the block is left, with an empty list
        template = CALLER.replace("    types: [completed]\n", "    types: [completed, requested]\n")
        with self.assertRaisesRegex(init.PivError, "red-main trigger"):
            init.render_caller(template, SHA, workflows=[])
        self.assertEqual(init.render_caller(CALLER, SHA, workflows=["CI"]).count("types: [completed]"), 1)


class CallerWorkflowsReadTest(unittest.TestCase):
    """caller_workflows reads the list in the forms piv writes, and refuses every other form by line: never an empty list."""

    LIST = '    workflows: ["CI"] # piv init writes the names of the repo\'s other workflows here (none with --no-ci)'
    RUN = "  workflow_run: # zizmor: ignore[dangerous-triggers]"

    def list_line(self) -> int:
        """The 0-based index of the workflows line in the rendered caller: where the lines of a case begin."""
        return init.render_caller(CALLER, SHA, workflows=["CI"]).splitlines().index(self.LIST)

    def caller(self, *lines: str) -> str:
        """The caller with its workflows line replaced by ``lines``, as a hand edit would leave it."""
        out = []
        for line in init.render_caller(CALLER, SHA, workflows=["CI"]).splitlines():
            if line == self.LIST:
                out.extend(lines)
            else:
                out.append(line)
        return "\n".join(out) + "\n"

    def test_the_forms_piv_writes_and_the_block_form_are_read(self):  # mutant: a handled form is refused, or its names are lost
        cases = {
            '    workflows: ["CI", "Build Test", \'Lint\', "a \\"q\\""] # c': ["CI", "Build Test", "Lint", 'a "q"'],
            "    workflows: []": [],
            "    workflows: [ ] # none": [],
        }
        for line, names in cases.items():
            with self.subTest(line=line):
                self.assertEqual(init.caller_workflows(self.caller(line)), names)
        block = self.caller("    workflows:", '      - "CI"', "      - Build # the second", "    types: [completed]")
        self.assertEqual(init.caller_workflows(block), ["CI", "Build"])

    def test_a_caller_with_no_workflow_run_watches_nothing(self):  # mutant: no workflow_run is an error rather than none
        self.assertEqual(init.caller_workflows("name: x\non: push\n"), [])

    def test_a_list_in_a_form_piv_does_not_read_is_refused_naming_its_line(self):  # mutant: the list parses to [], which turns the trigger off
        # Each case: the lines that replace the workflows line, and the index (in those lines) of the one to name.
        cases = {
            "a multi-line flow list": (['    workflows: ["CI",', '      "Build"]'], 0),
            "a flow list that breaks after the bracket": (["    workflows: [", '      "CI", "Build"]'], 0),
            "a tab-indented block item": (["    workflows:", '\t- "CI"'], 1),
            "a hash inside a quoted name": (['    workflows: ["CI #2"]'], 0),
            "a hash inside a quoted block item": (["    workflows:", '      - "CI #2"'], 1),
            "a comma inside a quoted name": (['    workflows: ["Build, Test"]'], 0),
            "a bracket inside a quoted name": (['    workflows: ["Build]"]'], 0),
            "a scalar list": (['    workflows: "CI"'], 0),
            "a second workflows list": (['    workflows: ["CI"]', '    workflows: ["Build"]'], 1),
        }
        for what, (lines, index) in cases.items():
            with self.subTest(what=what):
                text = self.caller(*lines)
                number = self.list_line() + index + 1
                with self.assertRaises(init.PivError) as caught:
                    init.caller_workflows(text)
                self.assertIn(f"line {number} of {init.WORKFLOW_PATH}", str(caught.exception))
                self.assertIn("edit the list", str(caught.exception))

    def test_a_workflow_run_with_no_list_watches_nothing_to_a_reader_but_is_refused_before_a_rewrite(self):  # mutant: a missing list is written as an empty one
        text = self.caller("    types: [completed]")
        self.assertEqual(init.caller_workflows(text), [])
        with self.assertRaises(init.PivError) as caught:
            init.complete_caller_workflows(text)
        self.assertIn(f"the workflow_run in {init.WORKFLOW_PATH} has no workflows list", str(caught.exception))

    def test_a_refused_list_shows_its_text_as_ascii(self):  # mutant: the line is printed raw, so a control character reaches the terminal
        with self.assertRaises(init.PivError) as caught:
            init.caller_workflows(self.caller("    workflows: [CI\x1b[2J]"))
        self.assertNotIn("\x1b", str(caught.exception))
        self.assertIn("\\x1b", str(caught.exception))


class FakeGhIsStrictTest(unittest.TestCase):
    """The fake refuses a flag the real gh does not have, so the piv tests can trust what they pass."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gh = fakegh.FakeGh(Path(self._tmp.name) / "bin")

    def tearDown(self):
        self._tmp.cleanup()

    def run_fake(self, *argv: str, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([str(self.gh.path), *argv], input=stdin, capture_output=True, text=True, check=False)

    def test_refuses_a_flag_the_real_secret_set_does_not_have(self):
        self.gh.route("secret set", fakegh.ok())
        done = self.run_fake("secret", "set", "NAME", "--repo", REPO, "--body-file", "-", stdin="v")
        self.assertEqual(done.returncode, 2)
        self.assertIn("has no flag --body-file", done.stderr)
        self.assertEqual(len(self.gh.calls()), 1, "the refused call is still logged, so a test can see it")

    def test_refuses_a_flag_the_real_variable_set_does_not_have(self):
        self.gh.route("variable set", fakegh.ok())
        done = self.run_fake("variable", "set", "NAME", "--repo", REPO, "--body-file", "-", stdin="v")
        self.assertEqual(done.returncode, 2)
        self.assertIn("has no flag --body-file", done.stderr)

    def test_refuses_an_unknown_gh_command(self):
        self.gh.route("destroy", fakegh.ok())
        done = self.run_fake("destroy", "everything")
        self.assertEqual(done.returncode, 2)
        self.assertIn("no such gh command", done.stderr)

    def test_accepts_the_flags_the_real_commands_have(self):
        self.gh.route("secret set", fakegh.ok())
        self.gh.route("variable set", fakegh.ok())
        self.gh.route("label create", fakegh.ok())
        self.gh.route("repo edit", fakegh.ok())
        self.gh.route("api", fakegh.ok())
        accepted = [
            ("secret", "set", "NAME", "--repo", REPO),
            ("variable", "set", "NAME", "--repo", REPO, "--body", "value"),
            ("label", "create", "pivotal", "--repo", REPO, "--color", "5319e7", "--description", "x", "--force"),
            ("repo", "edit", REPO, "--add-topic", "pivotal"),
            ("api", "-X", "PUT", WORKFLOW, "--input", "-"),
            ("api", "-H", "Accept: application/vnd.github.raw", f"repos/{REPO}/contents/x?ref={SHA}"),
        ]
        for argv in accepted:
            with self.subTest(argv=argv):
                self.assertEqual(self.run_fake(*argv).returncode, 0)

    def test_a_flag_that_takes_a_value_skips_that_value(self):
        self.gh.route("label create", fakegh.ok())
        # `-f` is --force here, but a value for `--description`: it must not be read as a flag.
        done = self.run_fake("label", "create", "x", "--description", "-f", "--color", "5319e7")
        self.assertEqual(done.returncode, 0, done.stderr)


class LabelsMatchThePlanTest(unittest.TestCase):
    def test_the_plan_names_these_labels(self):
        self.assertEqual({label for label, _colour, _text in init.LABELS}, LABELS)

    def test_the_trigger_labels_are_the_ones_the_engine_reads_as_triggers(self):
        names = {label for label, _colour, _text in init.LABELS}
        triggers = {label for label in names if trust.PIVOTAL_LABEL.fullmatch(label)}
        self.assertEqual(triggers, {"pivotal", "pivotal:build", "pivotal:incident", "pivotal:docs"})


class HelpScreenTest(unittest.TestCase):
    """`piv --help` shows four commands with an example each and one `advanced:` line; `piv help advanced` lists every
    command with its description. The four are on the first screen, the rest are one command away (cli-first-screen)."""

    def screen(self, argv: tuple[str, ...] = ("--help",)) -> str:
        """What the help argv prints. argparse writes to the real stdout, so it is captured there, not through main."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):  # argparse prints help itself; piv help prints through main's stdout
            code = cli.main(list(argv), {}, out, io.StringIO())
        self.assertEqual(code, 0, f"piv {' '.join(argv)} does not exit 0")
        return out.getvalue()

    def advanced(self, parser: argparse.ArgumentParser | None = None) -> str:
        return cli.advanced_help(parser or cli.build_parser())

    def test_the_first_screen_shows_the_four_commands_before_the_advanced_line(self):
        screen = self.screen()
        self.assertEqual(first_screen_problems(screen, set(COMMANDS)), [])

    def test_the_first_screen_shows_the_parsers_own_description_of_each_of_the_four(self):
        # The help text is build_parser's, not a second copy here: a command whose help= is rewritten is followed.
        screen = " ".join(self.screen().split())
        for name, line in cli.each_command(cli.build_parser()):
            if name in FIRST_SCREEN:
                with self.subTest(command=name):
                    self.assertIn(line, screen)

    def test_the_advanced_line_names_every_other_command_and_no_other_word(self):
        line = next(one for one in self.screen().splitlines() if one.startswith("advanced:"))
        listed = set(re.findall(r"[a-z]+", line.split("(")[0])) - {"advanced", "piv"}
        self.assertEqual(listed, set(COMMANDS) - set(FIRST_SCREEN))

    def test_every_command_still_parses(self):
        for name, argv in sorted(COMMANDS.items()):
            with self.subTest(command=name), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.build_parser().parse_args(argv).command, name)

    def test_every_commands_own_help_still_shows_its_own_usage(self):
        # The first screen is the only thing that changed: each subparser is still argparse's own parser.
        for name, argv in sorted(COMMANDS.items()):
            with self.subTest(command=name):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
                    cli.build_parser().parse_args([*argv, "--help"])
                self.assertEqual(stop.exception.code, 0)
                self.assertIn(f"usage: gh piv {name}", out.getvalue())

    def test_piv_help_advanced_prints_every_command_with_its_description(self):
        text = self.advanced()
        flat = " ".join(text.split())
        for name, line in cli.each_command(cli.build_parser()):
            with self.subTest(command=name):
                self.assertIsNotNone(re.search(rf"^\s+{name}\s+\S", text, re.MULTILINE),
                                     f"piv help advanced does not show {name} with a description")
                self.assertIn(f"{name} {line}", flat, f"piv help advanced does not say what {name} does")

    def test_piv_help_prints_the_first_screen(self):
        self.assertEqual(first_screen_problems(self.screen(("help",)), set(COMMANDS)), [])

    def test_piv_help_refuses_an_unknown_topic_with_exit_2(self):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["help", "nonsense"], {}, io.StringIO(), err)
        self.assertEqual(code, 2)
        self.assertIn("advanced", err.getvalue())

    def test_every_example_on_the_first_screen_is_a_command_the_parser_takes(self):
        self.assertEqual(set(cli.EXAMPLES), set(FIRST_SCREEN), "a first-screen command has no example, or an example has no command")
        for name in FIRST_SCREEN:
            with self.subTest(command=name):
                argv = shlex.split(cli.EXAMPLES[name])
                self.assertEqual(argv[0], "piv", f"the example of {name} does not start with piv")
                with contextlib.redirect_stderr(io.StringIO()):
                    cli.build_parser().parse_args(argv[1:])

    def test_a_mutant_that_lists_every_command_before_the_advanced_line_is_caught(self):
        # The ticket's mutant: FIRST is every command, so the first screen lists them all and hides nothing.
        original = cli.FIRST
        cli.FIRST = tuple(sorted(COMMANDS))
        try:
            screen = cli.build_parser().format_help()
        finally:
            cli.FIRST = original
        problems = first_screen_problems(screen, set(COMMANDS))
        self.assertTrue(any("shows more than four" in problem for problem in problems), problems)

    def test_a_mutant_that_hides_one_command_from_the_parser_is_caught(self):
        # The other mutant: a command is gone from the parser, so it is gone from the first screen and from
        # `piv help advanced`, and its own argv no longer parses.
        for name in sorted(COMMANDS):
            with self.subTest(hidden=name):
                parser = cli.build_parser()
                [subs] = [action for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
                del subs.choices[name]  # the mutant: build_parser no longer has this command
                problems = first_screen_problems(parser.format_help(), set(COMMANDS))
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        parser.parse_args(COMMANDS[name])
                self.assertNotIn(name, [line.split()[0] for line in self.advanced(parser).splitlines() if line.startswith("  ")],
                                 f"{name} is still in piv help advanced")
                self.assertTrue(any(name in problem for problem in problems), problems)


if __name__ == "__main__":
    unittest.main()
