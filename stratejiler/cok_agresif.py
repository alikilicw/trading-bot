"""ÇOK AGRESİF - hızlı momentum avcısı.
5 dakikalık mum, geniş altcoin listesi, yüksek risk, sık işlem.
Giriş: trend + RSI + MACD aynı anda sağlandığında, hacim artışı ve 1 saatlik trend onayıyla.
Çıkış: ATR'ye göre stop, limit TP, trailing ve 4 saatlik zaman stopu."""
import pandas as pd

from core.parametre import Param
from core.strateji import hacim_artisi, skor, ust_egim, ust_trend, yeni_gecis

# Motor parametrelerinin bu stratejideki varsayilanlari (gerisi core/motor.py BotAyarlari'ndan).
# Gercek degerler veritabaninda; bunlar sadece strateji ilk kez kaydedilirken kullanilir.
VARSAYILANLAR = {
    "zaman_dilimi": "5m",
    "ust_zaman_dilimi": "1h",
    "risk_yuzde": 2.0,
    "sl_atr": 2.0, "min_sl_yuzde": 1.0, "maks_sl_yuzde": 3.0,
    "tp_atr": 4.0, "tp_limit": True,
    "trail_baslangic_atr": 2.0, "trail_mesafe_atr": 1.5,
    "maks_pozisyon": 5, "ayni_yon_maks": 3,
    "gunluk_zarar_limiti": 8.0,
    "zaman_stopu_mum": 48,           # 4 saat
    "bekleme_mum": 6,                # 30 dk
    "funding_esik": None,
}

# Bu stratejiden bot uretilirken onerilen bot ayarlari
BOT_VARSAYILANLARI = {"coinler": "top30_alt", "maks_kaldirac": 10}

# Stratejiye ozel parametreler (kategori: sinyal)
PARAMETRELER = {
    "ema_n": Param(50, 5, 300, 5, "Trend EMA periyodu (ana mum)"),
    "rsi_n": Param(14, 3, 50, 1, "RSI periyodu"),
    "rsi_long_alt": Param(50.0, 0, 100, 1, "LONG için RSI bu değerin üstünde olmalı"),
    "rsi_long_ust": Param(70.0, 0, 100, 1, "LONG için RSI bu değerin altında olmalı (aşırı alınmış değil)"),
    "rsi_short_alt": Param(30.0, 0, 100, 1, "SHORT için RSI bu değerin üstünde olmalı (aşırı satılmış değil)"),
    "rsi_short_ust": Param(50.0, 0, 100, 1, "SHORT için RSI bu değerin altında olmalı"),
    "hacim_son": Param(3, 1, 20, 1, "Hacim: son kaç mumun ortalaması"),
    "hacim_pencere": Param(20, 5, 200, 1, "Hacim: karşılaştırılan önceki mum sayısı"),
    "hacim_kat": Param(1.2, 0.0, 5.0, 0.1, "Hacim: ortalamanın en az kaç katı (0 = filtre kapalı)"),
    "ust_ema": Param(50, 5, 300, 5, "Üst zaman dilimi trend EMA periyodu"),
    "ust_filtre": Param("siki", aciklama="siki: fiyat EMA'nın doğru tarafında VE EMA eğimli | "
                        "gevsek: sadece güçlü ters trendde engelle | yok: filtre kapalı",
                        secenekler=["siki", "gevsek", "yok"]),
}


def sinyaller(df: pd.DataFrame, ust: pd.DataFrame, ayar) -> pd.DataFrame:
    """Her mum icin long/short sinyali (True/False). Mum kapanisinda bilinen veriyle hesaplanir."""
    p = ayar.p
    _, _, L, S = skor(df, ema_n=p["ema_n"], rsi_n=p["rsi_n"],
                      rsi_long=(p["rsi_long_alt"], p["rsi_long_ust"]),
                      rsi_short=(p["rsi_short_alt"], p["rsi_short_ust"]))
    long = yeni_gecis(L["trend"] & L["rsi"] & L["macd"])
    short = yeni_gecis(S["trend"] & S["rsi"] & S["macd"])
    if p["hacim_kat"] > 0:
        hacim = hacim_artisi(df, son=p["hacim_son"], pencere=p["hacim_pencere"], kat=p["hacim_kat"]).to_numpy()
        long, short = long & hacim, short & hacim
    tr, eg = ust_trend(df, ust, ayar, p["ust_ema"]), ust_egim(df, ust, ayar, p["ust_ema"])
    if p["ust_filtre"] == "siki":
        long, short = long & (tr > 0) & (eg > 0), short & (tr < 0) & (eg < 0)
    elif p["ust_filtre"] == "gevsek":
        long, short = long & ~((tr < 0) & (eg < 0)), short & ~((tr > 0) & (eg > 0))
    return pd.DataFrame({"long": long.to_numpy(), "short": (short & ~long).to_numpy()}, index=df.index)
