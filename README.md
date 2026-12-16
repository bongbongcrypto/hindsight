# Hindsight

How SN18 Zeus temperature forecasts held up, place by place, against the
weather that happened (ERA5) and against the free ECMWF IFS forecast. The
hash printed in each scored forecast file is checked against the hash its
miner committed on chain, and for a sample of runs the values are rehashed
with the Zeus recipe to see whether they reproduce it.

**Live page: <https://bongbongcrypto.github.io/hindsight/>**

**Demo video (synthetic voice, captions): <https://bongbongcrypto.github.io/hindsight/video/hindsight-demo.mp4>**

Built for the 2026 Bittensor Global Hackathon, Track 3 (Build with Bittensor
Subnets). All code here was written for this entry; the first commit is
2026-12-09 UTC. Subnets used: SN18 Zeus (the forecasts, and the miners' hash
commitments on chain) and SN19 (the public RPC through which a recurring
job records those commitments; the snapshots land at irregular times, not
every hour).

## Run it

- Page: serve the repository root with any static file server, for example
  `python -m http.server 8000`, and open <http://localhost:8000/>. There is
  no build step and no library.
- Tests: `python -m unittest discover -s tests` (Python 3.12, standard
  library only; the five tests that need h5py, numpy and blosc2 are skipped
  without them and run in the workflows).
- Data: the GitHub Actions workflows refresh `data/`: `score-runs.yml`
  downloads, scores and commits Zeus runs, `hash-batch.yml` and
  `hash-matrix.yml` recompute file hashes, and `commitment-witness.yml`
  records the commitments. Their Python dependencies are pinned in
  `pipeline/requirements.txt`.
- Demo video: `video.yml` (manual) records the live page and this
  repository on GitHub's runner from `video/script.json`, and uploads the
  mp4 with its captions as an artifact; the current take is committed as
  `video/hindsight-demo.mp4`. Every number it speaks is read from
  `data/` and checked against the text of the page each shot captured; the
  voice is synthetic. Its checker's tests: `python3 -I -m unittest discover
  -s video`.

## Licence

Code: MIT, see `LICENSE`. The files in `data/` keep the licences of their
sources (Zeus forecasts CC BY-SA 4.0, Open-Meteo CC BY 4.0, ERA5 Copernicus,
ECMWF IFS CC BY 4.0); see "Sources, licences and attribution" in
`data/README.md`.

## Page

`index.html` at the repository root, with `site/style.css`, `site/charts.js`
and `site/app.js`, is a static page: pick one of the 42 places and see how SN18
Zeus 2 m temperature forecasts held up against ERA5 and against ECMWF IFS by
lead day, an hourly chart per run, and the on-chain commitment ledger, plus an
overview of all places, the commitment witness and the sources. Aggregates
(headline, map, all-places table, checked-run counts) come from
`data/overview.json`, which `pipeline/overview.py` builds with the standard
library from the score, points and observed files and the workflows rebuild;
everything else is computed in the browser from the JSON files in `data/`.
There are no libraries and no front-end build step. The visual rules are in `DESIGN.md`.

What the page shows (all numbers computed from the JSON):

- The first screen holds, in this order: the title; one generated sentence
  with the lead-day-1 result over all places for the chosen sample (the
  gap with each model's offset removed, always followed by lead hour 0 on
  the same measure, and worded as "the runs do not show which model is closer" when the interval includes 0); a
  scope line (set, runs, dates, places, and that ERA5 is a reanalysis that Zeus is
  trained on); three figures with their 90% bootstrap intervals (for the
  recent set the day-1 and lead-hour-0 gaps after removing each model's
  hour-of-day offset, then the raw day-1 gap; for the seasonal set the same
  three with a constant offset removed instead); one note on the gap sign and
  on the start-date resampling check; a hash line (what the printed hash
  equals on chain and how many scored runs and spot checks the Zeus recipe
  reproduces, always with the caveat that this goes together with dates and
  miner keys and that the cause is not established); and a commitments line
  that reads the subnet 19 snapshot fields of `overview.json` when they are
  there. Beside the chart are the place select and the sample buttons, and
  the chosen place's error by lead day for Zeus and ECMWF IFS. The default
  sample is the recent set. The statistical notes (the full sentence, the
  raw lead-hour-0 gap, the other set, the reproduced-runs-only figures) sit
  in a collapsed block under the chart, and the longer notes in "Numbers in
  full" further down. Every number is computed from the JSON files.
- The 90% intervals resample whole runs. For a set where runs share start
  dates, the summary also holds an interval that resamples start dates
  (`ci90.by_start_date`, counted exactly up to 8 dates, seeded resamples
  beyond), shown on the page as a check;
  and `reproduced_only` holds the day 1 and lead hour 0 gaps restricted to the
  runs the Zeus recipe reproduces.
- The place panel follows, then "Can anyone check these files?": one row per
  miner key, each with one mark per checked run on a shared time axis from June
  to December (broken at the start of the recent set so each of its runs has
  its own mark), filled where the Zeus
  team's published verification recipe reproduces the hash printed in the
  file and
  hollow where it does not, with a last row for whether the header hash
  equals the chain commitment. The sentence above it is generated from
  `data/overview.json` and the per-run rows: it names the first run that does
  not reproduce, then says which miner keys reproduce every checked run from
  there, which none, and where a key changes (per-key counts are in
  `reproduction_summary.by_miner` of `data/overview.json`). These are
  sampled runs; the cause is not established. The page generates
  the float16 sentence from the per-run measurement in `data/overview.json`
  (`float16_inexact_values`, from `grid_and_units` in `runs.json`, counted
  over the whole stored array): every stored value is exactly a float16 value
  in the failing runs and the reproducing runs recorded in `runs.json`; the
  spot checks are not measured. A commitment to a hash of the
  uncompressed float16 values, or publication of the committed bytes, would
  make every file checkable.
- A sample selector: the recent set (default), the seasonal set, or both. The
  two sets are never pooled; "both" shows them one after the other, each with
  its own run count, offsets and intervals.
- Map dots coloured by the lead-day-1 result (accent circle: Zeus closer; grey
  diamond: IFS closer; hollow circle: interval includes 0; hollow square: the
  two sets differ). A text list of the same result sits under the map. The
  counts are counts of places, not wins; the map note says how many places
  would exclude 0 by chance, and where removing the offset raises Zeus's or IFS's
  error (described, not explained).
- The map and the all-places table read `data/overview.json` (built by
  `pipeline/overview.py`); the per-place score files are read only for the
  chosen place, so the first load makes about ten JSON requests.
- Lead-day tables for every lead day reached by at least 3 runs (up to 15),
  with the debiased gap and its interval, raw and debiased MAE, and "Zeus
  closer" shares stated with their hours. The debiased view is the hour-of-day
  offset for the recent set and a constant offset for the seasonal set (the
  hour-of-day variant needs runs at all hours). Lead hour 0 is a raw figure per
  place; it has no out-of-sample offset or interval at place level.
- The hourly chart shades the scored window (hours with ERA5) and says why
  scoring stops before day 15: ERA5 reaches Open-Meteo about 5 to 6 days late.
- "Numbers in full" states how many scored runs had their commitment read
  through a subnet 19 snapshot and how many from the archive node. The hash sentences are computed per set from
  `runs.json` and `data/overview.json`: the counts are given per set
  (`by_set` in `data/overview.json`) and per miner key, so no single "0 of N"
  is claimed.
- The limits are a disclosure whose summary states the three main limits.

View it locally from the repository root:

```
python -m http.server 8871
```

then open `http://127.0.0.1:8871/` (a place can be linked with
`?place=sydney`, a sample with `&sample=recent` or `&sample=seasonal`, a run
with `&run=2026120112`). Opening `index.html` as a file
does not work because the page loads the data with `fetch()`.

