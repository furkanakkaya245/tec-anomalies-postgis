#!/usr/bin/env python3
"""
10_parametre_tarama.py — Anomali yöntemi için parametre duyarlılık taraması.

07_anomali_tespit.py ile aynı yöntemi, farklı taban pencereleri ve k değerleriyle
birlikte hesaplar. Anomali satırı YAZMAZ; yalnızca her epok için geçerli / pozitif /
negatif alanı tarama_ozet tablosuna yazar. Değerlendirme: 11_tarama_degerlendirme.sql

Pencere adları (--deneme):  (geri|merkez)N[_log][_ff]
  geri27    : önceki 27 gün
  merkez27  : ±13 gün, o günün kendisi hariç      (26 değer)
  geri15    : önceki 15 gün
  merkez15  : ±7 gün, o günün kendisi hariç       (14 değer)
  _log ekiyle: taban ve eşik ln(TEC + 1 TECU) uzayında hesaplanır (oransal eşik);
               IQR alt sınırı --min-iqr-log (varsayılan 0.05, ≈ %5).
  _ff ekiyle : günlük en düşük Dst <= --firtina-esik (varsayılan -50 nT) olan günler tabana
               katılmaz (o günler yine değerlendirilir). Bu durumda pencerenin %50'si kadar
               sakin gün yeterlidir; o kadar da kalmazsa tüm günlerle hesaplanan tabana dönülür.
  Varsayılan: merkez15 merkez15_log merkez15_ff merkez15_log_ff
Taban için gereken en az geçerli gün sayısı pencerenin %75'idir, aşağı yuvarlanır:
  geri27 -> 20 (07 ile aynı), merkez27 -> 19, geri15 -> 11, merkez15 -> 10.

Örnek:
  python 10_parametre_tarama.py --yil 2012 2015 2017
  python 10_parametre_tarama.py --yil 2015 --merkez codg --deneme geri27 merkez27 --k 1.5 2 3
Aynı deneme-merkez-yıl için tekrar çalıştırmak eski tarama sonuçlarını siler ve yenisini yazar.
"""
import argparse
import io
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import psycopg
from numpy.lib.stride_tricks import sliding_window_view

MERKEZ_ID = {"codg": 1, "esag": 2}
N_HUCRE = 5112
EKSIK = -32768
TAMPON_GUN = 40
PARCA = 1024          # bellek için sütun dilimi

SEMA_SQL = """
CREATE TABLE IF NOT EXISTS tarama_ozet (
    deneme             text        NOT NULL,
    merkez_id          smallint    NOT NULL,
    k                  real        NOT NULL,
    epok               timestamptz NOT NULL,
    min_iqr_tecu       real        NOT NULL,
    n_gecerli          smallint    NOT NULL,
    alan_gecerli_km2   real        NOT NULL,
    alan_pozitif_km2   real        NOT NULL,
    alan_negatif_km2   real        NOT NULL,
    PRIMARY KEY (deneme, merkez_id, k, epok)
);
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


def deneme_coz(ad):
    m = re.fullmatch(r"(geri|merkez)(\d+)(_log)?(_ff)?", ad)
    if not m:
        raise argparse.ArgumentTypeError(f"geçersiz deneme adı: {ad} (ör. geri27, merkez15_log_ff)")
    tip, n = m.group(1), int(m.group(2))
    if n < 4:
        raise argparse.ArgumentTypeError("pencere en az 4 gün olmalı")
    return ad, tip, n, bool(m.group(3)), bool(m.group(4))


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
    """Q1, medyan, Q3 — NaN'ları atlayarak, doğrusal interpolasyon (pandas ile aynı)."""
    S = np.sort(W, axis=-1)                       # NaN'lar sona gider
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
    """Fırtına günleri (maske) tabandan çıkarılır (en az min_gun_ff sakin gün gerekir);
    yetersiz kalan yerlerde tüm günlerle (min_gun) hesaplanan tabana dönülür."""
    Xm = Xb.copy()
    Xm[maske] = np.nan
    q1, md, q3 = taban(Xm, tip, n, min_gun_ff)
    eksik = ~np.isfinite(md)
    if eksik.any():
        q1u, mdu, q3u = taban(Xb, tip, n, min_gun)
        q1[eksik], md[eksik], q3[eksik] = q1u[eksik], mdu[eksik], q3u[eksik]
    return q1, md, q3


