"""Websocket fiyat ve mum akisi (motorun tum calisan botlari icin tek akis). Arka plandaki bir thread'de asyncio + aiohttp ile calisir (ccxt'nin bagimliligi,
ek paket yok). Ana dongu (canli.py) senkron kalir; buradan anlik fiyati ve kapanmis mumlari okur.

Her fiyat kaynaginin (core/kaynak.py) kendi akisi vardir:
  demo  : wss://fstream.binancefuture.com/stream (2026-12'de denendi) -> demo borsanin KENDI fiyatlari. Emirler
          orada dolar ve stoplar demo fiyatina gore calisir; gercek piyasadan biraz farkli olabilir.
  gercek: wss://fstream.binance.com/market/stream (eski /stream adresi artik sadece bookTicker verir).
Akis koparsa veya bir mum kacirilirsa canli.py REST ile tamamlar: websocket hizlandirici, tek kaynak degil."""
import asyncio
import json
import threading
import time
from collections import deque

import aiohttp
import pandas as pd

from .veri import SUTUNLAR, TF_MS

ADRESLER = {"demo": "wss://fstream.binancefuture.com/stream?streams=",
            "gercek": "wss://fstream.binance.com/market/stream?streams="}
BAGLANTI_BASI_STREAM = 60     # tek baglantidaki stream sayisi (URL kisa kalsin, kopma etkisi sinirli olsun)
MUM_SAKLA = 1000              # (sembol, zaman dilimi) basina bellekte tutulan kapanmis mum


