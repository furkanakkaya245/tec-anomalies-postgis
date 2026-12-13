#!/usr/bin/env python3
"""
15_permutasyon.py — Büyük anomali olaylarının fırtınalarla çakışmasının anlamlılığı.

Soru: Büyük olayların fırtına penceresine düşme oranı, olaylar zamanda rastgele
yerleşseydi beklenecek orandan anlamlı biçimde yüksek mi?

Yöntem (dairesel kaydırma permütasyonu):
  * Gözlenen oran: büyük olayların [başlangıç, bitiş] aralığı bir fırtına penceresiyle
    (Dst minimumu -24 sa / +48 sa) kesişenlerin oranı.
  * Olay serisinin tamamı, analiz dönemi içinde dairesel olarak (sona taşan başa dolar)
    rastgele bir miktar kaydırılır ve oran yeniden hesaplanır. Olaylar arasındaki zaman
    ilişkisi ve süreleri korunur; yalnızca fırtınalarla hizalanmaları bozulur.
  * İki sıfır hipotezi:
      genel     : kaydırma 30 gün ile (dönem - 30 gün) arasında herhangi bir değer
      mevsimsel : kaydırma ±10..90 gün; mevsim (ekinoks) hizası korunur, yalnızca
                  gün ölçeğindeki fırtına ilişkisi bozulur. Daha katı testtir.
  * p = (1 + gözlenenden büyük/eşit permütasyon sayısı) / (N + 1)

Çıktı ekrana ve --cikti dosyasına (UTF-8) yazılır.
Örnek:  python 15_permutasyon.py
"""
import argparse
import sys

import numpy as np
import psycopg

MERKEZ = {1: "codg", 2: "esag"}


def birlestir(bas, bit):
    """Sıralı ve çakışmayan aralıklar."""
    if len(bas) == 0:
        return np.array([]), np.array([])
    sira = np.argsort(bas)
    bas, bit = bas[sira], bit[sira]
    ob, os_ = [bas[0]], [bit[0]]
    for b, e in zip(bas[1:], bit[1:]):
        if b <= os_[-1]:
            os_[-1] = max(os_[-1], e)
        else:
            ob.append(b)
            os_.append(e)
    return np.array(ob), np.array(os_)


def cakisma_orani(s, e, wb, we):
    """[s, e] aralıklarından kaçı herhangi bir [wb, we] penceresiyle kesişiyor (oran)."""
    if len(s) == 0 or len(wb) == 0:
        return 0.0
    idx = np.searchsorted(we, s, side="left")          # bitişi >= s olan ilk pencere
    gecerli = idx < len(wb)
    kes = np.zeros(len(s), bool)
    kes[gecerli] = wb[idx[gecerli]] <= e[gecerli]
    return kes.mean()


def permutasyon(s, e, wb, we, T, n_perm, rng, tip):
    """Dairesel kaydırma ile oran dağılımı. s, e, wb, we: dönem başından saat cinsinden."""
    sure = e - s
    # dairesel taşma için pencereleri bir dönem sonrasına da kopyala
    wb2, we2 = birlestir(np.concatenate([wb, wb + T]), np.concatenate([we, we + T]))
    sonuc = np.empty(n_perm)
    for i in range(n_perm):
        if tip == "genel":
            kay = rng.uniform(720.0, T - 720.0)
        else:
            kay = rng.uniform(240.0, 2160.0) * rng.choice([-1.0, 1.0])
        s2 = np.mod(s + kay, T)
        sonuc[i] = cakisma_orani(s2, s2 + sure, wb2, we2)
    return sonuc


