"""Demo motoru: TEK surec, birden fazla bot. demo.binance.com hesabinda gercek emirler.
- Panel (ya da `runner.py baslat`) calistirmalar tablosuna kayit + komutlar tablosuna 'baslat' yazar; motor alir.
- Her coin ayni anda tek bir calisan bota aittir (panel baslatirken kontrol eder): pozisyonlar karismaz,
  borsadaki olaylar coine gore bota baglanir.
- Sinyal mum kapanisinda hesaplanir, giris hemen yapilir; SL / TP / trailing emirleri borsaya konur.
- Fiyat ve mumlar tek websocket akisindan (core/akis.py) gelir; akis koparsa veya mum eksikse REST ile tamamlanir.
- Hesap geneli gunluk zarar limiti (genel ayarlar): dolunca hicbir bot yeni pozisyon acmaz."""
import os
import signal
import sys
import time
from datetime import datetime

import ccxt
import pandas as pd

from . import db
from .akis import Akis
from .gostergeler import atr
from .motor import HesapTemel, Pozisyon, boyut, seviyeler
from .parametre import ayar_olustur, strateji_yukle
from .strateji import btc_rejim, oynaklik_etiketi
from .veri import GUN_MS, KOK, SUTUNLAR, TF_MS, coin, ms_tarih, sembol, simdi_ms, tekrar

DURUM_DK = 15          # bot ozet satiri + bakiye kaydi kac dakikada bir
DONGU_SN = 0.5         # ana dongu araligi (fiyatlar websocket'ten)
HATA_BEKLE_SN = 10     # akis yokken REST fiyati da alinamazsa bekleme
SENKRON_SN = 3         # borsadaki pozisyonlari en fazla bu siklikta sorgula (REST, tum botlar icin tek istek)
MUM_BEKLE_MS = 5000    # mum kapandiktan sonra websocket mesajini bu kadar bekle, gelmezse REST
NABIZ_SN = 2           # motor canli isareti
HESAP_LIMIT_SN = 60    # hesap geneli zarar limiti kontrol araligi
BTC = "BTC/USDT:USDT"


def _log(kaynak, msg, cid=None):
    print(f"{datetime.now():%H:%M:%S} [{kaynak}] {msg}", flush=True)
    db.log_yaz(cid, kaynak, msg)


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


def _dene(fn, n=3):
    """Borsa emri: hata verirse 1 sn arayla n kez dener (son hatayi yukari iletir)."""
    for i in range(n):
        try:
            return fn()
        except ccxt.BaseError:
            if i == n - 1:
                raise
            time.sleep(1)


def _fiyatlar(ex, semboller) -> dict:
    try:
        r = ex.fetch_last_prices(semboller)
        return {s: float(v["price"]) for s, v in r.items() if v.get("price")}
    except (ccxt.NotSupported, AttributeError):
        r = ex.fetch_tickers(semboller)
        return {s: float(v["last"]) for s, v in r.items() if v.get("last")}


