"""Checks for pipeline/overview.py: python3 -I -m unittest discover -s tests

Expected numbers are re-derived here from the raw score, points and observed
files with their own few lines, not copied from data/overview.json.
"""

import datetime
import importlib.util
import json
import math
import os
import random
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DATA = os.path.join(ROOT, "data")


def load_module():
    spec = importlib.util.spec_from_file_location("hindsight_overview", os.path.join(ROOT, "pipeline", "overview.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_pipeline():
    """A private copy of pipeline.py (standard library only)."""
    spec = importlib.util.spec_from_file_location("hindsight_pipeline_growth", os.path.join(ROOT, "pipeline", "pipeline.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def jl(*parts):
    with open(os.path.join(DATA, *parts), encoding="utf-8") as fh:
        return json.load(fh)


OV = load_module()
OUT = OV.build(DATA)


def expected_place(set_key, place):
    """Day 1 numbers of one place and set, derived by hand from the raw files."""
    d = "scores" if set_key == "recent" else "scores-seasonal"
    sm = jl("summary.json" if set_key == "recent" else "summary-seasonal.json")
    sc = jl(d, place + ".json")
    row = [r for r in sc["by_lead_day"] if r["lead_day"] == 1][0]
    diurnal = sm["by_lead_day"][0]["zeus_mae_debiased_diurnal_c"] is not None
    suffix = "_diurnal" if diurnal else ""
    z = row["zeus_mae_debiased%s_c" % suffix]
    f = row["ifs_mae_debiased%s_c" % suffix]
    ci = row["ci90"]["gap_debiased%s_c" % suffix]
    inc = row["ci90"]["gap_debiased%s_includes_zero" % suffix]
    gap = f - z
    cls = "unclear" if inc else ("zeus" if gap > 0 else "ifs")
    # lead hour 0: absolute error at the model start hour, mean over runs with an observation
    obs = jl("observed", place + ".json")
    errs = []
    for rid in sm["runs"]:
        pt = jl("points", rid + ".json")
        t = pt["model_start_utc"][:16]
        o = obs["temperature_2m"][obs["times_utc"].index(t)] if t in obs["times_utc"] else None
        zv, iv = pt["zeus"][place][0], pt["ifs"][place][0]
        if o is not None and zv is not None and iv is not None:
            errs.append((abs(zv - o), abs(iv - o)))
    ze = sum(e[0] for e in errs) / len(errs)
    ie = sum(e[1] for e in errs) / len(errs)
    return {"runs": row["runs"], "zeus_mae": row["zeus_mae_c"], "ifs_mae": row["ifs_mae_c"],
            "raw_gap": row["ifs_mae_c"] - row["zeus_mae_c"], "raw_ci": row["ci90"]["gap_c"],
            "deb_gap": gap, "deb_ci": ci, "class": cls, "h0_gap": ie - ze, "h0_runs": len(errs)}


class AggregateTests(unittest.TestCase):

    def check_places(self, set_key, places):
        for place in places:
            e = expected_place(set_key, place)
            got = OUT["sets"][set_key]["places"][place]
            d1 = got["days"]["1"]
            for key in ("runs", "zeus_mae", "ifs_mae", "raw_ci", "deb_ci", "class"):
                self.assertEqual(d1[key], e[key], "%s %s %s" % (set_key, place, key))
            self.assertAlmostEqual(d1["raw_gap"], e["raw_gap"], places=12)
            self.assertAlmostEqual(d1["deb_gap"], e["deb_gap"], places=12)
            self.assertEqual(got["day1_class"], e["class"])
            self.assertEqual(got["lead_hour_0"]["runs"], e["h0_runs"])
            self.assertAlmostEqual(got["lead_hour_0"]["gap"], e["h0_gap"], places=12)

    def test_recent_places(self):
        self.check_places("recent", ["london", "tokyo"])

    def test_seasonal_places(self):
        self.check_places("seasonal", ["london", "tokyo"])

    def test_every_place_and_set_present(self):
        ids = [p["id"] for p in jl("places.json")["places"]]
        for k in OV.SETS:
            self.assertEqual(sorted(OUT["sets"][k]["places"]), sorted(ids))
        for pid in ids:
            self.assertIn(OUT["map_status"][pid]["all"], ("zeus", "ifs", "unclear", "differ"))

    def test_map_status_both_sets(self):
        for pid, st in OUT["map_status"].items():
            a = OUT["sets"]["recent"]["places"][pid]["day1_class"]
            b = OUT["sets"]["seasonal"]["places"][pid]["day1_class"]
            self.assertEqual(st["all"], (a or "unclear") if a == b else "differ")

    def test_verdict_counts(self):
        for k in OV.SETS:
            v = OUT["sets"][k]["verdict"]
            self.assertEqual(sum(v["day1_counts"].values()), v["places"])
            # headline carries the lead-hour-0 gap and the debiased gap beside the raw one
            self.assertIsNotNone(v["lead_hour_0"]["raw_gap"])
            self.assertIsNotNone(v["day1"]["raw_gap"])
            self.assertIsNotNone(v["day1"]["deb_gap"])

    def test_classify_edges(self):
        self.assertIsNone(OV.classify(None, [0, 1], False))
        self.assertEqual(OV.classify(0.1, None, False), "unclear")
        self.assertEqual(OV.classify(0.1, [-1, 1], True), "unclear")
        self.assertEqual(OV.classify(0.1, [0.01, 1], False), "zeus")
        self.assertEqual(OV.classify(-0.1, [-1, -0.01], False), "ifs")


def result(array, threads, equals, settings=None, blosc2="4.0.0"):
    x = {"array": array, "threads": threads, "equals_header": equals, "rep": 1}
    if settings is not None:
        x["settings"] = settings
    return x


def matrix_file(run, versions, name="2026120400-x-S1_miner_5ABCDEFGHJKLMN_rank_1.nc"):
    return {"run": run, "file": name,
            "versions": [{"blosc2": b, "results": r} for b, r in versions]}


class RecipeTests(unittest.TestCase):

    def test_recipe_filter(self):
        ok = OV.is_recipe_result
        self.assertTrue(ok(result("as_stored", 1, True)))
        self.assertTrue(ok(result("as_stored", 1, True, OV.CANON_SETTINGS)))
        self.assertFalse(ok(result("as_stored", 2, True)))
        self.assertFalse(ok(result("as_stored", 64, True)))
        self.assertFalse(ok(result("as_stored", 1, True, "LZ4 bitshuffle clevel 9 typesize 2")))
        self.assertFalse(ok(result("lat_flipped", 1, True)))
        self.assertFalse(ok(result("no_lead0", 1, True)))

    def test_variants_do_not_count_as_reproduced(self):
        mf = matrix_file("2026120400", [("4.0.0", [
            result("as_stored", 1, False),
            result("as_stored", 2, True),                       # threads: variant only
            result("as_stored", 1, True, "ZLIB bitshuffle clevel 9 typesize 2"),
            result("lat_flipped", 1, True)])])
        m = OV.matrix_checks([("data/hash-matrix/a.json", mf)])
        rows = OV.reproduction_rows({}, m)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["set"], "check_only")
        self.assertFalse(rows[0]["recipe_reproduced"])
        self.assertEqual(len(rows[0]["variants_tried"]), 3)
        self.assertEqual(rows[0]["miner_short"], "5ABCDEFG")
        self.assertIsNone(rows[0]["header_equals_chain"])

    def test_threads_only_file_makes_no_row(self):
        mf = matrix_file("2026120401", [("4.0.0", [result("as_stored", 2, False)])])
        rows = OV.reproduction_rows({}, OV.matrix_checks([("p", mf)]))
        self.assertEqual(rows, [])

    def test_any_recipe_result_reproduces_any_version(self):
        mf = matrix_file("2026120402", [("3.12.2", [result("as_stored", 1, False)]),
                                        ("4.17.0", [result("as_stored", 1, True)])])
        rows = OV.reproduction_rows({}, OV.matrix_checks([("p", mf)]))
        self.assertTrue(rows[0]["recipe_reproduced"])
        self.assertEqual(rows[0]["blosc2_versions"], ["3.12.2", "4.17.0"])


    def test_multi_thread_match_is_not_the_recipe(self):
        runs = {"2026010100": {"file": {"name": "x_miner_5ABCDEFGHJKLMN_rank_1.nc"}, "set": "recent",
                               "data_link": "reproduced", "commitment": {"status": "mismatch"},
                               "hash_evidence": {"blosc2": "4.0.0", "variants": [
                                   {"setting": "1 thread", "equals_header": False},
                                   {"setting": "default threads (2)", "equals_header": True}]}}}
        rows = OV.reproduction_rows(runs, {})
        self.assertFalse(rows[0]["recipe_reproduced"])
        runs["2026010100"]["hash_evidence"]["variants"][0]["equals_header"] = True
        self.assertTrue(OV.reproduction_rows(runs, {})[0]["recipe_reproduced"])


class ReproductionTests(unittest.TestCase):

    def test_rows_sorted_and_cover_runs_json(self):
        runs = jl("runs.json")["runs"]
        ids = [r["run"] for r in OUT["reproduction"]]
        self.assertEqual(ids, sorted(ids))
        self.assertTrue(set(runs) <= set(ids))
        for r in OUT["reproduction"]:
            if r["run"] in runs:
                self.assertEqual(r["recipe_reproduced"], runs[r["run"]]["data_link"] == "reproduced")
                self.assertEqual(r["recipe_reproduced"], runs[r["run"]]["recomputed_equals_header"])
                self.assertEqual(len(r["miner_short"]), 8)
                self.assertTrue(r["miner_hotkey"].startswith(r["miner_short"]))

    def test_summary_equals_rows(self):
        rows = OUT["reproduction"]
        s = OUT["reproduction_summary"]
        rep = sorted(r["run"] for r in rows if r["recipe_reproduced"])
        self.assertEqual(s["checked_runs"], len(rows))
        self.assertEqual(s["reproduced"], len(rep))
        self.assertEqual(s["not_reproduced"], len(rows) - len(rep))
        self.assertFalse(s["date_separates"])
        self.assertEqual(sum(m["checked"] for m in s["by_miner"]), len(rows))
        self.assertEqual(sum(m["reproduced"] for m in s["by_miner"]), len(rep))
        self.assertEqual([m["first_run"] for m in s["by_miner"]], sorted(m["first_run"] for m in s["by_miner"]))
        self.assertNotIn("last_reproduced_run", s)
        self.assertNotIn("first_not_reproduced_after_last_reproduced", s)
        self.assertEqual(sum(b["checked"] for b in s["by_set"].values()), len(rows))
        bad = sorted(r["run"] for r in rows if not r["recipe_reproduced"])
        self.assertEqual(s["first_not_reproduced_run"], bad[0])
        self.assertEqual(s["reproduced_after_first_failure"], sum(1 for r in rep if r > bad[0]))

    def test_first_failure_fields(self):
        s = OV.reproduction_summary([])
        self.assertEqual((s["first_not_reproduced_run"], s["reproduced_after_first_failure"]), (None, 0))
        rows = [self._row("2026010100", "5AAAAAAAAA", True), self._row("2026010200", "5BBBBBBBBB", False)]
        s = OV.reproduction_summary(rows)
        self.assertEqual((s["first_not_reproduced_run"], s["reproduced_after_first_failure"]), ("2026010200", 0))
        rows = [self._row("2026010100", "5AAAAAAAAA", True)]
        s = OV.reproduction_summary(rows)
        self.assertEqual((s["first_not_reproduced_run"], s["reproduced_after_first_failure"]), (None, 0))
        rows = [self._row("2026010100", "5AAAAAAAAA", True), self._row("2026010200", "5BBBBBBBBB", False),
                self._row("2026010300", "5AAAAAAAAA", True), self._row("2026010400", "5CCCCCCCCC", True),
                self._row("2026010500", "5BBBBBBBBB", False)]
        s = OV.reproduction_summary(rows)
        self.assertEqual((s["first_not_reproduced_run"], s["reproduced_after_first_failure"]), ("2026010200", 2))

    def test_summary_edge_cases(self):
        s = OV.reproduction_summary([])
        self.assertEqual((s["checked_runs"], s["by_miner"], s["date_separates"]), (0, [], False))
        rows = [{"run": "2026010100", "set": "recent", "recipe_reproduced": False,
                 "miner_hotkey": "5AAAAAAAAA", "miner_short": "5AAAAAAA"}]
        s = OV.reproduction_summary(rows)
        self.assertFalse(s["date_separates"])
        self.assertEqual(s["by_miner"][0]["pattern"], "none")
        self.assertIsNone(s["by_miner"][0]["last_reproduced_run"])
        self.assertEqual(s["by_miner"][0]["first_not_reproduced_run"], "2026010100")

    @staticmethod
    def _row(run, key, ok, st="recent"):
        return {"run": run, "set": st, "recipe_reproduced": ok, "miner_hotkey": key, "miner_short": key[:8]}

    def test_date_separates_true(self):
        rows = [self._row("2026010100", "5AAAAAAAAA", True), self._row("2026010200", "5AAAAAAAAA", True),
                self._row("2026010300", "5BBBBBBBBB", False)]
        s = OV.reproduction_summary(rows)
        self.assertTrue(s["date_separates"])
        self.assertEqual([m["pattern"] for m in s["by_miner"]], ["all", "none"])

    def test_date_separates_false_and_changes_key(self):
        rows = [self._row("2026010100", "5AAAAAAAAA", True), self._row("2026010200", "5BBBBBBBBB", False),
                self._row("2026010300", "5AAAAAAAAA", True),
                self._row("2026010400", "5CCCCCCCCC", True), self._row("2026010500", "5CCCCCCCCC", False),
                self._row("2026010600", "5DDDDDDDDD", False), self._row("2026010700", "5DDDDDDDDD", True)]
        s = OV.reproduction_summary(rows)
        self.assertFalse(s["date_separates"])
        m = {x["miner_short"]: x for x in s["by_miner"]}
        self.assertEqual(m["5CCCCCCC"]["pattern"], "changes")
        self.assertTrue(m["5CCCCCCC"]["split_by_date"])
        self.assertFalse(m["5DDDDDDD"]["split_by_date"])
        self.assertNotIn("split_by_date", m["5AAAAAAA"])
        self.assertEqual(m["5AAAAAAA"]["last_reproduced_run"], "2026010300")


class InputHashTests(unittest.TestCase):

    def test_hashes_cover_inputs_and_match_file(self):
        h = OUT["inputs_sha256"]
        self.assertIn("data/runs.json", h)
        self.assertIn("data/scores/london.json", h)
        self.assertEqual(h["data/runs.json"], OV.sha256_file(os.path.join(DATA, "runs.json")))

    def test_committed_file_has_the_schema(self):
        # Not compared with a fresh build: a stale file must not block the job that rewrites it.
        path = os.path.join(DATA, "overview.json")
        if not os.path.exists(path):
            self.skipTest("data/overview.json not written yet")
        old = jl("overview.json")
        self.assertEqual(old["schema"], OV.SCHEMA)
        self.assertIn("inputs_sha256", old)


class DateBlockAndReproducedRowTests(unittest.TestCase):
    """Relation tests on the committed summaries (no rolling number is
    hard-coded)."""

    def test_seasonal_reproduced_runs_match_the_overview_ledger(self):
        sm = jl("summary-seasonal.json")
        ro = sm["reproduced_only"]
        led = jl("overview.json")["ledger"]["seasonal"]["reproduced"]
        self.assertEqual(ro["runs"], sorted(led))
        self.assertEqual(ro["runs_checked"], len(sm["runs"]))
        self.assertEqual(ro["runs_reproduced"], len(ro["runs"]))
        runs = jl("runs.json")
        recs = runs["runs"] if isinstance(runs, dict) and "runs" in runs else runs
        flagged = sorted(r["run"] for r in (recs.values() if isinstance(recs, dict) else recs)
                         if r["run"] in sm["runs"] and r["recomputed_equals_header"])
        self.assertEqual(ro["runs"], flagged)
        if len(ro["runs"]) >= 3:
            self.assertIsNotNone(ro["day1"])
            self.assertIsNotNone(ro["lead_hour_0"])
            self.assertIn("ci90", ro["day1"])

    def test_recent_reproduced_row_exists_only_when_runs_reproduce(self):
        sm = jl("summary.json")
        ro = sm["reproduced_only"]
        led = jl("overview.json")["ledger"]["recent"]["reproduced"]
        self.assertEqual(ro["runs"], sorted(led))
        self.assertEqual(ro["runs_checked"], len(sm["runs"]))
        if len(ro["runs"]) >= 3:
            self.assertIsNotNone(ro["day1"])
            self.assertIsNotNone(ro["lead_hour_0"])
        else:
            self.assertIsNone(ro["day1"])
            self.assertIsNone(ro["lead_hour_0"])

    def test_recent_start_date_interval_is_consistent(self):
        # holds for any number of start dates: exact enumeration up to
        # MAX_BLOCK_DATES, seeded resamples above it
        sm = jl("summary.json")
        pl = load_pipeline()
        dates = len({r[:8] for r in sm["runs"]})
        blk = sm["bootstrap"]["start_date_blocks"]
        self.assertEqual((blk["dates"], blk["runs"]), (dates, len(sm["runs"])))
        for row in (sm["by_lead_day"][0], sm["lead_hour_0"]):
            ci = row["ci90"]
            if not blk["separate_interval"]:
                self.assertNotIn("by_start_date", ci)
                continue
            bd = ci["by_start_date"]
            self.assertEqual(bd["dates"], dates)
            if dates <= pl.MAX_BLOCK_DATES:
                self.assertTrue(bd["method"].startswith("exact enumeration"), bd["method"])
                self.assertNotIn("seed", bd)
            else:
                self.assertEqual(bd["method"], "percentile bootstrap over start dates")
                self.assertEqual(bd["seed"], pl.BOOTSTRAP_SEED)
                # a draw that picks no date reaching the row is dropped
                self.assertLessEqual(bd["resamples"], pl.BOOTSTRAP_RESAMPLES)
                self.assertGreaterEqual(bd["resamples"], 0.99 * pl.BOOTSTRAP_RESAMPLES)
            for key, a, b in (("gap_c", "ifs_mae_c", "zeus_mae_c"),
                              ("gap_debiased_c", "ifs_mae_debiased_c", "zeus_mae_debiased_c")):
                point = row[a] - row[b]
                self.assertIsNotNone(bd[key], key)
                lo, hi = bd[key]
                # a percentile interval (exact or seeded) need not contain
                # its point estimate when the draws are skewed, so a miss is
                # only an error when it is large against the interval width.
                # No fixed tolerance against the run interval: with a few
                # dates the date effect alone can make the two differ a lot.
                slack = max(0.02, 0.5 * (hi - lo))
                self.assertLessEqual(lo, point + slack)
                self.assertGreaterEqual(hi, point - slack)
                rlo, rhi = ci[key]
                self.assertLessEqual(lo, rhi)
                self.assertLessEqual(rlo, hi)

    def test_seasonal_summary_has_no_start_date_interval(self):
        sm = jl("summary-seasonal.json")
        self.assertNotIn("by_start_date", json.dumps(sm))
        blk = sm["bootstrap"]["start_date_blocks"]
        self.assertFalse(blk["separate_interval"])
        self.assertEqual(blk["dates"], blk["runs"])


class GrowthPathTests(unittest.TestCase):
    """overview.py on a recent set that has grown past 8 start dates, built
    from synthetic runs in a temporary folder (no committed number is used).
    The seeded start-date bootstrap starts above the exact path's limit; the
    recent set grows by about four runs a day."""

    PLACES = [{"id": pid, "name": pid.upper(), "country": "X", "latitude": lat, "longitude": 0,
               "grid_latitude": lat, "grid_longitude": 0} for pid, lat in (("a", 10), ("b", -20))]
    HOURS = 120
    KEYS = ("5AAAAAAAAAAAAAAA", "5BBBBBBBBBBBBBBB")
    # sizes around the limit and a few weeks of growth
    DATES = (8, 9, 12)

    @classmethod
    def setUpClass(cls):
        cls.pl = load_pipeline()
        cls.exact_limit = cls.pl.MAX_BLOCK_DATES
        cls.pl.BOOTSTRAP_RESAMPLES = 300    # this private copy only: keeps the test fast

    def run_ids(self, n_dates):
        day0 = datetime.datetime(2026, 11, 1)
        recent = ["%s%02d" % ((day0 + datetime.timedelta(days=d)).strftime("%Y%m%d"), h)
                  for d in range(n_dates) for h in (0, 6, 12, 18)]
        # weekly 00 UTC runs earlier in the autumn, none shares an id with the recent set
        seasonal = [(datetime.datetime(2026, 9, 3) + datetime.timedelta(days=7 * k)).strftime("%Y%m%d") + "00"
                    for k in range(4)]
        return recent, seasonal

    def make_data(self, root, n_dates):
        pl = self.pl
        recent, seasonal = self.run_ids(n_dates)
        data = os.path.join(root, "data")
        rng = random.Random(n_dates)
        era5 = {p["id"]: {} for p in self.PLACES}
        points, records = {}, {}
        for i, rid in enumerate(recent + seasonal):
            start = pl.parse_run(rid)
            day_shift = rng.gauss(0, 0.4)           # runs of one date share weather
            pts = {"run": rid, "schema": 1, "unit": "degC", "zeus": {}, "ifs": {},
                   "model_start_utc": start.strftime("%Y-%m-%dT%H:00:00Z")}
            for p in self.PLACES:
                zs, fs = [], []
                for h in range(self.HOURS):
                    t = start + datetime.timedelta(hours=h)
                    truth = 8 + 4 * math.sin(2 * math.pi * (t.hour - 9) / 24.0) + 0.3 * t.day
                    era5[p["id"]][pl.fmt_time(t)] = round(truth, 2)
                    zs.append(round(truth + 0.2 + day_shift + rng.gauss(0, 0.5), 1))
                    fs.append(round(truth + 0.6 * math.cos(2 * math.pi * t.hour / 24.0) + rng.gauss(0, 0.6), 1))
                pts["zeus"][p["id"]], pts["ifs"][p["id"]] = zs, fs
            points[rid] = pts
            key = self.KEYS[i % 2]
            ok = key == self.KEYS[0]
            records[rid] = {
                "run": rid, "set": "recent" if rid in recent else "seasonal",
                "model_start_utc": pts["model_start_utc"], "miner_hotkey": key,
                "file": {"name": "%s-x-S1_miner_%s_rank_1.nc" % (rid, key)},
                "recomputed_equals_header": ok, "data_link": "reproduced" if ok else "not_reproduced",
                "commitment": {"status": "header_matches_chain", "source": "archive node",
                               "equals_recomputed": ok, "minutes_after_model_start": 30.0 + i % 7},
                "hash_evidence": {"blosc2": "4.0.0", "variants": [{"setting": "1 thread", "equals_header": ok}]},
            }
        files, _, _ = pl.run_outputs(data, self.PLACES, records, points, era5)
        files[os.path.join(data, "places.json")] = pl.dumps({"places": self.PLACES})
        files[os.path.join(data, "runs.json")] = pl.dumps({"runs": records, "schema": 1, "failures": {}, "last_job": {}})
        for rid, pts in points.items():
            files[os.path.join(data, "points", rid + ".json")] = pl.dumps(pts)
        pl.write_all(files)
        return data, len(recent)

    def test_overview_builds_for_every_size(self):
        for n_dates in self.DATES:
            with self.subTest(dates=n_dates), tempfile.TemporaryDirectory() as tmp:
                data, n_runs = self.make_data(tmp, n_dates)
                with open(os.path.join(data, "summary.json"), encoding="utf-8") as fh:
                    sm = json.load(fh)
                blk = sm["bootstrap"]["start_date_blocks"]
                self.assertEqual((blk["dates"], blk["runs"]), (n_dates, n_runs))
                self.assertTrue(blk["separate_interval"])
                bd = sm["by_lead_day"][0]["ci90"]["by_start_date"]
                self.assertEqual(bd["method"] == "percentile bootstrap over start dates", n_dates > self.exact_limit)
                # the reproduced-runs rows use the same start-date method on their own subset
                ro = sm["reproduced_only"]
                self.assertEqual((ro["runs_checked"], ro["runs_reproduced"]), (n_runs, n_runs // 2))
                rbd = ro["day1"]["ci90"]["by_start_date"]
                self.assertEqual((rbd["dates"], rbd["method"] == bd["method"]), (n_dates, True))
                out = OV.build(data)
                rec = out["sets"]["recent"]
                self.assertEqual(len(rec["run_ids"]), n_runs)
                self.assertEqual(rec["variant"], "diurnal")
                self.assertEqual(rec["lead_days"], list(range(1, self.HOURS // 24 + 1)))
                v = rec["verdict"]
                d1 = sm["by_lead_day"][0]
                self.assertAlmostEqual(v["day1"]["deb_gap"], d1["ifs_mae_debiased_diurnal_c"] - d1["zeus_mae_debiased_diurnal_c"], places=12)
                self.assertEqual(v["day1"]["deb_ci"], d1["ci90"]["gap_debiased_diurnal_c"])
                self.assertIn(v["day1"]["deb_class"], ("zeus", "ifs", "unclear"))
                self.assertEqual(sum(v["day1_counts"].values()), len(self.PLACES))
                self.assertIsNotNone(v["lead_hour_0"]["deb_ci"])
                self.assertEqual(sorted(out["map_status"]), ["a", "b"])
                led = out["ledger"]["recent"]
                self.assertEqual(len(led["reproduced"]) + len(led["not_reproduced"]), n_runs)
                self.assertEqual(led["runs"], n_runs)
                rows = out["reproduction"]
                self.assertEqual(len(rows), len(self.run_ids(n_dates)[0]) + len(self.run_ids(n_dates)[1]))
                self.assertEqual(out["reproduction_summary"]["checked_runs"], len(rows))
                # nothing in the overview names a method: the page reads it from summary.json
                self.assertNotIn("percentile bootstrap over start dates", json.dumps(out))


if __name__ == "__main__":
    unittest.main()
