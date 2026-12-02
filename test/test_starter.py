"""The starter repo (starter/) and its renderer (tools/render_starter.py): what a user gets from "Use this template".

The caller is rendered by the same function piv init uses (gh-piv/piv/init.py render_caller), and a test compares the
rendered file with what piv init writes through the fake gh (test/fakegh.py). No test reaches GitHub or Kaggle.

Each test names the mutant it is red against, in a comment on its def line.
"""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import fakegh
import fakekaggle
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gh-piv"))
sys.path.insert(0, str(ROOT / "tools"))

from engine import job, route  # noqa: E402
from piv import cli, init, serve  # noqa: E402
import render_starter  # noqa: E402

RENDERER = ROOT / "tools" / "render_starter.py"
STARTER = ROOT / "starter"
README = STARTER / "README.md"
FORM = STARTER / ".github" / "ISSUE_TEMPLATE" / "ask-pivotal.yml"
SHA = "1234567890abcdef1234567890abcdef12345678"
ZEROS = "0" * 40
URL = "https://pivotal-serve.ngrok-free.app"  # the endpoint an ngrok static domain gives
TOKEN = "2ngrok-TOKENvalue_1234567890"  # a stand-in ngrok authtoken
REPO = "you/my-app"  # the repo a user makes from the template; piv init writes its caller there
CHECK = "test -s README.md"  # the check the starter names: no toolchain, and it fails on an empty README
STARTER_WORKFLOW = "Check"  # the starter's own workflow, which runs CHECK on push; the caller's red-main trigger watches it
PAGES_WORKFLOW = "Pages"  # the starter's Pages workflow: publishes site/ on a push to the default branch, and the caller watches it too
PAGES_FILE = STARTER / ".github" / "workflows" / "pages.yml"
SITE_INDEX = STARTER / "site" / "index.html"
PAGES_ACTIONS = {"actions/checkout", "actions/configure-pages", "actions/upload-pages-artifact", "actions/deploy-pages"}
# A pinned uses line, as the file writes it: the action, a full commit SHA, and the release it is pinned at.
PINNED_USES = re.compile(r"uses: (\S+)@([0-9a-f]{40}) # (v\d+\.\d+\.\d+)$", re.MULTILINE)
TYPO_WORD = "reqeust"  # the deliberate typo the first issue fixes (the demo's whole point)
OPTIONAL_PRESET = "free-api"  # kept out of the starter's steps
BACKTICKED = re.compile(r"`([^`\n]+)`")
# A variable the README sets: "`PIVOTAL_CHECK` with the value `test -s README.md`", read as (name, value).
VARIABLE_LINE = re.compile(r"`(PIVOTAL_[A-Z_]+)` with the value `([^`\n]+)`")
SECRET_STEP_HEADINGS = ("(a)", "(b)", "(c)")


def run_renderer(sha: str, out: Path) -> subprocess.CompletedProcess:
    """tools/render_starter.py as the release runs it: a subprocess, RELEASE_SHA and OUTDIR as arguments."""
    return subprocess.run([sys.executable, str(RENDERER), sha, str(out)], capture_output=True, text=True, timeout=60)


def rendered(testcase: unittest.TestCase) -> Path:
    """The starter rendered for SHA into a fresh directory that the test removes."""
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    out = Path(tmp.name) / "starter"
    done = run_renderer(SHA, out)
    testcase.assertEqual(done.returncode, 0, done.stderr)
    return out


def default_preset_secrets() -> set[str]:
    """The repo secrets the default preset needs, read from its entries (engine/route.py) and the Kaggle names the models-up
    job and the endpoint read. A name that is not a repo secret (NGROK_AUTHTOKEN goes into the Kaggle dataset) is left out."""
    preset = route.load_preset(ROOT / "presets" / f"{init.DEFAULT_PRESET}.json")
    doors = {entry.door for entries in preset.tiers.values() for entry in entries}
    names = {name for door in doors for name in route.DOOR_SECRETS[door]}
    if "kaggle" in doors:
        names |= {init.KAGGLE_URL, serve.KAGGLE_USERNAME, serve.KAGGLE_KEY}
    return names & set(init.SECRETS)


