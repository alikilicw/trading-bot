"""Teknik gostergeler. Hepsi pandas Series/DataFrame uzerinde, tum veriye bir kerede (vektorel) hesaplanir.
DataFrame sutunlari: t (mum acilis zamani, ms), o, h, l, c, v."""
import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    """Ustel hareketli ortalama: yeni mumlara daha fazla agirlik verir."""
    return s.ewm(span=n, adjust=False).mean()


def rma(s: pd.Series, n: int) -> pd.Series:
    """Wilder ortalamasi (RSI, ATR ve ADX bunu kullanir)."""
    return s.ewm(alpha=1 / n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """0-100. 70 ustu asiri alinmis, 30 alti asiri satilmis kabul edilir."""
    d = close.diff()
    up = rma(d.clip(lower=0), n)
    dn = rma((-d).clip(lower=0), n)
    out = 100 - 100 / (1 + up / dn.where(dn > 0))
    return out.where(dn > 0, np.where(up > 0, 100.0, 50.0))


def true_range(df: pd.DataFrame) -> pd.Series:
    h, l, pc = df["h"], df["l"], df["c"].shift()
    return pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Average True Range: mumlarin ortalama boyu (oynaklik), fiyat biriminde."""
    return rma(true_range(df), n)


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Trend gucu (0-100). 20 alti zayif/yatay, 25 ustu guclu trend."""
    h, l = df["h"], df["l"]
    up, dn = h.diff(), -l.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    mdm = dn.where((dn > up) & (dn > 0), 0.0)
    a = atr(df, n)
    pdi = 100 * rma(pdm, n) / a
    mdi = 100 * rma(mdm, n) / a
    dx = (100 * (pdi - mdi).abs() / (pdi + mdi)).fillna(0)
    return rma(dx, n)


def macd(close: pd.Series, hizli: int = 12, yavas: int = 26, sinyal: int = 9):
    """(macd cizgisi, sinyal cizgisi, histogram). Histogram > 0: yukari momentum."""
    m = ema(close, hizli) - ema(close, yavas)
    s = ema(m, sinyal)
    return m, s, m - s
