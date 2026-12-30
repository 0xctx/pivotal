"""The tracker's shared rules: reading sources.toml, picking a number out of JSON, the CSV history, alert checks."""

import csv
import math
import re
import tomllib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "track" / "sources.toml"
DATA = ROOT / "data"
SERIES = DATA / "series"
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
URL = re.compile(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?(/[^\s\"'<>]*)?")
MAX_SERIES = 40


class SourceError(ValueError):
    pass


def load(path: Path = SOURCES) -> list[dict]:
    """sources.toml, checked: every series has an id, a title and exactly one way to read its number."""
    try:
        doc = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise SourceError(f"{path.name}: {e}") from e
    series = doc.get("series", [])
    if not isinstance(series, list) or not series or len(series) > MAX_SERIES:
        raise SourceError(f"sources.toml needs 1 to {MAX_SERIES} [[series]] tables")
    seen, out = set(), []
    for i, s in enumerate(series):
        where = f"series {i + 1}"
        if not isinstance(s, dict):
            raise SourceError(f"{where}: must be a table")
        extra = set(s) - {"id", "title", "unit", "url", "value", "count", "sum", "field", "top", "where", "github_stars", "alert"}
        if extra:
            raise SourceError(f"{where}: unknown keys {sorted(extra)}")
        sid = s.get("id", "")
        if not isinstance(sid, str) or not ID.fullmatch(sid) or sid in seen:
            raise SourceError(f"{where}: id must be unique, lowercase words joined by dashes")
        seen.add(sid)
        if not isinstance(s.get("title"), str) or not 0 < len(s["title"]) <= 80:
            raise SourceError(f"{sid}: title must be 1 to 80 characters")
        if not isinstance(s.get("unit", ""), str) or len(s.get("unit", "")) > 20:
            raise SourceError(f"{sid}: unit must be at most 20 characters")
        ways = [k for k in ("value", "count", "sum", "github_stars") if k in s]
        if len(ways) != 1:
            raise SourceError(f"{sid}: give exactly one of value, count, sum or github_stars")
        if ways[0] == "github_stars":
            if not isinstance(s["github_stars"], str) or not REPO.fullmatch(s["github_stars"]) or "url" in s:
                raise SourceError(f"{sid}: github_stars is owner/repo, with no url")
        elif not isinstance(s.get("url"), str) or not URL.fullmatch(s["url"]):
            raise SourceError(f"{sid}: url must be an https address")
        elif not isinstance(s[ways[0]], str):
            raise SourceError(f"{sid}: {ways[0]} must be a path such as data.0.price")
        if "where" in s and (ways[0] not in ("count", "sum") or not isinstance(s["where"], dict)):
            raise SourceError(f"{sid}: where goes with count or sum, as {{ \"path\" = \"value\" }}")
        if (ways[0] == "sum") != ("field" in s) or ("top" in s and ways[0] != "sum"):
            raise SourceError(f"{sid}: sum needs field (the number inside each item); top goes with sum")
        if "field" in s and not isinstance(s["field"], str) or "top" in s and not (
                isinstance(s["top"], int) and not isinstance(s["top"], bool) and 1 <= s["top"] <= 100):
            raise SourceError(f"{sid}: field is a path such as tvl; top is a whole number from 1 to 100")
        alert = s.get("alert", {})
        if not isinstance(alert, dict) or set(alert) - {"above", "below", "change_pct"} or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in alert.values()):
            raise SourceError(f"{sid}: alert takes above, below or change_pct, each a number")
        out.append(s)
    return out


def dig(doc, path: str):
    """The value at a dotted path: keys, or list positions as numbers. An empty path is the document itself."""
    cur = doc
    for part in [p for p in path.split(".") if p] if path else []:
        if isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise SourceError(f"nothing at {path!r} (stopped at {part!r})")
    return cur


def has(item, path: str) -> bool:
    try:
        dig(item, path)
    except SourceError:
        return False
    return True


def plain(v) -> str:
    """A value as text, with true and false written as JSON does."""
    return str(v).lower() if isinstance(v, bool) else str(v)


def number(item, path: str) -> float | None:
    """The number at path inside one list item, or None when it is missing or not a number (that item is skipped)."""
    try:
        v = dig(item, path)
    except SourceError:
        return None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def reading(s: dict, doc) -> float:
    """The number a series reads from the JSON its URL returned."""
    if "github_stars" in s:
        v = dig(doc, "stargazers_count")
    elif "count" in s or "sum" in s:
        path = s.get("count", s.get("sum"))
        items = dig(doc, path)
        if not isinstance(items, list):
            raise SourceError(f"{path!r} is not a list")
        conds = (s.get("where") or {}).items()
        for k, _ in conds:  # a renamed field would count nothing and draw a crash that did not happen
            if items and not any(has(it, k) for it in items):
                raise SourceError(f"no item in {path!r} has {k!r}")

        def keep(it):
            try:
                return all(plain(dig(it, k)) == plain(v) for k, v in conds)
            except SourceError:
                return False
        kept = [it for it in items if keep(it)]
        if "count" in s:
            v = len(kept)
        else:
            nums = sorted((n for it in kept if (n := number(it, s["field"])) is not None), reverse=True)
            if not nums:
                raise SourceError(f"no item in {path!r} has a number at {s['field']!r}")
            if len(nums) < s.get("top", 0):  # half an answer would draw a crash that did not happen
                raise SourceError(f"only {len(nums)} item(s) in {path!r} have a number, fewer than top = {s['top']}")
            v = sum(nums[:s.get("top", len(nums))])
    else:
        v = dig(doc, s["value"])
        if isinstance(v, str):
            try:
                v = float(v)
            except ValueError:
                raise SourceError(f"{s['value']!r} is not a number") from None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise SourceError("the value is not a number")
    return float(v)


def url_of(s: dict) -> str:
    return f"https://api.github.com/repos/{s['github_stars']}" if "github_stars" in s else s["url"]


def at(when: str) -> datetime | None:
    """The time a row was written, or None when it is not one: a row edited by hand can hold anything."""
    try:
        return datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def history(sid: str) -> list[tuple[str, float]]:
    p = SERIES / f"{sid}.csv"
    if not p.is_file() or p.is_symlink():
        return []
    rows = []
    with p.open(newline="") as f:
        for row in csv.reader(f):
            if len(row) == 2 and at(row[0]):
                try:
                    value = float(row[1])
                except ValueError:
                    continue
                if math.isfinite(value):  # "nan" in a file edited by hand would stop the page from reading any chart
                    rows.append((row[0], value))
    return rows


def append(sid: str, when: str, value: float) -> None:
    p = SERIES / f"{sid}.csv"
    new = not p.exists()
    old = b"" if new else p.read_bytes()
    with p.open("a", newline="") as f:
        if old and not old.endswith(b"\n"):  # a file saved by hand: start on a line of its own
            f.write("\n")
        w = csv.writer(f)
        if new:
            w.writerow(["time", "value"])
        w.writerow([when, int(value) if value.is_integer() and abs(value) < 1e15 else repr(value)])


def show(v: float) -> str:
    """A number as a person writes it: 1,234,567 or 3.5 or 0.0000123."""
    if v and abs(v) < 1:
        text = f"{v:.{2 - math.floor(math.log10(abs(v)))}f}"
    else:
        text = f"{v:,.{0 if abs(v) >= 1000 else 2}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def alerts(s: dict, before: float | None, now: float) -> list[str]:
    """Fixed-form alert lines for a new reading: crossing a line, or moving more than change_pct."""
    a, out, title = s.get("alert") or {}, [], s["title"]
    unit = f" {s['unit']}" if s.get("unit") else ""
    if "above" in a and now > a["above"] and (before is None or before <= a["above"]):
        out.append(f"{title} rose above {show(a['above'])}{unit}: now {show(now)}{unit}")
    if "below" in a and now < a["below"] and (before is None or before >= a["below"]):
        out.append(f"{title} fell below {show(a['below'])}{unit}: now {show(now)}{unit}")
    if "change_pct" in a and before:
        pct = (now - before) / abs(before) * 100
        if abs(pct) >= a["change_pct"]:
            out.append(f"{title} {'rose' if pct > 0 else 'fell'} {abs(pct):.1f}% to {show(now)}{unit}")
    return out


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
