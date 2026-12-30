"""One real read of the guestbook through Supabase's API, so an idle free project is not paused; nothing until set up."""

import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

NOT_SET = "site.toml names no Supabase project yet: nothing to keep awake"


def fetch(url: str, headers: dict) -> int:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def check(conf: dict, get) -> tuple[int, str]:
    url, key = conf.get("supabase_url") or "", conf.get("publishable_key") or ""
    if not url:
        return 0, NOT_SET
    status = get(f"{url}/rest/v1/guestbook?select=id&limit=1", {"apikey": key})
    if status == 200:
        return 0, "the guestbook answered: the project is awake"
    if status in (401, 403, 404):
        return 1, (f"Supabase refused to show the guestbook (HTTP {status}): check publishable_key in site.toml, and that the "
                   "table has its grant to anon (db/migrations/0001_guestbook.sql)")
    return 1, f"the guestbook did not answer (HTTP {status or 'none'}): open the project on supabase.com"


def main() -> int:
    conf = tomllib.loads(Path("site.toml").read_text(encoding="utf-8")) if Path("site.toml").is_file() else {}
    code, message = check(conf, fetch)
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
