"""The gh lookups of the land job (F1, F4, F5): the hub, and the seal it finds and verifies.

`engine/land.py` is the job: it maps the trigger, moves the base by the sealed commit, re-reads the base and answers. This
module is what that job asks GitHub, and nothing else: one client over arguments the job validated, the artifact listing and
download, the check suites and the seal lookup. Nothing here writes to GitHub, runs repo code or runs model output; the one
token the job holds is handed to `gh` per call (`gh_env`), and every answer is checked before it is used (F2, F5).

THE CLIENT (`Hub`, `gh_env`). `Hub` is `gh` with a fixed environment (a fresh HOME and `GH_CONFIG_DIR` under it, the fixed
`PATH` `SAFE_PATH`) and the job's one token. `json` is `gh api` read as JSON, `run` is any other gh call, and
`pages` is a paginated, wrapped listing (`gh api --paginate --slurp`): its items must number exactly `total_count` and stay
under `seal.MAX_ITEMS`, so a truncated listing is a refusal, never a smaller truth. `gh_env` is the environment of every gh
call the land job makes, and of the publish job's too (`engine/publish.py` imports it from here): the token, the repo, a
fixed `PATH`, the fresh HOME and nothing else of the step's, plus the host line a GHES server needs. The trust lookup
(`land.check_trust`) runs on the same environment, except that the directory of the gh binary goes in front of `SAFE_PATH`
when that binary is not the one named `gh`.

THE ARTIFACTS (`listed`, `download`). Before an artifact is downloaded it is checked: exactly one of the name, not expired,
made by THAT run, within a size cap (`LAND_ARTIFACT_BYTES`, `GATE_ARTIFACT_BYTES`). Then one artifact of one run is
downloaded into a fresh directory and checked again: only regular files, only the allowed names.

THE SEAL (`find_seal`, `verify_candidate`, `check_suites`). The sealed commit is the pull request's head. The `pivotal/gate`
check runs on it are read with `filter=all` (the default `latest` would let a newer check run of that name from another
workflow hide the genuine one), paginated and unwrapped as above, and `seal.candidates` names the candidates: each one's
`external_id` is a run id. Each candidate is checked in turn: the run (`repos/<repo>/actions/runs/<id>`) must be this
repository's pivotal.yml on the DEFAULT branch, and one of the check runs must sit in the github-actions app's check suite
for the sealed commit, BEFORE anything is downloaded (`seal.check_run_identity`, `check_suites`, `seal.suite_ok`); then the
run's artifacts are listed, `land` is downloaded, land.json is HASHED and compared with the seal's claim before it is parsed
(F6), and every `gate-<id>` of the prefix down to the sealed sha is downloaded, and `seal.verify` decides (app
`github-actions`, workflow path `.github/workflows/pivotal.yml`, land.json and every gate confirming the commit, the sha256
of land.json in the seal). A check run from another app or workflow, for another SHA, with another conclusion, or naming
another run is ignored or fails its own candidate; the job refuses only when NO candidate verifies. seal.py's docstring says
what the suite rule does NOT prove (who created the seal): this module checks the artifacts and the run beside them, and THAT
DOES NOT ESTABLISH WHO CREATED THE SEAL. What keeps a forged seal out is the invariant that no job that runs repo code or
model output holds `checks: write` (test_factory pins it; only the publish job does).

A failed read is a refusal or a "not landed": a missing, malformed or oversized artifact is never a success, and gh's own
error text is never repeated (only the exit status and the words of this module are).

Run with: nothing of its own (it is a library of the land job; the workflow runs `engine/land.py`).
"""

import hashlib
import os
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

if __package__ in (None, ""):  # run as a script under python3 -I, which puts no directory on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import assemble, gate, job, seal  # noqa: E402
# SAFE_PATH: the fixed PATH of every gh call (gh_env). publish.SAFE_PATH is this same object.
from engine.common import SAFE_PATH  # noqa: E402
from engine.job import JobError  # noqa: E402

CHECK_QUERY = "check_name=pivotal%2Fgate&filter=all&per_page=100"
ARTIFACT_QUERY = "per_page=100"
# The `land` artifact is the zip of land.json AND the bundle, and `gh run download` cannot take one file of an artifact. The land job
# reads only land.json, so it refuses an artifact whose zip is larger than this instead of downloading up to the bundle cap
# (1 GiB) onto the runner. A stack with a bigger bundle is refused (artifact_size); splitting the artifact is the real fix.
# THE EXTRACTION IS NOT BOUNDED: the cap is on the COMPRESSED size the API reports (`size_in_bytes`), and `gh run download`
# unzips on the runner with no limit on what comes out, so a zip bomb of 64 MiB could fill the runner's disk. The artifact is
# made by the pivotal.yml run that the seal names, on the default branch (seal.check_run_identity), so its maker is trusted code,
# not a stranger; a failed job on a full disk lands nothing (every check is before the first write). Accepted and recorded; a
# bound would need the zip fetched with `gh api` and read with zipfile.
LAND_ARTIFACT_BYTES = 64 * 1024 * 1024
GATE_ARTIFACT_BYTES = 64 * 1024
ARTIFACT_RETENTION_DAYS = 7  # factory.yml `retention-days` of the land and gate artifacts: an older stack cannot be landed
LAND_ARTIFACT = "land"  # the artifact's name; land.json is the file in it
# `gh run download` of an artifact of up to LAND_ARTIFACT_BYTES takes longer than job.GH_TIMEOUT_SECONDS (30 s, right for an API
# call): only the download calls get this one.
DOWNLOAD_TIMEOUT_SECONDS = 300


