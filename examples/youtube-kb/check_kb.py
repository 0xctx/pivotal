"""The check for an OKF bundle: frontmatter, links, index coverage, orphans and the publish rules. Stdlib only.

python3 check_kb.py [BUNDLE]   prints one ``path:line: message`` per problem and exits 1; exits 0 when the bundle is clean.
check(bundle) returns the same problems as strings; build_site.py refuses to build a bundle that has any.

The rules, in short: every concept, entity and source page has a title, a description and tags; a source names its
YouTube video and its channel, and carries at most MAX_QUOTES timestamped quotes of at most MAX_QUOTE_CHARS each; a raw
transcript names its channel too; a concept or entity has a ``## Sources`` section that links to sources; every link
resolves to a published page; no link leaves the bundle,
goes to raw/, or goes to a web page other than a YouTube video; every page is listed in its folder's index.md; and no
published page is an orphan (another page links to it).
"""

import argparse
import datetime
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import okf

HERE = Path(__file__).resolve().parent
DEFAULT_BUNDLE = HERE / "bundle"
MAX_QUOTES = 12
MAX_QUOTE_CHARS = 280
MAX_TITLE = 120
MAX_DESCRIPTION = 300
MAX_CHANNEL = 80
MAX_TAGS = 20
CHANNEL_NEEDED = f"channel is needed: text of 1 to {MAX_CHANNEL} characters, no control characters"
QUOTE = re.compile(r'^- \[(\d{1,2}:\d{2}(?::\d{2})?)\] "(.+)"$')
DURATION = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}$")
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩﻿]")


