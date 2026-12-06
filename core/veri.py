"""Ortak yardimcilar: zaman, borsa baglantisi, tekrar deneme ve botun coin listesi (data/evren_<bot>.json)."""
import json
import os
import time
from datetime import datetime, timezone

import ccxt

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERI = os.path.join(KOK, "data")
TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
         "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "1d": 86_400_000}
GUN_MS = 86_400_000
STABIL = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "BUSD", "USDE", "USD1", "RLUSD", "BFUSD", "XUSD", "PYUSD"}
SUTUNLAR = ["t", "o", "h", "l", "c", "v"]


# ---------------- zaman yardimcilari ----------------
def ms_tarih(ms, saat: bool = True) -> str:
    fmt = "%Y-%m-%d %H:%M" if saat else "%Y-%m-%d"
    return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime(fmt)


def simdi_ms() -> int:
    return int(time.time() * 1000)


# ---------------- borsa ----------------
def acik_borsa():
    """Herkese acik gercek Binance piyasa verisi (API anahtari gerekmez)."""
    ex = ccxt.binanceusdm({"enableRateLimit": True})
    ex.rateLimit = 250   # istekler arasi en az 250 ms: Binance agirlik limitine takilmamak icin
    return ex


def tekrar(fn, *a, **k):
    """Gecici ag hatalarinda bekleyip tekrar dener."""
    for deneme in range(5):
        try:
            return fn(*a, **k)
        except (ccxt.NetworkError, ccxt.ExchangeNotAvailable) as e:
            bekle = 2 ** deneme * 2
            print(f"  Baglanti hatasi, {bekle} sn sonra tekrar deneniyor: {str(e)[:120]}")
            time.sleep(bekle)
    return fn(*a, **k)


# ---------------- coin listesi ----------------
def _uygun_mu(m) -> bool:
    info = m.get("info") or {}
    return (m.get("swap") and m.get("linear") and m.get("quote") == "USDT" and m.get("settle") == "USDT"
            and m.get("active", True) and info.get("contractType") == "PERPETUAL"
            and info.get("underlyingType", "COIN") == "COIN" and m.get("base") not in STABIL)


def evren(ex, tanim, bot_adi: str) -> list:
    """Botun coin listesi. tanim: ["BTC","ETH"] gibi liste, ya da "top20" / "top30_alt" (BTC/ETH haric).
    Ilk seferde hacme gore belirlenir ve data/evren_<bot>.json dosyasina SABITLENIR: bot her acilista
    ayni coinlerle calisir. Listeyi yenilemek icin o dosyayi sil."""
    yol = os.path.join(VERI, f"evren_{bot_adi}.json")
    if os.path.exists(yol):
        with open(yol) as f:
            kayit = json.load(f)
        if isinstance(kayit, list):                 # eski format: sadece liste
            return kayit
        if kayit.get("tanim") == tanim:
            return kayit["liste"]
        print(f"  {bot_adi}: coin tanimi degismis ({kayit.get('tanim')} -> {tanim}), liste yeniden belirleniyor")
    tekrar(ex.load_markets)
    if isinstance(tanim, (list, tuple)):
        liste = [f"{c}/USDT:USDT" for c in tanim if f"{c}/USDT:USDT" in ex.markets]
    else:
        n = int(str(tanim)[3:].split("_")[0])
        uygun = [s for s, m in ex.markets.items() if _uygun_mu(m)]
        if str(tanim).endswith("_alt"):
            uygun = [s for s in uygun if ex.markets[s]["base"] not in ("BTC", "ETH")]
        tick = tekrar(ex.fetch_tickers, uygun)
        uygun.sort(key=lambda s: float((tick.get(s) or {}).get("quoteVolume") or 0), reverse=True)
        liste = uygun[:n]
    os.makedirs(VERI, exist_ok=True)
    with open(yol, "w") as f:
        json.dump({"tanim": tanim if isinstance(tanim, str) else list(tanim), "liste": liste}, f, indent=1)
    print(f"  {bot_adi} coin listesi belirlendi ve sabitlendi ({len(liste)} coin): {yol}")
    return liste
