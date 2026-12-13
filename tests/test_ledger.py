"""Checks for the run ledger in pipeline/overview.py (ledger(), the SN19
snapshot counts): python3 -I -m unittest discover -s tests

Expected numbers are derived here from small synthetic runs and, for the real
data, from runs.json and index.jsonl with their own few lines.
"""

import datetime
import importlib.util
import json
import os
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DATA = os.path.join(ROOT, "data")
SNAP = "SN19 witness snapshot"


def load_module():
    spec = importlib.util.spec_from_file_location(
        "hindsight_overview_ledger", os.path.join(ROOT, "pipeline", "overview.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


OV = load_module()


def jl(*parts):
    with open(os.path.join(DATA, *parts), encoding="utf-8") as fh:
        return json.load(fh)


def run(source, minutes=30.5, cross="absent", status="header_matches_chain", reproduced=False):
    c = {"status": status, "source": source}
    if minutes is not None:
        c["minutes_after_model_start"] = minutes
    if cross != "absent":
        c["archive_crosscheck"] = {"status": cross}
    return {"recomputed_equals_header": reproduced, "commitment": c}


def t(text):
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S")


class LedgerContractTests(unittest.TestCase):
    """The fields the page reads from overview.json ledger[set]."""

    def led(self, recent, seasonal=(), times=None):
        runs, blocks = {}, {"recent": {"run_ids": []}, "seasonal": {"run_ids": []}}
        for k, rows in (("recent", recent), ("seasonal", seasonal)):
            for rid, rec in rows:
                runs[rid] = dict(rec, miner_hotkey="hk")
                blocks[k]["run_ids"].append(rid)
        return OV.ledger(runs, blocks, times)

    def test_old_fields_are_kept(self):
        out = self.led([("2026120912", run("archive node", 30.0)),
                        ("2026120918", run("archive node", 33.5, reproduced=True))])
        r = out["recent"]
        self.assertEqual(r["runs"], 2)
        self.assertEqual(r["header_equals_chain"], 2)
        self.assertEqual(r["sources"], {"archive node": 2})
        self.assertEqual(r["reproduced"], ["2026120918"])
        self.assertEqual(r["not_reproduced"], ["2026120912"])
        self.assertEqual((r["minutes_after_model_start_min"],
                          r["minutes_after_model_start_max"]), (30.0, 33.5))
        self.assertIn("miners", out)

    def test_no_snapshot_runs_gives_zero_counts(self):
        out = self.led([("2026120912", run("archive node"))])
        r = out["recent"]
        self.assertEqual(r["read_via_snapshot"], 0)
        self.assertEqual(r["snapshot_eligible"], 0)
        self.assertEqual(r["archive_crosscheck"],
                         {"match": 0, "differs": 0, "unavailable": 0})

    def test_snapshot_runs_are_counted_with_their_crosscheck(self):
        out = self.led([
            ("2026120912", run(SNAP, cross="match")),
            ("2026120918", run(SNAP, cross="match")),
            ("2026121000", run(SNAP, cross="differs", status="mismatch")),
            ("2026121006", run(SNAP, cross="unavailable")),
            # a snapshot-read record from before the cross-check existed
            ("2026121012", run(SNAP)),
            ("2026121018", run("archive node"))])
        r = out["recent"]
        self.assertEqual(r["read_via_snapshot"], 5)
        self.assertEqual(r["archive_crosscheck"],
                         {"match": 2, "differs": 1, "unavailable": 2})
        self.assertEqual(sum(r["archive_crosscheck"].values()), r["read_via_snapshot"])
        self.assertEqual(r["sources"], {SNAP: 5, "archive node": 1})
        self.assertEqual(r["header_equals_chain"], 5)   # the mismatch is not counted
        # the other set is untouched
        self.assertEqual(out["seasonal"]["read_via_snapshot"], 0)

    def test_missing_minutes_do_not_raise(self):
        out = self.led([("2026120912", run(SNAP, minutes=None, cross="unavailable")),
                        ("2026120918", run(SNAP, minutes=31.0, cross="match"))])
        r = out["recent"]
        self.assertEqual((r["minutes_after_model_start_min"],
                          r["minutes_after_model_start_max"]), (31.0, 31.0))
        out = self.led([("2026120912", run(SNAP, minutes=None, cross="unavailable"))])
        self.assertIsNone(out["recent"]["minutes_after_model_start_min"])
        self.assertIsNone(out["recent"]["minutes_after_model_start_max"])

    def test_not_verified_run_has_no_source_and_does_not_raise(self):
        # a chain read that failed leaves only status and reason (retried by
        # the next scoring job); the ledger must still be built
        nv = {"recomputed_equals_header": False,
              "commitment": {"status": "not_verified", "reason": "no reply"}}
        out = self.led([("2026120912", nv),
                        ("2026120918", run("archive node", 31.0))])
        r = out["recent"]
        self.assertEqual(r["runs"], 2)
        self.assertEqual(r["header_equals_chain"], 1)
        self.assertEqual(r["sources"], {"archive node": 1})
        self.assertEqual(r["read_via_snapshot"], 0)
        self.assertEqual((r["minutes_after_model_start_min"],
                          r["minutes_after_model_start_max"]), (31.0, 31.0))

    def test_eligible_comes_from_the_snapshot_times(self):
        # one snapshot 6 h 20 min after the 12 UTC start covers that cycle only
        times = [t("2026-12-11T18:20:00")]
        out = self.led([("2026121106", run("archive node")),
                        ("2026121112", run("archive node")),
                        ("2026121118", run("archive node"))], times=times)
        self.assertEqual(out["recent"]["snapshot_eligible"], 1)
        self.assertEqual(out["recent"]["read_via_snapshot"], 0)

    def test_snapshot_read_run_is_always_eligible(self):
        # no snapshot time in the window (e.g. index.jsonl missing), yet the
        # run was read from one: read_via_snapshot never exceeds eligible
        out = self.led([("2026121112", run(SNAP, cross="match"))], times=[])
        r = out["recent"]
        self.assertEqual((r["read_via_snapshot"], r["snapshot_eligible"]), (1, 1))
        out = self.led([("2026121112", run(SNAP, cross="match"))], times=None)
        self.assertLessEqual(out["recent"]["read_via_snapshot"],
                             out["recent"]["snapshot_eligible"])

    def test_commit_window_edges(self):
        start = "2026121112"
        edge = OV.cycle_has_snapshot
        self.assertFalse(edge(start, [t("2026-12-11T12:47:59")]))
        self.assertTrue(edge(start, [t("2026-12-11T12:48:00")]))
        self.assertTrue(edge(start, [t("2026-12-11T18:28:59")]))
        self.assertFalse(edge(start, [t("2026-12-11T18:29:00")]))
        self.assertFalse(edge(start, []))
        # one snapshot can lie in no window or one window, never two
        times = [t("2026-12-11T18:29:00")]
        self.assertFalse(edge("2026121112", times))
        self.assertTrue(edge("2026121118", [t("2026-12-11T19:00:00")]))

    def test_bad_run_id_is_not_eligible(self):
        self.assertFalse(OV.cycle_has_snapshot("not-a-run", [t("2026-12-11T13:00:00")]))
        self.assertFalse(OV.cycle_has_snapshot(None, [t("2026-12-11T13:00:00")]))


class SnapshotTimesTests(unittest.TestCase):

    def test_missing_index_gives_no_times(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(OV.snapshot_times(d), [])

    def test_reads_times_and_skips_blank_lines(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "commitments"))
            with open(os.path.join(d, "commitments", "index.jsonl"), "w") as fh:
                fh.write(json.dumps({"block": 2, "time": "2026-12-10T09:00:12.000Z"}) + "\n\n")
                fh.write(json.dumps({"block": 1, "time": "2026-12-09T16:35:48.000Z"}) + "\n")
                fh.write(json.dumps({"block": 3, "time": "bad"}) + "\n")
            self.assertEqual(OV.snapshot_times(d), [t("2026-12-09T16:35:48"),
                                                    t("2026-12-10T09:00:12")])

    def test_malformed_line_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "commitments"))
            with open(os.path.join(d, "commitments", "index.jsonl"), "w") as fh:
                fh.write("{not json\n[1, 2]\n")
                fh.write(json.dumps({"block": 1, "time": "2026-12-09T16:35:48.000Z"}) + "\n")
            self.assertEqual(OV.snapshot_times(d), [t("2026-12-09T16:35:48")])


