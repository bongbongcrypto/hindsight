#!/usr/bin/env python3
"""Commitment witness.

Reads, at one finalized block, every entry of the Commitments pallet's
CommitmentOf map for one netuid and writes a snapshot file plus one index
line. Standard library only.

Usage:
    python3 -I witness/witness.py --selftest
    python3 -I witness/witness.py --out data/commitments
    python3 -I witness/witness.py --check-decoded data/commitments/<file>
"""

import argparse
import datetime
import hashlib
import http.client
import json
import os
import struct
import sys
import time
import urllib.error
import urllib.request

RPC_URL = "https://rpc.blockmachine.io"
CROSSCHECK_URL = "https://archive.chain.opentensor.ai"
NETUID = 18
PAGE_SIZE = 100
VALUE_BATCH = 50
TIME_LIMIT_S = 270
MIN_INTERVAL_S = 1.2
MAX_ATTEMPTS = 5
USER_AGENT = "commitment-witness/1 (python-urllib)"
SCHEMA = 2
CROSS_ROUNDS = 2
CROSS_PAUSE_S = 4.0


def clean_text(text, limit=400):
    """Make text safe for a log line or a data file.

    Error text can quote what a node sent. It is reduced to printable ASCII
    on one line, every hex prefix is rewritten so that no prefixed hash can
    appear, and the length is capped.
    """
    text = "".join(c if 32 <= ord(c) < 127 else "?" for c in str(text))
    return text.replace("0x", "0_").replace("0X", "0_")[:limit]


class WitnessError(Exception):
    """Any condition that must turn the run red.

    kind is a fixed category; it is the only part of an error that is ever
    written to a data file.
    """

    def __init__(self, message, kind="check_failed"):
        super().__init__(clean_text(message))
        self.kind = kind


# ---------------------------------------------------------------- xxHash64

_M = (1 << 64) - 1
_P1 = 11400714785074694791
_P2 = 14029467366897019727
_P3 = 1609587929392839161
_P4 = 9650029242287828579
_P5 = 2870177450012600261


def _rotl(x, r):
    return ((x << r) | (x >> (64 - r))) & _M


def _round(acc, lane):
    return (_rotl((acc + lane * _P2) & _M, 31) * _P1) & _M


def xxh64(data, seed=0):
    n = len(data)
    i = 0
    if n >= 32:
        v1 = (seed + _P1 + _P2) & _M
        v2 = (seed + _P2) & _M
        v3 = seed & _M
        v4 = (seed - _P1) & _M
        while i <= n - 32:
            a, b, c, d = struct.unpack_from("<4Q", data, i)
            v1 = _round(v1, a)
            v2 = _round(v2, b)
            v3 = _round(v3, c)
            v4 = _round(v4, d)
            i += 32
        h = (_rotl(v1, 1) + _rotl(v2, 7) + _rotl(v3, 12) + _rotl(v4, 18)) & _M
        for v in (v1, v2, v3, v4):
            h = ((h ^ _round(0, v)) * _P1 + _P4) & _M
    else:
        h = (seed + _P5) & _M
    h = (h + n) & _M
    while i <= n - 8:
        (k,) = struct.unpack_from("<Q", data, i)
        h = (_rotl(h ^ _round(0, k), 27) * _P1 + _P4) & _M
        i += 8
    if i <= n - 4:
        (k,) = struct.unpack_from("<I", data, i)
        h = (_rotl(h ^ ((k * _P1) & _M), 23) * _P2 + _P3) & _M
        i += 4
    while i < n:
        h = (_rotl(h ^ ((data[i] * _P5) & _M), 11) * _P1) & _M
        i += 1
    h ^= h >> 33
    h = (h * _P2) & _M
    h ^= h >> 29
    h = (h * _P3) & _M
    h ^= h >> 32
    return h


def twox64(data):
    return struct.pack("<Q", xxh64(data, 0))


def twox128(data):
    return struct.pack("<QQ", xxh64(data, 0), xxh64(data, 1))


# ------------------------------------------------------------ storage keys
#
# CommitmentOf is a double map: key 1 is the netuid (u16, little-endian)
# with the Identity hasher, key 2 is the 32-byte account id with
# Twox64Concat. Established from the live runtime metadata and the pallet
# source; see README. A full key is therefore 32 + 2 + 8 + 32 = 74 bytes.

KEY_LEN = 74


def timestamp_now_key():
    return twox128(b"Timestamp") + twox128(b"Now")


def commitment_prefix(netuid):
    return (twox128(b"Commitments") + twox128(b"CommitmentOf")
            + struct.pack("<H", netuid))


def split_key(key, prefix):
    """Return the account id from a full storage key, verifying its shape."""
    if len(key) != KEY_LEN:
        raise WitnessError("storage key has %d bytes, expected %d: %s"
                           % (len(key), KEY_LEN, key.hex()))
    if not key.startswith(prefix):
        raise WitnessError("storage key outside the prefix: " + key.hex())
    account = key[42:]
    if key[34:42] != twox64(account):
        raise WitnessError("storage key hash does not match its account: "
                           + key.hex())
    return account


# ------------------------------------------------------------------- ss58

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def ss58(account, prefix=42):
    body = bytes([prefix]) + account
    check = hashlib.blake2b(b"SS58PRE" + body, digest_size=64).digest()[:2]
    raw = body + check
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    pad = len(raw) - len(raw.lstrip(b"\x00"))
    return _B58[0] * pad + out


