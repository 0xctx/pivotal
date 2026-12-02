"""channels.json: the channels and podcast feeds one knowledge base follows. Stdlib only.

The file is a JSON list of objects with the keys ``id``, ``name``, ``kind``, ``glossary`` and, for a podcast feed, ``feed``:

- ``kind`` is ``channel`` (a YouTube channel) or ``podcast-feed`` (an RSS feed of episodes).
- ``id`` of a channel is its YouTube channel id: ``UC`` and 22 more letters, digits, ``-`` or ``_``. Its feed is derived from
  the id, ``https://www.youtube.com/feeds/videos.xml?channel_id=ID``, and ``feed`` may repeat that URL or be left out.
- ``id`` of a podcast feed is a slug of the owner's choosing: lowercase letters, digits and hyphens. ``feed`` is its https URL.
- ``name`` is the channel's name as it shows on each page (plain text, up to 80 characters).
- ``glossary`` lists up to 50 spellings of names and terms the extraction should keep as written (each up to 80 characters).

``load`` refuses the whole file with every problem listed, so a typo never drops a channel silently.
"""

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the example root: okf.py

import okf  # noqa: E402
import rawfmt  # noqa: E402

KINDS = ("channel", "podcast-feed")
CHANNEL_ID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
SLUG_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_CHANNELS = 50
MAX_GLOSSARY = 50
MAX_GLOSSARY_CHARS = 80
MAX_FEED_URL = 300
KEYS = {"id", "name", "kind", "glossary"}
OPTIONAL = {"feed"}


class ChannelError(Exception):
    """A channels.json that is not read: the message lists every problem found."""


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    kind: str
    feed: str
    glossary: tuple = field(default_factory=tuple)


def feed_url(channel_id: str) -> str:
    """The public Atom feed of a YouTube channel. It needs no API key."""
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def _plain(value, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and rawfmt.clean(value, limit) == value.strip()


def _https_url(value) -> bool:
    if not isinstance(value, str) or not value or len(value) > MAX_FEED_URL or re.search(r"\s", value):
        return False
    parts = urlsplit(value)
    return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc and not parts.fragment


def parse(data) -> list:
    """The channels of a decoded channels.json. Raises ChannelError listing every problem."""
    problems = []
    if not isinstance(data, list) or not 1 <= len(data) <= MAX_CHANNELS:
        raise ChannelError(f"channels.json must be a list of 1 to {MAX_CHANNELS} channels")
    channels, seen = [], set()
    for index, item in enumerate(data, 1):
        where = f"channel {index}"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be an object")
            continue
        keys = set(item)
        if not KEYS <= keys or not keys <= KEYS | OPTIONAL:
            problems.append(f"{where}: keys must be {', '.join(sorted(KEYS))}, and feed is optional")
            continue
        name, kind, ident = item["name"], item["kind"], item["id"]
        glossary = item["glossary"]
        if not _plain(name, rawfmt.MAX_CHANNEL):
            problems.append(f"{where}: name must be plain text of 1 to {rawfmt.MAX_CHANNEL} characters")
        if kind not in KINDS:
            problems.append(f"{where}: kind must be one of {', '.join(KINDS)}")
            continue
        if kind == "channel":
            if not isinstance(ident, str) or not CHANNEL_ID.match(ident):
                problems.append(f"{where}: id must be a YouTube channel id: UC and 22 more characters")
                continue
            derived = feed_url(ident)
            if "feed" in item and item["feed"] != derived:
                problems.append(f"{where}: feed must be {derived} or left out")
                continue
            feed = derived
        else:
            if not isinstance(ident, str) or not SLUG_ID.match(ident):
                problems.append(f"{where}: id must be a slug of lowercase letters, digits and hyphens")
                continue
            if not _https_url(item.get("feed")):
                problems.append(f"{where}: a podcast-feed needs feed, an https URL with no spaces or credentials")
                continue
            feed = item["feed"]
        if not isinstance(glossary, list) or len(glossary) > MAX_GLOSSARY or not all(
                _plain(term, MAX_GLOSSARY_CHARS) for term in glossary):
            problems.append(f"{where}: glossary must be a list of up to {MAX_GLOSSARY} plain strings of up to "
                            f"{MAX_GLOSSARY_CHARS} characters")
            continue
        if ident in seen:
            problems.append(f"{where}: the id {ident!r} is listed twice")
            continue
        seen.add(ident)
        if _plain(name, rawfmt.MAX_CHANNEL):
            channels.append(Channel(ident, name, kind, feed, tuple(glossary)))
    if problems:
        raise ChannelError("; ".join(problems))
    return channels


def load(path) -> list:
    """The channels of a channels.json file on disk, read as a regular file (no symlink, no FIFO)."""
    try:
        text = okf.read_regular(str(path))
    except okf.BundleError as exc:
        raise ChannelError(f"{path}: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ChannelError(f"{path}: not JSON: {exc}") from exc
    return parse(data)
