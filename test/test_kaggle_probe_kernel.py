"""The probe kernel: spikes/kaggle_probe_kernel.py (the folder, apply) and kaggle/probe_kernel.py (what Kaggle runs).

Offline. Nothing here reaches Kaggle, GitHub, Hugging Face or a model: the downloads are a fake opener over bytes, the build and the
probe are a fake ``run`` that writes the files a real one would, and the catalog and pins are copies in a temporary folder. The
real probe source is bundled and imported (``probe --help``), so a bundle that does not import is red here, not on Kaggle.
"""

import ast
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "spikes"))
sys.path.insert(0, str(ROOT / "kaggle"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kaggle_probe_kernel as gen  # noqa: E402
import probe_fixture  # noqa: E402
import probes  # noqa: E402


def load_driver():
    """kaggle/probe_kernel.py as a module, as Kaggle runs it. Importing it runs nothing: main runs under __main__ only."""
    spec = importlib.util.spec_from_file_location("probe_kernel_under_test", ROOT / "kaggle" / "probe_kernel.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


driver = load_driver()
REVISION = "b" * 40  # a stand-in revision: the shipped pins hold none for the probe candidates
CANDIDATE_BYTES = 1024  # the fixture catalog's size for P1: the real file is 7.6 GB, so the tests use a small one
CAND_FILE = "Ternary-Bonsai-2-27B-Q2_0.gguf"
GGUF = b"GGUF" + bytes(CANDIDATE_BYTES - 4)
KERNEL_RUN_ID = "pk-p1-20261130000000-abcd1234"
ARCHIVE_TOP = f"llama.cpp-{probe_fixture.PINNED_COMMIT}"
SECRET_NAMES = ("KAGGLE_KEY", "KAGGLE_API_TOKEN", "GITHUB_TOKEN", "GH_TOKEN", "NGROK_AUTHTOKEN", "HF_TOKEN")


def make_archive(members):
    """A gzip tar with the given members: (name, bytes) for a file, (name, None) for a directory, (name, "link") for a symlink."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, body in members:
            info = tarfile.TarInfo(name)
            if body is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif body == "link":
                info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tar.addfile(info)
            else:
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


ARCHIVE = make_archive([(ARCHIVE_TOP, None), (f"{ARCHIVE_TOP}/CMakeLists.txt", b"project(llama)\n")])


def complete_p1(run_id=KERNEL_RUN_ID, **changes):
    """A complete probe result for P1 that the catalog accepts: its model, quant, shape and the pinned commit."""
    result = probe_fixture.complete_result(candidate_id="P1", run_id=run_id, model_id="bonsai-2-27b",
                                           model=f"prism-ml/Ternary-Bonsai-2-27B-gguf/{CAND_FILE}", quant="Q2_0",
                                           shape="single", gpus=1)
    result.update(changes)
    return result


class FakeOpen:
    """urlopen's stand-in: a URL in ``routes`` answers with its bytes; any other URL is a failed download."""

    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        if url not in self.routes:
            raise OSError(f"no route for {url}")
        return io.BytesIO(self.routes[url])


class FakeRun:
    """subprocess.run's stand-in. cmake writes the binary a real build would; the probe writes the result it is given."""

    def __init__(self, probe_rc=0, result=None, write_result=True):
        self.calls, self.probe_rc, self.result, self.write_result = [], probe_rc, result, write_result

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if argv[0] == "cmake":
            if "--build" in argv:
                binary = pathlib.Path(argv[argv.index("--build") + 1]) / "bin" / "llama-server"
                binary.parent.mkdir(parents=True, exist_ok=True)
                binary.write_text("#!/bin/sh\n", encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0)
        out = pathlib.Path(argv[argv.index("--out") + 1])
        if self.write_result:
            out.write_text(json.dumps(self.result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, self.probe_rc)

    def probe_calls(self):
        return [argv for argv, _ in self.calls if argv[0] != "cmake"]


class Inputs(unittest.TestCase):
    """A temporary catalog and pins: P1's revision set, the pinned archive's sha256 that ARCHIVE has, and P1 small."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="probe-kernel-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        catalog = json.loads((ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        for row in catalog["probe_candidates"]:
            if row["candidate"] == "P1":
                row["bytes"] = CANDIDATE_BYTES
        pins = json.loads((ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        pins["model_revisions"]["bonsai-2-27b"] = REVISION
        pins["llama_cpp"]["sha256"] = hashlib.sha256(ARCHIVE).hexdigest()
        self.catalog_path, self.pins_path = self.dir / "catalog.json", self.dir / "pins.json"
        self.catalog_path.write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
        self.pins_path.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")
        self.catalog, self.pins = catalog, pins

    def generate(self, out, name="P1", user="kaggle-user", **kw):
        argv = [name, "--out", str(out), "--catalog", str(self.catalog_path), "--pins", str(self.pins_path)]
        if user is not None:
            argv += ["--user", user]
        return self.run_quiet(argv, **kw)

    def run_quiet(self, argv, environ=None, now=0, token="abcd1234"):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = gen.main(argv, environ=environ if environ is not None else {}, now=now, token=token)
        self.stdout, self.stderr = out.getvalue(), err.getvalue()
        return code

    def spec(self, **changes):
        """The spec the generator writes for P1, with the fixture's pins and catalog, then changed as a test needs."""
        bundle = gen.bundle_files()
        bundle["kaggle/catalog.json"] = self.catalog_path.read_text(encoding="utf-8")
        bundle["kaggle/pins.json"] = self.pins_path.read_text(encoding="utf-8")
        spec = gen.build_spec(self.catalog, self.pins, "P1", KERNEL_RUN_ID, bundle)
        spec.update(changes)
        return spec

    def opener(self, spec=None, gguf=GGUF, archive=ARCHIVE):
        spec = spec or self.spec()
        return FakeOpen({
            gen_url("archive", spec): archive,
            gen_url("gguf", spec): gguf,
        })


def gen_url(kind, spec):
    if kind == "archive":
        return driver.ARCHIVE_URL.format(commit=spec["llama"]["commit"])
    cand = spec["candidate"]
    return driver.GGUF_URL.format(repo="/".join(cand["model"].split("/")[:2]), revision=spec["revision"],
                                  path="/".join(cand["model"].split("/")[2:]))


class FolderTest(Inputs):
    def test_the_folder_is_a_private_gpu_script_kernel_with_internet_and_two_files(self):  # mutant: a public or CPU kernel is red
        folder = self.dir / "kernel-P1"
        self.assertEqual(self.generate(folder), 0, self.stderr)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["kernel-metadata.json", "probe.py"])
        meta = json.loads((folder / "kernel-metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["id"], "kaggle-user/pivotal-probe-p1")
        self.assertEqual((meta["code_file"], meta["language"], meta["kernel_type"]), ("probe.py", "python", "script"))
        self.assertEqual((meta["is_private"], meta["enable_gpu"], meta["enable_internet"]), (True, True, True))
        self.assertEqual(meta["machine_shape"], gen.MACHINE_SHAPE)
        self.assertEqual(meta["machine_shape"], "NvidiaTeslaT4x2")
        for key in ("dataset_sources", "competition_sources", "kernel_sources", "model_sources"):
            self.assertEqual(meta[key], [], key)

    def test_the_code_file_holds_one_spec_that_is_the_candidate_and_passes_the_kernel_check(self):  # mutant: a stale spec is red
        folder = self.dir / "kernel-P1"
        self.assertEqual(self.generate(folder), 0, self.stderr)
        loader = importlib.util.spec_from_file_location("generated_probe", folder / "probe.py")
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)  # runs the module's top level only: its main is under __main__
        spec = module.SPEC
        self.assertEqual(spec["candidate"]["candidate"], "P1")
        self.assertEqual(spec["revision"], REVISION)
        self.assertEqual(spec["run_id"][:5], "pk-p1")
        self.assertIsNone(driver.check_spec(spec))
        self.assertNotIn("SPEC = None", (folder / "probe.py").read_text(encoding="utf-8"))

    def test_the_bundle_is_the_probe_and_its_imports_at_the_repo_paths_and_they_import(self):  # mutant: a missing module is red
        spec = self.spec()
        for rel in ("spikes/kaggle_probe.py", "kaggle/probes.py", "kaggle/lifecycle.py", "engine/review.py", "engine/plan.py",
                    "engine/prompts/review.md", "gh-piv/piv/init.py", "kaggle/catalog.json", "kaggle/pins.json",
                    "engine/doors.json"):  # init and route read the door table when they load: the bundle carries it
            with self.subTest(rel=rel):
                self.assertIn(rel, spec["bundle"])
        where = self.dir / "bundle"
        driver.write_bundle(spec["bundle"], where)
        # The probe's own --help runs its module-level imports: the bundle's imports resolve from the bundle alone (-I).
        done = subprocess.run([sys.executable, "-I", str(where / "spikes" / "kaggle_probe.py"), "probe", "--help"],
                              capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("--candidate", done.stdout)

    def test_the_bundle_takes_the_catalog_and_pins_it_was_given_not_the_repo_copies(self):  # mutant: the repo copy is bundled is red
        folder = self.dir / "kernel-P1"
        self.assertEqual(self.generate(folder), 0, self.stderr)
        loader = importlib.util.spec_from_file_location("generated_probe", folder / "probe.py")
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
        self.assertEqual(json.loads(module.SPEC["bundle"]["kaggle/catalog.json"]), self.catalog)
        self.assertEqual(json.loads(module.SPEC["bundle"]["kaggle/pins.json"]), self.pins)


class GeneratorRefusalTest(Inputs):
    def assert_refused(self, out, message, name="P1"):
        self.assertEqual(self.run_quiet([name, "--out", str(out), "--catalog", str(self.catalog_path),
                                         "--pins", str(self.pins_path), "--user", "kaggle-user"]), 2)
        self.assertIn(message, self.stderr)
        self.assertFalse(out.exists(), "a refused generation must write nothing")

    def test_a_null_model_revision_is_refused_and_nothing_is_written(self):  # mutant: a null revision is written is red
        self.pins["model_revisions"]["bonsai-2-27b"] = None
        self.pins_path.write_text(json.dumps(self.pins), encoding="utf-8")
        self.assert_refused(self.dir / "k", "model_revisions.bonsai-2-27b is null")

    def test_a_copy_of_the_shipped_pins_with_p1_null_refuses_p1_and_writes_nothing(self):  # mutant: a default revision is invented is red
        pins = json.loads((gen.ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        pins["model_revisions"]["bonsai-2-27b"] = None
        null_pins = self.dir / "pins-p1-null.json"
        null_pins.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")
        out = self.dir / "shipped-null"
        with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()):
            code = gen.main(["P1", "--out", str(out), "--user", "kaggle-user", "--pins", str(null_pins)],
                            environ={}, now=0, token="abcd1234")
        self.assertEqual(code, 2)
        self.assertIn("model_revisions.bonsai-2-27b is null", err.getvalue())
        self.assertFalse(out.exists(), "a refused generation must write nothing")

    def test_the_shipped_pins_let_p1_be_written_at_the_probe_read_commit(self):  # mutant: a shipped pin that is not the probe-read commit is red
        shipped = json.loads((gen.ROOT / "kaggle" / "pins.json").read_text(encoding="utf-8"))
        catalog = json.loads((gen.ROOT / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        p1 = next(row for row in catalog["probe_candidates"] if row["candidate"] == "P1")
        read_commit = shipped["model_revisions"]["bonsai-2-27b"]
        self.assertEqual(read_commit, p1["revision_seen"]["sha"], "the shipped pin is the commit the probe read on Hugging Face")
        out = self.dir / "shipped"
        stdout = io.StringIO()
        with redirect_stderr(io.StringIO()) as err, redirect_stdout(stdout):
            code = gen.main(["P1", "--out", str(out), "--user", "kaggle-user", "--pins", str(gen.ROOT / "kaggle" / "pins.json")],
                            environ={}, now=0, token="abcd1234")
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("written for P1", stdout.getvalue())
        self.assertIn("nothing was pushed or run", stdout.getvalue())
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["kernel-metadata.json", "probe.py"])
        loader = importlib.util.spec_from_file_location("generated_shipped_probe", out / "probe.py")
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
        self.assertEqual(module.SPEC["revision"], read_commit)

    def test_a_malformed_revision_is_refused(self):  # mutant: a short revision is accepted is red
        self.pins["model_revisions"]["bonsai-2-27b"] = "main"
        self.pins_path.write_text(json.dumps(self.pins), encoding="utf-8")
        self.assert_refused(self.dir / "k", "is not a 40-character commit")

    def test_an_unknown_candidate_is_refused_before_anything_is_written(self):  # mutant: an unknown name is accepted is red
        self.assert_refused(self.dir / "k", "P9 is not one probe candidate", name="P9")

    def test_a_missing_username_is_refused_and_no_environment_key_is_read_for_anything_else(self):  # mutant: a default user is red
        self.assertEqual(self.run_quiet(["P1", "--out", str(self.dir / "k"), "--catalog", str(self.catalog_path),
                                         "--pins", str(self.pins_path)], environ={"KAGGLE_KEY": "must-not-be-read"}), 2)
        self.assertIn("username is missing", self.stderr)
        self.assertNotIn("must-not-be-read", self.stderr)
        self.assertFalse((self.dir / "k").exists())

    def test_the_username_comes_from_kaggle_username_when_no_flag_is_given(self):  # mutant: the env is ignored is red
        folder = self.dir / "env-user"
        self.assertEqual(self.run_quiet(["P1", "--out", str(folder), "--catalog", str(self.catalog_path),
                                         "--pins", str(self.pins_path)], environ={"KAGGLE_USERNAME": "envuser"}), 0, self.stderr)
        meta = json.loads((folder / "kernel-metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["id"], "envuser/pivotal-probe-p1")

    def test_a_malformed_username_is_refused(self):  # mutant: a username with a slash reaches the metadata is red
        self.assertEqual(self.run_quiet(["P1", "--out", str(self.dir / "k"), "--catalog", str(self.catalog_path),
                                         "--pins", str(self.pins_path), "--user", "a/b"]), 2)
        self.assertFalse((self.dir / "k").exists())

    def test_a_folder_that_is_not_empty_is_refused_and_left_alone(self):  # mutant: the folder is overwritten is red
        folder = self.dir / "busy"
        folder.mkdir()
        (folder / "keep.txt").write_text("mine", encoding="utf-8")
        self.assertEqual(self.run_quiet(["P1", "--out", str(folder), "--catalog", str(self.catalog_path),
                                         "--pins", str(self.pins_path), "--user", "kaggle-user"]), 2)
        self.assertIn("is not an empty folder", self.stderr)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["keep.txt"])

    def test_an_empty_folder_is_accepted(self):  # mutant: an existing empty folder is refused is red
        folder = self.dir / "empty"
        folder.mkdir()
        self.assertEqual(self.generate(folder), 0, self.stderr)

    def test_the_run_id_is_pk_candidate_utc_time_and_a_token(self):  # mutant: the id is not the one the result carries is red
        self.assertEqual(gen.make_run_id("P1", now=0, token="abcd1234"), "pk-p1-19700101000000-abcd1234")
        self.assertIsNotNone(driver.RUN_ID.fullmatch(gen.make_run_id("P6", now=1800000000, token="ff00ff00")))


class KernelRefusalTest(Inputs):
    """The kernel refuses before any download. ``open_url`` counts every request: a refusal must show zero."""

    def kernel(self, spec, opener=None, run=None, environ=None):
        opener = opener or self.opener(spec)
        run = run or FakeRun(result=complete_p1())
        out = self.dir / "out"
        out.mkdir(exist_ok=True)
        err, out_text = io.StringIO(), io.StringIO()
        with redirect_stdout(out_text), redirect_stderr(err):
            code = driver.main(spec, open_url=opener, run=run, environ=environ or {"PATH": os.environ.get("PATH", "")},
                               out_dir=out)
        self.stderr, self.stdout = err.getvalue(), out_text.getvalue()
        return code, opener, run

    def test_a_null_revision_in_the_kernel_is_refused_before_any_download(self):  # mutant: the download runs first is red
        spec = self.spec()
        spec["revision"] = None
        code, opener, run = self.kernel(spec)
        self.assertEqual(code, 2)
        self.assertIn("is null in kaggle/pins.json", self.stderr)
        self.assertEqual(opener.urls, [])
        self.assertEqual(run.calls, [])

    def test_a_spec_without_a_kernel_is_refused(self):  # mutant: SPEC = None runs anyway is red
        code, opener, _ = self.kernel(None)
        self.assertEqual(code, 2)
        self.assertIn("the kernel has no spec", self.stderr)
        self.assertEqual(opener.urls, [])

    def test_a_catalog_that_disagrees_with_the_spec_is_refused_before_any_download(self):  # mutant: the size is not compared is red
        spec = self.spec()
        spec["candidate"]["bytes"] = CANDIDATE_BYTES + 1
        code, opener, _ = self.kernel(spec)
        self.assertEqual(code, 2)
        self.assertIn("the spec's bytes is not the catalog's", self.stderr)
        self.assertEqual(opener.urls, [])

    def test_a_bundle_that_names_a_file_outside_the_repo_is_refused(self):  # mutant: a path escape is written is red
        for rel in ("../escape.py", "/etc/x.py", "spikes/../../x.py", "spikes\\x.py", "other/x.py"):
            with self.subTest(rel=rel):
                spec = self.spec()
                spec["bundle"][rel] = "print('no')\n"
                code, opener, _ = self.kernel(spec)
                self.assertEqual(code, 2)
                self.assertIn("outside the bundle", self.stderr)
                self.assertEqual(opener.urls, [])

    def test_a_bundle_missing_a_file_the_probe_imports_is_refused(self):  # mutant: the required list is not checked is red
        spec = self.spec()
        del spec["bundle"]["engine/review.py"]
        code, opener, _ = self.kernel(spec)
        self.assertEqual(code, 2)
        self.assertIn("missing a file the probe imports", self.stderr)

    def test_a_llama_archive_with_the_wrong_sha256_is_refused_before_it_is_built(self):  # mutant: the sha is not compared is red
        spec = self.spec()
        spec["llama"]["sha256"] = "0" * 64
        code, opener, run = self.kernel(spec)
        self.assertEqual(code, 2)
        self.assertIn("does not match its pinned sha256", self.stderr)
        self.assertEqual(run.calls, [])
        self.assertEqual(len(opener.urls), 1)

    def test_a_gguf_of_the_wrong_size_is_refused_and_the_probe_does_not_run(self):  # mutant: the size is not checked is red
        code, opener, run = self.kernel(self.spec(), opener=self.opener(gguf=GGUF + b"x"))
        self.assertEqual(code, 2)
        self.assertIn("catalog's", self.stderr)  # too long: refused as it passes the catalog's size
        self.assertEqual(run.probe_calls(), [])

    def test_a_gguf_that_is_too_short_is_refused(self):  # mutant: a short file is accepted is red
        code, _, run = self.kernel(self.spec(), opener=self.opener(gguf=GGUF[:-1]))
        self.assertEqual(code, 2)
        self.assertIn("the catalog says", self.stderr)
        self.assertEqual(run.probe_calls(), [])

    def test_the_download_requests_carry_no_token_and_name_the_pinned_revision(self):  # mutant: a token or a moving revision is red
        spec = self.spec()
        opener = self.opener(spec)
        code, opener, _ = self.kernel(spec, opener=opener)
        self.assertEqual(code, 0, self.stderr)
        self.assertEqual(opener.urls[0], f"https://github.com/ggml-org/llama.cpp/archive/{probe_fixture.PINNED_COMMIT}.tar.gz")
        self.assertIn(f"/resolve/{REVISION}/{CAND_FILE}", opener.urls[1])
        self.assertIn("huggingface.co/prism-ml/Ternary-Bonsai-2-27B-gguf/", opener.urls[1])
        for url in opener.urls:
            self.assertNotIn("token", url.lower())


class KernelRunTest(Inputs):
    def kernel(self, run, spec=None):
        spec = spec or self.spec()
        opener = self.opener(spec)
        out_dir = self.dir / "out"
        out_dir.mkdir()
        out_text, err = io.StringIO(), io.StringIO()
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": "/kernel-home", "LANG": "C.UTF-8"}
        environ.update({name: "must-not-reach-the-probe" for name in SECRET_NAMES})
        with redirect_stdout(out_text), redirect_stderr(err):
            code = driver.main(spec, open_url=opener, run=run, environ=environ, out_dir=out_dir)
        self.stdout, self.stderr = out_text.getvalue(), err.getvalue()
        return code, out_dir, environ

    def test_a_complete_probe_prints_the_result_between_the_markers_and_keeps_it(self):  # mutant: the markers or the output are red
        run = FakeRun(probe_rc=0, result=complete_p1())
        code, out_dir, _ = self.kernel(run)
        self.assertEqual(code, 0, self.stderr)
        lines = self.stdout.splitlines()
        self.assertEqual(lines[0], driver.BEGIN)
        self.assertEqual(lines[-1], driver.END)
        block = json.loads("\n".join(lines[1:-1]))
        self.assertEqual(block, complete_p1())
        self.assertEqual(json.loads((out_dir / "result.json").read_text(encoding="utf-8")), complete_p1())

    def test_the_probe_is_run_with_its_candidate_and_run_id_and_the_bundled_pins(self):  # mutant: the wrong candidate is red
        run = FakeRun(probe_rc=0, result=complete_p1())
        code, _, _ = self.kernel(run)
        self.assertEqual(code, 0, self.stderr)
        (argv,) = run.probe_calls()
        self.assertEqual(argv[1], "-I")
        self.assertEqual(argv[argv.index("--candidate") + 1], "P1")
        self.assertEqual(argv[argv.index("--run-id") + 1], KERNEL_RUN_ID)
        self.assertTrue(argv[argv.index("--catalog") + 1].endswith(os.path.join("kaggle", "catalog.json")))
        self.assertTrue(argv[argv.index("--pins") + 1].endswith(os.path.join("kaggle", "pins.json")))

    def test_the_cmake_build_names_the_pinned_build_and_commit_because_an_archive_has_no_git(self):  # mutant: no build info is red
        run = FakeRun(probe_rc=0, result=complete_p1())
        code, _, _ = self.kernel(run)
        self.assertEqual(code, 0, self.stderr)
        configure = [argv for argv, _ in run.calls if argv[0] == "cmake" and "--build" not in argv][0]
        self.assertIn("-DLLAMA_BUILD_NUMBER=11960", configure)
        self.assertIn(f"-DLLAMA_BUILD_COMMIT={probe_fixture.PINNED_COMMIT}", configure)
        self.assertIn("-DGGML_CUDA=ON", configure)

    def test_the_kernel_configure_passes_every_flag_the_serve_notebook_configures_with(self):  # mutant: a dropped serve flag is red
        run = FakeRun(probe_rc=0, result=complete_p1())
        code, _, _ = self.kernel(run)
        self.assertEqual(code, 0, self.stderr)
        configure = [argv for argv, _ in run.calls if argv[0] == "cmake" and "--build" not in argv][0]
        self.assertEqual([flag for flag in serve_configure_flags() if flag not in configure], [])

    def test_no_secret_reaches_the_build_or_the_probe(self):  # mutant: the environment is passed whole is red
        run = FakeRun(probe_rc=0, result=complete_p1())
        code, _, environ = self.kernel(run)
        self.assertEqual(code, 0, self.stderr)
        for argv, kwargs in run.calls:
            with self.subTest(argv=argv[0]):
                passed = kwargs["env"]
                self.assertEqual(set(passed) - set(driver.ENV_KEEP), set())
                self.assertNotIn("must-not-reach-the-probe", json.dumps(passed))
                for name in SECRET_NAMES:
                    self.assertNotIn(name, passed)
        self.assertIn("KAGGLE_KEY", environ)  # the kernel had it; it did not pass it on

    def test_a_failed_probe_prints_its_failed_result_and_exits_1(self):  # mutant: a failed probe exits 0 is red
        failed = {"schema": 1, "status": "failed", "candidate": "P1", "failed_step": "tok_s", "reason": "x"}
        code, _, _ = self.kernel(FakeRun(probe_rc=1, result=failed))
        self.assertEqual(code, 1)
        self.assertIn(driver.BEGIN, self.stdout)
        self.assertIn('"failed_step": "tok_s"', self.stdout)

    def test_a_probe_that_writes_no_result_exits_2_and_prints_no_block(self):  # mutant: a missing result is success is red
        code, _, _ = self.kernel(FakeRun(probe_rc=2, write_result=False))
        self.assertEqual(code, 2)
        self.assertNotIn(driver.BEGIN, self.stdout)
        self.assertIn("the probe wrote no result", self.stderr)

    def test_the_child_environment_is_the_fixed_list_and_nothing_else(self):  # mutant: a new variable is passed is red
        self.assertEqual(driver.clean_env({"PATH": "/bin", "KAGGLE_KEY": "k", "CUDA_HOME": "/usr/local/cuda", "EXTRA": "x"}),
                         {"PATH": "/bin", "CUDA_HOME": "/usr/local/cuda"})

    def test_the_markers_are_the_ones_the_generator_reads_back(self):  # mutant: the two sides name different markers is red
        self.assertEqual((driver.BEGIN, driver.END), (gen.BEGIN, gen.END))


def serve_configure_flags():
    """The -D flags of the serve notebook's cmake configure, read from the code cells of kaggle/serve.ipynb.tmpl.

    The template is the one place they are written, so the test reads them there: the configure is the list literal that
    starts with "cmake" and carries "-S". The cells parse as Python (the placeholders are bare names), so the list is found by
    its AST and a flag cannot hide in a comment or a string elsewhere."""
    nb = json.loads((ROOT / "kaggle" / "serve.ipynb.tmpl").read_text(encoding="utf-8"))
    configures = []
    for cell in nb["cells"]:
        if cell["cell_type"] != "code":
            continue
        for node in ast.walk(ast.parse("".join(cell["source"]))):
            if not isinstance(node, ast.List) or not node.elts:
                continue
            words = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if words[:1] == ["cmake"] and "-S" in words:
                configures.append(words)
    if len(configures) != 1:
        raise AssertionError(f"expected one cmake configure in the serve template, found {len(configures)}")
    return [word for word in configures[0] if word.startswith("-D")]


class ServeFlagsTest(unittest.TestCase):
    def test_every_cmake_flag_the_serve_notebook_configures_with_is_one_the_kernel_passes(self):  # mutant: a dropped flag is red
        serve = serve_configure_flags()
        self.assertIn("-DLLAMA_BUILD_UI=OFF", serve)  # the parse found the configure: the web-UI flags are in it
        self.assertIn("-DLLAMA_USE_PREBUILT_UI=OFF", serve)
        self.assertEqual([flag for flag in serve if flag not in driver.CMAKE_FLAGS], [])


class UnpackTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="probe-kernel-unpack-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_an_archive_unpacks_under_its_one_top_directory(self):  # mutant: the top directory is not returned is red
        top = driver.unpack(ARCHIVE, self.dir / "llama")
        self.assertEqual(top.name, ARCHIVE_TOP)
        self.assertEqual((top / "CMakeLists.txt").read_text(encoding="utf-8"), "project(llama)\n")

    def test_a_name_that_leaves_the_archive_is_refused_and_writes_nothing_outside(self):  # mutant: '..' is written is red
        for name in ("../escape", "/abs/escape", f"{ARCHIVE_TOP}/../../escape"):
            with self.subTest(name=name):
                data = make_archive([(name, b"x")])
                with self.assertRaises(driver.Refused):
                    driver.unpack(data, self.dir / "llama")
                self.assertFalse((self.dir / "escape").exists())

    def test_a_symlink_in_the_archive_is_refused(self):  # mutant: a link is unpacked is red
        data = make_archive([(ARCHIVE_TOP, None), (f"{ARCHIVE_TOP}/link", "link")])
        with self.assertRaisesRegex(driver.Refused, "link or a special file"):
            driver.unpack(data, self.dir / "llama")

    def test_two_top_directories_are_refused(self):  # mutant: the single top is not checked is red
        data = make_archive([("a/x", b"1"), ("b/y", b"2")])
        with self.assertRaisesRegex(driver.Refused, "single top directory"):
            driver.unpack(data, self.dir / "llama")

    def test_a_file_that_is_not_gzip_is_refused(self):  # mutant: the bytes are unpacked as they are is red
        with self.assertRaisesRegex(driver.Refused, "not a gzip tar"):
            driver.unpack(b"not an archive", self.dir / "llama")


class ApplyTest(Inputs):
    def write_result(self, result, name="result.json", text=None):
        path = self.dir / name
        path.write_text(text if text is not None else json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def apply(self, path):
        return self.run_quiet(["apply", str(path), "--catalog", str(self.catalog_path), "--pins", str(self.pins_path)])

    def test_apply_refuses_a_failed_result_and_writes_nothing(self):  # mutant: a failed result can mark a candidate measured is red
        failed = {k: v for k, v in complete_p1().items() if k not in {"tok_s", "prompt_tok_s", "prompt_tokens", "tool_call",
                                                                       "verdict_format", "build_test", "vram_gb_per_gpu",
                                                                       "time_to_healthy_s"}}
        failed.update(status="failed", failed_step="tok_s", reason="no tokens")
        before = self.catalog_path.read_bytes()
        self.assertEqual(self.apply(self.write_result(failed)), 2)
        self.assertIn("only a complete result can mark P1 measured", self.stderr)
        self.assertEqual(self.catalog_path.read_bytes(), before)

    def test_apply_accepts_a_complete_result_and_prints_the_edit_and_writes_nothing(self):  # mutant: apply writes or refuses is red
        before = hashlib.sha256(self.catalog_path.read_bytes()).hexdigest()
        self.assertEqual(self.apply(self.write_result(complete_p1())), 0, self.stderr)
        self.assertEqual(hashlib.sha256(self.catalog_path.read_bytes()).hexdigest(), before)
        self.assertIn("Nothing was written", self.stdout)
        self.assertIn(KERNEL_RUN_ID, self.stdout)
        self.assertIn("+++ b/kaggle/catalog.json", self.stdout)
        self.assertIn('+      "status": "measured"', self.stdout)

    def test_the_printed_edit_applies_and_the_catalog_then_holds_the_measured_candidate(self):  # mutant: the diff does not apply is red
        self.assertEqual(self.apply(self.write_result(complete_p1())), 0, self.stderr)
        target = self.dir / "applied"
        (target / "kaggle").mkdir(parents=True)
        shutil.copy(self.catalog_path, target / "kaggle" / "catalog.json")
        patch = self.dir / "edit.diff"
        patch.write_text(self.stdout[self.stdout.index("--- a/kaggle/catalog.json"):], encoding="utf-8")
        done = subprocess.run(["git", "apply", str(patch)], cwd=target, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        edited = json.loads((target / "kaggle" / "catalog.json").read_text(encoding="utf-8"))
        p1 = [row for row in edited["probe_candidates"] if row["candidate"] == "P1"][0]
        self.assertEqual((p1["status"], p1["kaggle_run_id"]), ("measured", KERNEL_RUN_ID))
        self.assertEqual(len(edited["probes"]), 1)
        self.assertEqual(probes.check_catalog(edited, self.pins), [])

    def test_apply_reads_the_block_between_the_markers_and_ignores_the_kernel_log(self):  # mutant: the markers are not read is red
        text = "kernel: starting\nprobe P1: complete\n" + driver.BEGIN + "\n" + json.dumps(complete_p1()) + "\n" + driver.END + "\n"
        self.assertEqual(self.apply(self.write_result(None, text=text)), 0, self.stderr)

    def test_apply_refuses_two_blocks_or_an_end_before_a_begin(self):  # mutant: the first block is taken is red
        block = driver.BEGIN + "\n" + json.dumps(complete_p1()) + "\n" + driver.END + "\n"
        self.assertEqual(self.apply(self.write_result(None, text=block + block)), 2)
        self.assertIn("exactly one BEGIN and one END", self.stderr)
        self.assertEqual(self.apply(self.write_result(None, text=driver.END + "\n" + driver.BEGIN + "\n{}\n")), 2)

    def test_apply_refuses_a_result_that_does_not_validate(self):  # mutant: a dropped field is accepted is red
        broken = complete_p1()
        del broken["tok_s"]
        self.assertEqual(self.apply(self.write_result(broken)), 2)
        self.assertIn("does not validate", self.stderr)
        self.assertIn("tok_s", self.stderr)

    def test_apply_refuses_a_result_for_an_unknown_candidate(self):  # mutant: an unknown name is accepted is red
        self.assertEqual(self.apply(self.write_result(complete_p1(candidate="P9"))), 2)
        self.assertIn("P9", self.stderr)

    def test_apply_refuses_a_result_from_another_llama_commit(self):  # mutant: the pinned commit is not compared is red
        self.assertEqual(self.apply(self.write_result(complete_p1(llama_cpp={"build": 11960, "commit": "c" * 40}))), 2)
        self.assertIn("other than the pinned one", self.stderr)

    def test_apply_refuses_a_result_whose_model_is_not_the_catalogs(self):  # mutant: a different model is accepted is red
        self.assertEqual(self.apply(self.write_result(complete_p1(model="other/repo/x.gguf"))), 2)
        self.assertIn("model is not P1's", self.stderr)

    def test_apply_refuses_a_candidate_that_is_already_measured(self):  # mutant: a second result overwrites the first is red
        [row for row in self.catalog["probe_candidates"] if row["candidate"] == "P1"][0].update(
            status="measured", kaggle_run_id="pk-p1-20261101000000-00000000")  # by name: P0, the control, is now first
        self.catalog_path.write_text(json.dumps(self.catalog, indent=2) + "\n", encoding="utf-8")
        self.assertEqual(self.apply(self.write_result(complete_p1())), 2)
        self.assertIn("already measured", self.stderr)

    def test_apply_refuses_a_symlink_a_directory_and_a_non_json_file(self):  # mutant: a link is followed is red
        link = self.dir / "link.json"
        os.symlink(self.write_result(complete_p1()), link)
        self.assertEqual(self.apply(link), 2)
        self.assertIn("not a regular file", self.stderr)
        self.assertEqual(self.apply(self.dir), 2)
        self.assertEqual(self.apply(self.write_result(None, text="not json\n")), 2)
        self.assertIn("not JSON", self.stderr)

    def test_apply_refuses_a_file_nested_too_deep_to_parse_with_a_refused_line(self):  # mutant: RecursionError escapes is red
        deep = self.dir / "deep.json"
        deep.write_bytes(b"[" * 600_000)  # 600 KB of '[': under the size cap, so the parser is what refuses it
        self.assertLess(deep.stat().st_size, gen.RESULT_MAX)
        self.assertEqual(self.apply(deep), 2)
        self.assertTrue(self.stderr.startswith("refused: "), self.stderr)
        self.assertIn("the result is not JSON", self.stderr)
        self.assertEqual(self.stdout, "")

    def test_apply_refuses_a_missing_file(self):  # mutant: a missing file is an empty result is red
        self.assertEqual(self.apply(self.dir / "nope.json"), 2)
        self.assertIn("not there", self.stderr)


class ApplyCatalogEditTest(Inputs):
    def test_a_catalog_not_in_the_canonical_form_is_refused_with_no_diff(self):  # mutant: a diff of a reformatted file is red
        self.catalog_path.write_text(json.dumps(self.catalog), encoding="utf-8")  # one line: not the canonical form
        path = self.dir / "result.json"
        path.write_text(json.dumps(complete_p1()), encoding="utf-8")
        self.assertEqual(self.run_quiet(["apply", str(path), "--catalog", str(self.catalog_path), "--pins", str(self.pins_path)]), 2)
        self.assertIn("not in the form apply writes", self.stderr)


P2_FILE = "gemma-4-26B-A4B-it-UD-IQ4_XS.gguf"
P2_BYTES = 2048  # the duo fixture's size for P2; the real file is 13.6 GB
REVISION2, REVISION3 = "c" * 40, "d" * 40  # stand-in revisions for gemma (P2) and laguna (P5, a split candidate)
KERNEL_DUO_RUN_ID = "pk-p1-p2-20261130000000-abcd1234"
GGUF2 = b"GGUF" + bytes(P2_BYTES - 4)


def complete_p2(run_id=KERNEL_DUO_RUN_ID, **changes):
    """A complete probe result for P2 (gemma) that the catalog accepts, as a member of a duo."""
    result = probe_fixture.complete_result(
        candidate_id="P2", run_id=run_id, model_id="gemma-4-26b-a4b-ud-iq4-xs",
        model=f"unsloth/gemma-4-26B-A4B-it-GGUF/{P2_FILE}", quant="UD-IQ4_XS", shape="single", gpus=1)
    result.update(changes)
    return result


def complete_duo_result(run_id=KERNEL_DUO_RUN_ID, **changes):
    """A complete duo result for P1 and P2 that the catalog accepts: both members complete, the concurrent phase, the proxy."""
    result = {
        "schema": 1, "kind": "duo", "status": "complete", "duo": "P1+P2", "kaggle_run_id": run_id,
        "llama_cpp": {"build": 11960, "commit": probe_fixture.PINNED_COMMIT}, "finished_on": "2026-11-30",
        "members": [complete_p1(run_id=run_id), complete_p2(run_id=run_id)],
        "concurrent": {"tok_s": 40.5, "completion_tokens": {"P1": 16, "P2": 16}},
        "proxy": {"key_refused": True, "unknown_model_refused": True},
    }
    result.update(changes)
    return result


class DuoInputs(Inputs):
    """The fixture of Inputs, with P2 (gemma) and P5 (laguna, a split candidate) given small sizes and stand-in revisions."""

    def setUp(self):
        super().setUp()
        for row in self.catalog["probe_candidates"]:
            if row["candidate"] == "P2":
                row["bytes"] = P2_BYTES
        self.pins["model_revisions"]["gemma-4-26b-a4b-ud-iq4-xs"] = REVISION2
        self.pins["model_revisions"]["laguna-xs-2.1-q4km"] = REVISION3
        self.catalog_path.write_text(json.dumps(self.catalog, indent=2) + "\n", encoding="utf-8")
        self.pins_path.write_text(json.dumps(self.pins, indent=2) + "\n", encoding="utf-8")

    def duo_spec(self, names=("P1", "P2")):
        bundle = gen.bundle_files()
        bundle["kaggle/catalog.json"] = self.catalog_path.read_text(encoding="utf-8")
        bundle["kaggle/pins.json"] = self.pins_path.read_text(encoding="utf-8")
        return gen.build_duo_spec(self.catalog, self.pins, list(names), KERNEL_DUO_RUN_ID, bundle)

    def duo_opener(self, spec):
        routes = {driver.ARCHIVE_URL.format(commit=spec["llama"]["commit"]): ARCHIVE}
        for member, data in zip(spec["members"], (GGUF, GGUF2)):
            cand = member["candidate"]
            routes[driver.GGUF_URL.format(repo="/".join(cand["model"].split("/")[:2]), revision=member["revision"],
                                          path="/".join(cand["model"].split("/")[2:]))] = data
        return FakeOpen(routes)

    def duo_result(self, result):
        path = self.dir / "result.json"
        path.write_text(json.dumps(result), encoding="utf-8")
        return path


class DuoFolderTest(DuoInputs):
    def test_a_duo_folder_holds_one_schema_2_spec_with_both_members_and_their_own_revisions(self):  # mutant: one revision for both
        folder = self.dir / "kernel-duo"
        self.assertEqual(self.generate(folder, name="P1+P2"), 0, self.stderr)
        meta = json.loads((folder / "kernel-metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["id"], "kaggle-user/pivotal-probe-p1-p2")
        loader = importlib.util.spec_from_file_location("generated_duo_probe", folder / "probe.py")
        module = importlib.util.module_from_spec(loader)
        loader.loader.exec_module(module)
        spec = module.SPEC
        self.assertEqual(spec["schema"], 2)
        self.assertEqual([m["candidate"]["candidate"] for m in spec["members"]], ["P1", "P2"])
        self.assertEqual([m["revision"] for m in spec["members"]], [REVISION, REVISION2])
        self.assertTrue(spec["run_id"].startswith("pk-p1-p2-"))
        self.assertIsNone(driver.check_spec(spec))

    def test_a_duo_refuses_a_null_revision_of_either_member_before_any_write(self):  # mutant: the null is read as a skip
        self.pins["model_revisions"]["gemma-4-26b-a4b-ud-iq4-xs"] = None
        self.pins_path.write_text(json.dumps(self.pins, indent=2) + "\n", encoding="utf-8")
        folder = self.dir / "kernel-duo"
        self.assertEqual(self.generate(folder, name="P1+P2"), 2)
        self.assertIn("model_revisions.gemma-4-26b-a4b-ud-iq4-xs is null", self.stderr)
        self.assertFalse(folder.exists())

    def test_a_duo_name_that_is_not_two_different_candidates_is_refused(self):  # mutant: P1+P1 is accepted as one model twice
        for name in ("P1+P1", "P1+", "P1+P2+P3", "+P2", "P1 P2"):
            with self.subTest(name=name):
                self.assertEqual(self.generate(self.dir / "kernel-bad", name=name), 2)
                self.assertIn("is not a probe candidate name", self.stderr)
                self.assertFalse((self.dir / "kernel-bad").exists())

    def test_a_duo_of_a_split_candidate_is_refused(self):  # mutant: a split member is accepted into a duo
        self.assertEqual(self.generate(self.dir / "kernel-split", name="P1+P5"), 2)
        self.assertIn("a duo's members are single-GPU candidates", self.stderr)

    def test_a_spec_that_names_one_member_as_a_duo_is_refused_by_the_kernel(self):  # mutant: a one-member duo runs
        spec = self.duo_spec()
        spec["members"] = spec["members"][:1]
        with self.assertRaises(driver.Refused):
            driver.check_spec(spec)


class DuoKernelRunTest(DuoInputs):
    def kernel(self, run, spec):
        opener = self.duo_opener(spec)
        out_dir = self.dir / "out"
        out_dir.mkdir()
        out_text, err = io.StringIO(), io.StringIO()
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": "/kernel-home", "LANG": "C.UTF-8"}
        environ.update({name: "must-not-reach-the-probe" for name in SECRET_NAMES})
        with redirect_stdout(out_text), redirect_stderr(err):
            code = driver.main(spec, open_url=opener, run=run, environ=environ, out_dir=out_dir)
        self.stdout, self.stderr = out_text.getvalue(), err.getvalue()
        return code, opener

    def test_a_duo_downloads_each_gguf_at_its_own_revision_and_runs_one_duo_probe(self):  # mutant: the probe runs one candidate
        spec = self.duo_spec()
        run = FakeRun(probe_rc=0, result=complete_duo_result())
        code, opener = self.kernel(run, spec)
        self.assertEqual(code, 0, self.stderr)
        (argv,) = run.probe_calls()
        self.assertEqual(argv[argv.index("--duo") + 1], "P1,P2")
        self.assertEqual([pathlib.Path(argv[i + 1]).name for i, a in enumerate(argv) if a == "--gguf"], [CAND_FILE, P2_FILE])
        self.assertIn(f"/resolve/{REVISION}/", " ".join(opener.urls))
        self.assertIn(f"/resolve/{REVISION2}/", " ".join(opener.urls))
        block = json.loads("\n".join(self.stdout.splitlines()[1:-1]))
        self.assertEqual(block["kind"], "duo")

    def test_a_duo_member_gguf_larger_than_the_catalog_is_refused_before_the_probe(self):  # mutant: the size is not checked
        spec = self.duo_spec()
        run = FakeRun(probe_rc=0, result=complete_duo_result())
        opener = self.duo_opener(spec)
        p2_url = driver.GGUF_URL.format(repo="unsloth/gemma-4-26B-A4B-it-GGUF", revision=REVISION2, path=P2_FILE)
        opener.routes[p2_url] = GGUF2 + b"xx"  # P2's file is larger than the catalog's size
        out_dir = self.dir / "out"
        out_dir.mkdir()
        err = io.StringIO()
        with redirect_stderr(err):
            code = driver.main(spec, open_url=opener, run=run, environ={}, out_dir=out_dir)
        self.assertEqual(code, 2)
        self.assertIn("larger than the catalog's", err.getvalue())
        self.assertEqual(run.probe_calls(), [])


class DuoApplyTest(DuoInputs):
    def apply(self, path, catalog=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = gen.main(["apply", str(path), "--catalog", str(catalog or self.catalog_path),
                             "--pins", str(self.pins_path)], environ={}, now=0, token="abcd1234")
        self.stdout, self.stderr = out.getvalue(), err.getvalue()
        return code

    def test_a_complete_duo_prints_the_edit_that_marks_both_members_measured(self):  # mutant: only the first member is marked
        code = self.apply(self.duo_result(complete_duo_result()))
        self.assertEqual(code, 0, self.stderr)
        self.assertIn("it sets both members to measured", self.stdout)
        self.assertIn("Nothing was written", self.stdout)
        self.assertIn("+++ b/kaggle/catalog.json", self.stdout)
        added = [line for line in self.stdout.splitlines() if line.startswith("+") and "measured" in line]
        self.assertEqual(len(added), 2, self.stdout)

    def test_a_failed_duo_and_a_member_already_measured_are_refused(self):  # mutant: a failed duo marks its members
        failed = complete_duo_result(status="failed", failed_step="A: load", reason="no load")
        del failed["concurrent"], failed["proxy"]
        failed["members"][1] = probe_fixture.failed_member("P2", run_id=KERNEL_DUO_RUN_ID)
        self.assertEqual(self.apply(self.duo_result(failed)), 2)
        self.assertIn("only a complete duo can mark its members measured", self.stderr)
        [row for row in self.catalog["probe_candidates"] if row["candidate"] == "P2"][0].update(status="measured", kaggle_run_id="pk-old")
        self.catalog_path.write_text(json.dumps(self.catalog, indent=2) + "\n", encoding="utf-8")
        self.assertEqual(self.apply(self.duo_result(complete_duo_result())), 2)
        self.assertIn("P2 is already measured", self.stderr)

    def test_a_duo_whose_member_is_not_complete_does_not_validate(self):  # mutant: a complete duo with a failed member applies
        bad = complete_duo_result()
        bad["members"][1] = probe_fixture.failed_member("P2", run_id=KERNEL_DUO_RUN_ID)
        self.assertEqual(self.apply(self.duo_result(bad)), 2)
        self.assertIn("does not validate", self.stderr)


if __name__ == "__main__":
    unittest.main()
