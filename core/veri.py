"""Binance USDT-M futures verisi: mumlar (OHLCV), funding oranlari ve coin listesi.
Veri bir kez indirilir, data/ klasorunde saklanir; sonraki calistirmalarda sadece eksik kisim indirilir."""
import json
import os
import time
from datetime import datetime, timezone

import ccxt
import pandas as pd

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERI = os.path.join(KOK, "data")
TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
         "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "1d": 86_400_000}
GUN_MS = 86_400_000
STABIL = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "BUSD", "USDE", "USD1", "RLUSD", "BFUSD", "XUSD", "PYUSD"}
SUTUNLAR = ["t", "o", "h", "l", "c", "v"]
_BELLEK = {}   # ayni calisma icinde tekrar tekrar diskten okumamak icin (tarama, rastgele kiyas)


# ---------------- zaman yardimcilari ----------------
def tarih_ms(s: str) -> int:
    """'2026-06-01' -> o gunun basi (UTC), ms."""
    return int(datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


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


def _dosya(sembol: str) -> str:
    return sembol.split(":")[0].replace("/", "")


def _oku_kapsam(yol):
    if os.path.exists(yol):
        with open(yol) as f:
            return json.load(f)
    return None


def _yaz_kapsam(yol, k0, k1):
    with open(yol, "w") as f:
        json.dump([int(k0), int(k1)], f)


def _eksikler(kapsam, bas, son, adim):
    if kapsam is None:
        return [(bas, son)]
    out = []
    if bas < kapsam[0]:
        out.append((bas, kapsam[0] - adim))
    if son > kapsam[1]:
        out.append((kapsam[1] + adim, son))
    return [(a, b) for a, b in out if a <= b]


# ---------------- mumlar ----------------
def _indir_mum(ex, sembol, tf, bas, son):
    tf_ms, out, since = TF_MS[tf], [], bas
    while since <= son:
        parca = tekrar(ex.fetch_ohlcv, sembol, tf, since=since, limit=1000)
        parca = [r for r in (parca or []) if r[0] <= son]
        if not parca:
            break
        out.extend(parca)
        yeni = parca[-1][0] + tf_ms
        if yeni <= since:
            break
        since = yeni
    return out


def mumlar(ex, sembol: str, tf: str, bas: int, son: int, sessiz: bool = False) -> pd.DataFrame:
    """[bas, son] araligindaki KAPANMIS mumlar. t = mum acilis zamani (ms, UTC)."""
    tf_ms = TF_MS[tf]
    son = min(son, (simdi_ms() // tf_ms - 1) * tf_ms)   # henuz kapanmamis mum alinmaz
    anahtar = ("mum", sembol, tf, bas, son)
    if anahtar in _BELLEK:
        return _BELLEK[anahtar]
    klasor = os.path.join(VERI, "mum")
    os.makedirs(klasor, exist_ok=True)
    yol = os.path.join(klasor, f"{_dosya(sembol)}_{tf}.csv")
    kapsam_yol = yol + ".kapsam.json"
    df = pd.read_csv(yol) if os.path.exists(yol) else None
    kapsam = _oku_kapsam(kapsam_yol)
    eksik = _eksikler(kapsam, bas, son, tf_ms)
    if eksik:
        if not sessiz:
            print(f"  indiriliyor: {sembol.split('/')[0]:<10} {tf}")
        yeni = []
        for a, b in eksik:
            yeni += _indir_mum(ex, sembol, tf, a, b)
        if yeni:
            ydf = pd.DataFrame(yeni, columns=SUTUNLAR)
            df = ydf if df is None or df.empty else pd.concat([df, ydf], ignore_index=True)
        if df is not None and not df.empty:
            df = df.drop_duplicates("t").sort_values("t").reset_index(drop=True)
            df.to_csv(yol, index=False)
        k0 = bas if kapsam is None else min(bas, kapsam[0])
        k1 = son if kapsam is None else max(son, kapsam[1])
        _yaz_kapsam(kapsam_yol, k0, k1)
    if df is None or df.empty:
        return pd.DataFrame(columns=SUTUNLAR).astype({"t": "int64"})
    df = df.astype({"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})
    df = df[(df["t"] >= bas) & (df["t"] <= son)].reset_index(drop=True)
    _BELLEK[anahtar] = df
    return df


# ---------------- funding ----------------
def _indir_funding(ex, sembol, bas, son):
    out, since = [], bas
    while since <= son:
        parca = tekrar(ex.fetch_funding_rate_history, sembol, since=since, limit=1000)
        parca = [(int(r["timestamp"]), float(r["fundingRate"])) for r in (parca or [])
                 if r.get("timestamp") is not None and r["timestamp"] <= son]
        if not parca:
            break
        out.extend(parca)
        yeni = parca[-1][0] + 1
        if yeni <= since:
            break
        since = yeni
    return out


def fundingler(ex, sembol: str, bas: int, son: int) -> pd.DataFrame:
    """Gecmis funding oranlari: t (ms), oran (8 saatlik, ondalik: 0.0001 = %0.01)."""
    son = min(son, simdi_ms())
    anahtar = ("funding", sembol, bas // 3_600_000, son // 3_600_000)
    if anahtar in _BELLEK:
        return _BELLEK[anahtar]
    klasor = os.path.join(VERI, "funding")
    os.makedirs(klasor, exist_ok=True)
    yol = os.path.join(klasor, f"{_dosya(sembol)}.csv")
    kapsam_yol = yol + ".kapsam.json"
    df = pd.read_csv(yol) if os.path.exists(yol) else None
    kapsam = _oku_kapsam(kapsam_yol)
    eksik = _eksikler(kapsam, bas, son, 1)
    if eksik:
        yeni = []
        try:
            for a, b in eksik:
                yeni += _indir_funding(ex, sembol, a, b)
        except ccxt.BaseError as e:
            print(f"  UYARI funding indirilemedi ({sembol}): {str(e)[:100]} - funding 0 kabul edilecek")
            return pd.DataFrame({"t": pd.Series(dtype="int64"), "oran": pd.Series(dtype=float)})
        if yeni:
            ydf = pd.DataFrame(yeni, columns=["t", "oran"])
            df = ydf if df is None or df.empty else pd.concat([df, ydf], ignore_index=True)
        if df is not None and not df.empty:
            df = df.drop_duplicates("t").sort_values("t").reset_index(drop=True)
            df.to_csv(yol, index=False)
        k0 = bas if kapsam is None else min(bas, kapsam[0])
        k1 = son if kapsam is None else max(son, kapsam[1])
        _yaz_kapsam(kapsam_yol, k0, k1)
    if df is None or df.empty:
        return pd.DataFrame({"t": pd.Series(dtype="int64"), "oran": pd.Series(dtype=float)})
    df = df.astype({"t": "int64", "oran": float})
    df = df[(df["t"] >= bas) & (df["t"] <= son)].reset_index(drop=True)
    _BELLEK[anahtar] = df
    return df


# ---------------- coin listesi ----------------
def _uygun_mu(m) -> bool:
    info = m.get("info") or {}
    return (m.get("swap") and m.get("linear") and m.get("quote") == "USDT" and m.get("settle") == "USDT"
            and m.get("active", True) and info.get("contractType") == "PERPETUAL"
            and info.get("underlyingType", "COIN") == "COIN" and m.get("base") not in STABIL)


def evren(ex, tanim, bot_adi: str) -> list:
    """Botun coin listesi. tanim: ["BTC","ETH"] gibi liste, ya da "top20" / "top30_alt" (BTC/ETH haric).
    Ilk seferde hacme gore belirlenir ve data/evren_<bot>.json dosyasina SABITLENIR: tekrar eden
    backtestler hep ayni coinleri kullanir. Listeyi yenilemek icin o dosyayi sil."""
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
