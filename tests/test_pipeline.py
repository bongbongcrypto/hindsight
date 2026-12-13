"""Offline tests for the scoring pipeline.

    python3 -I -m unittest discover -s tests

Standard-library tests always run. Tests that build a small HDF5 file need
h5py, numpy and blosc2 (installed only in GitHub Actions); they are skipped
elsewhere unless HINDSIGHT_REQUIRE_HEAVY=1, which turns a skip into a
failure.
"""

import datetime
import hashlib
import json
import math
import os
import struct
import tempfile
import unittest
import importlib.util

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "pipeline", "pipeline.py")
_spec = importlib.util.spec_from_file_location("pipeline", _PATH)
pl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pl)

try:
    import h5py
    import numpy as np
    import blosc2
    HEAVY = True
except ImportError:
    HEAVY = False

REQUIRE = os.environ.get("HINDSIGHT_REQUIRE_HEAVY") == "1"
if REQUIRE and not HEAVY:
    raise ImportError("heavy dependencies required but missing")


class PlacesTests(unittest.TestCase):
    def test_count_ids_continents(self):
        doc = pl.build_places()
        ps = doc["places"]
        self.assertGreaterEqual(len(ps), 40)
        self.assertEqual(len({p["id"] for p in ps}), len(ps))
        self.assertEqual({p["continent"] for p in ps},
                         {"Africa", "Asia", "Europe", "North America",
                          "South America", "Oceania", "Antarctica"})

    def test_snap(self):
        self.assertEqual(pl.snap(52.5, 13.4)[2:], (52.5, 13.5))
        self.assertEqual(pl.snap(-90.0, -180.0)[2:], (-90.0, -180.0))
        # longitude wraps instead of reaching 180
        self.assertEqual(pl.snap(0.0, 179.9)[3], -180.0)
        for p in pl.build_places()["places"]:
            self.assertLessEqual(abs(p["grid_latitude"] - p["latitude"]), 0.125)
            d = abs(p["grid_longitude"] - p["longitude"])
            self.assertLessEqual(min(d, 360 - d), 0.125)

    def test_committed_places_file_is_current(self):
        path = os.path.join(os.path.dirname(_PATH), "..", "data", "places.json")
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), pl.dumps(pl.build_places()))


class ScoringTests(unittest.TestCase):
    start = datetime.datetime(2026, 12, 4, 0)

    def key(self, i):
        return pl.fmt_time(self.start + datetime.timedelta(hours=i))

    def test_lead_day_boundaries(self):
        self.assertEqual([pl.lead_day(h) for h in (0, 23, 24, 47, 48, 360)],
                         [1, 1, 2, 2, 3, 16])

    def test_alignment_and_errors(self):
        zeus = [10.0 + i for i in range(48)]
        ifs = {self.key(i): 10.0 + i + 1.0 for i in range(48)}
        obs = {self.key(i): 10.0 + i + 0.5 for i in range(48)}
        res = pl.score_series(self.start, zeus, ifs, obs)
        self.assertEqual(res["scored_hours"], 48)
        d1 = pl.acc_out(1, res["days"][1])
        self.assertEqual(d1["hours"], 24)
        self.assertAlmostEqual(d1["zeus_mae_c"], 0.5)
        self.assertAlmostEqual(d1["ifs_mae_c"], 0.5)
        self.assertEqual(d1["tie_hours"], 24)
        self.assertEqual(d1["zeus_closer_hours"], 0)

    def test_time_shift_is_not_silently_accepted(self):
        # observation keyed one hour later must not match the same index
        zeus = [float(i) for i in range(24)]
        ifs = {self.key(i): float(i) for i in range(24)}
        obs = {self.key(i + 1): float(i) for i in range(24)}
        res = pl.score_series(self.start, zeus, ifs, obs)
        self.assertEqual(res["scored_hours"], 23)
        self.assertEqual(res["missing_hours"]["observed"], 1)
        d1 = pl.acc_out(1, res["days"][1])
        self.assertAlmostEqual(d1["zeus_mae_c"], 1.0)

    def test_missing_values_are_never_filled(self):
        zeus = [1.0, None, 3.0, 4.0]
        ifs = {self.key(0): 1.0, self.key(1): 1.0, self.key(2): None,
               self.key(3): 4.0}
        obs = {self.key(0): 2.0, self.key(1): 2.0, self.key(2): 2.0}
        res = pl.score_series(self.start, zeus, ifs, obs)
        self.assertEqual(res["scored_hours"], 1)      # only hour 0
        self.assertEqual(res["missing_hours"],
                         {"zeus": 1, "ifs": 1, "observed": 1})

    def test_nan_counts_as_missing(self):
        res = pl.score_series(self.start, [float("nan")],
                              {self.key(0): 1.0}, {self.key(0): 1.0})
        self.assertEqual(res["scored_hours"], 0)

    def test_closer_share(self):
        zeus = [0.0, 0.0, 5.0]
        ifs = {self.key(i): v for i, v in enumerate([3.0, 0.0, 1.0])}
        obs = {self.key(i): 0.0 for i in range(3)}
        res = pl.score_series(self.start, zeus, ifs, obs)
        o = pl.acc_out(1, res["days"][1])
        self.assertEqual((o["zeus_closer_hours"], o["ifs_closer_hours"],
                          o["tie_hours"]), (1, 1, 1))
        self.assertAlmostEqual(o["zeus_mae_c"], 5 / 3, places=3)

    def test_build_scores_pools_hours(self):
        places = [{"id": "a", "name": "A", "country": "X", "latitude": 0,
                   "longitude": 0, "grid_latitude": 0, "grid_longitude": 0}]
        run = "2026120400"
        pts = {run: {"zeus": {"a": [1.0] * 24}, "ifs": {"a": [2.0] * 24}}}
        obs = {"a": {self.key(i): 0.0 for i in range(24)}}
        scores, summary, scorable = pl.build_scores(places, {run}, pts, obs)
        row = scores["a"]["by_lead_day"][0]
        self.assertEqual((row["hours"], row["zeus_mae_c"], row["ifs_mae_c"]),
                         (24, 1.0, 2.0))
        self.assertEqual(scores["a"]["runs"][0]["scored_hours"], 24)
        self.assertEqual(summary["by_lead_day"][0]["zeus_closer_share"], 1.0)
        self.assertEqual(scorable[run], [24])


class SanityTests(unittest.TestCase):
    def world(self):
        places = pl.build_places()["places"]
        true_s, ifs_s, mir, sh = {}, {}, {}, {}

        def temp(lat, lon, h):
            # warm at the equator, cold at the poles, afternoon maximum at
            # local solar time 14:00 (UTC hour = 14 - lon/15)
            local = (h + lon / 15.0) % 24
            return (28 - 0.3 * abs(lat) - 0.3 * lat + 4 * math.cos(
                2 * math.pi * (local - 14) / 24) * (1 if abs(lat) < 80 else 0.2))

        for p in places:
            la, lo = p["grid_latitude"], p["grid_longitude"]
            lo180 = ((lo + 360.0) % 360.0) - 180.0
            true_s[p["id"]] = [temp(la, lo, h) for h in range(48)]
            ifs_s[p["id"]] = [v + 0.3 for v in true_s[p["id"]]]
            mir[p["id"]] = [temp(-la, lo, h) for h in range(48)]
            sh[p["id"]] = [temp(la, lo180, h) for h in range(48)]
        return places, true_s, mir, sh, ifs_s

    def test_correct_orientation_passes(self):
        places, t, m, s, f = self.world()
        ok, det = pl.sanity_check(places, t, m, s, f, 0)
        self.assertTrue(ok, det)

    def test_latitude_flip_fails(self):
        places, t, m, s, f = self.world()
        ok, det = pl.sanity_check(places, m, t, s, f, 0)  # data are mirrored
        self.assertFalse(ok, det)

    def test_longitude_shift_fails(self):
        places, t, m, s, f = self.world()
        ok, det = pl.sanity_check(places, s, m, t, f, 0)  # data shifted 180
        self.assertFalse(ok, det)

    def test_too_few_comparable_places_fails(self):
        places, t, m, s, f = self.world()
        f = {k: [None] * 48 for k in f}
        ok, det = pl.sanity_check(places, t, m, s, f, 0)
        self.assertFalse(ok)