# ---------------------------------------------------------------- decoder
#
# Value layout (pallet type Registration):
#   deposit  u64 little-endian
#   block    u32 little-endian   block at which the commitment was set
#   fields   compact length, then that many Data items
# Data item, first byte is the tag:
#   0          None
#   1..129     Raw, tag - 1 bytes follow
#   130..133   32-byte hash (BlakeTwo256, Sha256, Keccak256, ShaThree256)
#   134, 137   TimelockEncrypted / TimelockRevealFailed:
#              compact length + bytes, then u64 reveal round
#   135        ResetBondsFlag
#   136        BigRaw: compact length + bytes

_HASH_TAGS = {130: "BlakeTwo256", 131: "Sha256", 132: "Keccak256",
              133: "ShaThree256"}


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise ValueError("value ends early")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def compact(self):
        first = self.take(1)[0]
        mode = first & 3
        if mode == 0:
            return first >> 2
        if mode == 1:
            return (first | self.take(1)[0] << 8) >> 2
        if mode == 2:
            rest = self.take(3)
            return (first | int.from_bytes(rest, "little") << 8) >> 2
        return int.from_bytes(self.take((first >> 2) + 4), "little")


def _payload(kind, raw):
    item = {"type": kind, "hex": raw.hex()}
    if (raw and all(32 <= c < 127 for c in raw)
            and b"0x" not in raw.lower()):
        item["text"] = raw.decode("ascii")
    return item


def _decode_field(rd):
    tag = rd.take(1)[0]
    if tag == 0:
        return {"type": "None"}
    if tag <= 129:
        return _payload("Raw", rd.take(tag - 1))
    if tag in _HASH_TAGS:
        return _payload(_HASH_TAGS[tag], rd.take(32))
    if tag in (134, 137):
        kind = "TimelockEncrypted" if tag == 134 else "TimelockRevealFailed"
        item = _payload(kind, rd.take(rd.compact()))
        item["reveal_round"] = struct.unpack("<Q", rd.take(8))[0]
        return item
    if tag == 135:
        return {"type": "ResetBondsFlag"}
    if tag == 136:
        return _payload("BigRaw", rd.take(rd.compact()))
    raise ValueError("unknown field tag %d" % tag)


def decode_value(value, at_block):
    """Decode a CommitmentOf value.

    Returns (decoded, reason). decoded is None unless the bytes are consumed
    exactly and the recorded block is not after the snapshot block.
    """
    try:
        rd = _Reader(value)
        deposit = struct.unpack("<Q", rd.take(8))[0]
        set_at = struct.unpack("<I", rd.take(4))[0]
        count = rd.compact()
        if count > 64:
            raise ValueError("implausible field count %d" % count)
        fields = [_decode_field(rd) for _ in range(count)]
        if rd.pos != len(value):
            raise ValueError("%d trailing bytes" % (len(value) - rd.pos))
        if set_at > at_block:
            raise ValueError("set-at block %d is after snapshot block %d"
                             % (set_at, at_block))
    except (ValueError, struct.error) as exc:
        return None, str(exc)
    return {"deposit": deposit, "set_at_block": set_at, "fields": fields}, None


# -------------------------------------------------------------- transport

def http_post(url, body, timeout):
    """POST JSON. Returns (status, headers, body bytes); raises OSError."""
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()


class Rpc:
    """JSON-RPC client: paced, retried, bound by one overall deadline."""

    def __init__(self, url, deadline, post=http_post, sleep=time.sleep,
                 clock=time.monotonic, max_attempts=MAX_ATTEMPTS,
                 min_interval=MIN_INTERVAL_S):
        self.url = url
        self.deadline = deadline
        self.post = post
        self.sleep = sleep
        self.clock = clock
        self.max_attempts = max_attempts
        self.min_interval = min_interval
        self.requests = 0
        self._last = None
        self._id = 0

    def _remaining(self):
        left = self.deadline - self.clock()
        if left <= 0:
            raise WitnessError("overall time limit reached",
                               kind="time_limit")
        return left

    def _wait(self, seconds):
        if seconds <= 0:
            return
        if seconds >= self._remaining():
            raise WitnessError("overall time limit reached while waiting",
                               kind="time_limit")
        self.sleep(seconds)

    def call(self, method, params):
        self._id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self._id,
                           "method": method, "params": params}).encode()
        last = "no attempt made"
        kind = "network"
        for attempt in range(self.max_attempts):
            if self._last is not None:
                self._wait(self.min_interval - (self.clock() - self._last))
            timeout = min(30.0, self._remaining())
            self._last = self.clock()
            self.requests += 1
            retry_after = None
            try:
                status, headers, raw = self.post(self.url, body, timeout)
            except (OSError, http.client.HTTPException) as exc:
                last = "network error: %s" % type(exc).__name__
                kind = "network"
            else:
                if status == 200:
                    return self._result(method, raw)
                last = "HTTP %d" % status
                kind = "http_error"
                if status == 429:
                    kind = "rate_limited"
                    for name, val in headers.items():
                        if name.lower() == "retry-after":
                            try:
                                retry_after = float(val)
                            except ValueError:
                                pass
                elif status < 500:
                    raise WitnessError("%s failed: %s: %s" % (
                        method, last, raw[:120].decode("ascii", "replace")),
                        kind="http_error")
            if attempt + 1 < self.max_attempts:
                backoff = min(60.0, 2.0 * 2 ** attempt)
                if retry_after is not None:
                    backoff = min(90.0, max(backoff, retry_after))
                self._wait(backoff)
        raise WitnessError("%s failed after %d attempts: %s"
                           % (method, self.max_attempts, last), kind=kind)

    @staticmethod
    def _result(method, raw):
        try:
            doc = json.loads(raw)
        except ValueError:
            raise WitnessError("%s: response is not JSON" % method,
                               kind="bad_response")
        if not isinstance(doc, dict):
            raise WitnessError("%s: unexpected response shape" % method,
                               kind="bad_response")
        if doc.get("error") is not None:
            raise WitnessError("%s: RPC error: %s"
                               % (method, json.dumps(doc["error"])[:200]),
                               kind="rpc_error")
        if "result" not in doc:
            raise WitnessError("%s: response has no result" % method,
                               kind="bad_response")
        return doc["result"]


