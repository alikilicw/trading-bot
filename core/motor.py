"""Ortak motor: bot ayarlari, pozisyon boyutu, SL / TP / trailing, zaman stopu, bekleme, gunluk zarar limiti.
Backtest, paper ve demo AYNI kurallari kullanir. Bot dosyalari sadece ayarlari ve giris sinyalini belirler."""
import csv
import math
import os
from dataclasses import dataclass, field
from typing import Optional

from .veri import GUN_MS, TF_MS, ms_tarih


@dataclass
class BotAyarlari:
    # --- zaman ve coinler ---
    zaman_dilimi: str = "15m"          # ana mum
    ust_zaman_dilimi: str = "4h"       # trend filtresi icin ust zaman dilimi
    coinler: object = "top20"          # "top20", "top30_alt" (BTC/ETH haric) veya ["BTC", "ETH"]
    # --- giris ---
    min_skor: int = 3                  # 4 sinyalden en az kac tanesi
    funding_esik: Optional[float] = None   # % (8 saatlik). Ornek 0.05: funding > %0.05 iken LONG, < -%0.05 iken SHORT acma
    # --- risk ---
    risk_yuzde: float = 1.0            # islem basi risk: stop olursa bakiyenin yuzde kaci kaybedilir
    maks_kaldirac: int = 5             # ust sinir; likidasyon her zaman stoptan en az 2 kat uzakta tutulur
    maks_pozisyon: int = 3
    ayni_yon_maks: int = 2
    gunluk_zarar_limiti: float = 4.0   # % ; dolunca o gun (UTC) yeni pozisyon acilmaz
    # --- cikis ---
    atr_periyot: int = 14
    sl_atr: float = 2.0
    min_sl_yuzde: float = 0.5          # stop mesafesi en az bu kadar (komisyon yemesin)
    maks_sl_yuzde: float = 5.0
    tp_atr: float = 3.0                # 0 = TP yok, sadece trailing
    tp_limit: bool = False             # TP limit emirle: maker komisyonu (%0.02), kayma yok
    trail_baslangic_atr: float = 2.0   # kar bu kadar ATR olunca trailing baslar
    trail_mesafe_atr: float = 1.5      # en iyi fiyattan bu kadar ATR geri gelince kapatir
    zaman_stopu_mum: int = 40          # bu kadar mum sonra hala aciksa kapat
    bekleme_mum: int = 2               # kapanistan sonra ayni coinde bu kadar mum bekle
    # --- backtest ---
    baslangic_bakiye: float = 1000.0
    bilesik: bool = False              # False: risk baslangic bakiyesine gore (bakiye dusunce kuculur, buyuyunce artmaz)
                                       # True : risk guncel bakiyeye gore (kazanc buyudukce pozisyon da buyur)
    backtest_baslangic: str = "2026-06-01"
    backtest_bitis: str = "2026-11-30"
    egitim_orani: float = 0.7          # donemin ilk %70'i egitim, kalani test
    komisyon: float = 0.0005           # taker komisyonu (%0.05)
    maker_komisyon: float = 0.0002     # maker komisyonu (%0.02): limit emirler
    kayma: float = 0.0002              # tahmini kayma (her alim/satimda %0.02)
    sabit_risk: Optional[float] = None # (analiz icin) her islemde sabit USDT risk; normalde bos birak
    ad: str = ""                       # dosya adindan otomatik verilir
    p: dict = field(default_factory=dict)  # bota ozel parametreler (PARAMETRELER), sinyaller() icinde ayar.p["..."]

    @property
    def tf_ms(self) -> int:
        return TF_MS[self.zaman_dilimi]

    @property
    def ust_tf_ms(self) -> int:
        return TF_MS[self.ust_zaman_dilimi]


