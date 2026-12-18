"""Lints the page and the Python: no inline script or style, no event attributes, no HTML written from data."""

import ast
import re
import sys
from pathlib import Path

HTML_BAD = [(re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.I), "an inline <script>: put code in a .js file"),
            (re.compile(r"<style\b|\sstyle=", re.I), "inline style: put it in style.css"),
            (re.compile(r"\son[a-z]+\s*=", re.I), "an event attribute (onclick=...): use addEventListener")]
JS_BAD = [(re.compile(r"\.(innerHTML|outerHTML)\b|insertAdjacentHTML|document\.write"),
           "HTML written from data: use textContent"),
          (re.compile(r"\beval\s*\(|new\s+Function\b"), "code built from a string")]


def problems(site: Path) -> list[str]:
    out = []
    for p in sorted(site.glob("*.html")):
        text = p.read_text(encoding="utf-8")
        out += [f"{p.name}: {why}" for rx, why in HTML_BAD if rx.search(text)]
        if "script-src 'self'" not in text:
            out.append(f"{p.name}: the Content-Security-Policy must keep script-src 'self'")
    for p in sorted(site.glob("*.js")):
        text = p.read_text(encoding="utf-8")
        out += [f"{p.name}: {why}" for rx, why in JS_BAD if rx.search(text)]
    return out


def main() -> int:
    found = problems(Path("site"))
    for p in sorted([*Path("scripts").glob("*.py"), *Path("tests").glob("*.py")]):
        try:
            ast.parse(p.read_text(encoding="utf-8"), str(p))
        except SyntaxError as e:
            found.append(f"{p}: {e.msg} (line {e.lineno})")
    for why in found:
        print(why)
    print("lint ok" if not found else f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