class ChainTests(unittest.TestCase):
    HOTKEY = "5CnqnXiLxkTWiXfYkub4CheZFZgbodFmvUjWKnNJyBxPuinx"

    def value(self, block, temp_hash):
        raw = b"".join(bytes([i]) * 32 for i in (1, 2)) + bytes.fromhex(
            temp_hash) + bytes([4]) * 32
        short = bytes([9]) * 128
        return (struct.pack("<Q", 0) + struct.pack("<I", block) + b"\x08"
                + bytes([129]) + raw + bytes([129]) + short)

    def test_ss58_roundtrip(self):
        acct = pl.ss58_decode(self.HOTKEY)
        self.assertEqual(len(acct), 32)
        self.assertEqual(pl.witness.ss58(acct), self.HOTKEY)

    def test_ss58_bad_checksum(self):
        with self.assertRaises(pl.PipelineError):
            pl.ss58_decode(self.HOTKEY[:-1] + "y")

    def test_key_shape(self):
        k = pl.commitment_key(18, self.HOTKEY)
        self.assertEqual(len(k), pl.witness.KEY_LEN)

    def test_decode_and_variable_slot(self):
        h = "ab" * 32
        dec, why = pl.witness.decode_value(self.value(100, h), 100)
        self.assertIsNone(why)
        self.assertEqual(pl.commitment_hash_from_decoded(dec), h)
        self.assertEqual(
            pl.commitment_hash_from_decoded(dec, "100m_v_component_of_wind"),
            "02" * 32)

    def fake_post(self, block, h, calls):
        bh = "0x" + "cd" * 32
        key = "0x" + pl.commitment_key(18, self.HOTKEY).hex()
        now = "0x" + struct.pack("<Q", 1796214624000).hex()

        def post(url, body, timeout):
            req = json.loads(body)
            calls.append(req["method"])
            if req["method"] == "chain_getBlockHash":
                res = bh
            elif req["params"][0] == key:
                res = "0x" + self.value(block, h).hex()
            else:
                res = now
            return 200, {}, json.dumps({"jsonrpc": "2.0", "id": req["id"],
                                        "result": res}).encode()
        return post

    def make_rpc(self, block, h, calls):
        return lambda: pl.witness.Rpc(
            "http://x", 1e18, post=self.fake_post(block, h, calls),
            sleep=lambda s: None, min_interval=0)

    def record(self, block, h):
        return {"miner_hotkey": self.HOTKEY, "recomputed_hash": h,
                "header": {"block_hash_committed_at": block,
                           "prediction_hash": h}}

    def test_archive_path_verified(self):
        h = "ef" * 32
        rec = self.record(500, h)
        calls = []
        pl.verify_commitment(rec, "/nonexistent", self.make_rpc(500, h, calls),
                             datetime.datetime(2026, 12, 2, 12))
        c = rec["commitment"]
        self.assertEqual(c["status"], "header_matches_chain")
        self.assertEqual(c["source"], "archive node")
        self.assertEqual(c["block_time_utc"], "2026-12-02T12:30:24Z")
        self.assertEqual(c["minutes_after_model_start"], 30.4)
        self.assertTrue(c["equals_recomputed"])

    def test_mismatch_is_recorded(self):
        rec = self.record(500, "ef" * 32)
        pl.verify_commitment(rec, "/nonexistent",
                             self.make_rpc(500, "00" * 32, []),
                             datetime.datetime(2026, 12, 2, 12))
        self.assertEqual(rec["commitment"]["status"], "mismatch")
        self.assertFalse(rec["commitment"]["equals_header"])

    def test_chain_failure_is_not_verified_not_a_crash(self):
        def make():
            def post(url, body, timeout):
                return 200, {}, b"not json"
            return pl.witness.Rpc("http://x", 1e18, post=post,
                                  sleep=lambda s: None, min_interval=0,
                                  max_attempts=1)
        rec = self.record(500, "ef" * 32)
        pl.verify_commitment(rec, "/nonexistent", make,
                             datetime.datetime(2026, 12, 2, 12))
        self.assertEqual(rec["commitment"]["status"], "not_verified")

    def test_snapshot_path(self):
        h = "12" * 32
        value = self.value(777, h)
        dec, _ = pl.witness.decode_value(value, 900)
        snap = {"block_number": 900,
                "entries": [{"account_ss58": self.HOTKEY, "decoded": dec}]}
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "block-0000000900.json"), "w") as fh:
                json.dump(snap, fh)
            self.assertIsNone(pl.find_in_snapshots(d, self.HOTKEY, 778))
            res = pl.find_in_snapshots(d, self.HOTKEY, 777)
            self.assertEqual(res["source"], "SN19 witness snapshot")
            self.assertEqual(res["on_chain_hash"], h)
            rec = self.record(777, h)
            calls = []
            pl.verify_commitment(rec, d, self.make_rpc(777, h, calls),
                                 datetime.datetime(2026, 12, 11, 0))
            self.assertEqual(rec["commitment"]["source"],
                             "SN19 witness snapshot")
            self.assertEqual(rec["commitment"]["status"],
                             "header_matches_chain")

    # ---- snapshot path: archive cross-check, estimated time, file choice

    def snap_doc(self, set_block, h, snap_block=927,
                 chain_time="2026-12-02T13:00:24.000Z", crosscheck="match"):
        dec, _ = pl.witness.decode_value(self.value(set_block, h), snap_block)
        doc = {"block_number": snap_block,
               "entries": [{"account_ss58": self.HOTKEY, "decoded": dec}]}
        if chain_time is not None:
            doc["chain_time_utc"] = chain_time
        if crosscheck == "match":          # keys and values compared
            doc["crosscheck"] = {"status": "match", "values_sha256": "ab" * 32}
        elif crosscheck == "match_keys_only":   # a schema 1 file
            doc["crosscheck"] = {"status": "match"}
        elif crosscheck is not None:
            doc["crosscheck"] = {"status": crosscheck}
        return doc

    def write_snap(self, d, doc, name=None):
        name = name or "block-%010d.json" % doc["block_number"]
        with open(os.path.join(d, name), "w") as fh:
            json.dump(doc, fh)

    def down_rpc(self):
        def make():
            def post(url, body, timeout):
                return 200, {}, b"not json"
            return pl.witness.Rpc("http://x", 1e18, post=post,
                                  sleep=lambda s: None, min_interval=0,
                                  max_attempts=1)
        return make

    START = datetime.datetime(2026, 12, 2, 12)

    def test_snapshot_hit_is_always_crosschecked_against_the_archive(self):
        h = "12" * 32
        rec = self.record(500, h)
        calls = []
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, snap_block=650))
            pl.verify_commitment(rec, d, self.make_rpc(500, h, calls),
                                 self.START)
        c = rec["commitment"]
        self.assertEqual(c["source"], "SN19 witness snapshot")
        self.assertEqual(c["status"], "header_matches_chain")
        self.assertEqual(c["archive_crosscheck"],
                         {"status": "match", "archive_hash": h,
                          "archive_set_at_block": 500})
        self.assertIn("state_getStorage", calls)   # the archive was read
        self.assertEqual(c["block_time_source"], "archive node")
        self.assertEqual(c["minutes_after_model_start"], 30.4)
        # snapshot taken 150 blocks (30 min) after the commitment was set
        self.assertEqual(c["witnessed_after_set_minutes"], 30.0)

    def test_archive_differs_is_a_mismatch_and_exit_code_5(self):
        h = "12" * 32
        rec = self.record(500, h)
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, snap_block=650))
            # the archive node holds another hash for the same set block
            pl.verify_commitment(rec, d, self.make_rpc(500, "34" * 32, []),
                                 self.START)
        c = rec["commitment"]
        self.assertEqual(c["source"], "SN19 witness snapshot")
        self.assertEqual(c["status"], "mismatch")
        self.assertEqual(c["archive_crosscheck"]["status"], "differs")
        self.assertEqual(c["archive_crosscheck"]["archive_hash"], "34" * 32)
        # the header equals the snapshot, so only the cross-check failed
        self.assertTrue(c["equals_header"])
        rec["recomputed_equals_header"] = True
        self.assertEqual(pl.classify({"r": rec}, {})[0], pl.RC_MISMATCH)
        self.assertTrue(pl.commitment_settled(rec))

    def test_archive_set_block_differs_is_a_mismatch(self):
        h = "12" * 32
        rec = self.record(500, h)
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, snap_block=650))
            # same hash, but the archive says it was set at another block
            pl.verify_commitment(rec, d, self.make_rpc(499, h, []),
                                 self.START)
        c = rec["commitment"]
        self.assertEqual(c["status"], "mismatch")
        self.assertEqual(c["archive_crosscheck"]["status"], "differs")
        self.assertEqual(c["archive_crosscheck"]["archive_set_at_block"], 499)

    def test_archive_down_estimates_minutes_and_keeps_the_source(self):
        h = "12" * 32
        rec = self.record(500, h)
        with tempfile.TemporaryDirectory() as d:
            # snapshot 150 blocks after the set block, chain time 06:20:00
            self.write_snap(d, self.snap_doc(
                500, h, snap_block=650, chain_time="2026-12-02T12:50:00.000Z"))
            pl.verify_commitment(rec, d, self.down_rpc(), self.START)
        c = rec["commitment"]
        self.assertEqual(c["source"], "SN19 witness snapshot")
        self.assertEqual(c["status"], "header_matches_chain")
        self.assertEqual(c["archive_crosscheck"],
                         {"status": "unavailable", "archive_hash": None,
                          "archive_set_at_block": None})
        self.assertEqual(c["block_time_source"],
                         "estimated from snapshot (12 s per block)")
        # 12:50:00 minus 150 blocks of 12 s = 12:20:00, 20 min after start
        self.assertEqual(c["block_time_utc"], "2026-12-02T12:20:00Z")
        self.assertEqual(c["minutes_after_model_start"], 20.0)
        self.assertEqual(c["witnessed_after_set_minutes"], 30.0)
        self.assertFalse(pl.commitment_settled(rec))   # retried later
        rc, counts, which = pl.classify({"r": dict(rec,
            recomputed_equals_header=True)}, {})
        self.assertEqual((rc, counts["crosscheck_unavailable"]), (0, 1))
        self.assertEqual(which["crosscheck"], ["r"])

    def test_archive_failure_without_snapshot_time_still_not_a_crash(self):
        h = "12" * 32
        rec = self.record(500, h)
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, chain_time=None))
            pl.verify_commitment(rec, d, self.down_rpc(), self.START)
        c = rec["commitment"]
        self.assertEqual(c["archive_crosscheck"]["status"], "unavailable")
        self.assertNotIn("minutes_after_model_start", c)
        self.assertFalse(pl.commitment_settled(rec))

    def test_skip_rule(self):
        def rec(status, cross=None):
            c = {"status": status}
            if cross:
                c["archive_crosscheck"] = {"status": cross}
            return {"commitment": c}
        self.assertTrue(pl.commitment_settled(rec("header_matches_chain")))
        self.assertTrue(pl.commitment_settled(
            rec("header_matches_chain", "match")))
        self.assertTrue(pl.commitment_settled(rec("mismatch")))
        self.assertFalse(pl.commitment_settled(
            rec("header_matches_chain", "unavailable")))
        self.assertFalse(pl.commitment_settled(rec("not_verified")))
        self.assertFalse(pl.commitment_settled({}))

    def test_retry_replaces_an_unavailable_crosscheck(self):
        h = "12" * 32
        rec = self.record(500, h)
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, snap_block=650))
            pl.verify_commitment(rec, d, self.down_rpc(), self.START)
            self.assertFalse(pl.commitment_settled(rec))
            pl.verify_commitment(rec, d, self.make_rpc(500, h, []),
                                 self.START)
        self.assertEqual(rec["commitment"]["archive_crosscheck"]["status"],
                         "match")
        self.assertEqual(rec["commitment"]["block_time_source"],
                         "archive node")
        self.assertTrue(pl.commitment_settled(rec))

    def test_crosscheck_match_file_is_preferred_then_earliest(self):
        h = "12" * 32
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, snap_block=600,
                                             crosscheck=None))
            self.write_snap(d, self.snap_doc(500, h, snap_block=610,
                                             crosscheck="match_keys_only"))
            self.write_snap(d, self.snap_doc(500, h, snap_block=620,
                                             crosscheck="unavailable"))
            self.write_snap(d, self.snap_doc(500, h, snap_block=700,
                                             crosscheck="match"))
            self.write_snap(d, self.snap_doc(500, h, snap_block=710,
                                             crosscheck="match"))
            res = pl.find_in_snapshots(d, self.HOTKEY, 500)
            # a match that compared the values beats an earlier keys-only one
            self.assertEqual(res["snapshot_block"], 700)
            self.assertEqual(res["snapshot_crosscheck"], "match")
            os.remove(os.path.join(d, "block-0000000700.json"))
            os.remove(os.path.join(d, "block-0000000710.json"))
            res = pl.find_in_snapshots(d, self.HOTKEY, 500)
            self.assertEqual(res["snapshot_block"], 610)   # keys-only match
            os.remove(os.path.join(d, "block-0000000610.json"))
            res = pl.find_in_snapshots(d, self.HOTKEY, 500)
            self.assertEqual(res["snapshot_block"], 600)   # earliest

    def test_malformed_entry_does_not_stop_the_index(self):
        h = "12" * 32
        with tempfile.TemporaryDirectory() as d:
            good = self.snap_doc(500, h, snap_block=650)
            bad = self.snap_doc(500, h, snap_block=640)
            other = json.loads(json.dumps(bad["entries"][0]))
            other["account_ss58"] = "5Other"
            other["decoded"]["fields"][0]["hex"] = "00"   # 1 byte, not 128
            # the same hotkey and block, malformed, in an earlier snapshot
            twin = json.loads(json.dumps(other))
            twin["account_ss58"] = self.HOTKEY
            bad["entries"] = [other, twin]
            self.write_snap(d, bad)
            self.write_snap(d, good)
            idx = pl.SnapshotIndex(d)             # must not raise
            self.assertEqual(idx.files, 2)
            res = idx.find(self.HOTKEY, 500)
            # the malformed copy is skipped, the good one resolves
            self.assertEqual(res["snapshot_block"], 650)
            self.assertEqual(res["on_chain_hash"], h)
            self.assertIsNone(idx.find("5Other", 500))
            rec = self.record(500, h)
            pl.verify_commitment(rec, d, self.make_rpc(500, h, []), self.START)
            self.assertEqual(rec["commitment"]["status"],
                             "header_matches_chain")

    def test_index_is_built_once_and_reused(self):
        h = "12" * 32
        with tempfile.TemporaryDirectory() as d:
            self.write_snap(d, self.snap_doc(500, h, snap_block=650))
            idx = pl.SnapshotIndex(d)
            self.assertEqual(idx.files, 1)
        # the directory is gone: runs are resolved from the built index
        rec = self.record(500, h)
        pl.verify_commitment(rec, d, self.make_rpc(500, h, []), self.START,
                             idx)
        self.assertEqual(rec["commitment"]["source"], "SN19 witness snapshot")
        self.assertIsNone(idx.find(self.HOTKEY, 501))
        self.assertIsNone(pl.SnapshotIndex(d).find(self.HOTKEY, 500))


