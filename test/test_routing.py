"""Model lists may take turns (round-robin) instead of trying in order, and the gate forwards only declared models."""

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pivotal import box, gate, spec  # noqa: E402

PINS = json.loads((ROOT / "data" / "pins.json").read_text())
G, M = "groq/openai/gpt-oss-120b", "gemini/gemini-3.8-flash"


def check(models, **top):
    return spec.check({"model": "coder", "review": "groq/openai/gpt-oss-20b", "models": models, **top, "jobs": {
        "s": {"run": "true", "net": "models"}}}, PINS)


class Strategy(unittest.TestCase):
    def test_a_plain_list_tries_in_order(self):
        sp = check({"coder": [G, M]})
        self.assertEqual(sp["router"]["combos"]["coder"], [G, M])
        self.assertEqual(sp["router"]["strategies"], {"coder": "priority"})

    def test_a_list_may_take_turns(self):
        sp = check({"coder": {"models": [G, M], "strategy": "round-robin"}})
        self.assertEqual(sp["router"]["combos"]["coder"], [G, M])
        self.assertEqual(sp["router"]["strategies"], {"coder": "round-robin"})
        self.assertEqual(sp["router"]["keys"], ["GEMINI_API_KEY", "GROQ_API_KEY"])

    def test_strategies_that_learn_from_history_are_refused_with_the_reason(self):
        for bad in ("reset-aware", "least-used", "fusion", "auto", "", 3):
            with self.subTest(bad), self.assertRaises(spec.SpecError) as e:
                check({"coder": {"models": [G], "strategy": bad}})
            self.assertIn("round-robin", str(e.exception))
        with self.assertRaises(spec.SpecError):
            check({"coder": {"models": [G], "strategy": "priority", "extra": 1}})


class Declared(unittest.TestCase):
    def test_the_gate_list_is_every_name_the_spec_declares(self):
        sp = check({"coder": [G, M]}, review="groq/openai/gpt-oss-20b")
        self.assertEqual(spec.gate_models(sp), sorted(["coder", G, M, "groq/openai/gpt-oss-20b"]))
        self.assertEqual(spec.gate_models(sp, extra="cerebras/x"),
                         sorted(["coder", G, M, "groq/openai/gpt-oss-20b", "cerebras/x"]))

    def test_mcp_credentials_open_no_claude_route(self):
        server = {"name": "x", "url": "https://mcp.example.com/", "headers": {"x-key": "ANTHROPIC_API_KEY"}}
        routes, creds = box.model_routes(False, {}, [server], mcp_creds={"ANTHROPIC_API_KEY": "sk-ant-x"})
        self.assertEqual([r["prefix"] for r in routes], ["/mcp/x/"])
        self.assertEqual(creds, {"ANTHROPIC_API_KEY": "sk-ant-x"})

    def test_router_route_carries_the_list(self):
        routes, _ = box.model_routes(True, {}, [], models=["coder"])
        self.assertEqual(routes[0]["models"], ["coder"])

    def test_gate_refuses_an_undeclared_or_missing_model(self):
        route = {"models": ["coder", G]}
        self.assertIsNone(gate.model_refusal(route, "POST", "/chat/completions", json.dumps({"model": "coder"}).encode()))
        self.assertIsNone(gate.model_refusal(route, "GET", "/models", b""))
        for body in (b'{"model": "ddgw/gpt-5.4-mini"}', b'{"model": "auto/glm"}', b"{}", b"not json", b"[1]", b""):
            with self.subTest(body):
                self.assertIn("pivotal.toml", gate.model_refusal(route, "POST", "/chat/completions", body))
        self.assertIn("pivotal.toml", gate.model_refusal(route, "GET", "/chat/completions", b""))  # GET is no way round
        self.assertIsNone(gate.model_refusal({}, "POST", "/x", b"anything"))  # routes without a list: MCP servers


class Router(unittest.TestCase):
    def test_emergency_fallback_is_off(self):
        self.assertIn("OMNIROUTE_EMERGENCY_FALLBACK=false", box.ROUTER_FLAGS)

    def test_router_route_asks_for_rtk(self):
        routes, _ = box.model_routes(True, {}, [], models=["coder"])
        self.assertEqual(routes[0]["headers"], {"x-omniroute-compression": "engine:rtk"})


@unittest.skipUnless(os.environ.get("PIVOTAL_DOCKER_TESTS"), "needs docker")
class RealRouter(unittest.TestCase):
    def test_the_pinned_router_takes_the_combos_and_compresses_tool_output_only(self):
        """The real image: combos seeded with their strategy, RTK on, Caveman (it rewrites prose, our rules too) off."""
        read = ("const b='http://127.0.0.1:%d';(async()=>{const r=await fetch(b+'/api/auth/login',{method:'POST',"
                "headers:{'content-type':'application/json'},body:JSON.stringify({password:process.env.INITIAL_PASSWORD})});"
                "const cookie=r.headers.getSetCookie().map(c=>c.split(';')[0]).join('; ');"
                "const g=async p=>(await fetch(b+p,{headers:{cookie}})).json();"
                "console.log(JSON.stringify({combos:await g('/api/combos'),"
                "compression:await g('/api/settings/compression')}))})()"
                % PINS["router"]["port"])
        with box.Stack(f"t{os.getpid()}", PINS) as st:
            st.start_router({"GROQ_API_KEY": "dummy"}, {"coder": [G], "spread": [G, M]}, {"spread": "round-robin"})
            got = json.loads(box.docker("exec", st.router, "node", "-e", read).stdout)
        combos = got["combos"].get("combos", got["combos"]) if isinstance(got["combos"], dict) else got["combos"]
        self.assertEqual({c["name"]: c["strategy"] for c in combos}, {"coder": "priority", "spread": "round-robin"})
        c = got["compression"]
        self.assertTrue(c["enabled"] and c["engines"]["rtk"]["enabled"] and c["rtkConfig"]["enabled"])
        self.assertFalse(c["engines"]["caveman"]["enabled"] or c["cavemanConfig"]["enabled"])


if __name__ == "__main__":
    unittest.main()
