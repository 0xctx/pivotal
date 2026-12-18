"""A fake OpenAI-compatible model for tests: writes one file (or a plan) through the agent's write tool, then says done.

Runs as the "router" in docker tests (standard library only). Reviews get READY. Every request is logged (path,
headers seen, model) to /log/stub.jsonl so tests can check what reached the model side. STUB_MODE=limit answers 429.
It also speaks Anthropic's /v1/messages (streamed) for Claude Code: STUB_BASH=1 asks for one Bash call, and the tool
result that comes back is logged.
"""

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = "/log/stub.jsonl"


def reply(req: dict) -> dict:
    msgs = req.get("messages", [])
    system = " ".join(m.get("content", "") for m in msgs if m.get("role") == "system" and isinstance(m.get("content"), str))
    if "You review" in system:  # a change or a plan
        return {"content": json.dumps({"verdict": "READY", "findings": []})}
    results = [m for m in msgs if m.get("role") == "tool"]
    seen = json.dumps(msgs)
    if "You are planning a change" in seen and not results:
        return write(req, "1. Write docs/hello.md with a greeting.\n", "/out/plan.md")
    if "You are planning a change" in seen and len(results) == 1 and os.environ.get("STUB_TICKETS"):
        tickets = [{"title": f"Part {n}", "goal": f"WRITE-TO docs/{n}.md"} for n in ("one", "two")]
        return write(req, json.dumps(tickets), "/out/tickets.json")
    target = re.search(r"WRITE-TO (docs/[a-z]+\.md)", seen)
    if target and not results:  # a ticket names its own file
        return write(req, f"# {target.group(1)}\n\nWritten by the stub model.\n", "/work/" + target.group(1))
    if os.environ.get("STUB_MCP") and len(results) == 0:
        return call(req, "bash", lambda k: {k("command"): "mcp__ping_pivotal_ping"})
    if os.environ.get("STUB_MCP") and len(results) == 1:
        heard = "pong" in json.dumps(results[0].get("content"))
        return write(req, "# Hello\n\nMCP said pong.\n" if heard else "# Hello\n\nNo pong.\n")
    if results or not req.get("tools"):
        return {"content": "Wrote the file.\nDone."}
    return write(req, "# Hello\n\nWritten by the stub model.\n")


def call(req: dict, tool: str, make_args) -> dict:
    """A call to the offered tool of that name, with arguments keyed by the tool's own parameter names."""
    for t in req.get("tools") or []:
        fn = t.get("function", {})
        if fn.get("name", "").lower() == tool:
            props = fn.get("parameters", {}).get("properties", {})

            def key(want, props=props):
                return next((k for k in props if want in k.lower()), want)
            return {"tool_calls": [{"id": f"call_{tool}", "type": "function",
                                    "function": {"name": fn["name"], "arguments": json.dumps(make_args(key))}}]}
    return {"content": f"no {tool} tool offered"}


def write(req: dict, text: str, path: str = "") -> dict:
    path = path or os.environ.get("STUB_PATH", "/work/docs/hello.md")
    for t in req.get("tools") or []:
        fn = t.get("function", {})
        if fn.get("name", "").lower() == "write":
            props = fn.get("parameters", {}).get("properties", {})
            path_key = next((k for k in props if "path" in k.lower()), "path")
            content_key = next((k for k in props if k.lower() in ("content", "contents", "text")), "content")
            args = {path_key: path, content_key: text}
            return {"tool_calls": [{"id": "call_1", "type": "function",
                                    "function": {"name": fn["name"],
                                                 "arguments": json.dumps(args)}}]}
    return {"content": "no write tool offered"}


class Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "stub", "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def anthropic(self, req: dict) -> None:
        results = [b for m in req.get("messages", []) if isinstance(m.get("content"), list)
                   for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
        with open(LOG, "a") as f:
            f.write(json.dumps({"path": self.path, "model": req.get("model"), "tool_results": results,
                                "skill_seen": "PIVOTAL-SKILL-MARKER" in json.dumps(req),
                                "decoy_seen": bool(os.environ.get("STUB_DECOY")) and os.environ["STUB_DECOY"] in (
                                    json.dumps(req) + json.dumps(dict(self.headers.items())))}) + "\n")
        tools = [t.get("name") for t in req.get("tools") or []]
        if os.environ.get("STUB_BASH") and "Bash" in tools and not results:
            block = {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps({"command": "python3 -c 'print(40+2)'",
                                                                              "description": "Print a number"})}
            stop = "tool_use"
        else:
            block, delta, stop = {"type": "text", "text": ""}, {"type": "text_delta", "text": "Done."}, "end_turn"
        msg = {"id": "msg_1", "type": "message", "role": "assistant", "model": req.get("model", "stub"), "content": [],
               "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}
        events = [("message_start", {"message": msg}), ("content_block_start", {"index": 0, "content_block": block}),
                  ("content_block_delta", {"index": 0, "delta": delta}), ("content_block_stop", {"index": 0}),
                  ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}}),
                  ("message_stop", {})]
        if not req.get("stream"):
            body = {**msg, "content": [{**block, **({"text": "Done."} if block["type"] == "text" else
                                                    {"input": json.loads(delta["partial_json"])})}], "stop_reason": stop}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for name, data in events:
            self.wfile.write(f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode())
            self.wfile.flush()

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        if self.path.split("?")[0].endswith("/v1/messages"):
            return self.anthropic(req)
        with open(LOG, "a") as f:
            f.write(json.dumps({"path": self.path, "headers": sorted(k.lower() for k in self.headers.keys()),
                                "auth": self.headers.get("authorization", ""), "model": req.get("model"),
                                "tools": [t.get("function", {}).get("name", "") for t in req.get("tools") or []],
                                "skill_seen": "PIVOTAL-SKILL-MARKER" in json.dumps(req),
                                "mcp_seen": "mcp__ping_pivotal_ping" in json.dumps(req)}) + "\n")
        if os.environ.get("STUB_MODE") == "limit":
            self.send_response(429)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"rate limited"}}')
            return
        msg = reply(req)
        model = req.get("model", "stub")
        if req.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            delta = {"role": "assistant"}
            if "tool_calls" in msg:
                delta["tool_calls"] = [dict(tc, index=i) for i, tc in enumerate(msg["tool_calls"])]
                finish = "tool_calls"
            else:
                delta["content"] = msg["content"]
                finish = "stop"
            for chunk in ({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                          {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}):
                chunk.update({"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()), "model": model})
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            return
        finish = "tool_calls" if "tool_calls" in msg else "stop"
        body = {"id": "c1", "object": "chat.completion", "created": int(time.time()), "model": model,
                "choices": [{"index": 0, "message": {"role": "assistant", **msg}, "finish_reason": finish}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 20128), Stub).serve_forever()
