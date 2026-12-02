"""The re-gate replay: engine/regate.py against real git.

Every test builds its own repository and runs the job in-process; the only program it may start is /usr/bin/git. No test
reaches GitHub or a model. The scenarios are the ones the contract names: an unrelated commit on the base replays the stack
unchanged; a commit that conflicts is refused; a slice whose replayed diff text differs is refused (never sealed).
"""

import contextlib
import hashlib
import io
import subprocess
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

import nolive  # noqa: F401  (no test sweeps the live /proc)
from engine import assemble, job, regate
from engine.assemble import Git
from engine.job import JobError

ISSUE = 7
STACK = "pivotal/issue-7/stack"
STACK_BRANCH = f"refs/heads/{STACK}"
LINES = "a\nb\nc\nd\ne\nf\ng\n"


def clean_git_env(home: Path) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin", "HOME": str(home), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "Dev", "GIT_COMMITTER_EMAIL": "dev@example.com",
    }


class RegateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.source = self.root / "source"
        self.source.mkdir()
        self.repo_dir = self.root / "checkout"
        self.repo_dir.mkdir()
        self.git("init", "-q", "-b", "main", cwd=self.source)
        self.n_runs = 0

    # --- fixtures

    def git(self, *args: str, cwd: Path | None = None, env: dict | None = None) -> str:
        done = subprocess.run(
            ["/usr/bin/git", *args], cwd=cwd or self.source,
            env={**clean_git_env(self.home), **(env or {})}, capture_output=True, check=True,
        )
        return done.stdout.decode().strip()

    def plumbing(self, *args: str, input: bytes | None = None) -> str:
        done = subprocess.run(["/usr/bin/git", *args], cwd=self.source, input=input,
                              env={**clean_git_env(self.home)}, capture_output=True, check=True)
        return done.stdout.decode().strip()

    def commit(self, files: dict[str, str | None], message: str) -> str:
        for name, text in files.items():
            path = self.source / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def stack(self, *commits: dict[str, str | None]) -> str:
        """Build the stack branch on the old base, one commit per dict; returns the sealed sha."""
        self.git("checkout", "-q", "-b", "pivotal/issue-7/stack")
        for files in commits:
            self.commit(files, "stack")
        sealed = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        return sealed

    def new_base(self, files: dict[str, str | None]) -> str:
        """Advance main by one commit (the moved base)."""
        return self.commit(files, "unrelated")

    def seal_land(self, base: str, tip: str, target: str = "") -> Path:
        """The sealed run's ``land`` artifact, written by assemble's own writer: one candidate per commit of base..tip, each
        its own head, and the bundle of the stack branch AT ``tip`` (the branch is moved there for the bundle and put back). The
        real run's candidates are exactly this shape (one commit each, on the stack branch)."""
        commits = self.git("rev-list", "--reverse", f"{base}..{tip}").split()
        ids = [f"s{n}" for n in range(1, len(commits) + 1)]
        entries = [{
            "id": slice_id, "outcome": "candidate", "reason": "green", "candidate": True, "branch": STACK,
            "head": commit, "commits": [commit], "built_by": "", "gate": "green", "fell_back": [], "score": None,
            "target": target, "reviewed_by": "",
        } for slice_id, commit in zip(ids, commits)]
        self.n_runs += 1
        out = self.root / f"sealed{self.n_runs}"
        saved = self.git("rev-parse", STACK_BRANCH)
        self.git("update-ref", STACK_BRANCH, tip)
        try:
            with contextlib.redirect_stdout(io.StringIO()):  # write_land prints one line per slice
                assemble.write_land(Git(self.source, base), out, issue=ISSUE, base=base, baseline="green", pin="",
                                    slices=entries, positions=ids, branches=[STACK])
        finally:
            self.git("update-ref", STACK_BRANCH, saved)
        return out

    def run_job(self, **over) -> tuple[int, dict[str, str], str]:
        """One run of the replay. The sealed run's land is made for ``seal_tip`` (default: the dispatch's sealed sha) on
        ``old_base``, unless ``land`` names a directory; ``fetch`` is FETCH_OUTCOME (default success); ``seal_target`` puts a
        score target on the sealed candidates. REPO_DIR is a full mirror of the source, which holds both bases."""
        self.n_runs += 1
        run = self.root / f"run{self.n_runs}"
        run.mkdir()
        sealed, old_base, new_base = over.pop("sealed"), over.pop("old_base"), over.pop("new_base")
        seal_tip = over.pop("seal_tip", sealed)
        seal_target = over.pop("seal_target", "")
        land_base = over.pop("land_base", old_base)  # the base the sealed land was made on (the stack's own, in a real run)
        land = over.pop("land", None)
        if land is None:
            land = self.seal_land(land_base, seal_tip, seal_target)
        mirror = run / "checkout"
        self.git("clone", "-q", "--mirror", str(self.source), str(mirror), cwd=self.root)
        env = {
            "ISSUE": str(ISSUE), "BASE_SHA": new_base, "SEALED_SHA": sealed, "OLD_BASE_SHA": old_base, "BRANCH": STACK_BRANCH,
            "REPO_DIR": str(mirror), "LAND_DIR": str(land), "FETCH_OUTCOME": over.pop("fetch", "success"),
            "WORK_DIR": str(run / "work"), "OUT_DIR": str(run / "out"), "LAND_OUT_DIR": str(run / "land"),
            "GITHUB_OUTPUT": str(run / "output"),
        }
        env.update(over)
        Path(env["GITHUB_OUTPUT"]).write_text("")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = regate.main(["run"], env)
        outputs = dict(line.split("=", 1) for line in Path(env["GITHUB_OUTPUT"]).read_text().splitlines())
        self.last_env = env
        return code, outputs, out.getvalue() + err.getvalue()


