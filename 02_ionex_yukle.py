#!/usr/bin/env python3
"""
02_ionex_yukle.py — IONEX küresel iyonosfer haritalarını (GIM) PostGIS'e yükler.

Ne yapar:
  * Verilen klasörü (alt klasörler dahil) tarar, codgDDD0.YYi / esagDDD0.YYi
    dosyalarını bulur ve tarih sırasıyla yükler. Yalnızca açılmış (.Z olmayan)
    dosyaları okur.
  * Her dosyadaki TEC ve (varsa) RMS haritalarını ayrıştırır.
  * Günün sonundaki 24:00 haritası, ertesi günün 00:00 haritasıyla aynı epoğa
    düştüğü için atlanır (yinelenen satır oluşmaz).
  * Boylam 180 sütunu, -180 ile aynı meridyen olduğu için atlanır
    (71 x 72 = 5112 hücre / harita).
  * Her dosya tek bir işlemde (transaction) COPY ile yüklenir ve yukleme_log
    tablosuna yazılır. Script yarıda kalırsa tekrar çalıştırdığınızda
    yüklenmiş dosyaları atlar.

Bağlantı parolası script'e YAZILMAZ. libpq'nun standart yollarından biriyle verin:
  * Windows: %APPDATA%\\postgresql\\pgpass.conf dosyası
        localhost:5432:ionosfer:postgres:PAROLANIZ
  * veya oturum için ortam değişkeni:  set PGPASSWORD=...  (PowerShell: $env:PGPASSWORD="...")

Örnekler:
  # Önce tek yılla deneme (önerilen):
  python 02_ionex_yukle.py --klasor "C:\\...\\ion_mapping" --merkez codg esag --yil 2015
  # Yalnızca ayrıştırma testi, veritabanına yazmadan:
  python 02_ionex_yukle.py --klasor "C:\\...\\ion_mapping" --merkez codg --yil 2015 --kuru
  # Tamamı:
  python 02_ionex_yukle.py --klasor "C:\\...\\ion_mapping" --merkez codg esag
"""
import argparse
import glob
import io
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

MERKEZ_ID = {"codg": 1, "esag": 2}
DOSYA_RE = re.compile(r"^([a-z]{4})(\d{3})0\.(\d{2})i$", re.IGNORECASE)

# Beklenen GIM ızgarası
ENLEM1, ENLEM2, DENLEM = 87.5, -87.5, -2.5
BOYLAM1, BOYLAM2, DBOYLAM = -180.0, 180.0, 5.0
N_ENLEM = 71
N_BOYLAM_DOSYA = 73       # dosyada (-180 ... 180)
N_BOYLAM = 72             # tabloda (-180 ... 175)
EKSIK = 9999


class IonexHata(Exception):
    pass


def _etiket(satir):
    return satir[60:].strip()


