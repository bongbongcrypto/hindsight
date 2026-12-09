"""Offline tests: python3 -I -m unittest discover -s tests

Everything runs against an in-memory fake node; no network is used.
"""

import importlib.util
import os
import re
import unittest

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "witness", "witness.py")
_spec = importlib.util.spec_from_file_location("witness", _PATH)
witness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(witness)


class WitnessTests(unittest.TestCase):
    def test_selftest(self):
        self.assertEqual(witness.selftest(), 0)

    def test_prefix_for_netuid_18(self):
        self.assertEqual(
            witness.commitment_prefix(18).hex(),
            "ca407206ec1ab726b2636c4b145ac287"
            "419a60ae8b01e6dcaebd7317e43c69bf" "1200")

    def test_empty_map_is_an_error(self):
        chain = witness._FakeChain({})
        rpc, _ = witness._fake_rpc(chain)
        with self.assertRaises(witness.WitnessError):
            witness.take_snapshot(rpc)

    def test_values_for_another_block_are_refused(self):
        chain = witness._FakeChain(witness._fake_entries(3))
        chain.hooks["state_queryStorageAt"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1,
            "result": [{"block": "0x" + "11" * 32, "changes": []}]}
        rpc, _ = witness._fake_rpc(chain)
        with self.assertRaises(witness.WitnessError):
            witness.take_snapshot(rpc)

    def test_error_text_never_keeps_a_hex_prefix(self):
        marker = "0x" + "cd" * 32
        err = witness.WitnessError("node said " + marker)
        self.assertNotIn("0x", str(err))
        self.assertEqual(err.kind, "check_failed")


class WorkflowTests(unittest.TestCase):
    """The workflow cannot be run here; pin down the lines that matter."""

    def setUp(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                            ".github", "workflows", "commitment-witness.yml")
        with open(path, encoding="utf-8") as fh:
            self.text = fh.read()

    def test_two_samples_per_cycle(self):
        self.assertIn('- cron: "37 2,4,8,10,14,16,20,22 * * *"', self.text)

    def test_only_runs_from_main(self):
        self.assertIn("if: github.ref == 'refs/heads/main'", self.text)
        self.assertIn("ref: main", self.text)

    def test_actions_pinned_by_full_sha(self):
        uses = re.findall(r"uses:\s*(\S+)", self.text)
        self.assertTrue(uses)
        for item in uses:
            self.assertRegex(item, r"^actions/[a-z-]+@[0-9a-f]{40}$")

    def test_decode_check_runs_after_the_push(self):
        push = self.text.index("git push origin HEAD:main")
        check = self.text.index("--check-decoded")
        self.assertLess(push, check)
        self.assertIn("permissions: {}", self.text)
        self.assertNotIn("secrets.", self.text)


if __name__ == "__main__":
    unittest.main()
