#!/usr/bin/env python3
"""Measure one agent CLI that has no pin yet, on a GitHub-hosted runner, and print the pins.json entry to paste.

    agent_install_probe.py AGENT [--out DIR]

Run by the ``agent-install-probe`` workflow (workflow_dispatch, input ``agent``; .github/workflows/agent-install-probe.yml).
Python stdlib only. It holds no secret and sends no key: the release is read from the public GitHub API and the asset
from its release URL. An agent's official source and its asset pattern come from ``declared`` in engine/setup/pins.json:
a source the notes do not show is UNVERIFIED and refused before any call, and a pattern that is not set makes the probe
list the release's assets and stop (nothing is guessed; the owner sets the pattern and runs it again).

What it does, in order (each step that fails is a refusal or a failure named in the output, and no pin is printed):

  1. the release (``releases/latest`` of the declared source), and exactly one asset matching the declared pattern;
  2. the download, its sha256, and the release's checksum file when it names the asset (it must name the same digest);
  3. the CLI: the raw asset, or the one member named by the declared archive (engine/setup/install.py's own rule);
  4. ``--version`` (its first word must parse as a version, the way install.py reads it) and ``--help``;
  5. the headless call of the agent (engine/route.py HEADLESS): each flag and subcommand it names must appear in the
     CLI's own ``--help``, or the declared call is wrong and no pin is printed;
  6. the smoke of spikes/headless_probe.sh (version, help, an unknown flag), run with a bare environment: no key, no
     secret, a scratch HOME. Only the downloaded CLI is executed.

The pin it prints is the entry install.py installs: url, version, bin, platform, sha256 and, for an archive, archive and
member. A record of the run is written to ``DIR/result.json``. Exit codes: 0 pin printed, 1 a step failed (named),
2 refused before any download (unknown agent, UNVERIFIED source).
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))  # the engine package: route.HEADLESS is the agent's headless call
from engine import route  # noqa: E402

PINS = ROOT / "engine" / "setup" / "pins.json"
API_BASE = "https://api.github.com"
PLATFORM = "linux-x64"
MAX_ASSET_BYTES = 400 * 1024 * 1024  # the same cap install.py puts on a download
TIMEOUT_S = 120
PROBE_S = 60
HELP_CAP = 64 * 1024
SMOKE_S = 180
CHECKSUM_NAME = re.compile(r"(?i).*(sha256|checksum).*")  # checksums.txt, SHA256SUMS, x.sha256
USER_AGENT = "pivotal-agent-install-probe"


class Refused(Exception):
    """Nothing was downloaded: the agent is unknown or its source is UNVERIFIED. Exit 2."""


class Failed(Exception):
    """A step failed or measured something a pin cannot hold. Exit 1; no pin is printed."""


def _install_module():
    """engine/setup/install.py: the one version rule (parse_version) and the one archive rule (_archive_member)."""
    spec = importlib.util.spec_from_file_location("install_for_probe", ROOT / "engine" / "setup" / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


install = _install_module()


def declared_for(agent: str, pins: dict) -> dict:
    declared = pins.get("declared", {})
    if agent not in declared:
        raise Refused(f"{agent} is not an agent this probe knows: engine/setup/pins.json declares "
                      f"{', '.join(sorted(declared))}")
    entry = declared[agent]
    if entry.get("source") == "UNVERIFIED":
        raise Refused(f"{agent}: its official release source is UNVERIFIED in engine/setup/pins.json: set "
                      f"declared.{agent}.source to its release repository, then run the probe again")
    return entry


def pick_asset(release: dict, agent: str, declared: dict) -> dict:
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise Failed("the release has no asset list")
    names = [str(a.get("name", "")) for a in assets if isinstance(a, dict)]
    tag = release.get("tag_name", "?")
    if declared.get("asset") is None:
        raise Failed(f"declared.{agent}.asset is not set: the assets of {tag} are {', '.join(names) or 'none'}. Set the "
                     f"pattern that names the {PLATFORM} build in engine/setup/pins.json, then run the probe again")
    pattern = re.compile(declared["asset"])
    matches = [a for a in assets if isinstance(a, dict) and pattern.fullmatch(str(a.get("name", "")))]
    if len(matches) != 1:
        raise Failed(f"the asset pattern {declared['asset']!r} matches {len(matches)} assets of {tag} "
                     f"({', '.join(names)}): it must match exactly one")
    return matches[0]


def checksum_for(assets: list, asset: dict, download) -> str | None:
    """The digest the release's own checksum file gives the asset: None when there is no such file, "" when the file
    does not list the asset, else the digest it lists (lower case)."""
    sums = [a for a in assets if isinstance(a, dict) and a.get("name") != asset["name"]
            and CHECKSUM_NAME.fullmatch(str(a.get("name", "")))]
    if not sums:
        return None
    text = download(str(sums[0]["browser_download_url"])).decode("utf-8", "replace")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == asset["name"]:
            return parts[0].lower()
    return ""


def run_bare(argv: list, *, home: Path, path: str, timeout: int, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """A command with a bare environment: a fixed PATH, a scratch HOME, the locale. No key and no other variable."""
    env = {"PATH": path, "HOME": str(home), "LANG": "C.UTF-8"}
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                          timeout=timeout, env=env, cwd=str(cwd or home), stdin=subprocess.DEVNULL)


def probe_version(binary: Path, home: Path, path: str) -> tuple[str, str]:
    """(the version a pin names, the --version output as it was printed)."""
    done = run_bare([str(binary), "--version"], home=home, path=path, timeout=PROBE_S)
    if done.returncode != 0:
        raise Failed(f"--version exited {done.returncode}")
    words = done.stdout.split()
    version = install.parse_version(words[0]) if words else None
    if version is None:
        first = (done.stdout.strip().splitlines() or [""])[0][:60]
        raise Failed(f"the CLI does not report a version a pin can name: --version begins {first!r}")
    return version, done.stdout


def probe_help(binary: Path, home: Path, path: str) -> str:
    done = run_bare([str(binary), "--help"], home=home, path=path, timeout=PROBE_S)
    text = (done.stdout + done.stderr)[:HELP_CAP]
    if not text.strip():
        raise Failed("--help printed nothing")
    return text


def named_in(item: str, text: str) -> bool:
    """True when ``item`` is a whole token of ``text``: a flag or word that is not part of a longer one ("-p" is not in "--plan")."""
    return re.search(rf"(?<![\w-]){re.escape(item)}(?![\w-])", text) is not None


def headless_check(agent: str, help_text: str) -> list[str]:
    """The flags and the subcommand of the agent's declared headless call, each of which its own --help must name."""
    template = route.HEADLESS[agent]
    flags = [item for item in template if item.startswith("-")]
    subcommand = [item for item in template[:1] if not item.startswith(("-", "{"))]
    named = flags + subcommand
    missing = [item for item in named if not named_in(item, help_text)]
    if missing:
        raise Failed(f"the CLI's --help does not name {', '.join(missing)}: the declared headless call of {agent} "
                     f"({' '.join(template)}) does not match it. Fix route.HEADLESS, then run the probe again")
    return named


