"""The rules a game folder must meet, for check.py (verify) and build.py (the gallery): fields, engine, cover, banned calls."""

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / "games"
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
FIELDS = {"title": 40, "by": 39, "model": 60, "style": 40, "engine": 20, "twist": 120, "about": 240, "controls": 120,
          "remix_of": 40}
ENGINES = {"kit"} | {k for k in json.loads((ROOT / "arcade" / "engines.json").read_text()) if not k.startswith("_")}
MAX_JS = 60_000
MAX_SVG = 40_000
# A cover is a picture for the gallery card, shown as an image (where no script in it runs). Only drawing elements.
SVG_TAGS = {"svg", "g", "defs", "title", "desc", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path",
            "text", "tspan", "linearGradient", "radialGradient", "stop", "filter", "feGaussianBlur", "feMerge",
            "feMergeNode", "feOffset", "feFlood", "feComposite", "feBlend", "feColorMatrix", "clipPath", "mask",
            "pattern", "use", "symbol"}
# A game draws on its canvas with the kit or its engine and touches nothing else: no page, no network, no storage,
# no globals.
# The page's Content-Security-Policy blocks network use and eval as well; this list keeps games readable for review.
# A class may have a constructor; reaching one through a value (x.constructor, x["constructor"]) is refused.
BANNED = re.compile(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|importScripts|sendBeacon|eval|Function|Worker|"
                    r"SharedWorker|postMessage|innerHTML|outerHTML|insertAdjacentHTML|document\.write|cookie|"
                    r"window|document|globalThis|self|top|parent|opener|frames|Reflect|Proxy|__proto__|prototype|"
                    r"localStorage|sessionStorage|navigator|location|indexedDB|RTCPeerConnection|ownerDocument|"
                    r"defaultView|getRootNode|parentNode|parentElement|ownerSVGElement)\b|\.canvas\b|"
                    r"\.\s*constructor\b|[\"'`]constructor[\"'`]|"
                    r"\bimport\s*[({\"'*]|https?:|//\s*@|(?i:<\s*/?\s*script)")
ESCAPE = re.compile(r"\\(?:u\{([0-9a-fA-F]{1,6})\}|u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))")


def spelled(js: str) -> str:
    """The code with its \\u and \\x escapes read as the characters they spell, so an escaped name is still that name."""
    def char(m):
        n = int(m.group(1) or m.group(2) or m.group(3), 16)
        return chr(n) if n <= 0x10FFFF and n not in (10, 13) else " "
    return ESCAPE.sub(char, js)


def problems(folder: Path) -> list[str]:
    """What is wrong with one games/<slug>/ folder; empty when it is a valid game."""
    out = []
    name = folder.name
    if not SLUG.fullmatch(name):
        out.append(f"{name}: folder names are lowercase words joined by dashes, 2 to 40 characters")
    files = sorted(p.name for p in folder.iterdir())
    if files not in (["game.js", "game.json"], ["cover.svg", "game.js", "game.json"]):
        out.append(f"{name}: a game folder holds exactly game.js and game.json, and may add cover.svg "
                   f"(found {', '.join(files)})")
    for p in folder.iterdir():
        if p.is_symlink() or not p.is_file():
            out.append(f"{name}/{p.name}: only plain files")
    try:
        meta = json.loads((folder / "game.json").read_text())
    except (OSError, ValueError) as e:
        return out + [f"{name}/game.json: not valid JSON ({e})"]
    if not isinstance(meta, dict):
        return out + [f"{name}/game.json: must be an object"]
    for key, limit in FIELDS.items():
        v = meta.get(key)
        if not isinstance(v, str) or len(v) > limit or (key not in ("remix_of",) and not v.strip()):
            out.append(f"{name}/game.json: {key} must be text of at most {limit} characters")
    if not isinstance(meta.get("issue"), int) or meta.get("issue", -1) < 0:
        out.append(f"{name}/game.json: issue must be the request's issue number")
    if isinstance(meta.get("engine"), str) and meta["engine"] not in ENGINES:
        out.append(f"{name}/game.json: engine must be one of {', '.join(sorted(ENGINES))}")
    if isinstance(meta.get("by"), str) and not LOGIN.fullmatch(meta["by"]):
        out.append(f"{name}/game.json: by must be the requester's GitHub login, without @")
    extra = set(meta) - set(FIELDS) - {"issue"}
    if extra:
        out.append(f"{name}/game.json: unknown fields {sorted(extra)}")
    try:
        js = (folder / "game.js").read_text()
    except (OSError, UnicodeDecodeError):
        return out + [f"{name}/game.js: missing or not text"]
    if len(js.encode()) > MAX_JS:
        out.append(f"{name}/game.js: {len(js.encode())} bytes, the limit is {MAX_JS}")
    if meta.get("engine") == "kit" and "Arcade.run(" not in js:
        out.append(f"{name}/game.js: a kit game starts with Arcade.run({{ setup, update, draw }})")
    if meta.get("engine") not in (None, "kit") and "Arcade.over(" not in js:
        out.append(f"{name}/game.js: an engine game calls Arcade.over(score) when a round ends")
    plain = spelled(js)
    for m in BANNED.finditer(plain):
        line = plain.count("\n", 0, m.start()) + 1
        out.append(f"{name}/game.js:{line}: {m.group(0)!r} is not allowed (in code, strings and comments alike); "
                   "use only the kit, your engine and Arcade")
    if (folder / "cover.svg").is_file():
        out += [f"{name}/cover.svg: {p}" for p in cover_problems((folder / "cover.svg").read_bytes())]
    return out


def cover_problems(data: bytes) -> list[str]:
    """What is wrong with a cover.svg: too big, not an SVG, or anything that is not drawing (script, events, links)."""
    if len(data) > MAX_SVG:
        return [f"{len(data)} bytes, the limit is {MAX_SVG}"]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return ["must be UTF-8 text"]
    if "\\" in text:
        return ["no backslashes: CSS escapes could spell a link"]
    if re.search(r"<!(DOCTYPE|ENTITY)|<\?xml-stylesheet", text, re.I):
        return ["no DOCTYPE, entities or stylesheets"]
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        return [f"not valid XML ({e})"]
    out = []
    if root.tag.split("}")[-1] != "svg":
        out.append("the root element must be <svg>")
    for el in root.iter():
        tag = el.tag.split("}")[-1] if isinstance(el.tag, str) else "?"
        if tag not in SVG_TAGS:
            out.append(f"<{tag}> is not allowed: draw with shapes, paths, text and gradients")
        for attr, value in el.attrib.items():
            a = attr.split("}")[-1].lower()
            if a.startswith("on") or (a == "href" and not value.startswith("#")) \
                    or re.search(r"url\((?!\s*['\"]?#)|javascript:|@import", value, re.I):
                out.append(f"<{tag} {a}> is not allowed: no events, links or outside pictures")
        if re.search(r"@import|url\((?!\s*['\"]?#)", el.text or "", re.I):
            out.append(f"<{tag}> text may not load anything")
    return sorted(set(out))


def games() -> list[tuple[str, dict]]:
    """Every valid game as (slug, metadata), newest request first."""
    out = []
    for folder in sorted(GAMES.iterdir()) if GAMES.is_dir() else []:
        if folder.is_dir() and not folder.is_symlink() and not problems(folder):
            out.append((folder.name, json.loads((folder / "game.json").read_text())))
    return sorted(out, key=lambda g: (-g[1]["issue"], g[0]))
