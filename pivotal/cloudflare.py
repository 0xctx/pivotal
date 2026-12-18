"""Publishes a job's built site to Cloudflare Workers as static assets, from a box holding only the site and the token.

The job's own box built the site and never saw the Cloudflare secrets. Here the engine writes the Wrangler config
itself (assets only, no Worker code, so nothing from the repo runs on Cloudflare) and runs the pinned Wrangler in a
fresh box with the scanned site folder read-only. Sources: developers.cloudflare.com/workers/static-assets/ and
/workers/wrangler/system-environment-variables/, read 2026-12-12.
"""

import json
import re
import tempfile
from pathlib import Path

from pivotal import addons, box, scan

SECRETS = ["CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"]
COMPATIBILITY_DATE = "2026-12-01"


def config(cf: dict) -> dict:
    """The Wrangler config: the site folder as static assets on <name>.<subdomain>.workers.dev, plus a custom domain."""
    cfg = {"name": cf["name"], "compatibility_date": COMPATIBILITY_DATE, "assets": {"directory": "/site"},
           "workers_dev": True}
    if cf.get("spa"):  # /index.html for navigation requests to unknown paths, with 200 (static-assets/routing/
        cfg["assets"]["not_found_handling"] = "single-page-application"  # single-page-application/, read 2026-12-18)
    if cf.get("domain"):
        cfg["routes"] = [{"pattern": cf["domain"], "custom_domain": True}]
    return cfg


def url(output: str) -> str:
    """The workers.dev address Wrangler printed, or ""."""
    m = re.search(r"https://[a-z0-9.-]+\.workers\.dev", output)
    return m.group(0) if m else ""


def deploy(cf: dict, site: Path, pins: dict, cache: Path, secrets: dict[str, str], tag: str) -> tuple[bool, str]:
    """(ok, the address or why not). secrets must hold both SECRETS."""
    package = f"wrangler@{pins['wrangler']['version']}"
    lock = Path(__file__).resolve().parent.parent / pins["wrangler"]["lock"]
    folder = addons.install({"name": "wrangler", "npm": package, "lock": str(lock)}, pins, cache)
    script = addons.npm_bin(folder, package, "wrangler")
    with tempfile.TemporaryDirectory(prefix="pv-cf-") as d:
        (Path(d) / "wrangler.json").write_text(json.dumps(config(cf)))
        rc, tail = box.run_box(pins["box"]["image"],
                               ["/opt/node/bin/node", f"/wrangler/{script}", "deploy", "--config", "/cfg/wrangler.json"],
                               network="bridge", env={**{k: secrets[k] for k in SECRETS}, "CI": "1",
                                                      "WRANGLER_SEND_METRICS": "false"},
                               mounts=[(str(folder), "/wrangler", "ro"), (str(addons.node(pins, cache)), "/opt/node", "ro"),
                                       (str(site), "/site", "ro"), (d, "/cfg", "ro")],
                               timeout_s=600, name=f"pv-cloudflare-{tag}", workdir="/tmp")
    tail = scan.redact(tail, secrets, 4000)
    print(tail)
    if rc != 0:
        return False, "Cloudflare deploy failed: " + " ".join(tail.split()[-25:])
    return True, url(tail) or cf.get("domain") or cf["name"]
