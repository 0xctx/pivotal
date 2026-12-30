"""Builds the guestbook page into _site/: the policy names only your Supabase project, and the config is a plain file."""

import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

URL = re.compile(r"https://([a-z0-9]{20})\.supabase\.co")
KEY = re.compile(r"sb_publishable_[A-Za-z0-9_-]{8,200}")
REPO = os.environ.get("PIVOTAL_REPO") or "0xctx/pivotal-issue-to-pr"  # owner/name, for the page's source link
COPY = ("app.js", "style.css", "demo.json")


def render(page: str, conf: dict) -> tuple[str, str]:
    """(index.html, config.js) for site.toml's values; SystemExit when they are not a Supabase project and its
    publishable key (a secret key is never put in a page)."""
    url, key = str(conf.get("supabase_url") or ""), str(conf.get("publishable_key") or "")
    if url or key:
        if not URL.fullmatch(url):
            raise SystemExit("site.toml: supabase_url must be https://<project ref>.supabase.co (20 lowercase letters "
                             "or digits); your Supabase project's Connect button shows it")
        if not KEY.fullmatch(key):
            raise SystemExit("site.toml: publishable_key must be the publishable key (sb_publishable_...), never the "
                             "secret one")
    connect = "'self'" + (f" {url}" if url else "")
    page = page.replace("{{connect}}", connect).replace("{{repo}}", REPO)
    return page, "export const CONFIG = " + json.dumps({"url": url, "key": key}) + ";\n"


def main() -> int:
    site, out = Path("site"), Path("_site")
    conf = tomllib.loads(Path("site.toml").read_text(encoding="utf-8")) if Path("site.toml").is_file() else {}
    html, config = render((site / "index.html").read_text(encoding="utf-8"), conf)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    (out / "index.html").write_text(html, encoding="utf-8")
    (out / "config.js").write_text(config, encoding="utf-8")
    for name in COPY:
        shutil.copyfile(site / name, out / name)
    print(f"built {out}/ ({'Supabase ' + conf['supabase_url'] if conf.get('supabase_url') else 'demo notes'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
