\encoding UTF8
-- 04_kontrol_sorgulari.sql
-- Yüklemenin doğru olduğunu kontrol eden sorgular.
-- Çalıştırma:  psql -U postgres -d ionosfer -f 04_kontrol_sorgulari.sql

\timing on

-- 1) Merkez ve yıl bazında satır, harita ve gün sayısı.
--    Beklenen: her harita 5112 satır. Tam bir yılda gün = 365/366.
SELECT m.kod, extract(year FROM l.ilk_epok)::int AS yil,
       count(*)                AS gun,
       sum(l.harita_sayisi)    AS harita,
       sum(l.satir_sayisi)     AS satir,
       round(avg(l.harita_sayisi), 2) AS ort_harita_gun,
       bool_or(l.rms_var)      AS rms_var
FROM yukleme_log l JOIN merkez m USING (merkez_id)
GROUP BY 1, 2 ORDER BY 1, 2;

-- 2) Zaman çözünürlüğü ne zaman değişmiş? (ör. CODE 2 saatlikten 1 saatliğe)
SELECT m.kod, l.harita_sayisi,
       min(l.ilk_epok)::date AS ilk_gun, max(l.ilk_epok)::date AS son_gun, count(*) AS gun
FROM yukleme_log l JOIN merkez m USING (merkez_id)
GROUP BY 1, 2 ORDER BY 1, ilk_gun;

-- 3) Eksik günler (merkez bazında, yüklenen aralık içinde)
WITH aralik AS (
    SELECT merkez_id, min(ilk_epok)::date AS bas, max(ilk_epok)::date AS bit
    FROM yukleme_log GROUP BY merkez_id
)
SELECT m.kod, g::date AS eksik_gun
FROM aralik a
JOIN merkez m USING (merkez_id)
CROSS JOIN LATERAL generate_series(a.bas, a.bit, interval '1 day') g
WHERE NOT EXISTS (
    SELECT 1 FROM yukleme_log l
    WHERE l.merkez_id = a.merkez_id AND l.ilk_epok::date = g::date)
ORDER BY 1, 2;

-- 4) Aralık dışına düşen satır olmamalı (0 beklenir)
SELECT count(*) AS aralik_disi_satir FROM tec_olcum_diger;

-- 5) Eksik (NULL) TEC değeri oranı
SELECT m.kod, count(*) FILTER (WHERE o.tec IS NULL) AS null_tec, count(*) AS toplam
FROM tec_olcum o JOIN merkez m USING (merkez_id)
GROUP BY 1;

-- 6) Örnek: Ankara'ya en yakın düğüm (40.0 K, 30.0 D) — St. Patrick's Day fırtınası
--    15-19 Mart 2015, iki merkez yan yana.
SELECT o.epok,
       max(o.tec) FILTER (WHERE o.merkez_id = 1) * 0.1 AS codg_tecu,
       max(o.tec) FILTER (WHERE o.merkez_id = 2) * 0.1 AS esag_tecu
FROM tec_olcum o
JOIN gim_hucre h USING (hucre_id)
WHERE h.enlem = 40.0 AND h.boylam = 30.0
  AND o.epok >= '2015-03-15 00:00+00' AND o.epok < '2015-03-20 00:00+00'
GROUP BY o.epok ORDER BY o.epok;

-- 7) Örnek mekânsal sorgu: Türkiye'yi kabaca kapsayan kutudaki hücrelerin
--    17 Mart 2015 18:00 UT ortalama TEC değeri
SELECT m.kod, round(avg(o.tec) * 0.1, 1) AS ort_tecu, count(*) AS hucre
FROM tec_olcum o
JOIN gim_hucre h USING (hucre_id)
JOIN merkez m USING (merkez_id)
WHERE ST_Intersects(h.hucre, ST_MakeEnvelope(26, 36, 45, 42, 4326))
  AND o.epok = '2015-03-17 18:00+00'
GROUP BY 1;
