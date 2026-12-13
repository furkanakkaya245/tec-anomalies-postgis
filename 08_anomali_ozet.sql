\encoding UTF8
-- 08_anomali_ozet.sql
-- 07_anomali_tespit.py sonuçlarının ilk değerlendirmesi.
--   psql -U postgres -d ionosfer -f 08_anomali_ozet.sql -o anomali_ozet.txt
-- Oranlar ALAN ağırlıklıdır: anomali alanı / tabanı hesaplanabilen alan.
-- Fırtına penceresi: Dst minimumundan 24 saat önce ile 48 saat sonra arası
-- (ana faz + ertesi günkü negatif faz).

\pset pager off
SET timezone = 'UTC';

\echo '=== 1) Kullanılan parametreler ==='
SELECT m.kod, c.yil, c.pencere_tipi, c.pencere_gun, c.k, c.min_gun, c.min_iqr_tecu, c.anomali_satir,
       round(c.sure_sn::numeric) AS sure_sn, c.calisma_zamani
FROM anomali_calisma c JOIN merkez m USING (merkez_id)
WHERE c.calisma_id IN (SELECT max(calisma_id) FROM anomali_calisma GROUP BY merkez_id, yil)
ORDER BY 1, 2;

\echo '=== 2) Merkez ve yıl bazında anomali alanı (%) ==='
SELECT m.kod, extract(year FROM o.epok)::int AS yil, count(*) AS epok,
       round((100 * sum(o.alan_pozitif_km2) / sum(o.alan_gecerli_km2))::numeric, 2) AS pozitif_yuzde,
       round((100 * sum(o.alan_negatif_km2) / sum(o.alan_gecerli_km2))::numeric, 2) AS negatif_yuzde
FROM anomali_ozet o JOIN merkez m USING (merkez_id)
WHERE o.alan_gecerli_km2 > 0
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '=== 3) ASIL TEST: sakin gün / orta fırtına / şiddetli fırtına ayrımı ==='
\echo '    Beklenen: anomali alanı sakin günlerde en düşük, şiddetli fırtınalarda en yüksek.'
WITH ep AS (
    SELECT o.merkez_id, o.alan_gecerli_km2 AS g, o.alan_pozitif_km2 AS p, o.alan_negatif_km2 AS n,
           CASE
             WHEN EXISTS (SELECT 1 FROM firtina_olay f
                          WHERE f.sinif = 'siddetli'
                            AND o.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours'))
                  THEN '3 siddetli firtina'
             WHEN EXISTS (SELECT 1 FROM firtina_olay f
                          WHERE f.sinif = 'orta' AND f.esik_alti_saat >= 3
                            AND o.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours'))
                  THEN '2 orta firtina'
             WHEN (o.epok AT TIME ZONE 'UTC')::date IN (SELECT gun FROM sakin_gun)
                  THEN '1 sakin gun'
             ELSE '4 diger'
           END AS durum
    FROM anomali_ozet o
    WHERE o.alan_gecerli_km2 > 0
)
SELECT m.kod, durum, count(*) AS epok,
       round((100 * sum(p) / sum(g))::numeric, 2) AS pozitif_yuzde,
       round((100 * sum(n) / sum(g))::numeric, 2) AS negatif_yuzde,
       round((100 * sum(p + n) / sum(g))::numeric, 2) AS toplam_yuzde
FROM ep JOIN merkez m USING (merkez_id)
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '=== 4) St. Patrick fırtınası: 15-21 Mart 2015, ortak çift saatler, anomali alanı (%) ==='
SELECT o.epok,
       (SELECT d.dst_nt FROM dst_saatlik d WHERE d.zaman = o.epok) AS dst,
       round((100 * max(o.alan_pozitif_km2 / o.alan_gecerli_km2) FILTER (WHERE o.merkez_id = 1))::numeric, 1) AS codg_poz,
       round((100 * max(o.alan_negatif_km2 / o.alan_gecerli_km2) FILTER (WHERE o.merkez_id = 1))::numeric, 1) AS codg_neg,
       round((100 * max(o.alan_pozitif_km2 / o.alan_gecerli_km2) FILTER (WHERE o.merkez_id = 2))::numeric, 1) AS esag_poz,
       round((100 * max(o.alan_negatif_km2 / o.alan_gecerli_km2) FILTER (WHERE o.merkez_id = 2))::numeric, 1) AS esag_neg
FROM anomali_ozet o
WHERE o.epok >= '2015-03-15 00:00+00' AND o.epok < '2015-03-22 00:00+00'
  AND extract(hour FROM o.epok)::int % 2 = 0
  AND o.alan_gecerli_km2 > 0
GROUP BY o.epok ORDER BY o.epok;

\echo '=== 5) En büyük pozitif ve negatif anomali alanına sahip 10 epok (merkez başına) ==='
\echo '    Sütun "firtina": epok bir fırtına penceresine düşüyorsa sınıfı ve min Dst. Boşsa fırtına dışı.'
WITH sirali AS (
    SELECT o.*, 'pozitif' AS tur, o.alan_pozitif_km2 / o.alan_gecerli_km2 AS oran,
           row_number() OVER (PARTITION BY o.merkez_id ORDER BY o.alan_pozitif_km2 / o.alan_gecerli_km2 DESC) AS sira
    FROM anomali_ozet o WHERE o.n_gecerli >= 4600
    UNION ALL
    SELECT o.*, 'negatif', o.alan_negatif_km2 / o.alan_gecerli_km2,
           row_number() OVER (PARTITION BY o.merkez_id ORDER BY o.alan_negatif_km2 / o.alan_gecerli_km2 DESC)
    FROM anomali_ozet o WHERE o.n_gecerli >= 4600
)
SELECT m.kod, s.tur, s.sira, s.epok, round((100 * s.oran)::numeric, 1) AS alan_yuzde,
       (SELECT f.sinif || ' (' || f.min_dst || ' nT)' FROM firtina_olay f
         WHERE s.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours')
         ORDER BY f.min_dst LIMIT 1) AS firtina
FROM sirali s JOIN merkez m USING (merkez_id)
WHERE s.sira <= 10
ORDER BY m.kod, s.tur DESC, s.sira;
