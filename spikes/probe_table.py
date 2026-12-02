#!/usr/bin/env python3
"""Lay complete probe results side by side: one Markdown table, one row per result file. Python stdlib only, offline.

    python3 spikes/probe_table.py result.json [result.json ...] [--catalog kaggle/catalog.json] [--pins kaggle/pins.json]

Each file is a probe result: the JSON between the kernel's markers, or a bare result from ``kaggle_probe.py probe --out``.
It is read by ``kaggle_probe_kernel.read_result`` (a regular file, size-capped, one marker block or one JSON object), validated
by ``kaggle/probes.py`` and matched to its candidate in the catalog: the model, the quant and the shape must be the catalog's,
and the vendor comes from the catalog, since a result does not carry it. A complete result must name the pinned llama.cpp
commit, so the rows were all measured with one llama-server.

Refusals stop the whole table: the reason goes to stderr as ``refused: ...``, exit 2, and nothing is printed. A file that is not
a regular file, is not JSON or not an object, does not validate (a malformed Kaggle run id included), names a candidate the
catalog does not hold, or was measured with another llama.cpp build is refused.

The columns, in order: candidate, model, vendor, shape, status, largest per-slot context, time to healthy, tok/s at 1, 2 and 4
concurrent, prompt tok/s at 8k and 32k, tool call ok, verdict format ok, README typo edit ok, Kaggle run id, and meets the agent
bar. A failed result is a row too: its status names the step that failed and its measurement cells are dashes, so a failed step
is never a number. Rows keep the order of the files. Nothing is sorted and no score is computed.

"Meets the agent bar" is yes only for a complete result whose tool call, verdict format and README typo edit all passed and whose
largest per-slot context is at least AGENT_CTX_MIN (16384). It is a floor, not a ranking.
"""

import argparse
import json
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "kaggle"))
sys.path.insert(0, str(HERE))
import probes  # noqa: E402  the result schema, the candidate lookup and the pin (kaggle/probes.py)
import kaggle_probe_kernel as kernel  # noqa: E402  read_result: the one reader of a result file (spikes/kaggle_probe_kernel.py)

AGENT_CTX_MIN = 16384  # the smallest largest per-slot context that meets the agent bar: a floor, not a ranking
CELL_MAX = 200  # characters a text cell may hold once escaped; a longer reason is cut and ends with "..."
COLUMNS = ("Candidate", "Model", "Vendor", "Shape", "Status", "Largest per-slot context", "Time to healthy (s)",
           "tok/s at 1 concurrent", "tok/s at 2 concurrent", "tok/s at 4 concurrent", "Prompt tok/s at 8k",
           "Prompt tok/s at 32k", "Tool call ok", "Verdict format ok", "README typo edit ok", "Kaggle run id",
           "Meets the agent bar")
DASH = "-"


class Refused(Exception):
    """Nothing is printed: a file or the catalog is wrong. ``main`` prints the reason and returns 2."""


ESCAPES = {
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "|": "\\|", "@": "&#64;",  # the table and the mentions, as before
    "\\": "\\\\", "[": "\\[", "]": "\\]", "(": "\\(", ")": "\\)", "!": "\\!", "*": "\\*", "_": "\\_", "~": "\\~", "`": "\\`",
    ":": "&#58;",  # so no link, image, emphasis, strike, code or autolink syntax, and no "://", can reach a row
}


def cell(value):
    """One Markdown table cell from a value. Control and format characters become spaces; every character that could break
    the table, make a mention or a tag, or start Markdown syntax (links, images, autolinks, emphasis, code) is escaped, once,
    in one pass. The cell is cut to CELL_MAX characters after escaping, at an escape's boundary, so no escape is split."""
    text = "" if value is None else str(value)
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text)
    pieces = [ESCAPES.get(ch, ch) for ch in " ".join(text.split())]
    if sum(len(piece) for piece in pieces) <= CELL_MAX:
        return "".join(pieces)
    kept, size = [], 0
    for piece in pieces:
        if size + len(piece) > CELL_MAX - 3:
            break
        kept.append(piece)
        size += len(piece)
    return "".join(kept) + "..."


