"""Aday sinyaller: her 15m mumun KAPANISINDA bilinen veriyle (gelecege bakmadan) hesaplanir.
Her ozellik (long, short) bool dizisi cifti. Yonlu ozelliklerde short, long'un aynasidir
(ornek: "RSI<30" long icin; short icin RSI>70). Yonsuz ozellikler (hacim, saat...) iki yone ayni."""
import numpy as np
import pandas as pd

from core.gostergeler import adx, atr, ema, macd, rsi
from core.strateji import btc_rejim

GRUPLAR = {}   # ozellik adi -> grup (raporda gruplamak icin)


def ust_tf(df: pd.DataFrame, kat: int) -> pd.DataFrame:
    """15m -> (15*kat)m. Sadece tamamlanmis gruplar. t = grup baslangici."""
    g = df["t"] // (900_000 * kat)
    o = df.groupby(g).agg(t=("t", "first"), o=("o", "first"), h=("h", "max"), l=("l", "min"),
                          c=("c", "last"), v=("v", "sum"), n=("t", "size"))
    o = o[o["n"] == kat].drop(columns="n").reset_index(drop=True)
    o["t"] = (o["t"] // (900_000 * kat)) * 900_000 * kat
    return o


def hizala(df: pd.DataFrame, ust: pd.DataFrame, ust_ms: int, deger) -> np.ndarray:
    """Ust TF degerini, 15m mum kapandigi anda kapanmis en son ust muma gore hizalar."""
    sol = pd.DataFrame({"k": df["t"].to_numpy() + 900_000})
    sag = pd.DataFrame({"k": ust["t"].to_numpy() + ust_ms, "d": np.asarray(deger, dtype=float)})
    return pd.merge_asof(sol, sag, on="k", direction="backward")["d"].to_numpy()


def ozellikler(df: pd.DataFrame, btc: pd.DataFrame) -> dict:
    F = {}

    def ekle(grup, ad, L, S=None):
        L = np.nan_to_num(np.asarray(L, dtype=float), nan=0).astype(bool)
        S = L if S is None else np.nan_to_num(np.asarray(S, dtype=float), nan=0).astype(bool)
        F[ad] = (L, S)
        GRUPLAR[ad] = grup

    o, h, l, c, v = (df[k] for k in "ohlcv")
    a = atr(df, 14)
    e20, e50, e200 = ema(c, 20), ema(c, 50), ema(c, 200)
    r = rsi(c, 14)
    mline, _, hist = macd(c)
    ad = adx(df, 14)
    rng = (h - l).replace(0, np.nan)

    # ---- trend ----
    ekle("trend", "fiyat>EMA20", c > e20, c < e20)
    ekle("trend", "fiyat>EMA50", c > e50, c < e50)
    ekle("trend", "fiyat>EMA200", c > e200, c < e200)
    ekle("trend", "EMA20>EMA50", e20 > e50, e20 < e50)
    ekle("trend", "EMA50>EMA200", e50 > e200, e50 < e200)
    ekle("trend", "EMA50 egimi yukari", e50 > e50.shift(8), e50 < e50.shift(8))
    ekle("trend", "EMA20/50 yeni kesisim", (e20 > e50) & (e20.shift() <= e50.shift()),
         (e20 < e50) & (e20.shift() >= e50.shift()))
    e9, e21 = ema(c, 9), ema(c, 21)
    ekle("trend", "EMA9/21 yeni kesisim", (e9 > e21) & (e9.shift() <= e21.shift()),
         (e9 < e21) & (e9.shift() >= e21.shift()))
    for ad_, kat in (("1s", 4), ("4s", 16)):
        u = ust_tf(df, kat)
        ue = ema(u["c"], 50)
        tr = hizala(df, u, 900_000 * kat, np.sign(u["c"] - ue))
        eg = hizala(df, u, 900_000 * kat, np.sign(ue - ue.shift(3)))
        ekle("ust TF", f"{ad_} fiyat>EMA50", tr > 0, tr < 0)
        ekle("ust TF", f"{ad_} EMA50 egimi yukari", eg > 0, eg < 0)
        ur = hizala(df, u, 900_000 * kat, rsi(u["c"], 14))
        ekle("ust TF", f"{ad_} RSI>50", ur > 50, ur < 50)
    b4 = ust_tf(btc, 16)
    rj = btc_rejim(b4)
    sol = pd.DataFrame({"k": df["t"].to_numpy() + 900_000})
    rejim = pd.merge_asof(sol, rj, on="k", direction="backward")["rejim"].fillna("YOK").to_numpy()
    ekle("BTC", "BTC rejimi yon tarafinda", rejim == "YUKSELIS", rejim == "DUSUS")
    ekle("BTC", "BTC rejimi ters", rejim == "DUSUS", rejim == "YUKSELIS")
    ekle("BTC", "BTC rejimi YATAY", rejim == "YATAY")
    bc = btc.set_index("t")["c"].reindex(df["t"]).to_numpy()
    b_get = pd.Series(bc).pct_change(4).to_numpy() * 100
    ekle("BTC", "BTC son 1s > +0.5%", b_get > 0.5, b_get < -0.5)
    ekle("BTC", "BTC son 1s < -0.5%", b_get < -0.5, b_get > 0.5)
    ekle("trend", "ADX<20", ad < 20)
    ekle("trend", "ADX 20-30", (ad >= 20) & (ad < 30))
    ekle("trend", "ADX>30", ad >= 30)

    # ---- momentum ----
    ekle("momentum", "RSI<30", r < 30, r > 70)
    ekle("momentum", "RSI 30-45", (r >= 30) & (r < 45), (r <= 70) & (r > 55))
    ekle("momentum", "RSI 45-55", (r >= 45) & (r <= 55))
    ekle("momentum", "RSI 55-70", (r > 55) & (r <= 70), (r < 45) & (r >= 30))
    ekle("momentum", "RSI>70", r > 70, r < 30)
    ekle("momentum", "RSI 30'u yukari kesti", (r > 30) & (r.shift() <= 30), (r < 70) & (r.shift() >= 70))
    ekle("momentum", "RSI 50'yi yukari kesti", (r > 50) & (r.shift() <= 50), (r < 50) & (r.shift() >= 50))
    ekle("momentum", "MACD hist yeni pozitif", (hist > 0) & (hist.shift() <= 0), (hist < 0) & (hist.shift() >= 0))
    ekle("momentum", "MACD hist pozitif", hist > 0, hist < 0)
    ekle("momentum", "MACD hist artiyor (2 mum)", (hist > hist.shift()) & (hist.shift() > hist.shift(2)),
         (hist < hist.shift()) & (hist.shift() < hist.shift(2)))
    ekle("momentum", "MACD 0 alti kesisim", (hist > 0) & (hist.shift() <= 0) & (mline < 0),
         (hist < 0) & (hist.shift() >= 0) & (mline > 0))
    g1 = c.pct_change(4) * 100
    g3 = c.pct_change(12) * 100
    ekle("momentum", "son 1s > +1%", g1 > 1, g1 < -1)
    ekle("momentum", "son 1s < -1%", g1 < -1, g1 > 1)
    ekle("momentum", "son 3s > +2%", g3 > 2, g3 < -2)
    ekle("momentum", "son 3s < -2%", g3 < -2, g3 > 2)

    # ---- oynaklik ----
    atrp = a / c
    oran = atrp / atrp.rolling(200).median()
    ekle("oynaklik", "ATR sikisik (<0.7x)", oran < 0.7)
    ekle("oynaklik", "ATR genis (>1.5x)", oran > 1.5)
    bo, bs = c.rolling(20).mean(), c.rolling(20).std()
    ust, alt = bo + 2 * bs, bo - 2 * bs
    bw = (ust - alt) / bo
    bw_yuzde = bw.rolling(500, min_periods=200).rank(pct=True)
    sikisma = bw_yuzde < 0.15
    ekle("oynaklik", "BB sikismasi", sikisma)
    ekle("oynaklik", "BB ust bandi ustunde", c > ust, c < alt)
    ekle("oynaklik", "BB alt bandi altinda", c < alt, c > ust)
    son_sik = sikisma.astype(float).rolling(10).max() > 0
    ekle("oynaklik", "BB sikisma sonrasi kirilim", son_sik & (c > ust), son_sik & (c < alt))

    # ---- fiyat yapisi ----
    for n in (20, 48, 96):
        ekle("yapi", f"{n} mum tepesi kirildi", c > h.shift().rolling(n).max(), c < l.shift().rolling(n).min())
    ekle("yapi", "96 mum dibi kirildi (ters)", c < l.shift().rolling(96).min(), c > h.shift().rolling(96).max())
    gun_t, gun_d = h.rolling(96).max(), l.rolling(96).min()
    konum = (c - gun_d) / (gun_t - gun_d).replace(0, np.nan)
    ekle("yapi", "gunluk aralik ust %20", konum > 0.8, konum < 0.2)
    ekle("yapi", "gunluk aralik alt %20", konum < 0.2, konum > 0.8)
    uzama = (c - e20) / a
    ekle("yapi", "EMA20'den >2 ATR uzak (yon)", uzama > 2, uzama < -2)
    ekle("yapi", "EMA20'den >2 ATR uzak (ters)", uzama < -2, uzama > 2)
    ekle("yapi", "EMA20'ye geri cekilip tutundu", (c > e50) & (l <= e20) & (c > e20),
         (c < e50) & (h >= e20) & (c < e20))

    # ---- mum ----
    govde = (c - o)
    ekle("mum", "guclu mum (yon)", (govde / rng > 0.6) & (rng > 1.5 * a), (-govde / rng > 0.6) & (rng > 1.5 * a))
    alt_fitil = np.minimum(o, c) - l
    ust_fitil = h - np.maximum(o, c)
    ekle("mum", "uzun alt fitil (cekic)", (alt_fitil > 2 * govde.abs()) & (alt_fitil / rng > 0.5),
         (ust_fitil > 2 * govde.abs()) & (ust_fitil / rng > 0.5))
    ekle("mum", "yutan mum", (c > o) & (o.shift() > c.shift()) & (c >= o.shift()) & (o <= c.shift()),
         (c < o) & (o.shift() < c.shift()) & (c <= o.shift()) & (o >= c.shift()))
    yesil = (c > o).astype(int)
    kirmizi = (c < o).astype(int)
    ekle("mum", "3 mum ust uste yon", yesil.rolling(3).sum() == 3, kirmizi.rolling(3).sum() == 3)
    ekle("mum", "3 mum ust uste ters", kirmizi.rolling(3).sum() == 3, yesil.rolling(3).sum() == 3)

    # ---- hacim ----
    hk = v / v.rolling(20).mean().shift()
    ekle("hacim", "hacim >2x", hk > 2)
    ekle("hacim", "hacim >3x", hk > 3)
    ekle("hacim", "hacim >2x + yon mumu", (hk > 2) & (c > o), (hk > 2) & (c < o))
    ekle("hacim", "hacim >2x + ters mum", (hk > 2) & (c < o), (hk > 2) & (c > o))
    ekle("hacim", "hacim dusuk (<0.6x)", hk < 0.6)

    # ---- zaman (UTC, giris ani = mum kapanisi) ----
    zt = pd.to_datetime(df["t"] + 900_000, unit="ms", utc=True)
    saat = zt.dt.hour.to_numpy()
    for b in range(0, 24, 4):
        ekle("zaman", f"saat {b:02d}-{b + 4:02d} UTC", (saat >= b) & (saat < b + 4))
    ekle("zaman", "hafta sonu", zt.dt.dayofweek.to_numpy() >= 5)
    ekle("zaman", "ABD acilisi (13-16 UTC)", (saat >= 13) & (saat < 16))
    return F


# Yonlu ozelliklerin short tarafindaki karsiligi (rapor icin). Listede olmayan yonsuzdur.
SHORT_AD = {
    "fiyat>EMA20": "fiyat<EMA20", "fiyat>EMA50": "fiyat<EMA50", "fiyat>EMA200": "fiyat<EMA200",
    "EMA20>EMA50": "EMA20<EMA50", "EMA50>EMA200": "EMA50<EMA200", "EMA50 egimi yukari": "EMA50 egimi asagi",
    "EMA20/50 yeni kesisim": "EMA20/50 yeni kesisim (asagi)",
    "EMA9/21 yeni kesisim": "EMA9/21 yeni kesisim (asagi)",
    "1s fiyat>EMA50": "1s fiyat<EMA50", "1s EMA50 egimi yukari": "1s EMA50 egimi asagi", "1s RSI>50": "1s RSI<50",
    "4s fiyat>EMA50": "4s fiyat<EMA50", "4s EMA50 egimi yukari": "4s EMA50 egimi asagi", "4s RSI>50": "4s RSI<50",
    "BTC rejimi yon tarafinda": "BTC rejimi DUSUS", "BTC rejimi ters": "BTC rejimi YUKSELIS",
    "BTC son 1s > +0.5%": "BTC son 1s < -0.5%", "BTC son 1s < -0.5%": "BTC son 1s > +0.5%",
    "RSI<30": "RSI>70", "RSI 30-45": "RSI 55-70", "RSI 55-70": "RSI 30-45", "RSI>70": "RSI<30",
    "RSI 30'u yukari kesti": "RSI 70'i asagi kesti", "RSI 50'yi yukari kesti": "RSI 50'yi asagi kesti",
    "MACD hist yeni pozitif": "MACD hist yeni negatif", "MACD hist pozitif": "MACD hist negatif",
    "MACD hist artiyor (2 mum)": "MACD hist azaliyor (2 mum)", "MACD 0 alti kesisim": "MACD 0 ustu kesisim",
    "son 1s > +1%": "son 1s < -1%", "son 1s < -1%": "son 1s > +1%",
    "son 3s > +2%": "son 3s < -2%", "son 3s < -2%": "son 3s > +2%",
    "BB ust bandi ustunde": "BB alt bandi altinda", "BB alt bandi altinda": "BB ust bandi ustunde",
    "BB sikisma sonrasi kirilim": "BB sikisma sonrasi asagi kirilim",
    "20 mum tepesi kirildi": "20 mum dibi kirildi", "48 mum tepesi kirildi": "48 mum dibi kirildi",
    "96 mum tepesi kirildi": "96 mum dibi kirildi", "96 mum dibi kirildi (ters)": "96 mum tepesi kirildi (ters)",
    "gunluk aralik ust %20": "gunluk aralik alt %20", "gunluk aralik alt %20": "gunluk aralik ust %20",
    "EMA20'den >2 ATR uzak (yon)": "EMA20'nin >2 ATR altinda", "EMA20'den >2 ATR uzak (ters)": "EMA20'nin >2 ATR ustunde",
    "EMA20'ye geri cekilip tutundu": "EMA20'ye tepki verip altinda kaldi",
    "guclu mum (yon)": "guclu kirmizi mum", "uzun alt fitil (cekic)": "uzun ust fitil",
    "yutan mum": "yutan kirmizi mum", "3 mum ust uste yon": "3 kirmizi mum ust uste",
    "3 mum ust uste ters": "3 yesil mum ust uste", "hacim >2x + yon mumu": "hacim >2x + kirmizi mum",
    "hacim >2x + ters mum": "hacim >2x + yesil mum",
}
LONG_AD = {"guclu mum (yon)": "guclu yesil mum", "3 mum ust uste yon": "3 yesil mum ust uste",
           "3 mum ust uste ters": "3 kirmizi mum ust uste", "hacim >2x + yon mumu": "hacim >2x + yesil mum",
           "hacim >2x + ters mum": "hacim >2x + kirmizi mum", "EMA20'den >2 ATR uzak (yon)": "EMA20'nin >2 ATR ustunde",
           "EMA20'den >2 ATR uzak (ters)": "EMA20'nin >2 ATR altinda", "BTC rejimi yon tarafinda": "BTC rejimi YUKSELIS",
           "BTC rejimi ters": "BTC rejimi DUSUS"}


def gorunen_ad(ad: str, yon: int) -> str:
    return LONG_AD.get(ad, ad) if yon > 0 else SHORT_AD.get(ad, ad)
