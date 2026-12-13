"""KIRILIM - hızlı al-çık için kırılım girişi (aile taraması: arastirma/aile_tarama.py, kırılım ailesi).
Tetik (mum kapanışında):
- momentum_mum: gövdesi govde_atr × ATR'den büyük, ucuna yakın kapanan mum (LONG yeşil ve tepeye yakın, SHORT aynası).
- donchian: kapanış önceki donchian_n mumun en yükseğinin üstüne çıktı (LONG) / en düşüğünün altına indi (SHORT).
Filtre: adx_maks > 0 ise ADX(14) bunun altındayken (yatay piyasadan çıkış) girilir.
Önerilen çıkış (bot JSON'u): SL %1, TP %1.5, en fazla 4 mum (15m = 60 dk).
Not: araştırmada (2023-12 → 2025-12, 15 coin) bu aile taker maliyetle başa baş bile değildi (işlem başı ≈ −%0.08)."""
import pandas as pd

from core.gostergeler import adx, atr
from core.parametre import Param

VARSAYILANLAR = {
    "zaman_dilimi": "15m",
    "ust_zaman_dilimi": "1h",
    "risk_yuzde": 1.0,
    "sl_atr": 1.0, "min_sl_yuzde": 1.0, "maks_sl_yuzde": 1.0,     # stop her zaman %1 -> tp_atr = TP yüzdesi
    "tp_atr": 1.5,
    "trail_baslangic_atr": 20.0, "trail_mesafe_atr": 1.0,          # pratikte trailing yok
    "maks_pozisyon": 5, "ayni_yon_maks": 4,
    "zaman_stopu_mum": 4,
    "bekleme_mum": 4,
    "funding_esik": None,
}

BOT_VARSAYILANLARI = {"coinler": "top20", "maks_kaldirac": 5}

PARAMETRELER = {
    "tetik": Param("momentum_mum", aciklama="momentum_mum: güçlü tek mum | donchian: N mumluk kanal kırılımı",
                   secenekler=["momentum_mum", "donchian"]),
    "govde_atr": Param(1.5, 0.1, 10.0, 0.1, "momentum_mum: gövde en az bu kadar ATR(14) (önceki mumun ATR'si)"),
    "kapanis_ucu": Param(0.75, 0.5, 1.0, 0.05, "momentum_mum: LONG'da kapanış mum aralığının en az bu oranında "
                         "(0.75 = üst çeyrek), SHORT'ta aynası"),
    "donchian_n": Param(20, 2, 500, 1, "donchian: kanal uzunluğu (mum)"),
    "adx_maks": Param(20.0, 0.0, 100.0, 1.0, "ADX(14) bunun altındayken gir (yataydan çıkış). 0 = kapalı"),
}


def sinyaller(df: pd.DataFrame, ust: pd.DataFrame, ayar) -> pd.DataFrame:
    p = ayar.p
    o, h, l, c = df["o"], df["h"], df["l"], df["c"]
    if p["tetik"] == "donchian":
        n = int(p["donchian_n"])
        ust_k, alt_k = h.shift().rolling(n).max(), l.shift().rolling(n).min()
        long = (c > ust_k) & (c.shift() <= ust_k.shift())
        short = (c < alt_k) & (c.shift() >= alt_k.shift())
    else:
        govde = c - o
        aralik = (h - l).where(h > l)
        konum = (c - l) / aralik
        guclu = govde.abs() > p["govde_atr"] * atr(df, 14).shift()
        long = guclu & (govde > 0) & (konum > p["kapanis_ucu"])
        short = guclu & (govde < 0) & (konum < 1 - p["kapanis_ucu"])
    if p["adx_maks"] > 0:
        yatay = adx(df, 14) < p["adx_maks"]
        long, short = long & yatay, short & yatay
    long, short = long.fillna(False).astype(bool), short.fillna(False).astype(bool)
    return pd.DataFrame({"long": long.to_numpy(), "short": (short & ~long).to_numpy()}, index=df.index)
