# Data files

Everything here is produced by `pipeline/pipeline.py` (workflow
`score-runs`) from public sources. Nothing is interpolated or filled in: a
value that is missing stays missing and is counted as missing.

## Files

| Path | Content |
|---|---|
| `places.json` | 42 preset places on all continents: name, country, latitude and longitude of the place, and the nearest 0.25 degree grid point that is actually read. |
| `runs.json` | One record per Zeus model run (see below), plus `failures` (runs that failed in the last job) and `last_job` (runner image version, Python version, runs not started for lack of time). |
| `points/<run>.json` | Per run and place: the Zeus values (361 hourly values, degC) and the ECMWF IFS values for the same hours. These are the only Zeus values kept; the 1.5 GB files are deleted after reading. |
| `observed/<place>.json` | ERA5 hourly 2 m temperature (degC) at the grid point, as served by Open-Meteo. Missing hours are `null`. |
| `scores/<place>.json` | Per run and lead day and aggregated by lead day: Zeus mean, IFS mean, observed mean, mean absolute error of both, number of hours, the number of hours in which each was closer, debiased errors (three variants) and 90 % intervals (`ci90`). Schema 2. |
| `summary.json` | The same aggregate over all places, with the number of runs behind each lead day, the error at lead hour 0 and over lead hours 0 to 5, debiased errors, a common-run-set view, `bootstrap` (method) and `hash_check`. Schema 2. This is the `recent` set. |
| `summary-seasonal.json`, `scores-seasonal/` | The same files for the `seasonal` set: the 00 UTC run of every 7th day, 2026-06-18 to 2026-11-26. Lead days 1 to 15 can be scored. Each run record in `runs.json` has `set` (`recent` or `seasonal`; records without it are `recent`). |
| `commitments/` | On-chain commitment snapshots recorded through SN19 (see the main README). |

## Method

1. **Run list.** The newest N run folders of `2m_temperature` in the Hugging
   Face dataset `orpheus-zeus/Zeus-API-forecasts` (four runs a day, published
   about 7 days after the run). Each folder must hold exactly one `.nc` file.
2. **One file at a time.** The file is downloaded, its SHA-256 is compared
   with the object id listed by Hugging Face, the values at the preset grid
   points are extracted, the hash recipe is run, and the file is deleted.
3. **Grid and units.** The latitude, longitude and time axes are read from the
   file, never assumed; the file is 361 hours x 721 latitudes x 1440
   longitudes, 0.25 degree spacing. The file has no units attribute, so the
   unit is inferred from the values (median above 150 means kelvin) and
   converted to degC; the inferred unit is stored per run in `runs.json`.
4. **Orientation test (a run is rejected if it fails).** For the first 48
   hours the Zeus value at each place is compared with the IFS value at the
   same hour, and also the value at the latitude-mirrored point and at the
   point 180 degrees of longitude away. The true point must agree clearly
   better than both controls, a tropical place must be much warmer than a
   polar one, and the warmest hour of the day must follow local solar time.
   Flipped latitude or a 180 degree longitude shift fails this test.
5. **Run selection.** The job scores the newest N runs (set `recent`) and,
   optionally, an explicit list of run ids (set `recent` or `seasonal`). The
   two sets are never pooled: each has its own summary, its own offsets and
   its own intervals.
5b. **Truth ("observed").** Open-Meteo archive API, `models=era5`, requested at
   the grid point (`cell_selection=nearest`) with `elevation=nan`, which turns
   off Open-Meteo's elevation downscaling so that the value is the grid-cell
   value like the forecasts. ERA5 reaches Open-Meteo with a delay of about
   5 to 6 days (last non-missing hour for the newest data: see `runs.json`,
   field `last_observed_hour_utc`). Preliminary ERA5 values (ERA5T) can be
   revised later; re-running the job refreshes them.
