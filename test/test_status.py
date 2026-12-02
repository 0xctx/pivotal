"""piv now and piv digest (F7): read through a fake gh, and never a write.

Every test runs the real code against the fake (test/fakegh.py), which refuses any flag the real gh lacks. The
clock is fixed at NOW, so the 15-minute watchdog and "today" are decided by the test, not by the wall clock.
"""

import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

import fakegh

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gh-piv"))

from piv import cli, status  # noqa: E402
from piv.gh import Gh, GhFailed, PivError  # noqa: E402

NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
TODAY = "2026-10-27"
LAUNCHER = ROOT / "gh-piv" / "gh-piv"

# The field names and types of each JSON document, frozen per schema number (piv/status.py has the table for humans).
# A field added, renamed, removed or retyped changes the document, so it comes with SCHEMA + 1 and a new entry here.
# An entry, once written, is never edited: the list a schema shipped with is the contract its callers rely on.
FROZEN = {
    1: {
        "digest": {
            "schema": int, "repos_checked": int, "repos_unreadable": int, "unreadable": list, "note": str,
            "new_issues": list, "red_mains": list, "ready_prs": list, "blocked": list, "watchdog": dict,
        },
        "watchdog": {"no_run": list, "building_without_run": list, "queued_too_long": list},
        "item": {"repo": str, "kind": str, "number": int, "title": str, "url": str, "detail": str},
        "unreadable": {"repo": str, "reason": str},
        "failure": {"schema": int, "repos_checked": int, "repos_unreadable": int, "unreadable": list, "error": str},
        "now": {
            "schema": int, "repos_checked": int, "repos_unreadable": int, "unreadable": list,
            "agents_working": int, "ready": int, "landed_today": int, "note": str,
        },
    },
    2: {  # schema 2 adds the digest's runner_minutes (minutes_row and minutes_total are its parts); the rest is schema 1's
        "digest": {
            "schema": int, "repos_checked": int, "repos_unreadable": int, "unreadable": list, "note": str,
            "new_issues": list, "red_mains": list, "ready_prs": list, "blocked": list, "watchdog": dict,
            "runner_minutes": dict,
        },
        "watchdog": {"no_run": list, "building_without_run": list, "queued_too_long": list},
        "item": {"repo": str, "kind": str, "number": int, "title": str, "url": str, "detail": str},
        "unreadable": {"repo": str, "reason": str},
        "failure": {"schema": int, "repos_checked": int, "repos_unreadable": int, "unreadable": list, "error": str},
        "now": {
            "schema": int, "repos_checked": int, "repos_unreadable": int, "unreadable": list,
            "agents_working": int, "ready": int, "landed_today": int, "note": str,
        },
        "runner_minutes": {"note": str, "repos": list, "total": dict},
        "minutes_row": {"repo": str, "minutes": int, "hosted": int, "self_hosted": int, "runs": int, "unfinished": int},
        "minutes_total": {"minutes": int, "hosted": int, "self_hosted": int, "runs": int, "unfinished": int},
    },
}


def stamp(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def ago(minutes: int) -> str:
    return stamp(NOW - timedelta(minutes=minutes))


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
    """Answer every read a good repo makes. The issue and PR lists are the repo's GraphQL answer (the fake reads
    them by their states and labels); the run lists are REST routes. The matches end in a flag, so one repo's routes
    never match another's."""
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


def route_unreadable(gh: fakegh.FakeGh, name: str) -> None:
    """The repo's GraphQL alias answers with an error, and its run reads are not found."""
    gh.unreadable(name)
    gh.route(f"-R {name} ", fakegh.not_found())


class StatusTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.gh = fakegh.FakeGh(Path(self._tmp.name) / "bin")

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), self.gh.env(), out, err, clock=lambda: NOW)
        return code, out.getvalue(), err.getvalue()

    def now(self, *repos: str) -> tuple[int, str, str]:
        args = [part for name in repos for part in ("--repo", name)]
        return self.run_cli("now", *args)

    def now_json(self, *repos: str) -> tuple[int, str, str]:
        args = [part for name in repos for part in ("--repo", name)]
        return self.run_cli("now", *args, "--json")

    def digest(self, *args: str, repos: tuple[str, ...] = ("a/x",)) -> tuple[int, str, str]:
        named = [part for name in repos for part in ("--repo", name)]
        return self.run_cli("digest", *named, *args)

    def assert_read_only(self):
        """Every call the commands made is a read: a GraphQL query, a run list, or a search of repos."""
        for call in self.gh.calls():
            args = call["args"]
            self.assertEqual(call["stdin"], "", f"{args} sent stdin")
            if args[0] == "api" and args[1:2] != ["graphql"]:
                # the one REST read the digest makes: a run's jobs, for the runner minutes section (run-cost-line)
                self.assertRegex(args[1], r"^repos/[^/]+/[^/]+/actions/runs/\d+/jobs\?per_page=100$", args)
                self.assertEqual(args[2:], [], args)
                continue
            if args[0] == "api":
                self.assertEqual(args[1], "graphql", args)
                self.assertNotIn("-X", args, args)
                self.assertNotIn("--input", args, args)
                self.assertNotIn("mutation", args[args.index("-f") + 1], args)
            else:
                self.assertIn(args[0], {"run", "search"}, args)
                self.assertIn(args[1], {"list", "repos"}, args)

    def graphql_calls(self) -> int:
        return sum(1 for call in self.gh.calls() if call["args"][:2] == ["api", "graphql"])

    def run_list_calls(self) -> int:
        return sum(1 for call in self.gh.calls() if call["args"][:2] == ["run", "list"])