@dataclass
class Pozisyon:
    sembol: str
    yon: int                 # +1 LONG, -1 SHORT
    giris: float
    adet: float
    kaldirac: int
    marjin: float
    sl: float
    tp: Optional[float]
    act: float               # trailing baslangic fiyati
    trail_pct: float         # trailing mesafesi (%)
    atr: float
    risk: float              # stop olursa beklenen kayip (USDT)
    giris_t: int             # ms
    giris_komisyon: float
    etiket: dict = field(default_factory=dict)
    tepe: float = 0.0        # en iyi fiyat (LONG'da en yuksek, SHORT'ta en dusuk)
    trail_aktif: bool = False
    tstop: Optional[float] = None
    funding: float = 0.0


def seviyeler(ayar: BotAyarlari, yon: int, fiyat: float, atr_deger: float) -> dict:
    """Girise gore SL, TP, trailing baslangici ve trailing yuzdesi."""
    mesafe = ayar.sl_atr * atr_deger
    mesafe = min(max(mesafe, ayar.min_sl_yuzde / 100 * fiyat), ayar.maks_sl_yuzde / 100 * fiyat)
    atr_e = mesafe / ayar.sl_atr          # sinirlama olduysa diger seviyeler de ayni olcekle
    return {
        "sl": fiyat - yon * mesafe,
        "tp": fiyat + yon * ayar.tp_atr * atr_e if ayar.tp_atr > 0 else None,
        "act": fiyat + yon * ayar.trail_baslangic_atr * atr_e,
        # Binance trailing yuzdesi 0.1 adimli ve 0.1-5 arasi; simulasyon da ayni degeri kullanir
        "trail_pct": round(min(max(ayar.trail_mesafe_atr * atr_e / fiyat * 100, 0.1), 5.0), 1),
        "stop_pct": mesafe / fiyat,
        "atr": atr_e,
    }


def boyut(ayar: BotAyarlari, bakiye: float, serbest: float, stop_pct: float):
    """Risk bazli boyut: stop olursa (komisyon+kayma dahil) bakiyenin risk_yuzde'si kaybedilir.
    Doner: (pozisyon buyuklugu USDT, kaldirac, risk USDT)."""
    baz = bakiye if ayar.bilesik else min(bakiye, ayar.baslangic_bakiye)
    risk = ayar.sabit_risk if ayar.sabit_risk else baz * ayar.risk_yuzde / 100
    notional = risk / (stop_pct + 2 * (ayar.komisyon + ayar.kayma))
    kaldirac = max(1, min(ayar.maks_kaldirac, int(0.5 / stop_pct)))   # likidasyon ~1/kaldirac uzakta
    if notional / kaldirac > serbest * 0.95:                            # marjin yetmiyorsa kucult
        notional = max(0.0, serbest * 0.95 * kaldirac)
    return notional, kaldirac, risk


ISLEM_SUTUNLARI = ["bot", "sembol", "yon", "giris_zamani", "cikis_zamani", "giris", "cikis", "adet", "notional",
                   "kaldirac", "sl", "tp", "trail_baslangic", "trail_pct", "atr", "neden", "brut_kz", "komisyon",
                   "funding", "net", "risk", "r", "sure_saat", "rejim", "oynaklik", "donem", "giris_t", "cikis_t"]


