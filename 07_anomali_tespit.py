#!/usr/bin/env python3
"""
07_anomali_tespit.py — TEC anomalilerini tespit eder ve PostGIS'e yazar.

Yöntem (her merkez, her hücre ve her UT saati için ayrı ayrı):
    taban penceresi (--pencere-tipi, --pencere):
        merkez : d gününün ±N/2 günü, d'nin kendisi HARİÇ   (varsayılan: ±7 gün = 14 değer)
        geri   : d gününden önceki N gün
    medyan, Q1, Q3        = penceredeki aynı UT saatine ait TEC değerlerinden
    IQR_etkin             = max(Q3 - Q1, --min-iqr)           (varsayılan 1.0 TECU)
    pozitif anomali       : TEC > medyan + k * IQR_etkin
    negatif anomali       : TEC < medyan - k * IQR_etkin      (varsayılan k = 2.0)

Seçenekler (v2):
  --olcek log     : taban ve eşik ln(TEC + 1 TECU) uzayında (oransal eşik). TEC sıfırın altına
                    inemediği için doğrusal eşik düşük TEC'te negatif anomaliyi zorlaştırır;
                    log ölçek bu asimetriyi giderir. IQR alt sınırı: --min-iqr-log (0.05 ≈ %5).
  --firtina-haric : günlük en düşük Dst <= --firtina-esik (-50 nT) olan günler tabana katılmaz
                    (yine değerlendirilir). Pencerenin %50'si kadar sakin gün yeterlidir; o da
                    yoksa tüm günlerle hesaplanan tabana dönülür.

Varsayılanlar (merkez, 15 gün, k = 2) 2015 parametre taramasıyla seçildi
(10_parametre_tarama.py + 11_tarama_degerlendirme.sql): en yüksek fırtına / sakin gün
ayrımı (AUC) ve en düşük mevsimsel yanlılık. Merkez pencere geleceğe de baktığı için
yöntem geçmişe dönük analiz içindir; gerçek zamanlı uyarı için --pencere-tipi geri kullanın.

  * --min-iqr, IQR'ın sıfıra yaklaştığı çok düzgün bölgelerde (gece, kutup, güneş minimumu)
    0.1-0.2 TECU'luk nicemleme farklarının anomali sayılmasını önler. Saf yöntem: --min-iqr 0.
  * Pencere takvim günüyle sayılır; eksik günler boşluk bırakır. Taban, pencerede en az
    --min-gun geçerli değer varsa hesaplanır (varsayılan: pencerenin %75'i, aşağı yuvarlanır).
  * Eksik (NULL) TEC değerleri ne anomali ne de geçerli sayılır.

Yazdığı tablolar:
  tec_anomali     : yalnızca eşiği aşan hücre-epoklar (tec, medyan, q1, q3; 0.1 TECU)
  anomali_ozet    : her epok için geçerli / pozitif / negatif hücre sayısı ve alanı (km²)
  anomali_calisma : kullanılan parametreler (raporda tekrarlanabilirlik için)
  tec_anomali_v   : ΔTEC (TECU), ΔTEC (%) ve IQR-normalize skor içeren görünüm

Gerekenler:  pip install numpy pandas "psycopg[binary]"
Parola: 02_ionex_yukle.py ile aynı (pgpass.conf veya PGPASSWORD).

Örnekler:
  python 07_anomali_tespit.py --yil 2015                    # önce tek yıl
  python 07_anomali_tespit.py                               # tüm yıllar, iki merkez
  python 07_anomali_tespit.py --pencere-tipi geri --pencere 27 --k 1.5   # ilk (geriden) yöntem
Aynı merkez-yıl için tekrar çalıştırmak, o merkez-yılın eski sonuçlarını silip yenisini yazar.
"""
import argparse
import io
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import psycopg
from numpy.lib.stride_tricks import sliding_window_view

MERKEZ_ID = {"codg": 1, "esag": 2}
N_HUCRE = 5112
EKSIK = -32768
TAMPON_GUN = 40          # yılın iki yanında okunan gün sayısı (pencere için)
PARCA = 1024             # bellek için sütun dilimi

