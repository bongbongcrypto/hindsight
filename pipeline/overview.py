#!/usr/bin/env python3
"""Aggregate the per-place score files into one file for the page.

Writes data/overview.json from data/scores/*.json, data/scores-seasonal/*.json,
data/summary*.json, data/runs.json, data/places.json, data/points/*.json,
data/observed/*.json and data/hash-matrix/*.json. Standard library only.

The numbers use the same formulas as site/app.js (rowStats, classify,
placeStatus, leadZero, verdictSet, hashFacts). Nothing is rounded here: the
page rounds when it prints, exactly as before, and both sides run the same
IEEE double arithmetic in the same order, so the values are identical.

Run: python -I pipeline/overview.py --data data
"""

import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import sys

SCHEMA = "hindsight-overview/1"
SETS = ("recent", "seasonal")
MAXDAY = 15
DEFAULT_MIN_RUNS = 3
WIDE = 0.05
CANON_SETTINGS = "ZSTD bitshuffle clevel 9 typesize 2"
# variant keys of the score files: z, i, gap, includes-zero flag
VARIANTS = {
    "constant": ("zeus_mae_debiased_c", "ifs_mae_debiased_c", "gap_debiased_c",
                 "gap_debiased_includes_zero"),
    "diurnal": ("zeus_mae_debiased_diurnal_c", "ifs_mae_debiased_diurnal_c",
                "gap_debiased_diurnal_c", "gap_debiased_diurnal_includes_zero"),
}
MINER_RE = re.compile(r"_miner_([A-Za-z0-9]+)_rank_")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def present(x):
    return x is not None


def sub(a, b):
    return None if a is None or b is None else a - b


# ---------- formulas of app.js ----------

def classify(gap, ci, includes):
    """zeus, ifs, unclear (interval includes 0 or missing) or None (no value)."""
    if gap is None:
        return None
    if not ci or includes:
        return "unclear"
    return "zeus" if gap > 0 else "ifs"


def row_stats(row, variant):
    """app.js rowStats: gap = IFS minus Zeus after removing the offset."""
    if not row:
        return None
    kz, ki, kg, kinc = VARIANTS[variant]
    z, f = row.get(kz), row.get(ki)
    c = row.get("ci90") or None
    gap = sub(f, z)
    ci = c.get(kg) if c else None
    inc = c.get(kinc) if c else None
    return {"z": z, "i": f, "gap": gap, "ci": ci, "cls": classify(gap, ci, inc),
            "raw_gap": row["ifs_mae_c"] - row["zeus_mae_c"],
            "raw_ci": c.get("gap_c") if c else None}


def set_variant(summary):
    d1 = summary["by_lead_day"][0]
    return "diurnal" if d1.get(VARIANTS["diurnal"][0]) is not None else "constant"


def min_runs(summary):
    return summary.get("min_runs_shown_by_default") or DEFAULT_MIN_RUNS


def day_row(score, day):
    for r in score["by_lead_day"]:
        if r["lead_day"] == day:
            return r
    return None


def lead_zero(place, run_ids, points, observed):
    """Raw error at the model start hour over every run with an observation."""
    obs = observed[place]
    idx = {t: i for i, t in enumerate(obs["times_utc"])}
    z = f = 0.0
    n = zc = 0
    for rid in run_ids:
        pt = points[rid]
        i = idx.get(pt["model_start_utc"][:16])
        o = None if i is None else obs["temperature_2m"][i]
        zv, iv = pt["zeus"][place][0], pt["ifs"][place][0]
        if o is None or zv is None or iv is None:
            continue
        ze, ie = abs(zv - o), abs(iv - o)
        z += ze
        f += ie
        n += 1
        if ze < ie:
            zc += 1
    if not n:
        return None
    return {"runs": n, "zeus_mae": z / n, "ifs_mae": f / n, "gap": f / n - z / n,
            "zeus_closer_share": zc / n}


def place_status(classes):
    """app.js placeStatus for the sets in view: a class, 'unclear' or 'differ'."""
    if len(classes) == 1:
        return classes[0] or "unclear"
    if classes[0] == classes[1]:
        return classes[0] or "unclear"
    return "differ"


def growth_facts(summary):
    cs = summary.get("common_run_set") or {}
    g = cs.get("gap_growth") or []
    if not g:
        return None
    first = [r["gap_c"] for r in g[:6]]
    last = g[-1]
    keep = ("lead_day", "gap_c", "gap_lead_hour_0_c", "growth_c", "growth_ci90",
            "growth_includes_zero")
    return {"runs": len(cs["runs"]), "days": len(g), "lo": min(first), "hi": max(first),
            "nfirst": len(first), "last": {k: last.get(k) for k in keep}}


