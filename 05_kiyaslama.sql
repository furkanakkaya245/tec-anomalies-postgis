\encoding UTF8
-- 05_kiyaslama.sql
-- Rapor için performans karşılaştırması. Aynı dosyayı iki kez çalıştırın:
--   1) indeksler YOKKEN:  psql -U postgres -d ionosfer -f 05_kiyaslama.sql -o kiyaslama_indekssiz.txt
--   2) 03_indeksler.sql'den SONRA:  ... -o kiyaslama_indeksli.txt
-- Her sorgu iki kez çalışır: ilki diskten okur (soğuk), ikincisi önbellekten (sıcak).
-- Raporda "Execution Time" satırlarını ve plan türünü (Seq Scan / Index Scan / Bitmap) karşılaştırın.

\pset pager off
SELECT now() AS calisma_zamani,
       (SELECT count(*) FROM pg_indexes WHERE tablename LIKE 'tec_olcum%') AS tec_olcum_indeks_sayisi;

-- S1: Tek hücrenin bir yıllık zaman serisi (Ankara düğümü 40K 30D, hucre_id 1410, CODE)
--     Eşik / kayan medyan hesabının temel erişim deseni.
\echo '=== S1: tek hücre, 2015, CODE ==='
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT count(*), avg(tec) FROM tec_olcum
WHERE merkez_id = 1 AND hucre_id = 1410
  AND epok >= '2015-01-01 00:00+00' AND epok < '2016-01-01 00:00+00';
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT count(*), avg(tec) FROM tec_olcum
WHERE merkez_id = 1 AND hucre_id = 1410
  AND epok >= '2015-01-01 00:00+00' AND epok < '2016-01-01 00:00+00';

-- S2: Aynı sorgu, zaman filtresi OLMADAN — partition budamasının (pruning) etkisi:
--     planda kaç partition tarandığına bakın.
\echo '=== S2: tek hücre, tüm yıllar (zaman filtresi yok) ==='
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT count(*), avg(tec) FROM tec_olcum
WHERE merkez_id = 1 AND hucre_id = 1410;

-- S3: Fırtına penceresi — 17-18 Mart 2015'teki tüm haritalar (BRIN'in hedefi)
\echo '=== S3: fırtına penceresi, 48 saat, tüm hücreler ==='
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT merkez_id, count(*), avg(tec) FROM tec_olcum
WHERE epok >= '2015-03-17 00:00+00' AND epok < '2015-03-19 00:00+00'
GROUP BY merkez_id;
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT merkez_id, count(*), avg(tec) FROM tec_olcum
WHERE epok >= '2015-03-17 00:00+00' AND epok < '2015-03-19 00:00+00'
GROUP BY merkez_id;

-- S4: Mekânsal + zamansal — Türkiye kutusundaki hücreler, tek epok (GiST + zaman)
\echo '=== S4: Türkiye kutusu, tek epok ==='
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT o.merkez_id, avg(o.tec) FROM tec_olcum o
JOIN gim_hucre h USING (hucre_id)
WHERE ST_Intersects(h.hucre, ST_MakeEnvelope(26, 36, 45, 42, 4326))
  AND o.epok = '2015-03-17 18:00+00'
GROUP BY o.merkez_id;
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT o.merkez_id, avg(o.tec) FROM tec_olcum o
JOIN gim_hucre h USING (hucre_id)
WHERE ST_Intersects(h.hucre, ST_MakeEnvelope(26, 36, 45, 42, 4326))
  AND o.epok = '2015-03-17 18:00+00'
GROUP BY o.merkez_id;
