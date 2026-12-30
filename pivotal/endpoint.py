"""Your own GPU endpoint ([gpu], docs/gpu.md): wakes it, checks it, and gives the router provider gpu. Never blocks a run.

Hosts are tried in the [gpu] order. Modal: llama-server behind Modal's proxy auth at
https://<workspace>--pivotal-gpu.modal.run, woken by a request (gpu-deploy deploys it). Kaggle: a private notebook
behind your ngrok domain, pushed by the Kaggle box (kgpu.py) when the domain does not answer. Before each use, a
keyless /v1/models and /v1/chat/completions must be refused (401 or 403) and a keyed /v1/models must list the model
(fail closed). An endpoint that is down, cold past wait, or open without a key is skipped: each list then serves
from the model after gpu/, and the run says so.
"""

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from pivotal import box
from pivotal import spec as specmod
from pivotal import store as storemod

ENGINE = Path(__file__).resolve().parent


def url(sp: dict, host: str) -> str:
    g = sp["gpu"]
    return g["kaggle"]["url"].rstrip("/") if host == "kaggle" else f"https://{g['modal']['workspace']}--pivotal-gpu.modal.run"


def credential(host: str, secrets: dict) -> tuple[str, dict]:
    """The bearer the router sends, and its extra headers. Modal reads "Bearer <proxy key>.<proxy secret>"
    (https://modal.com/docs/guide/webhook-proxy-auth, read 2026-12-18); ngrok's free domain shows browsers a warning
    page unless a request sends ngrok-skip-browser-warning (https://ngrok.com/docs/faq/browser-warning.md, same day)."""
    if host == "modal":
        return f"{secrets.get('MODAL_PROXY_KEY', '')}.{secrets.get('MODAL_PROXY_SECRET', '')}", {}
    return secrets.get("GPU_ENDPOINT_KEY", ""), {"ngrok-skip-browser-warning": "1"}


def lacking(sp: dict, secrets: dict) -> list[str]:
    """The secrets each listed host still needs, by name."""
    out = []
    for h in sp["gpu"]["hosts"]:
        for name in specmod.GPU_HOSTS[h]:
            if name == "KAGGLE_API_TOKEN" and storemod.creds(secrets):
                continue
            if not secrets.get(name):
                out.append(f"{name} (for gpu on {h})")
    return out


def named(job: dict, sp: dict) -> bool:
    """True when a model the job may use is gpu/ (always inside a [models] list)."""
    lists = sp["router"]["combos"]
    return any(m.startswith("gpu/") for x in (job.get("model"), job.get("review"), *job.get("choose", []))
               for m in lists.get(x or "", []))


def without(combos: dict) -> dict:
    return {k: [m for m in ms if not m.startswith("gpu/")] for k, ms in combos.items()}


