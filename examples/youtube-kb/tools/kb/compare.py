"""Measure two runners on the same sample of raw transcripts: quote validity, concepts found, entities found, and seconds.

    python3 tools/kb/compare.py --raw raw --runner-a omp:MODEL --runner-b pi:MODEL [--videos 5]
        [--channels channels.json] [--json results.json]

It takes the first N raw transcripts by video id, runs the extraction of build_kb.py with each runner, and writes no bundle.
For each runner it prints one row: the quotes it gave, how many were verbatim at their timestamp (the validity rate),
the concepts and entities that kept at least one verbatim quote, the seconds the runner took, and the videos that failed
with the reason counts. --json also writes the rows. Stdlib only.

The result is for the sample it was given. Open-model quality is UNMEASURED here: a row is not a claim of parity with
any other model, and the owner runs the five-video comparison and pastes the table.
"""

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))

import build_kb  # noqa: E402
import channels  # noqa: E402
import rawfmt  # noqa: E402
import runners  # noqa: E402

MAX_VIDEOS = 50
NOTE = ("UNMEASURED: open-model quality is not measured here. The rows are for this sample only, "
        "and claim no parity with any other model.")


def measure(spec: runners.Spec, sample: list, glossary) -> dict:
    """One runner's row over the sample. A failed video counts once, with its reason."""
    row = {"runner": str(spec), "videos": len(sample), "quotes": 0, "valid": 0, "concepts": 0, "entities": 0,
           "seconds": 0.0, "failed": 0, "reasons": {}}
    for raw in sample:
        started = time.monotonic()
        try:
            result = build_kb.extract_one(raw, spec, glossary)
        except build_kb.ExtractError as exc:
            row["failed"] += 1
            row["quotes"] += exc.quotes_total  # a failed video's quotes count against the validity rate too
            row["valid"] += exc.quotes_valid
            row["reasons"][exc.reason] = row["reasons"].get(exc.reason, 0) + 1
        else:
            row["quotes"] += result["quotes_total"]
            row["valid"] += result["quotes_valid"]
            row["concepts"] += len(result["concepts"])
            row["entities"] += len(result["entities"])
        row["seconds"] += time.monotonic() - started
    row["seconds"] = round(row["seconds"], 1)
    row["validity"] = round(100.0 * row["valid"] / row["quotes"], 1) if row["quotes"] else None
    return row


def table(rows: list) -> str:
    head = f"{'runner':<40} {'videos':>6} {'quotes':>6} {'valid':>5} {'validity':>8} {'concepts':>8} {'entities':>8} {'seconds':>8} {'failed':>6}"
    lines = [head]
    for row in rows:
        validity = "n/a" if row["validity"] is None else f"{row['validity']:.1f}%"
        lines.append(f"{row['runner']:<40} {row['videos']:>6} {row['quotes']:>6} {row['valid']:>5} {validity:>8} "
                     f"{row['concepts']:>8} {row['entities']:>8} {row['seconds']:>8} {row['failed']:>6}")
        for reason, count in sorted(row["reasons"].items()):
            lines.append(f"    failed {count} x {reason}")
    lines.append(NOTE)
    return "\n".join(lines)


def run(args) -> int:
    if not 1 <= args.videos <= MAX_VIDEOS:
        raise SystemExit(f"compare: refused: --videos must be 1 to {MAX_VIDEOS}")
    specs = [runners.parse_spec(args.runner_a), runners.parse_spec(args.runner_b)]
    raws = rawfmt.load_dir(args.raw)
    if not raws:
        raise SystemExit(f"compare: refused: no raw transcripts in {args.raw}")
    sample = [raws[stem] for stem in sorted(raws, key=lambda s: raws[s].youtube_id)[: args.videos]]
    glossary = build_kb.glossary_terms(args.channels)
    rows = []
    for spec in specs:
        print(f"compare: running {spec} on {len(sample)} video(s)", flush=True)
        rows.append(measure(spec, sample, glossary))
    print(table(rows))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Compare two runners on a sample of raw transcripts.")
    parser.add_argument("--raw", required=True)
    parser.add_argument("--runner-a", required=True, help="omp:MODEL, pi:MODEL or claude:MODEL")
    parser.add_argument("--runner-b", required=True, help="omp:MODEL, pi:MODEL or claude:MODEL")
    parser.add_argument("--videos", type=int, default=5)
    parser.add_argument("--channels", default="")
    parser.add_argument("--json", default="", help="also write the rows as JSON to this file")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        return run(args)
    except (runners.RunnerError, channels.ChannelError, rawfmt.RawError) as exc:
        print(f"compare: refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
