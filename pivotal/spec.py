"""Reads pivotal.toml into checked jobs; any key, value or name outside the schema refuses the whole file (fail closed)."""

import re
import tomllib
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")
SECRET = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
# Secrets only the engine's own steps hold: apply's webhook, gpu-deploy's Modal tokens, the gpu job's
# endpoint secrets. No job's secrets, gate route or MCP server may name one.
HELD = frozenset({"PIVOTAL_WEBHOOK", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "MODAL_PROXY_KEY",
                  "MODAL_PROXY_SECRET", "NGROK_AUTHTOKEN", "GPU_ENDPOINT_KEY"})
# The secrets the installed workflow hands the engine's run step, one line each. Any other name needs a line of its own
# under MORE_SECRETS there. The two workflows and this list are held equal by a test.
PASSED = (
    "ANTHROPIC_API_KEY", "CEREBRAS_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_AI_API_KEY",
    "DEEPSEEK_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "MISTRAL_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
    "XAI_API_KEY", "ZAI_API_KEY", "GPU_ENDPOINT_KEY", "KAGGLE_API_TOKEN", "KAGGLE_KEY", "KAGGLE_USERNAME",
    "MODAL_PROXY_KEY", "MODAL_PROXY_SECRET", "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "NGROK_AUTHTOKEN",
    "BASE_SEPOLIA_PRIVATE_KEY", "BLUESKY_APP_PASSWORD", "BLUESKY_HANDLE", "BRAIN_WEBHOOK", "CLOUDFLARE_API_TOKEN",
    "DATABASE_URL")

# An MCP header's value names a secret, after an optional short prefix: "SEARCH_KEY", "$SEARCH_KEY", "Token $GH_TOKEN".
HEADER_VALUE = re.compile(r"(?:([A-Za-z0-9._-]{1,20} )?\$)?([A-Z][A-Z0-9_]{1,63})")
HEADER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,39}")
GATE_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "keep-alive", "te", "upgrade",
                "proxy-authorization", "cookie", "accept-encoding"}  # the gate sets or drops these itself
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,119}")
CLAUDE_MODEL = re.compile(r"claude-[a-z0-9][a-z0-9.-]{0,60}")
IMAGE = re.compile(r"[a-z0-9][a-z0-9._/:-]{0,127}@sha256:[0-9a-f]{64}")
GLOB = re.compile(r"[A-Za-z0-9_*.][A-Za-z0-9._*/-]{0,199}")
EVERY = re.compile(r"([1-9][0-9]{0,2})([hd])")
LABEL = re.compile(r"[a-z][a-z0-9-]{0,49}")
SKILL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}"
                   r"|github:[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}(?:/[A-Za-z0-9._-]{1,100}){0,8}@[0-9a-f]{40}")
