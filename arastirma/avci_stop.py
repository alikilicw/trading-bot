"""Funding kesit stratejisi + pozisyon basina felaket stopu (gercekci model: 3 gunde bir esitleme, capraz marjin).
Kullanim: python arastirma/avci_stop.py

Stop: pozisyon acildigi fiyattan (esitlemeler giris fiyatini degistirmez) %s aleyhe giderse, gun ici
(gunluk yuksek/dusuk) tetiklenir; cikis fiyati stop seviyesi, gun o seviyenin otesinde ACILDIYSA acilis fiyati
(bosluk), artı kayma (MALIYET zaten taker + kayma). Stoptan sonra:
  bekle_sira : coin bir sonraki sirlamaya (rebalans gunu) kadar disarida; hala listedeyse yeniden girer
  bekle_cik  : coin listeden cikana kadar disarida (ayni 'stint' icinde yeniden girmez)
Seviyeyi getiriye gore SECMIYORUZ (test yili kullanildi): bakilan sey en kotu dusus ve en buyuk tek gun kaybi.
Uc yil birlikte gosterilir."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import arastirma.portfoy as pf  # noqa: E402
from arastirma.avci_final import H, L, agirlik  # noqa: E402
from arastirma.avci_kaldirac import ozet  # noqa: E402


def sim(p, W, x, stop=None, kural="bekle_sira"):
    o, h, lo, c, fon = (p[k].to_numpy() for k in ["o", "h", "l", "c", "fon"])
    w = W.to_numpy()
    n, m = c.shape
    bakiye, poz = 1000.0, np.zeros(m)
    giris = np.full(m, np.nan)          # pozisyonun acildigi fiyat
    yasak = np.zeros(m, bool)           # stop sonrasi disarida
    out = np.full(n, np.nan)
    gun_kayip = []
    stoplar = 0
    bas = L + 1
    for i in range(bas, n):
        once = bakiye
        if i > bas:
            # gun ici stop kontrolu (dunku pozisyonlar)
            for k in np.flatnonzero(poz != 0):
                if stop is None:
                    continue
                y = np.sign(poz[k])
                seviye = giris[k] * (1 - y * stop)
                vurdu = lo[i, k] <= seviye if y > 0 else h[i, k] >= seviye
                if vurdu:
                    cikis = min(o[i, k], seviye) if y > 0 else max(o[i, k], seviye)
                    r = cikis / c[i - 1, k] - 1
                    bakiye += poz[k] * r - abs(poz[k] * (1 + r)) * pf.MALIYET - poz[k] * fon[i, k]
                    poz[k] = 0
                    yasak[k] = True
                    stoplar += 1
            r = c[i] / c[i - 1] - 1
            bakiye += (poz * r).sum() - (poz * fon[i]).sum()
            poz = poz * (1 + r)
        if bakiye <= 0:
            out[i:] = 0
            break
        hedef_isaret = np.sign(w[i])
        sira_gunu = (i - bas) % H == 0
        # yasak kaldirma
        if kural == "bekle_sira" and sira_gunu:
            yasak[:] = False
        if kural == "bekle_cik":
            yasak &= hedef_isaret != 0
        if sira_gunu or np.any((hedef_isaret != np.sign(poz)) & ~yasak):
            hedef = np.where(yasak, 0.0, w[i] * x * bakiye)
            yeni = (np.sign(hedef) != 0) & (np.sign(hedef) != np.sign(poz))
            giris[yeni] = c[i, yeni]
            bakiye -= np.abs(hedef - poz).sum() * pf.MALIYET
            poz = hedef
        out[i] = bakiye
        gun_kayip.append(bakiye / once - 1)
    e = pd.Series(out, index=p["c"].index).dropna()
    e.index = e.index + pd.Timedelta(days=1)
    return e, stoplar, min(gun_kayip) * 100


def main():
    p = pf.panel("1d")
    W = agirlik(p)
    sat = []
    for x in [1, 2]:
        for stop in [None, 0.15, 0.25, 0.35, 0.50]:
            for kural in (["-"] if stop is None else ["bekle_sira", "bekle_cik"]):
                e, ns, gk = sim(p, W, x, stop, kural)
                ad = f"{x}x " + ("stopsuz" if stop is None else f"stop %{stop * 100:.0f} {kural}")
                sat.append(ozet(ad, e) | {"stop_sayisi": ns, "en_kotu_gun%": gk})
    df = pd.DataFrame(sat)
    pd.set_option("display.width", 220)
    print("1000$ (2023-12-24 -> 2026-11-30), gercekci model, maliyet + funding dahil:")
    print(df.to_string(index=False, float_format=lambda v: f"{v:.1f}" if abs(v) < 100 else f"{v:.0f}"))


if __name__ == "__main__":
    main()