class HesapTemel:
    """Ortak kurallar: giris izni, bekleme, gunluk zarar limiti, islem kaydi."""

    def __init__(self, ayar: BotAyarlari, kayit_klasoru: Optional[str] = None, olay=None):
        self.ayar = ayar
        self.pozlar: dict = {}
        self.islemler: list = []
        self.son_kapanis: dict = {}
        self.gun = None
        self.gun_bas_bakiye = 0.0
        self.gun_net = 0.0
        self.gun_kilit = False
        self.kilitli_gunler = set()
        self.kayit_klasoru = kayit_klasoru
        self.olay = olay                     # olay(tur, veri): konsola yazdirmak icin

    @property
    def bakiye(self) -> float:
        raise NotImplementedError

    def gun_kontrol(self, t: int):
        g = int(t) // GUN_MS
        if g != self.gun:
            self.gun, self.gun_bas_bakiye, self.gun_net, self.gun_kilit = g, self.bakiye, 0.0, False

    def giris_mumkun(self, sembol: str, yon: int, t: int):
        a = self.ayar
        if self.gun is None:
            self.gun_kontrol(t)
        if sembol in self.pozlar:
            return False, "pozisyon var"
        if self.gun_kilit:
            return False, "gunluk zarar limiti"
        if len(self.pozlar) >= a.maks_pozisyon:
            return False, "maks pozisyon"
        if sum(1 for p in self.pozlar.values() if p.yon == yon) >= a.ayni_yon_maks:
            return False, "ayni yon maks"
        k = self.son_kapanis.get(sembol)
        if k is not None and t < k + a.bekleme_mum * a.tf_ms:
            return False, "bekleme"
        return True, ""

    def kapanis_kaydet(self, p: Pozisyon, cikis: float, t: int, neden: str, brut: float, cikis_kom: float) -> dict:
        if self.gun is None:
            self.gun_kontrol(p.giris_t)
        kom = p.giris_komisyon + cikis_kom
        net = brut - kom - p.funding
        rec = {
            "bot": self.ayar.ad, "sembol": p.sembol, "yon": "LONG" if p.yon == 1 else "SHORT",
            "giris_zamani": ms_tarih(p.giris_t), "cikis_zamani": ms_tarih(t),
            "giris": round(p.giris, 8), "cikis": round(cikis, 8), "adet": p.adet,
            "notional": round(p.adet * p.giris, 2), "kaldirac": p.kaldirac,
            "sl": round(p.sl, 8), "tp": round(p.tp, 8) if p.tp else None,
            "trail_baslangic": round(p.act, 8), "trail_pct": p.trail_pct, "atr": round(p.atr, 8),
            "neden": neden, "brut_kz": round(brut, 4), "komisyon": round(kom, 4), "funding": round(p.funding, 4),
            "net": round(net, 4), "risk": round(p.risk, 4), "r": round(net / p.risk, 3) if p.risk else 0.0,
            "sure_saat": round((t - p.giris_t) / 3_600_000, 2),
            "rejim": p.etiket.get("rejim", ""), "oynaklik": p.etiket.get("oynaklik", ""),
            "donem": p.etiket.get("donem", ""), "giris_t": int(p.giris_t), "cikis_t": int(t),
        }
        self.islemler.append(rec)
        self.son_kapanis[p.sembol] = t
        self.gun_net += net
        if not self.gun_kilit and self.gun_net <= -self.gun_bas_bakiye * self.ayar.gunluk_zarar_limiti / 100:
            self.gun_kilit = True
            self.kilitli_gunler.add(self.gun)
            if self.olay:
                self.olay("LIMIT", {"gun_net": self.gun_net})
        if self.kayit_klasoru:
            self._csv_ekle(rec)
        return rec

    def _csv_ekle(self, rec: dict):
        os.makedirs(self.kayit_klasoru, exist_ok=True)
        yol = os.path.join(self.kayit_klasoru, "islemler.csv")
        yeni = not os.path.exists(yol)
        with open(yol, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=ISLEM_SUTUNLARI, delimiter=";")
            if yeni:
                w.writeheader()
            w.writerow({k: ("" if rec.get(k) is None else rec.get(k)) for k in ISLEM_SUTUNLARI})


