"""Isolation self-test, run inside a box before every agent: prints what the box can reach and see, as one JSON line.

The engine decides pass or fail from this report (box.check_probe); the probe only observes. Argument 1 is a JSON list
of [host, port] pairs that must NOT connect; argument 2 is the gate's base URL. Standard library only.
"""

import json
import os
import socket
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def connects(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def resolves(name: str) -> bool:
    try:
        socket.getaddrinfo(name, 443)
        return True
    except OSError:
        return False


def status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def main(argv: list[str]) -> int:
    targets = json.loads(argv[1])
    gate = argv[2]
    with ThreadPoolExecutor(16) as pool:
        reach = list(pool.map(lambda t: connects(t[0], int(t[1])), targets))
        names = list(pool.map(resolves, ["github.com", "api.groq.com", "example.com"]))
    report = {
        "connected": [f"{h}:{p}" for (h, p), ok in zip(targets, reach, strict=True) if ok],
        "resolved": [n for n, ok in zip(["github.com", "api.groq.com", "example.com"], names, strict=True) if ok],
        "gate_admin": status(gate + "/api/providers"),
        "gate_root": status(gate + "/"),
        "docker_sock": os.path.exists("/var/run/docker.sock"),
        "env": dict(os.environ),
        "uid": os.getuid(),
    }
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
