"""EMA hizli/yavas kesisimi, klasik kullanimla: kesisim mumunun kapanisinda gir, TERS kesisimde cik.
Kullanim: python arastirma/ema_kesisim.py [COIN] [hizli] [yavas]   (varsayilan SOL 9 21)
Cesitler: (a) hep piyasada (ters kesisimde don), (b) sadece 4s trend yonunde, (c) +hedef gelirse erken kar al.
Maliyet: islem basina gidis-donus 2*(komisyon+kayma) = %0.14. Ilk %70 egitim, son %30 test (tara.py ile ayni sinir)."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.ozellikler import hizala, ust_tf  # noqa: E402
from arastirma.veri import mumlar  # noqa: E402
from core.gostergeler import ema  # noqa: E402

MALIYET = 0.14       # %
ISINMA = 900


def islemler(df, hizli, yavas, filtre=None, hedef=None):
    """Doner: DataFrame[giris_i, cikis_i, yon, net, mfe, neden]. Giris/cikis mum kapanisinda."""
    c, h, l = df["c"].to_numpy(), df["h"].to_numpy(), df["l"].to_numpy()
    fark = np.sign((ema(df["c"], hizli) - ema(df["c"], yavas)).to_numpy())
    kes = np.flatnonzero((fark != np.roll(fark, 1)) & (fark != 0))
    kes = kes[kes >= ISINMA]
    out = []
    for a, b in zip(kes[:-1], kes[1:]):
        yon = int(fark[a])
        if filtre is not None and filtre[a] != yon:
            continue
        g = c[a]
        iyi = (h[a + 1:b + 1] / g - 1) if yon > 0 else (1 - l[a + 1:b + 1] / g)
        neden, cikis_i, brut = "ters kesisim", b, yon * (c[b] / g - 1)
        if hedef is not None:
            j = np.flatnonzero(iyi >= hedef / 100)
            if len(j):
                neden, cikis_i, brut = "hedef", a + 1 + j[0], hedef / 100
        out.append((a, cikis_i, yon, brut * 100 - MALIYET, iyi[:cikis_i - a].max() * 100, neden))
    return pd.DataFrame(out, columns=["giris_i", "cikis_i", "yon", "net", "mfe", "neden"])


def ozet(t, ay):
    if t.empty:
        return "islem yok"
    k, z = t[t.net > 0], t[t.net <= 0]
    return (f"{len(t):4d} islem ({len(t) / ay:4.1f}/ay) | kazanan %{len(k) / len(t) * 100:4.1f} | "
            f"ort kazanc {k.net.mean():+.2f}% ort kayip {z.net.mean():+.2f}% | islem basi {t.net.mean():+.3f}% | "
            f"toplam {t.net.sum():+6.1f}% | PF {k.net.sum() / -z.net.sum():.2f} | "
            f"+%1.3'e ulasan %{(t.mfe >= 1.3).mean() * 100:4.1f}")


def calistir(coin="SOL", hizli=9, yavas=21):
    df = mumlar(coin, "15m")
    u = ust_tf(df, 16)
    ue = ema(u["c"], 50)
    trend = np.nan_to_num(hizala(df, u, 14_400_000, np.sign(u["c"] - ue)))
    n = len(df)
    sinir = ISINMA + int((n - ISINMA) * 0.7)
    gun = lambda m: m.sum() * 15 / 60 / 24 / 30.44  # noqa: E731
    ay = {"egitim": gun(np.arange(n) < sinir) - ISINMA * 15 / 60 / 24 / 30.44, "test": gun(np.arange(n) >= sinir)}
    print(f"\n{coin} 15m EMA{hizli}/{yavas} kesisimi, maliyet %{MALIYET} gidis-donus\n")
    cesitler = {"(a) hep piyasada, ters kesisimde cik": dict(),
                "(b) sadece 4s trend yonunde": dict(filtre=trend),
                "(c) ters kesisim ya da +%1.3 hedef": dict(hedef=1.3),
                "(d) 4s trend + (+%1.3 hedef)": dict(filtre=trend, hedef=1.3)}
    sonuc = {}
    for ad, k in cesitler.items():
        t = islemler(df, hizli, yavas, **k)
        print(ad)
        for b, m in (("egitim", t.giris_i < sinir), ("test", t.giris_i >= sinir)):
            print(f"  {b:6s}: {ozet(t[m], ay[b])}")
        brut = t.net + MALIYET
        print(f"  maliyetsiz islem basi: {brut.mean():+.3f}% | medyan sure {((t.cikis_i - t.giris_i) * 15).median():.0f} dk")
        sonuc[ad] = t
    t = sonuc["(a) hep piyasada, ters kesisimde cik"]
    print(f"\nGorunen ile gercek (a): islemlerin %{(t.mfe >= 1.3).mean() * 100:.0f}'i bir ara +%1.3 karda, "
          f"ama cikista kalan ort {t[t.mfe >= 1.3].net.mean():+.2f}% (en iyi anda ort {t[t.mfe >= 1.3].mfe.mean():.2f}%). "
          f"Islemlerin %{(t.mfe < 0.5).mean() * 100:.0f}'i hic +%0.5'e bile cikmadan ters kesisimle kapanmis.")
    return sonuc


if __name__ == "__main__":
    a = sys.argv[1:]
    calistir(a[0] if a else "SOL", int(a[1]) if len(a) > 1 else 9, int(a[2]) if len(a) > 2 else 21)
