"""Aile taramasi (arastirma/aile_tarama.py) icin strateji aileleri: tetikleyiciler ve filtreler.

Tetikleyici = bir OLAY (o mumda olur: kesisim, kirilim, donus...). Filtre = bir DURUM (trend yonu, seans, oynaklik...).
Hepsi mum KAPANISINDA, sadece o ana kadarki veriyle hesaplanir (ust zaman dilimi degerleri, o ust mum kapandiktan
sonra kullanilir). Her biri (long maskesi, short maskesi) cifti olarak doner; yonsuz filtrelerde ikisi aynidir.

Kodda:
    tetikler, filtreler = hesapla(df, tf, ust={"1h": df1h, "4h": df4h}, btc=btc_ozet, fon=fonlama_df)
    tetikler["ema_9_21"] -> (aile, long: np.ndarray[bool], short: np.ndarray[bool])
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.gostergeler import adx, atr, ema, macd, rsi  # noqa: E402
from core.veri import TF_MS  # noqa: E402

GUN_MS = 86_400_000

AILELER = {
    "trend": "Trend / ortalama: EMA kesisimleri, MACD, Supertrend",
    "kirilim": "Kirilim / momentum: Donchian, guclu momentum mumu, ROC",
    "sikisma": "Sikisma -> patlama: Bollinger-Keltner squeeze, NR7, inside bar, ATR daralmasi",
    "donus": "Ortalamaya donus: RSI asiri bolgeden donus, Bollinger donusu, VWAP z-skoru",
    "hacim": "Hacim: hacim patlamasi, OBV kirilimi, hacimli VWAP gecisi",
    "fiyat": "Fiyat hareketi: yutan mum, igne mum, likidite avi (dip/tepe alti-ustu sarkip geri donus)",
    "btc": "Piyasa / BTC: BTC oncu hareket (coin geride kaldi), BTC'ye gore goreli guc",
    "baglam": "Baglam filtreleri (tek basina sinyal degil): ADX, ust TF trend, BTC yonu, oynaklik, seans, funding, 24s konum",
}


# ---------------- yardimcilar ----------------
def _yukari(a, b):
    """a, b'yi yukari kesti (bu mumda)."""
    return (a > b) & (a.shift() <= b.shift())


def _asagi(a, b):
    return (a < b) & (a.shift() >= b.shift())


def _b(s):
    """pandas -> bool numpy (nan = False)."""
    return np.asarray(pd.Series(s).fillna(False).astype(bool))


def _supertrend_yon(df, n=10, k=3.0):
    """Supertrend yonu: +1 / -1 (klasik ozyinelemeli tanim)."""
    h, l, c = df["h"].to_numpy(), df["l"].to_numpy(), df["c"].to_numpy()
    a = atr(df, n).to_numpy()
    orta = (h + l) / 2
    ust_ham, alt_ham = orta + k * a, orta - k * a
    ust, alt = ust_ham.copy(), alt_ham.copy()
    yon = np.ones(len(c), dtype=np.int8)
    for i in range(1, len(c)):
        ust[i] = ust_ham[i] if (ust_ham[i] < ust[i - 1] or c[i - 1] > ust[i - 1]) else ust[i - 1]
        alt[i] = alt_ham[i] if (alt_ham[i] > alt[i - 1] or c[i - 1] < alt[i - 1]) else alt[i - 1]
        if yon[i - 1] == 1:
            yon[i] = -1 if c[i] < alt[i] else 1
        else:
            yon[i] = 1 if c[i] > ust[i] else -1
    return pd.Series(yon, index=df.index)


def ust_hizala(df, tf, ust_df, ust_tf, seri):
    """Ust zaman dilimi serisini alt TF mumlarina tasir: alt mum kapandiginda KAPANMIS son ust mumun degeri."""
    kapanis = df["t"].to_numpy() + TF_MS[tf]
    ust_kapanis = ust_df["t"].to_numpy() + TF_MS[ust_tf]
    i = np.searchsorted(ust_kapanis, kapanis, side="right") - 1
    deger = np.asarray(seri, dtype=float)
    out = np.where(i >= 0, deger[np.clip(i, 0, None)], np.nan)
    return pd.Series(out, index=df.index)


