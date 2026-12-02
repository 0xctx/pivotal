"""GitHub's permission ceiling on each call into a reusable workflow (caller-permission-ceiling).

ceiling.violations applies the rule to templates/caller.yml, to the caller piv init renders from it, to every workflow of
this repo, and to synthetic callers that pin each clause of the rule. The mutants drop one ``actions: read`` from a calling
job: each must be red, so a grant cannot go missing again without a test saying so. test_sandbox.py calls the same function.
"""

import copy
import unittest
from pathlib import Path

from test_caller import parse

import ceiling
from piv import init  # noqa: E402  (test_caller put gh-piv on the path)

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
CALLER = ROOT / "templates" / "caller.yml"
PIN_SHA = "1234567890abcdef1234567890abcdef12345678"  # the release SHA a rendered caller pins
CALLED = ("factory.yml", "land.yml")  # the workflows the template calls


def called_workflows() -> dict:
    return {name: parse((WORKFLOWS / name).read_text(encoding="utf-8")) for name in CALLED}


def call(job_perms=ceiling.ABSENT, nested=None, *, caller_top=ceiling.ABSENT, called_top=ceiling.ABSENT,
         uses=init.ENGINE_PLACEHOLDER + "/.github/workflows/w.yml@0000000000000000000000000000000000000000"):
    """A caller with one job that calls workflow w.yml, whose nested jobs are ``nested`` (job id -> the job's mapping)."""
    job = {"uses": uses}
    if job_perms is not ceiling.ABSENT:
        job["permissions"] = job_perms
    caller = {"jobs": {"caller": job}}
    if caller_top is not ceiling.ABSENT:
        caller["permissions"] = caller_top
    called = {"jobs": nested or {}}
    if called_top is not ceiling.ABSENT:
        called["permissions"] = called_top
    return caller, {"w.yml": called}


def check(job_perms=ceiling.ABSENT, nested=None, **kwargs) -> list[str]:
    caller, workflows = call(job_perms, nested, **kwargs)
    return ceiling.violations(caller, workflows)


class TemplateTest(unittest.TestCase):
    """The template's two factory calls and its land call, against the workflows they call. This is the rule GitHub applies."""

    @classmethod
    def setUpClass(cls):
        cls.caller = parse(CALLER.read_text(encoding="utf-8"))
        cls.workflows = called_workflows()

    def test_every_call_in_the_template_is_granted_what_its_nested_jobs_ask_for(self):
        self.assertEqual(ceiling.violations(self.caller, self.workflows), [])

    def test_the_template_calls_three_jobs_and_each_call_is_checked_against_its_workflow(self):
        calls = {j for j, job in self.caller["jobs"].items() if "uses" in job}
        self.assertEqual(calls, {"factory-trusted", "factory-untrusted", "land"})
        problems = ceiling.violations(self.caller, {})  # no workflow given: every call is then a problem, not a pass
        for job_id in calls:
            with self.subTest(job=job_id):
                self.assertTrue(any(f"cannot check calling job '{job_id}'" in p for p in problems), problems)

    def test_factory_untrusted_ceiling_carries_actions_read_for_the_nested_jobs_that_ask_for_it(self):
        """regate, publish and report ask for `actions: read`, and the untrusted caller is the ceiling of all three."""
        self.assertEqual(self.caller["jobs"]["factory-untrusted"]["permissions"].get("actions"), "read")

    def test_mutant_dropping_actions_read_from_factory_untrusted_is_red(self):
        mutant = copy.deepcopy(self.caller)
        mutant["jobs"]["factory-untrusted"]["permissions"].pop("actions", None)
        problems = ceiling.violations(mutant, self.workflows)
        self.assertTrue(problems)
        for nested in ("regate", "publish", "report"):
            self.assertTrue(any(f"nested job '{nested}'" in p and "'actions: read'" in p for p in problems), (nested, problems))

    def test_mutant_dropping_actions_read_from_factory_trusted_is_red(self):
        mutant = copy.deepcopy(self.caller)
        del mutant["jobs"]["factory-trusted"]["permissions"]["actions"]
        problems = ceiling.violations(mutant, self.workflows)
        self.assertTrue(any("nested job 'regate'" in p for p in problems), problems)
        self.assertTrue(all("factory-trusted" in p for p in problems), problems)

    def test_mutant_dropping_actions_read_from_land_is_red(self):
        mutant = copy.deepcopy(self.caller)
        del mutant["jobs"]["land"]["permissions"]["actions"]
        problems = ceiling.violations(mutant, self.workflows)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("nested job 'land'", problems[0])

    def test_mutant_land_ceiling_below_the_deploy_dispatch_write_is_red(self):
        """land.yml asks for actions: write (the deploy dispatch); a caller that grants only actions: read is refused by GitHub."""
        mutant = copy.deepcopy(self.caller)
        mutant["jobs"]["land"]["permissions"]["actions"] = "read"
        problems = ceiling.violations(mutant, self.workflows)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("nested job 'land'", problems[0])
        self.assertIn("'actions: write'", problems[0])

    def test_a_ceiling_wider_than_the_nested_jobs_need_still_passes(self):
        """The rule forbids a nested job more than the ceiling, never a ceiling wider than the nested jobs need."""
        mutant = copy.deepcopy(self.caller)
        mutant["jobs"]["factory-untrusted"]["permissions"]["actions"] = "write"
        self.assertEqual(ceiling.violations(mutant, self.workflows), [])