NPM = re.compile(r"(@[a-z0-9][a-z0-9._-]{0,100}/)?[a-z0-9][a-z0-9._-]{0,100}@[0-9]+\.[0-9]+\.[0-9]+([-+][0-9A-Za-z.-]{1,40})?")
PIP = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}==[0-9][0-9A-Za-z.+-]{0,40}")
DATASET = re.compile(r"[a-z0-9][a-z0-9-]{0,49}/[a-z0-9][a-z0-9-]{5,49}")
BIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}")
WORKER = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
URL = re.compile(r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?")

# Paths no job may write and no auto-merge may touch. A person merges every change to them.
PROTECTED = ("pivotal.toml", ".github/**", "**/CODEOWNERS", "**/AGENTS.md", "**/CLAUDE.md", "**/.gitattributes",
             ".gitmodules")
# Extensions a verify command does not execute: the only files auto-merge may change.
TEXT_EXT = (".md", ".markdown", ".txt", ".csv", ".tsv", ".rst")
AGENTS = ("omp", "claude")
RUN_MINUTES = 330  # the run job's timeout-minutes in engine.yml; a run GitHub stops there leaves no result
KINDS = ("script", "agent")


class SpecError(ValueError):
    """pivotal.toml is missing, malformed or outside the schema. The message names the key and the fix."""


def _str(rx):
    def check(v, where):
        if not isinstance(v, str) or not rx.fullmatch(v):
            raise SpecError(f"{where}: {v!r} is not allowed (must match {rx.pattern})")
        return v
    return check


def _dataset(v):
    if not isinstance(v, str) or not DATASET.fullmatch(v):
        raise SpecError(f'store.kaggle: {v!r} is not allowed. Write "your-username/dataset-name" in small letters, digits and '
                        "dashes, the name 6 to 50 long")
    return v


def _after(v, where):
    """One job name or a list of them; kept as a list."""
    names = _list(_str(NAME), 10)([v] if isinstance(v, str) else v, where)
    if not names or len(set(names)) != len(names):
        raise SpecError(f"{where}: name one job, or a list of jobs with none twice")
    return names


def _int(lo, hi):
    def check(v, where):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise SpecError(f"{where}: must be a whole number from {lo} to {hi}")
        return v
    return check


def _bool(v, where):
    if not isinstance(v, bool):
        raise SpecError(f"{where}: must be true or false")
    return v


def _every(v, where):
    if not isinstance(v, str) or not EVERY.fullmatch(v):
        raise SpecError(f"{where}: {v!r}: every is at least 1h, in hours or days such as 6h or 1d. GitHub starts "
                        "scheduled runs late, often by hours (docs/guide.md#schedule)")
    return v


def _choice(*opts):
    def check(v, where):
        if v not in opts:
            raise SpecError(f"{where}: must be one of {', '.join(opts)}")
        return v
    return check


def _list(item, most=20):
    def check(v, where):
        if not isinstance(v, list) or len(v) > most:
            raise SpecError(f"{where}: must be a list of at most {most}")
        return [item(x, f"{where}[{i}]") for i, x in enumerate(v)]
    return check


def _glob(v, where):
    _str(GLOB)(v, where)
    if ".." in v.split("/") or "//" in v or v.startswith(".git/") or v == ".git":
        raise SpecError(f"{where}: {v!r} is not a safe repo path")
    return v


def _text(v, where):
    if not isinstance(v, str) or not 0 < len(v) <= 500 or "\0" in v:
        raise SpecError(f"{where}: must be a command of 1 to 500 characters")
    return v


def _user_secret(v, where):
    _str(SECRET)(v, where)
    if v in HELD:
        raise SpecError(f"{where}: {v} is held by Pivotal's own steps and never given to a job")
    return v


def _mcp(v, where):
    forms = ("command", "url", "npm", "pip")
    if not isinstance(v, dict) or not set(v) <= {"name", "secret", "headers", "bin", "args", *forms} or "name" not in v:
        raise SpecError(f"{where}: an MCP server is {{name, url, secret or headers}}, {{name, npm, args}}, "
                        f"{{name, pip, args}} or {{name, command = [...]}}")
    _str(NAME)(v["name"], f"{where}.name")
    given = [f for f in forms if f in v]
    if len(given) != 1:
        raise SpecError(f"{where}: give exactly one of {', '.join(forms)}")
    form = given[0]
    if form != "url" and {"secret", "headers"} & set(v):
        raise SpecError(f"{where}: a server in the box gets no secret (the agent could read it); use a url server")
    if "secret" in v and "headers" in v:
        raise SpecError(f'{where}: give secret (sent as "authorization: Bearer <it>") or headers, not both')
    if form in ("url", "command") and ({"bin", "args"} & set(v)):
        raise SpecError(f"{where}: bin and args go with npm or pip")
    if form == "command":
        _list(_text, 30)(v["command"], f"{where}.command")
    elif form == "url":
        _str(URL)(v["url"], f"{where}.url")
        if "secret" in v:
            _user_secret(v["secret"], f"{where}.secret")
        if "headers" in v:
            h = v["headers"]
            if not isinstance(h, dict) or not 1 <= len(h) <= 4:
                raise SpecError(f"{where}.headers: at most 4 headers, at least 1, as {{ header = \"SECRET_NAME\" }}")
            for name, value in h.items():
                low = name.lower()
                if not HEADER_NAME.fullmatch(name) or low in GATE_HEADERS or low.startswith(("x-omniroute-", "proxy-")):
                    raise SpecError(f"{where}.headers: {name[:40]!r} is not a header an MCP server may get from the gate")
                if not isinstance(value, str) or not HEADER_VALUE.fullmatch(value):
                    raise SpecError(f'{where}.headers.{low}: name a secret, as "SECRET_NAME" or "Bearer $SECRET_NAME"; '
                                    "a key itself never goes in pivotal.toml")
                _user_secret(HEADER_VALUE.fullmatch(value).group(2), f"{where}.headers.{low}")
    else:
        _str(NPM if form == "npm" else PIP)(v[form], f"{where}.{form}")
        if "bin" in v:
            _str(BIN)(v["bin"], f"{where}.bin")
        if "args" in v:
            _list(_text, 30)(v["args"], f"{where}.args")
    return dict(v)


def _cloudflare(v, where):
    if not isinstance(v, dict) or "name" not in v or not set(v) <= {"name", "domain", "spa"}:
        raise SpecError(f'{where}: is {{ name = "my-site" }}, with domain = "site.example.com" and spa = true if you '
                        "want them")
    out = {"name": _str(WORKER)(v["name"], f"{where}.name")}
    if "domain" in v:
        out["domain"] = _str(DOMAIN)(v["domain"], f"{where}.domain")
    if "spa" in v:
        if not isinstance(v["spa"], bool):
            raise SpecError(f"{where}.spa: true or false")
        out["spa"] = v["spa"]
    return out


def github_pages(job: dict) -> bool:
    """Whether the job's site goes to GitHub Pages (a job with cloudflare publishes there instead)."""
    return bool(job.get("pages")) and not job.get("cloudflare")


def _auto(v, where):
    if not isinstance(v, dict) or not set(v) <= {"paths", "max_lines", "max_files", "per_day", "add_only"} \
            or "paths" not in v or not isinstance(v.get("add_only", False), bool):
        raise SpecError(f"{where}: auto is {{paths = [...], max_lines, max_files, per_day, add_only = true or false}}")
    out = {"paths": _list(_glob)(v["paths"], f"{where}.paths"), "max_lines": _int(1, 2000)(v.get("max_lines", 200), where),
           "max_files": _int(1, 100)(v.get("max_files", 10), where), "per_day": _int(1, 50)(v.get("per_day", 3), where),
           "add_only": v.get("add_only", False)}
    for p in out["paths"]:
        if protected(p.replace("*", "x")):
            raise SpecError(f"{where}.paths: {p!r} covers a protected path")
    return out


# key: (kinds it applies to, checker, default, one-line doc). docs/spec.md is generated from this table.
JOB_KEYS = {
    "run": (("script",), _text, None, "Shell command run in the box from the repo root. Makes the job a script job."),
    "agent": (("agent",), _choice(*AGENTS), None, "omp or claude. Makes the job an agent job."),
    "every": (KINDS, _every, None, "The shortest gap between runs, at least 1h: 6h, 1d. Runs start on a scheduled tick, "
              "which GitHub can start hours late (docs/guide.md#schedule)."),
    "after": (KINDS, lambda v, where: _after(v, where), [],
              "Run after this job finishes ok, or after any of a list of jobs: \"scan\" or [\"scan\", \"deploy\"]."),
    "changes": (KINDS, _list(_glob, 20), [],
                "Run when a push to the default branch (a pull request you merge too) changes a file under these paths."),
    "issue": (("agent",), _str(LABEL), None,
              "Run when a writer adds this label to an issue, or comments /pivotal <job> on any issue."),
    "goal": (("agent",), _glob, None, "File holding the standing goal for scheduled or manual runs (instead of an issue)."),
    "image": (KINDS, _str(IMAGE), "box",
              "Container image for the box and verify, pinned by digest. It needs sh; the run command replaces its entrypoint."),
    "timeout": (KINDS, _int(1, 300), 30, "Minutes before the box is stopped."),
    "net": (("script",), _choice("none", "models", "internet"), "none",
            "Script network: none, models (only the models, at $PIVOTAL_GATE), or internet."),
    "secrets": (("script",), _list(_user_secret), [], "Secret names the script box gets as environment variables. "
                   "Never one of Pivotal's own: PIVOTAL_WEBHOOK, the Modal tokens or the GPU endpoint "
                   "secrets."),
    "writes": (KINDS, _list(_glob), [], "Paths the job may change. Others are ignored (scripts) or refused (agents)."),
    "to": (("script",), _choice("main", "pr"), "main", "Where script changes go: commit to the default branch, or a PR."),
    "pages": (("script",), _glob, None, "Folder the script builds; published to GitHub Pages when the run is ok."),
    "cloudflare": (("script",), _cloudflare, None,
                   "Publish the pages folder to Cloudflare Workers instead: {name, domain (optional), spa (optional: "
                   "true serves index.html for every unknown path, for a single-page app)}. Needs the secrets "
                   "CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID."),
    "emits": (("script",), _str(NAME), None, "Queue the script adds items to (it writes out/items.jsonl)."),
    "takes": (("script",), _str(NAME), None, "Queue the script works through (in/items.jsonl in, out/results.jsonl back)."),
    "batch": (("script",), _int(1, 500), 10, "Items per box."),
    "parallel": (("script",), _int(1, 20), 1, "Boxes at once."),
    "attempts": (("script",), _int(1, 10), 3, "Tries per item before it is dead."),
    "model": (KINDS, _str(MODEL), "top",
              "Model: provider/model or a [models] name. Builds (agent jobs) or is $PIVOTAL_MODEL (scripts)."),
    "review": (("agent",), _str(MODEL), "top",
               "Model that checks each agent change, in a fresh session. The builder's own model works too."),
    "reviewer": (("agent",), _choice("omniroute", "claude"), "omniroute",
                 "Who runs the review: omniroute (review is a provider/model or a [models] name) or claude (Claude Code; "
                 "review is a Claude model name)."),
    "verify": (("agent",), _text, None, "Command that must pass in a box with no network and no secrets."),
    "rounds": (("agent",), _int(1, 5), 2, "Build, verify and review rounds before giving up (and plan rounds, with plan)."),
    "plan": (("agent",), _bool, False,
             "Plan first: the agent writes a plan and the reviewer approves it before any code. The build follows the "
             "plan, and the pull request shows it."),
    "tickets": (("agent",), _int(2, 8), None,
                "Plan, then split the work into up to this many tickets: issues built in parallel, each verified and "
                "reviewed, landed one at a time on one pull request. Issue jobs only."),
    "cross": (("agent",), _bool, False,
              "Refuse the spec unless the reviewer's models come from another maker than the builder's (say Google "
              "reviewing OpenAI)."),
    "skills": (("agent",), _list(_str(SKILL), 20), [],
               "Skills the agent loads: repo folders holding a SKILL.md, or github:owner/repo/path@<commit>."),
    "mcp": (("agent",), _list(_mcp, 8), [],
            "MCP servers the agent loads: {url} through the gate (with secret or headers naming repo secrets), "
            "{npm} or {pip} installed for it, or {command}."),
    "store": (KINDS, _choice("read", "write"), None,
              "Mount the Kaggle store at /store: read, or write (script jobs). Needs [store] at the top."),
    "choose": (("agent",), _list(_str(NAME), 10), [],
               "[models] names an issue may pick in a \"Model\" field of its issue form (for issue jobs)."),
    "upstream": (("agent",), _bool, False,
                 "For a repo that is a fork: put each fix alone on a branch that starts at the original project's own "
                 "commit, with a link to open it there. Issue jobs only; you send it, Pivotal never does."),
    "auto": (("agent",), _auto, None, "Opt-in auto-merge for text files under these paths (see docs/security.md)."),
}
TOP_KEYS = {"version", "model", "review", "models", "store", "gpu", "jobs"}


# What a provider reads besides its key. Cloudflare Workers AI: "Requires API Token AND Account ID" (OmniRoute
# docs/reference/PROVIDER_REFERENCE.md, 3.8.56), read from CLOUDFLARE_ACCOUNT_ID (docs/reference/ENVIRONMENT.md).
COMPANIONS = {"CLOUDFLARE_AI_API_KEY": ("CLOUDFLARE_ACCOUNT_ID",)}


# OmniRoute combo strategies Pivotal offers (routing/AUTO-COMBO.md, 3.8.56): "priority" tries the list in order,
# "round-robin" takes turns in sticky batches of 3 successes. The others score past requests, and every run starts
# a fresh router with none.
STRATEGIES = ("priority", "round-robin")


# Your own GPU endpoint ([gpu], docs/gpu.md): the secrets each host needs. Only the gpu job and the router get them.
GPU_HOSTS = {"modal": ("MODAL_PROXY_KEY", "MODAL_PROXY_SECRET"),
             "kaggle": ("KAGGLE_API_TOKEN", "NGROK_AUTHTOKEN", "GPU_ENDPOINT_KEY")}
GPU_DEPLOY = {"run": "python3 -m modal deploy /gpu/modal_app.py && python3 -m modal run /gpu/modal_app.py::fetch",
              "net": "internet", "secrets": ["MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"], "timeout": 90}
WAIT = re.compile(r"([1-9][0-9]?)m")


# What a catalog entry may hand llama-server, flag by flag with its value's pattern: placement, cache types and slots.
# Nothing that names a file, a URL or a port (the hosts set those).
GPU_FLAGS = {"-ot": r"[A-Za-z0-9_.*|\\,-]{1,100}=(CPU|CUDA[0-9])", "-ctk": r"f16|q8_0|q4_0", "-ctv": r"f16|q8_0|q4_0",
             "--parallel": r"[1-8]", "--split-mode": r"layer|row|none", "--n-cpu-moe": r"[0-9]{1,3}",
             "-b": r"[0-9]{2,5}", "-ub": r"[0-9]{2,5}"}
HF_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
GGUF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}(/[A-Za-z0-9][A-Za-z0-9._-]{0,150})?\.gguf")
GPU_MODEL = re.compile(r"[a-z0-9][a-z0-9.-]{0,79}")
ENTRY_KEYS = {"repo", "revision", "hosts", "maker", "about", "license", "source", "tier", "labels"}