## Commitment witness

Miners on Bittensor subnet 18 put hash commitments for their weather
forecasts on chain. The chain keeps only the latest commitment per miner, and
the keyless RPC used here serves state for roughly the last 100 blocks only,
so an older commitment cannot be read back later through it. This repository
therefore records them as they stand, on a schedule.

**What is recorded.** Miners usually commit shortly after 00, 06, 12 and 18
UTC, and each commitment is overwritten by the next one. A GitHub
Actions job
(`.github/workflows/commitment-witness.yml`) is meant to run every hour
except the commit hour (minute 17 of hours 01-05, 07-11, 13-17 and 19-23 UTC),
but GitHub drops most scheduled runs, so the snapshots land when an external
task dispatches the workflow, at irregular times; a commitment cycle that no
snapshot falls into is lost. The job runs `witness/witness.py`, which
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
- The witness alone says nothing about whether a published forecast file
  matches a commitment, or about forecast quality; the scoring pipeline
  below covers both (and its hash check is limited, see there). The meaning
  of the payload bytes is defined by the subnet, not decoded here.
- GitHub may delay or skip scheduled runs, so the spacing is not exact.

**Run it.** Python 3 standard library only.

```
python3 -I witness/witness.py --selftest
python3 -I -m unittest discover -s tests
python3 -I witness/witness.py --out some/empty/dir
```

## Scoring pipeline

`pipeline/pipeline.py` turns the public Zeus (subnet 18) forecast files into
per-place scores. The workflow `score-runs` runs it on
`workflow_dispatch` (inputs `max_runs`, `runs` and `run_set`). It has no GitHub
schedule; an external task dispatches it once a day. Method, units,
time alignment and limits are in [`data/README.md`](data/README.md).

**What it does for each scored run** (the newest N published runs, or an explicit list of run ids) (2 m temperature
only so far; one 1.5 GB file at a time, deleted after reading):

