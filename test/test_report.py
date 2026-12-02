"""engine/report.py: the redacted summary, the only log-derived artifact (F3b).

The raw agent log is never uploaded. The summary replaces every form of every held value with
[REDACTED:NAME], then is scanned again, and is withheld whole if anything still matches.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from engine import build, report

ROOT = Path(__file__).resolve().parent.parent
NAME = "CLAUDE_CODE_OAUTH_TOKEN"
TOKEN = b"leak-claude-oauth-0123456789abcdef"


def _forms_of(value: bytes) -> list[str]:
    return [form.decode("ascii") for form in build.forms(value)]


class SummaryTest(unittest.TestCase):
    def test_raw_hex_and_base64_are_replaced_by_the_name(self):
        log = b"raw " + TOKEN + b"\nhex " + TOKEN.hex().encode() + b"\nb64 " \
            + base64.b64encode(TOKEN) + b"\n"
        text = report.redacted_summary(log, {NAME: TOKEN}).text
        self.assertIn(f"[REDACTED:{NAME}]", text)
        for form in _forms_of(TOKEN):
            self.assertNotIn(form, text)

    def test_a_trailing_newline_secret_is_redacted_whole(self):
        value = TOKEN + b"\n"
        stripped = TOKEN
        log = (b"raw " + stripped + b"\nb64 " + base64.b64encode(stripped) + b"\nhex "
               + stripped.hex().encode() + b"\n")
        summary = report.redacted_summary(log, {NAME: value})
        self.assertFalse(summary.withheld)
        for form in (*_forms_of(stripped), *_forms_of(value)):
            self.assertNotIn(form, summary.text)

    def test_the_whole_base64_run_around_a_match_is_redacted(self):
        stream = base64.b64encode(b"zz" + TOKEN + b"-suffix-more")
        summary = report.redacted_summary(b"b64 " + stream + b"\n", {NAME: TOKEN})
        self.assertIn(f"b64 [REDACTED:{NAME}]\n", summary.text)

    def test_a_megabyte_line_without_a_secret_is_redacted_in_linear_time(self):
        b64 = base64.b64encode(os.urandom(750_000))
        hexed = os.urandom(500_000).hex().encode()
        for log in (b64, hexed, b"A" * 1_000_000):
            start = time.monotonic()
            summary = report.redacted_summary(log + b"\n", {NAME: TOKEN})
            self.assertLess(time.monotonic() - start, 5)
            self.assertFalse(summary.withheld)

    def test_a_secret_inside_a_megabyte_line_leaves_no_fragment(self):
        filler_b64 = base64.b64encode(os.urandom(375_000))
        filler_hex = os.urandom(250_000).hex().encode()
        embedded = {
            "raw": TOKEN,
            "hex": TOKEN.hex().encode(),
            "base64": base64.b64encode(b"zz" + TOKEN),
            "urlsafe": base64.urlsafe_b64encode(b"zz" + TOKEN),
        }
        for kind, piece in embedded.items():
            for filler in (filler_b64, filler_hex):
                log = filler + piece + filler + b"\n"
                start = time.monotonic()
                summary = report.redacted_summary(log, {NAME: TOKEN})
                self.assertLess(time.monotonic() - start, 5, kind)
                self.assertFalse(summary.withheld, kind)
                self.assertIn(f"[REDACTED:{NAME}]", summary.text, kind)
                for form in _forms_of(TOKEN):
                    self.assertNotIn(form, summary.text, kind)

    def test_the_summary_keeps_only_the_last_lines(self):
        log = b"".join(b"line %d\n" % n for n in range(500))
        summary = report.redacted_summary(log, {NAME: TOKEN})
        self.assertIn("500 lines, last 200 shown", summary.text)
        self.assertIn("line 499", summary.text)
        self.assertNotIn("line 299\n", summary.text)
        self.assertFalse(summary.withheld)

    def test_a_base64_string_wrapped_across_lines_withholds_the_summary(self):
        # Redaction matches whole strings, so a wrapped encoding survives it and the second scan
        # must withhold the summary rather than let it through.
        wrapped = "\n".join(textwrap.wrap(base64.b64encode(TOKEN).decode(), 8))
        summary = report.redacted_summary(wrapped.encode() + b"\n", {NAME: TOKEN})
        self.assertTrue(summary.withheld)
        self.assertIn("withheld", summary.text)
        self.assertNotIn(base64.b64encode(TOKEN)[:10].decode(), summary.text)

    def test_skipped_names_are_listed_in_the_summary(self):
        summary = report.redacted_summary(b"ok\n", {NAME: TOKEN}, skipped=["SHORT_ONE"])
        self.assertIn("not redacted (shorter than 12 bytes): SHORT_ONE", summary.text)


class AgentLineTest(unittest.TestCase):
    """report.agent_line: the one line a failed agent run shows. Redacted like the summary, escaped, at most 300 characters."""

    def test_the_last_non_empty_line_is_returned(self):
        self.assertEqual(report.agent_line(b"a\nb\n\n  \n", {}), "b")

    def test_a_log_with_no_such_line_gives_the_empty_string(self):
        self.assertEqual(report.agent_line(b"\n \t\n\n", {}), "")
        self.assertEqual(report.agent_line(b"", {}), "")

    def test_a_held_value_is_replaced_by_its_name_in_every_form(self):
        log = b"raw " + TOKEN + b" hex " + TOKEN.hex().encode() + b" b64 " + base64.b64encode(TOKEN)
        self.assertEqual(report.agent_line(log, {NAME: TOKEN}),
                         f"raw [REDACTED:{NAME}] hex [REDACTED:{NAME}] b64 [REDACTED:{NAME}]")

    def test_an_unreadable_held_value_withholds_the_line_and_shows_nothing_of_it(self):
        text = report.agent_line(b"the last line", {}, held_unreadable=True)
        self.assertEqual(text, report.AGENT_LINE_WITHHELD)
        self.assertNotIn("the last line", text)

    def test_control_bidi_and_format_characters_are_escaped_with_their_codes(self):
        self.assertEqual(report.agent_line("a\x1b[0m\x00b‮c‍d e".encode(), {}),
                         "a\\x1b[0m\\x00b\\u202ec\\u200dd\\u2028e")
        self.assertEqual(report.agent_line("tab\there \U0001f600 ok".encode(), {}), "tab\\x09here \U0001f600 ok")

    def test_a_backslash_is_doubled_so_an_escape_cannot_be_forged(self):
        self.assertEqual(report.agent_line(b"\\x1b is text", {}), "\\\\x1b is text")

    def test_exactly_300_characters_are_kept_whole(self):
        self.assertEqual(report.agent_line(b"x" * 300, {}), "x" * 300)

    def test_301_characters_are_cut_to_297_and_an_ellipsis(self):
        self.assertEqual(report.agent_line(b"x" * 301, {}), "x" * 297 + "...")

    def test_a_cut_never_leaves_part_of_an_escape_and_stays_within_300(self):
        text = report.agent_line(b"\x01" * 200, {})
        self.assertLessEqual(len(text), 300)
        self.assertTrue(text.endswith("..."))
        self.assertEqual(text.count("\\x01"), (len(text) - 3) // 4)
        self.assertEqual(text[:-3], "\\x01" * ((len(text) - 3) // 4))

    def test_a_secret_that_the_cut_falls_in_is_redacted_before_the_cut(self):
        # The value starts at 290 and the line is cut at 297: the redaction comes first, so only the marker's start shows.
        text = report.agent_line(b"y" * 290 + TOKEN, {NAME: TOKEN})
        self.assertEqual(text, "y" * 290 + "[REDACT...")
        self.assertNotIn(TOKEN[:8].decode(), text)

    def test_a_token_split_over_two_lines_never_shows_its_tail(self):
        # The split leaves no whole form on the last line, so the line is checked as the whole log is: it is withheld.
        log = b"start\n" + TOKEN[:20] + b"\n" + TOKEN[20:] + b"\n"
        text = report.agent_line(log, {NAME: TOKEN})
        self.assertTrue(text.startswith("withheld: "), text)
        self.assertNotIn(TOKEN[20:].decode(), text)

    def test_a_base64_token_wrapped_at_76_columns_never_shows_its_tail(self):
        long_value = TOKEN * 2  # 68 bytes: the base64 is longer than one 76-column line
        wrapped = "\n".join(textwrap.wrap(base64.b64encode(long_value).decode(), 76))
        last = wrapped.splitlines()[-1]
        self.assertGreater(len(wrapped.splitlines()), 1)
        text = report.agent_line((wrapped + "\n").encode(), {NAME: long_value})
        self.assertTrue(text.startswith("withheld: "), text)
        self.assertNotIn(last, text)

    def test_a_leak_anywhere_in_the_log_withholds_the_line_not_only_the_last(self):
        # The line is the last one, but the wrapped form that leaks sits on an earlier line: the whole log is checked, so nothing shows.
        wrapped = "\n".join(textwrap.wrap(base64.b64encode(TOKEN).decode(), 8))
        text = report.agent_line((wrapped + "\nclean last line\n").encode(), {NAME: TOKEN})
        self.assertEqual(text, f"withheld: {NAME} still appear in the log after redaction")
        self.assertNotIn("clean last line", text)

    def test_a_token_split_by_an_unrelated_line_never_shows_its_tail(self):
        # The halves are not adjacent: the first half is a 12-byte fragment of the value, so the whole log withholds the line.
        log = TOKEN[:20] + b"\nunrelated\n" + TOKEN[20:] + b"\n"
        text = report.agent_line(log, {NAME: TOKEN})
        self.assertEqual(text, f"withheld: {NAME} still appear in the log after redaction")
        self.assertNotIn(TOKEN[20:].decode(), text)

    def test_a_token_in_prefixed_halves_never_shows_its_tail(self):
        # Each half carries a "> " prefix, so neither half is a whole form; the first still holds a 12-byte fragment.
        log = b"> " + TOKEN[:20] + b"\n> " + TOKEN[20:] + b"\n"
        text = report.agent_line(log, {NAME: TOKEN})
        self.assertTrue(text.startswith("withheld: "), text)
        self.assertNotIn(TOKEN[20:].decode(), text)

    def test_a_base64_token_wrapped_with_an_unrelated_line_between_never_shows_its_tail(self):
        long_value = TOKEN * 2
        encoded = base64.b64encode(long_value).decode()
        log = (encoded[:40] + "\nunrelated\n" + encoded[40:] + "\n").encode()
        text = report.agent_line(log, {NAME: long_value})
        self.assertTrue(text.startswith("withheld: "), text)
        self.assertNotIn(encoded[40:], text)

    def test_a_clean_log_with_no_secret_fragment_still_shows_its_line(self):
        self.assertEqual(report.agent_line(b"step ran\nunrelated\nclean last line\n", {NAME: TOKEN}), "clean last line")

    def test_an_11_byte_piece_of_a_value_is_below_the_fragment_length_and_is_shown(self):
        # MIN_SECRET_BYTES is the fragment length: 11 consecutive bytes of a value are not withheld.
        text = report.agent_line(b"head\n" + TOKEN[:11] + b"\n", {NAME: TOKEN})
        self.assertEqual(text, TOKEN[:11].decode())

    def test_a_12_byte_piece_of_a_value_is_the_fragment_length_and_is_withheld(self):
        # The upper edge: 12 consecutive bytes of a value are a fragment, so the line that holds them is withheld.
        text = report.agent_line(b"head\n" + TOKEN[:12] + b"\n", {NAME: TOKEN})
        self.assertTrue(text.startswith("withheld: "), text)


class SummaryCliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def cli(self, *args: str, env: dict[str, str]):
        return subprocess.run(
            [sys.executable, "-m", "engine.report", "summary", *args],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=60,
            env={"PATH": os.environ["PATH"], **env},
        )

    def test_writes_the_redacted_summary_and_no_value(self):
        log = self.root / "agent.log"
        log.write_bytes(b"printed " + TOKEN + b"\n")
        out = self.root / "summary.md"
        proc = self.cli("--log", str(log), "--out", str(out), "--secret", NAME,
                        env={NAME: TOKEN.decode()})
        self.assertEqual((proc.returncode, proc.stdout.splitlines()[0]), (0, "ok"))
        written = out.read_bytes()
        self.assertIn(f"[REDACTED:{NAME}]".encode(), written)
        self.assertNotIn(TOKEN, written)
        self.assertNotIn(TOKEN, proc.stdout.encode() + proc.stderr.encode())

    def test_an_unset_named_secret_writes_nothing(self):
        log = self.root / "agent.log"
        log.write_bytes(b"x\n")
        out = self.root / "summary.md"
        proc = self.cli("--log", str(log), "--out", str(out), "--secret", NAME, env={})
        self.assertEqual((proc.returncode, proc.stdout.splitlines()[0]),
                         (1, "failed: scan_incomplete"))
        self.assertFalse(out.exists())

    def test_a_withheld_summary_is_reported_and_the_value_is_not_written(self):
        log = self.root / "agent.log"
        log.write_bytes("\n".join(textwrap.wrap(base64.b64encode(TOKEN).decode(), 8)).encode())
        out = self.root / "summary.md"
        proc = self.cli("--log", str(log), "--out", str(out), "--secret", NAME,
                        env={NAME: TOKEN.decode()})
        self.assertEqual((proc.returncode, proc.stdout.splitlines()[0]), (0, "withheld"))
        self.assertNotIn(base64.b64encode(TOKEN)[:10], out.read_bytes())


class RegateGateTest(unittest.TestCase):
    """A re-gate's gate checks the replayed head (the regate job's own gate, GATE_RESULT). A green gate on an unchanged replay
    is not yet a seal (publish has not run), so it reads regate_unfinished; a red or cancelled gate is refused by name; a gate
    word report does not know is bad_result. Mutants: keep `gate` in GO_STAGES_NOT_RUN (a green gate reads as bad_result), or
    drop the failure line (a red gate reads as regate_unfinished): each is red here."""

    @staticmethod
    def upstream(**over) -> dict:
        base = {"ack": "success", "plan": "success", "regate": "success", "build": "skipped", "review": "skipped",
                "assemble": "skipped", "gate": "success", "publish": "skipped"}
        base.update(over)
        return base

    def decide(self, upstream: dict, outcome: str = "unchanged", result: str = "") -> "report.Outcome":
        return report.decide(upstream, result, "true", "", kind="regate", regate_outcome=outcome)

    def test_a_green_gate_on_an_unchanged_replay_is_unfinished_until_publish_seals_it(self):
        got = self.decide(self.upstream())
        self.assertEqual((got.status, got.why), ("failed", "regate_unfinished"))

    def test_a_red_gate_on_an_unchanged_replay_is_gate_failed(self):
        got = self.decide(self.upstream(gate="failure"))
        self.assertEqual((got.status, got.why), ("failed", "gate_failed"))

    def test_a_cancelled_gate_is_cancelled(self):
        self.assertEqual(self.decide(self.upstream(gate="cancelled")).why, "cancelled")

    def test_a_gate_word_report_does_not_know_is_bad_result_never_a_pass(self):
        self.assertEqual(self.decide(self.upstream(gate="weird")).why, "bad_result")

    def test_an_assemble_that_ran_beside_a_re_gate_is_bad_result(self):
        """assemble is a stage a re-gate never runs: a success there is not the re-gate's own result, so it is refused."""
        self.assertEqual(self.decide(self.upstream(assemble="success")).why, "bad_result")

    def test_a_changed_replay_is_refused_by_its_word_whatever_the_gate_says(self):
        self.assertEqual(self.decide(self.upstream(regate="failure", gate="skipped"), "changed").why, "regate_changed")

