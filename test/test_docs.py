"""The docs (F9): README.md, docs/QUICKSTART.md, docs/EXAMPLES.md, docs/SECURITY.md, docs/FAQ.md and docs/MODELS.md name only
commands that exist, run the Quickstart's commands in order, name the secrets those commands need, and mark every number that is
not measured. Every doc links to the live record in docs/engines.md.

Nothing here runs a command or reaches the network. The commands are parsed by the real `piv` parser (gh-piv/piv/cli.py),
and `test/docs.sh` runs `--help` on each subcommand the docs name.
"""

import argparse
import ast
import contextlib
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gh-piv"))
sys.path.insert(0, str(ROOT))

from engine import doccheck, modelsup, route, trust  # noqa: E402
from engine import job as engine_job  # noqa: E402
from engine import report as report_job  # noqa: E402
from piv import cli, do, fleet, init, serve, status  # noqa: E402

README = ROOT / "README.md"
QUICKSTART = ROOT / "docs" / "QUICKSTART.md"
EXAMPLES = ROOT / "docs" / "EXAMPLES.md"
SECURITY = ROOT / "docs" / "SECURITY.md"
FAQ = ROOT / "docs" / "FAQ.md"
MODELS = ROOT / "docs" / "MODELS.md"
WALKTHROUGH = ROOT / "docs" / "WALKTHROUGH.md"
DEMO_TAPE = ROOT / "docs" / "demo.tape"
DOCS = (README, QUICKSTART, EXAMPLES, SECURITY, FAQ, MODELS, WALKTHROUGH)
FENCE = re.compile(r"^ {0,3}```(\w*)\s*$")  # a list item's block is indented up to three spaces
PIV_WORDS = re.compile(r"\bpiv ([a-z][a-z-]*)")  # a `piv` followed by a word, in prose or code
PIV_SPAN = re.compile(r"`((?:gh )?piv [^`]*)`")  # an inline code span that starts with `piv ` or `gh piv `
SHELL_SEPARATORS = ("&&", "||", ";", "|")  # a line's commands are cut here, outside quotes

# The proven table: the Quickstart's top carries it; every other doc links to docs/engines.md's Live record, and
# docs/engines.md's "Live record" is the source of truth (the operator's 2026-11-12 notes).
PROVEN_ROW = "Proven live (run id, date)"
FROZEN_ROW = "Built and tested with fakes, not run live"
NOT_BUILT_ROW = "Known limits"  # the third row of the proven table: what happens and what to do, not a feature list (v2 docs rule 1)
ROW_HEADINGS = (PROVEN_ROW, FROZEN_ROW, NOT_BUILT_ROW)
TABLE_FILES = (QUICKSTART,)  # the README has no table: its first screen is a pitch and commands
LINK_FILES = (EXAMPLES, SECURITY, FAQ)
TABLE_LINK = "See the live record in [engines.md](engines.md#live-record)."
ENGINES = ROOT / "docs" / "engines.md"
# The Quickstart's "Built and tested with fakes, not run live" row, item by item: the words the row may use for the item,
# and the words of the Live record's NOT PROVEN LIVE list that carry it. The row holds one item per ";"-separated part, so an
# item added to the row without an entry here fails, and so does an entry the record no longer calls not proven.
NOT_RUN_LIVE_ITEMS = (
    ("the incident and event triggers", "incident and event triggers"),
    ("the self-hosted runner tiers", "self-hosted runner tiers"),
    ("`piv demo`", "`piv demo`"),
    ("a review run on the one-key preset", "review run on the one-key preset"),
    ("a merge after the base moved", "merge after the base moved"),
)
# The names the Live record's PROVEN LIVE list proves, as the Quickstart writes them: each is checked to be in that list, and
# none of them may be called not run live in the Quickstart's row (mutant: `review` back in the row is red).
PROVEN_LIVE_NAMES = ("`trust`", "`ack`", "`plan`", "`models-up`", "`build`", "`review`", "`assemble`", "`gate`", "`publish`", "`piv land`")


def fenced_bash(path: Path) -> list[str]:
    """The lines of every ```bash block in the file, in order. Other blocks (output, text) are not commands."""
    lines, inside, kind = [], False, ""
    for line in path.read_text(encoding="utf-8").splitlines():
        fence = FENCE.match(line)
        if fence and not inside:
            inside, kind = True, fence.group(1)
        elif fence and inside:
            inside = False
        elif inside and kind == "bash":
            lines.append(line)
    return lines


def prose_spans(path: Path) -> list[str]:
    """The inline code spans of the prose (outside every fence) that start with `piv `, in order."""
    spans, inside = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            inside = not inside
        elif not inside:
            spans.extend(PIV_SPAN.findall(line))
    return spans


def bash_commands(line: str) -> list[list[str]]:
    """The words of each command in one bash line: the line is cut at &&, ||, ; and | (not inside quotes), a leading
    `$ ` prompt is dropped and a trailing `#` comment is cut. A segment that is not piv is returned too: the caller checks it."""
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    segments, current = [], []
    for word in lexer:
        if word in SHELL_SEPARATORS:
            segments.append(current)
            current = []
        else:
            current.append(word)
    segments.append(current)
    return [words[1:] if words[:1] == ["$"] else words for words in segments]


WRAPPERS = ("sudo", "env", "time")  # a word that runs the command after it: `sudo --preserve-env=GH_TOKEN gh piv ...` (I-8)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def unwrapped(words: list[str]) -> list[str]:
    """The words after each leading sudo, env or time, with that wrapper's flags and (for env) its NAME=value settings dropped."""
    while words and words[0] in WRAPPERS:
        words = words[1:]
        while words and (words[0].startswith("-") or ASSIGNMENT.match(words[0])):
            words = words[1:]
    return words


def piv_commands(path: Path, prose: bool = True) -> list[list[str]]:
    """The argv after `piv` (or `gh piv`) of each command that runs piv in a bash block, then (with prose) each inline span
    that carries arguments. A span that is only a subcommand's name, such as `piv do`, is a name: PIV_WORDS checks it.
    Bash lines come first, in order, so prose=False is the order the Quickstart runs in."""
    commands = []
    for line in fenced_bash(path):
        for words in bash_commands(line):
            words = unwrapped(words)
            if words[:2] == ["gh", "piv"]:
                commands.append(words[2:])
            elif words[:1] == ["piv"]:
                commands.append(words[1:])
    if prose:
        for span in prose_spans(path):
            words = shlex.split(span)
            if words[:2] == ["gh", "piv"]:
                words = words[1:]
            if len(words) > 2:  # `piv` and a subcommand, then at least one argument
                commands.append(words[1:])
    return commands


def subcommands() -> set[str]:
    for action in cli.build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("the piv parser has no subcommands")


DOCS_SH = ROOT / "test" / "docs.sh"
REFERENCE = ROOT / "docs" / "REFERENCE.md"
REFERENCE_TOOL = ROOT / "tools" / "reference.py"
# test/docs.sh derives its subcommand list from cli.build_parser() at run time (mapfile over python3 -c), instead of a
# hand-kept subs=(...) array, so a new subcommand cannot be forgotten there. These read that derivation and run it, so
# the tests hold docs.sh to the parser by executing the very list it will loop over.
DERIVES_SUBS = re.compile(r"mapfile -t subs < <\((?P<cmd>python3 -c '[^']*')\)", re.MULTILINE)
SUBS_LOOP = re.compile(r'for sub in "\$\{subs\[@\]\}"; do')


def docs_sh_derives_from_parser(script: str) -> bool:
    """Whether test/docs.sh derives its subs list by running the piv parser (the mapfile over python3 -c)."""
    return DERIVES_SUBS.search(script) is not None


def derived_docs_sh_subcommands(script: str) -> set[str]:
    """The piv subcommands test/docs.sh would run --help on: run its parser-derivation and read the names it prints."""
    match = DERIVES_SUBS.search(script)
    if match is None:
        raise AssertionError("test/docs.sh no longer derives its subs list from the parser")
    done = subprocess.run(["bash", "-c", match.group("cmd")], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError("test/docs.sh's subcommand derivation failed: " + done.stderr)
    return set(done.stdout.split())


def section(text: str, heading: str) -> str:
    """The text under one `## ` heading, up to the next one."""
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start: end if end != -1 else len(text)]


class DocCommandsTest(unittest.TestCase):
    def test_every_documented_piv_command_parses_with_the_real_parser(self):
        parser = cli.build_parser()
        for path in DOCS:
            for words in piv_commands(path):
                with self.subTest(file=path.name, command=words):
                    if "--help" in words:
                        continue  # `gh piv --help` names no command; docs.sh runs it
                    try:
                        with contextlib.redirect_stderr(io.StringIO()):
                            parser.parse_args(words)
                    except SystemExit as stop:
                        self.fail(f"{path.name} shows a command the parser refuses (exit {stop.code}): piv {' '.join(words)}")

    def test_the_readme_init_block_is_parsed_though_the_list_indents_it(self):
        # README step 2 is a list item, so its ```bash block is indented; a fence at column 0 never matched it.
        self.assertIn(["init", "you/my-app", "--check", "npm test"], piv_commands(README))

    def test_the_readme_prose_spans_with_arguments_are_parsed(self):
        # README step 3 names a command in a code span, not in a fence: `piv do you/my-app "add CSV export"`.
        self.assertIn(["do", "you/my-app", "add CSV export"], piv_commands(README))

    def test_the_documented_init_do_and_kaggle_setup_pass_their_own_checks(self):
        # Each request builder checks its input before any gh or kaggle call (init.request, do.request, serve.request).
        # The env is the Quickstart's exports with stand-in values, so the names and the URL shape are the docs'.
        env = {
            "KAGGLE_USERNAME": "you",
            "PIVOTAL_KAGGLE_URL": "https://pivotal-serve.ngrok-free.app",
            "NGROK_AUTHTOKEN": "a" * 40,
        }
        parser = cli.build_parser()
        seen = set()
        for path in DOCS:
            for words in piv_commands(path):
                if not words or words[0] not in ("init", "do", "kaggle") or "--help" in words:
                    continue
                args = parser.parse_args(words)
                with self.subTest(command=words):
                    if args.command == "init":
                        init.request(args.repo, check=args.check, setup=args.setup, preset=args.preset,
                                     level=args.level, release=args.release, update=args.update)
                    elif args.command == "do":
                        do.request(args.repo, args.text, line=args.line, score=args.score, target=args.target)
                    else:
                        serve.request(env, args.repos, owners=args.owner, only=getattr(args, "only", False),
                                      rotating=args.kaggle_command == "rotate")
                seen.add(args.command)
        self.assertEqual(seen, {"init", "do", "kaggle"}, "the docs no longer show each of these commands")

    def test_every_piv_word_in_the_docs_is_a_real_subcommand(self):
        known = subcommands()
        for path in DOCS:
            text = path.read_text(encoding="utf-8")
            for word in PIV_WORDS.findall(text):
                with self.subTest(file=path.name, word=word):
                    self.assertIn(word, known, f"{path.name} names `piv {word}`, which is not a piv subcommand")

    def test_each_preset_and_level_the_docs_name_is_a_real_one(self):
        # piv refuses a bad preset or level only when it runs, so the docs must name real ones (fix round 2, S-1).
        presets, levels = [], []
        for path in DOCS:
            for words in piv_commands(path):
                if "--preset" in words:
                    at = words.index("--preset")
                    self.assertLess(at + 1, len(words), f"{path.name}: --preset has no value")
                    presets.append((path.name, words[at + 1]))
                if words[:1] == ["level"] and len(words) >= 3:
                    levels.append((path.name, words[2]))
        # QUICKSTART.md no longer uses --preset (defaults to one-key)
        for name, preset in presets:
            with self.subTest(file=name, preset=preset):
                self.assertTrue((ROOT / "presets" / f"{preset}.json").is_file(), f"{name} names --preset {preset}")
        for name, level in levels:
            with self.subTest(file=name, level=level):
                self.assertIn(level, init.LEVELS, f"{name} names piv level {level}")

    def test_piv_preset_check_names_only_shipped_presets(self):  # fix round 1, S-4: it reads presets/<name>.json only
        for path in DOCS:
            for words in piv_commands(path):
                if words[:2] == ["preset", "check"]:
                    for name in words[2:]:
                        if name != "--all" and not name.isupper():  # NAME is a placeholder, as the usage lines write it
                            with self.subTest(file=path.name, name=name):
                                self.assertIn(name, preset_names(), f"{path.name} checks {name}, which is not in presets/")

    def test_docs_sh_runs_help_on_every_subcommand_the_docs_name(self):
        script = DOCS_SH.read_text(encoding="utf-8")
        self.assertIsNotNone(SUBS_LOOP.search(script), 'test/docs.sh does not loop over "${subs[@]}"')
        listed = derived_docs_sh_subcommands(script)
        named = {words[0] for path in DOCS for words in piv_commands(path) if words and words[0] != "--help"}
        for path in DOCS:  # inline mentions too: a command the prose names must run as well
            named |= set(PIV_WORDS.findall(path.read_text(encoding="utf-8")))
        self.assertLessEqual(named, listed, "test/docs.sh does not run --help on: " + ", ".join(sorted(named - listed)))
        self.assertLessEqual(listed, subcommands(), "test/docs.sh names a subcommand piv does not have")

    def test_docs_sh_runs_help_on_exactly_the_parsers_subcommands(self):
        # docs.sh derives its subs list from cli.build_parser(); this runs that derivation and holds it to the parser both
        # ways, so a subcommand added to the parser is run and no stale name lingers.
        script = DOCS_SH.read_text(encoding="utf-8")
        self.assertTrue(docs_sh_derives_from_parser(script), "test/docs.sh no longer derives its subs list from the parser")
        derived = derived_docs_sh_subcommands(script)
        self.assertEqual(derived, subcommands(), "test/docs.sh's derived subcommand list is not cli.build_parser()'s")

    def test_a_mutant_that_drops_any_one_subcommand_from_docs_sh_is_caught(self):
        script = DOCS_SH.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(subcommands()), 16)
        derived = derived_docs_sh_subcommands(script)
        self.assertEqual(derived, subcommands())
        for name in sorted(subcommands()):
            with self.subTest(dropped=name):
                # A derivation that missed ``name`` makes the exactly-the-parser check (derived == subcommands) fail, and the
                # delta is exactly this one name.
                missing = subcommands() - (derived - {name})
                self.assertEqual(missing, {name}, "the exactly-the-parser check does not catch a dropped subcommand")


class ParserTest(unittest.TestCase):
    """piv_commands reads each command a line runs, not only a line that starts with piv (fix round 2, I-4): one fixture per shape."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def parsed(self, body: str, prose: bool = True) -> list[list[str]]:
        path = self.dir / "fixture.md"
        path.write_text(body, encoding="utf-8")
        return piv_commands(path, prose=prose)

    def test_a_piv_command_after_and_and_is_parsed(self):
        self.assertIn(["doctor", "you/my-app", "--chek"], self.parsed("```bash\ncd my-app && piv doctor you/my-app --chek\n```\n"))

    def test_a_piv_command_after_each_other_shell_operator_is_parsed(self):
        for line in ("piv now || piv doctor you/my-app --chek", "piv now; piv doctor you/my-app --chek",
                     "piv now | piv doctor you/my-app --chek"):
            with self.subTest(line=line):
                self.assertIn(["doctor", "you/my-app", "--chek"], self.parsed(f"```bash\n{line}\n```\n"))

    def test_a_dollar_prompt_is_dropped_before_the_command(self):
        self.assertIn(["doctor", "you/my-app", "--chek"], self.parsed("```bash\n$ piv doctor you/my-app --chek\n```\n"))

    def test_a_gh_piv_command_after_a_prompt_or_an_operator_is_parsed(self):
        self.assertIn(["doctor", "you/my-app", "--chek"], self.parsed("```bash\n$ cd x && gh piv doctor you/my-app --chek\n```\n"))

    def test_an_inline_gh_piv_span_with_arguments_is_parsed(self):
        self.assertIn(["now", "--chek", "x"], self.parsed("Run `gh piv now --chek x` to see it.\n"))

    def test_a_shell_operator_inside_quotes_does_not_split_a_command(self):
        self.assertIn(["do", "you/my-app", "a && b; c"], self.parsed('```bash\npiv do you/my-app "a && b; c"\n```\n'))

    def test_a_non_piv_command_after_an_operator_is_not_a_piv_command(self):
        self.assertEqual(self.parsed("```bash\ncd my-app && npm test\n```\n"), [])

    def test_a_gh_piv_command_after_sudo_and_its_flags_is_parsed(self):  # fix round 1, I-8: EXAMPLES' runner install
        self.assertIn(["runner", "add", "--org", "your-org", "--jobs", "2", "--yes"],
                      self.parsed("```bash\nsudo --preserve-env=GH_TOKEN,HOME gh piv runner add --org your-org --jobs 2 --yes\n```\n"))

    def test_env_and_time_before_gh_piv_are_skipped_with_their_settings(self):  # fix round 1, I-8
        self.assertIn(["now", "--chek", "x"], self.parsed("```bash\nenv GH_TOKEN=abc gh piv now --chek x\n```\n"))
        self.assertIn(["doctor", "you/my-app", "--chek"], self.parsed("```bash\ntime -p gh piv doctor you/my-app --chek\n```\n"))

    def test_a_gh_piv_span_that_names_only_a_subcommand_is_a_name_not_a_command(self):
        self.assertEqual(self.parsed("Run `gh piv now` first.\n"), [])


class DocsScriptTest(unittest.TestCase):
    def test_a_failing_step_stops_the_run_and_names_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test").mkdir()
            (root / "test" / "docs.sh").write_text(DOCS_SH.read_text(encoding="utf-8"), encoding="utf-8")
            (root / "spikes").mkdir()
            (root / "spikes" / "headless_probe.sh").write_text("echo probe broke\nexit 3\n", encoding="utf-8")
            done = subprocess.run(["bash", str(root / "test" / "docs.sh")], capture_output=True, text=True, timeout=120,
                                  check=False)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('docs: FAILED at the step "headless probe"', done.stderr)
        self.assertIn("probe broke", done.stderr, "the failing step's own output is not shown")
        self.assertNotIn("docs ok", done.stdout)

    def test_every_command_in_docs_sh_runs_through_a_named_step(self):
        # A bare python3, bash or grep line would fail without its step's name, so each one must sit in step "NAME" ....
        for number, line in enumerate(DOCS_SH.read_text(encoding="utf-8").splitlines(), 1):
            if re.match(r"^\s*(python3|bash|grep)\b", line):
                self.fail(f"test/docs.sh line {number} runs a command outside step: {line.strip()}")

    def test_the_doccheck_step_runs_the_shared_scan_of_the_markdown_files(self):
        # The gate's own step. doccheck reads its file list from engine/doccheck.py's helper (the tracked files of a git
        # checkout, else the walk), so a checkout with untracked scratch files still passes: mutant: the step is dropped.
        steps = re.findall(r'^step "([^"]+)" (.*)$', DOCS_SH.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertEqual([command for _name, command in steps if "doccheck.py" in command],
                         ["python3 -I engine/doccheck.py ."], "test/docs.sh no longer runs doccheck on the tree")


class OperatorDocsTest(unittest.TestCase):
    def test_agents_md_lists_the_docs_gate_and_says_what_its_probe_needs(self):
        text = flat(AGENTS.read_text(encoding="utf-8"))
        self.assertIn("`bash test/docs.sh`", text)
        self.assertNotIn("joins the gate once docs exist", text)
        self.assertIn("`not installed`", text, "AGENTS.md does not say the headless probe passes without claude")
        self.assertNotIn("needs `claude`", text)

    def test_no_workflow_reads_the_retired_start_variable_and_init_no_longer_writes_it(self):  # mutant: PIVOTAL_START back in VARIABLES
        self.assertNotIn("PIVOTAL_START", init.VARIABLES)
        for path in [*sorted((ROOT / ".github" / "workflows").glob("*.yml")), ROOT / "templates" / "caller.yml"]:
            self.assertNotIn("PIVOTAL_START", path.read_text(encoding="utf-8"), path.name)

    def test_a_custom_line_label_never_triggers_and_only_the_three_built_in_lines_are_admitted(self):
        self.assertIsNone(trust.PIVOTAL_LABEL.fullmatch("pivotal:api-only"))
        self.assertEqual(set(init.LINES), {"build", "incident", "docs"})


DEPLOY_VARIABLE = "PIVOTAL_DEPLOY_WORKFLOWS"
RERENDER_COMMAND = "piv init you/my-app --check 'test -s README.md' --update"  # the one command the three docs give
DEPLOY_DOCS = (QUICKSTART, WALKTHROUGH, ROOT / "starter" / "README.md")


class DeployVariableDocsTest(unittest.TestCase):
    def test_each_doc_that_names_the_deploy_variable_gives_the_re_render_command_and_says_not_run_live(self):  # fix round 1, I2 and I3; mutant: the command or "not run live" dropped from the paragraph that names the variable is red
        for path in DEPLOY_DOCS:
            with self.subTest(file=path.name):
                # "Near" is the paragraph: each paragraph that names the variable must carry both strings itself.
                paragraphs = [flat(p) for p in path.read_text(encoding="utf-8").split("\n\n") if DEPLOY_VARIABLE in p]
                self.assertTrue(paragraphs, f"{path.name} does not name {DEPLOY_VARIABLE}")
                for text in paragraphs:
                    self.assertIn(RERENDER_COMMAND, text, f"{path.name}: the paragraph that names {DEPLOY_VARIABLE} lacks the re-render command")
                    self.assertIn("not run live", text, f"{path.name}: the paragraph that names {DEPLOY_VARIABLE} does not say not run live")


class QuickstartTest(unittest.TestCase):
    def test_the_quickstart_runs_its_piv_commands_in_order(self):
        names = [words[0] for words in piv_commands(QUICKSTART, prose=False) if words and words[0] != "--help"]
        self.assertEqual(names, ["init", "doctor", "do", "now", "land", "remove"])

    def test_the_quickstart_names_every_secret_its_steps_need(self):
        text = QUICKSTART.read_text(encoding="utf-8")
        known = set(init.SECRETS) | {serve.NGROK_TOKEN, serve.KAGGLE_USERNAME, serve.URL_SECRET}
        exported = re.findall(r"^export ([A-Z_]+)=", text, re.MULTILINE)
        self.assertTrue(exported, "the Quickstart exports no variables")
        self.assertLessEqual(set(exported), known, "the Quickstart exports a name piv does not read")
        for name in ("OPENROUTER_API_KEY",):
            self.assertIn(name, text)

    def test_the_quickstart_uses_a_preset_and_a_check_for_init(self):
        init_words = [w for w in piv_commands(QUICKSTART, prose=False) if w and w[0] == "init"]
        self.assertEqual(len(init_words), 1)
        self.assertIn("--check", init_words[0])
        self.assertNotIn("--preset", init_words[0])
        self.assertTrue((ROOT / "presets" / "one-key.json").is_file())

    def test_the_quickstart_carries_the_proven_table_and_says_its_times_are_not_measured(self):
        text = QUICKSTART.read_text(encoding="utf-8")
        self.assertEqual([row[0] for row in table_rows(text)], list(ROW_HEADINGS))
        self.assertIn("Not measured.", text)

    def test_the_fifteen_minute_acceptance_is_a_target_and_not_claimed_as_measured(self):
        # The acceptance "a fresh reader finishes the Quickstart in <= 15 minutes" is the operator's live measurement.
        text = flat(QUICKSTART.read_text(encoding="utf-8"))
        self.assertIn("finish this Quickstart in 15 minutes or less", text)
        self.assertIn("a target, not a measurement", text)
        self.assertIn("**Not measured.**", text)
        self.assertNotRegex(text, r"finished in \d+ minutes?|took \d+ minutes?")


BROWSER_FIRST_HEADING = "## The browser-first path (no terminal step)"
BROWSER_FIRST_PHASES = ("### (a)", "### (b)", "### (c)")
PIVOTAL_LABEL_NAME = re.compile(r"pivotal(?::[a-z]+)?")


class BrowserFirstPathTest(unittest.TestCase):
    """The Quickstart's browser-first path: three phases, no typed command in a block, and no terminal step in it at all."""

    def setUp(self):
        self.text = QUICKSTART.read_text(encoding="utf-8")
        self.path = section(self.text, BROWSER_FIRST_HEADING)

    def test_the_browser_first_path_has_its_three_phases_in_order(self):  # mutant: the (b) heading dropped, or (c) merged into (b)
        positions = [self.path.find(phase) for phase in BROWSER_FIRST_PHASES]
        self.assertTrue(all(position >= 0 for position in positions), positions)
        self.assertEqual(positions, sorted(positions))

    def test_the_browser_first_path_types_no_command_in_a_block(self):  # mutant: a bash block with a piv command added to the path
        self.assertEqual([line for line in self.path.splitlines() if FENCE.match(line)], [])

    def test_the_browser_first_path_has_no_terminal_step(self):  # mutant: the gh extension install or the pip install comes back into phase (a)
        flat_path = flat(self.path)
        self.assertNotIn("gh extension install", flat_path)
        self.assertNotIn("pip install", flat_path)
        phases = flat(self.path.split("### Where a terminal is still needed", 1)[0])  # the terminal cases are named after the phases
        self.assertNotIn("gh piv kaggle setup", phases, "the setup runs from the Actions tab now")

    def test_the_browser_first_path_runs_kaggle_setup_from_the_actions_tab_with_its_secrets(self):  # mutant: the workflow or a secret it reads is not named
        flat_path = flat(self.path)
        self.assertIn("Actions, then Kaggle setup, then Run workflow", flat_path)
        for name in ("KAGGLE_USERNAME", "KAGGLE_API_TOKEN", "NGROK_AUTHTOKEN", "PIVOTAL_KAGGLE_URL", "PIVOTAL_SETUP_TOKEN"):
            self.assertIn(f"`{name}`", self.path, name)
        self.assertIn("No fresh reader's run of this path is recorded", flat_path)

    def test_the_browser_first_path_names_the_one_terminal_case_a_second_repo_needs(self):  # mutant: the second repo's rotate command is dropped
        flat_path = flat(self.path)
        self.assertIn("`gh piv kaggle rotate you/app1 you/app2 --only`", flat_path)
        self.assertIn("Each repo you leave out keeps the old key, which the endpoint no longer accepts.", flat_path)
        self.assertIn("`gh piv kaggle setup --mine my-org my-org/app`", flat(self.text))

    def test_the_browser_first_path_lists_exactly_the_labels_piv_init_creates(self):  # mutant: pivotal:landed dropped from (b)
        names = {name for name in re.findall(r"`([^`\n]+)`", self.path) if PIVOTAL_LABEL_NAME.fullmatch(name)}
        self.assertEqual(names, {label for label, _colour, _text in init.LABELS})

    def test_the_browser_first_path_tags_phases_a_to_c_by_inspection_and_names_the_private_check(self):  # mutant: the tag or the Kaggle privacy check is dropped
        for phase in BROWSER_FIRST_PHASES:
            body = self.path.split(phase, 1)[1].split("\n### ", 1)[0]
            self.assertIn("by inspection, not yet run live", flat(body).lower(), phase)
        self.assertIn("Confirm in Kaggle that the dataset shows as private", flat(self.path))

    def test_the_quickstart_browser_section_counts_the_labels_right(self):  # mutant: "nine labels" restored
        self.assertIn("create the eight labels listed above", self.text)
        self.assertNotIn("nine labels", self.text)


TROUBLESHOOTING = ROOT / "docs" / "TROUBLESHOOTING.md"


def troubleshooting_headings(path: Path) -> set[str]:
    """The ### headings in TROUBLESHOOTING.md, each a reason word."""
    text = path.read_text(encoding="utf-8")
    return set(re.findall(r"^### (\w+)", text, re.MULTILINE))


class StuckQueueDocsTest(unittest.TestCase):
    """docs/TROUBLESHOOTING.md has the section 'A stuck queue', and the queued reason of engine/modelsup.py names the same commands."""

    def setUp(self):
        self.text = TROUBLESHOOTING.read_text(encoding="utf-8")
        head = "\n## A stuck queue\n"
        self.section = self.text.split(head, 1)[1].split("\n## ", 1)[0] if head in self.text else ""

    def test_the_section_exists_and_the_queued_reason_points_to_it(self):  # mutant: a renamed heading or a dropped pointer is red
        from engine import modelsup
        self.assertIn("\n## A stuck queue\n", self.text)
        self.assertIn("docs/TROUBLESHOOTING.md", modelsup.WHY["queued"])
        self.assertIn("A stuck queue", modelsup.WHY["queued"])

    def test_the_section_gives_each_command_the_queued_reason_names(self):  # mutant: a command missing from either side is red
        from engine import modelsup
        for command in ("kaggle kernels status <you>/pivotal-serve", "kaggle kernels delete <you>/pivotal-serve"):
            with self.subTest(command=command):
                self.assertIn(command, modelsup.WHY["queued"])
                self.assertIn(command, self.section)

    def test_the_section_says_the_delete_is_not_measured_and_that_the_job_deletes_nothing(self):  # mutant: a claim that delete clears a queue is red
        self.assertIn("Not measured", self.section)
        self.assertIn("The job never deletes a kernel", self.section)


