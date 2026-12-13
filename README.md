# Spatio-temporal mining of ionospheric TEC anomalies with PostGIS

**Furkan Akkaya** · Term project, *Spatio-Temporal Data Mining* (Hacettepe University) · 2026

Eight years (2011–2018) of global ionosphere maps from two IGS analysis centres
(CODE and ESA, **452 million TEC values**) are loaded into PostgreSQL/PostGIS.
TEC anomalies are detected with a robust per-cell baseline, clustered at each
epoch with `ST_ClusterDBSCAN`, linked through time with `ST_Intersects` into
events, and validated against geomagnetic storms.

![St. Patrick's Day storm, March 2015: anomalous cells hour by hour (CODE)](figures/storm_animation.gif)

## Key results

- **Big data in one database.** 452,166,624 rows (32 GB in total). Partitioning by year, a 2.6 MB BRIN index and a unique B-tree bring typical queries from seconds to milliseconds (up to 421× faster).
- **Storms stand out.** During severe storms the anomalous area is **12.8× (CODE) and 14.5× (ESA)** that of quiet days. The method separates severe-storm epochs from quiet days with an AUC of **0.94–0.95** at a false-alarm rate of **0.7 %**.
- **Events, not pixels.** The catalogue holds 82,931 (CODE) and 58,758 (ESA) events. **42–44 %** of large events fall in storm windows, against 16.5–18.9 % under random time shifts (permutation test, N = 2,000, p < 0.0005).
- **St. Patrick's Day 2015 (Dst −234 nT).** The negative phase covered **about half of the globe** on 18 March and lasted 148 hours as a single event.
- **Storm strength explains only part of the response.** Across all 223 storms the largest event area grows with storm strength (Spearman ρ = 0.55–0.62). Among the 26 severe storms the relation is weak and not significant (ρ = 0.25–0.34).
- **Two products, same events.** 89–96 % of large events of one centre have a counterpart in the other, although TEC values differ by up to 40 % during storms.

## What this project adds

This project does not report new storm physics: the latitudinal pattern of
negative and positive storms it recovers agrees with earlier GIM studies
(Mendillo, 2006; Zhao et al., 2007), and the growth of the anomalous area with
storm strength was shown before with a similar index (Gulyaeva et al., 2014).
Its contribution is methodological:

1. **It quantifies the bias of a widely used baseline.** A trailing 27-day median ± IQR threshold could not separate moderate storms from quiet days on global maps (9.5 % against 10.1 % anomalous area in 2015). A centred window, a log scale and removing storm days from the baseline bring false alarms down to 0.7 %.
2. **It builds a storm-attributed catalogue of anomaly events** from two independent GIM products and tests the event–storm relation with permutation statistics. Earlier object-based studies track absolute TEC structures in one product (Meng et al., 2024; Cafolla et al., 2025).
3. **It runs the whole chain inside a spatial database,** so every step is a reproducible SQL or Python script.
4. **It measures product agreement at event level,** complementing value-level comparisons of GIMs (Roma-Dollase et al., 2018).

## Pipeline

```mermaid
flowchart LR
    A[IONEX GIMs<br/>CODE + ESA<br/>2011–2018] --> B[02 load<br/>COPY]
    B --> C[(PostGIS<br/>tec_olcum<br/>452 M rows)]
    D[Dst, Kp] --> E[06 storms,<br/>quiet days]
    E --> C
    C --> F[07 detect<br/>robust baseline]
    F --> G[12 cluster + link<br/>ST_ClusterDBSCAN<br/>ST_Intersects]
    G --> H[13, 15 validate<br/>storm match,<br/>permutation test]
    H --> I[16 figures<br/>17 QGIS layers]
```

## Data

| Data | Source | Sampling |
|---|---|---|
| CODE final GIM (`codg`) | CDDIS archive (NASA Earthdata login) | 2 h until 18 Oct 2014, 1 h after |
| ESA final GIM (`esag`) | CDDIS archive | 2 h |
| Dst index | WDC for Geomagnetism, Kyoto | 1 h |
| Kp index | GFZ Potsdam | 3 h |
| Coastlines (`data/`) | Natural Earth 1:110m (public domain) | – |

Storm events are derived from Dst: consecutive hours with Dst ≤ −50 nT form an
event, events less than 6 hours apart are merged, and an event is **severe**
when its minimum Dst is ≤ −100 nT.

| Year | 2011 | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | Total |
|---|---|---|---|---|---|---|---|---|---|
| Moderate | 14 | 26 | 25 | 20 | 48 | 27 | 31 | 6 | 197 |
| Severe | 3 | 6 | 3 | 1 | 7 | 3 | 2 | 1 | 26 |

The GIM files and index tables are **not in this repository** (the database
alone takes 32 GB). The scripts expect this layout:

```
ion_mapping/
├── codg/ , esag/        IONEX files
├── dst/dst_saatlik.csv  hourly Dst
├── dst/firtinalar.csv   storm list
├── kp/kp_2011_2018.csv  Kp
└── ion_postgis/         this repository
```

## Database design

- **Grid table** `gim_hucre`: 5,112 cells (71 latitudes × 72 longitudes) with centre point, polygon and ellipsoidal area. Cells at 180° are split at the date line (MultiPolygon).
- **Measurement table** `tec_olcum`: one row per centre, cell and epoch; TEC as `smallint` in 0.1 TECU. RANGE-partitioned by year.
- **Indexes:** unique B-tree on (centre, cell, epoch) for time series (13.3 GB); BRIN on epoch for time windows over all cells (2.6 MB).

![Query times with and without indexes](figures/benchmark.png)

## Anomaly detection

For every centre, cell and UT hour the baseline is the same hour on the 7 days
before and after the epoch (the day itself and storm days with daily minimum
Dst ≤ −50 nT left out), on a log scale:

```
|ln(TEC + 1) − median| > 3 · max(IQR, 0.05)
```

The method was developed in three versions; each change was triggered by a
diagnostic query:

| Version | Baseline | Scale | Storm days | k | Problem found |
|---|---|---|---|---|---|
| v0 | previous 27 days | TECU | included | 1.5 | baseline lags the seasonal trend |
| v1 | ±7 days | TECU | included | 2 | positive bias at low TEC, recovery phase hidden |
| **v2** | ±7 days | ln(TEC + 1) | excluded | 3 | final |

![Final method compared with v1](figures/storm_class.png)

## Results

![Daily anomalous area and Dst, 2011–2018](figures/overview_2011_2018.png)

![St. Patrick's Day storm: anomalous area and Dst](figures/storm_timeseries.png)

![Anomalous cells at the epochs of largest positive and negative area](figures/storm_maps.png)

Negative anomalies concentrate at middle to high latitudes and positive ones at
low to middle latitudes; the bands follow geomagnetic rather than geographic
latitude.

![Where anomalies occur during severe storms](figures/storm_frequency_maps.png)

Storms of similar strength leave very different footprints: near −145 nT the
largest positive event ranges from 11 to 167 million km².

![Storm strength and the size of the ionospheric response](figures/storm_footprints.png)

Numbers behind the figures and tables are in [`results/`](results/).

## Limitations

- The centred baseline window uses the 7 days after each epoch: the method builds a retrospective catalogue, not a real-time warning.
- Storm days are defined by Dst, removed from the baseline and used again for validation; the relation holds without this step (v1), but its size may be inflated.
- A positive bias remains at low TEC (2017–2018, near solar minimum); the largest positive footprints of severe storms fall in these years.
- Linking by any intersection lets separate structures merge into one giant event; an overlap threshold (IoU) would reduce this.
- Centroid speeds include the westward drift of local time (about 1,280 km/h at 40°) and are not propagation speeds.
- GIMs are smoothed, interpolated over oceans and poles, and blind to structures smaller than a few hundred kilometres. Magnetic coordinates and F10.7 were not used.

## How to run (Windows, PowerShell)

Requirements: PostgreSQL 17 with PostGIS 3.6, Python 3 with `psycopg`, `numpy`, `pandas`, `matplotlib`.

The password is never written in a script. Put it in `%APPDATA%\postgresql\pgpass.conf`:

```
localhost:5432:*:postgres:YOUR_PASSWORD
```

```powershell
$psql = (Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\psql.exe" | Select-Object -Last 1).FullName
pip install "psycopg[binary]" numpy pandas matplotlib

& $psql -U postgres -f 00_veritabani.sql
& $psql -U postgres -d ionosfer -f 01_sema.sql
python 02_ionex_yukle.py --klasor ..
& $psql -U postgres -d ionosfer -f 03_indeksler.sql
& $psql -U postgres -d ionosfer -f 06_jeomanyetik.sql
python 10_parametre_tarama.py --yil 2012 2015 2017
python 07_anomali_tespit.py --pencere-tipi merkez --pencere 15 --olcek log --firtina-haric --k 3
python 12_kume_olay.py
& $psql -U postgres -d ionosfer -f 13_olay_ozet.sql
python 15_permutasyon.py
python 16_figures.py --animate
& $psql -U postgres -d ionosfer -f 17_qgis_layers.sql
```

| Script | Purpose | Time |
|---|---|---|
| `00_veritabani.sql`, `01_sema.sql` | database, PostGIS, tables | seconds |
| `02_ionex_yukle.py` | IONEX parsing and COPY loading, resumable | 15 min |
| `03_indeksler.sql` | B-tree and BRIN indexes, size report | 5 min |
| `04_kontrol_sorgulari.sql`, `05_kiyaslama.sql` | checks, index benchmark | 1 min |
| `06_jeomanyetik.sql` | Dst, Kp, storm events, quiet days | seconds |
| `07_anomali_tespit.py` | anomaly detection | 10 min |
| `08_anomali_ozet.sql`, `09_teshis.sql`, `14_asimetri.sql` | summaries and diagnostics | 1 min |
| `10_parametre_tarama.py`, `11_tarama_degerlendirme.sql` | parameter scan | 8 min |
| `12_kume_olay.py` | clustering, linking, event catalogue | 5 min |
| `13_olay_ozet.sql`, `15_permutasyon.py` | event statistics, permutation test | 1 min |
| `16_figures.py` | figures, GIF, storm-footprint test (`--only footprints`) | 1 min |
| `17_qgis_layers.sql` | QGIS animation layers for one storm | seconds |

### QGIS animation

After `17_qgis_layers.sql`, connect QGIS to the database (Host `localhost`,
Database `ionosfer`, user `postgres`; the password comes from `pgpass.conf`),
add `qgis_storm_cells`, `qgis_subsolar` and `data/ne_110m_coastline.geojson`,
and style `qgis_storm_cells` by `dtec_yuzde` (graduated, reversed RdBu). The
temporal settings can be applied from the QGIS Python console:

```python
from qgis.core import QgsProject, Qgis
for name in ["qgis_storm_cells", "qgis_subsolar"]:
    for lyr in QgsProject.instance().mapLayersByName(name):
        tp = lyr.temporalProperties()
        tp.setIsActive(True)
        tp.setMode(Qgis.VectorTemporalMode.FeatureDateTimeStartAndEndFromFields)
        tp.setStartField("epok_baslangic")
        tp.setEndField("epok_bitis")
```

Then play the Temporal Controller with a 1-hour step over the storm window.
Each run of `17_qgis_layers.sql` replaces the layers; another storm or centre:
`-v baslangic=2017-09-06 -v bitis=2017-09-12 -v merkez=2`.

## Repository layout

```
├── 00_ … 17_            scripts, in run order
├── data/                coastlines for the maps
├── figures/             figures and the animation used here and in the report
├── results/             text and CSV outputs behind every number
└── docs/report.pdf      the full report
```

## References

- Cafolla, M. A., et al. (2025). Dynamics of TEC high density regions seen in JPL GIMs. *Space Weather*, 23, e2024SW004307. https://doi.org/10.1029/2024SW004307
- Ester, M., Kriegel, H.-P., Sander, J., & Xu, X. (1996). A density-based algorithm for discovering clusters in large spatial databases with noise. *KDD-96*, 226–231.
- Gulyaeva, T. L., Arikan, F., & Stanislawska, I. (2014). Probability of occurrence of planetary ionosphere storms associated with the magnetosphere disturbance storm time events. *Advances in Radio Science*, 12, 261–266. https://doi.org/10.5194/ars-12-261-2014
- Hernández-Pajares, M., et al. (2009). The IGS VTEC maps: a reliable source of ionospheric information since 1998. *Journal of Geodesy*, 83, 263–275. https://doi.org/10.1007/s00190-008-0266-1
- Mendillo, M. (2006). Storms in the ionosphere: Patterns and processes for total electron content. *Reviews of Geophysics*, 44, RG4001. https://doi.org/10.1029/2005RG000193
- Meng, X., et al. (2024). Statistical characteristics of total electron content intensifications on global ionospheric maps. *Space Weather*, 22. https://doi.org/10.1029/2023SW003695
- Roma-Dollase, D., et al. (2018). Consistency of seven different GNSS global ionospheric mapping techniques during one solar cycle. *Journal of Geodesy*, 92, 691–706. https://doi.org/10.1007/s00190-017-1088-9
- Zhao, B., Wan, W., Liu, L., & Mao, T. (2007). Morphology in the total electron content under geomagnetic disturbed conditions: results from global ionosphere maps. *Annales Geophysicae*, 25, 1555–1568. https://doi.org/10.5194/angeo-25-1555-2007

The full report (`docs/report.pdf`) lists all references.