def gpu_catalog(path: Path | None = None) -> dict:
    """The models [gpu] may serve: the engine's data/gpu-models.json, or a repo's own catalog file."""
    import json
    path = path or Path(__file__).resolve().parent.parent / "data" / "gpu-models.json"
    try:
        models = json.loads(path.read_text())["models"]
    except (OSError, ValueError, KeyError, TypeError):
        raise SpecError(f"gpu.catalog: {path.name} is missing or is not {{\"models\": {{...}}}}") from None
    if not isinstance(models, dict):
        raise SpecError(f"gpu.catalog: {path.name} holds no models table")
    return models


def gpu_entry(name: str, e, where: str) -> dict:
    """One catalog entry, checked: weights are GGUF files pinned by revision, size and sha256 (data, not code), and
    the flags are the allowlisted ones. Anything else refuses the file."""
    def bad(why):
        raise SpecError(f"{where}: {name}: {why}")
    if not GPU_MODEL.fullmatch(name) or not isinstance(e, dict):
        bad("a model name is lowercase letters, digits, dots and dashes")
    if extra := set(e) - ENTRY_KEYS:
        bad(f"unknown key {sorted(extra)[0]!r}")
    if not HF_REPO.fullmatch(str(e.get("repo"))) or not re.fullmatch(r"[0-9a-f]{40}", str(e.get("revision"))):
        bad("repo is a Hugging Face owner/name and revision its 40-character commit")
    hosts = e.get("hosts")
    if not isinstance(hosts, dict) or not hosts or set(hosts) - set(GPU_HOSTS):
        bad('hosts holds "modal" and "kaggle"')
    for h, v in hosts.items():
        files = v.get("files") if isinstance(v, dict) else None
        if not isinstance(v, dict) or set(v) != {"files", "ctx", "flags"} or not isinstance(files, list) \
                or not 0 < len(files) <= 8:
            bad(f"hosts.{h} holds files (1 to 8), ctx and flags")
        for x in files:
            if not (isinstance(x, dict) and set(x) == {"path", "size", "sha256"} and GGUF.fullmatch(str(x["path"]))
                    and isinstance(x["size"], int) and x["size"] > 0 and re.fullmatch(r"[0-9a-f]{64}", str(x["sha256"]))):
                bad(f"hosts.{h}.files: each is a .gguf path, its size and its sha256")
        if not isinstance(v["ctx"], int) or not 512 <= v["ctx"] <= 1048576:
            bad(f"hosts.{h}.ctx is 512 to 1048576 tokens")
        fl = v["flags"]
        if not isinstance(fl, list) or len(fl) % 2 or not all(
                isinstance(k, str) and isinstance(x, str) and k in GPU_FLAGS and re.fullmatch(GPU_FLAGS[k], x)
                for k, x in zip(fl[::2], fl[1::2], strict=True)):
            bad(f"hosts.{h}.flags: flag and value pairs from {sorted(GPU_FLAGS)}")
    return e


