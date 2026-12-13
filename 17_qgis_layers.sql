-- 17_qgis_layers.sql
-- Layers for a QGIS Temporal Controller animation of one storm.
-- Creates three tables (they replace earlier versions of themselves):
--   qgis_storm_cells     one polygon per anomalous GIM cell and epoch
--   qgis_storm_clusters  the ST_ClusterDBSCAN clusters of 12 (one row per cluster)
--   qgis_subsolar        the subsolar point at each epoch (where local noon is)
-- Every row has epok_baslangic / epok_bitis for the Temporal Controller.
--
-- Run (PowerShell):
--   & $psql -U postgres -d ionosfer -f 17_qgis_layers.sql
-- Another storm or centre:
--   & $psql -U postgres -d ionosfer -v baslangic=2017-09-06 -v bitis=2017-09-12 -v merkez=2 -f 17_qgis_layers.sql
\encoding UTF8
\set ON_ERROR_STOP on

\if :{?baslangic}
\else
  \set baslangic 2015-03-15
\endif
\if :{?bitis}
\else
  \set bitis 2015-03-22
\endif
\if :{?merkez}
\else
  \set merkez 1
\endif

\echo 'Window:' :baslangic '..' :bitis ' centre id:' :merkez

-- Epochs of the window and how long each map is valid (until the next map)
DROP TABLE IF EXISTS qgis_epok;
CREATE TEMP TABLE qgis_epok AS
SELECT epok AS epok_baslangic,
       coalesce(lead(epok) OVER (ORDER BY epok), epok + interval '1 hour') AS epok_bitis,
       100.0 * alan_pozitif_km2 / nullif(alan_gecerli_km2, 0) AS pozitif_yuzde,
       100.0 * alan_negatif_km2 / nullif(alan_gecerli_km2, 0) AS negatif_yuzde
FROM anomali_ozet
WHERE merkez_id = :merkez
  AND epok >= :'baslangic'::timestamptz AND epok < :'bitis'::timestamptz;

DROP TABLE IF EXISTS qgis_storm_cells;
CREATE TABLE qgis_storm_cells AS
SELECT row_number() OVER (ORDER BY a.epok, a.hucre_id)::int AS id,
       a.merkez_id,
       e.epok_baslangic,
       e.epok_bitis,
       a.hucre_id,
       a.isaret,
       CASE a.isaret WHEN 1 THEN 'positive' ELSE 'negative' END AS isaret_ad,
       round((a.tec * 0.1)::numeric, 1)                      AS tec_tecu,
       round((a.medyan * 0.1)::numeric, 1)                   AS medyan_tecu,
       round(((a.tec - a.medyan) * 0.1)::numeric, 1)         AS dtec_tecu,
       CASE WHEN a.medyan > 0
            THEN round((100.0 * (a.tec - a.medyan) / a.medyan)::numeric, 1) END AS dtec_yuzde,
       h.hucre::geometry(MultiPolygon, 4326)                 AS geom
FROM tec_anomali a
JOIN qgis_epok e ON e.epok_baslangic = a.epok
JOIN gim_hucre h ON h.hucre_id = a.hucre_id
WHERE a.merkez_id = :merkez;
ALTER TABLE qgis_storm_cells ADD PRIMARY KEY (id);
CREATE INDEX ON qgis_storm_cells USING gist (geom);
CREATE INDEX ON qgis_storm_cells (epok_baslangic);

DROP TABLE IF EXISTS qgis_storm_clusters;
CREATE TABLE qgis_storm_clusters AS
SELECT row_number() OVER (ORDER BY k.epok, k.isaret)::int AS id,
       k.merkez_id,
       e.epok_baslangic,
       e.epok_bitis,
       k.isaret,
       CASE k.isaret WHEN 1 THEN 'positive' ELSE 'negative' END AS isaret_ad,
       k.olay_id,
       round((k.alan_km2 / 1e6)::numeric, 2)    AS alan_milyon_km2,
       round(k.max_abs_dtec_tecu::numeric, 1)   AS max_abs_dtec_tecu,
       k.geom::geometry(MultiPolygon, 4326)     AS geom
FROM anomali_kume k
JOIN qgis_epok e ON e.epok_baslangic = k.epok
WHERE k.merkez_id = :merkez;
ALTER TABLE qgis_storm_clusters ADD PRIMARY KEY (id);
CREATE INDEX ON qgis_storm_clusters USING gist (geom);

-- Subsolar point (approximate solar declination and equation of time, NOAA)
DROP TABLE IF EXISTS qgis_subsolar;
CREATE TABLE qgis_subsolar AS
WITH g AS (
    SELECT epok_baslangic, epok_bitis, pozitif_yuzde, negatif_yuzde,
           2 * pi() / 365.0 * (extract(doy FROM epok_baslangic) - 1
                               + extract(hour FROM epok_baslangic) / 24.0) AS gam,
           extract(hour FROM epok_baslangic) * 60 + extract(minute FROM epok_baslangic) AS ut_min
    FROM qgis_epok),
s AS (
    SELECT *,
           degrees(0.006918 - 0.399912 * cos(gam) + 0.070257 * sin(gam)
                   - 0.006758 * cos(2 * gam) + 0.000907 * sin(2 * gam)
                   - 0.002697 * cos(3 * gam) + 0.00148 * sin(3 * gam)) AS dek,
           229.18 * (0.000075 + 0.001868 * cos(gam) - 0.032077 * sin(gam)
                     - 0.014615 * cos(2 * gam) - 0.040849 * sin(2 * gam)) AS eqt
    FROM g)
SELECT row_number() OVER (ORDER BY epok_baslangic)::int AS id,
       epok_baslangic, epok_bitis,
       round(pozitif_yuzde::numeric, 1) AS pozitif_yuzde,
       round(negatif_yuzde::numeric, 1) AS negatif_yuzde,
       to_char(epok_baslangic AT TIME ZONE 'UTC', 'DD Mon YYYY HH24:MI') || ' UT' AS etiket,
       ST_SetSRID(ST_MakePoint(
           ((-(ut_min - 720 + eqt) / 4.0 + 540)::numeric % 360) - 180, dek), 4326)::geometry(Point, 4326) AS geom
FROM s;
ALTER TABLE qgis_subsolar ADD PRIMARY KEY (id);

ANALYZE qgis_storm_cells;
ANALYZE qgis_storm_clusters;
ANALYZE qgis_subsolar;

\echo '=== Layer sizes ==='
SELECT 'qgis_storm_cells' AS katman, count(*) AS satir, min(epok_baslangic), max(epok_bitis) FROM qgis_storm_cells
UNION ALL
SELECT 'qgis_storm_clusters', count(*), min(epok_baslangic), max(epok_bitis) FROM qgis_storm_clusters
UNION ALL
SELECT 'qgis_subsolar', count(*), min(epok_baslangic), max(epok_bitis) FROM qgis_subsolar;
