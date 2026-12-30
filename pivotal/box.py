"""Runs boxes (containers) on the runner: the networks, the router, the gate, the isolation probe and each box.

Layout per leg: network IN is internal (box and gate only, no route out); network OUT is a normal bridge (gate and
router). The router holds the provider keys; the gate holds only the credentials it adds; a box holds no key unless it
is a script box that names secrets. Docker calls never put a secret value in argv: values travel in the docker
client's environment and are named with -e NAME.
"""

import json
import os
import secrets as rnd
import subprocess
import time
from pathlib import Path

from pivotal import spec as specmod

ENGINE = Path(__file__).resolve().parent
GATE_PORT = 8080
V1_PATHS = ["/chat/completions", "/messages", "/messages/count_tokens", "/responses", "/models"]
# OmniRoute ENVIRONMENT.md (3.8.56): the emergency fallback, on by default, "reroutes failed requests to the free
# nvidia/... model"; a repo's calls go only to the models it chose.
ROUTER_FLAGS = ["REQUIRE_API_KEY=false", "OMNIROUTE_PROVIDER_ENV_KEYS=true", "OMNIROUTE_EMERGENCY_FALLBACK=false"]
# OmniRoute docs/compression/RTK_COMPRESSION.md (3.8.56): RTK shortens tool output (test logs, git, builds) before it
# reaches the model; measured on the pinned image, one agent turn with a failing test log went 2551 -> 941 tokens.
# It is off by default and lossy, so it runs only when a request asks for it: the gate adds the header to every call.
# Caveman (it rewrites prose) stays off: on Pivotal's prompts it saved 3% and changed the wording of the rules.
COMPRESS, RTK = "x-omniroute-compression", "engine:rtk"
COMPRESSION = {"enabled": True, "engines": {"rtk": {"enabled": True}, "caveman": {"enabled": False}},
               "rtkConfig": {"enabled": True}, "cavemanConfig": {"enabled": False}}
SEED = """const b='http://127.0.0.1:%d', s=JSON.parse(require('fs').readFileSync(0,'utf8'));
const call=(p,m,body,cookie)=>fetch(b+p,{method:m,headers:{'content-type':'application/json',...(cookie&&{cookie})},
  body:JSON.stringify(body)});
(async()=>{
  const r=await call('/api/auth/login','POST',{password:process.env.INITIAL_PASSWORD});
  if(r.status!==200)process.exit(2);
  const ck=r.headers.getSetCookie().map(c=>c.split(';')[0]).join('; ');
  if((await call('/api/settings/compression','PUT',s.compression,ck)).status>=300)process.exit(3);
  for(const n of s.nodes){
    const r=await call('/api/provider-nodes','POST',{name:n.prefix,prefix:n.prefix,apiType:'chat',
      type:'openai-compatible',baseUrl:n.baseUrl,customHeaders:n.headers},ck);
    if(r.status>=300)process.exit(5);
    const id=(await r.json()).node.id;
    if((await call('/api/providers','POST',{provider:id,apiKey:n.apiKey,name:n.prefix},ck)).status>=300)process.exit(6);
  }
  for(const [name,[strategy,models]] of Object.entries(s.combos))
    if((await call('/api/combos','POST',{name,strategy,models},ck)).status>=300)process.exit(4);
})()"""


class BoxError(RuntimeError):
    """A box, network or service could not be set up. The leg fails closed."""


TAIL = 4000  # characters of a box's output that are kept: its end


def docker(*args, env=None, timeout=120, check=True, input_text=None) -> subprocess.CompletedProcess:
    full_env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DOCKER_HOST", "XDG_RUNTIME_DIR")}
    full_env.update(env or {})
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, errors="replace", env=full_env,
                           timeout=timeout, input=input_text)
    except subprocess.TimeoutExpired:
        raise BoxError(f"docker {args[0]} timed out after {timeout}s") from None
    if check and r.returncode != 0:
        raise BoxError(f"docker {args[0]} failed: {r.stderr.strip()[-300:]}")
    return r


