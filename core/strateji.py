"""Bot dosyalarinin kullandigi sinyal yardimcilari ve piyasa durumu (rejim) etiketleri.
Kural: her sey mum KAPANISINDA bilinen veriyle hesaplanir (gelecege bakmak yok)."""
import numpy as np
import pandas as pd

from .gostergeler import adx, ema, macd, rsi
from .veri import TF_MS


# ---------------- ust zaman dilimi ----------------
def ust_hizala(df: pd.DataFrame, ust: pd.DataFrame, tf_ms: int, ust_tf_ms: int, seri) -> np.ndarray:
    """Ust zaman dilimindeki bir degeri ana mumlara hizalar.
    Ana mum kapandigi anda KAPANMIS olan en son ust mumun degeri kullanilir."""
    sol = pd.DataFrame({"k": df["t"].to_numpy(dtype="int64") + tf_ms})
    sag = pd.DataFrame({"k": ust["t"].to_numpy(dtype="int64") + ust_tf_ms, "d": np.asarray(seri, dtype=float)})
    return pd.merge_asof(sol, sag, on="k", direction="backward")["d"].to_numpy()


def ust_trend(df, ust, ayar, ema_n: int) -> np.ndarray:
    """+1: ust zaman diliminde fiyat EMA'nin ustunde, -1: altinda, 0: veri yok/yetersiz."""
    if ust is None or len(ust) <= ema_n:
        return np.zeros(len(df))
    e = ema(ust["c"], ema_n)
    yon = np.sign(ust["c"] - e).to_numpy(dtype=float, copy=True)
    yon[:ema_n] = 0
    v = ust_hizala(df, ust, TF_MS[ayar.zaman_dilimi], TF_MS[ayar.ust_zaman_dilimi], yon)
    return np.nan_to_num(v, nan=0.0)


def ust_egim(df, ust, ayar, ema_n: int, geri: int = 3) -> np.ndarray:
    """+1: ust zaman dilimi EMA'si yukseliyor (son `geri` mumda), -1: dusuyor, 0: veri yok."""
    if ust is None or len(ust) <= ema_n + geri:
        return np.zeros(len(df))
    e = ema(ust["c"], ema_n)
    eg = np.sign(e - e.shift(geri)).fillna(0).to_numpy(dtype=float, copy=True)
    eg[:ema_n] = 0
    v = ust_hizala(df, ust, TF_MS[ayar.zaman_dilimi], TF_MS[ayar.ust_zaman_dilimi], eg)
    return np.nan_to_num(v, nan=0.0)


# ---------------- giris skoru ----------------
def skor(df: pd.DataFrame, ema_n: int = 50, hacim_kat: float = 1.5,
         rsi_long=(50, 70), rsi_short=(30, 50), rsi_n: int = 14):
    """Dort sinyal: trend (fiyat EMA50'nin dogru tarafinda), RSI momentum bolgesi, MACD histogrami,
    hacim (son 20 mum ortalamasinin `hacim_kat` kati). Doner: (long_skor, short_skor, L, S)
    L ve S her sinyalin tek tek True/False degerini iceren sozluklerdir."""
    c = df["c"]
    e = ema(c, ema_n)
    r = rsi(c, rsi_n)
    _, _, hist = macd(c)
    hacim = df["v"] > hacim_kat * df["v"].rolling(20).mean().shift(1)
    L = {"trend": c > e, "rsi": (r > rsi_long[0]) & (r < rsi_long[1]), "macd": hist > 0, "hacim": hacim}
    S = {"trend": c < e, "rsi": (r > rsi_short[0]) & (r < rsi_short[1]), "macd": hist < 0, "hacim": hacim}
    ls = sum(v.astype(int) for v in L.values())
    ss = sum(v.astype(int) for v in S.values())
    return ls, ss, L, S


def hacim_artisi(df: pd.DataFrame, son: int = 3, pencere: int = 20, kat: float = 1.2) -> pd.Series:
    """Son `son` mumun ortalama hacmi, ondan onceki `pencere` mumun ortalamasinin `kat` katindan fazla mi?
    Tek mumun hacmine bakmaktan daha kararli: mumdan muma acilip kapanmaz."""
    v = df["v"]
    return v.rolling(son).mean() > kat * v.shift(son).rolling(pencere).mean()


def yeni_gecis(kosul) -> pd.Series:
    """Kosul bu mumda saglaniyor ama onceki mumda saglanmiyordu: tek seferlik tetik.
    (Kosul uzun sure dogru kalsa da sadece ilk mumda sinyal uretir.)"""
    k = pd.Series(kosul).fillna(False).astype(bool)
    return k & ~k.shift(1, fill_value=False)


# ---------------- piyasa durumu (rejim) ----------------
REJIMLER = ("YUKSELIS", "DUSUS", "YATAY")


def btc_rejim(btc4h: pd.DataFrame) -> pd.DataFrame:
    """Genel piyasa durumu, BTC 4 saatlik mumlardan. Botlarin kurallarindan bagimsizdir.
    YUKSELIS: fiyat EMA50 ustunde, EMA50 yukseliyor, ADX > 20
    DUSUS   : fiyat EMA50 altinda, EMA50 dusuyor, ADX > 20
    YATAY   : digerleri. Doner: k (4s mum KAPANIS zamani, ms), rejim."""
    c = btc4h["c"]
    e = ema(c, 50)
    eg = e - e.shift(3)
    a = adx(btc4h, 14)
    etiket = np.where((c > e) & (eg > 0) & (a > 20), "YUKSELIS",
                      np.where((c < e) & (eg < 0) & (a > 20), "DUSUS", "YATAY"))
    out = pd.DataFrame({"k": btc4h["t"].to_numpy(dtype="int64") + TF_MS["4h"], "rejim": etiket})
    return out.iloc[60:].reset_index(drop=True)   # ilk mumlarda gostergeler oturmamis


def rejim_hizala(kapanislar: np.ndarray, rejim_df: pd.DataFrame) -> np.ndarray:
    """Her an icin o anda bilinen (kapanmis) en son BTC rejimi."""
    if rejim_df is None or rejim_df.empty:
        return np.full(len(kapanislar), "BILINMIYOR", dtype=object)
    sol = pd.DataFrame({"k": np.asarray(kapanislar, dtype="int64")})
    m = pd.merge_asof(sol, rejim_df, on="k", direction="backward")
    return m["rejim"].fillna("BILINMIYOR").to_numpy(dtype=object)


def oynaklik_etiketi(df: pd.DataFrame, atr_seri: pd.Series, pencere: int = 500) -> np.ndarray:
    """YUKSEK: coinin ATR'si (fiyata oranla) son `pencere` mumun ortalamasinin ustunde, DUSUK: altinda."""
    oran = atr_seri / df["c"]
    ort = oran.rolling(pencere, min_periods=100).mean()
    return np.where(ort.isna(), "BILINMIYOR", np.where(oran > ort, "YUKSEK", "DUSUK")).astype(object)
