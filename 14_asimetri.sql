\encoding UTF8
-- 14_asimetri.sql
-- Pozitif/negatif anomali asimetrisinin kaynağını test eder.
--   psql -U postgres -d ionosfer -f 14_asimetri.sql -o asimetri.txt
-- Hipotez: TEC sıfırın altına inemez; mutlak eşik (k·IQR, IQR >= 1 TECU) düşük TEC'te
-- negatif anomaliyi zorlaştırır. Doğruysa poz/neg oranı düşük tabanda yüksek,
-- yüksek tabanda 1'e yakın olmalı.

\pset pager off
SET timezone = 'UTC';
SET work_mem = '256MB';

\echo '=== A) Taban TEC düzeyine göre pozitif / negatif anomali sayısı (CODE, tüm yıllar) ==='
SELECT CASE WHEN medyan < 50  THEN '1)  0-5 TECU'
            WHEN medyan < 100 THEN '2)  5-10 TECU'
            WHEN medyan < 200 THEN '3) 10-20 TECU'
            WHEN medyan < 400 THEN '4) 20-40 TECU'
            ELSE                   '5) 40+ TECU' END AS taban_tec,
       count(*) FILTER (WHERE isaret = 1)  AS pozitif,
       count(*) FILTER (WHERE isaret = -1) AS negatif,
       round(count(*) FILTER (WHERE isaret = 1)::numeric
             / nullif(count(*) FILTER (WHERE isaret = -1), 0), 2) AS poz_neg_orani
FROM tec_anomali
WHERE merkez_id = 1
GROUP BY 1 ORDER BY 1;

\echo '=== B) Aynı tablo, yıl bazında yalnızca poz/neg oranı (CODE) ==='
SELECT extract(year FROM epok)::int AS yil,
       round(count(*) FILTER (WHERE isaret = 1 AND medyan < 100)::numeric
             / nullif(count(*) FILTER (WHERE isaret = -1 AND medyan < 100), 0), 2) AS oran_taban_0_10,
       round(count(*) FILTER (WHERE isaret = 1 AND medyan >= 200)::numeric
             / nullif(count(*) FILTER (WHERE isaret = -1 AND medyan >= 200), 0), 2) AS oran_taban_20_ustu,
       round(100.0 * count(*) FILTER (WHERE medyan < 100) / count(*), 1) AS dusuk_tabandaki_anomali_yuzde
FROM tec_anomali
WHERE merkez_id = 1
GROUP BY 1 ORDER BY 1;

\echo '=== C) ESA 18 Şubat 2011 18 UT: fırtına dışında dünyanın yarısı pozitif — iki merkez ve jeomanyetik durum ==='
SELECT o.epok, m.kod,
       round((100 * o.alan_pozitif_km2 / o.alan_gecerli_km2)::numeric, 1) AS pozitif_yuzde,
       round((100 * o.alan_negatif_km2 / o.alan_gecerli_km2)::numeric, 1) AS negatif_yuzde,
       (SELECT d.dst_nt FROM dst_saatlik d WHERE d.zaman = o.epok)  AS dst,
       (SELECT k.kp FROM kp_3saat k WHERE k.aralik @> o.epok)        AS kp
FROM anomali_ozet o JOIN merkez m USING (merkez_id)
WHERE o.epok BETWEEN '2011-02-18 10:00+00' AND '2011-02-19 02:00+00'
  AND extract(hour FROM o.epok)::int % 2 = 0
ORDER BY o.epok, m.kod;
