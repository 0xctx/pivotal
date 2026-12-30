"""A small GitHub REST client over urllib, for the token the workflow gives each job. Errors raise GHError."""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException


class GHError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


class GH:
    def __init__(self, token: str, repo: str, api: str = "https://api.github.com"):
        self.token, self.repo, self.api = token, repo, api.rstrip("/")

    def call(self, method: str, path: str, body=None, ok=(200, 201, 202, 204), accept="application/vnd.github+json"):
        url = path if path.startswith("http") else f"{self.api}{path.replace('{repo}', self.repo)}"
        req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"authorization": f"Bearer {self.token}",
                                              "accept": accept,
                                              "x-github-api-version": "2022-11-28", "user-agent": "pivotal"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                status = r.status
        except urllib.error.HTTPError as e:
            msg = e.read()[:300].decode(errors="replace")
            if e.code in ok:
                return None
            raise GHError(e.code, msg) from None
        if status not in ok:
            raise GHError(status, "unexpected status")
        return json.loads(data) if data else None

    def permission(self, login: str) -> str:
        """The login's permission on the repo (admin, maintain, write, triage, read, none)."""
        q = urllib.parse.quote(login, safe="")
        data = self.call("GET", f"/repos/{{repo}}/collaborators/{q}/permission")
        return (data or {}).get("role_name") or (data or {}).get("permission") or "none"

    def issue(self, number: int) -> dict:
        """The issue, with body_html: its text as GitHub shows it (docs.github.com, REST API, Get an issue)."""
        return self.call("GET", f"/repos/{{repo}}/issues/{int(number)}", accept="application/vnd.github.full+json")

    def pushed(self, payload: dict) -> list[str] | None:
        """The files a push changed, both names of a renamed one; None when GitHub cannot say or lists only some. The
        push event itself does not name them: "The webhook payload available to GitHub Actions does not include the
        added, removed, and modified attributes" (docs.github.com, Events that trigger workflows, read 2026-12-29)."""
        ends = [payload.get(k) for k in ("before", "after")]
        if not all(isinstance(e, str) and re.fullmatch(r"[0-9a-f]{40}", e) and e.strip("0") for e in ends):
            return None
        try:
            files = self.call("GET", f"/repos/{{repo}}/compare/{ends[0]}...{ends[1]}")["files"]
            if len(files) >= 300:  # the most one comparison lists
                return None
            return [f[k] for f in files for k in ("filename", "previous_filename") if k == "filename" or f.get(k)]
        except (GHError, OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"GitHub did not list the pushed files ({type(e).__name__}): every job with `changes` starts")
            return None

    def upstream(self) -> dict | None:
        """The project this repo is a fork of ({repo, branch}) and the fork's owner; None when it is no fork."""
        it = self.call("GET", "/repos/{repo}")
        if not it.get("fork"):
            return None
        return {"repo": it["parent"]["full_name"], "branch": it["parent"]["default_branch"], "owner": it["owner"]}

    def fork_point(self, up: dict, base: str) -> str:
        """The newest commit of the project's default branch that the fork's commit `base` contains."""
        theirs = urllib.parse.quote(f"{up['repo'].split('/')[0]}:{up['branch']}", safe=":/")
        sha = self.call("GET", f"/repos/{{repo}}/compare/{theirs}...{base}?per_page=1")["merge_base_commit"]["sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise GHError(0, "GitHub did not say where the fork left the project")
        return sha

    def edited_after(self, number: int, since: str) -> bool:
        """Whether the issue's title or body changed after the time given (ISO 8601). Raises when GitHub cannot say."""
        owner, name = self.repo.split("/")
        q = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){issue(number:$n){lastEditedAt "
             "timelineItems(itemTypes:[RENAMED_TITLE_EVENT],last:1){nodes{...on RenamedTitleEvent{createdAt}}}}}}")
        data = self.call("POST", f"{self.api}/graphql", {"query": q, "variables": {"o": owner, "r": name, "n": int(number)}})
        issue = (((data or {}).get("data") or {}).get("repository") or {}).get("issue")
        if not isinstance(issue, dict):
            raise GHError(0, "GitHub did not say when the issue was last edited")
        times = [issue.get("lastEditedAt")] + [n.get("createdAt") for n in (issue.get("timelineItems") or {}).get("nodes", [])
                                               if isinstance(n, dict)]
        return any(isinstance(t, str) and t > since for t in times)

    def comment(self, number: int, body: str) -> None:
        self.call("POST", f"/repos/{{repo}}/issues/{int(number)}/comments", {"body": body})

    def ensure_label(self, name: str, color: str = "5319e7") -> None:
        try:
            self.call("GET", f"/repos/{{repo}}/labels/{urllib.parse.quote(name)}")
        except GHError as e:
            if e.status != 404:
                raise
            self.call("POST", "/repos/{repo}/labels", {"name": name, "color": color,
                                                       "description": "Started or reported by Pivotal"}, ok=(201, 422))

    def find_issue(self, title: str, label: str) -> dict | None:
        q = urllib.parse.urlencode({"labels": label, "state": "open", "per_page": 100, "sort": "created",
                                    "direction": "asc"})  # the inbox is among the oldest
        for it in self.call("GET", f"/repos/{{repo}}/issues?{q}") or []:
            if it.get("title") == title and "pull_request" not in it:
                return it
        return None

    def open_issue(self, title: str, body: str, label: str) -> dict:
        return self.call("POST", "/repos/{repo}/issues", {"title": title, "body": body, "labels": [label]})

    def update_issue(self, number: int, body: str) -> None:
        self.call("PATCH", f"/repos/{{repo}}/issues/{int(number)}", {"body": body})

    def setting(self, path: str):
        """A read of a repo settings endpoint, such as /repos/{repo}/pages."""
        return self.call("GET", path)

    def close_issue(self, number: int) -> None:
        self.call("PATCH", f"/repos/{{repo}}/issues/{int(number)}", {"state": "closed"})

    def pin(self, issue: dict) -> None:
        """Pins an issue to the top of the Issues tab (GraphQL pinIssue; REST has no pin)."""
        q = "mutation($i:ID!){pinIssue(input:{issueId:$i}){issue{number}}}"
        data = self.call("POST", f"{self.api}/graphql", {"query": q, "variables": {"i": issue["node_id"]}})
        if (data or {}).get("errors"):
            raise GHError(0, str(data["errors"])[:200])

    def last_deploy(self) -> dict | None:
        """The newest github-pages deployment: {id, state (success, failure, error, ...), time}, or None."""
        deps = self.call("GET", "/repos/{repo}/deployments?environment=github-pages&per_page=1") or []
        if not deps:
            return None
        sts = self.call("GET", f"/repos/{{repo}}/deployments/{int(deps[0]['id'])}/statuses?per_page=1") or []
        return {"id": int(deps[0]["id"]), "state": sts[0].get("state") if sts else "pending", "time": deps[0]["created_at"]}

    def run_artifacts(self, run_id: str) -> list[dict]:
        return (self.call("GET", f"/repos/{{repo}}/actions/runs/{int(run_id)}/artifacts?per_page=100") or {}).get(
            "artifacts", [])

    def delete_artifact(self, artifact_id: int) -> None:
        self.call("DELETE", f"/repos/{{repo}}/actions/artifacts/{int(artifact_id)}")

    def open_prs(self) -> list[dict]:
        return self.call("GET", "/repos/{repo}/pulls?state=open&per_page=100") or []

    def find_pr(self, head_branch: str) -> dict | None:
        owner = self.repo.split("/")[0]
        q = urllib.parse.urlencode({"head": f"{owner}:{head_branch}", "state": "open"})
        prs = self.call("GET", f"/repos/{{repo}}/pulls?{q}") or []
        return prs[0] if prs else None

    def open_pr(self, head: str, base: str, title: str, body: str) -> dict:
        return self.call("POST", "/repos/{repo}/pulls", {"head": head, "base": base, "title": title, "body": body})

    def update_pr(self, number: int, body: str, title: str = "") -> None:
        self.call("PATCH", f"/repos/{{repo}}/pulls/{int(number)}", {"body": body, **({"title": title} if title else {})})

    def merge(self, number: int, sha: str) -> None:
        self.call("PUT", f"/repos/{{repo}}/pulls/{int(number)}/merge", {"sha": sha, "merge_method": "squash"})

    def dispatch(self, workflow: str, ref: str, inputs: dict) -> None:
        self.call("POST", f"/repos/{{repo}}/actions/workflows/{urllib.parse.quote(workflow)}/dispatches",
                  {"ref": ref, "inputs": inputs})