def ayristir(yol):
    """Bir IONEX dosyasını okur.

    Döndürür: {"tec": {harita_no: (epok, [[int|None]*73]*71)},
               "rms": {harita_no: [[int|None]*73]*71},
               "us": baslik_ussu}
    Değerler dosyadaki ham tamsayılardır; birim 10**us TECU.
    """
    with open(yol, "r", encoding="ascii", errors="replace") as f:
        satirlar = f.read().splitlines()

    baslik_ussu = -1
    enlem_kfg = boylam_kfg = None
    i = 0
    n = len(satirlar)
    while i < n:
        s = satirlar[i]
        et = _etiket(s)
        if et == "END OF HEADER":
            i += 1
            break
        if et == "EXPONENT":
            baslik_ussu = int(s[:6])
        elif et == "LAT1 / LAT2 / DLAT":
            enlem_kfg = (float(s[2:8]), float(s[8:14]), float(s[14:20]))
        elif et == "LON1 / LON2 / DLON":
            boylam_kfg = (float(s[2:8]), float(s[8:14]), float(s[14:20]))
        i += 1
    else:
        raise IonexHata("END OF HEADER bulunamadı")

    if enlem_kfg != (ENLEM1, ENLEM2, DENLEM) or boylam_kfg != (BOYLAM1, BOYLAM2, DBOYLAM):
        raise IonexHata(f"beklenmeyen ızgara: enlem={enlem_kfg} boylam={boylam_kfg}")

    tec, rms = {}, {}
    tur = None            # "tec" | "rms" | "yoksay"
    harita_no = None
    epok = None
    us = baslik_ussu
    izgara = None

    while i < n:
        s = satirlar[i]
        et = _etiket(s)
        i += 1
        if et == "START OF TEC MAP":
            tur, harita_no, epok, us = "tec", int(s[:6]), None, baslik_ussu
            izgara = [None] * N_ENLEM
        elif et == "START OF RMS MAP":
            tur, harita_no, epok, us = "rms", int(s[:6]), None, baslik_ussu
            izgara = [None] * N_ENLEM
        elif et == "START OF HEIGHT MAP":
            tur = "yoksay"
        elif et == "EPOCH OF CURRENT MAP" and tur in ("tec", "rms"):
            y, ay, g, sa, dk, sn = (int(x) for x in s[:36].split())
            epok = datetime(y, ay, g, tzinfo=timezone.utc) + timedelta(hours=sa, minutes=dk, seconds=sn)
        elif et == "EXPONENT" and tur in ("tec", "rms"):
            us = int(s[:6])
        elif et == "LAT/LON1/LON2/DLON/H" and tur in ("tec", "rms"):
            enlem = float(s[2:8])
            ei = round((ENLEM1 - enlem) / -DENLEM)
            if not (0 <= ei < N_ENLEM) or abs(ENLEM1 + ei * DENLEM - enlem) > 1e-6:
                raise IonexHata(f"beklenmeyen enlem {enlem} (satır {i})")
            degerler = []
            while len(degerler) < N_BOYLAM_DOSYA:
                if i >= n:
                    raise IonexHata("dosya bir enlem satırının ortasında bitti")
                veri = satirlar[i][:80]
                i += 1
                for k in range(0, len(veri), 5):
                    alan = veri[k:k + 5].strip()
                    if alan:
                        degerler.append(int(alan))
            if len(degerler) != N_BOYLAM_DOSYA:
                raise IonexHata(f"enlem {enlem}: {len(degerler)} değer okundu, {N_BOYLAM_DOSYA} bekleniyordu")
            izgara[ei] = [None if v == EKSIK else v * 10 ** (us + 1) for v in degerler]
        elif et in ("END OF TEC MAP", "END OF RMS MAP") and tur in ("tec", "rms"):
            if any(r is None for r in izgara):
                raise IonexHata(f"{tur} haritası {harita_no}: eksik enlem satırları")
            if tur == "tec":
                if epok is None:
                    raise IonexHata(f"TEC haritası {harita_no}: epok yok")
                tec[harita_no] = (epok, izgara)
            else:
                rms[harita_no] = izgara
            tur = None
        elif et in ("END OF HEIGHT MAP",):
            tur = None
        elif et == "END OF FILE":
            break

    if not tec:
        raise IonexHata("hiç TEC haritası bulunamadı")
    return {"tec": tec, "rms": rms}


def _deger(v):
    """0.1 TECU tamsayısı ya da \\N."""
    if v is None:
        return r"\N"
    return str(int(round(v)))


def copy_metni(veri, merkez_id, gun):
    """Bir dosyanın, o güne ait haritalarını COPY metnine çevirir."""
    tampon = io.StringIO()
    tutulan = []
    for no in sorted(veri["tec"]):
        epok, tec_izgara = veri["tec"][no]
        if epok.date() != gun:          # 24:00 haritası (ertesi gün 00:00) atlanır
            continue
        rms_izgara = veri["rms"].get(no)
        epok_s = epok.strftime("%Y-%m-%d %H:%M:%S+00")
        for ei in range(N_ENLEM):
            tsatir = tec_izgara[ei]
            rsatir = rms_izgara[ei] if rms_izgara is not None else None
            taban = ei * N_BOYLAM
            for bj in range(N_BOYLAM):   # 180 sütunu (indeks 72) atlanır
                rv = rsatir[bj] if rsatir is not None else None
                tampon.write(f"{epok_s}\t{taban + bj}\t{merkez_id}\t{_deger(tsatir[bj])}\t{_deger(rv)}\n")
        tutulan.append(epok)
    return tampon.getvalue(), tutulan


def dosyalari_bul(klasor, merkezler, yillar):
    bulunan = []
    for yol in glob.glob(os.path.join(klasor, "**", "*"), recursive=True):
        ad = os.path.basename(yol)
        m = DOSYA_RE.match(ad)
        if not m or not os.path.isfile(yol):
            continue
        kod, gun_no, yy = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        yil = 2000 + yy if yy < 80 else 1900 + yy
        if kod not in merkezler or (yillar and yil not in yillar):
            continue
        gun = date(yil, 1, 1) + timedelta(days=gun_no - 1)
        bulunan.append((kod, gun, ad.lower(), yol))
    # Aynı ada sahip iki kopya varsa ilkini al, uyar
    tekil, gorulen = [], {}
    for kayit in sorted(bulunan, key=lambda r: (r[0], r[1], r[3])):
        if kayit[2] in gorulen:
            print(f"UYARI: {kayit[2]} iki kez bulundu, ikincisi atlanıyor: {kayit[3]}")
            continue
        gorulen[kayit[2]] = kayit[3]
        tekil.append(kayit)
    return tekil