SEMA_SQL = """
CREATE TABLE IF NOT EXISTS anomali_calisma (
    calisma_id   serial PRIMARY KEY,
    merkez_id    smallint NOT NULL,
    yil          int      NOT NULL,
    pencere_gun  int      NOT NULL,
    k            real     NOT NULL,
    min_gun      int      NOT NULL,
    min_iqr_tecu real,
    anomali_satir bigint,
    sure_sn      real,
    calisma_zamani timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE anomali_calisma ADD COLUMN IF NOT EXISTS min_iqr_tecu real;
ALTER TABLE anomali_calisma ADD COLUMN IF NOT EXISTS pencere_tipi text;
ALTER TABLE anomali_calisma ADD COLUMN IF NOT EXISTS olcek text;
ALTER TABLE anomali_calisma ADD COLUMN IF NOT EXISTS firtina_haric boolean;
ALTER TABLE anomali_calisma ADD COLUMN IF NOT EXISTS min_iqr_log real;

CREATE TABLE IF NOT EXISTS tec_anomali (
    merkez_id  smallint    NOT NULL,
    epok       timestamptz NOT NULL,
    hucre_id   smallint    NOT NULL,
    isaret     smallint    NOT NULL,   -- +1 pozitif, -1 negatif
    tec        smallint    NOT NULL,   -- 0.1 TECU
    medyan     smallint    NOT NULL,   -- 0.1 TECU
    q1         smallint    NOT NULL,
    q3         smallint    NOT NULL
);

CREATE TABLE IF NOT EXISTS anomali_ozet (
    merkez_id          smallint    NOT NULL,
    epok               timestamptz NOT NULL,
    n_gecerli          smallint    NOT NULL,
    n_pozitif          smallint    NOT NULL,
    n_negatif          smallint    NOT NULL,
    alan_gecerli_km2   real        NOT NULL,
    alan_pozitif_km2   real        NOT NULL,
    alan_negatif_km2   real        NOT NULL,
    PRIMARY KEY (merkez_id, epok)
);

CREATE OR REPLACE VIEW tec_anomali_v AS
SELECT a.merkez_id, a.epok, a.hucre_id, a.isaret,
       a.tec * 0.1                                        AS tec_tecu,
       a.medyan * 0.1                                     AS medyan_tecu,
       (a.tec - a.medyan) * 0.1                           AS dtec_tecu,
       CASE WHEN a.medyan > 0 THEN 100.0 * (a.tec - a.medyan) / a.medyan END AS dtec_yuzde,
       CASE WHEN a.q3 > a.q1 THEN (a.tec - a.medyan)::real / (a.q3 - a.q1) END AS iqr_skor
FROM tec_anomali a;
"""

