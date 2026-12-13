"""Standart veri seti: sabit coin listesi, sabit tarih araligi, 1 dakikalik mumlar (gercek Binance USDT-M).

Arastirmalar sadece bu veri setini okur, kendileri veri indirmez. Ust zaman dilimleri (5m, 15m, 1h, 4h...)
1m mumlardan uretilir, ayrica saklanmaz. Veri `arastirma/veri_seti/` klasorunde durur (git'e girmez).

Kullanim:
    python arastirma/veriseti.py olustur     # eksik coinleri indirir/tamamlar, keser, dogrular, bilgi.json yazar (tek indiren yer)
    python arastirma/veriseti.py dogrula     # dosyalari kontrol eder
    python arastirma/veriseti.py bilgi       # ozet
    python arastirma/veriseti.py fonlama     # funding orani gecmisini indirir (<COIN>_funding.csv.gz)

Kodda:
    from arastirma.veriseti import yukle, COINLER
    df = yukle("BTC", "15m")                       # tum aralik
    df = yukle("ETH", "1h", bas="2025-12-01")      # bir tarihten sonrasi
    f = fonlama("BTC")                             # funding: t (ms), oran (long oder, short alir)
"""
import json
import os
import sys
from datetime import datetime, timezone
from functools import lru_cache

import numpy as np
import pandas as pd

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KOK)
from core.veri import SUTUNLAR, TF_MS, acik_borsa, ms_tarih, sembol, tekrar  # noqa: E402

DIZIN = os.path.join(KOK, "arastirma", "veri_seti")
BILGI = os.path.join(DIZIN, "bilgi.json")
COINLER = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "LINK", "AVAX", "SUI",
           "LTC", "DOT", "TRX", "BCH", "NEAR"]
BASLANGIC = "2023-12-01"      # dahil, 00:00 UTC
BITIS = "2026-12-01"          # haric, 00:00 UTC (son mum 2026-11-30 23:59)
ADIM = TF_MS["1m"]


