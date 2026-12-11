#!/usr/bin/env python3
"""Hash matrix: can any compression condition reproduce a committed hash?

Manual, one-off check. Three sub-commands, run by the workflow hash-matrix:

  prepare   download the newest run file listed in data/runs.json, check its
            size and SHA-256 like the pipeline does, and write the stored
            values as float16 (.npy) plus the header values (.json).
  compress  inside a venv with one blosc2 version: compress the float16
            values under many conditions and record sha256(compressed +
            hotkey) for each next to the header prediction_hash.
  merge     join the per-version results into data/hash-matrix/<run>.json.

Recipe (Orpheus-AI/Zeus f4d7826a): blosc2.compress(arr.astype(float16)
.tobytes(), typesize=2, clevel=9, filter=BITSHUFFLE, codec=ZSTD), hash =
sha256(compressed + hotkey utf-8). The array is always flattened in C order
(ndarray.tobytes default).
"""

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
THREADS = [2, 4, 8, 16, 32, 64]
# (codec, filter, clevel, typesize): the Zeus recipe, then the "params" plan.
# The validator hashes the bytes a miner sends and never recompresses, so a
# miner may use any blosc2 settings; these are the cheap single-thread ones.
CANON = ("ZSTD", "BITSHUFFLE", 9, 2)
PARAMS = ([("ZSTD", "BITSHUFFLE", c, 2) for c in range(1, 9)] + [
    ("ZSTD", "SHUFFLE", 9, 2),
    ("ZSTD", "SHUFFLE", 1, 2),
    ("ZSTD", "SHUFFLE", 1, 8),      # blosc2.compress() defaults in 4.0.0
    ("ZSTD", "NOFILTER", 9, 2),
    ("ZSTD", "BITSHUFFLE", 9, 4),
    ("LZ4", "BITSHUFFLE", 9, 2),
    ("LZ4", "SHUFFLE", 5, 2),
    ("LZ4HC", "BITSHUFFLE", 9, 2),
    ("BLOSCLZ", "SHUFFLE", 9, 2),
    ("ZLIB", "BITSHUFFLE", 9, 2),
])