def _gpu(g, lists: dict, root: Path | None = None) -> dict | None:
    """The checked [gpu] table, or None. A list that names gpu/<model> must name another model after it: when the
    endpoint is down or cold past wait, that model serves (docs/gpu.md)."""
    named = {m for ms in lists.values() for m in ms if m.startswith("gpu/")}
    if g is None:
        if named:
            raise SpecError(f"{sorted(named)[0]} needs your own GPU endpoint. Fix: add [gpu] (docs/gpu.md)")
        return None
    if not isinstance(g, dict) or set(g) - {"model", "hosts", "wait", "catalog", "kaggle", "modal"}:
        raise SpecError('[gpu] holds model, hosts, wait, catalog and the [gpu.kaggle] and [gpu.modal] tables')
    where = "data/gpu-models.json"
    if "catalog" in g:  # the repo's own catalog file, such as pivotal-gpu's models.json
        if root is None or not isinstance(g["catalog"], str) or not _safe_rel(g["catalog"]):
            raise SpecError('gpu.catalog: a .json file in the repo, such as "models.json"')
        where = g["catalog"]
        catalog = gpu_catalog(root / where)
        for name, e in catalog.items():  # every entry: the lab's notebook may serve any of them
            gpu_entry(name, e, where)
    else:
        catalog = gpu_catalog()
    if not isinstance(g.get("model"), str) or g["model"] not in catalog:
        raise SpecError(f"gpu.model: {g.get('model')!r} is not in {where}. Use one of {sorted(catalog)[:12]}")
    entry = gpu_entry(g["model"], catalog[g["model"]], where)
    hosts = g.get("hosts", ["modal", "kaggle"])
    if not isinstance(hosts, list) or not hosts or len(set(hosts)) != len(hosts) or set(hosts) - set(GPU_HOSTS):
        raise SpecError('gpu.hosts: a list of "modal" and "kaggle", each once, tried in that order')
    w = WAIT.fullmatch(g.get("wait", "8m")) if isinstance(g.get("wait", "8m"), str) else None
    if not w or int(w.group(1)) > 30:
        raise SpecError('gpu.wait: the longest wait for a cold start, "1m" to "30m"')
    if set(hosts) - set(entry["hosts"]):
        raise SpecError(f"gpu.hosts: {g['model']} has no file for {sorted(set(hosts) - set(entry['hosts']))[0]} in {where}")
    out = {"model": g["model"], "hosts": hosts, "wait": int(w.group(1)) * 60, "entry": entry}
    for h in hosts:
        t = g.get(h)
        want = {"kaggle": {"kernel", "url"}, "modal": {"workspace"}}[h]
        if not isinstance(t, dict) or set(t) != want:
            raise SpecError(f"gpu.{h}: add [gpu.{h}] with {' and '.join(sorted(want))} (docs/gpu.md)")
        out[h] = dict(t)
    if "kaggle" in out:
        _str(DATASET)(out["kaggle"]["kernel"], "gpu.kaggle.kernel")
        if not re.fullmatch(r"https://" + DOMAIN.pattern, out["kaggle"]["url"]):
            raise SpecError("gpu.kaggle.url: your ngrok domain as https://name.ngrok-free.app, with no path")
    if "modal" in out and not WORKER.fullmatch(str(out["modal"]["workspace"])):
        raise SpecError("gpu.modal.workspace: your Modal workspace name, as in https://modal.com/apps/<workspace>")
    for k, ms in lists.items():
        for i, m in enumerate(ms):
            if m.startswith("gpu/") and m != f"gpu/{out['model']}":
                raise SpecError(f"models.{k}: {m!r} is not served: [gpu] serves gpu/{out['model']}")
            if m.startswith("gpu/") and not any(not x.startswith("gpu/") for x in ms[i + 1:]):
                raise SpecError(f"models.{k}: name a model after gpu/, which serves while your GPU is down or cold")
    return out


