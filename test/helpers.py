"""Shared test helpers: the engine on sys.path, a fake GitHub client, a local bare remote, and the docker switch."""

import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PINS = json.loads((ROOT / "data" / "pins.json").read_text())

DOCKER = os.environ.get("PIVOTAL_DOCKER_TESTS") == "1" and shutil.which("docker") is not None
needs_docker = unittest.skipUnless(DOCKER, "set PIVOTAL_DOCKER_TESTS=1 (needs docker and the pinned images)")


def shown(issue: dict) -> dict:
    """The issue with its text as HTML too, one line per line; how GitHub renders Markdown is in fixtures/issue-html.json."""
    text = html.escape(issue.get("body") or "", quote=False).replace("\n", "<br>")
    return {**issue, "body_html": f"<p>{text}</p>"}


class FakeGH:
    """Records every call; answers like GitHub would for a fresh repo."""

    def __init__(self, perms=None):
        self.perms = perms or {}
        self.calls = []
        self.issues = {}
        self.prs = {}

    def permission(self, login):
        self.calls.append(("permission", login))
        return self.perms.get(login, "none")

    def issue(self, n):
        if n in self.issues:  # one this fake opened, such as a ticket
            return shown({"user": {"login": "github-actions[bot]"}, **self.issues[n]})
        return shown({"number": n, "state": "open", "title": "Add a greeting", "body": "Please add docs/hello.md",
                      "user": {"login": "alice"}})

    def comment(self, n, body):
        self.calls.append(("comment", n, body))

    def ensure_label(self, name, color="x"):
        self.calls.append(("label", name))

    def find_issue(self, title, label):
        return next((i for i in self.issues.values() if i["title"] == title and i["state"] == "open"), None)

    def open_issue(self, title, body, label):
        n = 100 + len(self.issues)
        self.issues[n] = {"number": n, "title": title, "state": "open", "body": body, "label": label}
        self.calls.append(("open_issue", title))
        return self.issues[n]

    def update_issue(self, n, body):
        self.issues[n]["body"] = body
        self.calls.append(("update_issue", n))

    def setting(self, path):
        self.calls.append(("setting", path))
        return self.settings.get(path) if hasattr(self, "settings") else None

    def close_issue(self, n):
        self.issues[n]["state"] = "closed"
        self.calls.append(("close_issue", n))

    def find_pr(self, head):
        return self.prs.get(head)

    def open_pr(self, head, base, title, body):
        self.prs[head] = {"number": len(self.prs) + 1, "head": head, "title": title, "body": body}
        self.calls.append(("open_pr", head))
        return self.prs[head]

    def update_pr(self, n, body, title=""):
        for pr in self.prs.values():
            if pr["number"] == n:
                pr.update(body=body, title=title or pr["title"])
        self.calls.append(("update_pr", n))

    def merge(self, n, sha):
        self.calls.append(("merge", n, sha))

    def dispatch(self, wf, ref, inputs):
        self.calls.append(("dispatch", wf, ref, inputs))

    def open_prs(self):
        bot = {"login": "github-actions[bot]"}
        return [{"number": pr["number"], "head": {"ref": head}, "user": pr.get("user") or bot} for head, pr in self.prs.items()]

    def pin(self, issue):
        self.calls.append(("pin", issue["number"]))

    def last_deploy(self):
        return getattr(self, "deploy", None)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Remote:
    """A bare repo standing in for GitHub, seeded with a template's files on main, and a checkout of it."""

    def __init__(self, files: dict[str, str], links: dict[str, str] | None = None):
        self.dir = Path(tempfile.mkdtemp(prefix="pv-test-"))
        self.bare = self.dir / "remote.git"
        git(self.dir, "init", "-q", "--bare", "-b", "main", str(self.bare))
        git(self.bare, "config", "uploadpack.allowAnySHA1InWant", "true")
        self.url = f"file://{self.bare}"
        seed = self.dir / "seed"
        seed.mkdir()
        for rel, text in files.items():
            (seed / rel).parent.mkdir(parents=True, exist_ok=True)
            (seed / rel).write_text(text)
        for rel, target in (links or {}).items():
            (seed / rel).parent.mkdir(parents=True, exist_ok=True)
            (seed / rel).symlink_to(target)
        git(seed, "init", "-q", "-b", "main")
        git(seed, "-c", "user.name=t", "-c", "user.email=t@example.com", "add", "-A")
        git(seed, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "seed")
        git(seed, "push", "-q", self.url, "main")
        self.checkout = self.dir / "repo"
        git(self.dir, "clone", "-q", self.url, str(self.checkout))

    def show(self, ref, path):
        r = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=self.bare, capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)