# ------------------------------------------------------------------- read

def _unhex(text, what):
    if not isinstance(text, str) or not text.startswith("0x"):
        raise WitnessError("%s is not a hex string (got %s)"
                           % (what, type(text).__name__),
                           kind="bad_response")
    try:
        return bytes.fromhex(text[2:])
    except ValueError:
        raise WitnessError("%s is not valid hex" % what, kind="bad_response")


def read_keys(rpc, prefix, block_hash, page_size=PAGE_SIZE):
    """Page through every key under the prefix until an empty page."""
    pfx = "0x" + prefix.hex()
    keys = []
    start = pfx
    while True:
        page = rpc.call("state_getKeysPaged",
                        [pfx, page_size, start, "0x" + block_hash.hex()])
        if not isinstance(page, list):
            raise WitnessError("state_getKeysPaged: result is not a list")
        if not page:
            break
        keys.extend(_unhex(k, "storage key") for k in page)
        start = page[-1]
        if len(keys) > 100000:
            raise WitnessError("pagination does not terminate")
    if len(set(keys)) != len(keys):
        raise WitnessError("duplicate storage keys returned")
    return sorted(keys)


def read_values(rpc, keys, block_hash):
    """Read the value of every key at one block; all or nothing."""
    out = {}
    for i in range(0, len(keys), VALUE_BATCH):
        batch = keys[i:i + VALUE_BATCH]
        res = rpc.call("state_queryStorageAt",
                       [["0x" + k.hex() for k in batch],
                        "0x" + block_hash.hex()])
        if (not isinstance(res, list) or len(res) != 1
                or not isinstance(res[0], dict)
                or not isinstance(res[0].get("changes"), list)):
            raise WitnessError("state_queryStorageAt: unexpected result",
                               kind="bad_response")
        if _unhex(res[0].get("block"), "response block") != block_hash:
            raise WitnessError("state_queryStorageAt: the response is for "
                               "another block than the one requested")
        for pair in res[0]["changes"]:
            if not isinstance(pair, list) or len(pair) != 2:
                raise WitnessError("state_queryStorageAt: bad change entry")
            key = _unhex(pair[0], "storage key")
            if pair[1] is None:
                raise WitnessError("no value for key " + key.hex())
            out[key] = _unhex(pair[1], "storage value")
    missing = [k for k in keys if k not in out]
    if missing:
        raise WitnessError("values returned for %d of %d keys"
                           % (len(keys) - len(missing), len(keys)))
    if len(out) != len(keys):
        raise WitnessError("%d unrequested keys returned with the values"
                           % (len(out) - len(keys)))
    return out


def crosscheck(rpc, url, prefix, block_hash, number, keys, values):
    """Compare block hash, key set and values with a second node.

    The second node being unreachable, slow or answering with an error is
    recorded as "unavailable" with a fixed category, and is not fatal. Any
    difference in what it does answer is fatal.
    """
    host = url.split("//", 1)[-1].split("/", 1)[0]
    result = {"host": host}
    failure = None
    for attempt in range(CROSS_ROUNDS):
        try:
            if attempt:
                rpc._wait(CROSS_PAUSE_S)
            other_head = _unhex(rpc.call("chain_getBlockHash", [number]),
                                "block hash")
            other_keys = read_keys(rpc, prefix, block_hash)
            other_values = None
            if other_head == block_hash and other_keys == keys:
                other_values = read_values(rpc, keys, block_hash)
            failure = None
            break
        except WitnessError as exc:
            failure = exc
    if failure is not None:
        result["status"] = "unavailable"
        result["detail"] = failure.kind
        return result
    result["entry_count"] = len(other_keys)
    result["keys_sha256"] = keys_digest(other_keys)
    if other_head != block_hash:
        raise WitnessError("crosscheck mismatch: %s has another hash for "
                           "block %d" % (host, number))
    if other_keys != keys:
        raise WitnessError("crosscheck mismatch: %s has %d keys, primary has "
                           "%d, or the sets differ" % (host, len(other_keys),
                                                        len(keys)))
    result["values_sha256"] = values_digest(other_values)
    differing = sum(1 for k in keys if other_values[k] != values[k])
    if differing:
        raise WitnessError("crosscheck mismatch: %s has a different value "
                           "for %d of %d keys" % (host, differing, len(keys)))
    result["status"] = "match"
    return result


def keys_digest(keys):
    return hashlib.sha256(b"".join(sorted(keys))).hexdigest()


def values_digest(values):
    """SHA-256 over key, value length (u32 little-endian) and value, by key."""
    h = hashlib.sha256()
    for key in sorted(values):
        h.update(key)
        h.update(struct.pack("<I", len(values[key])))
        h.update(values[key])
    return h.hexdigest()


