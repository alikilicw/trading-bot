"""Motor: TEK surec, birden fazla bot.
- Panel (ya da `runner.py baslat`) calistirmalar tablosuna kayit + komutlar tablosuna 'baslat' yazar; motor alir.
- Iki mod: demo (demo.binance.com hesabinda gercek emir) ve paper (sanal islem, emir yok; core/paper.py).
- Demo botlarda her coin ayni anda tek bir calisan bota aittir (panel baslatirken kontrol eder): pozisyonlar
  karismaz, borsadaki olaylar coine gore bota baglanir. Paper botlarda coin kilidi yoktur.
- Sinyal mum kapanisinda hesaplanir, giris hemen yapilir. Demo: SL / TP / trailing emirleri borsaya konur.
- Fiyat ve mumlar kaynak basina tek websocket akisindan (core/kaynak.py) gelir; akis koparsa REST ile tamamlanir.
- Hesap geneli gunluk zarar limiti (genel ayarlar): dolunca hicbir demo bot yeni pozisyon acmaz.
- Motor kapanip acilinca calisan botlar ayni calistirma kaydiyla kaldiklari yerden devam eder.
- Portfoy stratejileri (TUR = "portfoy") core/portfoy.py'deki PortfoyBot ile calisir (ayni arayuz)."""
import os
import signal
import sys
import time
from dataclasses import asdict
from datetime import datetime

import ccxt

from . import db
from .gostergeler import atr
from .kaynak import Kaynak, mum_df
from .motor import HesapTemel, Pozisyon, boyut, kademe, pozisyon_oku, seviyeler, stop_nedeni
from .paper import PaperHesap
from .parametre import ayar_olustur, strateji_yukle
from .strateji import oynaklik_etiketi
from .veri import GUN_MS, KOK, TF_MS, coin, ms_tarih, sembol, simdi_ms, tekrar, top_coinler

DURUM_DK = 15          # bot ozet satiri + bakiye kaydi kac dakikada bir
DONGU_SN = 0.5         # ana dongu araligi (fiyatlar websocket'ten)
HATA_BEKLE_SN = 10     # akis yokken REST fiyati da alinamazsa bekleme
SENKRON_SN = 3         # demo: borsadaki pozisyonlari en fazla bu siklikta sorgula (tum botlar icin tek istek)
MUM_BEKLE_MS = 5000    # mum kapandiktan sonra websocket mesajini bu kadar bekle, gelmezse REST
NABIZ_SN = 2           # motor canli isareti
HESAP_LIMIT_SN = 60    # hesap geneli zarar limiti kontrol araligi


def _log(kaynak, msg, cid=None):
    print(f"{datetime.now():%H:%M:%S} [{kaynak}] {msg}", flush=True)
    db.log_yaz(cid, kaynak, msg)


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


def hesap_ozvarligi(ex) -> float:
    """Hesabin ozvarligi (acik K/Z dahil). totalMarginBalance yoksa USDT toplam bakiyesi."""
    bal = tekrar(ex.fetch_balance)
    info = bal.get("info") or {}
    if isinstance(info, dict) and info.get("totalMarginBalance") is not None:
        return float(info["totalMarginBalance"])
    return float((bal.get("USDT") or {}).get("total") or 0)