def set_block(key, summary, scores, places, points, observed):
    variant = set_variant(summary)
    mr = min_runs(summary)
    run_ids = list(summary["runs"])
    day_set = set()
    for r in summary["by_lead_day"]:
        if r["lead_day"] <= MAXDAY and r["runs"] >= mr:
            day_set.add(r["lead_day"])
    out_places = {}
    counts = {"zeus": 0, "ifs": 0, "unclear": 0}
    wide = 0
    for p in places:
        pid = p["id"]
        sc = scores[pid]
        days = {}
        for r in sc["by_lead_day"]:
            if r["lead_day"] > MAXDAY or r["runs"] < mr:
                continue
            st = row_stats(r, variant)
            days[str(r["lead_day"])] = {
                "runs": r["runs"], "hours": r["hours"],
                "zeus_mae": r["zeus_mae_c"], "ifs_mae": r["ifs_mae_c"],
                "raw_gap": st["raw_gap"], "raw_ci": st["raw_ci"],
                "deb_zeus": st["z"], "deb_ifs": st["i"],
                "deb_gap": st["gap"], "deb_ci": st["ci"], "class": st["cls"],
            }
        st1 = row_stats(day_row(sc, 1), variant)  # no minimum-runs rule for the map
        cls1 = st1["cls"] if st1 else None
        counts[cls1 or "unclear"] += 1
        if st1 and st1["gap"] is not None and st1["gap"] - st1["raw_gap"] > WIDE:
            wide += 1
        out_places[pid] = {"day1_class": cls1, "lead_hour_0": lead_zero(pid, run_ids, points, observed),
                           "days": days}
    # verdict line of the set (app.js verdictSet)
    d1 = summary["by_lead_day"][0]
    c = d1.get("ci90")
    st = row_stats(d1, variant)
    l0 = summary["lead_hour_0"]
    kz, ki, kg, _ = VARIANTS[variant]
    diurnal = variant == "diurnal"
    raw_cls = classify(st["raw_gap"], st["raw_ci"], c.get("gap_includes_zero") if c else None)
    l0_ci = l0.get("ci90") or {}
    verdict = {
        "variant": variant,
        "places": len(places),
        "day1_counts": counts,
        "wide_places": wide,
        "day1": {
            "runs": d1["runs"], "hours": d1["hours"],
            "zeus_mae": d1["zeus_mae_c"], "ifs_mae": d1["ifs_mae_c"],
            "raw_gap": st["raw_gap"], "raw_ci": st["raw_ci"], "raw_class": raw_cls,
            "deb_zeus": st["z"], "deb_ifs": st["i"], "deb_gap": st["gap"], "deb_ci": st["ci"],
            "deb_class": st["cls"],
            "constant_gap": sub(d1.get("ifs_mae_debiased_c"), d1.get("zeus_mae_debiased_c")),
            "constant_ci": c.get("gap_debiased_c") if c else None,
        },
        "lead_hour_0": {
            "runs": l0.get("runs") or len(run_ids),
            "zeus_mae": l0["zeus_mae_c"], "ifs_mae": l0["ifs_mae_c"],
            "raw_gap": l0["ifs_mae_c"] - l0["zeus_mae_c"], "raw_ci": l0_ci.get("gap_c"),
            "deb_gap": sub(l0.get(ki), l0.get(kz)), "deb_ci": l0_ci.get(kg),
        },
        # the verdict the page leads with: debiased for the diurnal set, raw for the constant set
        "headline": {
            "basis": "debiased_diurnal" if diurnal else "raw",
            "zeus_mae": st["z"] if diurnal else d1["zeus_mae_c"],
            "ifs_mae": st["i"] if diurnal else d1["ifs_mae_c"],
            "gap": st["gap"] if diurnal else st["raw_gap"],
            "ci": st["ci"] if diurnal else st["raw_ci"],
            "class": st["cls"] if diurnal else raw_cls,
        },
        "growth": growth_facts(summary),
    }
    return {
        "run_ids": run_ids,
        "variant": variant,
        "min_runs_shown": mr,
        "lead_days": sorted(day_set),
        "verdict": verdict,
        "places": out_places,
    }


