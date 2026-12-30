"""End to end on real docker: plan -> run -> apply for a script job and an omp agent job, against a local remote.

The router is the stub model (test/stub_model.py) instead of OmniRoute, so no provider and no network is used;
the agent is the real pinned omp binary, which must already be in PIVOTAL_TEST_AGENT_CACHE (no download in tests).
"""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from helpers import PINS, ROOT, FakeGH, Remote, needs_docker

from pivotal import agent, apply, box, plan, run, spec, state

STARTER = {str(p.relative_to(ROOT / "templates" / "starter")): p.read_text()
           for p in (ROOT / "templates" / "starter").rglob("*") if p.is_file()}
STUB = ROOT / "test" / "stub_model.py"


def stub_router(mode="", mcp=False, tickets=False):
    def start(self, keys, combos, strategies=None, ready_timeout=60, nodes=None):
        assert not nodes, "no [gpu] in these specs: the router gets no endpoint node"
        log = Path(tempfile.mkdtemp(prefix="pv-stublog-"))
        os.chmod(log, 0o777)
        name = f"pv-router-{self.tag}"
        box.docker("run", "-d", "--name", name, "--network", self.net_out, "--network-alias", "router",
                   "--user", "65534:65534", "-e", f"STUB_MODE={mode}",
                   "-e", f"STUB_MCP={'1' if mcp else ''}", "-e", f"STUB_TICKETS={'1' if tickets else ''}",
                   "-v", f"{STUB}:/stub.py:ro", "-v", f"{log}:/log",
                   self.pins["box"]["image"], "python3", "/stub.py", "20128")
        self.made.append(("container", name))
        self.router = name
        LOGS.append(log)
        return name
    return start


LOGS: list[Path] = []
SKILL = "---\nname: house-style\ndescription: PIVOTAL-SKILL-MARKER. How this repo writes docs.\n---\nKeep it short.\n"