class CallerTest(unittest.TestCase):
    """The starter's caller is the caller piv init writes for the same release: one renderer, no copy."""

    def piv_init_caller(self) -> str:
        """The caller file's text as piv init writes it into a repo made from the starter (its Check workflow is there), through the fake gh, for SHA."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gh = fakegh.FakeGh(Path(tmp.name) / "bin")
        template = (ROOT / init.CALLER_PATH).read_text(encoding="utf-8")
        gh.route(f"api repos/{init.ENGINE_REPO}/releases/latest", fakegh.ok(json.dumps({"tag_name": "v1.0.0"})))
        gh.route(f"api repos/{init.ENGINE_REPO}/commits/v1.0.0", fakegh.ok(json.dumps({"sha": SHA})))
        gh.route(f"templates/caller.yml?ref={SHA}", fakegh.ok(template))
        gh.route(f"api repos/{REPO}/contents/{init.WORKFLOW_PATH}", fakegh.not_found())  # no caller yet: piv init creates it
        gh.route(f"api -X PUT repos/{REPO}/contents/{init.WORKFLOW_PATH}", fakegh.ok("{}"))
        gh.route("repo view", fakegh.ok(json.dumps({"visibility": "public"})))
        for write in ("variable set", "secret set", "label create", "repo edit"):
            gh.route(write, fakegh.ok())
        gh.route(f"api repos/{REPO}/actions/permissions/workflow",
                 fakegh.ok(json.dumps({"can_approve_pull_request_reviews": True})))
        for name in init.VARIABLES:
            gh.route(f"api repos/{REPO}/actions/variables/{name}", fakegh.not_found())
        gh.route(f"api repos/{REPO}/actions/workflows", fakegh.ok(json.dumps({"total_count": 2, "workflows": [
            {"name": STARTER_WORKFLOW, "path": ".github/workflows/check.yml"},
            {"name": PAGES_WORKFLOW, "path": ".github/workflows/pages.yml"}]})))
        gh.route("api user", fakegh.ok(json.dumps({"login": "you"})), exact=True)
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["init", REPO, "--check", CHECK], gh.env(), out, err, terminal=lambda: False)
        self.assertEqual(code, 0, err.getvalue())
        puts = [c for c in gh.calls() if c["args"][:3] == ["api", "-X", "PUT"] and REPO in c["args"][3]]
        self.assertEqual(len(puts), 1, "piv init should write the caller once")
        return base64.b64decode(json.loads(puts[0]["stdin"])["content"]).decode("utf-8")

    def test_the_starter_caller_is_byte_identical_to_the_one_piv_init_writes(self):  # mutant: the renderer copies templates/caller.yml unrendered
        out = rendered(self)
        self.assertEqual((out / init.WORKFLOW_PATH).read_bytes(), self.piv_init_caller().encode("utf-8"))

    def test_the_starter_caller_is_pinned_to_the_release_and_watches_the_check_and_pages_workflows(self):  # mutant: the pin is left at zeros, or workflows: ["CI"], or Pages is not watched
        text = (rendered(self) / init.WORKFLOW_PATH).read_text(encoding="utf-8")
        self.assertNotIn(ZEROS, text)
        self.assertNotIn(init.ENGINE_PLACEHOLDER, text)
        self.assertIn(f'engine_sha: "{SHA}"', text)
        self.assertIn(f'workflows: ["{STARTER_WORKFLOW}", "{PAGES_WORKFLOW}"]', text, "a red main must file an incident: the caller watches Check and Pages")

    def test_the_renderer_lists_the_starter_workflows_by_their_names(self):  # mutant: a workflow's name is read from its file name, not its name: line
        self.assertEqual(render_starter.starter_workflow_names(STARTER), [STARTER_WORKFLOW, PAGES_WORKFLOW])

    def test_the_starter_check_workflow_is_named_check_and_runs_the_check_on_push(self):  # mutant: the workflow is renamed, or runs another command
        workflow = yaml.safe_load((STARTER / ".github" / "workflows" / "check.yml").read_text(encoding="utf-8"))
        self.assertEqual(workflow["name"], STARTER_WORKFLOW)
        triggers = workflow.get("on", workflow.get(True))  # PyYAML reads a bare "on" key as a boolean
        self.assertIn("push", triggers)
        steps = [step.get("run") for step in workflow["jobs"]["check"]["steps"] if "run" in step]
        self.assertEqual(steps, [CHECK])

    def test_a_release_that_is_not_a_full_commit_sha_writes_nothing(self):  # mutant: the SHA check is skipped, so "v1.0" becomes the pin
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "starter"
        done = run_renderer("v1.0", out)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(out.exists(), "a refused render must write nothing")

    def test_an_all_zero_release_sha_is_the_placeholder_and_writes_nothing(self):  # mutant: the all-zero check is dropped, so the placeholder is written as the pin
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "starter"
        done = run_renderer(ZEROS, out)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("placeholder", done.stderr)
        self.assertFalse(out.exists(), "a refused render must write nothing")
        with self.assertRaises(render_starter.RenderError):
            render_starter.render(ROOT, ZEROS, Path(tmp.name) / "direct")
        self.assertFalse((Path(tmp.name) / "direct").exists())

    def test_a_starter_with_a_caller_of_its_own_is_refused(self):  # mutant: the caller copy in starter/ is written over, not refused
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = Path(tmp.name) / "source"
        (source / "templates").mkdir(parents=True)
        shutil.copy(ROOT / init.CALLER_PATH, source / "templates" / "caller.yml")
        shutil.copytree(STARTER, source / "starter")
        (source / "starter" / init.WORKFLOW_PATH).parent.mkdir(parents=True, exist_ok=True)
        (source / "starter" / init.WORKFLOW_PATH).write_text("a hand-copied caller\n", encoding="utf-8")
        with self.assertRaises(render_starter.RenderError):
            render_starter.render(source, SHA, Path(tmp.name) / "out")
        self.assertFalse((Path(tmp.name) / "out").exists())

    def test_a_render_into_a_directory_that_already_holds_files_is_refused(self):  # mutant: the non-empty OUTDIR check is skipped
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "starter"
        out.mkdir()
        (out / "keep.txt").write_text("not ours\n", encoding="utf-8")
        done = run_renderer(SHA, out)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["keep.txt"])


class StarterFilesTest(unittest.TestCase):
    def test_the_starter_has_its_readme_and_its_issue_form_and_the_caller_renders_beside_them(self):  # mutant: README.md is not copied
        out = rendered(self)
        self.assertTrue((out / "README.md").is_file())
        self.assertTrue((out / ".github" / "ISSUE_TEMPLATE" / "ask-pivotal.yml").is_file())
        self.assertTrue((out / init.WORKFLOW_PATH).is_file())

    def test_the_issue_form_applies_the_pivotal_label_and_asks_one_question(self):  # mutant: labels: [] or a label other than pivotal
        form = yaml.safe_load(FORM.read_text(encoding="utf-8"))
        self.assertEqual(form["labels"], ["pivotal"])
        body = form["body"]
        self.assertEqual([field["type"] for field in body], ["textarea"])
        self.assertEqual(body[0]["attributes"]["label"], "What should change")

    def test_the_check_command_passes_on_the_starter_readme_and_fails_on_an_empty_one(self):  # mutant: the renderer does not copy README.md
        out = rendered(self)
        self.assertEqual(subprocess.run(["sh", "-c", CHECK], cwd=out).returncode, 0)
        (out / "README.md").write_text("", encoding="utf-8")
        self.assertNotEqual(subprocess.run(["sh", "-c", CHECK], cwd=out).returncode, 0)


class PagesWorkflowTest(unittest.TestCase):
    """The starter's Pages workflow: it publishes the site/ folder on a push to the default branch, and nothing else."""

    def setUp(self):
        self.text = PAGES_FILE.read_text(encoding="utf-8")
        self.workflow = yaml.safe_load(self.text)
        self.triggers = self.workflow.get("on", self.workflow.get(True))  # PyYAML reads a bare "on" key as a boolean
        self.jobs = self.workflow["jobs"]

    def steps(self) -> list[dict]:
        return [step for job in self.jobs.values() for step in job["steps"]]

    def test_the_pages_workflow_is_named_pages_so_the_caller_watches_it(self):  # mutant: the name: line is dropped, so the red-main trigger cannot watch it
        self.assertEqual(self.workflow["name"], PAGES_WORKFLOW)

    def test_the_pages_workflow_runs_on_a_push_or_a_dispatch_and_never_on_a_pull_request_or_an_issue(self):  # mutant: pull_request or issues is added
        """workflow_dispatch is the one trigger beyond the push: a land (PIVOTAL_DEPLOY_WORKFLOWS names this file) starts it. Mutant:
        drop it, and a land deploys nothing: red (test_the_pages_workflow_can_be_dispatched_by_a_land)."""
        self.assertEqual(set(self.triggers), {"push", "workflow_dispatch"})

    def test_the_pages_workflow_can_be_dispatched_by_a_land(self):  # mutant: the trigger is dropped, or the default-branch guard is
        self.assertIn("workflow_dispatch", self.triggers)
        self.assertIn("github.ref == format('refs/heads/{0}', github.event.repository.default_branch)", self.jobs["build"]["if"])

    def test_the_push_trigger_watches_only_the_site_folder_and_this_workflow(self):  # mutant: the paths filter is dropped, so every push deploys
        self.assertEqual(self.triggers["push"], {"paths": ["site/**", ".github/workflows/pages.yml"]})

    def test_both_jobs_run_only_on_the_default_branch(self):  # mutant: the default-branch condition is dropped from the build job
        condition = self.jobs["build"]["if"]
        self.assertIn("refs/heads/", condition)
        self.assertIn("github.event.repository.default_branch", condition)
        self.assertEqual(self.jobs["deploy"]["needs"], "build", "deploy runs only after build, so a skipped build skips it too")

    def test_only_the_deploy_job_holds_pages_and_id_token_write_and_everything_else_reads_contents(self):  # mutant: pages: write moves to the build job
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["build"]["permissions"], {"contents": "read"})
        self.assertEqual(self.jobs["deploy"]["permissions"], {"pages": "write", "id-token": "write"})

    def test_the_deploy_job_publishes_to_the_github_pages_environment_so_its_url_shows_the_site(self):  # mutant: the environment url is dropped
        self.assertEqual(self.jobs["deploy"]["environment"],
                         {"name": "github-pages", "url": "${{ steps.deployment.outputs.page_url }}"})
        deploys = [s for s in self.jobs["deploy"]["steps"] if str(s.get("uses", "")).startswith("actions/deploy-pages@")]
        self.assertEqual([s.get("id") for s in deploys], ["deployment"])

    def test_the_site_folder_is_uploaded_as_it_is_and_no_step_runs_a_command(self):  # mutant: path is "." so the whole repo is published, or a run step builds
        self.assertEqual([s for s in self.steps() if "run" in s], [], "the starter publishes static files: no build step")
        uploads = [s["with"]["path"] for s in self.steps() if str(s.get("uses", "")).startswith("actions/upload-pages-artifact@")]
        self.assertEqual(uploads, ["site"])

    def test_every_action_is_one_of_the_four_named_actions_pinned_by_a_full_commit_sha(self):  # mutant: a tag such as @v5 replaces a SHA
        uses_lines = re.findall(r"uses: .*", self.text)
        pinned = PINNED_USES.findall(self.text)
        self.assertEqual(len(pinned), len(uses_lines), uses_lines)
        self.assertEqual({name for name, _sha, _tag in pinned}, PAGES_ACTIONS)

    def test_checkout_keeps_no_credentials_in_the_build_job(self):  # mutant: persist-credentials is left at its default, true
        checkout = [s for s in self.jobs["build"]["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")]
        self.assertEqual([s["with"]["persist-credentials"] for s in checkout], [False])

    def test_the_pages_workflow_reads_no_secret(self):  # mutant: a secrets. reference is added to a step
        self.assertNotIn("secrets.", self.text)

    def test_the_renderer_writes_the_pages_workflow_and_the_site_folder_byte_for_byte(self):  # mutant: the renderer drops the new files
        out = rendered(self)
        self.assertEqual((out / ".github" / "workflows" / "pages.yml").read_bytes(), PAGES_FILE.read_bytes())
        self.assertEqual((out / "site" / "index.html").read_bytes(), SITE_INDEX.read_bytes())

    def test_the_starter_site_has_a_page_for_the_workflow_to_publish(self):  # mutant: site/index.html is missing, so the deploy has nothing to publish
        self.assertTrue(SITE_INDEX.is_file())
        self.assertIn("<h1>", SITE_INDEX.read_text(encoding="utf-8"))