class RegateWordsTest(unittest.TestCase):
    """Every word a re-gate can end with renders: one regate_<word> reason per refusal word of engine/regate.py, each a single
    line with its next step. Mutant: delete one regate_<word> entry from report.WHY, and this is red."""

    def test_each_refusal_word_of_the_replay_has_a_reason_and_a_next_step(self):
        from engine import regate

        for word in regate.OUTCOMES:
            if word == "unchanged":
                continue
            with self.subTest(word=word):
                self.assertIn(f"regate_{word}", report.WHY)
                step = report.WHY[f"regate_{word}"]
                self.assertTrue(step and "\n" not in step and len(step) <= 240, step)

    def test_regate_scored_says_the_line_or_footer_carries_the_score_and_names_the_next_step(self):
        """plan refuses a re-gate when the issue's footer OR its line (lines/build.json, say) carries a score, so the reason must
        be true for both: the line or footer, a re-gate cannot replay a hill-climb, and the next step is /pivotal go again. The
        old advice (remove the score from the request) is not offered: a line's score is not in the request. Mutant: put the
        old text back, and this is red."""
        text = report.WHY["regate_scored"]
        self.assertIn("line or footer", text)
        self.assertIn("hill-climb", text)
        self.assertIn("/pivotal go again", text)
        self.assertNotIn("remove the score", text)

    def test_every_word_publish_can_end_a_re_gate_with_has_a_reason_and_a_next_step(self):
        """publish.REGATE_WHY: the old seal, the dispatch, the leased push, check_stack's words and the gates of the replayed heads.
        Each is a key of report.WHY with one line of text. Mutant: delete one of them (regate_branch_moved, say) from report.WHY,
        and this is red."""
        from engine import publish

        for word in sorted(publish.REGATE_WHY):
            with self.subTest(word=word):
                self.assertIn(word, report.WHY)
                step = report.WHY[word]
                self.assertTrue(step and "\n" not in step and len(step) <= 240, step)

    def test_the_re_gate_failure_reasons_are_all_present(self):
        for why in ("regate_failed", "regate_unfinished", "regate_scored"):
            with self.subTest(why=why):
                self.assertIn(why, report.WHY)
                self.assertNotIn("\n", report.WHY[why])