def iso_date(value) -> bool:
    if not isinstance(value, str) or not okf.ISO_DATE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def plain_text(value, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and not CONTROL.search(value)


def check(root) -> list[str]:
    """Every problem in the bundle at root, as ``path:line: message`` strings, sorted. An unreadable bundle is one problem."""
    try:
        pages = okf.load(root)
    except okf.BundleError as exc:
        return [f"{exc}"]
    found: list[tuple[str, int, str]] = []

    def bad(rel: str, line: int, message: str) -> None:
        found.append((rel, line, message))

    def published(value: str) -> bool:
        if value == "index.md":
            return True
        if okf.top_dir(value) not in okf.PUBLISHED_DIRS:
            return False
        return value.endswith("/index.md") or pages[value].kind in okf.PAGE_TYPES

    for name in ("index.md", *(f"{d}/index.md" for d in okf.PUBLISHED_DIRS)):
        if name not in pages:
            bad(name, 1, "missing: every bundle needs this index.md")

    content = {}  # the concept, entity and source pages
    for rel, page in pages.items():
        if okf.is_reserved(rel):
            continue
        folder = okf.top_dir(rel)
        kind = page.kind
        if folder == okf.RAW_DIR:
            if kind != okf.RAW_TYPE:
                bad(rel, 1, f"a page in raw/ has type {okf.RAW_TYPE!r}, not {kind or 'none'!r}")
            if not plain_text(page.meta.get("channel"), MAX_CHANNEL):
                bad(rel, 1, CHANNEL_NEEDED)
            continue
        if kind == okf.RAW_TYPE:
            bad(rel, 1, f"type {okf.RAW_TYPE!r} belongs in raw/")
            continue
        if folder not in okf.PUBLISHED_DIRS:
            bad(rel, 1, "a page outside concepts/, entities/, sources/ and raw/ is never published: move or delete it")
            continue
        if kind not in okf.PAGE_TYPES:
            bad(rel, 1, f"frontmatter type must be one of {', '.join(okf.PAGE_TYPES)}, not {kind or 'none'!r}")
            continue
        content[rel] = page
        check_fields(rel, page, bad)
        if kind == "concept" and folder != "concepts":
            bad(rel, 1, "a concept page lives in concepts/")
        if kind == "source" and folder != "sources":
            bad(rel, 1, "a source page lives in sources/")
        if kind == "entity":
            subtype = page.meta.get("subtype")
            if subtype not in okf.ENTITY_SUBTYPES:
                bad(rel, 1, f"an entity needs subtype {', '.join(okf.ENTITY_SUBTYPES)}")
            elif rel.split("/")[:2] != ["entities", okf.ENTITY_SUBTYPES[subtype]]:
                bad(rel, 1, f"a {subtype} entity lives in entities/{okf.ENTITY_SUBTYPES[subtype]}/")

    inbound: dict[str, set[str]] = defaultdict(set)
    for rel, page in pages.items():
        for line, _text, target in page.links:
            how, value = okf.classify(rel, target)
            if how == "skip":
                continue
            if how == "escape":
                bad(rel, line, f"link {target!r} leaves the bundle")
            elif how == "external":
                if okf.youtube_video_id(target) is None:
                    bad(rel, line, f"external link {target!r} is not published: link a YouTube video or drop the link")
            elif value not in pages:
                bad(rel, line, f"dangling link to {value}: no such file")
            elif okf.top_dir(value) == okf.RAW_DIR:
                bad(rel, line, f"link to {value}: raw transcripts are never published")
            elif not published(value):
                bad(rel, line, f"link to {value}: that page is not published")
            elif not okf.is_reserved(rel) and value != rel:
                inbound[value].add(rel)

    for rel, page in content.items():
        if page.kind in ("concept", "entity"):
            sources = okf.section_lines(page.body, page.body_line, "Sources")
            if not sources:
                bad(rel, 1, "a concept or entity needs a '## Sources' section")
            else:
                cited = []
                for line, _text, target in page.links:
                    how, value = okf.classify(rel, target)
                    if line in sources and how == "local":
                        cited.append(value)
                if not any(okf.top_dir(value) == "sources" for value in cited):
                    bad(rel, 1, "its '## Sources' section links to no source page")
        if not inbound.get(rel):
            bad(rel, 1, "orphan: no other page links to it")

    for d in okf.PUBLISHED_DIRS:
        index = f"{d}/index.md"
        if index not in pages:
            continue
        listed = {okf.classify(index, target)[1] for _line, _text, target in pages[index].links
                  if okf.classify(index, target)[0] == "local"}
        for rel in content:
            if okf.top_dir(rel) == d and rel not in listed:
                bad(index, 1, f"{rel} is not listed in {index}")

    titles = Counter(page.meta.get("title") for page in content.values())
    for rel, page in content.items():
        title = page.meta.get("title")
        if titles[title] > 1:
            bad(rel, 1, f"the title {title!r} is the title of {titles[title] - 1} other page(s)")

    slugs: dict[str, str] = {}
    for rel, page in sorted(content.items()):
        name = page.meta.get("channel")
        if name is None or page.kind != "source":
            continue
        key = okf.slug(name) if isinstance(name, str) else ""
        if not key or key == "index":
            bad(rel, 1, "channel needs a page name of its own: letters or digits, and not 'index'")
        elif key in slugs and slugs[key] != name:
            bad(rel, 1, f"channel {name!r} and channel {slugs[key]!r} make the same page name")
        else:
            slugs.setdefault(key, name)

    problems = sorted({(rel, line, message) for rel, line, message in found})
    return [f"{rel}:{line}: {message}" for rel, line, message in problems]


def check_fields(rel: str, page: okf.Page, bad) -> None:
    """The frontmatter and body rules for one concept, entity or source page."""
    meta = page.meta
    if not plain_text(meta.get("title"), MAX_TITLE):
        bad(rel, 1, f"title is needed: text of 1 to {MAX_TITLE} characters, no control characters")
    if not plain_text(meta.get("description"), MAX_DESCRIPTION):
        bad(rel, 1, f"description is needed: text of 1 to {MAX_DESCRIPTION} characters, no control characters")
    tags = meta.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or not all(
            isinstance(tag, str) and okf.TAG.match(tag) and tag != "index" for tag in tags):
        bad(rel, 1, f"tags must be a list of up to {MAX_TAGS} lowercase words with hyphens, not 'index'")
    for key in ("created", "updated"):
        if key in meta and not iso_date(meta[key]):
            bad(rel, 1, f"{key} must be a date, YYYY-MM-DD")
    if page.kind != "source":
        return
    video = meta.get("youtube_id")
    if not isinstance(video, str) or not okf.YOUTUBE_ID.match(video):
        bad(rel, 1, "youtube_id must be the 11-character id of the video")
    elif okf.youtube_video_id(str(meta.get("url", ""))) != video:
        bad(rel, 1, "url must be the YouTube watch link of youtube_id")
    if not iso_date(meta.get("published")):
        bad(rel, 1, "published must be a date, YYYY-MM-DD")
    if "duration" in meta and not (isinstance(meta["duration"], str) and DURATION.match(meta["duration"])):
        bad(rel, 1, "duration must read M:SS or H:MM:SS")
    if not plain_text(meta.get("channel"), MAX_CHANNEL):
        bad(rel, 1, CHANNEL_NEEDED)
    quotes = [(number, match) for number, line in enumerate(page.body.split("\n"), page.body_line)
              for match in [QUOTE.match(line)] if match]
    if len(quotes) > MAX_QUOTES:
        bad(rel, 1, f"a source has at most {MAX_QUOTES} timestamped quotes, it has {len(quotes)}")
    for number, match in quotes:
        if len(match.group(2)) > MAX_QUOTE_CHARS:
            bad(rel, number, f"a quote is longer than {MAX_QUOTE_CHARS} characters: summarise it instead")
    if not any(okf.youtube_video_id(target) == video for _line, _text, target in page.links):
        bad(rel, 1, "a source page links its YouTube video")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check an OKF bundle for the publish rules.")
    parser.add_argument("bundle", nargs="?", default=str(DEFAULT_BUNDLE), help="the bundle directory")
    args = parser.parse_args(argv)
    problems = check(args.bundle)
    for problem in problems:
        print(problem)
    if problems:
        print(f"check_kb: {len(problems)} problem(s) in {args.bundle}", file=sys.stderr)
        return 1
    print(f"check_kb: {args.bundle} is clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
