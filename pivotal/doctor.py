"""The setup check: which secrets each job lacks, and which repo settings are off, each with the link that fixes it.

It runs as a built-in leg on a repo's first run, when a push changes pivotal.toml, and by hand (job `doctor`). The run
job, which holds the secrets, records only which secret names each job still lacks; the apply job keeps them on the
data branch, adds what the workflow token can read of the repo's settings, and shows both under Set up in the inbox
issue. Values never leave the run job.
"""

import re

from pivotal import run as runmod
from pivotal import spec as specmod
from pivotal import store as storemod

NAME = "doctor"
TITLE = "🧭 Pivotal inbox"
NEED = re.compile(r"[A-Za-z0-9_ ,()/.-]{1,2000}")  # ten providers fill a list
SETTINGS = [
    ("pull_requests", "/repos/{repo}/actions/permissions/workflow", "can_approve_pull_request_reviews", True,
     "Actions may open pull requests", "agent jobs and `to = \"pr\"` jobs need it",
     "Settings > Actions > General > Workflow permissions: tick *Allow GitHub Actions to create and approve pull "
     "requests*", "settings/actions"),
    ("pages", "/repos/{repo}/pages", "build_type", "workflow",
     "Pages publishes from GitHub Actions", "jobs with `pages` need it", "Settings > Pages > Source: *GitHub Actions*",
     "settings/pages"),
]


def missing(sp: dict, secrets: dict) -> dict[str, list[str]]:
    """Each job's missing secrets, as the needs-setup messages name them. Only names; values are only tested."""
    have = {k: v for k, v in secrets.items() if isinstance(v, str) and v}
    return {name: runmod.missing_secrets(job, sp, have) for name, job in sp["jobs"].items()}


def valid(m: dict, sp: dict) -> bool:
    miss = m.get("missing")
    return (isinstance(miss, dict) and set(miss) <= set(sp["jobs"])
            and all(isinstance(v, list) and all(isinstance(x, str) and NEED.fullmatch(x) for x in v)
                    for v in miss.values()))


def wanted(sp: dict) -> list[str]:
    keys = []
    if any(j["kind"] == "agent" or j.get("to") == "pr" for j in sp["jobs"].values()):
        keys.append("pull_requests")
    if any(specmod.github_pages(j) for j in sp["jobs"].values()):
        keys.append("pages")
    return keys


def read_settings(gh, sp: dict) -> dict[str, bool | None]:
    """True, False, or None when the workflow token may not read it."""
    out = {}
    for key, path, field, good, *_ in SETTINGS:
        if key not in wanted(sp):
            continue
        try:
            data = gh.setting(path)
        except Exception as e:  # not readable with this token, or not set up (Pages answers 404)
            out[key] = False if getattr(e, "status", 0) == 404 and key == "pages" else None
            continue
        out[key] = None if not isinstance(data, dict) else data.get(field) == good
    return out


def pages_enabled(gh) -> bool | None:
    """Whether Pages publishes from Actions: the same read as the settings list (None when it cannot be read)."""
    return read_settings(gh, {"jobs": {"site": {"kind": "script", "pages": "_site"}}}).get("pages")


def setup(sp: dict, miss: dict, settings: dict, repo: str) -> list[str]:
    """The inbox's Set up lines: each job's missing secrets and each setting that is off or unreadable, with its fix."""
    base = f"https://github.com/{repo}"
    lines = [f"- ❌ `{name}`: {specmod.add_secrets(miss[name])} ([add a secret]({base}/settings/secrets/actions/new))"
             for name in sp["jobs"] if miss.get(name)]
    if storemod.unnamed(sp):
        lines.append("- ❌ **Your Kaggle username** is missing: in `pivotal.toml`, under `[store]`, change "
                     f"`{sp['store']['kaggle']}` ([edit]({base}/edit/HEAD/pivotal.toml))")
    for key, _path, _field, _good, title, why, how, page in SETTINGS:
        v = settings.get(key, True)
        if v is not True:
            unread = " (the workflow cannot read this setting; please check)" if v is None else ""
            lines.append(f"- {'❓' if v is None else '❌'} **{title}**, {why}{unread}: {how} ([open]({base}/{page}))")
    return lines or ["- ✅ Nothing to set up."]
