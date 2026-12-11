#!/usr/bin/env python3
"""Scoring pipeline: public Zeus (SN18) forecast files -> per-place scores.

Everything here is standard library except the two functions that open a
Zeus file (h5py, numpy, blosc2; imported lazily and installed only inside
GitHub Actions from pipeline/requirements.txt).

Usage:
    python3 -I pipeline/pipeline.py places --out data/places.json
    python3 -I pipeline/pipeline.py run --data data --max-runs 12 \
        [--github-output "$GITHUB_OUTPUT"]
    python3 -I pipeline/pipeline.py rescore --data data

Exit codes: 0 ok, 2 hard failure (nothing written), 4 data written but at
least one run's hash recipe did not reproduce the published hash.
"""

import argparse
import datetime
import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

HF_REPO = "orpheus-zeus/Zeus-API-forecasts"
HF_API = "https://huggingface.co/api/datasets/" + HF_REPO
HF_FILE = "https://huggingface.co/datasets/" + HF_REPO + "/resolve/"
VARIABLE = "2m_temperature"
ARCHIVE_URL = "https://archive.chain.opentensor.ai"
ARCHIVE_LABEL = "archive node"
SNAPSHOT_LABEL = "SN19 witness snapshot"
OPEN_METEO_ERA5 = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_RUNS = "https://single-runs-api.open-meteo.com/v1/forecast"
NETUID = 18
STEPS = 361
GRID_STEP = 0.25
KELVIN = 273.15
USER_AGENT = "hindsight-pipeline/1 (python-urllib)"
SCHEMA = 1
# Variables in the on-chain commitment, in the order the subnet hashes them
# (sorted names), 32 bytes each; first field = 0-360 h window.
COMMIT_VARS = ["100m_u_component_of_wind", "100m_v_component_of_wind",
               "2m_temperature", "surface_solar_radiation_downwards"]
SANITY_HOURS = 48


class PipelineError(Exception):
    """A condition that must turn the run red without writing data."""