def tarih_ms(tarih: str) -> int:
    return int(datetime.strptime(tarih, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


BAS_MS, BIT_MS = tarih_ms(BASLANGIC), tarih_ms(BITIS)
BEKLENEN = (BIT_MS - BAS_MS) // ADIM


def _yol(coin: str) -> str:
    return os.path.join(DIZIN, f"{coin}_1m.csv.gz")


# ---------------- okuma (arastirmalar bunu kullanir) ----------------
@lru_cache(maxsize=None)
def _ham(coin: str) -> pd.DataFrame:
    yol = _yol(coin)
    if not os.path.exists(yol):
        raise FileNotFoundError(f"{coin} veri setinde yok ({yol}). Coinler: {', '.join(COINLER)}. "
                                "Veri seti hic olusturulmadiysa: python arastirma/veriseti.py olustur")
    return pd.read_csv(yol, dtype={"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})


def yeniden_ornekle(m1: pd.DataFrame, tf: str) -> pd.DataFrame:
    """1m mumlardan ust zaman dilimi. Sadece tum dakikalari olan (tam) mumlar dondurulur."""
    adim = TF_MS[tf]
    if adim == ADIM:
        return m1.reset_index(drop=True)
    g = m1.groupby(m1["t"] // adim * adim, sort=True)
    df = pd.DataFrame({"o": g["o"].first(), "h": g["h"].max(), "l": g["l"].min(),
                       "c": g["c"].last(), "v": g["v"].sum(), "n": g["t"].size()})
    df = df[df["n"] == adim // ADIM].drop(columns="n")
    df.index.name = "t"
    return df.reset_index()[SUTUNLAR]


def yukle(coin: str, tf: str = "1m", bas: str = None, bit: str = None) -> pd.DataFrame:
    """Veri setinden kapanmis mumlar (sutunlar t, o, h, l, c, v). bas dahil, bit haric ('YYYY-AA-GG', UTC).
    Hicbir zaman veri indirmez."""
    if tf not in TF_MS:
        raise ValueError(f"Bilinmeyen zaman dilimi: {tf}")
    m1 = _ham(coin)
    if bas or bit:
        b = tarih_ms(bas) if bas else BAS_MS
        s = tarih_ms(bit) if bit else BIT_MS
        m1 = m1[(m1["t"] >= b) & (m1["t"] < s)]
    return yeniden_ornekle(m1, tf).copy()


def fonlama(coin: str) -> pd.DataFrame:
    """Funding gecmisi (t ms, oran). Pozitif oran: long pozisyon oder, short alir. Hicbir zaman indirmez."""
    yol = _fyol(coin)
    if not os.path.exists(yol):
        raise FileNotFoundError(f"{coin} funding verisi yok ({yol}). Olusturmak icin: python arastirma/veriseti.py fonlama")
    return pd.read_csv(yol, dtype={"t": "int64", "oran": float})


def _fyol(coin: str) -> str:
    return os.path.join(DIZIN, f"{coin}_funding.csv.gz")


# ---------------- olusturma ve dogrulama (tek indiren yer) ----------------
def _indir(coin: str, bas_ms: int, bit_ms: int) -> pd.DataFrame:
    ex, satirlar, t = acik_borsa(), [], bas_ms
    while t < bit_ms:
        parca = tekrar(ex.fetch_ohlcv, sembol(coin), "1m", since=t, limit=1500)
        if not parca:
            break
        satirlar += parca
        t = parca[-1][0] + ADIM
        if len(parca) < 2:
            break
    df = pd.DataFrame(satirlar, columns=SUTUNLAR)
    return df[(df["t"] >= bas_ms) & (df["t"] < bit_ms)]


def dosya_kontrol(df: pd.DataFrame) -> list:
    """Hata listesi (bos = gecerli)."""
    h = []
    if len(df) != BEKLENEN:
        h.append(f"{len(df)} mum, beklenen {BEKLENEN}")
    if len(df):
        t = df["t"].to_numpy()
        if t[0] != BAS_MS or t[-1] != BIT_MS - ADIM:
            h.append(f"aralik {ms_tarih(t[0])} -> {ms_tarih(t[-1])}")
        fark = np.diff(t)
        if (fark != ADIM).any():
            h.append(f"{int((fark > ADIM).sum())} bosluk, {int((fark < ADIM).sum())} tekrar/sira hatasi")
    if df[SUTUNLAR].isna().any().any():
        h.append("bos deger var")
    if (df["h"] < df[["o", "c"]].max(axis=1)).any() or (df["l"] > df[["o", "c"]].min(axis=1)).any():
        h.append("h/l, o/c ile tutarsiz")
    if (df[["o", "h", "l", "c"]] <= 0).any().any() or (df["v"] < 0).any():
        h.append("sifir/negatif deger")
    return h


def olustur(coinler=COINLER, kaynak_dizinler=()):
    """Eksik coinleri hazirlar. kaynak_dizinler: varsa once oradaki <COIN>_1m.csv.gz kullanilir (tekrar indirmemek icin),
    sadece eksik kalan kisim indirilir. Gecerli dosyasi olan coine dokunulmaz."""
    os.makedirs(DIZIN, exist_ok=True)
    for coin in coinler:
        if os.path.exists(_yol(coin)) and not dosya_kontrol(pd.read_csv(_yol(coin))):
            print(f"  {coin}: hazir")
            continue
        parcalar = [pd.read_csv(os.path.join(d, f"{coin}_1m.csv.gz")) for d in kaynak_dizinler
                    if os.path.exists(os.path.join(d, f"{coin}_1m.csv.gz"))]
        df = pd.concat(parcalar) if parcalar else pd.DataFrame(columns=SUTUNLAR)
        df = df[(df["t"] >= BAS_MS) & (df["t"] < BIT_MS)]
        var = set(df["t"].astype("int64"))
        eksik = sorted(set(range(BAS_MS, BIT_MS, ADIM)) - var)
        # eksik dakikalari ardisik araliklar halinde indir
        araliklar, i = [], 0
        while i < len(eksik):
            j = i
            while j + 1 < len(eksik) and eksik[j + 1] == eksik[j] + ADIM:
                j += 1
            araliklar.append((eksik[i], eksik[j] + ADIM))
            i = j + 1
        for b, s in araliklar:
            print(f"  {coin}: indiriliyor {ms_tarih(b)} -> {ms_tarih(s)} ({(s - b) // ADIM} mum)")
            df = pd.concat([df, _indir(coin, b, s)])
        df = (df.astype({"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})
              .drop_duplicates("t").sort_values("t").reset_index(drop=True))
        hatalar = dosya_kontrol(df)
        if hatalar:
            print(f"  {coin}: GECERSIZ, yazilmadi: {'; '.join(hatalar)}")
            continue
        gecici = _yol(coin) + ".tmp"
        df.to_csv(gecici, index=False, compression="gzip")
        os.replace(gecici, _yol(coin))
        print(f"  {coin}: yazildi ({len(df)} mum)")
    bilgi_yaz()


def fonlama_olustur(coinler=COINLER):
    """Funding gecmisi, veri seti araligi icinde. Aralik sabit oldugu icin var olan dosya yeniden indirilmez."""
    os.makedirs(DIZIN, exist_ok=True)
    ex = acik_borsa()
    for coin in coinler:
        if os.path.exists(_fyol(coin)):
            print(f"  {coin}: funding hazir")
            continue
        satir, t = [], BAS_MS
        while t < BIT_MS:
            parca = tekrar(ex.fetch_funding_rate_history, sembol(coin), since=t, limit=1000)
            if not parca:
                break
            satir += [(int(x["timestamp"]), float(x["fundingRate"])) for x in parca]
            t = int(parca[-1]["timestamp"]) + 1
            if len(parca) < 2:
                break
        df = (pd.DataFrame(satir, columns=["t", "oran"]).drop_duplicates("t").sort_values("t"))
        df = df[(df["t"] >= BAS_MS) & (df["t"] < BIT_MS)].reset_index(drop=True)
        aralik = df["t"].diff().dropna() / 3_600_000
        print(f"  {coin}: {len(df)} funding, {ms_tarih(df['t'].iloc[0])} -> {ms_tarih(df['t'].iloc[-1])}, "
              f"aralik (saat) {sorted(aralik.round(1).unique().tolist())[:6]}, en uzun {aralik.max():.1f}")
        gecici = _fyol(coin) + ".tmp"
        df.to_csv(gecici, index=False, compression="gzip")
        os.replace(gecici, _fyol(coin))
    bilgi_yaz()


def bilgi_yaz():
    dosyalar = {}
    for coin in COINLER:
        if os.path.exists(_yol(coin)):
            dosyalar[coin] = {"dosya": os.path.basename(_yol(coin)), "boyut": os.path.getsize(_yol(coin))}
            if os.path.exists(_fyol(coin)):
                dosyalar[coin]["funding"] = os.path.basename(_fyol(coin))
    bilgi = {"kaynak": "Binance USDT-M perpetual (gercek, fapi), 1m kline", "baslangic": BASLANGIC + " 00:00 UTC (dahil)",
             "bitis": BITIS + " 00:00 UTC (haric)", "mum_sayisi": BEKLENEN, "sutunlar": SUTUNLAR,
             "hacim": "coin cinsinden (base asset)", "coinler": dosyalar,
             "olusturma": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    with open(BILGI, "w", encoding="utf-8") as f:
        json.dump(bilgi, f, ensure_ascii=False, indent=2)


def dogrula() -> bool:
    tamam = True
    for coin in COINLER:
        if not os.path.exists(_yol(coin)):
            print(f"  {coin}: YOK")
            tamam = False
            continue
        h = dosya_kontrol(pd.read_csv(_yol(coin)))
        print(f"  {coin}: {'tamam' if not h else 'HATA: ' + '; '.join(h)}")
        tamam = tamam and not h
    return tamam


if __name__ == "__main__":
    komut = sys.argv[1] if len(sys.argv) > 1 else "bilgi"
    if komut == "olustur":
        olustur()
        sys.exit(0 if dogrula() else 1)
    elif komut == "fonlama":
        fonlama_olustur()
    elif komut == "dogrula":
        sys.exit(0 if dogrula() else 1)
    else:
        print(f"Aralik: {BASLANGIC} -> {BITIS} (haric), {BEKLENEN} mum/coin, dizin: {DIZIN}")
        for coin in COINLER:
            print(f"  {coin}: {'var' if os.path.exists(_yol(coin)) else 'yok'}")
