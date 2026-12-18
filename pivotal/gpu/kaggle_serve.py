"""The Kaggle serve kernel (engine-owned): pinned llama-server and model files checked by sha256, behind your ngrok domain.

The gpu step pushes this file as the one cell of a private notebook, with a private dataset holding secrets.json (the
ngrok token, the endpoint key, the domain) and config.json (what to download and how to start it). Kaggle Secrets do
not reach a notebook pushed from the API (v2, measured), so the dataset is the only way in. It serves while used and
leaves after 20 idle minutes, at 11 hours, or at once when the domain is already online elsewhere (ERR_NGROK_334).
Nothing restarts it. Stdlib only; the idle logic is v2's kaggle/lifecycle.py, trimmed.
"""

import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

IDLE_S = 20 * 60  # leave after 20 minutes without a request
HARD_S = 11 * 3600  # and at 11 hours from the start (Kaggle's own session cap is 12 h)
LOAD_S = 15 * 60  # a server not healthy by then is a failed start
POLL_S = 5
PORT = 8080
TMP = "/tmp/pivotal"
MIN_SECRET = 16
# llama-server /metrics (with --metrics): counters that rise with served work, and the requests running now. A poll
# of /v1/models decodes nothing, so a client that only checks does not keep the session up.
ACTIVITY = ("llamacpp:prompt_tokens_total", "llamacpp:tokens_predicted_total", "llamacpp:n_decode_total")
BUSY = "llamacpp:requests_processing"
# https://ngrok.com/docs/errors/err_ngrok_334/ (read 2026-12-18): "The endpoint <URL> is already online."
BOUND = re.compile(r"ERR_NGROK_334|already\s+online", re.IGNORECASE)


def parse_activity(text: str):
    """(sum of the served-work counters, whether a request runs) from /metrics, or None when none is there."""
    seen = {}
    for line in text.splitlines():
        parts = line.split()
        if not line.startswith("#") and len(parts) == 2 and (parts[0] in ACTIVITY or parts[0] == BUSY):
            try:
                v = float(parts[1])
            except ValueError:
                continue
            if v == v and v >= 0:
                seen[parts[0]] = v
    if not any(n in seen for n in ACTIVITY):
        return None
    return int(sum(seen.get(n, 0) for n in ACTIVITY)), seen.get(BUSY, 0) > 0


class Watchdog:
    """The idle, load and hard deadlines on an injected monotonic clock."""

    def __init__(self, clock, idle_s=IDLE_S, hard_s=HARD_S, load_s=LOAD_S):
        self.clock, self.idle_s, self.hard_s, self.load_s = clock, idle_s, hard_s, load_s
        self.start = self.last_use = clock()
        self.launch_at = self.ready_at = self.counter = None

    def launched(self):
        self.launch_at = self.clock()

    def ready(self):
        self.ready_at = self.last_use = self.clock()
        self.counter = None

    def observe(self, sample):
        """A running request, or a counter above the highest seen, is use. A lower value is a glitch, not use."""
        if sample is None or self.ready_at is None:
            return
        counter, busy = sample
        if busy or (self.counter is not None and counter > self.counter):
            self.last_use = self.clock()
        if self.counter is None or counter > self.counter:
            self.counter = counter

    def verdict(self):
        now = self.clock()
        if now - self.start >= self.hard_s:
            return "hard"
        if self.ready_at is None:
            return "load" if self.launch_at is not None and now - self.launch_at >= self.load_s else None
        return "idle" if now - self.last_use >= self.idle_s else None


def watch(dog, sample, sleep, alive=lambda: True, poll_s=POLL_S) -> str:
    """Polls until a deadline passes; a dead llama-server is 'error'."""
    while True:
        if not alive():
            return "error"
        dog.observe(sample())
        if reason := dog.verdict():
            return reason
        sleep(poll_s)


def redact(text: str, secrets) -> str:
    for s in sorted((s for s in secrets if isinstance(s, str) and len(s) >= MIN_SECRET), key=len, reverse=True):
        text = text.replace(s, "[hidden]")
    return text


def fetch(url: str, sha256: str, dest: str, tries: int = 3) -> str:
    """Downloads url to dest unless a file with that sha256 is already there; refuses any other content. A dropped
    connection is tried again, twice (a TLS handshake to github.com timed out in a local run, 2026-12-18)."""
    if os.path.isfile(dest) and digest(dest) == sha256:
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "pivotal-gpu"})
    for n in range(tries):
        h = hashlib.sha256()
        try:
            with urllib.request.urlopen(req, timeout=120) as r, open(dest + ".part", "wb") as f:
                while chunk := r.read(1 << 22):
                    h.update(chunk)
                    f.write(chunk)
            break
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(10 * (n + 1))
    if h.hexdigest() != sha256:
        os.unlink(dest + ".part")
        raise RuntimeError(f"{os.path.basename(dest)}: sha256 does not match the pin")
    os.replace(dest + ".part", dest)
    return dest


def digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def prebuilt_ok(version: str) -> bool:
    """The release's Ubuntu prebuilt needs glibc 2.38: it failed to load on Debian 12's 2.36 (local run, 2026-12-18)."""
    m = re.fullmatch(r"glibc (\d+)\.(\d+)", version or "")
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (2, 38)


