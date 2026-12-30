"""Verify for README edits: every list entry is "- [Name](https://...) - Description.", no link twice, markers intact,
and the made-with-pivotal block holds only lines in the form discover.py writes."""

import re
import sys
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "README.md"
START, END = "<!-- made-with-pivotal:start -->", "<!-- made-with-pivotal:end -->"
URL = r"""https://[^\s()"'<>]+(?:\([^\s()"'<>]*\)[^\s()"'<>]*)*"""  # it may hold brackets in pairs, as Wikipedia's do
ENTRY = re.compile(rf"- \[[^\]]{{1,80}}\]\(({URL})\) - \S.{{4,300}}[.!?。！？]")
LISTED = re.compile(r"- \[([A-Za-z0-9-]+/[A-Za-z0-9._-]+)\]\(https://github\.com/\1\) - [^<>\[\]]{1,400}"
                    r"( \[Live site\]\(https://[^\s()<>]+\)\.)? ★ [0-9]+[^<>\[\]]*")
EMPTY = re.compile(r"No repos yet: be the first\. Add the topic `[a-z0-9-]{1,50}` to yours\.")


def problems(text: str) -> list[str]:
    out = []
    if text.count(START) != 1 or text.count(END) != 1:
        out.append("the made-with-pivotal markers must each appear once")
        return out
    head, rest = text.split(START)
    block, tail = rest.split(END)
    hand = head + tail
    for line in filter(None, (x.strip() for x in block.splitlines())):
        if not EMPTY.fullmatch(line) and not LISTED.fullmatch(line):
            out.append(f"the made-with-pivotal block holds a line discover.py does not write: {line[:60]}")
    heads = re.findall(r"^## (.+)$", hand, re.M)
    if twice := sorted({h for h in heads if heads.count(h) > 1}):
        out.append(f"a section is there twice: {', '.join(twice)}")
    if text.count("<!--") != 2:
        out.append("no comment beyond the two markers: it hides what comes after it")
    if "](http://" in text:
        out.append("links start with https://")
    seen = set()
    in_code = False
    for n, line in enumerate(hand.splitlines(), 1):
        if line.startswith("```"):
            in_code = not in_code
        if not in_code and re.match(r"\s*[*+] *\[|\s+- *\[|-\[", line):
            out.append(f"line {n}: an entry starts with '- [' ({line[:60]})")
        if not in_code and "![" in line and not line.startswith("# "):
            out.append(f"line {n}: no pictures below the title line")
        if in_code or not line.startswith("- [") or re.match(r"- \[[^\]]*\]\(#", line):
            continue
        m = ENTRY.fullmatch(line)
        if not m:
            out.append(f"line {n}: entries read '- [Name](https://link) - Description.', a quote in it as %27 ({line[:60]})")
            continue
        url = m.group(1).rstrip("/").lower()
        if url in seen:
            out.append(f"line {n}: {m.group(1)} is listed twice")
        seen.add(url)
    if in_code:
        out.append("a code block is not closed")
    if re.search(r"<(?!!--)[a-zA-Z/]", head + block + tail):
        out.append("no raw HTML in the README")
    return out


def main() -> int:
    found = problems(README.read_text())
    for p in found:
        print(p)
    print("ok: the list is well formed" if not found else f"{len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