HARDEN = ["--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "1024", "--memory", "6g"]


class Stack:
    """The networks and services of one leg. Use as a context manager: everything is removed on exit."""

    def __init__(self, tag: str, pins: dict):
        self.tag = tag
        self.pins = pins
        self.net_in = f"pv-in-{tag}"
        self.net_out = f"pv-out-{tag}"
        self.router = None
        self.gate = None
        self.gate_url = f"http://pv-gate-{tag}:{GATE_PORT}"
        self.host_port = 0
        self.log_dir = None
        self.made: list[tuple[str, str]] = []

    def __enter__(self):
        docker("network", "create", "--internal", self.net_in)
        self.made.append(("network", self.net_in))
        docker("network", "create", self.net_out)
        self.made.append(("network", self.net_out))
        return self

    def __exit__(self, *exc):
        for kind, name in reversed(self.made):
            if kind == "container":
                docker("rm", "-f", name, check=False)
        for kind, name in reversed(self.made):
            if kind == "network":
                docker("network", "rm", name, check=False)

    def start_router(self, keys: dict[str, str], combos: dict[str, list[str]], strategies: dict[str, str] | None = None,
                     ready_timeout=120, nodes: list[dict] | None = None):
        """OmniRoute, headless: provider keys as environment; compression, combos and the repo's own GPU endpoint (an
        OpenAI-compatible provider node, its key sent on stdin) set through its admin API with a one-run password.
        It joins only the outbound network, so no box can reach it. Measured on the pinned image: a node's models
        serve as <prefix>/<model> in combos, its key goes out as a bearer with its headers, and a combo whose node
        answers 503 serves from the next model."""
        name = f"pv-router-{self.tag}"
        run_env = {k: v for k, v in keys.items() if v}
        boot = {"JWT_SECRET": rnd.token_urlsafe(48), "API_KEY_SECRET": rnd.token_urlsafe(48),
                "INITIAL_PASSWORD": rnd.token_urlsafe(32), "STORAGE_ENCRYPTION_KEY": rnd.token_urlsafe(48)}
        run_env.update(boot)
        flags = [x for k in run_env for x in ("-e", k)]
        docker("run", "-d", "--name", name, "--network", self.net_out, "--network-alias", "router", *flags,
               *[x for f in ROUTER_FLAGS for x in ("-e", f)],
               self.pins["router"]["image"], env=run_env, timeout=600)
        self.made.append(("container", name))
        self.router = name
        port = self.pins["router"]["port"]
        deadline = time.time() + ready_timeout
        probe = f"fetch('http://127.0.0.1:{port}/api/health').then(r=>process.exit(r.status<500?0:1)).catch(()=>process.exit(1))"
        while docker("exec", name, "node", "-e", probe, check=False).returncode != 0:
            if time.time() > deadline:
                raise BoxError(f"router not ready after {ready_timeout}s")
            time.sleep(1)
        given = {k: [(strategies or {}).get(k, "priority"), v] for k, v in combos.items()}
        r = docker("exec", "-i", name, "node", "-e", SEED % port, check=False,
                   input_text=json.dumps({"compression": COMPRESSION, "combos": given, "nodes": nodes or []}))
        if r.returncode != 0:  # 2 login, 3 compression, 4 a combo, 5 and 6 the GPU node
            raise BoxError(f"router refused its settings (exit {r.returncode})")
        return name

    def start_gate(self, routes: list[dict], creds: dict[str, str], log_dir: Path):
        """The gate container on both networks; port published on the host's loopback for the engine's own calls."""
        name = f"pv-gate-{self.tag}"
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.log_dir, 0o777)
        cfg = self.log_dir.parent / f"gate-{self.tag}"
        cfg.mkdir(exist_ok=True)
        (cfg / "routes.json").write_text(json.dumps({"routes": routes}))
        env = {k: v for k, v in creds.items() if v}
        flags = [x for k in env for x in ("-e", k)]
        docker("create", "--name", name, "--network", self.net_out, *HARDEN, "--user", "65534:65534",
               "--read-only", "-p", f"127.0.0.1::{GATE_PORT}", *flags,
               "-v", f"{ENGINE / 'gate.py'}:/gate/gate.py:ro", "-v", f"{cfg}:/gate/cfg:ro", "-v", f"{self.log_dir}:/log",
               self.pins["box"]["image"], "python3", "-I", "/gate/gate.py", "/gate/cfg/routes.json", str(GATE_PORT),
               "/log/gate.jsonl", env=env)
        self.made.append(("container", name))
        docker("network", "connect", "--alias", "gate", self.net_in, name)
        docker("start", name)
        self.gate = name
        out = docker("port", name, str(GATE_PORT)).stdout.strip().splitlines()[0]
        self.host_port = int(out.rsplit(":", 1)[1])
        deadline = time.time() + 30
        while True:
            try:
                import urllib.request
                urllib.request.urlopen(f"http://127.0.0.1:{self.host_port}/", timeout=2)
            except Exception as e:  # any HTTP answer (the 403 for /) means it is up
                if getattr(e, "code", 0):
                    break
                if time.time() > deadline:
                    raise BoxError("gate did not start") from None
                time.sleep(0.3)
            else:
                break
        return name

    def ip_of(self, container: str, network: str) -> str:
        fmt = "{{(index .NetworkSettings.Networks \"%s\").IPAddress}}" % network
        return docker("inspect", "-f", fmt, container).stdout.strip()

    def probe(self, held: dict[str, str]) -> list[str]:
        """Runs the isolation self-test in a box on the internal network. Returns the problems (empty = isolated)."""
        targets = [["1.1.1.1", 443], ["8.8.8.8", 53], ["140.82.112.3", 443], ["169.254.169.254", 80],
                   ["172.17.0.1", 22], ["172.17.0.1", 80]]
        if self.router:
            targets.append([self.ip_of(self.router, self.net_out), self.pins["router"]["port"]])
            targets.append([self.router, self.pins["router"]["port"]])
        if self.gate:
            targets.append([self.ip_of(self.gate, self.net_out), GATE_PORT])
        r = docker("run", "--rm", "--network", self.net_in, *HARDEN, "--user", "65534:65534", "--read-only",
                   "-v", f"{ENGINE / 'probe.py'}:/probe.py:ro", self.pins["box"]["image"],
                   "python3", "-I", "/probe.py", json.dumps(targets), "http://gate:%d" % GATE_PORT, timeout=120,
                   check=False)
        return check_probe(r.stdout, held)