def gunluk_vwap(df):
    """UTC gunu basinda sifirlanan VWAP (mum kapanisinda o mum dahil)."""
    gun = df["t"] // GUN_MS
    tip = (df["h"] + df["l"] + df["c"]) / 3
    pv = (tip * df["v"]).groupby(gun).cumsum()
    v = df["v"].groupby(gun).cumsum()
    return pv / v.where(v > 0)


def btc_ozet(btc, tf, btc_1h):
    """Diger coinlerin kullanacagi BTC bilgileri (ayni TF, t ile eslesir)."""
    a = atr(btc, 14)
    e50 = ema(btc["c"], 50)
    h1 = ust_hizala(btc, tf, btc_1h, "1h", np.sign(ema(btc_1h["c"], 20) - ema(btc_1h["c"], 50)))
    return pd.DataFrame({"t": btc["t"], "btc_r": btc["c"].pct_change(), "btc_atrp": a / btc["c"],
                         "btc_r12": np.log(btc["c"]).diff(12),
                         "btc_ema50": np.sign(btc["c"] - e50), "btc_1h": h1})


# ---------------- tetikleyiciler + filtreler ----------------
def hesapla(df, tf, ust, btc=None, fon=None, coin=None):
    """df: base TF mumlari (t, o, h, l, c, v). ust: {"1h": df, "4h": df}. btc: btc_ozet(...) (coin BTC ise None).
    fon: funding (t, oran) ya da None. Doner (tetikler, filtreler): ad -> (aile, long, short)."""
    df = df.reset_index(drop=True)
    o, h, l, c, v = df["o"], df["h"], df["l"], df["c"], df["v"]
    mum_gun = GUN_MS // TF_MS[tf]                       # 1 gundeki mum sayisi
    a14 = atr(df, 14)
    atrp = a14 / c
    govde = (c - o)
    aralik = (h - l).where(h > l)
    kapanis_konum = (c - l) / aralik                      # 0 = dipte, 1 = tepede kapandi
    T, F = {}, {}

    # ---- trend ----
    for hz, yv in ((9, 21), (20, 50)):
        eh, ey = ema(c, hz), ema(c, yv)
        T[f"ema_{hz}_{yv}"] = ("trend", _b(_yukari(eh, ey)), _b(_asagi(eh, ey)))
    m, s, _ = macd(c)
    T["macd"] = ("trend", _b(_yukari(m, s)), _b(_asagi(m, s)))
    st = _supertrend_yon(df)
    T["supertrend"] = ("trend", _b((st == 1) & (st.shift() == -1)), _b((st == -1) & (st.shift() == 1)))

    # ---- kirilim ----
    for n in (20, 50):
        ust_s, alt_s = h.shift().rolling(n).max(), l.shift().rolling(n).min()
        T[f"donchian_{n}"] = ("kirilim", _b(_yukari(c, ust_s)), _b(_asagi(c, alt_s)))
    guclu = govde.abs() > 1.5 * a14.shift()
    T["momentum_mum"] = ("kirilim", _b(guclu & (govde > 0) & (kapanis_konum > 0.75)),
                         _b(guclu & (govde < 0) & (kapanis_konum < 0.25)))
    roc = c / c.shift(3) - 1
    esik = 2 * atrp.shift(3)
    T["roc_3"] = ("kirilim", _b(_yukari(roc, esik)), _b(_asagi(roc, -esik)))

    # ---- sikisma ----
    orta = c.rolling(20).mean()
    sapma = c.rolling(20).std()
    bb_u, bb_a = orta + 2 * sapma, orta - 2 * sapma
    e20 = ema(c, 20)
    kc_u, kc_a = e20 + 1.5 * a14, e20 - 1.5 * a14
    sikisik = (bb_u < kc_u) & (bb_a > kc_a)
    cikis = sikisik.shift(1, fill_value=False) & ~sikisik
    T["squeeze"] = ("sikisma", _b(cikis & (c > orta) & (govde > 0)), _b(cikis & (c < orta) & (govde < 0)))
    rng = h - l
    nr7 = rng <= rng.rolling(7).min()
    T["nr7"] = ("sikisma", _b(nr7.shift(1, fill_value=False) & (c > h.shift())),
                _b(nr7.shift(1, fill_value=False) & (c < l.shift())))
    ic = (h < h.shift()) & (l > l.shift())                # inside bar
    ana_u, ana_a = h.shift(2), l.shift(2)                 # ic mumun ana mumu
    T["inside"] = ("sikisma", _b(ic.shift(1, fill_value=False) & (c > ana_u)),
                   _b(ic.shift(1, fill_value=False) & (c < ana_a)))
    dar = (a14 / atr(df, 100) < 0.75).shift(1, fill_value=False)
    ust20, alt20 = h.shift().rolling(20).max(), l.shift().rolling(20).min()
    T["daralma_kirilim"] = ("sikisma", _b(dar & (c > ust20)), _b(dar & (c < alt20)))

    # ---- donus ----
    r14, r7 = rsi(c, 14), rsi(c, 7)
    T["rsi14_30_70"] = ("donus", _b(_yukari(r14, pd.Series(30.0, index=df.index))),
                        _b(_asagi(r14, pd.Series(70.0, index=df.index))))
    T["rsi7_20_80"] = ("donus", _b(_yukari(r7, pd.Series(20.0, index=df.index))),
                       _b(_asagi(r7, pd.Series(80.0, index=df.index))))
    T["bb_donus"] = ("donus", _b((c.shift() < bb_a.shift()) & (c > bb_a)),
                     _b((c.shift() > bb_u.shift()) & (c < bb_u)))
    vw = gunluk_vwap(df)
    sap = c - vw
    z = sap / sap.rolling(100).std()
    T["vwap_z"] = ("donus", _b(_yukari(z, pd.Series(-2.0, index=df.index))),
                   _b(_asagi(z, pd.Series(2.0, index=df.index))))

    # ---- hacim ----
    v_ort = v.rolling(20).mean().shift()
    patlama = v > 3 * v_ort
    T["hacim_patlama"] = ("hacim", _b(patlama & (govde > 0) & (kapanis_konum > 0.7)),
                          _b(patlama & (govde < 0) & (kapanis_konum < 0.3)))
    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    T["obv_kirilim"] = ("hacim", _b(_yukari(obv, obv.shift().rolling(20).max())),
                        _b(_asagi(obv, obv.shift().rolling(20).min())))
    hacimli = v > 1.5 * v_ort
    T["vwap_hacim"] = ("hacim", _b(_yukari(c, vw) & hacimli), _b(_asagi(c, vw) & hacimli))

    # ---- fiyat hareketi ----
    onceki = govde.shift()
    buyuk = govde.abs() > 0.5 * a14
    T["yutan"] = ("fiyat",
                  _b((onceki < 0) & (govde > 0) & (c >= o.shift()) & (o <= c.shift()) & buyuk),
                  _b((onceki > 0) & (govde < 0) & (c <= o.shift()) & (o >= c.shift()) & buyuk))
    alt_fitil = np.minimum(o, c) - l
    ust_fitil = h - np.maximum(o, c)
    T["pinbar"] = ("fiyat",
                   _b((alt_fitil > 2 * govde.abs()) & (alt_fitil > 0.6 * rng) & (kapanis_konum > 0.66)
                      & (l <= l.rolling(10).min())),
                   _b((ust_fitil > 2 * govde.abs()) & (ust_fitil > 0.6 * rng) & (kapanis_konum < 0.34)
                      & (h >= h.rolling(10).max())))
    dip50, tepe50 = l.shift().rolling(50).min(), h.shift().rolling(50).max()
    T["likidite_avi"] = ("fiyat", _b((l < dip50) & (c > dip50)), _b((h > tepe50) & (c < tepe50)))

    # ---- btc ----
    if btc is not None:
        b = df[["t"]].merge(btc, on="t", how="left")
        r = c.pct_change()
        olcek = atrp / b["btc_atrp"]
        T["btc_oncu"] = ("btc",
                         _b((b["btc_r"] > 1.2 * b["btc_atrp"]) & (r < 0.5 * b["btc_r"] * olcek)),
                         _b((b["btc_r"] < -1.2 * b["btc_atrp"]) & (r > 0.5 * b["btc_r"] * olcek)))
        rs = np.log(c).diff(12) - b["btc_r12"]
        zr = rs / rs.rolling(500).std()
        T["goreli_guc"] = ("btc", _b(_yukari(zr, pd.Series(2.0, index=df.index))),
                           _b(_asagi(zr, pd.Series(-2.0, index=df.index))))
        btc_e50, btc_1h = b["btc_ema50"], b["btc_1h"]
    else:                                                  # BTC'nin kendisi: btc tetikleri yok, filtre kendi trendi
        bos = np.zeros(len(df), dtype=bool)
        T["btc_oncu"] = ("btc", bos, bos)
        T["goreli_guc"] = ("btc", bos, bos)
        btc_e50 = np.sign(c - ema(c, 50))
        btc_1h = ust_hizala(df, tf, ust["1h"], "1h", np.sign(ema(ust["1h"]["c"], 20) - ema(ust["1h"]["c"], 50)))

    # ---- baglam filtreleri ----
    ad = adx(df, 14)
    F["adx_trend"] = ("baglam", _b(ad > 25), _b(ad > 25))
    F["adx_yatay"] = ("baglam", _b(ad < 20), _b(ad < 20))
    e200 = ema(c, 200)
    F["ema200_lehte"] = ("baglam", _b(c > e200), _b(c < e200))
    t1 = ust_hizala(df, tf, ust["1h"], "1h", ust["1h"]["c"] - ema(ust["1h"]["c"], 50))
    F["trend_1h"] = ("baglam", _b(t1 > 0), _b(t1 < 0))
    u4 = ust["4h"]["c"]
    t4 = ust_hizala(df, tf, ust["4h"], "4h", ema(u4, 20) - ema(u4, 50))
    F["trend_4h"] = ("baglam", _b(t4 > 0), _b(t4 < 0))
    F["btc_lehte"] = ("baglam", _b(pd.Series(btc_e50) > 0), _b(pd.Series(btc_e50) < 0))
    F["btc_1h_lehte"] = ("baglam", _b(pd.Series(btc_1h) > 0), _b(pd.Series(btc_1h) < 0))
    oyn = atrp / atrp.rolling(30 * mum_gun, min_periods=10 * mum_gun).mean()
    F["oynaklik_yuksek"] = ("baglam", _b(oyn > 1.3), _b(oyn > 1.3))
    F["oynaklik_dusuk"] = ("baglam", _b(oyn < 0.8), _b(oyn < 0.8))
    saat = ((df["t"] + TF_MS[tf]) // 3_600_000) % 24       # kapanis saati (UTC)
    F["seans_avrupa_abd"] = ("baglam", _b((saat >= 7) & (saat < 21)), _b((saat >= 7) & (saat < 21)))
    F["seans_asya"] = ("baglam", _b(saat < 7), _b(saat < 7))
    if fon is not None and len(fon):
        kap = df["t"].to_numpy() + TF_MS[tf]
        i = np.searchsorted(fon["t"].to_numpy(), kap, side="right") - 1
        oran = pd.Series(np.where(i >= 0, fon["oran"].to_numpy()[np.clip(i, 0, None)], np.nan))
        F["funding_lehte"] = ("baglam", _b(oran < 0), _b(oran > 0.0002))   # long: short'lar kalabalik
    else:
        bos = np.zeros(len(df), dtype=bool)
        F["funding_lehte"] = ("baglam", bos, bos)
    hh, ll = h.rolling(mum_gun).max(), l.rolling(mum_gun).min()
    konum = (c - ll) / (hh - ll).where(hh > ll)
    F["konum_24s_uc"] = ("baglam", _b(konum > 0.8), _b(konum < 0.2))       # lehte ucta (momentum)
    F["konum_24s_ters"] = ("baglam", _b(konum < 0.2), _b(konum > 0.8))     # aleyhte ucta (donus)

    # ---- teyit filtreleri (kendi ailesi var: ayni ailedeki tetikleyiciyle birlesmez) ----
    F["hacim_yuksek"] = ("hacim", _b(hacimli), _b(hacimli))
    F["rsi_lehte"] = ("trend", _b(r14 > 50), _b(r14 < 50))
    F["rsi_asiri_degil"] = ("donus", _b(r14 < 70), _b(r14 > 30))
    F["vwap_lehte"] = ("hacim", _b(c > vw), _b(c < vw))
    F["mum_yonu"] = ("fiyat", _b(govde > 0), _b(govde < 0))

    # ---- son 3 mumda baska bir tetikleyici (teyit) ----
    for ad_, (aile, lg, sh) in T.items():
        F["son3_" + ad_] = (aile, _b(pd.Series(lg).rolling(3, min_periods=1).max() > 0),
                            _b(pd.Series(sh).rolling(3, min_periods=1).max() > 0))
    return T, F
