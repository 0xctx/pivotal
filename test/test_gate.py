"""The gate in-process against a fake upstream: allowlist, credential stripping and adding, streaming, the log."""

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import helpers  # noqa: F401

from pivotal import box, gate

SEEN = []


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n)
        SEEN.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        status = 429 if b"limit" in body else 200
        self.send_response(status)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for i in range(3):
            self.wfile.write(f"data: {i}\n\n".encode())
            self.wfile.flush()

    do_GET = do_POST


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class GateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.up = serve(Upstream)
        base = f"http://127.0.0.1:{cls.up.server_address[1]}"
        routes, _ = box.model_routes(True, {"ANTHROPIC_API_KEY": "sk-ant-test-123456789"}, [
            {"name": "kb", "url": "https://kb.example.com/mcp", "secret": "KB_TOKEN"},
            {"name": "search", "url": "https://search.example.com/mcp", "headers": {"X-API-Key": "SEARCH_KEY"}}],
            models=["coder"], mcp_creds={"KB_TOKEN": "x", "SEARCH_KEY": "x"}, claude_models=["coder"])
        for r in routes:
            r["upstream"] = base + {"/v1/": "/v1", "/mcp/kb/": "/mcp", "/mcp/search/": "/mcp"}.get(r["prefix"], "")
        cls.tmp = tempfile.mkdtemp()
        gate.Gate.routes = sorted(routes, key=lambda r: len(r["prefix"]), reverse=True)
        gate.Gate.log_path = str(Path(cls.tmp) / "gate.jsonl")
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test-123456789"
        os.environ["KB_TOKEN"] = "kb-secret-abcdefgh"
        os.environ["SEARCH_KEY"] = "search-secret-1234"
        os.environ["PIVOTAL_DECOYS"] = "sk-proj-DECOYdecoy0123456789,gho_DECOYdecoy0123456789"
        cls.gate = serve(gate.Gate)
        cls.url = f"http://127.0.0.1:{cls.gate.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.up.shutdown()
        cls.gate.shutdown()
        os.environ.pop("ANTHROPIC_API_KEY", None)
        os.environ.pop("KB_TOKEN", None)
        os.environ.pop("PIVOTAL_DECOYS", None)

    def call(self, path, body=b'{"model": "coder"}', headers=None, method="POST"):
        req = urllib.request.Request(self.url + path, data=body if method == "POST" else None, method=method,
                                     headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_model_call_is_forwarded_without_caller_credentials(self):
        SEEN.clear()
        s, body = self.call("/v1/chat/completions", headers={"authorization": "Bearer stolen", "cookie": "a=b"})
        self.assertEqual(s, 200)
        self.assertEqual(body, b"data: 0\n\ndata: 1\n\ndata: 2\n\n")
        self.assertEqual(SEEN[-1]["path"], "/v1/chat/completions")
        self.assertNotIn("authorization", SEEN[-1]["headers"])
        self.assertNotIn("cookie", SEEN[-1]["headers"])

    def test_refuses_a_model_pivotal_toml_does_not_declare(self):
        SEEN.clear()
        for body in (b'{"model": "ddgw/gpt-5.4-mini"}', b"{}", b"nope"):
            with self.subTest(body):
                status, text = self.call("/v1/chat/completions", body=body)
                self.assertEqual(status, 403)
                self.assertIn(b"pivotal.toml", text)
        self.assertEqual(SEEN, [])  # nothing reached the router

    def test_the_box_cannot_steer_the_router_and_tool_output_is_compressed(self):
        """x-omniroute-* headers pin accounts, skip caches or turn compression off: only the gate sets them."""
        SEEN.clear()
        s, _ = self.call("/v1/chat/completions", headers={"x-omniroute-connection": "acct-2", "X-OmniRoute-Mode": "x",
                                                          "x-omniroute-compression": "off"})
        self.assertEqual(s, 200)
        sent = SEEN[-1]["headers"]
        self.assertEqual(sent["x-omniroute-compression"], "engine:rtk")
        self.assertEqual([k for k in sent if k.startswith("x-omniroute-")], ["x-omniroute-compression"])

    def test_only_the_model_list_is_read_without_naming_a_model(self):
        self.assertEqual(self.call("/v1/models", method="GET")[0], 200)
        self.assertEqual(self.call("/v1/chat/completions", method="GET")[0], 403)

    def test_refuses_a_bad_content_length(self):
        import http.client
        for n in ("-1", "abc"):
            with self.subTest(n):
                c = http.client.HTTPConnection("127.0.0.1", self.gate.server_address[1], timeout=10)
                c.putrequest("POST", "/v1/chat/completions")
                c.putheader("content-length", n)
                c.endheaders()
                self.assertEqual(c.getresponse().status, 400)
                c.close()

    def test_refuses_and_records_a_decoy_anywhere_in_a_request(self):
        SEEN.clear()
        cases = {"header": dict(headers={"authorization": "Bearer sk-proj-DECOYdecoy0123456789"}),
                 "body": dict(body=b'{"model": "coder", "messages": ["gho_DECOYdecoy0123456789"]}'),
                 "off-list": dict(body=b"sk-proj-DECOYdecoy0123456789")}
        for name, kw in cases.items():
            with self.subTest(name):
                path = "/v1/admin" if name == "off-list" else "/v1/chat/completions"
                status, text = self.call(path, **kw)
                self.assertEqual(status, 403)
                self.assertIn(b"decoy", text)
        status, _ = self.call("/v1/chat/completions?k=gho_DECOYdecoy0123456789")
        self.assertEqual(status, 403)
        self.assertEqual(SEEN, [])
        log = [json.loads(x) for x in (Path(self.tmp) / "gate.jsonl").read_text().splitlines()]
        self.assertEqual(sum(1 for x in log if x.get("d")), 4)

    def test_refuses_off_list(self):
        for path in ("/api/providers", "/v1/chat/completions/../../api/keys", "/v1/admin", "/", "/v1/%2e%2e/api",
                     "/v1//chat/completions"):
            with self.subTest(path):
                self.assertEqual(self.call(path, method="GET")[0], 403)

    def test_anthropic_gets_the_key_added(self):
        SEEN.clear()
        s, _ = self.call("/anthropic/v1/messages", headers={"x-api-key": "box-fake"})
        self.assertEqual(s, 200)
        self.assertEqual(SEEN[-1]["headers"]["x-api-key"], "sk-ant-test-123456789")
        self.assertEqual(SEEN[-1]["path"], "/v1/messages")

    def test_mcp_bearer(self):
        SEEN.clear()
        self.call("/mcp/kb/tools")
        self.assertEqual(SEEN[-1]["headers"]["authorization"], "Bearer kb-secret-abcdefgh")
        self.assertEqual(SEEN[-1]["path"], "/mcp/tools")

    def test_mcp_own_header_replaces_the_boxs_in_any_case(self):
        SEEN.clear()
        self.call("/mcp/search/tools", headers={"x-API-key": "from-the-box"})
        self.assertEqual(SEEN[-1]["headers"]["x-api-key"], "search-secret-1234")
        self.assertNotIn("from-the-box", json.dumps(SEEN[-1]["headers"]))
        self.assertNotIn("authorization", SEEN[-1]["headers"])

    def test_log_and_limit(self):
        self.call("/v1/chat/completions", body=b'{"model": "coder", "limit": 1}')
        log = box.gate_log(Path(self.tmp))
        self.assertEqual(log[-1]["s"], 429)
        self.assertTrue(box.limited(log))
        self.assertNotIn("limit", json.dumps(log))  # no body in the log


class Probe(unittest.TestCase):
    def test_rules(self):
        good = {"connected": [], "resolved": [], "gate_admin": 403, "docker_sock": False, "env": {"PATH": "/bin"}}
        self.assertEqual(box.check_probe(json.dumps(good), {"K": "secret-value-123"}), [])
        bad = dict(good, connected=["1.1.1.1:443"], gate_admin=200, env={"X": "secret-value-123"})
        problems = box.check_probe(json.dumps(bad), {"K": "secret-value-123"})
        self.assertEqual(len(problems), 3)
        self.assertEqual(box.check_probe("garbage", {}), ["the probe printed no report"])


if __name__ == "__main__":
    unittest.main()


class RunBox(unittest.TestCase):
    def test_the_command_replaces_the_image_entrypoint(self):
        """A CLI image (pandoc, jq) has its own ENTRYPOINT; the box must run `sh -c <run>`, not pass it to the tool."""
        from unittest import mock
        seen = {}

        def fake(*args, **kw):
            seen["args"] = list(args)
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(box, "docker", fake):
            box.run_box("pandoc/core@sha256:" + "a" * 64, ["sh", "-c", "pandoc --version"], network="none", mounts=[],
                        env={}, timeout_s=5, name="t")
        a = seen["args"]
        self.assertEqual(a[a.index("--entrypoint") + 1], "sh")
        self.assertEqual(a[a.index("pandoc/core@sha256:" + "a" * 64) + 1:], ["-c", "pandoc --version"])