class Akis:
    def __init__(self, ex, semboller, zaman_dilimleri, kaynak="demo", log=print):
        self.log = log
        self.adres = ADRESLER[kaynak]
        self.id2s = {ex.markets[s]["id"]: s for s in semboller}
        self.tfler = sorted(set(zaman_dilimleri), key=lambda x: TF_MS[x])
        self._kilit = threading.Lock()
        self._fiyat: dict = {}         # sembol -> son islem fiyati
        self._aralik: dict = {}        # sembol -> [en dusuk, en yuksek] islem fiyati (son aralik_al'dan beri)
        self._mum: dict = {}           # (sembol, tf) -> deque[[t, o, h, l, c, v]] (sadece kapanmis mumlar)
        self.son_mesaj = 0.0           # time.time()
        self._dur = threading.Event()
        self._thread = None

    # ---------- ana dongunun kullandigi kisim (thread-guvenli) ----------
    def baslat(self):
        self._thread = threading.Thread(target=lambda: asyncio.run(self._calis()), name="akis", daemon=True)
        self._thread.start()

    def durdur(self):
        self._dur.set()

    def bayat(self, sn: float = 15) -> bool:
        """Son sn saniyede hic mesaj gelmediyse True (akis kopmus olabilir)."""
        return time.time() - self.son_mesaj > sn

    def fiyatlar(self) -> dict:
        with self._kilit:
            return dict(self._fiyat)

    def aralik_al(self) -> dict:
        """Son cagridan beri gorulen en dusuk / en yuksek fiyatlar (paper: iki okuma arasindaki igneler kacmasin)."""
        with self._kilit:
            a, self._aralik = self._aralik, {}
        return a

    def mumlar(self, sembol: str, tf: str, kapali: int):
        """Son kapanan mumu `kapali` (acilis zamani, ms) olan DataFrame; bellekte yoksa veya henuz gelmediyse None."""
        with self._kilit:
            d = self._mum.get((sembol, tf))
            if not d or d[-1][0] != kapali:
                return None
            satirlar = list(d)
        return pd.DataFrame(satirlar, columns=SUTUNLAR)

    def mum_bekleniyor(self, sembol: str, tf: str, kapali: int) -> bool:
        """Bellekte `kapali`dan hemen onceki mum var: kapanis mesaji birazdan gelir, REST'e gerek yok."""
        with self._kilit:
            d = self._mum.get((sembol, tf))
            return bool(d) and d[-1][0] == kapali - TF_MS[tf]

    def devral(self, eski: "Akis"):
        """Bot eklenip cikinca akis yeniden kurulur: eski akisin fiyat ve mum bellegini al (REST'e gerek kalmasin)."""
        with eski._kilit:
            fiyat = {s: v for s, v in eski._fiyat.items() if s in self.id2s.values()}
            mum = {k: deque(v, maxlen=MUM_SAKLA) for k, v in eski._mum.items()
                   if k[0] in self.id2s.values() and k[1] in self.tfler}
            son = eski.son_mesaj
        with self._kilit:
            self._fiyat.update(fiyat)
            self._mum.update(mum)
            self.son_mesaj = son

    def doldur(self, sembol: str, tf: str, df: pd.DataFrame):
        """REST ile cekilen KAPANMIS mumlari bellege yaz; sonraki mumlar websocket'ten eklenir."""
        satirlar = df[SUTUNLAR].values.tolist()
        with self._kilit:
            self._mum[(sembol, tf)] = deque(([int(r[0])] + [float(x) for x in r[1:]] for r in satirlar),
                                            maxlen=MUM_SAKLA)

    # ---------- arka plan ----------
    async def _calis(self):
        streamler = [f"{i.lower()}@aggTrade" for i in self.id2s]
        streamler += [f"{i.lower()}@kline_{tf}" for i in self.id2s for tf in self.tfler]
        parcalar = [streamler[k:k + BAGLANTI_BASI_STREAM] for k in range(0, len(streamler), BAGLANTI_BASI_STREAM)]
        async with aiohttp.ClientSession() as oturum:
            await asyncio.gather(*(self._baglanti(oturum, n, p) for n, p in enumerate(parcalar, 1)))

    async def _baglanti(self, oturum, no, streamler):
        url = self.adres + "/".join(streamler)
        bekle = 1
        while not self._dur.is_set():
            try:
                async with oturum.ws_connect(url, heartbeat=20, max_msg_size=0) as ws:
                    if bekle > 1:
                        self.log("AKIS", f"baglanti {no} yeniden kuruldu")
                    bekle = 1
                    while not self._dur.is_set():
                        try:
                            m = await asyncio.wait_for(ws.receive(), 30)
                        except asyncio.TimeoutError:
                            raise ConnectionError("30 sn mesaj gelmedi")
                        if m.type == aiohttp.WSMsgType.TEXT:
                            self._isle(json.loads(m.data).get("data") or {})
                        elif m.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            raise ConnectionError(f"baglanti kapandi ({m.type.name}, kod={ws.close_code}, "
                                                  f"neden={ws.exception() or m.extra or '-'})")
            except Exception as e:
                if self._dur.is_set():
                    break
                self.log("AKIS", f"baglanti {no} koptu: {str(e)[:120]} | {bekle} sn sonra tekrar")
                await asyncio.sleep(bekle)
                bekle = min(bekle * 2, 30)

    def _isle(self, v: dict):
        s = self.id2s.get(v.get("s"))
        if s is None:
            return
        tur = v.get("e")
        with self._kilit:
            self.son_mesaj = time.time()
            if tur == "aggTrade":
                p = self._fiyat[s] = float(v["p"])
                a = self._aralik.setdefault(s, [p, p])
                a[0], a[1] = min(a[0], p), max(a[1], p)
            elif tur == "kline":
                k = v["k"]
                if not k.get("x"):                     # sadece kapanmis mum
                    return
                anahtar = (s, k["i"])
                d = self._mum.get(anahtar)
                if d is None:                          # bellek henuz REST ile doldurulmadi
                    return
                t = int(k["t"])
                satir = [t, float(k["o"]), float(k["h"]), float(k["l"]), float(k["c"]), float(k["v"])]
                if t == d[-1][0] + TF_MS[k["i"]]:
                    d.append(satir)
                elif t == d[-1][0]:
                    d[-1] = satir
                elif t > d[-1][0]:                     # mum kacirilmis: bellegi at, REST yeniden doldursun
                    del self._mum[anahtar]