# ---- the runner minutes line (run-cost-line): the billed minutes of the run's jobs, read from their REST answer ----

def _job(name: str, started: str | None, completed: str | None, *, runner: str | None = "GitHub Actions 1000001",
         labels=("ubuntu-24.04",), conclusion: str | None = "success", status: str = "completed") -> dict:
    return {"name": name, "status": status, "conclusion": conclusion, "started_at": started, "completed_at": completed,
            "runner_name": runner, "labels": list(labels)}


def _answer(*jobs: dict, total: int | None = None) -> str:
    return json.dumps({"total_count": len(jobs) if total is None else total, "jobs": list(jobs)})


T0 = "2026-11-22T12:00:00Z"
FIXTURE_JOBS = (
    _job("build", T0, "2026-11-22T12:02:30Z"),  # 150 seconds: 3 minutes
    _job("review", T0, "2026-11-22T12:00:59Z", runner="pivotal-runner-1", labels=("self-hosted", "linux")),  # 59 s: 1
    _job("publish", T0, "2026-11-22T12:01:00Z"),  # exactly 60 seconds: 1
    _job("report", T0, None, status="in_progress", conclusion=None),  # the report job itself: excluded, and said
)
EXACT_LINE = "runner minutes: 5 (hosted: 4, self-hosted: 1); estimated; excludes the report job itself"
UNKNOWN_LINE = "runner minutes: unknown (could not read the run's jobs)"


