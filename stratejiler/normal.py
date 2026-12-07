"""NORMAL - trend yönünde seçici girişler.
30 dakikalık mum, ilk 10 coin, sinyallerin hepsi + 4 saatlik EMA200 trendi + funding filtresi."""
import pandas as pd

from core.parametre import Param
from core.strateji import skor, ust_trend, yeni_gecis

# Motor parametrelerinin bu stratejideki varsayilanlari (gerisi core/motor.py BotAyarlari'ndan).
# Gercek degerler veritabaninda; bunlar sadece strateji ilk kez kaydedilirken kullanilir.
VARSAYILANLAR = {
    "zaman_dilimi": "30m",
    "ust_zaman_dilimi": "4h",
    "funding_esik": 0.05,            # funding > %0.05 iken LONG, < -%0.05 iken SHORT acma
    "risk_yuzde": 1.0,
    "sl_atr": 2.0, "min_sl_yuzde": 0.8, "maks_sl_yuzde": 5.0,
    "tp_atr": 4.0,
    "trail_baslangic_atr": 2.0, "trail_mesafe_atr": 1.5,
    "maks_pozisyon": 3, "ayni_yon_maks": 2,
    "gunluk_zarar_limiti": 4.0,
    "zaman_stopu_mum": 32,           # 16 saat
    "bekleme_mum": 2,
}

# Bu stratejiden bot uretilirken onerilen bot ayarlari
BOT_VARSAYILANLARI = {"coinler": "top10", "maks_kaldirac": 5}

PARAMETRELER = {
    "min_skor": Param(4, 1, 4, 1, "4 sinyalden en az kaç tanesi"),
    "ema_n": Param(50, 5, 300, 5, "Trend EMA periyodu (ana mum)"),
    "hacim_kat": Param(1.5, 0.5, 5.0, 0.1, "Hacim sinyali: son mum, önceki 20 mum ortalamasının kaç katı"),
    "ust_ema": Param(200, 10, 400, 10, "Üst zaman dilimi trend EMA periyodu"),
}


def sinyaller(df: pd.DataFrame, ust: pd.DataFrame, ayar) -> pd.DataFrame:
    p = ayar.p
    ls, ss, L, S = skor(df, ema_n=p["ema_n"], hacim_kat=p["hacim_kat"])
    tr = ust_trend(df, ust, ayar, p["ust_ema"])
    long = yeni_gecis(ls >= p["min_skor"]) & (tr > 0)
    short = yeni_gecis(ss >= p["min_skor"]) & (tr < 0)
    return pd.DataFrame({"long": long.to_numpy(), "short": (short & ~long).to_numpy()}, index=df.index)
