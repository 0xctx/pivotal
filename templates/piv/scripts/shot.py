"""Serves _site on 127.0.0.1, checks in Chromium that the page's script ran, and saves a screenshot as evidence."""

import functools
import glob
import http.server
import os
import re
import shutil
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

SHELL = "/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"
FLAGS = ["--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--virtual-time-budget=5000"]
RAN = re.compile(r'<ul\b[^>]*\bid="rows"[^>]*>\s*<li\b')
OFFLINE = re.compile(r'id="status"[^>]*>Could not read')  # right only with a real project named: this box has no network


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:  # the request log would bury the check's own lines in verify's tail
        pass


def main() -> int:
    site = Path("_site")
    shells = sorted(glob.glob(SHELL))
    if not shells:
        if os.environ.get("PIVOTAL_NO_BROWSER") == "1":
            print("skip: no headless Chromium here (the verify box's image has one)")
            return 0
        print("no headless Chromium in this image: keep the pinned Playwright image for the piv job")
        return 1
    css = Path("/engine/site/pivotal.css")  # the look Pages adds, so the screenshot matches the live page
    if css.is_file() and not (site / "pivotal.css").exists():
        shutil.copyfile(css, site / "pivotal.css")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/"
    try:
        dom = subprocess.run([shells[-1], *FLAGS, "--dump-dom", url], capture_output=True, text=True, timeout=120).stdout
        conf = tomllib.loads(Path("site.toml").read_text(encoding="utf-8")) if Path("site.toml").is_file() else {}
        ran = RAN.search(dom) or (conf.get("supabase_url") and OFFLINE.search(dom))
        if 'id="guestbook"' not in dom or not ran:
            print("the page did not render its notes: its script failed or never ran")
            return 1
        out = Path(os.environ.get("PIVOTAL_EVIDENCE") or "out/evidence")
        out.mkdir(parents=True, exist_ok=True)
        subprocess.run([shells[-1], *FLAGS, "--window-size=1280,900", f"--screenshot={out / 'page-1.png'}", url],
                       capture_output=True, timeout=120, check=True)
        print(f"page ok; screenshot {out / 'page-1.png'}")
        return 0
    finally:
        srv.shutdown()


if __name__ == "__main__":
    sys.exit(main())
