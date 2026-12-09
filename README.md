# Hindsight

Work in progress.

## Commitment witness

Miners on Bittensor subnet 18 put hash commitments for their weather
forecasts on chain. The chain keeps only the latest commitment per miner, and
the keyless RPC used here serves state for roughly the last 100 blocks only,
so an older commitment cannot be read back later through it. This repository
therefore records them as they stand, on a schedule.

**What is recorded.** Every 6 hours (03:37, 09:37, 15:37 and 21:37 UTC,
midway between the times miners usually commit) a GitHub Actions job
(`.github/workflows/commitment-witness.yml`) runs `witness/witness.py`, which
reads at one finalized block:

- the finalized head hash and its block number,
- the on-chain time (`Timestamp.Now`) at that block,
- every entry of `Commitments.CommitmentOf` for netuid 18.

Each run writes `data/commitments/block-<number>.json` with the block number
and hash, the chain time in UTC, the RPC host, and for each entry the full
storage key, the account public key (hex and SS58), the raw value, and the
decoded fields: the block at which the commitment was set and each payload
field as hex (and as text when printable). The raw value is always kept, and
an entry is marked decoded only when its bytes are consumed exactly. One line
per run is appended to `data/commitments/index.jsonl`: block, time, entry
count, file name and the SHA-256 of the snapshot file. Hex strings in the
data files carry no `0x` prefix.

**From where.** The subnet 19 keyless JSON-RPC endpoint
`https://rpc.blockmachine.io`. As a cross-check the key set at the same block
hash is also read from `https://archive.chain.opentensor.ai`; the result is
stored in the snapshot under `crosscheck`. There is no fallback to another
host.

**When a run fails.** The job exits non-zero and commits nothing if the head
cannot be read, if any RPC call returns an error, if netuid 18 has zero
entries, if a second read of the keys at the same block differs from the
first, if a key does not have the expected shape or a value is missing, if
the cross-check node returns a different key set, or if the overall time
limit is reached. A missed run leaves a gap; it is never filled in afterwards.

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