def check_probe(stdout: str, held: dict[str, str]) -> list[str]:
    """The isolation rules, applied to the probe's report. Any missing or odd report is a failure (fail closed)."""
    from pivotal import scan
    try:
        rep = json.loads(stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return ["the probe printed no report"]
    problems = []
    if rep.get("connected"):
        problems.append("the box reached " + ", ".join(rep["connected"]))
    if rep.get("resolved"):
        problems.append("the box resolved " + ", ".join(rep["resolved"]))
    if rep.get("gate_admin") != 403:
        problems.append(f"the gate answered an admin path with {rep.get('gate_admin')}, not 403")
    if rep.get("docker_sock") is not False:
        problems.append("the box sees a docker socket")
    env_blob = json.dumps(rep.get("env", {})).encode()
    found = scan.leaks({"env": env_blob}, held)
    if found:
        problems.append("the box environment holds " + ", ".join(found))
    return problems


ANTHROPIC_PATHS = ["/v1/messages", "/v1/messages/count_tokens", "/v1/models"]


def model_routes(router: bool, claude_creds: dict[str, str], mcp: list[dict], models: list[str] | None = None,
                 mcp_creds: dict[str, str] | None = None,
                 claude_models: list[str] | None = None) -> tuple[list[dict], dict[str, str]]:
    """The gate's routes and the credentials it needs. Model calls go to the router; Claude Code to Anthropic with the
    subscription token or API key added; each declared remote MCP server under /mcp/<name>/ with its own auth headers
    (spec.mcp_headers) added. MCP secrets come apart from Claude's, so an MCP header never opens /anthropic/."""
    routes, creds = [], {}
    if router:
        routes.append({"prefix": "/v1/", "upstream": "http://router:20128/v1", "paths": V1_PATHS,
                       "methods": ["GET", "POST"], "models": sorted(models or []), "headers": {COMPRESS: RTK}})
    if claude_creds.get("CLAUDE_CODE_OAUTH_TOKEN"):
        routes.append({"prefix": "/anthropic/", "upstream": "https://api.anthropic.com", "paths": ANTHROPIC_PATHS,
                       "methods": ["GET", "POST"], "models": sorted(claude_models or []),
                       "headers": {"authorization": "$CLAUDE_CODE_OAUTH_TOKEN"},
                       "formats": {"authorization": "Bearer {}"}, "append": {"anthropic-beta": "oauth-2025-04-20"}})
        creds["CLAUDE_CODE_OAUTH_TOKEN"] = claude_creds["CLAUDE_CODE_OAUTH_TOKEN"]
    elif claude_creds.get("ANTHROPIC_API_KEY"):
        routes.append({"prefix": "/anthropic/", "upstream": "https://api.anthropic.com", "paths": ANTHROPIC_PATHS,
                       "methods": ["GET", "POST"], "models": sorted(claude_models or []),
                       "headers": {"x-api-key": "$ANTHROPIC_API_KEY"}})
        creds["ANTHROPIC_API_KEY"] = claude_creds["ANTHROPIC_API_KEY"]
    for server in mcp:
        if "url" not in server:
            continue
        r = {"prefix": f"/mcp/{server['name']}/", "upstream": server["url"], "paths": "*",
             "methods": ["GET", "POST", "DELETE"]}
        for header, (prefix, secret) in specmod.mcp_headers(server).items():
            r.setdefault("headers", {})[header] = "$" + secret
            r.setdefault("formats", {})[header] = prefix + "{}"
            creds[secret] = (mcp_creds or {}).get(secret, "")
        routes.append(r)
    return routes, creds


def run_box(image: str, command: list[str], *, network: str, mounts: list[tuple[str, str, str]],
            env: dict[str, str], timeout_s: int, name: str, workdir: str = "/work", user: str | None = None) -> tuple[int, str]:
    """Runs one box and returns (exit code, last 4000 characters of output). Exit 124 means it hit the timeout."""
    flags = [x for k in env for x in ("-e", k)]
    vols = [x for src, dst, mode in mounts for x in ("-v", f"{src}:{dst}:{mode}")]
    user = user or f"{os.getuid()}:{os.getgid()}"
    args = ["run", "--rm", "--name", name, "--network", network, *HARDEN, "--user", user, "--workdir", workdir,
            "--tmpfs", "/tmp:exec,size=2g", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1", *flags, *vols,
            # the command replaces the image's own entrypoint, so CLI images (pandoc, jq) run `sh -c` too
            "--entrypoint", command[0], image, *command[1:]]
    try:
        r = docker(*args, env=env, timeout=timeout_s, check=False)
    except BoxError:
        docker("rm", "-f", name, check=False)
        return 124, "timed out"
    return r.returncode, (r.stdout + r.stderr)[-TAIL:]


def gate_log(log_dir: Path) -> list[dict]:
    p = Path(log_dir) / "gate.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


LIMIT_STATUSES = {429, 503, 529}


def last_status(log: list[dict]) -> int | None:
    """The status of the last model call in a gate log, or None when there was none."""
    model_calls = [x for x in log if x.get("p", "").startswith(("/v1/", "/anthropic/"))]
    return model_calls[-1].get("s") if model_calls else None


def limited(log: list[dict]) -> bool:
    """Whether the last model call answered with a rate, quota or overload status: the run waits instead of failing."""
    return last_status(log) in LIMIT_STATUSES