class NowTest(StatusTest):
    def test_counts_agents_ready_and_landed_today_across_repos(self):
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress"), run(2, state="in_progress")],
                   ready=[issue(3)], landed=[issue(4, closed=ago(30))])
        route_repo(self.gh, "a/y", in_progress=[run(5, state="in_progress")], landed=[issue(6, closed=ago(60))])
        code, out, err = self.now("a/x", "a/y")
        self.assertEqual(code, 0, err)
        headline = "⚡ 3 agents working for you right now · 1 ready for you · 2 landed today (UTC)"
        self.assertEqual(out.splitlines(), [headline, "2 repos checked, 0 unreadable", status.SEARCH_NOTE])
        self.assert_read_only()

    def test_one_unreadable_repo_is_named_counted_and_exits_non_zero(self):
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress")], ready=[issue(2)])
        route_unreadable(self.gh, "a/broken")
        code, out, err = self.now("a/x", "a/broken")
        self.assertEqual(code, 1)
        self.assertIn("1 of 2 repos unreadable:", out)
        self.assertIn("a/broken:", out)
        self.assertIn("⚡ 1 agent working for you right now · 1 ready for you · 0 landed today (UTC)", out)
        self.assertEqual(err, "")

    def test_a_repo_that_fails_on_a_later_call_is_unreadable_as_a_whole(self):
        # a/y's GraphQL answer is an error, so a/y is unreadable: its run is read, then dropped with the rest of it
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress")])
        route_repo(self.gh, "a/y", in_progress=[run(2, state="in_progress")])
        self.gh.unreadable("a/y", "gh: HTTP 502 (HTTP 502)")
        code, out, _ = self.now("a/x", "a/y")
        self.assertEqual(code, 1)
        self.assertIn("1 of 2 repos unreadable:", out)
        # a/y's run was read, but a/y is unreadable, so it is not counted
        self.assertIn("⚡ 1 agent working for you right now", out)

    def test_a_malformed_answer_makes_the_repo_unreadable_not_quiet(self):
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress")])
        route_repo(self.gh, "a/bad")
        self.gh.route("-R a/bad --status in_progress", fakegh.ok("not json"), first=True)
        code, out, _ = self.now("a/x", "a/bad")
        self.assertEqual(code, 1)
        self.assertIn("1 of 2 repos unreadable:", out)
        self.assertIn("a/bad: gh answered with something other than JSON", out)

    def test_a_list_at_the_cap_is_refused_as_unreadable_not_counted_short(self):
        full = [run(n, state="in_progress") for n in range(1, status.LIMIT + 1)]
        route_repo(self.gh, "a/x", in_progress=full)
        code, out, _ = self.now("a/x")
        self.assertEqual(code, 1)
        self.assertIn("1 of 1 repos unreadable:", out)
        self.assertIn(f"a/x: run lists reached {status.LIMIT} items", out)

    def test_the_search_for_an_owner_is_read_and_merged_with_named_repos(self):
        self.gh.route("search repos --owner a --topic pivotal", ok_json([{"fullName": "a/x"}, {"fullName": "a/z"}]))
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress")])
        route_repo(self.gh, "a/y", in_progress=[run(2, state="in_progress")])
        route_repo(self.gh, "a/z", in_progress=[run(3, state="in_progress")])
        code, out, _ = self.run_cli("now", "--owner", "a", "--repo", "a/y", "--repo", "a/x")
        self.assertEqual(code, 0)
        self.assertIn("⚡ 3 agents working", out)
        read = {call["args"][3] for call in self.gh.calls() if call["args"][:2] == ["run", "list"]}
        self.assertEqual(read, {"a/x", "a/y", "a/z"}, "a repo named twice is read once")

    def test_no_repo_named_is_a_usage_error_with_no_gh_call(self):
        code, _, err = self.run_cli("now")
        self.assertEqual(code, 2)
        self.assertIn("name the repos to read", err)
        self.assertEqual(self.gh.calls(), [])

    def test_a_malformed_repo_is_refused_before_any_gh_call(self):
        code, _, err = self.now("not-a-repo")
        self.assertEqual(code, 2)
        self.assertIn("--repo must be OWNER/NAME", err)
        self.assertEqual(self.gh.calls(), [])

    def test_no_managed_repo_found_exits_1_and_says_why(self):
        self.gh.route("search repos --owner a --topic pivotal", ok_json([]))
        code, _, err = self.run_cli("now", "--owner", "a")
        self.assertEqual(code, 1)
        self.assertIn("no managed repos: a has none with the pivotal topic", err)

    def test_a_failed_repo_search_exits_1_and_reads_nothing(self):
        self.gh.route("search repos --owner a --topic pivotal", fakegh.fail("gh: rate limit (HTTP 403)\n"))
        code, out, err = self.run_cli("now", "--owner", "a")
        self.assertEqual(code, 1)
        self.assertIn("gh search repos", err)
        self.assertEqual(out, "")
        self.assertEqual(len(self.gh.calls()), 1)

    def test_landed_yesterday_is_not_landed_today(self):
        route_repo(self.gh, "a/x", landed=[issue(1, closed=ago(60 * 13)), issue(2, closed=ago(10))])
        code, out, _ = self.now("a/x")
        self.assertEqual(code, 0)
        self.assertIn("1 landed today", out)

    def test_agents_working_counts_in_progress_pivotal_runs_not_labels(self):
        # Fixture from R1:
        # a pivotal:building label with no run gives 0;
        # two in-progress pivotal runs give 2;
        # an in-progress run of an unrelated workflow (CI) gives 0.
        route_repo(self.gh, "a/orphaned", building=[issue(1, labels=["pivotal:building"])])
        route_repo(self.gh, "a/active", in_progress=[
            run(10, workflow="Pivotal", state="in_progress"),
            run(11, workflow="Pivotal", state="in_progress"),
        ])
        route_repo(self.gh, "a/unrelated", in_progress=[
            run(20, workflow="CI", state="in_progress"),
        ])
        code, out, _ = self.now("a/orphaned")
        self.assertEqual(code, 0)
        self.assertIn("⚡ 0 agents working", out)

        code, out, _ = self.now("a/active")
        self.assertEqual(code, 0)
        self.assertIn("⚡ 2 agents working", out)

        code, out, _ = self.now("a/unrelated")
        self.assertEqual(code, 0)
        self.assertIn("⚡ 0 agents working", out)

    def test_search_backed_reads_say_they_can_lag(self):
        # The issue and pull request lists are GraphQL reads, so a run for named repos makes no search, and the note
        # does not say they are searches. Only the repo list of --owner is a search, and the note says that one can lag.
        route_repo(self.gh, "a/x", landed=[issue(1, closed=ago(10))])
        code, out, _ = self.now("a/x")
        self.assertEqual(code, 0)
        self.assertIn("GraphQL", out)
        self.assertNotIn("read through GitHub search", out)
        self.assertEqual([call["args"] for call in self.gh.calls() if "search" in call["args"]], [])
        self.gh.route("search repos --owner a --topic pivotal", ok_json([]))
        code, out, _ = self.run_cli("now", "--owner", "a", "--repo", "a/x")
        self.assertEqual(code, 0)
        self.assertIn("a repo found by --owner comes from a search, which can lag", out)
        searches = [call["args"] for call in self.gh.calls() if call["args"][:2] == ["search", "repos"]]
        self.assertEqual(len(searches), 1)

    def test_the_ready_list_is_read_newest_first_when_gh_stores_it_out_of_order(self):
        # The text of now prints counts only, so the order is read where it is kept: the items of read_now.
        route_repo(self.gh, "a/x", ready=[issue(1, created=ago(300)), issue(2, created=ago(100)),
                                           issue(3, created=ago(200))])
        gh = Gh(str(self.gh.path), self.gh.env())
        graphs = status.fetch(gh, ["a/x"], status.NOW_LISTS, branch=False, prs=False)
        items = status.read_now(gh, "a/x", TODAY, graphs["a/x"])
        self.assertEqual([item.number for item in items["ready"]], [2, 3, 1])

    def test_repos_deduped_casefolded(self):
        route_repo(self.gh, "a/x", ready=[issue(1)])
        code, out, _ = self.now("a/x", "A/X")
        self.assertEqual(code, 0)
        calls = [c["args"] for c in self.gh.calls() if "-R" in c["args"]]
        repos_called = {args[args.index("-R") + 1].casefold() for args in calls}
        self.assertEqual(repos_called, {"a/x"})
        self.assertIn("1 repos checked, 0 unreadable", out)

    def test_now_says_utc_and_prints_unreadable_first(self):
        route_repo(self.gh, "a/x", in_progress=[run(1, workflow="Pivotal", state="in_progress")])
        route_unreadable(self.gh, "a/broken")
        code, out, _ = self.now("a/x", "a/broken")
        self.assertEqual(code, 1)
        lines = out.strip().splitlines()
        self.assertEqual(lines[0], "1 of 2 repos unreadable:")
        self.assertTrue(lines[1].startswith("  a/broken:"))
        self.assertIn("landed today (UTC)", lines[2])

    def test_now_json_carries_the_same_counts_as_the_text_headline(self):
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress"), run(2, state="in_progress")],
                   ready=[issue(3)], landed=[issue(4, closed=ago(30))])
        code, out, err = self.now_json("a/x")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["schema"], 2)
        self.assertEqual((doc["agents_working"], doc["ready"], doc["landed_today"]), (2, 1, 1))
        self.assertEqual((doc["repos_checked"], doc["repos_unreadable"], doc["unreadable"]), (1, 0, []))
        self.assertEqual(doc["note"], status.SEARCH_NOTE)
        headline = (f"⚡ {doc['agents_working']} agents working for you right now · {doc['ready']} ready for you · "
                    f"{doc['landed_today']} landed today (UTC)")
        self.assertIn(headline, self.now("a/x")[1].splitlines())

    def test_now_json_names_the_unreadable_repo_and_exits_1_never_quiet(self):
        route_repo(self.gh, "a/x", building=[issue(1)])
        route_unreadable(self.gh, "a/broken")
        code, out, _ = self.now_json("a/x", "a/broken")
        self.assertEqual(code, 1)
        doc = json.loads(out)
        self.assertEqual((doc["repos_checked"], doc["repos_unreadable"]), (2, 1))
        self.assertEqual([bad["repo"] for bad in doc["unreadable"]], ["a/broken"])
        self.assertTrue(doc["unreadable"][0]["reason"])
        self.assertEqual(doc["agents_working"], 0, "the readable repo's counts are kept, the broken repo adds none")

    def test_now_json_makes_only_reads(self):
        route_repo(self.gh, "a/x", in_progress=[run(1, state="in_progress")])
        code, _, err = self.now_json("a/x")
        self.assertEqual(code, 0, err)
        self.assert_read_only()

    def test_now_json_on_preflight_failure_prints_the_failure_document(self):
        self.gh.route("search repos --owner a --topic pivotal", fakegh.fail("gh: rate limit (HTTP 403)\n"))
        code, out, err = self.run_cli("now", "--owner", "a", "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual((data["schema"], data["repos_checked"], data["repos_unreadable"]), (2, 0, 0))
        self.assertIn("gh search repos", data["error"])
        self.assertIn("gh search repos", err)


class DigestTest(StatusTest):
    def test_a_pivotal_issue_with_no_run_after_15_minutes_is_flagged(self):
        route_repo(self.gh, "a/x", pivotal=[
            issue(1, labels=["pivotal"], updated=ago(16)),
            issue(2, labels=["pivotal"], updated=ago(5)),
            issue(3, labels=["pivotal", "pivotal:building"], updated=ago(60)),
        ])
        code, out, _ = self.digest()
        self.assertEqual(code, 0)
        self.assertIn("no run after 15 min (1)", out)
        self.assertIn("a/x #1 Issue 1", out)
        self.assertNotIn("a/x #2", out)
        self.assertNotIn("a/x #3", out)

    def test_a_trigger_label_alone_does_not_count_as_a_run(self):
        route_repo(self.gh, "a/x", pivotal=[issue(1, labels=["pivotal", "pivotal:build"], updated=ago(40))])
        code, out, _ = self.digest("--json")
        self.assertEqual(json.loads(out)["watchdog"]["no_run"][0]["number"], 1)

    def test_building_with_no_active_run_is_flagged(self):
        route_repo(self.gh, "a/x", building=[issue(4, labels=["pivotal:building"])])
        _, out, _ = self.digest("--json")
        flagged = json.loads(out)["watchdog"]["building_without_run"]
        self.assertEqual([item["number"] for item in flagged], [4])
        self.assertIn("no pivotal run in progress or queued", flagged[0]["detail"])

    def test_building_with_an_in_progress_run_is_not_flagged(self):
        route_repo(self.gh, "a/x", building=[issue(4, labels=["pivotal:building"])],
                   in_progress=[run(90, state="in_progress", title="pivotal-issue-4")])
        _, out, _ = self.digest("--json")
        self.assertEqual(json.loads(out)["watchdog"]["building_without_run"], [])

    def test_a_run_queued_over_15_minutes_is_flagged_and_a_new_one_is_not(self):
        queued = [run(70, state="queued", created=ago(20)), run(71, state="queued", created=ago(5))]
        route_repo(self.gh, "a/x", queued=queued)
        _, out, _ = self.digest("--json")
        stuck = json.loads(out)["watchdog"]["queued_too_long"]
        found = [(item["kind"], item["number"], item["detail"]) for item in stuck]
        self.assertEqual(found, [("run", 70, "queued 20 min")])

    def test_red_main_is_the_newest_completed_run_of_each_workflow(self):
        route_repo(self.gh, "a/x", main=[
            run(10, workflow="Pivotal", conclusion="failure"),       # newest Pivotal: red
            run(9, workflow="CI", conclusion="success"),             # newest CI: green
            run(8, workflow="CI", conclusion="failure"),             # older CI: ignored
            run(7, workflow="Lint", state="in_progress"),            # not completed: skipped
            run(6, workflow="Lint", conclusion="timed_out"),         # newest completed Lint: red
        ])
        _, out, _ = self.digest("--json")
        red = json.loads(out)["red_mains"]
        self.assertEqual(sorted(item["number"] for item in red), [6, 10])
        self.assertIn("Pivotal on main concluded failure", {item["detail"] for item in red})

    def test_a_cancelled_run_on_main_is_not_red(self):
        route_repo(self.gh, "a/x", main=[run(3, conclusion="cancelled")])
        _, out, _ = self.digest("--json")
        self.assertEqual(json.loads(out)["red_mains"], [])

    def test_ready_prs_are_open_non_draft_pivotal_branches(self):
        route_repo(self.gh, "a/x", prs=[pr(1), pr(2, draft=True), pr(3, head="feature/x")])
        _, out, _ = self.digest("--json")
        self.assertEqual([item["number"] for item in json.loads(out)["ready_prs"]], [1])

    def test_new_issues_are_those_opened_within_the_window(self):
        route_repo(self.gh, "a/x", new=[issue(1, created=ago(60)), issue(2, created=ago(60 * 30))])
        _, out, _ = self.digest("--json")
        self.assertEqual([item["number"] for item in json.loads(out)["new_issues"]], [1])

    def test_since_narrows_the_window_for_new_issues(self):
        route_repo(self.gh, "a/x", new=[issue(1, created=ago(120))])
        _, out, _ = self.digest("--json", "--since", "1")
        self.assertEqual(json.loads(out)["new_issues"], [])

    def test_since_below_one_hour_is_refused_before_any_gh_call(self):
        code, _, err = self.digest("--since", "0")
        self.assertEqual(code, 2)
        self.assertIn("--since must be between 1 and", err)
        self.assertEqual(self.gh.calls(), [])

    def test_blocked_items_are_open_pivotal_blocked_issues(self):
        route_repo(self.gh, "a/x", blocked=[issue(8, labels=["pivotal:blocked"])])
        _, out, _ = self.digest("--json")
        self.assertEqual([item["number"] for item in json.loads(out)["blocked"]], [8])

    def test_the_digest_text_prints_each_list_newest_first_when_gh_stores_them_out_of_order(self):
        # gh lists the newest first (CREATED_AT DESC). The fake keeps the rows in the order they are stored, so only
        # the orderBy of each connection puts them in that order: each list is stored oldest first here.
        route_repo(
            self.gh, "a/x",
            prs=[pr(11, created=ago(300)), pr(12, created=ago(100)), pr(13, created=ago(200))],
            blocked=[issue(21, labels=["pivotal:blocked"], created=ago(300)),
                     issue(22, labels=["pivotal:blocked"], created=ago(100)),
                     issue(23, labels=["pivotal:blocked"], created=ago(200))],
            pivotal=[issue(31, labels=["pivotal"], created=ago(300)), issue(32, labels=["pivotal"], created=ago(100)),
                     issue(33, labels=["pivotal"], created=ago(200))],
            building=[issue(41, labels=["pivotal:building"], created=ago(300)),
                      issue(42, labels=["pivotal:building"], created=ago(100)),
                      issue(43, labels=["pivotal:building"], created=ago(200))],
        )
        code, out, err = self.digest()
        self.assertEqual(code, 0, err)
        printed = [int(number) for number in re.findall(r"#(\d+) ", out)]
        # ready PRs, blocked, then the watchdog's no run and building lists, each newest first
        self.assertEqual(printed, [12, 13, 11, 22, 23, 21, 32, 33, 31, 42, 43, 41], out)

    def test_the_json_reports_repos_checked_and_repos_unreadable_with_one_unreadable_repo(self):
        route_repo(self.gh, "a/x")
        route_repo(self.gh, "a/y")
        route_unreadable(self.gh, "a/broken")
        code, out, _ = self.digest("--json", repos=("a/x", "a/broken", "a/y"))
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["repos_checked"], 3)
        self.assertEqual(report["repos_unreadable"], 1)
        self.assertEqual([bad["repo"] for bad in report["unreadable"]], ["a/broken"])

    def test_the_text_names_the_unreadable_repo_and_never_says_quiet(self):
        route_repo(self.gh, "a/x")
        route_unreadable(self.gh, "a/broken")
        code, out, _ = self.run_cli("digest", "--repo", "a/x", "--repo", "a/broken")
        self.assertEqual(code, 1)
        self.assertIn("digest: 2 repos checked, 1 unreadable", out)
        self.assertIn("1 of 2 repos unreadable:", out)
        self.assertIn("a/broken:", out)
        self.assertNotIn("quiet", out.lower())

    def test_a_clean_digest_exits_0_and_says_each_section_is_empty(self):
        route_repo(self.gh, "a/x")
        code, out, _ = self.run_cli("digest", "--repo", "a/x")
        self.assertEqual(code, 0)
        self.assertIn("digest: 1 repos checked, 0 unreadable", out)
        self.assertIn("no run after 15 min (0)", out)
        self.assertNotIn("unreadable:", out)

    def test_a_failed_read_of_a_repos_main_makes_that_repo_unreadable_and_drops_its_items(self):
        # The failing route must come before the good one, because the fake answers with the first match.
        self.gh.route("-R a/x --branch main", fakegh.fail("gh: HTTP 500 (HTTP 500)\n"))
        route_repo(self.gh, "a/x", main=[run(1, conclusion="failure")], prs=[pr(5)])
        route_repo(self.gh, "a/y", prs=[pr(6)])
        code, out, _ = self.digest("--json", repos=("a/x", "a/y"))
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["repos_unreadable"], 1)
        self.assertEqual([bad["repo"] for bad in report["unreadable"]], ["a/x"])
        self.assertEqual(report["red_mains"], [], "a/x is unreadable, so its red main is not reported")
        self.assertEqual([item["number"] for item in report["ready_prs"]], [6], "only a/y's ready PR is reported")

    def test_an_item_gh_cannot_read_makes_the_repo_unreadable(self):
        route_repo(self.gh, "a/x", pivotal=[{"number": 1, "labels": [], "updatedAt": "not a time", "url": "u",
                                              "title": "t", "createdAt": ago(1)}])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report["repos_unreadable"], 1)
        self.assertIn("a/x", report["unreadable"][0]["repo"])
        self.assertIn("updatedAt that cannot be read", report["unreadable"][0]["reason"])

    def test_a_field_with_the_wrong_type_is_unreadable(self):
        bad = {"number": 1, "title": "t", "url": "u", "isDraft": "no", "headRefName": "pivotal/x"}
        route_repo(self.gh, "a/x", prs=[bad])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 1)
        self.assertIn("a/x", [bad["repo"] for bad in json.loads(out)["unreadable"]])

    def test_the_digest_makes_only_reads(self):
        route_repo(self.gh, "a/x", building=[issue(1, labels=["pivotal:building"])])
        code, _, err = self.digest()
        self.assertEqual(code, 0, err)
        self.assertTrue(self.gh.calls())
        self.assert_read_only()

    def test_building_without_run_reported_when_only_unrelated_ci_run_in_progress(self):
        # Two workflows: a building issue, a CI run in progress, no pivotal run => the issue is reported
        route_repo(self.gh, "a/x", building=[issue(4, labels=["pivotal:building"])],
                   in_progress=[run(99, workflow="CI", state="in_progress")])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0)
        flagged = json.loads(out)["watchdog"]["building_without_run"]
        self.assertEqual([item["number"] for item in flagged], [4])

    def test_building_without_run_tied_to_own_run_by_display_title(self):
        # Building issue #4 and #5; active pivotal run for #4 only => #5 reported, #4 not
        route_repo(self.gh, "a/x",
                   building=[issue(4, labels=["pivotal:building"]), issue(5, labels=["pivotal:building"])],
                   in_progress=[run(90, workflow="Pivotal", state="in_progress", title="pivotal-issue-4")])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0)
        flagged = json.loads(out)["watchdog"]["building_without_run"]
        self.assertEqual([item["number"] for item in flagged], [5])

    def test_no_run_not_flagged_if_active_pivotal_run_exists_for_issue(self):
        route_repo(self.gh, "a/x",
                   pivotal=[
                       issue(1, labels=["pivotal"], updated=ago(20)),
                       issue(2, labels=["pivotal"], updated=ago(20)),
                   ],
                   in_progress=[run(91, workflow="Pivotal", state="in_progress", title="pivotal-issue-1")])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0)
        flagged = json.loads(out)["watchdog"]["no_run"]
        self.assertEqual([item["number"] for item in flagged], [2])

    def test_naive_timestamp_rejected_as_unreadable(self):
        route_repo(self.gh, "a/x", new=[{"number": 1, "title": "t", "url": "u", "createdAt": "2026-10-27T11:00:00"}])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["repos_unreadable"], 1)

    def test_since_above_max_hours_is_refused_before_any_gh_call(self):
        code, _, err = self.digest("--since", "99999999999")
        self.assertEqual(code, 2)
        self.assertIn("--since must be between 1 and", err)
        self.assertEqual(self.gh.calls(), [])

    def test_unexpected_exception_during_repo_read_makes_it_unreadable(self):
        # Even if read raises an arbitrary exception (e.g. KeyError), collect treats the repo as unreadable
        route_repo(self.gh, "a/x", prs=[{"number": 1, "title": "t", "url": "u", "isDraft": False}])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["repos_unreadable"], 1)

    def test_any_exception_from_a_repo_read_makes_only_that_repo_unreadable(self):
        route_repo(self.gh, "a/x")
        route_repo(self.gh, "a/y")
        real = status.read_digest

        def broken(gh, repo, now, hours, graph):
            if repo == "a/y":
                raise KeyError("boom")
            return real(gh, repo, now, hours, graph)

        with unittest.mock.patch.object(status, "read_digest", broken):
            code, out, _ = self.digest("--json", repos=("a/x", "a/y"))
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual((data["repos_checked"], data["repos_unreadable"]), (2, 1))
        self.assertEqual(data["unreadable"][0]["repo"], "a/y")

    def test_control_bidi_and_line_separators_sanitized_in_text_output(self):
        bad_title = "Title\x1b[31mwith\resc\nand\u202eoverride\u2028line"
        route_repo(self.gh, "a/x", prs=[pr(1, head="pivotal/x")], blocked=[
            {"number": 10, "title": bad_title, "url": "https://github.com/t/10",
             "createdAt": ago(600), "updatedAt": ago(20), "labels": [{"name": "pivotal:blocked"}]}
        ])
        code, out, _ = self.run_cli("digest", "--repo", "a/x")
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\r", out)
        self.assertNotIn("\u202e", out)
        self.assertNotIn("\u2028", out)
        self.assertIn("Title\\x1b[31mwith\\resc\\nand\\u202eoverride\\u2028line", out)

    def test_unreadable_reason_sanitized_in_text_output(self):
        self.gh.route("api repos/a/bad", fakegh.fail("gh: bad\x1b[31m\nforged line\u202e\u2028\n"))
        code, out, _ = self.run_cli("digest", "--repo", "a/bad")
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)
        self.assertNotIn("\u2028", out)

    def test_digest_json_on_preflight_failure_prints_json_document(self):
        self.gh.route("search repos --owner a --topic pivotal", fakegh.fail("gh: rate limit (HTTP 403)\n"))
        code, out, err = self.run_cli("digest", "--owner", "a", "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["repos_checked"], 0)
        self.assertEqual(data["repos_unreadable"], 0)
        self.assertIn("error", data)
        self.assertIn("gh search repos", data["error"])
        self.assertIn("gh search repos", err)


class PublishWiringTest(StatusTest):
    """piv digest --publish: the fleet repo is never one the digest reads (I12), and --json keeps stdout to one document (I13)."""

    def route_fleet(self) -> None:
        self.gh.route("api repos/fleet/repo/issues?state=all", ok_json([]))
        self.gh.route("api -X POST repos/fleet/repo/issues --input -",
                      ok_json({"number": 42, "node_id": "I_42", "body": ""}))
        self.gh.route("pinIssue", ok_json({"data": {"pinIssue": {"issue": {"number": 42}}}}))

    def writes(self) -> list[dict]:
        return [c for c in self.gh.calls()
                if c["args"][:2] == ["api", "-X"] or "pinIssue" in " ".join(c["args"])]

    def test_publish_into_a_repo_the_digest_reads_is_refused_before_any_write(self):
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"])])
        self.route_fleet()
        code, out, err = self.digest("--publish", "A/X")  # GitHub names are case-insensitive
        self.assertEqual(code, 2, err)
        self.assertIn("never written into a managed repo", err)
        self.assertEqual(out, "")
        self.assertEqual(self.writes(), [])

    def test_publish_into_any_repo_read_is_refused_not_only_the_first(self):
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"])])
        route_repo(self.gh, "b/y", ready=[issue(2, labels=["pivotal:ready"])])
        self.route_fleet()
        code, _, err = self.digest("--publish", "b/y", repos=("a/x", "b/y"))
        self.assertEqual(code, 2, err)
        self.assertEqual(self.writes(), [])

    def test_a_refused_publish_with_json_still_prints_one_failure_document(self):
        self.route_fleet()
        code, out, _ = self.digest("--json", "--publish", "a/x")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["schema"], 2)
        self.assertEqual(self.writes(), [])

    def test_with_json_the_publish_lines_go_to_stderr_and_stdout_stays_one_document(self):
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"])])
        self.route_fleet()
        code, out, err = self.digest("--json", "--publish", "fleet/repo")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["schema"], 2)
        self.assertIn("fleet: created and pinned issue #42 in fleet/repo", err)
        self.assertNotIn("fleet:", out)

    def test_without_json_the_publish_lines_stay_on_stdout(self):
        route_repo(self.gh, "a/x", ready=[issue(1, labels=["pivotal:ready"])])
        self.route_fleet()
        code, out, err = self.digest("--publish", "fleet/repo")
        self.assertEqual(code, 0, err)
        self.assertIn("fleet: created and pinned issue #42 in fleet/repo", out)
        self.assertEqual(err, "")