class RenderedCallerTest(unittest.TestCase):
    """The caller piv init writes is the template with its names filled in: its calls must pass the same rule."""

    def test_the_caller_piv_init_renders_passes_the_rule(self):
        text = init.render_caller(CALLER.read_text(encoding="utf-8"), PIN_SHA, workflows=["Check"])
        caller = parse(text)
        self.assertEqual({j for j, job in caller["jobs"].items() if "uses" in job}, {"factory-trusted", "factory-untrusted", "land"})
        self.assertTrue(all(job["uses"].startswith(f"{init.ENGINE_REPO}/.github/workflows/") for job in caller["jobs"].values()
                            if "uses" in job))
        self.assertEqual(ceiling.violations(caller, called_workflows(), engines=(init.ENGINE_REPO,)), [])

    def test_the_caller_piv_init_renders_with_no_names_passes_the_rule_too(self):  # mutant: the no-ci caller's calls lose a grant with the trigger
        text = init.render_caller(CALLER.read_text(encoding="utf-8"), PIN_SHA, workflows=[])
        caller = parse(text)
        self.assertNotIn("workflow_run", caller["on"])
        self.assertEqual(ceiling.violations(caller, called_workflows(), engines=(init.ENGINE_REPO,)), [])


class OwnWorkflowsTest(unittest.TestCase):
    """Each workflow of this repo is checked as a caller. None calls another reusable workflow today, so this holds vacuously;
    the local-call test below makes sure a local call is resolved and checked when one is added."""

    def test_every_workflow_of_this_repo_passes_as_a_caller(self):
        local = {p.name: parse(p.read_text(encoding="utf-8")) for p in sorted(WORKFLOWS.glob("*.yml"))}
        self.assertIn("factory.yml", local)
        for name, doc in local.items():
            with self.subTest(workflow=name):
                self.assertEqual(ceiling.violations(doc, local, engines=()), [])

    def test_a_local_call_resolves_to_the_file_and_is_checked(self):
        caller = {"jobs": {"regate-here": {"uses": "./.github/workflows/factory.yml", "permissions": {"contents": "read"}}}}
        problems = ceiling.violations(caller, called_workflows(), engines=())
        self.assertTrue(any("nested job 'regate'" in p and "'actions: read'" in p for p in problems), problems)