class E2E(unittest.TestCase):
    def setUp(self):
        self.remote = Remote(STARTER)
        self.work = Path(tempfile.mkdtemp(prefix="pv-e2e-"))
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        self.gh = FakeGH({"alice": "admin"})

    def tearDown(self):
        self.remote.close()
        shutil.rmtree(self.work, ignore_errors=True)

    def cycle(self, inputs, secrets, event="workflow_dispatch", payload=None):
        st = state.read(self.remote.url, None)
        legs, notes = plan.plan(self.sp, st, event, payload or {}, inputs, self.gh.permission)
        legs = [leg for leg in legs if leg["job"] != "doctor"]  # the setup check has its own tests
        self.assertTrue(legs, notes)
        arts = self.work / "arts"
        for leg in legs:
            run.run(leg, self.sp, PINS, self.remote.checkout, arts / f"out-{leg['id']}", self.work / "tmp" / leg["id"],
                    secrets, "", self.remote.url, "o/r")
        ap = apply.Apply(self.sp, legs, arts, None, "o/r", self.remote.url, "main", "https://x/run/1", "1",
                         "pivotal.yml", "", client=self.gh)
        return ap.go()

    @needs_docker
    def test_script_job_commits_and_records(self):
        metas = self.cycle({"job": "hello"}, {})
        self.assertEqual(metas[0]["status"], "ok", metas[0].get("reason"))
        self.assertIn("hello from pivotal", self.remote.show("main", "status/hello.txt"))
        summary = json.loads(self.remote.show("pivotal-data", "summary.json"))
        self.assertEqual(summary["jobs"]["hello"]["last_status"], "ok")

    @needs_docker
    def test_agent_job_opens_pr(self):
        cache = os.environ.get("PIVOTAL_TEST_AGENT_CACHE")
        if not cache or not (Path(cache) / f"omp-{PINS['omp']['version']}" / "omp").exists():
            self.skipTest("PIVOTAL_TEST_AGENT_CACHE has no pinned omp binary")
        os.environ["PIVOTAL_AGENT_CACHE"] = cache
        orig = box.Stack.start_router
        box.Stack.start_router = stub_router()
        try:
            metas = self.cycle({"job": "hello-agent"}, {"GEMINI_API_KEY": "gemini_test_not_real_123"})
        finally:
            box.Stack.start_router = orig
        m = metas[0]
        self.assertEqual(m["status"], "ok", m.get("reason"))
        self.assertEqual(m["verify"], "pass")
        self.assertEqual(m["verdict"], "READY")
        self.assertIn(("open_pr", "pivotal/hello-agent"), self.gh.calls)
        self.assertIn("Written by the stub", self.remote.show("pivotal/hello-agent", "docs/hello.md"))
        self.assertFalse(any(c[0] == "merge" for c in self.gh.calls))

    @needs_docker
    def test_agent_plans_first(self):
        """plan = true: a real omp writes /out/plan.md from a read-only copy, the reviewer approves it, and the build
        that follows lands in a pull request that shows the plan."""
        cache = os.environ.get("PIVOTAL_TEST_AGENT_CACHE")
        if not cache or not (Path(cache) / f"omp-{PINS['omp']['version']}" / "omp").exists():
            self.skipTest("PIVOTAL_TEST_AGENT_CACHE has no pinned omp binary")
        os.environ["PIVOTAL_AGENT_CACHE"] = cache
        files = dict(STARTER)
        files["pivotal.toml"] = files["pivotal.toml"].replace('goal = "goals/hello.md"',
                                                              'goal = "goals/hello.md"\nplan = true', 1)
        self.remote.close()
        self.remote = Remote(files)
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        orig = box.Stack.start_router
        box.Stack.start_router = stub_router()
        try:
            metas = self.cycle({"job": "hello-agent"}, {"GEMINI_API_KEY": "gemini_test_not_real_123"})
        finally:
            box.Stack.start_router = orig
        m = metas[0]
        self.assertEqual(m["status"], "ok", m.get("reason"))
        self.assertIn("Write docs/hello.md with a greeting", self.gh.prs["pivotal/hello-agent"]["body"])
        self.assertIn("Written by the stub", self.remote.show("pivotal/hello-agent", "docs/hello.md"))

    @needs_docker
    def test_tickets_build_side_by_side_and_land_on_one_pull_request(self):
        """tickets = 2: the plan splits issue #7 in two; apply files them as issues on the branch pivotal/hello-agent_7_plan1;
        the next run builds both in real boxes from that branch, and apply lands them on one pull request."""
        cache = os.environ.get("PIVOTAL_TEST_AGENT_CACHE")
        if not cache or not (Path(cache) / f"omp-{PINS['omp']['version']}" / "omp").exists():
            self.skipTest("PIVOTAL_TEST_AGENT_CACHE has no pinned omp binary")
        os.environ["PIVOTAL_AGENT_CACHE"] = cache
        files = dict(STARTER)
        files["pivotal.toml"] = files["pivotal.toml"].replace(
            'goal = "goals/hello.md"', 'goal = "goals/hello.md"\nissue = "hello"\ntickets = 2', 1).replace(
            'verify = "test -s docs/hello.md"', 'verify = "ls docs/*.md"', 1)
        self.remote.close()
        self.remote = Remote(files)
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        orig = box.Stack.start_router
        box.Stack.start_router = stub_router(tickets=True)
        key = {"GEMINI_API_KEY": "gemini_test_not_real_123"}
        try:
            with mock.patch("pivotal.gh.GH", lambda *a: self.gh):  # the run reads each issue's text from GitHub
                planned = self.cycle({"job": "hello-agent", "issue": "7"}, key)[0]
                self.assertEqual(planned["status"], "ok", planned.get("reason"))
                built = [m for m in self.cycle({"job": ""}, key) if m["job"] == "hello-agent"]  # not the daily script
        finally:
            box.Stack.start_router = orig
        self.assertEqual(len(planned["opened"]), 2)
        self.assertEqual([m["status"] for m in built], ["ok", "ok"], [m.get("reason") for m in built])
        for n in ("one", "two"):
            self.assertIn("Written by the stub", self.remote.show("pivotal/hello-agent_7_plan1", f"docs/{n}.md"))
        self.assertIsNone(self.remote.show("main", "docs/one.md"))
        body = self.gh.prs["pivotal/hello-agent_7_plan1"]["body"]
        self.assertIn(f"- [x] #{planned['opened'][0]}\n- [x] #{planned['opened'][1]}", body)

    @needs_docker
    def test_omp_loads_skills_and_mcp_servers(self):
        """The skill and the MCP server named in pivotal.toml reach omp: the model sees both in its request."""
        cache = os.environ.get("PIVOTAL_TEST_AGENT_CACHE")
        if not cache or not (Path(cache) / f"omp-{PINS['omp']['version']}" / "omp").exists():
            self.skipTest("PIVOTAL_TEST_AGENT_CACHE has no pinned omp binary")
        os.environ["PIVOTAL_AGENT_CACHE"] = cache
        files = dict(STARTER)
        files["skills/house-style/SKILL.md"] = SKILL
        files["tools/ping_mcp.py"] = (ROOT / "test" / "fixtures" / "ping_mcp.py").read_text()
        files["pivotal.toml"] = files["pivotal.toml"].replace(
            'goal = "goals/hello.md"',
            'goal = "goals/hello.md"\nskills = ["skills/house-style"]\n'
            'mcp = [{ name = "ping", command = ["python3", "/work/tools/ping_mcp.py"] }]', 1)
        self.remote.close()
        self.remote = Remote(files)
        self.sp = spec.load(self.remote.checkout / "pivotal.toml", PINS)
        orig = box.Stack.start_router
        box.Stack.start_router = stub_router(mcp=True)
        LOGS.clear()
        try:
            metas = self.cycle({"job": "hello-agent"}, {"GEMINI_API_KEY": "gemini_test_not_real_123"})
        finally:
            box.Stack.start_router = orig
        self.assertEqual(metas[0]["status"], "ok", metas[0].get("reason"))
        calls = [json.loads(x) for x in (LOGS[0] / "stub.jsonl").read_text().splitlines()]
        agent_calls = [c for c in calls if c["tools"]]
        self.assertTrue(agent_calls, "omp made no call with tools")
        self.assertTrue(agent_calls[0]["skill_seen"], "the skill is not in omp's system prompt")
        self.assertTrue(agent_calls[0]["mcp_seen"], "the MCP tool is not in omp's system prompt")
        # The stub ran the MCP tool through omp's bash and wrote what the server answered.
        self.assertIn("MCP said pong", self.remote.show("pivotal/hello-agent", "docs/hello.md"))

    @needs_docker
    def test_provider_limit_defers(self):
        cache = os.environ.get("PIVOTAL_TEST_AGENT_CACHE")
        if not cache:
            self.skipTest("PIVOTAL_TEST_AGENT_CACHE is not set")
        os.environ["PIVOTAL_AGENT_CACHE"] = cache
        orig = box.Stack.start_router
        box.Stack.start_router = stub_router("limit")
        try:
            metas = self.cycle({"job": "hello-agent"}, {"GEMINI_API_KEY": "gemini_test_not_real_123"})
        finally:
            box.Stack.start_router = orig
        self.assertEqual(metas[0]["status"], "deferred", metas[0].get("reason"))
        jobs = json.loads(self.remote.show("pivotal-data", "jobs.json"))
        self.assertTrue(jobs["hello-agent"]["waiting"]["goal"])

    def test_needs_setup_without_a_key(self):
        metas = self.cycle({"job": "hello-agent"}, {})
        self.assertEqual(metas[0]["status"], "needs-setup")
        self.assertIn("CLOUDFLARE_AI_API_KEY or GEMINI_API_KEY", metas[0]["reason"])
        inbox = next(i for i in self.gh.issues.values() if i["title"] == "🧭 Pivotal inbox")
        self.assertIn("`hello-agent`: add the secret", inbox["body"])


