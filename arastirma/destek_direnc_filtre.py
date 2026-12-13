"""Destek/direnc + kosul filtreleri birlesimi: secim A yilinda (2023-12 -> 2024-12), dogrulama B yilinda (2024-12 ->
2025-12). Test yilina dokunulmaz. Once: python arastirma/destek_direnc.py
Kullanim: python arastirma/destek_direnc_filtre.py

Kural = seviye grubu x BTC esigi x trend x egim x sert yaklasma disi x sadece donusmus seviye; her kural 4 TP/SL
ayariyla. Kosullar destek_direnc_kosul.py ile ayni (giris anindan once bilinen). BTC'nin kendisi disarida
(btc_4s yok).
Tekillestirme: ayni coinde her TEKRAR_DK dakikalik kovada tek giris (ayni dakikada birden cok seviye
/ kurulum ayni islemi saymasin; botta coin basina tek pozisyon). Siralama A'daki net beklentiye gore (maliyet:
limit giris, destek_direnc.py ile ayni); A'da en az MIN_N islem. Sans kontrolu: A'nin en iyi 10 kuralinin B
ortalamasi, A'da RASTGELE secilmis 10 kuralin B ortalamasiyla karsilastirilir."""
import itertools
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.destek_direnc import BAS, BIT, CIKTI, C_KAYIP, C_KAZANC  # noqa: E402
from arastirma.destek_direnc_kosul import ozellik  # noqa: E402
from arastirma.veriseti import yukle  # noqa: E402

HEDEFLER = [(0.5, 0.5), (1.0, 1.0), (2.0, 1.0), (2.0, 2.0)]
TEKRAR_DK = 240
MIN_N = 300
GUN = {"A": 366, "B": 365}


def tekillestir(d):
    """Coin basina TEKRAR_DK dakikalik sabit kovalarda ilk giris (hizli yaklasim; d coin, j sirali)."""
    return d[~pd.DataFrame({"c": d["coin"], "k": d["j"] // TEKRAR_DK}).duplicated().to_numpy()]


def olc(d, T, S):
    k, g = d[f"k_{T}_{S}"].to_numpy(), d[f"g_{T}_{S}"].to_numpy()
    tp, sl = (k == 1).sum(), (k == -1).sum()
    net = g - np.where(k == 1, C_KAZANC, C_KAYIP) * 100
    return len(d), 100 * tp / max(tp + sl, 1), net.mean() if len(d) else np.nan


def main():
    g = pd.read_csv(os.path.join(CIKTI, "girisler.csv.gz"))
    g = g[~g["sahte"] & (g["coin"] != "BTC")]
    btc_c = yukle("BTC", "1m", BAS, BIT)["c"].to_numpy()
    g = pd.concat([ozellik(c, d.copy(), btc_c) for c, d in g.groupby("coin")], ignore_index=True)
    g = g.sort_values(["coin", "j"]).reset_index(drop=True)
    print(f"{len(g)} gercek giris (BTC haric), {g['coin'].nunique()} coin")

    secenek = {
        "grup": {"tum": None, "1h": g["tf"] == "1h", "4h+1d": g["tf"] != "1h"},
        "btc": {"yok": None, ">=0.3": g["btc_4s"] >= 0.3, ">=0.5": g["btc_4s"] >= 0.5, ">=1": g["btc_4s"] >= 1,
                "0.5-2": g["btc_4s"].between(0.5, 2), "1-2": g["btc_4s"].between(1, 2)},
        "trend": {"yok": None, "lehte": g["trend"] == "lehte"},
        "egim": {"yok": None, ">0": g["egim"] > 0, "0-1": g["egim"].between(0, 1)},
        "yaklasma": {"yok": None, "<4": g["yaklasma"] < 4},
        "donusmus": {"yok": None, "evet": g["donusum"] > 0},
    }
    adlar = list(secenek)
    sat = []
    for secim in itertools.product(*[list(secenek[a].items()) for a in adlar]):
        m = np.ones(len(g), bool)
        for _, maske in secim:
            if maske is not None:
                m &= maske.to_numpy()
        if m.sum() < 2 * MIN_N:
            continue
        d = tekillestir(g[m])
        for donem in "AB":
            x = d[d["donem"] == donem]
            for T, S in HEDEFLER:
                n, p, net = olc(x, T, S)
                sat.append(dict(zip(adlar, [s[0] for s in secim])) | {
                    "hedef": f"{T}/{S}", "donem": donem, "n": n, "gun_basi": n / GUN[donem], "tp%": p, "net%": net})
    r = pd.DataFrame(sat)
    anahtar = adlar + ["hedef"]
    w = r.pivot_table(index=anahtar, columns="donem", values=["n", "gun_basi", "tp%", "net%"]).reset_index()
    w.columns = [f"{a}_{b}" if b else a for a, b in w.columns]
    w = w[w["n_A"] >= MIN_N].sort_values("net%_A", ascending=False).reset_index(drop=True)
    os.makedirs(CIKTI, exist_ok=True)
    w.to_csv(os.path.join(CIKTI, "filtre_tarama.csv"), index=False)
    pd.set_option("display.width", 250)
    kol = anahtar + ["n_A", "gun_basi_A", "tp%_A", "net%_A", "n_B", "gun_basi_B", "tp%_B", "net%_B"]
    fmt = lambda x: f"{x:.3f}" if abs(x) < 1 else f"{x:.1f}"  # noqa: E731
    print(f"\n{len(w)} kural x hedef (A'da n >= {MIN_N}). A'ya gore en iyi 20 (B dogrulama):")
    print(w[kol].head(20).to_string(index=False, float_format=fmt))
    print("\nFiltresiz (tum seviyeler, tekillestirilmis):")
    print(w[(w["grup"] == "tum") & (w[adlar[1:]] == "yok").all(axis=1)][kol].to_string(index=False, float_format=fmt))
    print("\nBTC 1-2 + trend lehte (onceki analizin onerisi):")
    print(w[(w["btc"] == "1-2") & (w["trend"] == "lehte") & (w["egim"] == "yok") & (w["yaklasma"] == "yok")
            & (w["donusmus"] == "yok")][kol].to_string(index=False, float_format=fmt))
    rng = np.random.default_rng(0)
    ust = w.head(10)
    rast = w.iloc[rng.choice(len(w), 200, replace=False)]
    print(f"\nSans kontrolu (B net %): A'nin en iyi 10'u ortalama {ust['net%_B'].mean():.3f}, "
          f"rastgele 200 kural ortalama {rast['net%_B'].mean():.3f}; "
          f"A'da net > 0 olan {(w['net%_A'] > 0).sum()} kuraldan B'de de > 0: "
          f"{((w['net%_A'] > 0) & (w['net%_B'] > 0)).sum()}")
    print(f"A-B net korelasyonu (tum kurallar): {w['net%_A'].corr(w['net%_B']):.2f}")


if __name__ == "__main__":
    main()