class Settings(Protocol):
    """The few fields of the land job's settings that a lookup reads (`engine/land.py` `Settings`): the repository, the
    server, the token and the gh binary. A Protocol, so the job hands its own settings object here unchanged and nothing else
    of the job's environment reaches a gh call."""
    repo: str
    server: str
    token: str
    gh: str


@dataclass
class Sealed:
    """What a verified seal gives: the sha it is on, the run that made it, land.json and the slice ids of the prefix."""
    sha: str
    run_id: int
    land: dict
    prefix: list[str]


class Hub:
    """gh with a fixed environment and the one token, over validated arguments."""

    def __init__(self, s: Settings, env: Mapping[str, str]):
        self.s, self.env = s, dict(env)

    def json(self, *args: str) -> object:
        return job.gh_json(self.env, *args, binary=self.s.gh)

    def run(self, *args: str, timeout: int = job.GH_TIMEOUT_SECONDS) -> str:
        return job.gh(self.env, *args, binary=self.s.gh, timeout=timeout)

    def pages(self, path: str, key: str) -> list:
        """Every item of a paginated, wrapped listing (``{"total_count": n, key: [...]}``): ``--paginate --slurp`` gives one
        outer array of pages. Refused unless the items number exactly ``total_count`` (and fewer than seal.MAX_ITEMS)."""
        data = self.json("api", "--paginate", "--slurp", path)
        if not isinstance(data, list) or not data:
            raise JobError(f"{key}: the listing is not a list of pages")
        items: list = []
        total = None
        for page in data:
            count = page.get("total_count") if isinstance(page, dict) else None
            part = page.get(key) if isinstance(page, dict) else None
            if type(count) is not int or count < 0 or not isinstance(part, list) or (total is not None and count != total):
                raise JobError(f"{key}: a page of the listing is not of the expected shape")
            total = count
            items.extend(part)
        if len(items) != total or len(items) >= seal.MAX_ITEMS:
            raise JobError(f"{key}: the listing is truncated or too long to trust")
        return items


def gh_env(s: Settings, home: Path) -> dict[str, str]:
    """The environment of every gh call, and of the trust lookup (which runs the program named ``gh`` found on its PATH)."""
    env = {
        "PATH": SAFE_PATH, "HOME": str(home), "GH_CONFIG_DIR": str(home / "gh"), "GH_TOKEN": s.token,
        "GH_REPO": s.repo, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1",
    }
    host = s.server.removeprefix("https://")
    if s.server.startswith("https://") and host != "github.com":
        env["GH_HOST"] = host
    return env


# ------------------------------------------------------------------------------------------------ the seal


def listed(items: Sequence, name: str, run_id: int, cap: int) -> None:
    """Exactly one artifact of this name, not expired, made by this run, within the size cap: checked BEFORE it is downloaded."""
    found = [a for a in items if isinstance(a, dict) and a.get("name") == name]
    if len(found) != 1:
        raise seal.SealError("artifact_missing")
    a = found[0]
    run, size = a.get("workflow_run"), a.get("size_in_bytes")
    if not isinstance(run, dict) or type(run.get("id")) is not int or run["id"] != run_id:
        raise seal.SealError("artifact_other_run")
    if a.get("expired") is True:
        raise seal.SealError("artifact_expired")  # the artifacts live ARTIFACT_RETENTION_DAYS days (factory.yml): re-run the factory
    if a.get("expired") is not False:
        raise seal.SealError("artifact_other_run")
    if type(size) is not int or not 0 <= size <= cap:
        raise seal.SealError("artifact_size")


def download(hub: Hub, s: Settings, run_id: int, name: str, dest: Path, allowed: frozenset[str]) -> None:
    """One artifact of one run into a fresh directory, then checked: only regular files, only the allowed names."""
    dest.mkdir(parents=True, mode=0o700)
    hub.run("run", "download", str(run_id), "--repo", s.repo, "--name", name, "--dir", str(dest), timeout=DOWNLOAD_TIMEOUT_SECONDS)
    try:
        names = os.listdir(dest)
        modes = [os.lstat(dest / n).st_mode for n in names]
    except OSError:
        raise seal.SealError("download_unreadable") from None
    if not set(names) <= allowed or not all(stat.S_ISREG(m) for m in modes):
        raise seal.SealError("download_shape")