def main():
    ap = argparse.ArgumentParser(description="Olay-fırtına çakışması için permütasyon testi")
    ap.add_argument("--n-perm", type=int, default=2000, help="Permütasyon sayısı (varsayılan 2000)")
    ap.add_argument("--min-alan", type=float, default=5e6, help="Büyük olay: en büyük alan, km² (varsayılan 5e6)")
    ap.add_argument("--min-sure", type=float, default=4.0, help="Büyük olay: en kısa süre, saat (varsayılan 4)")
    ap.add_argument("--tohum", type=int, default=42, help="Rastgele sayı tohumu (tekrarlanabilirlik)")
    ap.add_argument("--cikti", default="permutasyon_sonuc.txt")
    ap.add_argument("--dbname", default="ionosfer")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", default="5432")
    ap.add_argument("--user", default="postgres")
    args = ap.parse_args()
    rng = np.random.default_rng(args.tohum)

    conn = psycopg.connect(dbname=args.dbname, host=args.host, port=args.port, user=args.user)
    cur = conn.cursor()
    cur.execute("SET timezone = 'UTC'")
    satirlar = []
    satirlar.append(f"Permütasyon testi | N = {args.n_perm} | büyük olay: alan >= {args.min_alan:,.0f} km², "
                    f"süre >= {args.min_sure:g} sa | tohum = {args.tohum}")
    satirlar.append("Fırtına penceresi: Dst minimumu -24 sa / +48 sa. 'tum' = şiddetli + en az 3 saatlik orta.")
    satirlar.append("")
    baslik = (f"{'merkez':6} {'isaret':8} {'firtina':9} {'olay':>5} {'gozlenen%':>9} "
              f"{'genel_ort%':>10} {'genel_95%':>9} {'kat':>5} {'p_genel':>8} "
              f"{'mevs_ort%':>9} {'mevs_95%':>8} {'kat':>5} {'p_mevs':>8}")
    satirlar.append(baslik)
    satirlar.append("-" * len(baslik))

    for mid, kod in MERKEZ.items():
        cur.execute("SELECT min(epok), max(epok) FROM anomali_ozet WHERE merkez_id = %s", (mid,))
        d_bas, d_bit = cur.fetchone()
        if d_bas is None:
            continue
        T = (d_bit - d_bas).total_seconds() / 3600.0

        def saat(ts):
            return np.array([(t - d_bas).total_seconds() / 3600.0 for t in ts], dtype=np.float64)

        pencereler = {}
        for ad, kosul in (("tum", "(f.sinif = 'siddetli' OR f.esik_alti_saat >= 3)"), ("siddetli", "f.sinif = 'siddetli'")):
            cur.execute(f"SELECT f.min_zaman FROM firtina_olay f WHERE {kosul} AND f.min_zaman BETWEEN %s AND %s",
                        (d_bas, d_bit))
            mz = saat([r[0] for r in cur.fetchall()])
            wb, we = birlestir(mz - 24.0, mz + 48.0)
            pencereler[ad] = (wb, we)

        for isaret, isr_ad in ((1, "pozitif"), (-1, "negatif")):
            cur.execute("SELECT baslangic, bitis FROM anomali_olay WHERE merkez_id = %s AND isaret = %s "
                        "AND max_alan_km2 >= %s AND sure_saat >= %s ORDER BY baslangic",
                        (mid, isaret, args.min_alan, args.min_sure))
            r = cur.fetchall()
            if not r:
                continue
            s, e = saat([x[0] for x in r]), saat([x[1] for x in r])
            for f_ad, (wb, we) in pencereler.items():
                gozlenen = cakisma_orani(s, e, wb, we)
                g = permutasyon(s, e, wb, we, T, args.n_perm, rng, "genel")
                m = permutasyon(s, e, wb, we, T, args.n_perm, rng, "mevsimsel")
                p_g = (1 + np.sum(g >= gozlenen)) / (args.n_perm + 1)
                p_m = (1 + np.sum(m >= gozlenen)) / (args.n_perm + 1)
                kat_g = gozlenen / g.mean() if g.mean() > 0 else float("nan")
                kat_m = gozlenen / m.mean() if m.mean() > 0 else float("nan")
                satirlar.append(
                    f"{kod:6} {isr_ad:8} {f_ad:9} {len(s):>5} {100 * gozlenen:>9.1f} "
                    f"{100 * g.mean():>10.1f} {100 * np.percentile(g, 95):>9.1f} {kat_g:>5.2f} {p_g:>8.4f} "
                    f"{100 * m.mean():>9.1f} {100 * np.percentile(m, 95):>8.1f} {kat_m:>5.2f} {p_m:>8.4f}")
    conn.close()

    satirlar.append("")
    satirlar.append(f"p değerinin alt sınırı 1/(N+1) = {1 / (args.n_perm + 1):.4f}; bu değer 'p < {1 / (args.n_perm + 1):.4f}' diye raporlanır.")
    metin = "\n".join(satirlar)
    print(metin)
    with open(args.cikti, "w", encoding="utf-8") as f:
        f.write(metin + "\n")
    print(f"\nSonuç dosyası: {args.cikti}")


if __name__ == "__main__":
    main()
