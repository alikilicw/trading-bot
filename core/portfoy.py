"""Portfoy botu: TUR = "portfoy" olan stratejiler (ornek: stratejiler/funding_kesit.py).
Sinyal motorundan (core/canli.py CanliBot) farki: mum kapanisi / SL / TP yok. Bot basladiginda hemen, sonra her
`rebalans_gun` gunde bir 00:00 UTC'de strateji coinlere hedef agirlik verir (agirliklar()), motor tum pozisyonlari
hedef buyukluge getirir: toplam pozisyon = ozvarlik x kaldirac. Arada pozisyonlar fiyatla kayar.
- Paper: sanal islem (komisyon + kayma tahmini), funding gercek funding gecmisinden saatlik islenir.
- Demo: demo hesapta piyasa emirleri, margin her zaman cross. Funding hesaptaki gercek funding kayitlarindan.
- Sinyalin funding verisi: fiyat_kaynagi 'demo' ise demo borsadan, degilse gercek Binance'ten (anahtarsiz).
- Kayit: azaltilan / kapanan her pozisyon parcasi bir islem (islemler tablosu). Acik pozisyonlar + takvim
  calistirmalar.pozisyonlar'da (_meta): motor yeniden baslarsa yeniden giris YAPILMAZ, takvim kaldigi yerden
  devam eder, kacirilan rebalans hemen yapilir.
- Hesap geneli gunluk zarar limiti (demo) doluysa o gunun rebalansi atlanir (ertesi gun 00:00 UTC tekrar denenir),
  acik pozisyonlara dokunulmaz.
- Bot durdurulunca (paper ve demo) tum pozisyonlar kapatilir: yarim kalmis piyasa-notr portfoy korumasizdir."""
import math
import time
from dataclasses import asdict, dataclass, fields

import ccxt
import pandas as pd

from . import db
from .parametre import ayar_olustur
from .veri import GUN_MS, coin, ms_tarih, sembol, simdi_ms, tekrar

DURUM_DK = 15
FON_SN = 3600              # funding odemelerini en fazla bu siklikta isle
REBALANS_GECIKME_MS = 60_000   # 00:00 UTC funding'i yayinlansin diye rebalans 00:01'de
ESIK = 0.02                # hedeften bu orandan az sapma: esitleme emri gonderilmez (gereksiz komisyon)


@dataclass
class PPoz:
    sembol: str
    yon: int                 # +1 LONG, -1 SHORT
    adet: float              # pozitif
    giris: float             # ortalama giris fiyati
    giris_t: int
    komisyon: float = 0.0    # henuz gerceklesmemis (acik kisma ait) giris komisyonu
    funding: float = 0.0     # acik kisma ait odenen funding (+ = odendi)


def _poz_oku(d: dict) -> PPoz:
    alanlar = {f.name for f in fields(PPoz)}
    return PPoz(**{k: v for k, v in d.items() if k in alanlar})


def sonraki_rebalans(t: int, gun: int) -> int:
    """t aninda rebalans yapildiysa bir sonraki: en az (gun - 1) tam gun sonra gelen ilk 00:00 UTC (+1 dk).
    Ornek gun=3: Pazartesi 14:00 -> Persembe 00:01; Persembe 00:01 -> Pazar 00:01."""
    return (t + (gun - 1) * GUN_MS) // GUN_MS * GUN_MS + GUN_MS + REBALANS_GECIKME_MS