def take_snapshot(rpc, netuid=NETUID, cross_rpc=None, cross_url=None,
                  page_size=PAGE_SIZE):
    head = _unhex(rpc.call("chain_getFinalizedHead", []), "finalized head")
    if len(head) != 32:
        raise WitnessError("finalized head is not 32 bytes")
    at = "0x" + head.hex()
    header = rpc.call("chain_getHeader", [at])
    if not isinstance(header, dict) or "number" not in header:
        raise WitnessError("chain_getHeader: no header for the finalized head")
    try:
        number = int(header["number"], 16)
    except (TypeError, ValueError):
        raise WitnessError("chain_getHeader: bad block number")
    by_number = _unhex(rpc.call("chain_getBlockHash", [number]), "block hash")
    if by_number != head:
        raise WitnessError("block %d is not the finalized head by number"
                           % number)

    now = rpc.call("state_getStorage",
                   ["0x" + timestamp_now_key().hex(), at])
    now = _unhex(now, "Timestamp.Now")
    if len(now) != 8:
        raise WitnessError("Timestamp.Now is not 8 bytes")
    millis = struct.unpack("<Q", now)[0]
    stamp = (datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
             + datetime.timedelta(milliseconds=millis))
    if not 2020 <= stamp.year <= 2100:
        raise WitnessError("implausible chain timestamp %d" % millis)

    prefix = commitment_prefix(netuid)
    keys = read_keys(rpc, prefix, head, page_size)
    if not keys:
        raise WitnessError("zero entries for netuid %d at block %d"
                           % (netuid, number))
    accounts = {k: split_key(k, prefix) for k in keys}
    values = read_values(rpc, keys, head)

    again = read_keys(rpc, prefix, head, page_size)
    if len(again) != len(keys):
        raise WitnessError("second read at the same block returned %d "
                           "entries, first returned %d"
                           % (len(again), len(keys)))
    if again != keys:
        raise WitnessError("second read at the same block returned a "
                           "different key set")

    entries = []
    undecoded = 0
    for key in keys:
        decoded, reason = decode_value(values[key], number)
        entry = {
            "storage_key": key.hex(),
            "account": accounts[key].hex(),
            "account_ss58": ss58(accounts[key]),
            "value": values[key].hex(),
            "decoded": decoded,
        }
        if decoded is None:
            entry["decode_error"] = reason
            undecoded += 1
        entries.append(entry)

    snapshot = {
        "schema": SCHEMA,
        "netuid": netuid,
        "block_number": number,
        "block_hash": head.hex(),
        "chain_time_utc": stamp.strftime("%Y-%m-%dT%H:%M:%S.")
        + "%03dZ" % (stamp.microsecond // 1000),
        "chain_time_ms": millis,
        "rpc_host": rpc.url.split("//", 1)[-1].split("/", 1)[0],
        "storage_prefix": prefix.hex(),
        "entry_count": len(entries),
        "undecoded_count": undecoded,
        "keys_sha256": keys_digest(keys),
        "values_sha256": values_digest(values),
        "crosscheck": None,
        "entries": entries,
    }
    if cross_rpc is not None:
        snapshot["crosscheck"] = crosscheck(cross_rpc, cross_url, prefix,
                                            head, number, keys, values)
    return snapshot


# ------------------------------------------------------------------ write

def snapshot_bytes(snapshot):
    return (json.dumps(snapshot, indent=1, sort_keys=False,
                       ensure_ascii=True) + "\n").encode("ascii")


def write_snapshot(snapshot, out_dir):
    """Write the snapshot file and append the index line. Returns the line."""
    os.makedirs(out_dir, exist_ok=True)
    name = "block-%010d.json" % snapshot["block_number"]
    data = snapshot_bytes(snapshot)
    line = {
        "block": snapshot["block_number"],
        "time": snapshot["chain_time_utc"],
        "entries": snapshot["entry_count"],
        "file": name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "undecoded": snapshot["undecoded_count"],
        "crosscheck": (snapshot["crosscheck"] or {}).get("status", "off"),
    }
    index_path = os.path.join(out_dir, "index.jsonl")
    if os.path.exists(index_path):
        with open(index_path, "rb") as fh:
            for raw in fh.read().splitlines():
                if raw.strip() and json.loads(raw).get("block") == line["block"]:
                    raise WitnessError("block %d is already in the index"
                                       % line["block"])
    tmp = os.path.join(out_dir, name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, os.path.join(out_dir, name))
    with open(index_path, "ab") as fh:
        fh.write((json.dumps(line, sort_keys=False) + "\n").encode("ascii"))
    return line


def check_decoded(path, log=print):
    """Return 1 if the snapshot file holds entries that did not decode.

    Run after the snapshot is committed: the raw values cannot be read again
    later, so they are kept, and the run is turned red afterwards.
    """
    try:
        with open(path, "rb") as fh:
            snap = json.loads(fh.read())
        undecoded = sum(1 for e in snap["entries"] if e["decoded"] is None)
        total = len(snap["entries"])
        cross = (snap.get("crosscheck") or {}).get("status", "off")
    except (OSError, ValueError, KeyError, TypeError):
        log("::error::the snapshot file could not be read back")
        return 1
    name = clean_text(os.path.basename(path), 60)
    if cross != "match":
        log("::warning::%s: no second-node confirmation (crosscheck %s)"
            % (name, clean_text(cross, 20)))
    if undecoded or snap.get("undecoded_count") != undecoded:
        log("::error::%s: %d of %d entries could not be decoded; the raw "
            "values are kept in the file" % (name, undecoded, total))
        return 1
    log("%s: all %d entries decoded" % (name, total))
    return 0


# --------------------------------------------------------------- selftest

# A real netuid-18 entry recorded from the chain (hex without prefix): two
# Raw fields of 128 bytes each, set at block 9684600.
_SAMPLE_KEY = (
    "ca407206ec1ab726b2636c4b145ac287419a60ae8b01e6dcaebd7317e43c69bf"
    "1200"
    "088df8dd51b49450"
    "a2dc68446463b56283253a3a6e8ec0c05ff01acf0b996d300067bc293000ca2f")
_SAMPLE_VALUE = (
    "000000000000000078c693000881"
    "7fe2d33aceb1a638fb48b7abd0e6365c11e7806f7d0b922cd7aa1f81a3005f6b"
    "09398a373be3ee584ec1801b156bd202b4945725f3c86feff61b1aea0b98afb2"
    "cb2d1c68f90967650704e408c909d57b7e079dd5085b3f2e1deb2ac81b8bd307"
    "af8c797d244b98cb12bd07f235170d889888df6f7965480e23b07c9df37bfa64"
    "81"
    "79b03b75f99c379093d726869a8f21c2f5c19603db046dc1cc517eeb39c23721"
    "a1dfb556f3455047629fce7fe28cd48b397aeba900eeedd84a885afd74056ea5"
    "e63b6f540dfe27b2f51a7a07f55ffd1a4f55f6259263d1b2c87b580772bcd5d5"
    "3e50b93f5201f2fce767acc5b294511161f1771d6dc9bfd7967b36782d43723a")


class _FakeChain:
    """In-memory JSON-RPC node for the failure-path tests."""

    def __init__(self, entries, number=9685000, millis=1796860800000):
        self.entries = dict(entries)
        self.number = number
        self.millis = millis
        self.head = hashlib.sha256(b"head").digest()
        self.script = []          # queued (status, headers, body) or OSError
        self.calls = []
        self.hooks = {}           # method -> callable(count, params)
        self.counts = {}

    def post(self, url, body, timeout):
        req = json.loads(body)
        method, params = req["method"], req["params"]
        self.calls.append(method)
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        n = self.counts[method] = self.counts.get(method, 0) + 1
        if method in self.hooks:
            forced = self.hooks[method](n, params)
            if forced is not None:
                return 200, {}, json.dumps(forced).encode()
        return 200, {}, json.dumps(
            {"jsonrpc": "2.0", "id": req["id"],
             "result": self.answer(method, params)}).encode()

    def answer(self, method, params):
        if method == "chain_getFinalizedHead":
            return "0x" + self.head.hex()
        if method == "chain_getHeader":
            return {"number": hex(self.number)}
        if method == "chain_getBlockHash":
            return ("0x" + self.head.hex() if params[0] == self.number
                    else None)
        if method == "state_getStorage":
            return "0x" + struct.pack("<Q", self.millis).hex()
        if method == "state_getKeysPaged":
            prefix, count, start = params[0], params[1], params[2]
            keys = sorted("0x" + k.hex() for k in self.entries)
            keys = [k for k in keys if k.startswith(prefix) and k > start]
            return keys[:count]
        if method == "state_queryStorageAt":
            return [{"block": params[1], "changes": [
                [k, "0x" + self.entries[bytes.fromhex(k[2:])].hex()]
                for k in params[0]]}]
        raise AssertionError(method)


def _fake_entries(n, netuid=NETUID):
    value = bytes.fromhex(_SAMPLE_VALUE)
    out = {}
    for i in range(n):
        account = hashlib.sha256(b"account %d" % i).digest()
        out[commitment_prefix(netuid) + twox64(account) + account] = value
    return out


def _fake_rpc(chain, limit=1000.0):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds

    def tick():
        clock[0] += 0.01
        return clock[0]

    rpc = Rpc("https://fake.invalid", limit, post=chain.post, sleep=sleep,
              clock=tick)
    return rpc, clock


def _expect_error(label, fragment, func):
    try:
        func()
    except WitnessError as exc:
        if fragment not in str(exc):
            raise AssertionError("%s: wrong error: %s" % (label, exc))
        return
    raise AssertionError("%s: no error raised" % label)


def selftest():
    import tempfile

    checks = []

    def ok(label, cond):
        if not cond:
            raise AssertionError("selftest failed: " + label)
        checks.append(label)

    # Hash vectors. xxh64 reference values for seed 0, and well-known
    # storage prefixes that depend on both seeds and on the >= 32 byte path.
    ok("xxh64 empty", xxh64(b"") == 0xEF46DB3751D8E999)
    ok("xxh64 a", xxh64(b"a") == 0xD24EC4F1A98C6E5B)
    ok("xxh64 abc", xxh64(b"abc") == 0x44BC2CF5AD770999)
    ok("xxh64 long", xxh64(b"Nobody inspects the spammish repetition")
       == 0xFBCEA83C8A378BF1)
    ok("twox128 System.Account",
       (twox128(b"System") + twox128(b"Account")).hex()
       == "26aa394eea5630e07c48ae0c9558cef7b99d880ec681799c0cf30e8886371da9")
    ok("twox128 Timestamp.Now", timestamp_now_key().hex()
       == "f0c365c3cf59d671eb72da0e7a4113c49f1f0515f462cdcf84e0f1d6045dfcbb")
    ok("ss58 known address", ss58(bytes.fromhex(
        "d43593c715fdd31c61141abd04a99fd6822c8558854ccde39a5684e7a56da27d"))
       == "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY")

    # Recorded sample: key shape and value decoding.
    key = bytes.fromhex(_SAMPLE_KEY)
    value = bytes.fromhex(_SAMPLE_VALUE)
    ok("sample key prefix", key.startswith(commitment_prefix(18)))
    ok("sample key account", split_key(key, commitment_prefix(18)).hex()
       == _SAMPLE_KEY[-64:])
    dec, why = decode_value(value, 9685000)
    ok("sample decodes", dec is not None and why is None)
    ok("sample block", dec["set_at_block"] == 9684600 and dec["deposit"] == 0)
    ok("sample fields", [f["type"] for f in dec["fields"]] == ["Raw", "Raw"]
       and all(len(f["hex"]) == 256 for f in dec["fields"]))
    ok("sample payload", dec["fields"][0]["hex"] == _SAMPLE_VALUE[28:284]
       and dec["fields"][1]["hex"] == _SAMPLE_VALUE[-256:])
    ok("trailing byte rejected", decode_value(value + b"\x00", 9685000)[0]
       is None)
    ok("short value rejected", decode_value(value[:-1], 9685000)[0] is None)
    ok("future block rejected", decode_value(value, 9684599)[0] is None)
    ok("unknown tag rejected",
       decode_value(bytes(12) + b"\x04\xff", 10)[0] is None)
    head = bytes(8) + struct.pack("<I", 7)
    dec, _ = decode_value(head + b"\x14" + b"\x00" + b"\x06hello"
                          + b"\x83" + bytes(32)
                          + b"\x88" + b"\x01\x02" + bytes(128)
                          + b"\x86" + b"\x08\xaa\xbb"
                          + struct.pack("<Q", 99), 7)
    ok("all field kinds", dec is not None and [f["type"] for f in dec["fields"]]
       == ["None", "Raw", "Sha256", "BigRaw", "TimelockEncrypted"])
    ok("printable text", dec["fields"][1].get("text") == "hello")
    ok("two-byte compact", len(dec["fields"][3]["hex"]) == 256)
    ok("reveal round", dec["fields"][4]["reveal_round"] == 99)
    bad_key = bytearray(key)
    bad_key[40] ^= 1
    _expect_error("bad key hash", "does not match",
                  lambda: split_key(bytes(bad_key), commitment_prefix(18)))
    _expect_error("short key", "expected 74",
                  lambda: split_key(key[:-1], commitment_prefix(18)))
    checks.append("key shape checks")

    # Happy path on the fake node, with pagination over several pages.
    chain = _FakeChain(_fake_entries(23))
    rpc, _ = _fake_rpc(chain)
    snap = take_snapshot(rpc, page_size=7)
    ok("fake snapshot count", snap["entry_count"] == 23
       and snap["undecoded_count"] == 0)
    ok("fake pagination", chain.calls.count("state_getKeysPaged") == 10)
    ok("fake time", snap["chain_time_utc"] == "2026-12-10T00:00:00.000Z")
    ok("no 0x in snapshot", b"0x" not in snapshot_bytes(snap))
    with tempfile.TemporaryDirectory() as tmp:
        line = write_snapshot(snap, tmp)
        with open(os.path.join(tmp, line["file"]), "rb") as fh:
            data = fh.read()
        ok("index sha256", hashlib.sha256(data).hexdigest() == line["sha256"])
        ok("snapshot round trip", json.loads(data) == snap)
        ok("file name", line["file"] == "block-0009685000.json")
        _expect_error("same block twice", "already in the index",
                      lambda: write_snapshot(snap, tmp))
        with open(os.path.join(tmp, "index.jsonl"), "rb") as fh:
            ok("one index line", len(fh.read().splitlines()) == 1)
    checks.append("duplicate block refused")

    # Cross-check: match, mismatch, unavailable.
    other = _FakeChain(_fake_entries(23))
    snap = take_snapshot(_fake_rpc(_FakeChain(_fake_entries(23)))[0],
                         cross_rpc=_fake_rpc(other)[0],
                         cross_url="https://second.invalid")
    ok("crosscheck match", snap["crosscheck"]["status"] == "match"
       and snap["crosscheck"]["entry_count"] == 23)
    _expect_error("crosscheck mismatch", "crosscheck mismatch",
                  lambda: take_snapshot(
                      _fake_rpc(_FakeChain(_fake_entries(23)))[0],
                      cross_rpc=_fake_rpc(_FakeChain(_fake_entries(22)))[0],
                      cross_url="https://second.invalid"))
    down = _FakeChain({})
    down.script = [OSError("refused")] * (MAX_ATTEMPTS * CROSS_ROUNDS)
    snap = take_snapshot(_fake_rpc(_FakeChain(_fake_entries(23)))[0],
                         cross_rpc=_fake_rpc(down)[0],
                         cross_url="https://second.invalid")
    ok("crosscheck unavailable",
       snap["crosscheck"]["status"] == "unavailable"
       and snap["crosscheck"]["detail"] == "network")
    checks.append("crosscheck mismatch fails")
    ok("crosscheck values digest", snap["values_sha256"]
       == values_digest(_fake_entries(23)))

    def cross_run(change, primary=None):
        second = _FakeChain(_fake_entries(23))
        change(second)
        return take_snapshot(
            _fake_rpc(primary or _FakeChain(_fake_entries(23)))[0],
            cross_rpc=_fake_rpc(second)[0],
            cross_url="https://second.invalid")

    snap = cross_run(lambda c: None)
    ok("crosscheck compares values", snap["crosscheck"]["values_sha256"]
       == snap["values_sha256"] and snap["crosscheck"]["status"] == "match")

    def other_value(chain):
        first = sorted(chain.entries)[0]
        chain.entries[first] = chain.entries[first][:-1] + b"\x00"
    _expect_error("crosscheck value differs", "different value for 1 of 23",
                  lambda: cross_run(other_value))
    checks.append("crosscheck value mismatch fails")

    def other_block(chain):
        chain.hooks["chain_getBlockHash"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1, "result": "0x" + "11" * 32}
    _expect_error("crosscheck block differs", "another hash for block",
                  lambda: cross_run(other_block))
    checks.append("crosscheck block hash mismatch fails")

    # Node error text never reaches a data file or a log line. The prefixed
    # hash is built here so that this source holds none.
    marker = "0x" + "ab" * 32
    node_error = {"jsonrpc": "2.0", "id": 1, "error": {
        "code": 4001, "message": "State already discarded for " + marker}}

    def cross_errors(chain):
        chain.hooks["state_queryStorageAt"] = lambda n, p: node_error
    snap = cross_run(cross_errors)
    ok("crosscheck error is a category",
       snap["crosscheck"] == {"host": "second.invalid",
                              "status": "unavailable", "detail": "rpc_error"})
    ok("no 0x in snapshot on the unavailable path",
       b"0x" not in snapshot_bytes(snap))

    def cross_error_once(chain):
        chain.hooks["state_queryStorageAt"] = lambda n, p: (
            node_error if n == 1 else None)
    ok("crosscheck retried once",
       cross_run(cross_error_once)["crosscheck"]["status"] == "match")

    def cross_slow(chain):
        chain.script = [(429, {"Retry-After": "50"}, b"")] * 3
    second = _FakeChain(_fake_entries(23))
    cross_slow(second)
    snap = take_snapshot(_fake_rpc(_FakeChain(_fake_entries(23)))[0],
                         cross_rpc=_fake_rpc(second, 30.0)[0],
                         cross_url="https://second.invalid")
    ok("crosscheck time limit is recorded, not fatal",
       snap["crosscheck"]["detail"] == "time_limit")
    ok("clean_text", clean_text("a" + marker + "\n0X1 00xx") == "a0_"
       + "ab" * 32 + "?0_1 00_x" and len(clean_text("y" * 999)) == 400)
    ok("error text is cleaned", "0x" not in str(WitnessError(marker)))
    text_value = (bytes(8) + struct.pack("<I", 7) + b"\x08"
                  + bytes([67]) + marker.encode() + b"\x03hi")
    dec, _ = decode_value(text_value, 7)
    ok("prefixed text payload kept as hex only",
       "text" not in dec["fields"][0] and dec["fields"][1]["text"] == "hi"
       and dec["fields"][0]["hex"] == marker.encode().hex())

    # Failure paths.
    def failing(setup, fragment, label, limit=1000.0, entries=23):
        chain = _FakeChain(_fake_entries(entries))
        setup(chain)
        rpc, _ = _fake_rpc(chain, limit)
        _expect_error(label, fragment, lambda: take_snapshot(rpc))
        checks.append(label)

    failing(lambda c: c.script.extend([OSError("down")] * MAX_ATTEMPTS),
            "chain_getFinalizedHead failed after", "head unreadable")
    failing(lambda c: c.script.extend([(503, {}, b"busy")] * MAX_ATTEMPTS),
            "HTTP 503", "server errors exhaust retries")
    failing(lambda c: c.script.append((403, {}, b"denied")),
            "HTTP 403", "client error is immediate")
    failing(lambda c: c.script.append((200, {}, b"<html>")),
            "not JSON", "non-JSON body")
    failing(lambda c: None, "zero entries", "zero entries", entries=0)
    failing(lambda c: c.hooks.update(state_getKeysPaged=lambda n, p: (
        {"jsonrpc": "2.0", "id": 1,
         "error": {"code": -32000, "message": "state pruned"}}
        if n == 2 else None)),
        "RPC error", "RPC error in the middle of pagination")
    failing(lambda c: c.hooks.update(state_getKeysPaged=lambda n, p: (
        {"jsonrpc": "2.0", "id": 1} if n == 1 else None)),
        "no result", "response without result")

    def drop_one(chain):
        def hook(n, params):
            if n == 3:
                chain.entries.pop(sorted(chain.entries)[0])
        chain.hooks["state_getKeysPaged"] = hook
    failing(drop_one, "second read", "second read disagrees")

    def null_value(chain):
        chain.hooks["state_queryStorageAt"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1, "result": [{"block": p[1], "changes": [
                [k, None] for k in p[0]]}]}
    failing(null_value, "no value for key", "missing value")

    def other_block_values(chain):
        chain.hooks["state_queryStorageAt"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1,
            "result": [{"block": "0x" + "11" * 32, "changes": [
                [k, "0x" + chain.entries[bytes.fromhex(k[2:])].hex()]
                for k in p[0]]}]}
    failing(other_block_values, "another block than the one requested",
            "values for another block")

    def extra_value(chain):
        spare = sorted(_fake_entries(24).items())
        spare = [kv for kv in spare if kv[0] not in chain.entries][0]
        chain.hooks["state_queryStorageAt"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1,
            "result": [{"block": p[1], "changes": [
                [k, "0x" + chain.entries[bytes.fromhex(k[2:])].hex()]
                for k in p[0]] + [["0x" + spare[0].hex(),
                                   "0x" + spare[1].hex()]]}]}
    failing(extra_value, "1 unrequested keys", "unrequested key returned")

    def wrong_number(chain):
        chain.hooks["chain_getBlockHash"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1, "result": "0x" + "22" * 32}
    failing(wrong_number, "not the finalized head by number",
            "block number does not map to the head")

    def short_values(chain):
        chain.hooks["state_queryStorageAt"] = lambda n, p: {
            "jsonrpc": "2.0", "id": 1,
            "result": [{"block": p[1], "changes": []}]}
    failing(short_values, "values returned for 0 of 23", "values withheld")

    def foreign_key(chain):
        account = bytes(32)
        chain.hooks["state_getKeysPaged"] = lambda n, p: (
            {"jsonrpc": "2.0", "id": 1, "result": [
                "0x" + (commitment_prefix(18) + bytes(8) + account).hex()]}
            if n == 1 else None)
    failing(foreign_key, "does not match its account", "malformed key")
    failing(lambda c: c.script.extend([(429, {"Retry-After": "50"}, b"")] * 3),
            "time limit", "time limit while rate limited", limit=100.0)

    # Retry then success: 429 with Retry-After, then a network error.
    chain = _FakeChain(_fake_entries(5))
    chain.script = [(429, {"retry-after": "7"}, b""), OSError("reset"),
                    http.client.IncompleteRead(b"")]
    rpc, clock = _fake_rpc(chain)
    snap = take_snapshot(rpc)
    ok("retry then success", snap["entry_count"] == 5 and rpc.requests == 12)
    ok("retry-after honoured", clock[0] >= 7 + 4)

    # A failed run writes nothing.
    with tempfile.TemporaryDirectory() as tmp:
        code = run(["--out", tmp, "--no-crosscheck"],
                   make_rpc=lambda url, deadline: _fake_rpc(_FakeChain({}))[0],
                   log=lambda *a: None)
        ok("failed run exit code", code == 1)
        ok("failed run leaves no file", os.listdir(tmp) == [])
        code = run(["--out", tmp, "--no-crosscheck"],
                   make_rpc=lambda url, deadline: _fake_rpc(
                       _FakeChain(_fake_entries(4)))[0],
                   log=lambda *a: None)
        ok("good run exit code", code == 0)
        ok("good run files", sorted(os.listdir(tmp))
           == ["block-0009685000.json", "index.jsonl"])
        with open(os.path.join(tmp, "index.jsonl"), "rb") as fh:
            line = json.loads(fh.read())
        ok("index line carries undecoded and crosscheck",
           line["undecoded"] == 0 and line["crosscheck"] == "off")
        ok("decoded snapshot passes the check", check_decoded(
            os.path.join(tmp, line["file"]), log=lambda *a: None) == 0)

    # A primary-side node error is logged without the prefixed hash.
    with tempfile.TemporaryDirectory() as tmp:
        chain = _FakeChain(_fake_entries(4))
        chain.hooks["chain_getHeader"] = lambda n, p: node_error
        lines = []
        code = run(["--out", tmp, "--no-crosscheck"],
                   make_rpc=lambda url, deadline: _fake_rpc(chain)[0],
                   log=lines.append)
        ok("node error fails the run", code == 1 and os.listdir(tmp) == [])
        ok("no 0x in the failure log", len(lines) == 1
           and "0x" not in lines[0] and "State already discarded" in lines[0])
        chain = _FakeChain(_fake_entries(4))
        chain.script = [(403, {}, ("denied " + marker).encode())]
        lines = []
        run(["--out", tmp, "--no-crosscheck"],
            make_rpc=lambda url, deadline: _fake_rpc(chain)[0],
            log=lines.append)
        ok("no 0x in the log for an echoed body", len(lines) == 1
           and "0x" not in lines[0] and "HTTP 403" in lines[0])

    # Undecodable values: the snapshot is still written (it cannot be read
    # again later), the index says so, and the later check is red.
    with tempfile.TemporaryDirectory() as tmp:
        garbage = {k: b"\xff" * 40 for k in _fake_entries(4)}
        out_file = os.path.join(tmp, "step-output")
        lines = []
        code = run(["--out", tmp, "--no-crosscheck",
                    "--github-output", out_file],
                   make_rpc=lambda url, deadline: _fake_rpc(
                       _FakeChain(garbage))[0],
                   log=lines.append)
        ok("undecodable snapshot is still written", code == 0
           and "block-0009685000.json" in os.listdir(tmp))
        with open(os.path.join(tmp, "index.jsonl"), "rb") as fh:
            ok("index line counts undecoded",
               json.loads(fh.read())["undecoded"] == 4)
        with open(out_file, "rb") as fh:
            ok("step output names the file",
               fh.read() == b"file=block-0009685000.json\n")
        lines = []
        ok("undecodable snapshot fails the check", check_decoded(
            os.path.join(tmp, "block-0009685000.json"),
            log=lines.append) == 1)
        ok("check prints an error annotation", any(
            l.startswith("::error::") and "4 of 4" in l for l in lines)
           and any(l.startswith("::warning::") for l in lines))
        ok("check fails on a missing file", check_decoded(
            os.path.join(tmp, "absent.json"), log=lambda *a: None) == 1)
        ok("check via the command line", run(
            ["--check-decoded", os.path.join(tmp, "block-0009685000.json")],
            log=lambda *a: None) == 1)

    print("selftest ok: %d checks" % len(checks))
    return 0


# ------------------------------------------------------------------- main

def run(argv, make_rpc=None, log=print):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--out", default="data/commitments")
    ap.add_argument("--netuid", type=int, default=NETUID)
    ap.add_argument("--rpc", default=RPC_URL)
    ap.add_argument("--crosscheck-url", default=CROSSCHECK_URL)
    ap.add_argument("--no-crosscheck", action="store_true")
    ap.add_argument("--page-size", type=int, default=PAGE_SIZE)
    ap.add_argument("--time-limit", type=float, default=TIME_LIMIT_S)
    ap.add_argument("--github-output", default=None,
                    help="file to which file=<snapshot name> is appended")
    ap.add_argument("--check-decoded", metavar="SNAPSHOT", default=None,
                    help="exit 1 if this snapshot has undecoded entries")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if args.check_decoded:
        return check_decoded(args.check_decoded, log)

    deadline = time.monotonic() + args.time_limit
    if make_rpc is None:
        def make_rpc(url, deadline):
            return Rpc(url, deadline)
    try:
        rpc = make_rpc(args.rpc, deadline)
        cross = None
        if not args.no_crosscheck:
            cross = make_rpc(args.crosscheck_url, deadline)
            cross.max_attempts = 2
        snap = take_snapshot(rpc, args.netuid, cross, args.crosscheck_url,
                             args.page_size)
        line = write_snapshot(snap, args.out)
    except WitnessError as exc:
        log("WITNESS FAILED: %s" % clean_text(exc))
        return 1
    if args.github_output:
        with open(args.github_output, "ab") as fh:
            fh.write(("file=%s\n" % line["file"]).encode("ascii"))
    log("block %d  time %s  entries %d  undecoded %d  crosscheck %s"
        % (snap["block_number"], snap["chain_time_utc"], snap["entry_count"],
           snap["undecoded_count"],
           (snap["crosscheck"] or {}).get("status", "off")))
    log("wrote %s sha256 %s" % (line["file"], line["sha256"]))
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
