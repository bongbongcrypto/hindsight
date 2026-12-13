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

Exit codes: 0 ok, 2 hard failure, 3 some runs failed (the rest is written),
4 data written but a run's hash recipe did not reproduce the published hash,
5 data written but a header hash differs from the chain.
"""

import argparse
import datetime
import hashlib
import importlib.util
import itertools
import json
import math
import operator
import os
import random
import re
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
# scores/ and summary files: 2 = out-of-sample debiasing, bootstrap intervals
SCORES_SCHEMA = 2
BOOTSTRAP_RESAMPLES = 10000
BOOTSTRAP_SEED = 20261212
CI_LEVEL = 0.90
# the diurnal offset needs lead-hour-0..5 errors at this many distinct valid
# UTC hours of the day (four runs a day give 24, 00 UTC runs alone give 6)
HARMONIC_MIN_HOURS = 12
# lead hours 0..360 span lead days 1..16; day 16 holds one hour only
MAX_COMMON_DAY = 15
# start dates up to which the start-date interval is enumerated exactly
# (d^d draws counted as multisets: 6,435 at 8 dates); with more dates it
# uses BOOTSTRAP_RESAMPLES seeded resamples of the dates instead
MAX_BLOCK_DATES = 8
SET_NAMES = ("recent", "seasonal")
# Variables in the on-chain commitment, in the order the subnet hashes them
# (sorted names), 32 bytes each; first field = 0-360 h window.
COMMIT_VARS = ["100m_u_component_of_wind", "100m_v_component_of_wind",
               "2m_temperature", "surface_solar_radiation_downwards"]
SANITY_HOURS = 48
RECIPE_SOURCE = ("zeus/utils/compression.py compress_prediction and "
                 "zeus/utils/hash.py prediction_hash, repository "
                 "Orpheus-AI/Zeus, commit f4d7826a (read 2026-12-11)")
# Lead hours 0..EARLY_HOURS-1 are the start window: the error there is made
# of the offset between a model's grid cell and the ERA5 cell and of however
# each model produces its first hours; it is not the error of a forecast of
# weather yet to come (see data/README.md).
EARLY_HOURS = 6
# A lead day is shown by default only when at least this many runs reach it.
MIN_RUNS_SHOWN = 3
MAX_RUNS_PER_JOB = 20
ERA5_CHUNK_DAYS = 31
ERA5_PAUSE_S = 3.0
RUN_ID = re.compile(r"^[0-9]{10}$")
# Stop starting new runs after this many minutes (the job limit is higher).
DEFAULT_TIME_BUDGET_MIN = 55
# Exit codes: 0 ok, 2 hard failure (nothing new written), 3 some runs failed
# (the rest is written), 4 hash recipe not reproduced, 5 commitment mismatch.
RC_FAILED_RUNS, RC_RECIPE, RC_MISMATCH = 3, 4, 5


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
    # five decimals: the page rounds for display, and a three-decimal value
    # rounded again to two can differ from the true two-decimal figure
    return None if x is None else round(x, 5)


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


# Seconds per block on SN19's chain (measured 12.003 s over the witness
# index); used only to estimate a block's time from a snapshot's chain time.
SECONDS_PER_BLOCK = 12
ESTIMATED_TIME_SOURCE = "estimated from snapshot (12 s per block)"


def parse_chain_time(text):
    """'2026-12-09T16:52:24.000Z' -> naive UTC datetime, or None."""
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.datetime.strptime(text, fmt)
        except (TypeError, ValueError):
            continue
    return None


class SnapshotIndex:
    """Every commitment in the witness snapshots, keyed by (hotkey,
    set-at block). Built once per job: each snapshot file is read once, not
    once per run, and only what a lookup needs is kept.

    When several snapshots hold the same commitment the best one wins: first
    a file whose archive cross-check compared the values as well as the keys
    (crosscheck status 'match' with a values hash; schema 1 files compared
    keys only), then one whose cross-check matched on keys, then any other,
    each time the earliest block."""

    def __init__(self, snap_dir):
        self.by_key = {}
        self.files = 0
        if not snap_dir or not os.path.isdir(snap_dir):
            return
        names = sorted(n for n in os.listdir(snap_dir)
                       if n.startswith("block-") and n.endswith(".json"))
        for name in names:
            with open(os.path.join(snap_dir, name), encoding="utf-8") as fh:
                doc = json.load(fh)
            self.files += 1
            check = doc.get("crosscheck")
            check = check if isinstance(check, dict) else {}
            status = check.get("status")
            if status == "match" and check.get("values_sha256"):
                tier = 0
            elif status == "match":
                tier = 1
            else:
                tier = 2
            for entry in doc.get("entries", []):
                dec = entry.get("decoded")
                if not dec or "set_at_block" not in dec:
                    continue
                key = (entry.get("account_ss58"), dec["set_at_block"])
                # the hash is taken in find(), for the chosen entry only: an
                # entry of another hotkey with an odd shape must not stop
                # the whole index from building
                self.by_key.setdefault(key, []).append((
                    (tier, doc["block_number"], name),
                    {"source": SNAPSHOT_LABEL,
                     "snapshot_file": name,
                     "snapshot_block": doc["block_number"],
                     "snapshot_chain_time_utc": doc.get("chain_time_utc"),
                     "snapshot_crosscheck": status,
                     "set_at_block": dec["set_at_block"]},
                    dec))

    def find(self, hotkey, block):
        """A result dict (a fresh copy) for the best snapshot holding this
        commitment, or None. A snapshot is matched only on hotkey and
        set-at block."""
        found = self.by_key.get((hotkey, block))
        if not found:
            return None
        for _, base, dec in sorted(found, key=lambda c: c[0]):
            try:
                hash_hex = commitment_hash_from_decoded(dec)
            except PipelineError:
                continue    # a malformed entry is skipped, a good one wins
            res = dict(base)
            res["on_chain_hash"] = hash_hex
            return res
        return None


def find_in_snapshots(snap_dir, hotkey, block):
    """Look for the commitment (set at `block`) in this repo's snapshots.

    Returns a result dict, or None when no snapshot holds that exact
    commitment. Builds the index each call; a job builds it once and uses
    SnapshotIndex.find.
    """
    return SnapshotIndex(snap_dir).find(hotkey, block)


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


CHAIN_OK = "header_matches_chain"
LEGACY_STATUS = {"verified": CHAIN_OK}


def data_link_status(rec):
    """Do the published values reproduce the committed hash? Only when the
    recomputed hash equals the header hash AND the on-chain value."""
    c = rec.get("commitment", {})
    if rec.get("recomputed_equals_header") and c.get("equals_recomputed"):
        return "reproduced"
    return "not_reproduced"


def commitment_settled(rec):
    """True when a stored commitment needs no further read. A snapshot-read
    record whose archive cross-check was unavailable is retried in a later
    job."""
    c = rec.get("commitment", {})
    status = c.get("status")
    if status == "mismatch":
        return True
    if status == CHAIN_OK:
        return (c.get("archive_crosscheck") or {}).get("status") != "unavailable"
    return False


def _fmt_time(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _snapshot_with_archive(res, hotkey, block, make_rpc):
    """Cross-check a snapshot hit against the archive node (always read).

    Sets res['archive_crosscheck'], the set block's time (read from the
    archive node, or estimated from the snapshot's chain time when the
    archive cannot be read) and witnessed_after_set_minutes."""
    try:
        arch = archive_commitment(make_rpc(), hotkey, block)
    except (PipelineError, witness.WitnessError):
        arch = None
    snap_time = parse_chain_time(res.get("snapshot_chain_time_utc"))
    if arch is None:
        # Every failed read stays 'unavailable' and is retried, also an
        # archive answer with no usable commitment: one null from a lagging
        # node is not proof of a disagreement, and 'differs' would settle
        # the record as a mismatch for good.
        res["archive_crosscheck"] = {"status": "unavailable",
                                     "archive_hash": None,
                                     "archive_set_at_block": None}
        if snap_time is None:
            res["block_time_utc"] = None
            res["block_time_source"] = "not verified: archive node read failed"
            return
        gap = res["snapshot_block"] - block
        set_time = snap_time - datetime.timedelta(
            seconds=SECONDS_PER_BLOCK * gap)
        res["block_time_utc"] = _fmt_time(set_time)
        res["block_time_source"] = ESTIMATED_TIME_SOURCE
    else:
        same = (arch["on_chain_hash"] == res["on_chain_hash"]
                and arch["set_at_block"] == res["set_at_block"])
        res["archive_crosscheck"] = {
            "status": "match" if same else "differs",
            "archive_hash": arch["on_chain_hash"],
            "archive_set_at_block": arch["set_at_block"]}
        res["block_time_utc"] = arch["block_time_utc"]
        res["block_time_source"] = ARCHIVE_LABEL
        set_time = parse_chain_time(arch["block_time_utc"])
    if snap_time is not None and set_time is not None:
        res["witnessed_after_set_minutes"] = round(
            (snap_time - set_time).total_seconds() / 60.0, 1)


def verify_commitment(record, snap_dir, make_rpc, start_dt, snap_index=None):
    """Fill record['commitment'] for one run. Never raises for a chain read
    problem: that case is recorded as not_verified so a later job retries.

    A commitment found in a witness snapshot is always read again from the
    archive node and compared (hash and set-at block); a difference makes
    the status 'mismatch'. If the archive cannot be read the record is kept
    with archive_crosscheck 'unavailable' and retried in a later job."""
    hotkey = record["miner_hotkey"]
    block = record["header"]["block_hash_committed_at"]
    header_hash = record["header"]["prediction_hash"]
    if snap_index is None:
        snap_index = SnapshotIndex(snap_dir)
    res = None
    try:
        res = snap_index.find(hotkey, block)
        if res is None:
            res = archive_commitment(make_rpc(), hotkey, block)
        else:
            _snapshot_with_archive(res, hotkey, block, make_rpc)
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
    differs = (res.get("archive_crosscheck") or {}).get("status") == "differs"
    # "header_matches_chain" says only that the header attribute equals the
    # on-chain value. It does not say the published values match it; that
    # is data_link_status().
    res["status"] = "header_matches_chain" if ok and not differs else "mismatch"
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


BIAS_KEYS = ("c", "i", "d")   # constant out-of-sample, in-sample, diurnal


def new_acc():
    a = {"n": 0, "sz": 0.0, "sf": 0.0, "so": 0.0, "az": 0.0, "af": 0.0,
         "zc": 0, "fc": 0, "tie": 0}
    for k in BIAS_KEYS:
        a[k + "z"], a[k + "f"], a[k + "n"] = 0.0, 0.0, 0
    return a


def add_acc(a, z, f, o, bias=None):
    """Add one hour. bias = {key: (zeus_bias, ifs_bias)} in degC for the
    debiased absolute errors (keys of BIAS_KEYS; a missing key adds nothing).
    """
    az, af = abs(z - o), abs(f - o)
    a["n"] += 1
    a["sz"] += z
    a["sf"] += f
    a["so"] += o
    a["az"] += az
    a["af"] += af
    if bias:
        for k, b in bias.items():
            if b is None:
                continue
            a[k + "z"] += abs(z - b[0] - o)
            a[k + "f"] += abs(f - b[1] - o)
            a[k + "n"] += 1
    if az < af:
        a["zc"] += 1
    elif af < az:
        a["fc"] += 1
    else:
        a["tie"] += 1


def merge_acc(a, b):
    for k in a:
        a[k] += b[k]


def acc_out(day, a, runs=None, place_runs=None):
    n = a["n"]
    if n == 0:
        return None

    def deb(key, who):
        return r3(a[key + who] / n) if a[key + "n"] == n else None
    out = {"lead_day": day, "hours": n,
           "zeus_mean_c": r3(a["sz"] / n), "ifs_mean_c": r3(a["sf"] / n),
           "observed_mean_c": r3(a["so"] / n),
           "zeus_mae_c": r3(a["az"] / n), "ifs_mae_c": r3(a["af"] / n),
           # offset estimated from the other runs only (leave one run out)
           "zeus_mae_debiased_c": deb("c", "z"),
           "ifs_mae_debiased_c": deb("c", "f"),
           # offset that depends on the valid hour of day (leave one run out)
           "zeus_mae_debiased_diurnal_c": deb("d", "z"),
           "ifs_mae_debiased_diurnal_c": deb("d", "f"),
           # the earlier in-sample estimate, kept for comparison only
           "zeus_mae_debiased_insample_c": deb("i", "z"),
           "ifs_mae_debiased_insample_c": deb("i", "f"),
           "zeus_closer_hours": a["zc"], "ifs_closer_hours": a["fc"],
           "tie_hours": a["tie"], "zeus_closer_share": r3(a["zc"] / n)}
    if runs is not None:
        out["runs"] = runs
        out["place_runs"] = place_runs
        out["complete_days"] = n == 24 * place_runs
        out["shown_by_default"] = runs >= MIN_RUNS_SHOWN
    return out


def score_series(start_dt, zeus, ifs_map, obs_map, bias=None):
    """Score one place of one run.

    zeus: list of values by lead hour (None = missing). ifs_map and obs_map:
    {'YYYY-MM-DDTHH:MM': value or None}, joined on the valid-time string.
    An hour counts only when Zeus, IFS and the observation are all present;
    nothing is interpolated or filled. bias: optional function lead_day ->
    dict with "c" and "i" = (zeus, ifs) constant offsets in degC and "d" = a
    pair of harmonic coefficient triples (see offset_at), or None, for the
    debiased errors (the offsets differ by lead day: see build_scores).
    `early` accumulates lead hours 0..EARLY_HOURS-1, `lead0` lead hour 0
    alone.
    """
    days = {}
    early, lead0 = new_acc(), new_acc()
    missing = {"zeus": 0, "ifs": 0, "observed": 0}
    scored = 0
    for i, z in enumerate(zeus):
        t = start_dt + datetime.timedelta(hours=i)
        key = fmt_time(t)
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
            hb = None
            b = bias(lead_day(i)) if bias else None
            if b:
                hb = {k: b.get(k) for k in ("c", "i")}
                d = b.get("d")
                hb["d"] = None if d is None else (
                    offset_at(d[0], t.hour), offset_at(d[1], t.hour))
            add_acc(days.setdefault(lead_day(i), new_acc()), z, f, o, hb)
            if i < EARLY_HOURS:
                add_acc(early, z, f, o, hb)
            if i == 0:
                add_acc(lead0, z, f, o, hb)
            scored += 1
    return {"scored_hours": scored, "hours_total": len(zeus),
            "missing_hours": missing, "days": days, "early": early,
            "lead0": lead0}


def early_samples(start_dt, zeus, ifs_map, obs_map):
    """Signed errors (forecast - observed) over lead hours 0..EARLY_HOURS-1
    as (valid UTC hour, zeus error, ifs error, valid time) for the hours
    where all three values exist."""
    out = []
    for i in range(min(EARLY_HOURS, len(zeus))):
        t = start_dt + datetime.timedelta(hours=i)
        key = fmt_time(t)
        z, f, o = zeus[i], ifs_map.get(key), obs_map.get(key)
        if _finite(z) and _finite(f) and _finite(o):
            out.append((t.hour, z - o, f - o, t))
    return out


def early_bias(start_dt, zeus, ifs_map, obs_map):
    """Sums of the signed errors over lead hours 0..EARLY_HOURS-1:
    (n, zeus sum, ifs sum)."""
    s = early_samples(start_dt, zeus, ifs_map, obs_map)
    return len(s), sum(e[1] for e in s), sum(e[2] for e in s)


# ---------------------------------------------------- offsets (out of sample)

def _harm(hour):
    a = 2.0 * math.pi * hour / 24.0
    return (1.0, math.cos(a), math.sin(a))


def offset_at(coef, hour):
    """Diurnal offset in degC at a valid UTC hour: c0 + c1 cos + c2 sin."""
    h = _harm(hour)
    return coef[0] * h[0] + coef[1] * h[1] + coef[2] * h[2]


def _solve3(a, b):
    m = [list(a[i]) + [b[i]] for i in range(3)]
    for i in range(3):
        pv = max(range(i, 3), key=lambda r: abs(m[r][i]))
        if abs(m[pv][i]) < 1e-9:
            return None
        m[i], m[pv] = m[pv], m[i]
        for r in range(3):
            if r != i:
                f = m[r][i] / m[i][i]
                for c in range(i, 4):
                    m[r][c] -= f * m[i][c]
    return [m[i][3] / m[i][i] for i in range(3)]


def fit_harmonic(samples, which):
    """Least-squares c0 + c1 cos(2 pi h/24) + c2 sin(2 pi h/24) through the
    signed errors (`which` = 1 for Zeus, 2 for IFS). None when the samples
    cover fewer than HARMONIC_MIN_HOURS distinct valid hours: a sinusoid
    fitted on a few hours of the day says nothing about the other hours."""
    if len({e[0] for e in samples}) < HARMONIC_MIN_HOURS:
        return None
    a = [[0.0] * 3 for _ in range(3)]
    b = [0.0] * 3
    for e in samples:
        x = _harm(e[0])
        for i in range(3):
            b[i] += x[i] * e[which]
            for j in range(3):
                a[i][j] += x[i] * x[j]
    return _solve3(a, b)


def fit_offsets(samples):
    """Offsets from a list of early samples: {"c": (zeus, ifs) constants,
    "d": (zeus coefficients, ifs coefficients) or None}. None when there are
    no samples."""
    if not samples:
        return None
    n = len(samples)
    out = {"c": (sum(e[1] for e in samples) / n,
                 sum(e[2] for e in samples) / n), "d": None}
    cz, cf = fit_harmonic(samples, 1), fit_harmonic(samples, 2)
    if cz is not None and cf is not None:
        out["d"] = (cz, cf)
    return out


def leave_one_out_offsets(samples_by_run):
    """{run: offsets estimated from all the OTHER runs, or None} and the
    in-sample offsets over all runs."""
    allv = [e for v in samples_by_run.values() for e in v]
    res = {}
    for run in samples_by_run:
        res[run] = fit_offsets([e for r, v in samples_by_run.items()
                                if r != run for e in v])
    return res, fit_offsets(allv)


# --------------------------------------------------------------- bootstrap

def percentile_ci(xs, level=CI_LEVEL):
    xs = sorted(xs)
    if not xs:
        return None
    k = len(xs) - 1
    lo = xs[int(round((1.0 - level) / 2.0 * k))]
    hi = xs[int(round((1.0 + level) / 2.0 * k))]
    return [r3(lo), r3(hi)]


_DRAWS = {}


def run_draws(k, resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED):
    """Multiplicity of each of k runs in each bootstrap resample (whole runs
    drawn with replacement). Deterministic: a fixed seed per k."""
    key = (k, resamples, seed)
    if key not in _DRAWS:
        rng = random.Random(seed * 1000 + k)
        out = []
        for _ in range(resamples):
            c = [0] * k
            for _ in range(k):
                c[rng.randrange(k)] += 1
            out.append(c)
        _DRAWS[key] = out
    return _DRAWS[key]


_CI_FIELDS = ("n", "az", "af", "cz", "cf", "cn", "dz", "df", "dn")


def block_dates_usable(run_list, dates):
    """True when a separate start-date interval applies: at least 2 distinct
    start dates and fewer dates than runs (with one run per date the blocks
    are the runs)."""
    d = len(set(dates))
    return 2 <= d < len(run_list)


def _weighted_quantile(pairs, q):
    """Smallest value whose cumulative weight reaches the fraction q of the
    total weight. pairs: [(value, integer weight)]."""
    pairs = sorted(pairs)
    total = sum(w for _, w in pairs)
    cum = 0
    for v, w in pairs:
        cum += w
        if cum >= q * total - 1e-9:
            return v
    return pairs[-1][0]


def date_block_ci(run_list, accs, dates, level=CI_LEVEL):
    """Sensitivity interval that keeps the runs of one UTC start date
    together: whole start dates are drawn with replacement. Up to
    MAX_BLOCK_DATES dates ALL d^d draws are counted exactly (as multisets
    with multinomial weights), so there is no seed; with more dates the
    draws are BOOTSTRAP_RESAMPLES seeded resamples of the dates (run_draws),
    read with the percentile rule of the run interval. dates: the start date
    of each run, in run_list order. Returns None when a separate interval
    does not apply (see block_dates_usable)."""
    if not block_dates_usable(run_list, dates):
        return None
    names = sorted(set(dates))
    d = len(names)
    idx = {x: i for i, x in enumerate(names)}
    sums = [{f: 0 for f in _CI_FIELDS} for _ in range(d)]
    for r, dt in zip(run_list, dates):
        if r in accs:
            for f in _CI_FIELDS:
                sums[idx[dt]][f] += accs[r][f]
    # as in the run interval, all dates of the set are drawn, including dates
    # whose runs do not reach this row (a draw with none of them is dropped);
    # but with fewer than 2 dates reaching it every draw gives the same gap,
    # which would look decided. Counted per series: the offset-removed gaps
    # can rest on fewer dates than the raw one.
    reach = {key: sum(1 for x in sums if x[key]) for key in ("n", "cn", "dn")}
    if reach["n"] < 2:
        return None
    exact = d <= MAX_BLOCK_DATES
    if exact:
        fact = math.factorial

        def draws():
            for combo in itertools.combinations_with_replacement(range(d), d):
                mult = [0] * d
                for i in combo:
                    mult[i] += 1
                w = fact(d)
                for m in mult:
                    w //= fact(m)
                yield mult, w
    else:
        def draws():
            for mult in run_draws(d, BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED):
                yield mult, 1
    series = {"gap": [], "gap_c": [], "gap_d": []}
    for mult, w in draws():
        tot = {f: sum(m * s[f] for m, s in zip(mult, sums))
               for f in _CI_FIELDS}
        if tot["n"]:
            series["gap"].append(((tot["af"] - tot["az"]) / tot["n"], w))
        if tot["cn"]:
            series["gap_c"].append(((tot["cf"] - tot["cz"]) / tot["cn"], w))
        if tot["dn"]:
            series["gap_d"].append(((tot["df"] - tot["dz"]) / tot["dn"], w))
    lo_q, hi_q = (1.0 - level) / 2.0, (1.0 + level) / 2.0

    def ci(pairs, key):
        if not pairs or reach[key] < 2:
            return None
        if not exact:
            return percentile_ci([v for v, _ in pairs], level)
        return [r3(_weighted_quantile(pairs, lo_q)),
                r3(_weighted_quantile(pairs, hi_q))]
    out = {"unit_resampled": "start dates", "dates": d, "level": level}
    if exact:
        out["method"] = ("exact enumeration of all draws of start dates with "
                         "replacement")
    else:
        out["method"] = "percentile bootstrap over start dates"
        out["resamples"] = len(series["gap"])
        out["seed"] = BOOTSTRAP_SEED
    out.update({"gap_c": ci(series["gap"], "n"),
                "gap_debiased_c": ci(series["gap_c"], "cn"),
                "gap_debiased_diurnal_c": ci(series["gap_d"], "dn")})
    for name in ("gap_c", "gap_debiased_c", "gap_debiased_diurnal_c"):
        c = out[name]
        out[name.replace("_c", "") + "_includes_zero"] = (
            None if c is None else c[0] <= 0.0 <= c[1])
    return out


def start_date_blocks_note(run_list, dates):
    """The bootstrap.start_date_blocks entry of a summary."""
    d, k = len(set(dates)), len(run_list)
    out = {"dates": d, "runs": k, "separate_interval": block_dates_usable(
        run_list, dates),
           "unit": "UTC start date of the run (YYYYMMDD of model_start_utc)"}
    if out["separate_interval"]:
        out["note"] = ("runs 6 hours apart share weather; the start-date "
                       "interval keeps all runs of one date together and is "
                       "a sensitivity check beside the run interval, not a "
                       "replacement; with few dates it is itself rough")
    elif d >= k:
        out["note"] = ("one run per start date, so start-date blocks equal "
                       "runs and the run interval is the start-date interval")
    else:
        out["note"] = "fewer than 2 start dates: not computed"
    return out


def bootstrap_row(run_list, accs, dates=None):
    """90 % bootstrap intervals for one row. run_list: the runs resampled
    (whole runs); accs: {run: accumulator} for this row (runs without hours
    are absent). dates: optional start date of each run (run_list order);
    when given and applicable the row also gets ci90.by_start_date. Returns
    None for a row that fewer than MIN_RUNS_SHOWN runs reach."""
    if len(accs) < MIN_RUNS_SHOWN:
        return None
    vec = {f: [accs[r][f] if r in accs else 0 for r in run_list]
           for f in _CI_FIELDS}
    series = {k: [] for k in ("zeus", "ifs", "gap", "zeus_c", "ifs_c",
                              "gap_c", "zeus_d", "ifs_d", "gap_d")}
    mul = operator.mul
    for mult in run_draws(len(run_list), BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED):
        n = sum(map(mul, mult, vec["n"]))
        if not n:
            continue
        az, af = sum(map(mul, mult, vec["az"])), sum(map(mul, mult, vec["af"]))
        series["zeus"].append(az / n)
        series["ifs"].append(af / n)
        series["gap"].append((af - az) / n)
        for tag, kz, kf, kn in (("c", "cz", "cf", "cn"),
                                ("d", "dz", "df", "dn")):
            m = sum(map(mul, mult, vec[kn]))
            if m:
                bz, bf = (sum(map(mul, mult, vec[kz])),
                          sum(map(mul, mult, vec[kf])))
                series["zeus_" + tag].append(bz / m)
                series["ifs_" + tag].append(bf / m)
                series["gap_" + tag].append((bf - bz) / m)
    out = {"level": CI_LEVEL, "method": "percentile bootstrap over runs",
           "resamples": len(series["zeus"]), "seed": BOOTSTRAP_SEED}
    names = {"zeus": "zeus_mae_c", "ifs": "ifs_mae_c", "gap": "gap_c",
             "zeus_c": "zeus_mae_debiased_c", "ifs_c": "ifs_mae_debiased_c",
             "gap_c": "gap_debiased_c",
             "zeus_d": "zeus_mae_debiased_diurnal_c",
             "ifs_d": "ifs_mae_debiased_diurnal_c",
             "gap_d": "gap_debiased_diurnal_c"}
    for k, name in names.items():
        out[name] = percentile_ci(series[k]) if series[k] else None
    for name in ("gap_c", "gap_debiased_c", "gap_debiased_diurnal_c"):
        ci = out[name]
        out[name.replace("_c", "") + "_includes_zero"] = (
            None if ci is None else ci[0] <= 0.0 <= ci[1])
    if dates is not None:
        blocks = date_block_ci(run_list, accs, dates)
        if blocks is not None:
            out["by_start_date"] = blocks
    return out


def growth_rows(run_list, by_run, max_day):
    """How much the raw gap (IFS error minus Zeus error) has grown from lead
    hour 0 to each lead day, over the same runs, with a 90 % bootstrap
    interval on the difference drawn from the same resamples for both
    figures. by_run: the output of _by_run for the runs in run_list."""
    lead0 = by_run.get("lead0", {})
    if len(lead0) < MIN_RUNS_SHOWN:
        return []
    mul = operator.mul
    draws = run_draws(len(run_list), BOOTSTRAP_RESAMPLES, BOOTSTRAP_SEED)

    def vec(accs, field):
        return [accs[r][field] if r in accs else 0 for r in run_list]

    def gap(accs, mult):
        n = sum(map(mul, mult, vec(accs, "n")))
        if not n:
            return None
        return (sum(map(mul, mult, vec(accs, "af")))
                - sum(map(mul, mult, vec(accs, "az")))) / n
    base = {f: vec(lead0, f) for f in ("n", "az", "af")}
    n0 = sum(base["n"])
    point0 = (sum(base["af"]) - sum(base["az"])) / n0 if n0 else None
    out = []
    for d in range(1, max_day + 1):
        accs = by_run.get(d, {})
        if len(accs) < MIN_RUNS_SHOWN or point0 is None:
            continue
        v = {f: vec(accs, f) for f in ("n", "az", "af")}
        nd = sum(v["n"])
        if not nd:
            continue
        point = (sum(v["af"]) - sum(v["az"])) / nd
        diffs = []
        for mult in draws:
            n = sum(map(mul, mult, v["n"]))
            m = sum(map(mul, mult, base["n"]))
            if not n or not m:
                continue
            g = (sum(map(mul, mult, v["af"])) - sum(map(mul, mult, v["az"]))) / n
            g0 = (sum(map(mul, mult, base["af"]))
                  - sum(map(mul, mult, base["az"]))) / m
            diffs.append(g - g0)
        ci = percentile_ci(diffs) if diffs else None
        out.append({"lead_day": d, "gap_c": r3(point),
                    "gap_lead_hour_0_c": r3(point0),
                    "growth_c": r3(point - point0), "growth_ci90": ci,
                    "growth_includes_zero": None if ci is None
                    else ci[0] <= 0.0 <= ci[1]})
    return out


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
                         % (first_date, last_date), pause=ERA5_PAUSE_S)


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


def _ifs_map(start, ifs_list):
    return {fmt_time(start + datetime.timedelta(hours=i)): v
            for i, v in enumerate(ifs_list)}


def _sum_over(per_place_run, runs_subset):
    """Pool {(place, run): result} over a run subset into per-day
    accumulators, run counts per day, and the early accumulators."""
    days, day_runs, day_pr = {}, {}, {}
    early, lead0 = new_acc(), new_acc()
    for (pid, run), res in per_place_run.items():
        if run not in runs_subset:
            continue
        merge_acc(early, res["early"])
        merge_acc(lead0, res["lead0"])
        for d, a in res["days"].items():
            merge_acc(days.setdefault(d, new_acc()), a)
            day_runs.setdefault(d, set()).add(run)
            day_pr[d] = day_pr.get(d, 0) + 1
    return days, day_runs, day_pr, early, lead0


def _by_run(per, runs_subset, pid=None):
    """{row key: {run: accumulator}} pooled over places (or one place); row
    keys are lead days, "early" and "lead0". Input of the bootstrap."""
    out = {}
    for (p, run), res in per.items():
        if run not in runs_subset or (pid is not None and p != pid):
            continue
        parts = list(res["days"].items()) + [("early", res["early"]),
                                              ("lead0", res["lead0"])]
        for key, acc in parts:
            if acc["n"] == 0:
                continue
            merge_acc(out.setdefault(key, {}).setdefault(run, new_acc()), acc)
    return out


def _rows(days, day_runs, day_pr, by_run=None, run_list=None, dates=None):
    rows = [acc_out(d, a, len(day_runs[d]), day_pr[d])
            for d, a in sorted(days.items())]
    if by_run is not None:
        for row in rows:
            row["ci90"] = bootstrap_row(run_list,
                                        by_run.get(row["lead_day"], {}), dates)
    return rows


def _day_bias(run, samples, ins):
    """Function lead day -> offsets for scoring `run` at one place: fitted
    on the other runs' samples outside that lead day's valid-time window
    (cached per day). ins = the in-sample offsets, kept for comparison."""
    start = parse_run(run)
    cache = {}

    def at(day):
        if day not in cache:
            lo = start + datetime.timedelta(hours=24 * (day - 1))
            hi = lo + datetime.timedelta(hours=24)
            o = fit_offsets([e for r, v in samples.items() if r != run
                             for e in v if not lo <= e[3] < hi])
            cache[day] = {"c": None if o is None else o["c"],
                          "i": None if ins is None else ins["c"],
                          "d": None if o is None else o["d"]}
        return cache[day]
    return at


def build_scores(places, runs, points, observed, set_name="recent"):
    """Per-place score documents and the all-places summary from stored
    points (Zeus and IFS by run) and observations. Pure function.

    Besides the plain errors it reports (a) the error at lead hour 0 and over
    lead hours 0..5, (b) debiased errors, where each model's offset from ERA5
    at lead hours 0..5 is estimated per place from the OTHER runs only
    (leave one run out), leaving out the samples whose valid time lies in the
    lead day being scored, and subtracted from the scored run: as one constant
    ("debiased"), as a function of the valid hour of day ("debiased_diurnal",
    only when the other runs cover at least HARMONIC_MIN_HOURS hours of the
    day), and, for comparison, the earlier in-sample constant
    ("debiased_insample"), (c) a common-run-set view in which every lead day
    is scored over the same runs, and (d) 90 % percentile bootstrap intervals
    over whole runs for the errors and the gap.
    """
    run_list = sorted(r for r in runs if points.get(r) is not None)
    # pass 1: offsets per place, run and lead day. Each is estimated from the
    # lead hour 0..5 errors of the OTHER runs, leaving out every sample whose
    # valid time lies in the lead day being scored: those hours have the same
    # ERA5 value as the scored hours, so using them would not be out of sample
    # for the observation.
    biases = {}
    insample = {}
    for p in places:
        pid = p["id"]
        samples = {}
        for run in run_list:
            pts = points[run]
            start = parse_run(run)
            samples[run] = early_samples(start, pts["zeus"][pid],
                                         _ifs_map(start, pts["ifs"][pid]),
                                         observed[pid])
        ins = fit_offsets([e for v in samples.values() for e in v])
        insample[pid] = ins
        for run in run_list:
            biases[(pid, run)] = _day_bias(run, samples, ins)
    # pass 2: scoring
    per = {}
    scorable = {}
    scores = {}
    all_set = set(run_list)
    for p in places:
        pid = p["id"]
        run_docs = []
        for run in run_list:
            pts = points[run]
            start = parse_run(run)
            res = score_series(start, pts["zeus"][pid],
                               _ifs_map(start, pts["ifs"][pid]),
                               observed[pid], biases[(pid, run)])
            per[(pid, run)] = res
            scorable.setdefault(run, []).append(res["scored_hours"])
            run_docs.append({
                "run": run, "scored_hours": res["scored_hours"],
                "missing_hours": res["missing_hours"],
                "lead_days": [acc_out(d, a) for d, a
                              in sorted(res["days"].items())]})
        pdays, pruns, ppr, _, _ = _sum_over(
            {k: v for k, v in per.items() if k[0] == pid}, all_set)
        ins = insample[pid]
        scores[pid] = {
            "schema": SCORES_SCHEMA, "set": set_name, "place": pid,
            "name": p["name"],
            "country": p["country"], "latitude": p["latitude"],
            "longitude": p["longitude"],
            "grid_latitude": p["grid_latitude"],
            "grid_longitude": p["grid_longitude"],
            "unit": "degC", "variable": "temperature at 2 m",
            # constant offset over all runs (the number the debiased
            # columns subtract is estimated per run from the other runs)
            "offset_from_era5_early_c": None if ins is None else {
                "zeus": r3(ins["c"][0]), "ifs": r3(ins["c"][1])},
            "offset_by_utc_hour_from_era5_early_c": (
                None if ins is None or ins["d"] is None else {
                    "zeus": [r3(offset_at(ins["d"][0], h)) for h in range(24)],
                    "ifs": [r3(offset_at(ins["d"][1], h)) for h in range(24)]}),
            "runs": run_docs,
            "by_lead_day": _rows(pdays, pruns, ppr,
                                 _by_run(per, all_set, pid), run_list)}
    by_run = _by_run(per, all_set)
    days, day_runs, day_pr, early, lead0 = _sum_over(per, all_set)
    run_dates = [r[:8] for r in run_list]
    rows = _rows(days, day_runs, day_pr, by_run, run_list, run_dates)
    early_o, lead0_o = acc_out(0, early), acc_out(0, lead0)
    for o, key in ((early_o, "early"), (lead0_o, "lead0")):
        if o is not None:
            del o["lead_day"]
            o["ci90"] = bootstrap_row(run_list, by_run.get(key, {}),
                                      run_dates)
    for row in rows:
        for m in ("zeus", "ifs"):
            row[m + "_mae_minus_early_c"] = (
                None if early_o is None
                else r3(row[m + "_mae_c"] - early_o[m + "_mae_c"]))
    # common run set: the runs that reach the deepest lead day (at most
    # MAX_COMMON_DAY) that at least MIN_RUNS_SHOWN runs reach, scored over
    # lead days 1..that day
    deep = [d for d in day_runs if d <= MAX_COMMON_DAY
            and len(day_runs[d]) >= MIN_RUNS_SHOWN]
    common = None
    if deep:
        dmax = max(deep)
        cset = set(day_runs[dmax])
        clist = sorted(cset)
        cd, cr, cp, _, _ = _sum_over(per, cset)
        cby = _by_run(per, cset)
        common = {"through_lead_day": dmax, "runs": clist,
                  "by_lead_day": _rows({d: a for d, a in cd.items()
                                        if d <= dmax},
                                       cr, cp, cby, clist),
                  # raw gap at each lead day minus the raw gap at lead hour 0
                  # on the same runs, with a paired bootstrap interval
                  "gap_growth": growth_rows(clist, cby, dmax)}
    summary = {"schema": SCORES_SCHEMA, "set": set_name, "unit": "degC",
               "places": len(places),
               "runs": sorted(run_list),
               "min_runs_shown_by_default": MIN_RUNS_SHOWN,
               "early_hours": EARLY_HOURS,
               "bootstrap": {"unit_resampled": "whole runs",
                             "resamples": BOOTSTRAP_RESAMPLES,
                             "seed": BOOTSTRAP_SEED, "level": CI_LEVEL,
                             "gap": "IFS error minus Zeus error; positive "
                                    "means Zeus is closer",
                             "note": "runs 6 hours apart share weather, so "
                                     "the intervals are narrower than they "
                                     "would be for independent runs",
                             "start_date_blocks": start_date_blocks_note(
                                 run_list, run_dates)},
               "lead_hour_0": lead0_o, "lead_hours_early": early_o,
               "by_lead_day": rows,
               "common_run_set": common}
    return scores, summary, scorable


# -------------------------------------------------------------------- jobs

def make_archive_rpc():
    return witness.Rpc(ARCHIVE_URL, time.monotonic() + 120)


def process_run(run, places, work, revision, data_dir, log=log):
    """Download, read, verify one run. Returns (record, points)."""
    start_dt = parse_run(run)
    # the cheap baseline read first: a run whose IFS data cannot be read
    # fails before a 1.5 GB download
    ifs = fetch_ifs(places, start_dt)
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
                                    "clevel 9, bitshuffle, zstd) + hotkey utf-8)",
                          "recipe_source": RECIPE_SOURCE},
        "grid_and_units": {**zf["orientation"], "units": zf["units_inferred"]},
        "sanity": det,
    }
    pts = {"schema": SCHEMA, "run": run, "unit": "degC",
           "model_start_utc": rec["model_start_utc"],
           "zeus": zf["series"], "ifs": ifs_series}
    return rec, pts


def migrate_records(records):
    """Rename the status values of records written by an earlier version."""
    for rec in records.values():
        st = rec.get("commitment", {}).get("status")
        if st in LEGACY_STATUS:
            rec["commitment"]["status"] = LEGACY_STATUS[st]


def parse_run_list(text):
    """Comma separated run ids (YYYYMMDDHH) -> sorted unique list."""
    if not text:
        return []
    out = set()
    for tok in text.replace(" ", "").split(","):
        if not tok:
            continue
        if not RUN_ID.match(tok):
            raise PipelineError("not a run id (YYYYMMDDHH): %r" % tok[:20])
        parse_run(tok)
        out.add(tok)
    return sorted(out)


def run_set(rec):
    """The set a run belongs to; records written before sets existed are
    "recent"."""
    return rec.get("set", "recent")


def set_paths(data, name):
    """(summary path, scores directory) of a set."""
    if name == "recent":
        return (os.path.join(data, "summary.json"),
                os.path.join(data, "scores"))
    return (os.path.join(data, "summary-%s.json" % name),
            os.path.join(data, "scores-%s" % name))


def hash_check(records):
    n = len(records)
    return {
        "runs": n,
        "header_matches_chain": sum(
            1 for r in records.values()
            if r.get("commitment", {}).get("status") == CHAIN_OK),
        "published_values_reproduce_hash": sum(
            1 for r in records.values() if data_link_status(r) == "reproduced"),
        "note": "header_matches_chain: the hash in the file header equals the "
                "on-chain commitment. published_values_reproduce_hash: "
                "recompressing the published values gives that hash. Both "
                "counts cover the runs of this set only and the second is "
                "decided run by run: each run it is false for has published "
                "values this project cannot tie to its commitment (runs.json "
                "names them)."}


def reproduced_only(places, pts, observed, flags, set_name):
    """Day 1 and lead hour 0 rows restricted to the runs whose published
    values the Zeus recipe reproduces (flags: {run: recomputed_equals_header}).
    The subset is re-scored, so the leave-one-run-out offsets are estimated
    from the reproduced runs only. Rows are None below MIN_RUNS_SHOWN runs."""
    pts = {r: v for r, v in pts.items() if v is not None}
    rep = sorted(r for r in pts if flags.get(r))
    out = {"rule": "runs whose recomputed hash equals the header hash (the "
                   "Zeus recipe), runs.json recomputed_equals_header",
           "runs_checked": len(pts), "runs_reproduced": len(rep),
           "runs": rep,
           "offsets": "re-estimated from these runs only (leave one run out "
                      "within them)",
           "day1": None, "lead_hour_0": None}
    if len(rep) >= MIN_RUNS_SHOWN:
        _, summ, _ = build_scores(places, set(rep), {r: pts[r] for r in rep},
                                  observed, set_name)
        out["day1"] = next((x for x in summ["by_lead_day"]
                            if x["lead_day"] == 1), None)
        out["lead_hour_0"] = summ["lead_hour_0"]
    return out


def run_outputs(data, places, records, points, era5):
    """Everything derived from the stored runs and a fresh ERA5 read:
    observed/, scores and summary of each run set, and runs.json (with the
    scoring block of every run). Pure apart from reading `era5`; returns
    ({path: text}, summary of the recent set, last observed hour)."""
    files = {}
    observed = {}
    for p in places:
        series = era5[p["id"]]
        times = sorted(series)
        observed[p["id"]] = series
        files[os.path.join(data, "observed", p["id"] + ".json")] = dumps({
            "schema": SCHEMA, "place": p["id"], "unit": "degC",
            "source": "Open-Meteo archive API, models=era5, "
                      "cell_selection=nearest, elevation=nan",
            "grid_latitude": p["grid_latitude"],
            "grid_longitude": p["grid_longitude"],
            "times_utc": times,
            "temperature_2m": [series[t] for t in times]})
    # the newest hour for which any place has an observation
    last_obs = max((t for s in era5.values() for t, v in s.items()
                    if v is not None), default=None)
    generated = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M")
    summaries = {}
    for name in SET_NAMES:
        recs = {r: rec for r, rec in records.items() if run_set(rec) == name}
        pts = {r: points[r] for r in recs if r in points}
        if not pts and name != "recent":
            continue
        scores, summary, scorable = build_scores(places, set(pts), pts,
                                                 observed, name)
        for run, rec in recs.items():
            v = scorable.get(run, [0])
            rec["scoring"] = {"scored_hours_min_over_places": min(v),
                              "scored_hours_max_over_places": max(v),
                              "last_observed_hour_utc": last_obs}
        summary["reproduced_only"] = reproduced_only(
            places, pts, observed,
            {r: bool(rec.get("recomputed_equals_header"))
             for r, rec in recs.items()}, name)
        summary["generated_at_utc"] = generated
        summary["hash_check"] = hash_check(recs)
        spath, sdir = set_paths(data, name)
        for pid, sdoc in scores.items():
            files[os.path.join(sdir, pid + ".json")] = dumps(sdoc)
        files[spath] = dumps(summary)
        summaries[name] = summary
    return files, summaries.get("recent"), last_obs


def era5_window(records, today=None):
    first = min(parse_run(r) for r in records).date()
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    last = min(max(parse_run(r) for r in records).date()
               + datetime.timedelta(days=16), today)
    return first, last


def era5_chunks(first, last, days=ERA5_CHUNK_DAYS):
    """Split first..last (dates, inclusive) into windows of at most `days`
    days: one long request per place weighs much more at Open-Meteo."""
    out = []
    d = first
    while d <= last:
        e = min(d + datetime.timedelta(days=days - 1), last)
        out.append((d, e))
        d = e + datetime.timedelta(days=1)
    return out


def fetch_era5_range(places, first, last):
    """ERA5 for first..last in chunks (dates). {place: {time: value}}."""
    out = {p["id"]: {} for p in places}
    for lo, hi in era5_chunks(first, last):
        got = fetch_era5(places, lo.isoformat(), hi.isoformat())
        for pid, series in got.items():
            out[pid].update(series)
    return out


def merge_era5(old, new):
    """Newer values replace older ones; a missing (null) new value never
    erases an old one."""
    out = {pid: dict(series) for pid, series in old.items()}
    for pid, series in new.items():
        cur = out.setdefault(pid, {})
        for t, v in series.items():
            if v is not None or t not in cur:
                cur[t] = v
    return out


def read_stored_era5(data, places):
    out = {}
    for p in places:
        o = read_json(os.path.join(data, "observed", p["id"] + ".json"))
        out[p["id"]] = ({} if o is None else
                        dict(zip(o["times_utc"], o["temperature_2m"])))
    return out


def fetch_needed_era5(data, places, records, new_runs):
    """ERA5 for the job: always the window of the recent set (its newest
    observations arrive daily and ERA5T values are revised), the windows of
    the runs added in this job, merged into what is stored."""
    old = read_stored_era5(data, places)
    wanted = {r for r, rec in records.items() if run_set(rec) == "recent"}
    wanted |= set(new_runs)
    wanted &= set(records)
    era5 = old
    for lo, hi in _windows(wanted):
        era5 = merge_era5(era5, fetch_era5_range(places, lo, hi))
    return era5


def _windows(runs):
    """Merged date windows covering run date .. run date + 16 days (up to
    today) of each run: a 6-month seasonal sample does not ask for the
    weeks between its runs twice, and gaps wider than a run are skipped."""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    spans = sorted((parse_run(r).date(),
                    min(parse_run(r).date() + datetime.timedelta(days=16),
                        today)) for r in runs)
    out = []
    for lo, hi in spans:
        if lo > hi:
            continue
        if out and lo <= out[-1][1] + datetime.timedelta(days=1):
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def classify(records, failures):
    """(exit code, counters) for a finished job. 5 commitment mismatch, 3
    failed runs, 4 hash recipe not reproduced, else 0."""
    mismatch = sorted(r for r, rec in records.items()
                      if rec.get("commitment", {}).get("status") == "mismatch")
    unverified = sorted(r for r, rec in records.items()
                        if rec.get("commitment", {}).get("status")
                        == "not_verified")
    recipe = sorted(r for r, rec in records.items()
                    if not rec["recomputed_equals_header"])
    # read from a snapshot, archive node not reachable: kept, retried later
    crosscheck_open = sorted(
        r for r, rec in records.items()
        if (rec.get("commitment", {}).get("archive_crosscheck") or {})
        .get("status") == "unavailable")
    counts = {"commitment_mismatch": len(mismatch),
              "commitment_unverified": len(unverified),
              "crosscheck_unavailable": len(crosscheck_open),
              "failed_runs": len(failures), "hash_problems": len(recipe)}
    if mismatch:
        rc = RC_MISMATCH
    elif failures:
        rc = RC_FAILED_RUNS
    elif recipe:
        rc = RC_RECIPE
    else:
        rc = 0
    return rc, counts, {"mismatch": mismatch, "unverified": unverified,
                        "recipe": recipe, "crosscheck": crosscheck_open}


def run_job(args, clock=time.monotonic):
    data = args.data
    started = clock()
    budget_s = 60.0 * getattr(args, "time_budget_min",
                              DEFAULT_TIME_BUDGET_MIN)
    explicit = parse_run_list(getattr(args, "runs", None))
    set_name = getattr(args, "run_set", None) or "recent"
    if set_name not in SET_NAMES:
        raise PipelineError("--run-set must be one of " + ", ".join(SET_NAMES))
    if not (1 if not explicit else 0) <= args.max_runs <= MAX_RUNS_PER_JOB:
        raise PipelineError("--max-runs must be 1..%d (0 is allowed with an "
                            "explicit run list; a job that is not finished "
                            "before the limit loses its work)"
                            % MAX_RUNS_PER_JOB)
    places = read_json(os.path.join(data, "places.json"))["places"]
    runs_path = os.path.join(data, "runs.json")
    doc = read_json(runs_path, {"schema": SCHEMA, "runs": {}})
    records = doc["runs"]
    failures = {}      # failures of this job only; earlier ones are retried
    migrate_records(records)
    points = {}
    for run in records:
        pts = read_json(os.path.join(data, "points", run + ".json"))
        if pts is None:
            raise PipelineError("runs.json lists %s but its points file is "
                                "missing" % run)
        points[run] = pts
    avail = hf_list_runs()
    unknown = [r for r in explicit if r not in avail]
    if unknown:
        raise PipelineError("runs not in the dataset: " + " ".join(unknown))
    wanted = avail[-args.max_runs:] if args.max_runs > 0 else []
    log("published runs: %d, newest %s; newest %d plus %d listed"
        % (len(avail), avail[-1], len(wanted), len(explicit)))
    tags = {r: "recent" for r in wanted}
    tags.update({r: set_name for r in explicit})
    todo = sorted(r for r in tags if r not in records)
    if len(todo) > MAX_RUNS_PER_JOB:
        raise PipelineError("%d runs to process, at most %d per job"
                            % (len(todo), MAX_RUNS_PER_JOB))
    log("already done: %d, to process: %d" % (len(tags) - len(todo),
                                              len(todo)))
    skipped_for_time = []
    if todo:
        revision = hf_revision()
        with tempfile.TemporaryDirectory(prefix="zeus-") as work:
            for k, run in enumerate(todo):
                if clock() - started > budget_s:
                    skipped_for_time = todo[k:]
                    log("time budget reached; not started: "
                        + " ".join(skipped_for_time))
                    break
                t0 = clock()
                try:
                    rec, pts = process_run(run, places, work, revision, data)
                except (PipelineError, witness.WitnessError) as exc:
                    failures[run] = witness.clean_text(exc, 300)
                    log("run %s FAILED: %s" % (run, failures[run]))
                    continue
                rec["set"] = tags[run]
                records[run] = rec
                points[run] = pts
                # keep what has been read so far: the points file and the
                # run record are written right away (scores follow at the
                # end of the job and are rebuilt from these)
                write_all({os.path.join(data, "points", run + ".json"):
                           dumps(pts),
                           runs_path: dumps({"schema": SCHEMA,
                                             "runs": records})})
                log("run %s done in %.0f s; hash recomputed equals header: "
                    "%s" % (run, clock() - t0, rec["recomputed_equals_header"]))
    if not records:
        raise PipelineError("no run could be processed")
    # commitments: new runs and any earlier run still unverified
    snap_dir = os.path.join(data, "commitments")
    snap_index = None
    for run in sorted(records):
        rec = records[run]
        if commitment_settled(rec):
            continue
        if snap_index is None:
            snap_index = SnapshotIndex(snap_dir)   # once per job
        verify_commitment(rec, snap_dir, make_archive_rpc, parse_run(run),
                          snap_index)
        c = rec["commitment"]
        log("run %s: commitment %s (%s%s)" % (
            run, c["status"], c.get("source", c.get("reason")),
            ", archive cross-check " + c["archive_crosscheck"]["status"]
            if c.get("archive_crosscheck") else ""))
    for rec in records.values():
        rec["data_link"] = data_link_status(rec)
    era5 = fetch_needed_era5(data, places, records,
                             [r for r in todo if r in records])
    files, summary, last_obs = run_outputs(data, places, records, points,
                                           era5)
    log("observations: last non-missing hour %s" % last_obs)
    rc, counts, which = classify(records, failures)
    image = {"image_os": os.environ.get("ImageOS"),
             "image_version": os.environ.get("ImageVersion"),
             "python": sys.version.split()[0]}
    files[runs_path] = dumps({
        "schema": SCHEMA, "runs": records,
        "failures": {r: {"reason": m} for r, m in sorted(failures.items())},
        "last_job": {**image, "not_started_for_time": skipped_for_time}})
    write_all(files)
    for r in sorted(records):
        c = records[r]["commitment"]
        log("RESULT run %s: scored hours %s-%s, data link %s, header=chain "
            "%s (%s)" % (
                r, records[r]["scoring"]["scored_hours_min_over_places"],
                records[r]["scoring"]["scored_hours_max_over_places"],
                records[r]["data_link"], c.get("equals_header"),
                c.get("source", c.get("status"))))
    for row in summary["by_lead_day"]:
        log("LEADDAY %2d runs %2d hours %6d zeus_mae %.3f ifs_mae %.3f "
            "closer %.3f" % (row["lead_day"], row["runs"], row["hours"],
                             row["zeus_mae_c"], row["ifs_mae_c"],
                             row["zeus_closer_share"]))
    if summary["lead_hour_0"]:
        log("LEADHOUR0 hours %d zeus_mae %.3f ifs_mae %.3f" % (
            summary["lead_hour_0"]["hours"],
            summary["lead_hour_0"]["zeus_mae_c"],
            summary["lead_hour_0"]["ifs_mae_c"]))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            for k, v in counts.items():
                fh.write("%s=%d\n" % (k, v))
    if which["mismatch"]:
        log("COMMITMENT MISMATCH for runs: " + " ".join(which["mismatch"]))
    if which["unverified"]:
        log("COMMITMENT NOT VERIFIED (chain read failed; retried next job) "
            "for runs: " + " ".join(which["unverified"]))
    if which["crosscheck"]:
        log("ARCHIVE CROSS-CHECK UNAVAILABLE (read from a snapshot, archive "
            "node not read; retried next job) for runs: "
            + " ".join(which["crosscheck"]))
    if failures:
        log("FAILED RUNS: " + " ".join(sorted(failures)))
    if which["recipe"]:
        log("HASH RECIPE NOT REPRODUCED for runs: " + " ".join(which["recipe"]))
    return rc


def rescore_job(args):
    """Rebuild observed/, scores/, summary.json and runs.json from the stored
    points and a fresh ERA5 read (the same outputs as `run`, so committed
    scores always match the committed observations)."""
    data = args.data
    places = read_json(os.path.join(data, "places.json"))["places"]
    runs_path = os.path.join(data, "runs.json")
    doc = read_json(runs_path)
    if doc is None:
        raise PipelineError("no runs.json under " + data)
    points = {}
    for r in doc["runs"]:
        pts = read_json(os.path.join(data, "points", r + ".json"))
        if pts is None:
            raise PipelineError("runs.json lists %s but its points file is "
                                "missing" % r)
        points[r] = pts
    if not points:
        raise PipelineError("no runs stored")
    if getattr(args, "offline", False):
        # re-score from the stored observations, no network read
        era5 = read_stored_era5(data, places)
    else:
        # every run's window: a full refresh of the observations
        era5 = read_stored_era5(data, places)
        for lo, hi in _windows(points):
            era5 = merge_era5(era5, fetch_era5_range(places, lo, hi))
    migrate_records(doc["runs"])
    for rec in doc["runs"].values():
        rec["data_link"] = data_link_status(rec)
    files, _, _ = run_outputs(data, places, doc["runs"], points, era5)
    files[runs_path] = dumps(doc)
    write_all(files)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("places")
    p1.add_argument("--out", required=True)
    p2 = sub.add_parser("run")
    p2.add_argument("--data", required=True)
    p2.add_argument("--max-runs", type=int, default=12,
                    help="newest N published runs (0 = none, only --runs)")
    p2.add_argument("--runs", default="",
                    help="comma separated run ids YYYYMMDDHH, in addition "
                         "to the newest N")
    p2.add_argument("--run-set", default="recent", choices=SET_NAMES,
                    help="set the listed runs belong to (the newest N are "
                         "always 'recent')")
    p2.add_argument("--time-budget-min", type=float,
                    default=DEFAULT_TIME_BUDGET_MIN)
    p2.add_argument("--github-output")
    p3 = sub.add_parser("rescore")
    p3.add_argument("--data", required=True)
    p3.add_argument("--offline", action="store_true",
                    help="use the stored observed/ files, no ERA5 read")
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
