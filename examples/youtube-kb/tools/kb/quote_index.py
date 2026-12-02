"""Quote shards for the site's search, written at deploy time from the raw transcripts. Stdlib only.

    python3 tools/kb/quote_index.py --raw raw-dl --site site

It reads the raw transcripts (the format tools/rawfmt.py reads). From each video it takes up to MAX_SNIPPETS_PER_VIDEO
evenly spaced segments, as snippets of at most 300 characters, and writes each one with its whole second, the video id,
the link to the video at that second, and the channel. A snippet goes into the shard of every key its words name
(build_site.shard_keys), so the shards are exactly what build_site.validate_shards accepts: site/search/<key>.json.

Nothing else of a transcript is written. The shards' total is capped at MAX_TOTAL_BYTES: above it nothing is written and the
command fails. The shards are validated again after they are written, and any problem fails the command.

The raw folder is build input only; it is never copied into the site. UNMEASURED: the size of a real bundle's shards. The
estimate in the README is arithmetic from these limits, not a run.
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))

import build_site  # noqa: E402
import check_kb  # noqa: E402
import rawfmt  # noqa: E402

MAX_SNIPPETS_PER_VIDEO = 8
SNIPPET_CHARS = 300
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MIN_SNIPPET_CHARS = 20


class QuoteIndexError(Exception):
    """The shards cannot be written: a snippet the site refuses, a shard over its size, or a total over the cap."""


def snippets(raw: rawfmt.Raw) -> list:
    """Up to MAX_SNIPPETS_PER_VIDEO evenly spaced segments of a video, each a snippet of at most SNIPPET_CHARS characters."""
    usable = [s for s in raw.segments if len(rawfmt.clean(s.text, SNIPPET_CHARS)) >= MIN_SNIPPET_CHARS]
    if len(usable) > MAX_SNIPPETS_PER_VIDEO:
        step = len(usable) / MAX_SNIPPETS_PER_VIDEO
        usable = [usable[int(i * step)] for i in range(MAX_SNIPPETS_PER_VIDEO)]
    channel = rawfmt.clean(raw.channel, check_kb.MAX_CHANNEL)
    return [{
        "c": channel,
        "s": rawfmt.clean(segment.text, SNIPPET_CHARS),
        "t": int(segment.seconds),
        "u": f"https://www.youtube.com/watch?v={raw.youtube_id}&t={int(segment.seconds)}s",
        "v": raw.youtube_id,
    } for segment in usable]


def build_shards(raws: dict) -> dict:
    """{key: entries} for every shard, each entry checked by build_site.entry_problem. Raises QuoteIndexError."""
    shards: dict = {}
    seen = set()
    for stem in sorted(raws, key=lambda s: raws[s].youtube_id):
        for entry in snippets(raws[stem]):
            problem = build_site.entry_problem(entry)
            if problem:
                raise QuoteIndexError(f"{raws[stem].youtube_id}: {problem}")
            identity = (entry["v"], entry["t"], entry["s"])
            if identity in seen:
                continue
            seen.add(identity)
            for word in build_site.words(entry["s"]):
                for key in build_site.shard_keys(word):
                    shards.setdefault(key, {})[identity] = entry
    return {key: [entries[k] for k in sorted(entries)] for key, entries in shards.items()}


def encode(entries: list) -> str:
    return json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write(site: Path, shards: dict) -> dict:
    """Write site/search/<key>.json for each shard. Refuses an existing non-empty search/, a shard over its limit, and a total over the cap; nothing is written then."""
    encoded = {key: encode(entries) for key, entries in sorted(shards.items())}
    for key, text in encoded.items():
        if len(text.encode("utf-8")) > build_site.SHARD_MAX_BYTES:
            raise QuoteIndexError(f"shard {key}.json is larger than {build_site.SHARD_MAX_BYTES} bytes")
    total = sum(len(text.encode("utf-8")) for text in encoded.values())
    if total > MAX_TOTAL_BYTES:
        raise QuoteIndexError(f"the shards would be {total} bytes, over the {MAX_TOTAL_BYTES} byte limit: nothing written")
    search = site / "search"
    if search.exists() and (not search.is_dir() or any(search.iterdir())):
        raise QuoteIndexError(f"{search} must be new or empty")
    search.mkdir(parents=True, exist_ok=True)
    for key, text in encoded.items():
        (search / f"{key}.json").write_text(text, encoding="utf-8")
    return {"shards": len(encoded), "bytes": total}


def run(args) -> int:
    raws = rawfmt.load_dir(args.raw)
    if not raws:
        raise QuoteIndexError(f"no raw transcripts in {args.raw}")
    shards = build_shards(raws)
    summary = write(Path(args.site), shards)
    problems, files, quotes = build_site.validate_shards(str(Path(args.site) / "search"))
    if problems:
        for problem in problems:
            print(f"quote_index: {problem}", file=sys.stderr)
        raise QuoteIndexError(f"{len(problems)} shard problem(s) after writing")
    print(f"quote_index: {files} shard(s), {quotes} quote(s), {summary['bytes']} bytes from {len(raws)} video(s)")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Write the site's quote shards from the raw transcripts.")
    parser.add_argument("--raw", required=True, help="the raw/ folder (build input: never published)")
    parser.add_argument("--site", required=True, help="the site folder: search/ is written into it")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except (QuoteIndexError, rawfmt.RawError) as exc:
        print(f"quote_index: refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
