"""Lints the page and the Python: no inline script or style, no event attributes, no HTML written from data."""

import ast
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

HTML_BAD = [(re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>", re.I), "an inline <script>: put code in a .js file"),
            (re.compile(r"""<script\b[^>]*\bsrc=["']?\s*(?:[a-z]+:|//)""", re.I), "a script from another address"),
            (re.compile(r"<style\b|\sstyle=", re.I), "inline style: put it in style.css"),
            (re.compile(r"\son[a-z]+\s*=", re.I), "an event attribute (onclick=...): use addEventListener")]
POLICY = {"default-src": "'none'", "script-src": "'self'", "style-src": "'self'", "connect-src": "{{connect}}",
          "base-uri": "'none'", "form-action": "'none'"}  # what a page may load and reach; build.py fills in {{connect}}
MORE = {"img-src"}  # what else the policy may name: a stricter rule for scripts could quietly be a looser one
JS_BAD = [(re.compile(r"\.(innerHTML|outerHTML)\b|insertAdjacentHTML|document\.write"),
           "HTML written from data: use textContent"),
          (re.compile(r"\beval\s*\(|new\s+Function\b"), "code built from a string")]


class Policies(HTMLParser):
    """The page's Content-Security-Policy tags as a browser obeys them: in the head itself, before anything that loads.
    One in a comment, in a title or in the body is not there."""

    def __init__(self, text: str):
        super().__init__()
        self.found, self.head, self.title, self.begun = [], False, False, False
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self.title = True
        elif not self.title:  # any other tag ends the head, or loads something the policy would come too late for
            self.head = tag == "head" and not self.begun or self.head and tag == "meta"
            self.begun = self.begun or tag != "html"
        if self.head and not self.title and tag == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy":
            self.found.append(a.get("content") or "")

    def handle_endtag(self, tag):
        self.title = self.title and tag != "title"
        self.head = self.head and tag != "head"

    def handle_data(self, data):
        self.head = self.head and (self.title or not data.strip())
        self.begun = self.begun or bool(data.strip())  # a <head> after this is no head to a browser


def problems(site: Path) -> list[str]:
    out = []
    for p in sorted(site.rglob("*.html")):
        text = p.read_text(encoding="utf-8")
        out += [f"{p.name}: {why}" for rx, why in HTML_BAD if rx.search(text)]
        policy = Policies(text).found
        pairs = [(r.split(None, 1) + [""])[:2] for r in (policy[0] if policy else "").split(";") if r.strip()]
        rules = dict(pairs)
        if len(policy) != 1 or len(rules) != len(pairs) or set(rules) - set(POLICY) - MORE:
            out.append(f"{p.name}: one Content-Security-Policy, each rule once, and only {', '.join([*POLICY, *sorted(MORE)])}")
        out += [f"{p.name}: the Content-Security-Policy must keep {k} {v}" for k, v in POLICY.items()
                if rules.get(k, "").strip() != v]
    for p in sorted(x for x in site.rglob("*") if x.suffix in (".js", ".mjs")):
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
