#!/usr/bin/env python3
"""
12_kume_olay.py — Anomali hücrelerini kümeler ve kümeleri zaman içinde bağlayarak
anomali OLAY kataloğu oluşturur. Ağır işin tamamı PostGIS'te yapılır.

Adımlar
  1) Kümeleme (her merkez, epok ve işaret için ayrı):
       ST_ClusterDBSCAN(hücre poligonu, eps = 0, minpoints)
     eps = 0 → yalnızca kenar veya köşe paylaşan hücreler komşudur (8-komşuluk).
     -180° hücresi tarih değiştirme çizgisinde bölünmüş olduğu için 177.5°D ile
     -177.5° arasındaki kümeler de tek küme olur. minpoints'in altında kalan yalnız
     hücreler gürültü sayılır. Alanı --min-alan'ın altındaki kümeler atılır.
  2) Bağlama: aynı merkez ve işaretteki iki küme, ardışık epoklarda (aradaki süre
     <= --max-bosluk saat) ST_Intersects ile kesişiyorsa bağlanır.
  3) Olay: bağ grafiğinin bağlantılı bileşenleri (union-find). Bölünen ve birleşen
     kümeler aynı olayda kalır.
  4) Olay özeti: başlangıç/bitiş, süre, en büyük alan, en büyük |ΔTEC|, ağırlık
     merkezinin izlediği yol (jeodezik km), ortalama hız ve çakıştığı fırtına.
     Ağırlık merkezleri birim küre üzerinde alan ağırlıklı vektör ortalamasıyla
     hesaplanır; böylece tarih çizgisini geçen kümelerde yanlış boylam çıkmaz.

Yazdığı tablolar: anomali_kume, anomali_olay, kume_calisma
Önce 07_anomali_tespit.py çalışmış olmalı.

Örnekler:
  python 12_kume_olay.py --yil 2015         # önce tek yıl
  python 12_kume_olay.py                    # tüm yıllar
Kümeleme seçilen yıllar için yenilenir; bağlama ve olaylar ise her çalıştırmada
o merkezin TÜM kümeleri üzerinden yeniden hesaplanır (yıl sınırını geçen olaylar bölünmez).
"""
import argparse
import io
import sys
import time
from datetime import datetime, timezone

import psycopg

MERKEZ_ID = {"codg": 1, "esag": 2}

SEMA_SQL = """
CREATE TABLE IF NOT EXISTS kume_calisma (
    calisma_id      serial PRIMARY KEY,
    merkez_id       smallint NOT NULL,
    yillar          text,
    minpoints       int      NOT NULL,
    min_alan_km2    real     NOT NULL,
    max_bosluk_saat real     NOT NULL,
    kume_sayisi     bigint,
    olay_sayisi     bigint,
    sure_sn         real,
    calisma_zamani  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS anomali_kume (
    kume_id            bigserial PRIMARY KEY,
    merkez_id          smallint    NOT NULL,
    epok               timestamptz NOT NULL,
    isaret             smallint    NOT NULL,
    n_hucre            int         NOT NULL,
    alan_km2           real        NOT NULL,
    merkez_enlem       real        NOT NULL,   -- alan ağırlıklı küresel ağırlık merkezi
    merkez_boylam      real        NOT NULL,
    min_enlem          real,
    max_enlem          real,
    ort_dtec_tecu      real,
    max_abs_dtec_tecu  real,
    ort_dtec_yuzde     real,
    geom               geometry(MultiPolygon, 4326) NOT NULL,
    olay_id            bigint
);
CREATE INDEX IF NOT EXISTS anomali_kume_epok_idx ON anomali_kume (merkez_id, epok, isaret);
CREATE INDEX IF NOT EXISTS anomali_kume_geom_gist ON anomali_kume USING gist (geom);
CREATE INDEX IF NOT EXISTS anomali_kume_olay_idx ON anomali_kume (olay_id);

CREATE TABLE IF NOT EXISTS anomali_olay (
    olay_id             bigint PRIMARY KEY,
    merkez_id           smallint    NOT NULL,
    isaret              smallint    NOT NULL,
    baslangic           timestamptz NOT NULL,
    bitis               timestamptz NOT NULL,
    sure_saat           real        NOT NULL,   -- ilk ve son epok arası (tek epoklu olay: 0)
    n_epok              int         NOT NULL,
    n_kume              int         NOT NULL,
    max_alan_km2        real        NOT NULL,
    ort_alan_km2        real        NOT NULL,
    max_abs_dtec_tecu   real,
    bas_enlem           real,  bas_boylam real,
    son_enlem           real,  son_boylam real,
    yol_km              real,                   -- ardışık ağırlık merkezleri arası jeodezik toplam
    net_yer_degistirme_km real,                 -- ilk -> son ağırlık merkezi
    ort_hiz_km_saat     real,
    yol                 geometry(LineString, 4326),
    firtina_olay_id     int,                    -- çakışan en şiddetli fırtına (min Dst -24 sa / +48 sa)
    firtina_sinif       text,
    firtina_min_dst     smallint
);
CREATE INDEX IF NOT EXISTS anomali_olay_zaman_idx ON anomali_olay (merkez_id, baslangic);
"""