class JsonSchemaTest(StatusTest):
    """The digest JSON says which schema it is, and carries exactly the fields frozen for that schema."""

    def assert_shape(self, value, frozen: dict, where: str) -> None:
        self.assertIsInstance(value, dict, where)
        self.assertEqual(set(value), set(frozen), f"{where}: fields differ from the frozen list for this schema")
        for key, kind in frozen.items():
            self.assertIs(type(value[key]), kind,
                          f"{where}.{key} is {type(value[key]).__name__}, frozen as {kind.__name__}")

    def test_the_digest_json_is_schema_2(self):
        route_repo(self.gh, "a/x")
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["schema"], 2)

    def test_every_section_of_the_digest_json_has_exactly_the_frozen_fields(self):
        self.assertIn(status.SCHEMA, FROZEN, "a new SCHEMA needs its frozen field list in this file")
        frozen = FROZEN[status.SCHEMA]
        route_repo(
            self.gh, "a/x",
            new=[issue(1, created=ago(60))],
            main=[run(2, conclusion="failure")],
            prs=[pr(3)],
            blocked=[issue(4, labels=["pivotal:blocked"])],
            pivotal=[issue(5, labels=["pivotal"], updated=ago(20))],
            building=[issue(6, labels=["pivotal:building"])],
            queued=[run(7, state="queued", created=ago(20))],
        )
        route_unreadable(self.gh, "a/broken")
        code, out, _ = self.digest("--json", repos=("a/x", "a/broken"))
        self.assertEqual(code, 1)
        doc = json.loads(out)
        self.assert_shape(doc, frozen["digest"], "digest")
        self.assert_shape(doc["watchdog"], frozen["watchdog"], "watchdog")
        self.assert_shape(doc["unreadable"][0], frozen["unreadable"], "unreadable[0]")
        self.assert_shape(doc["runner_minutes"], frozen["runner_minutes"], "runner_minutes")
        self.assert_shape(doc["runner_minutes"]["total"], frozen["minutes_total"], "runner_minutes.total")
        self.assertTrue(doc["runner_minutes"]["repos"], "runner_minutes has no repo row, so its rows are not checked")
        self.assert_shape(doc["runner_minutes"]["repos"][0], frozen["minutes_row"], "runner_minutes.repos[0]")
        items = {
            "new_issues": doc["new_issues"], "red_mains": doc["red_mains"], "ready_prs": doc["ready_prs"],
            "blocked": doc["blocked"], **{f"watchdog.{key}": doc["watchdog"][key] for key in doc["watchdog"]},
        }
        for name, found in items.items():
            self.assertTrue(found, f"{name} is empty in this fixture, so its items are not checked")
            for position, item in enumerate(found):
                self.assert_shape(item, frozen["item"], f"{name}[{position}]")

    def test_the_preflight_failure_document_is_schema_2_with_its_frozen_fields(self):
        self.assertIn(status.SCHEMA, FROZEN, "a new SCHEMA needs its frozen field list in this file")
        self.gh.route("search repos --owner a --topic pivotal", fakegh.fail("gh: rate limit (HTTP 403)\n"))
        code, out, _ = self.run_cli("digest", "--owner", "a", "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["schema"], 2)
        self.assert_shape(data, FROZEN[status.SCHEMA]["failure"], "failure")

    def test_the_now_json_has_exactly_the_frozen_fields(self):
        self.assertIn(status.SCHEMA, FROZEN, "a new SCHEMA needs its frozen field list in this file")
        frozen = FROZEN[status.SCHEMA]
        route_repo(self.gh, "a/x", building=[issue(1)], ready=[issue(2)], landed=[issue(3, closed=ago(30))])
        route_unreadable(self.gh, "a/broken")
        code, out, _ = self.now_json("a/x", "a/broken")
        self.assertEqual(code, 1)
        doc = json.loads(out)
        self.assert_shape(doc, frozen["now"], "now")
        self.assert_shape(doc["unreadable"][0], frozen["unreadable"], "unreadable[0]")

    def test_the_now_preflight_failure_document_has_the_frozen_failure_fields(self):
        self.assertIn(status.SCHEMA, FROZEN, "a new SCHEMA needs its frozen field list in this file")
        self.gh.route("search repos --owner a --topic pivotal", fakegh.fail("gh: rate limit (HTTP 403)\n"))
        code, out, _ = self.run_cli("now", "--owner", "a", "--json")
        self.assertEqual(code, 1)
        self.assert_shape(json.loads(out), FROZEN[status.SCHEMA]["failure"], "failure")


# ---- the runner minutes section of the digest (run-cost-line): the jobs of each pivotal run created in the window

def job(name: str, started: str | None, completed: str | None, *, runner="GitHub Actions 1000001", labels=("ubuntu-24.04",),
        conclusion="success", state="completed") -> dict:
    return {"name": name, "status": state, "conclusion": conclusion, "started_at": started, "completed_at": completed,
            "runner_name": runner, "labels": list(labels)}


def jobs_route(gh: fakegh.FakeGh, repo: str, run_id: int, *jobs: dict, total: int | None = None) -> None:
    """The run's jobs, as the REST answer of repos/{repo}/actions/runs/{id}/jobs?per_page=100 carries them."""
    gh.route(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100",
             ok_json({"total_count": len(jobs) if total is None else total, "jobs": list(jobs)}))


def jobs_calls(gh: fakegh.FakeGh) -> list[str]:
    return [c["args"][1] for c in gh.calls() if c["args"][:1] == ["api"] and "/jobs" in c["args"][1]]


class RunnerMinutesDigestTest(StatusTest):
    ONE_MINUTE_JOB = job("publish", "2026-10-27T11:00:00Z", "2026-10-27T11:01:00Z")  # exactly 60 s: one minute

    def route_repos(self) -> None:
        route_repo(self.gh, "a/x", pivotal_runs=[run(1001, created=ago(5)), run(1002, created=ago(60 * 48))])
        jobs_route(
            self.gh, "a/x", 1001,
            job("build", "2026-10-27T11:55:00Z", "2026-10-27T11:57:30Z"),  # 150 s: 3 hosted minutes
            job("review", "2026-10-27T11:55:00Z", "2026-10-27T11:55:59Z", runner="pivotal-runner-1",
                labels=("self-hosted", "linux")),  # 59 s: 1 self-hosted minute
            job("report", "2026-10-27T11:58:00Z", None, conclusion=None, state="in_progress"),  # excluded
        )
        route_repo(self.gh, "a/y", pivotal_runs=[run(2001, created=ago(60))])
        jobs_route(
            self.gh, "a/y", 2001, self.ONE_MINUTE_JOB,
            job("deploy", "2026-10-27T11:00:00Z", "2026-10-27T11:00:00Z", runner=None, labels=(), conclusion="skipped"),
            job("lint", "2026-10-27T11:00:00Z", None, conclusion=None, state="in_progress"),  # named, counted as 0
        )

    def test_the_digest_sums_each_repos_runs_in_the_window_and_totals_them(self):
        """a/x: build 3 hosted and review 1 self-hosted, the report job excluded: 4 minutes over one run. a/y: publish 1 hosted;
        a skipped job costs nothing; a lint job with no completed time counts 0 and is named. The run of 48 hours ago is not read.
        Mutant: count the report job, and a/x is 5: red. Mutant: round down, and a/x is 3: red."""
        self.route_repos()
        code, out, err = self.digest(repos=("a/x", "a/y"))
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        start = lines.index("runner minutes (window): estimated; excludes each run's report job")
        self.assertEqual(lines[start + 1:start + 4], [
            "  a/x: 4 min (hosted 3, self-hosted 1) over 1 run",
            "  a/y: 1 min (hosted 1, self-hosted 0) over 1 run; 1 job not finished, counted as 0",
            "  total: 5 min (hosted 4, self-hosted 1) over 2 runs",
        ])
        self.assertNotIn("1002", " ".join(jobs_calls(self.gh)))

    def test_the_json_carries_each_repos_minutes_and_the_total(self):
        self.route_repos()
        code, out, err = self.digest("--json", repos=("a/x", "a/y"))
        self.assertEqual(code, 0, err)
        minutes = json.loads(out)["runner_minutes"]
        self.assertEqual(minutes["total"], {"minutes": 5, "hosted": 4, "self_hosted": 1, "runs": 2, "unfinished": 1})
        self.assertEqual([(r["repo"], r["minutes"]) for r in minutes["repos"]], [("a/x", 4), ("a/y", 1)])

    def test_each_run_in_the_window_is_read_once_and_nothing_else_is_read(self):
        self.route_repos()
        self.digest(repos=("a/x", "a/y"))
        self.assertEqual(jobs_calls(self.gh), ["repos/a/x/actions/runs/1001/jobs?per_page=100",
                                               "repos/a/y/actions/runs/2001/jobs?per_page=100"])

    def test_a_repo_with_no_run_in_the_window_is_a_zero_line(self):
        route_repo(self.gh, "a/z", pivotal_runs=[run(3001, created=ago(60 * 48))])
        code, out, err = self.digest(repos=("a/z",))
        self.assertEqual(code, 0, err)
        self.assertIn("  a/z: 0 min (hosted 0, self-hosted 0) over 0 runs", out.splitlines())

    def test_a_window_with_more_runs_than_the_list_can_hold_makes_the_repo_unreadable(self):
        """The newest PIVOTAL_RUNS runs are the list; when the oldest of them is still in the window, some runs were not read
        and the minutes cannot be a total. The repo is unreadable with the reason, and no jobs are read. Mutant: sum the runs
        that were read, and the digest is quiet and short: red."""
        route_repo(self.gh, "a/x", pivotal_runs=[run(n, created=ago(5)) for n in range(1, status.PIVOTAL_RUNS + 1)])
        code, out, _ = self.digest("--json", repos=("a/x",))
        self.assertEqual(code, 1)
        found = json.loads(out)
        self.assertEqual(found["repos_unreadable"], 1)
        self.assertIn(f"more than {status.PIVOTAL_RUNS} pivotal runs in the window", found["unreadable"][0]["reason"])
        self.assertEqual(jobs_calls(self.gh), [])

    def test_a_jobs_answer_cut_short_or_malformed_makes_the_repo_unreadable(self):
        """total_count says two jobs and one is listed: a partial answer is never counted (F5). Mutant: count the one listed, and
        the repo is quiet and short: red."""
        route_repo(self.gh, "a/x", pivotal_runs=[run(1001, created=ago(5))])
        jobs_route(self.gh, "a/x", 1001, self.ONE_MINUTE_JOB, total=2)
        code, out, _ = self.digest("--json", repos=("a/x",))
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["repos_unreadable"], 1)
        self.assertIn("the jobs of run 1001 cannot be read, or they are cut short", json.loads(out)["unreadable"][0]["reason"])

    def test_the_billing_rule_is_the_engines_on_the_same_answers(self):
        """The digest and the report line count the same jobs. Two copies of one rule drift, so the cases are checked together:
        the report (engine/report.py job_minutes) and the digest (status._job_minutes) agree on each answer."""
        from engine import report as engine_report

        cases = [
            [self.ONE_MINUTE_JOB],
            [job("build", "2026-10-27T11:55:00Z", "2026-10-27T11:57:30Z"),
             job("review", "2026-10-27T11:55:00Z", "2026-10-27T11:55:59Z", runner="pivotal-runner-1", labels=("self-hosted",)),
             job("report", "2026-10-27T11:58:00Z", None, conclusion=None, state="in_progress")],
            [job("lint", "2026-10-27T11:00:00Z", None, conclusion=None, state="in_progress"),
             job("deploy", "2026-10-27T11:00:00Z", "2026-10-27T11:00:00Z", runner=None, labels=(), conclusion="skipped")],
            [job("a", "2026-10-27T11:00:01Z", "2026-10-27T11:00:00Z")],  # negative: unreadable in both
        ]
        for jobs in cases:
            text = json.dumps({"total_count": len(jobs), "jobs": jobs})
            found = engine_report.job_minutes(text)
            mine = status._job_minutes(text)
            with self.subTest(jobs=[j["name"] for j in jobs]):
                if found is None:
                    self.assertIsNone(mine)
                else:
                    self.assertEqual(mine, (found.hosted, found.self_hosted, found.unfinished))


    def test_a_completed_job_on_a_runner_with_no_start_is_unknown_on_the_digest_too(self):
        """RV-3 on the digest's copy: a completed job on a runner with no start is unknown, so the repo is unreadable, never a
        number. Mutant: `started is None` in the skip test, and it counts 0: red."""
        from engine import report as engine_report

        text = json.dumps({"total_count": 1, "jobs": [job("lint", None, "2026-10-27T11:57:30Z")]})
        self.assertIsNone(status._job_minutes(text))
        self.assertIsNone(engine_report.job_minutes(text))

    def test_a_job_longer_than_35_days_is_unknown_on_the_digest_too(self):
        """RV-7 on the digest's copy: year 0001 to 9999 is refused, never billed. Mutant: no bound, and the repo reads a number: red."""
        from engine import report as engine_report

        text = json.dumps({"total_count": 1, "jobs": [job("a", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z")]})
        self.assertIsNone(status._job_minutes(text))
        self.assertIsNone(engine_report.job_minutes(text))

    def test_a_deeply_nested_answer_is_unknown_on_the_digest_too(self):
        """RV-2 on the digest's copy: a jobs answer nested past the parser's depth is unknown and does not raise. Mutant: RecursionError
        not caught, and the digest raises: red."""
        from engine import report as engine_report

        self.assertIsNone(status._job_minutes("[" * 100000))
        self.assertIsNone(engine_report.job_minutes("[" * 100000))


class FlagsTest(StatusTest):
    """The fake refuses a flag the real gh lacks, so these reads can be trusted to run against the real CLI."""

    def test_the_fake_refuses_a_write_flag_on_a_list(self):
        self.gh.route("issue list", fakegh.ok("[]"))
        # The fake reads stdin, so it gets an empty one here rather than whatever the test process inherited.
        done = subprocess.run([str(self.gh.path), "issue", "list", "-R", "a/x", "--body", "v"],
                              input="", capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 2)
        self.assertIn("has no flag --body", done.stderr)

    def test_every_read_flag_the_status_code_passes_is_one_the_real_gh_takes(self):
        # A flag the fake refuses makes its repo unreadable, so a clean run proves each flag is in REAL_FLAGS.
        route_repo(
            self.gh, "a/x", new=[issue(1, created=ago(5))], prs=[pr(2)], main=[run(3)],
            queued=[run(4, state="queued")],
        )
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["repos_unreadable"], 0)


class LauncherStatusTest(StatusTest):
    """The extension entry point as gh runs it: a subprocess, with the fake as PIV_GH."""

    def test_user_visible_check_one_unreadable_repo_reads_1_of_n_and_exits_non_zero(self):
        route_repo(self.gh, "a/x", building=[issue(1)])
        route_unreadable(self.gh, "a/broken")
        work = Path(self._tmp.name) / "work"
        work.mkdir()
        done = subprocess.run(
            [str(LAUNCHER), "now", "--repo", "a/x", "--repo", "a/broken"],
            cwd=work, env=self.gh.env(), capture_output=True, text=True, check=False,
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("1 of 2 repos unreadable:", done.stdout)
        self.assertEqual(list(work.iterdir()), [], "status writes nothing to the working directory")


class GraphqlReadTest(StatusTest):
    """The issue and PR reads are one GraphQL request per GRAPHQL_REPOS repos, and the rules that come with a batch."""

    def test_120_repos_make_three_graphql_requests_and_one_run_list_each_for_now(self):
        names = [f"a/r{n:03d}" for n in range(120)]
        for name in names:
            route_repo(self.gh, name, in_progress=[run(1, state="in_progress")], ready=[issue(2)])
        code, out, err = self.now(*names)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.graphql_calls(), 3)
        self.assertEqual(self.run_list_calls(), 120)
        self.assertEqual(
            out.splitlines()[0], "⚡ 120 agents working for you right now · 120 ready for you · 0 landed today (UTC)"
        )

    def test_120_repos_make_three_graphql_requests_and_one_run_list_each_for_digest(self):
        names = [f"a/r{n:03d}" for n in range(120)]
        for name in names:
            route_repo(self.gh, name, in_progress=[run(1, state="in_progress")], pivotal=[issue(2, labels=["pivotal"])])
        code, out, err = self.digest("--json", repos=tuple(names))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["repos_unreadable"], 0)
        self.assertEqual(self.graphql_calls(), 3)
        # a digest reads three runs a repo (queued, in progress, the recent pivotal runs) and then the red-main list
        self.assertEqual(self.run_list_calls(), 4 * 120)

    def test_one_alias_with_errors_makes_only_that_repo_unreadable(self):
        names = [f"a/r{n:02d}" for n in range(50)]
        for name in names:
            route_repo(self.gh, name, in_progress=[run(1, state="in_progress")], ready=[issue(2)])
        self.gh.unreadable("a/r07", "Something went wrong while executing your query.")
        code, out, _ = self.now(*names)
        self.assertEqual(code, 1)
        self.assertEqual(self.graphql_calls(), 1)
        self.assertIn("1 of 50 repos unreadable:", out)
        self.assertIn(
            "a/r07: gh answered with an error for this repo: Something went wrong while executing your query.", out
        )
        self.assertIn("⚡ 49 agents working for you right now · 49 ready for you · 0 landed today (UTC)", out)

    def test_a_labelled_page_cut_short_makes_its_repo_unreadable(self):
        route_repo(self.gh, "a/x", building=[issue(n, labels=["pivotal:building"]) for n in range(1, 102)])
        route_repo(self.gh, "a/y", building=[issue(1, labels=["pivotal:building"])])
        code, out, _ = self.digest("--json", repos=("a/x", "a/y"))
        report = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual([bad["repo"] for bad in report["unreadable"]], ["a/x"])
        self.assertIn("more than 100 items", report["unreadable"][0]["reason"])
        self.assertEqual([item["repo"] for item in report["watchdog"]["building_without_run"]], ["a/y"])

    def test_a_building_node_with_no_url_makes_its_repo_unreadable_even_when_no_item_is_flagged(self):
        # The issue has a run in progress, so no building item is printed for it: the node is still read whole, or refused.
        no_url = {k: v for k, v in issue(1, labels=["pivotal:building"]).items() if k != "url"}
        route_repo(self.gh, "a/x", building=[no_url],
                   in_progress=[run(1, state="in_progress", title="pivotal-issue-1")])
        route_repo(self.gh, "a/y", building=[issue(2, labels=["pivotal:building"])])
        code, out, _ = self.digest("--json", repos=("a/x", "a/y"))
        report = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual([bad["repo"] for bad in report["unreadable"]], ["a/x"])
        self.assertEqual([item["repo"] for item in report["watchdog"]["building_without_run"]], ["a/y"])

    def test_a_pivotal_node_with_no_number_makes_its_repo_unreadable_even_when_it_carries_a_status_label(self):
        no_number = {k: v for k, v in issue(1, labels=["pivotal", "pivotal:ready"]).items() if k != "number"}
        route_repo(self.gh, "a/x", pivotal=[no_number])
        route_repo(self.gh, "a/y", pivotal=[issue(2, labels=["pivotal"])])
        code, out, _ = self.digest("--json", repos=("a/x", "a/y"))
        report = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual([bad["repo"] for bad in report["unreadable"]], ["a/x"])
        self.assertIn("cannot be read", report["unreadable"][0]["reason"])

    def test_a_status_label_list_cut_short_makes_the_repo_unreadable(self):
        many = [{"name": f"label-{n}"} for n in range(51)]
        route_repo(self.gh, "a/x", pivotal=[{**issue(1, labels=["pivotal"]), "labels": many}])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 1)
        self.assertIn("more than 50 labels", json.loads(out)["unreadable"][0]["reason"])

    def test_a_new_issue_page_cut_short_is_complete_when_its_last_row_is_older_than_the_window(self):
        route_repo(self.gh, "a/x", new=[issue(n, created=ago(60 * 30)) for n in range(1, 102)])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["new_issues"], [])

    def test_a_new_issue_page_cut_short_inside_the_window_is_refused(self):
        route_repo(self.gh, "a/x", new=[issue(n, created=ago(60)) for n in range(1, 102)])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 1)
        self.assertIn("reach past the first 100 in the window", json.loads(out)["unreadable"][0]["reason"])

    def test_an_error_that_names_no_repo_makes_both_repos_of_the_batch_unreadable_though_data_came_back(self):
        route_repo(self.gh, "a/x", ready=[issue(1)])
        route_repo(self.gh, "a/y", ready=[issue(2)])
        # gh prints the whole answer, data included, and an error with no path: no alias can be trusted, so neither repo is read
        ready = {"pageInfo": {"hasNextPage": False}, "nodes": [issue(1)]}
        empty = {"pageInfo": {"hasNextPage": False}, "nodes": []}
        data = {"r0": {"ready": ready, "landed": empty}, "r1": {"ready": ready, "landed": empty}}
        answer = {"data": data, "errors": [{"type": "INTERNAL", "message": "something broke"}]}
        self.gh.route("api graphql", {"stdout": json.dumps(answer), "stderr": "gh: GraphQL: something broke\n", "code": 1},
                      first=True)
        code, out, _ = self.now("a/x", "a/y")
        self.assertEqual(code, 1)
        self.assertIn("2 of 2 repos unreadable:", out)
        self.assertIn("names no repo", out)
        self.assertIn("⚡ 0 agents working for you right now · 0 ready for you · 0 landed today (UTC)", out)

    def test_a_landed_page_cut_short_inside_today_is_refused(self):
        route_repo(self.gh, "a/x", landed=[issue(n, closed=ago(10)) for n in range(1, 102)])
        code, out, _ = self.now("a/x")
        self.assertEqual(code, 1)
        self.assertIn("reach past the first 100 in the window", out)

    def test_a_repo_with_more_than_100_open_pull_requests_is_unreadable_with_the_limit_named(self):
        route_repo(self.gh, "a/x", prs=[pr(n) for n in range(1, 102)])
        route_repo(self.gh, "a/y", prs=[pr(7, head="pivotal/issue-7/stack")])
        code, out, _ = self.digest("--json", repos=("a/x", "a/y"))
        report = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual([bad["repo"] for bad in report["unreadable"]], ["a/x"])
        reason = report["unreadable"][0]["reason"]
        self.assertIn("more than 100 open pull requests", reason)
        self.assertIn("close or merge some pull requests, or wait for paging", reason)
        self.assertNotIn("run the command again", reason)
        self.assertEqual([item["repo"] for item in report["ready_prs"]], ["a/y"])

    def test_a_repo_with_exactly_100_open_pull_requests_is_read_whole(self):
        route_repo(self.gh, "a/x", prs=[pr(n) for n in range(1, 101)])
        code, out, _ = self.digest("--json")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(json.loads(out)["ready_prs"]), 100)

    def test_no_call_passes_the_search_flag(self):
        route_repo(self.gh, "a/x", new=[issue(1, created=ago(60))], landed=[issue(2, closed=ago(10))],
                   ready=[issue(3)], building=[issue(4, labels=["pivotal:building"])])
        code, _, err = self.now("a/x")
        self.assertEqual(code, 0, err)
        code, _, err = self.digest("--json")
        self.assertEqual(code, 0, err)
        for call in self.gh.calls():
            self.assertNotIn("--search", call["args"], call["args"])


