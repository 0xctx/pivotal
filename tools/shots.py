"""Makes each repo's social-preview image (its live site as its pages job builds it, or a card) in a folder you name."""

import html
import shutil
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pivotal import box  # noqa: E402
from tools.release import TEMPLATES, pitch  # noqa: E402

SHELL = "/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"
# The browser and a tiny server run together in the Playwright image the piv template pins, with no network.
SHOOT = ("python3 -m http.server -d /site 8000 >/dev/null 2>&1 & sleep 1; "
         "$(ls " + SHELL + " | tail -1) --no-sandbox --disable-gpu --hide-scrollbars --virtual-time-budget=5000 "
         "--window-size={w},{h} --screenshot=/shot/out.png http://127.0.0.1:8000/{page}")


def playwright() -> str:
    return tomllib.loads((ROOT / "templates" / "piv" / "pivotal.toml").read_text())["jobs"]["piv"]["image"]


def pages_job(folder: str) -> dict | None:
    jobs = tomllib.loads((ROOT / "templates" / folder / "pivotal.toml").read_text()).get("jobs", {})
    return next((j for j in jobs.values() if j.get("pages") and not j.get("cloudflare")), None)


def shoot(site: Path, out: Path, w: int, h: int, page: str = "") -> None:
    with tempfile.TemporaryDirectory() as shot:
        Path(shot).chmod(0o777)
        rc, tail = box.run_box(playwright(), ["sh", "-c", SHOOT.format(w=w, h=h, page=page)], network="none",
                               mounts=[(str(site), "/site", "ro"), (shot, "/shot", "rw")], env={}, timeout_s=180,
                               name="pv-shots", workdir="/tmp")
        png = Path(shot) / "out.png"
        if rc != 0 or not png.is_file():
            raise SystemExit(f"{out}: no screenshot (exit {rc}): {tail[-500:]}")
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(png, out)


def site_shot(folder: str, pins: dict, out: Path) -> bool:
    job = pages_job(folder)
    if not job:
        return False
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / folder
        shutil.copytree(ROOT / "templates" / folder, repo, ignore=shutil.ignore_patterns("__pycache__", "_site"))
        image = pins["box"]["image"] if job.get("image", "box") == "box" else job["image"]
        Path(d).chmod(0o777)
        repo.chmod(0o777)
        rc, tail = box.run_box(image, ["sh", "-c", job["run"]], network="none", mounts=[(str(repo), "/work", "rw")],
                               env={"PIVOTAL_REPO": f"0xctx/{TEMPLATES[folder]}"}, timeout_s=300, name="pv-shots-build")
        if rc != 0:
            raise SystemExit(f"{folder}: the pages job failed (exit {rc}): {tail[-800:]}")
        site = repo / job["pages"]
        shutil.copyfile(ROOT / "site" / "pivotal.css", site / "pivotal.css")
        shoot(site, out, 1280, 640)  # GitHub's social preview size
    return True


CARD = """<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="card.css"></head>
<body><main><p class="repo">0xctx/{repo}</p><h1>{title}</h1><p class="pitch">{pitch}</p>
<p class="foot">⚡ runs itself on GitHub Actions · made with Pivotal</p></main></body></html>"""
CSS = """body{margin:0;width:1280px;height:640px;background:radial-gradient(circle at 20% 10%,#2a1660,#07060d 60%);
color:#efeaff;font-family:system-ui,sans-serif;display:flex;align-items:center}main{padding:0 90px}
.repo{color:#2ee6ff;font:600 30px ui-monospace,monospace;margin:0 0 18px}h1{font-size:64px;line-height:1.08;margin:0 0
28px;text-shadow:0 0 24px #7c5cff}.pitch{font-size:30px;line-height:1.35;color:#c9c2f0;margin:0 0 40px;max-width:1080px}
.foot{font-size:24px;color:#ff2bd6;margin:0}"""


def card(folder: str, repo: str, out: Path) -> None:
    title, line = pitch(folder) if folder else ("Pivotal: your GitHub repo, on autopilot",
                                                "Run AI agents, scheduled scripts, job queues and self-updating "
                                                "websites from one small file, on free GitHub Actions.")
    with tempfile.TemporaryDirectory() as d:
        Path(d).chmod(0o755)
        (Path(d) / "index.html").write_text(CARD.format(repo=html.escape(repo), title=html.escape(title),
                                                        pitch=html.escape(line[:180])))
        (Path(d) / "card.css").write_text(CSS)
        shoot(Path(d), out, 1280, 640)


def main() -> int:
    """python3 tools/shots.py OUT [template ...]: OUT/<repo>.png for each repo, to upload under Settings > Social preview.
    Nothing is written into a repo: the sites are live, so a committed screenshot would only go stale."""
    import json
    if len(sys.argv) < 2:
        raise SystemExit(main.__doc__)
    out, only = Path(sys.argv[1]), set(sys.argv[2:])
    out.mkdir(parents=True, exist_ok=True)
    pins = json.loads((ROOT / "data" / "pins.json").read_text())
    for folder, repo in TEMPLATES.items():
        if only and folder not in only:
            continue
        shot = site_shot(folder, pins, out / f"{repo}.png")
        if not shot:
            card(folder, repo, out / f"{repo}.png")
        print(f"{repo}: {'its site' if shot else 'a card'}")
    if not only:
        card("", "pivotal", out / "pivotal.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
