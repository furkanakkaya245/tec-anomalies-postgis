\encoding UTF8
-- 09_teshis.sql
-- Fırtına dışı pozitif anomalilerin kaynağını anlamak için teşhis sorguları.
--   psql -U postgres -d ionosfer -f 09_teshis.sql -o teshis.txt

\pset pager off
SET timezone = 'UTC';

\echo '=== A) Günlük anomali alanı, 15 Eylül - 15 Kasım 2015 (CODE) ==='
\echo '    Yavaş artan bir pozitif eğilim -> taban gecikmesi; tek günlük sıçrama -> olay.'
SELECT g.gun,
       round((100 * sum(o.alan_pozitif_km2) / sum(o.alan_gecerli_km2))::numeric, 1) AS pozitif_yuzde,
       round((100 * sum(o.alan_negatif_km2) / sum(o.alan_gecerli_km2))::numeric, 1) AS negatif_yuzde,
       max(k.kp)     AS max_kp,
       min(d.dst_nt) AS min_dst
FROM anomali_ozet o
CROSS JOIN LATERAL (SELECT (o.epok AT TIME ZONE 'UTC')::date AS gun) g
LEFT JOIN kp_3saat k    ON k.baslangic = o.epok
LEFT JOIN dst_saatlik d ON d.zaman = o.epok
WHERE o.merkez_id = 1 AND o.alan_gecerli_km2 > 0
  AND o.epok >= '2015-09-15 00:00+00' AND o.epok < '2015-11-15 00:00+00'
GROUP BY g.gun ORDER BY g.gun;

\echo '=== B) 21 Ekim 2015 15 UT: anomaliler hangi enlem bandında? (CODE) ==='
WITH b AS (SELECT hucre_id, (floor(enlem / 30) * 30)::int AS bant FROM gim_hucre),
     n AS (SELECT bant, count(*) AS hucre FROM b GROUP BY bant)
SELECT b.bant AS enlem_bandi_alt, n.hucre,
       count(a.*) FILTER (WHERE a.isaret = 1)  AS pozitif,
       count(a.*) FILTER (WHERE a.isaret = -1) AS negatif,
       round(100.0 * count(a.*) FILTER (WHERE a.isaret = 1) / n.hucre, 1) AS pozitif_yuzde
FROM b JOIN n USING (bant)
LEFT JOIN tec_anomali a ON a.hucre_id = b.hucre_id AND a.merkez_id = 1 AND a.epok = '2015-10-21 15:00+00'
GROUP BY b.bant, n.hucre ORDER BY b.bant DESC;

\echo '=== C) Aynı epokta yerel saate göre (gündüz/gece) pozitif anomali oranı (CODE) ==='
WITH h AS (
    SELECT hucre_id,
           ((15 + boylam / 15.0)::numeric % 24 + 24) % 24 AS yerel_saat   -- 15 UT için
    FROM gim_hucre
)
SELECT CASE WHEN h.yerel_saat >= 6 AND h.yerel_saat < 18 THEN 'gunduz (06-18 LT)' ELSE 'gece (18-06 LT)' END AS dilim,
       count(*) AS hucre,
       count(a.*) FILTER (WHERE a.isaret = 1) AS pozitif,
       round(100.0 * count(a.*) FILTER (WHERE a.isaret = 1) / count(*), 1) AS pozitif_yuzde
FROM h
LEFT JOIN tec_anomali a ON a.hucre_id = h.hucre_id AND a.merkez_id = 1 AND a.epok = '2015-10-21 15:00+00'
GROUP BY 1 ORDER BY 1;

\echo '=== D) Ay bazında pozitif - negatif dengesi (CODE, fırtına penceresi dışı) ==='
\echo '    Mevsimsel eğilimle aynı yönde dalgalanıyorsa taban gecikmesi hipotezi güçlenir.'
SELECT date_trunc('month', o.epok)::date AS ay,
       round((100 * sum(o.alan_pozitif_km2) / sum(o.alan_gecerli_km2))::numeric, 1) AS pozitif_yuzde,
       round((100 * sum(o.alan_negatif_km2) / sum(o.alan_gecerli_km2))::numeric, 1) AS negatif_yuzde
FROM anomali_ozet o
WHERE o.merkez_id = 1 AND o.alan_gecerli_km2 > 0
  AND NOT EXISTS (SELECT 1 FROM firtina_olay f
                  WHERE o.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours'))
GROUP BY 1 ORDER BY 1;
