\encoding UTF8
-- 06_jeomanyetik.sql
-- Dst, Kp ve fırtına listesini yükler; Dst'den fırtına olaylarını ve Kp'den sakin günleri türetir.
-- ion_postgis klasöründen çalıştırın (CSV yolları buna göre görelidir):
--   psql -U postgres -d ionosfer -f 06_jeomanyetik.sql -o jeomanyetik_kontrol.txt
-- Birden fazla kez çalıştırılabilir: tablolar boşaltılıp yeniden doldurulur.
-- CSV dosyalarınız başka yerdeyse aşağıdaki üç \copy satırındaki yolları değiştirin.

\set ON_ERROR_STOP on
SET timezone = 'UTC';

-- ---------------------------------------------------------------------------
-- 1) Tablolar
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dst_saatlik (
    zaman   timestamptz PRIMARY KEY,   -- saatlik aralığın başlangıcı (UT)
    dst_nt  smallint    NOT NULL
);

CREATE TABLE IF NOT EXISTS kp_3saat (
    baslangic  timestamptz PRIMARY KEY,  -- 3 saatlik aralığın başlangıcı (UT)
    kp         real        NOT NULL,     -- ondalık: 1- = 0.667, 1o = 1.0, 1+ = 1.333
    ap         smallint,
    kesin      boolean,                  -- GFZ "definitive" bayrağı
    aralik     tstzrange   NOT NULL      -- [baslangic, baslangic + 3 saat)
);

-- Kendi ürettiğiniz şiddetli fırtına listesi (firtinalar.csv)
CREATE TABLE IF NOT EXISTS firtina_listesi (
    firtina_id  serial PRIMARY KEY,
    baslangic   timestamptz NOT NULL,
    bitis       timestamptz NOT NULL,
    min_dst     smallint    NOT NULL,
    min_zaman   timestamptz NOT NULL,
    aralik      tstzrange   NOT NULL     -- [baslangic, bitis]
);

-- ---------------------------------------------------------------------------
-- 2) Yükleme (geçici ara tablolar üzerinden)
-- ---------------------------------------------------------------------------
CREATE TEMP TABLE dst_ham (yil int, ay int, gun int, saat_utc int, dst_nt int);
CREATE TEMP TABLE kp_ham  (yil int, ay int, gun int, saat_bas_utc numeric, kp numeric, ap int, definitive int);
CREATE TEMP TABLE frt_ham (baslangic timestamp, bitis timestamp, min_nt int, min_zaman timestamp);

\copy dst_ham FROM '../dst/dst_saatlik.csv' WITH (FORMAT csv, HEADER true)
\copy kp_ham  FROM '../kp/kp_2011_2018.csv' WITH (FORMAT csv, HEADER true)
\copy frt_ham FROM '../dst/firtinalar.csv'  WITH (FORMAT csv, HEADER true)

BEGIN;
TRUNCATE dst_saatlik, kp_3saat;
TRUNCATE firtina_listesi RESTART IDENTITY;

INSERT INTO dst_saatlik (zaman, dst_nt)
SELECT make_timestamptz(yil, ay, gun, saat_utc, 0, 0, 'UTC'), dst_nt
FROM dst_ham;

INSERT INTO kp_3saat (baslangic, kp, ap, kesin, aralik)
SELECT b, kp, ap, definitive = 1, tstzrange(b, b + interval '3 hours', '[)')
FROM (SELECT make_timestamptz(yil, ay, gun, floor(saat_bas_utc)::int,
                              round((saat_bas_utc - floor(saat_bas_utc)) * 60)::int, 0, 'UTC') AS b,
             kp, ap, definitive
      FROM kp_ham) x;

INSERT INTO firtina_listesi (baslangic, bitis, min_dst, min_zaman, aralik)
SELECT baslangic AT TIME ZONE 'UTC', bitis AT TIME ZONE 'UTC', min_nt, min_zaman AT TIME ZONE 'UTC',
       tstzrange(baslangic AT TIME ZONE 'UTC', bitis AT TIME ZONE 'UTC', '[]')
FROM frt_ham
ORDER BY baslangic;
COMMIT;

CREATE INDEX IF NOT EXISTS kp_3saat_aralik_gist ON kp_3saat USING gist (aralik);
CREATE INDEX IF NOT EXISTS firtina_listesi_aralik_gist ON firtina_listesi USING gist (aralik);
ANALYZE dst_saatlik; ANALYZE kp_3saat; ANALYZE firtina_listesi;

