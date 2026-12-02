"""The gh lookups the land job makes (F4, F5): engine/hub.py, exercised through the land job.

These are the land tests of step 2: the case, the stack and the fake gh are the ones of test_land (`LandCase`, imported), so
the world here is the real thing -- the real assemble job over hand-made slices, published by the real publish job at the
`prepare` level into a bare "remote" on disk (the stack branch and its ready pull request) -- and the job runs in-process
against it. The moved helpers are called by the job, not by these tests, so what is asserted is the behaviour a reviewer
probes: a forged check run, a foreign run, an expired or oversized artifact, a truncated listing, a link or a FIFO in place
of an artifact file, and a suite that is not the app's.

Nothing here has run on real GitHub: the check suite attachment, the app slug and real pagination are unverified, and
`gh run download` is a fake that copies a directory.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import fakegh
from test_assemble import ISSUE
from test_land import LAND_YML, LandCase
from test_publish import REPO
from test_stack import RUN, STACK, SUITE

import nolive  # noqa: F401  (no test sweeps the live /proc)
from engine import assemble, hub, job, seal


class SealTest(LandCase):
    """2. Verify the seal (F4) and that the pull request head is the sealed commit."""

    FORGERIES = (
        ("another app", lambda s: s.seal_run(app={"slug": "someone-else"})),
        ("no app", lambda s: s.seal_run(app=None)),
        ("another name", lambda s: s.seal_run(name="pivotal/other")),
        ("a name that only looks the same", lambda s: s.seal_run(name="pivotal/gate​")),
        ("a cyrillic lookalike of the name", lambda s: s.seal_run(name="pivotal/gаte")),
        ("another case of the name", lambda s: s.seal_run(name="Pivotal/Gate")),
        ("another sha", lambda s: s.seal_run(head_sha="f" * 40)),
        ("a conclusion that is not success", lambda s: s.seal_run(conclusion="failure")),
        ("neutral", lambda s: s.seal_run(conclusion="neutral")),
        ("in progress", lambda s: s.seal_run(status="in_progress", conclusion=None)),
        ("queued", lambda s: s.seal_run(status="queued")),
        ("an external id that is not a run id", lambda s: s.seal_run(external_id="4242; rm -rf")),
        ("a unicode digit external id", lambda s: s.seal_run(external_id="٤٢٤٢")),
        ("an external id with a space", lambda s: s.seal_run(external_id="4242 ")),
        ("an external id that is a number", lambda s: s.seal_run(external_id=4242)),
        ("a check run of another suite", lambda s: s.seal_run(check_suite={"id": SUITE + 1})),
        ("a summary with another land hash", lambda s: s.seal_run(summary=seal.summary("0" * 64, ["one", "two"]))),
        ("a summary with no hash", lambda s: s.seal_run(summary="all good")),
    )

    def test_a_check_run_that_differs_in_app_name_sha_conclusion_id_summary_or_suite_is_ignored(self):
        """Whatever of those fields a forger gets wrong on a check run of that name, it neither seals nor blocks. It does NOT
        cover a forger who sets all of them right in a suite of his own: see test_p3 below, a documented limitation."""
        self.world()
        genuine = self.seal_run()
        for label, forge in self.FORGERIES:
            with self.subTest(forged=label):
                forged = forge(self)
                self.w["check_runs"] = [forged]
                self.refuses("")  # alone it seals nothing
                self.w["check_runs"] = [forged, genuine, forged]
                code, outputs, _, err = self.go()
                self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), f"{label}: {err}")
                self.assertEqual(self.main_tip(), self.sha)
                self.git("update-ref", "refs/heads/main", self.base, cwd=self.bare)

    def test_a_forged_check_run_naming_another_run_whose_workflow_is_not_pivotal_is_ignored(self):
        self.world()
        self.w["runs"] = {OTHER: self.run_object(id=OTHER, path=".github/workflows/evil.yml"), RUN: self.run_object()}
        self.w["artifacts"] = self.artifacts(run=RUN)
        self.w["check_runs"] = [self.seal_run(run=OTHER, check_suite={"id": SUITE}), self.seal_run()]
        code, outputs, out, err = self.go()
        self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)
        self.assertEqual(self.main_tip(), self.sha)

    def test_a_seal_naming_a_run_of_another_workflow_path_alone_refuses(self):
        self.world()
        for path in (".github/workflows/evil.yml", ".github/workflows/Pivotal.yml", ".github/workflows/pivotal.yml ", ".github/workflows/pіvotal.yml",
                     ".github/workflows/pivotal.yaml", "pivotal.yml", None, 7):
            with self.subTest(path=path):
                self.w["runs"] = {RUN: self.run_object(path=path)}
                self.refuses("run_not_pivotal")

    def test_a_run_of_another_repository_or_id_is_no_seal(self):
        self.world()
        for change in ({"repository": {"full_name": "evil/fork"}}, {"repository": None}, {"id": RUN + 1}, {"id": str(RUN)}, {"id": float(RUN)}):
            with self.subTest(change=change):
                self.w["runs"] = {RUN: self.run_object(**change)}
                self.refuses("run_not_pivotal")
        self.w["runs"] = {RUN: fakegh.not_found()}
        self.refuses("no seal on")

    def test_artifacts_of_another_run_expired_duplicate_missing_or_oversize_are_no_confirmation(self):
        self.world()
        base = self.artifacts()
        for label, listing, word in (
            ("another run", self.artifacts(run=OTHER), "artifact_other_run"),
            ("expired", self.artifacts(expired=True), "artifact_expired"),
            ("expired as a string", self.artifacts(expired="false"), "artifact_other_run"),
            ("no land", [a for a in base if a["name"] != "land"], "artifact_missing"),
            ("a gate missing", [a for a in base if a["name"] != "gate-two"], "artifact_missing"),
            ("land twice", base + [base[0]], "artifact_missing"),
            ("a gate twice", base + [base[1]], "artifact_missing"),
            ("a run id that is a float", self.artifacts(run=float(RUN)), "artifact_other_run"),
            ("a land artifact over the cap", self.artifacts(size_in_bytes=assemble.MAX_BUNDLE_BYTES * 2), "artifact_size"),
            ("a size that is not a number", self.artifacts(size_in_bytes="9"), "artifact_size"),
            ("a negative size", self.artifacts(size_in_bytes=-1), "artifact_size"),
        ):
            with self.subTest(label=label):
                self.w["artifacts"] = listing
                self.refuses(word)
                if word in ("artifact_size",):
                    self.assertEqual(self.downloads(), [], "an artifact over the cap is not even downloaded")
        self.w["artifacts"] = [{**a, "name": a["name"] + "​"} for a in base]
        self.refuses("artifact_missing")

    def test_a_listing_that_is_truncated_not_paginated_or_odd_is_refused_not_trusted(self):
        self.world()
        runs = [self.seal_run()]
        for label, pages in (
            ("fewer items than total_count", [{"total_count": 2, "check_runs": runs}]),
            ("pages that disagree", [{"total_count": 1, "check_runs": runs}, {"total_count": 2, "check_runs": []}]),
            ("a bare object, not a list of pages", {"total_count": 1, "check_runs": runs}),
            ("no pages", []),
            ("a page without total_count", [{"check_runs": runs}]),
            ("a total_count that is a string", [{"total_count": "1", "check_runs": runs}]),
            ("a total_count that is a bool", [{"total_count": True, "check_runs": runs}]),
            ("check_runs that is not a list", [{"total_count": 1, "check_runs": {}}]),
            ("a page that is not an object", [[runs[0]]]),
            ("a listing as long as the cap", [{"total_count": 1000, "check_runs": runs * 1000}]),
        ):
            with self.subTest(label=label):
                self.w["check_pages"] = pages
                self.refuses("check_runs")
        self.w["check_pages"] = None
        self.w["artifact_pages"] = [{"total_count": 99, "artifacts": self.w["artifacts"]}]
        self.refuses("artifacts: the listing is truncated")

    def test_the_seal_is_found_on_a_later_page_and_the_listing_is_read_with_flags_that_exist(self):
        self.world()
        forged = self.seal_run(app={"slug": "evil"})
        self.w["check_pages"] = [{"total_count": 3, "check_runs": [forged, forged]}, {"total_count": 3, "check_runs": [self.seal_run()]}]
        code, _, _, err = self.go()
        self.assertEqual(code, 0, err)
        reads = [c["args"] for c in self.lgh.calls() if c["args"][:3] == ["api", "--paginate", "--slurp"]]
        self.assertIn(f"repos/{REPO}/commits/{self.sha}/check-runs?check_name=pivotal%2Fgate&filter=all&per_page=100", [r[3] for r in reads])
        self.assertTrue(all(len(r) == 4 for r in reads), "no other flag")

    def test_a_gate_that_does_not_confirm_the_commit_or_is_not_green_is_no_seal(self):
        self.world()
        directory = self.root / "badgates"
        for label, over in (("a red gate", {"check": "red", "green": False}), ("another sha", {"sha": "f" * 40}),
                            ("a dirty tree", {"clean": False, "green": False}), ("an empty check", {"check": "none", "green": False})):
            with self.subTest(label=label):
                shutil.rmtree(directory, ignore_errors=True)
                shutil.copytree(self.gates / "gate-two", directory)
                data = json.loads((directory / "gate.json").read_text())
                (directory / "gate.json").write_text(json.dumps({**data, **over}))
                self.w["gate_dirs"] = {"one": self.gates / "gate-one", "two": directory}
                self.refuses("gate_")

    def test_a_downloaded_artifact_that_is_a_link_a_directory_or_holds_more_than_it_should_is_refused(self):
        self.world()
        evil = self.root / "evil"
        for label, build in (
            ("land.json as a link", lambda d: (d.mkdir(), (d / "land.json").symlink_to(self.out / "land.json"))),
            ("land.json as a directory", lambda d: (d.mkdir(), (d / "land.json").mkdir())),
            ("an extra file", lambda d: (shutil.copytree(self.out, d), (d / "extra.txt").write_text("x"))),
            ("a fifo", lambda d: (shutil.copytree(self.out, d), (d / "pivotal.bundle").unlink(), os.mkfifo(d / "pivotal.bundle"))),
            ("an empty artifact", lambda d: d.mkdir()),
            ("land.json oversize", lambda d: (d.mkdir(), (d / "land.json").write_bytes(b" " * (assemble.MAX_LAND_BYTES + 1)))),
            ("land.json not json", lambda d: (d.mkdir(), (d / "land.json").write_text("{"))),
        ):
            with self.subTest(label=label):
                shutil.rmtree(evil, ignore_errors=True)
                build(evil)
                self.w["land_dir"] = evil
                self.refuses("no seal on")

    def test_a_gate_artifact_that_is_a_link_or_holds_another_file_is_refused(self):
        self.world()
        for label, build in (
            ("a link", lambda d: (d.mkdir(), (d / "gate.json").symlink_to(self.gates / "gate-two" / "gate.json"))),
            ("two files", lambda d: (shutil.copytree(self.gates / "gate-two", d), (d / "more").write_text("x"))),
            ("a directory", lambda d: (d.mkdir(), (d / "gate.json").mkdir())),
        ):
            with self.subTest(label=label):
                bad = self.root / "badgate"
                shutil.rmtree(bad, ignore_errors=True)
                build(bad)
                self.w["gate_dirs"] = {"one": self.gates / "gate-one", "two": bad}
                self.refuses("no seal on")

    def test_a_seal_for_a_land_json_of_another_issue_is_refused(self):
        self.world()
        other = self.root / "otherland"
        shutil.copytree(self.out, other)
        land_json = {**self.land, "issue": ISSUE + 1}
        land_json["slices"] = [{**x, "branch": x["branch"].replace(f"issue-{ISSUE}", f"issue-{ISSUE + 1}") if x["branch"] else x["branch"]} for x in land_json["slices"]]
        try:
            (other / "land.json").write_bytes(assemble.land_text(land_json))
        except assemble.LandError:
            self.skipTest("land.json of another issue is not even representable")
        self.w["land_dir"] = other
        self.refuses("no seal on")

    def test_the_pull_request_head_must_be_the_sealed_commit(self):
        self.world()
        # The pull request says its head is the first slice, which is sealed by nobody.
        self.w["pr"] = self.pr_json(head={"ref": STACK, "sha": self.heads_["one"], "repo": {"full_name": REPO}})
        self.refuses("no pivotal/gate seal on")
        # The seal is on the head the pull request names, but the stack branch has since moved elsewhere.
        self.w["pr"] = self.pr_json()
        self.git("update-ref", f"refs/heads/{STACK}", self.heads_["one"], cwd=self.bare)
        self.refuses("not at the head land.json names")

    def test_a_stack_branch_with_a_commit_land_json_never_named_is_refused(self):
        self.world()
        self.commit({"smuggled.txt": "x\n"})
        smuggled = self.git("rev-parse", "HEAD")
        self.git("push", "-q", "-f", str(self.bare), f"{smuggled}:refs/heads/{STACK}")
        self.git("reset", "-q", "--hard", self.base)
        self.w["pr"] = self.pr_json(head={"ref": STACK, "sha": smuggled, "repo": {"full_name": REPO}})
        self.refuses("no pivotal/gate seal on")

    def test_a_red_gate_of_an_earlier_slice_is_no_seal_for_a_later_head(self):
        self.world()
        directory = self.root / "redone"
        shutil.copytree(self.gates / "gate-one", directory)
        data = json.loads((directory / "gate.json").read_text())
        (directory / "gate.json").write_text(json.dumps({**data, "check": "red", "green": False}))
        self.w["gate_dirs"] = {"one": directory, "two": self.gates / "gate-two"}
        self.refuses("gate_not_green")

    def test_a_lookalike_of_the_seal_in_the_same_run_and_suite_listed_first_cannot_shadow_the_genuine_one(self):
        self.world()
        lookalike = self.seal_run(summary="land_sha256: " + "0" * 64 + "\n")
        self.w["check_runs"] = [lookalike, self.seal_run()]
        code, outputs, _, err = self.go()
        self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)

    def test_the_seal_is_one_candidate_among_several_and_the_first_that_verifies_wins(self):
        self.world()
        self.w["runs"] = {OTHER: fakegh.not_found(), RUN: self.run_object()}
        self.w["check_runs"] = [self.seal_run(run=OTHER), self.seal_run(run=RUN)]
        code, outputs, _, err = self.go()
        self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)

    def test_a_check_run_outside_the_app_suite_for_the_sealed_commit_is_refused_before_any_download(self):
        """Measured 2026-11-14: the seal's check run sits in the github-actions app's suite for m. A suite of another app, of
        another head SHA, or one GitHub does not answer for, is refused before `gh run download`: nothing of the run is fetched."""
        self.world()
        genuine = self.seal_run()
        suite_id = genuine["check_suite"]["id"]
        for label, answer in (
            ("another app", {"app": {"slug": "someone-else", "id": 1}, "head_sha": self.sha}),
            ("another head", {"app": {"slug": "github-actions", "id": 15368}, "head_sha": "f" * 40}),
            ("no answer", None),
        ):
            with self.subTest(suite=label):
                self.w["suites"] = {} if answer is None else {suite_id: answer}
                self.w["check_runs"] = [genuine]
                self.refuses("no seal on")
                self.assertEqual(self.downloads(), [], "no download for a seal whose suite does not check out")

    def test_a_lookalike_whose_suite_is_not_answered_cannot_block_the_genuine_seal(self):
        """A check run of the seal's name, sha and run id, naming a check suite GitHub does not answer for, is refused alone:
        the genuine check run beside it still lands. A writer's workflow with `checks: write` could create it."""
        self.world()
        self.w["check_runs"] = [self.seal_run(check_suite={"id": SUITE + 1}), self.seal_run()]
        code, outputs, _, err = self.go()
        self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)

    def test_each_check_suite_is_read_once_through_the_one_client_and_a_bad_id_is_not_asked_for(self):
        self.world()
        genuine = self.seal_run()
        twin = self.seal_run(summary="land_sha256: " + "0" * 64 + "\n")
        self.w["check_runs"] = [genuine, twin, self.seal_run(check_suite={"id": True})]
        code, outputs, _, err = self.go()
        self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)
        asked = [c["args"] for c in self.lgh.calls() if "check-suites" in " ".join(c["args"])]
        self.assertEqual(asked, [["api", f"repos/{REPO}/check-suites/{genuine['check_suite']['id']}"]])

    def test_the_run_own_suite_is_not_compared_with_the_seals_suite(self):
        """Measured 2026-11-14: the seal's suite is the app's, not the run's (118176197200 against 118175197685). Whatever the run
        reports as its own suite, the seal in the app's suite for m lands."""
        self.world()
        absent = self.run_object()
        del absent["check_suite_id"]
        for run in (self.run_object(check_suite_id=SUITE + 5), absent):
            with self.subTest(run=sorted(run)):
                self.w["runs"] = {RUN: run}
                code, outputs, _, err = self.go()
                self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)
                self.git("update-ref", "refs/heads/main", self.base, cwd=self.bare)

    def test_a_land_json_whose_hash_the_seal_does_not_claim_is_land_differs_before_it_is_read(self):
        """verify_candidate hashes land.json and compares it with the seal's claim BEFORE it parses it (F6). seal.verify
        compares the hash too, so a valid edit is caught there as well; a malformed edit is caught only by the check here, which
        is why it is the case that pins the order: without the check it would be land_invalid."""
        self.world()
        edited = self.root / "edited-land"
        for label, data in (
            ("valid, other bytes", assemble.land_text({**self.land, "baseline": "red"})),
            ("malformed", b"{"),
        ):
            with self.subTest(label):
                shutil.rmtree(edited, ignore_errors=True)
                shutil.copytree(self.out, edited)
                (edited / "land.json").write_bytes(data)
                self.w["land_dir"] = edited
                err = self.refuses("land_differs")
                self.assertNotIn("land_invalid", err)

    def test_a_run_that_is_not_pivotal_is_refused_by_its_word_before_any_artifact_is_listed_or_downloaded(self):
        self.world()
        for label, run in (
            ("another workflow", self.run_object(path=".github/workflows/evil.yml")),
            ("another repository", self.run_object(repository={"full_name": "evil/fork"})),
            ("the id of another run", self.run_object(id=OTHER)),
        ):
            with self.subTest(label):
                self.w["runs"] = {RUN: run}
                self.refuses("run_not_pivotal")
                self.assertEqual(self.downloads(), [], "no download for a run whose identity was not checked")
                self.assertEqual([c for c in self.lgh.calls() if "artifacts" in " ".join(c["args"])], [], "not even listed")