class ReadmeTest(unittest.TestCase):
    def setUp(self):
        self.text = README.read_text(encoding="utf-8")
        self.named = set(BACKTICKED.findall(self.text))

    def test_the_readme_names_exactly_the_secrets_the_default_preset_needs(self):  # mutant: GROQ_API_KEY dropped; mutant: OPENAI_API_KEY added
        expected = default_preset_secrets()
        self.assertTrue(expected, "the default preset reaches no secret: the test would prove nothing")
        named = {name for name in self.named if name in init.SECRETS}
        self.assertEqual(named, expected)

    def test_the_readme_sets_the_two_variables_that_the_engine_refuses_unset(self):  # mutant: PIVOTAL_PRESET dropped, or set to another preset
        # PIVOTAL_LEVEL is not one of them: unset it is "prepare" (job.read_level). The other two have no default at all.
        self.assertEqual(job.read_level(""), "prepare")
        with self.assertRaises(job.JobError):
            job.read_preset_name("")
        with self.assertRaises(job.JobError):
            job.read_start("", "", "go")
        values = dict(VARIABLE_LINE.findall(self.text))
        self.assertEqual(values.get("PIVOTAL_CHECK"), CHECK, values)
        self.assertEqual(values.get("PIVOTAL_PRESET"), init.DEFAULT_PRESET, values)

    def test_the_readme_keeps_the_optional_preset_out_of_its_steps(self):  # mutant: the README names free-api
        self.assertNotIn(OPTIONAL_PRESET, self.text)

    def test_the_readme_names_the_eight_labels_piv_init_creates(self):  # mutant: pivotal:landed dropped (ack refuses a missing label)
        for label, _colour, _text in init.LABELS:
            self.assertIn(label, self.named, label)

    def test_the_readme_has_its_three_phases_in_order(self):  # mutant: (b) and (c) merged, or the (a) heading dropped
        headings = [line for line in self.text.splitlines() if line.startswith("## ")]
        found = [next((h for h in headings if phase in h), None) for phase in SECRET_STEP_HEADINGS]
        self.assertTrue(all(found), found)
        self.assertEqual(len(set(found)), 3)
        self.assertEqual([headings.index(h) for h in found], sorted(headings.index(h) for h in found))

    def test_the_readme_runs_no_terminal_command_and_starts_kaggle_setup_from_the_actions_tab(self):  # mutant: a gh piv command comes back into a block
        blocks = re.findall(r"```[a-z]*\n(.*?)```", self.text, re.DOTALL)
        commands = [line for block in blocks for line in block.splitlines() if "gh piv" in line]
        self.assertEqual(commands, [], commands)
        phase_a = " ".join(self.text.split("## (a)", 1)[1].split("## (b)", 1)[0].split())
        self.assertIn("Actions, then Kaggle setup, then Run workflow", phase_a)

    def test_the_readme_has_the_deliberate_typo_the_first_issue_fixes(self):  # mutant: the typo is corrected
        self.assertIn(TYPO_WORD, self.text)

    def test_the_readme_gives_a_second_repo_the_rotate_command_and_its_warning(self):  # mutant: the rotate line is dropped, or the run is offered for a second repo
        flat_text = " ".join(self.text.split())
        self.assertIn("cannot use this run", flat_text)
        self.assertIn("`gh piv kaggle rotate you/app1 you/app2 --only`", flat_text)
        self.assertIn("Each repo you leave out keeps the old key, which the endpoint no longer accepts.", flat_text)
        self.assertLess(self.text.index("`gh piv kaggle rotate"), self.text.index("## (b)"), "the rotate path sits in phase (a)")

    def test_the_readme_asks_for_the_private_check_after_the_run_creates_the_dataset(self):  # mutant: the Kaggle privacy check is dropped
        flat_text = " ".join(self.text.split())
        self.assertIn("Confirm in Kaggle that the dataset shows as private.", flat_text)
        self.assertLess(flat_text.index("Run workflow"), flat_text.index("Confirm in Kaggle that the dataset shows as private."))

    def test_phases_a_to_c_are_tagged_by_inspection_not_yet_run_live(self):  # mutant: the tag is dropped from (a), (b) or (c)
        for phase in ("## (a)", "## (b)", "## (c)"):
            body = self.text.split(phase, 1)[1].split("\n## ", 1)[0]
            self.assertIn("by inspection, not yet run live", " ".join(body.split()).lower(), phase)

    def test_the_readme_names_the_one_pages_setting_in_phase_b_before_the_first_change(self):  # mutant: the Pages setting is dropped, or moves into (c)
        self.assertIn("Settings, then Pages, then Source: GitHub Actions", self.text)
        self.assertLess(self.text.index("Source: GitHub Actions"), self.text.index("## (c)"))
        self.assertGreater(self.text.index("Source: GitHub Actions"), self.text.index("## (b)"))

    def test_the_readme_says_the_site_folder_and_where_its_address_appears(self):  # mutant: the site/ folder or the address line is dropped
        flat_text = " ".join(self.text.split())
        self.assertIn("publishes the site/ folder", flat_text)
        self.assertIn("https://you.github.io/my-app/", flat_text)
        self.assertIn("github-pages", flat_text)

    def test_the_readme_does_not_state_the_pages_free_account_rule_as_fact(self):  # mutant: the unchecked public-repo rule comes back as a fact
        self.assertNotIn("public repo", " ".join(self.text.split()))

    def test_the_readme_says_only_pages_is_wired_in_and_names_no_other_host(self):  # mutant: another host is named as wired or as existing
        flat_text = " ".join(self.text.split())
        self.assertIn("Only GitHub Pages is wired in.", flat_text)
        self.assertNotIn("other free hosts exist", flat_text.lower())

    def test_the_readme_says_a_failed_pages_run_files_an_incident_and_a_land_does_not_start_it(self):  # mutant: the incident or the land caveat is dropped
        flat_text = " ".join(self.text.split())
        self.assertIn("A failed Pages run on the default branch files an incident", flat_text)
        self.assertIn("merge the pull request yourself to see the site", flat_text)

    def test_the_readme_has_a_browser_only_way_to_see_the_site(self):  # mutant: nothing asks for a change to site/, so there is no site to see
        self.assertIn("site/index.html", self.text)
        self.assertIn("see your site", " ".join(self.text.split()))



