"""Arastirma icin mum verisi: sadece standart veri setinden (arastirma/veriseti.py) okur, hicbir zaman indirmez.
Coinler ve tarih araligi veriseti.py'de sabittir; yoksa: python arastirma/veriseti.py olustur"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.veri import GUN_MS  # noqa: E402
from arastirma.veriseti import BIT_MS, COINLER, KOK, yukle  # noqa: E402,F401


def mumlar(coin: str, tf: str = "15m", gun: int = None):
    """Veri setinin son `gun` gunu (None = tum aralik), kapanmis mumlar: t, o, h, l, c, v."""
    df = yukle(coin, tf)
    if gun:
        df = df[df["t"] >= BIT_MS - gun * GUN_MS].reset_index(drop=True)
    return df


if __name__ == "__main__":
    for c in sys.argv[1:] or ["BTC"]:
        d = mumlar(c, "15m")
        print(c, len(d), "mum (15m)")
