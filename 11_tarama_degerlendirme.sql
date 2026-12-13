\encoding UTF8
-- 11_tarama_degerlendirme.sql
-- 10_parametre_tarama.py sonuçlarını karşılaştırır.
--   psql -U postgres -d ionosfer -f 11_tarama_degerlendirme.sql -o tarama_sonuc.txt
-- Tek bir yılı değerlendirmek için (ör. 2017):
--   psql -U postgres -d ionosfer -v yil=2017 -f 11_tarama_degerlendirme.sql -o tarama_2017.txt
--
-- Tanımlar
--   skor (epok)       : (pozitif + negatif anomali alanı) / geçerli alan
--   fırtına penceresi : Dst minimumundan 24 saat önce ile 48 saat sonra arası
--   şiddetli          : Dst <= -100 nT;  orta: -50..-100 nT ve en az 3 saat eşik altı
--   sakin             : sakin_gun görünümündeki günler (Kp <= 2o, Dst > -30 nT)
--   yanlış alarm      : sakin epoklarda ortalama anomali alanı (%)
--   AUC               : epok skoru ile fırtına / sakin ayrımı (Mann-Whitney). 0.5 = rastgele, 1 = mükemmel
--   olay tespiti      : fırtına penceresindeki en yüksek skor, sakin günlerin %95'lik
--                       skorunu aşıyorsa olay yakalanmış sayılır (yani %5 yanlış alarm düzeyinde)
--   ayrım oranı       : şiddetli / yanlış alarm (yanlış alarm %0.05'in altındaysa boş bırakılır)
--   mevsimsel yanlılık: fırtına dışı epoklarda aylık |pozitif % - negatif %| ortalaması.
--                       Taban gecikmesi bunu büyütür; küçük olması iyidir.
--   NOT: _ff denemeleri tabanı Dst'ye göre ayıklar; fırtına/sakin ayrımı da Dst ile yapıldığı
--        için bu denemelerde ayrım ölçütleri kısmen yapı gereği iyileşir. Raporda belirtin.

\pset pager off
SET client_min_messages = warning;
SET timezone = 'UTC';
SET work_mem = '256MB';

\if :{?yil}
\else
  \set yil 0
\endif
\echo 'Yıl filtresi (0 = taranan tüm yıllar):' :yil

-- Epok etiketleri (her epok için bir kez)
DROP TABLE IF EXISTS pg_temp.etiket;
CREATE TEMP TABLE etiket AS
SELECT e.epok,
       CASE
         WHEN EXISTS (SELECT 1 FROM firtina_olay f WHERE f.sinif = 'siddetli'
                        AND e.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours'))
              THEN 'siddetli'
         WHEN EXISTS (SELECT 1 FROM firtina_olay f WHERE f.sinif = 'orta' AND f.esik_alti_saat >= 3
                        AND e.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours'))
              THEN 'orta'
         WHEN EXISTS (SELECT 1 FROM firtina_olay f
                        WHERE e.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours'))
              THEN 'kisa_firtina'
         WHEN (e.epok AT TIME ZONE 'UTC')::date IN (SELECT gun FROM sakin_gun)
              THEN 'sakin'
         ELSE 'diger'
       END AS durum
FROM (SELECT DISTINCT epok FROM tarama_ozet) e;
CREATE INDEX ON etiket (epok);
ANALYZE etiket;

DROP TABLE IF EXISTS pg_temp.t;
CREATE TEMP TABLE t AS
SELECT o.merkez_id, o.deneme, o.k, o.epok, e.durum,
       o.alan_gecerli_km2::float8 AS g, o.alan_pozitif_km2::float8 AS p, o.alan_negatif_km2::float8 AS n,
       ((o.alan_pozitif_km2 + o.alan_negatif_km2) / o.alan_gecerli_km2)::float8 AS skor
FROM tarama_ozet o JOIN etiket e USING (epok)
WHERE o.alan_gecerli_km2 > 0
  AND (:yil = 0 OR extract(year FROM o.epok) = :yil);
ANALYZE t;

\echo '=== 0) Epok sayıları (etiket bazında, tek bir deneme için) ==='
SELECT m.kod, durum, count(*) AS epok
FROM t JOIN merkez m USING (merkez_id)
WHERE (deneme, k) = (SELECT deneme, k FROM t LIMIT 1)
GROUP BY 1, 2 ORDER BY 1, 2;

\echo '=== 1) ANA KARŞILAŞTIRMA (AUC şiddetliye göre sıralı) ==='
WITH oran AS (
    SELECT merkez_id, deneme, k,
           100 * sum(p + n) FILTER (WHERE durum = 'sakin')    / sum(g) FILTER (WHERE durum = 'sakin')    AS sakin,
           100 * sum(p + n) FILTER (WHERE durum = 'orta')     / sum(g) FILTER (WHERE durum = 'orta')     AS orta,
           100 * sum(p + n) FILTER (WHERE durum = 'siddetli') / sum(g) FILTER (WHERE durum = 'siddetli') AS siddetli
    FROM t GROUP BY 1, 2, 3
), x AS (
    SELECT merkez_id, deneme, k, 'siddetli' AS grup, skor, (durum = 'siddetli')::int AS etiket
    FROM t WHERE durum IN ('siddetli', 'sakin')
    UNION ALL
    SELECT merkez_id, deneme, k, 'orta', skor, (durum = 'orta')::int
    FROM t WHERE durum IN ('orta', 'sakin')
), sirali AS (
    SELECT merkez_id, deneme, k, grup, etiket,
           rank() OVER (PARTITION BY merkez_id, deneme, k, grup ORDER BY skor)
             + (count(*) OVER (PARTITION BY merkez_id, deneme, k, grup, skor) - 1) / 2.0 AS rk
    FROM x
), auc AS (
    SELECT merkez_id, deneme, k, grup,
           (sum(rk) FILTER (WHERE etiket = 1)
              - count(*) FILTER (WHERE etiket = 1) * (count(*) FILTER (WHERE etiket = 1) + 1) / 2.0)
           / nullif(count(*) FILTER (WHERE etiket = 1)::float8 * count(*) FILTER (WHERE etiket = 0), 0) AS auc
    FROM sirali GROUP BY 1, 2, 3, 4
), yanlilik AS (
    SELECT merkez_id, deneme, k, avg(abs(pp - nn)) AS mevsimsel, avg(pp - nn) AS poz_eksi_neg
    FROM (SELECT merkez_id, deneme, k, date_trunc('month', epok) AS ay,
                 100 * sum(p) / sum(g) AS pp, 100 * sum(n) / sum(g) AS nn
          FROM t WHERE durum IN ('sakin', 'diger') GROUP BY 1, 2, 3, 4) a
    GROUP BY 1, 2, 3
)
SELECT m.kod, o.deneme, o.k,
       round(o.sakin::numeric, 2)                         AS yanlis_alarm,
       round(o.orta::numeric, 2)                          AS orta,
       round(o.siddetli::numeric, 2)                      AS siddetli,
       CASE WHEN o.sakin >= 0.05 THEN round((o.siddetli / o.sakin)::numeric, 1) END AS ayrim_orani,
       round(a1.auc::numeric, 3)                          AS auc_siddetli,
       round(a2.auc::numeric, 3)                          AS auc_orta,
       round(y.mevsimsel::numeric, 2)                     AS mevsimsel_yanlilik,
       round(y.poz_eksi_neg::numeric, 2)                  AS poz_eksi_neg
FROM oran o
JOIN merkez m USING (merkez_id)
LEFT JOIN auc a1 ON (a1.merkez_id, a1.deneme, a1.k, a1.grup) = (o.merkez_id, o.deneme, o.k, 'siddetli')
LEFT JOIN auc a2 ON (a2.merkez_id, a2.deneme, a2.k, a2.grup) = (o.merkez_id, o.deneme, o.k, 'orta')
LEFT JOIN yanlilik y ON (y.merkez_id, y.deneme, y.k) = (o.merkez_id, o.deneme, o.k)
ORDER BY m.kod, a1.auc DESC NULLS LAST;

\echo '=== 2) OLAY TESPİTİ: %5 yanlış alarm düzeyinde yakalanan fırtına oranı ==='
WITH esik AS (
    SELECT merkez_id, deneme, k, percentile_cont(0.95) WITHIN GROUP (ORDER BY skor) AS t95
    FROM t WHERE durum = 'sakin' GROUP BY 1, 2, 3
), olay_skor AS (
    SELECT t.merkez_id, t.deneme, t.k, f.olay_id, f.sinif, max(t.skor) AS max_skor
    FROM t
    JOIN firtina_olay f
      ON t.epok <@ tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours')
    WHERE f.sinif = 'siddetli' OR f.esik_alti_saat >= 3
    GROUP BY 1, 2, 3, 4, 5
)
SELECT m.kod, s.deneme, s.k,
       round((100 * e.t95)::numeric, 1) AS esik_yuzde,
       count(*) FILTER (WHERE s.sinif = 'siddetli') AS siddetli_olay,
       round(100.0 * count(*) FILTER (WHERE s.sinif = 'siddetli' AND s.max_skor > e.t95)
             / nullif(count(*) FILTER (WHERE s.sinif = 'siddetli'), 0), 0) AS siddetli_yakalanan_yuzde,
       count(*) FILTER (WHERE s.sinif = 'orta') AS orta_olay,
       round(100.0 * count(*) FILTER (WHERE s.sinif = 'orta' AND s.max_skor > e.t95)
             / nullif(count(*) FILTER (WHERE s.sinif = 'orta'), 0), 0) AS orta_yakalanan_yuzde
FROM olay_skor s
JOIN esik e USING (merkez_id, deneme, k)
JOIN merkez m USING (merkez_id)
GROUP BY m.kod, s.deneme, s.k, e.t95
ORDER BY m.kod, siddetli_yakalanan_yuzde DESC NULLS LAST, orta_yakalanan_yuzde DESC NULLS LAST;

\echo '=== 3) Aylık pozitif / negatif dengesi, fırtına dışı (CODE, k = 2): v1 ile v2 varyantları ==='
SELECT date_trunc('month', epok)::date AS ay,
       round((100 * sum(p) FILTER (WHERE deneme = 'merkez15')        / sum(g) FILTER (WHERE deneme = 'merkez15'))::numeric, 1)        AS m15_poz,
       round((100 * sum(n) FILTER (WHERE deneme = 'merkez15')        / sum(g) FILTER (WHERE deneme = 'merkez15'))::numeric, 1)        AS m15_neg,
       round((100 * sum(p) FILTER (WHERE deneme = 'merkez15_log')    / sum(g) FILTER (WHERE deneme = 'merkez15_log'))::numeric, 1)    AS log_poz,
       round((100 * sum(n) FILTER (WHERE deneme = 'merkez15_log')    / sum(g) FILTER (WHERE deneme = 'merkez15_log'))::numeric, 1)    AS log_neg,
       round((100 * sum(p) FILTER (WHERE deneme = 'merkez15_log_ff') / sum(g) FILTER (WHERE deneme = 'merkez15_log_ff'))::numeric, 1) AS log_ff_poz,
       round((100 * sum(n) FILTER (WHERE deneme = 'merkez15_log_ff') / sum(g) FILTER (WHERE deneme = 'merkez15_log_ff'))::numeric, 1) AS log_ff_neg
FROM t
WHERE merkez_id = 1 AND k = 2 AND durum IN ('sakin', 'diger')
GROUP BY 1 ORDER BY 1;
