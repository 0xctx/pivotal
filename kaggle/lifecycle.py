"""The serve notebook's decisions, as pure functions and a loop whose clock, sleep and sampler are injected.

kaggle/render.py copies this file whole into a cell of the rendered notebook, so the code that runs on
Kaggle is the code test/test_notebook.py runs. Stdlib only. The one network code here is the proxy (make_proxy),
which listens on 127.0.0.1 and calls only the local llama-servers it is given. Nothing here starts a process or
touches the disk (inference only, exits when idle, never chained).
"""

import hmac
import http.client
import http.server
import json
import re
import urllib.parse
from collections.abc import Callable, Mapping

IDLE_S = 20 * 60  # exit after 20 minutes without a request
HARD_S = 11 * 3600  # and at 11 hours regardless, from the start of the notebook (Kaggle's own cap is 12 h)
LOAD_S = 15 * 60  # a server that is not healthy by then is a failed start, not an idle one (a design bound)
POLL_S = 5
MIN_SECRET = 16  # a shorter value is not masked (it would blank ordinary words); the key is 43 characters
MASK = "[hidden]"

# llama-server's /metrics (enabled with --metrics): a counter that rises with every served request, and
# the number of requests being processed now. A request is use while it runs and after it ends.
# What counts as use is decided here: a request that decodes tokens. A GET /v1/models or /health, or any request
# that decodes nothing, is not use (the tunnel is not metered), so a client that only polls does not keep the
# session up. A client that wants the session kept must send a completion.
ACTIVITY = ("llamacpp:prompt_tokens_total", "llamacpp:tokens_predicted_total", "llamacpp:n_decode_total")
BUSY = "llamacpp:requests_processing"
# What ngrok says when the static domain is already online somewhere else: ERR_NGROK_334 is "endpoint already online".
BOUND = re.compile(r"ERR_NGROK_334|already\s+online|already\s+bound|endpoint\s+.{0,80}\s+is\s+already", re.IGNORECASE)


def domain_bound(message: str) -> bool:
    """True when ngrok refused the static domain because another session holds it (the cross-repo lock)."""
    return bool(BOUND.search(message))


def parse_activity(text: str) -> tuple[int, bool] | None:
    """(total of the served-work counters, whether a request is running) from llama-server's /metrics, or None
    when the text carries none of them. An unreadable answer is no activity: the idle clock keeps running."""
    seen: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2 and (parts[0] in ACTIVITY or parts[0] == BUSY):
            try:
                value = float(parts[1])
            except ValueError:
                continue
            if value == value and value >= 0:  # not NaN, not negative
                seen[parts[0]] = value
    if not any(name in seen for name in ACTIVITY):
        return None
    return int(sum(seen.get(name, 0) for name in ACTIVITY)), seen.get(BUSY, 0) > 0


class Watchdog:
    """The idle and hard deadlines. ``clock`` is any monotonic seconds function."""

    def __init__(self, clock, idle_s: float = IDLE_S, hard_s: float = HARD_S, load_s: float = LOAD_S):
        self.clock = clock
        self.idle_s, self.hard_s, self.load_s = idle_s, hard_s, load_s
        self.start = clock()
        self.launch_at: float | None = None
        self.ready_at: float | None = None
        self.last_use = self.start
        self.counter: int | None = None

    def launched(self) -> None:
        """llama-server starts now: the load budget counts from here, not from the start, so a long engine build or
        download (a cold build took 29 minutes) is not charged to the server's load."""
        self.launch_at = self.clock()

    def ready(self) -> None:
        """The model answers: the idle clock starts now, and the counter's present value is the baseline."""
        self.ready_at = self.last_use = self.clock()
        self.counter = None

    def observe(self, sample: tuple[int, bool] | None) -> None:
        """Feed one /metrics sample (None when it could not be read). A running request, or a counter that moved
        since the last sample, is use. The counter only rises; a lower value is a glitch, not use, and the highest
        value seen stays the baseline, so a counter that flips between two values cannot keep the session up."""
        if sample is None or self.ready_at is None:
            return
        counter, busy = sample
        if busy or (self.counter is not None and counter > self.counter):
            self.last_use = self.clock()
        if self.counter is None or counter > self.counter:
            self.counter = counter

    def verdict(self) -> str | None:
        """'hard', 'load', 'idle' or None. The hard limit wins, and it counts from the start, not from ready. Before
        the launch there is no load to time (the build and the download are bounded by their own limits)."""
        now = self.clock()
        if now - self.start >= self.hard_s:
            return "hard"
        if self.ready_at is None:
            if self.launch_at is None:
                return None
            return "load" if now - self.launch_at >= self.load_s else None
        if now - self.last_use >= self.idle_s:
            return "idle"
        return None


