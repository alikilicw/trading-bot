"""Piyasa verisi kaynagi: 'demo' (demo.binance.com fiyatlari) ya da 'gercek' (Binance). Ikisi de API anahtari
gerektirmez; emir gondermez. Her kaynagin tek websocket akisi vardir (ayni kaynaktaki botlar paylasir), akis
koparsa fiyatlar REST ile alinir. Demo botlar 'demo' kaynagini, paper botlar secilen kaynagi kullanir."""
import time

import ccxt
import pandas as pd

from .akis import Akis
from .strateji import btc_rejim
from .veri import SUTUNLAR, TF_MS, acik_borsa, tekrar

KAYNAKLAR = ("demo", "gercek")
EKSIK_SN = 10          # websocket'te henuz fiyati olmayan coinler icin REST en fazla bu siklikta
BTC = "BTC/USDT:USDT"


def mum_df(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows or [], columns=SUTUNLAR)
    return df.astype({"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})


def rest_fiyatlar(ex, semboller) -> dict:
    try:
        r = ex.fetch_last_prices(semboller)
        return {s: float(v["price"]) for s, v in r.items() if v.get("price")}
    except (ccxt.NotSupported, AttributeError):
        r = ex.fetch_tickers(semboller)
        return {s: float(v["last"]) for s, v in r.items() if v.get("last")}


class Rejim:
    """BTC 4 saatlik piyasa durumu; her yeni 4s mumda bir kez guncellenir."""

    def __init__(self, ex):
        self.ex, self.blok, self.etiket = ex, None, "BILINMIYOR"

    def simdi(self, t: int) -> str:
        blok = t // TF_MS["4h"]
        if blok != self.blok:
            try:
                df = mum_df(tekrar(self.ex.fetch_ohlcv, BTC, "4h", limit=300))
                df = df[df["t"] + TF_MS["4h"] <= t]
                r = btc_rejim(df)
                self.etiket = str(r["rejim"].iloc[-1]) if len(r) else "BILINMIYOR"
                self.blok = blok
            except Exception:
                pass
        return self.etiket


class Kaynak:
    def __init__(self, ad: str, log):
        if ad not in KAYNAKLAR:
            raise ValueError(f"bilinmeyen fiyat kaynagi: {ad}")
        self.ad, self.log = ad, log
        self.ex = acik_borsa()
        if ad == "demo":
            self.ex.enable_demo_trading(True)
        tekrar(self.ex.load_markets)
        self.rejim = Rejim(self.ex)
        self.akis = None
        self._anahtar = None             # (semboller, tfler): degisince akis yeniden kurulur
        self._uyari = {"baslangic": time.time()}

    def akis_guncelle(self, semboller, tfler):
        anahtar = (tuple(sorted(semboller)), tuple(sorted(set(tfler), key=TF_MS.get)))
        if anahtar == self._anahtar:
            return
        eski, self.akis, self._anahtar = self.akis, None, anahtar
        if semboller:
            yeni = Akis(self.ex, anahtar[0], anahtar[1], self.ad, log=self.log)
            if eski is not None:
                yeni.devral(eski)          # bellekteki fiyat ve mumlar: REST'e gerek kalmasin
            yeni.baslat()
            self.akis = yeni
            self._uyari = {"baslangic": time.time()}
        if eski is not None:
            eski.durdur()

    def fiyatlar(self, semboller) -> dict:
        """Websocket fiyatlari; akis bayatsa REST'e duser (ccxt hatasini yukari iletir)."""
        akis, uyari = self.akis, self._uyari
        if akis is not None and not akis.bayat():
            if uyari.get("rest"):
                self.log("SISTEM", f"Websocket fiyat akisi geri geldi ({self.ad})")
                uyari["rest"] = False
            fiyatlar = akis.fiyatlar()
            eksik = [s for s in semboller if s not in fiyatlar]       # henuz hic islem gormemis coinler
            if eksik and time.time() - uyari.get("eksik_t", 0) > EKSIK_SN:
                uyari["eksik_t"] = time.time()
                uyari["eksik"] = rest_fiyatlar(self.ex, eksik)
            return {**uyari.get("eksik", {}), **fiyatlar}
        if not uyari.get("rest") and time.time() - uyari.get("baslangic", 0) > 20:
            self.log("SISTEM", f"UYARI: websocket fiyat akisi yok ({self.ad}), fiyatlar REST ile aliniyor")
            uyari["rest"] = True
        return rest_fiyatlar(self.ex, semboller)

    def araliklar(self) -> dict:
        return self.akis.aralik_al() if self.akis is not None else {}

    def durdur(self):
        if self.akis is not None:
            self.akis.durdur()
