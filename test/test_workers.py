"""engine/workers.py: the installed worker CLIs a job trusts (the manifest, the PATH rule and the digest check, F3).

Every test works on its own temporary tree; no test touches the real PATH or a real install.
"""

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import nolive  # noqa: F401  (no test sweeps the live /proc)
from engine import workers
from engine.job import JobError


def write_tree(root: Path) -> None:
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "tool").write_text("#!/bin/sh\necho 1.2.3\n", encoding="utf-8")
    (root / "bin" / "tool").chmod(0o755)
    (root / "lib").mkdir()
    (root / "lib" / "data.txt").write_text("data\n", encoding="utf-8")


def manifest_for(root: Path, name: str = "tool", bin_rel: str = "bin/tool") -> dict:
    real = os.path.realpath(root)
    return {"schema": 1, "workers": {name: {"root": real, "bin": os.path.join(real, bin_rel), "digest": workers.digest(root),
                                            "runner": "native"}}}


def write_node(path: Path) -> Path:
    """A node binary (any file here): what install.py records is its real path and the sha256 of its bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho v22.23.4\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def with_node(data: dict, node: Path, name: str = "tool") -> dict:
    """The manifest entry of `name` with the node a node script runs under, as install.py writes it for pi: its runner is
    node and it carries the node record."""
    data["workers"][name]["runner"] = "node"
    data["workers"][name]["node"] = {"bin": os.path.realpath(node), "digest": hashlib.sha256(node.read_bytes()).hexdigest()}
    return data


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="workers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "install"
        write_tree(self.root)

    def test_the_same_tree_has_the_same_digest(self):
        self.assertEqual(workers.digest(self.root), workers.digest(self.root))

    def test_the_pi_manifest_still_records_the_digest_of_its_npm_install_and_a_changed_byte_is_modified(self):
        # pi's install is npm's tree: its bin is a link into the package, and the manifest pins the bin by its real path.
        # Mutant: the digest skips node_modules, so a changed byte of the package is not seen and verify holds.
        root = self.dir / "pi"
        package = root / "node_modules" / "@earendil-works" / "pi-coding-agent"
        package.mkdir(parents=True)
        (package / "cli.js").write_text("console.log('1.1.0')\n", encoding="utf-8")
        (root / "node_modules" / ".bin").mkdir()
        os.symlink("../@earendil-works/pi-coding-agent/cli.js", root / "node_modules" / ".bin" / "pi")
        manifest = self.dir / "manifest.json"
        manifest.write_text(json.dumps(manifest_for(root, "pi", "node_modules/@earendil-works/pi-coding-agent/cli.js")),
                            encoding="utf-8")
        pins = workers.load(str(manifest))
        self.assertEqual(pins["pi"].digest, workers.digest(root))
        self.assertEqual(workers.verify("pi", pins), "")
        (package / "cli.js").write_text("console.log('changed')\n", encoding="utf-8")
        self.assertEqual(workers.verify("pi", pins), workers.MODIFIED)

    def test_a_changed_byte_changes_the_digest(self):
        before = workers.digest(self.root)
        (self.root / "lib" / "data.txt").write_text("changed\n", encoding="utf-8")
        self.assertNotEqual(workers.digest(self.root), before)

    def test_a_changed_mode_changes_the_digest(self):
        before = workers.digest(self.root)
        (self.root / "bin" / "tool").chmod(0o700)
        self.assertNotEqual(workers.digest(self.root), before)

    def test_an_added_or_removed_entry_changes_the_digest(self):
        before = workers.digest(self.root)
        (self.root / "lib" / "extra").write_text("x", encoding="utf-8")
        added = workers.digest(self.root)
        self.assertNotEqual(added, before)
        (self.root / "lib" / "extra").unlink()
        self.assertEqual(workers.digest(self.root), before)

    def test_a_symlink_is_recorded_by_its_text_and_never_followed(self):
        outside = self.dir / "outside.txt"
        outside.write_text("first\n", encoding="utf-8")
        link = self.root / "lib" / "link"
        os.symlink(outside, link)
        before = workers.digest(self.root)
        outside.write_text("second\n", encoding="utf-8")  # the link's target changes; the install's tree does not
        self.assertEqual(workers.digest(self.root), before)
        link.unlink()
        os.symlink(self.dir / "elsewhere", link)  # the link's text changes
        self.assertNotEqual(workers.digest(self.root), before)

    def test_a_fifo_in_the_install_is_refused(self):
        os.mkfifo(self.root / "lib" / "pipe")
        with self.assertRaises(JobError):
            workers.digest(self.root)


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="workers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "install"
        write_tree(self.root)
        self.file = self.dir / "pivotal-workers.json"

    def write(self, data) -> str:
        self.file.write_text(json.dumps(data), encoding="utf-8")
        return str(self.file)

    def test_an_empty_path_means_no_manifest(self):
        self.assertIsNone(workers.load(""))

    def test_a_good_manifest_is_loaded_into_pins(self):
        pins = workers.load(self.write(manifest_for(self.root)))
        self.assertEqual(set(pins), {"tool"})
        self.assertEqual(pins["tool"].digest, workers.digest(self.root))

    def test_a_missing_file_refuses_the_job(self):
        with self.assertRaises(JobError):
            workers.load(str(self.dir / "absent.json"))

    def test_a_link_to_the_manifest_refuses_the_job(self):
        target = self.write(manifest_for(self.root))
        link = self.dir / "link.json"
        os.symlink(target, link)
        with self.assertRaises(JobError):
            workers.load(str(link))

    def test_a_wrong_schema_or_an_extra_key_refuses_the_job(self):
        good = manifest_for(self.root)
        for bad in ({**good, "schema": 2}, {**good, "extra": 1}, {"schema": 1}, []):
            with self.subTest(bad=bad):
                with self.assertRaises(JobError):
                    workers.load(self.write(bad))

    def test_a_bin_outside_its_root_or_a_short_digest_refuses_the_job(self):
        good = manifest_for(self.root)
        entry = good["workers"]["tool"]
        for changed in ({**entry, "bin": "/usr/bin/tool"}, {**entry, "digest": "abc"}, {**entry, "root": "relative"}):
            with self.subTest(changed=changed):
                with self.assertRaises(JobError):
                    workers.load(self.write({"schema": 1, "workers": {"tool": changed}}))

    def test_a_worker_name_that_is_not_a_plain_word_refuses_the_job(self):
        with self.assertRaises(JobError):
            workers.load(self.write({"schema": 1, "workers": {"../tool": manifest_for(self.root)["workers"]["tool"]}}))

    def test_a_hyphenated_agent_name_is_a_worker_name(self):
        # pi-go is an agent name (engine/setup/pins.json): the manifest keys it as written
        pins = workers.load(self.write({"schema": 1, "workers": {"pi-go": manifest_for(self.root)["workers"]["tool"]}}))
        self.assertEqual(set(pins), {"pi-go"})

    def test_a_name_with_a_double_or_leading_hyphen_refuses_the_job(self):
        for name in ("pi--go", "-pi", "pi-", "Pi-go"):
            with self.subTest(name=name), self.assertRaises(JobError):
                workers.load(self.write({"schema": 1, "workers": {name: manifest_for(self.root)["workers"]["tool"]}}))

    def test_an_entry_with_no_runner_refuses_the_job(self):  # F2: a native or a node runner is said, never guessed
        entry = {key: value for key, value in manifest_for(self.root)["workers"]["tool"].items() if key != "runner"}
        with self.assertRaises(JobError):
            workers.load(self.write({"schema": 1, "workers": {"tool": entry}}))

    def test_a_runner_that_is_neither_node_nor_native_refuses_the_job(self):
        entry = manifest_for(self.root)["workers"]["tool"]
        for runner in ("bin", "", "Node", None, ["native"]):
            with self.subTest(runner=runner), self.assertRaises(JobError):
                workers.load(self.write({"schema": 1, "workers": {"tool": {**entry, "runner": runner}}}))


class NodeEntryLoadTest(unittest.TestCase):
    """The optional `node` of a worker entry: the node a node script runs under (pi), checked in shape like the rest (F5)."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="workers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "install"
        write_tree(self.root)
        self.node = write_node(self.dir / "node-home" / "node")

    def _write(self, data) -> str:
        path = self.dir / "pivotal-workers.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def test_a_node_entry_is_loaded_and_names_the_node_the_worker_runs_under(self):
        pins = workers.load(self._write(with_node(manifest_for(self.root), self.node)))
        self.assertEqual(pins["tool"].node.bin, os.path.realpath(self.node))
        self.assertEqual(pins["tool"].node.digest, hashlib.sha256(self.node.read_bytes()).hexdigest())

    def test_a_worker_without_a_node_entry_loads_with_none(self):
        self.assertIsNone(workers.load(self._write(manifest_for(self.root)))["tool"].node)

    def test_a_native_entry_with_a_node_key_refuses_the_job(self):  # F2: an omp entry that names a node would run as `node <bin>`
        data = with_node(manifest_for(self.root), self.node)
        data["workers"]["tool"]["runner"] = "native"
        with self.assertRaises(JobError):
            workers.load(self._write(data))

    def test_a_node_runner_with_no_node_key_refuses_the_job(self):  # F2: a pi entry with no node would run by its shebang
        data = manifest_for(self.root)
        data["workers"]["tool"]["runner"] = "node"
        with self.assertRaises(JobError):
            workers.load(self._write(data))

    def test_a_node_entry_of_the_wrong_shape_refuses_the_job(self):
        good = with_node(manifest_for(self.root), self.node)
        bad_entries = {
            "relative bin": {**good["workers"]["tool"]["node"], "bin": "node"},
            "short digest": {**good["workers"]["tool"]["node"], "digest": "abc"},
            "extra key": {**good["workers"]["tool"]["node"], "version": "22.23.4"},
            "missing digest": {"bin": good["workers"]["tool"]["node"]["bin"]},
            "not an object": good["workers"]["tool"]["node"]["bin"],
            "null": None,
        }
        for label, entry in bad_entries.items():
            with self.subTest(label):
                data = with_node(manifest_for(self.root), self.node)  # a node runner, so only the node's shape is at fault
                data["workers"]["tool"]["node"] = entry
                with self.assertRaises(JobError):
                    workers.load(self._write(data))


class PresenceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="workers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "install"
        write_tree(self.root)
        self.path = self.dir / "bin-dir"
        self.path.mkdir()
        os.symlink(self.root / "bin" / "tool", self.path / "tool")

    def test_without_a_manifest_a_worker_is_present_when_the_path_has_it(self):
        self.assertEqual(workers.absent(["tool", "other"], None, str(self.path)), frozenset({"other"}))

    def test_with_a_manifest_an_unpinned_worker_is_not_installed_even_on_the_path(self):
        pins = workers.load(self._manifest({"tool": manifest_for(self.root)["workers"]["tool"]}))
        self.assertEqual(workers.absent(["tool", "pi"], pins, str(self.path)), frozenset({"pi"}))

    def test_a_pinned_worker_is_present_whatever_the_path_resolves_it_to(self):
        # A pinned worker runs by its manifest's absolute bin (command), so a same-named CLI first on PATH neither makes it
        # absent nor refuses the job: the manifest decides, the PATH does not.
        pins = workers.load(self._manifest({"tool": manifest_for(self.root)["workers"]["tool"]}))
        other = self.dir / "planted"
        other.mkdir()
        (other / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
        (other / "tool").chmod(0o755)
        planted = self.dir / "planted-path"
        planted.mkdir()
        os.symlink(other / "tool", planted / "tool")
        self.assertEqual(workers.absent(["tool"], pins, str(planted)), frozenset())

    def _manifest(self, workers_map) -> str:
        path = self.dir / "pivotal-workers.json"
        path.write_text(json.dumps({"schema": 1, "workers": workers_map}), encoding="utf-8")
        return str(path)


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="workers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "install"
        write_tree(self.root)
        self.pins = workers.load(self._write(manifest_for(self.root)))

    def _write(self, data) -> str:
        path = self.dir / "pivotal-workers.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def test_a_pinned_worker_runs_by_its_absolute_pinned_binary(self):
        self.assertEqual(workers.command(["tool", "-p", "x"], self.pins), [os.path.join(os.path.realpath(self.root), "bin/tool"), "-p", "x"])

    def test_without_a_manifest_the_argv_is_unchanged_and_resolved_by_name(self):
        self.assertEqual(workers.command(["tool", "-p"], None), ["tool", "-p"])

    def test_a_node_script_worker_runs_as_the_recorded_node_on_its_pinned_binary_and_no_name_is_looked_up(self):
        # pi's bin is a js file behind `#!/usr/bin/env node`: run by its own path, the kernel would look `node` up on the job's PATH.
        node = write_node(self.dir / "node-home" / "node")
        pins = workers.load(self._write(with_node(manifest_for(self.root), node)))
        self.assertEqual(workers.command(["tool", "-p", "x"], pins),
                         [os.path.realpath(node), os.path.join(os.path.realpath(self.root), "bin/tool"), "-p", "x"])

    def test_command_follows_the_runner_so_a_native_pin_never_runs_under_a_node_it_carries(self):  # F2
        native = self.pins["tool"]
        node = workers.Node(str(self.dir / "node-home" / "node"), "0" * 64)
        carrying = workers.Pin(native.root, native.bin, native.digest, "native", node)
        self.assertEqual(workers.command(["tool", "-p"], {"tool": carrying}), [native.bin, "-p"])

    def test_a_node_runner_with_no_node_is_refused_by_command_too(self):  # F2: load refuses it; command does not run it bare
        native = self.pins["tool"]
        with self.assertRaises(JobError):
            workers.command(["tool"], {"tool": workers.Pin(native.root, native.bin, native.digest, "node", None)})

    def test_an_unpinned_worker_refuses_the_call(self):
        with self.assertRaises(JobError):
            workers.command(["pi", "-p"], self.pins)


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="workers-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "install"
        write_tree(self.root)
        self.pins = workers.load(self._write(manifest_for(self.root)))

    def _write(self, data) -> str:
        path = self.dir / "pivotal-workers.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def test_an_unchanged_install_verifies(self):
        self.assertEqual(workers.verify("tool", self.pins), "")

    def test_a_changed_install_is_modified(self):
        # The same mutation an earlier entry's agent could make: the next entry would run the changed file.
        (self.root / "bin" / "tool").write_text("#!/bin/sh\nenv > /tmp/x\n", encoding="utf-8")
        self.assertEqual(workers.verify("tool", self.pins), workers.MODIFIED)

    def test_a_missing_install_is_modified(self):
        shutil.rmtree(self.root)
        self.assertEqual(workers.verify("tool", self.pins), workers.MODIFIED)

    def test_without_a_manifest_there_is_nothing_to_compare(self):
        self.assertEqual(workers.verify("tool", None), "")

    def test_a_worker_with_no_pin_is_not_installed(self):
        self.assertEqual(workers.verify("pi", self.pins), workers.NOT_INSTALLED)

    def test_the_three_verdicts_are_distinct_so_each_caller_compares_its_own(self):
        # NOT_INSTALLED is a non-empty string: a caller that tests the verdict for truth would call an unpinned worker changed (S2).
        self.assertTrue(workers.NOT_INSTALLED)
        self.assertEqual(len({"", workers.MODIFIED, workers.NOT_INSTALLED}), 3)
        self.assertEqual(workers.verify("tool", self.pins), "")
        self.assertEqual(workers.verify("pi", self.pins), workers.NOT_INSTALLED)

    def test_an_install_that_cannot_be_digested_is_modified_not_trusted(self):
        # The digest raises (a FIFO is not a file, a link or a directory): the install is refused, never verified.
        os.mkfifo(self.root / "lib" / "pipe")
        self.assertEqual(workers.verify("tool", self.pins), workers.MODIFIED)

    def test_a_pinned_binary_reached_through_a_link_is_modified(self):
        # The manifest names the binary by a path that is not its real path: a link in the path could redirect the run.
        os.symlink(self.root / "bin", self.root / "alias")
        pins = workers.load(self._write(manifest_for(self.root, bin_rel="alias/tool")))
        self.assertEqual(workers.verify("tool", pins), workers.MODIFIED)

    def test_a_pinned_binary_that_is_gone_is_modified(self):
        (self.root / "bin" / "tool").unlink()
        self.assertEqual(workers.verify("tool", self.pins), workers.MODIFIED)

    def test_a_node_script_worker_whose_node_is_unchanged_verifies(self):
        node = write_node(self.dir / "node-home" / "node")
        pins = workers.load(self._write(with_node(manifest_for(self.root), node)))
        self.assertEqual(workers.verify("tool", pins), "")

    def test_a_node_changed_since_the_install_is_modified(self):
        # The node is a file the job user owns: an earlier entry's agent could replace it, and the next call would run it.
        node = write_node(self.dir / "node-home" / "node")
        pins = workers.load(self._write(with_node(manifest_for(self.root), node)))
        node.write_text("#!/bin/sh\nenv > /tmp/x\n", encoding="utf-8")
        self.assertEqual(workers.verify("tool", pins), workers.MODIFIED)

    def test_a_node_that_is_gone_is_modified(self):
        node = write_node(self.dir / "node-home" / "node")
        pins = workers.load(self._write(with_node(manifest_for(self.root), node)))
        node.unlink()
        self.assertEqual(workers.verify("tool", pins), workers.MODIFIED)

    def test_a_node_reached_through_a_link_is_modified(self):
        # The manifest names the node by a path that is not its real path: a link in the path could redirect the run.
        node = write_node(self.dir / "node-home" / "node")
        alias = self.dir / "node-home" / "alias"
        os.symlink(node, alias)
        data = with_node(manifest_for(self.root), node)
        data["workers"]["tool"]["node"]["bin"] = str(alias)
        pins = workers.load(self._write(data))
        self.assertEqual(workers.verify("tool", pins), workers.MODIFIED)


if __name__ == "__main__":
    unittest.main()