SETUP_TEMPLATE = ROOT / "templates" / "kaggle-setup.yml"
SETUP_FILE = ".github/workflows/kaggle-setup.yml"  # where the starter renders the workflow
SETUP_JOB = "setup"
INSTALL_STEP = "Install the pinned Kaggle CLI"  # the run links the fake kaggle where this step would install the real one
SETUP_TOKEN = "setup-token-FAKE"  # stands in for the fine-grained token PIVOTAL_SETUP_TOKEN: the tests hold no real one
KAGGLE_API = "KGAT_" + "0123456789abcdef0123456789abcdef"  # stands in for the Kaggle API token, built from parts
KAGGLE_USER = "ada"
ACTOR = "you"  # the user who starts the run: the owner of REPO
DEFAULT_BRANCH = "main"
EXPRESSION = re.compile(r"\$\{\{\s*([^}]*?)\s*\}\}")
SECRETS_READ = {"PIVOTAL_SETUP_TOKEN", "KAGGLE_USERNAME", "KAGGLE_API_TOKEN", "NGROK_AUTHTOKEN", "PIVOTAL_KAGGLE_URL"}
ACTION_PIN = re.compile(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}")
PAIR_NAMES = "PIVOTAL_KAGGLE_URL\nPIVOTAL_KAGGLE_KEY\n"  # what `gh secret list --json name` answers once both are set
NO_DATASET = fakegh.fail("kaggle: 404 Not Found: no such dataset\n")


