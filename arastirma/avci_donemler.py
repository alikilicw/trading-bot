"""Funding kesit stratejisi (avci_final.py: L21 H3 k3) 3 yilin tamaminda, iki aylik donemlere bolunmus.
Kullanim: python arastirma/avci_donemler.py
Ilk 12 donem gelistirme (strateji bu veriyle secildi), son 6 donem test yili (secimden sonra bir kez bakildi).
Her donem: net %, long bacak %, short bacak % (fiyat), funding %, maliyet %, donem ici maks. dusus, ayni donemde
esit agirlikli al-tut ve BTC, en cok long / short tutulan coinler. Ek: ornek bir rebalans gunu ayrintisi."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import arastirma.portfoy as pf  # noqa: E402
from arastirma.avci_final import L, agirlik  # noqa: E402


def main():
    p = pf.panel("1d")
    W = agirlik(p)
    r = p["c"].pct_change().shift(-1).fillna(0.0)
    fon = p["fon"].shift(-1).fillna(0.0)
    deg = (W - W.shift(1).fillna(0.0)).abs()
    gun = pd.DataFrame({
        "long": (W.clip(lower=0) * r).sum(1), "short": (W.clip(upper=0) * r).sum(1),
        "fon": (-W * fon).sum(1), "maliyet": -(deg * pf.MALIYET).sum(1),
        "piyasa": r.mean(1), "btc": r["BTC"]})
    gun["net"] = gun[["long", "short", "fon", "maliyet"]].sum(1)
    gun.index = gun.index + pd.Timedelta(days=1)                 # getiri ertesi gune ait
    gun = gun[gun.index > gun.index[0] + pd.Timedelta(days=L)]  # isinma
    donem = ((gun.index.year - 2023) * 12 + gun.index.month - 12) // 2   # 2023-12 = 0
    sat = []
    for d, x in gun.groupby(donem):
        if d > 17:
            continue
        ic = W.loc[(W.index >= x.index[0] - pd.Timedelta(days=1)) & (W.index < x.index[-1])]
        lg = (ic > 0).sum().sort_values(ascending=False)
        sh = (ic < 0).sum().sort_values(ascending=False)
        e = (1 + x["net"]).cumprod()
        sat.append({
            "donem": f"{x.index[0]:%Y-%m}..{x.index[-1]:%m}", "tur": "TEST" if x.index[0] >= pd.Timestamp("2025-12-01", tz="UTC") else "gelist",
            "net%": x["net"].sum() * 100, "long%": x["long"].sum() * 100, "short%": x["short"].sum() * 100,
            "fon%": x["fon"].sum() * 100, "maliyet%": x["maliyet"].sum() * 100, "dd%": (e / e.cummax() - 1).min() * 100,
            "piyasa%": x["piyasa"].sum() * 100, "btc%": x["btc"].sum() * 100,
            "cok_long": ",".join(lg.index[:3]), "cok_short": ",".join(sh.index[:3])})
    df = pd.DataFrame(sat)
    pd.set_option("display.width", 250)
    print(df.to_string(index=False, float_format=lambda v: f"{v:.1f}"))
    for t in ["gelist", "TEST"]:
        x = df[df["tur"] == t]
        print(f"{t}: {len(x)} donem, kazanc {(x['net%'] > 0).sum()}, kayip {(x['net%'] <= 0).sum()}, "
              f"toplam net %{x['net%'].sum():.1f}, en iyi %{x['net%'].max():.1f}, en kotu %{x['net%'].min():.1f}")

    # ornek rebalans gunu: test yilinin ortasi
    g = W.index[(W.index >= pd.Timestamp("2026-03-02", tz="UTC"))][0]
    while not (W.loc[g] != W.shift(1).loc[g]).any():
        g = g + pd.Timedelta(days=1)
    f21 = p["fon"].rolling(L).sum().loc[g] * 100
    sonra = p["c"].shift(-3).loc[g] / p["c"].loc[g] - 1
    fon3 = p["fon"].shift(-1).rolling(3).sum().shift(-2).loc[g]
    ornek = pd.DataFrame({"fon21g%": f21, "pozisyon": np.sign(W.loc[g]).map({1: "LONG", -1: "SHORT", 0: "-"}),
                          "3g_fiyat%": sonra * 100})
    ornek["pozisyon_kar%"] = np.sign(W.loc[g]) * sonra * 100
    ornek["fon_gelir%"] = -np.sign(W.loc[g]) * fon3 * 100
    print(f"\nOrnek rebalans: {g:%Y-%m-%d} 00:00 UTC kapanisi, 3 gun tutuldu")
    print(ornek.sort_values("fon21g%", ascending=False).to_string(float_format=lambda v: f"{v:.2f}"))
    a = ornek[ornek["pozisyon"] != "-"]
    print(f"Portfoy (her coin 1/6): fiyat %{a['pozisyon_kar%'].sum() / 6:.2f} + funding %{a['fon_gelir%'].sum() / 6:.2f}")


if __name__ == "__main__":
    main()