class UnchangedTest(RegateCase):
    def test_an_unrelated_commit_on_the_base_replays_the_stack_unchanged(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "someone else's work\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)
        self.assertEqual(outputs["replayed"], "true")
        self.assertEqual(len(outputs["head"]), 40)
        # The new head holds both the stack's change and the base's, on the new base.
        work = Path(self.last_env["WORK_DIR"]) / "repo"
        self.assertEqual(self.git("show", f"{outputs['head']}:f.txt", cwd=work), LINES.replace("f\n", "F\n").strip())
        self.assertEqual(self.git("show", f"{outputs['head']}:g.txt", cwd=work), "someone else's work")

    def test_the_new_head_is_the_new_base_plus_the_stack(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("a\n", "A\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, _ = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0)
        work = Path(self.last_env["WORK_DIR"]) / "repo"
        # The replayed head has the new base as its ancestor and only the stack's commit on top of it.
        chain = self.git("rev-list", "--count", f"{new_base}..{outputs['head']}", cwd=work)
        self.assertEqual(chain, "1")

    def test_an_unchanged_replay_writes_a_regate_artifact_that_names_the_head_and_binds_the_shas(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual(artifact["outcome"], regate.UNCHANGED)
        self.assertEqual(artifact["head"], outputs["head"])
        self.assertEqual(artifact["first_changed"], 0)
        self.assertEqual(artifact["issue"], ISSUE)
        self.assertEqual(artifact["base_sha"], new_base)
        self.assertEqual(artifact["sealed_sha"], sealed)
        self.assertEqual(artifact["old_base_sha"], old_base)
        self.assertEqual(artifact["branch"], STACK_BRANCH)
        # The bytes on disk are exactly regate_text of the parsed artifact (canonical, ASCII).
        raw = (Path(self.last_env["OUT_DIR"]) / regate.REGATE).read_bytes()
        self.assertEqual(raw, regate.regate_text(artifact))

    def test_a_changed_patch_writes_a_refusal_artifact_and_still_fails(self):
        old_base = self.commit({"f.txt": "base\n"}, "base")
        sealed = self.stack({"f.txt": "base\n1\n"}, {"f.txt": "base\n2\n"})
        new_base = self.new_base({"f.txt": "base\n1\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs.get("published"), "true")
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual(artifact["outcome"], "changed")
        self.assertTrue(artifact["head"])  # the replayed head is named, but the patch differs
        self.assertEqual(artifact["first_changed"], 1)

    def test_a_conflict_writes_a_refusal_artifact_with_no_head_and_still_fails(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"f.txt": LINES.replace("f\n", "X\n")})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual(artifact["outcome"], "conflict")
        self.assertEqual(artifact["head"], "")
        self.assertEqual(artifact["first_changed"], 0)

    def test_an_unchanged_replay_writes_a_land_artifact_that_assemble_reads_and_checks(self):
        """The land artifact of the replayed stack is assemble's own land.json on the new base: it passes read_land, its
        bundle passes check_bundle against the new base, each candidate's head is its replayed commit with commits [head],
        every other key is the sealed land's, and the job outputs name it. Mutant: keep the sealed commits in the new land:
        the commits differ from [head] and this test is red."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")}, {"g.txt": "two\n"})
        new_base = self.new_base({"h.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        land_dir = Path(self.last_env["LAND_OUT_DIR"])
        sealed_land = assemble.read_land(Path(self.last_env["LAND_DIR"]) / assemble.LAND)
        landed = assemble.read_land(land_dir / assemble.LAND)
        assemble.check_bundle(landed, land_dir / assemble.BUNDLE)
        self.assertEqual(landed["base_sha"], new_base)
        self.assertEqual(landed["positions"], sealed_land["positions"])
        for key in assemble.LAND_KEYS - {"base_sha", "bundle", "slices"}:
            self.assertEqual(landed[key], sealed_land[key], key)
        candidates = [s for s in landed["slices"] if s["outcome"] == "candidate"]
        self.assertEqual(len(candidates), 2)
        self.assertEqual([s["commits"] for s in candidates], [[s["head"]] for s in candidates])
        self.assertEqual(candidates[-1]["head"], outputs["head"])
        self.assertEqual(outputs["positions"], "s1,s2")
        self.assertEqual(outputs["gate_matrix"], '["s1","s2"]')
        self.assertEqual((outputs["has_stack"], outputs["assembled"], outputs["base_sha"]), ("true", "true", new_base))
        self.assertEqual(outputs["land_sha256"], hashlib.sha256((land_dir / assemble.LAND).read_bytes()).hexdigest())

    def test_a_land_artifact_is_written_only_when_check_stack_is_ok(self):
        """check_stack refuses a candidate that carries a score target (scored): the replay itself is unchanged, but the
        replayed stack is not the sealed one, so no land artifact is written and regate.json names the refusal. Mutant: write
        the land whatever check_stack says: the land directory exists, the job succeeds, and this test is red."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base, seal_target="0.5")
        self.assertNotEqual(code, 0, log)
        self.assertEqual((outputs["outcome"], outputs["published"], outputs["replayed"], outputs["head"]),
                         ("scored", "true", "false", ""))
        self.assertEqual(regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)["outcome"], "scored")
        self.assertFalse(Path(self.last_env["LAND_OUT_DIR"]).exists())
        self.assertNotIn("land_sha256", outputs)


class FetchSettingsTest(unittest.TestCase):
    """The fetch step is the one step that holds GH_TOKEN. Its inputs are read and refused before anything is downloaded;
    these are the refusals that need no network (the download itself is the sandbox's, test_sandbox)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def env(self, **over) -> dict:
        base = {"GH_REPO": "owner/repo", "SEALED_RUN": "7001", "GH_TOKEN": "t" * 20,
                "GITHUB_SERVER_URL": "https://github.com", "LAND_DIR": str(self.root / "land"),
                "WORK_DIR": str(self.root / "work")}
        base.update(over)
        return {k: v for k, v in base.items() if v is not None}

    def test_the_valid_inputs_are_read_as_given(self):
        f = regate.read_fetch(self.env())
        self.assertEqual((f.repo, f.run_id, f.server, f.gh), ("owner/repo", 7001, "https://github.com", "gh"))
        self.assertEqual(f.token, "t" * 20)
        self.assertEqual(f.land_dir, self.root / "land")

    def test_a_missing_or_unprintable_token_is_refused(self):
        for token in ("", "a b", "x" * 4097):
            with self.subTest(token=len(token)), self.assertRaises(JobError):
                regate.read_fetch(self.env(GH_TOKEN=token))

    def test_the_sealed_run_is_a_run_id_of_digits_and_not_zero(self):
        for run in ("", "0", "abc", "-7", "07"):
            with self.subTest(run=run), self.assertRaises(JobError):
                regate.read_fetch(self.env(SEALED_RUN=run))

    def test_the_repo_is_owner_and_name(self):
        with self.assertRaises(JobError):
            regate.read_fetch(self.env(GH_REPO="owner"))

    def test_the_land_dir_and_the_work_dir_are_absolute_and_new(self):
        (self.root / "exists").mkdir()
        for name, value in (("LAND_DIR", "relative/land"), ("WORK_DIR", "relative/work"),
                            ("LAND_DIR", str(self.root / "exists")), ("WORK_DIR", str(self.root / "exists"))):
            with self.subTest(name=name, value=value), self.assertRaises(JobError):
                regate.read_fetch(self.env(**{name: value}))

    def test_the_server_is_an_https_url_and_piv_gh_names_a_program_called_gh(self):
        with self.assertRaises(JobError):
            regate.read_fetch(self.env(GITHUB_SERVER_URL="http://github.example"))
        with self.assertRaises(JobError):
            regate.read_fetch(self.env(PIV_GH="/bin/sh"))
        self.assertEqual(regate.read_fetch(self.env(PIV_GH="/usr/bin/gh")).gh, "/usr/bin/gh")


class AcceptanceTest(RegateCase):
    """The contract's acceptance cases, each one real git (engine/regate.py normalized_diff and decide)."""

    def test_an_unrelated_commit_higher_in_the_same_file_shifts_the_offsets_and_is_unchanged(self):
        """A base commit that adds a line above the stack's change moves every hunk header's start number, but the diff
        text is otherwise the same: the blob ids and the start numbers are normalized, so the slice is unchanged."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"f.txt": LINES.replace("a\n", "a\nz\n")})  # a line inserted above the change
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)
        # The two headers really differ, so the test is about the start numbers and not about identical text.
        sealed_header = self.git("diff", old_base, sealed).splitlines()
        replayed = Path(self.last_env["WORK_DIR"]) / "repo"
        replayed_header = self.git("diff", new_base, outputs["head"], cwd=replayed).splitlines()
        self.assertNotEqual([l for l in sealed_header if l.startswith("@@")],
                            [l for l in replayed_header if l.startswith("@@")])

    def test_a_base_change_inside_the_context_of_a_hunk_is_changed(self):
        """The base edits line f, two lines below the stack's change to d, so it sits in the hunk's context. The 3-way
        merge is clean (one unchanged line lies between the two edits), but the replayed context text differs."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("d\n", "D\n")})
        new_base = self.new_base({"f.txt": LINES.replace("f\n", "F\n")})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.CHANGED)
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual(artifact["first_changed"], 1)

    def test_an_indentation_only_difference_is_changed(self):
        """The base indents a context line of the stack's hunk. Only the indentation differs, and that is a difference."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("d\n", "D\n")})
        new_base = self.new_base({"f.txt": LINES.replace("f\n", "  f\n")})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.CHANGED)

    def test_a_one_line_hunk_with_no_count_is_unchanged(self):
        """A one-line file's change has the header `@@ -1 +1 @@`, with no count. The base changes another file, so the
        header is the same and the slice is unchanged. (A count-less header cannot discriminate a mutant that requires the
        count: the test keeps the one-line hunk covered, nothing more.)"""
        old_base = self.commit({"one.txt": "x\n"}, "base")
        sealed = self.stack({"one.txt": "y\n"})
        self.assertIn("@@ -1 +1 @@", self.git("diff", old_base, sealed).splitlines())
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)

    def test_a_new_file_is_compared_and_unchanged_when_the_base_does_not_touch_it(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"new.txt": "one\n"})
        self.assertIn("new file mode 100644", self.git("diff", old_base, sealed))
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)

    def test_a_deleted_file_is_compared_and_unchanged_when_the_base_does_not_touch_it(self):
        old_base = self.commit({"f.txt": LINES, "gone.txt": "bye\n"}, "base")
        sealed = self.stack({"gone.txt": None})
        self.assertIn("deleted file mode 100644", self.git("diff", old_base, sealed))
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)

    def test_a_mode_only_change_is_compared_and_unchanged_when_the_base_does_not_touch_it(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        self.git("checkout", "-q", "-b", "pivotal/issue-7/stack")
        (self.source / "f.txt").chmod(0o755)
        self.git("add", "-A")
        self.git("commit", "-qm", "mode only")
        sealed = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.assertIn("new mode 100755", self.git("diff", old_base, sealed))
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)

    def test_a_missing_no_newline_marker_is_changed(self):
        """The sealed slice ends its last line without a newline, so its diff has the marker. The base adds the final
        newline, one line away from the change, so the replayed diff has no marker: the only difference is the marker."""
        old_base = self.commit({"f.txt": "a\nb\nc"}, "base")
        sealed = self.stack({"f.txt": "A\nb\nc"})
        self.assertIn("\\ No newline at end of file", self.git("diff", old_base, sealed))
        new_base = self.new_base({"f.txt": "a\nb\nc\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.CHANGED)

    def test_a_binary_literal_is_compared_and_unchanged_when_the_base_does_not_touch_it(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        self.git("checkout", "-q", "-b", "pivotal/issue-7/stack")
        (self.source / "blob.bin").write_bytes(bytes(range(256)) * 4)
        self.git("add", "-A")
        self.git("commit", "-qm", "binary")
        sealed = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.assertIn("GIT binary patch", self.git("diff", "--binary", old_base, sealed))
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], regate.UNCHANGED)

    def test_a_two_slice_stack_where_only_slice_two_differs_names_slice_two(self):
        """Slice 1 changes g.txt, which the base does not touch, so it is unchanged. Slice 2 changes f.txt's d, and the base
        edits f's line f inside that hunk's context: slice 2 is first_changed, 2."""
        old_base = self.commit({"f.txt": LINES, "g.txt": "one\n"}, "base")
        sealed = self.stack({"g.txt": "ONE\n"}, {"f.txt": LINES.replace("d\n", "D\n")})
        new_base = self.new_base({"f.txt": LINES.replace("f\n", "F\n")})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual(artifact["outcome"], regate.CHANGED)
        self.assertEqual(artifact["first_changed"], 2)

    def test_a_conflict_is_a_regate_error_whose_outcome_is_conflict(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"f.txt": LINES.replace("f\n", "X\n")})
        git = self.fetched_git(old_base, sealed, new_base)
        with self.assertRaises(regate.RegateError) as caught:
            regate.decide(git, old_base, sealed, new_base, regate.base_time(git, new_base))
        self.assertEqual(caught.exception.outcome, "conflict")

    def fetched_git(self, *shas: str):
        """A scratch Git (engine/assemble.py) holding every sha, fetched from the source."""
        from engine.assemble import Git
        work = self.root / f"scratch{len(shas)}-{self.n_runs}"
        self.n_runs += 1
        work.mkdir()
        git = Git(work, shas[-1])
        git.init()
        for sha in shas:
            git.run("fetch", "-q", "--no-tags", str(self.source), sha)
        return git


class ChangedTest(RegateCase):
    def test_a_changed_patch_is_refused_and_never_sealed(self):
        """The new base already made the stack's first change, so the first slice's replayed diff text is empty and differs
        from the sealed one. The job fails and writes no `unchanged`; no seal can be made from it."""
        old_base = self.commit({"f.txt": "base\n"}, "base")
        sealed = self.stack({"f.txt": "base\n1\n"}, {"f.txt": "base\n2\n"})
        new_base = self.new_base({"f.txt": "base\n1\n"})  # the same first change, made independently
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], "changed")
        self.assertEqual(outputs["replayed"], "false")
        self.assertIn("differs from the sealed stack", log)

    def test_a_conflicting_change_is_refused_and_never_sealed(self):
        """A commit that does not apply on the new base is a refusal, never a merge: the job fails with `conflict`."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"f.txt": LINES.replace("f\n", "X\n")})  # the same line changed
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], "conflict")
        self.assertEqual(outputs["replayed"], "false")


class RefusalTest(RegateCase):
    def test_a_bundle_whose_stack_is_not_the_sealed_sha_is_bundle_mismatch(self):
        """The sealed run's land and bundle agree with each other, and name a stack one commit longer than the dispatch's
        SEALED_SHA. The stack the bundle holds is not the sealed one, so the replay refuses it. Mutant: skip the bundle-head
        check in _fetch, and the replay runs on the longer stack: this test is red."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        self.git("checkout", "-q", "pivotal/issue-7/stack")
        later = self.commit({"f.txt": LINES.replace("f\n", "FF\n")}, "later")
        self.git("checkout", "-q", "main")
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base, seal_tip=later)
        self.assertNotEqual(code, 0, log)
        self.assertEqual((outputs["outcome"], outputs["published"], outputs["replayed"], outputs["head"]),
                         ("bundle_mismatch", "true", "false", ""))
        self.assertEqual(regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)["outcome"], "bundle_mismatch")

    def test_an_old_base_that_is_not_the_sealed_lands_base_is_sealed_mismatch(self):
        """OLD_BASE_SHA names the moved base, not the base the sealed stack was gated on (the land's base_sha, which is the
        stack's own parent). A bundle-consistent land cannot name another base, so the dispatch and the land disagree: refused
        as sealed_mismatch before any replay."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=new_base, sealed=sealed, new_base=new_base, land_base=old_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual((outputs["outcome"], outputs["head"]), ("sealed_mismatch", ""))

    def test_a_rewritten_base_that_no_longer_holds_the_old_base_is_bad_input(self):
        """The base's history was rewritten: the new base is a root commit that does not descend from OLD_BASE_SHA. The replay
        refuses it as bad_input and names the relation, never unchanged."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        rewritten = self.plumbing("commit-tree", self.git("rev-parse", "HEAD^{tree}"), "-m", "rewritten history")
        self.git("update-ref", "refs/heads/main", rewritten)
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=rewritten)
        self.assertNotEqual(code, 0, log)
        self.assertEqual((outputs["outcome"], outputs["head"]), ("bad_input", ""))
        self.assertIn("OLD_BASE_SHA is not an ancestor of BASE_SHA", log)

    def test_a_missing_sealed_sha_is_bundle_mismatch(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed="f" * 40, new_base=new_base, seal_tip=sealed)
        self.assertNotEqual(code, 0)
        self.assertEqual(outputs["outcome"], "bundle_mismatch")

    def test_an_unset_land_dir_is_refused_before_any_write(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, _, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base, LAND_DIR="")
        self.assertNotEqual(code, 0)
        self.assertIn("LAND_DIR", log)
        self.assertFalse(Path(self.last_env["OUT_DIR"]).exists(), "no regate.json before the input is read")

    def test_a_fetch_that_failed_writes_download_failed_and_the_outputs(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base, fetch="failure")
        self.assertNotEqual(code, 0)
        self.assertEqual((outputs["outcome"], outputs["published"], outputs["replayed"], outputs["head"]),
                         ("download_failed", "true", "false", ""))
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual((artifact["outcome"], artifact["head"]), ("download_failed", ""))

    def test_a_sealed_land_that_is_not_a_land_is_sealed_invalid(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        bad = self.root / "bad-land"
        bad.mkdir()
        (bad / "land.json").write_text('{"version": 3}')
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base, land=bad)
        self.assertNotEqual(code, 0)
        self.assertEqual(outputs["outcome"], "sealed_invalid")

    def test_the_replayed_land_names_the_dispatchs_base_or_is_internal(self):
        """check_stack trusts the replayed land's base as the replayed base, so the job refuses one that is not BASE_SHA. The
        wrong base here is the sealed base. Mutant: drop the guard, and check_stack refuses the land as bad_input instead: red."""
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        real = regate.replayed_land

        def sealed_base(old, base, commits):
            return real(old, old["base_sha"], commits)

        with mock.patch.object(regate, "replayed_land", sealed_base):
            code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], "internal")
        self.assertFalse((Path(self.last_env["LAND_OUT_DIR"])).exists(), "no land artifact for a land that is not BASE_SHA's")

    def test_an_old_base_that_is_the_stacks_first_slice_is_refused_and_never_unchanged(self):
        """OLD_BASE_SHA names the stack's first slice. The parent of the second slice is that slice, so the parent check
        alone would pass; the new base does not contain the first slice, so the replay must refuse (bad_input)."""
        self.commit({"f.txt": LINES}, "base")
        first = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        self.git("checkout", "-q", "pivotal/issue-7/stack")
        self.commit({"g.txt": "second\n"}, "second slice")
        sealed = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        new_base = self.new_base({"h.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=first, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], "bad_input")
        self.assertEqual(outputs["head"], "")
        self.assertIn("OLD_BASE_SHA is not an ancestor of BASE_SHA", log)

    def test_a_stack_with_a_merge_commit_is_refused_as_bad_input(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        self.git("checkout", "-q", "-b", "pivotal/issue-7/stack")
        self.commit({"f.txt": LINES.replace("f\n", "F\n")}, "slice one")
        self.git("checkout", "-q", "-b", "side", old_base)
        self.commit({"side.txt": "side\n"}, "side")
        self.git("checkout", "-q", "pivotal/issue-7/stack")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "side")
        sealed = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual(outputs["outcome"], "bad_input")
        self.assertEqual(outputs["head"], "")

    def test_a_workflow_file_stack_writes_a_workflow_change_artifact_and_the_outputs(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({".github/workflows/pivotal.yml": "name: x\n"})
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual((outputs["outcome"], outputs["published"], outputs["replayed"], outputs["head"]),
                         ("workflow_change", "true", "false", ""))
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual((artifact["outcome"], artifact["head"], artifact["first_changed"]),
                         ("workflow_change", "", 0))

    def test_an_unsafe_path_stack_writes_a_bad_input_artifact_and_the_outputs(self):
        """A file named `.git` at the root: git records it (mktree) and apply reads it, but assemble's unsafe_path refuses
        it, so the replay refuses it as bad_input and still writes the artifact."""
        old_base = self.commit({"f.txt": LINES}, "base")
        blob = self.plumbing("hash-object", "-w", "--stdin", input=b"hi\n")
        listing = self.git("ls-tree", "HEAD")
        tree = self.plumbing("mktree", input=f"{listing}\n100644 blob {blob}\t.git\n".encode())
        sealed = self.plumbing("commit-tree", tree, "-p", old_base, "-m", "unsafe")
        self.git("branch", "pivotal/issue-7/stack", sealed)
        new_base = self.new_base({"g.txt": "other\n"})
        code, outputs, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base)
        self.assertNotEqual(code, 0, log)
        self.assertEqual((outputs["outcome"], outputs["published"], outputs["replayed"], outputs["head"]),
                         ("bad_input", "true", "false", ""))
        artifact = regate.read_regate(Path(self.last_env["OUT_DIR"]) / regate.REGATE)
        self.assertEqual(artifact["outcome"], "bad_input")

    def test_the_work_dir_must_not_exist(self):
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        new_base = self.new_base({"g.txt": "other\n"})
        existing = self.root / "existing"
        existing.mkdir()
        code, _, log = self.run_job(old_base=old_base, sealed=sealed, new_base=new_base, WORK_DIR=str(existing))
        self.assertNotEqual(code, 0)
        self.assertIn("WORK_DIR already exists", log)


class ArtifactSchemaTest(unittest.TestCase):
    """engine/regate.py check_regate/read_regate: the artifact is hostile input for the gate and publish jobs."""

    def artifact(self, **over) -> dict:
        base = {
            "version": regate.REGATE_VERSION, "issue": ISSUE, "outcome": regate.UNCHANGED,
            "head": "a" * 40, "first_changed": 0,
            "base_sha": "c" * 40, "sealed_sha": "d" * 40, "old_base_sha": "e" * 40, "branch": STACK_BRANCH,
        }
        base.update(over)
        return base

    def test_a_well_formed_unchanged_artifact_passes(self):
        self.assertEqual(regate.check_regate(self.artifact())["outcome"], regate.UNCHANGED)

    def test_an_extra_or_missing_key_is_refused(self):
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(self.artifact(extra="x"))
        data = self.artifact()
        del data["branch"]
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(data)

    def test_a_refusal_that_names_a_head_is_refused(self):
        # A conflict with no head and first_changed=0 is fine.
        regate.check_regate(self.artifact(outcome="conflict", head="", first_changed=0))
        # A refusal that still names a head is not: a consumer must never gate a head a refusal named.
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(self.artifact(outcome="conflict", head="a" * 40, first_changed=0))

    def test_an_unchanged_artifact_without_a_head_or_first_changed_is_refused(self):
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(self.artifact(head=""))
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(self.artifact(first_changed=1))

    def test_a_bad_sha_or_branch_or_outcome_is_refused(self):
        for over in ({"base_sha": "nothex"}, {"branch": "main"}, {"branch": "refs/heads/-rf"},
                     {"branch": "refs/heads/a..b"}, {"outcome": "sealed"}, {"version": 2},
                     {"issue": True}, {"sealed_sha": "f" * 41}):
            with self.subTest(over=over), self.assertRaises(regate.RegateArtifactError):
                regate.check_regate(self.artifact(**over))

    def test_read_regate_refuses_a_symlink_and_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / regate.REGATE).write_text("{ not json")
            with self.assertRaises(regate.RegateArtifactError):
                regate.read_regate(root / regate.REGATE)
            (root / regate.REGATE).write_text(regate.regate_text(self.artifact()).decode())
            link = root / "link.json"
            try:
                link.symlink_to(root / regate.REGATE)
            except (OSError, NotImplementedError):
                return  # a filesystem without symlinks
            with self.assertRaises(regate.RegateArtifactError):
                regate.read_regate(link)

    def test_first_changed_is_an_int_and_never_a_string_or_a_bool(self):
        for value in ("1", 1.0, True, False, None):
            with self.subTest(value=value), self.assertRaises(regate.RegateArtifactError):
                regate.check_regate(self.artifact(outcome=regate.CHANGED, head="a" * 40, first_changed=value))
        self.assertEqual(regate.check_regate(self.artifact(outcome=regate.CHANGED, head="a" * 40, first_changed=2))["first_changed"], 2)

    def test_the_outcomes_are_the_contracts_fixed_words_and_the_job_rule_accepts_exactly_them(self):
        self.assertEqual(regate.OUTCOMES, ("unchanged", "changed", "conflict", "workflow_change", "internal", "bad_input",
                                           "sealed_mismatch", "drafts", "scored", "land_differs", "sealed_invalid",
                                           "bundle_mismatch", "download_failed"))
        rule = job.OUTPUT_RULES["outcome"]
        for word in regate.OUTCOMES:
            self.assertIsNotNone(rule.fullmatch(word), word)
        for word in ("failed", "sealed", "Changed", "unchanged "):
            self.assertIsNone(rule.fullmatch(word), word)

    def test_read_regate_refuses_first_changed_out_of_range(self):
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(self.artifact(first_changed=-1))
        with self.assertRaises(regate.RegateArtifactError):
            regate.check_regate(self.artifact(first_changed=regate.MAX_SLICES + 1))

    def test_read_regate_refuses_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / regate.REGATE
            path.write_text('{"version": 1, "version": 1}')
            with self.assertRaises(regate.RegateArtifactError):
                regate.read_regate(path)


class NormalizedDiffTest(RegateCase):
    def test_normalized_diff_is_stable_across_unrelated_bases(self):
        from engine.assemble import Git
        old_base = self.commit({"f.txt": LINES}, "base")
        sealed = self.stack({"f.txt": LINES.replace("f\n", "F\n")})
        work = self.root / "scratch"
        work.mkdir()
        git = Git(work, sealed)
        git.init()
        git.run("fetch", "-q", "--depth=1", "--no-tags", str(self.source), old_base)
        git.run("fetch", "-q", "--no-tags", str(self.source), sealed)
        # Get the original commit
        old_commits = regate.stack_commits(git, old_base, sealed)
        old_commit = old_commits[0]
        old_parent = old_base
        # The normalized diff of the sealed slice
        sealed_diff = regate.normalized_diff(git, old_parent, old_commit)
        new_base = self.new_base({"g.txt": "other\n"})
        git.run("fetch", "-q", "--depth=1", "--no-tags", str(self.source), new_base)
        # Replay the stack
        head, commits = regate.replay(git, old_base, sealed, new_base, regate.base_time(git, new_base))
        # The replayed slice's normalized diff should match the sealed slice's
        replayed_diff = regate.normalized_diff(git, new_base, commits[0])
        self.assertEqual(replayed_diff, sealed_diff)


# ------------------------------------------------------------------------------------- check_stack: the trust decision

def _commit(git: Git, files: Mapping[str, str | None], message: str) -> str:
    """One commit of ``files`` (text, or None to delete) in the fixture's own repository; returns its sha."""
    for name, text in files.items():
        path = git.repo / name
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    git.run("add", "-A")
    git.run("commit", "-q", "-m", message)
    return git.out("rev-parse", "HEAD")


def _entry(slice_id: str, outcome: str, head: str, target: str) -> dict:
    """A land.json slice as assemble writes one: a candidate on the stack, or a draft on its own branch."""
    candidate = outcome == "candidate"
    return {
        "id": slice_id, "outcome": outcome, "reason": "stacked" if candidate else "baseline_red", "candidate": candidate,
        "branch": assemble.stack_branch(ISSUE) if candidate else assemble.branch_name(ISSUE, slice_id),
        "head": head, "commits": [head], "built_by": "", "gate": "green", "fell_back": [], "score": None,
        "target": target if candidate else "", "reviewed_by": "",
    }


def _land(base: str, heads: list[str], drafts: list[tuple[str, str]], target: str, bundle: str) -> dict:
    stacked = [_entry(f"s{i}", "candidate", head, target) for i, head in enumerate(heads, start=1)]
    drafted = [_entry(slice_id, "draft", head, "") for slice_id, head in drafts]
    return {
        "version": assemble.LAND_VERSION, "issue": ISSUE, "base_sha": base, "baseline": "green", "issue_pin": "",
        "bundle": {"name": assemble.BUNDLE, "sha256": bundle, "bytes": 1024},
        "has_stack": True, "positions": [e["id"] for e in stacked], "slices": stacked + drafted,
    }


def make_sealed_and_replayed(tmp, slices: int, base_change: Mapping[str, str | None], drafts: int = 0, target: str = ""):
    """The two land.json dicts of a sealed run and of its replayed stack, the sealed sha, the old base, and one scratch
    repository (engine/assemble.py ``Git``) that holds every commit of both, as check_stack reads them.

    The sealed run has ``slices`` candidates: slice i changes the line ``d`` of its own file ``s<i>.txt`` (every file is
    LINES on the old base). It has ``drafts`` draft slices (``d1``, ``d2``, ...), each on its own branch off the old base.
    The moved base is one commit of ``base_change`` (file -> new text, or None to delete) on the old base, and the replayed
    stack is the sealed commits cherry-picked onto it, in order. ``target`` is the score target of every candidate, in both
    lands. Every commit is made here with real git; nothing else is started."""
    root = Path(tmp)
    (root / "source").mkdir()
    src = Git(root / "source", "")
    src.init()
    src.run("symbolic-ref", "HEAD", "refs/heads/base")
    old_base = _commit(src, {f"s{i}.txt": LINES for i in range(1, slices + 1)}, "base")
    draft_heads = []
    for j in range(1, drafts + 1):
        src.run("checkout", "-q", "-B", f"draft{j}", old_base)
        draft_heads.append((f"d{j}", _commit(src, {f"d{j}.txt": "draft\n"}, f"draft {j}")))
    src.run("checkout", "-q", "-B", "stack", old_base)
    sealed_heads = [_commit(src, {f"s{i}.txt": LINES.replace("d\n", "D\n")}, f"slice {i}") for i in range(1, slices + 1)]
    src.run("checkout", "-q", "-B", "moved", old_base)
    new_base = _commit(src, dict(base_change), "moved base") if base_change else old_base
    src.run("checkout", "-q", "-B", "replay", new_base)
    replayed = []
    for head in sealed_heads:
        src.run("cherry-pick", head)
        replayed.append(src.out("rev-parse", "HEAD"))
    (root / "scratch").mkdir()
    scratch = Git(root / "scratch", new_base)
    scratch.init()
    for sha in {old_base, new_base, *sealed_heads, *replayed, *(head for _, head in draft_heads)}:
        scratch.run("fetch", "-q", "--no-tags", "--no-recurse-submodules", str(src.repo), sha)
    old = _land(old_base, sealed_heads, draft_heads, target, "a" * 64)
    new = _land(new_base, replayed, draft_heads, target, "b" * 64)
    assemble.check_land(old)  # the fixture's sealed land is a land.json assemble would write
    assemble.check_land(new)
    return old, new, sealed_heads[-1], old_base, scratch


class StackCheckTest(unittest.TestCase):
    """regate.check_stack: the replayed stack is the sealed one (F4), or the first refusal that applies; an unreadable input is
    a refusal, never ok (F5). Real git in a scratch repository (make_sealed_and_replayed); no test starts a model or GitHub."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def lands(self, slices: int = 2, base_change: Mapping | None = None, drafts: int = 0, target: str = ""):
        if base_change is None:
            base_change = {"g.txt": "someone else's work\n"}
        fixture = tempfile.mkdtemp(dir=self.tmp)  # one fixture per call: the repositories must not clash
        return make_sealed_and_replayed(fixture, slices, base_change, drafts, target)

    def test_an_identical_two_slice_stack_is_ok_with_its_slices(self):
        old, new, sealed, old_base, git = self.lands()
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual((verdict.outcome, verdict.slices), (regate.OK, ("s1", "s2")), verdict.reason)

    def test_an_old_base_that_is_not_the_sealed_bases_is_sealed_mismatch(self):
        old, new, sealed, old_base, git = self.lands()
        sealed_parent = git.out("rev-parse", f"{sealed}^")  # the first slice's head: a sha the stack passes through
        verdict = regate.check_stack(git, old, new, sealed, sealed_parent)
        self.assertEqual(verdict.outcome, regate.SEALED_MISMATCH, verdict.reason)

    def test_a_sealed_sha_that_is_not_the_last_head_is_sealed_mismatch(self):
        old, new, sealed, old_base, git = self.lands()
        first_head = old["slices"][0]["head"]
        verdict = regate.check_stack(git, old, new, first_head, old_base)
        self.assertEqual(verdict.outcome, regate.SEALED_MISMATCH, verdict.reason)

    def test_a_draft_slice_in_the_sealed_run_is_drafts(self):
        old, new, sealed, old_base, git = self.lands(drafts=1)
        self.assertEqual([s["outcome"] for s in old["slices"]], ["candidate", "candidate", "draft"])
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.DRAFTS, verdict.reason)

    def test_a_score_target_on_a_candidate_is_scored(self):
        old, new, sealed, old_base, git = self.lands(target="0.8")
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.SCORED, verdict.reason)

    def test_a_reviewed_by_changed_in_the_new_land_is_land_differs(self):
        old, new, sealed, old_base, git = self.lands()
        new["slices"][1]["reviewed_by"] = "claude:reviewer"
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("reviewed_by", verdict.reason)

    def test_the_slices_swapped_are_land_differs_by_position(self):
        old, new, sealed, old_base, git = self.lands()
        new["slices"].reverse()  # the replayed stack's slices, and its positions, in the other order
        new["positions"].reverse()
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)

    def test_a_changed_slice_two_diff_is_changed_naming_s2(self):
        """The base edits line a of s2.txt, inside slice 2's hunk context: slice 1 is unchanged, slice 2's diff text is not."""
        old, new, sealed, old_base, git = self.lands(base_change={"s2.txt": LINES.replace("a\n", "A\n")})
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.CHANGED, verdict.reason)
        self.assertIn("s2", verdict.reason)
        self.assertEqual(verdict.slices, ())

    def test_commits_with_two_entries_on_a_new_slice_is_land_differs(self):
        old, new, sealed, old_base, git = self.lands()
        new["slices"][0]["commits"] = [new["slices"][0]["head"], old_base]
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("commits", verdict.reason)

    def test_a_new_head_the_scratch_repository_does_not_hold_is_bad_input_never_ok(self):
        old, new, sealed, old_base, git = self.lands()
        missing = "e" * 40
        new["slices"][-1]["head"], new["slices"][-1]["commits"] = missing, [missing]
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.BAD_INPUT, verdict.reason)

    def test_a_replayed_land_without_its_bundle_key_is_bad_input_never_ok(self):
        old, new, sealed, old_base, git = self.lands()
        del new["bundle"]
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.BAD_INPUT, verdict.reason)

    # Python's == calls 1, 1.0 and True equal, so a replayed land.json whose types drifted must be compared by type too.

    def _drifted(self, change) -> regate.Verdict:
        """check_stack on the sealed land and a replayed land that ``change`` has edited."""
        old, new, sealed, old_base, git = self.lands()
        change(old, new)
        return regate.check_stack(git, old, new, sealed, old_base)

    def test_a_score_drifted_from_int_to_float_in_the_replay_is_land_differs(self):
        def change(old, new):
            old["slices"][0]["score"] = 1
            new["slices"][0]["score"] = 1.0
        verdict = self._drifted(change)
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("score", verdict.reason)

    def test_an_issue_drifted_from_int_to_float_in_the_replay_is_land_differs(self):
        verdict = self._drifted(lambda old, new: new.__setitem__("issue", float(ISSUE)))
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("issue", verdict.reason)

    def test_a_version_drifted_from_int_to_float_in_the_replay_is_land_differs(self):
        verdict = self._drifted(lambda old, new: new.__setitem__("version", float(assemble.LAND_VERSION)))
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("version", verdict.reason)

    def test_has_stack_drifted_from_true_to_one_in_the_replay_is_land_differs(self):
        verdict = self._drifted(lambda old, new: new.__setitem__("has_stack", 1))
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("has_stack", verdict.reason)

    def test_a_candidate_drifted_from_true_to_one_in_the_replay_is_land_differs(self):
        verdict = self._drifted(lambda old, new: new["slices"][0].__setitem__("candidate", 1))
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("candidate", verdict.reason)

    # The slice count. The positions are left as the sealed run named them, so only the slices list is short or long.

    def test_a_replayed_land_with_one_slice_dropped_is_land_differs_by_count(self):
        old, new, sealed, old_base, git = self.lands()
        del new["slices"][1]
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("number of slices", verdict.reason)

    def test_a_replayed_land_with_an_extra_slice_is_land_differs_by_count(self):
        old, new, sealed, old_base, git = self.lands()
        new["slices"].append(_entry("x", "draft", old_base, ""))  # the positions still name the two candidates
        verdict = regate.check_stack(git, old, new, sealed, old_base)
        self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
        self.assertIn("number of slices", verdict.reason)

    def test_each_top_level_key_the_replay_may_not_change_is_compared(self):
        """Every LAND_KEYS entry except the replay's own (LAND_SKIP) is changed in turn and must answer land_differs. The
        table must name every such key, so a key added to LAND_KEYS later fails here until it has a case."""
        changes = {
            "version": assemble.LAND_VERSION + 1,
            "issue": ISSUE + 1,
            "baseline": "red",
            "issue_pin": "c" * 64,
            "has_stack": False,
            "positions": ["s2", "s1"],
            "slices": [],
        }
        self.assertEqual(set(changes), assemble.LAND_KEYS - regate.LAND_SKIP)
        for key, value in changes.items():
            with self.subTest(key=key):
                old, new, sealed, old_base, git = self.lands()
                new[key] = value
                verdict = regate.check_stack(git, old, new, sealed, old_base)
                self.assertEqual(verdict.outcome, regate.LAND_DIFFERS, verdict.reason)
                self.assertIn(key, verdict.reason)


if __name__ == "__main__":
    unittest.main()