"""Each error message the audit found without a next step ends with one: a command to run, a setting to check, or "run the
command again" (ticket errors-next-step, A-findings section 4).

The messages are read from the source of the function that raises them, so no test has to reach every refusal through a fake.
A message is found by a substring of its text, and every message in that function that contains the substring must end with a
next-step clause. A clause is one of ``run``, ``re-run`` or ``check`` or ``set`` at the start of a clause (after the start of the
message, ". ", ": ", "; ", ", ", "and ", "or " or "then "), or a command in backticks. The verb has to begin a clause, so
"must run as root" is not a next step.
"""

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

NEXT_STEP = re.compile(r"(?:^|[.:;,]\s|\b(?:and|or|then)\s)(?i:re-?run|run|check|set)\b|`[^`]+`")

# The one clause every gh answer that is not the expected shape ends with (gh-piv/piv/gh.py).
SHARED_CLAUSE = "Check `gh auth status` and that you can read OWNER/REPO, then run the command again."

# (file, function, substring): each message in that function that contains the substring ends with a next step.
CHANGED = (
    ("engine/land.py", "check_pr", "must say Closes"),
    ("engine/land.py", "check_pr", "is not from"),
    ("engine/land.py", "check_pr", "is not based on the default branch"),
    ("engine/land.py", "check_pr", "is not open"),
    ("engine/land.py", "check_pr", "is a draft"),
    ("engine/land.py", "land", "could not be dispatched"),
    ("engine/job.py", "read_number", "is not a positive number"),
    ("engine/job.py", "gh", "could not run"),
    ("engine/job.py", "gh", "did not finish"),
    ("engine/job.py", "gh", "was refused (HTTP 4xx)"),
    ("engine/job.py", "gh", "failed with exit"),
    ("engine/job.py", "gh_json", "did not answer JSON"),
    ("engine/gatejob.py", "prepare", "is not at BASE_SHA"),
    ("engine/gatejob.py", "prepare", "is not the stack commit, clean"),
    ("engine/assemble.py", "_absolute", "must be an absolute path"),
    ("engine/assemble.py", "read_settings", "is not a commit SHA"),
    ("engine/assemble.py", "read_settings", "is not the plan's slices"),
    ("engine/assemble.py", "read_settings", "must be one of"),
    ("engine/assemble.py", "read_settings", "is not a sha256 digest"),
    ("engine/assemble.py", "read_settings", "already exists"),
    ("engine/assemble.py", "read_settings", "is not a directory"),
    ("engine/ack.py", "_event", "is missing or not JSON"),
    ("engine/ack.py", "_event", "is not an object"),
    ("engine/ack.py", "find_open_incident", "is not JSON"),
    ("engine/ack.py", "already_announced", "is not JSON"),
    ("engine/lines.py", "_loads", "is not valid JSON"),
    ("engine/lines.py", "resolve", "is not a line name"),
    ("engine/lines.py", "resolve", "no such line"),
    ("engine/plan.py", "decide", "is not a valid slice"),
    ("gh-piv/piv/gh.py", "Gh._spawn", "is not valid UTF-8 text"),
    ("gh-piv/piv/gh.py", "Gh.run", "answered with output that is not UTF-8"),
    ("gh-piv/piv/gh.py", "Gh.api_json", "did not answer with JSON"),
    ("gh-piv/piv/gh.py", "Gh.api_json", "something other than an object"),
    ("gh-piv/piv/gh.py", "Gh.api_list", "something other than a list"),
    ("gh-piv/piv/gh.py", "Gh.graphql", "did not answer with a GraphQL response"),
    ("gh-piv/piv/control.py", "_stop_everywhere", "did not finish in"),
    ("gh-piv/piv/doctor.py", "managed_repos", "more than 100 repos"),
    ("gh-piv/piv/doctor.py", "actions_enabled", "gave no enabled flag"),
    ("gh-piv/piv/doctor.py", "secret_names", "gave no secret list"),
    ("gh-piv/piv/doctor.py", "owner_of", "gave no owner"),
    ("gh-piv/piv/doctor.py", "minutes", "gave no owner"),
    ("gh-piv/piv/doctor.py", "organization_model_keys", "has more than 100 secrets"),
    ("gh-piv/piv/runner.py", "check_machine", "must be from 1 to"),
    ("gh-piv/piv/runner.py", "check_machine", "cannot carry"),
    ("gh-piv/piv/runner.py", "check_machine", "of free disk"),
    ("gh-piv/piv/runner.py", "execute", "must run as root"),
    ("gh-piv/piv/runner.py", "execute", "needed and not found"),
    ("gh-piv/piv/runner.py", "execute", "GitHub gave no"),
    ("gh-piv/piv/serve.py", "request", "--only needs the repos"),
    ("gh-piv/piv/serve.py", "request", "--owner lists repos"),
    ("gh-piv/piv/status.py", "_rows", "lists reached"),
    ("gh-piv/piv/status.py", "_parse", "something other than JSON"),
    ("gh-piv/piv/status.py", "_parse", "something other than a list"),
    ("gh-piv/piv/status.py", "_text", "without a usable"),
    ("gh-piv/piv/status.py", "_flag", "without a usable"),
    ("gh-piv/piv/status.py", "_int", "without a usable"),
    ("gh-piv/piv/status.py", "_when", "that cannot be read"),
    ("gh-piv/piv/status.py", "_when", "no time zone"),
    ("gh-piv/piv/status.py", "_labels", "labels that cannot be read"),
    ("gh-piv/piv/status.py", "_labels", "more than"),
    ("gh-piv/piv/status.py", "_query", "is not OWNER/NAME"),
    ("gh-piv/piv/status.py", "_answers", "names no repo"),
    ("gh-piv/piv/status.py", "_graph", "without this repo"),
    ("gh-piv/piv/status.py", "_page", "without a usable"),
    ("gh-piv/piv/status.py", "_page", "cannot be read"),
    ("gh-piv/piv/status.py", "_whole", "cannot all be read"),
    ("gh-piv/piv/status.py", "_newest_first", "cannot all be read"),
    ("gh-piv/piv/status.py", "_open_pulls", "more than"),
    ("gh-piv/piv/init.py", "render_caller", "has no pin placeholder"),
    ("gh-piv/piv/init.py", "_check_pins", "still has the"),
    ("gh-piv/piv/init.py", "_check_pins", "leftover"),
    ("gh-piv/piv/init.py", "_check_pins", "engine_repo that is not"),
    ("gh-piv/piv/do.py", "_create_issue", "did not print the issue's URL"),
)