class WalkthroughTest(unittest.TestCase):
    """docs/WALKTHROUGH.md: the browser path from the template, six ideas, the status and times it may show, and no claim the
    live record does not carry. Its commands are held to the parser by DocCommandsTest, since WALKTHROUGH is in DOCS."""

    def setUp(self):
        self.text = WALKTHROUGH.read_text(encoding="utf-8")

    def test_the_readme_and_the_quickstart_link_the_walkthrough(self):  # mutant: a dropped link in either file is red
        for path in (README, QUICKSTART):
            with self.subTest(file=path.name):
                self.assertIn("(docs/WALKTHROUGH.md)" if path == README else "(WALKTHROUGH.md)", path.read_text(encoding="utf-8"))

    def test_the_first_path_says_no_install_or_run_before_the_template_step(self):  # mutant: "install" or "run" above step 1 is red
        head = self.text.split("## 1. Start from the template", 1)[0]
        head = re.sub(r"run 4\d{10}", "", head)  # a run id in the status table names a run, not an instruction
        self.assertIsNone(re.search(r"\b(?:install|installs|installed|run|runs|running)\b", head, re.IGNORECASE), head)

    def test_the_first_step_is_the_template_and_no_command_block_comes_before_the_kaggle_phase(self):  # mutant: a fence in step 1 is red
        path = self.text.split("## 1. Start from the template", 1)[1].split("## 2. Kaggle", 1)[0]
        self.assertIn("0xctx/pivotal-starter", path)
        self.assertNotIn("```", path)

    def test_the_template_step_names_the_starter_and_does_not_wait_for_a_release(self):  # mutant: a waiting sentence comes back is red
        self.assertIn("0xctx/pivotal-starter", self.text)
        self.assertNotIn("this step waits for it", self.text)

    def test_the_idea_section_has_six_ideas_of_different_kinds(self):  # mutant: five or seven ideas is red
        ideas = self.text.split("## 5. Six ideas", 1)[1].split("## 6. File the issue", 1)[0]
        self.assertEqual(len(re.findall(r"^\d\. \*\*", ideas, re.MULTILINE)), 6)

    def test_the_browser_phases_are_tagged_by_inspection(self):  # mutant: a phase that drops its tag claims more than the record shows
        self.assertGreaterEqual(self.text.count("*By inspection, not yet run live.*"), 3)

    def test_the_times_are_unmeasured_and_each_number_shown_is_in_the_live_record(self):  # mutant: a guessed time is red
        self.assertIn("**UNMEASURED.**", self.text)
        record = section(ENGINES.read_text(encoding="utf-8"), "## Live record")
        for number in sorted(ALLOWED_TIMED[WALKTHROUGH]):
            with self.subTest(number=number):
                self.assertIn(number, record, f"the walkthrough shows {number}, which the Live record does not")

    def test_the_secrets_and_variables_of_both_phases_are_named(self):  # mutant: a dropped secret or variable is red
        for name in ("KAGGLE_USERNAME", "KAGGLE_API_TOKEN", "NGROK_AUTHTOKEN", "PIVOTAL_KAGGLE_URL", "PIVOTAL_SETUP_TOKEN",
                     "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "KAGGLE_KEY", "PIVOTAL_CHECK", "PIVOTAL_PRESET"):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.text)

    def test_the_eight_labels_are_named_exactly(self):  # mutant: a label dropped from phase (b) is red
        for label in ("pivotal", "pivotal:building", "pivotal:ready", "pivotal:landed", "pivotal:blocked", "pivotal:build",
                      "pivotal:incident", "pivotal:docs"):
            with self.subTest(label=label):
                self.assertIn(f"`{label}`", self.text)

    def test_no_hype_speed_cost_or_no_terminal_claim(self):  # mutant: "viral", "instant" or "no terminal" added is red
        claim = re.compile(r"viral|magic|unstoppable|amazing|blazing|effortless|seamless|lightning|instant|no terminal|"
                           r"in seconds|fastest|cheapest|guarantee", re.IGNORECASE)
        found = claim.search(self.text)
        self.assertIsNone(found, f"the walkthrough claims {found and found.group(0)!r}" if found else None)

    def test_the_status_names_the_one_proven_issue_and_no_other(self):  # mutant: a second proven row is red
        status = self.text.split("## Where this stands", 1)[1].split("## 1. Start from the template", 1)[0]
        self.assertEqual(status.count("**Proven live**"), 1)
        self.assertIn("issue #24", status)


class TroubleshootingTest(unittest.TestCase):
    """docs/TROUBLESHOOTING.md has one entry per reason word in report.WHY."""

    def test_every_why_key_has_a_heading(self):
        # Mutant: remove one entry from TROUBLESHOOTING.md -> red
        headings = troubleshooting_headings(TROUBLESHOOTING)
        missing = report_job.WHY.keys() - headings
        self.assertEqual(missing, set(), f"TROUBLESHOOTING.md lacks entries for: {sorted(missing)}")

    def test_no_heading_names_a_missing_why_key(self):
        # Mutant: add a fake word to TROUBLESHOOTING.md -> red
        headings = troubleshooting_headings(TROUBLESHOOTING)
        extra = headings - report_job.WHY.keys()
        self.assertEqual(extra, set(), f"TROUBLESHOOTING.md has headings not in report.WHY: {sorted(extra)}")

    def test_the_quickstart_links_troubleshooting(self):
        text = QUICKSTART.read_text(encoding="utf-8")
        self.assertIn("TROUBLESHOOTING.md", text)


PITCH = ('Label an issue. Free open models on Kaggle build it, a model from another vendor reviews it, your tests gate it, and '
         'you say "land". No server, no database, nothing to run on your computer.')


class ReadmeTest(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")

    def test_the_hero_line_is_there(self):  # mutant: the old "dark factory" tagline restored is red
        self.assertTrue(self.text.startswith("# Pivotal ⚡"))
        self.assertNotIn("dark factory", flat(self.text.split("\n## ", 1)[0]))
        self.assertIn(PITCH, flat(self.text.split("\n## ", 1)[0]))

    def test_the_readme_has_no_table_row(self):  # the README is the minimal shape: no proven table
        self.assertEqual([line for line in self.text.splitlines() if line.startswith("|")], [])

    def test_the_readme_is_at_most_sixty_lines(self):  # readme-v2: the first screen is at most sixty lines (was 75)
        self.assertLessEqual(len(self.text.splitlines()), 60, len(self.text.splitlines()))

    def test_the_gif_is_marked_as_not_recorded_in_the_faq(self):  # the README has no GIF slot now; the FAQ says the GIF is not recorded
        self.assertIn("The GIF is not recorded", flat(FAQ.read_text(encoding="utf-8")))

    def test_try_it_runs_the_four_first_screen_commands(self):  # readme-v2: the Try-it block runs cli.FIRST: init, do, land, now
        commands = [words[0] for words in screen_commands(section(self.text, "## Try it"))]
        self.assertEqual(sorted(commands), sorted(cli.FIRST), commands)

    def test_the_faq_names_all_four_levels(self):  # the ladder moved from the README to the FAQ's Safety section
        ladder = flat(FAQ.read_text(encoding="utf-8"))
        for level in ("`watch`", "`ask`", "`prepare`", "`land`"):
            self.assertIn(level, ladder)
        self.assertIn("`prepare` (the default)", ladder)

    def test_the_status_line_wording_is_the_one_piv_now_prints(self):  # the piv now answer in the FAQ
        faq = FAQ.read_text(encoding="utf-8")
        self.assertIn("agents working for you right now · ", faq)
        self.assertIn("ready for you · ", faq)
        self.assertIn("landed today (UTC)", faq)

    def test_safety_and_costs_sections_exist(self):  # both moved from the README to the FAQ
        faq = FAQ.read_text(encoding="utf-8")
        self.assertIn("## Safety", faq)
        self.assertIn("## Costs", faq)

    def test_the_idle_line_does_not_say_no_server_runs_and_names_the_kaggle_session(self):  # I1 and I12, fix round 1
        costs = flat(section(FAQ.read_text(encoding="utf-8"), "## Costs"))
        self.assertNotIn("No server runs", costs)
        self.assertIn("After a run, a Kaggle session can stay up", costs)

    def test_costs_state_no_measured_number(self):
        costs = section(FAQ.read_text(encoding="utf-8"), "## Costs")
        self.assertIn("Not measured.", costs)
        # No figure at all: Kaggle sets its weekly GPU limit and the docs name no number for it (Important 7).
        self.assertEqual(re.findall(r"\d[\d.,]*", costs), [], costs)

    def test_no_dollar_amount_appears_in_the_docs(self):
        for path in DOCS:
            self.assertIsNone(re.search(r"\$\d", path.read_text(encoding="utf-8")), path.name)

    def test_the_presets_it_names_ship(self):  # the README names no preset now; the Quickstart's "What you need" names them
        presets = section(QUICKSTART.read_text(encoding="utf-8"), "## What you need")
        for name in ("free-kaggle", "claude-sub", "one-key"):
            self.assertIn(f"`{name}`", presets)
            self.assertTrue((ROOT / "presets" / f"{name}.json").is_file(), name)

    def test_each_incident_and_event_trigger_says_it_is_built_and_not_run(self):  # the two triggers are in the FAQ's answer
        answer = faq_answer(FAQ.read_text(encoding="utf-8"), "What starts a run, besides a comment?").lower()
        self.assertEqual(answer.count("built, not run on real github"), 2, answer)

    def test_demo_fake_is_never_shown_as_working(self):
        for path in DOCS:
            for line in path.read_text(encoding="utf-8").splitlines():
                if "--fake" in line:
                    self.assertIn("not built", line, f"{path.name} names --fake without saying it is not built: {line!r}")


PLACEHOLDER = "Not measured."
# Each docs file's placeholders, pinned: a replaced one is a number somebody measured or guessed, and must say so.
PLACEHOLDER_PHRASES = {
    README: (),  # the README has no placeholder: its costs are in the FAQ
    QUICKSTART: ("**Not measured.**",),
    SECURITY: (),
    FAQ: (
        "How many minutes one run takes: **Not measured.**",
        "How many GPU-hours one run takes: **Not measured.**",
        "The cost per run: **Not measured.**",
        "The time from a start to a healthy endpoint is **Not measured.**",
    ),
    EXAMPLES: (),
    MODELS: (),  # the guide shows no placeholder phrase (ModelsGuideTest checks it)
    WALKTHROUGH: ("| A bigger idea than a typo | Not measured. Your first idea is the first test of one. |",),  # its times are UNMEASURED (WalkthroughTest checks each number it shows)
}
# A number with a time or cost unit, and at most one word between: "6 minutes", "about 6 minutes", "20 idle minutes", "3-10 min",
# "6-minute builds", "2h" (a single-letter h, m or s counts only as a whole word; fix round 2, S-2).
# A timed number: digits, or a number word with a space or hyphen before its unit (fix round 1, S-8: "ten minutes"; "a" and "an"
# are articles, so they are not numbers), or a currency symbol with an amount ("€2", "$5"). The unit is a whole word.
UNITS = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|GPU-hours?|dollars?|cents?|USD|[hms])\b"
NUMBER_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|ninety|hundred)"
TIMED = re.compile(r"\b\d[\d.,]*(?:\s*-\s*\d[\d.,]*)?\s*-?\s*(?:[A-Za-z-]+\s+)?" + UNITS
                   + r"|\b" + NUMBER_WORD + r"(?:\s*-\s*|\s+)(?:[A-Za-z-]+\s+)?" + UNITS
                   + r"|[€£$]\s?\d[\d.,]*", re.IGNORECASE)
# Every timed number the docs may show. Each is a fact the code or the plan sets, not a measurement: the session limits
# (kaggle/lifecycle.py IDLE_S and HARD_S, tied below), Kaggle's quota (the plan), and the 15-minute target.
ALLOWED_TIMED = {
    README: set(),  # the README shows no timed number
    QUICKSTART: {"15 minutes"},
    SECURITY: {"20 idle minutes", "11 hours"},
    FAQ: {"20 idle minutes", "11 hours", "15 minutes"},  # "15 minutes" is the Quickstart's own target
    EXAMPLES: {"15 minutes", "20 idle minutes", "11 hours"},
    MODELS: set(),
    WALKTHROUGH: {"6 minutes", "48 minutes"},  # both from the live record's Kaggle timings (WalkthroughTest checks it)
}


def timed_numbers(path: Path) -> list[str]:
    """Each timed number in the file, with its whitespace (a line break inside one) made one space."""
    return [" ".join(match.group(0).split()) for match in TIMED.finditer(path.read_text(encoding="utf-8"))]


def timed_in(text: str) -> list[str]:
    return [" ".join(match.group(0).split()) for match in TIMED.finditer(text)]


class LicenceTest(unittest.TestCase):
    """The repository's licence is the exact MIT text (owner decision E-D17). Mutant: LICENSE missing is red."""

    def test_the_license_is_the_exact_mit_text(self):
        self.assertTrue(LICENSE.is_file(), "LICENSE is missing")
        self.assertEqual(license_problems(LICENSE.read_text(encoding="utf-8")), [])

    def test_a_mit_license_whose_text_is_changed_is_refused(self):
        text = LICENSE.read_text(encoding="utf-8") if LICENSE.is_file() else "MIT License\n"
        mutants = {"no title": text.replace(LICENSE_TITLE, "Licence", 1),
                   "no copyright": text.replace(LICENSE_COPYRIGHT, "Copyright 2026", 1),
                   "clause dropped": text.replace("subject to the following conditions:", "", 1),
                   "warranty dropped": text[:text.index(MIT_WARRANTY[:60])] + "AS IS." if MIT_WARRANTY[:60] in text else text,
                   "warranty limited": text.replace("IN NO EVENT SHALL", "IN SOME EVENTS SHALL", 1)}
        for name, mutant in mutants.items():
            with self.subTest(mutant=name):
                self.assertNotEqual(mutant, text, "the mutant did not change the licence")
                self.assertTrue(license_problems(mutant), f"a mutant that removes the {name} is not red")


ISSUE_FIELDS = ("name", "description", "body")
SHORT_FIELDS = (("what-happened", "What happened?", "textarea"),
                ("run-link", "Run link", "input"),
                ("reason-word", "Reason word (not built)", "input"))


def issue_forms(directory: Path) -> dict[str, list[dict]]:
    """The YAML issue forms of directory: the templates that start with name and description, keyed by their file name.
    Markdown templates are not forms and are ignored."""
    forms = {}
    for path in sorted(list(directory.glob("*.yml")) + list(directory.glob("*.yaml"))):
        form = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(form, dict) or "body" not in form:
            continue
        forms[path.name] = form if isinstance(form, list) else [form]
    return forms


def add_label(form: dict, label: str = "pivotal") -> dict:
    """A mutant of a form that applies ``label``, either as a form-level labels list or as a field's id."""
    return {**form, "labels": [*form.get("labels", []), label]}


def drop_field(form: dict, field_id: str) -> dict:
    """A mutant of a form that drops the field with ``field_id``."""
    return {**form, "body": [field for field in form["body"] if field.get("id") != field_id]}


AGENTS = ROOT / "AGENTS.md"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"
GITHUB = ROOT / ".github"
ISSUE_TEMPLATES = GITHUB / "ISSUE_TEMPLATE"
LICENSE = ROOT / "LICENSE"
LICENSE_TITLE = "MIT License"
LICENSE_COPYRIGHT = "Copyright (c) 2026 0xctx"
MIT_PERMISSION = (
    "Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated "
    "documentation files (the \"Software\"), to deal in the Software without restriction, including without limitation the "
    "rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit "
    "persons to whom the Software is furnished to do so, subject to the following conditions:"
)
MIT_WARRANTY = (
    "THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE "
    "WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR "
    "COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR "
    "OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."
)
PIVOTAL_LABEL_TEXT = re.compile(r"\bpivotal(?:[:_-]\w*)*\b", re.IGNORECASE)
KEYWORDS_TEXT = re.compile(r"\b(?:labels?|keywords?)\s*:", re.IGNORECASE)
NOT_BUILT_TEXT = re.compile(
    r"\b(?:not built|not (?:yet )?(?:implemented|supported|available)|(?:is|are) not a (?:feature|option))\b", re.IGNORECASE)
CODE_OF_CONDUCT_TEXT = re.compile(r"\b(?:code of conduct|contributor covenant)\b", re.IGNORECASE)
FUNDING_TEXT = re.compile(r"\b(?:FUNDING|sponsor|donat|fundrais)\w*\b", re.IGNORECASE)

def license_problems(text: str) -> list[str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != LICENSE_TITLE:
        return ["the first line is not the MIT License title"]
    if lines[1].strip() != LICENSE_COPYRIGHT:
        return ["the second line is not: " + LICENSE_COPYRIGHT]
    body = " ".join("".join(lines[2:]).replace("\u201c", '"').replace("\u201d", '"').split())
    for part in (MIT_PERMISSION, MIT_WARRANTY):
        if part not in body:
            return ["the licence text does not contain the MIT notice: " + part[:60] + "..."]
    if 'THE SOFTWARE IS PROVIDED "AS IS"' not in body:
        return ["the warranty does not say: THE SOFTWARE IS PROVIDED \"AS IS\""]
    return []

class IssueTemplateTest(unittest.TestCase):
    """The repository's issue forms are the two short forms, and none applies a label: a bug report must not start a run.
    Mutants: a missing ISSUE_TEMPLATE is red; a form that applies pivotal is red."""

    forms = issue_forms(ISSUE_TEMPLATES) if ISSUE_TEMPLATES.is_dir() else {}

    def test_the_issue_template_directory_has_the_two_short_forms(self):
        self.assertTrue(ISSUE_TEMPLATES.is_dir(), ".github/ISSUE_TEMPLATE is missing")
        self.assertTrue((ISSUE_TEMPLATES / "bug.yml").is_file(), "bug.yml is missing")
        self.assertTrue((ISSUE_TEMPLATES / "feature.yml").is_file(), "feature.yml is missing")

    def test_no_issue_template_applies_a_pivotal_label(self):
        for name, forms in self.forms.items():
            for form in forms:
                with self.subTest(file=name):
                    self.assertEqual(issue_form_problems(form), [])

    def test_a_mutant_that_applies_pivotal_is_red(self):
        bug = self.forms["bug.yml"][0]
        for label in ("pivotal", "pivotal:build", "pivotal:docs"):
            with self.subTest(label=label):
                self.assertNotEqual(add_label(bug, label), bug)
                self.assertTrue(issue_form_problems(add_label(bug, label)))

    def test_the_two_short_forms_are_present(self):
        for name in ("bug.yml", "feature.yml"):
            forms = self.forms[name]
            self.assertEqual(len(forms), 1, name)
            fields = {field.get("id"): field for field in forms[0]["body"]}
            self.assertEqual(set(fields), {field_id for field_id, _label, _kind in SHORT_FIELDS}, name)

    def test_a_mutant_that_drops_a_form_is_red(self):
        bug = self.forms["bug.yml"][0]
        for field_id, _label, _kind in SHORT_FIELDS:
            with self.subTest(dropped=field_id):
                mutant = drop_field(bug, field_id)
                self.assertNotEqual(mutant, bug)
                self.assertTrue(issue_form_problems(mutant))

    def test_a_mutant_that_renames_the_form_or_adds_a_label_key_is_red(self):
        bug = self.forms["bug.yml"][0]
        for key in ("labels", "projects", "milestone"):
            mutant = {**bug, key: ["pivotal"] if key == "labels" else "1"}
            with self.subTest(key=key):
                self.assertNotEqual(mutant, bug)
                self.assertTrue(issue_form_problems(mutant))

    def test_the_forms_name_no_code_of_conduct_or_funding_file(self):
        for name in self.forms:
            text = (ISSUE_TEMPLATES / name).read_text(encoding="utf-8")
            self.assertIsNone(CODE_OF_CONDUCT_TEXT.search(text), name)
            self.assertIsNone(FUNDING_TEXT.search(text), name)


class QuickstartNotBuiltTest(unittest.TestCase):
    """The Quickstart's Not built row is a list of what is not built, and the licence is not on it (mutant: `LICENSE` back in the row)."""

    def not_built_row(self, quickstart: Path = QUICKSTART) -> str:
        return next(row[1] for row in table_rows(quickstart.read_text(encoding="utf-8")) if row[0] == NOT_BUILT_ROW)

    def test_the_not_built_row_does_not_name_a_license(self):
        self.assertFalse(re.search(r"licen[cs]e", self.not_built_row(), re.IGNORECASE))
        self.assertFalse(re.search(r"licen[cs]e", flat(QUICKSTART.read_text(encoding="utf-8")), re.IGNORECASE),
                         "the Quickstart still says there is no licence")

    def test_a_mutant_that_puts_the_licence_back_in_the_row_is_red(self):  # mutant: `and a LICENSE`
        mutant = self.not_built_row() + "; and a `LICENSE`."
        self.assertNotEqual(mutant, self.not_built_row())
        self.assertTrue(re.search(r"licen[cs]e", mutant, re.IGNORECASE))

    def test_the_doc_pins_are_the_one_the_ticket_changed(self):
        # The licence item was added to the row by an earlier ticket; this test is the one that pins it out again.
        self.assertNotIn("LICENSE", QUICKSTART.read_text(encoding="utf-8"))


class TimedPatternTest(unittest.TestCase):
    def test_a_hyphenated_number_and_unit_is_timed(self):  # fix round 2, S-2
        self.assertEqual(timed_in("the runs take 6-minute builds"), ["6-minute"])

    def test_a_single_letter_unit_is_timed_only_as_a_whole_word(self):
        self.assertEqual(timed_in("a build can take 2h"), ["2h"])
        self.assertEqual(timed_in("a build can take 3 m"), ["3 m"])
        self.assertEqual(timed_in("the 2 hosts and 3 mirrors"), [])

    def test_a_number_word_and_unit_is_timed(self):  # fix round 1, S-8
        self.assertEqual(timed_in("the build takes ten minutes, or one hour"), ["ten minutes", "one hour"])
        self.assertEqual(timed_in("a second run, as ones and Actions minutes"), [], "articles and words that end in s are not timed")

    def test_a_currency_symbol_and_amount_is_timed(self):  # fix round 1, S-8
        self.assertEqual(timed_in("about €2 or $5 a run"), ["€2", "$5"])

    def test_the_allowed_numbers_still_match(self):
        self.assertEqual(timed_in("20 idle minutes, 11 hours and 15 minutes"), ["20 idle minutes", "11 hours", "15 minutes"])


class MeasuredTest(unittest.TestCase):
    def test_each_docs_file_has_exactly_its_placeholders(self):
        for path, phrases in PLACEHOLDER_PHRASES.items():
            text = path.read_text(encoding="utf-8")
            flat = " ".join(text.split())  # a phrase may wrap across a line
            with self.subTest(file=path.name):
                self.assertEqual(text.count(PLACEHOLDER), len(phrases), f"{path.name} has {text.count(PLACEHOLDER)} placeholders")
                for phrase in phrases:
                    self.assertIn(phrase, flat)

    def test_no_timed_number_is_shown_except_the_allowed_facts(self):
        for path in DOCS:
            with self.subTest(file=path.name):
                shown = set(timed_numbers(path))
                self.assertEqual(sorted(shown - ALLOWED_TIMED[path]), [], f"{path.name} shows a measured-looking number")
                self.assertLessEqual(ALLOWED_TIMED[path], shown, "an allowed number is no longer in the file: remove it from the list")

    def test_the_allowed_session_limits_are_the_lifecycle_constants(self):
        spec = importlib.util.spec_from_file_location("lifecycle", ROOT / "kaggle" / "lifecycle.py")
        lifecycle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lifecycle)
        self.assertEqual(lifecycle.IDLE_S, 20 * 60, "README says 20 idle minutes")
        self.assertEqual(lifecycle.HARD_S, 11 * 3600, "README says 11 hours")


def field_problems(field: dict) -> list[str]:
    """Why one issue form field is not a plain field, or [] when it is: a label, type, id, a heading and a body."""
    problems = []
    if field.get("type") not in ("input", "textarea", "dropdown", "checkboxes"):
        problems.append("not one of input, textarea, dropdown, checkboxes")
    attributes = field.get("attributes")
    if not isinstance(attributes, dict) or not isinstance(attributes.get("label"), str) or not attributes["label"].strip():
        problems.append("no label")
    return problems


def issue_form_problems(form: dict) -> list[str]:
    """Why one issue form does not say only what happened or why, or [] when it does: name, description, body, the
    three short forms, and no applied label, project or milestone (a bug report must not start a run)."""
    problems = []
    if not isinstance(form.get("name"), str) or not form["name"].strip():
        problems.append("no name")
    if not isinstance(form.get("description"), str) or not form["description"].strip():
        problems.append("no description")
    fields = form.get("body")
    if not isinstance(fields, list) or not fields:
        return problems + ["no body"]
    field_ids = {field.get("id") for field in fields if isinstance(field, dict)}
    required_ids = {field_id for field_id, _label, _kind in SHORT_FIELDS}
    if field_ids != required_ids:
        problems.append(f"field ids are {sorted(field_ids)}, expected {sorted(required_ids)}")
    for number, field in enumerate(fields, 1):
        if not isinstance(field, dict):
            problems.append(f"field {number} is not a mapping")
            continue
        problems.extend(f"field {number}: {problem}" for problem in field_problems(field))
        text = "\n".join(str(value) for value in field.values() if not isinstance(value, (dict, list)))
        for value in field.get("attributes", {}).values() if isinstance(field.get("attributes"), dict) else []:
            if isinstance(value, str):
                text += "\n" + value
        if PIVOTAL_LABEL_TEXT.search(text):
            problems.append(f"field {number} names a pivotal label or keyword: a bug report must not start a run")
    for key in ("labels", "projects", "milestone"):
        if key in form:
            problems.append(f"sets {key}, which must be empty for a bug report")
    text = json.dumps(form)
    if KEYWORDS_TEXT.search(text):
        problems.append("a field sets labels or keywords, which must be empty")
    # NOT_BUILT_TEXT matches 'not built' in field labels like 'Reason word (not built)'; only flag if the form
    # itself describes a feature as not built (e.g., in the form's description).
    if NOT_BUILT_TEXT.search(form.get("description", "")):
        problems.append("the form asks for something not built")
    if CODE_OF_CONDUCT_TEXT.search(text):
        problems.append("the form names a code of conduct, which this repository does not have")
    if FUNDING_TEXT.search(text):
        problems.append("the form names funding, which this repository does not have")
    return problems


ISSUE_FIELDS = ("name", "description", "body")
SHORT_FIELDS = (("what-happened", "What happened?", "textarea"),
                ("run-link", "Run link", "input"),
                ("reason-word", "Reason word (not built)", "input"))


class AgentsMapTest(unittest.TestCase):
    """AGENTS.md's map names what the tree holds: every docs page it lists is a file, every engine module it names exists,
    and no module is called a placeholder (all of them are implemented)."""

    def bullet(self, start: str) -> str:
        """One bullet of the map: its first line and the indented lines that continue it."""
        lines = AGENTS.read_text(encoding="utf-8").splitlines()
        first = next(i for i, line in enumerate(lines) if line.startswith(start))
        last = first
        while last + 1 < len(lines) and lines[last + 1].startswith((" ", "\t")):
            last += 1
        return " ".join(lines[first:last + 1])

    def test_the_docs_line_names_only_pages_that_exist(self):  # mutant: a page that is not in docs/ back in the list is red
        for name in re.findall(r"`([A-Za-z]+)`", self.bullet("- `docs/`:")):
            with self.subTest(page=name):
                self.assertTrue((ROOT / "docs" / f"{name}.md").is_file(), f"AGENTS.md lists docs/{name}.md, which is not there")

    def test_the_engine_line_names_only_modules_that_exist(self):  # mutant: a module the map names but the tree does not is red
        for name in re.findall(r"`([a-z]+\.py)`", self.bullet("- `engine/`:")):
            with self.subTest(module=name):
                self.assertTrue((ROOT / "engine" / name).is_file(), f"AGENTS.md names engine/{name}, which is not there")

    def test_no_module_is_called_a_placeholder(self):  # mutant: "The other modules are placeholders" restored is red
        self.assertNotIn("are placeholders", flat(self.bullet("- `engine/`:")))


def flat(text: str) -> str:
    """The text with every run of whitespace made one space, so a phrase may wrap across lines."""
    return " ".join(text.split())


def faq_answer(text: str, question: str) -> str:
    """The answer under one bold question of the FAQ: from its line to the next question or `## ` heading."""
    start = text.index(f"**{question}**") + len(f"**{question}**")
    ends = [i for i in (text.find("\n**", start), text.find("\n## ", start)) if i != -1]
    return flat(text[start: min(ends) if ends else len(text)])


def caller_secrets(job: str) -> set[str]:
    """The names a job of templates/caller.yml passes as secrets (the piv init writes this file)."""
    text = (ROOT / "templates" / "caller.yml").read_text(encoding="utf-8")
    block = re.search(rf"^  {re.escape(job)}:\n(.*?)(?=^  \w)", text, re.MULTILINE | re.DOTALL)
    assert block, f"templates/caller.yml has no {job} job"
    return set(re.findall(r"^      ([A-Z_]+): \$\{\{ secrets\.", block.group(1), re.MULTILINE))


