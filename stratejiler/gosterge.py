"""GÖSTERGE - klasik teknik göstergelerle giriş; her filtre ayrı açılıp kapanır.
Farklı tarzlar (seçici, agresif, hızlı...) bu stratejiden üretilen botların ayarlarıyla elde edilir.
Giriş tetiği:
- EMA kesişimi açıksa (kesisim_hizli ve kesisim_yavas > 0): kesişim mumunda, açık filtrelerin hepsi sağlanıyorsa.
- Kapalıysa: açık filtrelerin (trend, RSI, MACD) hepsinin birlikte sağlandığı ilk mumda.
Hacim ve üst zaman dilimi filtresi tetiği değiştirmez, sadece onaylar.
Hızlı kullanım örneği: 1m mum, kesişim 5/13, diğer filtreler kapalı, ust_filtre=yok."""
import pandas as pd

from core.gostergeler import ema, macd, rsi
from core.parametre import Param
from core.strateji import hacim_artisi, ust_egim, ust_trend, yeni_gecis

# Motor parametrelerinin bu stratejideki varsayilanlari (gerisi core/motor.py BotAyarlari'ndan).
# Gercek degerler veritabaninda; bunlar sadece strateji ilk kez kaydedilirken kullanilir.
VARSAYILANLAR = {
    "zaman_dilimi": "15m",
    "ust_zaman_dilimi": "4h",
    "risk_yuzde": 1.5,
    "sl_atr": 1.5, "min_sl_yuzde": 0.7, "maks_sl_yuzde": 4.0,
    "tp_atr": 3.0,
    "trail_baslangic_atr": 1.5, "trail_mesafe_atr": 1.0,
    "maks_pozisyon": 4, "ayni_yon_maks": 3,
    "gunluk_zarar_limiti": 6.0,
    "zaman_stopu_mum": 24,           # 6 saat
    "bekleme_mum": 2,
    "funding_esik": None,
}

# Bu stratejiden bot uretilirken onerilen bot ayarlari
BOT_VARSAYILANLARI = {"coinler": "top20", "maks_kaldirac": 7}

# Stratejiye ozel parametreler (kategori: sinyal). 0 / kapali = o filtre kullanilmaz.
PARAMETRELER = {
    "trend_ema": Param(50, 0, 300, 5, "Trend: fiyat bu EMA'nın doğru tarafında olmalı (0 = kapalı)"),
    "rsi_filtre": Param(True, aciklama="RSI(14) bandı: LONG için rsi_alt-rsi_ust arası, SHORT için aynası "
                        "(50-70 → 30-50)"),
    "rsi_alt": Param(50.0, 0, 100, 1, "LONG için RSI alt sınırı"),
    "rsi_ust": Param(70.0, 0, 100, 1, "LONG için RSI üst sınırı (aşırı alınmış değil)"),
    "macd_filtre": Param(True, aciklama="MACD histogramı yön tarafında olmalı (LONG > 0, SHORT < 0)"),
    "hacim_kat": Param(1.2, 0.0, 5.0, 0.1, "Hacim onayı: son 3 mum ortalaması, önceki 20 mumun bu katı "
                       "(0 = kapalı)"),
    "kesisim_hizli": Param(0, 0, 200, 1, "EMA kesişimi tetiği: hızlı EMA (0 = kapalı)"),
    "kesisim_yavas": Param(0, 0, 400, 1, "EMA kesişimi tetiği: yavaş EMA, hızlıdan büyük olmalı (0 = kapalı)"),
    "ust_ema": Param(50, 5, 300, 5, "Üst zaman dilimi trend EMA periyodu"),
    "ust_filtre": Param("siki", aciklama="siki: üst TF'de fiyat EMA'nın doğru tarafında VE EMA eğimli | "
                        "gevsek: sadece güçlü ters trendde engelle | yok: filtre kapalı",
                        secenekler=["siki", "gevsek", "yok"]),
}


def sinyaller(df: pd.DataFrame, ust: pd.DataFrame, ayar) -> pd.DataFrame:
    """Her mum icin long/short sinyali (True/False). Mum kapanisinda bilinen veriyle hesaplanir."""
    p = ayar.p
    c = df["c"]
    dogru = pd.Series(True, index=df.index)
    L, S = dogru.copy(), dogru.copy()          # acik filtrelerin hepsi (durum)

    if p["trend_ema"] > 0:
        e = ema(c, p["trend_ema"])
        L, S = L & (c > e), S & (c < e)
    if p["rsi_filtre"]:
        r = rsi(c, 14)
        L = L & (r > p["rsi_alt"]) & (r < p["rsi_ust"])
        S = S & (r > 100 - p["rsi_ust"]) & (r < 100 - p["rsi_alt"])
    if p["macd_filtre"]:
        _, _, hist = macd(c)
        L, S = L & (hist > 0), S & (hist < 0)

    h, y = p["kesisim_hizli"], p["kesisim_yavas"]
    if h > 0 and y > h:
        fark = ema(c, h) - ema(c, y)
        onceki = fark.shift(1)
        long = (fark > 0) & (onceki <= 0) & L
        short = (fark < 0) & (onceki >= 0) & S
    else:
        long, short = yeni_gecis(L), yeni_gecis(S)
    long, short = long.fillna(False).to_numpy(dtype=bool), short.fillna(False).to_numpy(dtype=bool)

    if p["hacim_kat"] > 0:
        hacim = hacim_artisi(df, son=3, pencere=20, kat=p["hacim_kat"]).to_numpy()
        long, short = long & hacim, short & hacim

    if p["ust_filtre"] != "yok":
        tr, eg = ust_trend(df, ust, ayar, p["ust_ema"]), ust_egim(df, ust, ayar, p["ust_ema"])
        if p["ust_filtre"] == "siki":
            long, short = long & (tr > 0) & (eg > 0), short & (tr < 0) & (eg < 0)
        else:
            long, short = long & ~((tr < 0) & (eg < 0)), short & ~((tr > 0) & (eg > 0))

    return pd.DataFrame({"long": long, "short": short & ~long}, index=df.index)