def gate_models(sp: dict, extra: str | None = None) -> list[str]:
    """The model names the gate forwards to the router: the [models] list names, their models, and every
    provider/model a job names, plus a model picked for this run by someone with write access."""
    combos = sp["router"]["combos"]
    names = set(combos) | {m for ms in combos.values() for m in ms}
    names |= {m for m in (sp["model"], sp["review"]) if m and "/" in m}
    for j in sp["jobs"].values():
        names |= {m for m in (j.get("model"), j.get("review"), *j.get("choose", [])) if m and "/" in m}
    if extra:
        names.add(extra)
    return sorted(names)


def add_secrets(lacking: list[str]) -> str:
    """What to do about missing secrets, for one the installed workflow does not pass by itself too."""
    other = [n for n in (re.match(r"[A-Z][A-Z0-9_]*", x)[0] for x in lacking) if n not in PASSED]
    lines = "its line" if len(other) == 1 else "their lines"
    return "add the secret " + ", ".join(lacking) + (
        f", and {lines} under MORE_SECRETS in .github/workflows/pivotal.yml" if other else "")


def router_env(sp: dict) -> list[str]:
    """Every secret the router is given: the provider keys, then what those providers also read."""
    keys = sp["router"]["keys"]
    return keys + [c for k in keys for c in COMPANIONS.get(k, ()) if c not in keys]


def key_for(model: str) -> str | None:
    """The secret OmniRoute reads for a provider/model id: the provider uppercased, other characters as underscores,
    plus _API_KEY (OmniRoute docs/reference/ENVIRONMENT.md, OMNIROUTE_PROVIDER_ENV_KEYS). None for a bare name."""
    if "/" not in model or model.startswith("gpu/"):  # gpu/ is the repo's own endpoint: [gpu] names its secrets
        return None
    return re.sub(r"[^A-Za-z0-9]", "_", model.split("/", 1)[0]).upper() + "_API_KEY"