def table_block(text: str) -> list[str]:
    """The first Markdown table in the text, as its lines (a header, a separator, then its rows)."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("|")), None)
    assert start is not None, "the text has no table"
    end = start
    while end + 1 < len(lines) and lines[end + 1].lstrip().startswith("|"):
        end += 1
    return lines[start:end + 1]


def table_rows(text: str) -> list[list[str]]:
    """The cells of each data row (the header and the separator are dropped) of the first table in the text."""
    return [[cell.strip().strip("*").strip() for cell in line.strip().strip("|").split("|")] for line in table_block(text)[2:]]


def run_ids(text: str) -> list[str]:
    """Every run id (nine or more digits) in the text."""
    return re.findall(r"\b\d{9,}\b", text)


class PresetDataUseTest(unittest.TestCase):
    """docs/engines.md's preset table names each entry's provider data use (E-D9): every preset row has a non-empty
    Data use cell, so a reader sees what a free reviewer may do with private code."""

    def data_use_cells(self) -> tuple[int, list[list[str]]]:
        block = table_block(ENGINES.read_text(encoding="utf-8"))
        header = [cell.strip() for cell in block[0].strip().strip("|").split("|")]
        self.assertIn("Data use", header, f"the preset table has no Data use column: {header}")
        return header.index("Data use"), [line.strip().strip("|").split("|") for line in block[2:]]

    def test_every_preset_row_has_a_data_use_cell(self):  # mutant: an empty data-use cell -> red
        column, rows = self.data_use_cells()
        self.assertTrue(rows, "the preset table has no rows")
        for cells in rows:
            cells = [cell.strip() for cell in cells]
            with self.subTest(preset=cells[0]):
                self.assertLess(column, len(cells), f"a row has no Data use cell: {cells}")
                self.assertTrue(cells[column].strip("* "), f"a row has an empty Data use cell: {cells}")


class FreeApiRowTest(unittest.TestCase):
    """docs/engines.md's preset table holds the free-api rows the owner's live runs decide. Both runs were RED: run 46023438268
    (2026-11-27) at its review, and run 46030394525 (2026-11-27) at its build job, whose reason is unknown. So no free-api row is
    MEASURED. A MEASURED cell names a run id that the Live record shows, and both red runs are listed under NOT PROVEN LIVE."""

    L0_RUN = "46023438268"
    BUILD_RUN = "46030394525"
    L0_DATE = "2026-11-27"
    MEASURED = re.compile(r"(?<!UN)MEASURED")  # the word MEASURED, but not UNMEASURED

    def rows(self) -> tuple[int, list[list[str]]]:
        block = table_block(ENGINES.read_text(encoding="utf-8"))
        header = [cell.strip() for cell in block[0].strip().strip("|").split("|")]
        self.assertIn("What is measured", header, f"the preset table has no What is measured column: {header}")
        return header.index("What is measured"), [[c.strip() for c in line.strip().strip("|").split("|")] for line in block[2:]]

    def free_api_rows(self) -> tuple[int, list[list[str]]]:
        measured, rows = self.rows()
        return measured, [cells for cells in rows if cells[0].strip("`* ") == "free-api"]

    def test_the_free_api_rows_are_in_the_preset_table_one_per_entry(self):  # mutant: the free-api rows dropped -> red
        _, rows = self.free_api_rows()
        self.assertEqual(sorted(cells[1].split()[0] for cells in rows), ["build", "review"], rows)

    def test_every_free_api_row_is_unmeasured_and_cites_the_red_run(self):  # mutant: "MEASURED (run 46023438268)" -> red
        measured, rows = self.free_api_rows()
        for cells in rows:
            cell = cells[measured]
            with self.subTest(row=cells[1]):
                self.assertIn("UNMEASURED", cell)
                self.assertIsNone(self.MEASURED.search(cell), f"a free-api row claims MEASURED: {cell}")
                self.assertIn(self.L0_RUN, cell)
                self.assertIn(self.L0_DATE, cell)
                self.assertIn("red", cell.lower())

    def test_a_measured_cell_names_a_run_id_the_live_record_shows(self):  # mutant: "**MEASURED** ..." with no run id -> red
        measured, rows = self.rows()
        recorded = live_record_run_ids()
        for cells in rows:
            cell = cells[measured]
            if self.MEASURED.search(cell):
                with self.subTest(row=cells[0]):
                    ids = run_ids(cell)
                    self.assertTrue(ids, f"a MEASURED row names no run: {cell}")
                    for run_id in ids:
                        self.assertIn(run_id, recorded, f"a MEASURED row names {run_id}, which the Live record does not")

    def test_the_red_free_api_run_is_listed_as_not_proven_and_not_as_proven(self):  # mutant: the run moved to PROVEN LIVE -> red
        proven, not_proven = live_record_lists()
        self.assertIn(self.L0_RUN, not_proven)
        self.assertNotIn(self.L0_RUN, proven)

    def test_the_build_row_cites_the_second_red_run(self):  # mutant: the build row drops run 46030394525 -> red
        measured, rows = self.free_api_rows()
        build = [cells for cells in rows if cells[1].split()[0] == "build"]
        self.assertEqual(len(build), 1, rows)
        self.assertIn(self.BUILD_RUN, build[0][measured])

    def test_the_second_red_run_is_listed_as_not_proven_and_not_as_proven(self):  # mutant: run 46030394525 moved to PROVEN LIVE -> red
        proven, not_proven = live_record_lists()
        self.assertIn(self.BUILD_RUN, not_proven)
        self.assertNotIn(self.BUILD_RUN, proven)


def line_starting(text: str, start: str) -> str:
    """The one line whose stripped text starts with ``start``; the test fails on zero or two."""
    lines = [line for line in text.splitlines() if line.lstrip().startswith(start)]
    assert len(lines) == 1, f"{len(lines)} lines start with {start!r}"
    return lines[0]


class RecommendedDocsTest(unittest.TestCase):
    """The docs the recommended preset adds (fix round 1): how a repo picks it in the browser (Important 2), what a missing key
    does (S8), the Gemini build marked UNMEASURED (Important 1), and the CHANGELOG and engines rows the Live record backs (S5, S6)."""

    def quickstart_bullet(self) -> str:
        return line_starting(QUICKSTART.read_text(encoding="utf-8"), "- `recommended`:")

    def test_the_quickstart_bullet_says_how_to_choose_the_preset_in_the_browser(self):  # Important 2: the sentence dropped -> red
        bullet = self.quickstart_bullet()
        self.assertIn("For `recommended`, set the repo variable `PIVOTAL_PRESET` to `recommended` and add the secrets above in Settings.",
                      bullet)
        self.assertNotIn("piv ", bullet, "the browser path names no piv command")

    def test_the_quickstart_bullet_says_a_missing_kaggle_key_ends_the_build_red(self):  # S8: the sentence dropped -> red
        self.assertIn("A missing `PIVOTAL_KAGGLE_KEY` ends the build red and never reaches Gemini.", self.quickstart_bullet())

    def test_the_quickstart_bullet_marks_the_gemini_build_unmeasured(self):  # Important 1: the Gemini build unmarked -> red
        bullet = self.quickstart_bullet()
        self.assertIn("UNMEASURED", bullet)
        self.assertNotIn("429", bullet)

    def test_the_changelog_says_the_gemini_build_run_opened_a_draft_and_was_red_at_review(self):  # S5: "was red" alone -> red
        bullet = line_starting((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), "- `recommended` ships")
        self.assertIn("run 46023438268 built with it and opened draft PR 29, but was red at its review", bullet)
        self.assertNotIn("its build run 46023438268 was red", bullet)

    def test_the_gemini_build_row_claims_no_free_api_build_entry_and_no_run_it_does_not_show(self):
        # S6, fix round 1: the record names run 46030394525's reviewers, not its build entry, so the Gemini build row must not
        # say the free-api build entry ran in it (mutant: "(the free-api build entry's second live run)" restored -> red).
        rows = [line for line in table_block(ENGINES.read_text(encoding="utf-8"))
                if line.startswith("| `recommended` | build `pi:google/gemini-3.6-flash`")]
        self.assertEqual(len(rows), 1, rows)
        self.assertNotIn("free-api", rows[0])
        self.assertNotIn("46030394525", rows[0])


class ProvenTableTest(unittest.TestCase):
    """The Quickstart carries the three-row proven table; every other doc links to docs/engines.md's Live record, and the run ids
    in the Quickstart's first row are each in that record."""

    def test_the_table_is_under_twelve_lines(self):  # mutant: a twelve-line table is red
        for path in TABLE_FILES:
            with self.subTest(file=path.name):
                self.assertLess(len(table_block(path.read_text(encoding="utf-8"))), 12)

    def test_both_files_carry_the_three_row_headings(self):  # mutant: a dropped or renamed row heading is red
        for path in TABLE_FILES:
            with self.subTest(file=path.name):
                self.assertEqual([row[0] for row in table_rows(path.read_text(encoding="utf-8"))], list(ROW_HEADINGS))

    def test_the_quickstarts_first_row_run_ids_are_in_the_engines_live_record(self):  # mutant: an invented run id in the first row is red
        first = table_rows(QUICKSTART.read_text(encoding="utf-8"))[0]
        ids = run_ids(" ".join(first))
        self.assertTrue(ids, first)
        recorded = set(run_ids(section(ENGINES.read_text(encoding="utf-8"), "## Live record")))
        for run_id in ids:
            self.assertIn(run_id, recorded, f"the Quickstart's first row names {run_id}, which the Live record does not")

    def test_every_guide_names_only_runs_the_live_record_shows(self):  # mutant: an invented run id in a guide is red
        # The README's screen has its own test; the guides are held here, so a run id added to any of them must be one the
        # Live record shows (the record's own runs are not held to themselves).
        recorded = live_record_run_ids()
        for path in DOCS:
            for run_id in run_ids(path.read_text(encoding="utf-8")):
                with self.subTest(file=path.name, run=run_id):
                    self.assertIn(run_id, recorded, f"{path.name} names run {run_id}, which the Live record does not")

    def test_the_not_run_live_row_names_only_what_the_live_record_calls_not_proven(self):  # mutant: `review` back in the row is red
        proven, not_proven = live_record_lists()
        row = " ".join(table_rows(QUICKSTART.read_text(encoding="utf-8"))[1][1:])
        parts = [part.strip() for part in row.split(";")]
        self.assertEqual(len(parts), len(NOT_RUN_LIVE_ITEMS), f"the row's items are not the declared ones: {row}")
        for part in parts:
            named = [name for name, _words in NOT_RUN_LIVE_ITEMS if name in part]
            self.assertEqual(len(named), 1, f"the row's item {part!r} is not one declared item")
        for name, words in NOT_RUN_LIVE_ITEMS:
            self.assertIn(name, row, f"the row no longer calls {name} not run live")
            self.assertIn(words, not_proven.lower(), f"the Live record does not call {name} not proven")
        for name in PROVEN_LIVE_NAMES:
            self.assertIn(name, proven, f"the Live record does not call {name} proven")
            self.assertNotIn(name, row, f"the row calls {name} not run live, and the Live record calls it proven")

    def test_the_engines_live_record_has_the_two_lists(self):  # mutant: a dropped list heading, or the lists out of order, is red
        record = section(ENGINES.read_text(encoding="utf-8"), "## Live record")
        self.assertIn("**PROVEN LIVE**", record)
        self.assertIn("**NOT PROVEN LIVE**", record)
        self.assertLess(record.index("**PROVEN LIVE**"), record.index("**NOT PROVEN LIVE**"))
        proven = record.split("**PROVEN LIVE**", 1)[1].split("**NOT PROVEN LIVE**", 1)[0]
        self.assertGreaterEqual(len([line for line in proven.splitlines() if line.startswith("- ")]), 5)

    def test_every_other_file_links_to_the_proven_table(self):  # mutant: the old block restored in place of the link is red
        for path in LINK_FILES:
            with self.subTest(file=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn(TABLE_LINK, flat(text))
                self.assertNotIn("**What has run live**", text)

    def test_no_file_still_carries_the_old_live_block(self):  # mutant: the old block restored in any guide is red
        for path in doccheck.markdown_files(ROOT):
            if path.name == "CHANGELOG.md":  # its bullets are history, and the new bullet is checked above
                continue
            with self.subTest(file=str(path)):
                self.assertNotIn("**What has run live**", path.read_text(encoding="utf-8"))

    def test_no_file_says_nothing_has_run_on_real_github_outside_the_changelog(self):  # mutant: one old banner restored is red
        # The old banners, in any of their wordings: "Nothing has run", "Nothing here has run", "Nothing in this guide has run".
        old = re.compile(r"Nothing (?:here |in this guide )?has run on real GitHub")
        for path in doccheck.markdown_files(ROOT):
            if path.name == "CHANGELOG.md":  # its bullets are history, and the new bullet is checked above
                continue
            with self.subTest(file=str(path)):
                self.assertIsNone(old.search(path.read_text(encoding="utf-8")))


class MarksDocsTest(unittest.TestCase):
    """docs/engines.md states what the Live record shows for the review entries, the status block, and the marks: the
    "unmeasured entry" line init and doctor print."""

    def status_line(self) -> str:
        lines = ENGINES.read_text(encoding="utf-8").splitlines()
        return next(line for line in lines if line.startswith("> **Status"))

    def test_the_free_kaggle_review_row_marks_the_gemini_preview_measured_and_its_openrouter_twin_unmeasured(self):  # mutant: UNMEASURED for both -> red
        block = table_block(ENGINES.read_text(encoding="utf-8"))
        header = [cell.strip() for cell in block[0].strip().strip("|").split("|")]
        measured = header.index("What is measured")
        rows = [[c.strip() for c in line.strip().strip("|").split("|")] for line in block[2:]]
        row = next(cells for cells in rows if cells[0].strip("`* ") == "free-kaggle" and "omp:google/gemini-3-flash-preview" in cells[1])
        cell = row[measured]
        self.assertIn("43646262167", cell, cell)
        self.assertRegex(cell, r"UNMEASURED.*openrouter/google/gemini-3-flash-preview", cell)
        self.assertIn("43646262167", live_record_run_ids())

    def test_the_status_line_names_the_pi_and_omp_runs_and_leaves_claude_unmeasured(self):  # mutant: the status says every headless call is UNMEASURED -> red
        status = self.status_line()
        self.assertIn("43279525237", status)
        self.assertIn("43562562687", status)
        self.assertNotIn("every CLI", status)
        self.assertNotIn("every headless call", status)
        self.assertRegex(status, r"UNMEASURED for `claude`", status)

    def test_every_run_id_in_the_status_line_is_in_the_live_record(self):  # mutant: a status run the record does not show -> red
        recorded = live_record_run_ids()
        for run_id in run_ids(self.status_line()):
            with self.subTest(run=run_id):
                self.assertIn(run_id, recorded)

    def test_the_engines_doc_names_the_unmeasured_entry_line_that_init_and_doctor_print(self):  # mutant: the marks are undocumented -> red
        self.assertIn("`unmeasured entry:`", ENGINES.read_text(encoding="utf-8"))


def live_record_lists() -> tuple[str, str]:
    """docs/engines.md's Live record split at its two list headings: (the PROVEN LIVE text, the NOT PROVEN LIVE text)."""
    record = section(ENGINES.read_text(encoding="utf-8"), "## Live record")
    proven = record.split("**PROVEN LIVE**", 1)[1].split("**NOT PROVEN LIVE**", 1)[0]
    return proven, record.split("**NOT PROVEN LIVE**", 1)[1]


def live_record_run_ids() -> set[str]:
    """Every run id in docs/engines.md's Live record: a run the record shows, not one it only mentions."""
    return set(run_ids(section(ENGINES.read_text(encoding="utf-8"), "## Live record")))


def screen_commands(text: str) -> list[list[str]]:
    """Every `piv` command of the bash blocks in one string, with the `piv` word dropped (piv_commands' own shape)."""
    return [words[1:] for words in (shlex.split(line, comments=True) for line in fenced_bash_lines(text))
            if words[:1] == ["piv"]]


def fenced_bash_lines(text: str) -> list[str]:
    """The lines of every ```bash block in one string (fenced_bash reads a file)."""
    lines, inside, kind = [], False, ""
    for line in text.splitlines():
        fence = FENCE.match(line)
        if fence and not inside:
            inside, kind = True, fence.group(1)
        elif fence and inside:
            inside = False
        elif inside and kind == "bash":
            lines.append(line)
    return lines


class FirstScreenTest(unittest.TestCase):
    """README.md is the first screen (the minimal shape): the pitch, the install line, the three commands in the Try-it block,
    the free and the paid path, and a link to the live record, which names only the runs it records."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.screen = self.text  # the whole README is the first screen now

    def test_the_screen_starts_with_the_pitch_sentence(self):  # mutant: the "dark factory" tagline restored is red
        text = flat(self.screen)
        self.assertIn(PITCH, text)
        self.assertNotIn("dark factory", text)

    def test_the_install_line_is_the_published_extension(self):  # mutant: the install line removed from the screen is red
        self.assertIn("gh extension install 0xctx/gh-piv", self.screen)

    def test_the_three_commands_are_in_the_screen(self):  # mutant: one of init, do or land dropped from the screen is red
        fenced = screen_commands(self.screen)
        self.assertIn(["init", "you/my-app", "--check", "npm test"], fenced)
        self.assertIn(["do", "you/my-app", "add CSV export"], fenced)
        self.assertIn(["land", "you/my-app"], fenced)
        for words in fenced:
            if words[:1] == ["extension"]:
                self.assertEqual(words, ["extension", "install", "0xctx/gh-piv"], words)

    def test_the_free_path_is_named_and_the_paid_path_is_optional(self):  # mutant: the free path or "optional and paid" dropped is red
        text = flat(self.screen)
        self.assertIn("The free path uses a Kaggle GPU for building and free reviewer keys (Groq, Gemini)", text)
        self.assertIn("Open models come first; Claude is optional and paid.", text)

    def test_the_screen_links_the_live_record(self):  # mutant: the live-record link replaced by a bare word is red
        self.assertIn("(docs/engines.md#live-record)", self.screen)

    def test_the_screen_claims_no_run_the_live_record_does_not_show(self):  # mutant: "the review ran live" added to the screen is red
        recorded = live_record_run_ids()
        for run_id in run_ids(self.screen):
            self.assertIn(run_id, recorded, f"the screen names run {run_id}, which the Live record does not")
        text = flat(self.screen).lower()
        for claim in ("the review ran live", "the review ran on real github", "landed on real github",
                      "published on real github", "assembled on real github"):
            self.assertNotIn(claim, text)


def sentences(text: str) -> list[str]:
    """The sentences of the text, flattened: each ends at a full stop, question mark or exclamation mark and a space."""
    return [sentence for sentence in re.split(r"(?<=[.!?])\s+", flat(text)) if sentence]


class ReadmeFirstScreenTest(unittest.TestCase):
    """readme-v2: the README is the first screen for a reader with no terminal. The template comes before the four commands;
    the pitch names free open models on Kaggle and no reviewer's brand; the catch is three bullets and claims nothing about
    Kaggle's terms (none is READ in docs/engines.md); the status claims only what the Live record proves; the badge is the one
    users paste; and every guide it links is a file."""

    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.proven, self.not_proven = live_record_lists()

    def test_the_template_comes_before_the_four_commands(self):  # mutant: the template section moved below Try it is red
        self.assertLess(self.text.index("## Use this template"), self.text.index("## Try it"))
        self.assertIn("(https://github.com/0xctx/pivotal-starter)", self.text)

    def test_the_template_section_says_the_terminal_command_is_for_a_second_repo(self):  # mutant: "no terminal" or the step dropped is red
        template = flat(section(self.text, "## Use this template"))
        self.assertIn("except two cases that need one terminal command: a second repo for the same Kaggle account, and a repo an organisation owns", template)
        self.assertIn("The browser path has not run end to end live; its steps are by inspection.", template)
        self.assertIsNone(re.search(r"no terminal|without a terminal|no command line", self.text, re.IGNORECASE))

    def test_the_pitch_names_free_open_models_on_kaggle_and_no_reviewer_brand(self):  # mutant: Groq or Gemini in the pitch is red
        pitch = flat(self.text.split("\n## ", 1)[0])
        self.assertIn("Free open models on Kaggle build it", pitch)
        for brand in ("Groq", "Gemini", "OpenRouter", "Claude", "free-api"):
            self.assertNotIn(brand, pitch)

    def test_the_free_api_preset_is_not_named_on_the_first_screen(self):  # mutant: free-api named in the README is red
        self.assertNotIn("free-api", self.text)

    def test_the_catch_has_its_three_bullets_and_no_claim_about_kaggle_terms(self):  # mutant: a fourth bullet, or "non-commercial", is red
        catch = section(self.text, "## Free, and the catch")
        labels = re.findall(r"^- \*\*(.+?)\*\*", catch, re.MULTILINE)
        self.assertEqual(labels, ["Your Kaggle keys stay on your repos.", "Free tiers rate-limit.", "Free reviewers may see your code."])
        for word in ("commercial", "terms", "personal use", "licence", "license"):
            self.assertNotIn(word, catch.lower(), word)

    def test_a_proven_claim_cites_a_run_the_proven_list_shows(self):  # mutant: "Proven live." with no run id, or a not-proven run, is red
        proven_ids = set(run_ids(self.proven))
        for sentence in sentences(section(self.text, "## Status")):
            if re.search(r"\bproven\b", sentence, re.IGNORECASE) and not re.search(r"\bnot (?:yet )?proven\b", sentence, re.IGNORECASE):
                runs = run_ids(sentence)
                self.assertTrue(runs, f"a proven claim cites no run: {sentence}")
                self.assertTrue(set(runs) <= proven_ids, f"a proven claim cites a run the PROVEN LIVE list does not show: {sentence}")

    def test_every_run_id_the_readme_names_is_in_the_proven_list(self):  # mutant: a not-proven run (free-api's 46023438268) is red
        proven_ids = set(run_ids(self.proven))
        for run_id in run_ids(self.text):
            self.assertIn(run_id, proven_ids, f"the README names run {run_id}, which the PROVEN LIVE list does not show")

    def test_a_moved_base_is_never_said_to_work(self):  # mutant: "Landing after a moved base works." is red
        for sentence in sentences(self.text):
            if re.search(r"base moved|moved base|main moved|moved main", sentence, re.IGNORECASE):
                self.assertRegex(sentence, r"(?i)\bnot\b", f"a moved base is named without saying it is not proven: {sentence}")

    def test_the_status_names_each_not_proven_item_the_record_names(self):  # mutant: an item dropped from the status is red
        status = flat(section(self.text, "## Status"))
        for readme_words, record_words in (
            ("landing after the base moved", "merge after the base moved"),
            ("the incident and event triggers", "incident and event triggers"),
            ("the self-hosted runners", "self-hosted runner tiers"),
            ("a review run on the one-key preset", "review run on the one-key preset"),
        ):
            self.assertIn(readme_words, status)
            self.assertIn(record_words, self.not_proven.lower(), readme_words)

    def test_the_badge_snippet_is_the_one_users_paste(self):  # mutant: the query or the label changed is red
        self.assertIn("![landed by Pivotal](https://img.shields.io/github/issues-search/OWNER/REPO?query=label%3Apivotal%3Alanded"
                      "&label=landed%20by%20Pivotal)", self.text)

    def test_the_readme_links_the_guides_and_each_link_is_a_file(self):  # mutant: a dropped guide link, or a missing file, is red
        for name in ("QUICKSTART", "CONCEPTS", "TROUBLESHOOTING", "REFERENCE", "SECURITY", "AGENT"):
            target = f"docs/{name}.md"
            self.assertIn(f"]({target})", self.text, target)
            self.assertTrue((ROOT / target).is_file(), target)


class ClaimsTest(unittest.TestCase):
    """The docs say what the code does: each claim below is one a reviewer checked against the code (fix round 1)."""

    def setUp(self):
        self.readme = README.read_text(encoding="utf-8")
        self.quick = QUICKSTART.read_text(encoding="utf-8")

    def test_the_incident_and_event_triggers_are_built_and_not_run_live(self):
        triggers = flat(faq_answer(FAQ.read_text(encoding="utf-8"), "What starts a run, besides a comment?")).lower()
        self.assertIn("built, not run on real github", triggers)
        self.assertNotIn("built before you check in", flat(self.readme))
        self.assertIn("`--kind` is required but informational", triggers)

    def test_the_red_ci_row_says_which_workflows_piv_init_watches(self):
        # The caller's workflow_run filter is the template's placeholder: piv init writes the repo's workflow names into it (contract caller-ci-names).
        caller = (ROOT / "templates" / "caller.yml").read_text(encoding="utf-8")
        names = re.findall(r"^    workflows: \[([^\]]*)\]", caller, re.MULTILINE)
        self.assertEqual(names, ["__PIVOTAL_CI_WORKFLOWS__"], "templates/caller.yml no longer takes the repo's workflow names")
        answer = flat(faq_answer(FAQ.read_text(encoding="utf-8"), "What starts a run, besides a comment?"))
        self.assertIn("A red CI run: a failed run of one of the repo's workflows", answer)
        self.assertIn("`piv init` writes the names of the repo's workflows into the caller's `workflow_run` filter", answer)
        self.assertIn("`piv init you/my-app --check 'npm test' --no-ci` watches none", answer)
        self.assertNotIn("a repo whose ci workflow has another name gets none", answer.lower())  # mutant: the old sentence restored
        # One open incident per workflow (ack files it; a second red run of the same workflow updates it), not one per failure.
        self.assertIn("files an `incident` issue, or updates the open one for the same workflow, with a title and a link", answer)

    def test_the_cost_line_does_not_claim_each_cli_reports_its_cost(self):  # S-5
        self.assertNotIn("reports its own cost", flat(section(FAQ.read_text(encoding="utf-8"), "## Costs")))

    def test_the_quickstart_says_init_does_not_refuse_without_a_preset(self):  # S-6
        text = flat(self.quick)
        self.assertNotIn("It is required too", text)
        self.assertIn("No `--preset` is needed: `piv init` defaults to the shipped `free-kaggle` preset", text)

    def test_the_quickstart_shows_the_key_prompt_and_its_by_hand_path(self):  # mutant: the prompt flow or the by-hand link is dropped -> red
        text = flat(self.quick)
        self.assertIn("`piv init` asks for each key its preset needs", text)
        self.assertIn("(#without-piv-init-in-the-browser)", self.quick)
        self.assertIn("### Without `piv init`, in the browser", self.quick)

    def test_the_quickstart_names_the_preset_init_defaults_to(self):  # mutant: DEFAULT_PRESET = "one-key" -> red
        named = re.findall(r"defaults to the shipped `([a-z0-9-]+)` preset", flat(self.quick))
        self.assertEqual(named, [init.DEFAULT_PRESET])

    def test_rotate_sets_the_key_on_your_repos_and_names_owner_for_an_organisation(self):  # S-7
        # The Quickstart no longer documents piv kaggle rotate (one-key preset doesn't need Kaggle).
        # The FAQ's Kaggle section is where it is documented now.
        text = FAQ.read_text(encoding="utf-8")
        self.assertNotIn("sets the new key on every repo with the `pivotal` topic", text)
        self.assertIn("sets the new key on your repos with the `pivotal` topic", text)
        self.assertIn("`--owner ORG`", text)

    def test_the_no_release_step_names_the_release_flag_and_the_way_out(self):  # S-8
        text = flat(self.quick)
        self.assertIn('stops with "has no release yet"', text)
        self.assertIn("Pass `--release` with a commit SHA of `0xctx/pivotal`", text)

    def test_the_docs_line_names_the_misspelling_list_and_not_full_spelling(self):  # S-10: the FAQ's "What does the docs line check?"
        answer = faq_answer(FAQ.read_text(encoding="utf-8"), "What does the `docs` line check?")
        self.assertIn("a short list of misspellings and doubled words (not full spelling)", answer)

    def test_the_quickstart_says_a_moved_base_is_not_re_gated_by_the_pipeline(self):
        text = flat(self.quick)
        self.assertNotIn("re-runs the gate before it lands", text)
        self.assertIn("Pivotal does not push", text)
        self.assertIn("/pivotal go trusted", text)

    def test_an_untrusted_run_gets_only_the_secrets_the_caller_passes_it(self):
        names = caller_secrets("factory-untrusted")
        self.assertEqual(names, {"GEMINI_API_KEY", "GROQ_API_KEY", "PIVOTAL_KAGGLE_URL", "PIVOTAL_KAGGLE_KEY"})
        safety = flat(FAQ.read_text(encoding="utf-8"))
        for name in names:
            self.assertIn(name, safety, f"the FAQ does not say that an untrusted run gets {name}")
        self.assertIn("PIVOTAL_UNTRUSTED_PRESET", safety)
        self.assertNotIn("Strangers can't spend your keys", safety)

    def test_a_non_writers_comment_does_nothing_and_the_untrusted_preset_is_named(self):
        triggers = flat(FAQ.read_text(encoding="utf-8"))
        self.assertNotIn("Anyone else's comment does nothing, or runs", triggers)
        self.assertIn("A comment from anyone without write access does nothing", triggers)
        self.assertIn("PIVOTAL_UNTRUSTED_PRESET", triggers)

    def test_a_label_is_trusted_only_when_the_labeller_and_the_issues_author_are_both_writers(self):
        # trust.py's _labelled trusts a labeled issue only when its labeller (the event's sender) and its author both have a
        # trusted permission (F2b); a triager's label on a writer's issue runs untrusted.
        rules = flat(section((ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8"), "## Who can do what"))
        self.assertIn("The run is trusted only when the labeller **and** the issue's author both have write access, so a triager's "
                      "label on a writer's issue starts an untrusted run.", rules)
        self.assertIn("A triager's label on a writer's issue, or a writer's label on a stranger's, starts an untrusted run: it gets "
                      "only the untrusted preset's keys.", rules)
        self.assertNotIn("decided by the issue's **author**", rules)
        self.assertNotIn("not by the labeller", rules)
        # RV-4: a label by a bot, or with no valid sender, starts nothing (kind none: no job, no comment, the trust log only).
        self.assertIn("A label applied by a bot, or one whose event names no valid sender, starts nothing: no job runs and no "
                      "comment is posted, and the trust step's log is the only record.", rules)
        self.assertIn("a label applied by a bot, or with no valid sender, starts nothing |", rules)
        # Fix round 2, F6: nothing checks the issue's state (engine/job.py read_issue, engine/trust.py), so "open" was false.
        self.assertNotIn("on an open issue", rules)
        self.assertIn("A labelled or commented closed issue also starts a run, and closing an issue does not stop a labelled run: "
                      "use `piv stop` or `piv level`.", rules)
        self.assertNotIn("Only people with write access can start work", flat(self.readme))

    def test_the_ladder_does_not_say_only_you_start_work(self):
        ladder = flat(FAQ.read_text(encoding="utf-8"))
        self.assertNotIn("only you: a label", ladder)
        self.assertNotIn("you, plus a red CI run", ladder)

    def test_an_untrusted_run_is_passed_the_free_keys_and_used_only_with_the_untrusted_preset(self):
        # The caller passes the four names to every untrusted run; plan reads PIVOTAL_UNTRUSTED_PRESET and goes red without it (fix round 2, S-4).
        rules = flat(section((ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8"), "## Who can do what"))
        self.assertIn("only if you set `PIVOTAL_UNTRUSTED_PRESET`", rules)
        self.assertIn("Without `PIVOTAL_UNTRUSTED_PRESET` the run goes red at plan.", rules)
        self.assertIn("Every such run is passed the four free secrets", rules)

    def test_unclear_means_not_landed_not_a_draft(self):  # the README's "Unclear means not landed" is the Quickstart's sentence now
        self.assertIn("A missing or malformed plan or result opens no pull request, and that change is not landed.", flat(self.quick))
        for path in DOCS:
            self.assertNotIn("Unclear means a draft", flat(path.read_text(encoding="utf-8")), path.name)

    def test_a_protected_branch_is_refused_then_merged_by_land_it_through_the_api_pinned_to_the_sealed_commit(self):
        landing = flat(section((ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8"), "## Landing"))
        self.assertIn("the push is refused, and the pipeline opens a ready stack pull request. `piv land` then merges it through "
                      "the API, pinned to the sealed commit.", landing)
        faq = flat(FAQ.read_text(encoding="utf-8"))
        self.assertNotIn("a protected branch gets a pull request instead", faq)
        self.assertNotIn("on a protected branch it merges the pull request", faq)
        self.assertIn("On a protected branch the push is refused and the pipeline opens a ready stack pull request, which "
                      "\"land it\" merges through the API", faq)

    def test_only_plan_build_and_gate_follow_the_runner_choice_and_the_docs_say_so(self):  # I4: derived from factory.yml
        jobs = job_blocks(FACTORY.read_text(encoding="utf-8"))
        runs_on = {job: re.search(r"^    runs-on: (.*)$", block, re.MULTILINE).group(1) for job, block in jobs.items()}
        self_hosted = {job for job, value in runs_on.items() if "outputs.runner" in value}
        self.assertEqual(self_hosted, {"plan", "build", "gate"}, runs_on)
        self.assertEqual(set(runs_on) - self_hosted, {"ack", "models-up", "review", "assemble", "regate", "publish", "report"})
        for doc in (FAQ,):  # the README no longer says it; the FAQ's Costs section does
            self.assertIn("runs only plan, build and gate", flat(doc.read_text(encoding="utf-8")), doc.name)

    def test_the_draft_reason_is_quoted_as_the_report_prints_it(self):
        report = (ROOT / "engine" / "report.py").read_text(encoding="utf-8")
        quoted = "open the draft PR and read the review verdict before deciding"
        self.assertIn(quoted, report)
        self.assertIn(quoted, flat(self.quick))
        self.assertNotIn("verdict needs fixes", self.quick)

    def test_the_sample_output_prints_the_issue_before_its_label(self):
        block = flat(section(self.quick, "## 5. File the task"))
        self.assertLess(block.index("issue created: "), block.index("label pivotal added"))
        self.assertLess(block.index("piv do you/my-app: line build"), block.index("issue created: "))

    def test_fix_starts_a_new_run_from_the_issue_not_from_the_draft(self):
        self.assertIn("starts a new run from the issue's own text, not from the draft", flat(self.quick))

    def test_clean_up_names_the_provider_and_kaggle_secrets_init_set(self):
        clean = flat(section(self.quick, "## Clean up"))
        self.assertIn("provider keys", clean)
        self.assertIn("Kaggle credentials", clean)

    def test_the_quickstart_says_the_default_build_needs_kaggle(self):  # the default preset builds on a Kaggle GPU (engines.md)
        self.assertIn("The default preset, `free-kaggle`, builds on a Kaggle GPU", flat(self.quick))
        self.assertNotIn("This step is not required for the Quickstart.", flat(self.quick))

    def test_the_pivotal_line_labels_are_the_three_the_trust_job_admits(self):
        self.assertIn("`pivotal:build`, `pivotal:incident` or `pivotal:docs`", flat(FAQ.read_text(encoding="utf-8")))
        self.assertNotIn("`pivotal:<line>` for another line", self.readme)
        for label in ("pivotal:build", "pivotal:incident", "pivotal:docs"):
            self.assertIsNotNone(trust.PIVOTAL_LABEL.fullmatch(label), label)
        self.assertIsNone(trust.PIVOTAL_LABEL.fullmatch("pivotal:custom"))

    def test_the_quickstart_names_no_test_file(self):  # mutant: the maintainer's test path comes back into the user page
        self.assertNotIn("test/test_docs.py", flat(self.quick))
        self.assertNotIn("parses each one", flat(self.quick))

    def test_free_models_are_named_beside_the_paid_agents(self):  # the first screen names the free path and the paid one
        screen = flat(self.readme)
        self.assertIn("The free path uses a Kaggle GPU", screen)
        self.assertIn("Claude is optional and paid", screen)

    def test_a_workflow_dispatch_starts_nothing(self):
        # workflow_dispatch is listed in the caller but trust.resolve returns "none" for it (no handler in _trigger).
        self.assertEqual(trust.resolve("workflow_dispatch", {}, "you/my-app")[2], "none")


CALLER = ROOT / "templates" / "caller.yml"
FACTORY = ROOT / ".github" / "workflows" / "factory.yml"
LAND_WORKFLOW = ROOT / ".github" / "workflows" / "land.yml"
JOB_KEY = re.compile(r"(?m)^  ([a-z][a-z-]*):\n")  # a job's key: two spaces, then the name (nested keys have more)
PERMISSION = re.compile(r"([a-z-]+): (read|write)")
SECRET_NAME = re.compile(r"`?\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b`?")  # backticked or bare (fix round 2, S12): a name has an underscore
TOKEN_IN_A_STEP = re.compile(r"GH_TOKEN|github\.token")

PERMISSIONS_BLOCK = re.compile(r"(?m)^    permissions:\n((?:      (?:#[^\n]*|[a-z-]+: \S+)\n)+)")  # job level; comments may sit inside


def job_blocks(text: str) -> dict[str, str]:
    """Each job of a workflow file, by name: its text from its key to the next job's key."""
    parts = JOB_KEY.split("\n" + text.split("\njobs:\n", 1)[1])
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def job_facts(block: str):
    """A job's (permissions, secret names, has a GitHub token in a step), or None when it has no permissions block."""
    found = PERMISSIONS_BLOCK.search(block)
    if not found:
        return None
    # digits too: a slot's secret is KAGGLE_KEY_2, and a class without digits would read it as KAGGLE_KEY_
    return set(PERMISSION.findall(found.group(1))), set(re.findall(r"secrets\.([A-Z0-9_]+)", block)), bool(TOKEN_IN_A_STEP.search(block))


def doc_rows(text: str, start: str) -> dict[str, list[str]]:
    """The table rows under the `### ` heading that starts with START, by job name (the first cell, in backticks)."""
    for part in re.split(r"(?m)^### ", section(text, "## The permission diagram"))[1:]:
        if part.startswith(start):
            rows = {}
            for line in part.splitlines():
                if line.startswith("| `"):
                    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
                    rows[cells[0].strip("`")] = cells
            return rows
    return {}


def factory_diagram(text: str) -> list[tuple[str, str]]:
    """The factory chain of SECURITY's permission diagram: (job, annotation) for each job, where the annotation is the
    word in the row under the job's name, from the job's column to the next job's column (fix round 1, I16)."""
    lines = section(text, "## The permission diagram").split("### The caller", 1)[0].splitlines()
    chain = next(line for line in lines if "ack ─►" in line)
    row = lines[lines.index(chain) + 1]
    jobs = [(m.start(), m.group(0)) for m in re.finditer(r"[a-z][a-z-]*", chain)]
    words = [(m.start(), m.group(0)) for m in re.finditer(r"\S+", row)]
    out = []
    for index, (start, job) in enumerate(jobs):
        end = jobs[index + 1][0] if index + 1 < len(jobs) else len(row) + 1
        out.append((job, " ".join(word for at, word in words if start <= at < end)))
    return out


def permission_problems(doc: str, caller: str, factory: str, land: str) -> list[str]:
    """Every way the security table disagrees with the workflows. An empty list means the table is the code's facts."""
    problems = []
    groups = (("The caller", job_blocks(caller)), ("The reusable", {**job_blocks(factory), **job_blocks(land)}))
    for start, code in groups:
        rows = doc_rows(doc, start)
        if set(rows) != set(code):
            problems.append(f"{start}: the table lists {sorted(rows)}, the workflows define {sorted(code)}")
        for job in sorted(set(rows) & set(code)):
            cells = rows[job]
            facts = job_facts(code[job])
            if len(cells) != 5:
                problems.append(f"{job}: a row has {len(cells)} cells, not 5")
                continue
            if facts is None:
                problems.append(f"{job}: the workflow gives it no permissions block")
                continue
            perms, secrets, has_token = facts
            has_token = has_token or "actions/checkout" in code[job]  # the checkout's default token, see below
            if set(PERMISSION.findall(cells[1])) != perms:
                problems.append(f"{job}: the permissions in the table are not the workflow's {sorted(perms)}")
            named = set() if cells[2] == "none" else set(SECRET_NAME.findall(cells[2]))
            if named != secrets:
                problems.append(f"{job}: the secrets in the table are not the workflow's {sorted(secrets)}")
            if has_token == ("no token" in cells[3]):  # "no token" must say what the workflow does, and only that
                problems.append(f"{job}: the token cell disagrees with the workflow (a token in a step: {has_token})")
            # A checkout step holds the default token (actions/checkout's `token` input), so a job whose only token is its
            # checkout's must say so, and a job with a token step of its own must not say the token is the checkout's alone.
            explicit = bool(TOKEN_IN_A_STEP.search(code[job]))
            if has_token and not explicit and "checkout" not in cells[3]:
                problems.append(f"{job}: its only token is its checkout's default token, and the token cell does not say so")
            if explicit and "checkout steps only" in cells[3]:
                problems.append(f"{job}: a token step of its own, and the token cell says the checkout's token is the only one")
            writes = any(value == "write" for _, value in perms)
            if not cells[4].startswith(("yes", "no")):
                problems.append(f"{job}: the repo-code cell must start with yes or no")
            if writes and not cells[4].startswith("no"):  # F1: a job with a write permission runs no repo code
                problems.append(f"{job}: holds a write permission and is listed as running repo code or model output")
    return problems


def mutate_job(text: str, job: str, old: str, new: str) -> str:
    """The workflow text with ONE occurrence of OLD replaced inside the named job's block."""
    start = text.index(f"\n  {job}:\n")
    end = re.compile(r"\n  [a-z][a-z-]*:\n").search(text, start + 1)
    end = end.start() if end else len(text)
    block = text[start:end]
    assert block.count(old) >= 1, f"the mutant of {job} found no {old!r}"
    return text[:start] + block.replace(old, new, 1) + text[end:]


def mutate_row(text: str, job: str, old: str, new: str) -> str:
    """The security table with ONE occurrence of OLD replaced in the first row of the named job."""
    lines = text.split("\n")
    matches = [i for i, line in enumerate(lines) if line.startswith(f"| `{job}` |")]
    assert matches, f"the table has no row for {job}"
    lines[matches[0]] = lines[matches[0]].replace(old, new, 1)
    return "\n".join(lines)


class PermissionTableTest(unittest.TestCase):
    """docs/SECURITY.md's permission tables are checked against the three workflow files, job by job (F1, F2b)."""

    def setUp(self):
        self.texts = (SECURITY.read_text(encoding="utf-8"), CALLER.read_text(encoding="utf-8"),
                      FACTORY.read_text(encoding="utf-8"), LAND_WORKFLOW.read_text(encoding="utf-8"))

    def check(self, *texts: str) -> list[str]:
        return permission_problems(*(texts or self.texts))

    def test_every_job_of_the_workflows_has_its_row_and_the_row_is_the_code_s_fact(self):
        self.assertEqual(self.check(), [])

    def test_the_jobs_that_run_model_output_or_repo_code_hold_no_write_permission(self):  # F1, read from the workflow itself
        factory = job_blocks(self.texts[2])
        for job in ("plan", "models-up", "build", "review", "assemble", "gate"):
            perms = job_facts(factory[job])[0]
            self.assertFalse(any(value == "write" for _, value in perms), f"{job} holds {sorted(perms)}")
        self.assertEqual(job_facts(factory["publish"])[0], {("actions", "read"), ("contents", "write"), ("pull-requests", "write"), ("checks", "write")})

    def test_the_diagram_annotation_of_each_factory_job_is_the_write_permission_of_its_workflow_block(self):  # I16
        factory = job_blocks(self.texts[2])
        diagram = factory_diagram(self.texts[0])
        self.assertEqual([job for job, _ in diagram],
                         ["ack", "plan", "models-up", "build", "review", "assemble", "gate", "publish", "report"])
        for job, annotation in diagram:
            perms = job_facts(factory[job])[0]
            writes = any(value == "write" for _, value in perms)
            with self.subTest(job=job):
                self.assertEqual(bool(re.search(r"WRITE|:w\b", annotation)), writes,
                                 f"the diagram shows {annotation!r} for {job}; its permissions are {sorted(perms)}")

    def test_a_mutant_that_widens_publish_to_read_is_caught(self):
        # The table says publish writes; a workflow that stops writing must turn the check red, so the table cannot drift.
        mutant = mutate_job(self.texts[2], "publish", "      contents: write", "      contents: read")
        self.assertNotEqual(mutant, self.texts[2])
        self.assertTrue(self.check(self.texts[0], self.texts[1], mutant, self.texts[3]))

    def test_a_mutant_that_gives_build_a_write_token_is_caught(self):
        # build runs model output and repo code, so a write permission there is the F1 violation.
        mutant = mutate_job(self.texts[2], "build", "      contents: read", "      contents: write")
        self.assertTrue(self.check(self.texts[0], self.texts[1], mutant, self.texts[3]))

    def test_a_mutant_that_puts_a_token_in_build_is_caught(self):
        mutant = mutate_job(self.texts[2], "build", "CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}",
                            "CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}\n          GH_TOKEN: ${{ github.token }}")
        self.assertTrue(self.check(self.texts[0], self.texts[1], mutant, self.texts[3]))

    def test_a_mutant_that_says_the_writing_job_runs_repo_code_is_caught(self):
        mutant = mutate_row(self.texts[0], "publish", "| no: only git", "| yes: only git")
        self.assertNotEqual(mutant, self.texts[0])
        self.assertTrue(self.check(mutant, *self.texts[1:]))

    def test_a_mutant_that_drops_a_secret_from_the_table_is_caught(self):
        mutant = mutate_row(self.texts[0], "build", "`PIVOTAL_KAGGLE_KEY`, ", "")
        self.assertNotEqual(mutant, self.texts[0])
        self.assertTrue(self.check(mutant, *self.texts[1:]))

    def test_a_bare_secret_name_in_a_permission_cell_is_matched_and_dropping_it_is_caught(self):  # S12, fix round 2
        bare = mutate_row(self.texts[0], "build", "`PIVOTAL_KAGGLE_KEY`, ", "PIVOTAL_KAGGLE_KEY, ")
        self.assertNotEqual(bare, self.texts[0])
        self.assertEqual(self.check(bare, *self.texts[1:]), [], "an unbackticked name the workflow passes is still that name")
        dropped = mutate_row(bare, "build", "PIVOTAL_KAGGLE_KEY, ", "")
        self.assertNotEqual(dropped, bare)
        self.assertTrue(self.check(dropped, *self.texts[1:]), "dropping a bare name from the table must be caught")

    def test_a_mutant_that_drops_a_row_is_caught(self):
        lines = [line for line in self.texts[0].split("\n") if not line.startswith("| `ack` |")]
        self.assertTrue(self.check("\n".join(lines), *self.texts[1:]))

    def test_a_mutant_that_drops_a_permission_from_the_untrusted_caller_row_is_caught(self):
        mutant = mutate_row(self.texts[0], "factory-untrusted", "`checks: write`, ", "")
        self.assertNotEqual(mutant, self.texts[0])
        self.assertTrue(self.check(mutant, *self.texts[1:]))

    def test_a_mutant_that_drops_write_from_the_land_job_is_caught(self):
        # land is in two places: the caller's `land` (its row is in the caller table) and land.yml's (in the reusable table).
        mutant = mutate_job(self.texts[3], "land", "      contents: write", "      contents: read")
        self.assertNotEqual(mutant, self.texts[3])
        self.assertTrue(self.check(self.texts[0], self.texts[1], self.texts[2], mutant))


class ClaudeJobFlagsDocTest(unittest.TestCase):
    """docs/engines.md's table of claude's job flags names every flag and tool list route.claude_tier_args sends, for both
    tiers, and says the live behaviour is UNMEASURED (the L1 run measures it)."""

    def section(self) -> str:
        text = ENGINES.read_text(encoding="utf-8")
        start = text.index("### claude's job flags")
        return text[start:text.index("### Exit codes", start)]

    def test_every_flag_and_tool_list_the_tiers_send_is_named_in_the_section(self):
        section = self.section()
        for tier in ("build", "review"):
            args = route.claude_tier_args(tier, "/w/task" if tier == "build" else None)
            for flag in (item for item in args if item.startswith("--")):
                with self.subTest(tier=tier, flag=flag):
                    self.assertIn("`" + flag, section)
            self.assertIn(route.CLAUDE_TIER_TOOLS[tier], section)
        self.assertIn("acceptEdits", section)

    def test_the_section_says_the_live_call_is_unmeasured_and_that_the_probe_sends_none_of_the_flags(self):
        section = self.section()
        self.assertIn("UNMEASURED live", section)
        self.assertIn("The probe sends none of these flags", section)

    def test_the_hook_and_acceptedits_rows_say_their_behaviour_is_unmeasured(self):
        section = self.section()
        self.assertIn("whether a project hook runs under this setting is UNMEASURED", section)
        self.assertIn("Whether `acceptEdits` confines edits to the working directories is UNMEASURED.", section)


class SecurityTest(unittest.TestCase):
    def setUp(self):
        self.text = SECURITY.read_text(encoding="utf-8")

    def test_the_sections_the_order_names_are_there(self):
        for heading in ("## The permission diagram", "## Who can do what", "## What an issue's text can do", "## Kaggle",
                        "## Secrets", "## Landing", "## Limits you should know", "## Reporting a problem"):
            self.assertIn(heading, self.text)

    def test_the_permission_diagram_is_a_code_block_that_names_the_jobs(self):
        diagram = self.text.split("## The permission diagram", 1)[1].split("### The caller", 1)[0]
        self.assertIn("```text", diagram)
        for job in ("trust", "factory-trusted", "factory-untrusted", "ack", "plan", "models-up", "build", "review",
                    "assemble", "gate", "publish", "report"):
            self.assertIn(job, diagram, job)

    def test_the_kaggle_rules_are_all_four_inference_keyed_self_stopping_personal(self):
        kaggle = flat(section(self.text, "## Kaggle"))
        for rule in ("**Inference only.**", "**Keyed.**", "**Self-stopping.**", "**Personal.**"):
            self.assertIn(rule, kaggle)

    def test_the_kaggle_terms_are_left_for_the_operator_to_check_not_claimed_as_kept_to(self):  # S5, fix round 2
        kaggle = flat(section(self.text, "## Kaggle"))
        self.assertIn("Check Kaggle's terms yourself; these docs do not read them.", kaggle)
        self.assertNotIn("Pivotal keeps to that", self.text)
        faq = flat(section(FAQ.read_text(encoding="utf-8"), "## Kaggle"))
        self.assertIn("Kaggle's terms are not read in these docs. Check them yourself", faq)  # v2 FAQ wording, same intent
        self.assertNotIn("Pivotal keeps to that", faq)

    def test_the_keyless_check_is_named_off_by_default_and_the_variable_is_in_the_code(self):
        kaggle = flat(section(self.text, "## Kaggle"))
        self.assertIn("PIVOTAL_KEYLESS_CHECK", kaggle)
        self.assertIn("off by default", kaggle)
        self.assertIn("PIVOTAL_KEYLESS_CHECK", (ROOT / "engine" / "modelsup.py").read_text(encoding="utf-8"))

    def test_the_kaggle_session_limits_are_the_code_s_constants(self):
        kaggle = flat(section(self.text, "## Kaggle"))
        self.assertIn("20 idle minutes", kaggle)
        self.assertIn("11 hours", kaggle)

    def test_the_stranger_cannot_get_a_subscription_token_and_the_untrusted_secrets_are_the_caller_s(self):
        names = caller_secrets("factory-untrusted")
        self.assertEqual(names, {"GEMINI_API_KEY", "GROQ_API_KEY", "PIVOTAL_KAGGLE_KEY", "PIVOTAL_KAGGLE_URL"})
        for name in names:
            self.assertIn(name, self.text)
        self.assertIn("never receives your subscription tokens", flat(self.text))

    def test_the_stranger_row_and_the_untrusted_paragraph_say_the_run_model_holds_the_free_keys(self):  # C1, fix round 1
        rows = [line for line in self.text.splitlines() if line.startswith("| Anyone who can open an issue |")]
        self.assertEqual(len(rows), 1, rows)
        self.assertNotIn("see a secret", rows[0])  # the old cell: a stranger's run sees the four free keys in its model
        # Fix round 2, F1: the claim was false. engine/run.sh and engine/buildjob.py give each agent call the ONE free key of its
        # route's door; the four secrets reach the job, and one of them reaches the model.
        self.assertNotIn("holds the four free keys", rows[0])
        self.assertIn("that run's model holds only the one free key of its route's door, one agent call at a time", rows[0])
        paragraph = flat(self.text)
        self.assertIn("its model holds its own free key in its environment", paragraph)
        self.assertIn("never gets your subscription tokens or your Kaggle account key", paragraph)

    def test_the_fresh_machine_and_the_fast_forward_claims_name_the_hosted_runner_and_the_merge_check(self):  # I2, I3
        flatten = flat(self.text)
        self.assertIn("one fresh GitHub-hosted runner per job unless you use your own runner", flatten)
        self.assertNotIn("one fresh runner per job", flatten)
        self.assertNotIn("on a fresh machine", flatten)  # a runner that is not fresh is named as such
        self.assertIn("fast-forward** to the gated commit, the last commit of the landable prefix", flatten)  # bold ends here
        self.assertIn("the land job checks that its tree is the gated commit's tree", flatten)
        # Fix round 2, F3: the base also moves by an API merge on a protected branch, so "only" was false.
        self.assertNotIn("The base moves only by a plain fast-forward", flatten)
        self.assertIn("or on a protected branch by an API merge (below).", flatten)

    def test_no_server_or_daemon_is_claimed_for_pivotal_but_the_kaggle_endpoint_and_your_runner_are_named(self):  # I1
        flatten = flat(self.text)
        self.assertNotIn("It has no server, no daemon", flatten)
        self.assertIn("It runs no server or daemon of its own.", flatten)
        self.assertIn("The Kaggle endpoint is an HTTP server behind an ngrok domain", flatten)
        self.assertIn("that runner is a service on your machine", flatten)

    def test_ack_and_report_write_only_comments_labels_and_the_incident_issue(self):  # S2, fix round 2
        flatten = flat(section(self.text, "## The permission diagram"))
        self.assertIn("`ack` opens or updates the incident issue and writes comments and labels; `report` writes comments and labels.",
                      flatten)
        self.assertNotIn("`ack` and `report` write only comments and labels.", flatten)
        ack = (ROOT / "engine" / "ack.py").read_text(encoding="utf-8")
        self.assertIn("the incident issue", ack)

    def test_a_fork_pull_request_starts_nothing_on_its_own_and_land_refuses_it(self):  # S1, fix round 2
        row = [line for line in self.text.splitlines() if line.startswith("| A pull request from a fork |")]
        self.assertEqual(len(row), 1, row)
        self.assertIn("a fork PR's own events start nothing; a comment on one is decided like any comment", row[0])
        self.assertIn("land refuses a fork PR", row[0])
        # engine/land.py refuses a pull request whose head repository is another one (the fork check the row names).
        self.assertIn("if pr.head_repo != s.repo or pr.base_repo != s.repo:", (ROOT / "engine" / "land.py").read_text(encoding="utf-8"))

    def test_the_label_and_comment_rules_are_stated_as_the_code_decides_them(self):
        flatten = flat(self.text)
        self.assertIn("is trusted only when two people both have write access", flatten)
        self.assertIn("the one who applied it (the event's `sender`, the labeller) and the issue's author", flatten)
        # Fix round 2, F6: no check of the issue's state exists, so a closed issue starts a run and closing one stops nothing.
        self.assertNotIn("an open issue", flatten)
        self.assertIn("apply the `pivotal` label to an issue, open or closed.", flatten)
        self.assertIn("A labelled or commented closed issue also starts a run, and closing an issue does not stop a labelled run: "
                      "use `piv stop` or `piv level`.", flatten)
        self.assertIn("/pivotal go trusted", flatten)
        self.assertIn("SHA-256", flatten)
        self.assertIn("comes from a writer, or it is ignored", flatten)

    def test_the_seal_is_checked_for_the_app_and_the_workflow(self):
        flatten = flat(self.text)
        self.assertIn("`github-actions` app", flatten)
        self.assertIn("pivotal.yml", flatten)

    def test_the_seal_names_what_the_land_job_checks_and_what_it_does_not_prove(self):  # I5, fix round 1; the app's suite, seal-real-suite
        flatten = flat(self.text)
        for check in ("from the `github-actions` app", "this repo's `.github/workflows/pivotal.yml` on the default branch",
                      "sits in the `github-actions` app's check suite for that commit", "the run's artifacts confirm the commit"):
            self.assertIn(check, flatten)
        self.assertIn("the app name and the suite do not show who made the seal", flatten)
        self.assertIn("The seal does not name who made it. This is a known limit.", flatten)
        self.assertIn("run 43646262167, 2026-11-14", flatten, "the measurement the suite rule rests on is recorded")
        # Fix round 2, F2: the "is ignored" claim was false. The old check-suite link (the run's own suite) was refused by the
        # measurement of 2026-11-14: the seal sits in the app's suite, so the old sentences are gone.
        self.assertNotIn("Another workflow's check of the same name is ignored.", flatten)
        self.assertNotIn("sits in that run's check suite", flatten)
        self.assertNotIn("Under the check-suite link", flatten)

    def test_the_land_level_label_sentence_is_named_in_the_row_and_the_rule(self):  # I6, fix round 1
        sentence = "can end in a landed change with no further command, if the gate and the review pass"
        self.assertEqual(flat(self.text).count(sentence), 2, "the labels row and the trust rule must both say it")

    def test_a_stranger_run_spends_quota_and_nothing_caps_it(self):  # I7, fix round 1
        self.assertIn("It spends your free-key quota and your Kaggle endpoint time, and Pivotal does not cap that", flat(self.text))

    def test_the_keyless_switch_is_the_repo_variable_models_up_reads_on_every_run(self):  # S3, fix round 1
        kaggle = flat(section(self.text, "## Kaggle"))
        self.assertIn("the repo variable `vars.PIVOTAL_KEYLESS_CHECK`, which models-up reads on every run", kaggle)
        self.assertNotIn("for a run)", kaggle)
        factory = (ROOT / ".github" / "workflows" / "factory.yml").read_text(encoding="utf-8")
        self.assertIn("PIVOTAL_KEYLESS_CHECK: ${{ vars.PIVOTAL_KEYLESS_CHECK }}", factory)

    def test_a_trusted_run_on_your_runner_is_every_trusted_run_under_trusted_only(self):  # S5, fix round 1
        flatten = flat(self.text)
        self.assertIn("every trusted run goes to that runner, not only the issues a writer approved with `/pivotal go trusted`",
                      flatten)
        self.assertNotIn("that same approval sends", flatten)

    def test_the_tests_are_said_to_use_fake_agents_and_not_to_be_the_proof(self):  # S10, fix round 1
        self.assertIn("The tests use fake agents (`test/fakecli.py`)", self.text)
        self.assertTrue((ROOT / "test" / "fakecli.py").is_file())
        self.assertNotIn("The tests are the proof", self.text)

    def test_a_leaked_key_has_a_rotate_step_and_a_remove_step_first_copy(self):  # S11, fix round 1
        reporting = flat(section(self.text, "## Reporting a problem"))
        self.assertIn("**If a key may have leaked,** rotate it at its provider first.", reporting)
        self.assertIn("`piv kaggle rotate`", reporting)
        self.assertIn("`piv remove REPO --yes`", reporting)

    def test_the_phrases_the_landing_rules_are_known_by_stay_as_written_first_copy(self):  # I16, fix round 1
        flatten = flat(self.text)
        self.assertIn("A push is never forced.", flatten)
        self.assertIn("A moved base is re-gated, not re-built.", flatten)  # regate-publish-carry: the phrase changed with the behaviour
        self.assertIn("trusts it only if", flatten)

    def test_the_security_page_names_the_one_leased_push_of_a_re_gate_and_no_other_forced_push(self):  # regate-publish-carry
        """The re-gate's one forced push is the lease on the stack branch, and the page says it is the only exception to "never forced".
        Mutant: drop the exception sentence, or the lease's flag, and this is red."""
        flatten = flat(self.text)
        self.assertIn("The one exception is a re-gate's leased push of the stack branch", flatten)
        self.assertIn("--force-with-lease", flatten)
        self.assertIn("Publish moves the base only by a plain fast-forward at `land`, never by a forced push", flatten)

    def test_an_issues_text_does_not_say_a_change_never_lands_on_its_own_at_the_land_level(self):  # F4, fix round 2
        flatten = flat(section(self.text, "## What an issue's text can do"))
        self.assertNotIn("The change is not landed on its own:", flatten)  # false at the land level
        self.assertIn("Below the land level, the change is not landed on its own:", flatten)
        self.assertIn('At the land level a green change with a READY review lands with no further command (see Landing); '
                      'below it someone must say "land it".', flatten)

    def test_the_draft_pull_request_and_the_stop_sentences_are_pinned(self):  # S12, fix round 2
        flatten = flat(self.text)
        self.assertIn("It never moves the base, never seals a commit, and never lands.", flatten)  # a draft's run
        self.assertIn("cancelled never publishes and never lands.", flatten)  # a stopped run
        self.assertIn("Pivotal does not block network access, so the issue's text could steer that model to send a key elsewhere.",
                      flatten)  # the untrusted run's model

    def test_only_the_trusted_caller_job_passes_every_secret(self):  # S12, fix round 2
        self.assertIn("Only the trusted caller job passes every secret.", flat(self.text))
        self.assertGreater(len(caller_secrets("factory-trusted")), len(caller_secrets("factory-untrusted")))  # the caller's own facts

    def test_the_known_limits_say_what_has_run_live(self):
        self.assertIn(TABLE_LINK, flat(self.text))
        self.assertIn("The live run is proven up to a ready pull request with a verified seal", flat(self.text))
        self.assertIn("43646729868", self.text)

    def test_no_piv_set_or_secrets_command_is_named(self):  # neither exists: the table of commands is piv's own
        self.assertNotRegex(self.text, r"`piv (set|secrets)\b")

    def test_the_reporting_section_names_private_vulnerability_reporting(self):  # mutant: the private reporting channel is dropped
        reporting = flat(section(self.text, "## Reporting a problem"))
        self.assertNotIn("has no published security contact yet", reporting)
        self.assertNotIn("Until it is public", reporting)
        self.assertIn("GitHub's private vulnerability reporting", reporting)
        self.assertIn("Security -> Advisories -> Report a vulnerability", reporting)
        self.assertIn("which the repository's owner turns on in its settings", reporting)
        self.assertIn("This repository does not configure it for you", reporting)
        self.assertNotIn("@", reporting)

    def test_a_leaked_key_has_a_rotate_step_and_a_remove_step(self):  # S11, fix round 1
        reporting = flat(section(self.text, "## Reporting a problem"))
        self.assertIn("**If a key may have leaked,** rotate it at its provider first.", reporting)
        self.assertIn("`piv kaggle rotate`", reporting)
        self.assertIn("`piv remove REPO --yes`", reporting)

    def test_the_phrases_the_landing_rules_are_known_by_stay_as_written(self):  # I16, fix round 1
        flatten = flat(self.text)
        self.assertIn("A push is never forced.", flatten)
        self.assertIn("A moved base is re-gated, not re-built.", flatten)  # regate-publish-carry: the phrase changed with the behaviour
        self.assertIn("trusts it only if", flatten)


class FaqTest(unittest.TestCase):
    def setUp(self):
        self.text = FAQ.read_text(encoding="utf-8")

    def test_the_stranger_secrets_answer_says_what_the_run_holds_not_that_nothing_is_passed(self):  # C1, fix round 1
        answer = faq_answer(self.text, "Can a stranger read my secrets?")
        self.assertTrue(answer.startswith("Not your subscription tokens and not your Kaggle account key."), answer)
        self.assertNotIn("No. Trust is decided", self.text)
        for name in caller_secrets("factory-untrusted"):  # the four names are the caller's, not a list typed here
            self.assertIn(name, answer)

    def test_the_stranger_secrets_answer_says_the_model_holds_its_key_and_pivotal_does_not_block_network(self):  # C1, fix round 1
        answer = faq_answer(self.text, "Can a stranger read my secrets?")
        self.assertIn("The model in that run holds its own key in its environment.", answer)
        self.assertIn("Pivotal does not block network access", answer)

    def test_the_faq_links_to_the_proven_table(self):  # I16, fix round 1
        self.assertEqual(self.text.count(TABLE_LINK), 2)
        self.assertNotIn("**What has run live**", self.text)

    def test_the_questions_the_order_names_are_answered(self):
        self.assertIn("## Costs", self.text)  # public repos free; private minutes; Kaggle quota
        self.assertIn("## Vendor terms and subscription tokens", self.text)
        self.assertIn("Is it safe to let a change land?", self.text)
        self.assertIn("Kaggle's limits", self.text)

    def test_your_own_runner_is_said_to_run_only_plan_build_and_gate(self):  # I4, fix round 1
        costs = flat(section(self.text, "## Costs"))
        self.assertIn("runs only plan, build and gate, on your machine", costs)
        self.assertNotIn("uses your machine and no Actions minutes", self.text)
        self.assertNotIn("stop using Actions minutes", self.text)

    def test_only_builds_clis_run_on_your_runner_and_review_is_hosted(self):  # S6, fix round 2
        answer = faq_answer(self.text, "Can I run it on my own machine?")
        self.assertIn("plan, build and gate run on your machine, and only build's subscription CLIs run there; review is GitHub-hosted.",
                      answer)
        self.assertNotIn("so your subscription CLIs run there", answer)
        jobs = job_blocks(FACTORY.read_text(encoding="utf-8"))  # review is the model job that is not on the runner choice
        self.assertNotIn("outputs.runner", re.search(r"^    runs-on: (.*)$", jobs["review"], re.MULTILINE).group(1))

    def test_the_server_answer_names_the_kaggle_endpoint_and_your_runner_as_the_only_services(self):  # I1, fix round 1
        answer = faq_answer(self.text, "Do I need a server?")
        self.assertTrue(answer.startswith("No server of Pivotal's own."), answer)
        for part in ("Kaggle endpoint", "an HTTP server behind an ngrok domain", "your own runner"):
            self.assertIn(part, answer)

    def test_between_runs_nothing_runs_and_a_kaggle_session_can_stay_up_after_one(self):  # I12, fix round 1
        answer = faq_answer(self.text, "Does it cost anything when nothing is running?")
        self.assertTrue(answer.startswith("Between runs, nothing runs."), answer)
        self.assertIn("a Kaggle session can stay up", answer)
        self.assertNotIn("no server stays up", self.text)

    def test_the_kaggle_exit_rules_say_they_apply_after_a_run(self):  # I12, fix round 1
        answer = faq_answer(self.text, "How long does a Kaggle session run?")
        self.assertIn("After a run, it exits after 20 idle minutes", answer)
        self.assertIn("15 minutes of loading", answer)

    def test_a_stranger_alone_cannot_start_work_and_a_run_never_lands_by_itself(self):  # S1, I6, I7, fix round 1
        answer = faq_answer(self.text, "Can a stranger make Pivotal do work in my repo?")
        self.assertIn("A stranger alone cannot start work.", answer)
        self.assertIn("a red CI run on main that a writer pushed", answer)
        self.assertIn("a `piv event` from a writer", answer)
        self.assertIn("does not land by itself", answer)
        self.assertIn("It can land only after a writer approves it with `/pivotal go trusted`", answer)
        self.assertIn("spends your free-key quota and Kaggle endpoint time, and Pivotal does not cap that", answer)
        self.assertIn("A writer can also mark a draft ready and merge it by hand in GitHub, which skips the gate.", answer)  # S3
        self.assertIn("A label from someone with triage or write access starts a run", answer)  # S12, fix round 2
        self.assertIn("At the land level, a label by a writer on an issue by a writer can end in a "
                      "landed change with no further command", answer)
        self.assertIn("so a triager's label on a writer's issue runs untrusted", answer)
        self.assertNotIn("nothing lands from it", self.text)

    def test_a_refused_kaggle_push_skips_the_kaggle_entries_in_that_run_only(self):  # S4, fix round 1
        limits = flat(section(self.text, "## Kaggle"))
        self.assertIn("A refused push skips the Kaggle entries in that run, and the run report says so.", limits)
        self.assertIn("The next run tries the push again", limits)
        self.assertNotIn("until the weekly reset", limits)

    def test_free_kaggle_includes_groq_and_faq_mentions_it(self):  # S6, fix round 1
        self.assertIn("GROQ_API_KEY", self.text)
        free_kaggle = (ROOT / "presets" / "free-kaggle.json").read_text(encoding="utf-8").lower()
        self.assertIn("groq", free_kaggle)
        self.assertIn("gpt-oss-120b", free_kaggle)
        # Other shipped presets do not use groq. free-api is the second preset that does: its review is gpt-oss-120b on Groq.
        # kaggle-haiku reviews as free-kaggle does, so its review names the same Groq model. The experimental presets review as
        # free-kaggle does too (docs/MODELS.md section 7), so they name it the same way.
        for preset in (ROOT / "presets").glob("*.json"):
            if preset.stem in ("free-kaggle", "free-api", "kaggle-haiku", *(f"experimental-{n}" for n in (
                    "laguna", "gemma", "bonsai", "mellum", "lfm", "qwen"))):
                continue
            text = preset.read_text(encoding="utf-8")
            if preset.stem != "recommended":
                self.assertNotIn("groq", text.lower(), preset.name)
                continue
            # fix round 1, S2: recommended's Groq entry is its first reviewer and nothing else. The build tier names no Groq
            # entry, the review tier names one, and the measured list names that same one. Its summary's prose is not checked.
            data = json.loads(text)
            self.assertNotIn("groq", json.dumps(data["tiers"]["build"]).lower(), preset.name)
            self.assertEqual([spec for spec in data["tiers"]["review"] if "groq" in spec], ["omp:groq/openai/gpt-oss-120b"])
            self.assertEqual([spec for spec in data["measured"] if "groq" in spec], ["omp:groq/openai/gpt-oss-120b"])
            rest = {key: value for key, value in data.items() if key not in ("summary", "tiers", "measured")}
            self.assertNotIn("groq", json.dumps(rest).lower(), preset.name)

    def test_a_vendor_token_goes_only_to_its_vendors_api(self):  # S7, fix round 1
        vendor = flat(section(self.text, "## Vendor terms and subscription tokens"))
        # Fix round 2, F5: "goes only to its vendor's API" was false: nothing blocks network access (no egress control in the repo).
        self.assertIn("Your token is used only in your repo's jobs. Only the agent that needs it holds it. Pivotal does not block "
                      "network access, so a steered model could send it elsewhere; the scan covers the patch only and not every "
                      "encoding.", vendor)
        self.assertNotIn("it goes only to its vendor's API", vendor)
        self.assertNotIn("it is not sent to anyone else", vendor)

    def test_the_time_to_healthy_placeholder_says_pivotals_own_live_run_is_not_measured(self):  # S8, fix round 1
        flatten = flat(self.text)
        self.assertIn("Pivotal's own live run is not measured.", flatten)
        self.assertIn("records a time to healthy taken on 2026-11-01 with sysop's serve module", flatten)

    def test_the_costs_name_no_number_but_the_kaggle_quota(self):
        costs = section(self.text, "## Costs")
        self.assertEqual(set(re.findall(r"\d[\d.,]*", costs)), set(), costs)  # no figure: Kaggle sets its limit (Important 7)

    def test_the_landing_answer_names_the_gate_the_seal_and_the_level(self):
        answer = flat(section(self.text, "## Safety"))
        self.assertIn("exact commit", answer)
        self.assertIn("READY", answer)
        self.assertIn("pivotal/gate", answer)
        self.assertIn("say \"land it\"", answer)

    def test_the_landing_answer_says_what_each_level_lands_and_that_the_review_binds_the_patch(self):  # I11, fix round 1
        answer = faq_answer(self.text, "Is it safe to let a change land?")
        for level in engine_job.LEVELS:  # each level is its own list item, not a word that happens to appear
            self.assertIn(f"- `{level}`", answer)
        self.assertIn("The pipeline lands the change under the gate", answer)
        self.assertIn("a reviewer from a different vendor answers READY on the patch", answer)
        self.assertIn("The commit that lands is that patch re-applied on the stack", answer)
        self.assertIn(f"The check command is `{init.VAR_CHECK}`", answer)
        self.assertIn("at `prepare` and `land` the base must also be green", answer)
        self.assertNotIn("answers READY on that commit", self.text)

    def test_the_landing_answer_names_what_is_not_verified_and_the_seal_names_no_maker(self):  # I5 and I11, fix round 1
        flatten = flat(section(self.text, "## Safety"))
        self.assertIn(TABLE_LINK, flatten)
        self.assertIn("These parts of the landing are not yet checked on a live run:", flatten)
        for item in ("which rule the land job used to verify the seal", "`gh run download --name <n> --dir <d>`", "`--paginate --slurp`", "`merge_method=merge`",
                     "fast-forward push", "how branch protection and a merge queue answer a push"):
            self.assertIn(item, flatten)
        self.assertIn("The seal does not name who made it. This is a known limit", flatten)
        self.assertIn("from the `github-actions` app, that its run is this repo's `.github/workflows/pivotal.yml` on the default branch",
                      flatten)

    def test_an_incident_fix_is_always_a_draft_and_the_reasons_are_the_ones_assemble_writes(self):  # I9, fix round 1
        flatten = flat(self.text)
        self.assertIn("An incident's fix is always a draft, never a ready pull request", flatten)
        self.assertIn("with a red base it is a draft with the reason `baseline_red`", flatten)
        self.assertIn("with a green base it is a draft with the reason `already_green`", flatten)
        assemble = (ROOT / "engine" / "assemble.py").read_text(encoding="utf-8")
        self.assertIn('return "draft", "baseline_red"', assemble)
        self.assertIn('return "draft", "already_green"', assemble)

    def test_the_setup_token_claim_is_the_plans_and_this_build_has_not_confirmed_it(self):  # I14, fix round 1
        vendor = flat(section(self.text, "## Vendor terms and subscription tokens"))
        self.assertIn("The plan records that Anthropic's GitHub Actions page", vendor)
        self.assertIn("describes setup-token for personal use. This build has not confirmed it; whether your plan allows it is "
                      "for you to check.", vendor)
        self.assertNotIn("supports it for personal use", vendor)

    def test_the_state_answer_names_the_kaggle_dataset_and_session_as_well_as_github(self):  # I13, fix round 1
        answer = faq_answer(self.text, "Where is the state kept?")
        self.assertIn("On Kaggle: the private dataset `<you>/pivotal-serve-secrets`, which holds the ngrok token and the endpoint key, "
                      "and the session.", answer)
        self.assertIn("pivotal-serve-secrets", (ROOT / "gh-piv" / "piv" / "serve.py").read_text(encoding="utf-8"))
        # Fix round 2, S7: "Nothing is kept on your machine" was too wide: a self-hosted runner keeps CLI logins in pv-runner's home.
        self.assertNotIn("Nothing is kept on your machine, and", answer)
        self.assertIn("Nothing is kept on your machine unless you use your own runner: then the subscription CLIs keep their logins in "
                      "`pv-runner`'s home.", answer)

    def test_the_vendor_answer_does_not_claim_the_vendors_terms(self):
        vendor = flat(section(self.text, "## Vendor terms and subscription tokens"))
        self.assertIn("Each vendor sets its own terms", vendor)
        self.assertIn("has not re-checked those terms", vendor)

    def test_the_build_status_names_what_is_not_built(self):
        status = flat(section(self.text, "## Using it"))
        self.assertIn("`piv demo` runs through a Kaggle session", status)  # v2 docs rule 1: the limit, not a "not built" line


class DemoTapeTest(unittest.TestCase):
    def setUp(self):
        self.lines = DEMO_TAPE.read_text(encoding="utf-8").splitlines()

    def test_the_header_says_the_tape_is_not_recorded_and_why(self):
        head = " ".join(self.lines[:3])
        self.assertIn("Not recorded yet", head)
        self.assertIn("refused", head)

    def test_every_typed_command_is_a_real_piv_command(self):
        parser = cli.build_parser()
        typed = [line[len('Type "'):-1] for line in self.lines if line.startswith('Type "')]
        self.assertTrue(typed)
        for command in typed:
            words = shlex.split(command)
            with self.subTest(command=command):
                self.assertEqual(words[0], "piv")
                with contextlib.redirect_stderr(io.StringIO()):
                    parser.parse_args(words[1:])

    def test_each_wait_waits_for_text_the_command_prints(self):
        demo_source = (ROOT / "gh-piv" / "piv" / "demo.py").read_text(encoding="utf-8")
        waits = [re.search(r"Wait\+Screen@\S+ /(.+)/$", line).group(1) for line in self.lines if line.startswith("Wait+Screen")]
        self.assertEqual(waits, ["run links:", "deleted"])
        self.assertIn('say("run links:")', demo_source)
        self.assertIn('say(f"deleted {repo}")', demo_source)

    def test_the_output_is_the_gif_the_readme_says_it_will_be(self):
        self.assertIn("Output docs/demo.gif", self.lines)


class NamesTest(unittest.TestCase):
    """What the two new docs name must exist: each variable is read by the code, each repo file and directory is there."""

    CODE_DIRS = ("engine", ".github", "templates", "kaggle", "gh-piv", "presets")
    VARIABLE = re.compile(r"\b(?:PIVOTAL|KAGGLE|GEMINI|GROQ|OPENAI|ANTHROPIC|CLAUDE|XAI|OPENROUTER|NGROK)_[A-Z0-9_]*[A-Z0-9]\b")
    REPO_FILE = re.compile(r"`([\w./-]+\.(?:py|md|yml|json|sh|tmpl|ipynb|tape))`")
    REPO_DIR = re.compile(r"`([\w.-]+/)`")

    def setUp(self):
        self.docs = {path: path.read_text(encoding="utf-8") for path in (SECURITY, FAQ)}

    def test_every_variable_or_secret_the_new_docs_name_is_read_by_the_code(self):
        code = "\n".join(path.read_text(encoding="utf-8", errors="replace")
                         for name in self.CODE_DIRS for path in (ROOT / name).rglob("*") if path.is_file())
        named = {name for text in self.docs.values() for name in self.VARIABLE.findall(text)}
        self.assertTrue(named)
        for name in sorted(named):
            with self.subTest(name=name):
                self.assertIn(name, code, f"a doc names {name}, which the code never reads")

    def test_every_repo_file_and_directory_the_new_docs_name_exists(self):
        for path, text in self.docs.items():
            for token in self.REPO_FILE.findall(text):
                if token.endswith("workflows/pivotal.yml"):
                    continue  # the caller file in YOUR repo, not one of ours
                with self.subTest(file=path.name, token=token):
                    self.assertTrue((ROOT / token).is_file(), f"{path.name} names {token}, which is not in the repo")
            for token in self.REPO_DIR.findall(text):
                with self.subTest(file=path.name, token=token):
                    self.assertTrue((ROOT / token).is_dir(), f"{path.name} names {token}, which is not in the repo")


class RepoDocsTest(unittest.TestCase):
    def test_every_markdown_file_in_the_repo_passes_doccheck(self):
        out = io.StringIO()
        self.assertEqual(doccheck.check(ROOT, out), 0, out.getvalue())

    def test_every_issue_template_is_valid_yaml(self):  # a form that does not parse is a form that cannot be used
        import yaml
        for path in sorted(ISSUE_TEMPLATES.glob("*.{yml,yaml}")):
            with self.subTest(file=path.name):
                self.assertIsInstance(yaml.safe_load(path.read_text(encoding="utf-8")), (dict, list), path.name)


KAGGLE_SPEC = "pi:kaggle/qwen3.6-35b-a3b"


def secret_env(with_kaggle_key: bool) -> dict[str, str]:
    """Every door's secret set to a stand-in, and PIVOTAL_KAGGLE_KEY set or not."""
    env = {name: "x" for names in route.DOOR_SECRETS.values() for name in names if name != "PIVOTAL_KAGGLE_KEY"}
    if with_kaggle_key:
        env["PIVOTAL_KAGGLE_KEY"] = "k" * 8
    return env


def route_strictness(source: str) -> list[bool]:
    """For each route.route call in the source, whether it passes strict_first=True."""
    flags = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "route.route":
            strict = {kw.arg: kw.value for kw in node.keywords}.get("strict_first")
            flags.append(isinstance(strict, ast.Constant) and strict.value is True)
    return flags


class ShippedRouteTest(unittest.TestCase):
    """The docs' claims about the build's first entry, run through route.route with strict_first=True as engine/buildjob.py
    calls it (fix round 1, I-1): without PIVOTAL_KAGGLE_KEY the run is red at once; with it, the build falls back only when
    the endpoint is down or refuses the key."""

    def test_buildjob_passes_strict_first_to_its_one_route_call(self):  # fix round 2, S-d: the call these claims assume
        self.assertEqual(route_strictness((ROOT / "engine" / "buildjob.py").read_text(encoding="utf-8")), [True])

    def test_a_build_route_without_strict_first_is_named(self):  # fix round 2, S-d: the mutant
        self.assertEqual(route_strictness("chosen = route.route(entries, probe, strict_first=False)"), [False])
        self.assertEqual(route_strictness("chosen = route.route(entries, probe)"), [False])

    # claude-plus-free was removed from presets/ (open models first). Its build tier stays here as a fixture: the route
    # rule it tests (a Kaggle first entry, then a Claude fallback) still exists, and no shipped preset has that shape now.
    FIXTURES = {"claude-plus-free": {"name": "claude-plus-free", "kaggle": {"model": "qwen3.6-35b-a3b"},
                                     "tiers": {"build": ["pi:kaggle/qwen3.6-35b-a3b", "claude:anthropic/sonnet"],
                                               "review": ["claude:anthropic/sonnet", "pi:kaggle/qwen3.6-35b-a3b"]}}}

    def build_chain(self, name: str) -> list:
        if name in self.FIXTURES:
            return route.chain(route.parse_preset(self.FIXTURES[name]).tiers["build"])
        return route.chain(route.load_preset(ROOT / "presets" / f"{name}.json").tiers["build"])

    def test_without_the_kaggle_key_the_first_build_entry_is_red_and_names_the_secret(self):
        # recommended too (fix round 1, S8): a missing PIVOTAL_KAGGLE_KEY ends its build red and never reaches Gemini.
        for name in ("free-kaggle", "claude-plus-free", "recommended"):
            with self.subTest(preset=name):
                result = route.route(self.build_chain(name), route.make_probe(secret_env(False)), strict_first=True)
                self.assertEqual(result.status, "red")
                self.assertIn("PIVOTAL_KAGGLE_KEY", result.outcome)
                self.assertEqual(result.fell_back, (), "a red first entry falls back to nothing")

    def test_with_the_key_and_the_endpoint_up_the_build_runs_on_kaggle(self):
        for name in ("free-kaggle", "claude-plus-free"):
            with self.subTest(preset=name):
                result = route.route(self.build_chain(name), route.make_probe(secret_env(True)), strict_first=True)
                self.assertEqual(result.outcome, f"ok: {KAGGLE_SPEC}")

    def test_with_the_key_a_down_endpoint_falls_back_only_where_a_claude_entry_follows(self):
        down = frozenset({KAGGLE_SPEC})
        free = route.route(self.build_chain("free-kaggle"), route.make_probe(secret_env(True), down=down), strict_first=True)
        self.assertEqual(free.outcome, "failed: no_route", "free-kaggle has no build entry after the Kaggle one")
        claude = route.route(self.build_chain("claude-plus-free"), route.make_probe(secret_env(True), down=down), strict_first=True)
        self.assertEqual(claude.outcome, "ok: claude:anthropic/sonnet")
        self.assertEqual([item.as_dict() for item in claude.fell_back],
                         [{"from": KAGGLE_SPEC, "to": "claude:anthropic/sonnet", "reason": "endpoint down"}])
        # fix round 1: recommended's Gemini build is the fallback, and only when the endpoint is down (the summary says so).
        recommended = route.route(self.build_chain("recommended"), route.make_probe(secret_env(True), down=down), strict_first=True)
        self.assertEqual(recommended.outcome, "ok: pi:google/gemini-3.6-flash")


# Names outside command syntax, and #fragments (fix round 1, I-5 and Z). A backticked name is checked against the code's own
# tables; a heading's #fragment must be the GitHub anchor of a heading in its file.

# The test seams: named by test/ only (fix round 2, S-d), never by a user doc.
SEAM_NAMES = frozenset({"PIV_GH", "PIV_KAGGLE", "PIVOTAL_TEST_JOBS", "PIVOTAL_TEST_TIMEOUT"})
EXAMPLE_LABELS = frozenset({"pivotal:api-only", "pivotal:custom"})  # the deliberate examples of a custom label
# The engine repo constant the own-model recipe (EXAMPLES.md) tells you to repoint (gh-piv/piv/init.py).
CODE_NAMES = frozenset({"ENGINE_REPO"})
PATH_WORD = re.compile(r"[^\s'\"`$()\[\]{};,=|&]+")  # a word of a command, a line or a span; a path is one word (a placeholder's <> stay)
EXTENSION = re.compile(r"\.[A-Za-z0-9]+$")  # a dot and letters or digits to the end of the word
VARIABLE_WORD = re.compile(r"PIV(?:OTAL)?_[A-Z][A-Z_]*")  # a variable named anywhere in a fenced line, not only in a span
USER_REPO_PATHS = frozenset({".github/workflows/pivotal.yml"})  # piv init writes this into the user's repo, not this one
VARIABLE_NAME = re.compile(r"PIV(?:OTAL)?_[A-Z][A-Z_]*")
LABEL_NAME = re.compile(r"pivotal:[a-z][a-z-]*")
COMMAND_NAME = re.compile(r"/pivotal(?: [a-z]+)+")
KEBAB_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
CODE_SPAN = re.compile(r"`([^`\n]+)`")
LINK_TARGET = re.compile(r"\]\(\s*<?([^)\s>]*)")


def prose_lines(text: str) -> list[tuple[int, str]]:
    """(number, line) of each line outside a code fence."""
    lines, inside = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            inside = not inside
        elif not inside:
            lines.append((number, line))
    return lines


def fenced_lines(text: str) -> list[tuple[int, str]]:
    """(number, line) of each line inside a code fence."""
    lines, inside = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            inside = not inside
        elif inside:
            lines.append((number, line))
    return lines


def path_words(text: str) -> list[str]:
    """Each word that looks like a file: a "/" and an extension. A `:line` suffix is dropped, so `file.py:21` names file.py."""
    found = []
    for word in PATH_WORD.findall(text):
        word = re.sub(r":\d+$", "", word)
        if "/" in word and "://" not in word and EXTENSION.search(word):
            found.append(word)
    return found


def variable_names() -> set[str]:
    return set(init.VARIABLES) | workflow_names(r"\bvars\.(PIVOTAL_[A-Z_]+)")


def secret_names() -> set[str]:
    return set(init.SECRETS) | workflow_names(r"\bsecrets\.([A-Z_]+)")


def input_names() -> set[str]:
    return (called_names("factory.yml", "    inputs:\n", "    secrets:\n")
            | called_names("land.yml", "    inputs:\n", "    outputs:\n")
            | called_names("land.yml", "    outputs:\n", "\npermissions:"))


def label_names() -> set[str]:
    return {label for label, _colour, _text in init.LABELS}


def preset_names() -> set[str]:
    return {path.stem for path in (ROOT / "presets").glob("*.json")}


def line_names() -> set[str]:
    return {path.stem for path in (ROOT / "lines").glob("*.json")}


def comment_commands() -> set[str]:
    words = re.search(r"\(([a-z|]+)\)", trust.COMMAND.pattern).group(1).split("|")
    return {f"/pivotal {word}" for word in words} | {trust.EXPLICIT_TRUST}


def workflow_names(pattern: str) -> set[str]:
    """The names one capture group of ``pattern`` finds in each workflow file and in the caller template."""
    names = set()
    # The Kaggle setup template is the starter's workflow: its secrets and variables are the ones the starter's docs name.
    for path in [*sorted((ROOT / ".github" / "workflows").glob("*.yml")), ROOT / "templates" / "caller.yml",
                 ROOT / "templates" / "kaggle-setup.yml"]:
        names |= set(re.findall(pattern, path.read_text(encoding="utf-8")))
    return names


def called_names(file: str, start: str, end: str) -> set[str]:
    """The input or output names (six spaces, one colon) of one block of a reusable workflow's ``workflow_call``."""
    text = (ROOT / ".github" / "workflows" / file).read_text(encoding="utf-8")
    block = text.split(start, 1)[1].split(end, 1)[0]
    return set(re.findall(r"^      ([a-z_]+):\n", block, re.MULTILINE))


def allowed_names(path: Path | None) -> frozenset[str]:
    """The names a file may show beyond the code's variables and secrets: the test seams in test/, the engine constant in EXAMPLES.md."""
    if path is None:
        return frozenset()
    names = set()
    if path.resolve().is_relative_to(ROOT / "test"):
        names |= SEAM_NAMES
    if path.name == "EXAMPLES.md":
        names |= CODE_NAMES
    if path.name == "WALKTHROUGH.md":
        names.add("PIVOTAL_FLEET_TOKEN")  # the fleet repo's secret: templates/fleet.yml reads it, piv fleet setup writes it
    return frozenset(names)


def path_problem(span: str) -> str:
    """Why a path-like code span names no file of this repository, or "" when it does or is not checked here."""
    if span.startswith("~/") or "<" in span or span in USER_REPO_PATHS:  # the user's home, a placeholder, the user's own repo
        return ""
    if "*" in span:
        return "" if list(ROOT.glob(span)) else f"`{span}` matches no file"
    return "" if (ROOT / span).exists() else f"`{span}` names no file in the repository"


def name_problems(text: str, path: Path | None = None) -> list[str]:
    """Each backticked name outside a command that the code does not have, each heading that names an unknown preset, and each
    variable or path in a fenced line (a command, fix round 2, S-d) that the code or the repo does not have."""
    problems = []
    variables = variable_names() | secret_names() | allowed_names(path)
    labels = label_names() | EXAMPLE_LABELS
    commands = comment_commands()
    for number, line in prose_lines(text):
        for span in CODE_SPAN.findall(line):
            if VARIABLE_NAME.fullmatch(span) and span not in variables:
                problems.append(f"{number}: `{span}` is not a variable or secret the code has")
            elif LABEL_NAME.fullmatch(span) and span not in labels:
                problems.append(f"{number}: `{span}` is not a label the code has")
            elif COMMAND_NAME.fullmatch(span) and span not in commands:
                problems.append(f"{number}: `{span}` is not a comment command the code has")
            for word in path_words(span):
                if path_problem(word):
                    problems.append(f"{number}: {path_problem(word)}")
            if line.startswith("#") and KEBAB_NAME.fullmatch(span) and span not in preset_names():
                problems.append(f"{number}: the heading names `{span}`, which is not a shipped preset")
    for number, line in fenced_lines(text):
        for name in VARIABLE_WORD.findall(line):
            if name not in variables:
                problems.append(f"{number}: `{name}` is not a variable or secret the code has")
        for word in path_words(line):
            if path_problem(word):
                problems.append(f"{number}: {path_problem(word)}")
    return problems


def github_slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation out (letters, digits, hyphen and underscore stay), spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def anchors(text: str) -> set[str]:
    """The anchors of a file's headings. A repeated heading gets -1, -2 and so on, as GitHub numbers them."""
    seen, found = {}, set()
    for _number, line in prose_lines(text):
        heading = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
        if heading:
            slug = github_slug(heading.group(1))
            count = seen.get(slug, 0)
            found.add(slug if count == 0 else f"{slug}-{count}")
            seen[slug] = count + 1
    return found


def fragment_problems(path: Path) -> list[str]:
    """Each link in the file whose #fragment names no heading of its target (a Markdown file, or the file itself)."""
    problems, text = [], path.read_text(encoding="utf-8")
    for number, line in prose_lines(text):
        for target in LINK_TARGET.findall(CODE_SPAN.sub(" ", line)):
            file_part, _, fragment = target.partition("#")
            if not fragment or re.match(r"[a-z]+:", target):
                continue
            dest = path if file_part == "" else path.parent / file_part
            if dest.suffix != ".md" or not dest.is_file():
                continue  # a missing file is doccheck's problem
            if fragment not in anchors(dest.read_text(encoding="utf-8")):
                problems.append(f"{number}: #{fragment} is not a heading of {dest.relative_to(ROOT)}")
    return problems


class NamesAndFragmentsTest(unittest.TestCase):
    def test_every_backticked_name_outside_a_command_is_one_the_code_has(self):  # I-5
        for path in DOCS:
            with self.subTest(file=path.name):
                self.assertEqual(name_problems(path.read_text(encoding="utf-8"), path), [])

    def test_every_fragment_names_a_heading_of_its_file(self):  # Z
        for path in DOCS:
            with self.subTest(file=path.name):
                self.assertEqual(fragment_problems(path), [])

    def test_github_anchors_follow_the_slug_rules(self):
        self.assertEqual(github_slug("7. Land it"), "7-land-it")
        self.assertEqual(github_slug("### `piv preset`, and `piv preset check`".lstrip("# ")), "piv-preset-and-piv-preset-check")
        self.assertEqual(github_slug("Your own line, preset or model"), "your-own-line-preset-or-model")
        self.assertTrue(hasattr(init, "ENGINE_REPO"), "CODE_NAMES names a constant init.py no longer has")
        self.assertEqual(anchors("# A\n## A\n```\n# not a heading\n```\n"), {"a", "a-1"})

    def test_a_name_that_the_code_does_not_have_is_named(self):
        self.assertEqual(len(name_problems("Set `PIVOTAL_PRESET_JSONS` first.\n")), 1)
        self.assertEqual(name_problems("Set `PIVOTAL_PRESET_JSON` first.\n"), [])
        self.assertEqual(len(name_problems("Run `/pivotal halt`.\n")), 1)
        self.assertEqual(len(name_problems("Label `pivotal:mirrored`.\n")), 1)
        self.assertEqual(len(name_problems("## Six with `claude-plus-fre`\n")), 1)
        self.assertEqual(len(name_problems("See `engine/hil.py`.\n")), 1)
        self.assertEqual(name_problems("See `engine/hill.py` and `pivotal:api-only`.\n"), [])

    def test_a_fenced_variable_or_path_the_code_does_not_have_is_named(self):  # fix round 2, S-d
        self.assertEqual(len(name_problems("```bash\ngh variable set PIVOTAL_RUNNER_PUBLC --body x\n```\n")), 1)
        self.assertEqual(len(name_problems('```bash\nPIVOTAL_PRESET_JSONS="$(cat my-mix.json)"\n```\n')), 1)
        self.assertEqual(len(name_problems("```bash\npython3 kaggle/rendr.py\n```\n")), 1)
        self.assertEqual(name_problems("```bash\ngh variable set PIVOTAL_LEVEL --body ask\npython3 kaggle/render.py\n```\n"), [])

    def test_a_path_span_with_a_line_number_or_an_unknown_extension_is_checked(self):  # fix round 2, S-d
        self.assertEqual(len(name_problems("See `gh-piv/piv/initt.py:21`.\n")), 1)
        self.assertEqual(len(name_problems("See `engine/buildjob.pyy`.\n")), 1)
        self.assertEqual(name_problems("See `engine/buildjob.py:21` and `kaggle/render.py`.\n"), [])

    def test_a_seam_or_code_name_is_accepted_only_where_its_scope_allows_it(self):  # fix round 2, S-d
        self.assertEqual(len(name_problems("Set `PIVOTAL_TEST_JOBS` to pick the level.\n", README)), 1)
        self.assertEqual(name_problems("Set `PIVOTAL_TEST_JOBS` to pick the shards.\n", ROOT / "test" / "notes.md"), [])
        self.assertEqual(len(name_problems("Set `PIV_GH` first.\n", README)), 1)
        self.assertEqual(name_problems("Set `PIV_GH` first.\n", ROOT / "test" / "notes.md"), [])


# Fix round 2 (I-1): `piv level REPO LEVEL` is a setter (gh-piv/piv/var.py `level`), so no docs sentence may present it as a
# check. The sentence that introduces a command is the words after the last sentence end, in its paragraph; a fenced command
# takes the paragraph above its fence, which may be separated from the fence by a blank line.
LEVEL_COMMAND = re.compile(r"\bpiv level\b")
CHECK_WORDS = re.compile(r"\b(?:check|checks|checking|see|look at)\b", re.IGNORECASE)
SENTENCE_END = re.compile(r"[.!?;:](?=\s|$)")


def introducing_sentence(text: str) -> str:
    """The last sentence of the text, with its final punctuation dropped."""
    return SENTENCE_END.split(text.rstrip(" \t\n:."))[-1]


def level_checks(text: str) -> list[str]:
    """Each `piv level` command that its introducing sentence presents as a check (check, see, look at)."""
    found, paragraph, introducer, fenced = [], [], "", False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            if not fenced and paragraph:
                introducer, paragraph = "\n".join(paragraph), []
            fenced = not fenced
        elif fenced:
            if LEVEL_COMMAND.search(line) and CHECK_WORDS.search(introducing_sentence(introducer)):
                found.append(f"{number}: {line.strip()}")
        elif not line.strip():
            if paragraph:
                introducer, paragraph = "\n".join(paragraph), []
        else:
            for match in LEVEL_COMMAND.finditer(line):
                before = "\n".join([*paragraph, line[:match.start()]])
                if CHECK_WORDS.search(introducing_sentence(before)):
                    found.append(f"{number}: {line.strip()}")
            paragraph.append(line)
    return found


class LevelCommandIsNotACheckTest(unittest.TestCase):
    def test_no_docs_sentence_presents_a_level_command_as_a_check(self):  # fix round 2, I-1
        for path in DOCS:
            with self.subTest(file=path.name):
                self.assertEqual(level_checks(path.read_text(encoding="utf-8")), [])

    def test_the_old_demo_text_that_called_a_setter_a_check_is_named(self):  # fix round 2, I-1: the mutant
        old = ("Nothing to run once set up. A push to the default branch that makes `CI` fail starts the run. You can check the level and\n"
               "the watchdog at any time:\n\n```bash\npiv level you/my-app prepare\npiv digest --repo you/my-app\n```\n")
        self.assertEqual(len(level_checks(old)), 1)

    def test_a_level_command_after_see_or_look_at_is_named_and_one_after_a_sentence_end_is_not(self):
        self.assertEqual(len(level_checks("To see the state, run `piv level you/my-app watch`.\n")), 1)
        self.assertEqual(len(level_checks("Look at it:\n\n```bash\npiv level you/my-app ask\n```\n")), 1)
        self.assertEqual(level_checks("Check the digest. Then set it with `piv level you/my-app watch`.\n"), [])
        self.assertEqual(level_checks("You can check the level with:\n\n```bash\npiv doctor you/my-app\n```\n"), [])


# Fix round 2 (I-2): an event's title never reaches the agent. A link run gets the fixed title and the run link (lines.link_request),
# and the issue shows "Event: " and at most 60 characters of the title (ack.read_incident, ack.NAME_MAX). Each sentence that said
# the run reads the title, or that the title should say what happened, is gone.
TITLE_SENTENCE = ("The title is shown on the issue, up to its first 60 characters. The run does not read it: a link run gets a "
                  "fixed title and the run link, never the alert's text.")
OLD_TITLE_SENTENCES = ("so the title is what the run sees", "The title and the link are all the run sees",
                       "The title and link are all the issue carries", "so the title should say what happened")


class IncidentTitleTest(unittest.TestCase):
    def test_the_demos_and_recipes_say_the_title_is_shown_and_the_run_does_not_read_it(self):  # fix round 2, I-2
        for path in (EXAMPLES,):
            with self.subTest(file=path.name):
                self.assertIn(TITLE_SENTENCE, flat(path.read_text(encoding="utf-8")))

    def test_no_doc_says_the_run_reads_the_event_title_or_that_the_title_should_say_what_happened(self):  # fix round 2, I-2
        for path in DOCS:
            text = flat(path.read_text(encoding="utf-8"))
            for old in OLD_TITLE_SENTENCES:
                with self.subTest(file=path.name, sentence=old):
                    self.assertNotIn(old, text)


# One request is one slice: the plan job turns the request into one slice, checked against the slice rules, and hands it on.
# The preset grammar has no plan tier (engine/route.py TIERS), so a preset that names one is refused, and no guide says otherwise.
OLD_PLAN_SENTENCES = ("splits the task into slices", "is split by plan only when it has no score",
                      "the plan falls back to a single slice, and the report says so", "the plan falls back to one slice, with a `fell_back:` line")


class OneSliceTest(unittest.TestCase):
    def test_every_guide_says_one_request_is_one_slice(self):
        for path in (QUICKSTART, EXAMPLES):  # the README no longer names the slice rule
            with self.subTest(file=path.name):
                self.assertIn("one slice", flat(path.read_text(encoding="utf-8")).lower())

    def test_no_guide_says_the_plan_job_splits_or_names_a_tier_that_is_gone(self):
        for path in DOCS:
            text = flat(path.read_text(encoding="utf-8"))
            for old in OLD_PLAN_SENTENCES + ("plan tier", "plan-tier"):
                with self.subTest(file=path.name, sentence=old):
                    self.assertNotIn(old, text.lower())


# Fix round 2 (S-b): the quiet lines the guides quote are the ones the code prints. ack and plan write the first (job.read_start);
# the report job writes the second (engine/report.py, when its QUIET is true). A quiet run starts nothing.
QUIET_INCIDENT = "quiet: the level is ask, which starts no incident"
QUIET_EVENT = "quiet: the level is ask, which starts no event"
QUIET_REPORT = "quiet: ack found the level starts no run of this kind"


class QuietLineTest(unittest.TestCase):
    def test_the_quiet_lines_the_code_prints_are_the_ones_the_guides_quote(self):  # fix round 2, S-b
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(engine_job.read_start("ask", "npm test", "incident"))
            self.assertIsNone(engine_job.read_start("ask", "npm test", "event"))
        self.assertEqual(err.getvalue().splitlines(), [QUIET_INCIDENT, QUIET_EVENT])
        err = io.StringIO()
        env = {"GH_REPO": "you/my-app", "KIND": "incident", "TRUSTED": "true", "QUIET": "true", "ENGINE_SHA": "a" * 40}
        with contextlib.redirect_stderr(err):
            self.assertEqual(report_job.report(env), 0)
        self.assertEqual(err.getvalue().splitlines(), [QUIET_REPORT])

    def test_the_examples_quote_both_the_ack_line_and_the_report_line_and_the_event_line(self):  # fix round 2, S-b
        examples = flat(EXAMPLES.read_text(encoding="utf-8"))
        self.assertIn(f"`{QUIET_INCIDENT}`", examples)
        self.assertIn(f"`{QUIET_REPORT}`", examples)
        self.assertNotIn("and nothing else", examples.split(QUIET_INCIDENT, 1)[1].split(".", 1)[0])
        self.assertIn(f"`{QUIET_EVENT}`", examples)
        self.assertNotIn("the log says the event starts no run", examples)


# The release rule (CONTRIBUTING.md, the FAQ and SECURITY.md): a published tag is immutable, a fix is a new tag on top of
# the history, and the caller pins a commit because a reused workflow runs the pinned code only. Each phrase the tests below
# require is a fact the code has: `--release` and `--update` are piv init's flags (gh-piv/piv/cli.py, init.resolve_release,
# init.plan_caller), the pin line is doctor.caller's and doctor.pin compares it with the latest release, and `piv upgrade`
# is a subcommand that moves many callers at once (gh-piv/piv/upgrade.py, and the line it prints per repo).

CONTRIBUTING = ROOT / "CONTRIBUTING.md"
PIN_QUESTION = "What does pinned mean? Why a commit?"


def release_rule_problems(text: str) -> list[str]:
    """Why a "Releases and pins" section does not state the rule, or [] when it states all of it."""
    flat_text = flat(text)
    problems = []
    for phrase in (
        "A published tag is immutable",
        "never moved, deleted or force-pushed",
        "A fix ships as a new tag on top of the history",
        "before anyone else pins",
        "`piv init REPO --release v2`",
        "`piv init REPO --check 'your check command' --update`",
        "`piv upgrade --owner OWNER`",
        "`refused: <why>`",
    ):
        if phrase not in flat_text:
            problems.append(f"the section does not say: {phrase}")
    unknown = sorted(word for word in PIV_WORDS.findall(text) if word not in subcommands())
    if unknown:
        problems.append("the section names piv subcommands that do not exist: " + ", ".join(unknown))
    return problems


def pin_answer_problems(answer: str) -> list[str]:
    """Why the FAQ's pin answer does not say what a pin is and why it is a commit, or [] when it does."""
    flat_answer = flat(answer)
    problems = []
    for phrase in (
        "names one commit, not a tag",
        "40-character commit SHA",
        "a reused workflow runs the pinned code only",
        "ref not found",
        "`--release` also takes a commit SHA",
        "`piv upgrade --owner you`",
    ):
        if phrase not in flat_answer:
            problems.append(f"the answer does not say: {phrase}")
    unknown = sorted(word for word in PIV_WORDS.findall(answer) if word not in subcommands())
    if unknown:
        problems.append("the answer names piv subcommands that do not exist: " + ", ".join(unknown))
    return problems


class ReleasesAndPinsTest(unittest.TestCase):
    """The release rule in the three docs: CONTRIBUTING.md's "Releases and pins", the FAQ's pin question, and the SECURITY.md
    line on why the caller pins a commit. Each phrase is tied to the code the docs describe."""

    RULE_PHRASES = (
        "A published tag is immutable",
        "never moved, deleted or force-pushed",
        "A fix ships as a new tag on top of the history",
        "before anyone else pins",
        "`piv init REPO --release v2`",
        "`piv init REPO --check 'your check command' --update`",
        "`piv upgrade --owner OWNER`",
        "`refused: <why>`",
    )
    ANSWER_PHRASES = (
        "names one commit, not a tag",
        "40-character commit SHA",
        "a reused workflow runs the pinned code only",
        "ref not found",
        "`--release` also takes a commit SHA",
        "`piv upgrade --owner you`",
    )

    def setUp(self):
        self.rules = section(CONTRIBUTING.read_text(encoding="utf-8"), "## Releases and pins")
        self.answer = faq_answer(FAQ.read_text(encoding="utf-8"), PIN_QUESTION)
        self.security = flat(SECURITY.read_text(encoding="utf-8"))

    def test_the_contributing_section_states_the_release_rule(self):
        self.assertEqual(release_rule_problems(self.rules), [])

    def test_a_mutant_that_drops_any_one_phrase_of_the_rule_is_named(self):  # the mutant each phrase is checked with
        for phrase in self.RULE_PHRASES:
            with self.subTest(dropped=phrase):
                mutant = flat(self.rules).replace(phrase, "something else")
                problems = release_rule_problems(mutant)
                self.assertTrue(any(phrase in problem for problem in problems), problems)

    def test_the_faq_answers_what_pinned_means_and_why_a_commit(self):
        self.assertEqual(pin_answer_problems(self.answer), [])

    def test_a_mutant_that_drops_any_one_phrase_of_the_pin_answer_is_named(self):
        for phrase in self.ANSWER_PHRASES:
            with self.subTest(dropped=phrase):
                mutant = self.answer.replace(phrase, "something else")
                problems = pin_answer_problems(mutant)
                self.assertTrue(any(phrase in problem for problem in problems), problems)

    def test_the_security_line_says_why_the_caller_pins_a_commit(self):
        self.assertIn("a reused workflow runs the pinned code only", self.security)
        self.assertIn("A tag is a name that can move, so it is not a pin", self.security)
        self.assertIn("the `--release` flag of `piv init` resolves the tag or commit it names to the commit", self.security)

    def test_the_two_flags_the_docs_name_are_init_s_own(self):
        # --release (a tag or a commit, resolved to the commit by init.resolve_release) and --update (init.plan_caller)
        # are the two flags the three docs name, so neither is invented.
        source = (ROOT / "gh-piv" / "piv" / "cli.py").read_text(encoding="utf-8")
        for flag in ("--release", "--update"):
            with self.subTest(flag=flag):
                self.assertIn(f'add_argument("{flag}"', source)
        self.assertIn("A differing file needs ``--update``",
                      (ROOT / "gh-piv" / "piv" / "init.py").read_text(encoding="utf-8"))

    def test_the_doctor_pin_line_the_docs_describe_is_the_one_doctor_prints(self):
        source = (ROOT / "gh-piv" / "piv" / "doctor.py").read_text(encoding="utf-8")
        self.assertIn("pinned to {sha[:12]}", source)
        self.assertIn("first twelve", self.rules)
        self.assertIn("first twelve", self.answer)


class ReadinessDocsTest(unittest.TestCase):
    """The Quickstart's step 4 says what the two verdict lines of piv doctor mean; the lines are the ones doctor prints."""

    def test_the_quickstart_names_both_verdict_lines_and_what_a_no_names(self):  # mutant: the step 4 paragraph is dropped
        text = flat(QUICKSTART.read_text(encoding="utf-8"))
        self.assertIn("`ready for prepare: yes`", text)
        self.assertIn("`ready for land: yes`", text)
        self.assertIn("A `no` names each reason after the colon", text)
        self.assertIn("a reviewer from another vendor whose secret is set", text)

    def test_doctor_prints_the_two_lines_the_quickstart_quotes(self):  # mutant: the doctor's line is renamed
        source = (ROOT / "gh-piv" / "piv" / "doctor.py").read_text(encoding="utf-8")
        self.assertIn('say(f"ready for prepare: {prepare.text()}")', source)
        self.assertIn('say(f"ready for land: {land.text()}")', source)


UPGRADE_QUESTION = "How do I move many repos to a new release?"
UPGRADE_PHRASES = (
    "`piv upgrade --owner you`",
    "`--release v2`",
    "`current`",
    "`updated <old sha12> -> <new sha12>`",
    "`refused: <why>`",
    "exits 1",
    "keeps its fork",
)


def upgrade_answer_problems(answer: str) -> list[str]:
    """Why the FAQ's upgrade answer does not say what piv upgrade does, or [] when it does."""
    flat_answer = flat(answer)
    problems = []
    for phrase in UPGRADE_PHRASES:
        if phrase not in flat_answer:
            problems.append(f"the answer does not say: {phrase}")
    unknown = sorted(word for word in PIV_WORDS.findall(answer) if word not in subcommands())
    if unknown:
        problems.append("the answer names piv subcommands that do not exist: " + ", ".join(unknown))
    return problems


class UpgradeDocTest(unittest.TestCase):
    """piv upgrade (the release rule) where a reader looks: the many-repos recipe runs it, and the FAQ answers how to move
    many repos, with its options and the one line per repo it prints. Each phrase is tied to the code: the flags are the
    parser's, and the three lines are the ones gh-piv/piv/upgrade.py prints."""

    def setUp(self):
        self.answer = faq_answer(FAQ.read_text(encoding="utf-8"), UPGRADE_QUESTION)

    def test_the_many_repos_recipe_runs_the_upgrade_command(self):
        self.assertIn(["upgrade", "--owner", "you"], piv_commands(EXAMPLES), "the several-repos recipe does not upgrade")

    def test_the_faq_answers_how_to_move_many_repos_with_its_options_and_its_lines(self):
        self.assertEqual(upgrade_answer_problems(self.answer), [])

    def test_a_mutant_that_drops_any_one_phrase_of_the_upgrade_answer_is_named(self):
        for phrase in UPGRADE_PHRASES:
            with self.subTest(dropped=phrase):
                problems = upgrade_answer_problems(self.answer.replace(phrase, "something else"))
                self.assertTrue(any(phrase in problem for problem in problems), problems)

    def test_the_lines_the_docs_name_are_the_ones_upgrade_prints(self):
        source = (ROOT / "gh-piv" / "piv" / "upgrade.py").read_text(encoding="utf-8")
        self.assertIn('return f"piv upgrade {repo}: {state}{fork}"', source)
        self.assertIn('f"updated {pinned[:12]} -> {sha[:12]}"', source)
        self.assertIn('f"refused: {err}"', source)

    def test_the_two_flags_the_answer_names_are_the_parsers_own(self):
        source = (ROOT / "gh-piv" / "piv" / "cli.py").read_text(encoding="utf-8")
        for flag in ("--owner", "--release"):
            with self.subTest(flag=flag):
                self.assertIn(f'add_argument("{flag}"', source)
        self.assertIn("upgrade", subcommands(), "piv has no upgrade subcommand")


class PersonalKeysDocTest(unittest.TestCase):
    """The rule for your personal keys, where a reader looks: SECURITY's Secrets section (Whose keys) and the Quickstart's init
    section, which names the flags the rule uses. The names are init's own, and each flag the docs name is one the parser takes."""

    def setUp(self):
        security = SECURITY.read_text(encoding="utf-8")
        quickstart = QUICKSTART.read_text(encoding="utf-8")
        whose = security[security.index("**Whose keys.**"):]
        self.whose = whose[: whose.index("\n- ")]  # the bullet ends at the next one
        rule = quickstart[quickstart.index("Your personal keys"):]
        self.rule = rule[: rule.index("\n\n")]  # the rule is one paragraph
        self.quickstart = quickstart

    def accepts(self, flag: str) -> bool:
        words = ["init", "you/my-app", flag, *(["you"] if flag == "--mine" else [])]
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.build_parser().parse_args(words)
        except SystemExit:
            return False
        return True

    def test_whose_keys_names_each_personal_key_init_names(self):  # mutant: the bullet drops one of the four
        for name in init.PERSONAL_SECRETS:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.whose)

    def test_whose_keys_puts_the_endpoint_pair_under_the_same_rule_and_names_its_flag(self):  # mutant: the endpoint key is called not personal
        for name in ("`PIVOTAL_KAGGLE_URL`", "`PIVOTAL_KAGGLE_KEY`"):
            self.assertIn(name, self.whose)
        self.assertIn("`--allow-shared-kaggle`", self.whose)
        self.assertIn("Check Kaggle's terms yourself; these docs do not read them.", self.whose)
        self.assertIn("weekly GPU quota", self.whose)

    def test_the_flags_the_rule_names_are_the_parsers_own(self):  # mutant: a flag the docs name that the parser refuses
        flags = set(re.findall(r"`(--[a-z-]+)", self.whose + " " + self.rule))
        self.assertEqual(flags, {"--mine", "--allow-personal-keys", "--allow-shared-kaggle"}, "the rule names these three flags, and no other")
        for flag in sorted(flags):
            with self.subTest(flag=flag):
                self.assertTrue(self.accepts(flag), f"piv init refuses {flag}, which the docs name")

    def test_the_rule_in_the_quickstart_names_both_outcomes_init_prints(self):  # mutant: the skip or the warning is not described
        self.assertIn("skips them and says so", self.rule)
        self.assertIn("with a warning", self.rule)

    def test_doctor_takes_the_same_mine_flag_the_rule_names_and_the_parser_accepts_it(self):  # mutant: the docs name a doctor flag the parser refuses
        self.assertIn("`piv doctor --mine OWNER` takes the same flag", self.rule)
        with contextlib.redirect_stderr(io.StringIO()):
            args = cli.build_parser().parse_args(["doctor", "you/my-app", "--mine", "you"])
        self.assertEqual(args.mine, ["you"])

    def test_the_demo_repo_is_yours_is_said_after_step_four(self):  # mutant: the sentence moves out of step 4
        step_four = flat(section(self.quickstart, "## 4. Set the repo up for Pivotal"))
        self.assertIn("The demo repo is yours, so the keys its preset uses are set on it: the Kaggle and free model keys you export, "
                      "not your Claude token.", step_four)


