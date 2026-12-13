"""Portfoy backtest altyapisi (strateji avi). 15 coin, agirlik matrisi -> net getiri; maliyet + funding dahil.

BASARI OLCUTU ("umut verici" strateji), avdan ONCE sabitlendi:
  1. A (2023-12-01 -> 2024-12-01) ve B (2024-12-01 -> 2025-12-01) yillarinda AYRI AYRI net yillik Sharpe >= 1.0
     (komisyon + kayma + funding dahil).
  2. Piyasa disi getiri: esit agirlikli al-tut (15 coin) getirisine regresyondan kalan (alfa) yillik Sharpe'i
     iki yilda da >= 0.5 (bogada long kalarak 'kazanmak' sayilmaz).
  3. B'de en az 50 pozisyon degisimi (rebalans/islem) ve kar tek coinden gelmiyor (en iyi coin cikarilinca B
     Sharpe > 0).
  4. Dayaniklilik: ailedeki komsu parametrelerin cogunda (>= %60) A ve B Sharpe > 0.
  5. Final: olcutleri gecen TEK aday test yilinda (2025-12-01 -> 2026-12-01) bir kez: net Sharpe >= 0.5.
  Taranan konfigurasyon sayisi her turda yazilir (cok deneme -> sans eseri iyi sonuc).

Kurallar (motorla uyumlu): sinyal bar KAPANISINDA, pozisyon o kapanistan sonraki bar boyunca tutulur.
Maliyet: agirlik degisimi basina (komisyon 0.05 + kayma 0.02) = %0.07 (taker). Funding: tutulan agirlik x oran
(pozitif oran long oder, short alir). Agirliklar: her coin en fazla 1/N, |toplam| <= 1 (kaldiracsiz portfoy)."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veriseti import COINLER, KOK, fonlama, yukle  # noqa: E402

MALIYET = 0.0007
DONEMLER = {"A": ("2023-12-01", "2024-12-01"), "B": ("2024-12-01", "2025-12-01"),
            "TEST": ("2025-12-01", "2026-12-01")}
GELISTIRME = ("2023-12-01", "2025-12-01")
ONBELLEK = os.path.join(KOK, "sonuclar", "avci")


def panel(tf="1h"):
    """(o, h, l, c, v, fon) DataFrame sozlugu: index UTC zaman, sutun coin. Tum veri araligi (test dahil);
    test yilini kesmek cagiranin isi (kes())."""
    yol = os.path.join(ONBELLEK, f"panel_{tf}.pkl")
    if os.path.exists(yol):
        return pd.read_pickle(yol)
    os.makedirs(ONBELLEK, exist_ok=True)
    d = {k: {} for k in "ohlcv"}
    fon = {}
    for coin in COINLER:
        df = yukle(coin, tf).set_index("t")
        for k in "ohlcv":
            d[k][coin] = df[k]
        f = fonlama(coin)
        # funding ani -> o ani iceren bar (bar acilisi <= t < kapanis); bar t+1 getirisine eklenir
        adim = df.index[1] - df.index[0]
        fon[coin] = f.groupby(f["t"] // adim * adim)["oran"].sum()
    out = {k: pd.DataFrame(v).sort_index() for k, v in d.items()}
    out["fon"] = pd.DataFrame(fon).reindex(out["c"].index).fillna(0.0)
    for k in out:
        out[k].index = pd.to_datetime(out[k].index, unit="ms", utc=True)
    pd.to_pickle(out, yol)
    return out


def kes(p, bas, bit):
    b, s = pd.Timestamp(bas, tz="UTC"), pd.Timestamp(bit, tz="UTC")
    return {k: v[(v.index >= b) & (v.index < s)] for k, v in p.items()}


def gelistirme(tf="1h"):
    return kes(panel(tf), *GELISTIRME)


def calistir(W, p):
    """W: agirlik (index = bar, sutun = coin), bar kapanisinda karar; bar t+1 boyunca tutulur.
    Doner: DataFrame [brut, maliyet, fon, net, coin_<ad> ...] bar basi getiri (bar t+1'e yazilir)."""
    W = W.reindex(p["c"].index).fillna(0.0)
    r = p["c"].pct_change().shift(-1).fillna(0.0)           # t -> t+1 getirisi
    fon = p["fon"].shift(-1).fillna(0.0)                     # t+1 barinda odenen funding
    tut = W.shift(0)
    brut_c = tut * r
    fon_c = -tut * fon
    deg = (W - W.shift(1).fillna(0.0)).abs()
    mal_c = deg * MALIYET
    net_c = brut_c + fon_c - mal_c
    out = pd.DataFrame({"brut": brut_c.sum(1), "maliyet": mal_c.sum(1), "fon": fon_c.sum(1), "net": net_c.sum(1),
                        "devir": deg.sum(1), "islem": (deg > 1e-9).sum(1)})
    out.index = out.index + (p["c"].index[1] - p["c"].index[0])     # getiri t+1'e ait
    return out, net_c.set_axis(out.index)


def piyasa(p):
    """Esit agirlikli al-tut bar getirisi (t+1'e hizali)."""
    r = p["c"].pct_change().shift(-1).fillna(0.0).mean(1)
    r.index = r.index + (p["c"].index[1] - p["c"].index[0])
    return r


def sharpe(g):
    """Gunluk getiriye toplayip yillik Sharpe (365 gun)."""
    gun = g.resample("1D").sum()
    s = gun.std()
    return gun.mean() / s * np.sqrt(365) if s > 0 else np.nan


def alfa_sharpe(g, m):
    gun, mg = g.resample("1D").sum(), m.resample("1D").sum()
    beta = np.cov(gun, mg)[0, 1] / mg.var() if mg.var() > 0 else 0.0
    return sharpe(g - beta * m), beta


def maks_dusus(g):
    e = (1 + g.resample("1D").sum()).cumprod()
    return (e / e.cummax() - 1).min() * 100


def degerlendir(W, p, donemler=("A", "B")):
    """Her donem icin ozet sozlugu. W ve p ayni (gelistirme) aralik."""
    sonuc, coin_net = calistir(W, p)
    m = piyasa(p)
    out = {}
    for d in donemler:
        b, s = (pd.Timestamp(x, tz="UTC") for x in DONEMLER[d])
        x = sonuc[(sonuc.index > b) & (sonuc.index <= s)]
        if not len(x):
            continue
        cn = coin_net[(coin_net.index > b) & (coin_net.index <= s)]
        mm = m[(m.index > b) & (m.index <= s)]
        a_sh, beta = alfa_sharpe(x["net"], mm)
        en_iyi = cn.sum().idxmax()
        out[d] = {"sharpe": sharpe(x["net"]), "alfa_sh": a_sh, "beta": beta,
                  "yillik%": x["net"].sum() * 100 * 365 / max((s - b).days, 1),
                  "brut%": x["brut"].sum() * 100, "maliyet%": x["maliyet"].sum() * 100, "fon%": x["fon"].sum() * 100,
                  "dd%": maks_dusus(x["net"]), "islem": int(x["islem"].sum()),
                  "sh_eniyisiz": sharpe(cn.drop(columns=en_iyi).sum(1)), "en_iyi": en_iyi}
    return out


def satir(ad, W, p):
    """Tek satir: A ve B metrikleri duz sozluk."""
    o = degerlendir(W, p)
    s = {"ad": ad}
    for d, v in o.items():
        for k, x in v.items():
            s[f"{k}_{d}"] = x
    return s


def olcut(s):
    """Olcut 1-3 (dayaniklilik aile icinde ayrica)."""
    return (s["sharpe_A"] >= 1 and s["sharpe_B"] >= 1 and s["alfa_sh_A"] >= 0.5 and s["alfa_sh_B"] >= 0.5
            and s["islem_B"] >= 50 and s["sh_eniyisiz_B"] > 0)