def yes(flag):
    return "yes" if flag else "no"


def meets_agent_bar(result):
    """True only for a complete result: tool call, verdict format and README typo edit passed, and the agent context floor."""
    return (result["status"] == "complete" and result["tool_call"]["valid"] and result["verdict_format"]["valid"]
            and result["build_test"]["valid"] and result["largest_ctx_started"] >= AGENT_CTX_MIN)


def read_catalog(path):
    try:
        catalog = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused("cannot read the catalog") from None
    if not isinstance(catalog, dict):
        raise Refused("the catalog is not a JSON object")
    return catalog


def check_result(path, result, catalog, pinned):
    """The candidate this result belongs to, from the catalog. Every refusal names the file."""
    problems = probes.validate_result(result)
    if problems:
        raise Refused(f"{path}: the result does not validate: " + "; ".join(problems[:3]))
    try:
        candidate = probes.probe_candidate(catalog, result["candidate"])
    except ValueError as err:
        raise Refused(f"{path}: {err}") from None
    for key in ("model_id", "model", "quant", "shape"):
        if result[key] != candidate.get(key):
            raise Refused(f"{path}: the result's {key} is not {result['candidate']}'s in kaggle/catalog.json")
    if result["status"] == "complete" and result["llama_cpp"]["commit"] != pinned:
        raise Refused(f"{path}: the result names a llama.cpp commit other than the pinned one, so it is not side by side")
    return candidate


def row(result, candidate):
    """The table cells of one result. A failed result's measurement cells are dashes."""
    head = [cell(result["candidate"]), cell(result["model_id"]), cell(candidate["vendor"]), cell(result["shape"])]
    if result["status"] == "failed":
        status = f"failed at {result['failed_step']}" + (f": {result['reason']}" if result["reason"] else "")
        measured = [DASH] * 10  # largest context through README typo edit: the ten measurement columns
        return [*head, cell(status), *measured, cell(result["kaggle_run_id"]), "no"]
    tok_s, prefill = result["tok_s"], result["prompt_tok_s"]
    measured = [
        str(result["largest_ctx_started"]), str(result["time_to_healthy_s"]),
        str(tok_s["1"]), str(tok_s["2"]), str(tok_s["4"]),
        str(prefill["8192"]), str(prefill["32768"]),
        yes(result["tool_call"]["valid"]), yes(result["verdict_format"]["valid"]), yes(result["build_test"]["valid"]),
    ]
    return [*head, "complete", *measured, cell(result["kaggle_run_id"]), yes(meets_agent_bar(result))]


def render(rows):
    """The Markdown table: a header, the separator, then one line per row, in the order given."""
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    lines += ["| " + " | ".join(cells) + " |" for cells in rows]
    return "\n".join(lines)


def table_for(paths, catalog, pinned):
    """The rows for the paths, in order. Any refusal raises Refused before a row is returned."""
    rows = []
    for path in paths:
        result = kernel.read_result(path)  # kaggle_probe_kernel.Refused is turned into Refused by main
        candidate = check_result(path, result, catalog, pinned)
        rows.append(row(result, candidate))
    return rows


def main(argv=None, out=None, err=None):
    """Exit 0 with the table printed; 2 refused with nothing printed and the reason on stderr."""
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    parser = argparse.ArgumentParser(description="Lay complete probe results side by side as one Markdown table (offline).")
    parser.add_argument("results", nargs="+", help="probe result files: the JSON between the markers, or a bare result")
    parser.add_argument("--catalog", default=str(ROOT / "kaggle" / "catalog.json"))
    parser.add_argument("--pins", default=str(ROOT / "kaggle" / "pins.json"))
    args = parser.parse_args(argv)
    try:
        catalog = read_catalog(args.catalog)
        try:
            pinned = probes.pinned_commit(json.loads(Path(args.pins).read_text(encoding="utf-8")))
        except (OSError, ValueError) as pin_err:
            raise Refused(f"cannot read the pinned llama.cpp commit: {pin_err}") from None
        rows = table_for(args.results, catalog, pinned)
    except (Refused, kernel.Refused) as refused:
        print(f"refused: {refused}", file=err)
        return 2
    print(render(rows), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