def load_pipeline():
    spec = importlib.util.spec_from_file_location(
        "hindsight_pipeline", os.path.join(HERE, "pipeline.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hindsight_pipeline"] = mod
    spec.loader.exec_module(mod)
    return mod


def newest_run(data_dir):
    with open(os.path.join(data_dir, "runs.json"), encoding="utf-8") as fh:
        runs = json.load(fh)["runs"]
    return sorted(runs)[-1]


def plan(mode="full"):
    """(label, array variant, threads, repeat, settings) in priority order:
    every array variant on one thread first, then the thread counts."""
    if mode == "single":
        # independent re-check of one run: the stored array, one thread
        return [("as_stored", "as_stored", 1, 1, CANON)]
    if mode == "threads":
        # short follow-up: the 1-thread runs of the full plan took ~130 s
        # each, so only the thread behaviour is probed
        return [("as_stored", "as_stored", 2, 1, CANON),
                ("as_stored", "as_stored", 2, 2, CANON),
                ("as_stored", "as_stored", 64, 1, CANON)]
    if mode == "params":
        # other single-thread settings a miner could have used
        return [("as_stored", "as_stored", 1, 1, s) for s in PARAMS]
    out = [("as_stored", "as_stored", 1, 1, CANON),
           ("lat_flipped", "lat_flipped", 1, 1, CANON),
           ("no_lead0", "no_lead0", 1, 1, CANON),
           ("lat_flipped_no_lead0", "lat_flipped_no_lead0", 1, 1, CANON)]
    for rep in (1, 2):
        for n in THREADS:
            out.append(("as_stored", "as_stored", n, rep, CANON))
    return out


def settings_name(s):
    codec, filt, clevel, typesize = s
    return "%s %s clevel %d typesize %d" % (codec, filt.lower(), clevel, typesize)


def cmd_prepare(args):
    import h5py
    import numpy as np
    pl = load_pipeline()
    run = args.run or newest_run(args.data)
    item = pl.hf_run_file(run)
    revision = pl.hf_revision()
    url = pl.HF_FILE + revision + "/" + urllib.parse.quote(item["path"])
    path = os.path.join(args.work, "zeus.nc")
    pl.download(url, path)
    size = os.path.getsize(path)
    sha = pl.sha256_file(path)
    lfs = item.get("lfs") or {}
    if size != item.get("size"):
        sys.exit("size %d != listed %s" % (size, item.get("size")))
    if lfs.get("oid") and sha != lfs["oid"]:
        sys.exit("sha256 differs from the listed object id")
    with h5py.File(path, "r") as f:
        dset = f[pl.VARIABLE]
        attrs = dset.attrs
        meta = {
            "run": run,
            "file_name": item["path"].split("/")[-1],
            "file_sha256": sha,
            "hotkey": pl._text(attrs["miner_hotkey"]),
            "header_prediction_hash": pl._text(attrs["prediction_hash"]),
            "stored_dtype": str(dset.dtype),
            "stored_shape": [int(x) for x in dset.shape],
            "latitude_first": float(f["latitude"][0]),
            "latitude_last": float(f["latitude"][-1]),
        }
        arr16 = dset[...].astype(np.float16)
    os.remove(path)
    np.save(os.path.join(args.work, "arr16.npy"), arr16)
    with open(os.path.join(args.work, "meta.json"), "w",
              encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1, sort_keys=True)
    print("prepared", run, meta["stored_shape"], meta["header_prediction_hash"])


def cmd_compress(args):
    import numpy as np
    import blosc2
    with open(os.path.join(args.work, "meta.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    arr = np.load(os.path.join(args.work, "arr16.npy"))
    hotkey, want = meta["hotkey"], meta["header_prediction_hash"]
    views = {
        "as_stored": lambda: arr,
        "lat_flipped": lambda: arr[:, ::-1, :],
        "no_lead0": lambda: arr[1:],
        "lat_flipped_no_lead0": lambda: arr[1:, ::-1, :],
    }
    started = time.monotonic()
    results, skipped = [], []
    matched = False
    for label, view, n, rep, setting in plan(args.plan):
        name = "%s, %d thread%s, rep %d" % (label, n, "" if n == 1 else "s", rep)
        if setting != CANON:
            name += ", " + settings_name(setting)
        if matched:
            skipped.append({"variant": name, "why": "an earlier variant matched"})
            continue
        if time.monotonic() - started > 60.0 * args.budget_min:
            skipped.append({"variant": name, "why": "time budget"})
            continue
        data = np.ascontiguousarray(views[view]()).tobytes()
        t0 = time.monotonic()
        blosc2.set_nthreads(n)
        codec, filt, clevel, typesize = setting
        comp = blosc2.compress(data, typesize=typesize, clevel=clevel,
                               filter=getattr(blosc2.Filter, filt),
                               codec=getattr(blosc2.Codec, codec))
        sec = time.monotonic() - t0
        h = hashlib.sha256(comp + hotkey.encode("utf-8")).hexdigest()
        rec = {"variant": name, "array": label, "threads": n, "rep": rep,
               "settings": settings_name(setting),
               "blosc2_nthreads_after_set": int(getattr(blosc2, "nthreads", -1)),
               "compressed_bytes": len(comp),
               "compressed_sha256": hashlib.sha256(comp).hexdigest(),
               "hash": h, "equals_header": h == want,
               "seconds": round(sec, 1)}
        results.append(rec)
        matched = matched or rec["equals_header"]
        print(json.dumps(rec, sort_keys=True), flush=True)
    out = {"blosc2": blosc2.__version__, "numpy": np.__version__,
           "cpu_count": os.cpu_count(), "results": results,
           "not_run": skipped}
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)


def determinism(results):
    """Per array variant and thread count: did the repeats give one hash?"""
    groups = {}
    for r in results:
        groups.setdefault((r["array"], r["threads"]), []).append(r["hash"])
    return {"%s, %d threads" % k: ("same" if len(set(v)) == 1 else "differs")
            for k, v in sorted(groups.items()) if len(v) > 1}


def cmd_merge(args):
    with open(os.path.join(args.work, "meta.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    versions, any_match = [], False
    for path in args.partial:
        with open(path, encoding="utf-8") as fh:
            part = json.load(fh)
        part["determinism_repeats"] = determinism(part["results"])
        part["matches"] = [r["variant"] for r in part["results"]
                           if r["equals_header"]]
        any_match = any_match or bool(part["matches"])
        versions.append(part)
    doc = {"run": meta["run"], "file": meta["file_name"],
           "file_sha256": meta["file_sha256"],
           "header_prediction_hash": meta["header_prediction_hash"],
           "stored": {k: meta[k] for k in
                      ("stored_dtype", "stored_shape", "latitude_first",
                       "latitude_last")},
           "recipe_source": "Orpheus-AI/Zeus commit f4d7826a",
           "any_variant_matches": any_match, "versions": versions}
    os.makedirs(args.data_out, exist_ok=True)
    dest = os.path.join(args.data_out, meta["run"] + args.suffix + ".json")
    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print("wrote", dest, "any match:", any_match)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--data", default="data")
    p.add_argument("--work", required=True)
    p.add_argument("--run", default="", help="run id YYYYMMDDHH; default: newest in runs.json")
    p.set_defaults(fn=cmd_prepare)
    p = sub.add_parser("compress")
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--budget-min", type=float, default=6.0)
    p.add_argument("--plan", choices=["full", "threads", "single", "params"],
                   default="full")
    p.set_defaults(fn=cmd_compress)
    p = sub.add_parser("merge")
    p.add_argument("--work", required=True)
    p.add_argument("--data-out", default="data/hash-matrix")
    p.add_argument("--suffix", default="")
    p.add_argument("partial", nargs="+")
    p.set_defaults(fn=cmd_merge)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