ARCHITECTURE = ROOT / "docs" / "ARCHITECTURE.md"


def architecture_tables(text: str) -> tuple[dict[str, dict], dict | None]:
    """Parse both job tables from ARCHITECTURE.md's '## Factory jobs' section.
    Returns (factory_jobs, land_job)."""
    section_text = section(text, "## Factory jobs")
    lines = section_text.splitlines()
    tables = []
    current_table = []
    in_table = False
    for line in lines:
        if line.startswith("| Job |"):
            if in_table and current_table:
                tables.append(current_table)
            current_table = [line]
            in_table = True
        elif in_table and line.startswith("|---"):
            current_table.append(line)
        elif in_table and line.startswith("| "):
            current_table.append(line)
        elif in_table and not line.startswith("| "):
            if current_table:
                tables.append(current_table)
                current_table = []
            in_table = False
    if in_table and current_table:
        tables.append(current_table)
    
    def parse_table(table_lines: list[str]) -> dict[str, dict]:
        jobs = {}
        for line in table_lines[2:]:  # skip header and separator
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 6:
                job_name = cells[0].strip("`")
                jobs[job_name] = {
                    "reads": cells[1],
                    "writes": cells[2],
                    "permission": cells[3],
                    "token": cells[4],
                    "runs_code": cells[5],
                }
        return jobs
    
    factory_jobs = parse_table(tables[0]) if tables else {}
    land_job = None
    if len(tables) > 1:
        land_jobs = parse_table(tables[1])
        land_job = land_jobs.get("land")
    return factory_jobs, land_job