OTHER = 999


class GhEnvTest(unittest.TestCase):
    """gh_env, the one environment of every gh call (F2, F5): exactly these keys, and nothing copied from the step."""

    EXPECTED = {
        "PATH": "/usr/bin:/bin", "HOME": "/fixed/home", "GH_CONFIG_DIR": "/fixed/" + "home/gh", "GH_TOKEN": "tok",
        "GH_REPO": "owner/repo", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1",
    }

    def settings(self, server: str = "https://github.com") -> SimpleNamespace:
        return SimpleNamespace(repo="owner/repo", server=server, token="tok", gh="gh")

    def test_the_environment_is_exactly_the_fixed_one(self):
        self.assertEqual(hub.gh_env(self.settings(), Path("/fixed/home")), self.EXPECTED)

    def test_nothing_of_the_step_environment_is_copied(self):
        step = {"GITHUB_TOKEN": "leak", "ACTIONS_RUNTIME_TOKEN": "leak", "PATH": "/evil", "SECRET_KEY": "leak", "HOME": "/root"}
        with mock.patch.dict(os.environ, step):
            env = hub.gh_env(self.settings(), Path("/fixed/home"))
        self.assertEqual(env, self.EXPECTED)

    def test_a_ghes_server_names_its_host_and_github_com_does_not(self):
        self.assertEqual(hub.gh_env(self.settings("https://ghe.example.com"), Path("/fixed/home")),
                         {**self.EXPECTED, "GH_HOST": "ghe.example.com"})
        self.assertNotIn("GH_HOST", hub.gh_env(self.settings(), Path("/fixed/home")))


