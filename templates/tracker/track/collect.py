"""Takes one reading of every series: fetch, pick the number, append to data/series/<id>.csv, record alerts and errors."""

import csv
import json
import sys
import time
import urllib.error
import urllib.request

import picture
from lib import DATA, SERIES, SourceError, alerts, append, history, load, now_iso, reading, url_of

MAX_BYTES = 20_000_000


def fetch(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "pivotal-charts", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (https only, checked in lib.load)
        body = r.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise SourceError("the answer is over 20 MB")
    return json.loads(body)


def stars(repos: list[str]) -> dict[str, dict]:
    """Every followed repo in one search, by its API address. GitHub allows 60 calls an hour without a key to an address
    that many Actions runs share, but counts searches on their own, by the minute, so a refused one is tried once more. A
    repo the search leaves out is read on its own."""
    if not repos:
        return {}
    url = f"https://api.github.com/search/repositories?per_page=100&q={'+'.join(f'repo:{r}' for r in repos)}+fork:true"
    for last in (False, True):
        try:
            found = {str(i["full_name"]).lower(): i for i in fetch(url)["items"]}
            return {url_of({"github_stars": r}): found[r.lower()] for r in repos if r.lower() in found}
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429) or last:
                break
            time.sleep(61)
        except (OSError, ValueError, KeyError, TypeError, SourceError):
            break
    return {}


def main() -> int:
    series = load()
    SERIES.mkdir(parents=True, exist_ok=True)
    when, errors, fired = now_iso(), {}, []
    cache = stars([s["github_stars"] for s in series if "github_stars" in s])
    for s in series:
        url = url_of(s)
        try:
            if url not in cache:
                cache[url] = fetch(url)
            value = reading(s, cache[url])
        except Exception as e:  # one broken source does not stop the others
            errors[s["id"]] = f"{type(e).__name__}: {e}"[:200]
            continue
        past = history(s["id"])
        fired += [(s["id"], text) for text in alerts(s, past[-1][1] if past else None, value)]
        append(s["id"], when, value)
    (DATA / "errors.json").write_text(json.dumps({"time": when, "errors": errors}, indent=1, sort_keys=True) + "\n")
    if fired:
        path = DATA / "alerts.csv"
        new = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "series", "text"])
            for sid, text in fired:
                w.writerow([when, sid, text])
    try:
        picture.save()
    except Exception as e:  # the readings above are kept whatever happens to the picture
        print(f"the picture stays as it was ({type(e).__name__}: {e})")
    ok = len(series) - len(errors)
    print(f"{ok} of {len(series)} series read, {len(fired)} alerts" + "".join(f"\n  {k}: {v}" for k, v in errors.items()))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