- downloads the run's file from the Hugging Face dataset
  `orpheus-zeus/Zeus-API-forecasts` and checks its SHA-256 against the
  object id Hugging Face lists;
- extracts the values at the nearest 0.25 degree grid points of 42 preset
  places (`data/places.json`), reading latitude, longitude and time from the
  file;
- refuses the run if an orientation test fails (latitude flipped or longitude
  shifted by 180 degrees would be caught, see `data/README.md`);
- reads the ECMWF IFS 0.25 run with the same nominal start time (Open-Meteo
  single-runs API; ECMWF releases it hours after the Zeus commitment, so the
  baseline is not older than the Zeus forecast) and ERA5 as the observed value (Open-Meteo archive API),
  both at the same grid point;
- scores Zeus and IFS against ERA5 on the same valid hours only, by lead day,
  and also reports the error at lead hour 0 and views with each model's
  offset from ERA5 removed (a constant, and for the recent set an offset
  that depends on the hour of day), estimated from other runs without the
  scored day; most of the Zeus-IFS gap is already there at lead hour 0, see
  `data/README.md`;
- reads the on-chain commitment of the file's miner at the block named in the
  file header (a snapshot in `data/commitments/` when it holds that
  commitment, otherwise the public archive node, labelled as such) and
  compares it with the header hash. The result is `header_matches_chain`
  (or `mismatch`, or `not_verified`). It says only that the header
  attribute equals the chain, not that the published values do;
- recomputes the file hash with the recipe of the Zeus source code
  (`compress_prediction` and `prediction_hash` in the subnet repository) and
  records every attempt. The published file holds the decompressed values,
  not the miner's compressed bytes. The recompression reproduces the hash
  printed in the file for some checked runs and not for others (for the
  scored runs that hash is also read against the chain; the spot checks are
  compared with the file only). The counts (all checked runs, per
  set and per miner key) and the first run that does not reproduce are in
  `reproduction_summary` of `data/overview.json`; `summary.json` and
  `summary-seasonal.json`, `hash_check`, hold one count per set. Miner key and
  date are confounded in these runs. The runs are a sample and the cause is not
  established. For every run
  that does not reproduce, the published values are **not tied** to the
  commitment by this project (see "What the hash check proves" in
  `data/README.md`). Wider matrices were run on three runs (`data/hash-matrix/`): on 2026-12-04 06:00 UTC blosc2 4.0.0, 3.12.2 and 4.17.0 on one thread (identical bytes), latitude flipped, lead 0 dropped, and 2 and 64 threads (repeated) matched none; on 2026-10-29 00:00 UTC, 18 other single-thread settings (ZSTD levels 1 to 8, shuffle, no filter, typesize 4, LZ4, LZ4HC, BLOSCLZ, ZLIB and others) matched none; on 2026-06-18, a run that does reproduce, all three blosc2 versions reproduce it.

A run is skipped (not downloaded again) when `data/runs.json` already holds
it; scores are always rebuilt from the stored values and a fresh ERA5 read, so
re-running the job adds lead days as the observations arrive.

**What turns the job red.** The pipeline writes each run's values and record
as soon as the run has been read, and a run that fails (download error, size
or SHA-256 mismatch, failed orientation test, unexpected file layout,
unreadable weather answer) is recorded under `failures` in `data/runs.json`,
skipped, and retried by the next job; the other runs are kept. The data that
exist are committed first, then the last step decides:

- exit 5, always red: a header hash differs from the on-chain commitment
  (`commitment.status` is `mismatch`), whatever `strict_hash` says;
- exit 3, red: at least one run failed;
- exit 4, a warning: a hash recomputation did not match (input
  `strict_hash=true` turns this into a failure);
- a chain read that failed is recorded as `not_verified`, shown as a warning
  and in the job summary, and retried by the next job without a download.

A hard failure before any run could be processed (exit 2) writes nothing.
The job starts no new run after 55 minutes and `max_runs` is capped at 20,
so it ends before the 75 minute limit.

Dependencies beyond the standard library (`h5py`, `numpy`, `blosc2`) are
installed only inside Actions, from `pipeline/requirements.txt` with exact
versions and SHA-256 hashes (`pip install --require-hashes --only-binary
:all: --no-deps`; regenerate with `pipeline/pin_requirements.py`), on the
`ubuntu-24.04` runner label (the image version is logged and stored in
`runs.json` under `last_job`, not pinned) and a first-party action pinned
by commit SHA. The checkout does not leave the token in `.git/config`: it is
passed only to the step that pushes, which runs no third-party code.

**Tests.** `python3 -I -m unittest discover -s tests` runs offline: scoring
math, time alignment, missing-value rules, commitment lookup against a fake
node and a fake snapshot, and the orientation test on synthetic worlds. The
tests that build a small HDF5 file need the pinned packages and run in the
workflow before the real job (`HINDSIGHT_REQUIRE_HEAVY=1` makes a skip a
failure there).