def smoke(agent: str, install_dir: Path, home: Path, out: Path) -> list[str]:
    """spikes/headless_probe.sh on the downloaded CLI: its version, help and an unknown flag. Returns its summary lines."""
    smoke_dir = out / "smoke"
    smoke_dir.mkdir()
    done = run_bare(["bash", str(HERE / "headless_probe.sh"), agent, str(smoke_dir)], home=home,
                    path=f"{install_dir}:/usr/bin:/bin", timeout=SMOKE_S, cwd=HERE)
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    if done.returncode != 0 or any(line.endswith("not installed") for line in lines):
        raise Failed(f"the smoke did not run the downloaded {agent}: {(done.stderr or done.stdout).strip()[:200]}")
    return lines


def probe(agent: str, out: Path, *, pins_path: Path, api_get, download, env: dict) -> int:
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    declared = declared_for(agent, pins)
    if out.exists():  # the run makes its own directory: an existing one is the operator's, and is never touched
        raise Refused(f"{out} already exists: give the probe a new --out")
    started = time.monotonic()
    api_url = f"{API_BASE}/repos/{declared['source']}/releases/latest"
    release = api_get(api_url)
    tag = str(release.get("tag_name", "?"))
    assets = release.get("assets") if isinstance(release.get("assets"), list) else []
    asset = pick_asset(release, agent, declared)
    data = download(str(asset["browser_download_url"]))
    if len(data) > MAX_ASSET_BYTES:
        raise Failed(f"the asset is over {MAX_ASSET_BYTES} bytes")
    sha = hashlib.sha256(data).hexdigest()
    listed = checksum_for(assets, asset, download)
    if listed is None:
        checksum_file = "absent"
    elif listed == "":
        checksum_file = "not listed"
    elif listed != sha:
        raise Failed(f"the release's checksum file names sha256 {listed} for {asset['name']}, not the downloaded {sha}")
    else:
        checksum_file = "match"

    out.mkdir(parents=True)
    home = out / "home"
    home.mkdir()
    install_dir = out / "install" / agent
    install_dir.mkdir(parents=True)
    if declared.get("archive") is None:
        binary = install_dir / agent
        binary.write_bytes(data)
    elif declared["archive"] == "tar.gz":
        member = declared.get("member") or agent
        try:
            body = install._archive_member(data, {"archive": "tar.gz", "member": member})
        except install.JobError as err:
            raise Failed(str(err)) from None
        binary = install_dir / agent
        binary.write_bytes(body)
    else:
        raise Failed(f"archive {declared['archive']} is not supported by install.py")
    binary.chmod(0o755)

    path = f"{install_dir}:/usr/bin:/bin"
    version, version_output = probe_version(binary, home, path)
    help_text = probe_help(binary, home, path)
    (out / "version.txt").write_text(version_output, encoding="utf-8")
    (out / "help.txt").write_text(help_text, encoding="utf-8")
    flags = headless_check(agent, help_text)
    lines = smoke(agent, install_dir, home, out)

    pin = {"url": asset["browser_download_url"], "version": version, "bin": agent, "platform": PLATFORM, "sha256": sha}
    if declared.get("archive"):
        pin["archive"] = "tar.gz"
        pin["member"] = declared.get("member") or agent
    seconds = round(time.monotonic() - started, 2)
    record = {"agent": agent, "source": declared["source"], "tag": tag, "asset": asset["name"],
              "asset_bytes": len(data), "sha256": sha, "checksum_file": checksum_file, "version": version,
              "install_seconds": seconds, "help_bytes": len(help_text), "headless_flags": flags, "smoke": lines,
              "version_output": version_output[:200],
              "pin": pin}
    (out / "result.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"agent-install-probe: {agent} {version} from {declared['source']} {tag} ({asset['name']}): "
          f"sha256 {sha}, checksum file {checksum_file}, measured in {seconds} s")
    print(f"headless call named by its --help: {', '.join(flags)}")
    print("--help (first 40 lines):")
    for line in help_text.splitlines()[:40]:
        print(f"  {line}")
    print("smoke (no key):")
    for line in lines:
        print(f"  {line}")
    print(f'pins.json entry: paste it under "workers" in engine/setup/pins.json, and delete "unavailable"."{agent}":')
    print(json.dumps({agent: pin}, indent=2, sort_keys=True))
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### agent-install-probe: {agent} {version}\n\n```json\n{json.dumps({agent: pin}, indent=2, sort_keys=True)}\n```\n")
    return 0


def _api_get(url: str) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return json.loads(response.read().decode("utf-8"))


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
        data = response.read(MAX_ASSET_BYTES + 1)
    return data


def main(argv: list[str] | None = None, *, env: dict | None = None, api_get=None, download=None,
         pins_path: Path = PINS) -> int:
    parser = argparse.ArgumentParser(description="Measure one agent CLI and print the pins.json entry to paste.")
    parser.add_argument("agent", help="an agent that engine/setup/pins.json declares (codex, grok, phi, pi-go)")
    parser.add_argument("--out", type=Path, help="where the run's files go (default: RUNNER_TEMP or a temp directory)")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env
    base = Path(env.get("RUNNER_TEMP") or tempfile.gettempdir()) / "agent-install-probe"
    out = args.out or base / args.agent
    try:
        return probe(args.agent, out, pins_path=pins_path, api_get=api_get or _api_get,
                     download=download or _download, env=env)
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    except Failed as err:
        print(f"failed: {err}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError, subprocess.SubprocessError, ValueError) as err:
        print(f"failed: the probe could not finish: {type(err).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