class RealDataLedgerTests(unittest.TestCase):
    """The ledger of the committed data, checked against its own inputs."""

    @classmethod
    def setUpClass(cls):
        cls.runs = jl("runs.json")["runs"]
        cls.blocks = {"recent": {"run_ids": jl("summary.json")["runs"]},
                      "seasonal": {"run_ids": jl("summary-seasonal.json")["runs"]}}
        cls.times = OV.snapshot_times(DATA)
        cls.led = OV.ledger(cls.runs, cls.blocks, cls.times)

    def test_index_has_snapshots_and_they_parse(self):
        with open(os.path.join(DATA, "commitments", "index.jsonl"), encoding="utf-8") as fh:
            lines = [json.loads(x) for x in fh if x.strip()]
        self.assertEqual(len(self.times), len(lines))

    def test_every_set_has_the_contract_fields(self):
        for k in ("recent", "seasonal"):
            r = self.led[k]
            for key in ("sources", "read_via_snapshot", "snapshot_eligible", "archive_crosscheck"):
                self.assertIn(key, r, (k, key))
            self.assertEqual(sorted(r["archive_crosscheck"]), ["differs", "match", "unavailable"])

    def test_counts_agree_with_runs_json(self):
        for k in ("recent", "seasonal"):
            r = self.led[k]
            ids = self.blocks[k]["run_ids"]
            via = sum(1 for i in ids if self.runs[i]["commitment"]["source"] == SNAP)
            self.assertEqual(r["read_via_snapshot"], via)
            self.assertEqual(r["sources"].get(SNAP, 0), via)
            self.assertEqual(sum(r["sources"].values()), len(ids))
            self.assertEqual(sum(r["archive_crosscheck"].values()), via)
            self.assertLessEqual(via, r["snapshot_eligible"])
            self.assertLessEqual(r["snapshot_eligible"], len(ids))

    def test_eligible_matches_an_independent_count(self):
        for k in ("recent", "seasonal"):
            n = 0
            for rid in self.blocks[k]["run_ids"]:
                s = datetime.datetime.strptime(rid, "%Y%m%d%H")
                lo, hi = s + datetime.timedelta(minutes=48), s + datetime.timedelta(minutes=389)
                read = self.runs[rid]["commitment"]["source"] == SNAP
                if read or any(lo <= x < hi for x in self.times):
                    n += 1
            self.assertEqual(self.led[k]["snapshot_eligible"], n)

    def test_runs_before_the_witness_began_are_not_eligible(self):
        first = self.times[0]
        for k in ("recent", "seasonal"):
            before = [i for i in self.blocks[k]["run_ids"]
                      if datetime.datetime.strptime(i, "%Y%m%d%H") + datetime.timedelta(hours=6, minutes=29) <= first]
            self.assertLessEqual(self.led[k]["snapshot_eligible"],
                                 len(self.blocks[k]["run_ids"]) - len(before))


if __name__ == "__main__":
    unittest.main()