class DemoHesap(HesapTemel):
    """Bir botun demo borsadaki hesabi: gercek emirler, SL / TP / trailing borsada."""

    def __init__(self, ayar, ex, kaydet=None, sakla=None, olay=None):
        super().__init__(ayar, kaydet, sakla, olay)
        self.ex = ex
        self._margin_ok: set = set()          # margin modu ayarlanmis coinler (her giriste REST olmasin)
        self._kaldirac: dict = {}             # sembol -> borsada ayarli kaldirac
        self._kademeler: dict = {}            # sembol -> borsanin kaldirac kademeleri

    def serbest(self) -> float:
        bal = tekrar(self.ex.fetch_balance).get("USDT") or {}
        borsa = float(bal.get("free") or 0)
        return min(self.bakiye - sum(p.marjin for p in self.pozlar.values()), borsa)

    def hazirla(self, semboller, kayitli: dict):
        """kayitli: motor yeniden basladiysa calistirmanin acik pozisyonlari; borsada hala aciksa devralinir,
        kapanmissa kaydedilir. Pozisyonu olan diger coinler dislanir (bot dokunmaz); bosta kalmis eski emirler
        silinir. Doner: (islem yapilacak semboller, dislanan semboller)."""
        sorgu = sorted(set(semboller) | set(kayitli))
        acik = {p["symbol"]: p for p in tekrar(self.ex.fetch_positions, sorgu) if float(p.get("contracts") or 0) > 0}
        for s, p in kayitli.items():
            self.pozlar[s] = p
            if s not in acik or (acik[s].get("side") or "long").lower() != ("long" if p.yon == 1 else "short"):
                self._kapanis_isle(s, simdi_ms(), None)           # motor kapaliyken kapanmis
        for s in semboller:
            if s not in acik:
                self._iptal(s)
        dislanan = sorted(s for s in acik if s not in self.pozlar)
        return [s for s in semboller if s not in dislanan], dislanan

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
        notional, kaldirac, risk = boyut(a, self.bakiye, serbest, sv["stop_pct"])
        sinir = self._kaldirac_siniri(s, notional)
        if sinir and sinir < kaldirac:           # dusuk kaldiracla marjin artar: boyut yeniden hesaplanir
            notional, kaldirac, risk = boyut(a, self.bakiye, serbest, sv["stop_pct"], sinir)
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
        self._acildi(p)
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
            p.sl_emir = self._stop_emri(p, p.sl)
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

    def _stop_emri(self, p: Pozisyon, fiyat) -> str:
        o = _dene(lambda: self.ex.create_order(p.sembol, "market", "sell" if p.yon == 1 else "buy", p.adet, None,
                                               params={"stopLossPrice": fiyat, "reduceOnly": True}))
        return (o or {}).get("id")

    def _sl_tasi(self, p: Pozisyon, no: int, sl: float):
        """Kademeli stop: once yeni SL emri konur, sonra eskisi iptal edilir (arada korumasiz an olmasin).
        Yeni emir konamazsa eski SL gecerli kalir; bu kademe tekrar denenmez."""
        p.kademe = no
        sl = float(self.ex.price_to_precision(p.sembol, sl))
        if sl == p.sl:
            self.pozlari_sakla()
            return
        try:
            yeni = self._stop_emri(p, sl)
        except ccxt.BaseError as e:
            self.pozlari_sakla()
            if self.olay:
                self.olay("UYARI", f"{p.sembol}: SL {sl:.6g} seviyesine tasinamadi, eski SL gecerli: {str(e)[:120]}")
            return
        eski, p.sl, p.sl_emir = p.sl_emir, sl, yeni
        self.pozlari_sakla()
        if self.olay:
            self.olay("KADEME", p)
        if eski:
            try:
                self.ex.cancel_order(eski, p.sembol, {"trigger": True})
            except ccxt.BaseError as e:
                if self.olay:
                    self.olay("UYARI", f"{p.sembol}: eski SL emri iptal edilemedi (iki SL var, ilki tetiklenince "
                                       f"pozisyon kapanir): {str(e)[:120]}")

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
                neden = stop_nedeni(p)
            elif p.tp and abs(cikis - p.tp) <= tol:
                neden = "TAKE PROFIT"
            elif brut >= 0:
                neden = "TRAILING STOP"
            else:
                neden = "BORSADA KAPANDI"
        return self.kapanis_kaydet(p, cikis, t, neden, brut, kom)

    def senkron(self, acik: set, fiyatlar, t):
        """acik: borsada acik pozisyonu olan semboller (motor tum botlar icin tek sorguyla bulur).
        Borsada kapanan pozisyonlari kaydet, kademeli stopu ve zaman stopunu uygula."""
        for s in list(self.pozlar):
            if s not in acik:
                self._kapanis_isle(s, t, None)
                continue
            p, px = self.pozlar[s], fiyatlar.get(s)
            if px:
                p.tepe = max(p.tepe, px) if p.yon == 1 else min(p.tepe, px)
            k = kademe(self.ayar, p, px) if px else None
            if k:
                self._sl_tasi(p, *k)
            if t - p.giris_t >= self.ayar.zaman_stopu_mum * self.ayar.tf_ms:
                self.kapat(s, t, "ZAMAN STOPU")


