"""The Modal app the gpu-deploy job deploys for [gpu] (engine-owned): pinned llama-server, pinned model, proxy auth.

gpu-deploy copies this file and gpu.json (the engine writes it from the checked [gpu] entry and data/pins.json) into a
box that holds only MODAL_TOKEN_ID and MODAL_TOKEN_SECRET, then runs `modal deploy` and `modal run ...::fetch`.
fetch puts the model files in a Modal Volume, each checked by sha256. serve starts llama-server on an L4 behind
Modal's proxy auth (requires_proxy_auth: a request needs the workspace's proxy token,
https://modal.com/docs/guide/webhook-proxy-auth, read 2026-12-18), and scales to zero after scaledown_window.
Nothing here holds a Pivotal or GitHub secret.
"""

import hashlib
import json
import subprocess
import urllib.request
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
CONF = json.loads((HERE / "gpu.json").read_text())
MODELS = Path("/models")
DIR = MODELS / CONF["revision"]

app = modal.App("pivotal-gpu")
volume = modal.Volume.from_name("pivotal-gpu-models", create_if_missing=True)
image = (modal.Image.from_registry(CONF["image"], add_python="3.12").entrypoint([])
         .add_local_file(str(HERE / "gpu.json"), "/root/gpu.json"))


@app.function(image=image, volumes={str(MODELS): volume}, timeout=3600)
def fetch():
    """Downloads each pinned file into the volume unless it is there with the same sha256."""
    for f in CONF["files"]:
        dest = DIR / f["path"]
        done = dest.with_name(dest.name + ".sha256")
        if done.is_file() and done.read_text() == f["sha256"]:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        req = urllib.request.Request(f["url"], headers={"User-Agent": "pivotal-gpu"})
        with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as out:
            while chunk := r.read(1 << 22):
                h.update(chunk)
                out.write(chunk)
        if h.hexdigest() != f["sha256"]:
            dest.unlink()
            raise RuntimeError(f"{f['path']}: sha256 does not match the pin")
        done.write_text(f["sha256"])
        volume.commit()


def argv() -> list[str]:
    return ["/app/llama-server", "-m", str(DIR / CONF["files"][0]["path"]), "--alias", CONF["alias"],
            "--host", "0.0.0.0", "--port", "8080", "-c", str(CONF["ctx"]), "-ngl", "999", "-fa", "on", "--jinja",
            *CONF["flags"]]


@app.function(image=image, gpu=CONF["gpu"], memory=CONF["memory"], volumes={str(MODELS): volume}, timeout=3600,
              scaledown_window=CONF["scaledown"], max_containers=1)
@modal.web_server(8080, startup_timeout=CONF["startup"], label="pivotal-gpu", requires_proxy_auth=True)
def serve():
    missing = [f["path"] for f in CONF["files"] if not (DIR / (f["path"] + ".sha256")).is_file()]
    if missing:
        raise RuntimeError("the model files are not in the volume yet: run the gpu-deploy job")
    subprocess.Popen(argv())
