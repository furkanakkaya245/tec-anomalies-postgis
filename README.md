# Spatio-temporal mining of ionospheric TEC anomalies with PostGIS

**Furkan Akkaya** · Final project, *GMK656 Spatio-Temporal Data Mining* (Hacettepe University) · 2026–27

Eight years (2011–2018) of global ionosphere maps from two IGS analysis centres
(CODE and ESA, **452 million TEC values**) are loaded into PostgreSQL/PostGIS.
TEC anomalies are detected per grid cell, clustered at each epoch with
`ST_ClusterDBSCAN`, linked through time into events, and validated against
geomagnetic storms. A simple **baseline** detector is compared with an
**advanced** one developed in this project.

![St. Patrick's Day storm, March 2015: anomalous cells hour by hour (CODE)](figures/storm_animation.gif)

**Contents:** [1 Motivation](#1-motivation) · [2 Dataset](#2-dataset) ·
[3 Baseline method](#3-baseline-method) · [4 Literature review](#4-literature-review) ·
[5 Pipeline and database](#5-pipeline-and-database) · [6 Advanced method](#6-advanced-method) ·
[7 Advanced vs baseline](#7-advanced-method-vs-baseline) · [8 Results](#8-results) ·
[9 Conclusions](#9-conclusions) · [10 Limitations and future work](#10-limitations-and-future-work) ·
[Reproducing](#reproducing-the-analysis) · [References](#references)

## 1. Motivation

Total electron content (TEC) is the number of free electrons between a GNSS
satellite and a receiver. It delays GNSS signals and is the largest error
source in single-frequency positioning. During geomagnetic storms TEC can rise
or fall by tens of percent over large regions within hours (positive and
negative storm phases), which degrades positioning and navigation: in the 2015
St. Patrick's Day storm, up to about 70 % of high-latitude GNSS stations had
degraded precise point positioning solutions (Yang et al., 2020).

Global ionosphere maps (GIMs; Hernández-Pajares et al., 2009) record TEC every
1–2 hours on a global grid, so
storm effects are **spatio-temporal anomalies**: they have a place, a size, a
duration and a path. This project asks:

1. How can anomalous cells be detected reliably in 8 years of global maps, and how much better is a careful method than a simple one?
2. Can anomalous cells be grouped into events that are tied to storms, and is that tie stronger than chance?
3. Can the whole chain run inside a spatial database at this data volume?

## 2. Dataset

| Data | Source | Sampling | Access |
|---|---|---|---|
| CODE final GIM (`codg`) | CDDIS archive, IONEX format | 2 h until 18 Oct 2014, 1 h after | open (free NASA Earthdata login) |
| ESA final GIM (`esag`) | CDDIS archive, IONEX format | 2 h | open (free NASA Earthdata login) |
| Dst index | WDC for Geomagnetism, Kyoto | 1 h | open |
| Kp index | GFZ Potsdam | 3 h | open |
| Coastlines (`data/`) | Natural Earth 1:110m | – | public domain |

- **Grid:** 2.5° latitude × 5° longitude, 5,112 cells (71 × 72), 87.5°S–87.5°N.
- **Size:** 452,166,624 TEC values for 2011–2018 and two centres; 32 GB in the database.
- **Spatial and temporal:** every value has a cell (polygon) and an epoch.

Storm events are derived from Dst: consecutive hours with Dst ≤ −50 nT form an
event, events less than 6 hours apart are merged, and an event is **severe**
when its minimum Dst is ≤ −100 nT. Quiet days have Kp ≤ 2o all day and a minimum Dst above −30 nT.

| Year | 2011 | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | Total |
|---|---|---|---|---|---|---|---|---|---|
| Moderate storms | 14 | 26 | 25 | 20 | 48 | 27 | 31 | 6 | 197 |
| Severe storms | 3 | 6 | 3 | 1 | 7 | 3 | 2 | 1 | 26 |

## 3. Baseline method

The baseline (**v0**) is the simplest detector in common use for TEC
anomalies: a cell is anomalous when its TEC leaves a band around the median of
the **previous 27 days** at the same UT hour. The 27-day trailing median is an
established reference for global maps (Gulyaeva & Stanislawska, 2008; Adolfs et
al., 2022), and median ± IQR bounds are widely used to flag TEC anomalies (Liu
et al., 2009):

```
|TEC − median(previous 27 days)| > k · IQR(previous 27 days),   k = 1.5
```

It is easy to implement and understand, needs no training data and runs in one
pass. On the 2015 maps it has clear weaknesses:

- **False alarms:** 9.5 % of the globe is anomalous on *quiet* days, almost as much as during moderate storms (10.1 %).
- **Seasonal bias:** a trailing window lags behind the semi-annual rise and fall of TEC, so part of the anomalies follows the season, not the storms.
- **Sign bias:** on a linear scale a negative anomaly at low TEC needs a very large relative drop, so positive anomalies dominate.

Sections 6 and 7 show how each weakness was removed and by how much.

## 4. Literature review

Eleven searches in Consensus (December 2026) returned 194 different papers; the
nine closest to this project are listed below. All nine are indexed in Scopus.

| Theme | Paper | Citations¹ | What it does | Relation to this project |
|---|---|---|---|---|
| Storm response | Mendillo (2006), *Rev. Geophys.* | 567 | Reviews storm-time TEC, with disturbance patterns from 180 storms by season and solar cycle. | Physical reference for our maps of positive and negative anomalies. |
| Storm response | Gulyaeva et al. (2014), *Adv. Radio Sci.* | 12 | Relates global storm-index maps to 77 intense and 230 moderate Dst storms; negative storms are 1.5–2 times as intense as positive ones. | Same Dst classes. We measure connected *events* instead of an index. |
| **Baseline** | Gulyaeva & Stanislawska (2008), *Ann. Geophys.* | 71 | Defines a planetary storm index from GIMs: log of TEC relative to the median of the 27 days before. | Published precedent for our baseline window, and for the log scale that v2 adopts. |
| **Baseline** | Adolfs et al. (2022), *Remote Sens.* | 12 | Neural network that predicts storm-time TEC relative to the preceding 27-day median; storms from Dst < −50 nT. | Shows that the 27-day trailing median is still in use as the reference. |
| **Advanced** | Colonna et al. (2023), *Geosciences* | 28 | Tests tens of thousands of parameter settings for TEC anomaly detection on mostly 20-year series over Italy, scored against earthquakes. | Also finds that the best threshold can differ for positive and negative anomalies. We score against storms, on global maps. |
| **Advanced** | Lin et al. (2026), *Space Weather* | 2 | Replaces the sliding-window background with a deep-learning forecast (CODE maps, test years 2016–2018); fewer false anomalies on quiet days than sliding IQR. | Closest baseline-vs-advanced comparison. We improve the background without training a model. |
| Tracking | Meng et al. (2024), *Space Weather* | 14 | Extracts regions of raised TEC from JPL maps, 2003–2022. | Object-based view of *absolute* TEC; we extract *anomalies*. |
| Tracking | Cafolla et al. (2025), *Space Weather* | 3 | Tracks the highest-TEC regions as space-time objects over 20 years. | Closest tracking method; we link both signs and tie events to storms. |
| Data | Roma-Dollase et al. (2018), *J. Geod.* | 296 | Compares seven GIM techniques over a solar cycle and finds them consistent. | Value-level consistency; we add agreement at *event* level. |

¹ Citation counts from Scopus, 23 December 2026.

**What the literature says about the baseline.**

- *The reference matters.* Lim & Leong (2019) note that window lengths vary between studies with little justification, and that the choice affects what is detected.
- *Some quiet-day anomalies are real.* Cai et al. (2021) observed TEC changes of about 30 % lasting 5–11 hours at middle latitudes under geomagnetically quiet conditions (solar minimum), so part of the "false" alarms on quiet days may be real variability.
- *For a strong storm the method matters less.* Wang et al. (2025) found a forecasting model and three sliding-window methods consistent for the May 2017 storm. Our scan agrees: almost every method finds the severe storms, and the difference appears for moderate ones.

**Gap this project fills.** Window and threshold choices have been studied
before, but mainly for *earthquake* precursors. A 2026 review of 56 papers on
AI and TEC in that field asks for explicit baselines, event-wise validation and
systematic false-alarm reporting (Díaz et al., 2026). This project does that
for *geomagnetic storms*: it scores a trailing baseline and an advanced
detector on the same global maps, and builds a storm-attributed event catalogue
from two GIM products inside a spatial database. We found no paper in our
search that combines these steps. The parts themselves are not new: a log
scale, quiet-time references and DBSCAN on ionospheric data (Song et al., 2025)
all exist in earlier work.

## 5. Pipeline and database

```mermaid
flowchart LR
    A[IONEX GIMs<br/>CODE + ESA<br/>2011–2018] --> B[02 load<br/>COPY]
    B --> C[(PostGIS<br/>tec_olcum<br/>452 M rows)]
    D[Dst, Kp] --> E[06 storms,<br/>quiet days]
    E --> C
    C --> F[07 detect<br/>baseline / advanced]
    F --> G[12 cluster + link<br/>ST_ClusterDBSCAN<br/>ST_Intersects]
    G --> H[13, 15 validate<br/>storm match,<br/>permutation test]
    H --> I[16 figures<br/>17 QGIS layers]
```

- **Grid table** `gim_hucre`: 5,112 cells with centre point, polygon and ellipsoidal area. Cells at 180° are split at the date line (MultiPolygon).
- **Measurement table** `tec_olcum`: one row per centre, cell and epoch; TEC as `smallint` in 0.1 TECU. RANGE-partitioned by year.
- **Indexes:** unique B-tree on (centre, cell, epoch) for time series (13.3 GB); BRIN on epoch for time windows over all cells (2.6 MB). Typical queries drop from seconds to milliseconds (up to 421× faster).

![Query times with and without indexes](figures/benchmark.png)

## 6. Advanced method

The advanced method (**v2**) changes three things in the baseline, each
triggered by a diagnostic query:

```
|ln(TEC + 1) − median| > 3 · max(IQR, 0.05)
baseline = same UT hour on the 7 days before and after the epoch,
           the day itself and storm days (daily min Dst ≤ −50 nT) left out
```

| Version | Baseline window | Scale | Storm days | k | Problem it fixes |
|---|---|---|---|---|---|
| v0 (baseline) | previous 27 days | TECU | included | 1.5 | – |
| v1 | ±7 days, centred | TECU | included | 2 | seasonal lag of the trailing window |
| **v2 (advanced)** | ±7 days, centred | ln(TEC + 1) | excluded | 3 | sign bias at low TEC; storms inflating their own baseline |

The log scale follows Gulyaeva & Stanislawska (2008). The IQR floor of 0.05 stops false alarms where the baseline is almost constant
(night, poles, solar minimum). Anomalous cells are then turned into events:

1. **Cluster** each epoch with `ST_ClusterDBSCAN` (Ester et al., 1996; eps = 0, minpoints = 3); keep clusters ≥ 500,000 km².
2. **Link** clusters of the same sign in consecutive epochs when their polygons intersect (`ST_Intersects`).
3. **Events** are connected components of the links (union-find), with start, end, largest area, largest |ΔTEC| and centroid path.

## 7. Advanced method vs baseline

All variants were run on 2012 (rising solar activity), 2015 (high, after the
2014 maximum) and 2017 (declining) for both centres. Scores are pooled over the three years
(CODE / ESA):

| Method | k | False alarm (% of area, quiet days) | AUC severe vs quiet | AUC moderate vs quiet | Sign bias (pp) | Seasonal bias | Moderate storms detected (%) |
|---|---|---|---|---|---|---|---|
| Baseline v0 | 1.5 | 7.77 / 8.02 | 0.847 / 0.861 | 0.696 / 0.698 | +2.92 / +2.53 | 5.03 / 5.26 | 51 / 56 |
| Baseline v0 | 3 | 0.35 / 0.35 | 0.856 / 0.880 | 0.699 / 0.699 | +0.44 / +0.37 | 0.48 / 0.43 | 84 / 79 |
| v1 | 2 | 1.65 / 1.57 | 0.931 / 0.928 | 0.770 / 0.764 | +1.05 / +0.93 | 1.05 / 0.93 | 93 / 90 |
| **Advanced v2** | 3 | **0.73 / 0.71** | **0.943 / 0.948** | **0.843 / 0.829** | **−0.13 / −0.09** | **0.28 / 0.26** | **99 / 96** |

*AUC: how well the anomalous area per epoch separates storm epochs from quiet
epochs (Mann–Whitney). Sign bias: positive minus negative anomalous area on
storm-free epochs, averaged over months; seasonal bias: the monthly mean of its
absolute value. Moderate storms detected: share of the 73 moderate storms of
the three years whose largest anomalous area exceeds the 95th percentile of
quiet epochs, i.e. at the same 5 % false-alarm level for every method (all 16
severe storms are detected by all methods except v0 at k = 1.5, 94 %).
Source: [`results/tarama_v2.txt`](results/tarama_v2.txt).*

![Advanced method vs baseline](figures/variant_scan.png)

**Reading the comparison fairly.** Most of the baseline's false alarms come
from its low threshold: at the same k = 3 the baseline raises even fewer false
alarms than v2 (0.35 % vs 0.73 %). The gain of the advanced method is
therefore **not** fewer false alarms but:

- **better separation of storms from quiet days:** AUC 0.856 → 0.943 for severe and 0.699 → 0.843 for moderate storms (CODE, both at k = 3);
- **more storms found at the same 5 % false-alarm level:** 84 % → 99 % of moderate storms;
- **smaller sign and seasonal bias:** sign bias +0.44 → −0.13 pp, seasonal bias 0.48 → 0.28.

The selection rule was: among the variants within 0.02 of the best AUC, take
the one with the smallest sign bias. Over 2011–2018 the anomalous area during
severe storms is 12.8× (CODE) and 14.5× (ESA) that of quiet days with v2,
against 7.4× and 7.9× with v1:

![Anomalous area by geomagnetic condition, v1 vs v2](figures/storm_class.png)

## 8. Results

**Storms dominate the 8-year record.** The largest spikes of both signs line
up with the deep Dst minima.

![Daily anomalous area and Dst, 2011–2018](figures/overview_2011_2018.png)

**St. Patrick's Day storm, March 2015 (Dst −234 nT).** The positive phase
peaked on 17 March at about 15 % of the globe; the negative phase covered
**about half of the globe** on 18 March and lasted 148 hours as a single event.
CODE and ESA follow each other closely.

![St. Patrick's Day storm: anomalous area and Dst](figures/storm_timeseries.png)

![Anomalous cells at the epochs of largest positive and negative area](figures/storm_maps.png)

**Where anomalies occur.** Negative anomalies concentrate at middle to high
latitudes and positive ones at low to middle latitudes; the bands follow
geomagnetic rather than geographic latitude.

![Where anomalies occur during severe storms](figures/storm_frequency_maps.png)

**Events are tied to storms.** The catalogue holds 82,931 (CODE) and 58,758
(ESA) events. 42–44 % of large events (≥ 5 million km², ≥ 4 h) fall in storm
windows, against 16.5–18.9 % when the event series is shifted at random
(permutation test, N = 2,000, p < 0.0005).

**Storm strength explains only part of the response.** Across all 223 storms
the largest event area grows with storm strength (Spearman ρ = 0.55–0.62).
Among the 26 severe storms the relation is weak and not significant
(ρ = 0.25–0.34): storms near −145 nT leave positive events from 11 to 167
million km².

![Storm strength and the size of the ionospheric response](figures/storm_footprints.png)

**Two products, same events.** 89–96 % of large events of one centre have a
counterpart in the other, although TEC values differ by up to 40 % during
storms.

Numbers behind the figures and tables are in [`results/`](results/).

## 9. Conclusions

- **Advanced vs baseline:** the advanced detector separates severe storms from quiet days with AUC 0.94–0.95 (baseline 0.85–0.88) and finds 96–99 % of moderate storms (baseline 51–84 %), with a much smaller sign and seasonal bias.
- **Events, not pixels:** clustering and linking in PostGIS turn 8 years of anomalous cells into an event catalogue whose tie to storms is confirmed by a permutation test.
- **Big data in one database:** 452 million rows, partitioning and BRIN/B-tree indexes make the whole analysis a set of reproducible SQL and Python scripts.

**What this project adds.** It does not report new storm physics: the
patterns it recovers agree with Mendillo (2006) and Zhao et al. (2007), and
area grows with storm strength as in Gulyaeva et al. (2014). Its contribution
is methodological: it measures, against storms and on global maps, the bias of
a widely used trailing baseline,
builds a storm-attributed event catalogue from two independent GIM products,
and measures their agreement at event level.

## 10. Limitations and future work

- **Retrospective only:** the centred window uses the 7 days after each epoch. *Next:* a trailing version of v2 for near-real-time use, and a comparison with it.
- **Validation is partly circular:** storm days are defined by Dst, removed from the baseline and used again for validation. The relation holds without this step (v1), but its size may be inflated.
- **Residual positive bias at low TEC** (2017–2018, near solar minimum). *Next:* normalise by F10.7 or solar zenith angle.
- **Giant events:** linking by any intersection lets separate structures merge. *Next:* an overlap threshold (IoU) between linked clusters.
- **Coordinates and resolution:** geographic coordinates and a 2.5° × 5° grid. *Next:* magnetic coordinates, and centroid speeds corrected for the drift of local time (about 1,280 km/h at 40°).

---

## Reproducing the analysis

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
| `07_anomali_tespit.py` | anomaly detection (baseline and advanced) | 10 min |
| `08_anomali_ozet.sql`, `09_teshis.sql`, `14_asimetri.sql` | summaries and diagnostics | 1 min |
| `10_parametre_tarama.py`, `11_tarama_degerlendirme.sql` | baseline vs advanced scan | 8 min |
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

### Repository layout

```
├── 00_ … 17_            scripts, in run order
├── data/                coastlines for the maps
├── figures/             figures and the animation used here and in the report
├── results/             text and CSV outputs behind every number
└── docs/report.pdf      the full report
```

## References

- Adolfs, M., Hoque, M. M., & Shprits, Y. Y. (2022). Storm-time relative total electron content modelling using machine learning techniques. *Remote Sensing*, 14(23), 6155. https://doi.org/10.3390/rs14236155
- Cafolla, M. A., et al. (2025). Dynamics of TEC high density regions seen in JPL GIMs. *Space Weather*, 23, e2024SW004307. https://doi.org/10.1029/2024SW004307
- Cai, X., et al. (2021). Variations in thermosphere composition and ionosphere total electron content under "geomagnetically quiet" conditions at solar-minimum. *Geophysical Research Letters*, 48(11), e2021GL093300. https://doi.org/10.1029/2021GL093300
- Colonna, R., Filizzola, C., Genzano, N., Lisi, M., & Tramutoli, V. (2023). Optimal setting of earthquake-related ionospheric TEC (total electron content) anomalies detection methods: Long-term validation over the Italian region. *Geosciences*, 13(5), 150. https://doi.org/10.3390/geosciences13050150
- Díaz, F., Cerna, N., Liza, R., & Motta, B. (2026). Artificial intelligence and total electron content in earthquake-related seismo-ionospheric analysis: A mapping review. *Geomatics*, 6(4), 74. https://doi.org/10.3390/geomatics6040074
- Ester, M., Kriegel, H.-P., Sander, J., & Xu, X. (1996). A density-based algorithm for discovering clusters in large spatial databases with noise. *KDD-96*, 226–231.
- Gulyaeva, T. L., & Stanislawska, I. (2008). Derivation of a planetary ionospheric storm index. *Annales Geophysicae*, 26(9), 2645–2648. https://doi.org/10.5194/angeo-26-2645-2008
- Gulyaeva, T. L., Arikan, F., & Stanislawska, I. (2014). Probability of occurrence of planetary ionosphere storms associated with the magnetosphere disturbance storm time events. *Advances in Radio Science*, 12, 261–266. https://doi.org/10.5194/ars-12-261-2014
- Hernández-Pajares, M., et al. (2009). The IGS VTEC maps: a reliable source of ionospheric information since 1998. *Journal of Geodesy*, 83, 263–275. https://doi.org/10.1007/s00190-008-0266-1
- Lim, B. J. M., & Leong, E. C. (2019). On the detection of anomalous seismo-ionospheric behavior in the presence of space weather stimuli for large earthquakes. *Advances in Space Research*, 63(6), 1961–1978. https://doi.org/10.1016/j.asr.2018.10.020
- Lin, M., Ma, H., Zhu, X., Tu, G., Li, A., & Pan, H. (2026). TEC prediction using cross-attention spatiotemporal feature weighted BiConvLSTM and improved pre-earthquake anomaly detection. *Space Weather*, 24(6), e2025SW004787. https://doi.org/10.1029/2025SW004787
- Liu, J. Y., et al. (2009). Seismoionospheric GPS total electron content anomalies observed before the 12 May 2008 Mw7.9 Wenchuan earthquake. *Journal of Geophysical Research: Space Physics*, 114, A04320. https://doi.org/10.1029/2008JA013698
- Mendillo, M. (2006). Storms in the ionosphere: Patterns and processes for total electron content. *Reviews of Geophysics*, 44, RG4001. https://doi.org/10.1029/2005RG000193
- Meng, X., et al. (2024). Statistical characteristics of total electron content intensifications on global ionospheric maps. *Space Weather*, 22. https://doi.org/10.1029/2023SW003695
- Roma-Dollase, D., et al. (2018). Consistency of seven different GNSS global ionospheric mapping techniques during one solar cycle. *Journal of Geodesy*, 92, 691–706. https://doi.org/10.1007/s00190-017-1088-9
- Song, S., Yi, Q., Li, S., & Li, X. (2025). Ionospheric anomaly detection method based on density clustering. *ICMSP 2025*, 92–97. https://doi.org/10.1109/ICMSP68723.2025.11407802
- Wang, J., Tang, J., Xu, C., Zhang, L., & Wang, Y. (2025). Ionospheric disturbances detection based on BDS-GEO observations with Prophet model over China: A case study of May 2017 geomagnetic storm. *Journal of Geophysical Research: Space Physics*, 130(3), e2024JA033472. https://doi.org/10.1029/2024JA033472
- Yang, Z., et al. (2020). Global view of ionospheric disturbance impacts on kinematic GPS positioning solutions during the 2015 St. Patrick's Day storm. *Journal of Geophysical Research: Space Physics*, 125(7), e2019JA027681. https://doi.org/10.1029/2019JA027681
- Zhao, B., Wan, W., Liu, L., & Mao, T. (2007). Morphology in the total electron content under geomagnetic disturbed conditions: results from global ionospheric maps. *Annales Geophysicae*, 25, 1555–1568. https://doi.org/10.5194/angeo-25-1555-2007

The full report (`docs/report.pdf`) lists all references.