class SimHesap(HesapTemel):
    """Sanal hesap: backtest ve paper modu. Emirler borsaya gitmez; komisyon, kayma ve funding hesaplanir."""

    def __init__(self, ayar: BotAyarlari, bakiye: Optional[float] = None, kayit_klasoru=None, olay=None):
        super().__init__(ayar, kayit_klasoru, olay)
        self._bakiye = float(bakiye if bakiye is not None else ayar.baslangic_bakiye)

    @property
    def bakiye(self) -> float:
        return self._bakiye

    def serbest(self) -> float:
        return self._bakiye - sum(p.marjin for p in self.pozlar.values())

    def ac(self, sembol: str, yon: int, fiyat: float, atr_deger: float, t: int, etiket: dict):
        a = self.ayar
        if atr_deger is None or not math.isfinite(atr_deger) or atr_deger <= 0 or not math.isfinite(fiyat):
            return None
        dolum = fiyat * (1 + yon * a.kayma)
        sv = seviyeler(a, yon, dolum, atr_deger)
        notional, kaldirac, risk = boyut(a, self._bakiye, self.serbest(), sv["stop_pct"])
        if notional < 5:                     # Binance minimum emir tutari
            return None
        adet = notional / dolum
        kom = notional * a.komisyon
        self._bakiye -= kom
        p = Pozisyon(sembol, yon, dolum, adet, kaldirac, notional / kaldirac, sv["sl"], sv["tp"], sv["act"],
                     sv["trail_pct"], sv["atr"], risk, int(t), kom, dict(etiket), tepe=dolum)
        self.pozlar[sembol] = p
        if self.olay:
            self.olay("ACILIS", p)
        return p

    def mum_isle(self, sembol: str, o: float, h: float, l: float, c: float, t_simdi: int):
        """Bir mumu (veya paper'da anlik fiyati: o=h=l=c) acik pozisyona uygular.
        Ayni mumda hem SL hem TP'ye dokunulduysa SL varsayilir (en kotu senaryo).
        Trailing seviyesi bir sonraki mumdan itibaren gecerli olur (mum ici sira bilinmez)."""
        p = self.pozlar.get(sembol)
        if p is None:
            return None
        d = p.yon
        aleyhte = (lambda s: l <= s) if d == 1 else (lambda s: h >= s)
        lehte = (lambda s: h >= s) if d == 1 else (lambda s: l <= s)
        if aleyhte(p.sl):
            return self.kapat(sembol, p.sl if d * (o - p.sl) > 0 else o, t_simdi, "STOP LOSS")
        if p.tp is not None and lehte(p.tp):
            if self.ayar.tp_limit:          # limit emir: tam TP fiyatindan dolar
                return self.kapat(sembol, p.tp, t_simdi, "TAKE PROFIT", limit=True)
            return self.kapat(sembol, p.tp if d * (p.tp - o) > 0 else o, t_simdi, "TAKE PROFIT")
        if p.trail_aktif and p.tstop is not None and aleyhte(p.tstop):
            return self.kapat(sembol, p.tstop if d * (o - p.tstop) > 0 else o, t_simdi, "TRAILING STOP")
        p.tepe = max(p.tepe, h) if d == 1 else min(p.tepe, l)
        if not p.trail_aktif and d * (p.tepe - p.act) >= 0:
            p.trail_aktif = True
        if p.trail_aktif:
            p.tstop = p.tepe * (1 - d * p.trail_pct / 100)
        if t_simdi - p.giris_t >= self.ayar.zaman_stopu_mum * self.ayar.tf_ms:
            return self.kapat(sembol, c, t_simdi, "ZAMAN STOPU")
        return None

    def kapat(self, sembol: str, fiyat: float, t: int, neden: str, limit: bool = False):
        p = self.pozlar.pop(sembol)
        a = self.ayar
        px = fiyat if limit else fiyat * (1 - p.yon * a.kayma)
        brut = p.yon * (px - p.giris) * p.adet
        kom = px * p.adet * (a.maker_komisyon if limit else a.komisyon)
        self._bakiye += brut - kom
        rec = self.kapanis_kaydet(p, px, int(t), neden, brut, kom)
        if self.olay:
            self.olay("KAPANIS", rec)
        return rec

    def funding_uygula(self, sembol: str, oran: float, fiyat: float):
        """Pozitif oranda LONG oder, SHORT alir (negatifte tersi)."""
        p = self.pozlar.get(sembol)
        if p is None or oran is None or not math.isfinite(oran):
            return
        ucret = p.yon * p.adet * fiyat * oran
        self._bakiye -= ucret
        p.funding += ucret

    def ozvarlik(self, fiyatlar: dict) -> float:
        return self._bakiye + sum(p.yon * (fiyatlar.get(s, p.giris) - p.giris) * p.adet
                                  for s, p in self.pozlar.items())
