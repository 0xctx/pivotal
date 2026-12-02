"""The agent-measure workflow (.github/workflows/agent-measure.yml), read as a file (caller-permission-ceiling's style).

It is read with test_caller.parse, the stdlib subset of YAML the repo's workflow tests use, so no dependency is added. Five
properties are pinned: a manual dispatch is the only trigger; the permissions are contents: read in the workflow and in every
job; every uses: is an action pinned by a full commit SHA; no run: line holds an expression; and the Kaggle and door secrets
reach only the step that runs the measurement (the one step that runs `agent_measure_cell.py measure`, named
MEASURE_STEP). The mutants that broke each one were run in a scratch copy when this file was written (the fix report names them).
"""

import copy
import re
import sys
import unittest
from pathlib import Path

from test_caller import parse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import route  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "agent-measure.yml"
MEASURE_STEP = "Run the cell and print its result line"
MEASURE_CALL = "agent_measure_cell.py measure"
FULL_SHA_USE = re.compile(r"[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}")
DOOR_SECRETS = {name for names in route.DOOR_SECRETS.values() for name in names}
READ_ONLY = {"contents": "read"}


def pairs(node):
    """Every (key, value) pair of a parsed document, at any depth."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from pairs(value)
    elif isinstance(node, list):
        for item in node:
            yield from pairs(item)


def steps_of(doc):
    return [step for job in doc["jobs"].values() for step in job.get("steps", [])]


def measuring(doc):
    return [step for step in steps_of(doc) if MEASURE_CALL in str(step.get("run", ""))]


def strings(node):
    """Every key and scalar of a parsed document, at any depth, as the parser decoded it."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield str(key)
            yield from strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from strings(item)
    elif node is not None:
        yield str(node)


def outside_measure(doc):
    """The workflow with the measuring step taken out: everything else, at any depth, as text.

    The strings are joined as the parser decoded them, not as JSON: JSON escapes each quote with a backslash, which would
    put a backslash in the text of a workflow that has none.
    """
    rest = copy.deepcopy(doc)
    for job in rest["jobs"].values():
        job["steps"] = [step for step in job.get("steps", []) if MEASURE_CALL not in str(step.get("run", ""))]
    return "\n".join(strings(rest))


class WorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.doc = parse(cls.text)

    def test_it_runs_on_a_manual_dispatch_and_nothing_else(self):
        self.assertIsInstance(self.doc["on"], dict)
        self.assertEqual(set(self.doc["on"]), {"workflow_dispatch"})

    def test_its_permissions_are_contents_read_and_no_job_widens_them(self):
        self.assertEqual(self.doc["permissions"], READ_ONLY)
        self.assertTrue(self.doc["jobs"])
        for job_id, job in self.doc["jobs"].items():
            with self.subTest(job=job_id):
                self.assertEqual(job.get("permissions", READ_ONLY), READ_ONLY)

    def test_every_uses_is_an_action_pinned_by_a_full_commit_sha(self):
        uses = [value for key, value in pairs(self.doc) if key == "uses"]
        self.assertTrue(uses, "the checkout is a uses: step")
        self.assertEqual(len(uses), len(re.findall(r"\buses:", self.text)), "the parser reads every uses: line")
        for value in uses:
            with self.subTest(uses=value):
                self.assertIsNotNone(FULL_SHA_USE.fullmatch(str(value)), value)

    def test_no_run_line_holds_an_expression(self):
        runs = [step["run"] for step in steps_of(self.doc) if "run" in step]
        self.assertTrue(runs)
        for run in runs:
            self.assertNotIn("${{", run)
        for line in self.text.splitlines():
            if re.match(r"\s*(?:-\s+)?run:", line):
                self.assertNotIn("${{", line)

    def assertSecretsStayInMeasure(self, doc):
        """The guard: no Kaggle or door secret name, in any case, outside the measuring step.

        GitHub expression context names (secrets, SECRETS) and the secret names are case-insensitive, so the text is
        lower-cased before each check. A backslash is refused too: an escape could spell a name the parser does not decode.
        """
        rest = outside_measure(doc).lower()
        self.assertNotIn("pivotal_kaggle_", rest)
        self.assertNotIn("secrets.", rest)
        self.assertNotRegex(rest, r"\bsecrets\b")
        for name in sorted(DOOR_SECRETS):
            with self.subTest(secret=name):
                self.assertNotIn(name.lower(), rest, name)
        self.assertNotIn("\\", rest, "a backslash escape could spell a name the parser does not decode")

    def test_the_kaggle_and_door_secrets_reach_only_the_measure_step(self):
        steps = measuring(self.doc)
        self.assertEqual([step.get("name") for step in steps], [MEASURE_STEP])
        env = steps[0].get("env", {})
        self.assertIn("PIVOTAL_KAGGLE_URL", env)
        self.assertIn("PIVOTAL_KAGGLE_KEY", env)
        self.assertLessEqual(DOOR_SECRETS, set(env), "the measure step holds every door secret, so any spec can run")
        self.assertSecretsStayInMeasure(self.doc)

    def test_the_secret_guard_refuses_a_secret_outside_the_measure_step_in_any_case(self):
        """Mutants: a copy of the workflow with one probe step outside the measuring step. Each must be refused."""
        probes = [
            "${{ SECRETS.GH_TOKEN }}",
            "${{ SECRETS.PIVOTAL_KAGGLE_KEY }}",
            "${{ secrets.pivotal_kaggle_key }}",
            "${{ Secrets.gemini_api_key }}",
            "${{ " + chr(92) + "x73ecrets.GH_TOKEN }}",
        ]
        for expression in probes:
            with self.subTest(expression=expression):
                doc = copy.deepcopy(self.doc)
                job = next(iter(doc["jobs"].values()))
                job.setdefault("steps", []).append({"name": "Probe", "env": {"X": expression}, "run": "true"})
                with self.assertRaises(AssertionError):
                    self.assertSecretsStayInMeasure(doc)


if __name__ == "__main__":
    unittest.main()
