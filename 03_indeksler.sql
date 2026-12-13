\encoding UTF8
-- 03_indeksler.sql
-- Yükleme BİTTİKTEN SONRA çalıştırın. İndeksleri boş tabloya kurup sonra
-- yarım milyar satır eklemek, yüklemeyi kat kat yavaşlatır.
-- Çalıştırma:  psql -U postgres -d ionosfer -f 03_indeksler.sql
-- Tam veride birkaç dakikadan bir saate kadar sürebilir.

\timing on

-- Bakım belleğini bu oturum için artırın (RAM'inize göre ayarlayın).
SET maintenance_work_mem = '1GB';

-- 1) Hücre zaman serisi sorguları için (eşik/kayan medyan hesabı bunu kullanır).
--    UNIQUE olması, aynı merkez-hücre-epok için yinelenen satırı da engeller.
CREATE UNIQUE INDEX IF NOT EXISTS tec_olcum_seri_uidx
    ON tec_olcum (merkez_id, hucre_id, epok);

-- 2) Zaman aralığı sorguları için (ör. bir fırtına penceresindeki tüm haritalar).
--    BRIN çok küçüktür; veri epok sırasıyla yüklendiği için etkilidir.
CREATE INDEX IF NOT EXISTS tec_olcum_epok_brin
    ON tec_olcum USING brin (epok) WITH (pages_per_range = 32);

ANALYZE tec_olcum;
ANALYZE gim_hucre;

-- Boyutlar (her nesnenin kendi boyutu; tablo satırına indeksler dahil değildir)
SELECT relname AS tablo_veya_indeks,
       CASE relkind WHEN 'r' THEN 'tablo' ELSE 'indeks' END AS tur,
       pg_size_pretty(pg_relation_size(c.oid)) AS boyut
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND (relname LIKE 'tec_olcum%' OR relname LIKE 'gim_hucre%')
  AND relkind IN ('r', 'i')
  AND pg_relation_size(c.oid) > 8192 * 8
ORDER BY pg_relation_size(c.oid) DESC;

-- Toplam (tablolar + indeksler)
SELECT pg_size_pretty(sum(pg_total_relation_size(c.oid))) AS tec_olcum_toplam
FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
WHERE i.inhparent = 'tec_olcum'::regclass;