def watch(dog: Watchdog, sample, sleep, poll_s: float = POLL_S, alive=None) -> str:
    """Poll until a deadline passes and say which. ``sample()`` returns what parse_activity does; ``sleep(s)``
    advances the clock in a test; ``alive()`` is False once llama-server has died, which is 'error' (a dead server
    behind a live tunnel is a failure, not an idle one). Nothing here restarts anything: a verdict ends the loop."""
    while True:
        if alive is not None and not alive():
            return "error"
        dog.observe(sample())  # first: a request that began since the last poll must count before the deadline
        reason = dog.verdict()
        if reason:
            return reason
        sleep(poll_s)


def secret_forms(value: str) -> list[str]:
    """The ways a secret can show up in a line: as is, percent-encoded, and with plus for space."""
    forms = [value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value)]
    return [form for form in dict.fromkeys(forms) if form]


def redact(text: str, secrets) -> str:
    """The text with every secret's forms masked. Secrets under MIN_SECRET characters are ignored."""
    forms = sorted({f for s in secrets if isinstance(s, str) and len(s) >= MIN_SECRET for f in secret_forms(s)},
                   key=len, reverse=True)
    for form in forms:
        text = text.replace(form, MASK)
    return text


# --- the proxy: one public door for one or two local llama-servers ------------------------------------------------
# With two models the ngrok domain reaches this proxy on PORT and the proxy reaches each llama-server on 127.0.0.1.
# The endpoint key is checked here, before any backend sees a request. The proxy answers keyless GET /health (the one
# route that may be open), and nothing else without the key. With the key it answers GET /v1/models only while every
# backend is healthy, and forwards POST /v1/chat/completions to the backend that the request's ``model`` names.
REQUEST_MAX = 4 << 20  # the largest request body read (a chat request is far smaller)
UPSTREAM_S = 900  # a generation can run for minutes; a backend silent for this long is a failure
CHUNK = 64 * 1024
CHAT = "/v1/chat/completions"
JSON = "application/json"
DENIED = b'{"error":{"code":401,"message":"bad or missing key"}}'
NOT_SERVED = b'{"error":{"code":404,"message":"model not served here"}}'
NOT_READY = b'{"error":{"code":503,"message":"a model is still loading"}}'
NO_LENGTH = b'{"error":{"code":411,"message":"a Content-Length is required"}}'
TOO_LARGE = b'{"error":{"code":413,"message":"request too large"}}'
SHORT = b'{"error":{"code":400,"message":"request body ended early"}}'
BAD_UPSTREAM = b'{"error":{"code":502,"message":"the model server did not answer"}}'


def key_matches(header, key: str) -> bool:
    """True only for ``Authorization: Bearer <key>`` with exactly the key, compared in constant time. A missing or empty
    key never matches."""
    if not isinstance(header, str) or not isinstance(key, str) or not key:
        return False
    return hmac.compare_digest(header.encode("utf-8", "replace"), ("Bearer " + key).encode("utf-8", "replace"))