def expand(text: str, values: dict[str, str]) -> str:
    """The text with each ${{ expression }} replaced by its value. An expression the test has no value for fails the test."""
    def replace(match: re.Match) -> str:
        expr = match.group(1)
        if expr not in values:
            raise AssertionError(f"the workflow reads {{{{ {expr} }}}} and the test supplies no value for it")
        return values[expr]
    return EXPRESSION.sub(replace, text)


def setup_steps(workflow: dict) -> list[dict]:
    return workflow["jobs"][SETUP_JOB]["steps"]


class SetupWorkflowTest(unittest.TestCase):
    """The rendered Kaggle setup workflow, read as text and YAML: its triggers, its permissions and its pins."""

    def setUp(self):
        self.text = (rendered(self) / SETUP_FILE).read_text(encoding="utf-8")
        self.workflow = yaml.safe_load(self.text)
        self.steps = setup_steps(self.workflow)

    def test_the_starter_renders_the_setup_workflow_pinned_to_the_release(self):  # mutant: the template is copied with the zero pin
        self.assertNotIn(ZEROS, self.text)
        self.assertNotIn(init.ENGINE_PLACEHOLDER, self.text)
        checkout = next(step for step in self.steps if str(step.get("uses", "")).startswith("actions/checkout"))
        self.assertEqual(checkout["with"]["repository"], init.ENGINE_REPO)
        self.assertEqual(checkout["with"]["ref"], SHA, "the engine must be checked out at the release SHA the caller pins")
        self.assertIs(checkout["with"]["persist-credentials"], False)

    def test_the_workflow_is_named_kaggle_setup_and_started_only_from_the_actions_tab(self):  # mutant: a push or a schedule trigger added
        self.assertEqual(self.workflow["name"], "Kaggle setup")
        triggers = self.workflow.get("on", self.workflow.get(True))  # PyYAML reads a bare "on" key as a boolean
        self.assertEqual(set(triggers), {"workflow_dispatch"})
        rotate = triggers["workflow_dispatch"]["inputs"]["rotate"]
        self.assertEqual((rotate["type"], rotate["default"]), ("boolean", False), "rotate must be a boolean that is off by default")

    def test_the_workflow_holds_no_token_by_default_and_the_job_reads_contents_only(self):  # mutant: the top-level or job permissions widened
        self.assertEqual(self.workflow["permissions"], {})
        self.assertEqual(self.workflow["jobs"][SETUP_JOB]["permissions"], {"contents": "read"})

    def test_one_run_at_a_time_and_a_running_run_is_not_cancelled(self):  # mutant: cancel-in-progress true, which can stop a dataset write
        self.assertEqual(self.workflow["concurrency"], {"group": "kaggle-setup", "cancel-in-progress": False})

    def test_the_one_write_token_is_read_only_as_gh_token_and_nothing_else_holds_it(self):  # mutant: the token reaches kaggle, or a permissions key
        for step in self.steps:
            for name, value in (step.get("env") or {}).items():
                if "PIVOTAL_SETUP_TOKEN" in str(value):
                    self.assertEqual(name, "GH_TOKEN", step.get("name"))
        self.assertEqual(set(re.findall(r"secrets\.([A-Z_]+)", self.text)), SECRETS_READ)

    def test_no_run_script_reads_an_expression_so_no_input_reaches_the_shell_inline(self):  # F2 mutant: ${{ inputs.rotate }} inside a run
        for step in self.steps:
            self.assertNotIn("${{", step.get("run", ""), step.get("name"))

    def test_every_third_party_action_is_pinned_by_a_full_commit_sha(self):  # mutant: @v7 for actions/checkout
        uses = [step["uses"] for step in self.steps if "uses" in step]
        self.assertTrue(uses)
        for ref in uses:
            self.assertRegex(ref, ACTION_PIN)

    def test_the_caller_still_watches_only_the_starters_check_workflow(self):  # mutant: the setup workflow is named as a watched workflow
        names = render_starter.starter_workflow_names(STARTER)
        self.assertEqual(names, [STARTER_WORKFLOW, "Pages"])
        self.assertNotIn("Kaggle setup", names)

    def test_the_workflow_runs_the_same_piv_command_the_terminal_runs(self):  # mutant: the workflow runs its own copy of the Kaggle steps
        runs = "\n".join(step.get("run", "") for step in self.steps)
        self.assertIn('"$ENGINE_CLI" "${args[@]}"', runs)
        self.assertIn('args=(kaggle setup "$REPO")', runs)
        self.assertIn('args=(kaggle rotate "$REPO" --only)', runs)