-- ---------------------------------------------------------------------------
-- 3) Dst'den türetilen fırtına olayları ("gaps and islands")
--    Dst <= -50 nT olan saatler, aralarında en fazla 6 saat boşluk varsa
--    aynı olayda birleştirilir. Sınıf (Gonzalez ve diğ. 1994):
--    orta: -50 ile -100 nT arası, şiddetli: <= -100 nT.
--    Eşikleri değiştirmek için görünümü yeniden oluşturun.
-- ---------------------------------------------------------------------------
DROP MATERIALIZED VIEW IF EXISTS firtina_olay;
CREATE MATERIALIZED VIEW firtina_olay AS
WITH alt AS (
    SELECT zaman, dst_nt FROM dst_saatlik WHERE dst_nt <= -50
), isaretli AS (
    SELECT zaman, dst_nt,
           CASE WHEN zaman - lag(zaman) OVER (ORDER BY zaman) <= interval '6 hours' THEN 0 ELSE 1 END AS yeni
    FROM alt
), numarali AS (
    SELECT zaman, dst_nt, sum(yeni) OVER (ORDER BY zaman) AS olay_no
    FROM isaretli
)
SELECT olay_no::int                                                AS olay_id,
       min(zaman)                                                  AS baslangic,
       max(zaman) + interval '1 hour'                              AS bitis,
       min(dst_nt)                                                 AS min_dst,
       (array_agg(zaman ORDER BY dst_nt, zaman))[1]                AS min_zaman,
       count(*)                                                    AS esik_alti_saat,
       CASE WHEN min(dst_nt) <= -100 THEN 'siddetli' ELSE 'orta' END AS sinif,
       tstzrange(min(zaman), max(zaman) + interval '1 hour', '[)') AS aralik
FROM numarali
GROUP BY olay_no
ORDER BY baslangic;

CREATE UNIQUE INDEX firtina_olay_id_uidx ON firtina_olay (olay_id);
CREATE INDEX firtina_olay_aralik_gist ON firtina_olay USING gist (aralik);

-- ---------------------------------------------------------------------------
-- 4) Sakin günler: gün boyunca tüm Kp <= 2o (2.0) ve en düşük Dst > -30 nT
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW sakin_gun AS
SELECT k.gun, k.max_kp, d.min_dst
FROM (SELECT (baslangic AT TIME ZONE 'UTC')::date AS gun, max(kp) AS max_kp, count(*) AS n
      FROM kp_3saat GROUP BY 1) k
JOIN (SELECT (zaman AT TIME ZONE 'UTC')::date AS gun, min(dst_nt) AS min_dst, count(*) AS n
      FROM dst_saatlik GROUP BY 1) d USING (gun)
WHERE k.n = 8 AND d.n = 24
  AND k.max_kp <= 2.0
  AND d.min_dst > -30;

-- ---------------------------------------------------------------------------
-- 5) Kontroller
-- ---------------------------------------------------------------------------
\echo '=== Satır sayıları ve aralıklar (beklenen: Dst 70128 saat, Kp 23376 aralık, liste 26 fırtına) ==='
SELECT 'dst_saatlik' AS tablo, count(*) AS satir, min(zaman) AS ilk, max(zaman) AS son FROM dst_saatlik
UNION ALL SELECT 'kp_3saat', count(*), min(baslangic), max(baslangic) FROM kp_3saat
UNION ALL SELECT 'firtina_listesi', count(*), min(baslangic), max(bitis) FROM firtina_listesi;

\echo '=== Eksik Dst saatleri (boş olmalı) ==='
SELECT g AS eksik_saat
FROM generate_series('2011-01-01 00:00+00'::timestamptz, '2018-12-31 23:00+00', interval '1 hour') g
LEFT JOIN dst_saatlik d ON d.zaman = g
WHERE d.zaman IS NULL
LIMIT 20;

\echo '=== Türetilen olaylar: sınıf ve yıl bazında ==='
SELECT extract(year FROM baslangic)::int AS yil,
       count(*) FILTER (WHERE sinif = 'orta')     AS orta,
       count(*) FILTER (WHERE sinif = 'siddetli') AS siddetli
FROM firtina_olay GROUP BY 1 ORDER BY 1;

\echo '=== Sizin listeniz ile türetilen şiddetli olayların eşleşmesi ==='
SELECT count(*) AS liste,
       count(*) FILTER (WHERE EXISTS (
           SELECT 1 FROM firtina_olay o WHERE o.sinif = 'siddetli' AND o.aralik && l.aralik)) AS eslesen
FROM firtina_listesi l;

\echo '=== En şiddetli 10 olay ==='
SELECT olay_id, baslangic, bitis, min_dst, min_zaman, esik_alti_saat, sinif
FROM firtina_olay ORDER BY min_dst LIMIT 10;

\echo '=== Sakin gün sayısı (yıl bazında) ==='
SELECT extract(year FROM gun)::int AS yil, count(*) AS sakin_gun FROM sakin_gun GROUP BY 1 ORDER BY 1;

\echo '=== ESA eksik haritaları sırasında jeomanyetik durum ==='
SELECT t.epok,
       (SELECT d.dst_nt FROM dst_saatlik d WHERE d.zaman = t.epok) AS dst_nt,
       (SELECT k.kp FROM kp_3saat k WHERE k.aralik @> t.epok)      AS kp,
       (SELECT o.sinif || ' (min ' || o.min_dst || ' nT)' FROM firtina_olay o
         WHERE o.aralik && tstzrange(t.epok - interval '24 hours', t.epok + interval '24 hours')
         ORDER BY o.min_dst LIMIT 1)                                AS yakin_firtina_24sa
FROM (VALUES ('2011-11-26 10:00+00'::timestamptz),
             ('2012-11-14 06:00+00'),
             ('2013-03-28 02:00+00')) AS t(epok);
