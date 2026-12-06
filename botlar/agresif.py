"""AGRESİF - momentum / kırılım.
15 dakikalık mum, ilk 20 coin, trend şart, orta mesafeli hedefler.
Giriş: 4 sinyalden (trend, RSI, MACD, hacim) en az min_skor tanesi yeni sağlandığında, trend sinyali ve
4 saatlik trend onayıyla."""
import pandas as pd

from core.motor import BotAyarlari
from core.parametre import Param
from core.strateji import skor, ust_trend, yeni_gecis

AKTIF = True

AYARLAR = BotAyarlari(
    zaman_dilimi="15m",
    ust_zaman_dilimi="4h",
    coinler="top20",
    risk_yuzde=1.5,
    maks_kaldirac=7,
    sl_atr=1.5, min_sl_yuzde=0.7, maks_sl_yuzde=4.0,
    tp_atr=3.0,
    trail_baslangic_atr=1.5, trail_mesafe_atr=1.0,
    maks_pozisyon=4, ayni_yon_maks=3,
    gunluk_zarar_limiti=6.0,
    zaman_stopu_mum=24,           # 6 saat
    bekleme_mum=2,
    funding_esik=None,
    backtest_baslangic="2026-06-01", backtest_bitis="2026-11-30",
)

PARAMETRELER = {
    "min_skor": Param(3, 1, 4, 1, "4 sinyalden (trend, RSI, MACD, hacim) en az kaç tanesi"),
    "ema_n": Param(50, 5, 300, 5, "Trend EMA periyodu (ana mum)"),
    "hacim_kat": Param(1.5, 0.5, 5.0, 0.1, "Hacim sinyali: son mum, önceki 20 mum ortalamasının kaç katı"),
    "ust_ema": Param(50, 5, 300, 5, "Üst zaman dilimi trend EMA periyodu"),
}


def sinyaller(df: pd.DataFrame, ust: pd.DataFrame, ayar: BotAyarlari) -> pd.DataFrame:
    p = ayar.p
    ls, ss, L, S = skor(df, ema_n=p["ema_n"], hacim_kat=p["hacim_kat"])
    tr = ust_trend(df, ust, ayar, p["ust_ema"])
    long = yeni_gecis((ls >= p["min_skor"]) & L["trend"]) & (tr > 0)
    short = yeni_gecis((ss >= p["min_skor"]) & S["trend"]) & (tr < 0)
    return pd.DataFrame({"long": long.to_numpy(), "short": (short & ~long).to_numpy()}, index=df.index)