def hesap_ozvarligi(ex) -> float:
    """Hesabin ozvarligi (acik K/Z dahil). totalMarginBalance yoksa USDT toplam bakiyesi."""
    bal = tekrar(ex.fetch_balance)
    info = bal.get("info") or {}
    if isinstance(info, dict) and info.get("totalMarginBalance") is not None:
        return float(info["totalMarginBalance"])
    return float((bal.get("USDT") or {}).get("total") or 0)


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
    """Bir botun demo borsadaki hesabi. Bot kendi sanal butcesiyle boyutlandirir
    (butce + kapanan islemlerin neti): hesapta baska botlar olsa da bot kendi riskini olcer."""

    def __init__(self, ayar, ex, cid, olay):
        super().__init__(ayar, kaydet=lambda rec: db.islem_ekle(cid, rec), olay=olay)
        self.ex = ex
        self._bakiye = float(ayar.baslangic_bakiye)
        self._margin_ok: set = set()          # margin modu ayarlanmis coinler (her giriste REST olmasin)
        self._kaldirac: dict = {}             # sembol -> borsada ayarli kaldirac
        self._kademeler: dict = {}            # sembol -> borsanin kaldirac kademeleri

    @property
    def bakiye(self) -> float:
        return self._bakiye

    def serbest(self) -> float:
        bal = tekrar(self.ex.fetch_balance).get("USDT") or {}
        borsa = float(bal.get("free") or 0)
        return min(self._bakiye - sum(p.marjin for p in self.pozlar.values()), borsa)

    def hazirla(self, semboller):
        """Pozisyonu olan coinleri disla (bot dokunmaz); bosta kalmis eski emirleri sil. Sadece botun coinleri."""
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

    def _kaldirac_siniri(self, s, notional):
        """Coinin bu pozisyon buyuklugunde izin verdigi en yuksek kaldirac. Okunamazsa None (sinir uygulanmaz)."""
        if s not in self._kademeler:
            try:
                kademeler = tekrar(self.ex.fetch_leverage_tiers, [s]).get(s)
            except ccxt.BaseError as e:
                kademeler = None
                if self.olay:
                    self.olay("UYARI", f"{s}: kaldirac siniri okunamadi: {str(e)[:120]}")
            if not kademeler:
                return None                       # sonraki giriste tekrar denenir
            self._kademeler[s] = kademeler
        kademeler = self._kademeler[s]
        k = next((k for k in kademeler if notional <= k["maxNotional"]), kademeler[-1])
        return int(k["maxLeverage"])

    def _margin_kaldirac(self, s, kaldirac):
        a = self.ayar
        if s not in self._margin_ok:
            try:
                self.ex.set_margin_mode(a.margin_modu, s)
            except ccxt.BaseError as e:
                if "No need to change" not in str(e):
                    raise
            self._margin_ok.add(s)
        if self._kaldirac.get(s) != kaldirac:
            self.ex.set_leverage(kaldirac, s)
            self._kaldirac[s] = kaldirac

    def ac(self, s, yon, fiyat, atr_deger, t, etiket):
        a, ex = self.ayar, self.ex
        sv = seviyeler(a, yon, fiyat, atr_deger)
        serbest = self.serbest()
        notional, kaldirac, risk = boyut(a, self._bakiye, serbest, sv["stop_pct"])
        sinir = self._kaldirac_siniri(s, notional)
        if sinir and sinir < kaldirac:           # dusuk kaldiracla marjin artar: boyut yeniden hesaplanir
            notional, kaldirac, risk = boyut(a, self._bakiye, serbest, sv["stop_pct"], sinir)
        min_cost = ((ex.markets[s].get("limits") or {}).get("cost") or {}).get("min") or 5
        if notional < max(5, min_cost) * 1.05:
            return None
        try:
            miktar = float(ex.amount_to_precision(s, notional / fiyat))
        except ccxt.InvalidOrder:
            return None
        self._margin_kaldirac(s, kaldirac)
        since = ex.milliseconds() - 2000
        ex.create_market_order(s, "buy" if yon == 1 else "sell", miktar)
        bp = self._pozisyon_bekle(s)
        if bp is None:                       # korumasiz pozisyon birakma: emirdeki miktari geri kapat
            self._acil_kapat(s, yon, miktar)
            return None
        giris, adet = float(bp["entryPrice"]), float(bp["contracts"])
        sv = seviyeler(a, yon, giris, atr_deger)                 # gercek giris fiyatina gore
        px = lambda x: float(ex.price_to_precision(s, x))
        p = Pozisyon(s, yon, giris, adet, kaldirac, adet * giris / kaldirac, px(sv["sl"]),
                     px(sv["tp"]) if sv["tp"] else None, px(sv["act"]), sv["trail_pct"], sv["atr"], risk,
                     since, 0.0, dict(etiket), tepe=giris)
        self.pozlar[s] = p
        if self.olay:
            self.olay("ACILIS", p)
        if not self._koruma(p):
            self.kapat(s, t, "SL KONAMADI")
        return p

    def _pozisyon_bekle(self, s, deneme=5):
        """Piyasa emrinden sonra pozisyonu oku; borsa gec yansitabilir, 1 sn arayla birkac kez dener."""
        for _ in range(deneme):
            bp = self._borsa_pozisyon(s)
            if bp is not None:
                return bp
            time.sleep(1)
        return None

    def _acil_kapat(self, s, yon, miktar):
        try:
            self.ex.create_market_order(s, "sell" if yon == 1 else "buy", miktar, params={"reduceOnly": True})
            msg = "kapatma emri gonderildi"
        except ccxt.BaseError as e:
            msg = f"kapatma emri de basarisiz (pozisyon hic acilmadiysa normal): {str(e)[:120]}"
        if self.olay:
            self.olay("UYARI", f"{s}: emir gonderildi ama pozisyon okunamadi; {msg}. Borsadan kontrol et")

    def _koruma(self, p: Pozisyon) -> bool:
        """SL, TP ve trailing emirleri borsaya: bot kapansa bile calisirlar. SL konamazsa False
        (TP ve trailing konamazsa sadece uyari: pozisyon yine de stopla korunuyor)."""
        kapat = "sell" if p.yon == 1 else "buy"
        try:
            _dene(lambda: self.ex.create_order(p.sembol, "market", kapat, p.adet, None,
                                               params={"stopLossPrice": p.sl, "reduceOnly": True}))
        except ccxt.BaseError as e:
            if self.olay:
                self.olay("UYARI", f"SL emri konamadi ({p.sembol}), pozisyon kapatiliyor: {str(e)[:150]}")
            return False
        emirler = []
        if p.tp and self.ayar.tp_limit:
            emirler.append(("TP", "limit", p.tp, {}))           # deftere limit emir: maker komisyonu
        elif p.tp:
            emirler.append(("TP", "market", None, {"takeProfitPrice": p.tp}))
        emirler.append(("TRAILING", "market", None, {"trailingPercent": p.trail_pct, "trailingTriggerPrice": p.act}))
        for ad, tip, fiyat, ek in emirler:
            try:
                self.ex.create_order(p.sembol, tip, kapat, p.adet, fiyat, params={**ek, "reduceOnly": True})
            except ccxt.BaseError as e:
                if self.olay:
                    self.olay("UYARI", f"{ad} emri konamadi ({p.sembol}): {str(e)[:150]}")
        return True

    def kapat(self, s, t, neden):
        p = self.pozlar[s]
        try:
            self.ex.create_market_order(s, "sell" if p.yon == 1 else "buy", p.adet, params={"reduceOnly": True})
        except ccxt.BaseError as e:
            if self.olay:
                self.olay("UYARI", f"Kapatma emri hatasi ({s}), borsada zaten kapanmis olabilir: {str(e)[:120]}")
        return self._kapanis_isle(s, t, neden)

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

    def senkron(self, acik: set, fiyatlar, t):
        """acik: borsada acik pozisyonu olan semboller (motor tum botlar icin tek sorguyla bulur).
        Borsada kapanan pozisyonlari kaydet, zaman stopunu uygula."""
        for s in list(self.pozlar):
            if s not in acik:
                self._kapanis_isle(s, t, None)
                continue
            p, px = self.pozlar[s], fiyatlar.get(s)
            if px:
                p.tepe = max(p.tepe, px) if p.yon == 1 else min(p.tepe, px)
            if t - p.giris_t >= self.ayar.zaman_stopu_mum * self.ayar.tf_ms:
                self.kapat(s, t, "ZAMAN STOPU")

    def ozvarlik(self, fiyatlar) -> float:
        return self._bakiye + sum(p.yon * (fiyatlar.get(s, p.giris) - p.giris) * p.adet
                                  for s, p in self.pozlar.items())