KUME_SQL = """
INSERT INTO anomali_kume (merkez_id, epok, isaret, n_hucre, alan_km2, merkez_enlem, merkez_boylam,
                          min_enlem, max_enlem, ort_dtec_tecu, max_abs_dtec_tecu, ort_dtec_yuzde, geom)
SELECT merkez_id, epok, isaret,
       count(*),
       sum(alan_km2),
       degrees(atan2(sum(alan_km2 * sin(radians(enlem))),
                     sqrt(sum(alan_km2 * cos(radians(enlem)) * cos(radians(boylam)))^2
                        + sum(alan_km2 * cos(radians(enlem)) * sin(radians(boylam)))^2))),
       degrees(atan2(sum(alan_km2 * cos(radians(enlem)) * sin(radians(boylam))),
                     sum(alan_km2 * cos(radians(enlem)) * cos(radians(boylam))))),
       min(enlem), max(enlem),
       avg((tec - medyan) * 0.1),
       max(abs(tec - medyan) * 0.1),
       avg(CASE WHEN medyan > 0 THEN 100.0 * (tec - medyan) / medyan END),
       ST_Multi(ST_Union(hucre))
FROM (
    SELECT a.merkez_id, a.epok, a.isaret, a.tec, a.medyan,
           h.enlem, h.boylam, h.alan_km2, h.hucre,
           ST_ClusterDBSCAN(h.hucre, 0, %(minpoints)s)
               OVER (PARTITION BY a.merkez_id, a.epok, a.isaret) AS kid
    FROM tec_anomali a
    JOIN gim_hucre h USING (hucre_id)
    WHERE a.merkez_id = %(mid)s AND a.epok >= %(bas)s AND a.epok < %(bit)s
) x
WHERE kid IS NOT NULL
GROUP BY merkez_id, epok, isaret, kid
HAVING sum(alan_km2) >= %(min_alan)s
"""

BAG_SQL = """
WITH s AS (
    SELECT epok, lead(epok) OVER (ORDER BY epok) AS sonraki
    FROM anomali_ozet WHERE merkez_id = %(mid)s
)
SELECT a.kume_id, b.kume_id
FROM anomali_kume a
JOIN s ON s.epok = a.epok
JOIN anomali_kume b
  ON b.merkez_id = a.merkez_id AND b.epok = s.sonraki AND b.isaret = a.isaret
WHERE a.merkez_id = %(mid)s
  AND s.sonraki - s.epok <= make_interval(secs => %(bosluk_sn)s)
  AND ST_Intersects(a.geom, b.geom)
"""

