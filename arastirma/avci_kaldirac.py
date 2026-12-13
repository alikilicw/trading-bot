"""Funding kesit stratejisi (avci_final.py) kaldiracla: 1000$ 3 yilda ne olur, en kotu dusus, tasfiye riski.
Kullanim: python arastirma/avci_kaldirac.py

Not: test yili bu stratejinin seciminde bir kez kullanildi; kaldirac / oynaklik hedefi 3 yilin tamaminda
gosterilir, ayri bir dogrulama donemi yok (kaldirac Sharpe'i degistirmez, sadece olcekler).

Sabit kaldirac x: her gun portfoy (gross) = x * bakiye; maliyet ve funding da x ile olceklenir.
Oynaklik hedefi: son 30 gunun gerceklesen oynakligina gore kaldirac = hedef / oynaklik (dun bilinen veriyle),
en fazla MAKS_X.
Tasfiye: (a) portfoy: bakiye sifirin altina inerse batmis sayilir. (b) tek pozisyon, izole marjin: pozisyona
ayrilan marjin = pozisyon / x; pozisyon tutulurken (ayni yonde kesintisiz gunler) giristen aleyhte en kotu gun ici
hareket (gunluk yuksek/dusuk) %100/x'e (bakim marjiniyle ~%90/x) ulasirsa o pozisyon tasfiye olurdu."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import arastirma.portfoy as pf  # noqa: E402
from arastirma.avci_final import L, agirlik  # noqa: E402

MAKS_X = 5


def egri(g, x):
    """g: gunluk net (1x), x: sabit sayi veya gunluk seri."""
    e = 1000 * (1 + g * x).clip(lower=0).cumprod()
    return e


def ozet(ad, e):
    dd = (e / e.cummax() - 1).min() * 100
    yil = (e.iloc[-1] / 1000) ** (365 / len(e)) - 1
    yillar = {str(y): (e[e.index.year == y].iloc[-1] / e[e.index.year < y].iloc[-1] - 1) * 100
              for y in [2024, 2025, 2026] if (e.index.year < y).any()}
    return {"ayar": ad, "son_$": e.iloc[-1], "yillik%": yil * 100, "en_kotu_dusus%": dd, "en_dusuk_$": e.min()} | \
        {f"{y}%": v for y, v in yillar.items()}


def pozisyon_mae(p, W):
    """Her kesintisiz pozisyon icin giristen aleyhte en kotu gun ici hareket (%)."""
    s = np.sign(W)
    c, h, lo = p["c"], p["h"], p["l"]
    out = []
    for coin in W.columns:
        yon = s[coin].to_numpy()
        i = 0
        while i < len(yon):
            if yon[i] == 0:
                i += 1
                continue
            j = i
            while j + 1 < len(yon) and yon[j + 1] == yon[i]:
                j += 1
            giris = c[coin].iat[i]
            if j + 1 < len(yon):
                if yon[i] > 0:
                    mae = 1 - lo[coin].iloc[i + 1:j + 2].min() / giris
                else:
                    mae = h[coin].iloc[i + 1:j + 2].max() / giris - 1
                out.append((coin, c.index[i], "long" if yon[i] > 0 else "short", j - i + 1, mae * 100))
            i = j + 1
    return pd.DataFrame(out, columns=["coin", "giris", "yon", "gun", "mae%"])


def main():
    p = pf.panel("1d")
    W = agirlik(p)
    s, _ = pf.calistir(W, p)
    g = s["net"]
    g = g[g.index > g.index[0] + pd.Timedelta(days=L)]
    sat = [ozet(f"{x}x sabit", egri(g, x)) for x in [1, 1.5, 2, 3, 4, 5]]
    oyn = g.rolling(30).std().shift(1) * np.sqrt(365)
    for hedef in [0.15, 0.20, 0.30]:
        x = (hedef / oyn).clip(upper=MAKS_X).fillna(1.0)
        r = ozet(f"oynaklik hedefi %{hedef * 100:.0f} (ort. {x.mean():.1f}x, maks {x.max():.1f}x)", egri(g, x))
        sat.append(r)
    df = pd.DataFrame(sat)
    pd.set_option("display.width", 200)
    print("1000$ ile baslangic (2023-12-24 -> 2026-11-30), maliyet + funding dahil:")
    print(df.to_string(index=False, float_format=lambda v: f"{v:.0f}"))
    print(f"\n1x yillik oynaklik: %{g.std() * np.sqrt(365) * 100:.1f}")

    m = pozisyon_mae(p, W)
    print(f"\nTek pozisyon riski ({len(m)} pozisyon): giristen aleyhte en kotu hareket")
    print(m.sort_values("mae%", ascending=False).head(8).to_string(index=False, float_format=lambda v: f"{v:.1f}"))
    for x in [2, 3, 5, 10]:
        esik = 90 / x
        print(f"  izole {x}x: tasfiye esigi ~%{esik:.0f} aleyhte -> {(m['mae%'] >= esik).sum()} pozisyon tasfiye olurdu")


def gercekci(p, W, x, H=3):
    """Pozisyonlar sadece rebalans gunlerinde (H gunde bir) hedef buyukluge getirilir; arada fiyatla kayar.
    Capraz marjin: bakiye <= 0 -> batis. Doner: gunluk bakiye serisi."""
    c, fon = p["c"].to_numpy(), p["fon"].to_numpy()
    w = W.to_numpy()
    n, m = c.shape
    bakiye, poz = 1000.0, np.zeros(m)                     # poz: coin basina notional ($, isaretli)
    out = np.full(n, np.nan)
    bas = L + 1
    for i in range(bas, n):
        if i > bas:
            r = c[i] / c[i - 1] - 1
            bakiye += (poz * r).sum() - (poz * fon[i]).sum()
            poz = poz * (1 + r)
        if bakiye <= 0:
            out[i:] = 0
            break
        if (i - bas) % H == 0 or np.any(np.sign(w[i]) != np.sign(poz)):
            hedef = w[i] * x * bakiye
            bakiye -= np.abs(hedef - poz).sum() * pf.MALIYET
            poz = hedef
        out[i] = bakiye
    return pd.Series(out, index=p["c"].index).dropna()


def gercekci_ozet():
    p = pf.panel("1d")
    W = agirlik(p)
    sat = []
    for x in [1, 1.5, 2, 3]:
        e = gercekci(p, W, x)
        e.index = e.index + pd.Timedelta(days=1)
        sat.append(ozet(f"{x}x (3 gunde bir esitleme)", e))
    print("\nGercekci model (pozisyonlar arada fiyatla kayar, capraz marjin):")
    print(pd.DataFrame(sat).to_string(index=False, float_format=lambda v: f"{v:.0f}"))


if __name__ == "__main__":
    main()
    gercekci_ozet()