# Who made a model, read from the words of its id after the provider: groq/openai/gpt-oss-120b is OpenAI's, served by
# Groq. cross = true refuses a builder and reviewer from one maker; an id naming no maker, or two, is refused, not guessed.
MAKERS = {"anthropic": ("claude",), "openai": ("openai", "gpt", "codex"), "google": ("gemini", "gemma"),
          "meta": ("llama",), "alibaba": ("qwen", "qwq"), "deepseek": ("deepseek",), "xai": ("grok",),
          "mistral": ("mistral", "codestral", "devstral", "magistral", "ministral", "pixtral"),
          "moonshot": ("kimi", "moonshot"), "zhipu": ("glm",), "minimax": ("minimax",), "nvidia": ("nemotron",),
          "poolside": ("laguna",)}


def maker(model: str) -> str | None:
    words = re.split(r"[^a-z0-9]+", model.lower().split("/", 1)[-1])
    found = {m for m, names in MAKERS.items() for w in words for n in names if w.startswith(n)}
    return found.pop() if len(found) == 1 else None


def cross_problem(job: dict, lists: dict, model: str | None = None) -> str:
    """Why the job's builder and reviewer could be one maker's models, or "" when they cannot. model is a build model
    picked for one run; without it, every model the job may build with counts (its model and its choose lists)."""
    def makers(names):
        return {x: maker(x) for n in names for x in lists.get(n, [n])}
    build, review = makers([model] if model else [job["model"], *job.get("choose", [])]), makers([job["review"]])
    unknown = [x for x, mk in {**build, **review}.items() if mk is None]
    if unknown:
        return f"cannot tell who made {unknown[0]!r} (docs/guide.md lists the makers Pivotal reads from a model id)"
    shared = set(build.values()) & set(review.values())
    return f"the builder and the reviewer can both be {sorted(shared)[0]} models" if shared else ""


def refusal(path: str, writes: list[str], agent: bool = False) -> str:
    """Why a job may not change this path, or "" when it may. An agent's change goes to a pull request a person reads,
    so only .github/ (which the workflow token cannot push) is closed to it; a script writes straight to the branch."""
    if not safe_path(path):
        return f"{path[:80]!r} is not a safe path"
    if agent and path.lower().startswith(".github/"):
        return f"{path}: .github/ cannot be changed by a job (the workflow token cannot push it)"
    if not agent and protected(path):
        return f"{path} is protected"
    if not any(match(w, path) for w in writes):
        return f"{path} is outside the job's writes ({', '.join(writes)})"
    return ""


def change_problems(changes: list[dict], writes: list[str]) -> list[str]:
    """Each reason an agent's changes (from state.changes_of) may not be applied."""
    out = [why for c in changes if (why := refusal(c["path"], writes, agent=True))]
    return out + [f"{c['path']}: symlinks and submodules are refused" for c in changes if c["mode"] in ("120000", "160000")]


def mcp_headers(server: dict) -> dict[str, tuple[str, str]]:
    """The headers the gate adds for a url MCP server: lowercase name -> (prefix, secret name). `secret` is short for
    an authorization header with a Bearer prefix."""
    if server.get("secret"):
        return {"authorization": ("Bearer ", server["secret"])}
    out = {}
    for name, value in (server.get("headers") or {}).items():
        prefix, secret = HEADER_VALUE.fullmatch(value).groups()
        out[name.lower()] = (prefix or "", secret)
    return out


def protected(path: str) -> bool:
    """Whether a repo path is one no job may write. Case-insensitive: a checkout on some systems folds case."""
    low = path.lower()
    return any(match(p.lower(), low) for p in PROTECTED)


def match(pattern: str, path: str) -> bool:
    """Glob match where ** spans folders and * stays inside one."""
    rx = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            rx += ".*"
            i += 2
        elif pattern[i] == "*":
            rx += "[^/]*"
            i += 1
        else:
            rx += re.escape(pattern[i])
            i += 1
    return re.fullmatch(rx, path) is not None


def safe_path(path: str) -> bool:
    """A relative repo path with no traversal, no .git and no odd characters."""
    if not 0 < len(path) <= 300:
        return False
    if any(p in ("", ".", "..") or p.lower() == ".git" for p in path.split("/")):
        return False
    return all(c.isprintable() and c not in "\\\"'`$:<>|*?" for c in path)


def _safe_rel(p: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}\.json", p)) and ".." not in p.split("/")


def load(path: Path, pins: dict) -> dict:
    """The checked spec: {"model", "review", "router": {"keys", "combos"}, "jobs": {name: job}}."""
    try:
        doc = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SpecError("pivotal.toml is missing. Fix: add it at the repo root (see docs/guide.md)") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise SpecError(f"pivotal.toml is not valid TOML: {e}") from None
    return check(doc, pins, Path(path).parent)