class CanliBot:
    """Calisan bir bot: calistirma kaydindaki ayar kopyasiyla (snapshot) calisir."""

    def __init__(self, cal: dict, motor):
        self.cid, self.motor, self.ex = cal["id"], motor, motor.ex
        self.ad = cal["bot_ad"]
        snap = db.oku_json(cal["ayarlar"], {})
        self.paket = strateji_yukle(cal["strateji"], yeniden=True)
        self.ayar = ayar_olustur(self.paket, snap.get("strateji_degerleri") or {}, snap.get("bot_ayar") or {}, self.ad)
        liste = [sembol(c) for c in db.oku_json(cal["coinler"], [])]
        ex = self.ex
        self.semboller = [s for s in liste if s in ex.markets and ex.markets[s].get("active", True)]
        atlanan = [coin(s) for s in liste if s not in self.semboller]
        if atlanan:
            self.log(f"Bu borsada islem gormeyen coinler atlandi: {', '.join(atlanan)}")
        self.hata_sayisi, self.hata_bekle, self.son_islenen = {}, {}, {}
        self.hesap = DemoHesap(self.ayar, ex, self.cid, self._olay)
        self.son_durum = 0

    def log(self, msg):
        _log(self.ad, msg, self.cid)

    def _olay(self, tur, v):
        if tur == "ACILIS":
            tp = f" TP={v.tp:.6g}" if v.tp else ""
            self.log(f"ACILDI  {'LONG' if v.yon == 1 else 'SHORT':<5} {coin(v.sembol):<10} "
                     f"giris={v.giris:.6g} SL={v.sl:.6g}{tp} | {v.adet * v.giris:.0f}$ {v.kaldirac}x risk {v.risk:.2f}$")
        elif tur == "KAPANIS":
            self.log(f"KAPANDI {v['yon']:<5} {coin(v['sembol']):<10} {v['neden']:<16} "
                     f"NET={v['net']:+.2f}$ ({v['r']:+.2f}R)")
        elif tur == "LIMIT":
            self.log("GUNLUK ZARAR LIMITI doldu: bugun (UTC) yeni pozisyon acilmayacak")
        elif tur == "UYARI":
            self.log(f"UYARI {v}")

    def _mumlar(self, s, tf, t, limit):
        """Son KAPANAN mum dahil mumlar: once websocket bellegi, yoksa REST (bellegi de doldurur).
        Mum henuz hazir degilse None (sonraki turda tekrar denenir)."""
        tfm = TF_MS[tf]
        kapali = (t // tfm - 1) * tfm
        ak = self.motor.akis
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

    def giris_kontrol(self, s, t, fiyatlar):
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
        sig = self.paket.sinyaller(df, ust, a)
        yon = 1 if bool(sig["long"].iloc[-1]) else (-1 if bool(sig["short"].iloc[-1]) else 0)
        if not yon:
            return
        h, c = self.hesap, coin(s)
        yon_ad = "LONG" if yon == 1 else "SHORT"
        if self.motor.hesap_kilit:
            self.log(f"sinyal atlandi: {c} {yon_ad} (hesap geneli gunluk zarar limiti)")
            return
        h.gun_kontrol(t)
        ok, neden = h.giris_mumkun(s, yon, t)
        if not ok:
            if neden not in ("pozisyon var", "bekleme"):
                self.log(f"sinyal atlandi: {c} {yon_ad} ({neden})")
            return
        if a.funding_esik is not None:
            fr = float(self.ex.fetch_funding_rate(s).get("fundingRate") or 0)
            if (yon == 1 and fr > a.funding_esik / 100) or (yon == -1 and fr < -a.funding_esik / 100):
                self.log(f"sinyal atlandi: {c} (funding {fr * 100:+.3f}% kalabalik yonunde)")
                return
        atr_s = atr(df, a.atr_periyot)
        etiket = {"rejim": self.motor.rejim.simdi(t), "oynaklik": str(oynaklik_etiketi(df, atr_s)[-1])}
        px = fiyatlar.get(s) or float(df["c"].iloc[-1])
        if h.ac(s, yon, px, float(atr_s.iloc[-1]), t, etiket) is None:
            self.log(f"sinyal atlandi: {c} (pozisyon boyutu/bakiye yetersiz)")

    def tur(self, fiyatlar, t):
        """Ana dongunun bir turu: her coinde giris kontrolu (cikislari borsadaki emirler yapar)."""
        self.hesap.gun_kontrol(t)
        for s in list(self.semboller):
            if t < self.hata_bekle.get(s, 0):
                continue
            try:
                self.giris_kontrol(s, t, fiyatlar)
                self.hata_sayisi.pop(s, None)
            except Exception as e:
                msg = str(e)
                n = self.hata_sayisi[s] = self.hata_sayisi.get(s, 0) + 1
                self.hata_bekle[s] = t + HATA_BEKLE_SN * 1000
                kalici = "-1122" in msg or "Invalid symbol" in msg or isinstance(e, ccxt.BadSymbol)
                if (kalici or n >= 5) and s not in self.hesap.pozlar:
                    self.semboller.remove(s)
                    self.log(f"{coin(s)} listeden cikarildi (surekli hata: {msg[:100]})")
                elif n <= 3:
                    self.log(f"Hata ({coin(s)}): {msg[:150]}")
        if t - self.son_durum >= DURUM_DK * 60_000:
            self.durum(fiyatlar, t)

    def durum(self, fiyatlar, t):
        h = self.hesap
        ov = h.ozvarlik(fiyatlar)
        db.bakiye_ekle(self.cid, t, ov)
        self.son_durum = t
        net = sum(r["net"] for r in h.islemler)
        poz = ", ".join(f"{coin(s)} {'L' if p.yon == 1 else 'S'}" for s, p in h.pozlar.items())
        self.log(f"DURUM ozvarlik={ov:.2f}$ | kapanan {len(h.islemler)} islem, net {net:+.2f}$ | acik: {poz or 'yok'}")


class Motor:
    def __init__(self):
        self.pid = os.getpid()
        self.ex = None
        self.rejim = None
        self.botlar: dict = {}               # calistirma_id -> CanliBot
        self.akis = None
        self.akis_anahtar = None             # (semboller, tfler): degisince akis yeniden kurulur
        self.uyari = {"baslangic": time.time()}
        self.hesap_kilit = False
        self._son_nabiz = self._son_senkron = self._son_limit = 0.0
        self._tek_yon_ok = False

    # ---------- tek motor ----------
    def kilit_al(self) -> bool:
        """Baska bir motor canliysa False. Degilse motor kaydini bize yazar."""
        with db.islem() as c:
            r = c.execute("SELECT deger FROM ayarlar WHERE anahtar='motor'").fetchone()
            m = db.oku_json(r[0], {}) if r else {}
            if m.get("nabiz") and db.simdi() - int(m["nabiz"]) < db.MOTOR_ZAMAN_ASIMI_MS and m.get("pid") != self.pid:
                return False
            db.ayar_yaz("motor", {"pid": self.pid, "nabiz": db.simdi(), "baslangic": db.simdi()}, c)
            # onceki motordan kalan 'calisiyor' kayitlari artik calismiyor
            c.execute(f"UPDATE calistirmalar SET durum='kesildi', bitis=?, neden='motor yeniden basladi' "
                      f"WHERE durum IN ({','.join('?' * len(db.AKTIF_DURUMLAR))}) AND durum != 'baslatiliyor'",
                      (db.simdi(), *db.AKTIF_DURUMLAR))
        return True

    def _nabiz(self):
        if time.time() - self._son_nabiz >= NABIZ_SN:
            m = db.ayar_oku("motor", {}) or {}
            if m.get("pid") not in (None, self.pid):
                raise SystemExit("Baska bir motor devraldi, bu motor kapaniyor")
            m.update({"pid": self.pid, "nabiz": db.simdi(), "bot_sayisi": len(self.botlar)})
            db.ayar_yaz("motor", m)
            self._son_nabiz = time.time()

    # ---------- komutlar ----------
    def _komutlar(self):
        for k in db.bekleyen_komutlar():
            try:
                if k["tur"] == "baslat":
                    self.bot_baslat(k["calistirma_id"])
                elif k["tur"] == "durdur":
                    self.bot_durdur(k["calistirma_id"], (k["veri"] or {}).get("pozisyonlar", "birak"))
                db.komut_bitti(k["id"])
            except Exception as e:
                db.komut_bitti(k["id"], "hata")
                _log("SISTEM", f"Komut hatasi ({k['tur']} #{k['calistirma_id']}): {str(e)[:200]}")

    def _borsa(self):
        if self.ex is None:
            self.ex = demo_borsa()
            tekrar(self.ex.load_markets)
            self.rejim = Rejim(self.ex)
        return self.ex

    def _tek_yon(self):
        """Hesap one-way modda olmali (hesap geneli ayar)."""
        if self._tek_yon_ok:
            return
        try:
            if self.ex.fetch_position_mode()["hedged"]:
                self.ex.set_position_mode(False)
        except ccxt.BaseError as e:
            raise RuntimeError(f"Hesap one-way moda alinamadi: {e}. Acik pozisyon/emirleri kapatip tekrar dene.")
        self._tek_yon_ok = True

    def bot_baslat(self, cid):
        cal = db.satir("SELECT * FROM calistirmalar WHERE id=?", cid)
        if not cal or cal["durum"] != "baslatiliyor":
            return
        try:
            self._borsa()
            self._tek_yon()
            b = CanliBot(cal, self)
            b.semboller, dislanan = b.hesap.hazirla(b.semboller)
            if dislanan:
                b.log(f"UYARI: bu coinlerde zaten pozisyon var, bot dokunmayacak: {', '.join(map(coin, dislanan))}")
            if not b.semboller:
                raise RuntimeError("islem yapilabilecek coin kalmadi")
        except (Exception, SystemExit) as e:          # demo_borsa() anahtar yoksa SystemExit: motor kapanmasin
            self.ex = None if isinstance(e, SystemExit) else self.ex
            db.calistirma_durum(cid, "hata", str(e)[:300], bitti=True)
            _log(cal["bot_ad"], f"BASLATILAMADI: {str(e)[:300]}", cid)
            return
        self.botlar[cid] = b
        self._akis_guncelle()
        db.bakiye_ekle(cid, simdi_ms(), b.hesap.bakiye)
        b.son_durum = simdi_ms()
        db.calistirma_durum(cid, "calisiyor")
        a = b.ayar
        b.log(f"BASLADI | {b.paket.ad} | {a.zaman_dilimi} | {len(b.semboller)} coin | butce {a.baslangic_bakiye:.0f}$ "
              f"| risk %{a.risk_yuzde} | maks {a.maks_pozisyon} pozisyon | maks {a.maks_kaldirac}x {a.margin_modu}")

    def bot_durdur(self, cid, pozisyonlar="birak", neden=None):
        b = self.botlar.get(cid)
        if b is None:
            cal = db.satir("SELECT durum FROM calistirmalar WHERE id=?", cid)
            if cal and cal["durum"] in db.AKTIF_DURUMLAR:
                db.calistirma_durum(cid, "durdu", neden, bitti=True)
            return
        b.log("Durduruluyor...")
        fiyatlar = {}
        try:
            fiyatlar = _fiyatlar(self.ex, b.semboller)
        except Exception:
            pass
        h = b.hesap
        if h.pozlar:
            if pozisyonlar == "kapat":
                for s in list(h.pozlar):
                    try:
                        h.kapat(s, simdi_ms(), "ELLE (bot kapanisi)")
                    except Exception as e:
                        b.log(f"UYARI {coin(s)} kapatilamadi: {str(e)[:150]}")
            else:
                b.log(f"Pozisyonlar acik birakildi ({', '.join(map(coin, h.pozlar))}); "
                      f"borsadaki SL/TP/trailing emirleri korumaya devam ediyor.")
        try:
            b.durum(fiyatlar, simdi_ms())
        except Exception:
            pass
        del self.botlar[cid]
        self._akis_guncelle()
        db.calistirma_durum(cid, "durdu", neden, bitti=True)
        b.log("DURDU")

    # ---------- akis ----------
    def _akis_guncelle(self):
        semboller = sorted({s for b in self.botlar.values() for s in b.semboller})
        tfler = sorted({tf for b in self.botlar.values() for tf in (b.ayar.zaman_dilimi, b.ayar.ust_zaman_dilimi)},
                       key=lambda x: TF_MS[x])
        anahtar = (tuple(semboller), tuple(tfler))
        if anahtar == self.akis_anahtar:
            return
        eski = self.akis
        self.akis, self.akis_anahtar = None, anahtar
        if semboller:
            yeni = Akis(self.ex, semboller, tfler, log=lambda k, m: _log(k, m))
            if eski is not None:
                yeni.devral(eski)
            yeni.baslat()
            self.akis = yeni
            self.uyari = {"baslangic": time.time()}
        if eski is not None:
            eski.durdur()

    def _anlik_fiyatlar(self, semboller) -> dict:
        """Websocket fiyatlari; akis bayatsa REST'e duser (ccxt hatasini yukari iletir)."""
        akis, uyari = self.akis, self.uyari
        if akis is not None and not akis.bayat():
            if uyari.get("rest"):
                _log("SISTEM", "Websocket fiyat akisi geri geldi")
                uyari["rest"] = False
            fiyatlar = akis.fiyatlar()
            eksik = [s for s in semboller if s not in fiyatlar]       # henuz hic islem gormemis coinler
            if eksik and time.time() - uyari.get("eksik_t", 0) > HATA_BEKLE_SN:
                uyari["eksik_t"] = time.time()
                uyari["eksik"] = _fiyatlar(self.ex, eksik)
            return {**uyari.get("eksik", {}), **fiyatlar}
        if not uyari.get("rest") and time.time() - uyari.get("baslangic", 0) > 20:
            _log("SISTEM", "UYARI: websocket fiyat akisi yok, fiyatlar REST ile aliniyor")
            uyari["rest"] = True
        return _fiyatlar(self.ex, semboller)

    # ---------- hesap geneli ----------
    def _senkron(self, fiyatlar, t):
        """Tum botlarin acik pozisyonlari icin tek REST sorgusu."""
        pozlu = [s for b in self.botlar.values() for s in b.hesap.pozlar]
        if not pozlu or time.time() - self._son_senkron < SENKRON_SN:
            return
        self._son_senkron = time.time()
        acik = {p["symbol"] for p in tekrar(self.ex.fetch_positions, pozlu) if float(p.get("contracts") or 0) > 0}
        for b in list(self.botlar.values()):
            try:
                b.hesap.senkron(acik, fiyatlar, t)
            except Exception as e:
                b.log(f"Cikis kontrolu hatasi: {str(e)[:150]}")

    def _hesap_limiti(self, t):
        """Genel ayar 'hesap_gunluk_zarar_limiti' (%): hesap ozvarligi gun basina gore bu kadar duserse
        o gun (UTC) hicbir bot yeni pozisyon acmaz. Panelden degisince hemen gecerli (yeniden baslatma yok)."""
        if time.time() - self._son_limit < HESAP_LIMIT_SN:
            return
        self._son_limit = time.time()
        limit = (db.ayar_oku("genel", {}) or {}).get("hesap_gunluk_zarar_limiti")
        gun = t // GUN_MS
        d = db.ayar_oku("hesap_gun", {}) or {}
        try:
            ov = hesap_ozvarligi(self.ex)
        except Exception as e:
            _log("SISTEM", f"Hesap ozvarligi okunamadi: {str(e)[:120]}")
            return
        if d.get("gun") != gun:
            d = {"gun": gun, "bas": ov, "kilit": False}
        d["son"], d["zaman"] = ov, db.simdi()
        if limit and not d["kilit"] and d["bas"] > 0 and ov <= d["bas"] * (1 - float(limit) / 100):
            d["kilit"] = True
            _log("SISTEM", f"HESAP GUNLUK ZARAR LIMITI doldu (%{limit}: {d['bas']:.2f}$ -> {ov:.2f}$). "
                           f"Bugun (UTC) hicbir bot yeni pozisyon acmayacak.")
        db.ayar_yaz("hesap_gun", d)
        self.hesap_kilit = bool(limit) and d["kilit"]

    # ---------- ana dongu ----------
    def calistir(self):
        if not self.kilit_al():
            raise SystemExit("Baska bir motor zaten calisiyor.")
        db.eski_loglari_sil()
        _log("SISTEM", f"Motor basladi (pid {self.pid})")
        signal.signal(signal.SIGTERM, _sigterm)
        try:
            while True:
                self._nabiz()
                self._komutlar()
                if not self.botlar:
                    time.sleep(DONGU_SN)
                    continue
                t = simdi_ms()
                semboller = sorted({s for b in self.botlar.values() for s in b.semboller})
                try:
                    fiyatlar = self._anlik_fiyatlar(semboller)
                except ccxt.BaseError as e:
                    _log("SISTEM", f"Fiyatlar alinamadi, tekrar denenecek: {str(e)[:120]}")
                    self._bekle(HATA_BEKLE_SN)
                    continue
                try:
                    self._hesap_limiti(t)
                except Exception as e:
                    _log("SISTEM", f"Hesap limiti kontrol hatasi: {str(e)[:150]}")
                try:
                    self._senkron(fiyatlar, t)
                except Exception as e:
                    _log("SISTEM", f"Pozisyon senkron hatasi: {str(e)[:150]}")
                for b in list(self.botlar.values()):
                    try:
                        b.tur(fiyatlar, t)
                    except Exception as e:
                        b.log(f"Hata: {str(e)[:200]}")
                time.sleep(DONGU_SN)
        except (KeyboardInterrupt, SystemExit) as e:
            _log("SISTEM", f"Motor kapaniyor{': ' + str(e) if isinstance(e, SystemExit) and e.code else ''}. "
                           f"Pozisyonlar acik birakiliyor (SL/TP/trailing borsada).")
            for cid in list(self.botlar):
                try:
                    self.bot_durdur(cid, "birak", "motor kapandi")
                except Exception:
                    pass
            if self.akis is not None:
                self.akis.durdur()
            m = db.ayar_oku("motor", {}) or {}
            if m.get("pid") == self.pid:
                db.ayar_yaz("motor", {**m, "nabiz": None})

    def _bekle(self, sn):
        bitis = time.time() + sn
        while time.time() < bitis:
            self._nabiz()
            self._komutlar()
            time.sleep(min(1.0, max(0.0, bitis - time.time())))


def _sigterm(*_):
    raise KeyboardInterrupt        # docker stop / kill: Ctrl+C gibi duzgun kapan


def motor_calistir():
    Motor().calistir()
    sys.exit(0)
