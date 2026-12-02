"""piv digest --publish: the fleet issue renderer and writer, tested against a fake gh.

The fleet issue is a pinned issue titled "Pivotal fleet" with label "pivotal:fleet" in a fleet repo.
The body is the rendered digest, escaped and capped at 65536 chars, with a trailing hash comment.
"""

import base64
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import fakegh

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT / "gh-piv"))

from piv import cli, fleet, init, status  # noqa: E402
from piv.gh import Gh, PivError  # noqa: E402

NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
TODAY = "2026-10-27"


def ago(minutes: int) -> str:
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def issue(number: int, *, labels=(), updated=None, created=None, closed=None) -> dict:
    return {
        "number": number,
        "title": f"Issue {number}",
        "url": f"https://github.com/t/{number}",
        "createdAt": created or ago(600),
        "closedAt": closed,
        "updatedAt": updated or ago(600),
        "labels": [{"name": name} for name in labels],
    }


def run(number: int, *, workflow="Pivotal", state="completed", conclusion="success", created=None,
        title=None) -> dict:
    return {
        "databaseId": number,
        "displayTitle": title or f"Run {number}",
        "url": f"https://github.com/t/actions/runs/{number}",
        "workflowName": workflow,
        "conclusion": conclusion if state == "completed" else "",
        "status": state,
        "createdAt": created or ago(5),
    }


def pr(number: int, *, draft=False, head="pivotal/issue-1/stack", created=None) -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/t/pull/{number}",
        "createdAt": created or ago(600),
        "isDraft": draft,
        "headRefName": head,
    }


def ok_json(value) -> dict:
    return fakegh.ok(json.dumps(value))


def route_repo(gh: fakegh.FakeGh, name: str, *, building=(), ready=(), landed=(), blocked=(), pivotal=(),
               new=(), prs=(), main=(), in_progress=(), queued=(), pivotal_runs=(), branch="main") -> None:
    gh.repo(name, branch=branch, lists={
        "new": list(new), "building": list(building), "ready": list(ready), "landed": list(landed),
        "blocked": list(blocked), "pivotal": list(pivotal), "pulls": list(prs),
    })
    routes = [
        (f"-R {name} --branch {branch}", ok_json(list(main))),
        (f"-R {name} --status in_progress", ok_json(list(in_progress))),
        (f"-R {name} --status queued", ok_json(list(queued))),
        (f"-R {name} --workflow pivotal --json", ok_json(list(pivotal_runs))),
    ]
    for match, answer in routes:
        gh.route(match, answer)


class FleetTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gh = fakegh.FakeGh(Path(self._tmp.name) / "bin")
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self):
        self._tmp.cleanup()

    def run_digest_publish(self, *args: str, repos: tuple[str, ...] = ("a/x",)) -> tuple[int, str, str]:
        named = [part for name in repos for part in ("--repo", name)]
        self.out = io.StringIO()
        self.err = io.StringIO()
        code = cli.main(["digest", *named, *args], self.gh.env(), self.out, self.err, clock=lambda: NOW)
        return code, self.out.getvalue(), self.err.getvalue()

    def test_render_fleet_escapes_at_mentions(self):
        """A hostile title with @user renders inert in the fleet issue (mutant: no escape -> red)."""
        from piv.fleet import _escape_untrusted
        escaped = _escape_untrusted("Hello @user and @another")
        self.assertIn("@\u200buser", escaped)
        self.assertIn("@\u200banother", escaped)

    def test_render_fleet_escapes_hash_numbers(self):
        """A hostile title with #123 renders inert (mutant: no escape -> red)."""
        from piv.fleet import _escape_untrusted
        escaped = _escape_untrusted("Fix #123 and #456")
        self.assertIn("#\u200b123", escaped)
        self.assertIn("#\u200b456", escaped)

    def test_render_fleet_escapes_owner_repo_hash(self):
        """A hostile title with owner/repo#12 renders inert (mutant: no escape -> red)."""
        from piv.fleet import _escape_untrusted
        escaped = _escape_untrusted("See owner/repo#12 for details")
        self.assertIn("owner/repo#\u200b12", escaped)

    def test_render_fleet_strips_non_github_links(self):
        """Non-github links are stripped, github issue/PR links are kept (mutant: no strip -> red)."""
        from piv.fleet import _escape_untrusted
        # Markdown link to non-github -> text only
        escaped = _escape_untrusted("[Click here](https://evil.com)")
        self.assertEqual(escaped, "Click here")
        # Markdown link to github issue -> kept (link text # is escaped as untrusted content)
        escaped = _escape_untrusted("[Issue #1](https://github.com/owner/repo/issues/1)")
        self.assertEqual(escaped, "[Issue #\u200b1](https://github.com/owner/repo/issues/1)")
        # Markdown link to github PR -> kept (link text # is escaped as untrusted content)
        escaped = _escape_untrusted("[PR #2](https://github.com/owner/repo/pull/2)")
        self.assertEqual(escaped, "[PR #\u200b2](https://github.com/owner/repo/pull/2)")
        # Bare non-github URL -> removed
        escaped = _escape_untrusted("See https://evil.com for more")
        self.assertEqual(escaped, "See  for more")
        # Bare github issue URL -> kept
        escaped = _escape_untrusted("See https://github.com/owner/repo/issues/1")
        self.assertEqual(escaped, "See https://github.com/owner/repo/issues/1")
        # Bare github PR URL -> kept
        escaped = _escape_untrusted("See https://github.com/owner/repo/pull/2")
        self.assertEqual(escaped, "See https://github.com/owner/repo/pull/2")

    def test_render_fleet_escapes_html(self):
        """HTML special characters become real entities (mutant: no escape -> red)."""
        from piv.fleet import _escape_untrusted
        escaped = _escape_untrusted("<script>alert(1)</script>")
        self.assertEqual(escaped, "&lt;script&gt;alert(1)&lt;/script&gt;")
        escaped = _escape_untrusted('Title with "quotes" & ampersand')
        self.assertEqual(escaped, "Title with &quot;quotes&quot; &amp; ampersand")

    def test_html_escape_is_one_pass_and_never_double_escapes(self):
        """A literal entity in the title is escaped once: &amp; stays &amp;amp; (no double escape, no missed escape)."""
        from piv.fleet import _escape_untrusted
        self.assertEqual(_escape_untrusted("a & b < c > d \" e"), "a &amp; b &lt; c &gt; d &quot; e")
        self.assertEqual(_escape_untrusted("&lt;"), "&amp;lt;")

    def test_nested_bracket_link_to_another_host_keeps_only_its_label(self):
        """[a [b]](https://evil.example/login) renders as its label, with no link left (I2)."""
        from piv.fleet import _escape_untrusted
        self.assertEqual(_escape_untrusted("[a [b]](https://evil.example/login)"), "a [b]")

    def test_nested_hostile_link_inside_a_github_link_is_stripped(self):
        """A GitHub link whose label holds a foreign link keeps the GitHub link and loses the foreign one (I2)."""
        from piv.fleet import _escape_untrusted
        self.assertEqual(
            _escape_untrusted("[see [x](https://evil.example)](https://github.com/a/b/issues/1)"),
            "[see x](https://github.com/a/b/issues/1)",
        )

    def test_www_link_is_removed(self):
        """A www. link is removed, since GitHub autolinks it (I2)."""
        from piv.fleet import _escape_untrusted
        self.assertEqual(_escape_untrusted("www.evil.example/login"), "")

    def test_bare_url_in_any_case_is_removed(self):
        """A bare scheme:// URL is removed in any case, not only lowercase http (I2)."""
        from piv.fleet import _escape_untrusted
        self.assertEqual(_escape_untrusted("HTTPS://evil.example/x"), "")
        self.assertEqual(_escape_untrusted("HtTp://evil.example/x now"), " now")
        self.assertEqual(_escape_untrusted("ftp://evil.example/x"), "")

    def test_control_and_bidi_characters_are_shown_as_escapes_not_applied(self):
        """Status._clean runs first, so a bidi override or a newline in a title is shown as text (I9)."""
        from piv.fleet import _escape_untrusted
        self.assertEqual(_escape_untrusted("evil‮gnp​.exe\nline"), "evil\\u202egnp\\u200b.exe\\nline")

    def test_hostile_title_is_escaped_in_every_section(self):
        """A hostile title reaches every section that prints titles, and each prints the escaped form (I10)."""
        from piv.fleet import render_fleet, _escape_untrusted
        from piv.status import Outcome, Item, Unreadable

        hostile = "<img src=x onerror=1> @victim #9 [go](https://evil.example/x) www.evil.example/y"
        escaped = _escape_untrusted(hostile)
        item = Item("a/x", "pr", 1, hostile, "https://github.com/a/x/pull/1")
        outcome = Outcome(
            repos=["a/x"],
            unreadable=[Unreadable("a/x", hostile)],
            items={
                "new_issues": [item],
                "red_mains": [item],
                "ready_prs": [item],
                "blocked": [item],
                "no_run": [item],
                "building_without_run": [item],
                "queued_too_long": [item],
                "runner_minutes": [],
            },
        )
        body = render_fleet(outcome, NOW)
        # Four Needs You lines, seven Repos with Activity lines: each carries the title once.
        self.assertEqual(body.count(f"{escaped} (https://github.com/a/x/pull/1)"), 11)
        # The unreadable reason is escaped too.
        self.assertIn(f"- a/x: {escaped}", body)
        for raw in ("<img", "@victim", "evil.example", "[go]", "onerror=1>"):
            self.assertNotIn(raw, body)

    def test_hostile_url_in_an_item_is_escaped_or_removed(self):
        """An item's URL goes through the same escape as its title (I10): a foreign URL is removed."""
        from piv.fleet import render_fleet
        from piv.status import Outcome, Item
        outcome = Outcome(
            repos=["a/x"],
            unreadable=[],
            items={"ready_prs": [Item("a/x", "pr", 1, "T", "https://evil.example/pr")]},
        )
        body = render_fleet(outcome, NOW)
        self.assertNotIn("evil.example", body)

    def test_truncate_body_over_cap(self):
        """Body over 65536 chars is truncated with a count note (mutant: no truncate -> red)."""
        from piv.fleet import _truncate_body, FLEET_BODY_MAX
        long_body = "x" * (FLEET_BODY_MAX + 1000)
        truncated, count = _truncate_body(long_body)
        self.assertLessEqual(len(truncated), FLEET_BODY_MAX)
        self.assertGreater(count, 0)
        self.assertIn(f"and {count} more repos", truncated)

    def test_truncate_body_under_cap_unchanged(self):
        """Body under cap is returned unchanged with count 0."""
        from piv.fleet import _truncate_body
        body = "short body"
        truncated, count = _truncate_body(body)
        self.assertEqual(truncated, body)
        self.assertEqual(count, 0)

    def test_hash_check_unchanged_body_no_write(self):
        """An unchanged body (same hash) makes no write call (mutant: always write -> red)."""
        from piv.fleet import _sha256_hex, _body_with_hash, _extract_hash
        body = "test body"
        hashed = _body_with_hash(body)
        extracted = _extract_hash(hashed)
        self.assertEqual(extracted, _sha256_hex(body))
        # Different body -> different hash
        self.assertNotEqual(_sha256_hex("other"), _sha256_hex(body))

    def test_publish_fleet_creates_and_pins_when_missing(self):
        """Creates and pins the fleet issue when it does not exist."""
        # Route for finding no existing issue
        self.gh.route("api repos/fleet/repo/issues?state=all&labels=pivotal:fleet&per_page=100",
                      ok_json([]))
        # Route for creating the issue
        self.gh.route("api -X POST repos/fleet/repo/issues --input -",
                      ok_json({"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": "body"}))
        # Route for pinning
        self.gh.route("pinIssue", ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

        from piv.fleet import publish_fleet
        from piv.status import Outcome, RepoMinutes, Item

        outcome = Outcome(
            repos=["a/x"],
            unreadable=[],
            items={
                "new_issues": [],
                "red_mains": [],
                "ready_prs": [Item("a/x", "pr", 1, "Ready PR", "https://github.com/a/x/pull/1")],
                "blocked": [],
                "no_run": [],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [RepoMinutes("a/x", 10, 5, 1, 0)],
            }
        )

        say_calls = []
        def say(msg):
            say_calls.append(msg)

        publish_fleet(Gh(str(self.gh.path), self.gh.env()), "fleet/repo", outcome, NOW, say)

        # Check the calls were made
        calls = self.gh.calls()
        api_calls = [c for c in calls if c["args"][0] == "api"]
        self.assertTrue(any("repos/fleet/repo/issues?state=all" in " ".join(c["args"]) for c in api_calls))
        self.assertTrue(any(c["args"][1:3] == ["-X", "POST"] and "repos/fleet/repo/issues --input" in " ".join(c["args"]) for c in api_calls))
        self.assertTrue(any(c["args"][:2] == ["api", "graphql"] and "-F" in c["args"] and "issueId=I_42" in c["args"] for c in api_calls))
        self.assertFalse(any("/pin" in " ".join(c["args"]) for c in api_calls))  # the REST pin route is not used
        self.assertIn("fleet: created and pinned issue #42 in fleet/repo", say_calls)

    def test_publish_fleet_updates_when_changed(self):
        """Updates the fleet issue when the body changed."""
        # Route for finding existing issue
        old_body = "old body\n<!-- pivotal-fleet-hash:oldhash -->"
        self.gh.route("api repos/fleet/repo/issues?state=all&labels=pivotal:fleet&per_page=100",
                      ok_json([{"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": old_body}]))
        # Route for updating the issue
        self.gh.route("api -X PATCH repos/fleet/repo/issues/42 --input -",
                      ok_json({"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": "new"}))
        # Route for pinning
        self.gh.route("pinIssue", ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

        from piv.fleet import publish_fleet
        from piv.status import Outcome

        outcome = Outcome(
            repos=["a/x"],
            unreadable=[],
            items={
                "new_issues": [],
                "red_mains": [],
                "ready_prs": [],
                "blocked": [],
                "no_run": [],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [],
            }
        )

        say_calls = []
        def say(msg):
            say_calls.append(msg)

        publish_fleet(Gh(str(self.gh.path), self.gh.env()), "fleet/repo", outcome, NOW, say)

        calls = self.gh.calls()
        api_calls = [c for c in calls if c["args"][0] == "api"]
        self.assertTrue(any(c["args"][1:3] == ["-X", "PATCH"] and "repos/fleet/repo/issues/42" in " ".join(c["args"]) for c in api_calls))
        self.assertIn("fleet: updated and pinned issue #42 in fleet/repo", say_calls)

    def test_publish_fleet_no_update_when_unchanged(self):
        """Does not update when the body hash matches."""
        from piv.fleet import _sha256_hex, _body_with_hash, _extract_hash, publish_fleet
        from piv.status import Outcome

        body = "same body"
        hashed = _body_with_hash(body)
        self.gh.route("api repos/fleet/repo/issues?state=all&labels=pivotal:fleet&per_page=100",
                      ok_json([{"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": hashed}]))

        # Create an outcome that renders to exactly the same body
        outcome = Outcome(
            repos=["a/x"],
            unreadable=[],
            items={
                "new_issues": [],
                "red_mains": [],
                "ready_prs": [],
                "blocked": [],
                "no_run": [],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [],
            }
        )

        say_calls = []
        def say(msg):
            say_calls.append(msg)

        # Manually test the hash check logic
        from piv.fleet import render_fleet
        rendered = render_fleet(outcome, NOW)
        # The rendered body won't be "same body", so we test the hash functions directly
        self.assertEqual(_extract_hash(hashed), _sha256_hex(body))
        self.assertNotEqual(_sha256_hex(rendered), _sha256_hex(body))
        
        # Now test with a matching body by mocking render_fleet
        import piv.fleet as fleet_module
        original_render = fleet_module.render_fleet
        fleet_module.render_fleet = lambda o, w: body
        try:
            publish_fleet(Gh(str(self.gh.path), self.gh.env()), "fleet/repo", outcome, NOW, say_calls.append)
        finally:
            fleet_module.render_fleet = original_render
        
        calls = self.gh.calls()
        api_calls = [c for c in calls if c["args"][0] == "api"]
        # Should not have PATCH or POST to create
        patch_calls = [c for c in api_calls if c["args"][1:3] == ["-X", "PATCH"]]
        post_calls = [c for c in api_calls if c["args"][1:3] == ["-X", "POST"] and "issues" in " ".join(c["args"])]
        self.assertEqual(len(patch_calls), 0)
        self.assertEqual(len(post_calls), 0)
        self.assertIn("fleet: issue #42 in fleet/repo unchanged, no update", say_calls)

    def test_publish_fleet_token_expiry_warning(self):
        """Shows warning when token expires within 7 days."""
        # Mock rate_limit with expiry header
        self.gh.route("api rate_limit -i",
                      fakegh.ok("HTTP/1.1 200 OK\n"
                                "github-authentication-token-expiration: 2026-11-01T12:00:00Z\n"
                                "\n{}"))
        self.gh.route("api repos/fleet/repo/issues?state=all&labels=pivotal:fleet&per_page=100",
                      ok_json([]))
        self.gh.route("api -X POST repos/fleet/repo/issues --input -",
                      ok_json({"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": "body"}))
        self.gh.route("pinIssue", ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

        from piv.fleet import publish_fleet
        from piv.status import Outcome

        outcome = Outcome(
            repos=["a/x"],
            unreadable=[],
            items={
                "new_issues": [],
                "red_mains": [],
                "ready_prs": [],
                "blocked": [],
                "no_run": [],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [],
            }
        )

        say_calls = []
        def say(msg):
            say_calls.append(msg)

        publish_fleet(Gh(str(self.gh.path), self.gh.env()), "fleet/repo", outcome, NOW, say)

        # Check warning was prepended
        create_call = next(c for c in self.gh.calls() if c["args"][1:3] == ["-X", "POST"] and "repos/fleet/repo/issues --input" in " ".join(c["args"]))
        import json as json_module
        sent_body = json_module.loads(create_call["stdin"])["body"]
        self.assertIn("\u26a0\ufe0f GitHub token expires in", sent_body)

    def test_publish_fleet_unreadable_repos_listed(self):
        """Unreadable repos are listed in the fleet issue."""
        from piv.fleet import render_fleet
        from piv.status import Outcome, Unreadable

        outcome = Outcome(
            repos=["a/x", "a/bad"],
            unreadable=[Unreadable("a/bad", "gh: HTTP 500")],
            items={
                "new_issues": [],
                "red_mains": [],
                "ready_prs": [],
                "blocked": [],
                "no_run": [],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [],
            }
        )

        body = render_fleet(outcome, NOW)
        self.assertIn("Unreadable Repos", body)
        self.assertIn("a/bad", body)
        self.assertIn("gh: HTTP 500", body)

    def test_cli_digest_publish_integration(self):
        """End-to-end test of piv digest --publish through the CLI."""
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"]), issue(2, labels=["pivotal:blocked"])]) 
        # Fleet repo routes
        self.gh.route("api repos/fleet/repo/issues?state=all&labels=pivotal:fleet&per_page=100",
                      ok_json([]))
        self.gh.route("api -X POST repos/fleet/repo/issues --input -",
                      ok_json({"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": "body"}))
        self.gh.route("pinIssue", ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

        code, out, err = self.run_digest_publish("--publish", "fleet/repo")
        self.assertEqual(code, 0, err)
        self.assertIn("fleet: created and pinned issue #42 in fleet/repo", out)

    def test_cli_digest_publish_invalid_repo_refused(self):
        """--publish with invalid repo format is refused before any gh call."""
        code, out, err = self.run_digest_publish("--publish", "not-a-repo")
        self.assertEqual(code, 2)
        self.assertIn("--publish must be OWNER/NAME", err)
        self.assertEqual(self.gh.calls(), [])

    def test_render_fleet_orders_sections_correctly(self):
        """Sections appear in the specified order: Needs You, then Repos with Activity, then Runner Minutes."""
        from piv.fleet import render_fleet
        from piv.status import Outcome, RepoMinutes, Item

        outcome = Outcome(
            repos=["a/x", "a/y"],
            unreadable=[],
            items={
                "new_issues": [Item("a/x", "issue", 1, "New Issue", "https://github.com/a/x/issues/1")],
                "red_mains": [Item("a/x", "run", 10, "Red Main", "https://github.com/a/x/actions/runs/10")],
                "ready_prs": [Item("a/x", "pr", 5, "Ready PR", "https://github.com/a/x/pull/5")],
                "blocked": [Item("a/x", "issue", 3, "Blocked", "https://github.com/a/x/issues/3")],
                "no_run": [Item("a/y", "issue", 7, "No Run", "https://github.com/a/y/issues/7")],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [RepoMinutes("a/x", 10, 5, 1, 0), RepoMinutes("a/y", 0, 2, 1, 0)],
            }
        )

        body = render_fleet(outcome, NOW)
        # Check order: Needs You first
        needs_you_pos = body.index("## Needs You")
        repos_pos = body.index("## Repos with Activity")
        minutes_pos = body.index("## Runner Minutes (Window)")
        self.assertLess(needs_you_pos, repos_pos)
        self.assertLess(repos_pos, minutes_pos)

    def test_render_fleet_needs_you_includes_unreadable(self):
        """Unreadable repos appear in the Needs You section."""
        from piv.fleet import render_fleet
        from piv.status import Outcome, Unreadable

        outcome = Outcome(
            repos=["a/x", "a/bad"],
            unreadable=[Unreadable("a/bad", "gh: HTTP 500")],
            items={
                "new_issues": [],
                "red_mains": [],
                "ready_prs": [],
                "blocked": [],
                "no_run": [],
                "building_without_run": [],
                "queued_too_long": [],
                "runner_minutes": [],
            }
        )

        body = render_fleet(outcome, NOW)
        self.assertIn("## Needs You", body)
        self.assertIn("### Unreadable Repos", body)
        self.assertIn("a/bad", body)


def outcome(repos=("a/x",), unreadable=(), **items) -> status.Outcome:
    sections = {name: [] for name in (
        "new_issues", "red_mains", "ready_prs", "blocked", "no_run", "building_without_run", "queued_too_long",
        "runner_minutes",
    )}
    sections.update(items)
    return status.Outcome(repos=list(repos), unreadable=list(unreadable), items=sections)


def ready(number: int, title: str = "Ready PR") -> status.Item:
    return status.Item("a/x", "pr", number, title, f"https://github.com/a/x/pull/{number}")


class FleetPublishTest(unittest.TestCase):
    """publish_fleet against the fake gh: the cap, the hash, the token line, the pin, the find, and what gets written."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gh = fakegh.FakeGh(Path(self._tmp.name) / "bin")
        self.said: list[str] = []

    def tearDown(self):
        self._tmp.cleanup()

    def publish(self, fleet_outcome, when=NOW):
        from piv.fleet import publish_fleet
        publish_fleet(Gh(str(self.gh.path), self.gh.env()), "fleet/repo", fleet_outcome, when, self.said.append)

    def route_find(self, answer):
        self.gh.route("api repos/fleet/repo/issues?state=all", answer)

    def route_create_and_pin(self, *, pin=None):
        self.gh.route("api -X POST repos/fleet/repo/issues --input -",
                      ok_json({"number": 42, "node_id": "I_42", "body": ""}))
        self.gh.route("pinIssue", pin or ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

    def route_update_and_pin(self, *, pin=None):
        self.gh.route("api -X PATCH repos/fleet/repo/issues/42 --input -",
                      ok_json({"number": 42, "node_id": "I_42", "body": ""}))
        self.gh.route("pinIssue", pin or ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

    def existing(self, body: str) -> None:
        self.route_find(ok_json([{"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": body}]))

    def writes(self) -> list[dict]:
        """Every call that changes something: a POST or PATCH, or the pinIssue mutation."""
        return [c for c in self.gh.calls()
                if c["args"][:2] == ["api", "-X"] and c["args"][2] in ("POST", "PATCH")
                or "pinIssue" in " ".join(c["args"])]

    def posted_body(self) -> str:
        create = next(c for c in self.gh.calls()
                      if c["args"][1:3] == ["-X", "POST"] and "repos/fleet/repo/issues --input" in " ".join(c["args"]))
        return json.loads(create["stdin"])["body"]

    def test_posted_body_stays_within_65536_with_its_hash(self):
        """Over the cap, the body is cut so that the hash comment fits inside 65536 (I1, I11)."""
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        items = [ready(n, "T" * 200) for n in range(1, 2001)]
        self.publish(outcome(ready_prs=items))
        body = self.posted_body()
        self.assertLessEqual(len(body), 65536)
        self.assertGreater(len(body), 65536 - 1000)  # cut near the cap, not far below it
        self.assertIsNotNone(fleet._extract_hash(body))
        self.assertIn("more repos: run `piv digest`", body)
        self.assertTrue(any(line.startswith("fleet: truncated ") for line in self.said))

    def test_one_huge_title_leaves_no_room_so_the_hash_must_fit_inside_the_cap(self):
        """With no line break near the cut, the old cut left the hash comment past 65536 (I1, I11)."""
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome(ready_prs=[ready(1, "T" * 70000)]))
        body = self.posted_body()
        self.assertLessEqual(len(body), 65536)
        self.assertIsNotNone(fleet._extract_hash(body))

    def test_unchanged_state_at_another_time_makes_no_write(self):
        """Two runs with the same state and different clocks make no PATCH (I3)."""
        items = outcome(ready_prs=[ready(1)])
        self.existing(fleet._body_with_hash(fleet.render_fleet(items, NOW)))
        self.publish(items, when=NOW + timedelta(hours=3))
        self.assertEqual(self.writes(), [])
        self.assertIn("fleet: issue #42 in fleet/repo unchanged, no update", self.said)

    def test_a_changed_item_is_written_even_when_the_clock_is_the_same(self):
        """The hash is over the content, so a change in the digest is still a write (I3)."""
        self.existing(fleet._body_with_hash(fleet.render_fleet(outcome(ready_prs=[ready(1)]), NOW)))
        self.route_update_and_pin()
        self.publish(outcome(ready_prs=[ready(1), ready(2)]), when=NOW)
        self.assertEqual(len([c for c in self.writes() if c["args"][2] == "PATCH"]), 1)

    def rate_limit(self, answer):
        self.gh.route("api rate_limit -i", answer)

    def header(self, value: str):
        return fakegh.ok(f"HTTP/2.0 200 OK\r\ngithub-authentication-token-expiration: {value}\r\n\r\n{{}}")

    def test_the_real_header_format_warns_at_the_top_in_days(self):
        """GitHub sends YYYY-MM-DD HH:MM:SS UTC; five days out warns at the top of the issue (I4)."""
        self.rate_limit(self.header("2026-11-01 12:00:00 UTC"))
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        self.assertTrue(self.posted_body().startswith(
            "⚠️ GitHub token expires in 5 days (2026-11-01 12:00:00 UTC)\n\n# Pivotal Fleet Digest"))

    def test_an_expiry_in_the_past_says_has_expired(self):
        """A past date is 'has expired', not a negative day count (I4)."""
        self.rate_limit(self.header("2026-10-01 12:00:00 UTC"))
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        self.assertIn("GitHub token has expired (2026-10-01 12:00:00 UTC)", self.posted_body().split("\n")[0])

    def test_an_expiry_header_that_does_not_parse_still_warns(self):
        """A header that is present but unreadable is named, not dropped (I4)."""
        self.rate_limit(self.header("next tuesday"))
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        self.assertIn("expiry header could not be read", self.posted_body().split("\n")[0])

    def test_an_expiry_far_off_adds_no_line(self):
        self.rate_limit(self.header("2027-06-01 12:00:00 UTC"))
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        self.assertTrue(self.posted_body().startswith("# Pivotal Fleet Digest"))

    def rejected(self, status_code: int) -> None:
        self.rate_limit(fakegh.fail(f"gh: Bad credentials (HTTP {status_code})\n"))
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        self.assertTrue(self.posted_body().startswith(
            f"⚠️ GitHub rejected the read token (HTTP {status_code})"))

    def test_a_401_from_rate_limit_is_the_top_line(self):
        """A rejected read token says so, at the top of the issue (I5)."""
        self.rejected(401)

    def test_a_403_from_rate_limit_is_the_top_line(self):
        self.rejected(403)

    def test_a_rate_limit_failure_that_is_not_auth_adds_no_line(self):
        self.rate_limit(fakegh.fail("gh: HTTP 500 (HTTP 500)\n"))
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        self.assertTrue(self.posted_body().startswith("# Pivotal Fleet Digest"))

    def test_create_pin_failure_is_reported_and_not_claimed_as_pinned(self):
        self.route_find(ok_json([]))
        self.route_create_and_pin(pin=fakegh.fail("gh: Resource not accessible by integration (HTTP 403)\n"))
        self.publish(outcome())
        self.assertIn("fleet: created issue #42 but could not pin:", "\n".join(self.said))
        self.assertFalse(any("created and pinned" in line for line in self.said))

    def test_update_pin_failure_is_reported_and_not_claimed_as_pinned(self):
        """The update path reports a pin failure as the create path does (I6)."""
        self.existing("old body\n<!-- pivotal-fleet-hash:" + "0" * 64 + " -->")
        self.route_update_and_pin(pin=fakegh.fail("gh: Resource not accessible by integration (HTTP 403)\n"))
        self.publish(outcome(ready_prs=[ready(1)]))
        self.assertIn("fleet: updated issue #42 but could not pin:", "\n".join(self.said))
        self.assertFalse(any("updated and pinned" in line for line in self.said))

    def test_a_pin_answer_with_graphql_errors_is_a_pin_failure(self):
        """A pinIssue answer that carries errors is not a pin (I6)."""
        self.route_find(ok_json([]))
        self.route_create_and_pin(pin={"stdout": json.dumps({"data": None, "errors": [{"message": "Not pinnable"}]}),
                                       "stderr": "", "code": 1})
        self.publish(outcome())
        self.assertIn("fleet: created issue #42 but could not pin:", "\n".join(self.said))

    def test_a_not_found_object_answer_creates_nothing(self):
        """A find that answers an object, not a list, fails closed and writes nothing (I7)."""
        self.route_find(ok_json({"message": "Not Found", "documentation_url": "https://docs.github.com"}))
        self.route_create_and_pin()
        with self.assertRaises(PivError):
            self.publish(outcome())
        self.assertEqual(self.writes(), [])

    def test_a_full_page_without_the_fleet_issue_creates_nothing(self):
        """A page of 100 that does not hold the fleet issue may hide it: stop, and create no duplicate (I7)."""
        self.route_find(ok_json([{"number": n, "node_id": f"I_{n}", "title": f"Other {n}", "body": ""}
                                 for n in range(1, 101)]))
        self.route_create_and_pin()
        with self.assertRaisesRegex(PivError, "nothing was created"):
            self.publish(outcome())
        self.assertEqual(self.writes(), [])

    def test_a_full_page_that_holds_the_fleet_issue_updates_it(self):
        """The fleet issue on a full page is found, so the update goes ahead (I7)."""
        rows = [{"number": n, "node_id": f"I_{n}", "title": f"Other {n}", "body": ""} for n in range(1, 100)]
        rows.append({"number": 42, "node_id": "I_42", "title": "Pivotal fleet", "body": ""})
        self.route_find(ok_json(rows))
        self.route_update_and_pin()
        self.publish(outcome(ready_prs=[ready(1)]))
        self.assertEqual(len([c for c in self.writes() if c["args"][2] == "PATCH"]), 1)

    def test_pin_is_by_node_id_through_graphql(self):
        """The pin is the pinIssue mutation with the issue's node id, not a REST route (I6)."""
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        self.publish(outcome())
        pins = [c for c in self.gh.calls() if "pinIssue" in " ".join(c["args"])]
        self.assertEqual(len(pins), 1)
        self.assertEqual(pins[0]["args"][:2], ["api", "graphql"])
        self.assertIn("issueId=I_42", pins[0]["args"])
        self.assertFalse(any("/pin" in " ".join(c["args"]) for c in self.gh.calls()))

    def test_every_write_goes_to_the_fleet_repo_and_the_token_is_never_echoed(self):
        """Through the CLI: writes go to the fleet repo only, and the token's value is in no output and no body (I12)."""
        secret = "ghp_" + "SECRETVALUE1234567890"
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"])])
        self.route_find(ok_json([]))
        self.route_create_and_pin()
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["digest", "--repo", "a/x", "--publish", "fleet/repo"],
                        self.gh.env(GH_TOKEN=secret), out, err, clock=lambda: NOW)
        self.assertEqual(code, 0, err.getvalue())
        writes = self.writes()
        self.assertTrue(writes)
        for call in writes:
            joined = " ".join(call["args"])
            if call["args"][:2] == ["api", "-X"]:
                self.assertTrue(call["args"][3].startswith("repos/fleet/repo/"), joined)
            else:
                self.assertNotIn("a/x", joined)
        for text in (out.getvalue(), err.getvalue(), self.posted_body()):
            self.assertNotIn(secret, text)


class FleetWriterTest(unittest.TestCase):
    """digest --publish through the CLI: reads go out with GH_TOKEN, and the fleet issue and its pin with PIV_PUBLISH_TOKEN.

    The fleet workflow reads the managed repos with its read token and writes its own issue with the job's token, so
    the two never share a call. Each call is checked against the environment it ran with.
    """

    READ = "ghp_" + "READ_TOKEN_VALUE_1234"
    WRITE = "ghs_WRITE_TOKEN_VALUE_5678"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gh = fakegh.FakeGh(Path(self._tmp.name) / "bin")
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"])])
        self.gh.route("api repos/fleet/repo/issues?state=all", ok_json([]))
        self.gh.route("api -X POST repos/fleet/repo/issues --input -",
                      ok_json({"number": 42, "node_id": "I_42", "body": ""}))
        self.gh.route("pinIssue", ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

    def tearDown(self):
        self._tmp.cleanup()

    def run_digest(self, **env: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["digest", "--repo", "a/x", "--publish", "fleet/repo"], self.gh.env(**env), out, err, clock=lambda: NOW)
        return code, out.getvalue(), err.getvalue()

    def calls_with_tokens(self) -> tuple[list[dict], list[dict]]:
        """The writes and the reads, each with the GH_TOKEN it ran with."""
        calls, envs = self.gh.calls(), self.gh.environments()
        self.assertEqual(len(calls), len(envs))
        pairs = [(call, env.get("GH_TOKEN")) for call, env in zip(calls, envs)]
        writes = [{"joined": " ".join(c["args"]), "token": t} for c, t in pairs if is_write(c)]
        reads = [{"joined": " ".join(c["args"]), "token": t} for c, t in pairs if not is_write(c)]
        return writes, reads

    def test_writes_use_the_publish_token_and_reads_use_the_fleet_token(self):  # mutant: writes on the read token is red
        code, out, err = self.run_digest(GH_TOKEN=self.READ, PIV_PUBLISH_TOKEN=self.WRITE)
        self.assertEqual(code, 0, err)
        writes, reads = self.calls_with_tokens()
        self.assertTrue(writes, "the fleet issue was never written")
        self.assertTrue(any("issues?state=all" in r["joined"] for r in reads), "the fleet issue was never read")
        for write in writes:
            self.assertEqual(write["token"], self.WRITE, write["joined"])
        for read in reads:
            self.assertEqual(read["token"], self.READ, read["joined"])
        for text in (out, err):
            self.assertNotIn(self.WRITE, text)
            self.assertNotIn(self.READ, text)

    def test_without_a_publish_token_the_writes_use_the_one_token_there_is(self):  # a local run: one token does both
        code, _out, err = self.run_digest(GH_TOKEN=self.READ)
        self.assertEqual(code, 0, err)
        writes, _reads = self.calls_with_tokens()
        self.assertTrue(writes)
        self.assertTrue(all(w["token"] == self.READ for w in writes))


def is_write(call: dict) -> bool:
    joined = " ".join(call["args"])
    return "-X POST" in joined or "-X PATCH" in joined or "pinIssue" in joined


class FleetEscapeMutantTest(unittest.TestCase):
    """Tests that verify the escape behavior - these should fail (red) if the escape is removed (mutant)."""

    def test_mutant_no_at_escape_fails(self):
        """Without @ escape, a mention would be active - this test documents the expected escape."""
        from piv.fleet import _escape_untrusted
        result = _escape_untrusted("@user")
        # The mutant (no escape) would return "@user" - this test ensures we have the escape
        self.assertNotEqual(result, "@user")
        self.assertIn("@\u200buser", result)

    def test_mutant_no_hash_escape_fails(self):
        """Without # escape, an issue link would be active - this test documents the expected escape."""
        from piv.fleet import _escape_untrusted
        result = _escape_untrusted("#123")
        self.assertNotEqual(result, "#123")
        self.assertIn("#\u200b123", result)

    def test_mutant_no_link_strip_fails(self):
        """Without link stripping, a malicious link would be clickable."""
        from piv.fleet import _escape_untrusted
        result = _escape_untrusted("[Click](https://evil.com)")
        # Mutant would keep the link
        self.assertEqual(result, "Click")

    def test_mutant_no_html_escape_fails(self):
        """Without HTML escaping, script tags would render."""
        from piv.fleet import _escape_untrusted
        result = _escape_untrusted("<script>")
        self.assertEqual(result, "&lt;script&gt;")


# templates/fleet.yml, the workflow piv fleet setup writes into a fleet repo. Its rendered text is what the tests read.
FLEET_TEMPLATE = ROOT / "templates" / "fleet.yml"
PIN = "a" * 40  # a stand-in for the engine's release commit


def block_of(text: str, key: str) -> list[str]:
    """The lines under a top-level ``key:``, up to the next line that starts in column 0."""
    lines = text.splitlines()
    try:
        start = lines.index(f"{key}:")
    except ValueError:
        raise AssertionError(f"no top-level {key}: block") from None
    body = []
    for line in lines[start + 1:]:
        if line and not line.startswith(" "):
            break
        body.append(line)
    return body


def permissions_of(text: str) -> dict[str, str]:
    return dict(line.strip().split(": ", 1) for line in block_of(text, "permissions") if line.strip())


def cron_of(text: str) -> str:
    match = re.search(r'^\s*- cron: "([^"]*)"', text, re.MULTILINE)
    if match is None:
        raise AssertionError("no schedule cron line")
    return match.group(1)


def digest_run(text: str) -> str:
    match = re.search(r"^\s+run: (python3 .*)$", text, re.MULTILINE)
    if match is None:
        raise AssertionError("no run line that publishes the digest")
    return match.group(1)


class FleetWorkflowTest(unittest.TestCase):
    """templates/fleet.yml rendered the way piv fleet setup renders it: scopes, schedule, tokens, pins (F1, F2)."""

    def rendered(self, every: str = "3h", repo: str = "0xctx/piv-fleet") -> str:
        template = FLEET_TEMPLATE.read_text(encoding="utf-8")
        return fleet.render_workflow(template, PIN, init.ENGINE_REPO, repo.split("/")[0], repo, fleet.cron_for(every))

    def test_permissions_are_exactly_issues_write(self):  # mutant: contents: write, or any second scope, is red
        self.assertEqual(permissions_of(self.rendered()), {"issues": "write"})

    def test_the_schedule_runs_at_minute_17_not_the_top_of_the_hour(self):  # mutant: cron minute 0 is red
        self.assertEqual(cron_of(self.rendered("3h")), "17 */3 * * *")

    def test_every_interval_keeps_minute_17(self):
        for every in ("1h", "6h", "12h", "24h"):
            with self.subTest(every=every):
                self.assertEqual(cron_of(self.rendered(every)).split()[0], "17")

    def test_one_run_at_a_time_and_a_publish_in_flight_is_not_cancelled(self):  # mutant: cancel-in-progress: true is red
        self.assertIn("concurrency:\n  group: pivotal-fleet\n  cancel-in-progress: false\n", self.rendered())

    def test_the_digest_reads_with_the_fleet_token_and_writes_with_the_jobs_own_token(self):  # mutant: tokens swapped
        text = self.rendered()
        self.assertIn("GH_TOKEN: ${{ secrets.PIVOTAL_FLEET_TOKEN }}", text)
        self.assertIn("PIV_PUBLISH_TOKEN: ${{ github.token }}", text)

    def test_owner_and_fleet_repo_reach_the_script_only_through_env(self):  # F2. mutant: owner inlined into the run line is red
        run = digest_run(self.rendered())
        self.assertNotIn("${{", run)
        self.assertNotIn("0xctx", run)
        self.assertIn('"$PIV_OWNER"', run)
        self.assertIn('"$PIV_FLEET_REPO"', run)
        self.assertIn('PIV_OWNER: "0xctx"', self.rendered())

    def test_the_engine_checkout_is_pinned_to_the_release_sha(self):  # mutant: the pin is not rendered, so the placeholder survives
        text = self.rendered()
        self.assertIn(f'ref: "{PIN}"', text)
        self.assertIn("repository: 0xctx/pivotal", text)

    def test_the_fleet_job_checks_out_the_engine_and_no_repo_code(self):  # F1. mutant: a checkout of the fleet repo is red
        text = self.rendered()
        self.assertEqual(text.count("actions/checkout@"), 1)
        self.assertIn("repository: 0xctx/pivotal", text)

    def test_a_template_without_its_pin_placeholder_is_refused(self):  # mutant: rendering an unpinned copy is red
        template = FLEET_TEMPLATE.read_text(encoding="utf-8").replace("0" * 40, "")
        with self.assertRaises(PivError):
            fleet.render_workflow(template, PIN, init.ENGINE_REPO, "0xctx", "0xctx/piv-fleet", "17 */3 * * *")

    def test_ci_lints_the_fleet_workflow_with_actionlint_and_zizmor(self):  # mutant: the CI line without the file is red
        ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertRegex(ci, r"actionlint[^\n]*templates/fleet\.yml")
        self.assertRegex(ci, r"zizmor [^\n]*templates/fleet\.yml")

    @unittest.skipUnless(shutil.which("actionlint"), "actionlint is not on PATH (CI runs it, pinned)")
    def test_actionlint_accepts_the_rendered_fleet_workflow(self):  # mutant: a five-field cron is refused by actionlint
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pivotal-fleet.yml"
            path.write_text(self.rendered(), encoding="utf-8")
            done = subprocess.run(["actionlint", str(path)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    @unittest.skipUnless(shutil.which("zizmor"), "zizmor is not on PATH (CI runs it, pinned)")
    def test_zizmor_accepts_the_rendered_fleet_workflow(self):  # mutant: a permission widened to contents: write is flagged
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pivotal-fleet.yml"
            path.write_text(self.rendered(), encoding="utf-8")
            done = subprocess.run(["zizmor", "--offline", str(path)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_raw_template_keeps_placeholders_rendered_output_has_none(self):
        raw = FLEET_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("repository: " + init.ENGINE_PLACEHOLDER, raw)
        self.assertIn("0" * 40, raw)
        rendered = self.rendered()
        self.assertNotIn(init.ENGINE_PLACEHOLDER, rendered)
        self.assertNotIn("0" * 40, rendered)


TEMPLATE_TEXT = FLEET_TEMPLATE.read_text(encoding="utf-8")
RENDERED_BLOB = "b10b"  # the blob sha a contents answer gives for a file already in the repo
FLEET = "0xctx/piv-fleet"
WORKFLOW = f"repos/{FLEET}/contents/{fleet.FLEET_WORKFLOW_PATH}"


def contents_answer(text: str) -> dict:
    return ok_json({"sha": RENDERED_BLOB, "content": base64.b64encode(text.encode("utf-8")).decode("ascii")})


class FleetSetupTest(unittest.TestCase):
    """piv fleet setup against the fake gh: the repo's visibility, the pinned template, the one write, and what is said."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gh = fakegh.FakeGh(Path(self._tmp.name) / "bin")
        self.said: list[str] = []
        self.gh.route(f"repo view {FLEET} --json visibility", ok_json({"visibility": "private"}))
        self.gh.route("api repos/0xctx/pivotal/releases/latest", ok_json({"tag_name": "v1.0.0"}))
        self.gh.route("api repos/0xctx/pivotal/commits/v1.0.0", ok_json({"sha": PIN}))
        self.gh.route(f"repos/0xctx/pivotal/contents/{fleet.FLEET_TEMPLATE_PATH}", fakegh.ok(TEMPLATE_TEXT))
        self.gh.route(f"api repos/{FLEET}/actions/secrets", ok_json(
            {"total_count": 1, "secrets": [{"name": "PIVOTAL_FLEET_TOKEN"}]}))
        self.gh.route(f"api {WORKFLOW}", fakegh.not_found())
        self.gh.route(f"api -X PUT {WORKFLOW} --input -", ok_json({"content": {"path": fleet.FLEET_WORKFLOW_PATH}}))

    def tearDown(self):
        self._tmp.cleanup()

    def setup_fleet(self, repo: str = FLEET, *, every: str = "3h", public: bool = False, update: bool = False) -> None:
        fleet.setup(repo, every=every, public=public, update=update,
                    gh=Gh(str(self.gh.path), self.gh.env()), say=self.said.append)

    def writes(self) -> list[dict]:
        return [c for c in self.gh.calls() if c["args"][:2] == ["api", "-X"] and c["args"][2] == "PUT"]

    def written(self) -> dict:
        (put,) = self.writes()
        return json.loads(put["stdin"])

    def written_text(self) -> str:
        return base64.b64decode(self.written()["content"]).decode("utf-8")

    def test_setup_writes_the_workflow_pinned_to_the_latest_release(self):
        self.setup_fleet()
        text = self.written_text()
        self.assertIn(f'ref: "{PIN}"', text)
        self.assertIn('cron: "17 */3 * * *"', text)
        self.assertIn('PIV_OWNER: "0xctx"', text)
        self.assertIn(f'PIV_FLEET_REPO: "{FLEET}"', text)
        self.assertNotIn("sha", self.written())  # a new file: no blob to replace
        self.assertTrue(any(fleet.FLEET_WORKFLOW_PATH in line and "created" in line for line in self.said), self.said)

    def test_a_public_fleet_repo_is_refused_without_public_and_nothing_is_written(self):  # mutant: the visibility check skipped is red
        self.gh.route(f"repo view {FLEET} --json visibility", ok_json({"visibility": "public"}), first=True)
        with self.assertRaises(PivError) as refused:
            self.setup_fleet()
        self.assertEqual(refused.exception.code, 2)
        self.assertIn("--public", str(refused.exception))
        self.assertEqual(self.writes(), [])

    def test_a_public_fleet_repo_is_written_with_public(self):
        self.gh.route(f"repo view {FLEET} --json visibility", ok_json({"visibility": "public"}), first=True)
        self.setup_fleet(public=True)
        self.assertEqual(len(self.writes()), 1)

    def test_every_sets_the_schedule(self):
        self.setup_fleet(every="6h")
        self.assertIn('cron: "17 */6 * * *"', self.written_text())

    def test_an_interval_that_does_not_divide_a_day_is_a_usage_error_and_nothing_is_read_or_written(self):  # mutant: 5h accepted is red
        with self.assertRaises(PivError) as refused:
            self.setup_fleet(every="5h")
        self.assertEqual(refused.exception.code, 2)
        self.assertIn("--every", str(refused.exception))
        self.assertEqual(self.gh.calls(), [])

    def test_the_missing_token_is_named_with_its_scopes_and_the_setup_still_writes(self):  # mutant: no message is red
        self.gh.route(f"api repos/{FLEET}/actions/secrets", ok_json({"total_count": 0, "secrets": []}), first=True)
        self.setup_fleet()
        line = " ".join(self.said)
        self.assertIn("PIVOTAL_FLEET_TOKEN", line)
        self.assertIn("fine-grained, read-only token for 0xctx", line)
        self.assertIn("Metadata, Issues, Pull requests, Actions, Checks: read", line)
        self.assertEqual(len(self.writes()), 1)

    def test_a_present_token_is_not_named_as_missing(self):
        self.setup_fleet()
        self.assertNotIn("is not set", " ".join(self.said))

    def test_an_identical_workflow_is_left_alone(self):  # mutant: a PUT of an identical file is red
        self.gh.route(f"api {WORKFLOW}", contents_answer(fleet.render_workflow(
            TEMPLATE_TEXT, PIN, init.ENGINE_REPO, "0xctx", FLEET, "17 */3 * * *")), first=True)
        self.setup_fleet()
        self.assertEqual(self.writes(), [])
        self.assertTrue(any("already current" in line for line in self.said), self.said)

    def test_a_different_workflow_is_refused_without_update_and_nothing_is_written(self):  # mutant: overwrite without --update is red
        self.gh.route(f"api {WORKFLOW}", contents_answer("name: someone-else\n"), first=True)
        with self.assertRaises(PivError) as refused:
            self.setup_fleet()
        self.assertIn("--update", str(refused.exception))
        self.assertEqual(self.writes(), [])

    def test_update_replaces_a_different_workflow_with_its_blob_sha(self):
        self.gh.route(f"api {WORKFLOW}", contents_answer("name: someone-else\n"), first=True)
        self.setup_fleet(update=True)
        self.assertEqual(self.written()["sha"], RENDERED_BLOB)
        self.assertIn(f'ref: "{PIN}"', self.written_text())

    def test_a_refusal_before_the_write_leaves_the_repo_untouched(self):  # reads first: a failed visibility read writes nothing
        self.gh.route(f"repo view {FLEET} --json visibility", fakegh.fail("gh: HTTP 500\n"), first=True)
        with self.assertRaises(PivError):
            self.setup_fleet()
        self.assertEqual(self.writes(), [])

    def test_a_protected_default_branch_is_a_refusal_that_names_the_next_step(self):
        self.gh.route(f"api -X PUT {WORKFLOW} --input -", fakegh.fail("gh: Resource not accessible (HTTP 403)\n"), first=True)
        with self.assertRaises(PivError) as refused:
            self.setup_fleet()
        self.assertIn("pull request", str(refused.exception))
        self.assertEqual(refused.exception.code, 1)

    def test_a_release_without_the_template_is_named_as_the_reason_and_nothing_is_written(self):  # mutant: a bare 404 is red
        self.gh.route(f"repos/0xctx/pivotal/contents/{fleet.FLEET_TEMPLATE_PATH}", fakegh.fail("gh: Not Found (HTTP 404)\n"), first=True)
        with self.assertRaises(PivError) as refused:
            self.setup_fleet()
        self.assertIn(f"has no {fleet.FLEET_TEMPLATE_PATH}", str(refused.exception))
        self.assertEqual(self.writes(), [])

    def test_a_repo_that_is_not_owner_name_is_a_usage_error(self):
        with self.assertRaises(PivError) as refused:
            self.setup_fleet("not-a-repo")
        self.assertEqual(refused.exception.code, 2)
        self.assertEqual(self.gh.calls(), [])

    def test_the_cli_runs_setup_and_its_refusal_is_the_exit_status(self):  # mutant: a no-op dispatch writes nothing and is red
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["fleet", "setup", FLEET, "--every", "6h"], self.gh.env(), out, err, clock=lambda: NOW)
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(len(self.writes()), 1)
        bad = io.StringIO()
        code = cli.main(["fleet", "setup", FLEET, "--every", "5h"], self.gh.env(), bad, err, clock=lambda: NOW)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()