class RealSnapshotTests(unittest.TestCase):
    """One real committed snapshot (taken from the SN19 state at block
    9700897). Its commitments were also read from the public archive node
    at each set-at block and agreed for all 52 hotkeys (hash and block)."""

    FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                        "data", "commitments", "block-0009700897.json")
    HOTKEY = "5FkF684znSsYy1bjsaTDYpZDYN983Z5kavsvv6bNYyuNZQHy"

    def doc(self):
        with open(self.FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def test_every_entry_decodes_to_a_32_byte_hash(self):
        d = self.doc()
        self.assertEqual(d["entry_count"], len(d["entries"]))
        for e in d["entries"]:
            dec = e["decoded"]
            h = pl.commitment_hash_from_decoded(dec)
            self.assertEqual(len(h), 64)
            # decoding the raw stored value again gives the stored result
            again, _ = pl.witness.decode_value(
                bytes.fromhex(e["value"]), dec["set_at_block"])
            self.assertEqual(again["fields"], dec["fields"])
            self.assertEqual(again["set_at_block"], dec["set_at_block"])

    def test_lookup_finds_the_archive_confirmed_value(self):
        with tempfile.TemporaryDirectory() as t:
            with open(os.path.join(t, "block-0009700897.json"), "w",
                      encoding="utf-8") as fh:
                json.dump(self.doc(), fh)
            res = pl.find_in_snapshots(t, self.HOTKEY, 9700800)
            self.assertIsNotNone(res)
            self.assertEqual(res["source"], "SN19 witness snapshot")
            self.assertEqual(res["set_at_block"], 9700800)
            self.assertEqual(res["on_chain_hash"],
                             "4faa3c646443f4dd6e19f5b26a882557"
                             "313abf4fc581bddf96a03d3269c0800b")
            # a different set-at block is not a match
            self.assertIsNone(pl.find_in_snapshots(t, self.HOTKEY, 9700801))

    def test_lookup_over_the_real_directory(self):
        # the real folder, not a copy of one file: an older malformed
        # snapshot would raise here, and every file must give the same hash
        real = os.path.dirname(self.FILE)
        res = pl.find_in_snapshots(real, self.HOTKEY, 9700800)
        self.assertEqual(res["on_chain_hash"],
                         "4faa3c646443f4dd6e19f5b26a882557"
                         "313abf4fc581bddf96a03d3269c0800b")

    def test_every_set_block_in_the_real_directory_resolves(self):
        # Limit: this walks the snapshot entries themselves, so it checks
        # the index and the hash, not run records (data/runs.json has no run
        # in a covered cycle yet).
        # each (hotkey, set-at block) in each committed snapshot is found
        # again through the index, and every snapshot that holds the same
        # commitment holds the same hash (the covered commit cycles)
        real = os.path.dirname(self.FILE)
        idx = pl.SnapshotIndex(real)
        self.assertGreater(idx.files, 5)
        hashes = {}
        for name in sorted(n for n in os.listdir(real)
                           if n.startswith("block-") and n.endswith(".json")):
            with open(os.path.join(real, name), encoding="utf-8") as fh:
                doc = json.load(fh)
            for e in doc["entries"]:
                dec = e.get("decoded")
                if not dec:
                    continue
                key = (e["account_ss58"], dec["set_at_block"])
                h = pl.commitment_hash_from_decoded(dec)
                hashes.setdefault(key, set()).add(h)
                res = idx.find(*key)
                self.assertIsNotNone(res, (name, key))
                self.assertEqual(res["source"], "SN19 witness snapshot")
        self.assertGreater(len(hashes), 100)
        # a file whose cross-check compared the values wins over the older
        # keys-only files (the first witnessed cycle is in both kinds)
        shared = [k for k, v in idx.by_key.items()
                  if any(c[0][0] == 0 for c in v) and any(c[0][0] == 1 for c in v)]
        self.assertGreater(len(shared), 10)
        for key in shared:
            self.assertEqual(idx.find(*key)["snapshot_crosscheck"], "match")
            self.assertEqual(
                idx.find(*key)["snapshot_file"],
                min(c[0] for c in idx.by_key[key] if c[0][0] == 0)[2])
        first = os.path.join(real, "block-0009685828.json")
        with open(first, encoding="utf-8") as fh:
            old_doc = json.load(fh)
        again = [e for e in old_doc["entries"] if e.get("decoded") and
                 any(c[1]["snapshot_file"] == "block-0009685911.json" for c in
                     idx.by_key[(e["account_ss58"], e["decoded"]["set_at_block"])])]
        self.assertGreater(len(again), 10)
        for e in again:
            res = idx.find(e["account_ss58"], e["decoded"]["set_at_block"])
            self.assertEqual(res["snapshot_file"], "block-0009685911.json")
        for key, found in hashes.items():
            self.assertEqual(len(found), 1, key)
            self.assertEqual(idx.find(*key)["on_chain_hash"],
                             next(iter(found)))

    def test_every_real_snapshot_decodes(self):
        real = os.path.dirname(self.FILE)
        names = sorted(n for n in os.listdir(real)
                       if n.startswith("block-") and n.endswith(".json"))
        self.assertGreater(len(names), 5)
        decoded = 0
        for name in names:
            with open(os.path.join(real, name), encoding="utf-8") as fh:
                d = json.load(fh)
            self.assertEqual(d["entry_count"], len(d["entries"]), name)
            for e in d["entries"]:
                if e.get("decoded"):
                    self.assertEqual(
                        len(pl.commitment_hash_from_decoded(e["decoded"])),
                        64, name)
                    decoded += 1
        self.assertGreater(decoded, 100)


class LabelAndExitCodeTests(unittest.TestCase):
    """Findings: the chain check must not be called "verified" for the file;
    a header/chain mismatch must always fail; an unread chain must be
    counted; the data-to-hash link is reported separately."""

    def rec(self, status, recomputed_ok=False, eq_recomputed=False):
        return {"recomputed_equals_header": recomputed_ok,
                "commitment": {"status": status,
                               "equals_recomputed": eq_recomputed}}

    def test_no_run_is_called_verified(self):
        self.assertNotIn("verified", (pl.CHAIN_OK, "mismatch", "not_verified"))
        self.assertEqual(pl.LEGACY_STATUS["verified"], pl.CHAIN_OK)

    def test_legacy_status_is_renamed(self):
        recs = {"a": {"commitment": {"status": "verified"}}}
        pl.migrate_records(recs)
        self.assertEqual(recs["a"]["commitment"]["status"], pl.CHAIN_OK)

    def test_data_link_needs_recomputed_hash(self):
        self.assertEqual(pl.data_link_status(
            self.rec(pl.CHAIN_OK, False, False)), "not_reproduced")
        self.assertEqual(pl.data_link_status(
            self.rec(pl.CHAIN_OK, True, True)), "reproduced")
        self.assertEqual(pl.data_link_status(
            self.rec(pl.CHAIN_OK, True, False)), "not_reproduced")

    def test_exit_codes(self):
        ok = {"a": self.rec(pl.CHAIN_OK, True, True)}
        self.assertEqual(pl.classify(ok, {})[0], 0)
        recipe = {"a": self.rec(pl.CHAIN_OK, False)}
        self.assertEqual(pl.classify(recipe, {})[0], pl.RC_RECIPE)
        mism = {"a": self.rec("mismatch", False)}
        rc, counts, _ = pl.classify(mism, {})
        self.assertEqual((rc, counts["commitment_mismatch"]),
                         (pl.RC_MISMATCH, 1))
        # a mismatch outranks failed runs and the recipe warning
        self.assertEqual(pl.classify(mism, {"b": "x"})[0], pl.RC_MISMATCH)
        self.assertEqual(pl.classify(recipe, {"b": "x"})[0],
                         pl.RC_FAILED_RUNS)

    def test_unverified_chain_is_counted(self):
        recs = {"a": self.rec("not_verified", True, False),
                "b": self.rec(pl.CHAIN_OK, True, True)}
        rc, counts, which = pl.classify(recs, {})
        self.assertEqual(counts["commitment_unverified"], 1)
        self.assertEqual(which["unverified"], ["a"])


class LeadZeroAndPoolingTests(unittest.TestCase):
    """Findings: report the lead-0 error and a debiased view; label how many
    runs stand behind each lead day; offer a common-run-set view."""

    PL = [{"id": "a", "name": "A", "country": "X", "latitude": 0,
           "longitude": 0, "grid_latitude": 0, "grid_longitude": 0}]

    def build(self, run_specs, obs_value=0.0, zeus_fn=None, ifs_fn=None):
        points, obs = {}, {"a": {}}
        for run, steps in run_specs.items():
            start = pl.parse_run(run)
            points[run] = {
                "zeus": {"a": [zeus_fn(i) for i in range(steps)]},
                "ifs": {"a": [ifs_fn(i) for i in range(steps)]}}
            for i in range(steps):
                obs["a"][pl.fmt_time(start + datetime.timedelta(hours=i))] \
                    = obs_value
        return pl.build_scores(self.PL, set(points), points, obs)

    def test_constant_offset_is_removed_by_debiasing(self):
        # IFS sits 2 degrees above the observation at every hour, Zeus is
        # exact: the plain IFS error is 2, the debiased one 0
        _, summary, _ = self.build({"2026120400": 48, "2026120500": 48},
                                   zeus_fn=lambda i: 0.0,
                                   ifs_fn=lambda i: 2.0)
        d1 = summary["by_lead_day"][0]
        self.assertEqual(d1["ifs_mae_c"], 2.0)
        self.assertEqual(d1["ifs_mae_debiased_c"], 0.0)
        self.assertEqual(d1["zeus_mae_debiased_c"], 0.0)
        # the error is already there at lead hour 0, so it does not grow
        self.assertEqual(summary["lead_hour_0"]["ifs_mae_c"], 2.0)
        self.assertEqual(summary["by_lead_day"][1]["ifs_mae_minus_early_c"],
                         0.0)

    def test_growth_with_lead_is_not_debiased_away(self):
        # error grows by 0.1 per hour: lead-0..5 offset is 0.25 only
        _, summary, _ = self.build({"2026120400": 48, "2026120600": 48},
                                   zeus_fn=lambda i: 0.1 * i,
                                   ifs_fn=lambda i: 0.0)
        d2 = summary["by_lead_day"][1]
        self.assertGreater(d2["zeus_mae_debiased_c"], 3.0)
        self.assertGreater(d2["zeus_mae_minus_early_c"], 3.0)

    def test_run_counts_and_display_rule(self):
        # 4 runs reach lead day 1 and 2; only one reaches lead day 3
        specs = {"2026120400": 72, "2026120406": 48, "2026120412": 48,
                 "2026120418": 48}
        scores, summary, _ = self.build(specs, zeus_fn=lambda i: 1.0,
                                        ifs_fn=lambda i: 1.0)
        rows = {r["lead_day"]: r for r in summary["by_lead_day"]}
        self.assertEqual([rows[d]["runs"] for d in (1, 2, 3)], [4, 4, 1])
        self.assertEqual([rows[d]["shown_by_default"] for d in (1, 2, 3)],
                         [True, True, False])
        self.assertTrue(rows[2]["complete_days"])
        self.assertEqual(rows[3]["place_runs"], 1)

    def test_partial_lead_day_is_flagged(self):
        _, summary, _ = self.build({"2026120400": 30},
                                   zeus_fn=lambda i: 1.0,
                                   ifs_fn=lambda i: 1.0)
        rows = {r["lead_day"]: r for r in summary["by_lead_day"]}
        self.assertTrue(rows[1]["complete_days"])
        self.assertFalse(rows[2]["complete_days"])
        self.assertEqual(rows[2]["hours"], 6)

    def test_common_run_set_uses_the_same_runs_for_every_day(self):
        specs = {"2026120400": 72, "2026120406": 72, "2026120412": 72,
                 "2026120418": 24}
        # the run that stops after lead day 1 must not enter days 2 and 3
        _, summary, _ = self.build(specs, zeus_fn=lambda i: 1.0,
                                   ifs_fn=lambda i: 1.0)
        common = summary["common_run_set"]
        self.assertEqual(common["through_lead_day"], 3)
        self.assertEqual(common["runs"],
                         ["2026120400", "2026120406", "2026120412"])
        self.assertEqual([r["runs"] for r in common["by_lead_day"]],
                         [3, 3, 3])
        self.assertEqual([r["runs"] for r in summary["by_lead_day"]],
                         [4, 3, 3])

    def test_no_common_set_when_too_few_runs(self):
        _, summary, _ = self.build({"2026120400": 48},
                                   zeus_fn=lambda i: 0.0,
                                   ifs_fn=lambda i: 0.0)
        self.assertIsNone(summary["common_run_set"])

    def test_missing_observation_is_not_filled_in_bias(self):
        # observations missing at lead hours 0..5: no offset can be
        # estimated, the debiased fields stay missing instead of 0
        specs = {"2026120400": 48}
        points = {"2026120400": {"zeus": {"a": [1.0] * 48},
                                 "ifs": {"a": [1.0] * 48}}}
        start = pl.parse_run("2026120400")
        obs = {"a": {pl.fmt_time(start + datetime.timedelta(hours=i)): 0.0
                     for i in range(6, 48)}}
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        row = summary["by_lead_day"][0]
        self.assertIsNone(row["zeus_mae_debiased_c"])
        self.assertEqual(row["zeus_mae_c"], 1.0)
        self.assertIsNone(summary["lead_hour_0"])


class OutOfSampleAndBootstrapTests(unittest.TestCase):
    """Leave-one-run-out offsets, the diurnal variant and the bootstrap."""

    PL = LeadZeroAndPoolingTests.PL

    def make(self, specs):
        """specs: {run: (zeus_fn, ifs_fn)}; 120 hours each, observation 0."""
        points, obs = {}, {"a": {}}
        for run, (zf, ff) in specs.items():
            start = pl.parse_run(run)
            points[run] = {"zeus": {"a": [zf(start.hour + i) for i in range(120)]},
                           "ifs": {"a": [ff(start.hour + i) for i in range(120)]}}
            for i in range(120):
                obs["a"][pl.fmt_time(start + datetime.timedelta(hours=i))] \
                    = 0.0
        return points, obs

    def test_offset_comes_from_the_other_runs_only(self):
        # run A is 1 degree too warm, run B 3: scored on A the offset is
        # B's 3, on B it is A's 1 (in-sample would be 2 for both)
        points, obs = self.make({"2026120400": (lambda h: 1.0, lambda h: 0.0),
                                 "2026120600": (lambda h: 3.0, lambda h: 0.0)})
        scores, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        d1 = summary["by_lead_day"][0]
        self.assertEqual(d1["zeus_mae_debiased_c"], 2.0)    # (|1-3| + |3-1|)/2
        self.assertEqual(d1["zeus_mae_debiased_insample_c"], 1.0)
        self.assertEqual(d1["zeus_mae_c"], 2.0)
        self.assertEqual(scores["a"]["offset_from_era5_early_c"]["zeus"], 2.0)

    def test_diurnal_offset_needs_the_whole_day_covered(self):
        import math
        diurnal = lambda h: 2.0 * math.cos(2 * math.pi * h / 24.0)
        four = {r: (lambda h: 0.0, diurnal) for r in
                ("2026120400", "2026120406", "2026120412", "2026120418",
                 "2026120500", "2026120506", "2026120512", "2026120518")}
        points, obs = self.make(four)
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        d1 = summary["by_lead_day"][0]
        # a pure first harmonic is removed exactly by the diurnal variant
        self.assertAlmostEqual(d1["ifs_mae_debiased_diurnal_c"], 0.0, 4)
        self.assertGreater(d1["ifs_mae_debiased_c"], 0.5)
        # runs that all start at 00 UTC cover 6 hours of the day only
        two = {r: (lambda h: 0.0, diurnal) for r in
               ("2026120400", "2026120500", "2026120600")}
        points, obs = self.make(two)
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertIsNone(summary["by_lead_day"][0]
                          ["ifs_mae_debiased_diurnal_c"])
        self.assertIsNotNone(summary["by_lead_day"][0]["ifs_mae_debiased_c"])

    def test_bootstrap_is_deterministic_and_resamples_runs(self):
        specs = {"20261204%02d" % h: (lambda h, k=k: 0.5 + 0.1 * k,
                                      lambda h: 1.5)
                 for k, h in enumerate((0, 6, 12, 18))}
        specs.update({"20261205%02d" % h: (lambda h, k=k: 0.2 * k,
                                           lambda h: 1.0)
                      for k, h in enumerate((0, 6, 12, 18))})
        points, obs = self.make(specs)
        _, s1, _ = pl.build_scores(self.PL, set(points), points, obs)
        _, s2, _ = pl.build_scores(self.PL, set(points), points, obs)
        ci = s1["by_lead_day"][0]["ci90"]
        self.assertEqual(ci, s2["by_lead_day"][0]["ci90"])
        self.assertEqual(ci["resamples"], pl.BOOTSTRAP_RESAMPLES)
        lo, hi = ci["gap_c"]
        self.assertLessEqual(lo, hi)
        row = s1["by_lead_day"][0]
        self.assertLessEqual(lo, row["ifs_mae_c"] - row["zeus_mae_c"] + 1e-9)
        self.assertGreaterEqual(hi, row["ifs_mae_c"] - row["zeus_mae_c"] - 1e-9)
        self.assertFalse(ci["gap_includes_zero"])
        self.assertIsNotNone(s1["lead_hour_0"]["ci90"])

    def test_samples_on_the_scored_days_hours_are_left_out(self):
        # B starts six hours after A, so B's lead hours 0..5 fall on hours
        # A is scored on at lead day 1: they share ERA5 values and must not
        # fit A's offset. With only each other to learn from, neither run
        # has an offset at lead day 1.
        points, obs = self.make({"2026120400": (lambda h: 1.0, lambda h: 0.0),
                                 "2026120406": (lambda h: 3.0, lambda h: 0.0)})
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        d1 = summary["by_lead_day"][0]
        self.assertIsNone(d1["zeus_mae_debiased_c"])
        self.assertEqual(d1["zeus_mae_c"], 2.0)

    def test_growth_of_the_gap_from_lead_hour_0(self):
        # IFS error equals the Zeus error plus 1 at lead hour 0 and plus 2
        # from then on: the raw gap grows by 1 in every resample
        specs = {}
        for k, run in enumerate(("2026120400", "2026120500", "2026120600",
                                 "2026120700", "2026120800")):
            specs[run] = (lambda h: 0.0,
                          lambda h, s=run: 1.0 if h % 24 == 0 else 2.0)
        points, obs = self.make(specs)
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        g = summary["common_run_set"]["gap_growth"]
        self.assertEqual([r["lead_day"] for r in g], [1, 2, 3, 4, 5])
        self.assertAlmostEqual(g[1]["gap_lead_hour_0_c"], 1.0, 3)
        self.assertAlmostEqual(g[1]["gap_c"], 1.9583, 3)
        self.assertAlmostEqual(g[1]["growth_c"], 0.9583, 3)
        self.assertFalse(g[1]["growth_includes_zero"])

    def test_gap_interval_includes_zero_when_models_are_equal(self):
        # alternating sign of the gap from run to run, mean 0
        specs = {}
        for k, h in enumerate((0, 6, 12, 18)):
            sign = 1 if k % 2 else -1
            specs["20261204%02d" % h] = (lambda h, s=sign: 1.0 + 0.5 * s,
                                         lambda h, s=sign: 1.0 - 0.5 * s)
            specs["20261205%02d" % h] = (lambda h, s=sign: 1.0 - 0.5 * s,
                                         lambda h, s=sign: 1.0 + 0.5 * s)
        points, obs = self.make(specs)
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        ci = summary["by_lead_day"][0]["ci90"]
        self.assertTrue(ci["gap_includes_zero"])

    def test_too_few_runs_get_no_interval(self):
        points, obs = self.make({"2026120400": (lambda h: 0.0, lambda h: 1.0),
                                 "2026120406": (lambda h: 0.0, lambda h: 1.0)})
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertIsNone(summary["by_lead_day"][0]["ci90"])

    def test_deep_lead_days_and_common_set_cap(self):
        # runs of 361 hours reach lead day 16 (one hour); the common set
        # stops at day 15
        specs = {}
        points, obs = {}, {"a": {}}
        for run in ("2026060100", "2026060200", "2026060300"):
            start = pl.parse_run(run)
            points[run] = {"zeus": {"a": [0.0] * 361}, "ifs": {"a": [1.0] * 361}}
            for i in range(361):
                obs["a"][pl.fmt_time(start + datetime.timedelta(hours=i))] = 0.0
        _, summary, _ = pl.build_scores(self.PL, set(points), points, obs)
        days = [r["lead_day"] for r in summary["by_lead_day"]]
        self.assertEqual(days, list(range(1, 17)))
        self.assertEqual(summary["common_run_set"]["through_lead_day"], 15)
        self.assertFalse(summary["by_lead_day"][15]["complete_days"])
    # ---------------------------------------------- start-date interval

    def four_runs_per_date(self, per_date_ifs, zeus=0.0, dates=None):
        """Runs 00/06/12/18 on each date; Zeus constant, IFS constant per
        date (observation 0, so the raw gap on a date is IFS - Zeus)."""
        specs = {}
        for i, v in enumerate(per_date_ifs):
            day = dates[i] if dates else "20261204"[:-2] + "%02d" % (4 + i)
            for h in (0, 6, 12, 18):
                specs["%s%02d" % (day, h)] = (lambda x: zeus,
                                              lambda x, v=v: v)
        return self.make(specs)

    def test_start_date_interval_is_wider_than_run_interval(self):
        points, obs = self.four_runs_per_date([1.0, 3.0])
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        ci = s["by_lead_day"][0]["ci90"]
        # exact enumeration of 2 dates: outcomes 1, 2, 2, 3
        self.assertEqual(ci["by_start_date"]["gap_c"], [1.0, 3.0])
        self.assertEqual(ci["by_start_date"]["dates"], 2)
        self.assertEqual(ci["by_start_date"]["unit_resampled"], "start dates")
        run_lo, run_hi = ci["gap_c"]
        self.assertGreater(ci["by_start_date"]["gap_c"][1] - 1.0,
                           run_hi - run_lo)
        self.assertIn("by_start_date", s["lead_hour_0"]["ci90"])
        self.assertIn("by_start_date", s["lead_hours_early"]["ci90"])
        self.assertTrue(s["bootstrap"]["start_date_blocks"]["separate_interval"])
        self.assertEqual(s["bootstrap"]["start_date_blocks"]["runs"], 8)

    def test_start_date_interval_is_exact_and_seedless(self):
        specs = {}
        for d, v in (("20261204", 0.5), ("20261205", 1.5), ("20261206", 2.5)):
            for k, h in enumerate((0, 6, 12, 18)):
                specs[d + "%02d" % h] = (lambda x: 0.0,
                                         lambda x, v=v, k=k: v + 0.1 * k)
        points, obs = self.make(specs)
        _, a, _ = pl.build_scores(self.PL, set(points), points, obs)
        old = pl.BOOTSTRAP_SEED
        pl.BOOTSTRAP_SEED = old + 7
        pl._DRAWS.clear()
        try:
            _, b, _ = pl.build_scores(self.PL, set(points), points, obs)
        finally:
            pl.BOOTSTRAP_SEED = old
            pl._DRAWS.clear()
        ra, rb = a["by_lead_day"][0]["ci90"], b["by_lead_day"][0]["ci90"]
        self.assertEqual(ra["by_start_date"], rb["by_start_date"])
        self.assertNotEqual(ra["seed"], rb["seed"])
        self.assertNotIn("seed", ra["by_start_date"])

    def test_one_run_per_date_has_no_start_date_interval(self):
        specs = {"202612%02d00" % d: (lambda x: 0.0,
                                      lambda x, v=0.5 * d: v)
                 for d in range(1, 6)}
        points, obs = self.make(specs)
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertNotIn("by_start_date", s["by_lead_day"][0]["ci90"])
        self.assertNotIn("by_start_date", s["lead_hour_0"]["ci90"])
        blk = s["bootstrap"]["start_date_blocks"]
        self.assertFalse(blk["separate_interval"])
        self.assertEqual((blk["dates"], blk["runs"]), (5, 5))
        # the claim in the docs: with one run per date the exact start-date
        # interval is the run interval (up to the Monte Carlo error of the
        # seeded run bootstrap). Force the guard open to compare.
        run_list = sorted(points)
        accs = {r: pl.new_acc() for r in run_list}
        by_run = None
        per = {}
        for r in run_list:
            start = pl.parse_run(r)
            per[("a", r)] = pl.score_series(
                start, points[r]["zeus"]["a"],
                pl._ifs_map(start, points[r]["ifs"]["a"]), obs["a"], None)
        by_run = pl._by_run(per, set(run_list))
        accs = by_run[1]
        dates = [r[:8] for r in run_list]
        self.assertIsNone(pl.date_block_ci(run_list, accs, dates))
        old = pl.block_dates_usable
        pl.block_dates_usable = lambda rl, ds: True
        try:
            exact = pl.date_block_ci(run_list, accs, dates)
        finally:
            pl.block_dates_usable = old
        run_ci = pl.bootstrap_row(run_list, accs)
        for a, b in zip(exact["gap_c"], run_ci["gap_c"]):
            self.assertAlmostEqual(a, b, delta=0.03)

    def test_per_place_rows_have_no_start_date_key(self):
        points, obs = self.four_runs_per_date([1.0, 3.0])
        scores, _, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertNotIn("by_start_date", scores["a"]["by_lead_day"][0]["ci90"])
        self.assertNotIn("by_start_date", json.dumps(scores))

    def test_date_quantile_convention_on_small_case(self):
        points, obs = self.four_runs_per_date([1.0, 2.0, 3.0, 4.0])
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        got = s["by_lead_day"][0]["ci90"]["by_start_date"]["gap_c"]
        # independent count of all 256 ordered draws of 4 dates
        import itertools
        means = sorted(sum(c) / 4.0 for c in
                       itertools.product((1, 2, 3, 4), repeat=4))
        lo = means[int(math.ceil(0.05 * 256)) - 1]
        hi = means[int(math.ceil(0.95 * 256)) - 1]
        self.assertEqual(got, [lo, hi])
        self.assertEqual(got, [1.5, 3.5])    # smallest value with >=5% / >=95%

    def test_one_date_gives_no_field(self):
        # all runs on one date
        points, obs = self.four_runs_per_date([1.0], dates=["20261204"])
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertNotIn("by_start_date", s["by_lead_day"][0]["ci90"])
        self.assertIn("fewer than 2", s["bootstrap"]["start_date_blocks"]["note"])

    def nine_dates(self, n_dates, value=float):
        """n_dates dates, two runs each (00 and 12 UTC); IFS error =
        value(day of month), Zeus 0, so the raw gap on a date is that value."""
        specs = {}
        for d in range(1, n_dates + 1):
            for h in (0, 12):
                specs["202612%02d%02d" % (d, h)] = (lambda x: 0.0,
                                                    lambda x, v=value(d): v)
        return self.make(specs)

    def test_more_than_max_dates_switches_to_seeded_resamples(self):
        # the recent set keeps growing: past MAX_BLOCK_DATES the field must
        # stay, computed from seeded resamples of the dates
        n = pl.MAX_BLOCK_DATES + 1
        points, obs = self.nine_dates(n)
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        blk = s["bootstrap"]["start_date_blocks"]
        self.assertTrue(blk["separate_interval"])
        self.assertEqual((blk["dates"], blk["runs"]), (n, 2 * n))
        for row in (s["by_lead_day"][0], s["lead_hour_0"],
                    s["lead_hours_early"]):
            bd = row["ci90"]["by_start_date"]
            self.assertEqual(bd["dates"], n)
            self.assertEqual(bd["method"],
                             "percentile bootstrap over start dates")
            self.assertEqual(bd["seed"], pl.BOOTSTRAP_SEED)
            self.assertEqual(bd["resamples"], pl.BOOTSTRAP_RESAMPLES)
        bd = s["by_lead_day"][0]["ci90"]["by_start_date"]
        lo, hi = bd["gap_c"]
        # the mean of the day numbers is (n + 1) / 2; the date interval
        # brackets it and is wider than the run interval
        self.assertLess(lo, (n + 1) / 2.0)
        self.assertGreater(hi, (n + 1) / 2.0)
        rlo, rhi = s["by_lead_day"][0]["ci90"]["gap_c"]
        self.assertGreater(hi - lo, rhi - rlo)
        # deterministic, also with the draw cache emptied
        pl._DRAWS.clear()
        _, s2, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertEqual(s2["by_lead_day"][0]["ci90"]["by_start_date"], bd)

    def test_seeded_date_interval_recomputed_independently(self):
        # lead hour 0: one hour per run, two runs per date, raw gap on a date
        # = v(d), off any lattice so that the seed and the quantile rule both
        # change the result; each seeded draw of the n dates gives the mean of
        # v weighted by the multiplicities
        v = lambda d: round(1.37 * math.sqrt(d) + 0.113 * d, 6)
        n = pl.MAX_BLOCK_DATES + 1
        points, obs = self.nine_dates(n, v)
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        bd = s["lead_hour_0"]["ci90"]["by_start_date"]
        got = bd["gap_c"]

        def means(draws):
            return [sum(m * v(i + 1) for i, m in enumerate(mult)) / float(n)
                    for mult in draws]
        draws = pl.run_draws(n, pl.BOOTSTRAP_RESAMPLES, pl.BOOTSTRAP_SEED)
        self.assertEqual(got, pl.percentile_ci(means(draws)))
        self.assertEqual(bd["seed"], pl.BOOTSTRAP_SEED)
        # the fixture can tell the seed and the rule apart
        other = pl.run_draws(n, pl.BOOTSTRAP_RESAMPLES, pl.BOOTSTRAP_SEED + 1)
        self.assertNotEqual(got, pl.percentile_ci(means(other)))
        pairs = [(x, 1) for x in means(draws)]
        self.assertNotEqual(got, [pl.r3(pl._weighted_quantile(pairs, 0.05)),
                                  pl.r3(pl._weighted_quantile(pairs, 0.95))])
        # drawing over runs instead of dates gives another interval
        wrong = pl.run_draws(2 * n, pl.BOOTSTRAP_RESAMPLES, pl.BOOTSTRAP_SEED)
        alt = [sum(m * v(i + 1) for i, m in enumerate(mult[:n])) /
               float(sum(mult[:n])) for mult in wrong if sum(mult[:n])]
        self.assertNotEqual(got, pl.percentile_ci(alt))

    @staticmethod
    def _acc(n=1, gap=2.0, cn=1, dn=1):
        a = {f: 0 for f in pl._CI_FIELDS}
        a.update({"n": n, "af": gap * n, "cn": cn, "cf": gap * cn,
                  "dn": dn, "df": gap * dn})
        return a

    def test_seeded_resamples_count_only_kept_draws(self):
        # nine dates, two runs each; only the runs of the first two dates
        # reach the row, so a draw with neither date holds no hours
        n = pl.MAX_BLOCK_DATES + 1
        run_list = ["202612%02d%02d" % (d, h) for d in range(1, n + 1)
                    for h in (0, 12)]
        dates = [r[:8] for r in run_list]
        accs = {r: self._acc(gap=float(r[6:8])) for r in run_list[:4]}
        out = pl.date_block_ci(run_list, accs, dates)
        draws = pl.run_draws(n, pl.BOOTSTRAP_RESAMPLES, pl.BOOTSTRAP_SEED)
        kept = sum(1 for m in draws if m[0] + m[1])
        self.assertLess(kept, pl.BOOTSTRAP_RESAMPLES)
        self.assertEqual(out["resamples"], kept)

    def test_series_reached_by_one_date_is_null(self):
        # both dates reach the row, but only 2026-12-04 has hours with a
        # diurnal offset: that series would give one value in every draw
        run_list = ["2026120400", "2026120412", "2026120500", "2026120512"]
        dates = [r[:8] for r in run_list]
        accs = {"2026120400": self._acc(gap=1.0),
                "2026120412": self._acc(gap=2.0),
                "2026120500": self._acc(gap=3.0, dn=0),
                "2026120512": self._acc(gap=5.0, dn=0)}
        out = pl.date_block_ci(run_list, accs, dates)
        self.assertIsNotNone(out["gap_c"])
        self.assertIsNotNone(out["gap_debiased_c"])
        self.assertIsNone(out["gap_debiased_diurnal_c"])
        self.assertIsNone(out["gap_debiased_diurnal_includes_zero"])
        self.assertLess(out["gap_c"][0], out["gap_c"][1])

    def test_row_reached_by_one_date_has_no_date_interval(self):
        # four runs: three on 2026-12-04 reach the row, the run of
        # 2026-12-05 does not; every draw would give the same gap
        run_list = ["2026120400", "2026120406", "2026120412", "2026120500"]
        dates = [r[:8] for r in run_list]
        accs = {}
        for r in run_list[:3]:
            a = {f: 0 for f in pl._CI_FIELDS}
            a.update({"n": 1, "af": 2.0, "cn": 1, "cf": 2.0, "dn": 1,
                      "df": 2.0})
            accs[r] = a
        self.assertTrue(pl.block_dates_usable(run_list, dates))
        self.assertIsNone(pl.date_block_ci(run_list, accs, dates))
        row = pl.bootstrap_row(run_list, accs, dates)
        self.assertNotIn("by_start_date", row)

    def test_max_dates_is_still_exact_and_close_to_seeded(self):
        n = pl.MAX_BLOCK_DATES
        points, obs = self.nine_dates(n)
        _, s, _ = pl.build_scores(self.PL, set(points), points, obs)
        bd = s["by_lead_day"][0]["ci90"]["by_start_date"]
        self.assertTrue(bd["method"].startswith("exact enumeration"))
        self.assertNotIn("seed", bd)
        # the seeded path on the same dates agrees with the exact count
        old = pl.MAX_BLOCK_DATES
        pl.MAX_BLOCK_DATES = n - 1
        try:
            _, t, _ = pl.build_scores(self.PL, set(points), points, obs)
        finally:
            pl.MAX_BLOCK_DATES = old
        sb = t["by_lead_day"][0]["ci90"]["by_start_date"]
        self.assertIn("seed", sb)
        for a, b in zip(bd["gap_c"], sb["gap_c"]):
            self.assertAlmostEqual(a, b, delta=0.15)

    # ------------------------------------------------- reproduced only

    def test_reproduced_only_row_uses_only_those_runs_and_their_offsets(self):
        specs = {}
        good = ("2026120400", "2026120500", "2026120600")
        bad = ("2026120700", "2026120800")
        for r in good:
            specs[r] = (lambda x: 0.0, lambda x: 1.0)
        for r in bad:
            specs[r] = (lambda x: 0.0, lambda x: 5.0)
        points, obs = self.make(specs)
        flags = {r: r in good for r in specs}
        out = pl.reproduced_only(self.PL, points, obs, flags, "seasonal")
        self.assertEqual(out["runs"], sorted(good))
        self.assertEqual((out["runs_checked"], out["runs_reproduced"]), (5, 3))
        d1 = out["day1"]
        self.assertEqual(d1["ifs_mae_c"] - d1["zeus_mae_c"], 1.0)   # not 2.6
        # IFS offset 1 comes from the other reproduced runs only
        self.assertEqual(d1["ifs_mae_debiased_c"], 0.0)
        _, pooled, _ = pl.build_scores(self.PL, set(points), points, obs)
        self.assertGreater(pooled["by_lead_day"][0]["ifs_mae_debiased_c"], 0.5)
        self.assertEqual(out["lead_hour_0"]["ifs_mae_c"], 1.0)

    def test_reproduced_only_empty_and_too_few(self):
        specs = {"202612%02d00" % d: (lambda x: 0.0, lambda x: 1.0)
                 for d in range(1, 5)}
        points, obs = self.make(specs)
        none = pl.reproduced_only(self.PL, points, obs,
                                  {r: False for r in specs}, "recent")
        self.assertEqual(none["runs"], [])
        self.assertIsNone(none["day1"])
        self.assertIsNone(none["lead_hour_0"])
        self.assertEqual(none["runs_checked"], 4)
        two = sorted(specs)[:2]
        few = pl.reproduced_only(self.PL, points, obs,
                                 {r: r in two for r in specs}, "recent")
        self.assertEqual(few["runs"], two)
        self.assertIsNone(few["day1"])
        self.assertIsNone(few["lead_hour_0"])



class RunListTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(pl.parse_run_list("2026061800, 2026062500,2026061800"),
                         ["2026061800", "2026062500"])
        self.assertEqual(pl.parse_run_list(""), [])
        for bad in ("2026061", "20260618xx", "2026133100", "a;rm -rf"):
            with self.assertRaises((pl.PipelineError, ValueError)):
                pl.parse_run_list(bad)

    def test_windows_merge_and_skip_gaps(self):
        w = pl._windows(["2026061800", "2026062500", "2026080600"])
        self.assertEqual(w[0], (datetime.date(2026, 6, 18),
                                datetime.date(2026, 7, 11)))
        self.assertEqual(w[1], (datetime.date(2026, 8, 6),
                                datetime.date(2026, 8, 22)))
        self.assertEqual(len(w), 2)

    def test_chunks_cover_the_range_once(self):
        c = pl.era5_chunks(datetime.date(2026, 6, 18), datetime.date(2026, 9, 1))
        self.assertEqual(c[0][0], datetime.date(2026, 6, 18))
        self.assertEqual(c[-1][1], datetime.date(2026, 9, 1))
        for (a, b), (c2, d) in zip(c, c[1:]):
            self.assertEqual(c2, b + datetime.timedelta(days=1))
        self.assertTrue(all((b - a).days < 31 for a, b in c))

    def test_merge_keeps_old_value_when_new_is_null(self):
        m = pl.merge_era5({"a": {"t1": 1.0, "t2": 2.0}},
                          {"a": {"t1": None, "t2": 3.0, "t3": None}})
        self.assertEqual(m["a"], {"t1": 1.0, "t2": 3.0, "t3": None})


class JobTests(unittest.TestCase):
    """run_job with the network and the 1.5 GB files replaced by fakes."""

    PL = LeadZeroAndPoolingTests.PL

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name
        os.makedirs(os.path.join(self.data, "commitments"))
        pl.write_all({os.path.join(self.data, "places.json"):
                      pl.dumps({"places": self.PL})})
        self.clock_now = [0.0]
        self.addCleanup(self.tmp.cleanup)

    def fake_record(self, run):
        n = 48
        rec = {"run": run, "recomputed_hash": "aa", "miner_hotkey": "h",
               "recomputed_equals_header": False,
               "header": {"prediction_hash": "bb",
                          "block_hash_committed_at": 1},
               "commitment": {"status": pl.CHAIN_OK, "equals_header": True,
                              "equals_recomputed": False}}
        pts = {"schema": 1, "run": run,
               "zeus": {"a": [1.0] * n}, "ifs": {"a": [1.0] * n}}
        return rec, pts

    def args(self, **kw):
        a = type("A", (), {})()
        a.data, a.max_runs, a.github_output = self.data, 5, None
        a.time_budget_min = 55
        a.__dict__.update(kw)
        return a

    def era5(self, places, first, last):
        start = pl.parse_run("2026120400")
        return {"a": {pl.fmt_time(start + datetime.timedelta(hours=i)): 0.0
                      for i in range(200)}}

    def run_with(self, process, avail, **kw):
        from unittest import mock
        with mock.patch.object(pl, "hf_list_runs", lambda: avail), \
                mock.patch.object(pl, "hf_revision", lambda: "rev"), \
                mock.patch.object(pl, "process_run", process), \
                mock.patch.object(pl, "fetch_era5", self.era5):
            out = os.path.join(self.data, "gh_output")
            args = self.args(github_output=out, **kw)
            rc = pl.run_job(args, clock=lambda: self.clock_now[0])
            with open(out, encoding="utf-8") as fh:
                text = fh.read()
        return rc, text

    def test_one_failing_run_does_not_throw_away_the_others(self):
        runs = ["2026120400", "2026120406", "2026120412"]

        def process(run, places, work, revision, data):
            if run == "2026120406":
                raise pl.PipelineError("boom")
            return self.fake_record(run)

        rc, text = self.run_with(process, runs)
        self.assertEqual(rc, pl.RC_FAILED_RUNS)
        self.assertIn("failed_runs=1", text)
        doc = pl.read_json(os.path.join(self.data, "runs.json"))
        self.assertEqual(sorted(doc["runs"]), ["2026120400", "2026120412"])
        self.assertEqual(list(doc["failures"]), ["2026120406"])
        for r in doc["runs"]:
            self.assertTrue(os.path.exists(
                os.path.join(self.data, "points", r + ".json")))
        self.assertTrue(os.path.exists(os.path.join(self.data,
                                                    "summary.json")))

    def test_failed_run_is_retried_by_the_next_job(self):
        runs = ["2026120400", "2026120406"]
        calls = []

        def flaky(run, places, work, revision, data):
            calls.append(run)
            if run == "2026120406" and len(calls) == 2:
                raise pl.PipelineError("boom")
            return self.fake_record(run)

        self.run_with(flaky, runs)
        rc, _ = self.run_with(flaky, runs)
        self.assertEqual(rc, pl.RC_RECIPE)          # only the recipe warning
        doc = pl.read_json(os.path.join(self.data, "runs.json"))
        self.assertEqual(doc["failures"], {})
        self.assertEqual(sorted(doc["runs"]), runs)
        # the stored run was not processed a second time
        self.assertEqual(calls.count("2026120400"), 1)

    def test_data_is_written_after_each_run(self):
        runs = ["2026120400", "2026120406"]
        seen = []

        def process(run, places, work, revision, data):
            # what an interrupted job would have left behind
            seen.append(sorted((pl.read_json(os.path.join(
                data, "runs.json"), {"runs": {}}))["runs"]))
            return self.fake_record(run)

        self.run_with(process, runs)
        self.assertEqual(seen, [[], ["2026120400"]])

    def test_time_budget_stops_before_a_new_run(self):
        runs = ["2026120400", "2026120406", "2026120412"]
        started = []

        def process(run, places, work, revision, data):
            started.append(run)
            self.clock_now[0] += 40 * 60      # each run takes 40 minutes
            return self.fake_record(run)

        self.run_with(process, runs)
        self.assertEqual(started, ["2026120400", "2026120406"])
        doc = pl.read_json(os.path.join(self.data, "runs.json"))
        self.assertEqual(doc["last_job"]["not_started_for_time"],
                         ["2026120412"])

    def test_unavailable_crosscheck_is_retried_by_the_next_job(self):
        from unittest import mock
        runs = ["2026120400", "2026120406"]

        def process(run, places, work, revision, data):
            rec, pts = self.fake_record(run)
            if run == "2026120406":
                rec["commitment"]["archive_crosscheck"] = {
                    "status": "unavailable", "archive_hash": None,
                    "archive_set_at_block": None}
            return rec, pts

        self.run_with(process, runs)
        seen = []

        def spy(rec, snap_dir, make_rpc, start_dt, snap_index=None):
            seen.append((start_dt, snap_index is not None))
            rec["commitment"]["archive_crosscheck"] = {"status": "match"}
        with mock.patch.object(pl, "verify_commitment", spy):
            self.run_with(process, runs)
        # only the run whose cross-check was unavailable is read again, with
        # a snapshot index built for the job; the stored one is left alone
        self.assertEqual(seen, [(datetime.datetime(2026, 12, 4, 6), True)])
        doc = pl.read_json(os.path.join(self.data, "runs.json"))
        self.assertEqual(doc["runs"]["2026120406"]["commitment"]
                         ["archive_crosscheck"]["status"], "match")
        self.assertNotIn("archive_crosscheck",
                         doc["runs"]["2026120400"]["commitment"])

    def test_explicit_runs_form_their_own_set(self):
        runs = ["2026120400", "2026120406", "2026120412"]
        self.run_with(lambda run, places, work, revision, data:
                      self.fake_record(run), runs, max_runs=1)
        # a listed run in the seasonal set, nothing from the newest N
        self.run_with(lambda run, places, work, revision, data:
                      self.fake_record(run), runs, max_runs=0,
                      runs="2026120400", run_set="seasonal")
        doc = pl.read_json(os.path.join(self.data, "runs.json"))
        self.assertEqual(sorted(doc["runs"]), ["2026120400", "2026120412"])
        self.assertEqual(doc["runs"]["2026120412"]["set"], "recent")
        self.assertEqual(doc["runs"]["2026120400"]["set"], "seasonal")
        recent = pl.read_json(os.path.join(self.data, "summary.json"))
        seasonal = pl.read_json(os.path.join(self.data,
                                             "summary-seasonal.json"))
        self.assertEqual(recent["runs"], ["2026120412"])
        self.assertEqual(seasonal["runs"], ["2026120400"])
        self.assertEqual(seasonal["set"], "seasonal")
        self.assertTrue(os.path.exists(os.path.join(
            self.data, "scores-seasonal", "a.json")))

    def test_unknown_or_bad_run_list_is_refused(self):
        with self.assertRaises(pl.PipelineError):
            self.run_with(lambda *a: None, ["2026120400"], max_runs=0,
                          runs="2026120406")
        with self.assertRaises(pl.PipelineError):
            self.run_with(lambda *a: None, ["2026120400"], max_runs=0,
                          runs="x")
        with self.assertRaises(pl.PipelineError):
            self.run_with(lambda *a: None, ["2026120400"], max_runs=0)

    def test_max_runs_is_capped(self):
        with self.assertRaises(pl.PipelineError):
            pl.run_job(self.args(max_runs=pl.MAX_RUNS_PER_JOB + 1))

    def test_all_runs_failing_is_a_hard_error(self):
        def process(run, places, work, revision, data):
            raise pl.PipelineError("boom")
        with self.assertRaises(pl.PipelineError):
            self.run_with(process, ["2026120400"])

    def test_last_observed_hour_is_the_newest_over_all_places(self):
        places = [{"id": "a"}, {"id": "b"}]
        era5 = {"a": {"2026-12-04T00:00": 1.0, "2026-12-04T01:00": None},
                "b": {"2026-12-04T00:00": 1.0, "2026-12-04T05:00": 2.0}}
        files, _, last = pl.run_outputs(
            self.data, [dict(self.PL[0], id=i) for i in "ab"], {}, {}, era5)
        self.assertEqual(last, "2026-12-04T05:00")

    def test_rescore_writes_observed_and_runs(self):
        from unittest import mock
        rec, pts = self.fake_record("2026120400")
        pl.write_all({
            os.path.join(self.data, "runs.json"): pl.dumps(
                {"schema": 1, "runs": {"2026120400": rec}}),
            os.path.join(self.data, "points", "2026120400.json"):
                pl.dumps(pts)})
        with mock.patch.object(pl, "fetch_era5", self.era5):
            self.assertEqual(pl.rescore_job(self.args()), 0)
        self.assertTrue(os.path.exists(os.path.join(
            self.data, "observed", "a.json")))
        doc = pl.read_json(os.path.join(self.data, "runs.json"))
        self.assertIn("scoring", doc["runs"]["2026120400"])
        summary = pl.read_json(os.path.join(self.data, "summary.json"))
        self.assertEqual(summary["hash_check"]["runs"], 1)
        self.assertEqual(summary["hash_check"][
            "published_values_reproduce_hash"], 0)

    def test_rescore_with_missing_points_is_a_clean_error(self):
        rec, _ = self.fake_record("2026120400")
        pl.write_all({os.path.join(self.data, "runs.json"): pl.dumps(
            {"schema": 1, "runs": {"2026120400": rec}})})
        with self.assertRaises(pl.PipelineError):
            pl.rescore_job(self.args())
        self.assertEqual(pl.main(["rescore", "--data", self.data]), 2)


class ParseTests(unittest.TestCase):
    def test_hours_since(self):
        self.assertEqual(pl.parse_hours_since("hours since 2026-12-04 00:00:00"),
                         datetime.datetime(2026, 12, 4))
        with self.assertRaises(pl.PipelineError):
            pl.parse_hours_since("days since 2026-12-04 00:00:00")

    def test_open_meteo_parse_checks_point(self):
        places = [{"id": "a", "grid_latitude": 1.0, "grid_longitude": 2.0}]
        doc = {"latitude": 1.0, "longitude": 2.0,
               "hourly_units": {"temperature_2m": "°C"},
               "hourly": {"time": ["2026-12-04T00:00", "2026-12-04T01:00"],
                          "temperature_2m": [1.5, None]}}
        out = pl.parse_hourly(doc, places)
        self.assertEqual(out["a"]["2026-12-04T01:00"], None)
        doc["latitude"] = 5.0
        with self.assertRaises(pl.PipelineError):
            pl.parse_hourly(doc, places)

    def test_json_output_is_deterministic(self):
        self.assertEqual(pl.dumps({"b": 1, "a": [1, 2]}),
                         pl.dumps({"a": [1, 2], "b": 1}))


@unittest.skipUnless(HEAVY, "h5py, numpy and blosc2 are not installed")
class ZeusFileTests(unittest.TestCase):
    """A small file with the same layout as a Zeus file."""

    run_id = "2026120400"
    steps = 49
    hotkey = "5EEhp6EEBEGesYcD92mNTpEPLYnZ2PSWDMiBTm1to9oXazBD"

    def make(self, path, lat_desc=False):
        nlat, nlon = 721, 1440
        lat = np.linspace(-90, 90, nlat)
        if lat_desc:
            lat = lat[::-1]
        lon = np.arange(-180, 180, 0.25)
        grid = np.empty((self.steps, nlat, nlon), dtype=np.float32)
        # K field: warm equator, diurnal wave by longitude and hour
        la = lat.reshape(-1, 1)
        lo = lon.reshape(1, -1)
        for h in range(self.steps):
            local = (h + lo / 15.0) % 24
            grid[h] = (301.0 - 0.4 * np.abs(la) - 0.3 * la
                       + 4 * np.cos(2 * np.pi * (local - 14) / 24)
                       ).astype(np.float32)
        with h5py.File(path, "w") as f:
            f["time"] = np.arange(self.steps, dtype=np.int64)
            f["time"].attrs["units"] = "hours since 2026-12-04 00:00:00"
            f["latitude"] = lat
            f["longitude"] = lon
            d = f.create_dataset(pl.VARIABLE, data=grid)
            d.attrs["miner_hotkey"] = self.hotkey
            d.attrs["rank"] = "rank_1"
            d.attrs["prediction_hash"] = "00" * 32
            d.attrs["block_hash_committed_at"] = "9634213"
        return grid

    def test_read_extracts_expected_points_and_hash(self):
        places = pl.build_places()["places"]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "z.nc")
            grid = self.make(path)
            out = pl.read_zeus_file(path, places, pl.parse_run(self.run_id),
                                    log=lambda m: None, steps=self.steps)
        p = places[[x["id"] for x in places].index("berlin")]
        i = int(round((p["grid_latitude"] + 90) / 0.25))
        j = int(round((p["grid_longitude"] + 180) / 0.25))
        want = float(grid[5, i, j]) - 273.15
        self.assertAlmostEqual(out["series"]["berlin"][5], want, places=2)
        self.assertEqual(out["header"]["block_hash_committed_at"], 9634213)
        self.assertIn("K", out["units_inferred"])
        # the recipe, computed independently of read_zeus_file
        blosc2.set_nthreads(1)
        comp = blosc2.compress(grid.astype(np.float16).tobytes(), typesize=2,
                               clevel=9, filter=blosc2.Filter.BITSHUFFLE,
                               codec=blosc2.Codec.ZSTD)
        self.assertEqual(out["recomputed_hash"],
                         hashlib.sha256(comp + self.hotkey.encode()).hexdigest())
        # the synthetic world must pass the orientation test
        ifs = {k: v[:48] for k, v in out["series"].items()}
        ok, det = pl.sanity_check(places,
                                  {k: v[:48] for k, v in out["series"].items()},
                                  out["control_mirror"], out["control_shift"],
                                  ifs, 0)
        self.assertTrue(ok, det)

    def test_descending_latitude_is_read_by_value(self):
        places = pl.build_places()["places"]
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.nc"), os.path.join(d, "b.nc")
            self.make(a)
            self.make(b, lat_desc=True)
            oa = pl.read_zeus_file(a, places, pl.parse_run(self.run_id),
                                   log=lambda m: None, steps=self.steps)
            ob = pl.read_zeus_file(b, places, pl.parse_run(self.run_id),
                                   log=lambda m: None, steps=self.steps)
        # the same physical field stored with a descending latitude axis
        # must give the same values: the axis is read, not assumed
        self.assertEqual(oa["series"]["berlin"], ob["series"]["berlin"])
        self.assertEqual(oa["series"]["sydney"], ob["series"]["sydney"])
        # ... but a different hash, because the bytes are in another order
        self.assertNotEqual(oa["recomputed_hash"], ob["recomputed_hash"])

    def test_wrong_start_time_fails(self):
        places = pl.build_places()["places"]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "z.nc")
            self.make(path)
            with self.assertRaises(pl.PipelineError):
                pl.read_zeus_file(path, places, pl.parse_run("2026120406"),
                                  log=lambda m: None, steps=self.steps)

    def test_big_compression_one_thread_is_deterministic(self):
        # Several threads are not: block order in the output can vary
        # (seen on the Actions runner). Every variant must still decompress
        # to the same data.
        with tempfile.TemporaryDirectory() as d:
            grid = self.make(os.path.join(d, "z.nc"))
        arr16 = grid.astype(np.float16)
        raw = arr16.tobytes()
        ones = [hashlib.sha256(pl.compress_recipe(arr16, blosc2, 1)).hexdigest()
                for _ in range(2)]
        self.assertEqual(ones[0], ones[1])
        for n in (2, 4):
            c = pl.compress_recipe(arr16, blosc2, n)
            self.assertEqual(blosc2.decompress(c), raw)

    def test_small_roundtrip(self):
        arr = (np.random.RandomState(1).randn(200000) * 10 + 280).astype(
            np.float16)
        a = pl.compress_recipe(arr, blosc2, 1)
        back = np.frombuffer(blosc2.decompress(a), dtype=np.float16)
        self.assertTrue(np.array_equal(back, arr))


if __name__ == "__main__":
    unittest.main()
