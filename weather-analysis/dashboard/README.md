# PJM Weather — data aggregation & visualization dashboard

Collection, aggregation, and visualization only. No analysis is done in
this project and the dashboard offers no commentary on what the data means.

A static dashboard (Leaflet map + tables) over a 60-station PJM panel,
1973–2025, for 15 energy-market weather variables, with groupings at
PJM-total, subregion, state, and station level.

## The variables (15 core + HDD65/CDD65 added 2026-12-12)

Dashboard units are US-customary (°F, mph, in) except where noted. Lake
(Parquet) units are source units (°C, m/s, mm, hPa, %); conversion happens
in `src/06_build_payload.py`.

| # | Variable | Source | Derivation / notes | Resolution | Coverage in this build |
|---|---|---|---|---|---|
| 1 | Air temperature | GHCN-Hourly (GHCNh) | Station obs, hourly median of reports in the hour | Hourly | 1973–2025, 60 stations |
| 2 | Heat index | **Derived** | Rothfusz (1990) + NWS adjustments from GHCNh temp + RH; equals air temp below ~80 °F per NWS practice. Never an observation | Hourly | 1973–2025 where T+RH present |
| 3 | Wind chill | **Derived** | 2001 NWS formula from GHCNh temp + wind; equals air temp outside T ≤50 °F & wind >3 mph | Hourly | 1973–2025 where T+wind present |
| 4 | Dew point | GHCNh | Station obs | Hourly | 1973–2025 |
| 5 | Relative humidity | GHCNh | As reported (range-QC'd to 0–100%) | Hourly | 1973–2025 |
| 6 | Wet-bulb temperature | GHCNh | As reported (provenance of modern ASOS values is unclear — see SCOPE.md); coverage varies by station/era | Hourly | 1973–2025, ragged (57.8/60 stations reporting in 2020–25) |
| 7 | Wind speed | GHCNh | Station obs | Hourly | 1973–2025 |
| 8 | Wind gust | GHCNh | Hourly max; gust is event-reported, so n is small by design (~5–20% of hours) | Hourly | 1973–2025 |
| 9 | Wind direction | GHCNh | Vector mean of reports (hourly, daily, monthly). Median/min/max are not meaningful and are null | Hourly | 1973–2025 |
| 10 | Solar irradiance — GHI | **NSRDB (satellite-derived) 1998+; ERA5 modelled seam 1990–1997** | NSRDB at the grid point nearest each station, via the NLR (formerly NREL) Developer API: GOES Aggregated v4.0.0 (30-min) 1998–2020, GOES Conus v4.0.0 (30-min) 2021–2025, averaged to hourly. 1990–1997 predates NSRDB and is an ERA5 (Open-Meteo) modelled seam, labelled as such everywhere. DNI/DHI pulled too and kept in the lake aggregates as `ghi_dni_mean`/`ghi_dhi_mean`; the dashboard variable is GHI. Per-row provenance is in the radiation lake's `source` column | Hourly | **1990–2025**, 60 stations |
| 11 | Cloud cover | GHCNh | Sky-cover summation layer parsed from oktas → % (ASOS ceilometer is blind above 12,000 ft) | Hourly | 1973–2025 |
| 12 | Precipitation | GHCN-Daily (GHCNd) | Gauge daily totals. `max` = max **daily** total, not hourly. GHCNh's hourly precip field is absent/unreliable at many stations and is not used for this variable | Daily | 1973–2025, ~51/60 stations reporting in recent years (see limitations) |
| 13 | Snowfall | GHCNd | Daily totals; `max` = max daily total | Daily | 1973–2025, fewer stations than precip |
| 14 | Snow depth | GHCNd | Daily depth; no `sum` (a depth does not accumulate) | Daily | 1973–2025 |
| 15 | Sea-level pressure | GHCNh | Station obs; reporting coverage varies by station/era | Hourly | 1973–2025, ragged |
| 16 | Heating degree days (HDD65) | Derived from #1 | max(0, 65 − daily mean temp °F); monthly value = month total; group means **gas-demand-weighted** (EIA state res.+com. gas consumption) | Daily | 1973–2025 |
| 17 | Cooling degree days (CDD65) | Derived from #1 | max(0, daily mean temp °F − 65); monthly value = month total; group means **population-weighted** | Daily | 1973–2025 |

Formulas for the two derived variables are implemented in
`src/02_pull_ghcnh.py` (MetPy was not installed in this environment; the
implementations follow the published NWS formulas directly).

## Station panel — definition and the cuts made

Start: NCEI ISD station-history inventory, filtered to the PJM footprint
bounding box **36–43 °N, 89.5–73 °W**, record END ≥2024 (active), record
BEGIN ≤2000, valid WBAN, state in the PJM state set
(DE IL IN KY MD MI NJ NC OH PA TN VA WV DC). That gives **103 candidates**.

Cut to **60 stations** (documented, for hourly-download volume):
named major load-centre airports first (Philadelphia, Columbus, Newark,
Washington Dulles, Cincinnati, Dayton, Roanoke — several lose a pure
earliest-begin race because their ISD record segment restarts in 1973),
then earliest-begin station per 1°×1° cell (spatial thinning), then fill
by earliest BEGIN. Result: every panel station's ISD segment begins
≤1973; subregions East 6 / Central 34 / West 20 stations. Panel with GPS
coordinates, elevation, state, subregion: `panel.csv` (also
`~/workspace/data/weather/stations.parquet`).

**Subregion definition (state-based, as specified):**
East = NJ, DE, MD, DC · Central = PA, OH, WV, VA ·
West = IL, IN, KY, MI, NC, TN (the in-bbox portions of those states).
Eastern PA is not separable from PA by state, so PA is entirely Central.

## Aggregation definitions

- **Hourly reduction (GHCNh):** reports within an hour (FM15 routine +
  FM16 specials + FM12 synoptic) are combined — median for state
  variables, max for gust and precipitation, vector mean for direction.
  Range QC first: physically impossible values (e.g. RH >200%, 49 °C in
  Delaware in early-era records) are set to NaN. Ranges: temp −60…45 °C,
  dew point −60…35, wet bulb −60…40, RH 0–100%, wind 0–60 m/s, gust
  0–90 m/s, SLP 870–1085 hPa, precip 0–150 mm.
- **Days:** hourly-derived variables aggregate on **UTC days** (GHCNh
  timestamps are UTC as published). GHCN-Daily variables keep their
  published local day. Monthly stats (the dashboard's primary grain) are
  computed from the underlying series, not from daily means, except
  `max_daily`/`min_daily`, which are the extremes of the daily means.
- **Station × month / × day stats:** n, mean, median, min, max, plus
  monthly max_daily/min_daily, and `sum` only where meaningful
  (precipitation, snowfall daily totals).
- **Group rollups (PJM, subregions, states):** group mean = weighted
  mean of station means; min/max = extremes across stations; **group
  median = median of station medians — APPROXIMATE, flagged in the UI
  wherever it appears**; group precipitation/snowfall `sum` = weighted
  mean of station sums, i.e. the **average-station accumulation** for
  the period, not an areal total. Every aggregate carries n
  (observations) and n_stations (stations reporting). Weights
  (directive 2026-12-12, extended the same day to ALL metrics;
  `weights.csv` built by `src/10_build_weights.py`): **every group
  mean is population-weighted by default** — 2020 Census county
  population (station → county via the FCC Census Block API), split
  equally among panel stations in the same county — and
  **gas-demand-weighted where the metric is naturally a gas-demand
  quantity: HDD65** (EIA state residential + commercial gas
  consumption, 2024, split equally among panel stations in the
  state). CDD65 uses population weighting (its demand is electric
  cooling; population is the available proxy). Group wind direction
  is the population-weighted circular mean of station directions.
  Weights normalize within each group over the stations reporting in
  the period. Caveat: GHI has no natural demand weighting; population
  weighting is applied to it for consistency. HDD65/CDD65 (base
  65 °F, from daily mean temp) were added as dashboard variables on
  2026-12-12 at Arjun's approval, beyond the original 15-variable
  cap: HDD65 group means are gas-demand-weighted, CDD65
  population-weighted, and the monthly value is the month's total
  degree days.
- **Map range values** are computed in the browser from monthly station
  payloads: mean/median = n-weighted combination over the selected months
  (median approximate), min/max/range from monthly extremes, sum = sum of
  monthly sums. The heatmap is inverse-distance-weighting (power 2) onto a
  lat/lon grid over the bbox, rendered as a canvas overlay; areas far from
  any station are interpolated anyway and are **not** masked (noted in
  the UI).

## Data layout

Data lake (NOT in this folder, NOT for the repo) — `~/workspace/data/weather/`:

| Path | Contents | Size |
|---|---|---|
| `stations.parquet` | Panel metadata (id, name, lat, lon, elev, state, subregion) | 12 KB |
| `hourly/<station>.parquet` | Tidy hourly GHCNh + derived HI/WC, 60 stations, 26,531,474 rows, 1973–2025 | 513 MB |
| `daily/<station>.parquet` | Tidy daily GHCNd (prcp/snow/snwd/tmax/tmin), 59 stations, 949,135 rows | 12 MB |
| `radiation/<station>.parquet` | Tidy hourly GHI/DNI/DHI, 60 stations, 18,934,560 rows, 1990–2025: ERA5 (Open-Meteo) modelled seam 1990–1997, NSRDB GOES Aggregated v4.0.0 1998–2020, NSRDB GOES Conus v4.0.0 2021–2025 (per-row `source` column; pre-swap ERA5 parquets in `snapshots/era5_radiation_parquet/`) | 199 MB |
| `aggregates/station_day.parquet`, `station_month.parquet` | Wide station aggregates (all 17 variables + DNI/DHI means) | 164 MB total with group tables |
| `aggregates/group_day.parquet`, `group_month.parquet` | Group aggregates: PJM + 3 subregions + 14 states (329,086 day rows; 10,812 month rows) | — |

Dashboard payloads — `dashboard/data/` (58.7 MB total):

| Path | Contents | Size |
|---|---|---|
| `meta.json` | Variables (with source/derived flags), stations, groups, ranges | 12 KB |
| `monthly_station/<var>.json` ×15 | Per-station monthly stats (8 stat arrays × 636 months) | 21 MB |
| `monthly_group/<var>.json` ×15 | Per-group monthly stats for all 18 groups | 6.6 MB |
| `daily_group/<var>.json` ×15 | Per-day mean/min/max/sum for **PJM + East/Central/West only** | 29 MB |

Payload sizing: the target was <50 MB total; the build came to **58.7 MB**
— over the ideal, ~6% of GitHub Pages' 1 GB site limit. Files are chunked
by variable and loaded on demand, so any single dashboard view fetches
≤ ~4 MB. The documented payload cut that keeps it this small: daily
series ship only for PJM + the three subregions; state-level daily and
station-level daily remain in the lake Parquet.

## Dashboard

`dashboard/index.html` + `style.css` + `app.js` — plain HTML/JS/CSS, no
build step, Leaflet 1.9.4 via CDN. Controls: variable (15), date range
(start/end month-year), aggregation level (PJM / subregion / state /
station), statistic (mean, median, max hourly, max daily, min,
range = max−min, sum — sum disabled unless the variable supports it).
Views: monthly table (+ daily table for PJM/subregion), and a Leaflet map
with station markers and/or the IDW heatmap, colour legend with units.
Derived/approximate labelling is in the UI: heat index & wind chill
("derived"), GHI ("NSRDB satellite-derived 1998+ · ERA5 modelled seam
1990–1997"), rolled medians ("approximate").

Run locally: `cd dashboard && python3 -m http.server` → http://localhost:8000

## Regenerate

```bash
cd ~/workspace/weather-dashboard
python3 -m venv --system-site-packages .venv
.venv/bin/pip install "pyarrow==16.1.0"   # system numpy is 1.26; newer pyarrow needs numpy>=2
.venv/bin/python src/01_build_panel.py    # -> panel.csv + lake stations.parquet
.venv/bin/python src/02_pull_ghcnh.py     # hourly GHCNh 1973-2025 (rerun with --fill-gaps to repair throttling losses)
.venv/bin/python src/03_pull_ghcnd.py     # daily GHCNd via by_station .csv.gz route
.venv/bin/python src/04_pull_openmeteo.py # ERA5 radiation 1990-2025 (only the 1990-1997 seam is used since the NSRDB swap)
.venv/bin/python src/09_pull_nsrdb_api.py all --product APIAGG   # NSRDB GOES Aggregated v4 1998-2020 via NLR API (key via secure connection; --email required)
.venv/bin/python src/09_pull_nsrdb_api.py all --product APICONUS # NSRDB GOES Conus v4 2020-2025 (2020 = seam check only)
.venv/bin/python src/08_pull_nsrdb.py merge                      # radiation lake = ERA5 seam 1990-1997 + NSRDB 1998+
.venv/bin/python src/10_build_weights.py  # weights.csv: Census population + EIA gas weights (one-time / annual refresh)
.venv/bin/python src/05_aggregate.py      # lake aggregates/
.venv/bin/python src/06_build_payload.py  # dashboard/data/
.venv/bin/python src/07_verify.py         # sanity checks (see below)
```

## Verification (2026-12-13 rebuild: NSRDB swap + weighted aggregates)

- **NSRDB pull:** 1,740/1,740 station-years (Aggregated 1998–2020,
  Conus 2020–2025) via the NLR Developer API, every station-year
  validated (row count, ≤2,000 W/m², no timestamp gaps).
- **Product seam (2020, Aggregated vs Conus, 60 stations):** GHI bias
  +0.01 W/m² all-hours (+0.08 daylight); annual GHI identical on
  average (1,456 kWh/m² both), per-station annual differences
  −0.62% to +1.38%. Hourly daylight mean |diff| 17.2 W/m² on a
  325 W/m² mean. The 2020→2021 seam introduces no measurable level
  shift.
- **ERA5 vs NSRDB overlap (1998–2025, 20,160 station-months):** bias
  +0.38 W/m² (+0.2%), mean |diff| 8.4 W/m² at station-month scale;
  annual bias mean +0.23%, range −4.0% to +4.2%. The swap changes
  provenance and hourly texture, not the climatological level.
- **Weighting movement (PJM monthly means, weighted minus previous
  count-weighted, 636 months):** temperature mean −0.29 °F
  (mean |diff| 0.41 °F, max 1.44 °F; 2020–2025 mean −0.22 °F);
  heat index −0.35 °C mean, wind chill −0.49 °C, dew point −0.24 °C,
  cloud cover +1.6 pp, wind speed +0.19 m/s. Snow depth moves most in
  Great Lakes snow months (Feb 2014 +36.9 mm) as population weighting
  pulls toward Detroit/Chicago/Cleveland — intended behaviour.
  Wind direction's large movement (max 202°) is the old
  arithmetic-mean-of-degrees defect being replaced by a circular mean.
- **HDD65/CDD65 spot values:** PJM Jan 2024 HDD65 1,027 °F-days
  (mean temp 32.8 °F), Jul 2024 CDD65 364, Jan 2025 HDD65 1,181.
- **Payload:** 52 JSON files, 66.1 MB, all strict-parse (no NaN
  tokens); meta lists 17 variables with weighting/provenance labels.

## Verification (2026-11-15, original build)

- **Temperature cross-check:** GHCNh hourly station-month mean vs
  GHCN-Daily (TMAX+TMIN)/2 for the same station/month: 31,180
  station-months, mean difference **+0.03 °F**, median |diff| **0.29 °F**,
  **94.2% within 1 °F**.
- **Precipitation spot-checks** (GHCNh hourly-max accumulation — not a
  dashboard source — vs GHCNd gauge annual sums): Chicago 2023 +8.2%,
  Philadelphia 2023 +4.3%, Pittsburgh 2020 −0.2%, Washington National
  2015 +6.7%. The GHCNh precip field runs a few % high and is absent at
  some stations/eras, which is why dashboard precipitation is GHCNd-only.
- **Payload spot values:** Chicago O'Hare Jan 2023 temp mean 32.1 °F
  (matches the earlier PJM winter work); PJM Jan 2023 precipitation
  3.4 in (station-average, 51 stations); O'Hare Jul 1995 heat-index max
  118.4 °F; O'Hare Jun 2020 GHI mean 269 W/m².
- **Dashboard render (headless jsdom against the real payload, served
  locally):** controls/tables 8/9 checks (the 1 exception is the map's
  lazy init, exercised by the map test), map 5/5 — Leaflet initializes,
  >40 station markers, IDW overlay renders, legend present, 0 JS errors.
  (The dashboard was also verified 33/33 against a synthetic fixture
  during its build.)

## Limitations and known gaps

- **NCEI throttling:** the first GHCNh pass silently lost ~31% of
  station-year files to intermittent throttling windows (contiguous year
  blocks). The pull now retries non-404 failures with backoff; a
  `--fill-gaps` pass recovered 955 of 1,015 missing station-years (the
  remaining 60 are genuine 404s — no file exists). Final hourly coverage:
  every station has data in 2025 for temperature; stations reporting for
  PJM temperature in 2020–25: 60/60.
- **GHCNd route:** the well-known `access/<SID>.csv` endpoint returned
  incomplete files for many panel stations (e.g. only calendar-2025 rows
  for Dover AFB). This build uses the `by_station/<SID>.csv.gz` route.
- **GHCNd daily coverage is element- and station-specific:** 59/60 panel
  stations have a GHCNd file at all (Effingham, IL has none — its daily
  variables are absent; it is fully present in hourly). Dover AFB's
  GHCNd record is essentially absent inside 1973–2025 despite a
  1946–2026 inventory span (span ≠ coverage). Recent-year reporting
  stations: precip ~51/60, snowfall fewer. `n_stations` in every payload
  shows the true count behind each aggregate.
- **Wet bulb and SLP** reporting is ragged by station/era in GHCNh
  (wet bulb: some stations <10% of hours in some eras).
- **Wind gust n is small by design** — ASOS reports gusts only when they
  occur.
- **Irradiance provenance is mixed by period, by design:** NSRDB
  satellite-derived from 1998, pulled per point and year through the
  NLR (formerly NREL) Developer API (src/09_pull_nsrdb_api.py):
  GOES Aggregated v4.0.0 at 30-min for 1998–2020, GOES Conus v4.0.0
  at 30-min for 2021–2025. (The classic PSM v3 API dataset is
  deprecated in favour of these; the Aggregated product's pre-2018
  segment is the older-generation NSRDB data under the v4.0.0
  product.) An earlier keyless attempt to read the same data from
  the AWS Open Data HDF5 archives (src/08_pull_nsrdb.py) banked zero
  years — every year failed value validation — and was abandoned by
  decision on 2026-11-17 in favour of this API route. 1990–1997 is
  an ERA5 modelled seam — NSRDB does not exist before 1998. The seam
  between the two v4 products is quantified in the verification
  section via the 2020 overlap, not hidden. Values are taken at the
  grid point nearest each station, not interpolated.
- **Cloud cover was NOT swapped to NSRDB.** The dashboard's cloud cover
  has always come from GHCNh sky cover (station observations); the
  Open-Meteo cloud column in the original radiation pull was never
  aggregated. NSRDB offers no cloud-fraction field — its `cloud_type`
  is a categorical satellite classification (clear / fog / water /
  cirrus / …), and converting category frequencies into "% cloud
  cover" would fabricate a differently-defined variable and break
  continuity with the 1973–1997 GHCNh series. Cloud cover therefore
  stays GHCNh. From ASOS sky condition it is categorical (oktas) and
  the ceilometer cannot see cloud above 12,000 ft.
- **Hourly-derived daily stats use UTC days**; GHCNd variables use local
  days. Monthly stats are unaffected in practice.
- Payload total (58.7 MB) exceeds the <50 MB ideal — see Payload sizing.

## GitHub Pages hosting plan (not pushed by this build)

Copy `dashboard/` into the khriss-analytics repo at
`weather-analysis/dashboard/` (the repo's Pages source), i.e. the site
would serve it at `/khriss-analytics/weather-analysis/dashboard/`. All
paths in the dashboard are relative, so no change is needed. The data
lake and `src/` stay out of the repo payload path (scripts may be copied
to `weather-analysis/dashboard-src/` for provenance if desired; the
Parquet lake itself is never committed). Pushes are handled by the main
chat (per-push approvals), not by this build.
