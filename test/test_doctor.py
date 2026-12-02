"""piv doctor: read-only checks, one fix line per problem.

Every GitHub read goes through the fake gh (test/fakegh.py), which refuses any flag the real command
lacks. The Anthropic API and the ngrok endpoint are a local HTTP server, and kaggle is a fake binary, so no
test reaches a provider. Each test's environment holds only what it names: a real token never leaks in.
"""

import base64
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import fakecli
import fakegh

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gh-piv"))

from piv import cli, doctor, fleet, init  # noqa: E402
from piv.gh import Gh  # noqa: E402

CALLER = (ROOT / "templates" / "caller.yml").read_text(encoding="utf-8")
SHA = "1234567890abcdef1234567890abcdef12345678"
ZEROS = "0" * 40
REPO = "0xctx/piv-sandbox"
OWNER = "0xctx"
PINNED_CALLER = CALLER.replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO).replace(ZEROS, SHA).replace(init.CI_PLACEHOLDER, '"CI"')
RELEASE = "v1.0.0"  # the release the healthy() caller is pinned to
LAUNCHER = ROOT / "gh-piv" / "gh-piv"
WORKFLOW = ".github/workflows/pivotal.yml"
SEARCH = f"search/repositories?q=topic%3Apivotal+user%3A{OWNER}"
SENTINEL_KEY = "sk-" + "ant-SENTINEL-do-not-print"
SENTINEL_KAGGLE = "KAGGLE-SENTINEL-do-not-print"
SENTINEL_OAUTH = "oauth-SENTINEL-do-not-print"
UNREAD = 3  # the exit status for a check that could not be read (the contract names 3; 1 is a problem, 2 usage)
PROBLEM = 1  # the exit status for a problem (the contract names 1)
ENDPOINT_ENV = "PIVOTAL_KAGGLE_URL"
NO_ORG_KEY = "[problem] Secrets: no repo-level model key is set, and no organization model key is visible"
UNKNOWN_ORG = "[unknown] Secrets: no repo-level model key is set, and the organization's secrets could not be read"


# The repo's workflows as gh api repos/O/R/actions/workflows answers them: the caller's own file, and the CI workflow.
WORKFLOWS_CI = {"total_count": 2, "workflows": [
    {"name": "CI", "path": ".github/workflows/ci.yml"}, {"name": "pivotal", "path": WORKFLOW},
]}


def ok_json(data: object) -> dict:
    return fakegh.ok(json.dumps(data))


def contents(text: str) -> dict:
    return ok_json({"sha": "b10b", "content": base64.b64encode(text.encode("utf-8")).decode("ascii")})


def secrets(*names: str) -> dict:
    return ok_json({"total_count": len(names), "secrets": [{"name": name} for name in names]})


def fix_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip().startswith("fix:")]


def problem_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if "[problem]" in line]