INDEKS_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS tec_anomali_uidx ON tec_anomali (merkez_id, epok, hucre_id);
CREATE INDEX IF NOT EXISTS tec_anomali_hucre_idx ON tec_anomali (merkez_id, hucre_id, epok);
ANALYZE tec_anomali;
ANALYZE anomali_ozet;
"""


def utc(y, a=1, g=1):
    return datetime(y, a, g, tzinfo=timezone.utc)


def ay_dilimleri(bas, bit):
    t = bas
    while t < bit:
        sonraki = utc(t.year + (t.month == 12), t.month % 12 + 1)
        yield t, min(sonraki, bit)
        t = sonraki


def matris_oku(conn, merkez_id, bas, bit):
    """[bas, bit) aralığındaki haritaları (n_epok x 5112) float32 matrise okur; NULL -> NaN."""
    epoklar, satirlar = [], []
    with conn.cursor() as cur:
        cur.execute("SET work_mem = '256MB'")
        for a_bas, a_bit in ay_dilimleri(bas, bit):
            cur.execute(
                "SELECT epok, array_to_string(array_agg(coalesce(tec, %s) ORDER BY hucre_id), ',') "
                "FROM tec_olcum WHERE merkez_id = %s AND epok >= %s AND epok < %s "
                "GROUP BY epok ORDER BY epok",
                (EKSIK, merkez_id, a_bas, a_bit))
            for epok, metin in cur:
                v = np.fromstring(metin, dtype=np.int32, sep=",")
                if v.size != N_HUCRE:
                    raise RuntimeError(f"{epok}: {v.size} hücre okundu, {N_HUCRE} bekleniyordu")
                epoklar.append(epok)
                satirlar.append(v)
    if not satirlar:
        return np.array([], dtype="datetime64[s]"), np.empty((0, N_HUCRE), np.float32)
    X = np.vstack(satirlar).astype(np.float32)
    X[X == EKSIK] = np.nan
    ep = np.array([e.astimezone(timezone.utc).replace(tzinfo=None) for e in epoklar], dtype="datetime64[s]")
    return ep, X


def pencere(Xd, tip, n):
    """(D, C) günlük matristen (D, C, w) pencere değerleri; o günün kendisi hiçbir zaman dahil değil."""
    D, C = Xd.shape
    if tip == "geri":
        P = np.vstack([np.full((n, C), np.nan, np.float32), Xd])
        return sliding_window_view(P, n, axis=0)[:D]                 # gün d -> d-n ... d-1
    h = n // 2
    P = np.vstack([np.full((h, C), np.nan, np.float32), Xd, np.full((h, C), np.nan, np.float32)])
    return np.delete(sliding_window_view(P, 2 * h + 1, axis=0), h, axis=-1)   # d-h..d-1, d+1..d+h


def kantiller(W, min_gun):
    """Q1, medyan, Q3 — NaN'ları atlayarak, doğrusal interpolasyon (pandas quantile ile aynı)."""
    S = np.sort(W, axis=-1)
    n = np.isfinite(W).sum(axis=-1)
    sonuc = []
    for q in (0.25, 0.5, 0.75):
        pos = q * (n - 1).astype(np.float64)
        fl = np.floor(pos)
        lo = np.clip(fl, 0, None).astype(np.int64)
        hi = np.clip(np.ceil(pos), 0, None).astype(np.int64)
        a = np.take_along_axis(S, lo[..., None], axis=-1)[..., 0].astype(np.float64)
        b = np.take_along_axis(S, hi[..., None], axis=-1)[..., 0].astype(np.float64)
        v = a + (b - a) * (pos - fl)
        v[n < min_gun] = np.nan
        sonuc.append(v)
    return sonuc


def taban(Xd, tip, n, min_gun):
    D, C = Xd.shape
    q1, md, q3 = (np.empty((D, C)) for _ in range(3))
    for c0 in range(0, C, PARCA):
        a, b, c = kantiller(pencere(Xd[:, c0:c0 + PARCA], tip, n), min_gun)
        q1[:, c0:c0 + PARCA], md[:, c0:c0 + PARCA], q3[:, c0:c0 + PARCA] = a, b, c
    return q1, md, q3


def taban_ff(Xb, maske, tip, n, min_gun, min_gun_ff):
    """Fırtına günleri tabandan çıkarılır; yetersiz kalan yerlerde tüm günlere dönülür."""
    Xm = Xb.copy()
    Xm[maske] = np.nan
    q1, md, q3 = taban(Xm, tip, n, min_gun_ff)
    eksik = ~np.isfinite(md)
    if eksik.any():
        q1u, mdu, q3u = taban(Xb, tip, n, min_gun)
        q1[eksik], md[eksik], q3[eksik] = q1u[eksik], mdu[eksik], q3u[eksik]
    return q1, md, q3


