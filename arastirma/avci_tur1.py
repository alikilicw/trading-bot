"""Strateji avi, tur 1: gunluk trend / momentum / funding aileleri (olcut: arastirma/portfoy.py).
Kullanim: python arastirma/avci_tur1.py
Sadece gelistirme donemi (A, B). Her aile bir parametre izgarasi; tablo + aile dayanikliligi."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.portfoy import ONBELLEK, gelistirme, olcut, satir  # noqa: E402


def tsmom(p, L, uzun_kisa=True):
    s = np.sign(p["c"].pct_change(L))
    if not uzun_kisa:
        s = s.clip(lower=0)
    return s / p["c"].shape[1]


def donchian(p, N, M, uzun_kisa=True):
    c = p["c"]
    ust, alt = c.rolling(N).max().shift(1), c.rolling(N).min().shift(1)
    cik_u, cik_a = c.rolling(M).min().shift(1), c.rolling(M).max().shift(1)
    W = pd.DataFrame(np.nan, index=c.index, columns=c.columns)
    W[c > ust] = 1
    if uzun_kisa:
        W[c < alt] = -1
    # cikislar: long iken M-dip kirilirsa 0, short iken M-tepe kirilirsa 0
    durum = np.zeros(c.shape[1])
    out = np.zeros(c.shape)
    giris = W.to_numpy()
    cv, cu, ca = c.to_numpy(), cik_u.to_numpy(), cik_a.to_numpy()
    for i in range(len(c)):
        g = giris[i]
        durum = np.where(~np.isnan(g), g, durum)
        durum = np.where((durum > 0) & (cv[i] < cu[i]), 0, durum)
        durum = np.where((durum < 0) & (cv[i] > ca[i]), 0, durum)
        out[i] = durum
    return pd.DataFrame(out, index=c.index, columns=c.columns) / c.shape[1]


def ema_kesisim(p, f, s):
    c = p["c"]
    return np.sign(c.ewm(span=f, adjust=False).mean() - c.ewm(span=s, adjust=False).mean()) / c.shape[1]


def kesit(skor, k, H, ters=False):
    """Skora gore en iyi k long, en kotu k short; H barda bir rebalans. Gross 1."""
    r = skor.rank(axis=1, ascending=not ters)
    n = skor.notna().sum(1)
    W = (r > n.values[:, None] - k).astype(float) - (r <= k).astype(float)
    W[skor.isna().any(axis=1)] = 0.0
    W = W / (2 * k)
    maske = np.arange(len(W)) % H == 0
    W[~maske] = np.nan
    return W.ffill().fillna(0.0)


def main():
    p = gelistirme("1d")
    sat = []
    for L in [7, 14, 30, 60, 90]:
        sat.append({"aile": "tsmom_lk"} | satir(f"tsmom L{L}", tsmom(p, L), p))
        sat.append({"aile": "tsmom_l"} | satir(f"tsmom_long L{L}", tsmom(p, L, False), p))
    for N in [10, 20, 40, 55]:
        sat.append({"aile": "donchian"} | satir(f"donchian {N}/{N // 2}", donchian(p, N, N // 2), p))
        sat.append({"aile": "donchian_l"} | satir(f"donchian_long {N}/{N // 2}", donchian(p, N, N // 2, False), p))
    for f, s in [(5, 20), (10, 50), (20, 100), (50, 200)]:
        sat.append({"aile": "ema"} | satir(f"ema {f}/{s}", ema_kesisim(p, f, s), p))
    for L in [3, 7, 14, 30, 60]:
        for H in [1, 3, 7]:
            sat.append({"aile": "xs_mom"} | satir(f"xs_mom L{L} H{H}", kesit(p["c"].pct_change(L), 3, H), p))
    for L in [1, 3, 7]:
        for H in [1, 3]:
            sat.append({"aile": "xs_ters"} | satir(f"xs_ters L{L} H{H}", kesit(p["c"].pct_change(L), 3, H, True), p))
    for L in [1, 3, 7, 14]:
        for H in [1, 3, 7]:
            fon = p["fon"].rolling(L).sum()
            sat.append({"aile": "xs_fon"} | satir(f"xs_fon L{L} H{H} (yuksek fon short)", kesit(fon, 3, H, True), p))
    al_tut = pd.DataFrame(1.0 / p["c"].shape[1], index=p["c"].index, columns=p["c"].columns)
    sat.append({"aile": "referans"} | satir("al-tut esit", al_tut, p))
    df = pd.DataFrame(sat)
    df["olcut"] = df.apply(olcut, axis=1)
    os.makedirs(ONBELLEK, exist_ok=True)
    df.to_csv(os.path.join(ONBELLEK, "tur1.csv"), index=False)
    kol = ["ad", "sharpe_A", "sharpe_B", "alfa_sh_A", "alfa_sh_B", "beta_B", "yillik%_A", "yillik%_B", "dd%_B",
           "maliyet%_B", "fon%_B", "islem_B", "sh_eniyisiz_B", "olcut"]
    pd.set_option("display.width", 250)
    print(df[kol].to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    d = df[df["aile"] != "referans"]
    print("\nAile dayanikliligi (A ve B Sharpe > 0 orani):")
    print(d.groupby("aile").apply(lambda x: ((x["sharpe_A"] > 0) & (x["sharpe_B"] > 0)).mean(), include_groups=False)
          .round(2).to_string())
    print(f"\nTaranan konfigurasyon: {len(d)}; olcutu gecen: {int(d['olcut'].sum())}")


if __name__ == "__main__":
    main()