class SetupRendererTest(unittest.TestCase):
    """tools/render_starter.py refuses a setup template it cannot pin, and writes nothing when it refuses."""

    def source_with(self, root: Path, template: str) -> Path:
        source = root / "source"
        shutil.copytree(STARTER, source / "starter")
        (source / "templates").mkdir(parents=True)
        shutil.copy(ROOT / init.CALLER_PATH, source / "templates" / "caller.yml")
        (source / "templates" / "kaggle-setup.yml").write_text(template, encoding="utf-8")
        return source

    def test_a_setup_template_with_no_pin_placeholder_is_refused_and_nothing_is_written(self):  # mutant: the pin check is skipped
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        template = SETUP_TEMPLATE.read_text(encoding="utf-8").replace(ZEROS, SHA)
        source = self.source_with(Path(tmp.name), template)
        with self.assertRaises(render_starter.RenderError):
            render_starter.render(source, SHA, Path(tmp.name) / "out")
        self.assertFalse((Path(tmp.name) / "out").exists())

    def test_a_setup_template_with_no_engine_placeholder_is_refused_and_nothing_is_written(self):  # mutant: the engine is left as the placeholder
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        template = SETUP_TEMPLATE.read_text(encoding="utf-8").replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO)
        source = self.source_with(Path(tmp.name), template)
        with self.assertRaises(render_starter.RenderError):
            render_starter.render(source, SHA, Path(tmp.name) / "out")
        self.assertFalse((Path(tmp.name) / "out").exists())