class ArchitectureDocTest(unittest.TestCase):
    """ARCHITECTURE.md's factory jobs table is checked against factory.yml."""

    def setUp(self):
        self.arch_text = ARCHITECTURE.read_text(encoding="utf-8")
        self.factory_text = FACTORY.read_text(encoding="utf-8")
        self.land_text = LAND_WORKFLOW.read_text(encoding="utf-8")
        self.arch_jobs, self.arch_land_job = architecture_tables(self.arch_text)
        self.factory_jobs = job_blocks(self.factory_text)
        self.land_jobs = job_blocks(self.land_text)

    def test_every_factory_job_id_in_architecture_exists_in_factory_yml(self):
        """Every job in ARCHITECTURE.md's factory table must exist in factory.yml."""
        for job in self.arch_jobs:
            with self.subTest(job=job):
                self.assertIn(job, self.factory_jobs, f"ARCHITECTURE.md names job {job} which is not in factory.yml")

    def test_every_factory_yml_job_is_named_in_architecture(self):
        """Every job in factory.yml must be named in ARCHITECTURE.md (mutant: drop one → red)."""
        for job in self.factory_jobs:
            with self.subTest(job=job):
                self.assertIn(job, self.arch_jobs, f"factory.yml has job {job} which is not in ARCHITECTURE.md")

    def test_permissions_match_factory_yml(self):
        """Every permission stated in ARCHITECTURE.md matches the job's permission in factory.yml (mutant → red)."""
        for job, arch_info in self.arch_jobs.items():
            with self.subTest(job=job):
                factory_block = self.factory_jobs[job]
                facts = job_facts(factory_block)
                self.assertIsNotNone(facts, f"factory.yml job {job} has no permissions block")
                perms, _, _ = facts
                # Parse permission string from ARCHITECTURE.md (e.g., "contents: read, issues: read")
                arch_perms = set()
                for part in arch_info["permission"].split(","):
                    part = part.strip()
                    if ":" in part:
                        k, v = part.split(":", 1)
                        arch_perms.add((k.strip(), v.strip()))
                self.assertEqual(arch_perms, perms, f"permissions mismatch for {job}: arch={arch_perms} factory={perms}")

    def test_token_in_step_matches_factory_yml(self):
        """Token in step column matches whether factory.yml has a token in a step."""
        for job, arch_info in self.arch_jobs.items():
            with self.subTest(job=job):
                factory_block = self.factory_jobs[job]
                facts = job_facts(factory_block)
                self.assertIsNotNone(facts)
                _, _, has_token = facts
                arch_has_token = "yes" in arch_info["token"].lower()
                self.assertEqual(arch_has_token, has_token, f"token in step mismatch for {job}")

    def test_runs_repo_code_matches_factory_yml(self):
        """Runs repo code column matches whether the job runs repo code or model output."""
        # Jobs that run repo code or model output: plan (baseline), build, review, gate
        runs_code_jobs = {"plan", "build", "review", "gate"}
        for job, arch_info in self.arch_jobs.items():
            with self.subTest(job=job):
                arch_runs = "yes" in arch_info["runs_code"].lower()
                expected = job in runs_code_jobs
                self.assertEqual(arch_runs, expected, f"runs repo code mismatch for {job}: arch says {arch_runs}, expected {expected}")

    def test_land_job_in_architecture_matches_land_yml(self):
        """The land job table in ARCHITECTURE.md matches land.yml."""
        self.assertIsNotNone(self.arch_land_job, "ARCHITECTURE.md has no land job table")
        land_block = self.land_jobs["land"]
        facts = job_facts(land_block)
        self.assertIsNotNone(facts)
        perms, _, has_token = facts
        arch_perms = set()
        for part in self.arch_land_job["permission"].split(","):
            part = part.strip()
            if ":" in part:
                k, v = part.split(":", 1)
                arch_perms.add((k.strip(), v.strip()))
        self.assertEqual(arch_perms, perms, f"land job permissions mismatch: arch={arch_perms} land.yml={perms}")
        arch_has_token = "yes" in self.arch_land_job["token"].lower()
        self.assertEqual(arch_has_token, has_token, "land job token in step mismatch")



