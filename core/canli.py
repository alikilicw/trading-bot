"""Demo calisma: demo.binance.com hesabinda gercek emirler (DemoHesap). Ayni anda TEK bot calisir.
Sinyal mum kapanisinda hesaplanir, giris hemen yapilir; SL / TP / trailing emirleri borsaya konur.
Fiyat ve mumlar websocket'ten gelir (core/akis.py); akis koparsa veya mum eksikse REST ile tamamlanir.
Emirler REST ile gonderilir."""
import json
import os
import sys
import time
from dataclasses import asdict
from datetime import datetime

import ccxt
import pandas as pd

from .akis import Akis
from .gostergeler import atr
from .motor import HesapTemel, Pozisyon, boyut, seviyeler
from .strateji import btc_rejim, oynaklik_etiketi
from .veri import KOK, SUTUNLAR, TF_MS, acik_borsa, evren, ms_tarih, simdi_ms, tekrar

DURUM_DK = 15          # ozet satiri kac dakikada bir
DONGU_SN = 0.5         # ana dongu araligi (fiyatlar websocket'ten, REST cagrisi yok)
HATA_BEKLE_SN = 10     # akis yokken REST fiyati da alinamazsa bekleme
DEMO_SENKRON_SN = 3    # demo: borsadaki pozisyonlari en fazla bu siklikta sorgula (REST)
MUM_BEKLE_MS = 5000    # mum kapandiktan sonra websocket mesajini bu kadar bekle, gelmezse REST
BTC = "BTC/USDT:USDT"


def _log(ad, msg):
    print(f"{datetime.now():%H:%M:%S} [{ad}] {msg}", flush=True)


def _df(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows or [], columns=SUTUNLAR)
    return df.astype({"t": "int64", "o": float, "h": float, "l": float, "c": float, "v": float})


def demo_borsa():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(KOK, ".env"))
    key, sec = os.environ.get("BINANCE_FUTURES_KEY"), os.environ.get("BINANCE_FUTURES_SECRET")
    if not key or not sec:
        raise SystemExit(".env dosyasinda BINANCE_FUTURES_KEY ve BINANCE_FUTURES_SECRET olmali (demo.binance.com)")
    ex = ccxt.binanceusdm({"apiKey": key, "secret": sec, "enableRateLimit": True,
                           "options": {"adjustForTimeDifference": True, "recvWindow": 10000}})
    ex.enable_demo_trading(True)
    return ex


def _fiyatlar(ex, semboller) -> dict:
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
                df = _df(tekrar(self.ex.fetch_ohlcv, BTC, "4h", limit=300))
                df = df[df["t"] + TF_MS["4h"] <= t]
                r = btc_rejim(df)
                self.etiket = str(r["rejim"].iloc[-1]) if len(r) else "BILINMIYOR"
                self.blok = blok
            except Exception:
                pass
        return self.etiket