def _load_witness():
    path = os.path.join(HERE, "..", "witness", "witness.py")
    spec = importlib.util.spec_from_file_location("hindsight_witness", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


witness = _load_witness()


def log(msg):
    print(witness.clean_text(msg, 600), flush=True)


# ------------------------------------------------------------------ places
#
# id, name, country, continent, latitude, longitude (city centre, degrees).
PLACES = [
    ("cairo", "Cairo", "Egypt", "Africa", 30.04, 31.24),
    ("lagos", "Lagos", "Nigeria", "Africa", 6.52, 3.38),
    ("nairobi", "Nairobi", "Kenya", "Africa", -1.29, 36.82),
    ("johannesburg", "Johannesburg", "South Africa", "Africa", -26.20, 28.05),
    ("cape-town", "Cape Town", "South Africa", "Africa", -33.92, 18.42),
    ("casablanca", "Casablanca", "Morocco", "Africa", 33.57, -7.59),
    ("dakar", "Dakar", "Senegal", "Africa", 14.69, -17.45),
    ("tokyo", "Tokyo", "Japan", "Asia", 35.68, 139.69),
    ("seoul", "Seoul", "South Korea", "Asia", 37.57, 126.98),
    ("beijing", "Beijing", "China", "Asia", 39.90, 116.41),
    ("mumbai", "Mumbai", "India", "Asia", 19.08, 72.88),
    ("delhi", "Delhi", "India", "Asia", 28.61, 77.21),
    ("singapore", "Singapore", "Singapore", "Asia", 1.35, 103.82),
    ("bangkok", "Bangkok", "Thailand", "Asia", 13.76, 100.50),
    ("dubai", "Dubai", "United Arab Emirates", "Asia", 25.20, 55.27),
    ("novosibirsk", "Novosibirsk", "Russia", "Asia", 55.01, 82.93),
    ("jakarta", "Jakarta", "Indonesia", "Asia", -6.21, 106.85),
    ("london", "London", "United Kingdom", "Europe", 51.51, -0.13),
    ("paris", "Paris", "France", "Europe", 48.86, 2.35),
    ("berlin", "Berlin", "Germany", "Europe", 52.52, 13.40),
    ("madrid", "Madrid", "Spain", "Europe", 40.42, -3.70),
    ("rome", "Rome", "Italy", "Europe", 41.90, 12.50),
    ("moscow", "Moscow", "Russia", "Europe", 55.76, 37.62),
    ("reykjavik", "Reykjavik", "Iceland", "Europe", 64.15, -21.94),
    ("istanbul", "Istanbul", "Turkey", "Europe", 41.01, 28.98),
    ("longyearbyen", "Longyearbyen", "Norway (Svalbard)", "Europe", 78.22, 15.63),
    ("new-york", "New York", "United States", "North America", 40.71, -74.01),
    ("los-angeles", "Los Angeles", "United States", "North America", 34.05, -118.24),
    ("chicago", "Chicago", "United States", "North America", 41.88, -87.63),
    ("houston", "Houston", "United States", "North America", 29.76, -95.37),
    ("toronto", "Toronto", "Canada", "North America", 43.65, -79.38),
    ("anchorage", "Anchorage", "United States", "North America", 61.22, -149.90),
    ("sao-paulo", "Sao Paulo", "Brazil", "South America", -23.55, -46.63),
    ("buenos-aires", "Buenos Aires", "Argentina", "South America", -34.60, -58.38),
    ("lima", "Lima", "Peru", "South America", -12.05, -77.04),
    ("manaus", "Manaus", "Brazil", "South America", -3.12, -60.02),
    ("santiago", "Santiago", "Chile", "South America", -33.45, -70.67),
    ("sydney", "Sydney", "Australia", "Oceania", -33.87, 151.21),
    ("perth", "Perth", "Australia", "Oceania", -31.95, 115.86),
    ("auckland", "Auckland", "New Zealand", "Oceania", -36.85, 174.76),
    ("honolulu", "Honolulu", "United States (Hawaii)", "Oceania", 21.31, -157.86),
    ("mcmurdo", "McMurdo Station", "Antarctica", "Antarctica", -77.85, 166.67),
]


def snap(lat, lon):
    """Nearest point of the 0.25 degree grid: latitude -90..90, longitude
    -180..179.75. Returns (lat_index, lon_index, grid_lat, grid_lon)."""
    i = int(math.floor((lat + 90.0) / GRID_STEP + 0.5))
    j = int(math.floor((lon + 180.0) / GRID_STEP + 0.5)) % 1440
    return i, j, -90.0 + GRID_STEP * i, -180.0 + GRID_STEP * j


def build_places():
    out = []
    for pid, name, country, continent, lat, lon in PLACES:
        _, _, glat, glon = snap(lat, lon)
        out.append({"id": pid, "name": name, "country": country,
                    "continent": continent, "latitude": lat,
                    "longitude": lon, "grid_latitude": glat,
                    "grid_longitude": glon})
    return {"schema": SCHEMA,
            "grid": {"step_degrees": GRID_STEP,
                     "latitude_range": [-90.0, 90.0],
                     "longitude_range": [-180.0, 179.75],
                     "rule": "nearest point of the 0.25 degree grid"},
            "places": out}


# --------------------------------------------------------------- utilities

def dumps(obj):
    return json.dumps(obj, sort_keys=True, indent=1,
                      ensure_ascii=True) + "\n"


def fmt_time(dt):
    return dt.strftime("%Y-%m-%dT%H:%M")


def parse_run(run):
    return datetime.datetime.strptime(run, "%Y%m%d%H")


def r3(x):
    return None if x is None else round(x, 3)


def http_get_json(url, tries=5):
    last = "no attempt"
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            last = "HTTP %d" % exc.code
            if exc.code != 429 and exc.code < 500:
                body = exc.read()[:200].decode("ascii", "replace")
                raise PipelineError("GET %s: %s %s" % (
                    url.split("?")[0], last, body))
        except (OSError, ValueError) as exc:
            last = "network error: %s" % type(exc).__name__
        time.sleep(min(60, 3 * 2 ** attempt))
    raise PipelineError("GET %s failed after %d attempts: %s"
                        % (url.split("?")[0], tries, last))


# -------------------------------------------------------------- ss58 / chain

def ss58_decode(text):
    n = 0
    for ch in text:
        n = n * 58 + witness._B58.index(ch)
    raw = n.to_bytes(35, "big")
    body, check = raw[:-2], raw[-2:]
    want = hashlib.blake2b(b"SS58PRE" + body, digest_size=64).digest()[:2]
    if want != check:
        raise PipelineError("bad ss58 checksum")
    return body[1:]


def commitment_key(netuid, hotkey):
    account = ss58_decode(hotkey)
    return (witness.commitment_prefix(netuid) + witness.twox64(account)
            + account)


def commitment_hash_from_decoded(decoded, variable=VARIABLE):
    """The 0-360 h hash for one variable from a decoded commitment.

    The first Raw field holds 32 bytes per variable in sorted name order.
    """
    fields = decoded["fields"]
    if not fields or fields[0].get("type") != "Raw":
        raise PipelineError("commitment has no raw first field")
    raw = bytes.fromhex(fields[0]["hex"])
    if len(raw) != 32 * len(COMMIT_VARS):
        raise PipelineError("first field has %d bytes, expected %d"
                            % (len(raw), 32 * len(COMMIT_VARS)))
    k = COMMIT_VARS.index(variable)
    return raw[32 * k:32 * (k + 1)].hex()


def find_in_snapshots(snap_dir, hotkey, block):
    """Look for the commitment (set at `block`) in this repo's snapshots.

    Returns a result dict, or None when no snapshot holds that exact
    commitment. A snapshot is matched only on hotkey and set-at block.
    """
    if not os.path.isdir(snap_dir):
        return None
    names = sorted(n for n in os.listdir(snap_dir)
                   if n.startswith("block-") and n.endswith(".json"))
    for name in names:
        with open(os.path.join(snap_dir, name), encoding="utf-8") as fh:
            doc = json.load(fh)
        for entry in doc.get("entries", []):
            if entry.get("account_ss58") != hotkey:
                continue
            dec = entry.get("decoded")
            if dec and dec.get("set_at_block") == block:
                return {"source": SNAPSHOT_LABEL,
                        "snapshot_file": name,
                        "snapshot_block": doc["block_number"],
                        "set_at_block": block,
                        "on_chain_hash": commitment_hash_from_decoded(dec)}
    return None


def archive_commitment(rpc, hotkey, block):
    """Read CommitmentOf(18, hotkey) and the time of `block` from the
    public archive node."""
    block_hash = rpc.call("chain_getBlockHash", [block])
    if not isinstance(block_hash, str):
        raise PipelineError("archive node returned no block hash")
    raw = rpc.call("state_getStorage", [
        "0x" + commitment_key(NETUID, hotkey).hex(), block_hash])
    if raw is None:
        raise PipelineError("no commitment for this hotkey at that block")
    value = witness._unhex(raw, "commitment value")
    dec, why = witness.decode_value(value, block)
    if dec is None:
        raise PipelineError("commitment value did not decode: " + str(why))
    now = rpc.call("state_getStorage", [
        "0x" + witness.timestamp_now_key().hex(), block_hash])
    ms = int.from_bytes(witness._unhex(now, "timestamp"), "little")
    when = datetime.datetime.fromtimestamp(ms / 1000.0,
                                           datetime.timezone.utc)
    return {"source": ARCHIVE_LABEL, "archive_host": "archive.chain.opentensor.ai",
            "read_block": block, "read_block_hash": block_hash[2:],
            "set_at_block": dec["set_at_block"],
            "on_chain_hash": commitment_hash_from_decoded(dec),
            "block_time_utc": when.strftime("%Y-%m-%dT%H:%M:%SZ")}


def verify_commitment(record, snap_dir, make_rpc, start_dt):
    """Fill record['commitment'] for one run. Never raises for a chain read
    problem: that case is recorded as not_verified so a later job retries."""
    hotkey = record["miner_hotkey"]
    block = record["header"]["block_hash_committed_at"]
    header_hash = record["header"]["prediction_hash"]
    res = None
    try:
        res = find_in_snapshots(snap_dir, hotkey, block)
        rpc = None
        if res is None:
            rpc = make_rpc()
            res = archive_commitment(rpc, hotkey, block)
        elif "block_time_utc" not in res:
            try:
                rpc = make_rpc()
                res["block_time_utc"] = archive_commitment(
                    rpc, hotkey, block)["block_time_utc"]
                res["block_time_source"] = ARCHIVE_LABEL
            except (PipelineError, witness.WitnessError):
                res["block_time_utc"] = None
                res["block_time_source"] = "not verified: archive node read failed"
    except (PipelineError, witness.WitnessError) as exc:
        record["commitment"] = {"status": "not_verified",
                                "reason": witness.clean_text(exc, 200)}
        return
    res["header_hash"] = header_hash
    res["equals_header"] = res["on_chain_hash"] == header_hash
    res["set_at_block_equals_header_block"] = res["set_at_block"] == block
    rh = record.get("recomputed_hash")
    res["equals_recomputed"] = (None if rh is None
                                else res["on_chain_hash"] == rh)
    ok = res["equals_header"] and res["set_at_block_equals_header_block"]
    res["status"] = "verified" if ok else "mismatch"
    if res.get("block_time_utc"):
        t = datetime.datetime.strptime(res["block_time_utc"],
                                       "%Y-%m-%dT%H:%M:%SZ")
        res["minutes_after_model_start"] = round(
            (t - start_dt).total_seconds() / 60.0, 1)
    record["commitment"] = res


# ------------------------------------------------------------------ scoring

def lead_day(lead_hour):
    """Lead day 1 = lead hours 0..23, day 2 = 24..47, and so on."""
    return lead_hour // 24 + 1


def _finite(x):
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


def new_acc():
    return {"n": 0, "sz": 0.0, "sf": 0.0, "so": 0.0, "az": 0.0, "af": 0.0,
            "zc": 0, "fc": 0, "tie": 0}


def add_acc(a, z, f, o):
    az, af = abs(z - o), abs(f - o)
    a["n"] += 1
    a["sz"] += z
    a["sf"] += f
    a["so"] += o
    a["az"] += az
    a["af"] += af
    if az < af:
        a["zc"] += 1
    elif af < az:
        a["fc"] += 1
    else:
        a["tie"] += 1


def merge_acc(a, b):
    for k in a:
        a[k] += b[k]


def acc_out(day, a):
    n = a["n"]
    if n == 0:
        return None
    return {"lead_day": day, "hours": n,
            "zeus_mean_c": r3(a["sz"] / n), "ifs_mean_c": r3(a["sf"] / n),
            "observed_mean_c": r3(a["so"] / n),
            "zeus_mae_c": r3(a["az"] / n), "ifs_mae_c": r3(a["af"] / n),
            "zeus_closer_hours": a["zc"], "ifs_closer_hours": a["fc"],
            "tie_hours": a["tie"], "zeus_closer_share": r3(a["zc"] / n)}


def score_series(start_dt, zeus, ifs_map, obs_map):
    """Score one place of one run.

    zeus: list of values by lead hour (None = missing). ifs_map and obs_map:
    {'YYYY-MM-DDTHH:MM': value or None}, joined on the valid-time string.
    An hour counts only when Zeus, IFS and the observation are all present;
    nothing is interpolated or filled.
    """
    days = {}
    missing = {"zeus": 0, "ifs": 0, "observed": 0}
    scored = 0
    for i, z in enumerate(zeus):
        key = fmt_time(start_dt + datetime.timedelta(hours=i))
        f = ifs_map.get(key)
        o = obs_map.get(key)
        zg, fg, og = _finite(z), _finite(f), _finite(o)
        if not zg:
            missing["zeus"] += 1
        if not fg:
            missing["ifs"] += 1
        if not og:
            missing["observed"] += 1
        if zg and fg and og:
            add_acc(days.setdefault(lead_day(i), new_acc()), z, f, o)
            scored += 1
    return {"scored_hours": scored, "hours_total": len(zeus),
            "missing_hours": missing, "days": days}


# ----------------------------------------------------------- sanity checks

def _mae(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if _finite(x) and _finite(y)]
    if len(pairs) < SANITY_HOURS // 2:
        return None
    return sum(abs(x - y) for x, y in pairs) / len(pairs)


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2.0


def hour_of_max(series, start_hour):
    """UTC hour of the warmest mean-diurnal-composite hour."""
    sums, cnt = [0.0] * 24, [0] * 24
    for i, v in enumerate(series):
        if _finite(v):
            h = (start_hour + i) % 24
            sums[h] += v
            cnt[h] += 1
    best, arg = None, None
    for h in range(24):
        if cnt[h]:
            m = sums[h] / cnt[h]
            if best is None or m > best:
                best, arg = m, h
    return arg


def sanity_check(places, true_s, mirror_s, shift_s, ifs_s, start_hour):
    """Would fail if latitude were flipped or longitude shifted by 180.

    All series are lists of SANITY_HOURS values in degrees C by place id.
    Returns (ok, details). Four independent tests:
      1 true grid point agrees with IFS (median MAE small);
      2 the latitude-mirrored point agrees clearly worse;
      3 the longitude+180 point agrees clearly worse;
      4 a tropical place is much warmer than a polar one, and the warmest
        hour of the day follows local solar time (about 14:00).
    """
    det = {}
    ids = [p["id"] for p in places]
    mt, mm, ms = {}, {}, {}
    for pid in ids:
        mt[pid] = _mae(true_s[pid], ifs_s[pid])
        mm[pid] = _mae(mirror_s[pid], ifs_s[pid])
        ms[pid] = _mae(shift_s[pid], ifs_s[pid])
    usable = [p for p in ids if None not in (mt[p], mm[p], ms[p])]
    if len(usable) < 30:
        return False, {"error": "too few places with comparable series",
                       "usable": len(usable)}
    med_true = _median([mt[p] for p in usable])
    det["median_mae_true_c"] = round(med_true, 3)
    share_ok = sum(1 for p in usable if mt[p] <= 6.0) / len(usable)
    det["share_places_true_mae_le_6c"] = round(share_ok, 3)
    ok = med_true <= 4.0 and share_ok >= 0.9
    lat = {p["id"]: p["grid_latitude"] for p in places}
    far = [p for p in usable if abs(lat[p]) >= 20.0]
    med_t_far = _median([mt[p] for p in far])
    med_m_far = _median([mm[p] for p in far])
    better_m = sum(1 for p in far if mt[p] < mm[p]) / len(far)
    det["median_mae_mirrored_lat_c"] = round(med_m_far, 3)
    det["share_true_better_than_mirrored"] = round(better_m, 3)
    ok = ok and better_m >= 0.8 and med_m_far >= 1.5 * max(med_t_far, 0.5)
    med_s = _median([ms[p] for p in usable])
    better_s = sum(1 for p in usable if mt[p] < ms[p]) / len(usable)
    det["median_mae_lon_plus_180_c"] = round(med_s, 3)
    det["share_true_better_than_lon_plus_180"] = round(better_s, 3)
    ok = ok and better_s >= 0.8 and med_s >= 1.5 * max(med_true, 0.5)
    mean = lambda xs: sum(v for v in xs if _finite(v)) / max(
        1, sum(1 for v in xs if _finite(v)))
    if "singapore" in true_s and "longyearbyen" in true_s:
        gap = mean(true_s["singapore"]) - mean(true_s["longyearbyen"])
        det["singapore_minus_longyearbyen_c"] = round(gap, 3)
        ok = ok and gap >= 15.0
    lon = {p["id"]: p["grid_longitude"] for p in places}
    diffs = []
    for pid in ids:
        if abs(lat[pid]) >= 50.0:
            continue
        s = true_s[pid]
        vals = [v for v in s if _finite(v)]
        if len(vals) < SANITY_HOURS or max(vals) - min(vals) < 4.0:
            continue
        h = hour_of_max(s, start_hour)
        expect = (14.0 - lon[pid] / 15.0) % 24
        d = abs(h - expect) % 24
        diffs.append(min(d, 24 - d))
    if len(diffs) >= 8:
        med = _median(diffs)
        det["median_hours_from_solar_afternoon"] = round(med, 2)
        det["places_in_phase_test"] = len(diffs)
        ok = ok and med <= 5.0
    else:
        det["phase_test"] = "skipped: too few places with a clear cycle"
    return ok, det


# ------------------------------------------------------------ Open-Meteo

def _grid_params(places):
    return ("latitude=" + ",".join("%.2f" % p["grid_latitude"] for p in places)
            + "&longitude=" + ",".join("%.2f" % p["grid_longitude"]
                                       for p in places))


def parse_hourly(doc, places):
    """Normalise a (multi-)location Open-Meteo answer to
    {place id: {'YYYY-MM-DDTHH:MM': value or None}} and check each answer
    belongs to the requested grid point."""
    docs = doc if isinstance(doc, list) else [doc]
    if len(docs) != len(places):
        raise PipelineError("Open-Meteo returned %d locations, expected %d"
                            % (len(docs), len(places)))
    out = {}
    for p, d in zip(places, docs):
        if abs(d.get("latitude", 1e9) - p["grid_latitude"]) > 0.01 or abs(
                d.get("longitude", 1e9) - p["grid_longitude"]) > 0.01:
            raise PipelineError("Open-Meteo answered for another point: "
                                + p["id"])
        h = d.get("hourly") or {}
        times, vals = h.get("time"), h.get("temperature_2m")
        if (not times or vals is None or len(times) != len(vals)
                or d.get("hourly_units", {}).get("temperature_2m") != "°C"):
            raise PipelineError("unexpected Open-Meteo hourly block for "
                                + p["id"])
        out[p["id"]] = {t: (v if _finite(v) else None)
                        for t, v in zip(times, vals)}
    return out


def fetch_batches(base, places, extra, batch=14, pause=1.0):
    out = {}
    for k in range(0, len(places), batch):
        chunk = places[k:k + batch]
        url = (base + "?" + _grid_params(chunk)
               + "&hourly=temperature_2m&timezone=UTC"
               + "&cell_selection=nearest&elevation="
               + ",".join(["nan"] * len(chunk)) + "&" + extra)
        out.update(parse_hourly(http_get_json(url), chunk))
        time.sleep(pause)
    return out


def fetch_ifs(places, run_dt):
    return fetch_batches(OPEN_METEO_RUNS, places,
                         "models=ecmwf_ifs025&forecast_days=16&run="
                         + run_dt.strftime("%Y-%m-%dT%H:%M"))


def fetch_era5(places, first_date, last_date):
    return fetch_batches(OPEN_METEO_ERA5, places,
                         "models=era5&start_date=%s&end_date=%s"
                         % (first_date, last_date))


# --------------------------------------------------------- Zeus file access

def parse_hours_since(units):
    parts = units.strip().split()
    if len(parts) < 4 or parts[0] != "hours" or parts[1] != "since":
        raise PipelineError("unexpected time units")
    return datetime.datetime.strptime(" ".join(parts[2:4]),
                                      "%Y-%m-%d %H:%M:%S")


def _text(x):
    if isinstance(x, bytes):
        return x.decode("utf-8")
    if hasattr(x, "item"):
        x = x.item()
        if isinstance(x, bytes):
            return x.decode("utf-8")
    return str(x)


def prediction_hash(compressed, hotkey):
    return hashlib.sha256(compressed + hotkey.encode("utf-8")).hexdigest()


def compress_recipe(arr16, blosc2, nthreads=None):
    """The notebook recipe: blosc2 compress float16 bytes, typesize 2,
    clevel 9, bitshuffle, zstd. The notebook does not set a thread count.
    With several threads the order of the compressed blocks in the output
    can vary between calls (measured, see README), so the thread count is
    an explicit input here."""
    if nthreads is not None:
        blosc2.set_nthreads(nthreads)
    return blosc2.compress(arr16.tobytes(), typesize=2, clevel=9,
                           filter=blosc2.Filter.BITSHUFFLE,
                           codec=blosc2.Codec.ZSTD)


def read_zeus_file(path, places, run_dt, steps=STEPS, log=log):
    """Open one Zeus file; return header, extracted series, orientation
    evidence and the recomputed hash. Needs h5py, numpy, blosc2."""
    import h5py
    import numpy as np
    import blosc2

    t0 = time.monotonic()
    out = {}
    with h5py.File(path, "r") as f:
        dset = f[VARIABLE]
        attrs = dset.attrs
        out["header"] = {
            "prediction_hash": _text(attrs["prediction_hash"]),
            "block_hash_committed_at": int(_text(
                attrs["block_hash_committed_at"])),
        }
        hotkey = _text(attrs["miner_hotkey"])
        out["miner_hotkey"] = hotkey
        out["rank"] = _text(attrs["rank"]) if "rank" in attrs else None
        lat = np.asarray(f["latitude"][...], dtype=np.float64)
        lon = np.asarray(f["longitude"][...], dtype=np.float64)
        tvals = np.asarray(f["time"][...], dtype=np.float64)
        epoch = parse_hours_since(_text(f["time"].attrs["units"]))
        if tuple(dset.shape) != (len(tvals), len(lat), len(lon)):
            raise PipelineError("variable shape %s does not match time, "
                                "latitude, longitude" % (tuple(dset.shape),))
        if len(tvals) != steps:
            raise PipelineError("expected %d time steps, found %d"
                                % (steps, len(tvals)))
        first = epoch + datetime.timedelta(hours=float(tvals[0]))
        if first != run_dt or not np.all(np.diff(tvals) == 1.0):
            raise PipelineError("time axis does not start at the model run "
                                "or is not hourly")
        fill = attrs["_FillValue"] if "_FillValue" in attrs else None
        out["orientation"] = {
            "latitude_first": float(lat[0]), "latitude_last": float(lat[-1]),
            "longitude_first": float(lon[0]), "longitude_last": float(lon[-1]),
            "latitude_count": int(len(lat)), "longitude_count": int(len(lon)),
            "shape": [int(x) for x in dset.shape],
            "dtype": str(dset.dtype),
            "fill_value_attribute": None if fill is None else str(
                np.asarray(fill).ravel()[0]),
        }

        def index_of(axis, value):
            k = int(np.argmin(np.abs(axis - value)))
            if abs(axis[k] - value) > 1e-3:
                raise PipelineError("grid coordinate %.2f not on the file "
                                    "axis" % value)
            return k

        li = [index_of(lat, p["grid_latitude"]) for p in places]
        lj = [index_of(lon, p["grid_longitude"]) for p in places]
        # control points for the orientation test (not published)
        mi = [index_of(lat, -p["grid_latitude"]) for p in places]
        sj = [index_of(lon, ((p["grid_longitude"] + 180.0 + 180.0) % 360.0)
                       - 180.0) for p in places]
        log("header read in %.1f s" % (time.monotonic() - t0))
        t1 = time.monotonic()
        arr = dset[...]
        log("data read: %s %s in %.1f s" % (arr.dtype, arr.shape,
                                            time.monotonic() - t1))
        n_fill = 0
        if fill is not None:
            n_fill = int(np.count_nonzero(arr == np.asarray(fill).ravel()[0]))
        n_nonfinite = int(arr.size - np.count_nonzero(np.isfinite(arr)))
        out["orientation"]["values_equal_to_fill_value"] = n_fill
        out["orientation"]["non_finite_values"] = n_nonfinite
        li_a, lj_a = np.array(li), np.array(lj)
        pts = np.array(arr[:, li_a, lj_a], dtype=np.float64)
        ctl_m = np.array(arr[:SANITY_HOURS, np.array(mi), lj_a],
                         dtype=np.float64)
        ctl_s = np.array(arr[:SANITY_HOURS, li_a, np.array(sj)],
                         dtype=np.float64)
        t2 = time.monotonic()
        # is the stored float32 field exactly a float16 field?
        inexact = 0
        for k in range(0, arr.shape[0], 40):
            blk = arr[k:k + 40]
            inexact += int(np.count_nonzero(
                blk.astype(np.float16).astype(np.float32) != blk))
        out["orientation"]["values_not_exact_in_float16"] = inexact
        arr16 = arr.astype(np.float16)
        del arr
        out["float16_sha256"] = hashlib.sha256(arr16.tobytes()).hexdigest()
        default_threads = int(getattr(blosc2, "nthreads", 1))
        settings = [("1 thread", 1)]
        if default_threads != 1:
            settings.append(("default threads (%d)" % default_threads,
                             default_threads))
        variants = []
        for label, n in settings:
            c = compress_recipe(arr16, blosc2, n)
            h = prediction_hash(c, hotkey)
            variants.append({"setting": label, "hash": h,
                             "compressed_bytes": len(c),
                             "equals_header": h == out["header"]["prediction_hash"]})
            log("hash recipe, %s: %s in %.1f s" % (
                label, "match" if variants[-1]["equals_header"] else "no match",
                time.monotonic() - t2))
            if variants[-1]["equals_header"]:
                break
        del arr16
        hit = [v for v in variants if v["equals_header"]]
        out["recomputed_hash"] = (hit or variants)[0]["hash"]
        out["recipe"] = {"variants": variants,
                         "blosc2": blosc2.__version__,
                         "numpy": np.__version__, "h5py": h5py.__version__}

    # units: the file carries no units attribute; infer from the values
    med = float(np.nanmedian(pts))
    if 150.0 < med < 350.0:
        pts, ctl_m, ctl_s = pts - KELVIN, ctl_m - KELVIN, ctl_s - KELVIN
        out["units_inferred"] = "K (median %.1f, converted to degC)" % med
    elif -90.0 < med < 60.0:
        out["units_inferred"] = "degC (median %.1f)" % med
    else:
        raise PipelineError("cannot infer temperature units, median %.1f"
                            % med)
    out["series"] = {p["id"]: [None if not math.isfinite(v) else round(v, 3)
                               for v in pts[:, k].tolist()]
                     for k, p in enumerate(places)}
    out["control_mirror"] = {p["id"]: [round(v, 3) for v in ctl_m[:, k].tolist()]
                             for k, p in enumerate(places)}
    out["control_shift"] = {p["id"]: [round(v, 3) for v in ctl_s[:, k].tolist()]
                            for k, p in enumerate(places)}
    if not np.isfinite(pts).any():
        raise PipelineError("no finite values at the preset places")
    lo, hi = float(np.nanmin(pts)), float(np.nanmax(pts))
    if lo < -95.0 or hi > 65.0:
        raise PipelineError("extracted temperatures outside -95..65 degC")
    return out


# ------------------------------------------------------------- Hugging Face

def hf_list_runs():
    url = HF_API + "/tree/main/" + VARIABLE + "?limit=1000"
    items = http_get_json(url)
    if len(items) >= 1000:
        raise PipelineError("run listing may be paginated; not handled")
    return sorted(i["path"].split("/")[-1] for i in items
                  if i.get("type") == "directory")


def hf_run_file(run):
    items = http_get_json(HF_API + "/tree/main/" + VARIABLE + "/" + run)
    files = [i for i in items if i.get("type") == "file"
             and i["path"].endswith(".nc")]
    if len(files) != 1:
        raise PipelineError("run %s has %d .nc files, expected 1"
                            % (run, len(files)))
    return files[0]


def hf_revision():
    return http_get_json(HF_API)["sha"]


def download(url, dest):
    cmd = ["curl", "--location", "--fail", "--silent", "--show-error",
           "--retry", "5", "--retry-delay", "10", "--retry-all-errors",
           "--user-agent", USER_AGENT, "--output", dest, url]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise PipelineError("download failed (curl %d): %s"
                            % (res.returncode, witness.clean_text(res.stderr, 200)))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------- store

def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_all(files):
    """Write {path: text} via temp files and atomic replace. Called only
    after every check has passed."""
    for path in files:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    tmps = []
    for path, text in files.items():
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        tmps.append((tmp, path))
    for tmp, path in tmps:
        os.replace(tmp, path)


def build_scores(places, runs, points, observed):
    """Per-place score documents and the all-places summary from stored
    points (Zeus and IFS by run) and observations. Pure function."""
    scores, total = {}, {}
    per_run_scorable = {}
    for p in places:
        pid = p["id"]
        run_docs = []
        agg = {}
        for run in sorted(runs):
            pts = points.get(run)
            if pts is None:
                continue
            start = parse_run(run)
            ifs_map = {fmt_time(start + datetime.timedelta(hours=i)): v
                       for i, v in enumerate(pts["ifs"][pid])}
            res = score_series(start, pts["zeus"][pid], ifs_map,
                               observed[pid])
            per_run_scorable.setdefault(run, []).append(res["scored_hours"])
            days = [acc_out(d, a) for d, a in sorted(res["days"].items())]
            run_docs.append({
                "run": run, "scored_hours": res["scored_hours"],
                "missing_hours": res["missing_hours"],
                "lead_days": days})
            for d, a in res["days"].items():
                merge_acc(agg.setdefault(d, new_acc()), a)
                merge_acc(total.setdefault(d, new_acc()), a)
        scores[pid] = {
            "schema": SCHEMA, "place": pid, "name": p["name"],
            "country": p["country"], "latitude": p["latitude"],
            "longitude": p["longitude"],
            "grid_latitude": p["grid_latitude"],
            "grid_longitude": p["grid_longitude"],
            "unit": "degC", "variable": "temperature at 2 m",
            "runs": run_docs,
            "by_lead_day": [acc_out(d, a) for d, a in sorted(agg.items())]}
    summary = {"schema": SCHEMA, "unit": "degC", "places": len(places),
               "runs": sorted(r for r in runs if r in points),
               "by_lead_day": [acc_out(d, a) for d, a in sorted(total.items())]}
    return scores, summary, per_run_scorable


# -------------------------------------------------------------------- jobs

def make_archive_rpc():
    return witness.Rpc(ARCHIVE_URL, time.monotonic() + 120)


def process_run(run, places, work, revision, data_dir, log=log):
    """Download, read, verify one run. Returns (record, points)."""
    start_dt = parse_run(run)
    item = hf_run_file(run)
    name = item["path"].split("/")[-1]
    lfs = item.get("lfs") or {}
    path = os.path.join(work, "zeus.nc")
    url = HF_FILE + revision + "/" + urllib.parse.quote(item["path"])
    t0 = time.monotonic()
    try:
        download(url, path)
        dl_s = time.monotonic() - t0
        size = os.path.getsize(path)
        sha = sha256_file(path)
        log("run %s: downloaded %d bytes in %.0f s" % (run, size, dl_s))
        if size != item.get("size"):
            raise PipelineError("run %s: size %d != listed %s"
                                % (run, size, item.get("size")))
        if lfs.get("oid") and sha != lfs["oid"]:
            raise PipelineError("run %s: sha256 differs from the listed "
                                "object id" % run)
        zf = read_zeus_file(path, places, start_dt)
    finally:
        if os.path.exists(path):
            os.remove(path)
    ifs = fetch_ifs(places, start_dt)
    ifs_series = {}
    for p in places:
        m = ifs[p["id"]]
        ifs_series[p["id"]] = [
            m.get(fmt_time(start_dt + datetime.timedelta(hours=i)))
            for i in range(STEPS)]
    ok, det = sanity_check(
        places, {k: v[:SANITY_HOURS] for k, v in zf["series"].items()},
        zf["control_mirror"], zf["control_shift"],
        {k: v[:SANITY_HOURS] for k, v in ifs_series.items()},
        start_dt.hour)
    log("run %s: sanity %s %s" % (run, "ok" if ok else "FAILED",
                                  json.dumps(det, sort_keys=True)))
    if not ok:
        raise PipelineError("run %s: orientation sanity test failed" % run)
    rec = {
        "run": run,
        "model_start_utc": start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "variable": VARIABLE,
        "file": {"name": name, "path": item["path"], "size_bytes": size,
                 "sha256": sha, "listed_object_id": lfs.get("oid"),
                 "sha256_equals_listed_object_id": sha == lfs.get("oid"),
                 "dataset_revision": revision},
        "miner_hotkey": zf["miner_hotkey"], "rank": zf["rank"],
        "header": zf["header"],
        "recomputed_hash": zf["recomputed_hash"],
        "recomputed_equals_header":
            zf["recomputed_hash"] == zf["header"]["prediction_hash"],
        "recomputed_hash_setting": next(
            (v["setting"] for v in zf["recipe"]["variants"]
             if v["hash"] == zf["recomputed_hash"]), None),
        "hash_evidence": {"float16_sha256": zf["float16_sha256"],
                          **zf["recipe"],
                          "recipe": "sha256(blosc2(float16 bytes, typesize 2, "
                                    "clevel 9, bitshuffle, zstd) + hotkey utf-8)"},
        "grid_and_units": {**zf["orientation"], "units": zf["units_inferred"]},
        "sanity": det,
    }
    pts = {"schema": SCHEMA, "run": run, "unit": "degC",
           "model_start_utc": rec["model_start_utc"],
           "zeus": zf["series"], "ifs": ifs_series}
    return rec, pts


def run_job(args):
    data = args.data
    places = read_json(os.path.join(data, "places.json"))["places"]
    runs_path = os.path.join(data, "runs.json")
    doc = read_json(runs_path, {"schema": SCHEMA, "runs": {}})
    records = doc["runs"]
    points = {}
    for run in records:
        pts = read_json(os.path.join(data, "points", run + ".json"))
        if pts is None:
            raise PipelineError("runs.json lists %s but its points file is "
                                "missing" % run)
        points[run] = pts
    new_files = {}
    avail = hf_list_runs()
    wanted = avail[-args.max_runs:]
    log("published runs: %d, newest %s; processing the newest %d"
        % (len(avail), avail[-1], len(wanted)))
    todo = [r for r in wanted if r not in records]
    log("already done: %d, to process: %d" % (len(wanted) - len(todo),
                                              len(todo)))
    if todo:
        revision = hf_revision()
        with tempfile.TemporaryDirectory(prefix="zeus-") as work:
            for run in todo:
                t0 = time.monotonic()
                rec, pts = process_run(run, places, work, revision, data)
                records[run] = rec
                points[run] = pts
                new_files[os.path.join(data, "points", run + ".json")] = dumps(pts)
                log("run %s done in %.0f s; hash recomputed equals header: %s"
                    % (run, time.monotonic() - t0,
                       rec["recomputed_equals_header"]))
    # commitments: new runs and any earlier run still unverified
    snap_dir = os.path.join(data, "commitments")
    for run in sorted(records):
        rec = records[run]
        if rec.get("commitment", {}).get("status") in ("verified", "mismatch"):
            continue
        verify_commitment(rec, snap_dir, make_archive_rpc, parse_run(run))
        c = rec["commitment"]
        log("run %s: commitment %s (%s)" % (run, c["status"],
                                            c.get("source", c.get("reason"))))
    # observations for every run in the store
    first = min(parse_run(r) for r in records).date()
    last = min(max(parse_run(r) for r in records).date()
               + datetime.timedelta(days=16),
               datetime.datetime.now(datetime.timezone.utc).date())
    era5 = fetch_era5(places, first.isoformat(), last.isoformat())
    observed = {}
    for p in places:
        series = era5[p["id"]]
        times = sorted(series)
        observed[p["id"]] = series
        new_files[os.path.join(data, "observed", p["id"] + ".json")] = dumps({
            "schema": SCHEMA, "place": p["id"], "unit": "degC",
            "source": "Open-Meteo archive API, models=era5, "
                      "cell_selection=nearest, elevation=nan",
            "grid_latitude": p["grid_latitude"],
            "grid_longitude": p["grid_longitude"],
            "times_utc": times,
            "temperature_2m": [series[t] for t in times]})
    last_obs = max((t for t, v in era5[places[0]["id"]].items()
                    if v is not None), default=None)
    log("observations: first %s, last non-missing hour %s"
        % (first, last_obs))
    scores, summary, scorable = build_scores(places, set(records), points,
                                             observed)
    for run, rec in records.items():
        v = scorable.get(run, [0])
        rec["scoring"] = {"scored_hours_min_over_places": min(v),
                          "scored_hours_max_over_places": max(v),
                          "last_observed_hour_utc": last_obs}
    for pid, sdoc in scores.items():
        new_files[os.path.join(data, "scores", pid + ".json")] = dumps(sdoc)
    new_files[os.path.join(data, "summary.json")] = dumps(summary)
    new_files[runs_path] = dumps({"schema": SCHEMA, "runs": records})
    bad = sorted(r for r, rec in records.items()
                 if not rec["recomputed_equals_header"]
                 or rec["commitment"].get("status") == "mismatch")
    write_all(new_files)
    for r in sorted(records):
        c = records[r]["commitment"]
        log("RESULT run %s: scored hours %s-%s, header=recomputed %s, "
            "chain=header %s (%s)" % (
                r, records[r]["scoring"]["scored_hours_min_over_places"],
                records[r]["scoring"]["scored_hours_max_over_places"],
                records[r]["recomputed_equals_header"],
                c.get("equals_header"), c.get("source", c.get("status"))))
    for row in summary["by_lead_day"]:
        log("LEADDAY %2d hours %6d zeus_mae %.3f ifs_mae %.3f closer %.3f"
            % (row["lead_day"], row["hours"], row["zeus_mae_c"],
               row["ifs_mae_c"], row["zeus_closer_share"]))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write("hash_problems=%d\n" % len(bad))
    if bad:
        log("HASH CHECK NOT REPRODUCED for runs: " + " ".join(bad))
        return 4
    return 0


def rescore_job(args):
    """Rebuild scores from stored points and a fresh ERA5 read."""
    data = args.data
    places = read_json(os.path.join(data, "places.json"))["places"]
    runs_path = os.path.join(data, "runs.json")
    doc = read_json(runs_path)
    points = {r: read_json(os.path.join(data, "points", r + ".json"))
              for r in doc["runs"]}
    first = min(parse_run(r) for r in points).date()
    last = min(max(parse_run(r) for r in points).date()
               + datetime.timedelta(days=16),
               datetime.datetime.now(datetime.timezone.utc).date())
    era5 = fetch_era5(places, first.isoformat(), last.isoformat())
    scores, summary, _ = build_scores(places, set(points), points, era5)
    files = {os.path.join(data, "scores", k + ".json"): dumps(v)
             for k, v in scores.items()}
    files[os.path.join(data, "summary.json")] = dumps(summary)
    write_all(files)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("places")
    p1.add_argument("--out", required=True)
    p2 = sub.add_parser("run")
    p2.add_argument("--data", required=True)
    p2.add_argument("--max-runs", type=int, default=12)
    p2.add_argument("--github-output")
    p3 = sub.add_parser("rescore")
    p3.add_argument("--data", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "places":
            write_all({args.out: dumps(build_places())})
            return 0
        if args.cmd == "run":
            return run_job(args)
        return rescore_job(args)
    except (PipelineError, witness.WitnessError) as exc:
        log("FAILED: %s" % exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