# The repository's public files: the MIT LICENSE, the two issue forms and SECURITY's private reporting channel.
MIT_LICENSE = (
    "MIT License\n"
    "Copyright (c) 2026 0xctx\n"
    "\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated "
    "documentation files (the \"Software\"), to deal in the Software without restriction, including without limitation "
    "the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to "
    "permit persons to whom the Software is furnished to do so, subject to the following conditions:\n"
    "\n"
    "The above copyright notice and this permission notice shall be included in all copies or substantial portions of the "
    "Software.\n"
    "\n"
    "THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE "
    "WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR "
    "COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR "
    "OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."
)
ISSUE_FORMS = ROOT / ".github" / "ISSUE_TEMPLATE"
ISSUE_FORM_FIELDS = ("what-happened", "run-link", "reason-word")
ISSUE_FORM_KEYS = {"name", "description", "title", "labels", "projects", "assignees", "body"}


def issue_form_text_problems(text: str) -> list[str]:
    """Why a file is not an issue form this check can read, or [] when it is. The stdlib has no YAML parser and the engine
    takes no third-party package, so this reads the form's shape line by line: no tabs, top-level keys only from GitHub's
    issue-form keys, each of name, description and body present, each form field's id once, and no line naming pivotal
    (so no pivotal label)."""
    problems = []
    keys = []
    for number, line in enumerate(text.splitlines(), 1):
        if "\t" in line:
            problems.append(f"line {number} has a tab")
        if "pivotal" in line.lower():
            problems.append(f"line {number} names pivotal: {line!r}")
        if not line.strip() or line[0].isspace():
            continue
        key, sep, _value = line.partition(":")
        if not sep or key not in ISSUE_FORM_KEYS:
            problems.append(f"line {number} is not a top-level issue-form key: {line!r}")
        else:
            keys.append(key)
    for key in ("name", "description", "body"):
        if key not in keys:
            problems.append(f"no top-level {key}:")
    if len(keys) != len(set(keys)):
        problems.append("a top-level key repeats")
    ids = re.findall(r"^\s+id: (\S+)$", text, re.MULTILINE)
    for field in ISSUE_FORM_FIELDS:
        if ids.count(field) != 1:
            problems.append(f"the field {field} is not there exactly once")
    return problems


class FleetDocTest(unittest.TestCase):
    """docs/FLEET.md: the commands it names parse, its figures follow from the schedule, its links resolve (F9)."""

    FLEET_DOC = ROOT / "docs" / "FLEET.md"
    LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")

    def setUp(self):
        self.text = self.FLEET_DOC.read_text(encoding="utf-8")
        self.flat = " ".join(self.text.split())  # a phrase may wrap across a line

    def test_every_relative_link_resolves_to_a_file(self):  # mutant: a link to a page that is not there is red
        for target in self.LINK.findall(self.text):
            if "://" in target or target.startswith("#"):
                continue
            with self.subTest(link=target):
                self.assertTrue((self.FLEET_DOC.parent / target.split("#", 1)[0]).is_file(), f"{target} is not a file")

    def test_the_commands_it_names_parse_with_the_real_parser(self):  # mutant: a flag the page names but the parser lacks is red
        self.assertIn("piv fleet setup OWNER/FLEET_REPO", self.flat)
        self.assertIn("piv doctor --fleet OWNER/FLEET_REPO", self.flat)
        parser = cli.build_parser()
        parser.parse_args(["fleet", "setup", "0xctx/piv-fleet", "--every", "3h", "--public", "--update"])
        parser.parse_args(["doctor", "--fleet", "0xctx/piv-fleet"])

    def test_the_token_is_named_with_the_scopes_setup_and_doctor_print(self):  # mutant: scopes that differ from setup's are red
        for phrase in ("PIVOTAL_FLEET_TOKEN", "fine-grained", "read-only", "Metadata, Issues, Pull requests, Actions, Checks: read"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.flat)

    def test_the_minutes_it_costs_follow_from_the_default_interval(self):  # mutant: a runs-a-day figure off the schedule is red
        hours = int(fleet.DEFAULT_EVERY[:-1])
        self.assertIn(f"about {24 // hours} runs a day", self.flat)
        self.assertIn("at least 1 minute", self.flat)
        self.assertIn(f"minute {fleet.FLEET_MINUTE}", self.flat)

    def test_the_public_refusal_and_its_flag_are_named(self):  # mutant: a page that omits --public is red
        self.assertIn("refuses a public repo unless you pass `--public`", self.flat)

    def test_the_workflow_it_names_is_the_one_setup_writes(self):  # mutant: a different file name is red
        self.assertIn(fleet.FLEET_WORKFLOW_PATH, self.flat)

    def test_it_shows_no_dollar_amount(self):
        self.assertNotIn("$", self.text)


AGENT_DOC = ROOT / "docs" / "AGENT.md"
FLEET_DOC = ROOT / "docs" / "FLEET.md"
LINKS = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
AGENT_DIGEST_KEYS = ("schema", "repos_checked", "repos_unreadable", "unreadable", "note", "new_issues", "red_mains", "ready_prs",
                     "blocked", "watchdog", "runner_minutes")
AGENT_WATCHDOG_KEYS = ("no_run", "building_without_run", "queued_too_long")
AGENT_NOW_KEYS = ("schema", "repos_checked", "repos_unreadable", "unreadable", "agents_working", "ready", "landed_today", "note")


def links_to(page: Path, target: Path) -> bool:
    """Whether one relative link in PAGE resolves to TARGET (a link with a scheme or a #fragment alone is not one)."""
    for link in LINKS.findall(page.read_text(encoding="utf-8")):
        if "://" in link or link.startswith("#"):
            continue
        if (page.parent / link.split("#", 1)[0]).resolve() == target.resolve():
            return True
    return False


class AgentDocTest(unittest.TestCase):
    """docs/AGENT.md: the guide for an outside agent. Its piv commands parse, the JSON keys it names are the ones the code
    prints, every secret init sets is named as one the agent never holds, and the three pages that point to it link to it."""

    def setUp(self):
        self.text = AGENT_DOC.read_text(encoding="utf-8")
        self.flat = " ".join(self.text.split())  # a phrase may wrap across a line

    def test_the_readme_the_fleet_guide_and_the_quickstart_link_to_it(self):  # mutant: drop the link from any one of them is red
        for page in (README, FLEET_DOC, QUICKSTART):
            with self.subTest(page=page.name):
                self.assertTrue(links_to(page, AGENT_DOC), f"{page.relative_to(ROOT)} does not link to docs/AGENT.md")

    def test_every_relative_link_in_it_resolves_to_a_file(self):  # mutant: a link to a page that is not there is red
        for target in LINKS.findall(self.text):
            if "://" in target or target.startswith("#"):
                continue
            with self.subTest(link=target):
                self.assertTrue((AGENT_DOC.parent / target.split("#", 1)[0]).is_file(), f"{target} is not a file")

    def test_it_names_each_read_command_with_its_json_flag(self):  # mutant: --json dropped from a read's command block is red
        commands = piv_commands(AGENT_DOC, prose=False)  # the bash blocks only: a span in the prose does not count
        for read in ("now", "digest"):
            with self.subTest(read=read):
                self.assertTrue(any(words[:1] == [read] and "--json" in words for words in commands),
                                f"docs/AGENT.md has no bash block that runs piv {read} --json")

    def test_every_piv_command_it_names_parses_with_the_real_parser(self):  # mutant: a flag the page names but the parser lacks is red
        parser = cli.build_parser()
        for words in piv_commands(AGENT_DOC):
            if "--help" in words:
                continue
            with self.subTest(command=words):
                try:
                    with contextlib.redirect_stderr(io.StringIO()):
                        parser.parse_args(words)
                except SystemExit as stop:
                    self.fail(f"docs/AGENT.md shows a command the parser refuses (exit {stop.code}): piv {' '.join(words)}")

    def test_the_json_keys_it_names_are_the_keys_the_code_prints(self):  # mutant: a key renamed in the code or the page is red
        empty = status.Outcome(repos=[], unreadable=[],
                               items={section: [] for section in (*status.NOW_SECTIONS, *status.DIGEST_SECTIONS)})
        digest = status.digest_json(empty)
        now_keys = set(status.now_json(empty))
        for key in AGENT_DIGEST_KEYS:
            with self.subTest(document="digest", key=key):
                self.assertIn(f"`{key}`", self.text)
                self.assertIn(key, digest)
        for key in AGENT_WATCHDOG_KEYS:
            with self.subTest(document="digest watchdog", key=key):
                self.assertIn(f"`{key}`", self.text)
                self.assertIn(key, digest["watchdog"])
        for key in AGENT_NOW_KEYS:
            with self.subTest(document="now", key=key):
                self.assertIn(f"`{key}`", self.text)
                self.assertIn(key, now_keys)

    def test_the_schema_it_names_is_the_code_version(self):  # mutant: a schema number the code does not print is red
        self.assertIn(f'"schema": {status.SCHEMA}', self.flat)

    def test_every_secret_init_sets_is_named_as_one_the_agent_never_holds(self):  # mutant: a secret dropped from the list is red
        for name in init.SECRETS:
            with self.subTest(secret=name):
                self.assertIn(f"`{name}`", self.text)
        self.assertIn(f"`{init.KAGGLE_KEY}`", self.text)
        self.assertIn(f"`{init.KAGGLE_URL}`", self.text)

    def test_the_fleet_token_is_named_read_only(self):  # mutant: a write scope or a missing name is red
        self.assertIn("`PIVOTAL_FLEET_TOKEN`", self.text)
        self.assertIn("read-only", self.flat)

    def test_it_holds_no_credential_shape_and_no_email_address(self):  # mutant: a token or an address pasted in is red
        for pattern in (r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-[A-Za-z0-9]{20,}",
                        r"AKIA[0-9A-Z]{16}", r"[\w.+-]+@[\w-]+\.[\w.-]+"):
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, self.text))

    def test_it_says_no_agent_has_been_run_live(self):  # mutant: a claim of a live agent run is red
        self.assertIn("Nothing here has run with a live agent", self.flat)


