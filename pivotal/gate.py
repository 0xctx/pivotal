"""The gate: the box's only way out. Forwards an allowlist of model and MCP calls and adds their credentials on the way.

Runs in its own container on two networks: the box's internal network and an outbound one. It reads routes from
/gate/routes.json and credential values from its own environment (never from the request), strips any credential the
caller sent, and logs one JSON line per request (method, path, status; never a body or header) to /log/gate.jsonl.
Standard library only: it is copied into a pinned python image.
"""

import http.client
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MAX_BODY = 20 * 1024 * 1024
STRIP = {"authorization", "x-api-key", "cookie", "proxy-authorization", "host", "content-length", "connection",
         "transfer-encoding", "x-goog-api-key", "accept-encoding", "keep-alive", "te", "upgrade"}
HOP = {"connection", "transfer-encoding", "keep-alive", "content-length", "set-cookie", "upgrade"}


def load_routes(path: str) -> list[dict]:
    """[{prefix, upstream, paths (exact suffixes or "*"), methods, headers: {name: "$ENV" or text}}], longest first."""
    with open(path, encoding="utf-8") as f:
        routes = json.load(f)["routes"]
    return sorted(routes, key=lambda r: len(r["prefix"]), reverse=True)


def pick(routes: list[dict], method: str, path: str):
    """The route and the upstream path for a request, or None. Paths are matched exactly, never by pattern."""
    if "?" in path:
        path, _, query = path.partition("?")
        query = "?" + query
    else:
        query = ""
    if ".." in path or "//" in path or "%" in path:
        return None
    for r in routes:
        if path.startswith(r["prefix"]):
            rest = path[len(r["prefix"]) - 1:]  # keeps the leading slash
            if method not in r["methods"]:
                return None
            if r["paths"] != "*" and rest not in r["paths"]:
                return None
            return r, rest + query
    return None


def model_refusal(route: dict, method: str, rest: str, body: bytes) -> str | None:
    """Why a call on a route with a "models" list is refused, or None. Listing models is free; every other call must
    name a declared model in its JSON: no keyless provider, router combo or model the repo did not choose."""
    if "models" not in route or (method == "GET" and rest.split("?")[0] in ("/models", "/v1/models")):
        return None
    try:
        model = json.loads(body).get("model")
    except (ValueError, AttributeError):
        model = None
    if not isinstance(model, str) or model not in route["models"]:
        return "the request names no model that pivotal.toml declares"
    return None


def headers_for(route: dict, environ) -> dict:
    out = {}
    for name, value in route.get("headers", {}).items():
        if value.startswith("$"):
            secret = environ.get(value[1:], "")
            if not secret:
                continue
            value = route.get("formats", {}).get(name, "{}").replace("{}", secret)
        out[name] = value
    return out


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    routes: list[dict] = []
    log_path = "/log/gate.jsonl"
    lock = threading.Lock()

    def log_message(self, *args):  # no access log on stderr: the JSON log is the record
        pass

    def _record(self, status: int, upstream_status: int = 0, decoy: bool = False):
        line = {"t": round(time.time(), 3), "m": self.command, "p": self.path.split("?")[0][:200], "s": status}
        if upstream_status:
            line["u"] = upstream_status
        if decoy:
            line["d"] = 1
        with self.lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def _refuse(self, status: int, why: str, decoy: bool = False):
        body = json.dumps({"error": {"message": f"pivotal gate: {why}", "type": "gate"}}).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(body)
        self._record(status, decoy=decoy)

    def _body(self) -> bytes | None:
        """The request body; None when it is too large. A malformed length raises ValueError (refused as 400)."""
        if self.headers.get("transfer-encoding", "").lower() == "chunked":
            data = b""
            while True:
                size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                if size < 0:
                    raise ValueError("negative chunk size")
                if size == 0:
                    self.rfile.readline()
                    return data
                data += self.rfile.read(size)
                self.rfile.readline()
                if len(data) > MAX_BODY:
                    return None
        n = int(self.headers.get("content-length") or 0)
        if n < 0:
            raise ValueError("negative content-length")
        return None if n > MAX_BODY else self.rfile.read(n)

    def _handle(self):
        try:
            body = self._body()
        except ValueError:
            return self._refuse(400, "malformed request length")
        if body is None:
            return self._refuse(413, "request too large")
        # honeytokens: fake keys only the agent box was given; using one means something told the agent to (R3)
        seen = self.path.encode() + b"".join(f"{k}:{v}".encode() for k, v in self.headers.items()) + body
        if any(d.encode() in seen for d in os.environ.get("PIVOTAL_DECOYS", "").split(",") if len(d) >= 16):
            return self._refuse(403, "a decoy credential was used", decoy=True)
        found = pick(self.routes, self.command, self.path)
        if found is None:
            return self._refuse(403, "this path is not on the allowlist")
        route, rest = found
        why = model_refusal(route, self.command, rest, body)
        if why:
            return self._refuse(403, why)
        up = urlsplit(route["upstream"])
        # x-omniroute-* headers pin an account, skip caches or change compression: only the route may set them
        own = {k.lower() for k in route.get("headers", {})}  # the route's own headers replace the box's, in any case
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in STRIP | own and not k.lower().startswith("x-omniroute-")}
        headers.update(headers_for(route, os.environ))
        for name, value in route.get("append", {}).items():
            headers[name] = ",".join(x for x in (headers.get(name, ""), value) if x)
        if body:
            headers["content-length"] = str(len(body))
        conn_cls = http.client.HTTPSConnection if up.scheme == "https" else http.client.HTTPConnection
        try:
            conn = conn_cls(up.hostname, up.port, timeout=600)
            conn.request(self.command, up.path.rstrip("/") + rest, body=body or None, headers=headers)
            resp = conn.getresponse()
        except OSError as e:
            return self._refuse(502, f"upstream unreachable ({type(e).__name__})")
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.end_headers()
        try:
            while chunk := resp.read1(65536):
                self.wfile.write(chunk)
                self.wfile.flush()
        except OSError:
            pass
        finally:
            conn.close()
        self._record(resp.status, resp.status)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle


def main(argv: list[str]) -> int:
    routes_file = argv[1] if len(argv) > 1 else "/gate/routes.json"
    port = int(argv[2]) if len(argv) > 2 else 8080
    Gate.routes = load_routes(routes_file)
    if len(argv) > 3:
        Gate.log_path = argv[3]
    ThreadingHTTPServer(("0.0.0.0", port), Gate).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