class DemoHesap(HesapTemel):
    """Demo borsada gercek emirler. Bot kendi sanal alt-bakiyesiyle boyutlandirir
    (baslangic_bakiye + kapanan islemlerin neti): hesapta baska islemler olsa da bot kendi riskini olcer."""

    def __init__(self, ayar, ex, kayit_klasoru, olay):
        super().__init__(ayar, kayit_klasoru, olay)
        self.ex = ex
        self._bakiye = float(ayar.baslangic_bakiye)
        self._son_senkron = 0.0

    @property
    def bakiye(self) -> float:
        return self._bakiye

    def serbest(self) -> float:
        bal = tekrar(self.ex.fetch_balance).get("USDT") or {}
        borsa = float(bal.get("free") or 0)
        return min(self._bakiye - sum(p.marjin for p in self.pozlar.values()), borsa)

    def hazirla(self, semboller):
        """One-way modu ayarla; pozisyonu olan coinleri disla; bosta kalmis eski emirleri sil."""
        try:
            if self.ex.fetch_position_mode()["hedged"]:
                self.ex.set_position_mode(False)
        except ccxt.BaseError as e:
            raise SystemExit(f"Hesap one-way moda alinamadi: {e}\nAcik pozisyon/emirleri kapatip tekrar dene.")
        semboller = [s for s in semboller if s in self.ex.markets and self.ex.markets[s].get("active", True)]
        acik = {p["symbol"] for p in tekrar(self.ex.fetch_positions, semboller) if float(p.get("contracts") or 0) > 0}
        for s in semboller:
            if s not in acik:
                self._iptal(s)
        return [s for s in semboller if s not in acik], sorted(acik)

    def _iptal(self, s):
        for prm in ({}, {"trigger": True}):
            try:
                self.ex.cancel_all_orders(s, prm)
            except ccxt.BaseError:
                pass

    def _borsa_pozisyon(self, s):
        for p in tekrar(self.ex.fetch_positions, [s]):
            if p.get("symbol") == s and float(p.get("contracts") or 0) > 0:
                return p
        return None

    def ac(self, sembol, yon, fiyat, atr_deger, t, etiket):
        a, ex = self.ayar, self.ex
        sv = seviyeler(a, yon, fiyat, atr_deger)
        notional, kaldirac, risk = boyut(a, self._bakiye, self.serbest(), sv["stop_pct"])
        min_cost = ((ex.markets[sembol].get("limits") or {}).get("cost") or {}).get("min") or 5
        if notional < max(5, min_cost) * 1.05:
            return None
        try:
            miktar = float(ex.amount_to_precision(sembol, notional / fiyat))
        except ccxt.InvalidOrder:
            return None
        try:
            ex.set_margin_mode("isolated", sembol)
        except ccxt.BaseError as e:
            if "No need to change" not in str(e):
                _log(a.ad, f"Margin modu ayarlanamadi ({sembol}): {e}")
        ex.set_leverage(kaldirac, sembol)
        since = ex.milliseconds() - 2000
        ex.create_market_order(sembol, "buy" if yon == 1 else "sell", miktar)
        bp = self._borsa_pozisyon(sembol)
        if bp is None:
            _log(a.ad, f"UYARI {sembol}: emir gonderildi ama pozisyon okunamadi, borsadan kontrol et")
            return None
        giris, adet = float(bp["entryPrice"]), float(bp["contracts"])
        sv = seviyeler(a, yon, giris, atr_deger)                 # gercek giris fiyatina gore
        px = lambda x: float(ex.price_to_precision(sembol, x))
        p = Pozisyon(sembol, yon, giris, adet, kaldirac, adet * giris / kaldirac, px(sv["sl"]),
                     px(sv["tp"]) if sv["tp"] else None, px(sv["act"]), sv["trail_pct"], sv["atr"], risk,
                     since, 0.0, dict(etiket), tepe=giris)
        self.pozlar[sembol] = p
        self._koruma(p)
        if self.olay:
            self.olay("ACILIS", p)
        return p

    def _koruma(self, p: Pozisyon):
        """SL, TP ve trailing emirleri borsaya: bot kapansa bile calisirlar."""
        kapat = "sell" if p.yon == 1 else "buy"
        emirler = [("SL", "market", None, {"stopLossPrice": p.sl})]
        if p.tp and self.ayar.tp_limit:
            emirler.append(("TP", "limit", p.tp, {}))           # deftere limit emir: maker komisyonu
        elif p.tp:
            emirler.append(("TP", "market", None, {"takeProfitPrice": p.tp}))
        emirler.append(("TRAILING", "market", None, {"trailingPercent": p.trail_pct, "trailingTriggerPrice": p.act}))
        for ad, tip, fiyat, ek in emirler:
            try:
                self.ex.create_order(p.sembol, tip, kapat, p.adet, fiyat, params={**ek, "reduceOnly": True})
            except ccxt.BaseError as e:
                _log(self.ayar.ad, f"UYARI {ad} emri konamadi ({p.sembol}): {str(e)[:150]}")

    def _gercek_sonuc(self, p: Pozisyon):
        """Borsadaki islemlerden: (brut K/Z, komisyon, ortalama cikis fiyati)."""
        trades = tekrar(self.ex.fetch_my_trades, p.sembol, since=p.giris_t)
        kapat = "sell" if p.yon == 1 else "buy"
        brut = sum(float(x["info"].get("realizedPnl") or 0) for x in trades)
        kom = sum(float((x.get("fee") or {}).get("cost") or 0) for x in trades
                  if (x.get("fee") or {}).get("currency") == "USDT")
        kap = [x for x in trades if x["side"] == kapat]
        q = sum(x["amount"] for x in kap)
        return brut, kom, (sum(x["amount"] * x["price"] for x in kap) / q if q else None)

    def _kapanis_isle(self, s, t, neden):
        p = self.pozlar.pop(s)
        self._iptal(s)
        time.sleep(0.5)
        try:
            brut, kom, cikis = self._gercek_sonuc(p)
        except ccxt.BaseError:
            brut, kom, cikis = 0.0, 0.0, None
        cikis = cikis or p.giris
        if neden is None:                       # borsadaki emirle kapanmis: hangisi, tahmin et
            tol = 0.3 * p.atr
            if p.yon * (cikis - p.sl) <= tol:
                neden = "STOP LOSS"
            elif p.tp and abs(cikis - p.tp) <= tol:
                neden = "TAKE PROFIT"
            elif brut >= 0:
                neden = "TRAILING STOP"
            else:
                neden = "BORSADA KAPANDI"
        self._bakiye += brut - kom
        rec = self.kapanis_kaydet(p, cikis, t, neden, brut, kom)
        if self.olay:
            self.olay("KAPANIS", rec)
        return rec

    def kapat(self, s, fiyat, t, neden):
        p = self.pozlar[s]
        try:
            self.ex.create_market_order(s, "sell" if p.yon == 1 else "buy", p.adet, params={"reduceOnly": True})
        except ccxt.BaseError as e:
            _log(self.ayar.ad, f"Kapatma emri hatasi ({s}), borsada zaten kapanmis olabilir: {str(e)[:120]}")
        return self._kapanis_isle(s, t, neden)

    def senkron(self, fiyatlar, t):
        """Borsada kapanan pozisyonlari kaydet, zaman stopunu uygula."""
        if not self.pozlar or time.time() - self._son_senkron < DEMO_SENKRON_SN:
            return
        self._son_senkron = time.time()
        acik = {p["symbol"] for p in tekrar(self.ex.fetch_positions, list(self.pozlar))
                if float(p.get("contracts") or 0) > 0}
        for s in list(self.pozlar):
            if s not in acik:
                self._kapanis_isle(s, t, None)
                continue
            p, px = self.pozlar[s], fiyatlar.get(s)
            if px:
                p.tepe = max(p.tepe, px) if p.yon == 1 else min(p.tepe, px)
            if t - p.giris_t >= self.ayar.zaman_stopu_mum * self.ayar.tf_ms:
                self.kapat(s, px, t, "ZAMAN STOPU")

    def ozvarlik(self, fiyatlar) -> float:
        return self._bakiye + sum(p.yon * (fiyatlar.get(s, p.giris) - p.giris) * p.adet
                                  for s, p in self.pozlar.items())