class PortfoyHesap:
    """Bakiye = butce + gerceklesen net; ozvarlik = bakiye + acik K/Z - acik pozisyonlarin birikmis maliyeti."""

    def __init__(self, ayar, ex, emir=None, kaydet=None, sakla=None, olay=None):
        self.ayar, self.ex, self.emir = ayar, ex, emir          # emir: anahtarli demo borsasi (paper: None)
        self.bakiye = float(ayar.baslangic_bakiye)
        self.pozlar: dict = {}
        self.islemler: list = []
        self.meta: dict = {}
        self.kaydet, self.sakla_fn, self.olay = kaydet, sakla, olay
        self._hazir: set = set()                                # demo: margin/kaldirac ayarlanmis semboller

    @property
    def paper(self):
        return self.emir is None

    @property
    def piyasa(self):
        return (self.ex if self.paper else self.emir).markets

    def gecmis_yukle(self, kayitlar):
        for r in kayitlar:
            self.islemler.append(r)
            self.bakiye += r["net"]

    def pozlari_sakla(self):
        if self.sakla_fn:
            self.sakla_fn({"_meta": self.meta, **{s: asdict(p) for s, p in self.pozlar.items()}})

    def ozvarlik(self, fiyatlar) -> float:
        return self.bakiye + sum(p.yon * (fiyatlar.get(s, p.giris) - p.giris) * p.adet - p.komisyon - p.funding
                                 for s, p in self.pozlar.items())

    # ---------- emir ----------
    def _demo_hazirla(self, s):
        if s in self._hazir:
            return
        ex = self.emir
        try:
            ex.set_margin_mode("cross", s)
        except ccxt.BaseError as e:
            if "No need to change" not in str(e):
                raise
        kald = min(20, max(2, math.ceil(2 * self.ayar.kaldirac)))   # cross: risk toplam bakiyeye bagli; bu sadece
        for k in (kald, 10, 5, 2):                                  # baglanan baslangic marjinini belirler
            try:
                ex.set_leverage(k, s)
                break
            except ccxt.BaseError:
                continue
        self._hazir.add(s)

    def _doldur(self, s, taraf, miktar, fiyat, azalt):
        """Doner: (dolan miktar, ortalama fiyat, komisyon USDT)."""
        a = self.ayar
        if self.paper:
            px = fiyat * (1 + (a.kayma if taraf == "buy" else -a.kayma))
            return miktar, px, miktar * px * a.komisyon
        self._demo_hazirla(s)
        o = self.emir.create_market_order(s, taraf, miktar, params={"reduceOnly": True} if azalt else {})
        if not o.get("average") or not o.get("filled"):
            time.sleep(0.5)
            try:
                o = tekrar(self.emir.fetch_order, o["id"], s)
            except ccxt.BaseError:
                pass
        dolan = float(o.get("filled") or miktar)
        px = float(o.get("average") or o.get("price") or fiyat)
        fee = o.get("fee") or {}
        kom = float(fee["cost"]) if fee.get("cost") is not None and fee.get("currency") == "USDT" \
            else dolan * px * a.komisyon
        return dolan, px, kom

    def _miktar(self, s, notional, fiyat) -> float:
        try:
            return float(self.ex.amount_to_precision(s, abs(notional) / fiyat))
        except ccxt.InvalidOrder:
            return 0.0

    def _min_cost(self, s) -> float:
        return max(5.0, ((self.piyasa.get(s, {}).get("limits") or {}).get("cost") or {}).get("min") or 5.0)

    def _gerceklestir(self, p: PPoz, miktar, cikis, kom, t, neden):
        """p'nin `miktar` kadarlik kismi kapandi: islem kaydi, bakiye."""
        oran = min(1.0, miktar / p.adet) if p.adet else 1.0
        giris_kom, fon = p.komisyon * oran, p.funding * oran
        brut = p.yon * (cikis - p.giris) * miktar
        net = brut - giris_kom - kom - fon
        rec = {"sembol": p.sembol, "yon": "LONG" if p.yon == 1 else "SHORT",
               "giris_zamani": ms_tarih(p.giris_t), "cikis_zamani": ms_tarih(t),
               "giris": round(p.giris, 8), "cikis": round(cikis, 8), "adet": miktar,
               "notional": round(miktar * p.giris, 2), "kaldirac": self.ayar.kaldirac,
               "sl": None, "tp": None, "trail_baslangic": None, "trail_pct": None, "atr": None,
               "neden": neden, "brut_kz": round(brut, 4), "komisyon": round(giris_kom + kom, 4),
               "funding": round(fon, 4), "net": round(net, 4), "risk": 0.0, "r": 0.0,
               "sure_saat": round((t - p.giris_t) / 3_600_000, 2), "rejim": "", "oynaklik": "",
               "giris_t": int(p.giris_t), "cikis_t": int(t), "mfe_atr": None}
        p.adet -= miktar
        p.komisyon -= giris_kom
        p.funding -= fon
        if p.adet <= 1e-12 or oran >= 1.0:
            self.pozlar.pop(p.sembol, None)
        self.islemler.append(rec)
        self.bakiye += net
        if self.kaydet:
            self.kaydet(rec)
        if self.olay:
            self.olay("KAPANIS", rec)
        return rec

    def hedefe_getir(self, s, hedef: float, fiyat: float, t: int, neden="REBALANS") -> str:
        """Pozisyonu isaretli hedef buyukluge (USDT) getirir. Doner: yapilan is (log icin) ya da ''."""
        p = self.pozlar.get(s)
        mevcut = p.yon * p.adet * fiyat if p else 0.0
        yon = (hedef > 0) - (hedef < 0)
        if p and yon == p.yon and abs(hedef - mevcut) < max(ESIK * abs(hedef), self._min_cost(s)):
            return ""                                           # zaten hedefe yakin
        if p and yon != p.yon:                                  # kapat (yon degisti ya da listeden cikti)
            dolan, px, kom = self._doldur(s, "sell" if p.yon == 1 else "buy", p.adet, fiyat, True)
            ek = "" if neden != "REBALANS" else " (listeden cikti)" if yon == 0 else " (yon degisti)"
            self._gerceklestir(p, p.adet, px, kom, t, neden + ek)
            p, mevcut = None, 0.0
        if yon == 0:
            return "kapatildi"
        fark = hedef - mevcut                                   # isaretli
        miktar = self._miktar(s, fark, fiyat)
        if miktar <= 0 or miktar * fiyat < self._min_cost(s):
            return "" if p else f"ACILAMADI (hedef {abs(hedef):.0f}$ borsa alt sinirinin altinda)"
        if p and (fark > 0) != (p.yon > 0):                     # azalt
            miktar = min(miktar, p.adet)
            dolan, px, kom = self._doldur(s, "sell" if p.yon == 1 else "buy", miktar, fiyat, True)
            self._gerceklestir(p, dolan, px, kom, t, neden + " (azaltma)")
            return f"azaltildi {dolan * px:.0f}$"
        dolan, px, kom = self._doldur(s, "buy" if yon == 1 else "sell", miktar, fiyat, False)
        if p:                                                   # buyut: ortalama giris
            p.giris = (p.giris * p.adet + px * dolan) / (p.adet + dolan)
            p.adet += dolan
            p.komisyon += kom
            return f"buyutuldu +{dolan * px:.0f}$"
        self.pozlar[s] = PPoz(s, yon, dolan, px, t, kom)
        return f"acildi {dolan * px:.0f}$"

    # ---------- funding ----------
    def funding_isle(self, fon_ex, fiyatlar, t):
        """Son islenen zamandan t'ye kadar acik pozisyonlarin funding'i. Paper: fon_ex'in funding gecmisinden
        tahmin (guncel fiyatla). Demo: hesabin gercek funding kayitlari (income)."""
        bas = int(self.meta.get("son_fon_t") or t)
        for s, p in self.pozlar.items():
            alt = max(bas, p.giris_t)
            if self.paper:
                tarih = tekrar(fon_ex.fetch_funding_rate_history, s, since=alt + 1, limit=200)
                px = fiyatlar.get(s, p.giris)
                for r in tarih:
                    if alt < r["timestamp"] <= t:
                        p.funding += p.yon * p.adet * px * float(r["fundingRate"])
            else:
                for r in tekrar(self.emir.fetch_funding_history, s, since=alt + 1, limit=200):
                    if alt < r["timestamp"] <= t:
                        p.funding -= float(r["amount"])          # income: + alinan, - odenen
        self.meta["son_fon_t"] = t
        self.pozlari_sakla()


