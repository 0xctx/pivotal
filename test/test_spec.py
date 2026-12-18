"""pivotal.toml: the templates load, and every refusal names its key."""

import tomllib
import unittest

from helpers import PINS, ROOT

from pivotal import spec


def doc(**jobs):
    return {"model": "groq/x", "review": "gemini/y", "jobs": jobs}


AGENT = {"agent": "omp", "issue": "pivotal", "writes": ["src/**"], "verify": "make test"}


class Spec(unittest.TestCase):
    def test_templates_load(self):
        for p in sorted((ROOT / "templates").glob("*/pivotal.toml")):
            with self.subTest(p.parent.name):
                sp = spec.load(p, PINS)
                self.assertTrue(sp["jobs"])

    def refused(self, d, word):
        with self.assertRaises(spec.SpecError) as e:
            spec.check(d, PINS)
        self.assertIn(word, str(e.exception))

    def test_defaults(self):
        sp = spec.check(doc(a=AGENT, s={"run": "true", "writes": ["out/**"]}), PINS)
        self.assertEqual(sp["jobs"]["a"]["model"], "groq/x")
        self.assertEqual(sp["jobs"]["s"]["net"], "none")
        self.assertEqual(sp["jobs"]["s"]["image"], PINS["box"]["image"])

    def test_refusals(self):
        self.refused(doc(a={**AGENT, "colour": 1}), "colour")
        self.refused(doc(a={**AGENT, "secrets": ["X_KEY"]}), "only for script")
        self.refused(doc(s={"run": "x", "writes": [".github/**"]}), "protected")
        self.refused(doc(s={"run": "x", "writes": ["**"]}), "protected")
        self.refused(doc(s={"run": "x", "writes": ["../x"]}), "safe")
        self.refused(doc(s={"run": "x", "image": "python:3.12"}), "image")
        self.refused(doc(s={"run": "x", "emits": "q"}), "no job takes")
        self.refused(doc(a={k: v for k, v in AGENT.items() if k != "verify"}), "verify")
        self.refused(doc(a={**AGENT, "auto": {"paths": [".github/**"]}}), "protected")
        self.refused(doc(s={"run": "x", "every": "5s"}), "every")
        self.refused({**doc(s={"run": "x"}), "extra": 1}, "extra")
        self.refused(doc(a={**AGENT, "mcp": [{"name": "k", "command": ["x"], "secret": "S"}]}), "no secret")
        self.refused(doc(s={"run": "x", "after": "nope"}), "nope")

    def test_after_cycles_and_names(self):
        self.refused(doc(s={"run": "x", "after": "s"}), "cycle")
        self.refused(doc(a={"run": "x", "after": "b"}, b={"run": "x", "after": "a"}), "cycle")
        self.refused(doc(a={**AGENT, "after": "s"}, s={"run": "x"}), "goal")
        spec.check(doc(a={**AGENT, "goal": "g.md", "after": "s"}, s={"run": "x"}, t={"run": "x", "after": "s"}), PINS)

    def test_after_takes_several_jobs_and_is_always_a_list(self):
        sp = spec.check(doc(s={"run": "x"}, d={"run": "x"}, site={"run": "x", "after": ["s", "d"]},
                            one={"run": "x", "after": "s"}), PINS)
        self.assertEqual((sp["jobs"]["site"]["after"], sp["jobs"]["one"]["after"], sp["jobs"]["s"]["after"]),
                         (["s", "d"], ["s"], []))
        self.refused(doc(s={"run": "x"}, t={"run": "x", "after": ["s", "nope"]}), "nope")
        self.refused(doc(a={"run": "x", "after": ["b"]}, b={"run": "x", "after": ["c", "a"]}, c={"run": "x"}), "cycle")
        self.refused(doc(s={"run": "x"}, t={"run": "x", "after": []}), "after")
        self.refused(doc(s={"run": "x"}, t={"run": "x", "after": ["s", "s"]}), "twice")

    def test_a_follow_up_runs_when_any_job_it_follows_was_ok(self):
        from pivotal import apply
        sp = spec.check(doc(s={"run": "x"}, d={"run": "x"}, site={"run": "x", "after": ["s", "d"]}), PINS)
        ap = apply.Apply.__new__(apply.Apply)
        ap.sp = sp
        for ok, want in (({"d"}, ["site"]), ({"s", "d"}, ["site"]), (set(), [])):
            ap.metas = [({"job": j}, {"status": "ok"}) for j in ok] + [({"job": "s"}, {"status": "failed"})] * (not ok)
            self.assertEqual(ap.after_jobs(), want, ok)

    def test_mcp_names_are_unique(self):
        url = {"name": "k", "url": "https://mcp.example.com/"}
        self.refused(doc(a={**AGENT, "mcp": [url, {**url, "url": "https://other.example.com/"}]}), "twice")

    def test_every_is_at_least_an_hour(self):
        self.refused(doc(s={"run": "x", "every": "30m"}), "docs/guide.md#schedule")
        self.refused(doc(s={"run": "x", "every": "90m"}), "at least 1h")
        self.assertEqual(spec.check(doc(s={"run": "x", "every": "1h"}), PINS)["jobs"]["s"]["every"], "1h")
        self.assertEqual(spec.check(doc(s={"run": "x", "every": "7d"}), PINS)["jobs"]["s"]["every"], "7d")

    def test_agent_may_propose_protected_paths(self):
        sp = spec.check(doc(a={**AGENT, "writes": ["**"]}), PINS)
        self.assertEqual(sp["jobs"]["a"]["writes"], ["**"])

    def test_match_and_protected(self):
        self.assertTrue(spec.match("kb/**", "kb/a/b.md"))
        self.assertTrue(spec.match("**", "a/b"))
        self.assertFalse(spec.match("kb/*", "kb/a/b.md"))
        self.assertTrue(spec.match("**/x.md", "x.md"))
        self.assertTrue(spec.protected(".GitHub/workflows/a.yml"))
        self.assertTrue(spec.protected("PIVOTAL.TOML"))
        self.assertFalse(spec.safe_path("a/../b"))
        self.assertFalse(spec.safe_path("a/.git/config"))
        self.assertTrue(spec.safe_path("docs/hello.md"))

    def test_keys_come_from_the_model_ids(self):
        doc = {"model": "coder", "review": "gemini/gemini-3.8-flash", "models": {
            "coder": ["groq/openai/gpt-oss-120b", "jina-ai/x"]}, "jobs": {
            "a": {"agent": "omp", "goal": "g.md", "writes": ["docs/**"], "verify": "true"},
            "s": {"run": "true", "net": "models", "model": "cerebras/llama"}}}
        sp = spec.check(doc, PINS)
        self.assertEqual(sp["router"]["keys"], ["CEREBRAS_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "JINA_AI_API_KEY"])
        self.assertEqual(sp["router"]["combos"]["coder"][0], "groq/openai/gpt-oss-120b")
        with self.assertRaises(spec.SpecError):
            spec.check({**doc, "models": {"coder": ["checker"]}}, PINS)  # a list holds model ids only

    def test_spec_doc_is_generated(self):
        from tools import gendocs
        self.assertEqual((ROOT / "docs" / "spec.md").read_text(), gendocs.spec_md(),
                         "docs/spec.md is stale: run python3 tools/gendocs.py")

    def test_models_doc_is_generated(self):
        from tools import gendocs
        self.assertEqual((ROOT / "docs" / "models.md").read_text(), gendocs.models_md(),
                         "docs/models.md is stale: run python3 tools/gendocs.py")
        self.assertEqual((ROOT / "docs" / "gpu.md").read_text(), gendocs.gpu_md(),
                         "docs/gpu.md is stale: run python3 tools/gendocs.py")

    def test_the_landing_wall_lists_every_template_from_the_registry(self):
        import json

        from tools import gendocs
        from tools.release import TEMPLATES
        self.assertEqual((ROOT / "dashboard" / "wall.json").read_text(), gendocs.wall_json(),
                         "run python3 tools/gendocs.py")
        wall = json.loads(gendocs.wall_json())
        self.assertEqual([t["repo"] for t in wall], [f"0xctx/{r}" for r in TEMPLATES.values()])
        for t in wall:
            self.assertTrue(t["title"] and t["pitch"], t["repo"])
            self.assertNotRegex(t["title"], r"<|\]\(", t["repo"])  # words, not an HTML comment or markup
            self.assertNotRegex(t["pitch"], r"<|\]\(", t["repo"])
            self.assertTrue(t["site"] == "" or t["site"] == f"https://0xctx.github.io/{t['repo'].split('/')[1]}/", t["repo"])
        self.assertFalse(list((ROOT / "templates").glob("*/assets/*.png")), "no screenshots in the repos: the sites are live")

    def test_every_template_names_only_listed_models(self):
        from pivotal import cli
        for toml in sorted((ROOT / "templates").glob("*/pivotal.toml")):
            with self.subTest(template=toml.parent.name):
                self.assertEqual(cli.unlisted_models(spec.check(tomllib.loads(toml.read_text()), PINS, toml.parent)), [])

    def test_check_warns_about_an_unlisted_model(self):
        from pivotal import cli
        sp = spec.check({"model": "groq/openai/gpt-oss-120b", "review": "groq/not-a-model", "models": {
            "a": ["gemini/gemini-3.8-flash", "aiml/gpt-5"]}, "jobs": {
            "x": {"agent": "omp", "model": "a", "writes": ["x/**"], "verify": "true", "issue": "x"}}}, PINS)
        self.assertEqual(cli.unlisted_models(sp), ["aiml/gpt-5", "groq/not-a-model"])  # an alias prefix reads no key

    def test_starter_parses_as_toml(self):
        tomllib.loads((ROOT / "templates" / "starter" / "pivotal.toml").read_text())


if __name__ == "__main__":
    unittest.main()


class McpHeaders(unittest.TestCase):
    """A remote MCP server's own auth headers, as an mcp.json would set them, filled by the gate from secrets."""

    URL = "https://mcp.example.com/mcp"

    def server(self, **kw):
        return {"name": "s", "url": self.URL, **kw}

    def test_headers_name_secrets_with_an_optional_prefix(self):
        s = self.server(headers={"X-API-Key": "SEARCH_KEY", "Authorization": "Token $GH_MCP_TOKEN"})
        sp = spec.check(doc(a={**AGENT, "mcp": [s]}), PINS)
        self.assertEqual(spec.mcp_headers(sp["jobs"]["a"]["mcp"][0]),
                         {"x-api-key": ("", "SEARCH_KEY"), "authorization": ("Token ", "GH_MCP_TOKEN")})
        self.assertEqual(spec.mcp_headers(self.server(secret="KB_TOKEN")), {"authorization": ("Bearer ", "KB_TOKEN")})
        from pivotal import run
        self.assertEqual(run.missing_secrets(sp["jobs"]["a"], sp, {"GROQ_API_KEY": "k", "SEARCH_KEY": "s"}), ["GH_MCP_TOKEN"])

    def test_a_header_never_holds_a_literal_or_a_header_the_gate_owns(self):
        bad = [({"X-API-Key": "sk-live-abc123"}, "secret"), ({"X-API-Key": "Bearer abc"}, "secret"),
               ({"X-API-Key": "$lower"}, "secret"), ({"Host": "$K_EY"}, "header"), ({"x-omniroute-x": "$KEY"}, "header"),
               ({"bad header": "$KEY"}, "header"), ({f"x-h{i}": "$KEY" for i in range(5)}, "at most"), ({}, "at most"),
               ({"X-Key": "Pre\nfix $KEY"}, "secret")]
        for headers, word in bad:
            with self.assertRaises(spec.SpecError, msg=headers) as e:
                spec.check(doc(a={**AGENT, "mcp": [self.server(headers=headers)]}), PINS)
            self.assertIn(word, str(e.exception))
        for s in (self.server(secret="K_EY", headers={"x-k": "$K_EY"}), {"name": "s", "npm": "x@1.0.0", "headers": {}}):
            with self.assertRaises(spec.SpecError):
                spec.check(doc(a={**AGENT, "mcp": [s]}), PINS)


GPU = {"model": "qwen4-35b-a3b", "hosts": ["kaggle", "modal"], "wait": "8m",
       "kaggle": {"kernel": "someone/pivotal-gpu", "url": "https://calm-otter-12.ngrok-free.app"},
       "modal": {"workspace": "someone"}}


def gpu_doc(gpu=None, coder=("gpu/qwen4-35b-a3b", "gemini/gemini-3.8-flash"), **extra):
    d = {"model": "coder", "review": "gemini/y", "models": {"coder": list(coder)},
         "jobs": {"fix": {**AGENT, "model": "coder"}}, **extra}
    if gpu is not False:
        d["gpu"] = dict(GPU, **(gpu or {}))
    return d


class Gpu(unittest.TestCase):
    def refused(self, d, word):
        with self.assertRaises(spec.SpecError) as e:
            spec.check(d, PINS)
        self.assertIn(word, str(e.exception))

    def test_gpu_loads_with_the_catalog_model_and_adds_the_modal_deploy_job(self):
        sp = spec.check(gpu_doc(), PINS)
        self.assertEqual(sp["gpu"]["model"], "qwen4-35b-a3b")
        self.assertEqual(sp["gpu"]["hosts"], ["kaggle", "modal"])
        self.assertEqual(sp["gpu"]["wait"], 480)
        self.assertNotIn("GPU_API_KEY", sp["router"]["keys"])  # gpu/ is no router provider key
        self.assertEqual(sp["router"]["keys"], ["GEMINI_API_KEY"])
        deploy = sp["jobs"]["gpu-deploy"]
        self.assertEqual(deploy["secrets"], ["MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"])
        self.assertTrue(deploy["builtin"])
        self.assertFalse(deploy.get("every") or deploy.get("issue") or deploy.get("writes"))
        self.assertNotIn("gpu-deploy", spec.check(gpu_doc({"hosts": ["kaggle"]}), PINS)["jobs"])
        self.assertIsNone(spec.check(gpu_doc(False, coder=("gemini/a",)), PINS)["gpu"])

    def test_every_catalog_model_can_be_chosen(self):
        for name in spec.gpu_catalog():
            with self.subTest(name):
                sp = spec.check(gpu_doc({"model": name}, coder=(f"gpu/{name}", "gemini/a")), PINS)
                self.assertEqual(sp["gpu"]["model"], name)

    def test_refusals(self):
        self.refused(gpu_doc({"model": "llama-9000"}), "gpu.model")
        self.refused(gpu_doc({"hosts": []}), "gpu.hosts")
        self.refused(gpu_doc({"hosts": ["modal", "modal"]}), "gpu.hosts")
        self.refused(gpu_doc({"hosts": ["runpod"]}), "gpu.hosts")
        self.refused(gpu_doc({"wait": "2h"}), "gpu.wait")
        self.refused(gpu_doc({"kaggle": {"kernel": "x", "url": "https://a.ngrok-free.app"}}), "gpu.kaggle.kernel")
        self.refused(gpu_doc({"kaggle": {"kernel": "someone/pivotal-gpu", "url": "http://a.example"}}), "gpu.kaggle.url")
        self.refused(gpu_doc({"kaggle": {"kernel": "someone/pivotal-gpu", "url": "https://a.app/x?y"}}), "gpu.kaggle.url")
        self.refused(gpu_doc({"modal": {"workspace": "No Spaces"}}), "gpu.modal.workspace")
        d = gpu_doc()
        del d["gpu"]["kaggle"]
        self.refused(d, "gpu.kaggle")
        self.refused(gpu_doc({"extra": 1}), "gpu")
        self.refused(gpu_doc(False), "add [gpu]")  # gpu/ named with no [gpu] table
        self.refused(gpu_doc(coder=("gpu/qwen4-35b-a3b",)), "after gpu/")  # nothing to fall back to
        self.refused(gpu_doc(coder=("gemini/a", "gpu/qwen4-35b-a3b")), "after gpu/")
        self.refused(gpu_doc(coder=("gpu/laguna-xs-2.1", "gemini/a")), "[gpu] serves")
        d = gpu_doc()
        d["jobs"]["fix"]["model"] = "gpu/qwen4-35b-a3b"
        self.refused(d, "a [models] list")
        d = gpu_doc()
        d["jobs"]["gpu-deploy"] = {"run": "true"}
        self.refused(d, "gpu-deploy")
        self.refused(gpu_doc({"model": 5}), "gpu.model")

    def test_no_job_may_name_a_secret_only_the_engine_holds(self):
        # CONTRIB_TOKEN writes to your repos, the Modal tokens deploy, the GPU secrets open your endpoint: no box,
        # gate route or MCP server may get them, whatever pivotal.toml asks for.
        for name in sorted(spec.HELD):
            with self.subTest(name):
                d = gpu_doc()
                d["jobs"]["x"] = {"run": "true", "secrets": [name]}
                self.refused(d, name)
                d = gpu_doc()
                d["jobs"]["fix"]["mcp"] = [{"name": "m", "url": "https://mcp.example.com/x", "secret": name}]
                self.refused(d, name)
                d = gpu_doc()
                d["jobs"]["fix"]["mcp"] = [{"name": "m", "url": "https://mcp.example.com/x", "headers": {"x-key": name}}]
                self.refused(d, name)
        self.assertEqual(spec.check(gpu_doc({"hosts": ["modal"]}), PINS)["jobs"]["gpu-deploy"]["secrets"],
                         ["MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"])

    def test_gpu_models_have_a_known_maker_so_cross_review_works(self):
        for name in spec.gpu_catalog():
            with self.subTest(name):
                self.assertIsNotNone(spec.maker(f"gpu/{name}"))


class GpuCatalog(unittest.TestCase):
    ENTRY = {"repo": "ggml-org/gpt-oss-20b-GGUF", "revision": "a" * 40, "tier": "official", "labels": [],
             "hosts": {"kaggle": {"files": [{"path": "m.gguf", "size": 10, "sha256": "b" * 64}], "ctx": 32768,
                                  "flags": ["-ctk", "q8_0", "--split-mode", "layer"]}}}

    def load(self, entry):
        import json
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        (d / "models.json").write_text(json.dumps({"models": {"my-model": entry}}))
        (d / "pivotal.toml").write_text(
            'version = 1\nmodel = "coder"\nreview = "gemini/y"\n[models]\ncoder = ["gpu/my-model", "gemini/a"]\n'
            '[gpu]\nmodel = "my-model"\nhosts = ["kaggle"]\ncatalog = "models.json"\n'
            '[gpu.kaggle]\nkernel = "someone/pivotal-gpu"\nurl = "https://a.ngrok-free.app"\n'
            '[jobs.x]\nrun = "true"\nnet = "models"\n')
        return spec.load(d / "pivotal.toml", PINS)

    def test_a_bad_entry_says_what_is_wrong_and_never_crashes(self):
        import copy
        e = copy.deepcopy(self.ENTRY)
        e["zz"] = 1
        with self.assertRaises(spec.SpecError) as c:
            self.load(e)
        self.assertIn("'zz'", str(c.exception))
        e = copy.deepcopy(self.ENTRY)
        e["hosts"]["kaggle"] = 5
        with self.assertRaises(spec.SpecError):
            self.load(e)

    def test_every_entry_in_a_repo_catalog_is_checked_not_only_the_served_one(self):
        # the lab's notebook serves any entry of the catalog, so an unchecked one would reach llama-server
        import json
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp())
        bad = {**self.ENTRY, "revision": "main"}
        (d / "models.json").write_text(json.dumps({"models": {"my-model": self.ENTRY, "other": bad}}))
        (d / "pivotal.toml").write_text(
            'version = 1\nmodel = "coder"\nreview = "gemini/y"\n[models]\ncoder = ["gpu/my-model", "gemini/a"]\n'
            '[gpu]\nmodel = "my-model"\nhosts = ["kaggle"]\ncatalog = "models.json"\n'
            '[gpu.kaggle]\nkernel = "someone/pivotal-gpu"\nurl = "https://a.ngrok-free.app"\n'
            '[jobs.x]\nrun = "true"\nnet = "models"\n')
        with self.assertRaises(spec.SpecError) as c:
            spec.load(d / "pivotal.toml", PINS)
        self.assertIn("other", str(c.exception))

    def test_a_repo_catalog_serves_its_own_checked_models(self):
        sp = self.load(self.ENTRY)
        self.assertEqual(sp["gpu"]["entry"]["revision"], "a" * 40)
        self.assertEqual(sp["gpu"]["entry"]["hosts"]["kaggle"]["flags"], ["-ctk", "q8_0", "--split-mode", "layer"])

    def test_a_repo_catalog_entry_outside_the_schema_is_refused(self):
        import copy
        bad = []
        for change in (
                lambda e: e.update(revision="main"),
                lambda e: e.update(repo="../x"),
                lambda e: e["hosts"]["kaggle"]["files"][0].update(path="../../etc/passwd.gguf"),
                lambda e: e["hosts"]["kaggle"]["files"][0].update(path="model.bin"),
                lambda e: e["hosts"]["kaggle"]["files"][0].update(sha256="x"),
                lambda e: e["hosts"]["kaggle"].update(flags=["--log-file", "/tmp/x"]),
                lambda e: e["hosts"]["kaggle"].update(flags=["--slot-save-path", "/x"]),
                lambda e: e["hosts"]["kaggle"].update(flags=["-ctk", "q8_0; rm"]),
                lambda e: e["hosts"]["kaggle"].update(flags=["-ctk"]),
                lambda e: e["hosts"].update(runpod={}),
                lambda e: e.update(code="print(1)"),
        ):
            e = copy.deepcopy(self.ENTRY)
            change(e)
            with self.assertRaises(spec.SpecError):
                self.load(e)
            bad.append(1)
        self.assertEqual(len(bad), 11)

    def test_the_engine_catalog_passes_the_same_check(self):
        for name, e in spec.gpu_catalog().items():
            with self.subTest(name):
                spec.gpu_entry(name, e, "data/gpu-models.json")