def check(doc: dict, pins: dict, root: Path | None = None) -> dict:
    extra = set(doc) - TOP_KEYS
    if extra:
        raise SpecError(f"unknown top-level key {sorted(extra)[0]!r}. Fix: use {sorted(TOP_KEYS)}")
    if doc.get("version", 1) != 1:
        raise SpecError("version must be 1")
    top_model = _str(MODEL)(doc["model"], "model") if "model" in doc else None
    top_review = _str(MODEL)(doc["review"], "review") if "review" in doc else None
    models = doc.get("models", {})
    if not isinstance(models, dict) or len(models) > 20:
        raise SpecError('[models] is a table of name = ["provider/model", ...]')
    lists, strategies = {}, {}
    for k, v in models.items():
        _str(NAME)(k, "models")
        strategies[k] = "priority"
        if isinstance(v, dict):
            if set(v) - {"models", "strategy"} or "models" not in v:
                raise SpecError(f'models.{k}: a table holds models = [...] and strategy = "round-robin"')
            if v.get("strategy", "priority") not in STRATEGIES:
                raise SpecError(f"models.{k}.strategy: {v.get('strategy')!r} is not offered. Use \"priority\" (try in "
                                "order, the default) or \"round-robin\" (take turns). OmniRoute's other strategies "
                                "learn from past requests, and Pivotal starts a fresh router every run")
            strategies[k], v = v.get("strategy", "priority"), v["models"]
        lists[k] = _list(_str(MODEL), 10)(v, f"models.{k}")
        for m in lists[k]:
            if "/" not in m:
                raise SpecError(f'models.{k}: {m!r} is not "provider/model" (a list holds model ids, not other lists)')
    store = doc.get("store", {})
    if not isinstance(store, dict) or set(store) - {"kaggle"}:
        raise SpecError('[store] holds kaggle = "owner/dataset-slug" (a private Kaggle dataset)')
    out_store = {"kaggle": _dataset(store["kaggle"])} if "kaggle" in store else None
    gpu = _gpu(doc.get("gpu"), lists, root)
    jobs = doc.get("jobs", {})
    if not isinstance(jobs, dict) or not 0 < len(jobs) <= 50:
        raise SpecError("[jobs] must hold 1 to 50 jobs")
    out = {}
    for name, raw in jobs.items():
        _str(NAME)(name, "job name")
        if built := {"doctor": "the built-in setup check", "tick": "how a timer asks for whatever is due"}.get(name):
            raise SpecError(f"jobs.{name}: the name {name} is {built}. Fix: pick another name")
        if name == "gpu-deploy" and gpu and "modal" in gpu["hosts"]:
            raise SpecError("jobs.gpu-deploy: the name is the built-in Modal deploy of [gpu]. Fix: pick another name")
        out[name] = _job(name, raw, top_model, top_review, pins)
        for m in (out[name].get("model"), out[name].get("review")):
            if m and m.startswith("gpu/"):
                raise SpecError(f"jobs.{name}: name gpu/ inside a [models] list, with a model after it to fall back to")
    if gpu and "modal" in gpu["hosts"]:
        out["gpu-deploy"] = {**_job("gpu-deploy", {**GPU_DEPLOY, "secrets": []}, None, None, pins),
                             "secrets": list(GPU_DEPLOY["secrets"]), "builtin": True}
    for name, job in out.items():
        if job.get("store") and not out_store:
            raise SpecError(f'jobs.{name}.store: add [store] kaggle = "owner/dataset-slug" at the top')
        for c in job.get("choose", []):
            if c not in lists:
                raise SpecError(f"jobs.{name}.choose: {c!r} is not a name under [models]")
        for a in job["after"]:
            if a not in out:
                raise SpecError(f"jobs.{name}.after: no job named {a!r}")
        paths = [[name]]
        while paths:  # each ok run would start the next one forever
            path = paths.pop()
            for nxt in out[path[-1]]["after"]:
                if nxt in path:
                    raise SpecError(f"jobs.{name}.after: {' -> '.join([*path, nxt])} is a cycle")
                paths.append([*path, nxt])
        mcp = [m["name"] for m in job.get("mcp", [])]
        if len(set(mcp)) != len(mcp):
            raise SpecError(f"jobs.{name}.mcp: a server name is used twice")
    sites = [n for n, j in out.items() if github_pages(j)]
    if len(sites) > 1:
        raise SpecError(f"jobs {', '.join(sites)}: only one job may publish to GitHub Pages (a repo has one site). "
                        "Fix: build one site, or publish the others with cloudflare = {...}")
    queues = {j["takes"] for j in out.values() if j.get("takes")}
    for name, job in out.items():
        if job.get("emits") and job["emits"] not in queues:
            raise SpecError(f"jobs.{name}.emits: no job takes queue {job['emits']!r}")
    if sum(1 for j in out.values() if j.get("takes")) != len(queues):
        raise SpecError("each queue is taken by exactly one job")
    for name, job in out.items():
        if job["kind"] == "agent" and job["reviewer"] == "claude" and (job["review"] in lists
                                                                        or not CLAUDE_MODEL.fullmatch(job["review"])):
            raise SpecError(f'jobs.{name}.review: reviewer = "claude" takes a Claude model name such as claude-sonnet-5-5')
        if job.get("cross") and (why := cross_problem(job, lists)):
            raise SpecError(f"jobs.{name}.cross: {why}. Fix: review with another maker's model, or drop cross")

    def routed(j, m):  # a model OmniRoute serves; Claude Code models go straight to Anthropic through the gate
        return m and not (j["kind"] == "agent" and ((j["agent"] == "claude" and m == j.get("model"))
                                                    or (j["reviewer"] == "claude" and m == j.get("review"))))
    used = [m for j in out.values() for m in (j.get("model"), j.get("review"), *j.get("choose", [])) if routed(j, m)]
    for name, j in out.items():
        calls = j["kind"] == "agent" or j.get("net") == "models"
        for m in (j.get("model"), j.get("review"), *j.get("choose", [])):
            if calls and routed(j, m) and "/" not in m and m not in lists:
                raise SpecError(f'jobs.{name}: {m!r} is not a list under [models]. Fix: add that list, or write "provider/model"')
    keys = sorted({k for m in used for x in lists.get(m, [m]) if (k := key_for(x))})
    for name, job in out.items():
        if job["kind"] == "script" and job.get("net") == "models" and not keys:
            raise SpecError(f'jobs.{name}: net = "models" needs a model. Fix: set model = "provider/model" at the top')
    return {"model": top_model, "review": top_review,
            "router": {"keys": keys, "combos": lists, "strategies": strategies}, "store": out_store,
            "gpu": gpu, "jobs": out}