OLAY_SQL = """
INSERT INTO anomali_olay (olay_id, merkez_id, isaret, baslangic, bitis, sure_saat, n_epok, n_kume,
                          max_alan_km2, ort_alan_km2, max_abs_dtec_tecu,
                          bas_enlem, bas_boylam, son_enlem, son_boylam,
                          yol_km, net_yer_degistirme_km, ort_hiz_km_saat, yol)
WITH ep AS (          -- olay x epok: kümelerin birleşimi
    SELECT olay_id, merkez_id, isaret, epok,
           sum(alan_km2) AS alan, count(*) AS n_kume, max(max_abs_dtec_tecu) AS max_dtec,
           sum(alan_km2 * cos(radians(merkez_enlem)) * cos(radians(merkez_boylam))) AS x,
           sum(alan_km2 * cos(radians(merkez_enlem)) * sin(radians(merkez_boylam))) AS y,
           sum(alan_km2 * sin(radians(merkez_enlem)))                               AS z
    FROM anomali_kume WHERE merkez_id = %(mid)s
    GROUP BY olay_id, merkez_id, isaret, epok
), nokta AS (
    SELECT *, ST_SetSRID(ST_MakePoint(degrees(atan2(y, x)),
                                      degrees(atan2(z, sqrt(x * x + y * y)))), 4326) AS pt
    FROM ep
), adim AS (
    SELECT *, ST_Distance(pt::geography, (lag(pt) OVER (PARTITION BY olay_id ORDER BY epok))::geography) AS adim_m
    FROM nokta
), olay AS (
    SELECT olay_id, merkez_id, min(isaret) AS isaret,
           min(epok) AS baslangic, max(epok) AS bitis,
           count(*) AS n_epok, sum(n_kume) AS n_kume,
           max(alan) AS max_alan, avg(alan) AS ort_alan, max(max_dtec) AS max_dtec,
           (array_agg(pt ORDER BY epok))[1]          AS ilk_pt,
           (array_agg(pt ORDER BY epok DESC))[1]     AS son_pt,
           coalesce(sum(adim_m), 0) / 1000.0         AS yol_km,
           CASE WHEN count(*) > 1 THEN ST_MakeLine(pt ORDER BY epok) END AS yol
    FROM adim GROUP BY olay_id, merkez_id
)
SELECT olay_id, merkez_id, isaret, baslangic, bitis,
       extract(epoch FROM bitis - baslangic) / 3600.0,
       n_epok, n_kume, max_alan, ort_alan, max_dtec,
       ST_Y(ilk_pt), ST_X(ilk_pt), ST_Y(son_pt), ST_X(son_pt),
       yol_km,
       ST_Distance(ilk_pt::geography, son_pt::geography) / 1000.0,
       CASE WHEN bitis > baslangic THEN yol_km / (extract(epoch FROM bitis - baslangic) / 3600.0) END,
       yol
FROM olay
"""

FIRTINA_SQL = """
UPDATE anomali_olay o
SET (firtina_olay_id, firtina_sinif, firtina_min_dst) = (
    SELECT f.olay_id, f.sinif, f.min_dst
    FROM firtina_olay f
    WHERE tstzrange(o.baslangic, o.bitis, '[]')
          && tstzrange(f.min_zaman - interval '24 hours', f.min_zaman + interval '48 hours')
    ORDER BY f.min_dst
    LIMIT 1)
WHERE o.merkez_id = %(mid)s
"""


def utc(y, a=1, g=1):
    return datetime(y, a, g, tzinfo=timezone.utc)


def ay_dilimleri(yil):
    for a in range(1, 13):
        yield utc(yil, a), (utc(yil, a + 1) if a < 12 else utc(yil + 1))


def bul(ebeveyn, x):
    kok = x
    while ebeveyn[kok] != kok:
        kok = ebeveyn[kok]
    while ebeveyn[x] != kok:                 # yol sıkıştırma
        ebeveyn[x], x = kok, ebeveyn[x]
    return kok