def config(sp: dict, pins: dict, host: str) -> dict:
    """What the host downloads and runs, from data/gpu-models.json and data/pins.json. Holds no secret."""
    name, m = sp["gpu"]["model"], sp["gpu"]["entry"]
    h = m["hosts"][host]
    files = [{**f, "url": f"https://huggingface.co/{m['repo']}/resolve/{m['revision']}/{f['path']}"} for f in h["files"]]
    out = {"alias": name, "revision": m["revision"], "ctx": h["ctx"], "flags": h["flags"], "files": files}
    if host == "modal":  # RAM for what stays off the GPU (Qwen4's n-gram table), plus 8 GiB
        return {**out, "image": pins["llama"]["image"], "gpu": "L4", "scaledown": 300, "startup": 1200,
                "memory": 8192 + sum(f["size"] for f in files[1:]) // 2**20}
    return {**out, "llama": pins["llama"]["kaggle"], "archive": pins["llama"]["archive"],
            "ngrok": {k: pins["ngrok"][k] for k in ("url", "sha256")}}


def call(method: str, address: str, headers: dict, body: bytes | None = None, timeout: float = 20) -> tuple[int, bytes]:
    req = urllib.request.Request(address, data=body, method=method, headers={"User-Agent": "pivotal", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(1 << 20)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (OSError, ValueError):
        return 0, b""


def check(sp: dict, host: str, secrets: dict, http=call, timeout: float = 20) -> str:
    """'' when the endpoint refuses keyless calls and serves the model with the key; else why not."""
    base, (key, extra) = url(sp, host), credential(host, secrets)
    chat = json.dumps({"model": sp["gpu"]["model"], "max_tokens": 1,
                       "messages": [{"role": "user", "content": "ping"}]}).encode()
    for method, path, body in (("GET", "/v1/models", None), ("POST", "/v1/chat/completions", chat)):
        status, _ = http(method, base + path, {**extra, "content-type": "application/json"}, body, timeout)
        if 200 <= status < 300:
            return f"{host}: {path} answers without the key, so it is refused"
        if status not in (401, 403):
            return f"{host}: not answering ({status or 'no connection'})"
    status, data = http("GET", base + "/v1/models", {**extra, "Authorization": f"Bearer {key}"}, None, timeout)
    try:
        ids = [x.get("id") for x in json.loads(data).get("data", [])] if status == 200 else []
    except (ValueError, AttributeError):
        ids = []
    return "" if sp["gpu"]["model"] in ids else f"{host}: the key did not open /v1/models ({status or 'no connection'})"


def node(sp: dict, secrets: dict, http=call) -> tuple[dict | None, str]:
    """The router's provider node for the first host that passes the check, and a note for the run record."""
    why = []
    for h in sp["gpu"]["hosts"]:
        if any(x.endswith(f"on {h})") for x in lacking(sp, secrets)):
            continue
        if not (w := check(sp, h, secrets, http)):
            key, headers = credential(h, secrets)
            return {"prefix": "gpu", "baseUrl": url(sp, h) + "/v1", "apiKey": key, "headers": headers}, \
                f"gpu/{sp['gpu']['model']} served from {h}"
        why.append(w)
    return None, ("; ".join(why) or "no [gpu] host is set up") + "; the next model in the list served"


def up(sp: dict, secrets: dict, kick, http=call, clock=time.monotonic, sleep=time.sleep) -> list[str]:
    """The gpu job: makes the first host it can answer within wait. kick(job) runs the Kaggle box and returns its
    result. Every outcome is a note; none fails the run (the legs fall through on their own)."""
    notes, wait = [], sp["gpu"]["wait"]
    for h in sp["gpu"]["hosts"]:
        if miss := [x for x in lacking(sp, secrets) if x.endswith(f"on {h})")]:
            notes.append(f"{h}: needs setup ({', '.join(miss)})")
            continue
        if not check(sp, h, secrets, http):
            return [*notes, f"{h}: up"]
        if h == "kaggle":
            r = kick({"kernel": sp["gpu"]["kaggle"]["kernel"], "url": url(sp, h), "wait": wait})
            state = r.get("state", "error")
        else:  # a keyed request wakes a Modal container from zero; it answers when llama-server has loaded
            deadline, state = clock() + wait, "cold"
            while clock() < deadline:
                if not check(sp, h, secrets, http, timeout=max(1.0, min(120.0, deadline - clock()))):
                    state = "up"
                    break
                sleep(10)
        if state == "up":
            if not (why := check(sp, h, secrets, http)):
                return [*notes, f"{h}: up after a start"]
            notes.append(f"started, but {why}")
            continue
        err = r.get("error") if h == "kaggle" else None
        notes.append(f"{h}: {state} after {wait // 60}m" + (f" ({err})" if err else ""))
    return [*notes, "the legs use the next model in each list"]


def kaggle_box(sp: dict, pins: dict, secrets: dict, cache: Path, work: Path, job: dict) -> dict:
    """Runs kgpu.py in the Kaggle box with only the Kaggle key, the ngrok token and the endpoint key."""
    work.mkdir(parents=True, exist_ok=True)
    os.chmod(work, 0o777)
    job = {**job, "config": config(sp, pins, "kaggle"), "source": (ENGINE / "gpu" / "kaggle_serve.py").read_text()}
    (work / "job.json").write_text(json.dumps(job))
    env = {**storemod.creds(secrets), **{k: secrets[k] for k in ("NGROK_AUTHTOKEN", "GPU_ENDPOINT_KEY")}}
    rc, _ = box.run_box(pins["box"]["image"], ["python3", "/engine/kgpu.py", "up", "/x"], network="bridge",
                        mounts=[(str(ENGINE / "kgpu.py"), "/engine/kgpu.py", "ro"),
                                (str(storemod.tools(pins, cache)), "/tools", "ro"), (str(work), "/x", "rw")],
                        env=env, timeout_s=job["wait"] + 1200, name=f"pv-kgpu-{os.getpid()}")
    try:
        return json.loads((work / "result.json").read_text())
    except (OSError, ValueError):
        return {"state": "error", "error": f"the Kaggle step left no result (exit {rc})"}