6. **Baseline.** ECMWF IFS 0.25 degree, the run with the same nominal start
   time as the Zeus run (the IFS run is released hours after the Zeus
   commitment, which favours IFS, not Zeus), from the Open-Meteo single-runs API (`models=ecmwf_ifs025`,
   `run=`), same grid point, same `elevation=nan`. Hours Open-Meteo does not
   deliver are `null`. IFS is stored at 1 to 6 hour steps and Open-Meteo
   serves hourly values, so later lead times may be interpolated by
   Open-Meteo; this was not verified here (pooled errors for lead hours 0
   to 107 split by lead hour modulo 3 differ by at most 0.015 degC for Zeus
   and 0.007 for IFS, so there is no visible effect in the current window). 06
   and 18 UTC IFS runs end earlier than 15 days.
7. **Alignment.** All times are UTC. A forecast value is valid at
   `model start + lead hour`. Zeus, IFS and the observation are joined on the
   exact valid-time string (`YYYY-MM-DDTHH:MM`). An hour is scored only when
   all three values exist.
8. **Lead day.** Lead day 1 is lead hours 0 to 23, day 2 is 24 to 47, and so
   on. Hour 360 (the 361st value) falls in lead day 16 and has one hour.
   Only lead days whose hours already have an observation appear.
9. **Errors.** Absolute error = |forecast - observed| per hour; the reported
   MAE is the mean of the hourly absolute errors, pooled over hours (not the
   error of a daily mean). "Zeus closer" counts hours with a strictly smaller
   absolute error than IFS; exact ties are counted separately in
   `tie_hours`.
10. **Offset and lead 0.** Both models are compared with ERA5 at lead hour 0
    and over lead hours 0 to 5 (`lead_hour_0`, `lead_hours_early` in
    `summary.json`). The debiased errors subtract an offset that is estimated
    from lead hours 0 to 5 (the "early" window) and applied to the whole run:
    - `*_mae_debiased_c`: **leave one run out.** For each place, model and
      scored run, one constant is estimated from the signed errors of all
      OTHER runs of the set and subtracted from the scored run, so the
      run being scored never takes part in its own correction. With one
      run in a set there is nothing to estimate and the field is `null`.
    - `*_mae_debiased_diurnal_c`: the same, but the offset depends on the
      valid hour of day: `c0 + c1 cos(2 pi h/24) + c2 sin(2 pi h/24)` fitted
      by least squares to the other runs' early errors (h = valid UTC hour).
      It is `null` unless the other runs' early errors cover at least 12
      distinct valid hours of the day: four runs a day cover all 24, the
      seasonal set (00 UTC runs only) covers 6, so it has no diurnal variant.
    - `*_mae_debiased_insample_c`: the earlier estimate, one constant per
      place and model from all runs including the scored one. Kept for
      comparison only; it is optimistic because the early hours it was
      fitted on are scored again.
    Diurnal findings (recent set, lead days 1 to 4, offset from the other
    runs): constant offset gives Zeus 0.692 / IFS 0.975, the diurnal offset
    0.688 / 0.882, no offset 0.727 / 1.118. The IFS-minus-Zeus gap
    is 0.39 raw, 0.28 with the constant and 0.19 with the diurnal offset. Zeus
    offsets hardly depend on the hour of day (median spread of the 24 hourly
    mean errors, 0.37 degC), IFS offsets do (0.57 degC; Sydney 2.1, Perth 1.9,
    Cape Town 1.4): at Sydney the constant offset makes IFS worse, the diurnal
    one improves it. The diurnal variant is the more conservative view (it
    gives IFS the larger credit) and is the one to show where it exists.
11. **Pooling.** Each lead day pools the runs that reach it; `runs`,
    `place_runs` and `complete_days` are given per row, `shown_by_default`
    is true from 3 runs, and `common_run_set` scores lead days 1 to the
    deepest day (at most 15) that at least 3 runs reach over the same runs
    only. Lead day 16 holds the single hour 360.
