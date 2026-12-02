"""spikes/probe_table.py: complete probe results laid side by side as one Markdown table, offline.

Every fixture is a temporary directory: a small catalog and pin written here, and results built by probe_fixture. The one test of
the shipped catalog reads the repo's own files and nothing else. No network, no subprocess, no Kaggle, no model.
"""

import ast
import contextlib
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spikes"))
sys.path.insert(0, str(ROOT / "kaggle"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import probe_table  # noqa: E402  the table (spikes/probe_table.py)
import probe_fixture  # noqa: E402  complete results and the pinned commit
import probes  # noqa: E402  the result schema

P0_MODEL = "unsloth/Qwen3.6-35B-A3B-GGUF/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf"
P2_MODEL = "unsloth/gemma-4-26B-A4B-it-GGUF/gemma-4-26B-A4B-it-UD-IQ4_XS.gguf"
HEADER = ("| Candidate | Model | Vendor | Shape | Status | Largest per-slot context | Time to healthy (s) | "
          "tok/s at 1 concurrent | tok/s at 2 concurrent | tok/s at 4 concurrent | Prompt tok/s at 8k | Prompt tok/s at 32k | "
          "Tool call ok | Verdict format ok | README typo edit ok | Kaggle run id | Meets the agent bar |")
SEPARATOR = "|" + "---|" * 17
RUN_P0 = "pk-p0-20261130000000-aaaaaaaa"
RUN_P2 = "pk-p2-20261130000000-bbbbbbbb"


def catalog_for_fixture():
    """Two probe candidates: P0 split (the control's shape) and P2 single. Only the fields the table reads are here."""
    return {"probe_candidates": [
        {"candidate": "P0", "order": 0, "model_id": "qwen3.6-35b-a3b", "vendor": "alibaba", "model": P0_MODEL,
         "quant": "UD-Q4_K_M", "shape": "split", "bytes": 22134528992},
        {"candidate": "P2", "order": 2, "model_id": "gemma-4-26b-a4b-ud-iq4-xs", "vendor": "google", "model": P2_MODEL,
         "quant": "UD-IQ4_XS", "shape": "single", "bytes": 13597177568},
    ], "probes": []}


def p0_result(run_id=RUN_P0, **changes):
    """A complete P0 result that validates against catalog_for_fixture: the split shape, two GPUs."""
    result = probe_fixture.complete_result(candidate_id="P0", run_id=run_id, model_id="qwen3.6-35b-a3b", model=P0_MODEL,
                                           quant="UD-Q4_K_M", shape="split", gpus=2, vram_gb_per_gpu=[9.5, 10.25])
    result.update(changes)
    return result


def p2_result(run_id=RUN_P2, **changes):
    """A complete P2 result with a largest per-slot context of 8192 (below the agent floor) and a failed tool call."""
    attempts = [{"ctx": 65536, "started": False}, {"ctx": 32768, "started": False}, {"ctx": 16384, "started": False},
                {"ctx": 8192, "started": True}]
    result = probe_fixture.complete_result(candidate_id="P2", run_id=run_id, model_id="gemma-4-26b-a4b-ud-iq4-xs",
                                           model=P2_MODEL, quant="UD-IQ4_XS", shape="single", gpus=1,
                                           largest_ctx_started=8192, ctx_attempts=attempts, vram_gb_per_gpu=[13.4],
                                           tool_call={"valid": False, "reason": "no_tool_call"})
    result.update(changes)
    return result


def failed_result(run_id=RUN_P2, step="tool_call", reason="chat request refused (400)", **changes):
    """A failed P2 result: it started at 16384 and then failed at ``step``. Only the schema's failed keys are kept."""
    base = probe_fixture.complete_result(candidate_id="P2", run_id=run_id, model_id="gemma-4-26b-a4b-ud-iq4-xs",
                                         model=P2_MODEL, quant="UD-IQ4_XS", shape="single", gpus=1,
                                         largest_ctx_started=16384,
                                         ctx_attempts=[{"ctx": 16384, "started": True}], vram_gb_per_gpu=[13.4])
    result = {key: value for key, value in base.items() if key in probes.FAILED_KEYS}
    result.update(status="failed", failed_step=step, reason=reason)
    result.update(changes)
    return result


class TableFixture(unittest.TestCase):
    """A temporary directory with the fixture catalog and pins, and a helper that writes result files into it."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="probe-table-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.catalog = self.write("catalog.json", catalog_for_fixture())
        self.pins = self.write("pins.json", {"llama_cpp": {"tag": "b11960", "commit": probe_fixture.PINNED_COMMIT,
                                                           "sha256": "0" * 64}})
        self.count = 0

    def write(self, name, obj):
        path = self.dir / name
        path.write_text(json.dumps(obj), encoding="utf-8")
        return path

    def result(self, obj):
        self.count += 1
        return self.write(f"result-{self.count}.json", obj)

    def run_table(self, *paths):
        out, err = io.StringIO(), io.StringIO()
        code = probe_table.main([str(p) for p in paths] + ["--catalog", str(self.catalog), "--pins", str(self.pins)],
                                out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def row_of(self, text, candidate):
        return [line for line in text.splitlines() if line.startswith(f"| {candidate} |")][0]


class TableTest(TableFixture):
    def test_the_table_from_fixture_results_has_one_row_per_result_in_the_order_given(self):  # mutant: a row sorted or dropped is red
        code, out, err = self.run_table(self.result(p0_result()), self.result(p2_result()))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            HEADER, SEPARATOR,
            f"| P0 | qwen3.6-35b-a3b | alibaba | split | complete | 32768 | 95.2 | 30.5 | 41.0 | 52.3 | 610.2 | 402.9 | yes | yes | yes | {RUN_P0} | yes |",
            f"| P2 | gemma-4-26b-a4b-ud-iq4-xs | google | single | complete | 8192 | 95.2 | 30.5 | 41.0 | 52.3 | 610.2 | 402.9 | no | yes | yes | {RUN_P2} | no |",
        ])

    def test_the_order_of_the_files_is_kept_and_nothing_is_sorted(self):  # mutant: rows sorted by candidate or by a score are red
        code, out, _ = self.run_table(self.result(p2_result()), self.result(p0_result()))
        self.assertEqual(code, 0)
        rows = [line for line in out.splitlines()[2:]]
        self.assertEqual([row.split(" | ")[0].lstrip("| ") for row in rows], ["P2", "P0"])

    def test_a_failed_result_is_a_row_that_names_its_step_and_prints_dashes_not_numbers(self):  # mutant: a failed step printed as a number is red
        code, out, err = self.run_table(self.result(failed_result()))
        self.assertEqual((code, err), (0, ""))
        cells = [cell.strip() for cell in self.row_of(out, "P2").strip().strip("|").split("|")]
        self.assertEqual(len(cells), 17)
        self.assertEqual(cells[:5], ["P2", "gemma-4-26b-a4b-ud-iq4-xs", "google", "single",
                                     "failed at tool\\_call&#58; chat request refused \\(400\\)"])
        self.assertEqual(cells[5:15], ["-"] * 10, "a failed result shows a measurement")  # the largest context is not shown either
        self.assertEqual(cells[15:], [RUN_P2, "no"])

    def test_a_result_failed_partway_with_no_context_started_is_a_row_too(self):  # mutant: a failed load is refused, not shown, is red
        result = failed_result(step="load", reason="no context started: 65536: ProbeError", largest_ctx_started=None,
                               ctx_attempts=[{"ctx": 65536, "started": False}])
        code, out, err = self.run_table(self.result(result))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("| P2 | gemma-4-26b-a4b-ud-iq4-xs | google | single | failed at load&#58; no context started&#58; 65536&#58; ProbeError |", out)

    def test_the_agent_bar_is_yes_only_when_all_three_checks_pass_and_the_context_is_at_least_16384(self):  # mutant: '>' for '>=' is red
        cases = [
            # (largest per-slot context, tool ok, verdict ok, typo ok, bar)
            (16384, True, True, True, "yes"),  # the floor itself passes
            (16383, True, True, True, "no"),  # just under the floor
            (32768, False, True, True, "no"),
            (32768, True, False, True, "no"),
            (32768, True, True, False, "no"),
            (8192, True, True, True, "no"),
        ]
        for largest, tool, verdict, typo, bar in cases:
            with self.subTest(largest=largest, tool=tool, verdict=verdict, typo=typo):
                ctx = [{"ctx": largest, "started": True}]
                result = p0_result(largest_ctx_started=largest, ctx_attempts=ctx,
                                   tool_call={"valid": tool, "reason": "" if tool else "no_tool_call"},
                                   verdict_format={"valid": verdict, "reason": "" if verdict else "no_verdict"},
                                   build_test={"valid": typo, "reason": "", "seconds": 1.0})
                code, out, err = self.run_table(self.result(result))
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(self.row_of(out, "P0").split(" | ")[-1], f"{bar} |")

    def test_a_row_cell_cannot_break_the_table_or_mention_anyone(self):  # mutant: a pipe, a newline or a mention in the reason is red
        hostile = "bad | pipe\nnew line <b>tag</b> @maintainer &amp; ‮ flipped"
        code, out, err = self.run_table(self.result(failed_result(reason=hostile)))
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), 3, "a newline in a reason added a line to the table")
        row = lines[2]
        self.assertEqual(row.replace("\\|", "").count("|"), 18, "an unescaped pipe in a reason added a cell")
        for raw in ("<b>", "@maintainer", "‮"):
            self.assertNotIn(raw, row)
        self.assertIn("&lt;b&gt;", row)
        self.assertIn("&#64;maintainer", row)

    def test_a_reason_with_link_syntax_or_a_bare_url_cannot_reach_a_row_as_markdown(self):  # mutant: a raw link or ://  is red
        reason = "[click me](https://example.invalid/x) and https://example.invalid/y"
        code, out, err = self.run_table(self.result(failed_result(reason=reason)))
        self.assertEqual((code, err), (0, ""))
        row = self.row_of(out, "P2")
        for raw in ("](", "://", "!["):
            self.assertNotIn(raw, row)
        self.assertIn("\\[click me\\]\\(https&#58;//example.invalid/x\\) and https&#58;//example.invalid/y", row)

    def test_an_image_emphasis_and_strikethrough_in_a_reason_are_escaped(self):  # mutant: a raw image, *em* or ~~s~~ is red
        code, out, err = self.run_table(self.result(failed_result(reason="![pix](x) *em* ~~s~~")))
        self.assertEqual((code, err), (0, ""))
        row = self.row_of(out, "P2")
        for raw in ("![", "](", "*em*", "~~"):
            self.assertNotIn(raw, row)
        self.assertIn("\\!\\[pix\\]\\(x\\) \\*em\\* \\~\\~s\\~\\~", row)

    def test_a_backslash_in_a_reason_is_escaped_so_it_cannot_escape_the_next_one(self):  # mutant: a raw backslash before a pipe is red
        code, out, err = self.run_table(self.result(failed_result(reason="a\\| b\\\\")))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("a\\\\\\| b\\\\\\\\", self.row_of(out, "P2"))

    def test_a_long_reason_is_cut_to_the_cell_limit(self):  # mutant: an unbounded reason is red
        code, out, _ = self.run_table(self.result(failed_result(reason="x" * 390)))
        self.assertEqual(code, 0)
        status = self.row_of(out, "P2").split(" | ")[4]
        self.assertEqual(len(status), probe_table.CELL_MAX, "the status cell is not cut to the cell limit")
        self.assertTrue(status.endswith("..."))


class RefusalTest(TableFixture):
    def assert_refused(self, *paths, message=None):
        code, out, err = self.run_table(*paths)
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "", "a refusal printed a table")
        self.assertTrue(err.startswith("refused: "), err)
        if message is not None:
            self.assertIn(message, err)
        return err

    def test_a_malformed_kaggle_run_id_is_refused_and_no_table_is_printed(self):  # mutant: a run id of the wrong shape is shown is red
        for bad in ("bad id with spaces", "x" * 65, "", "semi;colon"):
            with self.subTest(run_id=bad):
                self.assert_refused(self.result(p0_result(kaggle_run_id=bad)), message="kaggle_run_id")

    def test_a_missing_or_null_run_id_is_refused(self):  # mutant: a result with a dropped field is shown is red
        result = p0_result()
        del result["kaggle_run_id"]
        self.assert_refused(self.result(result), message="missing keys: kaggle_run_id")
        self.assert_refused(self.result(p0_result(kaggle_run_id=None)), message="kaggle_run_id")

    def test_one_refused_file_refuses_the_whole_table(self):  # mutant: the good rows print and the bad one is skipped is red
        self.assert_refused(self.result(p0_result()), self.result(p0_result(kaggle_run_id="bad id")), message="kaggle_run_id")

    def test_a_result_that_does_not_validate_is_refused_with_the_file_named(self):  # mutant: a wrong-typed number is shown is red
        result = p0_result(tok_s={"1": "fast", "2": 41.0, "4": 52.3})
        path = self.result(result)
        self.assert_refused(path, message=f"{path}: the result does not validate")

    def test_a_candidate_the_catalog_does_not_hold_is_refused(self):  # mutant: an unknown candidate gets a vendor of None is red
        self.assert_refused(self.result(p0_result(candidate="P9")), message="P9 is not one probe candidate")

    def test_a_result_whose_model_is_not_the_catalogs_is_refused(self):  # mutant: a model swap is shown under the candidate's name is red
        self.assert_refused(self.result(p0_result(model="other/repo/Other-Q4.gguf")), message="model is not P0's")
        self.assert_refused(self.result(p0_result(shape="single", gpus=1, vram_gb_per_gpu=[9.5])), message="shape is not P0's")

    def test_a_complete_result_from_another_llama_cpp_build_is_refused(self):  # mutant: a mixed-build table is printed is red
        other = "c" * 40
        self.assert_refused(self.result(p0_result(llama_cpp={"build": 11959, "commit": other})),
                            message="other than the pinned one")

    def test_a_failed_result_from_another_build_is_not_refused_for_its_commit(self):  # a failed row has no number to mix
        code, out, _ = self.run_table(self.result(failed_result(llama_cpp={"build": 11959, "commit": "c" * 40})))
        self.assertEqual(code, 0)
        self.assertIn("failed at tool\\_call", out)

    def test_a_missing_file_is_refused_as_the_kernel_reader_refuses_it(self):  # mutant: a missing file is a crash is red
        self.assert_refused(self.dir / "absent.json", message="the result file is not there")

    def test_a_symlink_to_a_result_is_refused(self):  # mutant: a link is followed is red
        target = self.result(p0_result())
        link = self.dir / "link.json"
        os.symlink(target, link)
        self.assert_refused(link, message="not a regular file")

    def test_an_oversized_file_is_refused_before_it_is_read(self):  # mutant: the size cap is dropped is red
        big = self.dir / "big.json"
        big.write_bytes(b" " * (probe_table.kernel.RESULT_MAX + 1))
        self.assert_refused(big, message="larger than")

    def test_a_file_nested_too_deep_to_parse_is_refused_not_a_traceback(self):  # mutant: RecursionError escapes read_result is red
        deep = self.dir / "deep.json"
        deep.write_bytes(b"[" * 600_000)  # 600 KB of '[': under the size cap, so the parser is what refuses it
        self.assertLess(deep.stat().st_size, probe_table.kernel.RESULT_MAX)
        self.assert_refused(deep, message="the result is not JSON")
        balanced = self.dir / "balanced.json"
        balanced.write_bytes(b"[" * 300_000 + b"]" * 300_000)  # well-formed JSON nested past the parser's depth
        self.assert_refused(balanced, message="the result is not JSON")

    def test_a_directory_is_refused(self):  # mutant: a directory is read as a result is red
        self.assert_refused(self.dir, message="not a regular file")

    def test_a_catalog_that_is_not_an_object_is_refused(self):  # mutant: a bad catalog prints an empty table is red
        bad = self.dir / "bad-catalog.json"
        bad.write_text("[]", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        code = probe_table.main([str(self.result(p0_result())), "--catalog", str(bad), "--pins", str(self.pins)], out=out, err=err)
        self.assertEqual(code, 2)
        self.assertIn("the catalog is not a JSON object", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_a_pins_file_without_a_llama_commit_is_refused(self):  # mutant: a missing pin prints the table unchecked is red
        bad = self.write("no-pin.json", {"llama_cpp": {"tag": "b11960"}})
        out, err = io.StringIO(), io.StringIO()
        code = probe_table.main([str(self.result(p0_result())), "--catalog", str(self.catalog), "--pins", str(bad)],
                                out=out, err=err)
        self.assertEqual(code, 2)
        self.assertIn("cannot read the pinned llama.cpp commit", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_no_argument_is_a_usage_error_and_prints_nothing(self):  # mutant: an empty table is printed is red
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stopped:
            probe_table.main(["--catalog", str(self.catalog)], out=out, err=err)
        self.assertEqual(stopped.exception.code, 2)
        self.assertEqual(out.getvalue(), "")


class ShippedCatalogTest(unittest.TestCase):
    """The repo's own catalog and pins: the control P0 is the first candidate and its row reads its model's vendor."""

    def test_the_control_P0_reads_its_vendor_from_the_shipped_catalog_and_is_first(self):  # mutant: P0 missing from the catalog is red
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["probe_candidates"][0]["candidate"], "P0")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="probe-table-shipped-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "result.json"
        path.write_text(json.dumps(p0_result(run_id=RUN_P0)), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        code = probe_table.main([str(path)], out=out, err=err)  # the shipped catalog and pins
        self.assertEqual((code, err.getvalue()), (0, ""))
        self.assertTrue(out.getvalue().splitlines()[2].startswith("| P0 | qwen3.6-35b-a3b | alibaba | split | complete |"))


class StdlibOnlyTest(unittest.TestCase):
    def test_the_table_imports_only_the_standard_library_and_the_probe_modules(self):  # mutant: a third-party import is red
        tree = ast.parse((ROOT / "spikes" / "probe_table.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        allowed = set(sys.stdlib_module_names) | {"probes", "kaggle_probe_kernel"}
        self.assertEqual(names - allowed, set())


if __name__ == "__main__":
    unittest.main()