def main():
    ap = argparse.ArgumentParser(description="Anomali kümeleme ve olay kataloğu (PostGIS)")
    ap.add_argument("--merkez", nargs="+", default=["codg", "esag"], choices=sorted(MERKEZ_ID))
    ap.add_argument("--yil", nargs="*", type=int, default=[], help="Kümelemesi yenilenecek yıllar (varsayılan: hepsi)")
    ap.add_argument("--minpoints", type=int, default=3,
                    help="DBSCAN minpoints: çekirdek hücre için kendisi dahil en az komşu sayısı (varsayılan 3)")
    ap.add_argument("--min-alan", type=float, default=500000.0,
                    help="Kümenin en küçük alanı, km² (varsayılan 500000 ≈ orta enlemde 4-5 hücre)")
    ap.add_argument("--max-bosluk", type=float, default=2.0,
                    help="Bağlanacak iki epok arası en uzun süre, saat (varsayılan 2)")
    ap.add_argument("--dbname", default="ionosfer")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", default="5432")
    ap.add_argument("--user", default="postgres")
    args = ap.parse_args()

    conn = psycopg.connect(dbname=args.dbname, host=args.host, port=args.port, user=args.user)
    with conn.cursor() as cur:
        cur.execute("SET timezone = 'UTC'")
        cur.execute(SEMA_SQL)
        cur.execute("SELECT DISTINCT extract(year FROM epok)::int FROM anomali_ozet ORDER BY 1")
        mevcut = [r[0] for r in cur.fetchall()]
    conn.commit()
    if not mevcut:
        sys.exit("anomali_ozet boş. Önce 07_anomali_tespit.py çalıştırın.")
    yillar = args.yil or mevcut
    print(f"DBSCAN eps=0 (komşu hücre), minpoints={args.minpoints} | min alan={args.min_alan:,.0f} km² | "
          f"bağ için en uzun boşluk={args.max_bosluk} sa")
    print(f"Merkezler: {', '.join(args.merkez)} | Kümelenecek yıllar: {', '.join(map(str, yillar))}\n")

    t_genel = time.time()
    for kod in args.merkez:
        mid = MERKEZ_ID[kod]
        t0 = time.time()

        # 1) Kümeleme
        for yil in yillar:
            t_yil = time.time()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET timezone = 'UTC'")
                    cur.execute("SET work_mem = '256MB'")
                    cur.execute("DELETE FROM anomali_kume WHERE merkez_id = %s AND epok >= %s AND epok < %s",
                                (mid, utc(yil), utc(yil + 1)))
                    n_yil = 0
                    for bas, bit in ay_dilimleri(yil):
                        cur.execute(KUME_SQL, {"mid": mid, "bas": bas, "bit": bit,
                                               "minpoints": args.minpoints, "min_alan": args.min_alan})
                        n_yil += cur.rowcount
            print(f"{kod} {yil}: {n_yil:>8,} küme  ({time.time() - t_yil:.0f} sn)")

        # 2) Bağlama
        t_bag = time.time()
        with conn.cursor() as cur:
            cur.execute("SET timezone = 'UTC'")
            cur.execute("ANALYZE anomali_kume")
            cur.execute(BAG_SQL, {"mid": mid, "bosluk_sn": args.max_bosluk * 3600})
            baglar = cur.fetchall()
            cur.execute("SELECT kume_id FROM anomali_kume WHERE merkez_id = %s", (mid,))
            kumeler = [r[0] for r in cur.fetchall()]
        conn.commit()

        # 3) Olaylar (union-find); olay_id = bileşendeki en küçük kume_id
        ebeveyn = {k: k for k in kumeler}
        for a, b in baglar:
            ra, rb = bul(ebeveyn, a), bul(ebeveyn, b)
            if ra != rb:
                if ra < rb:
                    ebeveyn[rb] = ra
                else:
                    ebeveyn[ra] = rb
        atama = io.StringIO()
        olaylar = set()
        for k in kumeler:
            r = bul(ebeveyn, k)
            olaylar.add(r)
            atama.write(f"{k}\t{r}\n")
        atama.seek(0)
        print(f"{kod}: {len(kumeler):,} küme, {len(baglar):,} bağ -> {len(olaylar):,} olay "
              f"({time.time() - t_bag:.0f} sn)")

        # 4) Yazma ve olay özeti
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SET timezone = 'UTC'")
                cur.execute("CREATE TEMP TABLE kume_olay_tmp (kume_id bigint PRIMARY KEY, olay_id bigint) ON COMMIT DROP")
                with cur.copy("COPY kume_olay_tmp FROM STDIN") as cp:
                    cp.write(atama.getvalue())
                cur.execute("UPDATE anomali_kume k SET olay_id = t.olay_id FROM kume_olay_tmp t "
                            "WHERE k.kume_id = t.kume_id AND k.olay_id IS DISTINCT FROM t.olay_id")
                cur.execute("DELETE FROM anomali_olay WHERE merkez_id = %s", (mid,))
                cur.execute(OLAY_SQL, {"mid": mid})
                cur.execute(FIRTINA_SQL, {"mid": mid})
                cur.execute(
                    "INSERT INTO kume_calisma (merkez_id, yillar, minpoints, min_alan_km2, max_bosluk_saat,"
                    " kume_sayisi, olay_sayisi, sure_sn) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (mid, ",".join(map(str, yillar)), args.minpoints, args.min_alan, args.max_bosluk,
                     len(kumeler), len(olaylar), time.time() - t0))
        print(f"{kod}: olay özeti yazıldı (toplam {time.time() - t0:.0f} sn)\n")

    with conn.cursor() as cur:
        cur.execute("ANALYZE anomali_kume")
        cur.execute("ANALYZE anomali_olay")
    conn.commit()
    conn.close()
    print(f"Bitti. Toplam {(time.time() - t_genel) / 60:.1f} dk. Sonra: 13_olay_ozet.sql")


if __name__ == "__main__":
    main()