class SetupRunTest(unittest.TestCase):
    """The workflow's own run scripts, run in bash in the order the job runs them, against the fake gh and the fake kaggle.

    Each ${{ expression }} is replaced by a value the test gives, the checkout step is replaced by a link to this repo (the
    engine at the pinned SHA), and the install step is replaced by a link to the fake kaggle. Nothing reaches GitHub or Kaggle.
    A refusal is a run that stops with a non-zero status: the tests check that it stopped before the first write.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "home"
        self.home.mkdir()
        self.gh = fakegh.FakeGh(root / "bin")
        self.kaggle = fakekaggle.FakeKaggle(root / "kbin")
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        (self.workspace / "pivotal").symlink_to(ROOT)  # the engine at the pinned SHA, as the checkout step leaves it
        self.runner = root / "runner"
        (self.runner / "kaggle-setup-venv" / "bin").mkdir(parents=True)
        (self.runner / "kaggle-setup-venv" / "bin" / "kaggle").symlink_to(self.kaggle.path)
        self.workflow = yaml.safe_load((rendered(self) / SETUP_FILE).read_text(encoding="utf-8"))
        self.steps = setup_steps(self.workflow)
        self.gh.route(f"collaborators/{ACTOR}/permission", fakegh.ok("write\n"))
        self.login_as(ACTOR)
        self.gh.route(f"actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}", fakegh.not_found())  # unmarked: the default account
        self.gh.route("--json name", fakegh.ok(PAIR_NAMES))  # the check after the writes: both secrets are on the repo
        self.gh.route("secret list", fakegh.ok())
        self.gh.route("secret set", fakegh.ok())
        self.gh.route("variable set", fakegh.ok())
        self.kaggle.route("datasets status", NO_DATASET)
        self.kaggle.route("datasets create", fakegh.ok())
        self.kaggle.route("datasets version", fakegh.ok())

    def login_as(self, login: str) -> None:
        """The login of the PIVOTAL_SETUP_TOKEN, as both reads see it: the preflight's `gh api user --jq .login` and the
        JSON that piv reads with `gh api user`. The newest route answers, so a test overrides the one set in setUp."""
        self.gh.route("api user --jq .login", fakegh.ok(f"{login}\n"), exact=True, first=True)
        self.gh.route("api user", fakegh.ok(json.dumps({"login": login})), exact=True, first=True)

    def expressions(self, **overrides: str) -> dict[str, str]:
        values = {
            "github.token": "github-token-FAKE",
            "github.repository": REPO,
            "github.repository_owner": ACTOR,
            "github.actor": ACTOR,
            "github.ref_name": DEFAULT_BRANCH,
            "github.event.repository.default_branch": DEFAULT_BRANCH,
            "github.workspace": str(self.workspace),
            "runner.temp": str(self.runner),
            "secrets.PIVOTAL_SETUP_TOKEN": SETUP_TOKEN,
            "secrets.KAGGLE_USERNAME": KAGGLE_USER,
            "secrets.KAGGLE_API_TOKEN": KAGGLE_API,
            "secrets.NGROK_AUTHTOKEN": TOKEN,
            "secrets.PIVOTAL_KAGGLE_URL": URL,
            "vars.PIVOTAL_KAGGLE_ACCOUNT": "",
            "inputs.rotate": "false",
        }
        for name, value in overrides.items():
            values[name] = value
        return values

    def run_job(self, **overrides: str) -> tuple[int, str]:
        """Each run step in order, stopping at the first failure as the job does: (exit status, stdout and stderr)."""
        values = self.expressions(**overrides)
        env_base = {
            "PATH": f"{self.gh.dir}{os.pathsep}{os.environ.get('PATH', '')}",  # the fake gh first, as `gh` on the runner
            "HOME": str(self.home),
            "LC_ALL": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "RUNNER_TEMP": str(self.runner),
        }
        output = ""
        for step in self.steps:
            if "run" not in step or step.get("name") == INSTALL_STEP:
                continue
            env = {**env_base, **{name: expand(str(value), values) for name, value in (step.get("env") or {}).items()}}
            done = subprocess.run(
                ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", expand(step["run"], values)],
                env=env, cwd=self.workspace, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
            )
            output += done.stdout + done.stderr
            if done.returncode:
                return done.returncode, output
        return 0, output

    def writes(self) -> list[list[str]]:
        """Every write the run made: a repo secret or variable, and a dataset version or dataset."""
        gh = [call["args"][:2] for call in self.gh.calls() if call["args"][:2] in (["secret", "set"], ["variable", "set"])]
        kaggle = [call["args"][:2] for call in self.kaggle.calls() if call["args"][:2] in (["datasets", "create"], ["datasets", "version"])]
        return gh + kaggle

    def assert_refused_before_any_write(self, rc: int, output: str, message: str) -> None:
        self.assertNotEqual(rc, 0, output)
        self.assertIn(message, output)
        self.assertEqual(self.writes(), [], "a refused run must write nothing")

    def dataset_folder(self, command: str) -> dict:
        calls = [call for call in self.kaggle.calls() if call["args"][:2] == ["datasets", command]]
        self.assertTrue(calls, f"no datasets {command} call")
        return calls[-1]["folder"]

    def secret_sets(self) -> dict[str, str]:
        return {call["args"][2]: call["stdin"] for call in self.gh.calls() if call["args"][:2] == ["secret", "set"]}

    # refusals: each stops the run before the first write

    def test_a_run_from_a_branch_other_than_the_default_is_refused_before_any_call(self):  # mutant: the ref is not compared
        rc, output = self.run_job(**{"github.ref_name": "feature"})
        self.assertNotEqual(rc, 0)
        self.assertIn("default branch", output)
        self.assertEqual(self.gh.calls(), [])
        self.assertEqual(self.kaggle.calls(), [])

    def test_a_run_by_someone_who_does_not_own_the_repo_is_refused_before_any_call(self):  # mutant: the actor is not compared with the owner
        rc, output = self.run_job(**{"github.actor": "guest"})
        self.assertNotEqual(rc, 0)
        self.assertIn("is owned by", output)
        self.assertEqual(self.gh.calls(), [])
        self.assertEqual(self.kaggle.calls(), [])

    def test_a_user_without_write_access_is_refused_before_any_write(self):  # mutant: the permission is not read
        self.gh.route(f"collaborators/{ACTOR}/permission", fakegh.ok("read\n"), first=True)
        rc, output = self.run_job()
        self.assert_refused_before_any_write(rc, output, "needs write access")

    def test_a_missing_kaggle_api_token_is_refused_before_any_write(self):  # mutant: the empty token is passed on to kaggle
        rc, output = self.run_job(**{"secrets.KAGGLE_API_TOKEN": ""})
        self.assert_refused_before_any_write(rc, output, "KAGGLE_API_TOKEN is not set")
        self.assertEqual(self.kaggle.calls(), [])

    def test_a_missing_ngrok_token_is_refused_before_any_write(self):  # mutant: the ngrok token is not required
        rc, output = self.run_job(**{"secrets.NGROK_AUTHTOKEN": ""})
        self.assert_refused_before_any_write(rc, output, "NGROK_AUTHTOKEN must be your ngrok authtoken")
        self.assertEqual(self.kaggle.calls(), [])

    def test_a_malformed_endpoint_domain_is_refused_before_any_write(self):  # mutant: the URL is written without its shape check
        rc, output = self.run_job(**{"secrets.PIVOTAL_KAGGLE_URL": "http://not a domain"})
        self.assert_refused_before_any_write(rc, output, "PIVOTAL_KAGGLE_URL must be the https address")

    def test_a_malformed_kaggle_username_is_refused_before_any_write(self):  # mutant: the username is not checked
        rc, output = self.run_job(**{"secrets.KAGGLE_USERNAME": "not a name"})
        self.assert_refused_before_any_write(rc, output, "KAGGLE_USERNAME must be your Kaggle account name")

    def test_setup_refuses_an_existing_dataset_and_points_at_rotate(self):  # mutant: setup replaces the key silently
        self.kaggle.route("datasets status", fakegh.ok("ready\n"), first=True)
        rc, output = self.run_job()
        self.assert_refused_before_any_write(rc, output, "already exists")
        self.assertIn("rotate", output)

    def test_an_existing_dataset_refusal_in_the_actions_tab_names_the_rotate_box_not_the_terminal_command(self):  # mutant: the CLI wording is shown in the Actions tab
        self.kaggle.route("datasets status", fakegh.ok("ready\n"), first=True)
        rc, output = self.run_job()
        self.assert_refused_before_any_write(rc, output, "already exists")
        self.assertIn("Tick the rotate box when you run Kaggle setup again (Actions, then Kaggle setup, then Run workflow)", output)
        self.assertNotIn("piv kaggle rotate", output)

    def test_a_setup_token_of_another_login_is_refused_before_any_write(self):  # mutant: the preflight is dropped, so the dataset is created before serve refuses
        self.login_as("someone-else")
        rc, output = self.run_job()
        self.assert_refused_before_any_write(rc, output, "PIVOTAL_SETUP_TOKEN belongs to someone-else, not to you")
        self.assertEqual(self.kaggle.calls(), [], "no kaggle call: the dataset is neither read nor written")

    def test_a_setup_token_login_is_compared_with_the_owner_without_case(self):  # mutant: the preflight compares the case
        self.login_as("You")
        rc, output = self.run_job()
        self.assertEqual(rc, 0, output)
        self.assertEqual(self.dataset_folder("create")["files"][serve.SERVE_FILE]["mode"], "0o600")

    def test_a_rotate_with_a_token_of_another_login_is_refused_and_writes_no_version(self):  # mutant: rotate exits 0 with a named repo left on the old key
        self.kaggle.route("datasets status", fakegh.ok("ready\n"), first=True)
        self.login_as("someone-else")
        rc, output = self.run_job(**{"inputs.rotate": "true"})
        self.assert_refused_before_any_write(rc, output, "PIVOTAL_SETUP_TOKEN belongs to someone-else, not to you")
        self.assertEqual(self.kaggle.calls(), [], "no kaggle call: the dataset is not rewritten")

    def test_rotate_refuses_a_dataset_that_does_not_exist(self):  # mutant: rotate writes a new dataset
        rc, output = self.run_job(**{"inputs.rotate": "true"})
        self.assert_refused_before_any_write(rc, output, "does not exist")

    def test_an_account_marker_that_is_not_a_list_of_names_is_refused_before_any_write(self):  # mutant: a marker that is not a name list is written over
        # piv reads the repo's variable itself: the workflow passes only whether the repo is marked, so the refusal comes from piv.
        self.gh.route(f"actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}", fakegh.ok(json.dumps({"value": "bad name"})), first=True)
        rc, output = self.run_job(**{"vars.PIVOTAL_KAGGLE_ACCOUNT": "bad name"})
        self.assert_refused_before_any_write(rc, output, "not an account name")

    def test_a_repo_that_does_not_end_up_with_the_pair_fails_the_run(self):  # mutant: a run with no pair on the repo still exits 0
        # The preflight refuses a token of another login before any write, so the pair is set here and the repo's
        # secret names come back without it: only the final check stands between this run and exit 0.
        self.gh.route("--json name", fakegh.ok(""), first=True)
        rc, output = self.run_job()
        self.assertNotEqual(rc, 0, output)
        self.assertIn("PIVOTAL_KAGGLE_URL is not set on", output)
        self.assertEqual(set(self.secret_sets()), {serve.URL_SECRET, serve.KEY_SECRET})

    # the happy paths

    def test_setup_writes_the_private_dataset_and_both_endpoint_secrets_and_prints_no_key(self):  # mutant: the key is printed, or the dataset is public
        rc, output = self.run_job()
        self.assertEqual(rc, 0, output)
        folder = self.dataset_folder("create")
        create = next(call["args"] for call in self.kaggle.calls() if call["args"][:2] == ["datasets", "create"])
        self.assertNotIn("-u", create, "the dataset must stay private: no -u")
        self.assertNotIn("--public", create)
        served = folder["files"][serve.SERVE_FILE]
        self.assertEqual(served["mode"], "0o600")
        payload = json.loads(served["content"])
        self.assertEqual(payload["endpoint_url"], URL)
        self.assertEqual(payload["ngrok_authtoken"], TOKEN)
        key = payload["endpoint_key"]
        self.assertGreaterEqual(len(key), 43)
        self.assertEqual(self.secret_sets(), {"PIVOTAL_KAGGLE_URL": URL, "PIVOTAL_KAGGLE_KEY": key})
        for secret in (key, TOKEN, KAGGLE_API, SETUP_TOKEN):
            self.assertNotIn(secret, output)
        self.assertIn("confirm", output)
        self.assertIn("private", output)

    def test_setup_sets_no_variable_on_a_repo_with_no_account_marker(self):  # mutant: an unmarked repo is marked for the default account
        rc, output = self.run_job()
        self.assertEqual(rc, 0, output)
        self.assertEqual([call for call in self.gh.calls() if call["args"][:2] == ["variable", "set"]], [])

    def test_the_account_marker_is_the_run_account_and_is_set_after_the_pair(self):  # mutant: the marker is ignored, or written first
        self.gh.route(f"actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}", fakegh.ok(json.dumps({"value": KAGGLE_USER})), first=True)
        rc, output = self.run_job(**{"vars.PIVOTAL_KAGGLE_ACCOUNT": KAGGLE_USER})
        self.assertEqual(rc, 0, output)
        marks = [call for call in self.gh.calls() if call["args"][:2] == ["variable", "set"]]
        self.assertEqual([call["stdin"] for call in marks], [KAGGLE_USER])
        self.assertIn(init.KAGGLE_ACCOUNT_VARIABLE, marks[0]["args"])
        names = [call["args"][:2] for call in self.gh.calls()]
        self.assertLess(names.index(["secret", "set"]), names.index(["variable", "set"]))

    def test_a_marker_that_lists_two_accounts_is_passed_as_the_run_account_not_as_the_list(self):  # mutant: the whole marker list is passed as --account
        marker = f"work,{KAGGLE_USER}"
        self.gh.route(f"actions/variables/{init.KAGGLE_ACCOUNT_VARIABLE}", fakegh.ok(json.dumps({"value": marker})), first=True)
        rc, output = self.run_job(**{"vars.PIVOTAL_KAGGLE_ACCOUNT": marker})
        self.assertEqual(rc, 0, output)
        marks = [call for call in self.gh.calls() if call["args"][:2] == ["variable", "set"]]
        self.assertEqual([call["stdin"] for call in marks], [marker])
        # the run's account is the second slot: its login and its key (the API token) are set there, and nothing else is
        login, key, _, _ = init.slot_secrets(init.SLOT_SUFFIXES[1])
        self.assertEqual(self.secret_sets()[login], KAGGLE_USER)
        self.assertEqual(self.secret_sets()[key], KAGGLE_API)
        self.assertNotIn(KAGGLE_API, output)

    def test_rotate_replaces_the_key_in_the_dataset_and_both_repo_secrets_and_prints_no_key(self):  # mutant: rotate writes a dataset, not a version
        self.kaggle.route("datasets status", fakegh.ok("ready\n"), first=True)
        rc, output = self.run_job(**{"inputs.rotate": "true"})
        self.assertEqual(rc, 0, output)
        folder = self.dataset_folder("version")
        key = json.loads(folder["files"][serve.SERVE_FILE]["content"])["endpoint_key"]
        self.assertEqual(self.secret_sets(), {"PIVOTAL_KAGGLE_URL": URL, "PIVOTAL_KAGGLE_KEY": key})
        self.assertNotIn(key, output)
        self.assertIn("new key", output)
        self.assertNotIn(TOKEN, output)




if __name__ == "__main__":
    unittest.main()
