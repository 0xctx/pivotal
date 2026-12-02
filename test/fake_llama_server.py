"""A fake llama-server for test_kaggle_probe: the argv the probe passes, a key file, and answers in the OpenAI chat shape.

It is run as a real subprocess through an executable wrapper (test/probe_fixture.py), so the probe's Popen, polling and
kill paths are the ones the probe uses on Kaggle. Nothing here calls a provider, reads a credential or reaches the network.
Its behaviour is scripted through environment variables:

  FAKE_LLAMA_VERSION  the line --version prints (default: the pinned build, version: 11960 (8642541b))
  FAKE_MAX_SLOT_CTX   a per-slot context above this does not start: the process exits 1, as a KV allocation failure does
  FAKE_TOOL           "bad" makes the read_file call's arguments wrong
  FAKE_EDIT           "bad" makes the edit call keep the typo
  FAKE_VERDICT        "bad" makes the reviewer answer without a verdict line; "surrogate" makes it answer with a lone
                      UTF-16 surrogate, which json.dumps writes as an escape that no UTF-8 encoder accepts
  FAKE_START_LOG      a file that gets one JSON line at start: the argv and CUDA_VISIBLE_DEVICES the server was given
  FAKE_KEY_LOG        a file that gets the key the server read (a test can then check that no output carries it)

The name the server answers to is its --alias when one is given, else its -m file. /v1/models lists it, and every chat
reply carries it in the ``model`` field, as llama-server does with --alias.
"""

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_VERSION = "version: 11960 (8642541b)"


def option(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def completion(body, slot, model):
    messages = body.get("messages") or []
    text = " ".join(str(m.get("content") or "") for m in messages if isinstance(m, dict))
    prompt_tokens = len(text.split())
    max_tokens = int(body.get("max_tokens") or 16)
    if prompt_tokens + max_tokens > slot:
        return 400, {"error": {"code": 400, "type": "exceed_context_size_error",
                               "message": "request exceeds the available context size"}}
    names = set()
    for tool in body.get("tools") or []:
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict):
            names.add(tool["function"].get("name"))
    message = {"role": "assistant", "content": None}
    if "read_file" in names:
        args = {"path": 7} if os.environ.get("FAKE_TOOL") == "bad" else {"path": "README.md"}
        message["tool_calls"] = [{"id": "c1", "type": "function",
                                  "function": {"name": "read_file", "arguments": json.dumps(args)}}]
        tokens = 1
    elif "edit" in names:
        new_text = "Recieve" if os.environ.get("FAKE_EDIT") == "bad" else "Receive"
        args = {"path": "README.md", "old_text": "Recieve", "new_text": new_text}
        message["tool_calls"] = [{"id": "c2", "type": "function",
                                  "function": {"name": "edit", "arguments": json.dumps(args)}}]
        tokens = 1
    elif "VERDICT-REQUEST" in text:
        found = re.search(r"patch_sha256: ([0-9a-f]{64})", text)
        sha = found.group(1) if found else "0" * 64
        if os.environ.get("FAKE_VERDICT") == "bad":
            message["content"] = "Looks fine to me."
        elif os.environ.get("FAKE_VERDICT") == "surrogate":
            message["content"] = "Reviewed: \ud800 (a lone surrogate, sent as \\ud800 in the JSON)"
        else:
            message["content"] = f"Reviewed: {sha}\nCovered: README.md\nVerdict: READY"
        tokens = len(message["content"].split())
    else:
        message["content"] = " ".join(["word"] * min(max_tokens, 16))
        tokens = len(message["content"].split())
    time.sleep(0.001 * tokens)  # a real, small delay, so every tok/s is finite and positive
    return 200, {"model": model, "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": tokens,
                           "total_tokens": prompt_tokens + tokens}}


def make_handler(slot, key, model):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self):
            return self.headers.get("Authorization") == f"Bearer {key}"

        def do_GET(self):
            if self.path == "/health":  # llama-server answers /health without a key
                return self._send(200, {"status": "ok"})
            if not self._authorised():
                return self._send(401, {"error": {"message": "invalid api key"}})
            if self.path == "/v1/models":
                return self._send(200, {"object": "list", "data": [{"id": model, "object": "model"}]})
            self._send(404, {})

        def do_POST(self):
            if not self._authorised():
                return self._send(401, {"error": {"message": "invalid api key"}})
            length = int(self.headers.get("Content-Length", 0))
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"error": {"message": "bad json"}})
            if self.path != "/v1/chat/completions":
                return self._send(404, {})
            status, payload = completion(body, slot, model)
            self._send(status, payload)

    return Handler


def main(argv):
    if "--version" in argv:
        print(os.environ.get("FAKE_LLAMA_VERSION", DEFAULT_VERSION))
        print("built with a fake for the tests")
        return 0
    start_log = os.environ.get("FAKE_START_LOG")
    if start_log:
        with open(start_log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"argv": argv, "cuda": os.environ.get("CUDA_VISIBLE_DEVICES")}) + "\n")
    parallel = int(option(argv, "--parallel", "1"))
    slot = int(option(argv, "-c", "4096")) // parallel
    cap = os.environ.get("FAKE_MAX_SLOT_CTX")
    if cap and slot > int(cap):
        sys.stderr.write("failed to allocate the KV cache for this context\n")
        return 1
    with open(option(argv, "--api-key-file"), encoding="utf-8") as fh:
        key = fh.read().strip()
    key_log = os.environ.get("FAKE_KEY_LOG")
    if key_log:
        with open(key_log, "a", encoding="utf-8") as fh:
            fh.write(key + "\n")
    name = option(argv, "--alias", option(argv, "-m", "model"))
    server = ThreadingHTTPServer(("127.0.0.1", int(option(argv, "--port"))), make_handler(slot, key, name))
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
