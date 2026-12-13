\encoding UTF8
-- 01_sema.sql
-- Tabloları oluşturur. Birden fazla kez çalıştırılabilir (IF NOT EXISTS).
-- Çalıştırma:  psql -U postgres -d ionosfer -f 01_sema.sql

CREATE EXTENSION IF NOT EXISTS postgis;

-- ---------------------------------------------------------------------------
-- 1) Analiz merkezleri
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS merkez (
    merkez_id  smallint PRIMARY KEY,
    kod        text     NOT NULL UNIQUE,
    aciklama   text
);

INSERT INTO merkez (merkez_id, kod, aciklama) VALUES
    (1, 'codg', 'CODE (Bern Üniversitesi) küresel iyonosfer haritası'),
    (2, 'esag', 'ESA/ESOC küresel iyonosfer haritası')
ON CONFLICT (merkez_id) DO NOTHING;

-- ---------------------------------------------------------------------------
-- 2) GIM ızgara hücreleri (71 enlem x 72 boylam = 5112 hücre)
--    IONEX ızgarasında boylam -180 ile 180 aynı meridyendir; 180 sütunu atlanır.
--    hucre_id = enlem_idx * 72 + boylam_idx
--    Hücre poligonu, düğümü merkez alan 2.5° x 5° kutudur. -180 düğümünün
--    hücresi tarih değiştirme çizgisinde ikiye bölünür (MultiPolygon).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gim_hucre (
    hucre_id        smallint PRIMARY KEY,
    enlem_idx       smallint NOT NULL,
    boylam_idx      smallint NOT NULL,
    enlem           real     NOT NULL,
    boylam          real     NOT NULL,
    nokta           geometry(Point, 4326)        NOT NULL,
    hucre           geometry(MultiPolygon, 4326) NOT NULL,
    alan_km2        double precision NOT NULL,
    manyetik_enlem  real,          -- sonra Python (aacgmv2/apexpy) ile doldurulacak
    UNIQUE (enlem_idx, boylam_idx)
);

INSERT INTO gim_hucre (hucre_id, enlem_idx, boylam_idx, enlem, boylam, nokta, hucre, alan_km2)
SELECT i * 72 + j,
       i, j,
       lat, lon,
       ST_SetSRID(ST_MakePoint(lon, lat), 4326),
       poly,
       ST_Area(poly::geography) / 1e6
FROM (
    SELECT i, j,
           87.5 - 2.5 * i  AS lat,
           -180.0 + 5.0 * j AS lon,
           CASE WHEN j = 0 THEN
               ST_Multi(ST_Union(
                   ST_MakeEnvelope(-180.0, 87.5 - 2.5 * i - 1.25, -177.5, 87.5 - 2.5 * i + 1.25, 4326),
                   ST_MakeEnvelope( 177.5, 87.5 - 2.5 * i - 1.25,  180.0, 87.5 - 2.5 * i + 1.25, 4326)))
           ELSE
               ST_Multi(ST_MakeEnvelope(-180.0 + 5.0 * j - 2.5, 87.5 - 2.5 * i - 1.25,
                                        -180.0 + 5.0 * j + 2.5, 87.5 - 2.5 * i + 1.25, 4326))
           END AS poly
    FROM generate_series(0, 70) AS i,
         generate_series(0, 71) AS j
) g
ON CONFLICT (hucre_id) DO NOTHING;

CREATE INDEX IF NOT EXISTS gim_hucre_hucre_gist ON gim_hucre USING gist (hucre);
CREATE INDEX IF NOT EXISTS gim_hucre_nokta_gist ON gim_hucre USING gist (nokta);

-- ---------------------------------------------------------------------------
-- 3) TEC ölçümleri — ana büyük tablo, yıllara göre bölümlenmiş (partition)
--    Değerler 0.1 TECU biriminde smallint olarak tutulur (IONEX'in kendi
--    tamsayı gösterimi). Bu, real'e göre satır başına ~4 byte tasarruf eder;
--    yarım milyar satırda birkaç GB demektir. TECU için tec_olcum_v görünümünü kullanın.
--    Hız için yabancı anahtar (FK) konmadı; bütünlüğü yükleme scripti sağlar.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tec_olcum (
    epok       timestamptz NOT NULL,
    hucre_id   smallint    NOT NULL,
    merkez_id  smallint    NOT NULL,
    tec        smallint,              -- 0.1 TECU; NULL = eksik değer (IONEX 9999)
    rms        smallint               -- 0.1 TECU; RMS haritası yoksa NULL
) PARTITION BY RANGE (epok);

DO $$
DECLARE y int;
BEGIN
    FOR y IN 2011..2018 LOOP
        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS tec_olcum_%s PARTITION OF tec_olcum
                 FOR VALUES FROM (%L) TO (%L)',
            y, make_timestamptz(y, 1, 1, 0, 0, 0, 'UTC'), make_timestamptz(y + 1, 1, 1, 0, 0, 0, 'UTC'));
    END LOOP;
END $$;

-- Aralık dışı epoklar buraya düşer; boş kalması beklenir.
CREATE TABLE IF NOT EXISTS tec_olcum_diger PARTITION OF tec_olcum DEFAULT;

CREATE OR REPLACE VIEW tec_olcum_v AS
SELECT o.epok, o.hucre_id, o.merkez_id,
       o.tec * 0.1 AS tec_tecu,
       o.rms * 0.1 AS rms_tecu
FROM tec_olcum o;

-- ---------------------------------------------------------------------------
-- 4) Yükleme günlüğü — her dosya tek bir işlemde (transaction) yüklenir ve
--    buraya yazılır. Script tekrar çalıştırılırsa yüklenmiş dosyaları atlar.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS yukleme_log (
    dosya            text PRIMARY KEY,
    merkez_id        smallint NOT NULL,
    ilk_epok         timestamptz,
    son_epok         timestamptz,
    harita_sayisi    int,
    satir_sayisi     bigint,
    rms_var          boolean,
    yuklenme_zamani  timestamptz NOT NULL DEFAULT now()
);
