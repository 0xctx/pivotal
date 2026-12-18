"""The rules a game folder must meet, shared by check.py (verify) and build.py (the gallery): fields, sizes, banned calls."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / "games"
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
FIELDS = {"title": 40, "by": 39, "model": 60, "style": 40, "twist": 120, "about": 240, "controls": 120, "remix_of": 40}
MAX_JS = 60_000
# A game draws on its canvas with the kit and touches nothing else: no page, no network, no storage, no globals.
# The page's Content-Security-Policy blocks network use as well; this list keeps games readable for review.
BANNED = re.compile(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|importScripts|sendBeacon|eval|Function|Worker|"
                    r"SharedWorker|postMessage|innerHTML|outerHTML|insertAdjacentHTML|document\.write|cookie|"
                    r"window|document|globalThis|self|top|parent|opener|frames|Reflect|Proxy|constructor|__proto__|prototype|"
                    r"localStorage|sessionStorage|navigator|location|indexedDB|RTCPeerConnection|ownerDocument|"
                    r"defaultView|getRootNode|parentNode|parentElement|ownerSVGElement)\b|\.canvas\b|"
                    r"\bimport\s*[({\"'*]|https?:|//\s*@|(?i:<\s*/?\s*script)")


def problems(folder: Path) -> list[str]:
    """What is wrong with one games/<slug>/ folder; empty when it is a valid game."""
    out = []
    name = folder.name
    if not SLUG.fullmatch(name):
        out.append(f"{name}: folder names are lowercase words joined by dashes, 2 to 40 characters")
    files = sorted(p.name for p in folder.iterdir())
    if files != ["game.js", "game.json"]:
        out.append(f"{name}: a game folder holds exactly game.js and game.json (found {', '.join(files)})")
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
    if isinstance(meta.get("by"), str) and not LOGIN.fullmatch(meta["by"]):
        out.append(f"{name}/game.json: by must be the requester's GitHub login, without @")
    if meta.get("remix_of") and not (GAMES / str(meta["remix_of"]) / "game.json").is_file():
        out.append(f"{name}/game.json: remix_of names no game in games/")
    extra = set(meta) - set(FIELDS) - {"issue"}
    if extra:
        out.append(f"{name}/game.json: unknown fields {sorted(extra)}")
    try:
        js = (folder / "game.js").read_text()
    except (OSError, UnicodeDecodeError):
        return out + [f"{name}/game.js: missing or not text"]
    if len(js.encode()) > MAX_JS:
        out.append(f"{name}/game.js: {len(js.encode())} bytes, the limit is {MAX_JS}")
    if "Arcade.run(" not in js:
        out.append(f"{name}/game.js: must start the game with Arcade.run({{ setup, update, draw }})")
    for m in BANNED.finditer(js):
        line = js.count("\n", 0, m.start()) + 1
        out.append(f"{name}/game.js:{line}: {m.group(0)!r} is not allowed; draw with the kit and use nothing else")
    return out


def games() -> list[tuple[str, dict]]:
    """Every valid game as (slug, metadata), newest request first."""
    out = []
    for folder in sorted(GAMES.iterdir()) if GAMES.is_dir() else []:
        if folder.is_dir() and not folder.is_symlink() and not problems(folder):
            out.append((folder.name, json.loads((folder / "game.json").read_text())))
    return sorted(out, key=lambda g: (-g[1]["issue"], g[0]))
