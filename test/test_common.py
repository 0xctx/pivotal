"""The shared constants (engine/common.py): one definition each, and the copy that must stay (trust.py).

Each test names the mutant it is red against: a change to the engine that the test must catch. The mutants are applied to a
scratch copy of the tree, never to the checked-out files.
"""

import ast
import unittest
from pathlib import Path

import nolive  # noqa: F401  (no test sweeps the live /proc)
from engine import ack, assemble, buildjob, common, hill, hub, job, publish, trust

ENGINE = Path(__file__).resolve().parent.parent / "engine"


class OneDefinition(unittest.TestCase):
    def test_each_module_name_is_the_common_object(self):
        # Mutant: assemble.py keeps its own `MAX_PATCH_BYTES = 20 * 1024 * 1024` (or hub.py its own SAFE_PATH literal).
        # Equal values are not enough: a copy that is later edited alone is exactly the drift this guards against.
        pairs = (
            (buildjob.SAFE_PATH, common.SAFE_PATH),
            (buildjob.GIT_SECONDS, common.GIT_SECONDS),
            (buildjob.MAX_PATCH_BYTES, common.MAX_PATCH_BYTES),
            (buildjob.IDENTITY, common.IDENTITY_ARGS),
            (assemble.SAFE_PATH, common.SAFE_PATH),
            (assemble.GIT_SECONDS, common.GIT_SECONDS),
            (assemble.MAX_PATCH_BYTES, common.MAX_PATCH_BYTES),
            (assemble.IDENTITY, common.IDENTITY),
            (assemble.SHA, common.SHA40),
            (publish.SAFE_PATH, common.SAFE_PATH),
            (hub.SAFE_PATH, common.SAFE_PATH),
            (job.SHA, common.SHA),
        )
        for index, (copy, shared) in enumerate(pairs):
            with self.subTest(pair=index):
                self.assertIs(copy, shared)

    def test_the_build_and_assemble_patch_cap_is_one_number(self):
        # The parity the request asked for, stated on its own: the two jobs that read a slice patch agree on its cap.
        self.assertEqual(assemble.MAX_PATCH_BYTES, buildjob.MAX_PATCH_BYTES)
        self.assertEqual(common.MAX_PATCH_BYTES, 20 * 1024 * 1024)


class ShaShapes(unittest.TestCase):
    def test_sha_refuses_the_all_zero_placeholder_and_sha40_accepts_it(self):
        # Mutant: common.SHA loses its `(?!0{40})` lookahead, so the zero placeholder of an unedited caller passes.
        zero = "0" * 40
        self.assertIsNone(common.SHA.fullmatch(zero))
        self.assertIsNotNone(common.SHA40.fullmatch(zero))
        self.assertIsNotNone(common.SHA.fullmatch("0" * 39 + "1"))
        self.assertIsNotNone(common.SHA40.fullmatch("0" * 39 + "1"))

    def test_both_shapes_are_forty_lower_case_hex_digits(self):
        # Mutant: common.SHA40 accepts an upper-case digit or a 41st character, so a longer or cased "SHA" passes as a SHA.
        for pattern in (common.SHA, common.SHA40):
            with self.subTest(pattern=pattern.pattern):
                self.assertIsNone(pattern.fullmatch("A" * 40))
                self.assertIsNone(pattern.fullmatch("a" * 41))
                self.assertIsNone(pattern.fullmatch("a" * 39))
                self.assertIsNotNone(pattern.fullmatch("a" * 40))

    def test_composite_patterns_embed_the_common_sha40(self):
        # Mutant: ack.py's MARKER or hill.py's HISTORY_ENTRY keeps its own 40-digit shape, e.g. `[0-9a-e]{40}`, which differs.
        self.assertIn(common.SHA40_PATTERN, ack.MARKER.pattern)
        self.assertIn(common.SHA40_PATTERN, hill.HISTORY_ENTRY.pattern)


class TrustKeepsItsCopy(unittest.TestCase):
    def test_trust_sha40_equals_the_common_sha40(self):
        # Mutant: engine/trust.py changes its SHA40 copy to `[0-9a-e]{40}` (or any other shape) alone.
        self.assertEqual(trust.SHA40.pattern, common.SHA40.pattern)
        self.assertEqual(trust.SHA40.flags, common.SHA40.flags)

    def test_trust_imports_nothing_from_the_engine(self):
        # Mutant: engine/trust.py gains `from engine import common` (or any engine import). The trust job runs it alone.
        tree = ast.parse((ENGINE / "trust.py").read_text(encoding="utf-8"))
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                found.append(("." * node.level) + (node.module or ""))
        self.assertEqual([name for name in found if name.startswith((".", "engine"))], [])


if __name__ == "__main__":
    unittest.main()