def main():
    ap = argparse.ArgumentParser(description="IONEX GIM dosyalarını PostGIS'e yükler.")
    ap.add_argument("--klasor", required=True, help="IONEX dosyalarının bulunduğu ana klasör (alt klasörler taranır)")
    ap.add_argument("--merkez", nargs="+", default=["codg", "esag"], choices=sorted(MERKEZ_ID))
    ap.add_argument("--yil", nargs="*", type=int, default=[], help="Yalnızca bu yıllar (ör. --yil 2015)")
    ap.add_argument("--dbname", default="ionosfer")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", default="5432")
    ap.add_argument("--user", default="postgres")
    ap.add_argument("--kuru", action="store_true", help="Veritabanına yazma; yalnızca ayrıştır ve özetle")
    ap.add_argument("--hata-dosyasi", default="yukleme_hatalari.txt")
    args = ap.parse_args()

    dosyalar = dosyalari_bul(args.klasor, set(args.merkez), set(args.yil))
    if not dosyalar:
        sys.exit("Hiç IONEX dosyası bulunamadı. --klasor yolunu ve --yil filtresini kontrol edin.")
    print(f"{len(dosyalar)} dosya bulundu.")

    conn = cur = None
    yuklenmis = set()
    if not args.kuru:
        import psycopg
        conn = psycopg.connect(dbname=args.dbname, host=args.host, port=args.port, user=args.user)
        cur = conn.cursor()
        cur.execute("SET synchronous_commit = off")
        cur.execute("SELECT dosya FROM yukleme_log")
        yuklenmis = {r[0] for r in cur.fetchall()}
        conn.commit()
        if yuklenmis:
            print(f"{len(yuklenmis)} dosya daha önce yüklenmiş; atlanacak.")

    sayac = {"yuklenen": 0, "atlanan": 0, "hatali": 0, "satir": 0}
    harita_dagilimi = {}
    t0 = time.time()
    bekleyen = [d for d in dosyalar if d[2] not in yuklenmis]
    sayac["atlanan"] = len(dosyalar) - len(bekleyen)

    with open(args.hata_dosyasi, "a", encoding="utf-8") as hata_f:
        for k, (kod, gun, ad, yol) in enumerate(bekleyen, 1):
            try:
                veri = ayristir(yol)
                metin, epoklar = copy_metni(veri, MERKEZ_ID[kod], gun)
                if not epoklar:
                    raise IonexHata(f"dosyada {gun} tarihine ait harita yok")
                satir = len(epoklar) * N_ENLEM * N_BOYLAM
                rms_var = bool(veri["rms"])
                if not args.kuru:
                    with conn.transaction():
                        with cur.copy("COPY tec_olcum (epok, hucre_id, merkez_id, tec, rms) FROM STDIN") as cp:
                            cp.write(metin)
                        cur.execute(
                            "INSERT INTO yukleme_log (dosya, merkez_id, ilk_epok, son_epok, harita_sayisi, satir_sayisi, rms_var)"
                            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (ad, MERKEZ_ID[kod], epoklar[0], epoklar[-1], len(epoklar), satir, rms_var))
                sayac["yuklenen"] += 1
                sayac["satir"] += satir
                anahtar = (kod, gun.year, len(epoklar))
                harita_dagilimi[anahtar] = harita_dagilimi.get(anahtar, 0) + 1
            except Exception as e:  # dosya bazında hata: kaydet, devam et
                if conn is not None and not conn.closed and conn.info.transaction_status != 0:
                    conn.rollback()
                sayac["hatali"] += 1
                hata_f.write(f"{datetime.now().isoformat(timespec='seconds')}\t{yol}\t{type(e).__name__}: {e}\n")
                hata_f.flush()
                print(f"HATA {ad}: {e}")

            if k % 25 == 0 or k == len(bekleyen):
                gecen = time.time() - t0
                hiz = k / gecen if gecen > 0 else 0
                kalan = (len(bekleyen) - k) / hiz if hiz > 0 else 0
                print(f"  {k}/{len(bekleyen)} dosya | {sayac['satir']:,} satır | "
                      f"{hiz:.1f} dosya/sn | kalan ~{kalan / 60:.1f} dk")

    if conn is not None:
        conn.close()

    print("\nÖZET")
    print(f"  yüklenen dosya : {sayac['yuklenen']}")
    print(f"  atlanan dosya  : {sayac['atlanan']} (daha önce yüklenmiş)")
    print(f"  hatalı dosya   : {sayac['hatali']}" + (f"  -> ayrıntı: {args.hata_dosyasi}" if sayac["hatali"] else ""))
    print(f"  toplam satır   : {sayac['satir']:,}" + ("  (kuru çalıştırma, yazılmadı)" if args.kuru else ""))
    print(f"  süre           : {(time.time() - t0) / 60:.1f} dk")
    print("\nGünlük harita sayısı dağılımı (merkez, yıl, harita/gün: dosya sayısı):")
    for (kod, yil, h), adet in sorted(harita_dagilimi.items()):
        print(f"  {kod} {yil}  {h:>2} harita/gün : {adet} dosya")


if __name__ == "__main__":
    main()