class ArtifactTest(LandCase):
    """The artifact rules (F9, R3 to R5): what is listed, what is downloaded, and the timeout only the downloads get."""

    def test_f9_the_land_artifact_is_bounded_well_below_the_bundle_cap_and_refused_before_the_download(self):
        self.assertLess(hub.LAND_ARTIFACT_BYTES, assemble.MAX_BUNDLE_BYTES)
        self.world()
        self.w["artifacts"] = self.artifacts("land", *(f"gate-{i}" for i in self.land["positions"]))
        self.w["artifacts"][0]["size_in_bytes"] = hub.LAND_ARTIFACT_BYTES + 1
        self.refuses("artifact_size")
        self.assertEqual(self.downloads(), [])
        self.w["artifacts"][0]["size_in_bytes"] = hub.LAND_ARTIFACT_BYTES
        code, outputs, _, err = self.go()
        self.assertEqual((code, outputs["land_outcome"]), (0, "landed"), err)

    def test_r3_a_foreign_run_is_not_downloaded_from(self):
        self.world()
        for label, run in (
            ("another workflow", self.run_object(id=OTHER, path=".github/workflows/evil.yml")),
            ("another repository", self.run_object(id=OTHER, repository={"full_name": "evil/fork"})),
            ("a feature branch", self.run_object(id=OTHER, head_branch="feature-forged")),
        ):
            with self.subTest(label):
                self.w["runs"] = {OTHER: run}
                self.w["artifacts"] = self.artifacts(run=OTHER)
                self.w["check_runs"] = [self.seal_run(run=OTHER, check_suite={"id": SUITE})]
                self.refuses("no seal on")
                self.assertEqual(self.downloads(), [], "no `gh run download` for a run whose identity was not checked")
                self.assertEqual([c for c in self.lgh.calls() if "artifacts" in " ".join(c["args"])], [], "not even listed")

    def test_r4_an_expired_artifact_has_its_own_word_and_is_not_downloaded(self):
        self.world()
        self.w["artifacts"] = self.artifacts(expired=True)
        self.refuses("artifact_expired")
        self.assertEqual(self.downloads(), [])
        self.assertEqual(hub.ARTIFACT_RETENTION_DAYS, 7)
        self.assertIn("retention-days: 7", (LAND_YML.parent / "factory.yml").read_text())

    def test_r5_only_the_artifact_downloads_get_the_long_timeout(self):
        self.world()
        seen = []
        original = subprocess.run

        def spy(argv, *args, **kwargs):
            seen.append((argv[1:3], kwargs.get("timeout")))
            return original(argv, *args, **kwargs)

        with mock.patch.object(job.subprocess, "run", spy):
            code, _, _, err = self.go()
        self.assertEqual(code, 0, err)
        downloads = [t for a, t in seen if a == ["run", "download"]]
        others = {t for a, t in seen if a != ["run", "download"] and a[:1] == ["api"]}
        self.assertEqual(len(downloads), 3, "land and two gates")
        self.assertEqual(set(downloads), {hub.DOWNLOAD_TIMEOUT_SECONDS})
        self.assertGreater(hub.DOWNLOAD_TIMEOUT_SECONDS, job.GH_TIMEOUT_SECONDS)
        self.assertIn(job.GH_TIMEOUT_SECONDS, others)
        self.assertLess(max(others), hub.DOWNLOAD_TIMEOUT_SECONDS, "an API call keeps a short timeout")