def hesapla(ep, X, alan, yil, tip, n, k, min_gun, min_iqr,
            log=False, min_iqr_log=0.05, firtina_gunleri=(), min_gun_ff=None):
    """Anomali satırlarını ve epok özetlerini üretir (yalnızca hedef yıl için)."""
    gun = ep.astype("datetime64[D]")
    saat = ((ep - gun.astype("datetime64[s]")) // np.timedelta64(1, "h")).astype(int)
    tum = np.arange(gun.min(), gun.max() + np.timedelta64(1, "D"))
    gun_idx = (gun - tum[0]).astype(int)
    yil_bas, yil_bit = np.datetime64(f"{yil}-01-01"), np.datetime64(f"{yil + 1}-01-01")
    hedef = (tum >= yil_bas) & (tum < yil_bit)
    maske = np.isin(tum, np.array(sorted(firtina_gunleri), dtype="datetime64[D]"))
    ff = bool(len(firtina_gunleri))

    anomali_parcalari, ozet_parcalari = [], []
    for h in np.unique(saat):
        sec = np.nonzero(saat == h)[0]
        Xd = np.full((tum.size, N_HUCRE), np.nan, np.float32)
        Xd[gun_idx[sec]] = X[sec]
        var = np.zeros(tum.size, bool)
        var[gun_idx[sec]] = True
        satir_sec = hedef & var
        if not satir_sec.any():
            continue

        if log:
            Xb, taban_alt = np.log(Xd / np.float32(10.0) + np.float32(1.0)), min_iqr_log
        else:
            Xb, taban_alt = Xd, min_iqr                  # 0.1 TECU biriminde
        q1, md, q3 = taban_ff(Xb, maske, tip, n, min_gun, min_gun_ff) if ff else taban(Xb, tip, n, min_gun)
        d = Xb[satir_sec].astype(np.float64)
        m, a, b = md[satir_sec], q1[satir_sec], q3[satir_sec]
        iqr = np.maximum(b - a, taban_alt)
        epok_h = tum[satir_sec].astype("datetime64[s]") + np.timedelta64(int(h), "h")
        gecerli = np.isfinite(d) & np.isfinite(m)
        with np.errstate(invalid="ignore"):
            poz = gecerli & (d > m + k * iqr)
            neg = gecerli & (d < m - k * iqr)
        if log:      # tabloya yazmak için 0.1 TECU birimine geri dönüş
            d = Xd[satir_sec].astype(np.float64)
            m, a, b = ((np.exp(v) - 1.0) * 10.0 for v in (m, a, b))

        ozet_parcalari.append(pd.DataFrame({
            "epok": epok_h,
            "n_gecerli": gecerli.sum(axis=1),
            "n_pozitif": poz.sum(axis=1),
            "n_negatif": neg.sum(axis=1),
            "alan_gecerli_km2": gecerli @ alan,
            "alan_pozitif_km2": poz @ alan,
            "alan_negatif_km2": neg @ alan,
        }))

        ri, ci = np.nonzero(poz | neg)
        if ri.size:
            anomali_parcalari.append(pd.DataFrame({
                "epok": epok_h[ri],
                "hucre_id": ci.astype(np.int16),
                "isaret": np.where(poz[ri, ci], 1, -1).astype(np.int16),
                "tec": d[ri, ci].astype(np.int16),
                "medyan": np.rint(m[ri, ci]).astype(np.int16),
                "q1": np.rint(a[ri, ci]).astype(np.int16),
                "q3": np.rint(b[ri, ci]).astype(np.int16),
            }))

    anom = pd.concat(anomali_parcalari, ignore_index=True) if anomali_parcalari else pd.DataFrame()
    ozet = pd.concat(ozet_parcalari, ignore_index=True) if ozet_parcalari else pd.DataFrame()
    if len(anom):
        anom = anom.sort_values(["epok", "hucre_id"], kind="stable")
    if len(ozet):
        ozet = ozet.sort_values("epok", kind="stable")
    return anom, ozet


def copy_yaz(cur, tablo, kolonlar, df):
    if df.empty:
        return
    tampon = io.StringIO()
    df = df.copy()
    df["epok"] = np.datetime_as_string(df["epok"].to_numpy().astype("datetime64[s]"), unit="s")
    df["epok"] = df["epok"].str.replace("T", " ") + "+00"
    df.to_csv(tampon, columns=kolonlar, header=False, index=False)
    tampon.seek(0)
    with cur.copy(f"COPY {tablo} ({', '.join(kolonlar)}) FROM STDIN WITH (FORMAT csv)") as cp:
        while True:
            parca = tampon.read(1 << 20)
            if not parca:
                break
            cp.write(parca)


def main():
    ap = argparse.ArgumentParser(description="Kayan medyan ± k·IQR ile TEC anomali tespiti")
    ap.add_argument("--merkez", nargs="+", default=["codg", "esag"], choices=sorted(MERKEZ_ID))
    ap.add_argument("--yil", nargs="*", type=int, default=[], help="Yalnızca bu yıllar (varsayılan: hepsi)")
    ap.add_argument("--pencere-tipi", choices=["merkez", "geri"], default="merkez",
                    help="merkez: ±N/2 gün, o gün hariç (varsayılan) | geri: önceki N gün")
    ap.add_argument("--pencere", type=int, default=15, help="Pencere uzunluğu, gün (varsayılan 15)")
    ap.add_argument("--k", type=float, default=2.0, help="IQR çarpanı (varsayılan 2.0)")
    ap.add_argument("--min-gun", type=int, default=None,
                    help="Taban için penceredeki en az geçerli gün (varsayılan: pencerenin %%75'i)")
    ap.add_argument("--min-iqr", type=float, default=1.0,
                    help="IQR alt sınırı, TECU (varsayılan 1.0; saf yöntem için 0)")
    ap.add_argument("--olcek", choices=["dogrusal", "log"], default="dogrusal",
                    help="Eşik ölçeği: dogrusal (TECU) veya log (oransal)")
    ap.add_argument("--min-iqr-log", type=float, default=0.05, help="--olcek log için IQR alt sınırı (varsayılan 0.05)")
    ap.add_argument("--firtina-haric", action="store_true", help="Dst <= --firtina-esik günlerini tabana katma")
    ap.add_argument("--firtina-esik", type=float, default=-50.0, help="Günlük min Dst eşiği, nT (varsayılan -50)")
    ap.add_argument("--dbname", default="ionosfer")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", default="5432")
    ap.add_argument("--user", default="postgres")
    args = ap.parse_args()

    tip, n = args.pencere_tipi, args.pencere
    deger_sayisi = n if tip == "geri" else 2 * (n // 2)
    if deger_sayisi < 4:
        sys.exit("Pencere çok kısa (en az 4 değer gerekir)")
    min_gun = args.min_gun if args.min_gun is not None else max(1, int(0.75 * deger_sayisi))
    if not (1 <= min_gun <= deger_sayisi):
        sys.exit(f"--min-gun 1 ile {deger_sayisi} arasında olmalı")

    conn = psycopg.connect(dbname=args.dbname, host=args.host, port=args.port, user=args.user)
    with conn.cursor() as cur:
        cur.execute("SET timezone = 'UTC'")
        cur.execute(SEMA_SQL)
        cur.execute("SELECT alan_km2 FROM gim_hucre ORDER BY hucre_id")
        alan = np.array([r[0] for r in cur.fetchall()], dtype=np.float64)
        cur.execute("SELECT DISTINCT extract(year FROM ilk_epok)::int FROM yukleme_log ORDER BY 1")
        mevcut_yillar = [r[0] for r in cur.fetchall()]
        firtina_gunleri = []
        if args.firtina_haric:
            cur.execute("SELECT (zaman AT TIME ZONE 'UTC')::date FROM dst_saatlik GROUP BY 1 HAVING min(dst_nt) <= %s",
                        (args.firtina_esik,))
            firtina_gunleri = [np.datetime64(r[0], "D") for r in cur.fetchall()]
            if not firtina_gunleri:
                sys.exit("--firtina-haric verildi ama dst_saatlik'te eşiği aşan gün yok (06_jeomanyetik.sql çalıştı mı?)")
    conn.commit()
    if alan.size != N_HUCRE:
        sys.exit(f"gim_hucre {alan.size} satır, {N_HUCRE} bekleniyordu")

    yillar = args.yil or mevcut_yillar
    aciklama = (f"±{n // 2} gün (o gün hariç, {deger_sayisi} değer)" if tip == "merkez"
                else f"önceki {n} gün")
    min_gun_ff = max(1, int(0.5 * deger_sayisi))
    olcek_ac = (f"log (min_iqr_log={args.min_iqr_log})" if args.olcek == "log" else f"doğrusal (min_iqr={args.min_iqr} TECU)")
    print(f"Pencere: {tip} — {aciklama} | k={args.k} | min_gun={min_gun} | ölçek: {olcek_ac}")
    if firtina_gunleri:
        print(f"Fırtına günleri tabandan çıkarılıyor: {len(firtina_gunleri)} gün (Dst <= {args.firtina_esik:g} nT), "
              f"en az {min_gun_ff} sakin gün")
    print(f"Merkezler: {', '.join(args.merkez)} | Yıllar: {', '.join(map(str, yillar))}\n")

    genel_t0 = time.time()
    for kod in args.merkez:
        mid = MERKEZ_ID[kod]
        for yil in yillar:
            t0 = time.time()
            sonra = timedelta(days=TAMPON_GUN) if tip == "merkez" else timedelta(0)
            ep, X = matris_oku(conn, mid, utc(yil) - timedelta(days=TAMPON_GUN), utc(yil + 1) + sonra)
            t_oku = time.time() - t0
            if X.shape[0] == 0:
                print(f"{kod} {yil}: veri yok, atlandı")
                continue
            anom, ozet = hesapla(ep, X, alan, yil, tip, n, args.k, min_gun, args.min_iqr * 10.0,
                                 args.olcek == "log", args.min_iqr_log, firtina_gunleri, min_gun_ff)
            t_hes = time.time() - t0 - t_oku
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET timezone = 'UTC'")
                    cur.execute("DELETE FROM tec_anomali WHERE merkez_id = %s AND epok >= %s AND epok < %s",
                                (mid, utc(yil), utc(yil + 1)))
                    cur.execute("DELETE FROM anomali_ozet WHERE merkez_id = %s AND epok >= %s AND epok < %s",
                                (mid, utc(yil), utc(yil + 1)))
                    if len(anom):
                        anom.insert(0, "merkez_id", mid)
                    if len(ozet):
                        ozet.insert(0, "merkez_id", mid)
                    copy_yaz(cur, "tec_anomali",
                             ["merkez_id", "epok", "hucre_id", "isaret", "tec", "medyan", "q1", "q3"], anom)
                    copy_yaz(cur, "anomali_ozet",
                             ["merkez_id", "epok", "n_gecerli", "n_pozitif", "n_negatif",
                              "alan_gecerli_km2", "alan_pozitif_km2", "alan_negatif_km2"], ozet)
                    sure = time.time() - t0
                    cur.execute(
                        "INSERT INTO anomali_calisma (merkez_id, yil, pencere_tipi, pencere_gun, k, min_gun,"
                        " min_iqr_tecu, olcek, firtina_haric, min_iqr_log, anomali_satir, sure_sn)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (mid, yil, tip, n, args.k, min_gun, args.min_iqr, args.olcek, bool(firtina_gunleri),
                         args.min_iqr_log, len(anom), sure))
            n_gec = int(ozet["n_gecerli"].sum()) if len(ozet) else 0
            oran = 100.0 * len(anom) / n_gec if n_gec else float("nan")
            n_poz = int((anom["isaret"] == 1).sum()) if len(anom) else 0
            print(f"{kod} {yil}: {len(ozet):>5} epok | {len(anom):>10,} anomali "
                  f"(%{oran:.2f} | +{n_poz:,} / -{len(anom) - n_poz:,}) | "
                  f"okuma {t_oku:.0f} sn, hesap {t_hes:.0f} sn, toplam {sure:.0f} sn")

    print("\nİndeksler kuruluyor...")
    with conn.cursor() as cur:
        cur.execute(INDEKS_SQL)
    conn.commit()
    conn.close()
    print(f"Bitti. Toplam süre {(time.time() - genel_t0) / 60:.1f} dk")


if __name__ == "__main__":
    main()
