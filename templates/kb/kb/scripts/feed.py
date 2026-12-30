"""Finds new videos: each channel's RSS feed plus kb/backfill.txt; emits every video not yet transcribed."""

import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from kblib import ROOT, VIDEO_ID, out, raw_path

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
CHANNEL = r"UC[A-Za-z0-9_-]{22}"
VIDEO = re.compile(r"(?:(?:https?://)?(?:[a-z]+\.)?(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:live/|shorts/|embed/|v/|watch/?\?(?:[^\s#]*&)?v=)))?"
                   r"([A-Za-z0-9_-]{11})(?:[?&/].*)?")


def parse_feed(xml: bytes) -> list[dict]:
    root = ET.fromstring(xml)
    rows = []
    for e in root.findall("a:entry", NS):
        vid = e.findtext("yt:videoId", "", NS)
        if not VIDEO_ID.fullmatch(vid):
            continue
        link = (e.find("a:link", NS).get("href") or "") if e.find("a:link", NS) is not None else ""
        if "/shorts/" in link:
            continue
        rows.append({"id": vid, "data": {"title": e.findtext("a:title", "", NS)[:300],
                                         "published": e.findtext("a:published", "", NS)[:25],
                                         "channel": root.findtext("a:title", "", NS)[:100]}})
    return rows


def lines(name: str) -> list[str]:
    p = ROOT / name
    return [x.split("#")[0].strip() for x in p.read_text().splitlines()] if p.exists() else []


def main() -> int:
    found, tried, failed, busy, wrong = [], 0, 0, False, []
    for line in filter(None, lines("channels.txt")):
        m = re.fullmatch(rf"(?:https?://(?:www\.)?youtube\.com/channel/)?({CHANNEL})(?:[/?].*)?", line)
        if not m:
            wrong.append(f"kb/channels.txt: {line[:60]!r} is not a channel id. It starts with UC: on the channel page, About > "
                         "Share > Copy channel ID")
            continue
        ch = m.group(1)
        url = f"https://www.youtube.com/feeds/videos.xml?channel_id={ch}"
        tried += 1
        try:  # one gone or failing channel leaves the others and the backfill
            with urllib.request.urlopen(url, timeout=60) as r:
                found += parse_feed(r.read())
        except Exception as e:
            failed += 1
            busy = busy or not isinstance(e, urllib.error.HTTPError) or e.code == 429 or e.code >= 500
            print(f"skipping {ch}: {e}")
    for v in filter(None, lines("backfill.txt")):
        if m := VIDEO.fullmatch(v):
            found.append({"id": m.group(1), "data": {}})
        else:
            wrong.append(f"kb/backfill.txt: {v[:60]!r} is not one video. Use its address or its id, one per line")
    if wrong:  # the queue takes nothing from a failed run, so the line is mended before anything starts
        print("\n".join(wrong))
        return 1
    new = [f for f in found if not raw_path(f["id"]).exists() and not (ROOT / "sources" / f"{f['id']}.md").exists()]
    if tried and failed == tried and not new:
        print(f"no answer for any of the {tried} channels: " + ("YouTube is busy or out of reach, so this waits" if busy
              else "every id in kb/channels.txt is wrong"))
        return 75 if busy else 1  # 75: try later
    out("items.jsonl", new)
    print(f"{len(found)} videos seen, {len(new)} not transcribed yet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
