"""The channel feed check: read each channel's public feed and write the videos or episodes it lists, newest first.

    python3 tools/feed.py --channels channels.json --out feed-out [--known raw/manifest.json]

It needs no API key. A YouTube channel is read from its Atom feed, and a podcast feed from its RSS. It writes
``feed-out/feed.json``, a schema-1 object::

    {"schema": 1, "entries": [{"kind", "channel", "id", "published", "url"}, ...]}

at most MAX_ENTRIES entries. The workflow (.github/workflows/feed.yml) reads that file in a second job, which holds the
only write grant and opens one issue per entry. An issue's title is ``add video ID from CHANNEL to the knowledge base`` (or
``add episode ID from CHANNEL ...``), so one video listed for two channels is two issues. Its body holds the link and the
date, never the video's title: that is text from outside the repo, and it does not reach an issue (docs/RECIPES.md).
This script runs repo code, so it holds no write grant.

Refusals: a URL that is not https, a redirect that leaves https, a body over MAX_FEED_BYTES, and any DOCTYPE in the XML.
Stdlib only.
"""

import argparse
import base64
import email.utils
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))  # tools/: channels, rawfmt
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the example root: okf.py

import channels  # noqa: E402
import okf  # noqa: E402

SCHEMA = 1
MAX_FEED_BYTES = 1024 * 1024
MAX_PER_FEED = 50
MAX_ENTRIES = 200
TIMEOUT_SECONDS = 20
USER_AGENT = "youtube-kb-feed-check/1"
ATOM = "{http://www.w3.org/2005/Atom}"
YT = "{http://www.youtube.com/xml/schemas/2015}"
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