def check_suites(hub: Hub, s: Settings, own: Sequence[dict]) -> dict[int, object]:
    """The answer of ``GET repos/<repo>/check-suites/<id>`` for each check suite id the check runs name: one GET per distinct id,
    through the same client as every other read. A check run whose suite id is not a positive integer is not asked for, and a
    GET that fails leaves its id out: seal.verify then refuses that check run (suite_differs) and the others still count, so a
    lookalike naming a suite GitHub does not answer for cannot block the genuine seal."""
    answers: dict[int, object] = {}
    asked: set[int] = set()
    for item in own:
        ident = seal.suite_id(item)
        if ident is None or ident in asked:
            continue
        asked.add(ident)
        try:
            answers[ident] = hub.json("api", f"repos/{s.repo}/check-suites/{ident}")
        except JobError:
            continue
    return answers


def verify_candidate(hub: Hub, s: Settings, default: str, sha: str, external: str, check_runs: list, work: Path) -> Sealed:
    """One candidate seal, end to end. Raises seal.SealError (a word) or JobError (a gh failure)."""
    run_id = int(external)
    run = hub.json("api", f"repos/{s.repo}/actions/runs/{run_id}")
    # Before any artifact is listed or downloaded: the run is this repository's pivotal.yml on the DEFAULT branch, and one of the
    # check runs sits in the github-actions app's check suite for the sealed commit. A run of a feature branch or another
    # workflow, or a seal in no such suite, costs nothing (no download).
    seal.check_run_identity(run, s.repo, run_id, default)
    own = [item for item in check_runs if seal.qualifies(item, sha) == external]
    suites = check_suites(hub, s, own)
    if not any(seal.suite_ok(suites.get(seal.suite_id(item)), item) for item in own):
        raise seal.SealError("suite_differs")
    artifacts = hub.pages(f"repos/{s.repo}/actions/runs/{run_id}/artifacts?{ARTIFACT_QUERY}", "artifacts")
    listed(artifacts, LAND_ARTIFACT, run_id, LAND_ARTIFACT_BYTES)
    base = work / f"run-{run_id}"
    land_dir, gates_dir = base / "land", base / "gates"
    download(hub, s, run_id, LAND_ARTIFACT, land_dir, frozenset({assemble.LAND, assemble.BUNDLE}))
    # seal.verify looks at the FIRST check run that names this run and sits in the app's suite for the sealed commit. One check
    # run at a time is handed to it, so a lookalike of that name and id (same run, same suite, another summary) listed before
    # the genuine one cannot shadow it: the seal is the first that verifies, the others are ignored.
    try:  # bind before parse: land.json is hashed and compared with a seal's claim before any of it is read as JSON
        raw = assemble.read_regular(land_dir / assemble.LAND, assemble.MAX_LAND_BYTES)
    except assemble.ArtifactError:
        raise seal.SealError("land_invalid") from None
    if hashlib.sha256(raw).hexdigest() not in {h for item in own for h in seal.claimed_hashes(item)}:
        raise seal.SealError("land_differs")
    try:
        land = assemble.read_land(land_dir / assemble.LAND)
    except assemble.LandError as err:
        print(f"land.json: {err}", file=sys.stderr)
        raise seal.SealError("land_invalid") from None
    heads = [next(x for x in land["slices"] if x["id"] == ident)["head"] for ident in land["positions"]]
    if sha not in heads:
        raise seal.SealError("sha_not_on_stack")
    gates_dir.mkdir(mode=0o700)
    for ident in land["positions"][: heads.index(sha) + 1]:
        listed(artifacts, f"gate-{ident}", run_id, GATE_ARTIFACT_BYTES)
        download(hub, s, run_id, f"gate-{ident}", gates_dir / f"gate-{ident}", frozenset({gate.GATE}))
    failure = seal.SealError("no_seal")
    for item in own:
        try:
            prefix = seal.verify(repo=s.repo, default=default, sha=sha, external_id=external, check_runs=[item], run=run,
                                 artifacts=artifacts, suites=suites, land_dir=land_dir, gates_dir=gates_dir)
        except seal.SealError as err:
            failure = err
            continue
        return Sealed(sha, run_id, land, prefix)
    raise failure


def find_seal(hub: Hub, s: Settings, default: str, issue: int, sha: str, work: Path) -> Sealed:
    """The seal of ``sha``, verified, or a JobError naming the words each candidate failed with."""
    check_runs = hub.pages(f"repos/{s.repo}/commits/{sha}/check-runs?{CHECK_QUERY}", "check_runs")
    try:
        candidates = seal.candidates(check_runs, sha)
    except seal.SealError as err:
        raise JobError(f"the check runs of {sha[:12]} cannot be read: {err}") from None
    if not candidates:
        raise JobError(f"no pivotal/gate seal on {sha[:12]}: nothing sealed this commit (a check run of that name from another app or run is ignored)")
    failed = []
    for external in candidates:
        try:
            found = verify_candidate(hub, s, default, sha, external, check_runs, work)
        except (seal.SealError, JobError) as err:
            failed.append(f"run {external}: {err}")
            continue
        if found.land["issue"] != issue:
            failed.append(f"run {external}: land_other_issue")
            continue
        return found
    raise JobError("no seal on " + sha[:12] + " verifies (" + "; ".join(failed) + ")")