11b. **Intervals.** Every row with at least 3 runs has `ci90`: a 90 % percentile
    bootstrap interval, 1000 resamples with a fixed seed, in which whole
    runs (not hours) are drawn with replacement; the same draws are used for
    every place and lead day, so places are not independent of each other. It
    gives intervals for Zeus MAE, IFS MAE and the gap (IFS error minus Zeus
    error, positive = Zeus closer), raw and debiased (constant and diurnal),
    and `gap_includes_zero`, `gap_debiased_includes_zero`,
    `gap_debiased_diurnal_includes_zero`. Runs 6 hours apart share weather, so
    runs are not independent and the intervals are narrower than they would
    be for independent runs; for the seasonal set (one run a week) this
    matters little. Lead days reached by fewer than 3 runs have `ci90: null`.
12. **Commitment.** `runs.json` holds, per run, the miner hotkey, the hash
    and block number from the file header, and the on-chain value of
    `Commitments.CommitmentOf(18, hotkey)` read at that block: either from a
    snapshot in `commitments/` (labelled `SN19 witness snapshot`, only when the
    snapshot holds a commitment with that exact set-at block) or from
    the public archive node (labelled `archive node`, never presented as
    SN19). The 2m_temperature hash is bytes 64 to 96 of the first field.
    `commitment.status` is `header_matches_chain`, `mismatch` or
    `not_verified`; each record also has `data_link`, `reproduced` or
    `not_reproduced`.

## What the hash check proves, and what it does not

The hash that a miner commits is `sha256(C + hotkey)`, where `C` is the
miner's own blosc2-compressed float16 tensor (`compress_prediction` and
`prediction_hash` in the subnet repository). The published file holds the
decompressed tensor, not `C`. Two checks are therefore separate and are
recorded separately:

- `commitment.equals_header` (status `header_matches_chain`): the hash in the
  file header equals the value on chain at the header's block, and the
  commitment was set at that block. This ties the file's **header** to the
  chain. It does not tie the values to anything: the header is a plain
  attribute that could be copied over altered data.
- `recomputed_equals_header` / `data_link`: recompressing the published
  values with the subnet's own recipe gives the same hash. This would tie the
  published values to the commitment, but only if the recompression is
  byte-identical to the miner's. **It has not reproduced a single hash: 0 of
  12 runs** (`summary.json`, `hash_check`). The recipe matches the subnet
  source; the likely reasons are that the compressed bytes depend on the
  miner's blosc2 build and thread count (here, several threads gave
  different bytes of equal length from call to call, one thread gave the same
  bytes every time, and neither matched) and that the miner's compressed bytes
  are not published. These reasons are not verified. A last bounded matrix on one run (`data/hash-matrix/`: blosc2 4.0.0, 3.12.2 and 4.17.0 on one thread, giving identical bytes in all three; latitude flipped; lead 0 dropped; 2 and 64 threads, repeated) matched none; with several threads the bytes differed between repeats. Until a run reproduces,
  the published values are **not tied** to the commitment, and a match would
  be strong evidence while a mismatch shows nothing either way.

