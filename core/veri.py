"""Ortak yardimcilar: zaman, borsa baglantisi, tekrar deneme, coin listesi yardimcilari."""
import os
import re
import threading
import time
from datetime import datetime, timezone

import ccxt

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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


def sembol(coin: str) -> str:
    """BTC -> BTC/USDT:USDT"""
    return f"{coin}/USDT:USDT"


def coin(sembol_: str) -> str:
    """BTC/USDT:USDT -> BTC"""
    return sembol_.split("/")[0]


_COIN_ONBELLEK: dict = {}          # kaynak -> (zaman, liste)
_coin_kilit = threading.Lock()
COIN_ONBELLEK_SN = 300
TOP_KALIBI = re.compile(r"top(\d{1,3})(_alt)?")


def coin_listesi(yenile: bool = False, kaynak: str = "demo") -> list:
    """USDT perpetual coinler, GERCEK piyasanin 24s hacmine gore sirali. kaynak='demo': sadece demo borsada
    islem gorebilenler, 'gercek': hepsi. Doner: [{"coin", "hacim" (USDT), "fiyat", "degisim" (%)}].
    5 dk onbellek (tickers istegi ~10 sn surebilir). API anahtari gerekmez."""
    with _coin_kilit:
        o = _COIN_ONBELLEK.get(kaynak)
        if not yenile and o and time.time() - o[0] < COIN_ONBELLEK_SN:
            return o[1]
        ex = acik_borsa()
        tekrar(ex.load_markets)
        uygun = [s for s, mk in ex.markets.items() if _uygun_mu(mk)]
        if kaynak == "demo":
            demo = ccxt.binanceusdm({"enableRateLimit": True})
            demo.enable_demo_trading(True)
            tekrar(demo.load_markets)
            demoda = {mk["base"] for mk in demo.markets.values() if _uygun_mu(mk)}
            uygun = [s for s in uygun if ex.markets[s]["base"] in demoda]
        tick = tekrar(ex.fetch_tickers, uygun)
        liste = []
        for s in uygun:
            t = tick.get(s) or {}
            liste.append({"coin": ex.markets[s]["base"], "hacim": float(t.get("quoteVolume") or 0),
                          "fiyat": t.get("last"), "degisim": t.get("percentage")})
        liste.sort(key=lambda x: x["hacim"], reverse=True)
        _COIN_ONBELLEK[kaynak] = (time.time(), liste)
        return liste


def top_coinler(tanim: str, kaynak: str = "demo") -> list:
    """'top20' -> hacme gore ilk 20; 'top30_alt' -> BTC/ETH haric ilk 30. Doner: ["BTC", "ETH", ...]."""
    m = TOP_KALIBI.fullmatch(str(tanim).strip().lower())
    if not m:
        raise ValueError("tanim 'top20' ya da 'top30_alt' gibi olmali")
    n, alt = int(m.group(1)), bool(m.group(2))
    return [x["coin"] for x in coin_listesi(kaynak=kaynak) if not (alt and x["coin"] in ("BTC", "ETH"))][:n]