def status_views(blocks, places):
    """Map status for each sample view, as app.js placeStatus."""
    out = {}
    for p in places:
        pid = p["id"]
        cl = {k: blocks[k]["places"][pid]["day1_class"] for k in SETS}
        out[pid] = {"recent": place_status([cl["recent"]]),
                    "seasonal": place_status([cl["seasonal"]]),
                    "all": place_status([cl["recent"], cl["seasonal"]])}
    return out


# ---------- run ledger and reproduction ----------

def miner_of(file_name, fallback=None):
    m = MINER_RE.search(file_name or "")
    return m.group(1) if m else fallback


def run_start(run):
    return "%s-%s-%sT%s:00:00Z" % (run[0:4], run[4:6], run[6:8], run[8:10])


def is_recipe_result(x):
    """The published recipe: array as stored, one thread, the Zeus settings."""
    s = x.get("settings")
    return x.get("array") == "as_stored" and x.get("threads") == 1 and \
        (s is None or s == CANON_SETTINGS)


def matrix_checks(matrix_files):
    """Per run: recipe results and other variants, from data/hash-matrix files."""
    runs = {}
    for path, d in matrix_files:
        run = d.get("run")
        if not run:
            continue
        slot = runs.setdefault(run, {"recipe": [], "variants": [], "files": [], "file_name": None})
        slot["files"].append(path)
        slot["file_name"] = slot["file_name"] or d.get("file")
        for v in d.get("versions", []):
            for x in v.get("results", []):
                rec = {"blosc2": v.get("blosc2"), "array": x.get("array"), "threads": x.get("threads"),
                       "settings": x.get("settings"), "rep": x.get("rep"),
                       "equals_header": bool(x.get("equals_header")), "source": path}
                (slot["recipe"] if is_recipe_result(x) else slot["variants"]).append(rec)
    return runs


def header_equals_chain(commitment):
    st = (commitment or {}).get("status")
    if st == "header_matches_chain":
        return True
    if st == "mismatch":
        return False
    return None


def reproduction_rows(runs, matrix):
    rows = {}
    for rid, r in runs.items():
        m = matrix.get(rid, {"recipe": [], "variants": [], "files": []})
        name = (r.get("file") or {}).get("name")
        hk = miner_of(name, r.get("miner_hotkey")) or r.get("miner_hotkey")
        variants = []
        for v in (r.get("hash_evidence") or {}).get("variants", []):
            if v.get("setting") == "1 thread":
                continue  # the recipe itself
            t = re.search(r"\((\d+)\)", v.get("setting") or "")
            variants.append({"blosc2": r["hash_evidence"].get("blosc2"), "array": "as_stored",
                             "threads": int(t.group(1)) if t else None, "settings": None, "rep": None,
                             "equals_header": bool(v.get("equals_header")), "source": "data/runs.json"})
        variants += m["variants"]
        versions = {r["hash_evidence"]["blosc2"]} if (r.get("hash_evidence") or {}).get("blosc2") else set()
        versions |= {x["blosc2"] for x in m["recipe"] if x["blosc2"]}
        rows[rid] = {
            "run": rid,
            "model_start_utc": r.get("model_start_utc") or run_start(rid),
            "set": "seasonal" if r.get("set") == "seasonal" else "recent",
            "miner_hotkey": hk, "miner_short": (hk or "")[:8],
            "header_equals_chain": header_equals_chain(r.get("commitment")),
            "recipe_reproduced": any(v.get("setting") == "1 thread" and v.get("equals_header")
                                     for v in (r.get("hash_evidence") or {}).get("variants", [])),
            "float16_inexact_values": (r.get("grid_and_units") or {}).get("values_not_exact_in_float16"),
            "matrix_recipe_reproduced": any(x["equals_header"] for x in m["recipe"]) if m["recipe"] else None,
            "blosc2_versions": sorted(versions),
            "variants_tried": variants,
            "source": ["data/runs.json"] + m["files"],
        }
    for rid, m in matrix.items():
        if rid in rows or not m["recipe"]:
            continue  # no recipe check: only other variants, so no row
        hk = miner_of(m["file_name"])
        rows[rid] = {
            "run": rid, "model_start_utc": run_start(rid), "set": "check_only",
            "miner_hotkey": hk, "miner_short": (hk or "")[:8],
            "header_equals_chain": None,
            "float16_inexact_values": None,
            "recipe_reproduced": any(x["equals_header"] for x in m["recipe"]),
            "matrix_recipe_reproduced": any(x["equals_header"] for x in m["recipe"]),
            "blosc2_versions": sorted({x["blosc2"] for x in m["recipe"] if x["blosc2"]}),
            "variants_tried": m["variants"],
            "source": list(m["files"]),
        }
    return [rows[k] for k in sorted(rows)]