class CanliBot:
    """Calisan bir bot: calistirma kaydindaki ayar kopyasiyla (snapshot) calisir. Kayitta onceki islemler ve
    acik pozisyonlar varsa (motor yeniden basladi) kaldigi yerden devam eder."""

    portfoy = False

    def __init__(self, cal: dict, motor, paket=None):
        self.cid, self.motor, self.ad = cal["id"], motor, cal["bot_ad"]
        snap = db.oku_json(cal["ayarlar"], {})
        self.paket = paket or strateji_yukle(cal["strateji"], kopya=True)
        self.ayar = ayar_olustur(self.paket, snap.get("strateji_degerleri") or {}, snap.get("bot_ayar") or {}, self.ad)
        self.paper = self.ayar.mod == "paper"
        self.kaynak = self.ayar.fiyat_kaynagi if self.paper else "demo"
        self.veri = motor.kaynak(self.kaynak)              # fiyat, mum, borsa bilgisi (anahtarsiz)
        liste = [sembol(c) for c in db.oku_json(cal["coinler"], [])]
        mk = self.veri.ex.markets
        self.semboller = [s for s in liste if s in mk and mk[s].get("active", True)]
        atlanan = [coin(s) for s in liste if s not in self.semboller]
        if atlanan:
            self.log(f"Bu borsada islem gormeyen coinler atlandi: {', '.join(atlanan)}")
        self.hata_sayisi, self.hata_bekle, self.son_islenen = {}, {}, {}
        kaydet = lambda rec: db.islem_ekle(self.cid, rec)
        sakla = lambda pozlar: db.pozisyon_yaz(self.cid, {s: asdict(p) for s, p in pozlar.items()})
        if self.paper:
            self.hesap = PaperHesap(self.ayar, self.veri.ex, kaydet, sakla, self._olay)
        else:
            self.hesap = DemoHesap(self.ayar, motor.emir_borsasi(), kaydet, sakla, self._olay)
        self.hesap.gecmis_yukle(db.islemler(self.cid), simdi_ms())
        self.coin_yenileme = simdi_ms() + GUN_MS           # dinamik coin listesi: gunde bir
        self.kayitli = {s: pozisyon_oku(d) for s, d in (db.oku_json(cal.get("pozisyonlar"), {}) or {}).items()}
        self.son_durum = 0

    def izlenen(self) -> set:
        """Fiyati izlenen semboller: islem yapilan coinler + acik pozisyonlar."""
        return set(self.semboller) | set(self.hesap.pozlar)

    def zaman_dilimleri(self) -> tuple:
        return self.ayar.zaman_dilimi, self.ayar.ust_zaman_dilimi

    def hazirla(self, devam: bool):
        self.semboller, dislanan = self.hesap.hazirla(self.semboller, self.kayitli)
        if dislanan:
            self.log(f"UYARI: bu coinlerde zaten pozisyon var, bot dokunmayacak: {', '.join(map(coin, dislanan))}")
        if not self.semboller and not self.hesap.pozlar:
            raise RuntimeError("islem yapilabilecek coin kalmadi")

    def baslangic_logu(self, devam: bool):
        a, h = self.ayar, self.hesap
        mod = f"paper ({self.kaynak} fiyatlari)" if self.paper else "demo"
        self.log(f"{'DEVAM EDIYOR' if devam else 'BASLADI'} | {mod} | {self.paket.ad} | {a.zaman_dilimi} | "
                 f"{len(self.semboller)} coin | butce {a.baslangic_bakiye:.0f}$ | risk %{a.risk_yuzde} | "
                 f"maks {a.maks_pozisyon} pozisyon | maks {a.maks_kaldirac}x {a.margin_modu}")
        if devam:
            self.log(f"Bakiye {h.bakiye:.2f}$ ({len(h.islemler)} kapanan islem), acik pozisyon: "
                     f"{', '.join(map(coin, h.pozlar)) or 'yok'}")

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
        elif tur == "KADEME":
            self.log(f"KADEME  {coin(v.sembol):<10} {v.kademe}. kademe: SL -> {v.sl:.6g}")
        elif tur == "FREN":
            self.log(f"ZARAR FRENI: ust uste {self.ayar.fren_zarar_serisi} zarar, {ms_tarih(v)} (UTC) saatine kadar "
                     f"yeni pozisyon acilmayacak")
        elif tur == "LIMIT":
            self.log("GUNLUK ZARAR LIMITI doldu: bugun (UTC) yeni pozisyon acilmayacak")
        elif tur == "UYARI":
            self.log(f"UYARI {v}")

    def _mumlar(self, s, tf, t, limit):
        """Son KAPANAN mum dahil mumlar: once websocket bellegi, yoksa REST (bellegi de doldurur).
        Mum henuz hazir degilse None (sonraki turda tekrar denenir)."""
        tfm = TF_MS[tf]
        kapali = (t // tfm - 1) * tfm
        ak = self.veri.akis
        if ak is not None:
            df = ak.mumlar(s, tf, kapali)
            if df is not None:
                return df
            if ak.mum_bekleniyor(s, tf, kapali) and t - (kapali + tfm) < MUM_BEKLE_MS:
                return None                        # kapanis mesaji yolda
        if t - (kapali + tfm) < 3000:
            return None                            # REST'te mum yeni kapandi, kesinlessin
        df = mum_df(tekrar(self.veri.ex.fetch_ohlcv, s, tf, limit=limit))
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
        if not self.paper and self.motor.hesap_kilit:
            self.log(f"sinyal atlandi: {c} {yon_ad} (hesap geneli gunluk zarar limiti)")
            return
        h.gun_kontrol(t)
        ok, neden = h.giris_mumkun(s, yon, t)
        if not ok:
            if neden not in ("pozisyon var", "bekleme"):
                self.log(f"sinyal atlandi: {c} {yon_ad} ({neden})")
            return
        if a.funding_esik is not None:
            fr = float(self.veri.ex.fetch_funding_rate(s).get("fundingRate") or 0)
            if (yon == 1 and fr > a.funding_esik / 100) or (yon == -1 and fr < -a.funding_esik / 100):
                self.log(f"sinyal atlandi: {c} (funding {fr * 100:+.3f}% kalabalik yonunde)")
                return
        atr_s = atr(df, a.atr_periyot)
        etiket = {"rejim": self.veri.rejim.simdi(t), "oynaklik": str(oynaklik_etiketi(df, atr_s)[-1])}
        px = fiyatlar.get(s) or float(df["c"].iloc[-1])
        if h.ac(s, yon, px, float(atr_s.iloc[-1]), t, etiket) is None:
            self.log(f"sinyal atlandi: {c} (pozisyon boyutu/bakiye yetersiz)")

    def coinleri_yenile(self):
        """Dinamik coin listesi (coin_tanimi): hacme gore yeniden secilir. Calisan baska bir demo botta olan coin
        atlanir. Listeden cikan coinde acik pozisyon varsa kapanana kadar yonetilir, yeni giris acilmaz."""
        try:
            yeni = [sembol(c) for c in top_coinler(self.ayar.coin_tanimi, self.kaynak)]
        except Exception as e:
            self.log(f"Coin listesi yenilenemedi, eski liste devam: {str(e)[:150]}")
            return
        kilitli = set() if self.paper else {
            sembol(c) for a in db.aktif_calistirmalar() if a["id"] != self.cid and a["mod"] == "demo" for c in a["coinler"]}
        mk = self.veri.ex.markets
        eklenen = [s for s in yeni if s not in self.semboller and s not in kilitli and s in mk]
        cikan = [s for s in self.semboller if s not in yeni]
        dislanan = []
        if eklenen:
            eklenen, dislanan = self.hesap.hazirla(eklenen, {})   # demo: pozisyonu olan coine dokunma
        self.semboller = [s for s in self.semboller if s not in cikan] + eklenen
        atlanan = sorted(set(yeni) & kilitli - set(self.semboller)) + dislanan
        if eklenen or cikan:
            self.log(f"Coin listesi yenilendi ({self.ayar.coin_tanimi}): +{', '.join(map(coin, eklenen)) or '-'} | "
                     f"-{', '.join(map(coin, cikan)) or '-'}" + (f" | atlanan: {', '.join(map(coin, atlanan))}"
                                                                   if atlanan else ""))
            db.calistirma_coinler(self.cid, sorted(coin(s) for s in self.izlenen()))
            self.motor._akis_guncelle()

    def tur(self, fiyatlar, t):
        """Ana dongunun bir turu: her coinde giris kontrolu (cikislar: Motor._cikislar)."""
        self.hesap.gun_kontrol(t)
        if self.ayar.coin_tanimi and t >= self.coin_yenileme:
            self.coin_yenileme = t + GUN_MS
            self.coinleri_yenile()
        for s in list(self.semboller):
            if t < self.hata_bekle.get(s, 0):
                continue
            self.motor.nabiz()          # coin basina REST (ilk tur, akis kopuk) uzun surebilir: motor olu sanilmasin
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
        h.pozlari_sakla()                          # paper: en iyi fiyat / trailing durumu da kalici olsun
        self.son_durum = t
        net = sum(r["net"] for r in h.islemler)
        poz = ", ".join(f"{coin(s)} {'L' if p.yon == 1 else 'S'}" for s, p in h.pozlar.items())
        self.log(f"DURUM ozvarlik={ov:.2f}$ | kapanan {len(h.islemler)} islem, net {net:+.2f}$ | acik: {poz or 'yok'}")


class Motor:
    def __init__(self):
        self.pid = os.getpid()
        self.demo = None                     # emir gonderen (anahtarli) demo baglantisi; sadece demo botlar icin
        self.kaynaklar: dict = {}            # 'demo' | 'gercek' -> Kaynak (fiyat / mum, anahtarsiz)
        self.botlar: dict = {}               # calistirma_id -> CanliBot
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
            # yarim kalmis durdurma: bot durmus sayilir ('calisiyor' kayitlar devam eder, bkz. calistir)
            c.execute("UPDATE calistirmalar SET durum='durdu', bitis=?, neden='motor yeniden basladi' "
                      "WHERE durum='durduruluyor'", (db.simdi(),))
        return True

    def nabiz(self):
        """Motor canli isareti (en fazla NABIZ_SN'de bir yazar). Uzun isler arasinda da cagrilir: isaret
        MOTOR_ZAMAN_ASIMI_MS'den eski kalirsa panel motoru olu sayip yenisini baslatir."""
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
                self.nabiz()
            except Exception as e:
                db.komut_bitti(k["id"], "hata")
                _log("SISTEM", f"Komut hatasi ({k['tur']} #{k['calistirma_id']}): {str(e)[:200]}")

    # ---------- borsa baglantilari ----------
    def kaynak(self, ad) -> Kaynak:
        if ad not in self.kaynaklar:
            self.kaynaklar[ad] = Kaynak(ad, log=_log)
        return self.kaynaklar[ad]

    def emir_borsasi(self):
        """Anahtarli demo baglantisi. Hesap one-way modda olmali (hesap geneli ayar)."""
        if self.demo is None:
            ex = demo_borsa()                         # anahtar yoksa SystemExit
            tekrar(ex.load_markets)
            self.demo = ex
        if not self._tek_yon_ok:
            try:
                if self.demo.fetch_position_mode()["hedged"]:
                    self.demo.set_position_mode(False)
            except ccxt.BaseError as e:
                raise RuntimeError(f"Hesap one-way moda alinamadi: {e}. Acik pozisyon/emirleri kapatip tekrar dene.")
            self._tek_yon_ok = True
        return self.demo

    # ---------- botlar ----------
    def bot_baslat(self, cid):
        """'baslatiliyor' kaydi: yeni baslatma. 'calisiyor' kaydi: motor yeniden basladi, kaldigi yerden devam."""
        cal = db.satir("SELECT * FROM calistirmalar WHERE id=?", cid)
        if not cal or cal["durum"] not in ("baslatiliyor", "calisiyor"):
            return
        devam = cal["durum"] == "calisiyor"
        try:
            paket = strateji_yukle(cal["strateji"], kopya=True)
            if paket.portfoy:
                from .portfoy import PortfoyBot
                b = PortfoyBot(cal, self, paket)
            else:
                b = CanliBot(cal, self, paket)
            b.hazirla(devam)
        except (Exception, SystemExit) as e:          # demo_borsa() anahtar yoksa SystemExit: motor kapanmasin
            db.calistirma_durum(cid, "hata", str(e)[:300], bitti=True)
            _log(cal["bot_ad"], f"BASLATILAMADI: {str(e)[:300]}", cid)
            return
        self.botlar[cid] = b
        self._akis_guncelle()
        if not devam:
            db.bakiye_ekle(cid, simdi_ms(), b.hesap.bakiye)
        b.son_durum = simdi_ms()
        db.calistirma_durum(cid, "calisiyor")
        b.baslangic_logu(devam)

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
            fiyatlar = b.veri.fiyatlar(sorted(b.izlenen()))
        except Exception:
            pass
        h = b.hesap
        if b.portfoy:
            if h.pozlar:
                b.log("Portfoy botu: tum pozisyonlar kapatiliyor (yarim portfoy korumasiz kalmasin)")
                b.hepsini_kapat(fiyatlar, simdi_ms())
        elif h.pozlar:
            if pozisyonlar == "kapat" or b.paper:       # sanal pozisyon bot olmadan yasayamaz
                if b.paper:
                    h.son_fiyat.update(fiyatlar)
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

    # ---------- akis / fiyatlar ----------
    def _akis_guncelle(self):
        for ad, k in self.kaynaklar.items():
            botlar = [b for b in self.botlar.values() if b.kaynak == ad]
            k.akis_guncelle({s for b in botlar for s in b.izlenen()},
                            {tf for b in botlar for tf in b.zaman_dilimleri()})

    def _piyasa(self) -> dict:
        """Kaynak basina (fiyatlar, son turdan beri en dusuk / en yuksek fiyatlar)."""
        out = {}
        for ad, k in self.kaynaklar.items():
            semboller = {s for b in self.botlar.values() if b.kaynak == ad for s in b.izlenen()}
            if semboller:
                out[ad] = (k.fiyatlar(sorted(semboller)), k.araliklar())
        return out

    # ---------- cikislar ----------
    def _cikislar(self, piyasa, t):
        """Paper: cikislari motor uygular (her turda). Demo: cikislari borsadaki emirler yapar; burada kapananlar
        kaydedilir ve zaman stopu uygulanir (tum demo botlar icin tek REST sorgusu, en fazla SENKRON_SN'de bir)."""
        for b in self.botlar.values():
            if b.paper and not b.portfoy and b.hesap.pozlar:
                try:
                    b.hesap.senkron(*piyasa.get(b.kaynak, ({}, {})), t)
                except Exception as e:
                    b.log(f"Cikis kontrolu hatasi: {str(e)[:150]}")
        demo = [b for b in self.botlar.values() if not b.paper and not b.portfoy and b.hesap.pozlar]
        if not demo or time.time() - self._son_senkron < SENKRON_SN:
            return
        self._son_senkron = time.time()
        pozlu = [s for b in demo for s in b.hesap.pozlar]
        acik = {p["symbol"] for p in tekrar(self.demo.fetch_positions, pozlu) if float(p.get("contracts") or 0) > 0}
        fiyatlar = piyasa.get("demo", ({}, {}))[0]
        for b in demo:
            try:
                b.hesap.senkron(acik, fiyatlar, t)
            except Exception as e:
                b.log(f"Cikis kontrolu hatasi: {str(e)[:150]}")

    # ---------- hesap geneli ----------
    def _hesap_limiti(self, t):
        """Genel ayar 'hesap_gunluk_zarar_limiti' (%): demo hesap ozvarligi gun basina gore bu kadar duserse
        o gun (UTC) hicbir demo bot yeni pozisyon acmaz. Panelden degisince hemen gecerli (yeniden baslatma yok)."""
        if self.demo is None or time.time() - self._son_limit < HESAP_LIMIT_SN:
            return
        self._son_limit = time.time()
        limit = (db.ayar_oku("genel", {}) or {}).get("hesap_gunluk_zarar_limiti")
        gun = t // GUN_MS
        d = db.ayar_oku("hesap_gun", {}) or {}
        try:
            ov = hesap_ozvarligi(self.demo)
        except Exception as e:
            _log("SISTEM", f"Hesap ozvarligi okunamadi: {str(e)[:120]}")
            return
        if d.get("gun") != gun:
            d = {"gun": gun, "bas": ov, "kilit": False}
        d["son"], d["zaman"] = ov, db.simdi()
        if limit and not d["kilit"] and d["bas"] > 0 and ov <= d["bas"] * (1 - float(limit) / 100):
            d["kilit"] = True
            _log("SISTEM", f"HESAP GUNLUK ZARAR LIMITI doldu (%{limit}: {d['bas']:.2f}$ -> {ov:.2f}$). "
                           f"Bugun (UTC) hicbir demo bot yeni pozisyon acmayacak.")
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
            for r in db.satirlar("SELECT id FROM calistirmalar WHERE durum='calisiyor' ORDER BY id"):
                self.bot_baslat(r["id"])                    # onceki motordan kalan botlar: devam
                self.nabiz()
            while True:
                self.nabiz()
                self._komutlar()
                if not self.botlar:
                    time.sleep(DONGU_SN)
                    continue
                t = simdi_ms()
                try:
                    piyasa = self._piyasa()
                except ccxt.BaseError as e:
                    _log("SISTEM", f"Fiyatlar alinamadi, tekrar denenecek: {str(e)[:120]}")
                    self._bekle(HATA_BEKLE_SN)
                    continue
                try:
                    self._hesap_limiti(t)
                except Exception as e:
                    _log("SISTEM", f"Hesap limiti kontrol hatasi: {str(e)[:150]}")
                try:
                    self._cikislar(piyasa, t)
                except Exception as e:
                    _log("SISTEM", f"Pozisyon senkron hatasi: {str(e)[:150]}")
                for b in list(self.botlar.values()):
                    try:
                        b.tur(piyasa.get(b.kaynak, ({}, {}))[0], t)
                    except Exception as e:
                        b.log(f"Hata: {str(e)[:200]}")
                time.sleep(DONGU_SN)
        except (KeyboardInterrupt, SystemExit) as e:
            _log("SISTEM", f"Motor kapaniyor{': ' + str(e) if isinstance(e, SystemExit) and e.code else ''}. "
                           f"Calisan botlar motor yeniden baslayinca kaldiklari yerden devam eder "
                           f"(demo pozisyonlarini borsadaki SL/TP/trailing korur).")
            for b in self.botlar.values():
                try:
                    b.hesap.pozlari_sakla()
                except Exception:
                    pass
            for k in self.kaynaklar.values():
                k.durdur()
            m = db.ayar_oku("motor", {}) or {}
            if m.get("pid") == self.pid:
                db.ayar_yaz("motor", {**m, "nabiz": None})

    def _bekle(self, sn):
        bitis = time.time() + sn
        while time.time() < bitis:
            self.nabiz()
            self._komutlar()
            time.sleep(min(1.0, max(0.0, bitis - time.time())))


def _sigterm(*_):
    raise KeyboardInterrupt        # docker stop / kill: Ctrl+C gibi duzgun kapan


def motor_calistir():
    Motor().calistir()
    sys.exit(0)