class RuleTest(unittest.TestCase):
    """Each clause of the rule, on a synthetic call."""

    def test_a_nested_read_fits_under_a_write_ceiling_and_a_nested_write_does_not_fit_under_a_read_one(self):
        self.assertEqual(check({"contents": "write"}, {"j": {"permissions": {"contents": "read"}}}), [])
        problems = check({"contents": "read"}, {"j": {"permissions": {"contents": "write"}}})
        self.assertEqual(len(problems), 1)
        self.assertIn("'contents: write'", problems[0])
        self.assertIn("'contents: read'", problems[0])

    def test_no_permission_fits_under_an_empty_ceiling(self):
        self.assertEqual(check({}, {"j": {"permissions": {}}}), [])

    def test_the_message_names_the_scope_and_the_levels_in_githubs_words(self):
        (problem,) = check({}, {"regate": {"permissions": {"actions": "read"}}})
        self.assertIn("nested job 'regate'", problem)
        self.assertIn("requesting 'actions: read'", problem)
        self.assertIn("only allowed 'actions: none'", problem)

    def test_a_nested_job_with_no_block_inherits_the_called_workflows_top_block(self):
        self.assertEqual(check({}, {"j": {}}, called_top={"actions": "read"}), [
            "nested job 'j' of w.yml is requesting 'actions: read', but the calling job 'caller' is only allowed 'actions: none'"])
        self.assertEqual(check({"actions": "read"}, {"j": {}}, called_top={"actions": "read"}), [])

    def test_a_nested_job_with_neither_block_is_the_repository_default_and_is_flagged(self):
        (problem,) = check({"contents": "write"}, {"j": {"steps": []}})
        self.assertIn("repository default", problem)

    def test_a_calling_job_with_no_block_is_flagged_because_its_ceiling_is_the_default(self):
        (problem,) = check(ceiling.ABSENT, {"j": {"permissions": {}}})
        self.assertIn("calling job 'caller' has no permissions block", problem)

    def test_a_calling_job_inherits_the_callers_top_block(self):
        self.assertEqual(check(ceiling.ABSENT, {"j": {"permissions": {"contents": "read"}}}, caller_top={"contents": "read"}), [])
        self.assertEqual(len(check(ceiling.ABSENT, {"j": {"permissions": {"actions": "read"}}}, caller_top={})), 1)

    def test_a_scope_neither_block_names_is_at_the_default_of_each_block(self):
        self.assertEqual(check({"contents": "write"}, {"j": {"permissions": "read-all"}}), [
            "nested job 'j' of w.yml is requesting 'any other scope: read', but the calling job 'caller' is only allowed "
            "'any other scope: none'"])

    def test_read_all_and_write_all_are_the_same_level_on_every_scope(self):
        self.assertEqual(check("read-all", {"j": {"permissions": "read-all"}}), [])
        self.assertEqual(check("write-all", {"j": {"permissions": "write-all"}}), [])
        self.assertNotEqual(check("read-all", {"j": {"permissions": "write-all"}}), [])
        self.assertEqual(check("write-all", {"j": {"permissions": {"checks": "write"}}}), [])
        self.assertNotEqual(check({"contents": "read"}, {"j": {"permissions": "write-all"}}), [])

    def test_a_shorthand_or_level_this_check_does_not_know_is_a_problem_not_a_pass(self):
        for perms in ("admin-all", {"contents": "admin"}, {"contents": None}):
            with self.subTest(perms=perms):
                (problem,) = check(perms, {"j": {"permissions": {}}})
                self.assertIn("cannot check calling job 'caller'", problem)
        (problem,) = check({}, {"j": {"permissions": ["contents"]}})
        self.assertIn("cannot check", problem)

    def test_a_null_permissions_key_is_a_problem_and_not_the_absent_default(self):
        (problem,) = check({}, {"j": {"permissions": None}})
        self.assertIn("cannot check", problem)

    def test_a_call_that_is_not_one_of_this_repos_workflows_is_refused(self):
        for uses in ("other/repo/.github/workflows/w.yml@abc", init.ENGINE_PLACEHOLDER + "/.github/workflows/nope.yml@abc",
                     "./.github/workflows/other.yml", "docker://alpine"):
            with self.subTest(uses=uses):
                caller, _ = call({}, {}, uses=uses)
                problems = ceiling.violations(caller, {"w.yml": {"jobs": {}}}, engines=(init.ENGINE_PLACEHOLDER,))
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("cannot check calling job 'caller'", problems[0])

    def test_a_nested_job_that_calls_a_workflow_of_its_own_is_refused_not_followed(self):
        problems = check({"contents": "read"}, {"j": {"uses": "./.github/workflows/x.yml"}})
        self.assertEqual(len(problems), 1)
        self.assertIn("does not follow", problems[0])

    def test_a_called_workflow_that_was_not_given_is_refused(self):
        caller, _ = call({})
        self.assertEqual(len(ceiling.violations(caller, {})), 1)

    def test_a_caller_with_no_calls_has_nothing_to_check(self):
        self.assertEqual(ceiling.violations({"jobs": {"build": {"runs-on": "ubuntu-24.04", "steps": []}}}, {}), [])

    def test_a_caller_with_no_jobs_mapping_is_a_problem_not_a_pass(self):
        for caller in ({}, {"jobs": None}, {"jobs": ["build"]}):
            with self.subTest(caller=caller):
                self.assertEqual(len(ceiling.violations(caller, {})), 1)


if __name__ == "__main__":
    unittest.main()
