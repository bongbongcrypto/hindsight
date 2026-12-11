# Data files

Everything here is produced by `pipeline/pipeline.py` (workflow
`score-runs`) from public sources. Nothing is interpolated or filled in: a
value that is missing stays missing and is counted as missing.

## Files

| Path | Content |
|---|---|
| `places.json` | 42 preset places on all continents: name, country, latitude and longitude of the place, and the nearest 0.25 degree grid point that is actually read. |
| `runs.json` | One record per Zeus model run (see below). |
| `points/<run>.json` | Per run and place: the Zeus values (361 hourly values, degC) and the ECMWF IFS values for the same hours. These are the only Zeus values kept; the 1.5 GB files are deleted after reading. |
| `observed/<place>.json` | ERA5 hourly 2 m temperature (degC) at the grid point, as served by Open-Meteo. Missing hours are `null`. |
| `scores/<place>.json` | Per run and lead day and aggregated by lead day: Zeus mean, IFS mean, observed mean, mean absolute error of both, number of hours, and the number of hours in which each was closer. |
| `summary.json` | The same aggregate over all places. |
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
5. **Truth ("observed").** Open-Meteo archive API, `models=era5`, requested at
   the grid point (`cell_selection=nearest`) with `elevation=nan`, which turns
   off Open-Meteo's elevation downscaling so that the value is the grid-cell
   value like the forecasts. ERA5 reaches Open-Meteo with a delay of about
   5 to 6 days (last non-missing hour for the newest data: see `runs.json`,
   field `last_observed_hour_utc`). Preliminary ERA5 values (ERA5T) can be
   revised later; re-running the job refreshes them.
6. **Baseline.** ECMWF IFS 0.25 degree, the run issued at the same time as
   the Zeus run, from the Open-Meteo single-runs API (`models=ecmwf_ifs025`,
   `run=`), same grid point, same `elevation=nan`. Hours Open-Meteo does not
   deliver are `null`. IFS is stored at 1 to 6 hour steps and Open-Meteo
   serves hourly values, so later lead times may be interpolated by
   Open-Meteo; this was not verified here. 06 and 18 UTC IFS runs end earlier
   than 15 days.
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
10. **Commitment.** `runs.json` holds, per run, the miner hotkey, the hash
    and block number from the file header, and the on-chain value of
    `Commitments.CommitmentOf(18, hotkey)` read at that block: either from a
    snapshot in `commitments/` (labelled `SN19 witness snapshot`, only when the
    snapshot holds a commitment with that exact set-at block) or from
    the public archive node (labelled `archive node`, never presented as
    SN19). The 2m_temperature hash is bytes 64 to 96 of the first field.

## What the hash check proves, and what it does not

The hash that a miner commits is `sha256(C + hotkey)`, where `C` is the
miner's own blosc2-compressed float16 tensor. The published file holds the
decompressed tensor, not `C`. Two checks are therefore separate and are
recorded separately:

- `commitment.equals_header`: the hash in the file header equals the value
  on chain at the header's block, and the commitment was set at that block.
  This ties the file's header to the chain.
- `recomputed_equals_header`: recompressing the published values with the
  recipe in the Zeus tutorial notebook gives the same hash. This ties the
  published values to the hash, but only if the recompression is
  byte-identical to the miner's. Measured on the Actions runner with
  blosc2 4.0.0, the same input compressed with several threads gave different
  bytes of equal length from call to call, and with one thread gave the same
  bytes every time. So a mismatch does not by itself show that the data were
  changed, and a match is strong evidence. Every attempt, with its setting,
  is stored in `hash_evidence.variants`.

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
- A grid cell is about 25 km wide and is not the city point.
  Mountain, coastal and urban places can differ from the cell mean.
- Open-Meteo's ERA5 cell is assumed to coincide with the Zeus grid cell
  (both 0.25 degrees); not verified.
- Per-place numbers rest on a few runs and a few days; differences of a
  few tenths of a degree are within the spread of weather.
- Only 2 m temperature is processed so far.

## Sources, licences and attribution

- Zeus forecasts: Hugging Face dataset `orpheus-zeus/Zeus-API-forecasts`,
  licence CC BY-SA 4.0. The values in `points/` are derived from it and are
  shared under the same licence.
- Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0). The
  free Open-Meteo API is for non-commercial use only; this project is a
  non-commercial hackathon entry.
- ERA5: contains modified Copernicus Climate Change Service information
  (2026), served through Open-Meteo. ECMWF IFS open data also through
  Open-Meteo.