class RunnerMinutesTest(unittest.TestCase):
    def line(self, text: str) -> str:
        return report.minutes_line(report.job_minutes(text))

    def test_three_jobs_give_the_exact_line(self):
        """Hosted: build 3 and publish 1; self-hosted: review 1. The report job is excluded. Mutant: round down (seconds // 60),
        and the total is 3 and build is 2: red. Mutant: count the report job, and the line has a 1 more: red."""
        self.assertEqual(self.line(_answer(*FIXTURE_JOBS)), EXACT_LINE)

    def test_each_job_rounds_up_on_its_own_as_github_bills(self):
        """https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-actions/about-billing-for-github-actions
        rounds each job's run time up to a whole minute. 61 seconds is 2 minutes, 1 second is 1, 0 is 0, and the jobs are rounded
        one by one: two 30-second jobs are 2 minutes, not 1. Mutant: round down (61 // 60), and 61 seconds is 1: red."""
        jobs = [_job("a", T0, "2026-11-22T12:01:01Z"), _job("b", T0, "2026-11-22T12:00:01Z"),
                _job("c", T0, T0), _job("d", T0, "2026-11-22T12:00:30Z"), _job("e", T0, "2026-11-22T12:00:30Z")]
        self.assertEqual(self.line(_answer(*jobs)),
                         "runner minutes: 5 (hosted: 5, self-hosted: 0); estimated; excludes the report job itself")

    def test_a_job_with_no_completed_time_is_counted_as_zero_and_named(self):
        """A job with no completed time is 0 minutes and named in the line, so the total is never read as the whole run. Mutant: drop it without a word, and the line has no name: red. Mutant: count it from its start
        to the report's clock, and the total is no longer the exact line: red."""
        jobs = (*FIXTURE_JOBS[:3], _job("lint", T0, None, status="in_progress", conclusion=None))
        self.assertEqual(self.line(_answer(*jobs)), EXACT_LINE + "; not finished, counted as 0: lint")

    def test_a_job_that_never_got_a_runner_or_was_skipped_costs_nothing_and_is_not_named(self):
        jobs = (*FIXTURE_JOBS[:3], _job("deploy", T0, T0, runner=None, conclusion="skipped", labels=()))
        self.assertEqual(self.line(_answer(*jobs)), EXACT_LINE)

    def test_a_report_job_nested_under_a_caller_job_is_excluded_too(self):
        jobs = (*FIXTURE_JOBS[:3], _job("pivotal / report", T0, "2026-11-22T12:09:00Z"))
        self.assertEqual(self.line(_answer(*jobs)), EXACT_LINE)

    def test_a_job_named_by_its_text_is_cleaned_before_it_is_printed(self):
        hostile = "lint @org/team\u202e\n# fake"
        jobs = (*FIXTURE_JOBS[:3], _job(hostile, T0, None, status="in_progress", conclusion=None))
        line = self.line(_answer(*jobs))
        self.assertNotIn("\n", line)
        self.assertNotIn("\u202e", line)
        self.assertNotIn("@org", line)
        self.assertIn("not finished, counted as 0:", line)

    def test_a_malformed_or_partial_answer_is_unknown_never_a_count(self):
        """Every shape a reviewer could hand the report: each is unknown, and none is a number. Mutant: read a missing or
        malformed job as 0, and the line is a number: red for each."""
        cases = {
            "not JSON": "{",
            "not an object": "[]",
            "an unknown key": json.dumps({"total_count": 0, "jobs": [], "extra": 1}),
            "jobs not a list": json.dumps({"total_count": 1, "jobs": {}}),
            "a job cut short": _answer(*FIXTURE_JOBS, total=101),
            "more jobs than one page": _answer(*[_job(f"j{n}", T0, T0) for n in range(101)]),
            "a job that is not an object": json.dumps({"total_count": 1, "jobs": ["build"]}),
            "a job name too long": _answer(_job("x" * 201, T0, T0)),
            "a start with no zone": _answer(_job("a", "2026-11-22T12:00:00", "2026-11-22T12:01:00Z")),
            "a start that is not a time": _answer(_job("a", "yesterday", "2026-11-22T12:01:00Z")),
            "completed before started": _answer(_job("a", "2026-11-22T12:05:00Z", "2026-11-22T12:01:00Z")),
            "a runner that is not text": _answer(_job("a", T0, T0, runner=7)),
            "labels not a list": json.dumps({"total_count": 1, "jobs": [{**_job("a", T0, T0), "labels": "ubuntu"}]}),
            "a label that is not text": _answer(_job("a", T0, T0, labels=(3,))),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.line(text), UNKNOWN_LINE)

    def test_a_completed_job_on_a_runner_with_no_start_is_unknown_never_zero(self):
        """A job with a completed time and a runner, not skipped, but no started time: its minutes are not known, so the whole
        answer is unknown (RV-3). Mutant: `started is None` in the skip test, and it counts 0 silently: red. A job that never
        got a runner, or was skipped, has no start and costs nothing, so it still reads as the exact line."""
        self.assertEqual(self.line(_answer(*FIXTURE_JOBS[:3], _job("lint", None, T0))), UNKNOWN_LINE)
        self.assertEqual(self.line(_answer(*FIXTURE_JOBS[:3], _job("lint", None, T0, labels=()))), UNKNOWN_LINE)
        unrun = _job("deploy", None, T0, runner=None, conclusion="skipped", labels=())
        self.assertEqual(self.line(_answer(*FIXTURE_JOBS[:3], unrun)), EXACT_LINE)

    def test_a_job_longer_than_35_days_is_unknown_never_billed(self):
        """GitHub's longest run is 35 days, so a longer job is not a real run: the whole answer is unknown (RV-7). A job of
        exactly 35 days is read, as 50400 minutes. Mutant: no bound, and year 0001 to 9999 is 5258964960 minutes: red."""
        longest = _job("a", "2026-10-01T00:00:00Z", "2026-11-05T00:00:00Z")  # 35 days
        self.assertEqual(self.line(_answer(longest)), "runner minutes: 50400 (hosted: 50400, self-hosted: 0); estimated; "
                         "excludes the report job itself")
        too_long = _job("a", "2026-10-01T00:00:00Z", "2026-11-05T00:00:01Z")  # 35 days and a second
        self.assertEqual(self.line(_answer(too_long)), UNKNOWN_LINE)
        span = _job("a", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z")
        self.assertEqual(self.line(_answer(*FIXTURE_JOBS[:3], span)), UNKNOWN_LINE)

    def test_a_deeply_nested_answer_is_unknown_and_does_not_raise(self):
        """A jobs file of 100000 brackets exhausts the JSON parser's recursion (RecursionError), and it must read unknown, not
        end the report job (RV-2). Mutant: RecursionError not caught, and job_minutes raises: red."""
        self.assertIsNone(report.job_minutes("[" * 100000))
        self.assertEqual(self.line("[" * 100000), UNKNOWN_LINE)

    def test_a_missing_jobs_file_or_one_that_is_not_a_regular_file_is_unknown(self):
        """read_jobs reads JOBS_FILE only when it is a regular file of a bounded size: a directory, a symlink (to a valid
        answer), a missing path, an oversized file and an unset variable are each unknown. Mutant: follow the symlink,
        and the valid answer is read: red."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "jobs.json"
            good.write_text(_answer(*FIXTURE_JOBS), encoding="utf-8")
            link = root / "link.json"
            link.symlink_to(good)
            (root / "dir").mkdir()
            big = root / "big.json"
            big.write_text(" " * (report.JOBS_MAX + 1) + _answer(*FIXTURE_JOBS), encoding="utf-8")
            self.assertEqual(report.minutes_line(report.read_jobs({"JOBS_FILE": str(good)})), EXACT_LINE)
            for name, path in (("a symlink", link), ("a directory", root / "dir"), ("missing", root / "none.json"),
                               ("oversized", big)):
                with self.subTest(case=name):
                    self.assertEqual(report.minutes_line(report.read_jobs({"JOBS_FILE": str(path)})), UNKNOWN_LINE)
            self.assertEqual(report.minutes_line(report.read_jobs({})), UNKNOWN_LINE)

    def test_the_line_is_in_the_comment_and_the_comment_compares_without_it(self):
        """The line is one line of the comment, after the kaggle line, and a re-run whose only difference is that line is the
        same comment (already_posted compares without it). Mutant: leave the line out of the comment, and the first assertion is
        red. Mutant: compare the line, and a re-run with a different job set posts a second comment: red."""
        outcome = report.Outcome("landed", built_by="claude:anthropic/sonnet-5@high", reviewed_by="codex:openai/gpt-5@high", pr=12)
        first = report.comment_body(3, outcome, "https://run", "", minutes=EXACT_LINE)
        self.assertIn(EXACT_LINE, first.splitlines())
        later = report.comment_body(3, outcome, "https://run", "", minutes=UNKNOWN_LINE)
        self.assertNotEqual(first, later)
        self.assertEqual(report.without_fix_lines(first), report.without_fix_lines(later))


if __name__ == "__main__":
    unittest.main()