class CanliBot:
    def __init__(self, modul, ex, kok):
        self.modul, self.ex = modul, ex
        self.ayar = modul.AYARLAR
        self.ad = self.ayar.ad
        self.klasor = os.path.join(kok, self.ad)
        os.makedirs(self.klasor, exist_ok=True)
        liste = evren(acik_borsa(), self.ayar.coinler, self.ad)
        self.semboller = [s for s in liste if s in ex.markets and ex.markets[s].get("active", True)]
        atlanan = [s.split("/")[0] for s in liste if s not in self.semboller]
        if atlanan:
            _log(self.ad, f"Bu borsada islem gormeyen coinler atlandi: {', '.join(atlanan)}")
        self.hata_sayisi = {}
        self.hata_bekle = {}             # sembol -> ms: hatadan sonra bu zamana kadar tekrar deneme
        self.hesap = DemoHesap(self.ayar, ex, self.klasor, self._olay)
        self.son_islenen = {}
        self.akis = None                 # calistir() baglar; None ise her sey REST ile
        with open(os.path.join(self.klasor, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"mod": "demo", "baslangic_t": simdi_ms(), "ayarlar": asdict(self.ayar)}, f, indent=1)

    def _olay(self, tur, v):
        if tur == "ACILIS":
            tp = f" TP={v.tp:.6g}" if v.tp else ""
            _log(self.ad, f"ACILDI  {'LONG' if v.yon == 1 else 'SHORT':<5} {v.sembol.split('/')[0]:<10} "
                          f"giris={v.giris:.6g} SL={v.sl:.6g}{tp} | {v.adet * v.giris:.0f}$ {v.kaldirac}x "
                          f"risk {v.risk:.2f}$")
        elif tur == "KAPANIS":
            _log(self.ad, f"KAPANDI {v['yon']:<5} {v['sembol'].split('/')[0]:<10} {v['neden']:<16} "
                          f"NET={v['net']:+.2f}$ ({v['r']:+.2f}R)")
        elif tur == "LIMIT":
            _log(self.ad, "GUNLUK ZARAR LIMITI doldu: bugun (UTC) yeni pozisyon acilmayacak")

    def _mumlar(self, s, tf, t, limit):
        """Son KAPANAN mum dahil mumlar: once websocket bellegi, yoksa REST (bellegi de doldurur).
        Mum henuz hazir degilse None (sonraki turda tekrar denenir)."""
        tfm = TF_MS[tf]
        kapali = (t // tfm - 1) * tfm
        ak = self.akis
        if ak is not None:
            df = ak.mumlar(s, tf, kapali)
            if df is not None:
                return df
            if ak.mum_bekleniyor(s, tf, kapali) and t - (kapali + tfm) < MUM_BEKLE_MS:
                return None                        # kapanis mesaji yolda
        if t - (kapali + tfm) < 3000:
            return None                            # REST'te mum yeni kapandi, kesinlessin
        df = _df(tekrar(self.ex.fetch_ohlcv, s, tf, limit=limit))
        df = df[df["t"] <= kapali].reset_index(drop=True)
        if df.empty or int(df["t"].iloc[-1]) != kapali:
            return None
        if ak is not None:
            ak.doldur(s, tf, df)
        return df

    def cikislar(self, fiyatlar, t):
        """Stop/TP/trailing borsadaki emirlerle calisir; burada borsada kapananlar kaydedilir ve zaman stopu uygulanir."""
        self.hesap.gun_kontrol(t)
        self.hesap.senkron(fiyatlar, t)

    def giris_kontrol(self, s, t, fiyatlar, rejim):
        a = self.ayar
        tf = a.tf_ms
        kapali = (t // tf - 1) * tf                    # son KAPANAN mumun acilis zamani
        if self.son_islenen.get(s) == kapali:
            return
        ilk = s not in self.son_islenen
        if not ilk and t - (kapali + tf) > tf / 2:
            self.son_islenen[s] = kapali                # sinyal bayat (mum zamaninda alinamadi), atla
            return
        df = self._mumlar(s, a.zaman_dilimi, t, 700)
        if df is None:
            return                                      # mum henuz hazir degil, sonraki turda tekrar
        ust = self._mumlar(s, a.ust_zaman_dilimi, t, 600)
        if ust is None and not ilk:
            return
        self.son_islenen[s] = kapali
        if ilk:
            return                                      # bot yeni basladi: sadece bellegi doldur
        sig = self.modul.sinyaller(df, ust, a)
        yon = 1 if bool(sig["long"].iloc[-1]) else (-1 if bool(sig["short"].iloc[-1]) else 0)
        if not yon:
            return
        h = self.hesap
        h.gun_kontrol(t)
        ok, neden = h.giris_mumkun(s, yon, t)
        coin = s.split("/")[0]
        if not ok:
            if neden not in ("pozisyon var", "bekleme"):
                _log(self.ad, f"sinyal atlandi: {coin} {'LONG' if yon == 1 else 'SHORT'} ({neden})")
            return
        if a.funding_esik is not None:
            fr = float(self.ex.fetch_funding_rate(s).get("fundingRate") or 0)
            if (yon == 1 and fr > a.funding_esik / 100) or (yon == -1 and fr < -a.funding_esik / 100):
                _log(self.ad, f"sinyal atlandi: {coin} (funding {fr * 100:+.3f}% kalabalik yonunde)")
                return
        atr_s = atr(df, a.atr_periyot)
        etiket = {"rejim": rejim.simdi(t), "oynaklik": str(oynaklik_etiketi(df, atr_s)[-1]), "donem": "demo"}
        px = fiyatlar.get(s) or float(df["c"].iloc[-1])
        if h.ac(s, yon, px, float(atr_s.iloc[-1]), t, etiket) is None:
            _log(self.ad, f"sinyal atlandi: {coin} (pozisyon boyutu/bakiye yetersiz)")

    def durum(self, fiyatlar, t):
        h = self.hesap
        ov = h.ozvarlik(fiyatlar)
        yol = os.path.join(self.klasor, "bakiye.csv")
        yeni = not os.path.exists(yol)
        with open(yol, "a", encoding="utf-8-sig") as f:
            if yeni:
                f.write("zaman;t;ozvarlik\n")
            f.write(f"{ms_tarih(t)};{t};{ov:.4f}\n")
        net = sum(r["net"] for r in h.islemler)
        poz = ", ".join(f"{s.split('/')[0]} {'L' if p.yon == 1 else 'S'}" for s, p in h.pozlar.items())
        _log(self.ad, f"DURUM ozvarlik={ov:.2f}$ | kapanan {len(h.islemler)} islem, net {net:+.2f}$ | "
                      f"acik: {poz or 'yok'}")


class Durdur(Exception):
    """Panelden durdurma istegi (KONTROL dosyasi). cevap: 'kapat' = pozisyonlari kapat, 'birak' = acik birak."""

    def __init__(self, cevap):
        self.cevap = cevap


def _kontrol(kok):
    yol = os.path.join(kok, "KONTROL")
    if os.path.exists(yol):
        with open(yol, encoding="utf-8") as f:
            icerik = f.read().strip().lower()
        os.remove(yol)
        raise Durdur("kapat" if "kapat" in icerik else "birak")


def _bekle(kok, sn):
    """Uyurken de durdurma istegini kontrol et (panel hizli tepki versin)."""
    bitis = time.time() + sn
    while True:
        _kontrol(kok)
        kalan = bitis - time.time()
        if kalan <= 0:
            return
        time.sleep(min(1.0, kalan))


def _anlik_fiyatlar(akis, ex, semboller, uyari: dict) -> dict:
    """Websocket fiyatlari; akis bayatsa REST'e duser (ccxt hatasini yukari iletir)."""
    if not akis.bayat():
        if uyari.get("rest"):
            _log("SISTEM", "Websocket fiyat akisi geri geldi")
            uyari["rest"] = False
        fiyatlar = akis.fiyatlar()
        eksik = [s for s in semboller if s not in fiyatlar]       # henuz hic islem gormemis coinler
        if eksik and time.time() - uyari.get("eksik_t", 0) > HATA_BEKLE_SN:
            uyari["eksik_t"] = time.time()
            uyari["eksik"] = _fiyatlar(ex, eksik)
        return {**uyari.get("eksik", {}), **fiyatlar}
    if not uyari.get("rest") and time.time() - uyari.get("baslangic", 0) > 20:
        _log("SISTEM", "UYARI: websocket fiyat akisi yok, fiyatlar REST ile aliniyor")
        uyari["rest"] = True
    return _fiyatlar(ex, semboller)


def calistir(modul, kok: str = None):
    """Tek botu demo hesapta calistirir (botlar ayni hesabi karistirmasin diye ayni anda tek bot)."""
    kok = kok or os.path.join(KOK, "sonuclar", f"demo_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(kok, exist_ok=True)
    ex = demo_borsa()
    tekrar(ex.load_markets)
    b = CanliBot(modul, ex, kok)
    b.semboller, dislanan = b.hesap.hazirla(b.semboller)
    if dislanan:
        _log(b.ad, f"UYARI: bu coinlerde zaten pozisyon var, bot dokunmayacak: {', '.join(dislanan)}")
    akis = Akis(ex, list(b.semboller), [b.ayar.zaman_dilimi, b.ayar.ust_zaman_dilimi], log=_log)
    akis.baslat()
    b.akis = akis
    uyari = {"baslangic": time.time()}
    rejim = Rejim(ex)
    _log(b.ad, f"BASLADI | DEMO | {b.ayar.zaman_dilimi} | {len(b.semboller)} coin | "
               f"bakiye {b.hesap.bakiye:.0f}$ | risk %{b.ayar.risk_yuzde} | maks {b.ayar.maks_pozisyon} pozisyon")
    _log("SISTEM", f"Kayitlar: {kok}  (durdurmak icin Ctrl+C ya da paneldeki Durdur)")
    son_durum, fiyatlar = 0, {}
    try:
        while True:
            _kontrol(kok)
            t = simdi_ms()
            try:
                fiyatlar = _anlik_fiyatlar(akis, ex, b.semboller, uyari)
            except ccxt.BaseError as e:
                _log("SISTEM", f"Fiyatlar alinamadi, tekrar denenecek: {str(e)[:120]}")
                _bekle(kok, HATA_BEKLE_SN)
                continue
            try:
                b.cikislar(fiyatlar, t)
            except Exception as e:
                _log(b.ad, f"Cikis kontrolu hatasi: {str(e)[:150]}")
            for s in list(b.semboller):
                if t < b.hata_bekle.get(s, 0):
                    continue
                try:
                    b.giris_kontrol(s, t, fiyatlar, rejim)
                    b.hata_sayisi.pop(s, None)
                except Exception as e:
                    msg = str(e)
                    n = b.hata_sayisi[s] = b.hata_sayisi.get(s, 0) + 1
                    b.hata_bekle[s] = t + HATA_BEKLE_SN * 1000
                    kalici = "-1122" in msg or "Invalid symbol" in msg or isinstance(e, ccxt.BadSymbol)
                    if (kalici or n >= 5) and s not in b.hesap.pozlar:
                        b.semboller.remove(s)
                        _log(b.ad, f"{s.split('/')[0]} listeden cikarildi (surekli hata: {msg[:100]})")
                    elif n <= 3:
                        _log(b.ad, f"Hata ({s.split('/')[0]}): {msg[:150]}")
            if t - son_durum >= DURUM_DK * 60_000:
                b.durum(fiyatlar, t)
                son_durum = t
            _bekle(kok, DONGU_SN)
    except KeyboardInterrupt:
        akis.durdur()
        _durdur(b, ex, kok, fiyatlar)
    except Durdur as d:
        akis.durdur()
        _durdur(b, ex, kok, fiyatlar, d.cevap)


def _durdur(b, ex, kok, fiyatlar, cevap=None):
    print()
    _log("SISTEM", "Durduruluyor...")
    try:
        fiyatlar = _fiyatlar(ex, b.semboller)
    except Exception:
        pass
    h = b.hesap
    if h.pozlar:
        print("Acik pozisyonlar:", ", ".join(f"{s} {'LONG' if p.yon == 1 else 'SHORT'}" for s, p in h.pozlar.items()))
        if cevap is not None:
            ans = "E" if cevap == "kapat" else "H"
        elif sys.stdin is not None and sys.stdin.isatty():
            try:
                ans = input("Hepsi kapatilsin mi? (E = kapat / H = acik birak): ").strip().upper()
            except (KeyboardInterrupt, EOFError):
                ans = "H"
        else:
            ans = "H"
        if ans == "E":
            for s in list(h.pozlar):
                h.kapat(s, fiyatlar.get(s), simdi_ms(), "ELLE (bot kapanisi)")
        else:
            print("Pozisyonlar acik birakildi; borsadaki SL/TP/trailing emirleri korumaya devam ediyor.")
    b.durum(fiyatlar, simdi_ms())
    from .rapor import html_rapor, klasorden_sonuclar
    sonuclar = klasorden_sonuclar(kok, {b.ad: b.ayar})
    if sonuclar:
        yol = os.path.join(kok, "rapor.html")
        html_rapor(sonuclar, yol, "DEMO raporu")
        _log("SISTEM", f"Rapor: {yol}")