class KeepWarmDocTest(unittest.TestCase):
    """The keep-warm subsection of docs/engines.md: the dispatch it names is the workflow's, the budget it states is models-up's,
    the default-branch claim is the workflow's guard, and every limit it lists on what Kaggle does is UNMEASURED (the docs sweep)."""

    HEADING = "### Keeping the kernel up ahead of a session (kaggle-keep-warm)"

    @classmethod
    def setUpClass(cls):
        cls.text = ENGINES.read_text(encoding="utf-8")
        cls.workflow = (ROOT / ".github" / "workflows" / "kaggle-keep-warm.yml").read_text(encoding="utf-8")
        start = cls.text.index(cls.HEADING)
        cls.part = cls.text[start: cls.text.index("\n### ", start + 1)]

    def test_the_documented_dispatch_is_the_workflow_and_its_one_input(self):
        self.assertIn("gh workflow run kaggle-keep-warm.yml -f model=qwen3.6-35b-a3b", self.part)
        self.assertIn("name: kaggle-keep-warm", self.workflow)
        self.assertIn("\non:\n  workflow_dispatch:\n", self.workflow)
        self.assertIsNone(re.search(r"^  (push|pull_request|schedule|issues|workflow_call|repository_dispatch|workflow_run|"
                                    r"issue_comment):", self.workflow, re.M), "no other trigger")

    def test_the_budget_it_states_is_models_ups_and_the_workflow_has_it(self):
        self.assertIn("`timeout-minutes` is 38", self.part)
        self.assertIn("`WAIT_SECONDS`", self.part)
        self.assertIn("timeout-minutes: 38", self.workflow)

    def test_the_default_branch_claim_is_the_workflows_guard_and_is_not_called_a_boundary(self):
        # The guard is a line in each branch's copy of the file: the docs say so, and do not call it a boundary.
        self.assertIn("refuses a dispatch from any branch but the default one", self.part)
        self.assertIn("a line in each branch's copy of the workflow file", self.part)
        self.assertIn("The job declares no `environment:`, so it names no GitHub Environment whose rules could limit these secrets "
                      "to the default branch", self.part)
        self.assertNotIn("from the default branch only", self.part)
        self.assertNotIn("No GitHub Environment rule limits", self.part)
        self.assertIn("declares no `environment:`, so it names no GitHub Environment", self.workflow)
        self.assertIn("Refuse a dispatch from another branch", self.workflow)
        self.assertIn("is not a boundary", self.workflow)

    def test_the_48_minute_queue_figure_is_cited_to_the_walkthrough_and_says_no_run_id_is_recorded(self):
        self.assertIn("a cold queue of about 48 minutes (docs/WALKTHROUGH.md:135), is **UNMEASURED**: no run id is recorded", self.part)
        cited = (ROOT / "docs" / "WALKTHROUGH.md").read_text(encoding="utf-8").splitlines()[135 - 1]
        self.assertIn("about 48 minutes", cited, "the cited WALKTHROUGH line holds the queue sentence")

    def test_a_later_run_is_named_as_unmeasured_not_as_finding_the_kernel_in_one_state(self):  # mutant: the old fact is red
        self.assertIn("a later run may find it queued, running or complete (UNMEASURED).", self.part)
        self.assertNotIn("a later run finds the kernel running, or still queued", self.part)

    def test_two_pushes_overlap_is_named_and_unmeasured(self):
        self.assertIn("Two pushes can overlap.", self.part)
        self.assertIn("**UNMEASURED:** whether a second push", self.part)

    def test_the_overlap_paragraph_says_what_the_fakes_check_and_cites_the_bound_domain_test(self):  # mutant: "the only test" is red
        self.assertIn("`RaceTest` in test_modelsup checks one push for two runs that look one after the other", self.part)
        self.assertIn("(kaggle/serve.ipynb.tmpl, tested at test/test_notebook.py:737)", self.part)
        self.assertNotIn("the only test of it", self.part)

    def test_the_token_is_read_only_and_only_the_checkout_takes_the_default_in_the_docs_the_workflow_or_the_changelog(self):
        # mutant: "no step is given a GitHub token" (false for the checkout's default token input) is red
        self.assertIn("The job's token is read-only (`contents: read`)", self.part)
        self.assertIn("takes it as its default `token` input", self.part)
        self.assertIn("No other step names a GitHub token", self.part)
        self.assertNotIn("no step is given a GitHub token", self.part)
        self.assertNotIn("No step is given a GitHub token", self.part)
        self.assertNotIn("holds no GitHub token", self.part)
        self.assertNotIn("has no GitHub token", self.part)
        self.assertNotIn("and no GitHub token", self.part)
        self.assertNotIn("and no GitHub token", self.workflow)
        bullet = next(line for line in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
                      if "The kaggle-keep-warm workflow starts" in line)
        self.assertIn("no other step names a GitHub token", bullet)
        self.assertNotIn("No step is given a GitHub token", bullet)
        self.assertNotIn("holds no GitHub token", bullet)

    def test_the_account_walk_is_modelsups_fall_through_set_not_the_first_slot_that_answers(self):  # mutant: the old sentence is red
        self.assertIn("With one, it tries the declared slots in order and moves on only for a fall-through reason", self.part)
        for reason in modelsup.FALL_THROUGH:
            with self.subTest(reason=reason):
                self.assertIn(f"`{reason}`", self.part)
        self.assertIn("any other reason ends the run at that slot", self.part)
        self.assertNotIn("warms the first Kaggle account slot that answers", self.part)
        self.assertNotIn("warms the account whose", self.part)

    def test_the_citations_name_the_lines_they_point_to(self):  # mutant: a moved line makes a cite point at the wrong place
        # Split on "\n" only: splitlines() also breaks at form feeds, which test_notebook.py holds, and would shift its numbers.
        walkthrough = (ROOT / "docs" / "WALKTHROUGH.md").read_text(encoding="utf-8").split("\n")
        self.assertIn("48 minutes", walkthrough[134])  # the "How long" line, moved up two by the v2 sweep
        lifecycle = (ROOT / "kaggle" / "lifecycle.py").read_text(encoding="utf-8").split("\n")
        self.assertIn("IDLE_S = 20 * 60", lifecycle[16])
        self.assertTrue(any("GET /v1/models" in line for line in lifecycle[25:28]))
        self.assertIn("(`kaggle/lifecycle.py`, lines 17 and 26-28)", self.part)
        notebook_tests = (ROOT / "test" / "test_notebook.py").read_text(encoding="utf-8").split("\n")
        self.assertIn("def test_a_bound_domain_exits_at_once", notebook_tests[736])

    def test_the_write_access_and_checkout_claims_are_marked_unmeasured(self):  # mutant: an unmarked GitHub behaviour is red
        self.assertIn("and that run would hold the Kaggle key (**UNMEASURED:** no run of this workflow has been dispatched from another "
                      "branch)", self.part)
        self.assertIn("(**UNMEASURED:** the `actions/checkout` default, not run here)", self.part)
        self.assertIn("A run waiting behind another may be replaced by the next dispatch (GitHub's documented rule; UNMEASURED "
                      "here: no run of this workflow has been dispatched).", self.workflow)

    def test_the_waited_outcome_is_named_as_another_runs_start_not_as_this_runs_push(self):  # mutant: "started or waited" is red
        self.assertNotIn("The run is green with `started` or `waited`.", self.part)
        self.assertIn("`waited` when another run started the kernel between the two looks and it answers", self.part)
        self.assertIn("It is green with `waited` if the endpoint answers in that wait.", self.part)

    def test_the_limits_on_what_kaggle_does_are_marked_unmeasured_and_there_are_three(self):
        lead, _, rest = self.part.partition("(**UNMEASURED**):")
        self.assertTrue(lead and rest, "the limits lead-in carries the UNMEASURED marker")
        limits = [line for line in rest.splitlines() if line.startswith("- ")]
        self.assertEqual(len(limits), 3, limits)
        self.assertEqual(sum(1 for line in limits if line.startswith("- Whether") or line.startswith("- Which")), 3)


class RepoHygieneTest(unittest.TestCase):
    def test_the_license_is_the_mit_text_with_the_2026_copyright_of_0xctx(self):  # mutant: a changed year, holder or clause is red
        self.assertEqual((ROOT / "LICENSE").read_text(encoding="utf-8").rstrip("\n"), MIT_LICENSE)

    def test_the_bug_and_feature_forms_parse_have_the_three_fields_and_apply_no_pivotal_label(self):  # mutant: a dropped field, a tab or a pivotal label is red
        for name in ("bug.yml", "feature.yml"):
            with self.subTest(form=name):
                self.assertEqual(issue_form_text_problems((ISSUE_FORMS / name).read_text(encoding="utf-8")), [])

    def test_the_reporting_section_names_github_private_vulnerability_reporting_and_its_advisory_path(self):  # mutant: the Advisories path dropped is red
        reporting = flat(section(SECURITY.read_text(encoding="utf-8"), "## Reporting a problem"))
        self.assertIn("GitHub's private vulnerability reporting", reporting)
        self.assertIn("Security -> Advisories -> Report a vulnerability", reporting)

