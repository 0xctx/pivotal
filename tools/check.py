"""The landing gate: unit tests, ruff, node tests, actionlint and zizmor on the engine and a stamped caller, release scan.

Docker tests run too when PIVOTAL_DOCKER_TESTS=1 (see test/helpers.py). Tools come from PATH or .venv/bin.
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import release  # noqa: E402


def tool(name: str) -> str:
    venv = ROOT / ".venv" / "bin" / name
    return str(venv) if venv.exists() else (shutil.which(name) or name)


# GitHub documents `queue` under concurrency (docs.github.com, Workflow syntax, read 2026-12-29); actionlint 1.7.12 does
# not know it.
QUEUE = 'unexpected key "queue" for "concurrency" section'


def step(title: str, cmd: list[str], cwd: Path = ROOT) -> bool:
    print(f"== {title}", flush=True)
    ok = subprocess.run(cmd, cwd=cwd).returncode == 0
    print("   ok" if ok else "   FAILED", flush=True)
    return ok


def main() -> int:
    results = [
        step("unit tests", [sys.executable, "-m", "unittest", "discover", "-s", "test"]),
        step("ruff", [tool("ruff"), "check", "."]),
        step("node tests", ["node", "--test", *map(str, sorted(ROOT.glob("dashboard/*.test.js"))),
                            *map(str, sorted(ROOT.glob("templates/*/*/*.test.js"))),
                            *map(str, sorted(ROOT.glob("templates/*/*/site/*.test.js"))),
                            *map(str, sorted(ROOT.glob("recipes/*/*.test.js")))]),
    ]
    with tempfile.TemporaryDirectory() as td:
        wf = Path(td) / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "pivotal.yml").write_text(release.stamp((ROOT / "templates/workflow/pivotal.yml").read_text(), "0" * 40))
        shutil.copyfile(ROOT / ".github/workflows/engine.yml", wf / "engine.yml")
        for f in (ROOT / ".github/workflows").glob("*.yml"):
            shutil.copyfile(f, wf / f.name)
        results.append(step("actionlint", [tool("actionlint"), "-ignore", QUEUE, *map(str, sorted(wf.glob("*.yml")))]))
        results.append(step("zizmor", [tool("zizmor"), "--offline", str(Path(td) / ".github")]))
        rel = Path(td) / "rel"
        results.append(step("release scan", [sys.executable, str(ROOT / "tools/release.py"), "templates", "0" * 40, str(rel)]))
        eng = Path(td) / "eng"
        results.append(step("engine release", [sys.executable, str(ROOT / "tools/release.py"), "engine", str(eng)]))
        results.append(step("links", [sys.executable, str(ROOT / "tools/linkcheck.py"), str(eng), str(rel)]))
    print("GREEN" if all(results) else "RED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