class GraphqlCallTest(StatusTest):
    """Gh.graphql: the query goes with -f, the variables with -F, and the errors of a partly failed query come back."""

    def gh_api(self) -> Gh:
        return Gh(str(self.gh.path), self.gh.env())

    def test_the_query_goes_with_f_and_each_variable_with_F(self):
        self.gh.route("api graphql", ok_json({"data": {}}))
        self.gh_api().graphql("query { viewer { login } }", {"owner": "x"})
        self.assertEqual(self.gh.calls()[-1]["args"], [
            "api", "graphql", "-f", "query=query { viewer { login } }", "-F", "owner=x",
        ])

    def test_errors_of_a_partly_failed_query_come_back_with_their_paths(self):
        answer = {"data": {"r0": None}, "errors": [{"type": "NOT_FOUND", "path": ["r0"], "message": "gone"}]}
        # gh prints the answer on stdout and the first error on stderr, and exits 1, for a query that failed in a field
        self.gh.route("api graphql", {"stdout": json.dumps(answer), "stderr": "gh: GraphQL: gone\n", "code": 1},
                      first=True)
        got = self.gh_api().graphql("query { viewer { login } }")
        self.assertEqual(got["errors"][0]["path"], ["r0"])
        self.assertIsNone(got["data"]["r0"])

    def test_an_error_that_names_no_repo_makes_every_repo_of_its_batch_unreadable_even_with_data(self):
        names = ["a/x", "a/y"]
        ready = {"pageInfo": {"hasNextPage": False}, "nodes": [issue(1)]}
        empty = {"pageInfo": {"hasNextPage": False}, "nodes": []}
        data = {"r0": {"ready": ready, "landed": empty}, "r1": {"ready": ready, "landed": empty}}
        answer = {"data": data, "errors": [{"type": "INTERNAL", "message": "something broke"}]}
        got = status._answers(names, answer, status.NOW_LISTS, branch=False, prs=False)
        for repo in names:
            self.assertIsInstance(got[repo], PivError, repo)
            self.assertIn("names no repo", str(got[repo]))

    def test_a_null_node_makes_its_repo_unreadable_and_the_rest_of_the_batch_is_kept(self):
        empty = {"pageInfo": {"hasNextPage": False}, "nodes": []}
        with_null = {"pageInfo": {"hasNextPage": False}, "nodes": [None]}
        ready = {"pageInfo": {"hasNextPage": False}, "nodes": [issue(2)]}
        data = {"r0": {"ready": with_null, "landed": empty}, "r1": {"ready": ready, "landed": empty}}
        got = status._answers(["a/x", "a/y"], {"data": data}, status.NOW_LISTS, branch=False, prs=False)
        self.assertIsInstance(got["a/x"], PivError)
        self.assertIn("cannot be read", str(got["a/x"]))
        self.assertIsInstance(got["a/y"], status.Graph)

    def test_a_failed_call_with_no_answer_raises_with_its_status(self):
        self.gh.route("api graphql", fakegh.fail("gh: Bad Gateway (HTTP 502)\n"), first=True)
        with self.assertRaises(GhFailed) as caught:
            self.gh_api().graphql("query { viewer { login } }")
        self.assertEqual(caught.exception.status, 502)

    def test_an_answer_that_is_not_a_graphql_object_is_refused(self):
        self.gh.route("api graphql", fakegh.ok("[1, 2]"), first=True)
        with self.assertRaises(PivError) as caught:
            self.gh_api().graphql("query { viewer { login } }")
        self.assertIn("did not answer with a GraphQL response", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
