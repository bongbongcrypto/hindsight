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
        self.assertEqual(c["status"], "verified")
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
            self.assertEqual(rec["commitment"]["status"], "verified")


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
