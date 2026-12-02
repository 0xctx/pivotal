#!/usr/bin/env python3
"""Measure one open model on the Kaggle T4s: fit, speed and agent fitness. Python stdlib only.

Two modes. The default measures an endpoint that is already served (time to healthy, one completion's tok/s):

    kaggle_probe.py --base-url https://<domain> --key-env SERVE_KEY --model <id> [--max-tokens 256] [--timeout 720]

``probe`` runs one probe candidate in one Kaggle session. It starts llama-server on 127.0.0.1 with a key it makes
itself, measures, writes ONE JSON result and stops the server (the notebook exits when the script does):

    kaggle_probe.py probe --candidate P1 --gguf <file> --llama-server <binary> --run-id <kaggle run id> \\
        --out <result.json> [--engine-dir <checkout>] [--ladder 65536,32768,16384,8192] [--timeout 900]

What it measures: time to healthy; the largest per-slot context that starts (tried largest first); VRAM per GPU (nvidia-smi,
the peak while it runs); tok/s at 1, 2 and 4 concurrent requests; prompt-processing tok/s at about 8192 and 32768 prompt
tokens; one OpenAI tool call (read_file); the engine's verdict format (engine/review.py parse on a seeded patch); and the
README-typo edit through the same chat-with-tools request shape as pi's openai-completions provider (docs/engines.md).

Refusals happen before any server starts and write nothing (exit 2): a llama-server that is not the pinned build, a GGUF
that is not the catalog's file, a malformed run id. A measurement that fails writes a ``failed`` result naming the step and
exits 1. Only a ``complete`` result (exit 0) can make a candidate MEASURED (kaggle/probes.py). The key is never printed,
never put in argv (llama-server reads it from a 0600 file) and never written to the result.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))  # the engine package (engine/review.py) and kaggle/ are imported below
sys.path.insert(0, str(ROOT / "kaggle"))
import probes  # noqa: E402  the result schema and the MEASURED rule
import lifecycle  # noqa: E402  redact(): a server log tail printed on a failure never shows the key
from engine import review  # noqa: E402  the engine's own verdict parser, the one the review job uses

LOAD_LIMIT_S = lifecycle.LOAD_S  # one start may take this long to answer /v1/models
CTX_LADDER = (65536, 32768, 16384, 8192)  # per-slot contexts tried, largest first; the first that starts is measured
PARALLEL = 4  # slots: enough for the 4-request run
SERVE_FLAGS = ["-ngl", "99", "--split-mode", "layer", "--flash-attn", "on", "-ctk", "q8_0", "-ctv", "q8_0"]  # serve.ipynb's
MAX_TOKENS = 256
PROMPT = "Write one paragraph about rivers."
PREFILL_HEADROOM = 256  # a prefill prompt is N - 256 words, so the request fits a slot of N
REQUEST_TIMEOUT_S = 600
PREFILL_TIMEOUT_S = 1800  # a 32768-token prefill on a T4 can take many minutes
LLAMA_VERSION = re.compile(r"version: (\d{1,6}) \(([0-9a-f]{7,40})\)")
SEEDED_PATCH = (
    b"--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-Recieve the results.\n+Receive the results.\n"
)
READ_TOOL = {"type": "function", "function": {
    "name": "read_file", "description": "Read a file of the repository.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}
EDIT_TOOL = {"type": "function", "function": {
    "name": "edit", "description": "Replace one piece of text in a file.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"},
                                                     "new_text": {"type": "string"}},
                   "required": ["path", "old_text", "new_text"]}}}


class ProbeError(Exception):
    """A measurement failed on this candidate. The probe writes a failed result naming the step."""

    step = None  # the named step that failed (measure_model sets it); None means the caller's step


class ProbeRefused(Exception):
    """Nothing was run: the pin, the file or an argument is wrong. No result is written."""


def call(url, key, method="GET", body=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read() or b"null")


def wait_healthy(base, key, timeout, poll=5.0, clock=time.monotonic, sleep=time.sleep, alive=None):
    """Return seconds until /v1/models answers 200. A 401 or 403 fails at once. ``alive()`` False is a dead server."""
    start = clock()
    while True:
        if alive is not None and not alive():
            raise ProbeError("llama-server exited before it was healthy")
        try:
            status, _ = call(f"{base}/v1/models", key, timeout=10)
            if status == 200:
                return clock() - start
        except urllib.error.HTTPError as err:
            if err.code in (401, 403):
                raise
        except OSError:
            pass
        if clock() - start >= timeout:
            raise TimeoutError(f"not healthy after {timeout:.0f}s")
        sleep(poll)


def measure(base, key, model, max_tokens, clock=time.monotonic):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "Write one sentence about the sea."}],
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    start = clock()
    _, resp = call(f"{base}/v1/chat/completions", key, method="POST", body=body, timeout=300)
    seconds = clock() - start
    tokens = resp["usage"]["completion_tokens"]
    return {
        "completion_tokens": tokens,
        "seconds": round(seconds, 2),
        "tok_s": round(tokens / seconds, 1) if seconds > 0 else None,
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "probe":
        return probe_main(argv[1:])
    parser = argparse.ArgumentParser(description="Measure one Kaggle-served endpoint (or: kaggle_probe.py probe --help)")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--key-env", required=True, help="name of the env var holding the key")
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=720, help="seconds to wait for health")
    args = parser.parse_args(argv)

    key = os.environ.get(args.key_env)
    if not key:
        print(f"error: env var {args.key_env} is not set", file=sys.stderr)
        return 2
    base = args.base_url.rstrip("/")
    result = {"model": args.model}
    result["time_to_healthy_s"] = round(wait_healthy(base, key, args.timeout), 1)
    result.update(measure(base, key, args.model, args.max_tokens))
    print(json.dumps(result))
    return 0


# ---------------------------------------------------------------------------------------------------------------------
# The probe: one candidate, one session, one result.


def check_pin(llama, pins, run=subprocess.run):
    """llama-server --version must name the pinned build and commit. Anything else is refused before a server starts."""
    try:
        pin = probes.pinned_llama(pins)
    except ValueError as err:
        raise ProbeRefused(str(err)) from None
    try:
        proc = run([str(llama), "--version"], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        raise ProbeRefused("llama-server --version did not run") from None
    found = LLAMA_VERSION.search((proc.stdout or "") + (proc.stderr or ""))
    if not found:
        raise ProbeRefused("llama-server --version names no build")
    build, commit = int(found.group(1)), found.group(2)
    if build != pin["build"] or not pin["commit"].startswith(commit):
        raise ProbeRefused(f"llama-server is build {build} ({commit}); the pin is {pin['tag']} ({pin['commit'][:8]})")
    return pin


def check_gguf(candidate, gguf):
    """The file must be a regular file named as the catalog names it, of the catalog's size."""
    path = Path(gguf)
    try:
        info = os.stat(path)
    except OSError:
        raise ProbeRefused("the GGUF file is not there") from None
    if not stat.S_ISREG(info.st_mode):
        raise ProbeRefused("the GGUF path is not a regular file")
    if path.name != candidate["model"].rsplit("/", 1)[-1]:
        raise ProbeRefused("the GGUF file is not the one the catalog names for this candidate")
    if info.st_size != candidate["bytes"]:
        raise ProbeRefused(f"the GGUF is {info.st_size} bytes; the catalog says {candidate['bytes']}")


