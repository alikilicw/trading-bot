"""Destek/direnc hangi kosulda calisiyor? destek_direnc.py'nin kaydettigi girislere giris anindaki (ileriye bakmayan)
piyasa kosullarini ekler ve her kosul dilimde TP-once oranini gercek vs sahte seviye olarak verir.
Kullanim: once python arastirma/destek_direnc.py, sonra python arastirma/destek_direnc_kosul.py

Kosullar (hepsi giris dakikasindan ONCEKI veriyle; 'lehte' = islem yonunde):
  trend      : 1m kapanis, ~4h EMA50 (1m'de 12000 dk EMA) ustunde mi; long icin ustu lehte, short icin alti
  egim       : o EMA'nin son 1 gundeki degisimi (%), islem yonunde
  yaklasma   : 60 dk once fiyat seviyeden ne kadar uzaktaydi (%): buyuk = seviyeye hizli/sert geldi
  oynaklik   : son 24s 1m getiri std'si / son 30 gunun medyani (1 = normal)
  hacim      : son 60 dk hacmi / son 7 gunun 60 dk ortalamasi
  btc_4s     : BTC'nin son 4 saatlik getirisi, islem yonunde (%) (BTC haric)
  saat       : UTC saat dilimi
  yas        : seviye ne kadar once belli oldu
Fark = gercek - sahte (puan). Ana ayar TP %1 / SL %1. A ve B yillari ayri verilir: iki yilda ayni isaretli ve
buyuk farklar anlamli, tek yildakiler sans olabilir."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.destek_direnc import BAS, BIT, CIKTI, C_KAYIP, C_KAZANC  # noqa: E402
from arastirma.veriseti import yukle  # noqa: E402

T = S = 1.0
KOD, GET = f"k_{T}_{S}", f"g_{T}_{S}"


def ozellik(coin, d, btc_c):
    m1 = yukle(coin, "1m", BAS, BIT)
    c, v, t = m1["c"].to_numpy(), m1["v"].to_numpy(), m1["t"].to_numpy()
    j = d["j"].to_numpy()
    p = j - 1                                                 # giristen onceki son kapali dakika
    r = d["rol"].to_numpy()
    L = d["L"].to_numpy()
    e = pd.Series(c).ewm(span=12000, adjust=False).mean().to_numpy()
    d["trend"] = np.where((c[p] > e[p]) == (r > 0), "lehte", "aleyhte")
    d["egim"] = r * (e[p] / e[np.maximum(p - 1440, 0)] - 1) * 100
    d["yaklasma"] = r * (c[np.maximum(j - 60, 0)] / L - 1) * 100
    g = pd.Series(np.r_[0, np.diff(np.log(c))])
    sd = g.rolling(1440).std()
    d["oynaklik"] = (sd / sd.rolling(43200, min_periods=1440).median()).to_numpy()[p]
    cs = np.r_[0, np.cumsum(v)]
    son60 = cs[j] - cs[np.maximum(j - 60, 0)]
    hafta = (cs[j] - cs[np.maximum(j - 10080, 0)]) / np.minimum(j, 10080).clip(1) * 60
    d["hacim"] = son60 / np.where(hafta > 0, hafta, np.nan)
    if coin != "BTC":
        d["btc_4s"] = r * (btc_c[p] / btc_c[np.maximum(p - 240, 0)] - 1) * 100
    d["saat"] = pd.cut(pd.to_datetime(t[j], unit="ms").hour, [-1, 7, 13, 20, 23],
                       labels=["00-07 Asya", "08-13 Avrupa", "14-20 ABD", "21-23"]).astype(str)
    d.loc[d["j"] < 43200, "oynaklik"] = np.nan               # ilk ay: medyan oturmadi
    return d


def oran(x):
    k = x[KOD]
    tp, sl = (k == 1).sum(), (k == -1).sum()
    return 100 * tp / max(tp + sl, 1)


def net(x):
    return (x[GET] - np.where(x[KOD] == 1, C_KAZANC, C_KAYIP) * 100).mean()


def tablo(g, kol, baslik):
    sat = []
    for (dilim, donem), x in g.groupby([kol, "donem"], observed=True):
        a, b = x[~x["sahte"]], x[x["sahte"]]
        if len(a) < 300:
            continue
        sat.append({"dilim": dilim, "donem": donem, "n": len(a), "tp_once%": oran(a), "sahte%": oran(b),
                    "fark": oran(a) - oran(b), "net%": net(a)})
    df = pd.DataFrame(sat)
    if not len(df):
        return
    df = df.pivot(index="dilim", columns="donem", values=["n", "tp_once%", "fark", "net%"])
    df.columns = [f"{a}_{b}" for a, b in df.columns]
    print(f"\n== {baslik} (TP %{T} / SL %{S}; teorik %50) ==")
    print(df[[c for c in ["n_A", "n_B", "tp_once%_A", "tp_once%_B", "fark_A", "fark_B", "net%_A", "net%_B"]
              if c in df]].to_string(float_format=lambda x: f"{x:.1f}" if abs(x) >= 10 else f"{x:.2f}"))


def main():
    g = pd.read_csv(os.path.join(CIKTI, "girisler.csv.gz"))
    btc_c = yukle("BTC", "1m", BAS, BIT)["c"].to_numpy()
    g = pd.concat([ozellik(c, d.copy(), btc_c) for c, d in g.groupby("coin")], ignore_index=True)
    g["grup"] = np.where(g["tf"] == "1h", "1h", "4h+1d")
    dilimle = {
        "egim": [-np.inf, -1, -0.3, 0.3, 1, np.inf],
        "yaklasma": [-np.inf, 0.5, 1, 2, 4, np.inf],
        "oynaklik": [0, 0.7, 0.9, 1.1, 1.4, 2, np.inf],
        "hacim": [0, 0.7, 1, 1.5, 2.5, 4, np.inf],
        "btc_4s": [-np.inf, -2, -1, -0.3, 0.3, 1, 2, np.inf],
        "yas_dk": [-1, 360, 1440, 4320, 10080, np.inf],
    }
    for kol, sinir in dilimle.items():
        g[kol + "_d"] = pd.cut(g[kol], sinir)
    for grup, x in [("tum", g), ("1h", g[g["grup"] == "1h"]), ("4h+1d", g[g["grup"] == "4h+1d"])]:
        print(f"\n################ seviye grubu: {grup} ################")
        tablo(x, "trend", "Trend (4h EMA50 islem yonunde mi)")
        tablo(x, "egim_d", "EMA egimi, islem yonunde (%/gun)")
        tablo(x, "yaklasma_d", "Yaklasma: 60 dk once seviyeye uzaklik (%)")
        tablo(x, "oynaklik_d", "Oynaklik (24s / 30g medyan)")
        tablo(x, "hacim_d", "Hacim (son 60 dk / 7g ortalama)")
        tablo(x, "btc_4s_d", "BTC son 4 saat, islem yonunde (%)")
        tablo(x, "saat", "Saat (UTC)")
        tablo(x, "yas_dk_d", "Seviye yasi (dk)")
    # en umut verici birlesim: trend lehte + yavas yaklasma
    x = g.copy()
    x["birlesim"] = x["trend"] + " / " + np.where(x["yaklasma"] < 1, "yavas(<%1)", "hizli(>=%1)")
    tablo(x, "birlesim", "Trend x yaklasma (tum seviyeler)")


if __name__ == "__main__":
    main()
