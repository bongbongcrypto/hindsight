# Hindsight

Work in progress.

## Commitment witness

Miners on Bittensor subnet 18 put hash commitments for their weather
forecasts on chain. The chain keeps only the latest commitment per miner, and
the keyless RPC used here serves state for roughly the last 100 blocks only,
so an older commitment cannot be read back later through it. This repository
therefore records them as they stand, on a schedule.

**What is recorded.** Miners usually commit shortly after 00, 06, 12 and 18
UTC, and each commitment is overwritten by the next one. Every hour
except the commit hour (minute 17 of hours 01-05, 07-11, 13-17 and 19-23 UTC;
GitHub skipped most runs of an earlier twice-per-cycle schedule) a GitHub
Actions job
(`.github/workflows/commitment-witness.yml`) runs `witness/witness.py`, which
reads at one finalized block:

- the finalized head hash and its block number,
- the on-chain time (`Timestamp.Now`) at that block,
- every entry of `Commitments.CommitmentOf` for netuid 18.

Each run writes `data/commitments/block-<number>.json` with the block number
and hash, the chain time in UTC, the RPC host, and for each entry the full
storage key, the account public key (hex and SS58), the raw value, and the
decoded fields: the block at which the commitment was set and each payload
field as hex (and as text when it is printable and holds no `0x`). The raw
value is always kept, and an entry is marked decoded only when its bytes are
consumed exactly. The snapshot also carries `values_sha256`, a digest over
every key and value. One line per run is appended to
`data/commitments/index.jsonl`: block, time, entry count, file name and the
SHA-256 of the snapshot file, and from schema 2 on the number of undecoded
entries and the cross-check status. Hex strings in the data files carry no
`0x` prefix, and error text from a node is never written to them: a failed
cross-check is stored as a fixed category such as `rpc_error` or
`time_limit`.

**From where.** The subnet 19 keyless JSON-RPC endpoint
`https://rpc.blockmachine.io`. As a cross-check, the hash of the same block
number, the key set and every value at the same block hash are also read from
`https://archive.chain.opentensor.ai` and compared; the result is stored in
the snapshot under `crosscheck`, with that host's own key and value digests.
There is no fallback to another host. Snapshots with schema 1 compared the
key set only.

**When a run fails.** The job exits non-zero and commits nothing if the head
cannot be read, if any call to the primary host returns an error, if the
block number does not map back to the head hash, if netuid 18 has zero
entries, if a second read of the keys at the same block differs from the
first, if a key does not have the expected shape, if a value is missing or
the values come back for another block or with unrequested keys, if the
cross-check node reports a different block hash, key set or value, or if the
overall time limit is reached while reading the primary host. A missed run
leaves a gap; it is never filled in afterwards.

Two cases are different. If the cross-check node is unreachable, slow or
answers with an error (after one retry), the snapshot is still committed
with `crosscheck.status` set to `unavailable`; the index line shows it and
the run prints a warning, so such a snapshot has no second-node
confirmation. If a value does not decode, the snapshot is also still
committed, because the raw bytes cannot be read again later, and the run
then ends red; the index line counts the undecoded entries.

**Storage layout.** `CommitmentOf` is a double map keyed by netuid (u16
little-endian, Identity hasher) and account id (Twox64Concat), as declared in
the runtime metadata and the pallet source. The witness checks on every run
that each key is 74 bytes and that the 8 hash bytes match the account.

**What it does not prove.**

- It shows what the chain state was at the sampled blocks, as reported by the
  RPC hosts above. It does not verify state proofs or finality itself.
- A miner may commit and overwrite between two samples; such a commitment is
  not seen. The set-at block inside each value comes from the chain, not from
  this repository.
- Commit times in this repository are GitHub's, not a trusted timestamp. The
  recorded block hash is what ties a snapshot to the chain; anyone with an
  archive node can re-read the same block and compare.
- It says nothing yet about whether a published forecast file matches a
  commitment, or about forecast quality. The meaning of the payload bytes is
  defined by the subnet, not decoded here.
- GitHub may delay or skip scheduled runs, so the spacing is not exact.

**Run it.** Python 3 standard library only.

```
python3 -I witness/witness.py --selftest
python3 -I -m unittest discover -s tests
python3 -I witness/witness.py --out some/empty/dir
```