def reference_output() -> str:
    """The stdout of `python3 tools/reference.py`, run from the repo root (what docs/REFERENCE.md must equal)."""
    done = subprocess.run([sys.executable, str(REFERENCE_TOOL)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise AssertionError("tools/reference.py failed: " + done.stderr)
    return done.stdout


def reference_surface_names() -> set[str]:
    """Every name the reference must show, derived from the code: subcommands, flags, variables, secrets, labels, the
    dispatch types, the preset fields and the shipped presets. A name dropped from docs/REFERENCE.md is caught here."""
    names = set(subcommands())
    for action in cli.build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            stack = list(action.choices.values())
            while stack:
                parser = stack.pop()
                for sub in parser._actions:
                    if isinstance(sub, argparse._SubParsersAction):
                        stack.extend(sub.choices.values())
                    elif sub.option_strings != ["-h", "--help"]:
                        names.update(sub.option_strings)
    names |= set(init.VARIABLES)
    names |= {"PIVOTAL_KEYLESS_CHECK", "PIVOTAL_NTFY"}  # workflow-only, listed apart from init.VARIABLES
    names |= set(init.SECRETS)
    names.add(serve.NGROK_TOKEN)  # read by serve.py, not written by init
    names |= {label for label, _colour, _text in init.LABELS}
    names |= {trust.EVENT_TYPE, trust.FIX_EVENT, trust.REGATE_EVENT}
    names |= set(route.PRESET_KEYS)
    names |= {path.stem for path in (ROOT / "presets").glob("*.json")}
    return names


class ReferenceTest(unittest.TestCase):
    """docs/REFERENCE.md is the code's own output (F9): tools/reference.py prints it, and a test keeps the file equal."""

    def test_reference_md_equals_the_tool_output(self):  # mutant: edit one flag in docs/REFERENCE.md -> red
        self.assertTrue(REFERENCE_TOOL.is_file(), "tools/reference.py is missing")
        self.assertTrue(REFERENCE.is_file(), "docs/REFERENCE.md is missing")
        self.assertEqual(REFERENCE.read_text(encoding="utf-8"), reference_output(),
                         "docs/REFERENCE.md has drifted from tools/reference.py; run `python3 tools/reference.py > docs/REFERENCE.md`.")

    def test_every_name_in_the_surface_lists_appears(self):  # mutant: drop NGROK_AUTHTOKEN from docs/REFERENCE.md -> red
        text = REFERENCE.read_text(encoding="utf-8")
        missing = sorted(name for name in reference_surface_names() if name not in text)
        self.assertEqual(missing, [], "docs/REFERENCE.md is missing these names: " + ", ".join(missing))

    def test_the_reference_names_ngrok_and_the_dispatch_types(self):  # the two names the contract calls out by hand
        text = REFERENCE.read_text(encoding="utf-8")
        self.assertIn(serve.NGROK_TOKEN, text)
        for event in (trust.EVENT_TYPE, trust.FIX_EVENT, trust.REGATE_EVENT):
            self.assertIn(event, text)



# docs/MODELS.md (the models guide) is held to the code (F9). Its agent list is pins.json's workers and unavailable, its preset
# rows are the presets', its Kaggle ids are the catalog's, and every command it shows is run here (offline, with no key set) or
# checked against the probe's own flags (live). No provider and no Kaggle endpoint is reached by this class.
MODELS_LINK = re.compile(r"\]\((?:docs/)?MODELS\.md(?:#[^)\s]*)?\)")
PIPE_ROW = re.compile(r"^\s*\|")
KERNEL_RUN = "python3 spikes/kaggle_probe_kernel.py "  # the kernel folder command (offline) and apply (read-only): checked for flags
KERNEL_HELP = ("python3", "spikes/kaggle_probe_kernel.py", "--help")  # read-only: the flags the kernel spike takes
KERNEL_APPLY_HELP = ("python3", "spikes/kaggle_probe_kernel.py", "apply", "--help")  # read-only: the flags apply takes
# (the text the guide must show, the text run, the exit code, the output lines the guide shows, and the stand-in keys the line
# needs). Every key is a stand-in: route only checks that a key is set, and the child gets no other environment.
OFFLINE = (
    ('PIVOTAL_PRESET_JSON=\'{"name":"x","tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["omp:groq/openai/gpt-oss-120b",'
     '"omp:google/gemini-3.6-flash","omp:openrouter/openai/gpt-oss-120b"]}}\' python3 -m engine.route --tier review',
     "PIVOTAL_PRESET_JSON='{\"name\":\"x\",\"tiers\":{\"build\":[\"pi:kaggle/qwen3.6-35b-a3b\"],\"review\":[\"omp:groq/openai/gpt-oss-120b\","
     "\"omp:google/gemini-3.6-flash\",\"omp:openrouter/openai/gpt-oss-120b\"]}}' python3 -m engine.route --tier review",
     1,
     ["fell_back: omp:groq/openai/gpt-oss-120b → omp:openrouter/openai/gpt-oss-120b (missing secret)",
      "fell_back: omp:openrouter/openai/gpt-oss-120b → omp:google/gemini-3.6-flash (missing secret)",
      "fell_back: omp:google/gemini-3.6-flash → no_route (missing secret)",
      "failed: no_route"], {}),
    ("python3 -m engine.route presets/free-kaggle.json --tier build", None, 1,
     ["red: first entry pi:kaggle/qwen3.6-35b-a3b has no secret: set PIVOTAL_KAGGLE_KEY"], {}),
    ("python3 spikes/kaggle_probe_kernel.py apply result.json", None, 2, ["refused: the result file is not there"], {}),
    ("python3 spikes/probe_table.py result.json", None, 2, ["refused: the result file is not there"], {}),
    ("python3 -m engine.route presets/free-kaggle.json --check", None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ('python3 -m engine.route presets/free-kaggle.json --tier review --builder "omp:google/gemini-3.6-flash"', None, 0,
     ["ok: omp:groq/openai/gpt-oss-120b"], {"GROQ_API_KEY": "stand-in"}),
    ("piv preset check free-kaggle", "python3 gh-piv/gh-piv preset check free-kaggle", 1,
     ["failed: pi:kaggle/qwen3.6-35b-a3b: missing secret (set PIVOTAL_KAGGLE_KEY)",
      "failed: omp:groq/openai/gpt-oss-120b: missing secret (set GROQ_API_KEY)",
      "failed: omp:google/gemini-3.6-flash: missing secret (set GEMINI_API_KEY)",
      "failed: omp:google/gemini-3-flash-preview: missing secret (set GEMINI_API_KEY)",
      "failed: omp:openrouter/google/gemini-3-flash-preview: missing secret (set OPENROUTER_API_KEY)",
      "failed: preset free-kaggle: 5 entries did not pass"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"x","tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["omp:openrouter/qwen/qwen3.6-35b-a3b"]}}\' '
     'python3 -m engine.route --check', None, 1,
     ["failed: no review entry outside alibaba for pi:kaggle/qwen3.6-35b-a3b"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"my-claude","tiers":{"build":["claude:anthropic/sonnet"],"review":["omp:google/gemini-3.6-flash"]}}\' '
     'python3 -m engine.route --check', None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"my-kaggle","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],'
     '"review":["omp:groq/openai/gpt-oss-120b"]}}\' python3 -m engine.route --check', None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"my-google","tiers":{"build":["pi:google/gemini-3.6-flash"],"review":["omp:openrouter/deepseek/deepseek-v4-flash"]}}\' '
     'python3 -m engine.route --check', None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"my-omp-kaggle","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["omp:kaggle/qwen3.6-35b-a3b"],'
     '"review":["omp:groq/openai/gpt-oss-120b"]}}\' python3 -m engine.route --check', None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"my-codex","tiers":{"build":["codex:openai/gpt-5"],"review":["omp:google/gemini-3.6-flash"]}}\' '
     'python3 -m engine.route --check', None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"x","tiers":{"build":["agy:google/gemini-3.8-flash"],"review":["omp:groq/openai/gpt-oss-120b"]}}\' '
     'python3 -m engine.route --check', None, 1,
     ["failed: bad preset: unknown worker 'agy' in 'agy:google/gemini-3.8-flash'"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"x","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/gemma-4-26b-a4b"],'
     '"review":["omp:groq/openai/gpt-oss-120b"]}}\' python3 -m engine.route --check', None, 1,
     ["failed: bad preset: pi:kaggle/gemma-4-26b-a4b is not the preset's kaggle.model 'qwen3.6-35b-a3b'"], {}),
    ('PIVOTAL_PRESET_JSON=\'{"name":"my-new-model","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],'
     '"review":["omp:groq/openai/gpt-oss-120b"]}}\' python3 -m engine.route --check', None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ("python3 -m engine.route presets/free-api.json --check", None, 0,
     ["ok: every build entry has a review entry from another vendor"], {}),
    ("python3 kaggle/render.py --model qwen3.6-35b-a3b > serve.ipynb", None, 0, None, {}),
    ("python3 kaggle/render.py --model mellum-2.1-12b-a2.5b-thinking", None, 2,
     ["render: mellum-2.1-12b-a2.5b-thinking is not in the catalog's candidates (gemma-4-26b-a4b, qwen3.6-35b-a3b, qwen3.8-27b)"], {}),
    ("python3 kaggle/render.py --duo my-duo", None, 2,
     ["render: my-duo is not in the catalog's duo records"], {}),
)


def guide_run(command: str, run: str | None, extra: dict) -> tuple[int, str, str]:
    """Run one guide command as typed (its leading NAME=value settings become the environment, a `> file` is read from stdout).
    The environment is PATH and HOME plus the stand-in keys, so no key of the user's reaches it."""
    words = shlex.split(run or command)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"), **extra}
    while words and re.fullmatch(r"[A-Z_][A-Z0-9_]*=.*", words[0]):
        name, _, value = words.pop(0).partition("=")
        env[name] = value
    if ">" in words:
        words = words[:words.index(">")]
    done = subprocess.run(words, cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    return done.returncode, done.stdout, done.stderr


def first_table(text: str, anchor: str) -> list[list[str]]:
    """The rows of the first markdown table after the anchor text, header and separator dropped, each cell stripped."""
    lines = text[text.index(anchor):].splitlines()[1:]
    rows, started = [], False
    for line in lines:
        if PIPE_ROW.match(line):
            started = True
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif started:
            break
    return rows[2:]


def unticked(cell: str) -> str:
    return cell.replace("`", "").strip()


def guide_python_lines(text: str) -> list[str]:
    """Each command the guide shows that starts with python3: the bash-block lines and the inline code spans, in order."""
    found = []
    inside, kind = False, ""
    for line in text.splitlines():
        fence = FENCE.match(line)
        if fence and not inside:
            inside, kind = True, fence.group(1)
        elif fence and inside:
            inside = False
        elif inside and kind == "bash":
            found.append(line.strip())
        elif not inside:
            found.extend(span for span in re.findall(r"`([^`]+)`", line))
    commands = []
    for line in found:
        try:
            words = shlex.split(line)
        except ValueError:
            continue
        while words and re.fullmatch(r"[A-Z_][A-Z0-9_]*=.*", words[0]):
            words.pop(0)
        if words[:1] == ["python3"]:
            commands.append(" ".join(words))
    return commands


def command_key(command: str) -> str:
    words = shlex.split(command)
    while words and re.fullmatch(r"[A-Z_][A-Z0-9_]*=.*", words[0]):
        words.pop(0)
    return " ".join(words)


class ModelsGuideTest(unittest.TestCase):
    """docs/MODELS.md: its agents, presets, Kaggle ids and commands are the code's (F9)."""

    def setUp(self):
        self.text = MODELS.read_text(encoding="utf-8")

    def test_the_guide_is_linked_from_the_readme_the_quickstart_and_the_engines_doc(self):  # mutant: a link dropped is red
        for path in (README, QUICKSTART, ENGINES):
            with self.subTest(file=path.name):
                self.assertRegex(path.read_text(encoding="utf-8"), MODELS_LINK)

    def test_the_agent_tables_name_exactly_the_pinned_workers_and_the_unavailable_ones(self):  # mutant: codex dropped is red
        pins = json.loads((ROOT / "engine" / "setup" / "pins.json").read_text(encoding="utf-8"))
        installed = {unticked(row[0]) for row in first_table(self.text, "## 1. The agents")}
        not_installed = {unticked(row[0]) for row in first_table(self.text, "### Not installed by the engine")}
        self.assertEqual(installed | (not_installed - {"agy"}), set(pins["workers"]) | set(pins["unavailable"]))
        self.assertEqual(not_installed & set(pins["workers"]), set(), "a worker the guide calls not installed is pinned")
        self.assertNotIn("agy", pins["workers"])
        self.assertNotIn("agy", pins["unavailable"])
        with self.assertRaises(ValueError):  # the refusal the guide names is the route's own
            route.parse_entry("agy:google/gemini-3.8-flash")

    def test_the_preset_rows_are_the_shipped_files_and_their_entries(self):  # mutant: a row naming an entry the file lacks is red
        rows = first_table(self.text, "### The shipped presets")
        names = {re.match(r"`([a-z0-9-]+)`", row[0]).group(1) for row in rows}
        self.assertEqual(names, {path.stem for path in (ROOT / "presets").glob("*.json")})
        for row in rows:
            preset = route.load_preset(ROOT / "presets" / f"{re.match(r'`([a-z0-9-]+)`', row[0]).group(1)}.json")
            with self.subTest(preset=preset.name):
                self.assertEqual(re.findall(r"`([^`]+)`", row[1]), [entry.spec for entry in preset.tiers["build"]])
                self.assertEqual(re.findall(r"`([^`]+)`", row[2]), [entry.spec for entry in preset.tiers["review"]])

    def test_the_kaggle_ids_are_the_catalog_s_served_and_probe_candidates(self):  # mutant: a made-up id or status is red
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        served = {(row[0], unticked(row[1]), unticked(row[2])) for row in first_table(self.text, "The served candidates today:")}
        self.assertEqual(served, {(entry["candidate"], entry["sysop_model_id"], entry["status"])
                                  for entry in catalog["single_model_both_t4"]})
        probes = {(row[0], unticked(row[1]), unticked(row[2])) for row in first_table(self.text, "The probe candidates, as the catalog holds them:")}
        self.assertEqual(probes, {(entry["candidate"], entry["model_id"], entry["shape"]) for entry in catalog["probe_candidates"]})

    def test_every_offline_command_the_guide_shows_runs_and_prints_what_it_shows(self):  # mutant: a changed message is red
        for command, run, code, lines, extra in OFFLINE:
            with self.subTest(command=command):
                self.assertIn(command, self.text, "the guide does not show this command")
                rc, out, err = guide_run(command, run, extra)
                self.assertEqual(rc, code, err or out)
                if lines is not None:
                    self.assertEqual([line for line in (out + err).splitlines() if line.strip()], lines)
                    for line in lines:  # the guide prints what the command prints, so a stale message in it is red
                        self.assertIn(line, self.text, "the guide does not show this output line")
                if command.startswith("python3 kaggle/render.py --model qwen3.6-35b-a3b >"):
                    self.assertEqual(json.loads(out)["cells"][0]["cell_type"], "markdown")  # the notebook, on stdout

    def test_every_python_command_the_guide_shows_is_run_or_checked_as_live(self):  # mutant: an unchecked command is red
        covered = {command_key(run or command) for command, run, *_ in OFFLINE}
        for command in guide_python_lines(self.text):
            with self.subTest(command=command):
                self.assertTrue(command_key(command) in covered or command.startswith(KERNEL_RUN),
                                "the guide shows a python command that no test here runs or checks")

    def test_the_kernel_commands_name_only_flags_the_spike_takes(self):  # mutant: a flag the spike lacks is red
        taken = set()
        for argv in (KERNEL_HELP, KERNEL_APPLY_HELP):
            rc, out, err = guide_run(" ".join(argv), None, {})
            self.assertEqual(rc, 0, err)
            taken |= set(re.findall(r"--[a-z][a-z-]*", out))
        kernel_lines = [command for command in guide_python_lines(self.text) if command.startswith(KERNEL_RUN)]
        self.assertTrue(kernel_lines, "the guide shows no kernel command")
        for command in kernel_lines:
            with self.subTest(command=command):
                self.assertLessEqual(set(re.findall(r"--[a-z][a-z-]*", command)), taken)
                self.assertRegex(command.split()[2], r"^(P\d+|apply)$")

    def test_the_generator_refusal_the_guide_shows_is_what_the_generator_prints(self):  # mutant: a stale refusal line is red
        pins = json.loads((ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        pins["model_revisions"]["bonsai-2-27b"] = None  # the refusal the guide shows, whatever revision the repo holds now
        with tempfile.TemporaryDirectory() as tmp:
            pins_path = Path(tmp) / "pins.json"
            pins_path.write_text(json.dumps(pins), encoding="utf-8")
            rc, out, err = guide_run(f"python3 spikes/kaggle_probe_kernel.py P1 --out {tmp}/k --user NAME --pins {pins_path}",
                                     None, {})
        self.assertEqual(rc, 2, err)
        self.assertIn(err.strip(), self.text, "the guide does not show the generator's refusal")
        self.assertFalse(Path(tmp, "k").exists())

    def test_the_gemini_preview_is_measured_in_the_models_guide_and_no_conflict_is_left_open(self):  # mutant: the conflict note back, or the preview UNMEASURED, is red
        self.assertIn("omp:google/gemini-3-flash-preview", self.text)
        self.assertIn("run 43646262167", self.text)
        self.assertNotIn("The maintainer decides", self.text)
        self.assertNotIn("A conflict in the record", self.text)
        self.assertIn("engines.md#open-models-first-what-each-shipped-entry-has-measured", self.text)

    def test_the_headless_probe_is_run_with_a_cli_and_an_outdir_as_the_guide_says(self):  # mutant: a changed usage is red
        script = (ROOT / "spikes" / "headless_probe.sh").read_text(encoding="utf-8")
        self.assertIn("usage: headless_probe.sh <cli> <outdir>", script)
        self.assertIn("bash spikes/headless_probe.sh codex <outdir>", self.text)

    def test_the_seven_candidates_are_the_catalogs_probe_candidates_in_order(self):  # mutant: a made-up size, vendor or licence is red
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        rows = first_table(self.text, "The seven candidates, in probe order")
        expected = [(entry["candidate"], entry["model_id"], entry["vendor"], entry["model"], f"{entry['bytes']:,}", entry["shape"],
                     entry["licence"], entry["status"]) for entry in catalog["probe_candidates"]]  # bytes with separators: run_ids reads 9+ digits
        self.assertEqual([tuple(unticked(cell) for cell in row) for row in rows], expected)

    def test_each_open_candidate_is_named_with_its_catalog_vendor(self):  # mutant: a candidate with another vendor is red
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        named = {unticked(row[1]): unticked(row[2]) for row in first_table(self.text, "The seven candidates, in probe order")}
        for entry in catalog["open_candidates"]:
            probes = [sid for sid in named if sid.startswith(entry["sysop_model_id"])]
            with self.subTest(candidate=entry["candidate"]):
                self.assertEqual(len(probes), 1, "an open candidate has one probe row in the guide")
                self.assertEqual(named[probes[0]], entry["vendor"])

    def test_each_duo_pairing_is_two_probe_candidates_of_two_vendors(self):  # mutant: a pairing of one vendor, or a wrong pair, is red
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        by_id = {entry["candidate"]: entry for entry in catalog["probe_candidates"]}
        pairs = set()
        for row in first_table(self.text, "The duo pairings are two candidates"):
            builds, reviews = re.search(r"P\d+", row[1]).group(0), re.search(r"P\d+", row[2]).group(0)
            pairs.add((builds, reviews))
            self.assertNotEqual(by_id[builds]["vendor"], by_id[reviews]["vendor"], "a reviewer must be another vendor")
            for vendor in (by_id[builds]["vendor"], by_id[reviews]["vendor"]):
                self.assertIn(vendor, row[3])
        self.assertEqual(pairs, {("P1", "P2"), ("P3", "P4")})

    def test_the_free_model_comparison_names_its_command_its_floor_and_its_placeholder_and_holds_no_measured_number(self):
        # mutant: a table of numbers pasted into 4.9 is red; a dropped placeholder note or the bar's floor is red
        heading = "### 4.9 Free model comparison"
        self.assertEqual(self.text.count(heading), 1)
        section = self.text[self.text.index(heading) + len(heading):self.text.index("## 5. Test matrix")]
        for words in ("python3 spikes/probe_table.py result.json", "at least 16384 tokens",
                      "No result has been pasted into this guide, so this section holds no measured number.",
                      "(engines.md#live-record)"):
            self.assertIn(words, section)
        self.assertFalse([line for line in section.splitlines() if PIPE_ROW.match(line)], "section 4.9 holds a table row")
        prose = re.sub(r"python3|section \d+", "", section)  # the interpreter's name and a cross-reference are not measurements
        self.assertLessEqual(set(re.findall(r"\d+", prose)), {"1", "2", "4", "8", "32", "16384"},
                             "section 4.9 shows a number that is not a column label, the exit code or the floor")

    def test_the_candidate_agents_are_unpinned_and_refused_by_the_route(self):  # mutant: phi put in pins or WORKER_DOORS is red
        from piv import presetcheck  # the refusal a preset naming an unmeasured worker gets (test_presets: "unmeasured")
        pins = json.loads((ROOT / "engine" / "setup" / "pins.json").read_text(encoding="utf-8"))
        candidates = {unticked(row[0]) for row in first_table(self.text, "### Candidate agents: phi and pi-go")}
        self.assertEqual(candidates, {"phi", "pi-go"})
        unpinned = {"codex", "grok"} | candidates  # codex and grok are unavailable too: no pin, no measurement
        for name in sorted(unpinned):
            with self.subTest(agent=name):
                self.assertIn(name, pins["unavailable"], "an unpinned agent is not listed as unavailable")
                self.assertTrue(pins["unavailable"][name], "the unavailable reason is empty")
                self.assertNotIn(name, pins["workers"], "an unpinned agent is pinned under workers")
                self.assertIn(name, route.WORKER_DOORS, "an unpinned agent is unknown to the route")
                self.assertNotIn(name, route.MEASURED_WORKERS, "an unpinned agent is measured")
                door = route.WORKER_DOORS[name][0]
                entry = route.parse_entry(f"{name}:{door}/candidate")  # a door the route knows parses ...
                failure, _ = presetcheck.probe(entry, route, {}, timeout=1)  # ... and a preset naming it is refused, before any call
                self.assertIsNotNone(failure, "a preset naming an unpinned agent ran")
                self.assertIn("unmeasured", failure)
                with self.assertRaises(ValueError):  # a door it does not declare is refused by the route
                    route.parse_entry(f"{name}:kaggle/candidate")

    def test_the_guide_shows_no_placeholder_and_no_timed_number(self):  # the placeholder phrase is absent, and no timed number
        self.assertNotIn(PLACEHOLDER, self.text)
        self.assertEqual(timed_in(self.text), [])


RECIPES = ROOT / "docs" / "RECIPES.md"
DEPLOY_VARIABLE = "PIVOTAL_DEPLOY_WORKFLOWS"
NOT_BUILT_SENTENCE = "It is not in the default branch yet"  # the Status paragraph; the test below holds it to the code
YAML_BLOCK = re.compile(r"^```yaml\n(.*?)^```$", re.MULTILINE | re.DOTALL)
PINNED_USE = re.compile(r"^\s*-?\s*uses: \S+@[0-9a-f]{40} # v\S+$")
# Runs the ingest's Python with its feed read from a file and gh replaced by the fake on PATH. urlopen is the only network call.
INGEST_HARNESS = """
import io, sys, urllib.request
feed = open(sys.argv[1], "rb").read()
class Reply(io.BytesIO):
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
urllib.request.urlopen = lambda url, timeout=None: Reply(feed)
exec(compile(open(sys.argv[2], encoding="utf-8").read(), "kb-ingest", "exec"), {"__name__": "__main__"})
"""
FAKE_GH = '''#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
existing = json.load(open(os.environ["EXISTING"], encoding="utf-8"))
if args[:2] == ["issue", "list"]:
    term = args[args.index("--search") + 1].split("in:title ", 1)[1]
    print(json.dumps([{{"title": t}} for t in existing if term in t]))
elif args[:2] == ["issue", "create"]:
    existing.append(args[args.index("--title") + 1])
    json.dump(existing, open(os.environ["EXISTING"], "w", encoding="utf-8"))
    print("https://github.example/issue/1")
else:
    sys.exit(2)
'''


def recipe_workflows() -> dict:
    """Each ```yaml block of docs/RECIPES.md that is a workflow (a top-level name and jobs), parsed, by its name."""
    found = {}
    for block in YAML_BLOCK.findall(RECIPES.read_text(encoding="utf-8")):
        data = yaml.safe_load(block)
        if isinstance(data, dict) and "jobs" in data:
            found[data["name"]] = data
    return found


def recipe_commented_blocks() -> list[str]:
    """The ```yaml blocks of docs/RECIPES.md whose every line is a comment (`# ` or `#`), uncommented: the templates a reader
    removes the leading `# ` from to use. Each is returned as the YAML it would be."""
    found = []
    for block in YAML_BLOCK.findall(RECIPES.read_text(encoding="utf-8")):
        lines = block.splitlines()
        if lines and all(line == "#" or line.startswith("# ") for line in lines):
            found.append("\n".join(line[2:] for line in lines))
    return found


class RecipesTest(unittest.TestCase):
    """docs/RECIPES.md: the rule, land-then-deploy's status held to the code, the Pages example, the one-host template, and the
    YouTube knowledge base. Its two workflows are parsed and held to their permissions, pins and expressions; the ingest's Python
    runs against a fake feed and fake gh, so its refusals and its cap are probes, not claims."""

    def setUp(self):
        self.text = RECIPES.read_text(encoding="utf-8")
        self.workflows = recipe_workflows()

    def test_the_recipes_page_is_linked_from_the_readme_and_the_walkthrough(self):  # mutant: a dropped link in either file is red
        self.assertIn("(docs/RECIPES.md)", README.read_text(encoding="utf-8"))
        self.assertIn("(RECIPES.md)", WALKTHROUGH.read_text(encoding="utf-8"))

    def test_the_rule_paragraph_says_pivotal_builds_and_the_repo_deploys(self):  # mutant: the split of duties is dropped is red
        rule = section(self.text, "## The rule")
        self.assertIn("Pivotal builds the code and lands it. The repo's own workflows deploy it.", rule)
        self.assertIn("never to Pivotal's agent", rule)
        self.assertIn("no deploy token is on that list", rule)

    def test_the_deploy_variable_is_named_and_its_status_matches_the_code(self):  # mutant: "not built" says built, or the code reads it unmarked
        code = [path for name in ("engine", "gh-piv", ".github") for path in (ROOT / name).rglob("*") if path.is_file()]
        built = any(DEPLOY_VARIABLE in path.read_text(encoding="utf-8", errors="replace") for path in code)
        self.assertIn(DEPLOY_VARIABLE, self.text)
        self.assertEqual(NOT_BUILT_SENTENCE in self.text, not built,
                         "the code reads PIVOTAL_DEPLOY_WORKFLOWS, so the Status paragraph must say it is built (or the reverse)")
        if built:
            self.assertIn("built on the default branch", section(self.text, "## Land, then deploy"))

    def test_the_pages_example_says_it_needs_a_workflow_dispatch_trigger(self):  # mutant: the workflow_dispatch need is dropped is red
        self.assertIn("workflow_dispatch", section(self.text, "## 1. A static site on Pages"))

    def test_the_ingest_and_the_template_are_both_in_the_page_and_parse(self):  # mutant: a workflow block removed is red
        self.assertEqual(sorted(self.workflows), ["Deploy the chat", "kb-ingest"])

    def test_the_ingest_has_no_write_but_issues_on_its_one_job_and_no_top_level_grant(self):  # mutant: contents write or a second job is red
        ingest = self.workflows["kb-ingest"]
        self.assertEqual(ingest["permissions"], {})
        self.assertEqual(list(ingest["jobs"]), ["ingest"])
        self.assertEqual(ingest["jobs"]["ingest"]["permissions"], {"contents": "read", "issues": "write"})

    def test_the_template_asks_for_no_write_and_runs_only_on_the_default_branch(self):  # mutant: a write grant or the branch guard dropped is red
        deploy = self.workflows["Deploy the chat"]
        job = deploy["jobs"]["deploy"]
        self.assertEqual(deploy["permissions"], {})
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertIn("github.event.repository.default_branch", job["if"])

    def test_every_action_in_the_recipes_is_pinned_by_a_full_commit_sha(self):  # mutant: a tag in place of a SHA is red
        uses = [line for line in self.text.splitlines() if line.lstrip().startswith(("- uses:", "uses:"))]
        self.assertTrue(uses)
        for line in uses:
            with self.subTest(line=line):
                self.assertRegex(line, PINNED_USE)

    def test_no_run_step_interpolates_an_expression_into_its_script(self):  # F2: an expression reaches a script only through env:
        for name, workflow in self.workflows.items():
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    if "run" in step:
                        with self.subTest(workflow=name, step=step.get("name")):
                            self.assertNotIn("${{", step["run"])

    def test_the_secrets_the_template_names_are_the_ones_the_page_says(self):  # mutant: a renamed secret is red
        template = str(self.workflows["Deploy the chat"])
        for name in ("CLOUDFLARE_API_TOKEN", "CHAT_MODEL_KEY", "CLOUDFLARE_ACCOUNT_ID"):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", self.text)
                self.assertIn(name, template)

    def test_each_part_that_is_not_measured_says_so(self):  # mutant: the template, transcript or chat backend unmarked is red
        self.assertIn("**UNMEASURED: no run was made.**", self.text)
        self.assertIn("**Transcript retrieval is UNMEASURED.**", self.text)
        self.assertIn("**The chat backend is UNMEASURED.**", self.text)

    def test_the_page_claims_no_live_run_and_no_terms_of_service_step(self):  # mutant: "Proven live" or a terms step is red
        self.assertNotIn("Proven live", self.text)
        self.assertNotIn("terms of service", self.text.lower())
        self.assertNotIn("terms of use", self.text.lower())

    def test_the_ingest_refuses_a_bad_channel_and_names_the_variable(self):  # probe: a bad variable refuses before any call
        self.assertIn("YOUTUBE_CHANNEL_ID", self.text)

    def test_the_ingest_python_opens_one_issue_per_new_video_and_is_idempotent(self):  # probe: the ticket's rule, run for real
        with tempfile.TemporaryDirectory() as work:
            self.write_state(work, processed="AAAAAAAAAAA\n", existing=["add video CCCCCCCCCCC to the knowledge base"])
            out = self.run_ingest(work, ["AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"])
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(self.created(work), ["add video BBBBBBBBBBB to the knowledge base"])
            # The second run sees the first run's issue in the fake's list, so it must open nothing.
            again = self.run_ingest(work, ["AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"])
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertEqual(self.created(work), ["add video BBBBBBBBBBB to the knowledge base"], "a rerun opened a second issue")

    def test_the_ingest_opens_at_most_five_issues_in_one_run(self):  # probe: the cap, the rest wait
        with tempfile.TemporaryDirectory() as work:
            self.write_state(work)
            ids = [f"{letter * 11}" for letter in "ABCDEFG"]
            out = self.run_ingest(work, ids)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(len(self.created(work)), 5)
            self.assertIn("waits for a later run", out.stdout)

    def test_the_ingest_refuses_a_feed_it_cannot_trust_before_it_writes(self):  # probes: a bad id, an empty feed, an oversize feed
        cases = {"bad video id": (["bad id!"], ""), "empty feed": ([], ""), "oversize feed": (["AAAAAAAAAAA"], "x" * (1 << 20))}
        for label, (ids, pad) in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as work:
                self.write_state(work)
                out = self.run_ingest(work, ids, pad=pad)
                self.assertNotEqual(out.returncode, 0, out.stdout)
                self.assertIn("kb-ingest:", out.stderr)
                self.assertEqual(self.created(work), [], "a refused feed still opened an issue")

    def test_the_ingest_refuses_a_bad_channel_before_it_reads_the_feed(self):  # probe: the variable is checked first
        with tempfile.TemporaryDirectory() as work:
            self.write_state(work)
            out = self.run_ingest(work, ["AAAAAAAAAAA"], channel="UCshort")
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("YOUTUBE_CHANNEL_ID", out.stderr)

    def test_the_rule_says_pivotal_never_lands_a_workflow_change(self):  # I1; mutant: the sentence, the result word or its link dropped is red
        rule = section(self.text, "## The rule")
        self.assertIn("Pivotal never lands a change to `.github/workflows/`.", rule)
        self.assertIn("`workflow_change`", rule)
        self.assertIn("TROUBLESHOOTING.md#workflow_change", rule)
        self.assertIn("You add it, not the agent", section(self.text, "### Set up, once") + section(self.text, "### The scheduled ingest"))

    def test_okf_is_named_with_its_current_spec_and_the_layout_is_its_minimal_version(self):  # I2; mutant: the spec link, the version or the validator sentence dropped is red
        section3 = section(self.text, "## 3. A knowledge base")
        self.assertIn("Open Knowledge Format", section3)
        self.assertIn("v0.3", section3)
        self.assertIn("https://github.com/open-knowledge-format/open-knowledge-format", section3)
        self.assertIn("nothing needs a database", section3)
        self.assertIn("minimal version of OKF", section3)
        self.assertIn("plain-Python validator, not a model", section3)
        self.assertIn("orphan", section3)

    def test_transcripts_come_from_a_whisper_run_and_raw_ones_stay_private(self):  # I3; mutant: the Whisper route, the private rule or the summary-only pages dropped is red
        transcripts = section(self.text, "### Transcripts")
        self.assertIn("Kaggle Whisper run", transcripts)
        self.assertIn("datacenter addresses", transcripts)
        self.assertIn("**UNMEASURED:**", transcripts)
        self.assertIn("Raw transcripts stay private", transcripts)
        self.assertIn("short timestamped quotes", transcripts)
        self.assertIn("link back to the video", transcripts)

    def test_every_relative_link_in_the_recipes_names_a_file_in_the_tree(self):  # I3; mutant: a link to examples/youtube-kb/ before that folder is on main is red
        links = re.findall(r"\]\(([^)\s]+)\)", self.text)
        self.assertTrue(links)
        for target in links:
            if re.match(r"[a-z]+://", target) or target.startswith("#"):
                continue
            with self.subTest(link=target):
                self.assertTrue((RECIPES.parent / target.split("#", 1)[0]).exists(), f"docs/RECIPES.md links {target}, which is not in the tree")
        self.assertNotIn("](examples/", self.text)
        self.assertNotIn("is added by a later change", self.text)  # examples/youtube-kb ships in this repo, so no future-change line

    def test_the_cloudflare_pages_template_is_commented_out_and_parses_once_uncommented(self):  # S4; mutant: an uncommented template, broken YAML, a tag pin, a write grant or a dropped secret name is red
        blocks = recipe_commented_blocks()
        self.assertEqual(len(blocks), 1, "the Cloudflare Pages template is the one commented-out block")
        text = blocks[0]
        data = yaml.safe_load(text)
        self.assertEqual(data["name"], "Deploy the site on Cloudflare Pages")
        self.assertEqual(data["permissions"], {})
        job = data["jobs"]["deploy"]
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertIn("github.event.repository.default_branch", job["if"])
        uses = [line.strip() for line in text.splitlines() if line.strip().startswith("uses:")]
        self.assertEqual(len(uses), 2)
        for line in uses:
            with self.subTest(line=line):
                self.assertRegex(line, PINNED_USE)
        self.assertIn("secrets.CLOUDFLARE_API_TOKEN", text)
        self.assertIn("vars.CLOUDFLARE_ACCOUNT_ID", text)
        self.assertIn("vars.CLOUDFLARE_PROJECT_NAME", text)
        part = section(self.text, "### The first alternative: Cloudflare Pages")
        for name in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_PROJECT_NAME"):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", part)
        self.assertIn("**UNMEASURED: no run was made.**", part)
        self.assertIn("commented out", part)

    def test_no_later_section_and_no_ipfs_roadmap_line_is_left(self):  # Important 6; mutant: a "## Later" heading or the IPFS line back is red
        self.assertNotIn("## Later", self.text)
        self.assertNotIn("later recipe", self.text)
        self.assertNotIn("IPFS", self.text)

    def write_state(self, work: str, *, processed: str = "", existing: list[str] | None = None) -> None:
        """The repo's processed-ids file, the fake gh's list of issue titles, and the fake gh itself, written once per work dir."""
        Path(work, "kb").mkdir(exist_ok=True)
        Path(work, "kb", "processed-ids.txt").write_text(processed, encoding="utf-8")
        Path(work, "existing.json").write_text(json.dumps(existing or []), encoding="utf-8")
        gh = Path(work, "bin", "gh")
        gh.parent.mkdir(exist_ok=True)
        gh.write_text(FAKE_GH.format(python=sys.executable), encoding="utf-8")
        gh.chmod(0o755)

    def run_ingest(self, work: str, ids: list[str], *, channel: str = "UC" + "a" * 22, pad: str = "") -> subprocess.CompletedProcess:
        """The ingest's Python, run in work with a fake feed of ids and the fake gh from write_state: no network, no real GitHub."""
        entries = "".join(f"<entry><yt:videoId>{vid}</yt:videoId><published>2026-11-{20 + n:02d}T10:00:00+00:00</published></entry>"
                          for n, vid in enumerate(ids))
        feed = Path(work, "feed.xml")
        feed.write_text('<?xml version="1.0"?><feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
                        f'xmlns="http://www.w3.org/2005/Atom"><!--{pad}-->{entries}</feed>', encoding="utf-8")
        body = Path(work, "ingest.py")
        body.write_text(self.ingest_python(), encoding="utf-8")
        bin_dir = Path(work, "bin")
        env = {"PATH": f"{bin_dir}{os.pathsep}{os.defpath}", "HOME": work, "CHANNEL_ID": channel, "REPO": "owner/app",
               "GH_LOG": str(Path(work, "gh.log")), "EXISTING": str(Path(work, "existing.json"))}
        return subprocess.run([sys.executable, "-I", "-c", INGEST_HARNESS, str(feed), str(body)], cwd=work, env=env,
                              capture_output=True, text=True, timeout=60)

    def ingest_python(self) -> str:
        """The Python the ingest step runs: the text between its heredoc's markers, already dedented by the YAML parser."""
        run = self.workflows["kb-ingest"]["jobs"]["ingest"]["steps"][-1]["run"]
        return run.split("python3 - <<'PY'\n", 1)[1].split("\nPY", 1)[0] + "\n"

    def created(self, work: str) -> list[str]:
        """The titles gh issue create was called with, from the fake's log."""
        log = Path(work, "gh.log")
        if not log.exists():
            return []
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return [call[call.index("--title") + 1] for call in calls if call[:2] == ["issue", "create"]]


CHANGELOG = ROOT / "CHANGELOG.md"
NEW_DOOR_SECRETS = {
    "cerebras": "CEREBRAS_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "together": "TOGETHER_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}


class NewDoorDocsTest(unittest.TestCase):
    """The five doors pi's other providers add (test_route.NewDoorsTest): docs/MODELS.md's door table and docs/engines.md
    each name every one with its secret, and mark it UNMEASURED. No row claims a live call (owner rule, 2026-12-01)."""

    def test_the_models_door_table_has_one_unmeasured_row_per_new_door(self):  # mutant: a door row dropped, or measured without a run
        text = MODELS.read_text(encoding="utf-8")
        for door, secret in NEW_DOOR_SECRETS.items():
            with self.subTest(door=door):
                rows = [line for line in text.splitlines() if re.match(rf"\s*\|\s*`{door}`\s*\|", line)]
                self.assertEqual(len(rows), 1, f"one row for {door}")
                self.assertIn(f"`{secret}`", rows[0])
                self.assertIn("UNMEASURED", rows[0])

    def test_the_engines_doc_marks_each_new_door_unmeasured(self):  # mutant: a new door left out of the live record's doc
        text = ENGINES.read_text(encoding="utf-8")
        for door, secret in NEW_DOOR_SECRETS.items():
            with self.subTest(door=door):
                lines = [line for line in text.splitlines() if f"`{door}`" in line and secret in line]
                self.assertTrue(lines, f"engines.md names {door} with {secret}")
                self.assertTrue(any("UNMEASURED" in line for line in lines), f"engines.md marks {door} UNMEASURED")

    def test_the_models_door_table_names_no_measured_run_for_a_new_door(self):  # mutant: a run id added for a door no job has called
        text = MODELS.read_text(encoding="utf-8")
        for door in NEW_DOOR_SECRETS:
            with self.subTest(door=door):
                for line in text.splitlines():
                    if f"`{door}`" in line and re.search(r"\brun\s+\d{5,}", line):  # a Live record run id, as the record writes it
                        self.fail(f"a run id is named for {door}: {line}")

    def test_no_doc_states_an_unchecked_provider_fact_about_the_new_doors(self):  # mutant: a sentence the pinned pi does not show, back in
        # Each phrase is a claim the pinned pi 1.1.0 help or a local `pi auth check` does not show: pi --help does list the key names,
        # and the check does not say whether it contacts a provider. The sentences that replaced them are UNMEASURED.
        for path, phrases in (
            (ENGINES, ("does not list the key names", "sends nothing to a provider", "calls no model")),
            (MODELS, ("not a model call", "calls no model", "sends nothing to a provider")),
        ):
            text = path.read_text(encoding="utf-8")
            for phrase in phrases:
                with self.subTest(file=path.name, phrase=phrase):
                    self.assertNotIn(phrase, text)
        self.assertIn("lists these five names under its Environment Variables section", ENGINES.read_text(encoding="utf-8"))

    def test_the_changelog_bullet_calls_the_providers_pi_supports_not_free_ones(self):  # mutant: "free providers" back, a free tier claimed
        bullets = [line for line in CHANGELOG.read_text(encoding="utf-8").splitlines() if "five more doors" in line]
        self.assertEqual(len(bullets), 1, "one CHANGELOG bullet for the five doors")
        self.assertNotIn("free providers", bullets[0])
        self.assertNotIn("the families these doors serve", bullets[0])  # which families a provider serves is UNMEASURED
        self.assertIn("the providers pi supports", bullets[0])

    def test_the_models_vendor_sentence_names_the_known_publisher_heads_without_nvidia(self):  # mutant: nvidia named as a known head
        text = MODELS.read_text(encoding="utf-8")
        self.assertIn("`meta` and `mistral` are known too", text)
        self.assertNotIn("`nvidia` are known", text)

    def test_the_models_pi_and_omp_rows_point_at_the_door_table_for_the_new_doors(self):  # mutant: a row that names only the old doors
        text = MODELS.read_text(encoding="utf-8")
        for worker in ("pi", "omp"):
            with self.subTest(worker=worker):
                rows = [line for line in text.splitlines() if line.startswith(f"| `{worker}` |")]
                self.assertEqual(len(rows), 1, f"one section 1 row for {worker}")
                self.assertIn("[the door table](#the-entry)", rows[0])
                self.assertIn("UNMEASURED", rows[0])

    def test_the_gap_register_row_for_the_new_doors_is_a_statement_not_a_to_do(self):  # mutant: the to-do column back
        rows = [line for line in MODELS.read_text(encoding="utf-8").splitlines() if "the five doors" in line and line.startswith("| ")]
        self.assertEqual(len(rows), 1, "one gap register row for the five doors")
        self.assertIn("no run has called", rows[0])
        self.assertNotIn("**live**", rows[0])
        self.assertNotIn("run one issue", rows[0])
        self.assertNotIn("set the repo variable", rows[0])



# v2 docs (ticket v2-docs): the browser-first path, the generated preset table, the carry-overs, the changelog's v2 section.
FLEET_DOC = ROOT / "docs" / "FLEET.md"
TROUBLESHOOTING = ROOT / "docs" / "TROUBLESHOOTING.md"
MODELS = ROOT / "docs" / "MODELS.md"
PINS = ROOT / "kaggle" / "pins.json"
REFERENCE_TOOL = ROOT / "tools" / "reference.py"
PRESET_START = "<!-- preset-table:start -->"
PRESET_END = "<!-- preset-table:end -->"


def load_reference_tool():
    spec = importlib.util.spec_from_file_location("reference_tool", REFERENCE_TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def preset_block(text: str) -> str:
    """The text between the Quickstart's preset-table markers, stripped."""
    return text.split(PRESET_START, 1)[1].split(PRESET_END, 1)[0].strip()


def not_built_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if re.search(r"\bnot (?:yet )?built\b", line, re.IGNORECASE)]


class V2DocsTest(unittest.TestCase):
    def setUp(self):
        self.reference = load_reference_tool()
        self.readme = README.read_text(encoding="utf-8")
        self.quick = QUICKSTART.read_text(encoding="utf-8")
        self.faq = FAQ.read_text(encoding="utf-8")
        self.engines = ENGINES.read_text(encoding="utf-8")
        self.changelog = CHANGELOG.read_text(encoding="utf-8")

    def test_the_quickstart_preset_table_is_the_generated_one(self):  # mutant: a row edited by hand is red
        self.assertEqual(preset_block(self.quick), self.reference.preset_table().strip())
        mutant = self.quick.replace("| `pi:google/gemini-3.6-flash`, `omp:groq/openai/gpt-oss-120b` |",
                                    "| `omp:groq/openai/gpt-oss-120b` |", 1)
        self.assertNotEqual(mutant, self.quick)
        self.assertNotEqual(preset_block(mutant), self.reference.preset_table().strip())

    def test_the_preset_table_has_one_row_per_shipped_preset(self):  # mutant: one preset row dropped from the block is red
        names = [line.split("|")[1].strip().strip("`") for line in preset_block(self.quick).splitlines()[2:]]
        shipped = sorted(path.stem for path in (ROOT / "presets").glob("*.json"))
        self.assertEqual(sorted(names), shipped)
        mutant = preset_block(self.quick.replace("| `one-key` |", "| `one-key-x` |", 1))
        self.assertNotEqual(sorted(line.split("|")[1].strip().strip("`") for line in mutant.splitlines()[2:]), shipped)

    def test_reference_check_exits_one_when_the_committed_file_differs(self):  # mutant: --check ignored (exit 0 always) is red
        import unittest.mock
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.reference.main(["reference.py", "--check"]), 0)
        with unittest.mock.patch.object(self.reference, "render", return_value="changed\n"), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.reference.main(["reference.py", "--check"]), 1)

    def test_the_readme_links_the_fleet_and_agent_guides_and_says_the_agent_is_not_run_live(self):  # mutant: [Fleet] dropped is red
        self.assertIn("[Fleet](docs/FLEET.md)", self.readme)
        self.assertIn("[Agent](docs/AGENT.md)", self.readme)
        self.assertIn("no agent integration has been run live", flat(self.readme))
        self.assertNotIn("[Fleet](docs/FLEET.md)", self.readme.replace("[Fleet](docs/FLEET.md)", "", 1))

    def test_the_readme_puts_the_browser_path_first_and_labels_the_terminal_path_optional(self):  # mutant: heading back to "## Try it" is red
        self.assertLess(self.readme.index("## Use this template"), self.readme.index("## Try it (terminal, optional)"))
        self.assertNotIn("\n## Try it\n", self.readme)

    def test_the_quickstart_leads_with_the_browser_path_and_the_terminal_path_comes_after_it(self):  # mutant: terminal above browser is red
        browser = self.quick.index("## The browser-first path (no terminal step)")
        needs = self.quick.index("## What you need")
        terminal = self.quick.index("## The terminal path (optional)")
        self.assertLess(browser, needs)
        self.assertLess(needs, terminal)
        self.assertLess(terminal, self.quick.index("## 1. Install the extension"))
        self.assertGreater(self.quick.index("## 1. Install the extension"), browser)

    def test_the_browser_path_is_said_not_to_have_run_end_to_end_live_in_the_readme_and_the_quickstart(self):  # mutant: one copy dropped is red
        self.assertIn("has not run end to end live", flat(self.readme))
        self.assertIn("has not run end to end live", flat(self.quick))

    def test_one_shared_kaggle_account_is_still_the_default_in_the_quickstart_and_the_faq(self):  # mutant: the sentence dropped is red
        self.assertIn("One shared Kaggle account is still the default", flat(self.quick))
        self.assertIn("one shared Kaggle account is still the default", flat(self.faq))

    def test_no_doc_page_says_not_built(self):  # v2 rule 1: a limit, not a "not built" line; mutant: a "Not built:" line is red
        for path in [README, *sorted((ROOT / "docs").glob("*.md"))]:
            with self.subTest(file=path.name):
                self.assertEqual(not_built_lines(path.read_text(encoding="utf-8")), [])
        self.assertEqual(not_built_lines(self.readme.replace("## Docs", "## Docs\n\nNot built: a fleet across owners.", 1)),
                         ["Not built: a fleet across owners."])

    def test_no_doc_page_names_v1_1_except_the_live_record_history_line(self):  # v2 version sweep; mutant: --release v1.1 in the README is red
        for path in [README, *sorted((ROOT / "docs").glob("*.md"))]:
            for line in path.read_text(encoding="utf-8").splitlines():
                if "v1.1" in line:
                    with self.subTest(file=path.name):
                        self.assertIn("engine v1.1", line, line)
        mutant = self.readme.replace("## Docs", "## Docs\n\n`piv init you/x --release v1.1`", 1)
        self.assertTrue(any("v1.1" in line and "engine v1.1" not in line for line in mutant.splitlines()))

    def test_the_security_checkout_cells_say_checkout_and_no_row_says_no_token_for_a_checkout(self):  # mutant: "no token in this job" back is red
        security = SECURITY.read_text(encoding="utf-8")
        self.assertEqual(permission_problems(security, CALLER.read_text(encoding="utf-8"),
                                             FACTORY.read_text(encoding="utf-8"), LAND_WORKFLOW.read_text(encoding="utf-8")), [])
        mutant = security.replace("the checkout steps only: their default", "no token in this job; the checkout steps only: their default", 1)
        self.assertNotEqual(mutant, security)
        self.assertTrue(permission_problems(mutant, CALLER.read_text(encoding="utf-8"),
                                            FACTORY.read_text(encoding="utf-8"), LAND_WORKFLOW.read_text(encoding="utf-8")))
        self.assertIn("checkout", (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8").split("F1")[0][-400:]
                      + (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8"))

    def test_the_claude_restricted_reason_and_the_two_help_claims_are_recorded_as_unmeasured(self):  # mutant: the --restricted bullet dropped is red
        self.assertIn("- **No `--restricted`.**", self.engines)
        self.assertIn("**UNMEASURED** (the help text, not a run)", self.engines)
        self.assertIn("**UNMEASURED** that no MCP server from any settings file loads", self.engines)
        self.assertNotIn("- **No `--restricted`.**", self.engines.replace("- **No `--restricted`.**", "", 1))

    def test_the_idle_rule_cites_the_lifecycle_lines_not_an_f_number(self):  # mutant: "(F10)" back in engines.md is red
        self.assertNotIn("(F10)", self.engines)
        self.assertIn("`kaggle/lifecycle.py`, lines 26-28", self.engines)
        lifecycle = (ROOT / "kaggle" / "lifecycle.py").read_text(encoding="utf-8").splitlines()
        self.assertIn("GET /v1/models", " ".join(lifecycle[25:28]))

    def test_the_probe_seen_wording_is_gone_and_the_hugging_face_metadata_wording_is_in(self):  # mutant: "probe-seen" back is red
        for path in (self.changelog, MODELS.read_text(encoding="utf-8"), self.engines, PINS.read_text(encoding="utf-8")):
            self.assertNotIn("probe-seen", path)
            self.assertNotIn("probe saw", path)
        self.assertIn("read from Hugging Face metadata", PINS.read_text(encoding="utf-8"))
        self.assertIn("read from Hugging Face metadata", MODELS.read_text(encoding="utf-8"))

    def test_the_changelog_has_an_empty_unreleased_and_exactly_one_v2_section(self):  # mutant: a bullet under Unreleased is red
        self.assertRegex(self.changelog, r"## Unreleased\n\n## v2\n")
        self.assertEqual(self.changelog.count("\n## v2\n"), 1)

    def test_the_changelog_v2_section_names_no_file_module_or_invariant_and_the_maintainer_items_are_in_contributing(self):
        # Review round 3 (I-5): a user reads the v2 bullets, so no path, module, F-invariant or lint tool is in them, and the
        # maintainer-only items sit under CONTRIBUTING's "For maintainers". Mutants: "engine/regate.py" or "F1" back in a bullet,
        # the ruff bullet back, or the maintainer heading dropped, are each red.
        section = self.changelog.split("\n## v2\n", 1)[1]
        self.assertNotRegex(section, r"(?<![:\w-])(?:engine|tools|test|kaggle|presets|gh-piv|starter|spikes|examples)/|\.py\b|\bF\d{1,2}\b|\bruff\b|release scan")  # not a model spec's pi:kaggle/...
        maintainers = CONTRIBUTING.read_text(encoding="utf-8").split("## For maintainers", 1)
        self.assertEqual(len(maintainers), 2, "CONTRIBUTING has a For maintainers section")
        self.assertIn("ruff check .", maintainers[1])
        self.assertIn("tools/release.py", maintainers[1])
        self.assertIn("python3 tools/reference.py --check", maintainers[1])

    def test_the_changelog_experimental_bullet_says_which_entries_are_measured(self):  # mutant: the bare "Nothing is measured" is red
        bullet = line_starting(self.changelog, "- Six `experimental-*` presets")
        self.assertIn("Nothing about the build or the model is measured; the three reviewers are free-kaggle's measured entries.", bullet)
        self.assertNotIn("Nothing is measured,", bullet)

    def test_the_troubleshooting_provider_observations_are_marked_as_the_owners(self):  # mutant: the owner marker dropped is red
        text = TROUBLESHOOTING.read_text(encoding="utf-8")
        for run in ("46707773182", "46710007405"):
            self.assertIn(run, text)
        self.assertEqual(text.count("Owner's observation, not measured here"), 2)

    def test_the_faq_does_not_state_what_kaggles_terms_allow(self):  # mutant: "limit use to personal machine-learning work" back is red
        self.assertNotIn("limit use to personal machine-learning work", self.faq)
        self.assertIn("Kaggle's terms are not read in these docs", self.faq)

    def test_the_readme_status_names_an_engine_version_for_its_proof(self):  # mutant: "Engine version: not recorded." dropped is red
        status = section(self.readme, "## Status")
        self.assertIn("Engine version: not recorded for these runs.", flat(status))
        self.assertIn("The v2 engine has not run end to end live", flat(status))


if __name__ == "__main__":
    unittest.main()