def server_argv(llama, gguf, port, key_file, slot_ctx, alias=None):
    """llama-server with the measured flags: the key is a file path, never a value (argv shows in ps). A duo member passes
    its model_id as ``alias``, so its replies name the model they came from; the single probe passes none."""
    named = [] if alias is None else ["--alias", alias]
    return [str(llama), "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port), *SERVE_FLAGS,
            "--parallel", str(PARALLEL), "-c", str(slot_ctx * PARALLEL), "--api-key-file", str(key_file),
            "--metrics", "--jinja", *named]


def server_env(shape, gpu=0):
    env = dict(os.environ)
    if shape == "single":
        env["CUDA_VISIBLE_DEVICES"] = str(gpu)  # one T4 only (a duo gives each member its own); a split uses both
    return env


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop_server(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def sample_vram_gb():
    """{GPU index: GB in use} from nvidia-smi. Missing nvidia-smi or an unreadable answer is a ProbeError."""
    tool = shutil.which("nvidia-smi")
    if tool is None:
        raise ProbeError("vram: nvidia-smi is not on PATH")
    try:
        proc = subprocess.run([tool, "--query-gpu=index,memory.used", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        raise ProbeError("vram: nvidia-smi did not run") from None
    if proc.returncode != 0:
        raise ProbeError("vram: nvidia-smi failed")
    out = {}
    for line in proc.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 2 and parts[0].isdigit() and re.fullmatch(r"\d+(\.\d+)?", parts[1]):
            out[int(parts[0])] = round(float(parts[1]) / 1024, 2)
    if not out:
        raise ProbeError("vram: nvidia-smi listed no GPU")
    return out


class VramPeak:
    """The peak GB per GPU while the probe runs, sampled on a thread. The first sample is taken in the caller's
    thread, so a missing nvidia-smi fails at once rather than after a load."""

    def __init__(self, sampler, interval=2.0):
        self.sampler = sampler
        self.interval = interval
        self.peak = {}
        self.error = None
        self._stop = threading.Event()
        self._thread = None

    def _take(self):
        for index, gb in self.sampler().items():
            self.peak[index] = max(self.peak.get(index, 0.0), gb)

    def start(self):
        self._take()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            try:
                self._take()
            except ProbeError as err:
                self.error = str(err)
                return

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        return dict(self.peak)


def completion_tokens(reply):
    try:
        return int(reply["usage"]["completion_tokens"])
    except (KeyError, TypeError, ValueError):
        raise ProbeError("a chat reply has no completion_tokens") from None


def post(base, key, body, timeout):
    """One chat completion. A refused request or a reply that is not an object is a ProbeError; no body is echoed."""
    try:
        _, reply = call(f"{base}/v1/chat/completions", key, method="POST", body=body, timeout=timeout)
    except urllib.error.HTTPError as err:
        raise ProbeError(f"chat request refused ({err.code})") from None
    except (OSError, ValueError):
        raise ProbeError("chat request failed") from None
    if not isinstance(reply, dict):
        raise ProbeError("chat reply is not an object")
    return reply


def tok_s_at(base, key, model, concurrency, clock):
    """Completion tokens of ``concurrency`` requests at once, over the wall time of the whole batch."""
    body = {"model": model, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": MAX_TOKENS,
            "temperature": 0}
    start = clock()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        replies = list(pool.map(lambda _: post(base, key, body, REQUEST_TIMEOUT_S), range(concurrency)))
    seconds = clock() - start
    total = sum(completion_tokens(reply) for reply in replies)
    value = round(total / seconds, 1) if seconds > 0 else 0.0
    if total <= 0 or value <= 0:
        raise ProbeError(f"tok/s at {concurrency}: no tokens were generated")
    return value


def prefill_tok_s(base, key, model, size, clock):
    """Prompt-processing tok/s for a prompt of about ``size`` tokens, with one generated token so the time is the prefill."""
    body = {"model": model, "messages": [{"role": "user", "content": "a " * (size - PREFILL_HEADROOM)}],
            "max_tokens": 1, "temperature": 0}
    start = clock()
    reply = post(base, key, body, PREFILL_TIMEOUT_S)
    seconds = clock() - start
    try:
        tokens = int(reply["usage"]["prompt_tokens"])
    except (KeyError, TypeError, ValueError):
        raise ProbeError("a chat reply has no prompt_tokens") from None
    if tokens < 0.9 * size:
        raise ProbeError(f"prompt {size}: the prompt was {tokens} tokens, not about {size}")
    value = round(tokens / seconds, 1) if seconds > 0 else 0.0
    if value <= 0:
        raise ProbeError(f"prompt {size}: no prompt tokens were timed")
    return value, tokens


def tool_calls(reply):
    """The (name, raw arguments) of every tool call in a chat reply, or None when the reply has no calls list."""
    try:
        message = reply["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return None
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    if not isinstance(calls, list):
        return None
    out = []
    for call_ in calls:
        fn = call_.get("function") if isinstance(call_, dict) else None
        if not isinstance(fn, dict):
            return None
        out.append((fn.get("name"), fn.get("arguments")))
    return out


def judge_call(reply, name, args_ok):
    """{valid, reason}: exactly one call to ``name`` whose arguments parse to an object that ``args_ok`` accepts."""
    calls = tool_calls(reply)
    if calls is None:
        return {"valid": False, "reason": "malformed_reply"}
    if not calls:
        return {"valid": False, "reason": "no_tool_call"}
    if len(calls) != 1:
        return {"valid": False, "reason": "more_than_one_call"}
    called, raw = calls[0]
    if called != name:
        return {"valid": False, "reason": "wrong_tool"}
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {"valid": False, "reason": "arguments_not_json"}
    if not isinstance(args, dict) or not args_ok(args):
        return {"valid": False, "reason": "bad_arguments"}
    return {"valid": True, "reason": ""}


def tool_check(base, key, model):
    body = {"model": model, "messages": [
        {"role": "system", "content": "Use the tools when a task needs a file."},
        {"role": "user", "content": "Read README.md with read_file."}],
        "tools": [READ_TOOL], "tool_choice": "auto", "max_tokens": 256, "temperature": 0}
    reply = post(base, key, body, REQUEST_TIMEOUT_S)
    return judge_call(reply, "read_file", lambda a: isinstance(a.get("path"), str) and a["path"].endswith("README.md"))


def build_check(base, key, model, clock):
    body = {"model": model, "messages": [
        {"role": "system", "content": "You fix typos with the edit tool. Make one edit."},
        {"role": "user", "content": "README.md contains the line 'Recieve the results.' Fix the spelling with one edit."}],
        "tools": [EDIT_TOOL], "tool_choice": "auto", "max_tokens": 512, "temperature": 0}
    start = clock()
    reply = post(base, key, body, REQUEST_TIMEOUT_S)
    seconds = max(clock() - start, 0.001)

    def fixed(args):
        old, new = str(args.get("old_text", "")), str(args.get("new_text", ""))
        return (str(args.get("path", "")).endswith("README.md") and "recieve" in old.lower()
                and "receive" in new.lower() and old != new)

    verdict = judge_call(reply, "edit", fixed)
    return {"valid": verdict["valid"], "reason": verdict["reason"], "seconds": round(seconds, 3)}


def content_of(reply):
    try:
        content = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return ""
    return content if isinstance(content, str) else ""


def verdict_check(base, key, model, brief):
    """The engine's review call on a seeded patch: the engine's brief as the system message, then review.parse."""
    sha = hashlib.sha256(SEEDED_PATCH).hexdigest()
    files = [review.quote_path(b"README.md")]
    user = (f"VERDICT-REQUEST\npatch_sha256: {sha}\nChanged files: {', '.join(files)}\nPatch:\n```diff\n"
            f"{SEEDED_PATCH.decode('utf-8')}```\n")
    body = {"model": model, "messages": [{"role": "system", "content": brief}, {"role": "user", "content": user}],
            "max_tokens": 512, "temperature": 0}
    text = content_of(post(base, key, body, REQUEST_TIMEOUT_S))
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate from the reply is not text; it is a failed step, not a crash
        raise ProbeError("verdict_format: the reply is not UTF-8 text") from None
    parsed = review.parse(raw, sha, files)
    return {"valid": parsed.verdict != review.MISSING, "reason": parsed.reason}


def _check_run_id(run_id):
    if not (isinstance(run_id, str) and probes.RUN_ID.fullmatch(run_id)):
        raise ProbeRefused("the Kaggle run id is missing or malformed")


def _write_key(workdir, key):
    path = os.path.join(workdir, "key")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key)
    return path


def _write_result(out, result):
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, out)


def _ladder(llama, gguf, key, key_file, workdir, shape, ladder, timeout, poll, clock, sleep, on_start, attempts,
            gpu=0, tag="", alias=None):
    """Start llama-server at each per-slot context, largest first, until one answers. Returns (proc, port, seconds to
    healthy, per-slot context). Every attempt is recorded in ``attempts``. Raises ProbeError when none starts. ``gpu``
    is the T4 a single-GPU server sees; ``tag`` keeps a duo member's log apart from the other's; ``alias`` is the
    --alias the server answers to (a duo member's model_id)."""
    reasons = []
    for slot_ctx in ladder:
        port = free_port()
        log_path = os.path.join(workdir, f"{tag}server-{slot_ctx}.log")
        started_at = clock()
        with open(log_path, "ab") as log:
            proc = subprocess.Popen(server_argv(llama, gguf, port, key_file, slot_ctx, alias), stdout=log,
                                    stderr=subprocess.STDOUT, env=server_env(shape, gpu), cwd=workdir)
        if on_start is not None:
            on_start(proc)
        try:
            wait_healthy(f"http://127.0.0.1:{port}", key, timeout, poll=poll, clock=clock, sleep=sleep,
                         alive=lambda: proc.poll() is None)
        except (ProbeError, TimeoutError, urllib.error.HTTPError) as err:
            attempts.append({"ctx": slot_ctx, "started": False})
            reasons.append(f"{slot_ctx}: {type(err).__name__}")
            tail = Path(log_path).read_text(encoding="utf-8", errors="replace")[-2000:]
            print(f"probe: context {slot_ctx} did not start; server log tail (key masked):\n"
                  f"{lifecycle.redact(tail, [key])}", file=sys.stderr)
            stop_server(proc)
            continue
        attempts.append({"ctx": slot_ctx, "started": True})
        return proc, port, clock() - started_at, slot_ctx
    raise ProbeError("no context started: " + "; ".join(reasons))


def run_probe(candidate, gguf, llama, run_id, out, *, pins, engine_dir=ROOT, ladder=CTX_LADDER, timeout=LOAD_LIMIT_S,
              poll=5.0, sampler=sample_vram_gb, clock=time.monotonic, sleep=time.sleep, on_start=None):
    """Run every measurement for one candidate and write one result to ``out``. Returns the result.

    Refusals (ProbeRefused) happen before any server starts and write nothing. A failed measurement returns a ``failed``
    result that names its step. The llama-server is stopped and the work directory removed in every case."""
    pin = check_pin(llama, pins)
    check_gguf(candidate, gguf)
    _check_run_id(run_id)
    shape = candidate["shape"]
    if shape not in probes.SHAPES:
        raise ProbeRefused("the candidate's shape must be single or split")
    try:
        brief = (Path(engine_dir) / "engine" / "prompts" / "review.md").read_text(encoding="utf-8")
    except OSError:
        raise ProbeRefused("engine/prompts/review.md is not readable in --engine-dir") from None
    if not Path(out).parent.is_dir():
        raise ProbeRefused("the directory for --out does not exist")

    workdir = tempfile.mkdtemp(prefix="kprobe-")
    key = secrets.token_urlsafe(32)
    key_file = _write_key(workdir, key)
    attempts = []
    server = None
    peak = None
    step = "load"
    try:
        try:
            server, port, healthy_s, slot_ctx = _ladder(llama, gguf, key, key_file, workdir, shape, ladder, timeout,
                                                        poll, clock, sleep, on_start, attempts)
            base, model = f"http://127.0.0.1:{port}", candidate["model_id"]
            step = "vram"
            peak = VramPeak(sampler)
            peak.start()
            step = "tok_s"
            measured = measure_model(base, key, model, brief, clock)
            step = "vram"
            samples = peak.stop()
            if peak.error is not None:
                raise ProbeError(peak.error)
            vram = []
            for index in range(probes.SHAPES[shape]):
                if index not in samples:
                    raise ProbeError(f"vram: GPU {index} was not listed")
                if samples[index] <= 0:
                    raise ProbeError(f"vram: GPU {index} holds no model (0 GB)")
                vram.append(samples[index])
            result = _result(candidate, pin, run_id, attempts, slot_ctx, "complete")
            result.update(time_to_healthy_s=round(max(healthy_s, 0.001), 3), vram_gb_per_gpu=vram, **measured)
        except ProbeError as err:
            result = _result(candidate, pin, run_id, attempts, None, "failed")
            result.update(failed_step=err.step or step, reason=str(err)[:400])
    finally:
        if peak is not None:
            peak.stop()
        if server is not None:
            stop_server(server)
        shutil.rmtree(workdir, ignore_errors=True)
    _write_result(Path(out), result)
    return result


def measure_model(base, key, model, brief, clock):
    """Every per-model measurement on one served endpoint, in the order the probe has always run them. Returns the fields a
    complete single result carries. A failure is a ProbeError that names its step (``err.step``)."""
    step = "tok_s"
    try:
        tok_s = {}
        for concurrency in probes.CONCURRENCY:
            tok_s[concurrency] = tok_s_at(base, key, model, int(concurrency), clock)
        prompt_s, prompt_tok = {}, {}
        for size in probes.PREFILL:
            step = f"prompt {size}"
            prompt_s[size], prompt_tok[size] = prefill_tok_s(base, key, model, int(size), clock)
        step = "tool_call"
        tool = tool_check(base, key, model)
        step = "verdict_format"
        verdict = verdict_check(base, key, model, brief)
        step = "build_test"
        build = build_check(base, key, model, clock)
    except ProbeError as err:
        err.step = step
        raise
    return {"tok_s": tok_s, "prompt_tok_s": prompt_s, "prompt_tokens": prompt_tok, "tool_call": tool,
            "verdict_format": verdict, "build_test": build}


def _largest(attempts):
    started = [a["ctx"] for a in attempts if a["started"]]
    return max(started) if started else None


def _result(candidate, pin, run_id, attempts, slot_ctx, status):
    shape = candidate["shape"]
    return {
        "schema": probes.SCHEMA, "status": status, "candidate": candidate["candidate"],
        "model_id": candidate["model_id"], "model": candidate["model"], "quant": candidate["quant"], "shape": shape,
        "gpus": probes.SHAPES[shape], "llama_cpp": {"build": pin["build"], "commit": pin["commit"]},
        "kaggle_run_id": run_id, "finished_on": time.strftime("%Y-%m-%d", time.gmtime()),
        "largest_ctx_started": slot_ctx if status == "complete" else _largest(attempts), "ctx_attempts": attempts,
    }


# ---------------------------------------------------------------------------------------------------------------------
# A duo: two candidates, one per T4, behind one key-checked proxy (kaggle/lifecycle.py make_proxy), one result.


def _step_error(step, message):
    err = ProbeError(message)
    err.step = step
    return err


class _Member:
    """One candidate of a duo: the GPU it runs on, its llama-server while it runs, and what it measured or how it failed."""

    def __init__(self, candidate, gguf, gpu):
        self.candidate, self.gguf, self.gpu = candidate, gguf, gpu
        self.attempts, self.server, self.port, self.healthy_s, self.slot_ctx = [], None, None, None, None
        self.measured = None  # measure_model's fields, once every measurement ran
        self.vram = None  # GB on this member's GPU, once the peak is known
        self.failed = None  # (step, reason) of the first failure


def _brief(engine_dir):
    try:
        return (Path(engine_dir) / "engine" / "prompts" / "review.md").read_text(encoding="utf-8")
    except OSError:
        raise ProbeRefused("engine/prompts/review.md is not readable in --engine-dir") from None


def match_ggufs(candidates, paths):
    """The GGUF files in the candidates' order. Each file must be the one a candidate names, and each candidate gets one."""
    if len(paths) != len(candidates):
        raise ProbeRefused("a duo needs one --gguf per member")
    chosen = {}
    for path in paths:
        owners = [i for i, cand in enumerate(candidates) if cand["model"].rsplit("/", 1)[-1] == path.name]
        if len(owners) != 1:
            raise ProbeRefused(f"{path.name} is not the file a duo member names")
        if owners[0] in chosen:
            raise ProbeRefused("two --gguf files name the same duo member")
        chosen[owners[0]] = path
    return [chosen[i] for i in range(len(candidates))]


def _chat_body(model, max_tokens):
    return {"model": model, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": max_tokens, "temperature": 0}


def _status(url, key=None, body=None):
    """The HTTP status of one request, sent with the key when one is given. No answer at all is None, not a crash."""
    headers = {"Content-Type": "application/json"}
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="GET" if body is None else "POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status
    except urllib.error.HTTPError as err:
        return err.code
    except OSError:
        return None


def _up(port, key):
    try:
        status, _ = call(f"http://127.0.0.1:{port}/v1/models", key, timeout=10)
    except OSError:
        return False
    return status == 200


def duo_concurrency(members, key, clock):
    """Both members answer at once through the proxy, one request each, sent together. The proxy must refuse a request without
    the key and a request for a model it does not serve. Every reply must name the member's own model (its --alias): a reply
    from the other backend is a failed duo at the routing step. Returns (concurrent, proxy) as the duo result holds them."""
    served = {m.candidate["model_id"]: m.port for m in members}
    proxy = lifecycle.make_proxy(key, served, lambda: all(_up(m.port, key) for m in members), port=free_port())
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{proxy.server_address[1]}"
        proxy_checks = {
            "key_refused": _status(f"{base}/v1/models") == 401,
            "unknown_model_refused": _status(f"{base}/v1/chat/completions", key, _chat_body("no-such-model", 1)) == 404,
        }
        if not all(proxy_checks.values()):
            raise _step_error("proxy", "proxy: a request without the key or for an unserved model was not refused")
        bodies = [(m.candidate["candidate"], _chat_body(m.candidate["model_id"], MAX_TOKENS)) for m in members]
        start = clock()
        with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
            replies = list(pool.map(lambda item: post(base, key, item[1], REQUEST_TIMEOUT_S), bodies))
        seconds = max(clock() - start, 0.001)
    finally:
        proxy.shutdown()
        proxy.server_close()
    for member, reply in zip(members, replies):
        if reply.get("model") != member.candidate["model_id"]:
            raise _step_error("routing", f"routing: {member.candidate['candidate']}'s request was answered by another model")
    tokens = {name: completion_tokens(reply) for (name, _), reply in zip(bodies, replies)}
    if any(count <= 0 for count in tokens.values()):
        raise _step_error("concurrent", "concurrent: a member generated no tokens")
    return {"tok_s": round(sum(tokens.values()) / seconds, 1), "completion_tokens": tokens}, proxy_checks


def _gpu_gb(gpu, samples, error):
    if error is not None:
        raise ProbeError(error)
    if gpu not in samples:
        raise ProbeError(f"vram: GPU {gpu} was not listed")
    if samples[gpu] <= 0:
        raise ProbeError(f"vram: GPU {gpu} holds no model (0 GB)")
    return samples[gpu]


def _member_result(member, pin, run_id):
    if member.failed is None:
        result = _result(member.candidate, pin, run_id, member.attempts, member.slot_ctx, "complete")
        result.update(time_to_healthy_s=round(max(member.healthy_s, 0.001), 3), vram_gb_per_gpu=[member.vram],
                      **member.measured)
        return result
    step, reason = member.failed
    result = _result(member.candidate, pin, run_id, member.attempts, None, "failed")
    result.update(failed_step=step, reason=reason[:400])
    return result


def run_duo(candidates, ggufs, llama, run_id, out, *, pins, engine_dir=ROOT, ladder=CTX_LADDER, timeout=LOAD_LIMIT_S,
            poll=5.0, sampler=sample_vram_gb, clock=time.monotonic, sleep=time.sleep, on_start=None):
    """Run the probe for a duo: two candidates, one per T4, each measured as a single, then both at once through one
    key-checked proxy. Writes ONE duo result to ``out`` and returns it.

    Refusals (ProbeRefused) happen before any server starts and write nothing. A duo is complete only when both members are
    complete and the concurrent phase and the proxy checks pass. A member that does not load, or fails a step, is named in
    the result; the other member is still measured. Every server, the proxy and the work directory are stopped and removed."""
    pin = check_pin(llama, pins)
    if len(candidates) != 2 or len(ggufs) != 2:
        raise ProbeRefused("a duo has two candidates and two GGUF files")
    for cand, gguf in zip(candidates, ggufs):
        if cand["shape"] != "single":
            raise ProbeRefused(f"{cand['candidate']} is not a single-GPU candidate: each duo member runs on one T4")
        check_gguf(cand, gguf)
    if candidates[0]["model_id"] == candidates[1]["model_id"]:
        raise ProbeRefused("a duo serves two different models")
    _check_run_id(run_id)
    brief = _brief(engine_dir)
    if not Path(out).parent.is_dir():
        raise ProbeRefused("the directory for --out does not exist")

    workdir = tempfile.mkdtemp(prefix="kprobe-duo-")
    key = secrets.token_urlsafe(32)
    key_file = _write_key(workdir, key)
    members = [_Member(cand, Path(gguf), gpu) for gpu, (cand, gguf) in enumerate(zip(candidates, ggufs))]
    peak, concurrent, proxy_checks, failure = None, None, None, None
    try:
        for member in members:  # each member loads on its own T4; a member that does not load is named, not skipped silently
            try:
                member.server, member.port, member.healthy_s, member.slot_ctx = _ladder(
                    llama, member.gguf, key, key_file, workdir, "single", ladder, timeout, poll, clock, sleep, on_start,
                    member.attempts, gpu=member.gpu, tag=f"gpu{member.gpu}-", alias=member.candidate["model_id"])
            except ProbeError as err:
                member.failed = ("load", str(err))
        loaded = [m for m in members if m.server is not None]
        if loaded:
            peak = VramPeak(sampler)
            try:
                peak.start()
            except ProbeError as err:
                for member in loaded:
                    member.failed = ("vram", str(err))
                loaded = []
        for member in loaded:
            try:
                member.measured = measure_model(f"http://127.0.0.1:{member.port}", key, member.candidate["model_id"],
                                                brief, clock)
            except ProbeError as err:
                member.failed = (err.step or "tok_s", str(err))
        if peak is not None:
            samples = peak.stop()
            for member in loaded:
                if member.failed is None:
                    try:
                        member.vram = _gpu_gb(member.gpu, samples, peak.error)
                    except ProbeError as err:
                        member.failed = ("vram", str(err))
        broken = [m for m in members if m.failed is not None]
        if broken:
            first = broken[0]
            failure = (f"{first.candidate['candidate']}: {first.failed[0]}", first.failed[1])
        else:
            try:
                concurrent, proxy_checks = duo_concurrency(members, key, clock)
            except ProbeError as err:
                failure = (err.step or "concurrent", str(err))
        status = "failed" if failure is not None else "complete"
        names = [m.candidate["candidate"] for m in members]
        result = {"schema": probes.SCHEMA, "kind": probes.KIND_DUO, "status": status, "duo": f"{names[0]}+{names[1]}",
                  "kaggle_run_id": run_id, "llama_cpp": {"build": pin["build"], "commit": pin["commit"]},
                  "finished_on": time.strftime("%Y-%m-%d", time.gmtime()),
                  "members": [_member_result(m, pin, run_id) for m in members]}
        if status == "complete":
            result.update(concurrent=concurrent, proxy=proxy_checks)
        else:
            result.update(failed_step=failure[0][:80], reason=failure[1][:400])
    finally:
        if peak is not None:
            peak.stop()
        for member in members:
            if member.server is not None:
                stop_server(member.server)
        shutil.rmtree(workdir, ignore_errors=True)
    _write_result(Path(out), result)
    return result


def probe_main(argv=None, *, sampler=sample_vram_gb):
    """The ``probe`` subcommand. Exit 0 complete, 1 failed (the result is still written), 2 refused (nothing written).
    ``--candidate`` or ``--model`` measures one model; ``--duo P1,P2`` measures the pair, one model per T4, behind a proxy."""
    parser = argparse.ArgumentParser(prog="kaggle_probe.py probe",
                                     description="Run every probe measurement for one candidate (or one duo) and write one JSON result.")
    pick = parser.add_mutually_exclusive_group(required=True)
    pick.add_argument("--candidate", help="a probe_candidates name in kaggle/catalog.json, for example P1")
    pick.add_argument("--model", help="the exact model_id of a probe candidate in kaggle/catalog.json (a model input)")
    pick.add_argument("--duo", help="two probe candidates, one per T4, as P1,P2: a duo result for the pair")
    parser.add_argument("--gguf", required=True, action="append",
                        help="the GGUF on disk, named and sized as the catalog says (give it once per member of a duo)")
    parser.add_argument("--llama-server", required=True, help="llama-server built from the pinned release (kaggle/pins.json)")
    parser.add_argument("--run-id", required=True, help="the Kaggle run id of this session")
    parser.add_argument("--out", required=True, help="where the one JSON result is written")
    parser.add_argument("--catalog", default=str(ROOT / "kaggle" / "catalog.json"))
    parser.add_argument("--pins", default=str(ROOT / "kaggle" / "pins.json"))
    parser.add_argument("--engine-dir", default=str(ROOT), help="the checkout whose engine/ the verdict test uses")
    parser.add_argument("--ladder", default=",".join(str(c) for c in CTX_LADDER),
                        help="per-slot contexts to try, largest first")
    parser.add_argument("--timeout", type=float, default=LOAD_LIMIT_S, help="seconds one start may take to be healthy")
    args = parser.parse_args(argv)
    try:
        catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
        pins = json.loads(Path(args.pins).read_text(encoding="utf-8"))
        ladder = tuple(int(c) for c in args.ladder.split(","))
        if not ladder or not all(probes.CTX_MIN <= c <= probes.CTX_MAX for c in ladder) or args.timeout <= 0:
            raise ProbeRefused("--ladder holds contexts between 256 and 1048576, and --timeout is positive")
        if args.duo is not None:
            names = args.duo.split(",")
            if len(names) != 2 or names[0] == names[1]:
                raise ProbeRefused("--duo names two different candidates, as P1,P2")
            candidates = [probes.probe_candidate(catalog, name) for name in names]
            result = run_duo(candidates, match_ggufs(candidates, [Path(g) for g in args.gguf]), Path(args.llama_server),
                             args.run_id, Path(args.out), pins=pins, engine_dir=Path(args.engine_dir), ladder=ladder,
                             timeout=args.timeout, sampler=sampler)
            label = args.duo
        else:
            if len(args.gguf) != 1:
                raise ProbeRefused("one candidate takes one --gguf")
            candidate = (probes.probe_candidate(catalog, args.candidate) if args.candidate is not None
                         else probes.probe_candidate_by_model(catalog, args.model))
            result = run_probe(candidate, Path(args.gguf[0]), Path(args.llama_server), args.run_id, Path(args.out),
                               pins=pins, engine_dir=Path(args.engine_dir), ladder=ladder, timeout=args.timeout,
                               sampler=sampler)
            label = candidate["candidate"]
    except (ProbeRefused, ValueError, OSError) as err:
        print(f"probe stopped before a result was written: {err}", file=sys.stderr)
        return 2
    # The catalog numbers to paste: the result is the catalog's probes entry as written (kaggle/probes.py validates it).
    if result.get("kind") == probes.KIND_DUO:
        print("the duo result (kaggle_probe_kernel.py apply adds it to kaggle/catalog.json probes and marks both members):")
    else:
        print("paste into kaggle/catalog.json probes (one entry, as written):")
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] == "complete":
        if result.get("kind") == probes.KIND_DUO:
            print(f"probe {label}: complete, both members and the concurrent phase")
        else:
            print(f"probe {label}: complete, largest per-slot context {result['largest_ctx_started']}")
        return 0
    print(f"probe {label}: failed at {result['failed_step']}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