class FeedError(Exception):
    """A feed that is not read: refused, too large, not XML, or not in a shape the check knows."""


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to an https URL, and gives up after a few."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise FeedError(f"a redirect to a URL that is not https is refused: {code}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str) -> bytes:
    """The body of an https feed, at most MAX_FEED_BYTES. Any other scheme, or a larger body, raises FeedError."""
    if not url.startswith("https://"):
        raise FeedError("the feed URL is not https")
    opener = urllib.request.build_opener(_HttpsOnly)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            data = response.read(MAX_FEED_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise FeedError(f"the feed could not be read: {type(exc).__name__}") from exc
    if len(data) > MAX_FEED_BYTES:
        raise FeedError(f"the feed is larger than {MAX_FEED_BYTES} bytes")
    return data


def parse_xml(data: bytes) -> ET.Element:
    """The root element of a feed. A DOCTYPE is refused before the parser sees it."""
    if len(data) > MAX_FEED_BYTES:
        raise FeedError("the feed is larger than the limit")
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise FeedError("a feed with a DOCTYPE or an entity is refused")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise FeedError(f"the feed is not XML: {exc.code}") from exc


def day(text: str) -> str:
    """YYYY-MM-DD of an ISO 8601 or RFC 822 date, or "" when it reads as neither."""
    if not text:
        return ""
    head = text[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", head):
        try:
            datetime.strptime(head, "%Y-%m-%d")
            return head
        except ValueError:
            return ""
    try:
        return email.utils.parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return ""


def episode_id(channel_id: str, key: str) -> str:
    """An 11-character id for a podcast episode, derived from its feed and its guid or link: not a YouTube id."""
    digest = hashlib.sha256(f"{channel_id}\n{key}".encode("utf-8")).digest()[:8]
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def https_link(text: str) -> str:
    """The link if it is an https URL with no spaces, quotes or angle brackets; "" otherwise."""
    if not text or len(text) > 300 or re.search(r"[\s\"<>\\]", text) or not text.startswith("https://"):
        return ""
    return text


def parse_atom(root: ET.Element, channel: channels.Channel) -> list:
    """The videos of a YouTube Atom feed: one entry per video, its id from yt:videoId."""
    entries = []
    for node in root.findall(f"{ATOM}entry"):
        video = (node.findtext(f"{YT}videoId") or "").strip()
        if not VIDEO_ID.match(video):
            continue
        entries.append({
            "kind": "channel", "channel": channel.name, "id": video,
            "published": day((node.findtext(f"{ATOM}published") or "").strip()),
            "url": f"https://www.youtube.com/watch?v={video}",
        })
    return entries


def parse_rss(root: ET.Element, channel: channels.Channel) -> list:
    """The episodes of a podcast RSS feed. The id is derived from the guid (or the link); the url is the episode's https link."""
    entries = []
    for node in root.iter("item"):
        link = https_link((node.findtext("link") or "").strip())
        guid = (node.findtext("guid") or "").strip() or link
        if not guid:
            continue
        entries.append({
            "kind": "podcast-feed", "channel": channel.name, "id": episode_id(channel.id, guid),
            "published": day((node.findtext("pubDate") or "").strip()), "url": link,
        })
    return entries


def entries_of(data: bytes, channel: channels.Channel) -> list:
    """The entries of one feed, newest first and at most MAX_PER_FEED. An unknown shape raises FeedError."""
    root = parse_xml(data)
    if channel.kind == "channel":
        if root.tag != f"{ATOM}feed":
            raise FeedError("a channel feed is not an Atom feed")
        entries = parse_atom(root, channel)
    else:
        if root.tag.rsplit("}", 1)[-1] != "rss":
            raise FeedError("a podcast feed is not an RSS feed")
        entries = [e for e in parse_rss(root, channel) if e["url"]]
    entries.sort(key=lambda e: (e["published"], e["id"]), reverse=True)
    return entries[:MAX_PER_FEED]


def build(chans, fetcher=None, known=frozenset()) -> dict:
    """The feed.json object for the channels: every feed read, the ids in known left out, newest first, at most MAX_ENTRIES.

    One entry per video per channel: a video that two channels list is listed for each. A feed that cannot be read
    raises FeedError: the check fails loudly rather than writing a partial list.
    """
    read = fetcher or fetch  # looked up now, so a caller (or a test) that replaces fetch is the one read
    entries, seen = [], set()
    for channel in chans:
        for entry in entries_of(read(channel.feed), channel):
            key = (entry["id"], channel.id)
            if entry["id"] in known or key in seen:
                continue
            seen.add(key)
            entries.append(entry)
    entries.sort(key=lambda e: (e["published"], e["id"]), reverse=True)
    return {"schema": SCHEMA, "entries": entries[:MAX_ENTRIES]}


def known_ids(path) -> frozenset:
    """The youtube_id of each entry in a raw/manifest.json, or none when the file is absent. A file that is not one is an error."""
    if not os.path.exists(path):
        return frozenset()
    try:
        data = json.loads(okf.read_regular(str(path)))
    except (okf.BundleError, ValueError) as exc:
        raise FeedError(f"{path}: not a manifest: {exc}") from exc
    if not isinstance(data, list):
        raise FeedError(f"{path}: a manifest is a list")
    ids = set()
    for item in data:
        if not isinstance(item, dict) or not VIDEO_ID.match(str(item.get("youtube_id", ""))):
            raise FeedError(f"{path}: an entry has no valid youtube_id")
        ids.add(item["youtube_id"])
    return frozenset(ids)


def write(out_dir, document: dict) -> Path:
    """feed.json in out_dir, which must be new or empty. Returns the path written."""
    out = Path(out_dir)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise FeedError(f"{out_dir}: the output folder must be new or empty")
    out.mkdir(parents=True, exist_ok=True)
    path = out / "feed.json"
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read the channel feeds and write feed.json.")
    parser.add_argument("--channels", required=True, help="the channels.json file")
    parser.add_argument("--out", required=True, help="the folder for feed.json: new or empty")
    parser.add_argument("--known", default="", help="a raw/manifest.json whose videos are left out")
    args = parser.parse_args(argv)
    try:
        chans = channels.load(args.channels)
        document = build(chans, known=known_ids(args.known) if args.known else frozenset())
        path = write(args.out, document)
    except (channels.ChannelError, FeedError) as exc:
        print(f"feed: refused: {exc}", file=sys.stderr)
        return 1
    print(f"feed: {len(document['entries'])} entries from {len(chans)} feed(s) written to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
