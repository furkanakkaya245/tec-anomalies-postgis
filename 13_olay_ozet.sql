\encoding UTF8
-- 13_olay_ozet.sql
-- Anomali olay kataloğunun özeti (12_kume_olay.py sonrası).
--   psql -U postgres -d ionosfer -f 13_olay_ozet.sql -o olay_ozet.txt
--
-- "Büyük olay": en büyük alanı >= 5 milyon km² (Dünya yüzeyinin ~%1'i) VE süresi >= 4 saat.
-- Fırtına penceresi: Dst minimumundan 24 saat önce ile 48 saat sonra arası.

\pset pager off
SET client_min_messages = warning;
SET timezone = 'UTC';
SET work_mem = '256MB';

\echo '=== 1) Kullanılan kümeleme parametreleri (merkez başına son çalıştırma) ==='
SELECT m.kod, c.yillar, c.minpoints, c.min_alan_km2, c.max_bosluk_saat, c.kume_sayisi, c.olay_sayisi,
       round(c.sure_sn::numeric) AS sure_sn
FROM kume_calisma c JOIN merkez m USING (merkez_id)
WHERE c.calisma_id IN (SELECT max(calisma_id) FROM kume_calisma GROUP BY merkez_id)
ORDER BY 1;

\echo '=== 2) Yıl ve işarete göre olay sayıları (tümü / büyük) ==='
SELECT m.kod, extract(year FROM o.baslangic)::int AS yil,
       count(*) FILTER (WHERE o.isaret = 1)  AS pozitif,
       count(*) FILTER (WHERE o.isaret = -1) AS negatif,
       count(*) FILTER (WHERE o.isaret = 1  AND o.max_alan_km2 >= 5e6 AND o.sure_saat >= 4) AS buyuk_pozitif,
       count(*) FILTER (WHERE o.isaret = -1 AND o.max_alan_km2 >= 5e6 AND o.sure_saat >= 4) AS buyuk_negatif
FROM anomali_olay o JOIN merkez m USING (merkez_id)
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '=== 3) OLAY DÜZEYİNDE DOĞRULAMA: büyük olayların ne kadarı fırtına penceresine düşüyor? ==='
\echo '    Karşılaştırma ölçütü: fırtına pencerelerinin toplam süreye oranı (rastgele beklenti).'
WITH donem AS (
    SELECT min(epok) AS bas, max(epok) AS bit FROM anomali_ozet
), pencere AS (
    SELECT f.sinif, tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours') AS r
    FROM firtina_olay f, donem d
    WHERE f.min_zaman BETWEEN d.bas AND d.bit
      AND (f.sinif = 'siddetli' OR f.esik_alti_saat >= 3)
), kapsama AS (
    SELECT
      (SELECT sum(extract(epoch FROM upper(r) - lower(r))) FROM unnest((SELECT range_agg(r) FROM pencere)) r)
        / extract(epoch FROM (SELECT bit - bas FROM donem)) AS tum_firtina,
      (SELECT sum(extract(epoch FROM upper(r) - lower(r))) FROM unnest((SELECT range_agg(r) FROM pencere WHERE sinif = 'siddetli')) r)
        / extract(epoch FROM (SELECT bit - bas FROM donem)) AS siddetli
)
SELECT m.kod,
       CASE o.isaret WHEN 1 THEN 'pozitif' ELSE 'negatif' END AS isaret,
       count(*) AS buyuk_olay,
       round(100.0 * count(*) FILTER (WHERE o.firtina_sinif IS NOT NULL) / count(*), 1) AS firtinada_yuzde,
       round(100.0 * count(*) FILTER (WHERE o.firtina_sinif = 'siddetli') / count(*), 1) AS siddetlide_yuzde,
       round((100 * (SELECT tum_firtina FROM kapsama))::numeric, 1) AS beklenti_tum_yuzde,
       round((100 * (SELECT siddetli FROM kapsama))::numeric, 1)    AS beklenti_siddetli_yuzde
FROM anomali_olay o JOIN merkez m USING (merkez_id)
WHERE o.max_alan_km2 >= 5e6 AND o.sure_saat >= 4
GROUP BY 1, 2, o.isaret ORDER BY 1, o.isaret DESC;

\echo '=== 4) Büyüklüğe göre ilk 15 olay (ortalama alan x süre) ==='
SELECT m.kod, o.olay_id, CASE o.isaret WHEN 1 THEN '+' ELSE '-' END AS isr,
       o.baslangic, round(o.sure_saat::numeric) AS sure_sa,
       round((o.max_alan_km2 / 1e6)::numeric, 1) AS max_alan_mkm2,
       round((100 * o.max_alan_km2 / 5.1e8)::numeric, 1) AS dunya_yuzde,
       round(o.max_abs_dtec_tecu::numeric, 1) AS max_dtec_tecu,
       o.firtina_sinif, o.firtina_min_dst AS min_dst
FROM anomali_olay o JOIN merkez m USING (merkez_id)
ORDER BY o.ort_alan_km2 * greatest(o.sure_saat, 1) DESC
LIMIT 15;

\echo '=== 5) Her şiddetli fırtınanın iyonosferik izi (en büyük pozitif ve negatif olay, CODE) ==='
SELECT f.olay_id AS firtina, f.min_zaman, f.min_dst,
       max(o.max_alan_km2) FILTER (WHERE o.isaret = 1)  / 1e6 AS poz_max_alan_mkm2,
       max(o.sure_saat)    FILTER (WHERE o.isaret = 1)        AS poz_max_sure_sa,
       max(o.max_alan_km2) FILTER (WHERE o.isaret = -1) / 1e6 AS neg_max_alan_mkm2,
       max(o.sure_saat)    FILTER (WHERE o.isaret = -1)       AS neg_max_sure_sa
FROM firtina_olay f
LEFT JOIN anomali_olay o
  ON o.merkez_id = 1 AND o.firtina_olay_id = f.olay_id
WHERE f.sinif = 'siddetli'
  AND f.min_zaman BETWEEN (SELECT min(epok) FROM anomali_ozet) AND (SELECT max(epok) FROM anomali_ozet)
GROUP BY f.olay_id, f.min_zaman, f.min_dst
ORDER BY f.min_dst;

\echo '=== 6) CODE - ESA olay uyumu: büyük olayın diğer merkezde aynı işaretli, aynı epokta ==='
\echo '    kesişen bir kümesi var mı? (yalnızca ortak çift saatler karşılaştırılabilir)'
SELECT ma.kod AS merkez, CASE oa.isaret WHEN 1 THEN 'pozitif' ELSE 'negatif' END AS isaret,
       count(*) AS buyuk_olay,
       round(100.0 * count(*) FILTER (WHERE EXISTS (
           SELECT 1
           FROM anomali_kume ka
           JOIN anomali_kume kb
             ON kb.merkez_id = 3 - ka.merkez_id          -- diğer merkez (1 <-> 2), indeks kullanılabilsin
            AND kb.epok = ka.epok AND kb.isaret = ka.isaret
            AND ST_Intersects(ka.geom, kb.geom)
           WHERE ka.olay_id = oa.olay_id)) / count(*), 1) AS diger_merkezde_bulunan_yuzde
FROM anomali_olay oa JOIN merkez ma USING (merkez_id)
WHERE oa.max_alan_km2 >= 5e6 AND oa.sure_saat >= 4
GROUP BY 1, 2, oa.isaret ORDER BY 1, oa.isaret DESC;

\echo '=== 7) Hareket: büyük ve en az 3 epoklu olaylarda ağırlık merkezinin enlem yönü ==='
\echo '    ekvatora doğru: |son enlem| <= |ilk enlem| - 5°; kutba doğru: tersi; diğerleri: belirsiz'
SELECT m.kod, CASE o.isaret WHEN 1 THEN 'pozitif' ELSE 'negatif' END AS isaret,
       count(*) AS olay,
       count(*) FILTER (WHERE abs(o.son_enlem) <= abs(o.bas_enlem) - 5) AS ekvatora_dogru,
       count(*) FILTER (WHERE abs(o.son_enlem) >= abs(o.bas_enlem) + 5) AS kutba_dogru,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY o.ort_hiz_km_saat)::numeric) AS medyan_hiz_km_saat,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY o.net_yer_degistirme_km)::numeric) AS medyan_net_km
FROM anomali_olay o JOIN merkez m USING (merkez_id)
WHERE o.max_alan_km2 >= 5e6 AND o.sure_saat >= 4 AND o.n_epok >= 3
GROUP BY 1, 2, o.isaret ORDER BY 1, o.isaret DESC;
