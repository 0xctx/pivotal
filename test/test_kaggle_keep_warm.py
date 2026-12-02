"""The kaggle keep-warm workflow (.github/workflows/kaggle-keep-warm.yml), read as a file.

It starts or keeps the Kaggle serve kernel up with no build, by running engine/modelsup.py, the rule models-up runs for a
build. The workflow is read with test_caller.parse, the stdlib subset of YAML the repo's workflow tests use. These are the
properties it must keep, each with the change that would break it:

- a manual dispatch is the only trigger, with a required input, ``model``, an optional ``experimental`` (default "false"), and
  nothing else;
- the budget is modelsup's: timeout-minutes is modelsup.JOB_MINUTES (38), WAIT_SECONDS is 12 minutes, and no repo variable
  names a budget (F8, test_factory's derivation);
- the job's token is read-only (contents: read), the checkout takes the action's default token input (no ``token:`` is
  named), no other step names a GitHub token, and the one checkout is this engine repository at the dispatched commit with
  persist-credentials false (F1);
- the Kaggle secrets reach only the one step that runs modelsup, and they are the names models-up reads (its slots), with
  the same values as models-up's step (a drift test);
- the inputs (the model and the experimental flag) arrive only through ``env:`` (F2), and no ``run:`` holds an expression;
- the guard refuses a run from a branch that is not the default one before any secret is in reach, and the gate fails the
  run unless ``kaggle_ok`` is exactly ``true``.

The step scripts are run under bash with a fake environment: nothing is contacted, and the shell runs in a temporary folder.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_caller import parse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import modelsup  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "kaggle-keep-warm.yml"
FACTORY = ROOT / ".github" / "workflows" / "factory.yml"
JOB = "warm"
GUARD_STEP = "Refuse a dispatch from another branch"
INSTALL_STEP = "Install the Kaggle CLI"
UP_STEP = "Start or keep the Kaggle session up"
GATE_STEP = "Fail unless the endpoint is warm"
MODELSUP_CALL = "exec python3 -I engine/modelsup.py"
# The up step's value for KAGGLE_EXPERIMENTAL: the dispatched input is "true" for the value "true" and empty otherwise, which
# modelsup.experimental_flag reads as false.
EXPERIMENTAL_EXPRESSION = "${{ inputs.experimental == 'true' && 'true' || '' }}"
# The up step's values that come from the dispatch rather than from models-up's own step (the drift test).
INPUT_EXPRESSIONS = {"KAGGLE_MODEL": "${{ inputs.model }}", "KAGGLE_EXPERIMENTAL": EXPERIMENTAL_EXPRESSION}
FULL_SHA_USE = re.compile(r"[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}")
SECRET_NAMES = {name + suffix for name in modelsup.SLOT_NAMES for suffix in modelsup.SLOT_SUFFIXES}
# The repo variables this workflow may read: the account pool, the prebuilt engine pin and the keyless switch, as models-up reads them.
VARIABLES = {"PIVOTAL_KAGGLE_ACCOUNT", "PIVOTAL_KAGGLE_ENGINE_DATASET", "PIVOTAL_KAGGLE_ENGINE_SHA256", "PIVOTAL_KEYLESS_CHECK"}
READ_ONLY = {"contents": "read"}
SCRATCH_ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}


def steps_of(doc):
    return [step for job in doc["jobs"].values() for step in job.get("steps", [])]


def named(doc, name):
    return step_named(steps_of(doc), name)


def step_named(steps, name):
    return next(step for step in steps if step.get("name") == name)


def secret_refs(node):
    """Every secrets.NAME a parsed step holds, in any case-sensitive spelling the parser decodes."""
    return set(re.findall(r"secrets\.(\w+)", json.dumps(node)))


def run_script(script: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    """A step's script under bash, with the given environment only, in a folder of its own."""
    with tempfile.TemporaryDirectory() as folder:
        return subprocess.run(["bash", "-c", script], cwd=folder, env={**SCRATCH_ENV, **env}, capture_output=True,
                              text=True, check=False, timeout=30)


class WorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.doc = parse(cls.text)
        cls.job = cls.doc["jobs"][JOB]

    def test_it_is_started_by_a_manual_dispatch_with_a_required_model_and_an_optional_experimental_input(self):
        self.assertEqual(set(self.doc["on"]), {"workflow_dispatch"})
        inputs = self.doc["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs), {"model", "experimental"})
        self.assertEqual(inputs["model"]["type"], "string")
        self.assertEqual(inputs["model"]["required"], "true", "parse keeps the scalar as written")

    def test_the_experimental_input_defaults_to_false_and_is_not_required(self):
        experimental = self.doc["on"]["workflow_dispatch"]["inputs"]["experimental"]
        self.assertEqual(experimental["type"], "string")
        self.assertEqual(experimental["default"], "false", "parse keeps the scalar as written")
        self.assertNotEqual(experimental.get("required"), "true")

    def test_a_dispatch_with_experimental_false_passes_an_empty_value_and_modelsup_reads_it_as_false(self):
        self.assertEqual(named(self.doc, UP_STEP)["env"]["KAGGLE_EXPERIMENTAL"], EXPERIMENTAL_EXPRESSION)
        # The expression's value for each dispatched input, mirrored in Python: "true" for "true", the empty string otherwise.
        for dispatched, passed, flag in (("false", "", False), ("", "", False), ("true", "true", True)):
            with self.subTest(dispatched=dispatched):
                value = "true" if dispatched == "true" else ""
                self.assertEqual(value, passed)
                self.assertIs(modelsup.experimental_flag({"KAGGLE_EXPERIMENTAL": value}), flag)

    def test_one_job_and_it_is_the_warm_job(self):
        self.assertEqual(list(self.doc["jobs"]), [JOB])

    def test_no_permission_beyond_contents_read(self):
        self.assertEqual(self.doc["permissions"], {})
        self.assertEqual(self.job["permissions"], READ_ONLY)

    def test_the_budget_is_modelsups_and_no_repo_variable_names_one(self):
        """WAIT_SECONDS and timeout-minutes are the budgets models-up has; this workflow may not change them (F8)."""
        self.assertEqual(modelsup.JOB_MINUTES, 38, "the timeout the factory's models-up job has, and this one must too")
        self.assertEqual(modelsup.WAIT_SECONDS, 12 * 60)
        self.assertEqual(int(self.job["timeout-minutes"]), modelsup.JOB_MINUTES)
        self.assertEqual(self.job["runs-on"], "ubuntu-24.04", "a GitHub-hosted runner, never a self-hosted one that keeps the key")
        names = set(re.findall(r"vars\.(\w+)", self.text))
        self.assertLessEqual(names, VARIABLES)
        self.assertFalse([name for name in names if "TIMEOUT" in name or "WAIT" in name])

    def test_one_concurrency_group_with_cancel_in_progress_off_and_the_comment_says_only_that(self):
        # The block is pinned as it is (no queue key). The comment says what the group does and no more: a waiting run may be
        # replaced by the next dispatch, which is GitHub's documented rule and which no run of this workflow has shown.
        self.assertEqual(self.doc["concurrency"], {"group": "kaggle-keep-warm", "cancel-in-progress": "false"})
        self.assertIn("# The group keeps two keep-warm runs from pushing at once.", self.text)
        self.assertIn("A run waiting behind another may be replaced by the next dispatch (GitHub's documented rule; UNMEASURED "
                      "here: no run of this workflow has been dispatched).", self.text)
        self.assertNotIn("is not cancelled by the next one", self.text)

    def test_no_github_token_reaches_any_step(self):
        for word in ("github.token", "GH_TOKEN", "GITHUB_TOKEN", "id-token"):
            with self.subTest(word=word):
                self.assertNotIn(word, self.text)
        self.assertIn("The job's token is read-only (contents: read)", self.text)
        self.assertIn("no other step names a GitHub token", self.text)
        self.assertNotIn("No step is given a GitHub token", self.text)
        self.assertNotIn("no step is given a GitHub token", self.text)

    def test_the_checkout_names_no_token_so_the_actions_default_applies(self):
        """The pinned checkout (actions/checkout v7.0.1, 3d3c42e) declares its ``token`` input with the default
        ``${{ github.token }}``, so the step takes the job's token unless ``with:`` names one. This file names none, keeps no
        credentials (persist-credentials: false), and the job's permissions bound that token to contents: read."""
        checkout = next(step for step in steps_of(self.doc) if step.get("uses", "").startswith("actions/checkout@"))
        self.assertNotIn("token", checkout["with"])
        self.assertEqual(checkout["with"]["persist-credentials"], "false")
        self.assertEqual(self.job["permissions"], READ_ONLY)

    def test_the_account_walk_the_comments_describe_is_modelsups_fall_through_set(self):  # mutant: "the first ... that answers" is red
        self.assertIn("With no PIVOTAL_KAGGLE_ACCOUNT the run warms slot 1.", self.text)
        self.assertIn("(FALL_THROUGH in engine/modelsup.py: " + ", ".join(modelsup.FALL_THROUGH) + ")", self.text)
        self.assertIn("It pushes at most once per account slot it tries", self.text)
        self.assertNotIn("the first Kaggle account slot that answers", self.text)

    def test_the_job_declares_no_environment_so_no_environment_rule_is_named(self):  # mutant: an environment: key is red
        self.assertNotIn("environment", self.job)
        self.assertIn("declares no `environment:`, so it names no GitHub Environment", self.text)

    def test_the_checkout_is_this_engine_repository_at_the_dispatched_commit_with_no_credentials(self):
        checkouts = [step for step in steps_of(self.doc) if step.get("uses", "").startswith("actions/checkout@")]
        self.assertEqual(len(checkouts), 1)
        self.assertIsNotNone(FULL_SHA_USE.fullmatch(checkouts[0]["uses"]), checkouts[0]["uses"])
        self.assertEqual(checkouts[0].get("with"), {"persist-credentials": "false"}, "only this repo, no repository: override")

    def test_the_kaggle_secrets_reach_only_the_one_step_that_runs_modelsup(self):
        for step in steps_of(self.doc):
            with self.subTest(step=step.get("name")):
                if step.get("name") == UP_STEP:
                    continue
                self.assertEqual(secret_refs(step), set(), "a secret is on a step that does not run modelsup")
        self.assertEqual(secret_refs(named(self.doc, UP_STEP)), SECRET_NAMES, "the names models-up reads, every slot")
        self.assertNotIn("secrets", json.dumps(self.doc["permissions"]))

    def test_the_up_step_reads_the_same_secrets_and_variables_as_models_up(self):
        """Drift test: the env of this step is models-up's, name for name and value for value, except the model."""
        factory = parse(FACTORY.read_text(encoding="utf-8"))
        models_up = step_named(factory["jobs"]["models-up"]["steps"], "Reuse, wait for or start the Kaggle session")
        ours = named(self.doc, UP_STEP)["env"]
        self.assertEqual(set(ours), set(models_up["env"]))
        # models-up takes the experimental flag from plan's output; this workflow takes it from its own input, the same switch.
        self.assertEqual(models_up["env"]["KAGGLE_EXPERIMENTAL"], "${{ needs.plan.outputs.kaggle_experimental }}")
        for name, value in models_up["env"].items():
            if name in INPUT_EXPRESSIONS:
                self.assertEqual(ours[name], INPUT_EXPRESSIONS[name], name)
            else:
                self.assertEqual(ours[name], value, name)

    def test_the_model_and_the_experimental_flag_arrive_only_through_env_and_no_run_line_holds_an_expression(self):
        self.assertEqual(named(self.doc, UP_STEP)["env"]["KAGGLE_MODEL"], "${{ inputs.model }}")
        self.assertEqual(named(self.doc, UP_STEP)["env"]["KAGGLE_EXPERIMENTAL"], EXPERIMENTAL_EXPRESSION)
        for step in steps_of(self.doc):
            if "run" in step:
                self.assertNotIn("${{", step["run"], step.get("name"))
        for line in self.text.splitlines():
            if line.lstrip().startswith(("- run:", "run:")):
                self.assertNotIn("${{", line)

    def test_the_up_step_execs_modelsup_and_the_gate_is_the_last_step(self):
        up = named(self.doc, UP_STEP)
        self.assertEqual(up["id"], "up")
        self.assertEqual(up["run"].strip(), MODELSUP_CALL)
        self.assertEqual(steps_of(self.doc)[-1].get("name"), GATE_STEP, "nothing runs after the step that holds the key")

    def test_the_install_step_holds_no_secret_and_pins_the_cli_as_models_up_does(self):
        install = named(self.doc, INSTALL_STEP)
        self.assertEqual(secret_refs(install), set())
        models_up = parse(FACTORY.read_text(encoding="utf-8"))["jobs"]["models-up"]["steps"]
        self.assertEqual(install["run"], step_named(models_up, INSTALL_STEP)["run"])

    def test_the_guard_is_the_first_step_and_holds_no_secret(self):
        self.assertEqual(steps_of(self.doc)[0].get("name"), GUARD_STEP)
        self.assertEqual(secret_refs(named(self.doc, GUARD_STEP)), set())

    def test_the_guard_compares_the_run_ref_with_the_repositorys_default_branch(self):
        # The guard's two inputs, pinned: DEFAULT_BRANCH must be the repository's default branch, not the run's own ref.
        self.assertEqual(
            named(self.doc, GUARD_STEP)["env"],
            {"REF_NAME": "${{ github.ref_name }}", "DEFAULT_BRANCH": "${{ github.event.repository.default_branch }}"},
        )

    def test_the_guard_refuses_any_branch_but_the_default_one_before_anything_else(self):
        script = named(self.doc, GUARD_STEP)["run"]
        ok = run_script(script, {"REF_NAME": "main", "DEFAULT_BRANCH": "main"})
        self.assertEqual(ok.returncode, 0, ok.stderr)
        for ref in ("feature", "main-copy", ""):
            with self.subTest(ref=ref):
                refused = run_script(script, {"REF_NAME": ref, "DEFAULT_BRANCH": "main"})
                self.assertEqual(refused.returncode, 1, refused.stderr)
                self.assertIn("runs from the default branch", refused.stderr)
        self.assertEqual(run_script(script, {"REF_NAME": "main", "DEFAULT_BRANCH": ""}).returncode, 1, "no default branch: refused")

    def test_the_gate_passes_only_a_warm_endpoint_and_names_the_reason_when_it_fails(self):
        script = named(self.doc, GATE_STEP)["run"]
        self.assertEqual(run_script(script, {"KAGGLE_OK": "true", "KAGGLE_WHY": "started"}).returncode, 0)
        for ok in ("false", "", "TRUE", "true ", "1"):
            with self.subTest(kaggle_ok=ok):
                refused = run_script(script, {"KAGGLE_OK": ok, "KAGGLE_WHY": "queued"})
                self.assertEqual(refused.returncode, 1)
                self.assertIn("not warm (queued)", refused.stderr)
        self.assertEqual(run_script(script, {"KAGGLE_OK": "", "KAGGLE_WHY": ""}).returncode, 1,
                         "no output written: no endpoint is warm")

    def test_the_gate_reads_the_up_step_outputs_through_env_only(self):
        gate = named(self.doc, GATE_STEP)
        self.assertEqual(gate["env"], {"KAGGLE_OK": "${{ steps.up.outputs.kaggle_ok }}",
                                       "KAGGLE_WHY": "${{ steps.up.outputs.kaggle_why }}"})
        self.assertNotIn("${{", gate["run"])

    def test_a_probe_step_outside_the_up_step_is_refused_by_the_secret_check(self):
        """Mutant: a copy of the workflow with one probe step that holds a Kaggle secret. The check must see it."""
        doc = json.loads(json.dumps(self.doc))
        doc["jobs"][JOB]["steps"].insert(1, {"name": "Probe", "env": {"X": "${{ secrets.KAGGLE_KEY }}"}, "run": "true"})
        found = [step.get("name") for step in steps_of(doc) if secret_refs(step) and step.get("name") != UP_STEP]
        self.assertEqual(found, ["Probe"])


class GuardScriptTest(unittest.TestCase):
    """The guard runs before anything else and holds no secret; these probes check its refusal is loud and early."""

    def test_the_refusal_names_the_default_branch_and_the_ref(self):
        doc = parse(WORKFLOW.read_text(encoding="utf-8"))
        result = run_script(named(doc, GUARD_STEP)["run"], {"REF_NAME": "dev", "DEFAULT_BRANCH": "main"})
        self.assertIn("(main)", result.stderr)
        self.assertIn("not from dev", result.stderr)


if __name__ == "__main__":
    unittest.main()