def reproduction_summary(rows):
    rep = [r["run"] for r in rows if r["recipe_reproduced"]]
    notrep = [r["run"] for r in rows if not r["recipe_reproduced"]]
    by_set = {}
    for s in SETS + ("check_only",):
        sel = [r for r in rows if r["set"] == s]
        by_set[s] = {"checked": len(sel), "reproduced": sum(1 for r in sel if r["recipe_reproduced"]),
                     "not_reproduced": sum(1 for r in sel if not r["recipe_reproduced"])}
    groups = {}
    for r in rows:
        groups.setdefault(r["miner_hotkey"], []).append(r)
    by_miner = []
    for hk, g in groups.items():
        g = sorted(g, key=lambda r: r["run"])
        ok = [r["run"] for r in g if r["recipe_reproduced"]]
        no = [r["run"] for r in g if not r["recipe_reproduced"]]
        item = {"miner_hotkey": hk, "miner_short": g[0]["miner_short"], "checked": len(g),
                "reproduced": len(ok), "not_reproduced": len(no),
                "first_run": g[0]["run"], "last_run": g[-1]["run"],
                "last_reproduced_run": ok[-1] if ok else None,
                "first_not_reproduced_run": no[0] if no else None,
                "pattern": "all" if not no else ("none" if not ok else "changes")}
        if item["pattern"] == "changes":
            item["split_by_date"] = max(ok) < min(no)
        by_miner.append(item)
    by_miner.sort(key=lambda m: (m["first_run"], m["miner_hotkey"] or ""))
    first_fail = min(notrep) if notrep else None
    return {"checked_runs": len(rows), "reproduced": len(rep),
            "not_reproduced": len(notrep),
            "first_not_reproduced_run": first_fail,
            "reproduced_after_first_failure": sum(1 for r in rep if r > first_fail) if first_fail else 0,
            "date_separates": bool(rep and notrep and max(rep) < min(notrep)),
            "by_miner": by_miner,
            "by_set": by_set}


# Label the pipeline writes as commitment.source for a commitment read from a
# witness snapshot (pipeline.py SNAPSHOT_LABEL).
SNAPSHOT_LABEL = "SN19 witness snapshot"
# A snapshot holds a run's whole commit cycle when it was taken after the
# last commitment of that cycle (commits arrive up to about 48 minutes after
# the model start) and before the next cycle's first one (6 h 30 min).
WINDOW_FROM_MIN = 48
WINDOW_TO_MIN = 6 * 60 + 29


def parse_time(text):
    """'2026-12-09T16:35:48.000Z' -> naive UTC datetime, or None."""
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.datetime.strptime(text, fmt)
        except (TypeError, ValueError):
            continue
    return None


def snapshot_times(data):
    """Chain times of the witness snapshots in data/commitments/index.jsonl
    (empty when the file is missing)."""
    path = os.path.join(data, "commitments", "index.jsonl")
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                t = parse_time(json.loads(line).get("time"))
            except (ValueError, AttributeError):
                continue      # a malformed line is skipped, not fatal
            if t is not None:
                out.append(t)
    return sorted(out)


def cycle_has_snapshot(run_id, times):
    """Did a witness snapshot fall inside this run's commit window?"""
    try:
        start = datetime.datetime.strptime(run_id, "%Y%m%d%H")
    except (TypeError, ValueError):
        return False          # not a run id: not eligible
    lo = start + datetime.timedelta(minutes=WINDOW_FROM_MIN)
    hi = start + datetime.timedelta(minutes=WINDOW_TO_MIN)
    return any(lo <= t < hi for t in times)


