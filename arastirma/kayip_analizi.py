"""EMA kesisimi neden kaybediyor? Kaybeden islemlerin giris anindaki kosullari.
Kullanim: python arastirma/kayip_analizi.py [COIN ...]   (varsayilan: veri setinin 15 coini)

Sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01); test yilina dokunulmaz.
Strateji ve cikis: botun mevcut hali (15m EMA 9/21 kesisimi + EMA 50 trend, mum kapanisinda giris, stop 1.5 ATR
[%0.7-%4], 1 ATR'de basabas, trailing 2/1 ATR, zaman 100 mum), coin basina tek pozisyon, 1m yolla.

Her islem icin giris aninda (sinyal mumu kapanisinda) bilinen olcutler hesaplanir. Surekli olcutler COIN ICINDE
5 esit gruba (Q1 en dusuk ... Q5 en yuksek) bolunur; her grubun islem basi net sonucu, iki yil ayri ayri ve
coin tutarliligi (Q5 - Q1 farkinin, toplamdakiyle ayni isaretli oldugu coin sayisi) yazilir.
Yon bagimli olcutler 'islem yonunde' tanimlidir (long icin yukari = +, short icin asagi = +)."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.anlik_giris import ISINMA, Ayar, sinyaller  # noqa: E402
from arastirma.hacim_basabas import islem, yol  # noqa: E402
from arastirma.veriseti import COINLER, tarih_ms, yukle  # noqa: E402
from core.gostergeler import adx, atr, ema, rsi  # noqa: E402

BAS, ORTA, BIT = "2023-12-01", "2024-12-01", "2025-12-01"
DK15 = 900_000
SL_ATR, MIN_SL = Ayar.sl_atr, Ayar.min_sl

# (ad, aciklama, tur): tur 'q' = coin ici 5'li grup, 'k' = kategori
OLCUTLER = [
    ("adx", "ADX(14): trend gucu", "q"),
    ("kesisim50", "son 50 mumdaki EMA 9/21 kesisim sayisi (cok = testere)", "q"),
    ("egim", "EMA 21'in son 5 mumdaki egimi, islem yonunde, ATR", "q"),
    ("uzaklik", "kapanisin EMA 50'ye uzakligi, islem yonunde, ATR", "q"),
    ("rsi", "RSI(14), islem yonunde (short icin 100-RSI)", "q"),
    ("onceki_hareket", "son 8 mumdaki (2 saat) fiyat degisimi, islem yonunde, ATR", "q"),
    ("mum_boyu", "sinyal mumunun boyu (h-l) / ATR", "q"),
    ("kapanis_konumu", "kapanisin mum icindeki yeri, islem yonunde (1 = en uc, 0 = ters uc)", "q"),
    ("atr_yuzde", "ATR / fiyat (%): oynaklik", "q"),
    ("hacim_orani", "sinyal mumu hacmi / onceki 20 mum ortalamasi", "q"),
    ("tf1h", "1 saatlik trend (kapanis vs EMA 50) islemle ayni yonde mi", "k"),
    ("tf4h", "4 saatlik trend (kapanis vs EMA 50) islemle ayni yonde mi", "k"),
    ("btc1h", "BTC 1 saatlik trend islemle ayni yonde mi (BTC'nin kendisi haric)", "k"),
    ("min_stop", "stop %0.7 alt sinirina kirpildi mi (ATR kucuk)", "k"),
    ("saat", "giris saati (UTC, 4 saatlik bloklar)", "k"),
    ("hafta_sonu", "cumartesi/pazar", "k"),
    ("yon", "long / short", "k"),
]


def ust_trend(df15, ust, n=50):
    """Her 15m sinyal mumu kapanisinda bilinen son KAPANMIS ust zaman dilimi mumunda kapanis - EMA(n) isareti."""
    isaret = np.sign((ust["c"] - ema(ust["c"], n)).to_numpy())
    adim = ust["t"].iloc[1] - ust["t"].iloc[0]
    kapanis = df15["t"].to_numpy() + DK15                      # 15m mumun kapandigi an
    j = np.searchsorted(ust["t"].to_numpy() + adim, kapanis, side="right") - 1
    out = np.where(j >= n, isaret[np.clip(j, 0, None)], np.nan)
    return out


def olcut_hesapla(df, yon, k, at, eh, ey, et, ad_, rs, ks, hac, t1h, t4h, b1h):
    c, h, l = df["c"].to_numpy(), df["h"].to_numpy(), df["l"].to_numpy()
    boy = h[k] - l[k]
    P = c[k]
    tarih = pd.Timestamp(int(df["t"].iloc[k]) + DK15, unit="ms")
    return {
        "adx": ad_[k], "kesisim50": ks[k],
        "egim": yon * (ey[k] - ey[k - 5]) / at[k],
        "uzaklik": yon * (c[k] - et[k]) / at[k],
        "rsi": rs[k] if yon > 0 else 100 - rs[k],
        "onceki_hareket": yon * (c[k] - c[k - 8]) / at[k],
        "mum_boyu": boy / at[k],
        "kapanis_konumu": ((c[k] - l[k]) if yon > 0 else (h[k] - c[k])) / boy if boy > 0 else 0.5,
        "atr_yuzde": at[k] / P * 100,
        "hacim_orani": hac[k],
        "min_stop": "evet" if SL_ATR * at[k] < MIN_SL * P else "hayir",
        "tf1h": {1: "ayni", -1: "ters"}.get(yon * t1h[k], "yok"),
        "tf4h": {1: "ayni", -1: "ters"}.get(yon * t4h[k], "yok"),
        "btc1h": {1: "ayni", -1: "ters"}.get(yon * b1h[k], "yok") if b1h is not None else "yok",
        "saat": f"{tarih.hour // 4 * 4:02d}-{tarih.hour // 4 * 4 + 4:02d}",
        "hafta_sonu": "evet" if tarih.day_of_week >= 5 else "hayir",
        "yon": "long" if yon > 0 else "short",
    }


def coin_islemleri(coin, a: Ayar, btc_1h):
    df, m1 = yukle(coin, "15m", BAS, BIT), yukle(coin, "1m", BAS, BIT)
    kap, _ = sinyaller(df, m1, a)
    c = df["c"]
    eh, ey, et = (ema(c, n).to_numpy() for n in (a.hizli, a.yavas, a.trend))
    at = atr(df, 14).to_numpy()
    ad_, rs = adx(df, 14).to_numpy(), rsi(c, 14).to_numpy()
    kes = np.r_[0, (np.sign(eh - ey)[1:] != np.sign(eh - ey)[:-1]).astype(int)]
    ks = pd.Series(kes).rolling(50).sum().to_numpy()
    hac = (df["v"] / df["v"].rolling(20).mean().shift(1)).to_numpy()
    t1h = ust_trend(df, yukle(coin, "1h", BAS, BIT))
    t4h = ust_trend(df, yukle(coin, "4h", BAS, BIT))
    b1h = None if coin == "BTC" else ust_trend(df, btc_1h)
    m = {x: m1[x].to_numpy() for x in ("o", "h", "l", "c")}
    orta_ms = tarih_ms(ORTA)
    out, serbest = [], -1
    for s in sorted(kap, key=lambda x: x[1]):
        if s[1] <= serbest or s[4] < ISINMA:
            continue
        r = islem(m, s, a, a.kademe_tetik)
        if r is None:
            continue
        serbest = r[1]
        yon, k = s[0], s[4]
        # stop avi: stopla kapanan islemde fiyat, ayni 100 mumluk pencere icinde sonradan +2 ATR'ye gitti mi
        o, h, l, cc, gg, P, d, ae, b = yol(m, s, a)
        j = r[1] - b
        sonra_hedef = bool(r[2] == "stop" and j + 1 < len(h) and h[j + 1:].max() >= gg + 2 * ae)
        out.append({"coin": coin, "yil": "2024" if df["t"].iloc[k] < orta_ms else "2025", "net": r[0], "neden": r[2],
                    "sure_dk": j + 1, "sonra_hedef": sonra_hedef,
                    **olcut_hesapla(df, yon, k, at, eh, ey, et, ad_, rs, ks, hac, t1h, t4h, b1h)})
    return out


def grup_tablosu(t, ad, tur):
    if tur == "q":
        t = t.dropna(subset=[ad]).copy()
        t["g"] = t.groupby("coin")[ad].transform(lambda x: pd.qcut(x.rank(method="first"), 5, labels=False) + 1)
        sira = [1, 2, 3, 4, 5]
    else:
        t = t.copy()
        t["g"] = t[ad]
        sira = sorted(t["g"].unique())
    satir = []
    for g in sira:
        x = t[t.g == g]
        if x.empty:
            continue
        satir.append({"grup": f"Q{g}" if tur == "q" else g,
                      "deger(medyan)": round(x[ad].median(), 2) if tur == "q" else "",
                      "islem": len(x), "kazanan%": round((x.net > 0).mean() * 100, 1),
                      "islem_basi%": round(x.net.mean(), 3),
                      "2024": round(x[x.yil == "2024"].net.mean(), 3), "2025": round(x[x.yil == "2025"].net.mean(), 3),
                      "stop%": round((x.neden == "stop").mean() * 100, 1)})
    tab = pd.DataFrame(satir)
    tutarlilik = ""
    if tur == "q":
        fark = t[t.g == 5].net.mean() - t[t.g == 1].net.mean()
        cf = t.groupby("coin").apply(lambda x: x[x.g == 5].net.mean() - x[x.g == 1].net.mean(), include_groups=False)
        tutarlilik = f"Q5-Q1 = {fark:+.3f}% | ayni yonde coin: {int((np.sign(cf) == np.sign(fark)).sum())}/{len(cf)}"
    return tab, tutarlilik


def calistir(coinler=COINLER, a: Ayar = Ayar()):
    btc_1h = yukle("BTC", "1h", BAS, BIT)
    tum = []
    for coin in coinler:
        tum += coin_islemleri(coin, a, btc_1h)
        print(f"  {coin}: tamam", flush=True)
    t = pd.DataFrame(tum)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)

    print(f"\n===== GENEL: {len(t)} islem | kazanan %{(t.net > 0).mean() * 100:.1f} | islem basi {t.net.mean():+.3f}% "
          f"| 2024 {t[t.yil == '2024'].net.mean():+.3f}% | 2025 {t[t.yil == '2025'].net.mean():+.3f}%")
    n = t["neden"].value_counts()
    print("Cikis nedenleri: " + ", ".join(f"{k} %{v / len(t) * 100:.1f} (ort {t[t.neden == k].net.mean():+.2f}%)"
                                          for k, v in n.items()))
    st = t[t.neden == "stop"]
    print(f"Stopla kapananlar: {len(st)} islem, ort {st.net.mean():+.2f}%; medyan sure {st.sure_dk.median():.0f} dk; "
          f"ilk 15 dk icinde stop %{(st.sure_dk <= 15).mean() * 100:.1f}, ilk 1 saat %{(st.sure_dk <= 60).mean() * 100:.1f}")
    print(f"STOP AVI: stopla kapanip ayni pencerede sonradan +2 ATR'ye giden: %{st.sonra_hedef.mean() * 100:.1f} "
          f"(tum stoplarin)")

    for ad, aciklama, tur in OLCUTLER:
        tab, tut = grup_tablosu(t, ad, tur)
        print(f"\n--- {ad}: {aciklama}" + (f"  [{tut}]" if tut else ""))
        print(tab.to_string(index=False))

    yol_ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sonuclar", "arastirma")
    os.makedirs(yol_, exist_ok=True)
    t.to_csv(os.path.join(yol_, "kayip_analizi_islemler.csv.gz"), index=False, compression="gzip")
    print("\nIslem listesi: sonuclar/arastirma/kayip_analizi_islemler.csv.gz")


if __name__ == "__main__":
    calistir([c.upper() for c in sys.argv[1:]] or COINLER)