class LocalHTTP:
    """A local stand-in for the Anthropic API and the ngrok endpoint: each request gets one status and body."""

    def __init__(self, status: int, body: bytes = b"{}", headers: dict | None = None):
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                data = self.rfile.read(size).decode("utf-8") if size else ""
                request = {"method": self.command, "path": self.path, "headers": self.headers, "body": data}
                outer.requests.append(request)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            do_GET = answer
            do_POST = answer

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def closed_url() -> str:
    """A URL on a port nothing listens on, so a connection is refused."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.gh = fakegh.FakeGh(self.root / "bin")
        self.out = self.err = None

    def tearDown(self):
        self._tmp.cleanup()

    def doctor(self, *args: str, env: dict[str, str] | None = None) -> int:
        import io

        self.out, self.err = io.StringIO(), io.StringIO()
        return cli.main(["doctor", *args], self.gh.env() if env is None else env, self.out, self.err)

    def text(self) -> str:
        return self.out.getvalue() + self.err.getvalue()

    def healthy(self, repo: str = REPO, **replace: list[dict]) -> None:
        """Routes for a repo that passes every check. ``replace`` maps a path to the answers that replace it.

        The fake matches by substring, so the repo's own route comes last: a longer path is matched first.
        """
        base = {
            f"api repos/{repo}/actions/permissions": [ok_json({"enabled": True})],
            f"api repos/{repo}/contents/{WORKFLOW}": [contents(PINNED_CALLER)],
            f"api repos/{repo}/actions/secrets": [secrets("CLAUDE_CODE_OAUTH_TOKEN")],
            f"api repos/{repo}/actions/variables/PIVOTAL_RUNNER": [fakegh.not_found()],
            f"api repos/{repo}/actions/variables/PIVOTAL_LEVEL": [ok_json({"value": "prepare"})],
            f"api repos/{repo}/actions/variables/PIVOTAL_CHECK": [ok_json({"value": "make test"})],
            # the JSON route comes before the name route: "variables/PIVOTAL_PRESET" is a substring of the JSON path
            f"api repos/{repo}/actions/variables/PIVOTAL_PRESET_JSON": [fakegh.not_found()],
            f"api repos/{repo}/actions/variables/PIVOTAL_PRESET": [fakegh.not_found()],  # unset: no preset yet
            f"api repos/{repo}/actions/runners": [ok_json({"total_count": 0, "runners": []})],
            f"api repos/{repo}/actions/workflows": [ok_json(WORKFLOWS_CI)],
            f"api repos/{init.ENGINE_REPO}/releases": [
                ok_json([{"tag_name": RELEASE, "draft": False, "prerelease": False}])
            ],
            f"api repos/{init.ENGINE_REPO}/commits/{RELEASE}": [ok_json({"sha": SHA})],
            f"api users/{OWNER}/settings/billing/actions": [
                ok_json({"included_minutes": 2000, "total_minutes_used": 10})
            ],
            # last: "api user" is a substring of the billing path above, so it must not be tried first
            "api user": [ok_json({"login": OWNER})],
        }
        base.update(replace)
        public = {"private": False, "owner": {"login": OWNER, "type": "User"}}
        repo_info = base.pop(f"api repos/{repo}", None) or [ok_json(public)]
        for path, answers in base.items():
            self.gh.route(path, *answers)
        self.gh.route(f"api repos/{repo}", *repo_info)

    def gh_calls(self) -> list[dict]:
        return self.gh.calls()

    def with_kaggle(self) -> dict:
        # The kernel is checked only for a repo that holds its own KAGGLE_USERNAME, so the fixture is a repo with its account.
        listed = secrets("CLAUDE_CODE_OAUTH_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY", "PIVOTAL_KAGGLE_URL", "PIVOTAL_KAGGLE_KEY")
        return {f"api repos/{REPO}/actions/secrets": [listed]}

    def claude_api(self, api: "LocalHTTP"):
        """Point the paid probe at a local server, so no test reaches a provider. Every Claude probe test uses it."""
        return mock.patch.object(doctor, "ANTHROPIC_URL", api.url + "/v1/messages")


class ActionsEnabledTest(DoctorTest):
    def test_disabled_actions_is_a_problem_with_one_fix_line(self):
        self.healthy(**{f"api repos/{REPO}/actions/permissions": [ok_json({"enabled": False})]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(f"[problem] Actions: disabled in {REPO}", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)
        self.assertIn("Actions", fix_lines(self.out.getvalue())[0])

    def test_disabled_actions_still_runs_the_other_checks(self):
        self.healthy(**{f"api repos/{REPO}/actions/permissions": [ok_json({"enabled": False})]})
        self.doctor(REPO)
        self.assertTrue(any(f"contents/{WORKFLOW}" in " ".join(c["args"]) for c in self.gh_calls()))
        self.assertIn("Caller: .github/workflows/pivotal.yml structure checked", self.out.getvalue())

    def test_a_healthy_repo_has_no_problem_and_the_unprobed_claude_token_is_unknown(self):
        self.healthy()
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("Actions: enabled", self.out.getvalue())
        self.assertIn("[unknown] Claude token: not probed (pass --probe-claude", self.out.getvalue())
        self.assertIn("1 check(s) could not be read", self.out.getvalue())
        self.assertNotIn("no problems", self.out.getvalue())

    def test_an_unreadable_actions_setting_is_a_problem_and_the_other_checks_still_run(self):
        self.healthy(**{f"api repos/{REPO}/actions/permissions": [fakegh.fail("gh: Server Error (HTTP 500)\n")]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("could not be read", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)
        self.assertIn("Caller", self.out.getvalue())


class MissingSecretTest(DoctorTest):
    def test_no_model_key_is_a_problem_and_the_fix_names_the_keys(self):
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [secrets("KAGGLE_USERNAME")]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("[problem] Secrets: no repo-level model key is set", self.out.getvalue())
        fix = fix_lines(self.out.getvalue())
        self.assertEqual(len(fix), 1)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", fix[0])
        self.assertIn("ANTHROPIC_API_KEY", fix[0])

    def test_a_model_key_set_passes(self):
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [secrets("GROQ_API_KEY")]})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("a model key is set (GROQ_API_KEY)", self.out.getvalue())

    def test_a_kaggle_url_without_its_key_is_a_problem(self):
        listed = secrets("CLAUDE_CODE_OAUTH_TOKEN", "PIVOTAL_KAGGLE_URL")
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [listed]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("PIVOTAL_KAGGLE_URL is set but PIVOTAL_KAGGLE_KEY is not", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_no_secret_value_is_printed(self):
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [secrets("CLAUDE_CODE_OAUTH_TOKEN")]})
        env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN=SENTINEL_OAUTH, KAGGLE_KEY=SENTINEL_KAGGLE)
        self.doctor(REPO, env=env)
        for sentinel in (SENTINEL_OAUTH, SENTINEL_KAGGLE):
            self.assertNotIn(sentinel, self.text())


class CallerTest(DoctorTest):
    def caller_problem(self, text: str, expect: str) -> str:
        self.healthy(**{f"api repos/{REPO}/contents/{WORKFLOW}": [contents(text)]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(expect, self.out.getvalue())
        fix = fix_lines(self.out.getvalue())
        self.assertEqual(len(fix), 1, self.out.getvalue())
        return fix[0]

    def test_a_missing_caller_is_a_problem_and_the_fix_runs_init(self):
        self.healthy(**{f"api repos/{REPO}/contents/{WORKFLOW}": [fakegh.not_found()]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(f"[problem] Caller: {WORKFLOW} is missing", self.out.getvalue())
        self.assertIn(f"gh piv init {REPO}", fix_lines(self.out.getvalue())[0])

    def test_the_template_placeholder_pin_left_in_place_is_a_problem(self):
        fix = self.caller_problem(CALLER, "still has the template's placeholder pin")
        self.assertIn("--update", fix)

    def test_an_unpinned_uses_line_for_the_pivotal_repo_is_a_problem(self):
        text = PINNED_CALLER + "\n  uses: you/pivotal/.github/workflows/extra.yml@main\n"
        self.caller_problem(text, "not pinned to one commit SHA on a uses: line")

    def test_a_sha_in_a_comment_does_not_pin_an_unpinned_uses_line(self):
        text = PINNED_CALLER.replace(SHA, "main") + f"\n# uses: you/pivotal/.github/workflows/factory.yml@{SHA}\n"
        self.caller_problem(text, "not pinned to one commit SHA on a uses: line")

    def test_a_commented_out_jobs_key_with_a_pin_is_a_problem(self):
        text = "# on:\n# jobs:\n  # uses: you/pivotal/.github/workflows/factory.yml@" + SHA + "\n"
        self.caller_problem(text, "has no top-level on: key")

    def test_a_pin_that_is_not_a_commit_sha_is_a_problem(self):
        text = PINNED_CALLER.replace(SHA, "v1.0.0")
        self.caller_problem(text, "not pinned to one commit SHA")

    def test_a_caller_with_no_jobs_key_is_a_problem(self):
        text = PINNED_CALLER.replace("\njobs:", "\nnotjobs:")
        self.caller_problem(text, "has no top-level jobs: key")

    def test_a_tab_indented_caller_is_a_problem(self):
        self.caller_problem(PINNED_CALLER + "\n\tbad: tab\n", "a tab for indentation")

    def test_a_pinned_caller_passes_and_names_the_pin(self):
        self.healthy()
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(
            f"Caller: {WORKFLOW} structure checked (not validated as YAML), engine: {init.ENGINE_REPO} pinned to {SHA[:12]}",
            self.out.getvalue(),
        )

    def test_a_caller_for_a_fork_is_ok_and_says_a_fork(self):
        fork = "a/b"
        text = init.render_caller(CALLER, SHA, fork, workflows=["CI"])
        self.healthy(**{
            f"api repos/{REPO}/contents/{WORKFLOW}": [contents(text)],
            f"api repos/{fork}/releases": [ok_json([{"tag_name": RELEASE, "draft": False, "prerelease": False}])],
            f"api repos/{fork}/commits/{RELEASE}": [ok_json({"sha": SHA})],
        })
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(f"engine: {fork} pinned to {SHA[:12]}", self.out.getvalue())
        self.assertIn("a fork", self.out.getvalue())


class PinTest(DoctorTest):
    """The pin line: the caller's commit against the engine's releases (current, behind, not a release, unreadable)."""

    OTHER = "abcdef0123456789abcdef0123456789abcdef01"  # 40 hex, none of the releases
    OLD = "1" * 40
    NEW = "2" * 40

    def routes(self, *pins: tuple[str, str], failure: dict | None = None) -> dict:
        """Routes for the engine's releases: each (tag, commit sha), newest first."""
        listed = [{"tag_name": tag, "draft": False, "prerelease": False} for tag, _ in pins]
        routes = {f"api repos/{init.ENGINE_REPO}/releases": [failure or ok_json(listed)]}
        for tag, sha in pins:
            routes[f"api repos/{init.ENGINE_REPO}/commits/{tag}"] = [ok_json({"sha": sha})]
        return routes

    def test_a_pin_at_the_latest_release_is_ok(self):  # mutant: compare the tag text instead of the commit sha
        self.healthy()
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn(f"[ok] pin: {SHA[:12]} (release {RELEASE})", self.out.getvalue())

    def test_a_pin_at_an_older_release_is_a_problem_naming_the_latest_and_the_fix(self):  # mutant: always ok
        caller = PINNED_CALLER.replace(SHA, self.OLD)
        self.healthy(**{
            f"api repos/{REPO}/contents/{WORKFLOW}": [contents(caller)],
            **self.routes(("v1.1.0", self.NEW), ("v1.0.0", self.OLD)),
        })
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(
            f"[problem] pin: {self.OLD[:12]} (behind: latest is v1.1.0 at {self.NEW[:12]}; run piv upgrade {REPO})",
            self.out.getvalue(),
        )
        fixes = fix_lines(self.out.getvalue())
        self.assertEqual(len(fixes), 1)
        self.assertIn(f"gh piv upgrade {REPO}", fixes[0])

    def test_a_pin_that_is_no_release_commit_is_a_problem(self):  # mutant: a non-release pin is skipped
        caller = PINNED_CALLER.replace(SHA, self.OTHER)
        self.healthy(**{
            f"api repos/{REPO}/contents/{WORKFLOW}": [contents(caller)],
            **self.routes((RELEASE, SHA)),
        })
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(f"[problem] pin: {self.OTHER[:12]} (not a release commit)", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_an_unreadable_release_list_is_unknown_not_a_problem(self):  # mutant: a read failure is a problem
        self.healthy(**self.routes(failure=fakegh.fail("gh: Server Error (HTTP 500)\n")))
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(
            f"[unknown] pin: the releases of {init.ENGINE_REPO} could not be read (HTTP 500)",
            self.out.getvalue(),
        )
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_a_draft_or_a_prerelease_is_not_the_latest(self):  # mutant: a draft or a prerelease counts as a release
        listed = [
            {"tag_name": "v2.0.0", "draft": False, "prerelease": True},
            {"tag_name": "v1.1.0", "draft": True, "prerelease": False},
            {"tag_name": RELEASE, "draft": False, "prerelease": False},
        ]
        routes = {f"api repos/{init.ENGINE_REPO}/releases": [ok_json(listed)]}
        for tag, sha in (("v2.0.0", self.NEW), ("v1.1.0", self.OLD), (RELEASE, SHA)):
            routes[f"api repos/{init.ENGINE_REPO}/commits/{tag}"] = [ok_json({"sha": sha})]
        self.healthy(**routes)
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(f"[ok] pin: {SHA[:12]} (release {RELEASE})", self.out.getvalue())

    def test_an_engine_with_no_release_is_unknown_not_a_pass(self):  # mutant: no releases means the pin is ok
        self.healthy(**self.routes())
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(
            f"[unknown] pin: {init.ENGINE_REPO} has no release, so the pin is not compared", self.out.getvalue()
        )
        self.assertEqual(problem_lines(self.out.getvalue()), [])


class ClaudeProbeTest(DoctorTest):
    def key_env(self, key: str = SENTINEL_KEY, **extra: str) -> dict[str, str]:
        return self.gh.env(ANTHROPIC_API_KEY=key, **extra)

    def test_the_probe_is_off_by_default_and_makes_no_call(self):
        self.healthy()
        with LocalHTTP(200) as api, self.claude_api(api):
            self.assertEqual(self.doctor(REPO, env=self.key_env()), UNREAD, self.text())
        self.assertEqual(api.requests, [])
        self.assertIn("[unknown] Claude token: not probed (pass --probe-claude", self.out.getvalue())

    def test_an_accepted_key_is_ok_and_the_probe_is_one_token(self):
        self.healthy()
        with LocalHTTP(200, b'{"type": "message"}') as api, self.claude_api(api):
            self.assertEqual(self.doctor(REPO, "--probe-claude", env=self.key_env()), 0, self.text())
        self.assertEqual(len(api.requests), 1)
        request = api.requests[0]
        self.assertEqual(request["headers"].get("x-api-key"), SENTINEL_KEY)
        body = json.loads(request["body"])
        self.assertEqual(body["max_tokens"], 1)
        self.assertEqual(body["model"], doctor.PROBE_MODEL)
        self.assertIn("accepted", self.out.getvalue())

    def test_a_rejected_key_is_a_problem_and_the_key_is_not_printed(self):
        self.healthy()
        body = b'{"error": {"type": "authentication_error", "message": "invalid key ' + SENTINEL_KEY.encode() + b'"}}'
        with LocalHTTP(401, body) as api, self.claude_api(api):
            self.assertEqual(self.doctor(REPO, "--probe-claude", env=self.key_env()), 1, self.text())
        self.assertIn("[problem] Claude API key rejected (HTTP 401)", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)
        self.assertNotIn(SENTINEL_KEY, self.text())

    def test_a_model_not_found_is_unknown_and_not_called_a_rejected_key(self):
        self.healthy()
        with LocalHTTP(404, b'{"error": {"type": "not_found_error"}}') as api, self.claude_api(api):
            self.assertEqual(self.doctor(REPO, "--probe-claude", env=self.key_env()), UNREAD, self.text())
        self.assertIn(
            f"[unknown] Claude token: probe model {doctor.PROBE_MODEL} was not found (HTTP 404)", self.out.getvalue()
        )
        self.assertNotIn("rejected", self.out.getvalue())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_an_unreachable_api_is_unknown_not_a_pass(self):
        self.healthy()
        with mock.patch.object(doctor, "ANTHROPIC_URL", closed_url() + "/v1/messages"):
            self.assertEqual(self.doctor(REPO, "--probe-claude", env=self.key_env()), UNREAD, self.text())
        self.assertIn("[unknown] Claude API: could not reach the Claude API", self.out.getvalue())
        self.assertNotIn(SENTINEL_KEY, self.text())

    def test_a_redirect_is_not_followed_so_the_key_never_reaches_another_host(self):
        self.healthy()
        with LocalHTTP(200) as elsewhere:
            with LocalHTTP(302, headers={"Location": elsewhere.url + "/v1/messages"}) as api, self.claude_api(api):
                self.assertEqual(self.doctor(REPO, "--probe-claude", env=self.key_env()), UNREAD, self.text())
        self.assertEqual(elsewhere.requests, [])
        self.assertEqual(len(api.requests), 1)
        self.assertIn("the probe answered HTTP 302, not 200", self.out.getvalue())
        self.assertNotIn(SENTINEL_KEY, self.text())

    def test_a_server_error_from_the_probe_is_unknown(self):
        self.healthy()
        with LocalHTTP(500) as api, self.claude_api(api):
            self.assertEqual(self.doctor(REPO, "--probe-claude", env=self.key_env()), UNREAD, self.text())
        self.assertIn("the probe answered HTTP 500, not 200, so the key was not confirmed", self.out.getvalue())

    def test_a_subscription_token_alone_is_not_sent_to_the_api(self):
        self.healthy()
        with LocalHTTP(200) as api, self.claude_api(api):
            env = self.gh.env(CLAUDE_CODE_OAUTH_TOKEN=SENTINEL_OAUTH)
            self.assertEqual(self.doctor(REPO, "--probe-claude", env=env), UNREAD, self.text())
        self.assertEqual(api.requests, [])
        self.assertIn("[unknown] Claude token: CLAUDE_CODE_OAUTH_TOKEN is not probed", self.out.getvalue())
        self.assertNotIn(SENTINEL_OAUTH, self.text())

    def test_no_token_in_the_environment_is_unknown_without_a_call(self):
        self.healthy()
        with LocalHTTP(200) as api, self.claude_api(api):
            self.assertEqual(self.doctor(REPO, "--probe-claude"), UNREAD, self.text())
        self.assertEqual(api.requests, [])
        self.assertIn("[unknown] Claude token: no ANTHROPIC_API_KEY in your environment to probe", self.out.getvalue())

    def test_the_local_url_override_is_gone(self):
        source = (ROOT / "gh-piv" / "piv" / "doctor.py").read_text(encoding="utf-8")
        self.assertNotIn("PIV_ANTHROPIC_URL", source)


class MinutesTest(DoctorTest):
    def billing(self, **answer) -> dict:
        return {f"api users/{OWNER}/settings/billing/actions": [ok_json(answer)]}

    def test_no_minutes_left_on_a_private_repo_is_a_problem(self):
        private = [ok_json({"private": True, "owner": {"login": OWNER, "type": "User"}})]
        self.healthy(**{f"api repos/{REPO}": private, **self.billing(included_minutes=2000, total_minutes_used=2000)})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(
            "[problem] Actions minutes: none included left (2000 of 2000 used; the billing endpoint is unverified)",
            self.out.getvalue(),
        )
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_minutes_left_on_a_private_repo_pass(self):
        private = [ok_json({"private": True, "owner": {"login": OWNER, "type": "User"}})]
        self.healthy(**{f"api repos/{REPO}": private, **self.billing(included_minutes=2000, total_minutes_used=10)})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("1990 of 2000 included minutes left (billing endpoint unverified)", self.out.getvalue())

    def test_a_public_repo_is_not_asked_about_minutes(self):
        self.healthy()
        self.doctor(REPO)
        self.assertIn("[skipped] Actions minutes: public repo", self.out.getvalue())
        self.assertFalse(any("billing" in " ".join(c["args"]) for c in self.gh_calls()))

    def test_billing_that_the_token_cannot_read_is_unknown_and_says_unverified(self):
        private = [ok_json({"private": True, "owner": {"login": OWNER, "type": "User"}})]
        forbidden = fakegh.fail("gh: Forbidden (HTTP 403)\n", 1)
        self.healthy(**{f"api repos/{REPO}": private, f"api users/{OWNER}/settings/billing/actions": [forbidden]})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(
            "[unknown] Actions minutes: could not be read (HTTP 403); the billing endpoint is unverified",
            self.out.getvalue(),
        )
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_every_billing_failure_status_is_unknown_not_a_pass_or_a_problem(self):
        private = [ok_json({"private": True, "owner": {"login": OWNER, "type": "User"}})]
        for status in (404, 410, 500):
            with self.subTest(status=status):
                self.gh = fakegh.FakeGh(self.root / f"bin{status}")  # a fresh fake: routes are first-match
                failure = fakegh.fail(f"gh: Error (HTTP {status})\n", 1)
                self.healthy(**{f"api repos/{REPO}": private, f"api users/{OWNER}/settings/billing/actions": [failure]})
                self.assertEqual(self.doctor(REPO), UNREAD, self.text())
                self.assertIn(f"[unknown] Actions minutes: could not be read (HTTP {status})", self.out.getvalue())

    def test_a_billing_answer_without_minute_counts_is_unknown_not_a_pass(self):
        private = [ok_json({"private": True, "owner": {"login": OWNER, "type": "User"}})]
        self.healthy(**{f"api repos/{REPO}": private, **self.billing(unexpected=True)})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn("[unknown] Actions minutes: the billing answer has no minute counts", self.out.getvalue())


class RunnerTest(DoctorTest):
    PRIVATE = {"private": True, "owner": {"login": OWNER, "type": "User"}}

    def runner_routes(self, *runners: dict, kind: str = "self-hosted") -> dict:
        return {
            f"api repos/{REPO}": [ok_json(self.PRIVATE)],
            f"api repos/{REPO}/actions/variables/PIVOTAL_RUNNER": [ok_json({"value": kind})],
            f"api repos/{REPO}/actions/runners": [ok_json({"total_count": len(runners), "runners": list(runners)})],
        }

    def test_a_self_hosted_repo_with_no_online_runner_is_a_problem(self):
        self.healthy(**self.runner_routes({"status": "offline", "name": "pi"}))
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("[problem] Runner: no self-hosted runner is online", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_an_online_self_hosted_runner_passes(self):
        self.healthy(**self.runner_routes({"status": "online", "name": "pi"}))
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("Runner: 1 self-hosted runner online", self.out.getvalue())

    def test_a_public_repo_without_trusted_only_runs_hosted_so_an_offline_runner_is_no_problem(self):
        public = {"private": False, "owner": {"login": OWNER, "type": "User"}}
        self.healthy(**{**self.runner_routes({"status": "offline", "name": "pi"}), f"api repos/{REPO}": [ok_json(public)]})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("Runner: GitHub-hosted runners (the repo is public", self.out.getvalue())
        self.assertFalse(any("actions/runners" in " ".join(c["args"]) for c in self.gh_calls()))

    def test_a_public_repo_with_trusted_only_still_needs_its_runner(self):
        public = {"private": False, "owner": {"login": OWNER, "type": "User"}}
        # routes are first-match by substring, so the longer variable name goes in before PIVOTAL_RUNNER
        self.gh.route(f"api repos/{REPO}/actions/variables/PIVOTAL_RUNNER_PUBLIC", ok_json({"value": "trusted-only"}))
        self.healthy(**{
            **self.runner_routes({"status": "offline", "name": "pi"}),
            f"api repos/{REPO}": [ok_json(public)],
        })
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("[problem] Runner: no self-hosted runner is online", self.out.getvalue())

    def test_a_hosted_repo_does_not_ask_for_runners(self):
        self.healthy(**self.runner_routes(kind="hosted"))
        self.doctor(REPO)
        self.assertFalse(any("actions/runners" in " ".join(c["args"]) for c in self.gh_calls()))


class KaggleTest(DoctorTest):
    def kaggle(self, stdout: str = "", stderr: str = "", code: int = 0) -> Path:
        self.kaggle_log = self.root / "kaggle.jsonl"
        bin_dir = fakecli.FakeBin(self.root / "kbin")
        return bin_dir.add("kaggle", stdout=stdout, stderr=stderr, code=code, log=self.kaggle_log)

    def kaggle_env(self, binary: Path | None, **more: str) -> dict[str, str]:
        extra = {"KAGGLE_USERNAME": "dana", "KAGGLE_KEY": SENTINEL_KAGGLE, **more}
        if binary is not None:
            extra["PIV_KAGGLE"] = str(binary)
        return self.gh.env(**extra)

    def test_a_running_kernel_is_ok_and_kaggle_is_asked_about_the_kernel_by_name(self):
        binary = self.kaggle(stdout='User "dana/pivotal-serve" has status "KernelWorkerStatus.RUNNING"\n')
        self.healthy(**self.with_kaggle())
        with LocalHTTP(401) as endpoint:
            env = self.kaggle_env(binary, PIVOTAL_KAGGLE_URL=endpoint.url)
            self.assertEqual(self.doctor(REPO, env=env), UNREAD, self.text())  # quota is always unknown
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("Kaggle: the pivotal-serve kernel of the KAGGLE_USERNAME account is running", self.out.getvalue())
        self.assertNotIn("dana", self.text(), "the account name is the environment's value: not printed")
        calls = [json.loads(line) for line in self.kaggle_log.read_text().splitlines()]
        self.assertEqual(calls, [["kernels", "status", "dana/pivotal-serve"]])

    def test_a_missing_kaggle_username_is_unknown_and_the_kernel_is_not_asked_for(self):
        binary = self.kaggle(stdout="running\n")
        self.healthy(**self.with_kaggle())
        env = self.kaggle_env(binary)
        del env["KAGGLE_USERNAME"]
        self.assertEqual(self.doctor(REPO, env=env), UNREAD, self.text())
        self.assertIn("[unknown] Kaggle: KAGGLE_USERNAME is not in your environment", self.out.getvalue())
        self.assertFalse(self.kaggle_log.exists())

    def test_the_kernel_line_never_prints_the_account_name_from_the_environment(self):  # mutant: the kernel's name is printed
        binary = self.kaggle(stdout='User "zz-account-probe/pivotal-serve" has status "complete"\n')
        self.healthy(**self.with_kaggle())
        with LocalHTTP(401) as endpoint:
            env = self.kaggle_env(binary, KAGGLE_USERNAME=ACCOUNT_NAME, PIVOTAL_KAGGLE_URL=endpoint.url)
            self.assertEqual(self.doctor(REPO, env=env), UNREAD, self.text())
        self.assertIn("[ok] Kaggle: the pivotal-serve kernel of the KAGGLE_USERNAME account is complete", self.out.getvalue())
        self.assertNotIn(ACCOUNT_NAME, self.text(), "the environment's account name is a secret's value: never printed")
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        calls = [json.loads(line) for line in self.kaggle_log.read_text().splitlines()]
        self.assertEqual(calls, [["kernels", "status", f"{ACCOUNT_NAME}/pivotal-serve"]], "the check still asks kaggle by name")

    def test_a_repo_with_no_account_of_its_own_gets_no_kernel_check_from_the_environment(self):  # mutant: the environment's kernel is read for any endpoint repo
        binary = self.kaggle(stdout='User "zz-account-probe/pivotal-serve" has status "complete"\n')
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [
            secrets("CLAUDE_CODE_OAUTH_TOKEN", "PIVOTAL_KAGGLE_URL", "PIVOTAL_KAGGLE_KEY")]})
        with LocalHTTP(401) as endpoint:
            env = self.kaggle_env(binary, KAGGLE_USERNAME=ACCOUNT_NAME, PIVOTAL_KAGGLE_URL=endpoint.url)
            self.assertEqual(self.doctor(REPO, env=env), UNREAD, self.text())
        self.assertIn("[unknown] Kaggle: 0xctx/piv-sandbox holds no KAGGLE_USERNAME, so its kernel is not checked",
                      self.out.getvalue())
        self.assertFalse(self.kaggle_log.exists(), "no kernel of the environment's account is asked about for this repo")
        self.assertNotIn(ACCOUNT_NAME, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_a_kernel_in_error_is_a_problem_with_a_fix(self):
        binary = self.kaggle(stdout='User "dana/pivotal-serve" has status "error"\n')
        self.healthy(**self.with_kaggle())
        self.assertEqual(self.doctor(REPO, env=self.kaggle_env(binary)), 1, self.text())
        self.assertIn("[problem] Kaggle: the pivotal-serve kernel of the KAGGLE_USERNAME account ended in error",
                      self.out.getvalue())
        self.assertNotIn("dana", self.text())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_a_kaggle_refusal_is_a_problem_and_its_output_is_not_echoed(self):
        binary = self.kaggle(stderr=f"401 Unauthorized {SENTINEL_KAGGLE}\n", code=1)
        self.healthy(**self.with_kaggle())
        self.assertEqual(self.doctor(REPO, env=self.kaggle_env(binary)), 1, self.text())
        self.assertIn("could not read the kernel (exit 1)", self.out.getvalue())
        self.assertNotIn(SENTINEL_KAGGLE, self.text())

    def test_a_refusal_fix_line_names_only_things_that_exist(self):
        binary = self.kaggle(stderr="401\n", code=1)
        self.healthy(**self.with_kaggle())
        self.doctor(REPO, env=self.kaggle_env(binary))
        fix = fix_lines(self.out.getvalue())
        self.assertEqual(len(fix), 1)
        self.assertNotIn("piv kaggle setup", fix[0])
        self.assertIn("KAGGLE_USERNAME", fix[0])

    def test_kaggle_not_installed_is_unknown_because_a_kaggle_setup_is_expected(self):
        self.healthy(**self.with_kaggle())
        env = self.kaggle_env(self.root / "no-such-kaggle")
        self.assertEqual(self.doctor(REPO, env=env), UNREAD, self.text())
        self.assertIn(
            "[unknown] Kaggle: kaggle is not installed here, so the kernel is not checked", self.out.getvalue()
        )
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_quota_is_unknown_because_the_cli_cannot_read_it(self):
        self.healthy(**self.with_kaggle())
        self.doctor(REPO)
        self.assertIn("[unknown] Kaggle quota: the Kaggle CLI shows no GPU quota", self.out.getvalue())

    def test_a_repo_without_a_kaggle_url_secret_does_not_run_kaggle(self):
        binary = self.kaggle(stdout="running\n")
        self.healthy()
        self.doctor(REPO, env=self.kaggle_env(binary))
        self.assertFalse(self.kaggle_log.exists())


class EndpointTest(DoctorTest):
    def probe(self, url: str | None) -> int:
        """Doctor on a repo with the Kaggle endpoint secret, and the endpoint's URL in the environment (or none)."""
        self.healthy(**self.with_kaggle())
        extra = {} if url is None else {ENDPOINT_ENV: url}
        return self.doctor(REPO, env=self.gh.env(**extra))

    def fresh_gh(self, name: str) -> None:
        self.gh = fakegh.FakeGh(self.root / name)  # a fresh fake per case: routes are first-match

    def test_a_served_endpoint_is_reachable_and_no_key_is_sent(self):
        for status in (200, 401, 403):
            with self.subTest(status=status):
                self.fresh_gh(f"bin{status}")
                with LocalHTTP(status) as endpoint:
                    self.probe(endpoint.url)
                self.assertIn(f"[ok] Endpoint: answered HTTP {status} (no key was sent)", self.out.getvalue())
                request = endpoint.requests[0]
                self.assertEqual(request["path"], "/v1/models")
                self.assertIsNone(request["headers"].get("Authorization"))
                self.assertIsNone(request["headers"].get("x-api-key"))

    def test_a_tunnel_that_is_up_with_no_kernel_serving_is_a_problem(self):
        tunnel = {"ngrok-error-code": "3200"}
        cases = ((404, {}), (500, {}), (502, {}), (200, tunnel), (401, tunnel))
        for index, (status, headers) in enumerate(cases):
            with self.subTest(status=status, headers=headers):
                self.fresh_gh(f"case{index}")
                with LocalHTTP(status, headers=headers) as endpoint:
                    self.assertEqual(self.probe(endpoint.url), 1, self.text())
                self.assertIn(
                    f"[problem] Endpoint: the tunnel is up but the Kaggle kernel is not serving (HTTP {status})",
                    self.out.getvalue(),
                )
                self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_another_answer_is_a_problem_because_it_is_not_a_served_api(self):
        with LocalHTTP(400) as endpoint:
            self.assertEqual(self.probe(endpoint.url), 1, self.text())
        self.assertIn("[problem] Endpoint: answered HTTP 400, which is not a served API answer", self.out.getvalue())

    def test_an_endpoint_that_does_not_answer_is_a_problem_with_a_fix(self):
        self.assertEqual(self.probe(closed_url()), 1, self.text())
        self.assertIn("[problem] Endpoint: the ngrok domain did not answer", self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_a_url_that_is_not_http_is_a_problem(self):
        self.assertEqual(self.probe("ftp://example.invalid"), 1, self.text())
        self.assertIn(
            f"[problem] Endpoint: {ENDPOINT_ENV} in your environment is not an http(s) URL", self.out.getvalue()
        )

    def test_no_url_in_the_environment_is_unknown_for_a_repo_that_uses_kaggle(self):
        self.assertEqual(self.probe(None), UNREAD, self.text())
        self.assertIn(f"[unknown] Endpoint: {ENDPOINT_ENV} is not in your environment", self.out.getvalue())

    def test_a_repo_without_kaggle_is_not_probed_and_is_not_asked_about(self):
        self.healthy()
        with LocalHTTP(200) as endpoint:
            self.doctor(REPO, env=self.gh.env(**{ENDPOINT_ENV: endpoint.url}))
        self.assertEqual(endpoint.requests, [])
        self.assertNotIn("Endpoint", self.out.getvalue())


class AllReposTest(DoctorTest):
    SECOND = "0xctx/other"

    def search(self, *repos: str) -> dict:
        items = [{"full_name": name} for name in repos]
        return {f"api {SEARCH}": [ok_json({"total_count": len(items), "items": items})]}

    def test_all_checks_every_repo_with_the_topic_and_exits_1_if_any_has_a_problem(self):
        self.healthy(self.SECOND, **{f"api repos/{self.SECOND}/actions/permissions": [ok_json({"enabled": False})]})
        self.healthy(REPO)
        found = [{"full_name": REPO}, {"full_name": self.SECOND}]
        self.gh.route(f"api {SEARCH}", ok_json({"total_count": 2, "items": found}))
        self.gh.route("api user", ok_json({"login": OWNER}))
        self.assertEqual(self.doctor("--all"), 1, self.text())
        out = self.out.getvalue()
        self.assertIn(f"piv doctor {REPO}", out)
        self.assertIn(f"piv doctor {self.SECOND}", out)
        self.assertIn(f"[problem] Actions: disabled in {self.SECOND}", out)
        self.assertEqual(len(problem_lines(out)), len(fix_lines(out)))

    def test_all_with_no_repo_on_the_topic_says_so_and_the_unprobed_claude_token_is_unknown(self):
        self.gh.route("api user", ok_json({"login": OWNER}))
        self.gh.route(f"api {SEARCH}", ok_json({"total_count": 0, "items": []}))
        self.assertEqual(self.doctor("--all"), UNREAD, self.text())
        self.assertIn("no repo carries the pivotal topic", self.out.getvalue())

    def test_all_reads_the_engine_release_list_once_for_every_repo(self):  # mutant: the list is read per repo
        self.healthy(self.SECOND)
        self.healthy(REPO)
        found = [{"full_name": REPO}, {"full_name": self.SECOND}]
        self.gh.route(f"api {SEARCH}", ok_json({"total_count": 2, "items": found}))
        self.gh.route("api user", ok_json({"login": OWNER}))
        self.assertEqual(self.doctor("--all"), UNREAD, self.text())
        reads = [call for call in self.gh_calls() if "releases" in " ".join(call["args"])]
        self.assertEqual(len(reads), 1, reads)

    def test_all_over_healthy_repos_exits_unread_not_clean(self):
        self.healthy(self.SECOND)
        self.healthy(REPO)
        found = [{"full_name": REPO}, {"full_name": self.SECOND}]
        self.gh.route(f"api {SEARCH}", ok_json({"total_count": 2, "items": found}))
        self.gh.route("api user", ok_json({"login": OWNER}))
        self.assertEqual(self.doctor("--all"), UNREAD, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertIn("1 check(s) could not be read", self.out.getvalue())


class ExitCodeTest(DoctorTest):
    def test_a_problem_outranks_an_unread_check_and_the_footer_names_both(self):
        self.healthy(**{f"api repos/{REPO}/actions/permissions": [ok_json({"enabled": False})]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("1 problem(s), each with a fix line above", self.out.getvalue())
        self.assertIn("1 check(s) could not be read", self.out.getvalue())

    def test_a_clean_run_with_the_claude_probe_passes_and_says_no_problems(self):
        self.healthy()
        with LocalHTTP(200) as api, mock.patch.object(doctor, "ANTHROPIC_URL", api.url + "/v1/messages"):
            code = self.doctor(REPO, "--probe-claude", env=self.gh.env(ANTHROPIC_API_KEY=SENTINEL_KEY))
        self.assertEqual(code, 0, self.text())
        self.assertIn("no problems", self.out.getvalue())
        self.assertNotIn("could not be read", self.out.getvalue())


class UsageTest(DoctorTest):
    def test_a_repo_and_all_together_exit_2_with_no_gh_call(self):
        self.assertEqual(self.doctor(REPO, "--all"), 2, self.text())
        self.assertEqual(self.gh_calls(), [])

    def test_neither_a_repo_nor_all_exits_2_with_no_gh_call(self):
        self.assertEqual(self.doctor(), 2, self.text())
        self.assertEqual(self.gh_calls(), [])
        self.assertIn("give REPO or --all", self.err.getvalue())

    def test_a_bad_repo_name_exits_2_with_no_gh_call(self):
        self.assertEqual(self.doctor("not-a-repo"), 2, self.text())
        self.assertEqual(self.gh_calls(), [])


class ReadOnlyTest(DoctorTest):
    def test_every_gh_call_is_a_get_with_no_field_or_body_flag(self):
        self.healthy()
        self.doctor(REPO)
        calls = self.gh_calls()
        self.assertTrue(calls, "the doctor made no gh calls")
        write_flags = {"-X", "--method", "-f", "-F", "--raw-field", "--field", "--input"}
        for call in calls:
            self.assertEqual(call["args"][0], "api", call["args"])
            self.assertFalse(write_flags & set(call["args"]), call["args"])
            self.assertEqual(call["stdin"], "", call["args"])

    def test_a_broken_repo_still_makes_only_reads(self):
        self.healthy(**{
            f"api repos/{REPO}/actions/permissions": [ok_json({"enabled": False})],
            f"api repos/{REPO}/contents/{WORKFLOW}": [fakegh.not_found()],
        })
        self.doctor(REPO)
        self.assertTrue(all(call["args"][0] == "api" and "-X" not in call["args"] for call in self.gh_calls()))


class UserVisibleTest(DoctorTest):
    def test_the_launcher_prints_the_fix_lines_for_a_broken_repo_and_exits_1(self):
        self.healthy(**{
            f"api repos/{REPO}/actions/permissions": [ok_json({"enabled": False})],
            f"api repos/{REPO}/actions/secrets": [secrets()],
            f"api repos/{REPO}/contents/{WORKFLOW}": [fakegh.not_found()],
        })
        work = self.root / "work"
        work.mkdir()
        done = subprocess.run(
            [str(LAUNCHER), "doctor", REPO], cwd=work, env=self.gh.env(), capture_output=True, text=True, check=False
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("[problem] Actions: disabled", done.stdout)
        self.assertIn("[problem] Secrets: no repo-level model key is set", done.stdout)
        self.assertIn("[problem] Caller:", done.stdout)
        self.assertEqual(len(problem_lines(done.stdout)), len(fix_lines(done.stdout)))
        self.assertEqual(list(work.iterdir()), [], "doctor wrote to the working directory")


class OrganizationSecretsTest(DoctorTest):
    """A repo owned by an organization may take its model key from an organization secret (R4)."""

    def org_repo(self, **replace: list[dict]) -> None:
        org = {"private": False, "owner": {"login": OWNER, "type": "Organization"}}
        base = {f"api repos/{REPO}": [ok_json(org)], f"api repos/{REPO}/actions/secrets": [secrets()]}
        self.healthy(**base, **replace)

    def org_secrets(self, *items: dict) -> dict:
        listed = {"total_count": len(items), "secrets": list(items)}
        return {f"api orgs/{OWNER}/actions/secrets?per_page=100": [ok_json(listed)]}

    def test_a_model_key_from_the_organization_the_repo_can_see_passes(self):
        self.org_repo(**self.org_secrets({"name": "ANTHROPIC_API_KEY", "visibility": "all"}))
        self.doctor(REPO)
        self.assertIn("[ok] Secrets: a model key is set at the organization (ANTHROPIC_API_KEY)", self.out.getvalue())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_a_selected_organization_key_counts_only_for_a_repo_in_its_list(self):
        selected = {"name": "ANTHROPIC_API_KEY", "visibility": "selected"}
        self.org_repo(
            **self.org_secrets(selected),
            **{f"api orgs/{OWNER}/actions/secrets/ANTHROPIC_API_KEY/repositories": [
                ok_json({"total_count": 1, "repositories": [{"full_name": REPO}]})
            ]},
        )
        self.doctor(REPO)
        self.assertIn("a model key is set at the organization (ANTHROPIC_API_KEY)", self.out.getvalue())

        self.gh = fakegh.FakeGh(self.root / "other")
        self.org_repo(
            **self.org_secrets(selected),
            **{f"api orgs/{OWNER}/actions/secrets/ANTHROPIC_API_KEY/repositories": [
                ok_json({"total_count": 1, "repositories": [{"full_name": "0xctx/elsewhere"}]})
            ]},
        )
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(NO_ORG_KEY, self.out.getvalue())

    def test_a_selected_list_with_a_null_name_does_not_crash_and_does_not_match(self):
        selected = {"name": "ANTHROPIC_API_KEY", "visibility": "selected"}
        self.org_repo(
            **self.org_secrets(selected),
            **{f"api orgs/{OWNER}/actions/secrets/ANTHROPIC_API_KEY/repositories": [
                ok_json({"total_count": 1, "repositories": [{"full_name": None}]})
            ]},
        )
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(NO_ORG_KEY, self.out.getvalue())

    def test_an_organization_whose_secrets_cannot_be_read_is_unknown_not_a_problem(self):
        denied = fakegh.fail("gh: Resource not accessible by integration (HTTP 403)\n", 1)
        self.org_repo(**{f"api orgs/{OWNER}/actions/secrets?per_page=100": [denied]})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(UNKNOWN_ORG + " (HTTP 403)", self.out.getvalue())
        self.assertIn("an organization key is not ruled out", self.out.getvalue())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_an_organization_with_no_model_key_is_a_problem_naming_the_repo_level_gap(self):
        self.org_repo(**self.org_secrets({"name": "GROQ_OTHER", "visibility": "all"}))
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn(NO_ORG_KEY, self.out.getvalue())
        self.assertEqual(len(fix_lines(self.out.getvalue())), 1)

    def test_a_user_owned_repo_does_not_ask_the_organization_endpoint(self):
        self.healthy()
        self.doctor(REPO)
        self.assertFalse(any(call["args"][1].startswith("orgs/") for call in self.gh_calls() if len(call["args"]) > 1))

    def test_an_unknown_visibility_is_unknown_not_a_pass(self):
        self.org_repo(**self.org_secrets({"name": "ANTHROPIC_API_KEY", "visibility": "something-new"}))
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertIn(UNKNOWN_ORG, self.out.getvalue())


class ReadFailureFixTest(DoctorTest):
    def test_each_read_failure_has_its_own_fix_line(self):
        self.healthy(**{
            f"api repos/{REPO}/actions/permissions": [fakegh.fail("gh: Server Error (HTTP 500)\n")],
            f"api repos/{REPO}/contents/{WORKFLOW}": [fakegh.fail("gh: Server Error (HTTP 500)\n")],
        })
        self.doctor(REPO)
        fixes = fix_lines(self.out.getvalue())
        self.assertEqual(len(fixes), 2, self.out.getvalue())
        self.assertEqual(len(set(fixes)), 2, "two read failures share one fix line")
        self.assertIn("Actions settings", fixes[0])
        self.assertIn("caller file", fixes[1])


class ReadinessTest(DoctorTest):
    """The two verdict lines: ready for prepare and ready for land, each yes or no with the reasons (doctor.readiness)."""

    ONE_KEY_SECRETS = ("OPENROUTER_API_KEY",)  # the one-key preset builds with deepseek and reviews with google, both via OpenRouter

    def set_up(self, repo: str = REPO, preset: str | None = "one-key", secrets_set=ONE_KEY_SECRETS, **replace: list[dict]):
        """A repo with the preset named, its secrets set and the rest of healthy(). ``replace`` as in healthy()."""
        routes = {f"api repos/{repo}/actions/secrets": [secrets(*secrets_set)]}
        if preset is not None:
            routes[f"api repos/{repo}/actions/variables/PIVOTAL_PRESET"] = [ok_json({"value": preset})]
        routes.update(replace)
        self.healthy(repo, **routes)

    def verdicts(self) -> tuple[str, str]:
        lines = self.out.getvalue().splitlines()
        prepare = next(line for line in lines if line.startswith("ready for prepare: "))
        land = next(line for line in lines if line.startswith("ready for land: "))
        return prepare, land

    def test_a_fully_set_repo_is_ready_for_prepare_and_for_land(self):  # mutant: the reviewer rule compares doors, not vendors
        self.set_up()
        self.doctor(REPO)  # healthy() leaves the unprobed Claude token unknown, so the exit is 3 (read, not a problem)
        self.assertEqual(self.verdicts(), ("ready for prepare: yes", "ready for land: yes"), self.text())

    def test_no_check_is_no_for_both_verdicts_and_names_the_check(self):  # mutant: the verdict always says yes
        self.set_up(**{f"api repos/{REPO}/actions/variables/PIVOTAL_CHECK": [ok_json({"value": ""})]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        prepare, land = self.verdicts()
        self.assertTrue(prepare.startswith("ready for prepare: no (PIVOTAL_CHECK is not set"), prepare)
        self.assertTrue(land.startswith("ready for land: no (PIVOTAL_CHECK is not set"), land)

    def test_a_preset_without_a_second_vendors_secret_is_yes_for_prepare_and_no_for_land(self):  # mutant: the reviewer rule is ignored
        self.set_up(preset="claude-sub", secrets_set=("CLAUDE_CODE_OAUTH_TOKEN",))
        self.doctor(REPO)
        prepare, land = self.verdicts()
        self.assertEqual(prepare, "ready for prepare: yes", self.text())
        self.assertEqual(
            land,
            "ready for land: no (no review entry of another vendor than anthropic has its secret set in the repo)",
            self.text(),
        )

    def test_a_personal_key_on_a_repo_you_do_not_own_is_a_problem_and_no_for_both(self):  # mutant: the Personal keys problem is ignored
        stranger = {f"api repos/{REPO}": [ok_json({"private": False, "owner": {"login": "stranger", "type": "User"}})]}
        self.set_up(secrets_set=("OPENROUTER_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"), **stranger)
        # The problem is printed with its fix, so the exit is 1; the verdict reads no for both, and names the line once.
        self.assertEqual(self.doctor(REPO), PROBLEM, self.text())
        self.assertIn("[problem] Personal keys: 0xctx/piv-sandbox belongs to stranger, not you, and holds your secrets (CLAUDE_CODE_OAUTH_TOKEN)", self.text())
        self.assertIn("fix: rotate CLAUDE_CODE_OAUTH_TOKEN, then piv remove 0xctx/piv-sandbox --yes and piv init without --allow-personal-keys", self.text())
        prepare, land = self.verdicts()
        self.assertEqual(prepare, "ready for prepare: no (your secret is set on a repo you do not own, see Personal keys)", self.text())
        self.assertEqual(land, "ready for land: no (your secret is set on a repo you do not own, see Personal keys)", self.text())

    def test_a_caller_that_watches_no_workflow_is_no_for_both_and_changes_no_exit_status(self):  # mutant: Trigger is a problem line
        caller = PINNED_CALLER.replace('workflows: ["CI"]', "workflows: []")
        self.set_up(**{f"api repos/{REPO}/contents/{WORKFLOW}": [contents(caller)]})
        self.assertEqual(self.doctor(REPO), UNREAD, self.text())
        self.assertNotIn("[problem]", self.text())
        prepare, land = self.verdicts()
        self.assertEqual(prepare, "ready for prepare: no (the red-main trigger watches no workflow, see Trigger)", self.text())
        self.assertTrue(land.startswith("ready for land: no (the red-main trigger watches no workflow, see Trigger"), land)

    def test_an_unreadable_secret_listing_is_no_for_both(self):  # mutant: a None secret set is read as nothing missing
        self.set_up(**{f"api repos/{REPO}/actions/secrets": [fakegh.fail("gh: HTTP 500 (the listing failed)", 1)]})
        self.assertEqual(self.doctor(REPO), 1, self.text())  # the Secrets check is a problem; the verdict is no for both too
        prepare, land = self.verdicts()
        self.assertIn("the repo's secret names could not be read", prepare, self.text())
        self.assertIn("the repo's secret names could not be read", land, self.text())
        self.assertTrue(prepare.startswith("ready for prepare: no ("), prepare)
        self.assertTrue(land.startswith("ready for land: no ("), land)

    def test_a_custom_preset_the_engine_refuses_is_unread_and_never_falls_back(self):  # mutant: a refused PIVOTAL_PRESET_JSON falls back to presets/one-key.json
        shipped = json.loads((ROOT / "presets" / "one-key.json").read_text(encoding="utf-8"))
        refused = {
            "malformed JSON": "{not json",
            "a JSON list": json.dumps([shipped]),
            "an unknown key": json.dumps({**shipped, "bogus": 1}),
            "an unknown tier": json.dumps({**shipped, "tiers": {**shipped["tiers"], "deploy": ["omp:openrouter/a/b"]}}),
            "a model with !": json.dumps({**shipped, "tiers": {**shipped["tiers"], "build": ["omp:openrouter/deepseek/deepseek!v4"]}}),
        }
        for label, custom in refused.items():
            with self.subTest(label):
                self.setUp()
                self.set_up(**{f"api repos/{REPO}/actions/variables/PIVOTAL_PRESET_JSON": [ok_json({"value": custom})]})
                self.doctor(REPO)
                prepare, land = self.verdicts()
                self.assertTrue(prepare.startswith("ready for prepare: no (") and "PIVOTAL_PRESET_JSON" in prepare, self.text())
                self.assertTrue(land.startswith("ready for land: no (") and "PIVOTAL_PRESET_JSON" in land, self.text())

    def test_a_valid_custom_preset_of_another_name_does_not_replace_the_file(self):  # mutant: the custom preset is read whatever its name
        shipped = json.loads((ROOT / "presets" / "one-key.json").read_text(encoding="utf-8"))
        other = {**shipped, "name": "other", "tiers": {"build": ["pi:openrouter/zz/zz"], "review": shipped["tiers"]["review"]}}
        self.set_up(**{f"api repos/{REPO}/actions/variables/PIVOTAL_PRESET_JSON": [ok_json({"value": json.dumps(other)})]})
        self.doctor(REPO)
        prepare, land = self.verdicts()
        self.assertEqual(prepare, "ready for prepare: yes", self.text())
        self.assertEqual(land, "ready for land: yes", self.text())

    def test_all_counts_the_repos_ready_for_each_verdict_last(self):  # mutant: the land count counts the prepare verdicts
        second = "0xctx/other"
        self.set_up(second, preset="claude-sub", secrets_set=("CLAUDE_CODE_OAUTH_TOKEN",))
        self.set_up(REPO)
        found = [{"full_name": REPO}, {"full_name": second}]
        self.gh.route(f"api {SEARCH}", ok_json({"total_count": 2, "items": found}))
        self.gh.route("api user", ok_json({"login": OWNER}))
        self.doctor("--all")
        lines = self.out.getvalue().splitlines()
        self.assertEqual(lines[-1], "2 of 2 ready for prepare, 1 for land", self.text())
        self.assertEqual(sum(line == "ready for land: yes" for line in lines), 1, self.text())

    def test_an_unset_preset_is_no_for_both_with_the_reason(self):  # mutant: an unreadable preset is dropped from the reasons
        self.set_up(preset=None)
        self.doctor(REPO)
        prepare, land = self.verdicts()
        self.assertEqual(prepare, "ready for prepare: no (PIVOTAL_PRESET is unset (piv preset REPO NAME sets it))", self.text())
        self.assertTrue(land.startswith("ready for land: no (PIVOTAL_PRESET is unset"), land)


class ExperimentalLineDoctorTest(ReadinessTest):
    """piv doctor prints UNMEASURED for an experimental preset and names its model. The line changes neither verdict nor exit."""

    def test_doctor_prints_unmeasured_for_an_experimental_preset_and_keeps_the_verdicts(self):  # mutant: the line is missing -> red
        self.set_up(preset="experimental-bonsai")
        self.doctor(REPO)
        lines = self.text().splitlines()
        self.assertIn("UNMEASURED: this preset is experimental and serves bonsai-2-27b, which no probe has measured "
                      "(docs/MODELS.md, section 7)", lines, self.text())
        self.assertNotIn("UNMEASURED", " ".join(self.verdicts()), self.text())  # the verdict lines do not carry the note

    def test_a_preset_without_the_flag_prints_no_experimental_line(self):  # mutant: every preset says UNMEASURED -> red
        self.set_up(preset="one-key")
        self.doctor(REPO)
        self.assertFalse(any(line.startswith("UNMEASURED: this preset") for line in self.text().splitlines()), self.text())


class UnmeasuredLineDoctorTest(ReadinessTest):
    """piv doctor prints one "unmeasured entry" line for each entry its preset's measured list does not mark. The lines change
    neither the verdicts nor the exit status."""

    SUFFIX = " is not in the preset's measured list (docs/engines.md)"

    def unmeasured_lines(self) -> list[str]:
        return [line for line in self.out.getvalue().splitlines() if line.startswith("unmeasured entry: ")]

    def test_doctor_prints_one_line_for_each_unmeasured_entry_of_the_shipped_preset(self):  # mutant: doctor prints none -> red
        self.set_up(preset="one-key")
        self.doctor(REPO)
        self.assertEqual(self.unmeasured_lines(), [
            "unmeasured entry: omp:openrouter/deepseek/deepseek-v4-flash" + self.SUFFIX,
            "unmeasured entry: omp:openrouter/google/gemini-3-flash-preview" + self.SUFFIX,
        ], self.text())

    def test_a_custom_preset_that_marks_every_entry_prints_no_line_and_keeps_the_verdict_and_exit(self):  # mutant: lines ignore measured -> red
        marked = json.loads((ROOT / "presets" / "one-key.json").read_text(encoding="utf-8"))
        marked["measured"] = [spec for tier in ("build", "review") for spec in marked["tiers"][tier]]
        self.set_up(**{f"api repos/{REPO}/actions/variables/PIVOTAL_PRESET_JSON": [ok_json({"value": json.dumps(marked)})]})
        rc = self.doctor(REPO)
        self.assertEqual(self.unmeasured_lines(), [], self.text())
        self.assertEqual(self.verdicts(), ("ready for prepare: yes", "ready for land: yes"), self.text())
        self.assertEqual(rc, 3, self.text())  # the unprobed Claude token is unknown, as in ReadinessTest: read, not a problem

    def test_the_shipped_one_key_lines_keep_the_same_verdicts_and_exit(self):  # mutant: the lines turn a yes into a no or a problem -> red
        self.set_up(preset="one-key")
        rc = self.doctor(REPO)
        self.assertEqual(self.verdicts(), ("ready for prepare: yes", "ready for land: yes"), self.text())
        self.assertEqual(rc, 3, self.text())
        self.assertNotIn("[problem]", self.text())

    def test_the_unmeasured_entries_of_a_preset_are_the_ones_its_measured_list_does_not_name(self):  # mutant: measured ignored -> red
        read = doctor.preset_entries_of({
            "name": "x",
            "tiers": {"build": ["omp:openrouter/deepseek/deepseek-v4-flash"], "review": ["omp:google/gemini-3.6-flash"]},
            "measured": ["omp:google/gemini-3.6-flash"],
        })
        self.assertEqual(read.unmeasured, ("omp:openrouter/deepseek/deepseek-v4-flash",))
        bare = doctor.preset_entries_of({
            "name": "x",
            "tiers": {"build": ["omp:openrouter/deepseek/deepseek-v4-flash"], "review": ["omp:google/gemini-3.6-flash"]},
        })
        self.assertEqual(bare.unmeasured, ("omp:openrouter/deepseek/deepseek-v4-flash", "omp:google/gemini-3.6-flash"))


class ReadinessRulesTest(unittest.TestCase):
    """The pure rules: readiness(findings, preset, secrets). Each finding is the line a check prints."""

    LINES = (
        doctor.ok("Caller: .github/workflows/pivotal.yml structure checked (not validated as YAML), engine: 0xctx/pivotal pinned to 1234567890ab"),
        doctor.ok("pin: 1234567890ab (release v1.0.0)"),
        doctor.ok("Actions: enabled"),
        doctor.ok("Level: prepare, and a change is ready only on a green base (the baseline is checked on each run, not by doctor)"),
        doctor.ok("Trigger: the red-main trigger watches CI"),
        doctor.skipped("Personal keys: 0xctx/piv-sandbox is yours, so the personal keys do not apply"),
    )

    @staticmethod
    def preset(build: str, *review: str) -> doctor.PresetEntries:
        return doctor.preset_entries_of({"name": "rules", "tiers": {"build": [build], "review": list(review)}})

    OMP_BUILD = "omp:openrouter/deepseek/deepseek-v4-flash"
    OMP_REVIEW = "omp:openrouter/google/gemini-3-flash-preview"

    def test_every_build_entry_needs_a_cross_vendor_reviewer_for_land(self):  # mutant: only the first build entry is checked
        preset = doctor.preset_entries_of(
            {"name": "rules", "tiers": {"build": ["pi:openai/gpt-5", "claude:anthropic/opus"], "review": ["claude:anthropic/sonnet"]}}
        )
        prepare, land = doctor.readiness(self.LINES, preset, frozenset({"OPENAI_API_KEY", "ANTHROPIC_API_KEY"}))
        self.assertTrue(prepare.ready, prepare.reasons)
        self.assertEqual(
            land.reasons,
            ("no review entry of another vendor than anthropic has its secret set in the repo",),
        )

    def test_a_problem_outside_the_rule_list_is_no_for_both_and_names_its_label(self):  # mutant: only the rule lines decide
        cases = (
            ("Runner", "Runner: no self-hosted runner is online for 0xctx/piv-sandbox, so its jobs would wait"),
            ("Actions minutes", "Actions minutes: none included left (10 of 10 used; the billing endpoint is unverified)"),
            ("Kaggle", "Kaggle: kernel 0xctx/pivotal-serve ended in error"),
            ("Endpoint", "Endpoint: the tunnel is up but the Kaggle kernel is not serving (HTTP 404)"),
            ("Secrets", "Secrets: PIVOTAL_KAGGLE_URL is set but PIVOTAL_KAGGLE_KEY is not"),
        )
        for label, line in cases:
            with self.subTest(label):
                lines = [*self.LINES, doctor.problem(line, "a fix")]
                prepare, land = doctor.readiness(lines, self.preset(self.OMP_BUILD, self.OMP_REVIEW), frozenset({"OPENROUTER_API_KEY"}))
                self.assertEqual(prepare.reasons, (f"{label} has a problem, see {label}",))
                self.assertEqual(land.reasons, (f"{label} has a problem, see {label}",))

    def test_an_unreadable_secret_listing_reads_both_no(self):  # mutant: a None secret set is read as nothing missing
        prepare, land = doctor.readiness(self.LINES, self.preset(self.OMP_BUILD, self.OMP_REVIEW), None)
        self.assertEqual(prepare.reasons, ("the repo's secret names could not be read",))
        self.assertEqual(land.reasons, ("the repo's secret names could not be read",))

    def test_an_unknown_first_build_vendor_reads_land_no(self):  # mutant: an unknown vendor counts as a reviewer of another vendor
        prepare, land = doctor.readiness(self.LINES, self.preset("pi:openrouter/mystery-1", self.OMP_REVIEW), frozenset({"OPENROUTER_API_KEY"}))
        self.assertTrue(prepare.ready, prepare.reasons)
        self.assertEqual(
            land.reasons,
            ("the first build entry pi:openrouter/mystery-1 has no known vendor, so no reviewer can be shown to differ",),
        )

    def test_an_absent_rule_line_is_not_confirmed_so_both_are_no(self):  # mutant: an absent line passes as ok
        lines = [line for line in self.LINES if not line.text.startswith("Caller")]
        prepare, land = doctor.readiness(lines, self.preset(self.OMP_BUILD, self.OMP_REVIEW), frozenset({"OPENROUTER_API_KEY"}))
        self.assertEqual(prepare.reasons, ("no caller pinned to an engine release, see Caller",))
        self.assertEqual(land.reasons, ("no caller pinned to an engine release, see Caller",))

    def test_a_model_spec_with_a_control_character_is_printed_as_ascii_in_a_reason(self):  # mutant: the spec is printed raw
        bad = doctor.PresetEntry("omp:openrouter/x\x1b[2J", None, ("OPENROUTER_API_KEY",))
        prepare, land = doctor.readiness(self.LINES, doctor.PresetEntries(build=(bad,), review=()), frozenset())
        for verdict in (prepare, land):
            self.assertTrue(verdict.reasons, verdict)
            self.assertNotIn("\x1b", " ".join(verdict.reasons))

    def test_a_check_line_that_is_skipped_or_unknown_is_not_confirmed(self):  # mutant: a skipped line passes as ok
        lines = [doctor.skipped("Actions: enabled") if line.text.startswith("Actions") else line for line in self.LINES]
        prepare, land = doctor.readiness(lines, self.preset("omp:openrouter/deepseek/deepseek-v4-flash", "omp:openrouter/google/gemini-3-flash-preview"), frozenset({"OPENROUTER_API_KEY"}))
        self.assertEqual(prepare.reasons, ("Actions is not confirmed enabled, see Actions",))
        self.assertEqual(land.reasons, ("Actions is not confirmed enabled, see Actions",))

    def test_the_watch_level_reads_no_check_and_says_so(self):  # mutant: watch counts as a set PIVOTAL_CHECK
        lines = [doctor.ok("Level: watch: nothing is built") if line.text.startswith("Level: ") else line for line in self.LINES]
        prepare, _land = doctor.readiness(lines, self.preset("omp:openrouter/deepseek/deepseek-v4-flash", "omp:openrouter/google/gemini-3-flash-preview"), frozenset({"OPENROUTER_API_KEY"}))
        self.assertEqual(prepare.reasons, ("PIVOTAL_CHECK is not read at level watch, so it is not confirmed, see Level",))

    def test_a_reviewer_of_the_same_vendor_is_no_for_land(self):  # mutant: the vendor is not compared
        preset = self.preset("omp:openrouter/deepseek/deepseek-v4-flash", "omp:openrouter/deepseek/deepseek-v4-pro")
        prepare, land = doctor.readiness(self.LINES, preset, frozenset({"OPENROUTER_API_KEY"}))
        self.assertTrue(prepare.ready)
        self.assertEqual(land.reasons, ("no review entry of another vendor than deepseek has its secret set in the repo",))

    def test_a_trigger_that_watches_no_workflow_is_no_for_both(self):  # mutant: the Trigger line is not read
        lines = [doctor.problem("Trigger: the caller's workflow_run watches no workflow, so a red main starts no incident", "fix")
                 if line.text.startswith("Trigger") else line for line in self.LINES]
        prepare, land = doctor.readiness(lines, self.preset("omp:openrouter/deepseek/deepseek-v4-flash", "omp:openrouter/google/gemini-3-flash-preview"), frozenset({"OPENROUTER_API_KEY"}))
        self.assertEqual(prepare.reasons, ("the red-main trigger watches no workflow, see Trigger",))
        self.assertEqual(land.reasons, ("the red-main trigger watches no workflow, see Trigger",))

    def test_the_workflow_run_watches_are_read_from_the_caller_without_comments(self):  # mutant: comments are not removed
        self.assertEqual(doctor.workflow_run_watches(PINNED_CALLER), ["CI"])
        self.assertEqual(doctor.workflow_run_watches("on:\n  workflow_run:\n    workflows: []\n    types: [completed]\n"), [])
        self.assertEqual(doctor.workflow_run_watches("on:\n  workflow_run:\n    workflows:\n      - Build\n      - 'Lint'\n"), ["Build", "Lint"])
        self.assertEqual(doctor.workflow_run_watches("on:\n  push:\n"), [])
        self.assertEqual(doctor.workflow_run_watches("on:\n  workflow_run:\n    # workflows: [CI]\n    types: [completed]\n"), [])


class OwnerAndTriggerTest(DoctorTest):
    """Trigger decides the verdict only. Personal keys prints its line and reads the secret names once for a foreign repo."""

    def stranger_repo(self, *listed: str) -> None:
        stranger = {f"api repos/{REPO}": [ok_json({"private": False, "owner": {"login": "stranger", "type": "User"}})]}
        self.healthy(**stranger, **{f"api repos/{REPO}/actions/secrets": [secrets(*listed)]})

    def test_the_personal_keys_check_lists_the_secret_names_once_for_a_repo_you_do_not_own(self):  # mutant: one listing per personal name
        self.stranger_repo("KAGGLE_KEY")
        gh = Gh(str(self.gh.path), self.gh.env())
        finding = doctor.personal_keys(gh, REPO, doctor.Account(gh))
        self.assertEqual(finding.status, "problem", finding.text)
        listings = [call for call in self.gh_calls() if any("actions/secrets" in arg for arg in call["args"])]
        self.assertEqual(len(listings), 1, listings)

    def test_the_personal_keys_problem_names_only_the_personal_secrets_held(self):  # mutant: an organization or team secret counts as yours
        self.stranger_repo("KAGGLE_USERNAME", "OPENAI_API_KEY")
        gh = Gh(str(self.gh.path), self.gh.env())
        finding = doctor.personal_keys(gh, REPO, doctor.Account(gh))
        self.assertEqual(finding.status, "problem", finding.text)
        self.assertIn("holds your secrets (KAGGLE_USERNAME)", finding.text)
        self.assertNotIn("OPENAI_API_KEY", finding.text)

    def test_a_workflow_name_with_a_control_character_is_printed_as_ascii_in_the_trigger_text(self):  # mutant: the name is printed raw
        caller = PINNED_CALLER.replace('workflows: ["CI"]', "workflows: [CI\x1b[2J]")
        self.healthy(**{f"api repos/{REPO}/contents/{WORKFLOW}": [contents(caller)]})
        gh = Gh(str(self.gh.path), self.gh.env())
        finding = doctor.trigger(gh, REPO)
        # The name is not one the repo has, so the trigger is a problem; the name is shown as ascii, not raw.
        self.assertEqual(finding.status, "problem", finding.text)
        self.assertNotIn("\x1b", finding.text)
        self.assertIn("\\x1b", finding.text)


class WorkflowNamesTriggerTest(DoctorTest):
    """The red-main trigger watches the names the caller writes, and each must be a workflow the repo has. Trigger decides
    the verdict only: a name the repo lacks makes both verdicts no, and the exit status does not change."""

    def listing(self, *names: str) -> dict:
        """gh api repos/O/R/actions/workflows: the names given, each at its own file, and the caller's own file."""
        listed = [{"name": name, "path": f".github/workflows/{name.lower().replace(' ', '-')}.yml"} for name in names]
        listed.append({"name": "pivotal", "path": WORKFLOW})
        return ok_json({"total_count": len(listed), "workflows": listed})

    def verdicts_for(self, caller: str | None = None, listing: dict | None = None, replace: dict | None = None) -> tuple[str, str]:
        """Both verdict lines for a repo with one-key's secret set, the caller and listing given, and ``replace`` as in healthy()."""
        routes = {
            f"api repos/{REPO}/actions/secrets": [secrets("OPENROUTER_API_KEY")],
            f"api repos/{REPO}/actions/variables/PIVOTAL_PRESET": [ok_json({"value": "one-key"})],
        }
        if caller is not None:
            routes[f"api repos/{REPO}/contents/{WORKFLOW}"] = [contents(caller)]
        if listing is not None:
            routes[f"api repos/{REPO}/actions/workflows"] = [listing]
        routes.update(replace or {})
        self.healthy(**routes)
        self.doctor(REPO)
        lines = self.out.getvalue().splitlines()
        return (
            next(line for line in lines if line.startswith("ready for prepare: ")),
            next(line for line in lines if line.startswith("ready for land: ")),
        )

    def test_names_the_repo_has_are_watched_and_the_verdict_is_yes(self):  # mutant: a quoted name is read with its quotes
        caller = PINNED_CALLER.replace('workflows: ["CI"]', 'workflows: ["Build Test", "CI"]')
        prepare, land = self.verdicts_for(caller, self.listing("Build Test", "CI"))
        self.assertTrue(prepare.startswith("ready for prepare: yes"), prepare)
        self.assertTrue(land.startswith("ready for land: yes"), land)

    def test_a_watched_name_the_repo_lacks_is_no_for_both_and_prints_no_problem_line(self):  # mutant: the names are not checked against the repo
        caller = PINNED_CALLER.replace('workflows: ["CI"]', 'workflows: ["CI", "Deploy"]')
        prepare, land = self.verdicts_for(caller, self.listing("CI"))
        self.assertEqual(prepare, "ready for prepare: no (the red-main trigger names a workflow that does not exist, see Trigger)", self.text())
        self.assertTrue(land.startswith("ready for land: no (the red-main trigger names a workflow that does not exist, see Trigger"), land)
        self.assertNotIn("[problem]", self.text())

    def test_an_unreadable_workflow_listing_leaves_the_trigger_unconfirmed_so_no_for_both(self):  # mutant: the trigger is ok without a read
        prepare, land = self.verdicts_for(replace={f"api repos/{REPO}/actions/workflows": [fakegh.fail("gh: Server Error (HTTP 500)\n")]})
        self.assertEqual(prepare, "ready for prepare: no (the red-main trigger is not confirmed, see Trigger)", self.text())
        self.assertTrue(land.startswith("ready for land: no (the red-main trigger is not confirmed, see Trigger"), land)

    def test_a_workflow_run_list_piv_cannot_read_is_no_for_both_and_names_the_line(self):  # mutant: the list is read as empty, so the reason is that it watches no workflow
        caller = PINNED_CALLER.replace('workflows: ["CI"]', 'workflows: ["CI",\n      "Build"]')
        prepare, land = self.verdicts_for(caller, self.listing("CI", "Build"))
        reason = "the red-main trigger's workflow_run list is not one piv can read, see Trigger"
        self.assertEqual(prepare, f"ready for prepare: no ({reason})", self.text())
        self.assertTrue(land.startswith(f"ready for land: no ({reason}"), land)

    def test_a_caller_left_with_the_template_workflow_placeholder_is_a_problem(self):  # mutant: the placeholder is not a caller flaw
        caller = CALLER.replace(init.ENGINE_PLACEHOLDER, init.ENGINE_REPO).replace(ZEROS, SHA)
        self.healthy(**{f"api repos/{REPO}/contents/{WORKFLOW}": [contents(caller)]})
        self.assertEqual(self.doctor(REPO), 1, self.text())
        self.assertIn("still has the template's workflow placeholder", self.out.getvalue())

    def test_a_name_written_with_an_escaped_quote_is_read_back_as_the_name(self):  # mutant: the escape is not undone
        caller = PINNED_CALLER.replace('workflows: ["CI"]', 'workflows: ["Lint \\"fast\\""]')
        prepare, _land = self.verdicts_for(caller, self.listing('Lint "fast"'))
        self.assertTrue(prepare.startswith("ready for prepare: yes"), prepare)


class PersonalKeysLineTest(DoctorTest):
    """The Personal keys check prints one line per repo: a problem with its fix line when a repo you do not own holds one of your
    personal keys; ok when it holds none; skipped when you own it (the check does not apply)."""

    def stranger(self, *listed: str) -> None:
        stranger = {f"api repos/{REPO}": [ok_json({"private": False, "owner": {"login": "stranger", "type": "User"}})]}
        self.healthy(**stranger, **{f"api repos/{REPO}/actions/secrets": [secrets(*listed)]})

    def test_a_foreign_repo_holding_the_subscription_token_is_a_problem_with_the_fix_line(self):  # mutant: a foreign repo is read as yours
        self.stranger("CLAUDE_CODE_OAUTH_TOKEN")
        self.assertEqual(self.doctor(REPO), PROBLEM, self.text())
        lines = self.out.getvalue().splitlines()
        self.assertIn("  [problem] Personal keys: 0xctx/piv-sandbox belongs to stranger, not you, and holds your secrets (CLAUDE_CODE_OAUTH_TOKEN)", lines)
        self.assertIn("      fix: rotate CLAUDE_CODE_OAUTH_TOKEN, then piv remove 0xctx/piv-sandbox --yes and piv init without --allow-personal-keys", lines)

    def test_a_foreign_repo_holding_the_kaggle_endpoint_key_is_a_problem_with_the_fix_line(self):  # mutant: the endpoint pair is not a held name
        self.stranger("PIVOTAL_KAGGLE_KEY")
        self.assertEqual(self.doctor(REPO), PROBLEM, self.text())
        lines = self.out.getvalue().splitlines()
        self.assertIn("  [problem] Personal keys: 0xctx/piv-sandbox belongs to stranger, not you, and holds your secrets (PIVOTAL_KAGGLE_KEY)", lines)
        self.assertIn("      fix: piv kaggle rotate for the endpoint key, then piv remove 0xctx/piv-sandbox --yes and piv init without --allow-shared-kaggle", lines)

    def test_a_foreign_repo_holding_none_of_your_personal_keys_is_ok(self):  # mutant: every foreign repo is a problem
        self.stranger("OPENAI_API_KEY")  # a shared key is not personal: it may sit on a repo you do not own
        self.doctor(REPO)
        self.assertIn("  [ok] Personal keys: 0xctx/piv-sandbox belongs to stranger, not you, and holds none of your secrets",
                      self.out.getvalue().splitlines())
        self.assertNotIn("[problem] Personal keys", self.text())

    def test_an_unreadable_owner_is_a_problem_and_the_verdict_says_it_is_not_confirmed(self):  # mutant: a failed owner read counts as yours
        self.healthy(**{f"api repos/{REPO}": [fakegh.fail("gh: Server Error (HTTP 500)\n")]})
        self.assertEqual(self.doctor(REPO), PROBLEM, self.text())
        self.assertIn("[problem] Personal keys: could not be read:", self.text())
        prepare = next(line for line in self.out.getvalue().splitlines() if line.startswith("ready for prepare: "))
        self.assertIn("the repo's owner is not confirmed, see Personal keys", prepare, self.text())
        self.assertTrue(prepare.startswith("ready for prepare: no ("), prepare)

    def test_mine_names_an_organization_you_run_so_its_personal_key_is_skipped(self):  # mutant: doctor ignores --mine
        org = {f"api repos/{REPO}": [ok_json({"private": False, "owner": {"login": "acme", "type": "Organization"}})]}
        self.healthy(**org, **{f"api repos/{REPO}/actions/secrets": [secrets("CLAUDE_CODE_OAUTH_TOKEN")]})
        self.doctor(REPO, "--mine", "ACME")  # compared without case, as init compares it
        self.assertIn("  [skipped] Personal keys: 0xctx/piv-sandbox is yours, so the personal keys do not apply",
                      self.out.getvalue().splitlines())
        self.assertNotIn("[problem] Personal keys", self.text())

    def test_without_mine_the_same_organization_repo_holding_the_token_is_a_problem(self):  # mutant: an organization repo is read as yours
        org = {f"api repos/{REPO}": [ok_json({"private": False, "owner": {"login": "acme", "type": "Organization"}})]}
        self.healthy(**org, **{f"api repos/{REPO}/actions/secrets": [secrets("CLAUDE_CODE_OAUTH_TOKEN")]})
        self.assertEqual(self.doctor(REPO), PROBLEM, self.text())
        self.assertIn("  [problem] Personal keys: 0xctx/piv-sandbox belongs to acme, not you, and holds your secrets (CLAUDE_CODE_OAUTH_TOKEN)",
                      self.out.getvalue().splitlines())

    def test_a_mine_that_is_not_an_owner_name_is_refused_before_any_read(self):  # mutant: doctor does not validate --mine
        self.healthy()
        self.assertEqual(self.doctor(REPO, "--mine", "bad owner"), 2, self.err.getvalue())
        self.assertIn("--mine must be a GitHub owner name", self.err.getvalue())
        self.assertEqual(self.gh_calls(), [], "a refused --mine makes no gh call")

    def test_a_secret_list_cut_short_is_a_problem_that_names_the_limit_and_never_holds_none(self):  # mutant: no total_count guard on the secret list
        stranger = {f"api repos/{REPO}": [ok_json({"private": False, "owner": {"login": "stranger", "type": "User"}})]}
        first_hundred = [{"name": f"SECRET_{number}"} for number in range(100)]  # the personal name sits past the page
        listing = ok_json({"total_count": 101, "secrets": first_hundred})
        self.healthy(**stranger, **{f"api repos/{REPO}/actions/secrets": [listing]})
        self.assertEqual(self.doctor(REPO), PROBLEM, self.text())
        lines = self.out.getvalue().splitlines()
        self.assertTrue(any(line.startswith("  [problem] Personal keys: could not be read:") for line in lines), self.text())
        self.assertIn("doctor reads the first 100 only", self.text())
        self.assertNotIn("holds none", self.text())

    def test_a_repo_you_own_skips_the_personal_keys_line_whatever_it_holds(self):  # mutant: an owned repo is a problem when it holds a personal key
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [secrets("CLAUDE_CODE_OAUTH_TOKEN", "KAGGLE_KEY")]})
        self.doctor(REPO)
        self.assertIn("  [skipped] Personal keys: 0xctx/piv-sandbox is yours, so the personal keys do not apply",
                      self.out.getvalue().splitlines())
        self.assertNotIn("[problem]", self.text())


class SharedDefinitionsTest(unittest.TestCase):
    def test_the_personal_secrets_are_four_init_secrets_that_the_tenant_key_rule_will_reuse(self):  # mutant: a fifth name, or a name not in init
        self.assertEqual(doctor.PERSONAL_SECRETS, ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "KAGGLE_KEY", "KAGGLE_USERNAME"))
        self.assertTrue(set(doctor.PERSONAL_SECRETS) <= set(init.SECRETS))

    def test_the_model_keys_are_init_secrets_and_not_a_copy(self):
        self.assertTrue(set(doctor.MODEL_KEYS) <= set(init.SECRETS))
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", doctor.MODEL_KEYS)
        self.assertNotIn("KAGGLE_KEY", doctor.MODEL_KEYS)

    def test_the_kaggle_and_runner_names_are_init_definitions_and_doctor_copies_none(self):
        self.assertIn(init.KAGGLE_URL, init.SECRETS)
        self.assertIn(init.KAGGLE_KEY, init.SECRETS)
        self.assertEqual(init.KAGGLE_URL, "PIVOTAL_KAGGLE_URL")
        self.assertEqual(init.KAGGLE_KEY, "PIVOTAL_KAGGLE_KEY")
        self.assertEqual(init.RUNNER_VARIABLE, "PIVOTAL_RUNNER")

        source = (ROOT / "gh-piv" / "piv" / "doctor.py").read_text(encoding="utf-8")
        for literal in ('"PIVOTAL_KAGGLE_URL"', '"PIVOTAL_KAGGLE_KEY"', '"PIVOTAL_RUNNER"'):
            self.assertNotIn(literal, source)


if __name__ == "__main__":
    unittest.main()


FLEET = "0xctx/piv-fleet"
FLEET_WORKFLOW = f"repos/{FLEET}/contents/.github/workflows/pivotal-fleet.yml"
FLEET_SCOPES = "Metadata, Issues, Pull requests, Actions, Checks: read"


class FleetLineTest(DoctorTest):
    """doctor --fleet OWNER/FLEET_REPO: one line for the fleet repo, its workflow and its token's name (never a value)."""

    def fleet_routes(self, *, workflow=None, secret_names=("PIVOTAL_FLEET_TOKEN",)) -> None:
        self.gh.route(f"api {FLEET_WORKFLOW}", workflow if workflow is not None else contents("name: pivotal-fleet\n"), first=True)
        self.gh.route(f"api repos/{FLEET}/actions/secrets", secrets(*secret_names), first=True)

    def test_a_fleet_repo_with_the_workflow_and_the_token_is_ok(self):
        self.fleet_routes()
        # 3, not 0: the environment's unprobed Claude token line is unknown on every doctor run (without --probe-claude).
        self.assertEqual(self.doctor("--fleet", FLEET), 3, self.text())
        self.assertIn(f"[ok] fleet repo {FLEET}: {fleet.FLEET_WORKFLOW_PATH} is installed and PIVOTAL_FLEET_TOKEN is set", self.out.getvalue())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_a_fleet_repo_without_its_workflow_is_a_problem_with_the_setup_fix(self):  # mutant: a 404 read as installed is red
        self.fleet_routes(workflow=fakegh.not_found())
        self.assertEqual(self.doctor("--fleet", FLEET), 1, self.text())
        self.assertIn("the workflow is not installed", self.out.getvalue())
        fixes = fix_lines(self.out.getvalue())
        self.assertEqual(len(fixes), 1, self.text())
        self.assertIn(f"gh piv fleet setup {FLEET}", fixes[0])

    def test_a_fleet_repo_without_the_token_names_the_token_and_its_scopes(self):  # mutant: the token not checked is red
        self.fleet_routes(secret_names=())
        self.assertEqual(self.doctor("--fleet", FLEET), 1, self.text())
        self.assertIn("PIVOTAL_FLEET_TOKEN is not set", self.out.getvalue())
        self.assertIn(FLEET_SCOPES, fix_lines(self.out.getvalue())[0])

    def test_the_fleet_line_alone_reads_no_managed_repo(self):  # mutant: the managed repos are listed too is red
        self.fleet_routes()
        self.assertEqual(self.doctor("--fleet", FLEET), 3, self.text())  # 3: the unprobed Claude line, as on every run
        joined = [" ".join(c["args"]) for c in self.gh_calls()]
        self.assertFalse(any("search/repositories" in call or call.endswith(" user") for call in joined), joined)
        self.assertNotIn("piv doctor 0xctx", self.out.getvalue())

    def test_a_secret_list_that_cannot_be_read_is_unknown_not_ok(self):  # mutant: a failed read counted as ok is red
        self.gh.route(f"api repos/{FLEET}/actions/secrets", fakegh.fail("gh: HTTP 500\n"), first=True)
        self.gh.route(f"api {FLEET_WORKFLOW}", contents("name: pivotal-fleet\n"), first=True)
        self.assertEqual(self.doctor("--fleet", FLEET), 3, self.text())
        self.assertIn("[unknown]", self.out.getvalue())
        self.assertNotIn("[ok] fleet repo", self.out.getvalue())

    def test_a_fleet_repo_that_is_not_owner_name_is_a_usage_error_with_no_gh_call(self):
        self.assertEqual(self.doctor("--fleet", "not-a-repo"), 2, self.text())
        self.assertEqual(self.gh_calls(), [])


ACCOUNT_NAME = "zz-account-probe"  # a value that must never reach doctor's output: the account's name is a secret's value


class KaggleAccountLineTest(DoctorTest):
    """The Kaggle account of a repo, by the presence of its KAGGLE_USERNAME and KAGGLE_KEY secrets only: GitHub returns
    no value, and doctor never prints the one in the environment either. The endpoint secrets are a separate check."""

    def account(self, *names: str) -> None:
        self.healthy(**{f"api repos/{REPO}/actions/secrets": [secrets("CLAUDE_CODE_OAUTH_TOKEN", *names)]})

    def line(self) -> str:
        lines = [line for line in self.out.getvalue().splitlines() if "Kaggle account:" in line]
        self.assertEqual(len(lines), 1, self.out.getvalue())
        return lines[0]

    def run_doctor(self, **extra: str) -> int:
        # No kaggle binary here: the kernel check reads it as not installed, so no line can show the environment's name.
        env = self.gh.env(PIV_KAGGLE=str(self.root / "no-such-kaggle"), **extra)
        return self.doctor(REPO, env=env)

    def test_a_repo_with_its_own_account_says_so_by_presence_and_shows_no_value(self):  # mutant: the name or the key is printed
        self.account("KAGGLE_USERNAME", "KAGGLE_KEY")
        self.run_doctor(KAGGLE_USERNAME=ACCOUNT_NAME, KAGGLE_KEY=SENTINEL_KAGGLE)
        self.assertEqual(self.line(), f"  [ok] Kaggle account: {REPO} has its own Kaggle account (KAGGLE_USERNAME and "
                                      "KAGGLE_KEY are set; their values are secrets and are not shown)")
        self.assertNotIn(ACCOUNT_NAME, self.text())
        self.assertNotIn(SENTINEL_KAGGLE, self.text())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_a_repo_with_no_account_says_plainly_that_it_has_none(self):  # mutant: the line is left out when there is no account
        self.account()
        self.run_doctor()
        self.assertEqual(self.line(), f"  [skipped] Kaggle account: {REPO} has none (KAGGLE_USERNAME and KAGGLE_KEY are not "
                                      "set), and it uses no Kaggle endpoint")
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_an_endpoint_with_no_account_is_said_plainly_and_is_not_a_problem(self):  # mutant: no account is read as ok
        self.account("PIVOTAL_KAGGLE_URL", "PIVOTAL_KAGGLE_KEY")
        self.run_doctor()
        self.assertIn("has none (KAGGLE_USERNAME and KAGGLE_KEY are not set), so its models-up job can reuse a live kernel",
                      self.line())
        self.assertEqual(problem_lines(self.out.getvalue()), [])

    def test_an_account_with_only_its_name_is_said_plainly_with_no_value_and_no_extra_fix(self):  # mutant: the half account is read as whole
        self.account("KAGGLE_USERNAME")
        self.run_doctor(KAGGLE_USERNAME=ACCOUNT_NAME)
        self.assertEqual(self.line(), f"  [skipped] Kaggle account: KAGGLE_USERNAME is set but KAGGLE_KEY is not, so {REPO} "
                                      "has no usable Kaggle account (models-up needs both)")
        self.assertEqual(fix_lines(self.out.getvalue()), [], "the lone secret gets no fix line of its own")
        self.assertEqual(problem_lines(self.out.getvalue()), [])
        self.assertNotIn(ACCOUNT_NAME, self.text())

    def test_the_account_line_is_read_from_the_repos_secret_names_only(self):  # mutant: the environment decides the account
        self.account()
        self.run_doctor(KAGGLE_USERNAME=ACCOUNT_NAME, KAGGLE_KEY=SENTINEL_KAGGLE)
        self.assertIn("has none", self.line(), "an environment variable is not the repo's account")
        self.assertNotIn(ACCOUNT_NAME, self.text())


if __name__ == "__main__":
    unittest.main()