def route_model(body: bytes, served: Mapping[str, int]) -> int | None:
    """The backend port the request's ``model`` names, or None: the body is not a JSON object with a string model, or the
    model is not served here. Nothing is guessed: an absent or unknown model is no backend."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    model = data.get("model") if isinstance(data, dict) else None
    return served.get(model) if isinstance(model, str) else None


def combine_activity(samples) -> tuple[int, bool] | None:
    """One watchdog sample for several servers: the counters added, busy if any server is busy. None when no server
    could be read, so an unreadable poll is still no activity."""
    found = [s for s in samples if s is not None]
    if not found:
        return None
    return sum(counter for counter, _busy in found), any(busy for _counter, busy in found)


def make_proxy(key: str, served: Mapping[str, int], healthy: Callable[[], bool], port: int = 0):
    """A ThreadingHTTPServer, not yet serving, on 127.0.0.1:``port``. ``served`` maps each model id to its local port and
    ``healthy()`` says whether every backend answers /health (a failure in it counts as not healthy). Each answer
    is one connection (HTTP/1.0, close-delimited), so a streamed completion ends when the backend ends it."""
    routes = dict(served)

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "pivotal-proxy"
        sys_version = ""
        timeout = 60  # a client that stops sending is cut, not kept

        def log_message(self, *args):  # nothing is logged: a request line is not worth a key's risk
            pass

        def ready(self) -> bool:
            try:
                return bool(healthy())
            except Exception:  # noqa: BLE001 - a failed check is not healthy
                return False

        def answer(self, status: int, body: bytes = b"") -> None:
            self.send_response(status)
            self.send_header("Content-Type", JSON)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_GET(self):
            self.dispatch()

        def do_POST(self):
            self.dispatch()

        def dispatch(self):
            path = self.path.split("?", 1)[0]
            if path == "/health" and self.command == "GET":  # keyless: the one route that may answer without the key
                return self.answer(200, b'{"status":"ok"}') if self.ready() else self.answer(503, b'{"status":"loading"}')
            if not key_matches(self.headers.get("Authorization"), key):
                return self.answer(401, DENIED)
            if path == "/v1/models" and self.command == "GET":
                if not self.ready():
                    return self.answer(503, NOT_READY)  # a model is listed only when every backend answers
                listing = {"object": "list", "data": [{"id": name, "object": "model"} for name in routes]}
                return self.answer(200, json.dumps(listing).encode("utf-8"))
            if path == CHAT and self.command == "POST":
                return self.chat()
            return self.answer(404, NOT_SERVED)

        def chat(self) -> None:
            length = self.headers.get("Content-Length") or ""
            if self.headers.get("Transfer-Encoding") or not re.fullmatch(r"[0-9]{1,12}", length):
                return self.answer(411, NO_LENGTH)  # ASCII digits only: int() takes more than isdigit() admits
            if int(length) > REQUEST_MAX:
                return self.answer(413, TOO_LARGE)
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return self.answer(400, SHORT)
            port = route_model(body, routes)
            if port is None:
                return self.answer(404, NOT_SERVED)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=UPSTREAM_S)
                conn.request("POST", CHAT, body=body, headers={
                    "Authorization": self.headers["Authorization"], "Content-Type": JSON})  # the backend checks it too
                upstream = conn.getresponse()
            except (OSError, http.client.HTTPException):
                return self.answer(502, BAD_UPSTREAM)
            try:
                self.send_response(upstream.status)
                self.send_header("Content-Type", upstream.getheader("Content-Type") or JSON)
                self.send_header("Connection", "close")
                self.end_headers()
                while True:  # streamed: each piece goes on as the backend sends it
                    piece = upstream.read1(CHUNK)
                    if not piece:
                        break
                    self.wfile.write(piece)
                    self.wfile.flush()
            except (OSError, http.client.HTTPException):
                pass  # the client or the backend went away: the connection closes below
            finally:
                conn.close()

    class Proxy(http.server.ThreadingHTTPServer):
        daemon_threads = True

    return Proxy(("127.0.0.1", port), Handler)

