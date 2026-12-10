"""Arastirma icin gecmis mum verisi: gercek Binance USDT-M (anahtarsiz), diske onbellekli.
Dosya: sonuclar/arastirma/veri/<COIN>_<tf>.csv.gz (sonuclar/ git'e girmez). Eksik kalan kisim indirilir."""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.veri import KOK, SUTUNLAR, TF_MS, acik_borsa, ms_tarih, sembol, simdi_ms, tekrar  # noqa: E402

VERI_DIZIN = os.path.join(KOK, "sonuclar", "arastirma", "veri")
_borsa = None


def _ex():
    global _borsa
    if _borsa is None:
        _borsa = acik_borsa()
    return _borsa


def _indir(coin: str, tf: str, bas_ms: int, bit_ms: int) -> pd.DataFrame:
    adim, satirlar, t = TF_MS[tf], [], bas_ms
    while t < bit_ms:
        parca = tekrar(_ex().fetch_ohlcv, sembol(coin), tf, since=t, limit=1500)
        if not parca:
            break
        satirlar += parca
        t = parca[-1][0] + adim
        if len(parca) < 2:
            break
    df = pd.DataFrame(satirlar, columns=SUTUNLAR)
    return df[(df["t"] >= bas_ms) & (df["t"] < bit_ms)]


def mumlar(coin: str, tf: str = "15m", gun: int = 365) -> pd.DataFrame:
    """Son `gun` gunun KAPANMIS mumlari. Onbellekte olan tekrar indirilmez."""
    os.makedirs(VERI_DIZIN, exist_ok=True)
    yol = os.path.join(VERI_DIZIN, f"{coin}_{tf}.csv.gz")
    adim = TF_MS[tf]
    bit = simdi_ms() // adim * adim                      # su an acik olan mumun baslangici (dahil degil)
    bas = bit - gun * 86_400_000
    eski = pd.read_csv(yol) if os.path.exists(yol) else pd.DataFrame(columns=SUTUNLAR)
    parcalar = [eski]
    if eski.empty or eski["t"].min() > bas:
        ust = int(eski["t"].min()) if not eski.empty else bit
        parcalar.append(_indir(coin, tf, bas, ust))
    if not eski.empty and eski["t"].max() + adim < bit:
        parcalar.append(_indir(coin, tf, int(eski["t"].max()) + adim, bit))
    df = pd.concat([p for p in parcalar if not p.empty]).drop_duplicates("t").sort_values("t")
    df = df.astype({"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})
    df.to_csv(yol, index=False, compression="gzip")
    df = df[(df["t"] >= bas) & (df["t"] < bit)].reset_index(drop=True)
    bosluk = int((df["t"].diff() > adim).sum())
    print(f"  {coin} {tf}: {len(df)} mum, {ms_tarih(df['t'].iloc[0])} -> {ms_tarih(df['t'].iloc[-1])}"
          + (f", {bosluk} bosluk" if bosluk else ""))
    return df


if __name__ == "__main__":
    for c in sys.argv[1:] or ["BTC"]:
        mumlar(c)