def worst_minutes(job: dict) -> int:
    """An agent job's longest run: each round builds and verifies (a timeout each) and is reviewed (about 10 minutes);
    each plan round plans and is reviewed; and about 15 minutes go to setting up the router, gate and agent."""
    plan_rounds = job["rounds"] if job.get("plan") else 0
    return job["rounds"] * (2 * job["timeout"] + 10) + plan_rounds * (job["timeout"] + 10) + 15


def _job(name: str, raw, top_model, top_review, pins) -> dict:
    where = f"jobs.{name}"
    if not isinstance(raw, dict):
        raise SpecError(f"{where} must be a table")
    if ("run" in raw) == ("agent" in raw):
        raise SpecError(f"{where}: give exactly one of run (script job) or agent (agent job)")
    kind = "script" if "run" in raw else "agent"
    job = {"name": name, "kind": kind}
    for key, value in raw.items():
        if key not in JOB_KEYS:
            raise SpecError(f"{where}: unknown key {key!r}")
        kinds, checker, _, _ = JOB_KEYS[key]
        if kind not in kinds:
            raise SpecError(f"{where}.{key}: only for {' or '.join(kinds)} jobs")
        job[key] = checker(value, f"{where}.{key}")
    for key, (kinds, _, default, _) in JOB_KEYS.items():
        if kind in kinds and key not in job and default is not None:
            job[key] = list(default) if isinstance(default, list) else default
    if job.get("image") == "box":
        job["image"] = pins["box"]["image"]
    for w in job.get("writes", []):
        # A script commits straight to the default branch, so it may never write a protected path. An agent only opens
        # a PR, which a person merges, so it may propose changes to pivotal.toml (that is how agents author automation).
        if kind == "script" and (protected(w.replace("*", "x")) or w in ("**", "*")):
            raise SpecError(f"{where}.writes: {w!r} covers a protected path. Fix: name the folders the job owns")
    if kind == "script" and job.get("model") == "top":
        job["model"] = top_model
        if job["model"] is None:
            del job["model"]
    if kind == "agent":
        for key, top in (("model", top_model), ("review", top_review)):
            if job[key] == "top":
                if not top:
                    raise SpecError(f"{where}: no {key}. Fix: set {key} = \"...\" at the top or in the job")
                job[key] = top
        if not job.get("verify"):
            raise SpecError(f"{where}: an agent job needs verify = \"<command>\"")
        if not job.get("writes"):
            raise SpecError(f"{where}: an agent job needs writes = [...] (the paths it may change)")
        if not (job.get("issue") or job.get("goal")):
            raise SpecError(f"{where}: an agent job needs issue = \"<label>\" or goal = \"<file>\"")
        if job.get("store") == "write":
            raise SpecError(f'{where}.store: an agent reads the store; only script jobs write it')
        if (starts := next((k for k in ("after", "every", "changes") if job.get(k)), None)) and not job.get("goal"):
            raise SpecError(f"{where}.{starts}: a job that starts without an issue needs goal = \"<file>\" to work on")
        if job.get("upstream") and (not job.get("issue") or any(job.get(k) for k in ("goal", "tickets", "auto"))):
            raise SpecError(f"{where}.upstream: a fix for another project comes from an issue and waits for you. "
                            "Fix: use issue = \"<label>\", without goal, tickets or auto")
        if job["agent"] == "claude" and job.get("choose"):
            raise SpecError(f"{where}.choose: names [models] lists, which only omp can use, not Claude Code")
        if job["agent"] == "claude" and not CLAUDE_MODEL.fullmatch(job["model"]):
            raise SpecError(f"{where}.model: claude takes a Claude model name such as claude-sonnet-5-5")
        if job.get("tickets"):
            if not job.get("issue"):
                raise SpecError(f"{where}.tickets: tickets come from an issue. Fix: add issue = \"<label>\"")
            job["plan"] = True  # tickets are cut from the approved plan
        if (worst := worst_minutes(job)) > RUN_MINUTES:
            raise SpecError(f"{where}: can take {worst} minutes ({job['rounds']} rounds of a {job['timeout']}-minute build "
                            f"and verify{' after as many plan rounds' if job['plan'] else ''}"
                            f"), past the {RUN_MINUTES} GitHub gives the run. Fix: lower rounds or timeout")
    else:
        if starts := job.get("takes") and next((k for k in ("every", "after", "changes") if job.get(k)), None):
            raise SpecError(f"{where}: a takes job runs whenever its queue has due items; drop {starts}")
        if job.get("takes") and job.get("to") == "pr":
            raise SpecError(f'{where}: a takes job cannot use to = "pr": each run\'s pull request would replace the one before, '
                            'and lose its items. Fix: drop to = "pr"')
        if job.get("cloudflare") and not job.get("pages"):
            raise SpecError(f'{where}.cloudflare: needs pages = "<folder>", the folder it publishes')
        if job.get("pages") and job.get("to") == "pr":
            raise SpecError(f"{where}: pages publish from the default branch only; use to = \"main\"")
    return job
