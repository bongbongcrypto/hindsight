"""Offline tests: python3 -I -m unittest discover -s tests

Everything runs against an in-memory fake node; no network is used.
"""

import importlib.util
import os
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


if __name__ == "__main__":
    unittest.main()
