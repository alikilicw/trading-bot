"""Funding kesit stratejisi: 1000$ ile kaldirac seviyelerine gore haftalik portfoy degeri (tasfiye kontrollu).
Kullanim: python arastirma/avci_haftalik.py   -> sonuclar/avci/haftalik_portfoy.md + .csv

Model: kararlar gunluk (avci_final.py: L21 H3 k3, 00:00 UTC), bakiye SAATLIK izlenir. Pozisyonlar sadece rebalans
anlarinda (3 gunde bir ya da liste degisince) hedef buyukluge getirilir, arada fiyatla kayar. Capraz marjin.
Tasfiye: her saat, her pozisyon icin o saatin aleyhte uc fiyati (long: dusuk, short: yuksek) AYNI ANDA
gerceklesmis sayilir (temkinli); bu durumda bakiye <= bakim marjini (BAKIM x toplam pozisyon) ise hesap tasfiye
olur ve bakiye 0 kalir. Maliyet (taker + kayma) ve funding dahil."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import arastirma.portfoy as pf  # noqa: E402
from arastirma.avci_final import H, L, agirlik  # noqa: E402

KALDIRACLAR = [1, 1.5, 2, 3, 5, 10, 20, 50]
BAKIM = 0.005


def sim_saatlik(ph, Wh, rebalans, x):
    c, hi, lo, fon = (ph[k].to_numpy() for k in ["c", "h", "l", "fon"])
    w = Wh.to_numpy()
    n, m = c.shape
    bakiye, poz = 1000.0, np.zeros(m)
    out = np.full(n, np.nan)
    tasfiye = None
    bas = int(np.argmax(rebalans))
    for i in range(bas, n):
        if i > bas:
            # temkinli gun ici kontrol: tum pozisyonlar ayni anda aleyhte uca
            uc = np.where(poz > 0, lo[i], hi[i]) / c[i - 1] - 1
            en_kotu = bakiye + (poz * uc).sum()
            if (poz != 0).any() and en_kotu <= BAKIM * np.abs(poz * (1 + uc)).sum():
                out[i:] = 0.0
                tasfiye = ph["c"].index[i]
                break
            r = c[i] / c[i - 1] - 1
            bakiye += (poz * r).sum() - (poz * fon[i]).sum()
            poz = poz * (1 + r)
        if rebalans[i] or np.any(np.sign(w[i]) != np.sign(poz)):
            hedef = w[i] * x * bakiye
            bakiye -= np.abs(hedef - poz).sum() * pf.MALIYET
            poz = hedef
        out[i] = bakiye
    e = pd.Series(out, index=ph["c"].index).iloc[bas:]
    return e + 0.0, tasfiye


def main():
    pd_ = pf.panel("1d")
    ph = pf.panel("1h")
    W = agirlik(pd_)
    # gunluk karar (gun t'nin kapanisi = t+1 00:00) saatlik eksende o andan itibaren gecerli
    Wk = W.copy()
    Wk.index = Wk.index + pd.Timedelta(days=1)
    Wh = Wk.reindex(ph["c"].index, method="ffill").fillna(0.0)
    gun_no = pd.Series(np.arange(len(Wk)), index=Wk.index)
    bas_gun = L + 1
    reb_gun = gun_no[(gun_no >= bas_gun) & ((gun_no - bas_gun) % H == 0)].index
    rebalans = ph["c"].index.isin(reb_gun)
    d, tas = {}, {}
    for x in KALDIRACLAR:
        e, t = sim_saatlik(ph, Wh, rebalans, x)
        d[f"{x}x"], tas[f"{x}x"] = e, t
    df = pd.DataFrame(d)
    h = df.resample("W-SUN").last()
    h.index = h.index.tz_localize(None).date
    onceki = h.shift(1)
    onceki.iloc[0] = 1000.0
    deg = (h / onceki - 1) * 100
    out = os.path.join(pf.ONBELLEK)
    os.makedirs(out, exist_ok=True)
    t = pd.DataFrame({"hafta_sonu": h.index})
    for x in KALDIRACLAR:
        k = f"{x}x"
        t[f"{k} $"] = h[k].round(0).astype(int).values
        t[f"{k} hafta %"] = deg[k].round(1).values
    t.to_csv(os.path.join(out, "haftalik_portfoy.csv"), index=False)
    bas = df.index[0]
    sat = ["# Funding kesit stratejisi: 1000$ ile haftalık portföy değeri", "",
           f"Başlangıç {bas:%Y-%m-%d}. Saatlik izleme, 3 günde bir eşitleme, çapraz marjin, maliyet + funding dahil. "
           "Tasfiye temkinli: her saatte tüm pozisyonların aleyhte uç fiyatı aynı anda gerçekleşmiş sayılır. "
           "Her satır haftanın son günü (pazar) bakiyesi, parantezde haftalık değişim. 2025-12 sonrası test yılı.", "",
           "Tasfiye: " + ", ".join(f"{k} {'yok' if v is None else f'{v:%Y-%m-%d %H:%M}'}" for k, v in tas.items()), "",
           "| Hafta sonu | " + " | ".join(f"{x}x" for x in KALDIRACLAR) + " |",
           "|---|" + "---|" * len(KALDIRACLAR)]
    for _, r in t.iterrows():
        hucre = []
        for x in KALDIRACLAR:
            v, p = r[f"{x}x $"], r[f"{x}x hafta %"]
            hucre.append("0 $ (tasfiye)" if v == 0 else f"{v:,} $ ({p:+.1f}%)".replace(",", "."))
        sat.append(f"| {r['hafta_sonu']} | " + " | ".join(hucre) + " |")
    with open(os.path.join(out, "haftalik_portfoy.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(sat) + "\n")
    print("Tasfiye:", {k: (None if v is None else str(v)) for k, v in tas.items()})
    ay = df.resample("ME").last()
    ay.index = ay.index.strftime("%Y-%m")
    print(ay.round(0).to_string())
    print("\nEn kotu hafta / en kotu dusus:")
    for x in KALDIRACLAR:
        e = df[f"{x}x"]
        print(f"  {x}x: hafta {deg[f'{x}x'].min():.1f}%, dusus {((e / e.cummax()) - 1).min() * 100:.1f}%, son {e.iloc[-1]:.0f}$")


if __name__ == "__main__":
    main()
