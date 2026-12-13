"""Strateji avi, tur 2: funding kesit stratejisinin (yuksek funding short, dusuk funding long) dayanikliligi.
Kullanim: python arastirma/avci_tur2.py

Sorular:
1. Komsu parametreler: L (funding penceresi, gun) x H (rebalans, gun) x k (her bacakta coin) izgarasi.
2. Statik bahis mi? BNB/TRX/BCH funding'i hep dusuk: strateji sadece 'hep onlari long' olabilir.
   - statik: A yilindaki ortalama funding sirasina gore SABIT portfoy (B'de dinamik olandan iyi mi?)
   - ayrismis: her coinin funding'inden kendi 90 gunluk ortalamasi cikarilir (sadece degisim kalir)
3. Bacaklar ayri: long bacak ve short bacak tek basina (piyasaya karsi)."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.avci_tur1 import kesit  # noqa: E402
from arastirma.portfoy import ONBELLEK, gelistirme, olcut, satir  # noqa: E402


def main():
    p = gelistirme("1d")
    fon = p["fon"]
    sat = []
    for L in [7, 10, 14, 21, 30]:
        for H in [1, 2, 3, 5, 7]:
            for k in [2, 3, 4, 5]:
                W = kesit(fon.rolling(L).sum(), k, H, True)
                sat.append({"aile": "izgara", "L": L, "H": H, "k": k} | satir(f"fon L{L} H{H} k{k}", W, p))
    # statik: A yilinin ortalama funding'i
    a = fon[fon.index < pd.Timestamp("2024-12-01", tz="UTC")].mean()
    sira = a.rank()
    stat = pd.DataFrame(0.0, index=fon.index, columns=fon.columns)
    stat.loc[:, sira[sira <= 3].index] = 1 / 6
    stat.loc[:, sira[sira > len(sira) - 3].index] = -1 / 6
    sat.append({"aile": "statik"} | satir(f"statik long {list(sira[sira <= 3].index)}", stat, p))
    for L in [7, 14, 30]:
        for H in [3, 7]:
            ayr = fon.rolling(L).sum() - fon.rolling(90, min_periods=60).mean() * L
            sat.append({"aile": "ayrismis", "L": L, "H": H, "k": 3} | satir(f"ayrismis L{L} H{H}", kesit(ayr, 3, H, True), p))
    W = kesit(fon.rolling(14).sum(), 3, 3, True)
    sat.append({"aile": "bacak"} | satir("sadece long bacak (dusuk fon)", W.clip(lower=0), p))
    sat.append({"aile": "bacak"} | satir("sadece short bacak (yuksek fon)", W.clip(upper=0), p))
    df = pd.DataFrame(sat)
    df["olcut"] = df.apply(olcut, axis=1)
    df.to_csv(os.path.join(ONBELLEK, "tur2.csv"), index=False)
    pd.set_option("display.width", 250)
    kol = ["ad", "sharpe_A", "sharpe_B", "alfa_sh_A", "alfa_sh_B", "beta_B", "yillik%_A", "yillik%_B", "dd%_B",
           "fon%_B", "islem_B", "sh_eniyisiz_B", "en_iyi_B", "olcut"]
    f = lambda x: f"{x:.2f}"  # noqa: E731
    iz = df[df["aile"] == "izgara"]
    print("Izgara: A ve B Sharpe > 0 orani "
          f"{((iz['sharpe_A'] > 0) & (iz['sharpe_B'] > 0)).mean():.2f}, olcutu gecen {int(iz['olcut'].sum())}/{len(iz)}")
    for ad in ["sharpe_A", "sharpe_B"]:
        print(f"\n{ad} (satir L, sutun H; k ortalamasi):")
        print(iz.pivot_table(index="L", columns="H", values=ad).to_string(float_format=f))
    print("\nk'ye gore ortalama:", iz.groupby("k")[["sharpe_A", "sharpe_B"]].mean().round(2).to_dict())
    print("\nIzgarada en iyi 10 (min(A,B) Sharpe):")
    iz = iz.assign(mn=iz[["sharpe_A", "sharpe_B"]].min(axis=1)).sort_values("mn", ascending=False)
    print(iz[kol].head(10).to_string(index=False, float_format=f))
    print("\nStatik / ayrismis / bacaklar:")
    print(df[df["aile"] != "izgara"][kol].to_string(index=False, float_format=f))


if __name__ == "__main__":
    main()