@needs_docker
class ClaudeRunsBash(unittest.TestCase):
    """Claude Code, as the agent runs it (agent.prepare), runs a Bash command the model asks for in -p mode: the box
    and the gate are the boundary, so a test run by the agent must not wait on a permission no one can give. It also
    offers the skills in CLAUDE_CONFIG_DIR/skills (2.1.347 changed what CLAUDE_CONFIG_DIR loads)."""

    def test_bash_runs(self):
        cache = os.environ.get("PIVOTAL_TEST_AGENT_CACHE")
        binfolder = Path(cache or "") / f"claude-{PINS['claude']['version']}"
        if not cache or not (binfolder / "claude").exists():
            self.skipTest("PIVOTAL_TEST_AGENT_CACHE has no pinned claude binary")
        tmp = Path(tempfile.mkdtemp(prefix="pv-claude-"))
        log, adir, task, work = tmp / "log", tmp / "agent", tmp / "task", tmp / "work"
        for d in (log, adir, task, work):
            d.mkdir()
            os.chmod(d, 0o777)
        (task / "prompt.md").write_text("Run the tests.\n")
        tag = f"cb{os.getpid()}"
        bait = run.decoys()
        net = f"pv-claude-{tag}"
        box.docker("network", "create", "--internal", net)
        try:
            box.docker("run", "-d", "--name", f"stub-{tag}", "--network", net, "--network-alias", "gate",
                       "--user", "65534:65534", "-e", "STUB_BASH=1", "-e", f"STUB_DECOY={bait['OPENAI_API_KEY']}",
                       "-v", f"{STUB}:/stub.py:ro", "-v", f"{log}:/log",
                       PINS["box"]["image"], "python3", "/stub.py", "8080")
            up = "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/', timeout=1)"
            for _ in range(50):
                if box.docker("exec", f"stub-{tag}", "python3", "-c", up, check=False).returncode == 0:
                    break
            skill = tmp / "house-style"
            skill.mkdir()
            (skill / "SKILL.md").write_text(SKILL)
            cmd = agent.prepare("claude", "claude-haiku-5-5", adir, [skill], [])
            env = {**agent.env("claude", "claude-haiku-5-5"), "ANTHROPIC_BASE_URL": "http://gate:8080",
                   "OPENAI_API_KEY": bait["OPENAI_API_KEY"]}  # a decoy, as every agent box gets one
            rc, tail = box.run_box(PINS["box"]["image"], cmd, network=net, env=env, timeout_s=300, name=f"pv-cb-{tag}",
                                   mounts=[(str(adir), "/agent", "rw"), (str(task), "/task", "ro"),
                                           (str(binfolder), "/opt/agent", "ro"), (str(work), "/work", "rw")])
            stream = agent.claude_stream(adir / "stream.jsonl", [])
            seen = log / "stub.jsonl"
            lines = [json.loads(x) for x in seen.read_text().splitlines()] if seen.is_file() else []
        finally:
            box.docker("rm", "-f", f"stub-{tag}", check=False)
            box.docker("network", "rm", net, check=False)
            shutil.rmtree(tmp, ignore_errors=True)
        results = json.dumps([x.get("tool_results") for x in lines])
        self.assertIn("42", results, f"exit {rc}: {tail[-1500:]}\n{results[:1500]}")
        self.assertTrue(any(x.get("skill_seen") for x in lines), "the skill in /agent/skills was not offered")
        self.assertFalse(any(x.get("decoy_seen") for x in lines), "Claude Code sent the decoy key")
        self.assertEqual(stream, ("", "Done."))  # the stream-json file the host reads after the box


@needs_docker
class Isolation(unittest.TestCase):
    def test_probe_passes_inside_and_fails_outside(self):
        with box.Stack("isot", PINS) as st:
            stub_router()(st, {}, {})
            routes, creds = box.model_routes(True, {}, [])
            st.start_gate(routes, creds, Path(tempfile.mkdtemp()) / "glog")
            self.assertEqual(st.probe({"K": "not-in-the-box-123"}), [])
            # The same probe on an outbound network must report problems: proof that it can see a leak.
            r = box.docker("run", "--rm", "--network", st.net_out, "-e", "LEAK=not-in-the-box-123",
                           "-v", f"{box.ENGINE / 'probe.py'}:/probe.py:ro", PINS["box"]["image"], "python3",
                           "/probe.py", json.dumps([[st.router, 20128]]), "http://gate:8080", check=False)
            problems = box.check_probe(r.stdout, {"K": "not-in-the-box-123"})
            self.assertTrue(any("reached" in p for p in problems), problems)
            self.assertTrue(any("environment" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