**Older runs do reproduce.** In the seasonal set (24 runs, 2026-06-18 to
2026-11-26) the recompression with blosc2 4.0.0 on one thread gives exactly
the committed hash for the 19 runs from 2026-06-18 to 2026-10-22 (each also
has header = chain, commitment 30 to 39 minutes after model start). For the
five runs from 2026-10-29 to 2026-11-26 it does not, and neither does any of
the 12 runs of 2026-12-01 to 2026-12-04. So for those 19 runs the published
values are byte-for-byte the committed tensor (after float16 conversion and
compression with the subnet's recipe); for the later runs they are not tied.
Why the later runs differ was not investigated (a change in how the file is
written or compressed between 2026-10-22 and 2026-10-29 would fit; not
verified).

A header hash that differs from the chain is the case that would show
tampering of the header; it turns the workflow red.

## Limits

- The data are about a week old by design: Zeus publishes a run about 7
  days after it was made, and ERA5 is available about 5 to 6 days after the
  day it describes. For the newest runs only the first one or two lead days
  can be scored, and later lead days appear as the observations arrive
  (re-run the job).
- A commitment is made about 30 minutes after the model start
  (`commitment.minutes_after_model_start`), so it is not a record from
  before the weather happened.
- ERA5 is a reanalysis, not a station measurement. Zeus is trained and
  scored on ERA5, which favours Zeus compared with a station comparison.
  Most of the gap to IFS exists at lead hour 0 already: for the first 12
  runs the lead-hour-0 mean absolute error is 0.61 degC for Zeus and 1.06 for
  IFS, and over lead day 1 it is 0.69 and 1.02. Part of that is the offset
  between IFS's grid cell and ERA5's cell (Open-Meteo reports different cell
  elevations for the two models at the same point), which is not forecast
  skill. With a constant per-place offset removed the lead day 1 errors are
  0.63 and 0.83 (see `summary.json`). Station observations are not used.
- A grid cell is about 25 km wide and is not the city point.
  Mountain, coastal and urban places can differ from the cell mean.
- Open-Meteo's ERA5 cell is assumed to coincide with the Zeus grid cell
  (both 0.25 degrees); not verified.
- Lead days pool different run sets: lead day 5 rests on 2 runs (756 hours)
  and the curves mix different weather windows per lead day, so the rows are
  not like for like. Use `runs` and `complete_days` per row, or
  `common_run_set`, for a like-for-like comparison.
- Per-place numbers rest on a few runs and a few days; differences of a
  few tenths of a degree are within the spread of weather.
- Only 2 m temperature is processed so far.

## The Zeus value near 2026-12-07 00 UTC at Sydney

The Sydney hourly series of the run 2026-12-01 12 UTC peaks at 25.85 degC at
lead hour 132 (2026-12-07 00 UTC), against about 20 degC for IFS. It is not a
stitching or file boundary: each of the 12 runs reaches that hour (lead hours
66 to 132) and has Zeus between 21.6 and 25.85 degC there (25.1 and 24.1 in
the two newest runs), while the matching IFS runs have 18.9 to 21.9 degC, so
the warm Zeus afternoon at that hour is in every run. A search over all 42
places and 12 runs (hours where the Zeus hour-to-hour step differs from the
IFS step by 2 degC or more, 712 cases) finds no common lead hour in Zeus;
the lead hours that stand out in that comparison come from IFS, whose
Open-Meteo series changes from 3-hourly to 6-hourly steps after lead hour
144. The Zeus values come in 0.25 degC steps (float16 kelvin) and are about
6-hourly smoother (second differences are about 30 % smaller at lead hours 0, 6, 12, 18 than
at others). No observation exists for that hour yet (ERA5 ends 2026-12-05),
so whether the forecast was right is not known; it is model output, not a
processing artifact.

## Sources, licences and attribution

- Zeus forecasts: Hugging Face dataset `orpheus-zeus/Zeus-API-forecasts`,
  licence CC BY-SA 4.0. The values in `points/` are derived from it and are
  shared under the same licence.
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). The
  free Open-Meteo API is for non-commercial use only. Its terms (read on
  2026-12-11) list private and non-profit sites without advertising or
  subscriptions as non-commercial and "commercial products or promotional
  activities" as commercial; they do not mention prize contests. Whether a
  cash-prize hackathon entry counts as non-commercial is **not verified**;
  Open-Meteo has not been asked.
- ERA5: contains modified Copernicus Climate Change Service information
  (2026), served through Open-Meteo.
- ECMWF IFS: ECMWF open data, licensed CC BY 4.0 and the ECMWF Terms of Use
  (read on 2026-12-11); credited here to ECMWF, with changes (selected grid
  points, served and possibly interpolated through Open-Meteo).
