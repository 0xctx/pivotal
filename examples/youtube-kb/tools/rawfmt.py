"""The raw transcript format, shared by the transcriber, the quote check and the quote index. Stdlib only.

A raw transcript is one page in raw/, named <slug>.md. Its frontmatter is ``type: raw-transcript`` and ``immutable: true``,
with the video's id, title, channel, published date and duration. Its body is one line per timestamped segment,
``[H:MM:SS] text``. Raw transcripts are build input only: check_kb.py refuses a link into raw/, and the site never reads them.
"""

import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the example root: okf.py

import okf  # noqa: E402

RAW_TYPE = okf.RAW_TYPE
SEGMENT = re.compile(r"^\[(\d{1,2}:[0-5]\d:[0-5]\d)\] (.+)$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_SEGMENTS = 20000
MAX_SEGMENT_CHARS = 2000
MAX_TITLE = 200
MAX_CHANNEL = 80
MAX_SECONDS = 86400  # a day: longer is refused, not written


class RawError(Exception):
    """A raw transcript, or a segment list, that is not in the format."""


@dataclass(frozen=True)
class Segment:
    seconds: int
    text: str


@dataclass(frozen=True)
class Raw:
    youtube_id: str
    title: str
    channel: str
    published: str
    duration: int  # seconds
    segments: tuple  # of Segment, in file order


def clean(text: str, limit: int) -> str:
    """Plain text on one line: control and format characters dropped, whitespace collapsed, cut to limit characters."""
    kept = "".join(" " if ch in "\r\n\t" else ch for ch in str(text) if not unicodedata.category(ch).startswith("C"))
    return " ".join(kept.split())[:limit].rstrip()


def front(text: str, limit: int = MAX_TITLE) -> str:
    """A frontmatter value: double quotes, and nothing okf.py cannot read back (no double quote, no backslash)."""
    return '"' + clean(text, limit).replace('"', "'").replace("\\", "/") + '"'


def stamp(seconds: int) -> str:
    """H:MM:SS for a whole number of seconds."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def seconds_of(text: str) -> int:
    """Whole seconds of an H:MM:SS or M:SS timestamp."""
    parts = [int(p) for p in text.split(":")]
    total = 0
    for part in parts:
        total = total * 60 + part
    return total


def duration_text(seconds: int) -> str:
    """The duration as check_kb.py reads it: M:SS, or H:MM:SS from an hour on."""
    return stamp(seconds)[2:] if seconds < 3600 else stamp(seconds)


def slugify(text: str) -> str:
    """okf.slug of a title, or "" when it has no letters or digits."""
    return okf.slug(clean(text, MAX_TITLE))


def render(*, youtube_id: str, title: str, channel: str, published: str, duration: int, segments) -> str:
    """The raw page for one video. segments is (seconds, text) pairs. Raises RawError on a value the format refuses."""
    if not okf.YOUTUBE_ID.match(youtube_id):
        raise RawError(f"the video id {youtube_id!r} is not 11 characters of letters, digits, - and _")
    if published and not DATE.match(published):
        raise RawError("published must be YYYY-MM-DD or empty")
    if not 0 <= int(duration) <= MAX_SECONDS:
        raise RawError("duration is outside 0 to a day")
    if not 1 <= len(segments) <= MAX_SEGMENTS:
        raise RawError(f"a transcript has 1 to {MAX_SEGMENTS} segments")
    lines = [
        "---",
        f"type: {RAW_TYPE}",
        "immutable: true",
        f"youtube_id: {youtube_id}",
        f"title: {front(title)}",
        f"channel: {front(channel, MAX_CHANNEL)}",
        f"published: {published}" if published else 'published: ""',
        f"duration: {duration_text(int(duration))}",
        "---",
        "",
    ]
    for seconds, text in segments:
        body = clean(text, MAX_SEGMENT_CHARS)
        if body:
            lines.append(f"[{stamp(int(seconds))}] {body}")
    return "\n".join(lines) + "\n"


def parse(text: str, rel: str) -> Raw:
    """A raw page read back. Raises RawError for a page that is not a raw transcript in the format."""
    try:
        meta, body, _first = okf.split_frontmatter(text, rel)
    except okf.BundleError as exc:
        raise RawError(str(exc)) from exc
    if meta.get("type") != RAW_TYPE:
        raise RawError(f"{rel}: the type is not {RAW_TYPE!r}")
    video = meta.get("youtube_id", "")
    if not isinstance(video, str) or not okf.YOUTUBE_ID.match(video):
        raise RawError(f"{rel}: youtube_id is not a video id")
    published = meta.get("published", "")
    if not isinstance(published, str) or (published and not DATE.match(published)):
        raise RawError(f"{rel}: published must be YYYY-MM-DD or empty")
    title = meta.get("title", "")
    channel = meta.get("channel", "")
    if not isinstance(title, str) or not isinstance(channel, str):
        raise RawError(f"{rel}: title and channel must be text")
    duration = meta.get("duration", "0:00")
    if not isinstance(duration, str) or not re.fullmatch(r"(?:\d{1,2}:)?\d{1,2}:\d{2}", duration):
        raise RawError(f"{rel}: duration must read M:SS or H:MM:SS")
    segments = []
    for number, line in enumerate(body.split("\n"), 1):
        if not line.strip():
            continue
        match = SEGMENT.match(line)
        if match is None:
            raise RawError(f"{rel}: line {number} is not a [H:MM:SS] segment")
        segments.append(Segment(seconds_of(match.group(1)), match.group(2)))
        if len(segments) > MAX_SEGMENTS:
            raise RawError(f"{rel}: more than {MAX_SEGMENTS} segments")
    if not segments:
        raise RawError(f"{rel}: no segments")
    return Raw(video, title, channel, published, seconds_of(duration), tuple(segments))


def load_dir(directory) -> dict:
    """Every raw transcript in a raw/ folder, by file stem. A file that is not one is an error, not skipped."""
    raws = {}
    root = Path(directory)
    if not root.is_dir():
        raise RawError(f"{directory}: not a directory")
    for path in sorted(root.glob("*.md")):
        rel = path.name
        try:
            text = okf.read_regular(str(path))
        except okf.BundleError as exc:
            raise RawError(f"{rel}: {exc}") from exc
        raws[path.stem] = parse(text, rel)
    return raws