def cmake_argv(src: str) -> list[str]:
    """v2's configure, which built and served live on Kaggle's T4 (run 43279525237): static, CUDA for sm_75."""
    return ["cmake", "-S", src, "-B", f"{src}/build", "-DGGML_CUDA=ON", "-DGGML_CUDA_NO_VMM=ON", "-DBUILD_SHARED_LIBS=OFF",
            "-DCMAKE_CUDA_ARCHITECTURES=75", "-DLLAMA_CURL=OFF", "-DLLAMA_BUILD_UI=OFF", "-DLLAMA_USE_PREBUILT_UI=OFF",
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_LIBRARY_PATH=/usr/local/cuda/lib64/stubs"]


def engine(conf: dict, say) -> tuple[str, list[str]]:
    """llama-server and the library folders it needs: the pinned prebuilt, or a build from the pinned source."""
    version = os.confstr("CS_GNU_LIBC_VERSION") if "CS_GNU_LIBC_VERSION" in os.confstr_names else ""
    libs = []
    if prebuilt_ok(version):
        for t in conf["llama"]:
            tar = fetch(t["url"], t["sha256"], f"{TMP}/{t['url'].rsplit('/', 1)[1]}")
            with tarfile.open(tar) as tf:
                tf.extractall(f"{TMP}/llama", filter="data")
                libs.append(f"{TMP}/llama/{tf.getnames()[0].split('/')[0]}")
        say(f"engine: prebuilt llama.cpp ({version})")
        return next(iter(glob.glob(f"{TMP}/llama/*/llama-server"))), libs
    say(f"engine: {version or 'this libc'} is older than glibc 2.38: building llama-server from the pinned source "
        "(about 29 minutes in v2)")
    a = conf["archive"]
    with tarfile.open(fetch(a["url"], a["sha256"], f"{TMP}/llama-src.tar.gz")) as tf:
        tf.extractall(f"{TMP}/src", filter="data")
        src = f"{TMP}/src/{tf.getnames()[0].split('/')[0]}"
    subprocess.run(cmake_argv(src), check=True, capture_output=True, timeout=1800)
    subprocess.run(["cmake", "--build", f"{src}/build", "--target", "llama-server", "-j", "4"], check=True,
                   capture_output=True, timeout=3600)
    return f"{src}/build/bin/llama-server", libs


def server_argv(conf: dict, binary: str, model: str, key_file: str) -> list[str]:
    return [binary, "-m", model, "--alias", conf["alias"], "--host", "127.0.0.1", "--port", str(PORT),
            "-c", str(conf["ctx"]), "-ngl", "999", "-fa", "on", "--jinja", "--metrics", "--api-key-file", key_file,
            *conf["flags"]]


def open_tunnel(token: str, domain: str):
    """ngrok.forward in a plain thread: in a notebook an event loop already runs, and forward then returns an
    un-awaited task with the domain offline (v2, measured live)."""
    done = {}

    def go():
        try:
            import ngrok
            done["listener"] = ngrok.forward(f"127.0.0.1:{PORT}", authtoken=token, domain=domain)
        except BaseException as e:  # noqa: BLE001 - raised again in the caller
            done["error"] = e
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(120)
    if "error" in done:
        raise done["error"]
    if "listener" not in done:
        raise RuntimeError("ngrok did not open the tunnel within 120 s")
    return done["listener"]


def main() -> str:
    found = glob.glob("/kaggle/input/**/secrets.json", recursive=True)
    if len(found) != 1:
        raise RuntimeError(f"expected one secrets.json in the attached dataset, found {len(found)}")
    secrets = json.load(open(found[0], encoding="utf-8"))
    conf = json.load(open(os.path.join(os.path.dirname(found[0]), "config.json"), encoding="utf-8"))
    hidden = [secrets["endpoint_key"], secrets["ngrok_authtoken"]]

    def say(line):
        print(redact(str(line), hidden), flush=True)

    dog = Watchdog(time.monotonic)
    wheel = fetch(conf["ngrok"]["url"], conf["ngrok"]["sha256"], f"{TMP}/{conf['ngrok']['url'].rsplit('/', 1)[1]}")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps", wheel], check=True)
    binary, libs = engine(conf, say)
    paths = [fetch(f["url"], f["sha256"], f"{TMP}/model/{f['path']}") for f in conf["files"]]
    say(f"downloaded {len(paths)} model files for {conf['alias']}")
    key_file = f"{TMP}/key"
    with open(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(secrets["endpoint_key"])
    env = {**os.environ, "LD_LIBRARY_PATH": ":".join([*libs, os.environ.get("LD_LIBRARY_PATH", "")])}
    proc = subprocess.Popen(server_argv(conf, binary, paths[0], key_file), env=env)
    dog.launched()
    auth = {"Authorization": f"Bearer {secrets['endpoint_key']}"}

    def get(path):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers=auth), timeout=5) as r:
                return r.read().decode(errors="replace")
        except OSError:
            return None
    while get("/health") is None:
        if proc.poll() is not None or dog.verdict():
            proc.kill()
            return "load"
        time.sleep(POLL_S)
    dog.ready()
    try:
        open_tunnel(secrets["ngrok_authtoken"], secrets["domain"])
    except BaseException as e:  # noqa: BLE001
        proc.kill()
        if BOUND.search(str(e)):
            say("the domain is already online in another session: leaving at once")
            return "bound"
        say(f"ngrok refused the tunnel: {e}")
        return "error"
    say(f"serving {conf['alias']} on https://{secrets['domain']}")
    why = watch(dog, lambda: parse_activity(get("/metrics") or ""), time.sleep, alive=lambda: proc.poll() is None)
    proc.kill()
    say(f"leaving: {why}")
    return why


if __name__ == "__main__":
    print("exit:", main())