class PortfoyBot:
    """Motorun calistirdigi portfoy botu. CanliBot ile ayni arayuz: izlenen, tur, durum, log, hazirla."""
    portfoy = True

    def __init__(self, cal: dict, motor, paket):
        self.cid, self.motor, self.ad, self.paket = cal["id"], motor, cal["bot_ad"], paket
        snap = db.oku_json(cal["ayarlar"], {})
        self.ayar = ayar_olustur(paket, snap.get("strateji_degerleri") or {}, snap.get("bot_ayar") or {}, self.ad)
        a = self.ayar
        self.paper = a.mod == "paper"
        self.kaynak = "gercek" if self.paper and a.fiyat_kaynagi == "gercek" else "demo"    # fiyat
        self.fon_kaynak = "demo" if a.fiyat_kaynagi == "demo" else "gercek"                 # sinyalin funding'i
        self.veri = motor.kaynak(self.kaynak)
        self.fon_veri = motor.kaynak(self.fon_kaynak)
        liste = [sembol(c) for c in db.oku_json(cal["coinler"], [])]
        mk = self.veri.ex.markets
        self.semboller = [s for s in liste if s in mk and mk[s].get("active", True)]
        atlanan = [coin(s) for s in liste if s not in self.semboller]
        if atlanan:
            self.log(f"Bu borsada islem gormeyen coinler atlandi: {', '.join(atlanan)}")
        kaydet = lambda rec: db.islem_ekle(self.cid, rec)
        sakla = lambda d: db.pozisyon_yaz(self.cid, d)
        emir = None if self.paper else motor.emir_borsasi()
        self.hesap = PortfoyHesap(a, self.veri.ex, emir, kaydet, sakla, self._olay)
        self.hesap.gecmis_yukle(db.islemler(self.cid))
        kayit = db.oku_json(cal.get("pozisyonlar"), {}) or {}
        self.hesap.meta = dict(kayit.pop("_meta", {}) or {})
        self.kayitli = {s: _poz_oku(d) for s, d in kayit.items()}
        self.son_durum = 0
        self._son_fon = 0.0

    # ---------- motor arayuzu ----------
    def log(self, msg):
        print(f"{time.strftime('%H:%M:%S')} [{self.ad}] {msg}", flush=True)
        db.log_yaz(self.cid, self.ad, msg)

    def _olay(self, tur, v):
        if tur == "KAPANIS":
            self.log(f"KAPANDI {v['yon']:<5} {coin(v['sembol']):<10} {v['neden']:<28} NET={v['net']:+.2f}$")

    def izlenen(self) -> set:
        return set(self.semboller) | set(self.hesap.pozlar)

    def zaman_dilimleri(self) -> tuple:
        return ()

    def hazirla(self, devam: bool):
        """Kayitli pozisyonlari devral. Demo: borsadaki durumla karsilastir; yeni baslatmada bu coinlerde hesapta
        acik pozisyon varsa baslatma (bot baskasinin pozisyonunu karistirmasin)."""
        h = self.hesap
        h.pozlar.update(self.kayitli)
        if self.paper:
            return
        sorgu = sorted(set(self.semboller) | set(self.kayitli))
        acik = {p["symbol"]: p for p in tekrar(h.emir.fetch_positions, sorgu) if float(p.get("contracts") or 0) > 0}
        yabanci = sorted(coin(s) for s in acik if s not in self.kayitli)
        if yabanci and not devam:
            raise RuntimeError(f"Hesapta bu coinlerde acik pozisyon var: {', '.join(yabanci)}. Once kapat.")
        if yabanci:
            self.semboller = [s for s in self.semboller if coin(s) not in yabanci]
            self.log(f"UYARI: bu coinlerde bota ait olmayan pozisyon var, bot dokunmayacak: {', '.join(yabanci)}")
        t = simdi_ms()
        for s, p in list(h.pozlar.items()):
            bp = acik.get(s)
            yon = 0 if bp is None else (1 if (bp.get("side") or "long").lower() == "long" else -1)
            if yon != p.yon:                                    # motor kapaliyken kapanmis (tasfiye / elle)
                px = float((bp or {}).get("markPrice") or 0) or tekrar(self.veri.ex.fetch_ticker, s)["last"]
                h._gerceklestir(p, p.adet, px, 0.0, t, "BORSADA KAPANDI")
                self.log(f"UYARI: {coin(s)} pozisyonu motor kapaliyken borsada kapanmis (tahmini fiyatla kaydedildi)")
            elif abs(float(bp["contracts"]) - p.adet) > 1e-9:
                self.log(f"UYARI: {coin(s)} borsadaki miktar farkli ({p.adet} -> {bp['contracts']}), borsadaki alindi")
                p.adet, p.giris = float(bp["contracts"]), float(bp.get("entryPrice") or p.giris)
        h.pozlari_sakla()

    def baslangic_logu(self, devam: bool):
        a, h = self.ayar, self.hesap
        mod = f"paper ({self.kaynak} fiyat, {self.fon_kaynak} funding)" if self.paper else \
            f"demo ({self.fon_kaynak} funding)"
        self.log(f"{'DEVAM EDIYOR' if devam else 'BASLADI'} | {mod} | {self.paket.ad} (portfoy) | "
                 f"{len(self.semboller)} coin | butce {a.baslangic_bakiye:.0f}$ | kaldirac {a.kaldirac:g}x cross | "
                 f"rebalans {a.rebalans_gun} gunde bir | " + ", ".join(f"{k}={v}" for k, v in a.p.items()))
        if devam:
            sonraki = h.meta.get("sonraki")
            self.log(f"Bakiye {h.bakiye:.2f}$ ({len(h.islemler)} kayit), acik: "
                     f"{', '.join(map(coin, h.pozlar)) or 'yok'} | sonraki rebalans "
                     f"{ms_tarih(sonraki) if sonraki else 'hemen'} (UTC)")

    def tur(self, fiyatlar, t):
        h = self.hesap
        if h.pozlar and time.time() - self._son_fon >= FON_SN:
            self._son_fon = time.time()
            try:
                h.funding_isle(self.fon_veri.ex if self.paper else None, fiyatlar, t)
            except Exception as e:
                self.log(f"Funding islenemedi, sonra tekrar denenecek: {str(e)[:150]}")
        if t >= int(h.meta.get("sonraki") or 0):
            self.rebalans(fiyatlar, t)
        if t - self.son_durum >= DURUM_DK * 60_000:
            self.durum(fiyatlar, t)

    # ---------- rebalans ----------
    def _fon_toplamlari(self, t) -> pd.Series:
        """coin -> son fon_gunu() gundeki funding toplami. Gecmisi yetmeyen coin NaN."""
        gun = int(self.paket.modul.fon_gunu(self.ayar))
        bas = t - gun * GUN_MS
        out, hatalar = {}, []
        for s in self.semboller:
            self.motor.nabiz()
            try:
                r = tekrar(self.fon_veri.ex.fetch_funding_rate_history, s, since=bas - GUN_MS, limit=1000)
            except ccxt.BaseError as e:
                hatalar.append(f"{coin(s)}: {str(e)[:80]}")
                out[coin(s)] = float("nan")
                continue
            olaylar = sorted((x["timestamp"], float(x["fundingRate"])) for x in r if x.get("fundingRate") is not None)
            yeterli = bool(olaylar) and olaylar[0][0] <= bas + 12 * 3_600_000
            out[coin(s)] = sum(f for ts, f in olaylar if bas < ts <= t) if yeterli else float("nan")
        if hatalar and len(hatalar) == len(self.semboller):
            raise RuntimeError("hicbir coinin funding gecmisi alinamadi: " + hatalar[0])
        if hatalar:
            self.log(f"UYARI funding gecmisi alinamayan coinler bu rebalansta disarida: {' | '.join(hatalar)}")
        return pd.Series(out, dtype=float)

    def rebalans(self, fiyatlar, t):
        h, a = self.hesap, self.ayar
        if not self.paper and self.motor.hesap_kilit:
            h.meta["sonraki"] = t // GUN_MS * GUN_MS + GUN_MS + REBALANS_GECIKME_MS
            h.pozlari_sakla()
            self.log("Rebalans atlandi (hesap geneli gunluk zarar limiti): yarin 00:00 UTC tekrar denenecek")
            return
        try:
            fon = self._fon_toplamlari(t)
        except Exception as e:
            h.meta["sonraki"] = t + 10 * 60_000                 # veri alinamadi: 10 dk sonra tekrar
            self.log(f"Funding verisi alinamadi, rebalans 10 dk sonra tekrar denenecek: {str(e)[:150]}")
            return
        w = self.paket.modul.agirliklar(fon, a) or {}
        eksik = sorted(c for c, v in fon.items() if pd.isna(v))
        if not w:
            h.meta["sonraki"] = sonraki_rebalans(t, a.rebalans_gun)
            h.pozlari_sakla()
            self.log(f"Rebalans: strateji agirlik vermedi (yeterli funding gecmisi olan coin az: "
                     f"{len(fon) - len(eksik)}). Pozisyonlara dokunulmadi")
            return
        eksik_px = [s for s in self.izlenen() if not fiyatlar.get(s)]
        if eksik_px:
            fiyatlar = {**fiyatlar, **self.veri.fiyatlar(sorted(self.izlenen()))}
        ozv = h.ozvarlik(fiyatlar)
        brut = ozv * a.kaldirac
        hedef = {sembol(c): wi * brut for c, wi in w.items()}
        long_ = [c for c, x in sorted(w.items(), key=lambda kv: fon[kv[0]]) if x > 0]
        short = [c for c, x in sorted(w.items(), key=lambda kv: -fon[kv[0]]) if x < 0]
        fmt = lambda cs: ", ".join(f"{c} {fon[c] * 100:+.3f}%" for c in cs)
        self.log(f"REBALANS | ozvarlik {ozv:.2f}$ x {a.kaldirac:g} = {brut:.0f}$ | LONG: {fmt(long_)} | "
                 f"SHORT: {fmt(short)}" + (f" | gecmisi yetersiz: {', '.join(eksik)}" if eksik else ""))
        tum = set(h.pozlar) | set(hedef)
        # once azaltma / kapatma (marjin bosalsin), sonra buyutme / acma
        sira = sorted(tum, key=lambda s: abs(hedef.get(s, 0.0)) - abs(
            (h.pozlar[s].adet * fiyatlar.get(s, h.pozlar[s].giris)) if s in h.pozlar else 0.0))
        hatalar = []
        for s in sira:
            self.motor.nabiz()
            px = fiyatlar.get(s)
            if not px:
                hatalar.append(f"{coin(s)}: fiyat yok")
                continue
            try:
                is_ = h.hedefe_getir(s, hedef.get(s, 0.0), px, t)
                if is_ and is_ != "kapatildi":
                    self.log(f"  {coin(s):<6} {'LONG' if hedef.get(s, 0) > 0 else 'SHORT':<5} hedef "
                             f"{abs(hedef.get(s, 0)):.0f}$: {is_}")
            except Exception as e:
                hatalar.append(f"{coin(s)}: {str(e)[:120]}")
        h.meta["sonraki"] = sonraki_rebalans(t, a.rebalans_gun)
        h.meta.setdefault("son_fon_t", t)
        h.pozlari_sakla()
        if hatalar:
            self.log("UYARI rebalans tam yapilamadi (portfoy dengesiz olabilir): " + " | ".join(hatalar))
        self.log(f"Sonraki rebalans: {ms_tarih(h.meta['sonraki'])} (UTC)")
        self.durum(fiyatlar, t)

    def hepsini_kapat(self, fiyatlar, t, neden="ELLE (bot kapanisi)"):
        h = self.hesap
        for s in list(h.pozlar):
            try:
                px = fiyatlar.get(s) or float(tekrar(self.veri.ex.fetch_ticker, s)["last"])
                h.hedefe_getir(s, 0.0, px, t, neden)
            except Exception as e:
                self.log(f"UYARI {coin(s)} kapatilamadi: {str(e)[:150]}")
        h.pozlari_sakla()

    def durum(self, fiyatlar, t):
        h = self.hesap
        ov = h.ozvarlik(fiyatlar)
        db.bakiye_ekle(self.cid, t, ov)
        h.pozlari_sakla()
        self.son_durum = t
        poz = ", ".join(f"{coin(s)} {'L' if p.yon == 1 else 'S'}" for s, p in h.pozlar.items())
        brut = sum(p.adet * fiyatlar.get(s, p.giris) for s, p in h.pozlar.items())
        self.log(f"DURUM ozvarlik={ov:.2f}$ | acik {brut:.0f}$ ({brut / ov if ov > 0 else 0:.2f}x) | "
                 f"{poz or 'pozisyon yok'}")
