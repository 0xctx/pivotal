"""tools/render_starter.py RELEASE_SHA OUTDIR: the starter repo's files for one release. Reads only this tree; no network.

The starter is starter/ (its README, its issue form and its own workflows, such as Check), plus the caller piv init writes
for the same release, plus the Kaggle setup workflow from templates/kaggle-setup.yml pinned to RELEASE_SHA. The caller comes
from the same function piv init calls (gh-piv/piv/init.py render_caller), on templates/caller.yml, pinned to RELEASE_SHA. Its
red-main trigger watches the starter's own workflows by name, the same list piv init reads from the repo. starter/ may not
hold a caller of its own, so no copy of the caller can drift from the one piv init writes. The Kaggle setup workflow is not
in starter/, so the caller does not watch it: a refused or failed setup run is not a red main.

OUTDIR must be missing or empty. A refusal writes nothing: every check runs before the first file is written.
Exit 0 when rendered, 1 when a check refuses, 2 for a bad call.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gh-piv"))

from piv import init  # noqa: E402

STARTER = "starter"
SETUP_TEMPLATE = "templates/kaggle-setup.yml"  # the Kaggle setup workflow, pinned to the release like the caller
SETUP_PATH = ".github/workflows/kaggle-setup.yml"  # where the starter renders it
WORKFLOW_NAME = re.compile(r"^name:\s*(\S.*?)\s*$", re.MULTILINE)  # a workflow's own name, as GitHub reads it


class RenderError(Exception):
    """A refusal: the message says why, and nothing was written."""


def starter_workflow_names(source: Path) -> list[str]:
    """The names of the starter's own workflows, sorted: what the caller's red-main trigger watches, as piv init reads them."""
    names = []
    for path in sorted((source / ".github" / "workflows").glob("*.yml")):
        if path.name == Path(init.WORKFLOW_PATH).name:
            continue
        found = WORKFLOW_NAME.search(path.read_text(encoding="utf-8"))
        if found is None:
            raise RenderError(f"{path.relative_to(source)} has no name: the caller cannot watch it")
        names.append(found.group(1).strip("\"'"))
    return sorted(names)


def setup_workflow(template: str, sha: str, engine: str) -> str:
    """The Kaggle setup workflow for ``sha``: the engine repo and the release SHA in place of their placeholders. Each
    placeholder must appear exactly once, so a template that lost one is refused, never written unpinned."""
    for placeholder in (init.ENGINE_PLACEHOLDER, init.PIN_PLACEHOLDER):
        found = template.count(placeholder)
        if found != 1:
            raise RenderError(f"{SETUP_TEMPLATE} has {found} {placeholder}, not one: refusing to write it unpinned")
    return template.replace(init.ENGINE_PLACEHOLDER, engine).replace(init.PIN_PLACEHOLDER, sha)


def render(root: Path, sha: str, out: Path) -> list[Path]:
    """Write the starter for ``sha`` into ``out`` and return the files written. ``root`` is a checkout of this repo."""
    if not init.SHA.fullmatch(sha):
        raise RenderError("RELEASE_SHA must be a full 40-character commit SHA of the pivotal repo")
    if sha == init.PIN_PLACEHOLDER:
        raise RenderError("RELEASE_SHA is the all-zero placeholder, not a commit of the pivotal repo: nothing was written")
    source = root / STARTER
    if not source.is_dir():
        raise RenderError(f"{STARTER}/ is missing from {root}")
    if (source / init.WORKFLOW_PATH).exists():
        raise RenderError(f"{STARTER}/{init.WORKFLOW_PATH} is a caller of its own: the caller comes only from templates/caller.yml")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise RenderError(f"{out} is not an empty directory: nothing was written")
    files = {}
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            raise RenderError(f"{path.relative_to(root)} is a symlink: the starter holds regular files only")
        if path.is_file():
            files[path.relative_to(source).as_posix()] = path.read_bytes()
    template = (root / init.CALLER_PATH).read_text(encoding="utf-8")
    try:
        caller = init.render_caller(template, sha, init.ENGINE_REPO, workflows=starter_workflow_names(source))
    except init.PivError as err:
        raise RenderError(str(err)) from None
    files[init.WORKFLOW_PATH] = caller.encode("utf-8")
    template_path = root / SETUP_TEMPLATE
    if not template_path.is_file():
        raise RenderError(f"{SETUP_TEMPLATE} is missing from {root}")
    files[SETUP_PATH] = setup_workflow(template_path.read_text(encoding="utf-8"), sha, init.ENGINE_REPO).encode("utf-8")
    written = []
    for name, data in sorted(files.items()):
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        written.append(dest)
    return written


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: render_starter.py RELEASE_SHA OUTDIR", file=sys.stderr)
        return 2
    try:
        written = render(ROOT, argv[0], Path(argv[1]))
    except RenderError as err:
        print(f"render_starter: {err}", file=sys.stderr)
        return 1
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
