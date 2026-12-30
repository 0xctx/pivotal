"""Writes data/omniroute-models.json: every chat model the pinned OmniRoute image knows, read from the image offline.

Maintainer tool; needs Docker. It starts the pinned image with no network and a dummy `<ID>_API_KEY` for every provider
id found in its bundle (OMNIROUTE_PROVIDER_ENV_KEYS makes each such provider active), then reads /api/models/catalog.
No key is real and nothing leaves the machine. Run it after changing the router pin, then run tools/gendocs.py.
"""

import json
import re
import secrets
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "omniroute-models.json"
FETCH = """
const b = "http://127.0.0.1:20128";
for (let i = 0; i < 120; i++) {
  try { await fetch(b + "/api/models/catalog"); break; } catch { await new Promise(r => setTimeout(r, 1000)); }
}
const l = await fetch(b + "/api/auth/login", {method: "POST", headers: {"content-type": "application/json"},
  body: JSON.stringify({password: process.env.INITIAL_PASSWORD})});
const cookie = (l.headers.getSetCookie() || []).map(c => c.split(";")[0]).join("; ");
process.stdout.write(await (await fetch(b + "/api/models/catalog", {headers: {cookie}})).text());
"""


def sh(*args: str, input: str | None = None) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True, input=input).stdout


def provider_ids(image: str) -> list[str]:
    js = sh("docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c",
            "cat /app/.build/next/server/chunks/*.js")
    ids = set(re.findall(r'id:"([a-z0-9][a-z0-9.-]*)",alias:"', js))
    ids |= set(re.findall(r'id:"([a-z0-9][a-z0-9.-]*)",[^{}]{0,200}?authType:"apikey"', js))
    return sorted(ids)


def env_name(provider: str) -> str:
    """OmniRoute ENVIRONMENT.md: the canonical id uppercased, non-alphanumerics as underscores, plus _API_KEY."""
    return re.sub(r"[^A-Za-z0-9]", "_", provider).upper() + "_API_KEY"


def catalog(image: str, ids: list[str]) -> dict:
    name = "pv-omnimodels-" + secrets.token_hex(4)
    envs = [x for i in ids for x in ("-e", f"{env_name(i)}=dummy-not-a-key")]
    sh("docker", "run", "-d", "--name", name, "--network", "none", "-e", "REQUIRE_API_KEY=false",
       "-e", "OMNIROUTE_PROVIDER_ENV_KEYS=true", "-e", "INITIAL_PASSWORD=" + secrets.token_urlsafe(24), *envs, image)
    try:
        sh("docker", "exec", "-i", name, "sh", "-c", "cat > /tmp/fetch.mjs", input=FETCH)
        return json.loads(sh("docker", "exec", name, "node", "/tmp/fetch.mjs"))["catalog"]
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def main() -> int:
    pin = json.loads((ROOT / "data" / "pins.json").read_text())["router"]
    cat = catalog(pin["image"], provider_ids(pin["image"]))
    providers = {}
    for p in sorted(cat):
        # only names that start with the provider's own id: Pivotal names the secret after that prefix, and an alias
        # prefix reads no key (OmniRoute ENVIRONMENT.md: "the DeepSeek alias ds does not read a DS_API_KEY variable")
        ms = [m["id"] for m in cat[p].get("models", []) if m.get("type", "chat") == "chat"
              and m["id"].startswith(p + "/")]
        if ms:
            providers[p] = ms
    OUT.write_text(json.dumps({
        "omniroute": pin["version"], "image": pin["image"],
        "source": f"/api/models/catalog of the pinned image, offline, a dummy key per provider, {date.today()}",
        "providers": providers}, indent=1) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {sum(map(len, providers.values()))} models, {len(providers)} providers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
