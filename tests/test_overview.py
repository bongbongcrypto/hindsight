"""Checks for pipeline/overview.py: python3 -I -m unittest discover -s tests

Expected numbers are re-derived here from the raw score, points and observed
files with their own few lines, not copied from data/overview.json.
"""

import importlib.util
import json
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DATA = os.path.join(ROOT, "data")


def load_module():
    spec = importlib.util.spec_from_file_location("hindsight_overview", os.path.join(ROOT, "pipeline", "overview.py"))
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
        sm = jl("summary.json")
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
            for key, a, b in (("gap_c", "ifs_mae_c", "zeus_mae_c"),
                              ("gap_debiased_c", "ifs_mae_debiased_c", "zeus_mae_debiased_c")):
                point = row[a] - row[b]
                lo, hi = bd[key]
                self.assertLessEqual(lo, point + 1e-9)
                self.assertGreaterEqual(hi, point - 1e-9)
                # loose agreement with the run interval
                rlo, rhi = ci[key]
                self.assertLess(abs(lo - rlo), 0.1)
                self.assertLess(abs(hi - rhi), 0.1)

    def test_seasonal_summary_has_no_start_date_interval(self):
        sm = jl("summary-seasonal.json")
        self.assertNotIn("by_start_date", json.dumps(sm))
        blk = sm["bootstrap"]["start_date_blocks"]
        self.assertFalse(blk["separate_interval"])
        self.assertEqual(blk["dates"], blk["runs"])


if __name__ == "__main__":
    unittest.main()