def tara(ep, X, alan, yil, denemeler, kler, min_iqr, min_iqr_log=0.05, firtina_gunleri=()):
    gun = ep.astype("datetime64[D]")
    saat = ((ep - gun.astype("datetime64[s]")) // np.timedelta64(1, "h")).astype(int)
    tum = np.arange(gun.min(), gun.max() + np.timedelta64(1, "D"))
    gun_idx = (gun - tum[0]).astype(int)
    yil_bas, yil_bit = np.datetime64(f"{yil}-01-01"), np.datetime64(f"{yil + 1}-01-01")
    hedef = (tum >= yil_bas) & (tum < yil_bit)
    maske = np.isin(tum, np.array(sorted(firtina_gunleri), dtype="datetime64[D]"))

    satirlar = []   # (deneme, k, epok_str, n_gec, alan_gec, alan_poz, alan_neg)
    for h in np.unique(saat):
        sec = np.nonzero(saat == h)[0]
        Xd = np.full((tum.size, N_HUCRE), np.nan, np.float32)
        Xd[gun_idx[sec]] = X[sec]
        var = np.zeros(tum.size, bool)
        var[gun_idx[sec]] = True
        satir_sec = hedef & var
        if not satir_sec.any():
            continue
        epok_s = np.datetime_as_string(tum[satir_sec].astype("datetime64[s]") + np.timedelta64(int(h), "h"), unit="s")
        epok_s = np.char.add(np.char.replace(epok_s, "T", " "), "+00")
        Xd_log = None
        for ad, tip, n, log, ff in denemeler:
            deger = n if tip == "geri" else 2 * (n // 2)
            min_gun = max(1, int(0.75 * deger))
            min_gun_ff = max(1, int(0.5 * deger))
            if log:
                if Xd_log is None:
                    Xd_log = np.log(Xd / np.float32(10.0) + np.float32(1.0))
                Xb, taban_alt = Xd_log, min_iqr_log
            else:
                Xb, taban_alt = Xd, min_iqr
            q1, md, q3 = (taban_ff(Xb, maske, tip, n, min_gun, min_gun_ff) if ff
                          else taban(Xb, tip, n, min_gun))
            d = Xb[satir_sec].astype(np.float64)
            m = md[satir_sec]
            iqr = np.maximum(q3[satir_sec] - q1[satir_sec], taban_alt)
            gecerli = np.isfinite(d) & np.isfinite(m)
            n_gec = gecerli.sum(axis=1)
            a_gec = gecerli @ alan
            for k in kler:
                with np.errstate(invalid="ignore"):
                    poz = gecerli & (d > m + k * iqr)
                    neg = gecerli & (d < m - k * iqr)
                a_poz, a_neg = poz @ alan, neg @ alan
                for j in range(len(epok_s)):
                    satirlar.append((ad, k, epok_s[j], int(n_gec[j]), a_gec[j], a_poz[j], a_neg[j]))
    return satirlar


def main():
    ap = argparse.ArgumentParser(description="Anomali yöntemi parametre taraması")
    ap.add_argument("--yil", nargs="+", type=int, required=True, help="Taranacak yıl(lar), ör. --yil 2015")
    ap.add_argument("--merkez", nargs="+", default=["codg", "esag"], choices=sorted(MERKEZ_ID))
    ap.add_argument("--deneme", nargs="+", type=deneme_coz,
                    default=[deneme_coz(x) for x in ("merkez15", "merkez15_log", "merkez15_ff", "merkez15_log_ff")])
    ap.add_argument("--k", nargs="+", type=float, default=[1.5, 2.0, 3.0])
    ap.add_argument("--min-iqr", type=float, default=1.0, help="IQR alt sınırı, TECU (varsayılan 1.0)")
    ap.add_argument("--min-iqr-log", type=float, default=0.05, help="_log denemeleri için IQR alt sınırı (varsayılan 0.05)")
    ap.add_argument("--firtina-esik", type=float, default=-50.0, help="_ff: günlük min Dst eşiği, nT (varsayılan -50)")
    ap.add_argument("--dbname", default="ionosfer")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", default="5432")
    ap.add_argument("--user", default="postgres")
    args = ap.parse_args()

    conn = psycopg.connect(dbname=args.dbname, host=args.host, port=args.port, user=args.user)
    with conn.cursor() as cur:
        cur.execute("SET timezone = 'UTC'")
        cur.execute(SEMA_SQL)
        cur.execute("SELECT alan_km2 FROM gim_hucre ORDER BY hucre_id")
        alan = np.array([r[0] for r in cur.fetchall()], dtype=np.float64)
        firtina_gunleri = []
        if any(d[4] for d in args.deneme):
            cur.execute("SELECT (zaman AT TIME ZONE 'UTC')::date FROM dst_saatlik GROUP BY 1 HAVING min(dst_nt) <= %s",
                        (args.firtina_esik,))
            firtina_gunleri = [np.datetime64(r[0], "D") for r in cur.fetchall()]
    conn.commit()
    if alan.size != N_HUCRE:
        sys.exit(f"gim_hucre {alan.size} satır, {N_HUCRE} bekleniyordu")

    adlar = [d[0] for d in args.deneme]
    print(f"Denemeler: {', '.join(adlar)} | k: {args.k} | min_iqr: {args.min_iqr} TECU | "
          f"min_iqr_log: {args.min_iqr_log}" + (f" | fırtına günü (Dst <= {args.firtina_esik:g}): {len(firtina_gunleri)}"
                                                 if firtina_gunleri else ""))
    t_genel = time.time()
    for kod in args.merkez:
        mid = MERKEZ_ID[kod]
        for yil in args.yil:
            t0 = time.time()
            # merkez pencere yıl sonunda ileriye de baktığı için iki yanda tampon okunur
            ep, X = matris_oku(conn, mid, utc(yil) - timedelta(days=TAMPON_GUN),
                               utc(yil + 1) + timedelta(days=TAMPON_GUN))
            t_oku = time.time() - t0
            if X.shape[0] == 0:
                print(f"{kod} {yil}: veri yok, atlandı")
                continue
            satirlar = tara(ep, X, alan, yil, args.deneme, args.k, args.min_iqr * 10.0,
                            args.min_iqr_log, firtina_gunleri)
            t_hes = time.time() - t0 - t_oku
            tampon = io.StringIO()
            for ad, k, e, ng, ag, apz, ang in satirlar:
                tampon.write(f"{ad},{mid},{k},{e},{args.min_iqr},{ng},{ag:.1f},{apz:.1f},{ang:.1f}\n")
            tampon.seek(0)
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("SET timezone = 'UTC'")
                    cur.execute("DELETE FROM tarama_ozet WHERE merkez_id = %s AND deneme = ANY(%s) AND k = ANY(%s)"
                                " AND epok >= %s AND epok < %s",
                                (mid, adlar, [float(k) for k in args.k], utc(yil), utc(yil + 1)))
                    with cur.copy("COPY tarama_ozet (deneme, merkez_id, k, epok, min_iqr_tecu, n_gecerli,"
                                  " alan_gecerli_km2, alan_pozitif_km2, alan_negatif_km2) FROM STDIN WITH (FORMAT csv)") as cp:
                        while True:
                            parca = tampon.read(1 << 20)
                            if not parca:
                                break
                            cp.write(parca)
            print(f"{kod} {yil}: {len(satirlar):,} özet satırı | okuma {t_oku:.0f} sn, hesap {t_hes:.0f} sn, "
                  f"toplam {time.time() - t0:.0f} sn")
    with conn.cursor() as cur:
        cur.execute("ANALYZE tarama_ozet")
    conn.commit()
    conn.close()
    print(f"Bitti. Toplam {(time.time() - t_genel) / 60:.1f} dk. Sonra: 11_tarama_degerlendirme.sql")


if __name__ == "__main__":
    main()