def ledger(runs, blocks, snap_times=None):
    """app.js hashFacts, per set, plus the miner counts of minerNote.

    Per set, besides the header-equals-chain and reproduction counts:
    sources (commitment.source -> runs), read_via_snapshot (runs read from
    the SN19 witness snapshot), snapshot_eligible (runs whose start cycle had
    a snapshot in its commit window according to index.jsonl, plus any run
    that was read from one) and archive_crosscheck (match / differs /
    unavailable over the snapshot-read runs; a snapshot-read record without
    the cross-check field counts as unavailable)."""
    times = snap_times or []
    out = {}
    for k in SETS:
        ids = blocks[k]["run_ids"]
        rep, not_rep, chain, src, mins = [], [], 0, {}, []
        via_snap, eligible = 0, 0
        cross = {"match": 0, "differs": 0, "unavailable": 0}
        for rid in ids:
            r = runs[rid]
            (rep if r["recomputed_equals_header"] else not_rep).append(rid)
            # a run whose chain read failed (status not_verified) has no
            # source and no minutes: it is kept out of both
            c = r.get("commitment") or {}
            if c.get("status") == "header_matches_chain":
                chain += 1
            if c.get("source"):
                src[c["source"]] = src.get(c["source"], 0) + 1
            read_snap = c.get("source") == SNAPSHOT_LABEL
            if read_snap:
                via_snap += 1
                st = (c.get("archive_crosscheck") or {}).get("status")
                cross[st if st in cross else "unavailable"] += 1
            if read_snap or cycle_has_snapshot(rid, times):
                eligible += 1
            m = c.get("minutes_after_model_start")
            if m is not None:
                mins.append(m)
        out[k] = {"runs": len(ids), "header_equals_chain": chain, "reproduced": sorted(rep),
                  "not_reproduced": sorted(not_rep), "sources": src,
                  "read_via_snapshot": via_snap, "snapshot_eligible": eligible,
                  "archive_crosscheck": cross,
                  "minutes_after_model_start_min": min(mins) if mins else None,
                  "minutes_after_model_start_max": max(mins) if mins else None}
    m = {}
    for r in runs.values():
        slot = m.setdefault(r["miner_hotkey"], [0, 0])
        slot[0 if r["recomputed_equals_header"] else 1] += 1
    out["miners"] = {"keys": len(m), "runs": len(runs),
                     "mixed": sum(1 for a, b in m.values() if a and b),
                     "never_reproduced": sum(1 for a, b in m.values() if not a)}
    return out


# ---------- driver ----------

def build(data):
    places = load(os.path.join(data, "places.json"))["places"]
    runs = load(os.path.join(data, "runs.json"))["runs"]
    summaries = {"recent": load(os.path.join(data, "summary.json")),
                 "seasonal": load(os.path.join(data, "summary-seasonal.json"))}
    for k, s in summaries.items():
        want = k
        got = "seasonal" if s.get("set") == "seasonal" else "recent"
        if got != want:
            raise SystemExit("summary for %s has set %r" % (k, s.get("set")))
    inputs = {}

    def rel(path):
        return os.path.relpath(path, data).replace(os.sep, "/")

    def read(path):
        inputs["data/" + rel(path)] = sha256_file(path)
        return load(path)

    for name in ("places.json", "runs.json", "summary.json", "summary-seasonal.json"):
        inputs["data/" + name] = sha256_file(os.path.join(data, name))
    snap_index = os.path.join(data, "commitments", "index.jsonl")
    if os.path.exists(snap_index):
        inputs["data/commitments/index.jsonl"] = sha256_file(snap_index)
    scores = {"recent": {}, "seasonal": {}}
    for k, d in (("recent", "scores"), ("seasonal", "scores-seasonal")):
        for p in places:
            scores[k][p["id"]] = read(os.path.join(data, d, p["id"] + ".json"))
    observed = {p["id"]: read(os.path.join(data, "observed", p["id"] + ".json")) for p in places}
    points = {}
    for k in SETS:
        for rid in summaries[k]["runs"]:
            if rid not in points:
                points[rid] = read(os.path.join(data, "points", rid + ".json"))
    matrix_files = []
    for path in sorted(glob.glob(os.path.join(data, "hash-matrix", "*.json"))):
        matrix_files.append(("data/" + rel(path), read(path)))

    blocks = {k: set_block(k, summaries[k], scores[k], places, points, observed) for k in SETS}
    rows = reproduction_rows(runs, matrix_checks(matrix_files))
    return {
        "schema": SCHEMA,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "inputs_sha256": dict(sorted(inputs.items())),
        "place_ids": [p["id"] for p in places],
        "sets": blocks,
        "map_status": status_views(blocks, places),
        "ledger": ledger(runs, blocks, snapshot_times(data)),
        "reproduction": rows,
        "reproduction_summary": reproduction_summary(rows),
    }


def dump(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", default="data")
    args = ap.parse_args(argv)
    out = build(args.data)
    path = os.path.join(args.data, "overview.json")
    if os.path.exists(path):
        old = load(path)
        if old.get("schema") == out["schema"]:
            old["generated_at"] = out["generated_at"]
            if dump(old) == dump(out):
                print("overview.json is current, not rewritten")
                return 0
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dump(out))
    print("wrote %s (%d bytes)" % (path, os.path.getsize(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
