"""Finds new videos: each channel's RSS feed plus kb/backfill.txt; emits every video not yet transcribed."""

import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

from kblib import ROOT, VIDEO_ID, out, raw_path

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
CHANNEL = r"UC[A-Za-z0-9_-]{22}"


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
    found, tried, failed = [], 0, 0
    for ch in filter(None, lines("channels.txt")):
        if not re.fullmatch(CHANNEL, ch):
            print(f"skipping {ch!r}: use the channel id (UC...), see kb/channels.txt")
            continue
        url = f"https://www.youtube.com/feeds/videos.xml?channel_id={ch}"
        tried += 1
        try:  # one gone or failing channel leaves the others and the backfill
            with urllib.request.urlopen(url, timeout=60) as r:
                found += parse_feed(r.read())
        except Exception as e:
            failed += 1
            print(f"skipping {ch}: {e}")
    if tried and failed == tried:
        print(f"all {tried} channels failed: YouTube is unreachable or every id in kb/channels.txt is wrong")
        return 1
    for v in filter(None, lines("backfill.txt")):
        vid = v.rsplit("v=", 1)[-1].rsplit("/", 1)[-1][:11]
        if VIDEO_ID.fullmatch(vid):
            found.append({"id": vid, "data": {}})
    new = [f for f in found if not raw_path(f["id"]).exists() and not (ROOT / "sources" / f"{f['id']}.md").exists()]
    out("items.jsonl", new)
    print(f"{len(found)} videos seen, {len(new)} not transcribed yet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