# The messages that end with SHARED_CLAUSE: the gh answers that are not the shape piv reads.
SHARED = (
    ("gh-piv/piv/gh.py", "Gh.api_json", "did not answer with JSON"),
    ("gh-piv/piv/gh.py", "Gh.api_json", "something other than an object"),
    ("gh-piv/piv/gh.py", "Gh.api_list", "something other than a list"),
    ("gh-piv/piv/status.py", "_parse", "something other than JSON"),
    ("gh-piv/piv/status.py", "_parse", "something other than a list"),
    ("gh-piv/piv/status.py", "_text", "without a usable"),
    ("gh-piv/piv/status.py", "_when", "that cannot be read"),
    ("gh-piv/piv/status.py", "_labels", "labels that cannot be read"),
    ("gh-piv/piv/doctor.py", "actions_enabled", "gave no enabled flag"),
    ("gh-piv/piv/doctor.py", "secret_names", "gave no secret list"),
    ("gh-piv/piv/doctor.py", "owner_of", "gave no owner"),
    ("gh-piv/piv/doctor.py", "minutes", "gave no owner"),
    ("gh-piv/piv/status.py", "_page", "without a usable"),
    ("gh-piv/piv/status.py", "_page", "cannot be read"),
    ("gh-piv/piv/status.py", "_graph", "without this repo"),
    ("gh-piv/piv/status.py", "_graph", "without a default branch"),
    ("gh-piv/piv/gh.py", "Gh.graphql", "did not answer with a GraphQL response"),
)


def _constant(rel: str, name: str) -> str | None:
    """The value of the module-level string ``name`` in ``rel``, or of the one it imports from a sibling module."""
    path = ROOT / rel
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)):
            return node.value.value
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 1 and any(alias.name == name for alias in node.names):
            return _constant(str(path.parent.relative_to(ROOT) / f"{node.module}.py"), name)
    return None


def _function(rel: str, qualname: str) -> ast.FunctionDef:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    scope: ast.AST = tree
    for part in qualname.split("."):
        found = [node for node in ast.iter_child_nodes(scope)
                 if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == part]
        assert len(found) == 1, f"{rel} has no single {qualname}"
        scope = found[0]
    assert isinstance(scope, ast.FunctionDef), f"{rel}:{qualname} is not a function"
    return scope


def _messages(rel: str, qualname: str) -> list[str]:
    """Every string a function builds, with its interpolated names filled in when they are module constants (the rest as {})."""
    fn = _function(rel, qualname)
    body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body  # a docstring is not a message
    skip: set[int] = set()
    texts: list[str] = []
    for statement in body:
        for node in ast.walk(statement):
            if isinstance(node, ast.JoinedStr):
                parts = []
                for value in node.values:
                    if isinstance(value, ast.Constant):
                        parts.append(value.value)
                        skip.add(id(value))
                    elif isinstance(value, ast.FormattedValue) and isinstance(value.value, ast.Name):
                        parts.append(_constant(rel, value.value.id) or "{}")
                    else:
                        parts.append("{}")
                texts.append("".join(parts))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                texts.append(node.value)
    return texts


class NextStepTest(unittest.TestCase):
    def test_every_changed_message_ends_with_a_next_step(self):
        for rel, qualname, substring in CHANGED:
            with self.subTest(message=substring, where=f"{rel}:{qualname}"):
                found = [text for text in _messages(rel, qualname) if substring in text]
                self.assertTrue(found, f"no message in {rel}:{qualname} contains {substring!r}")
                for text in found:
                    self.assertRegex(text, NEXT_STEP, f"no next step in {rel}:{qualname}: {text!r}")

    def test_the_answers_that_are_not_the_expected_shape_end_with_the_shared_clause(self):
        self.assertEqual(_constant("gh-piv/piv/gh.py", "ANSWER_NEXT_STEP"), SHARED_CLAUSE)
        for rel, qualname, substring in SHARED:
            with self.subTest(message=substring, where=f"{rel}:{qualname}"):
                found = [text for text in _messages(rel, qualname) if substring in text]
                self.assertTrue(found, f"no message in {rel}:{qualname} contains {substring!r}")
                for text in found:
                    self.assertTrue(text.endswith(SHARED_CLAUSE), f"not the shared clause in {rel}:{qualname}: {text!r}")

    def test_a_verb_inside_a_clause_is_not_a_next_step(self):
        self.assertIsNone(NEXT_STEP.search("must run as root (piv will not escalate): sudo gh piv runner add"))
        self.assertIsNone(NEXT_STEP.search("the run id is not a positive number"))
        self.assertIsNotNone(NEXT_STEP.search("the input is wrong: check the workflow, then run it again"))
        self.assertIsNotNone(NEXT_STEP.search("the input is wrong; run `piv do` again"))
