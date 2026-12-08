"""Ortak motor: calisma ayarlari, pozisyon boyutu, SL / TP / trailing seviyeleri, bekleme, gunluk zarar limiti,
islem kaydi. Emirleri canli.py (DemoHesap) gonderir. Strateji dosyalari sadece varsayilanlari ve giris sinyalini belirler.
Degerler strateji + bot ayarlarindan gelir (core/parametre.py); buradaki varsayilanlar son caredir."""
from dataclasses import dataclass, field
from typing import Optional

from .veri import GUN_MS, TF_MS, ms_tarih


@dataclass
class BotAyarlari:
    # --- zaman ---
    zaman_dilimi: str = "15m"          # ana mum
    ust_zaman_dilimi: str = "4h"       # trend filtresi icin ust zaman dilimi
    # --- giris kurallari ---
    maks_pozisyon: int = 3
    ayni_yon_maks: int = 2
    bekleme_mum: int = 2               # kapanistan sonra ayni coinde bu kadar mum bekle
    funding_esik: Optional[float] = None   # % (8 saatlik). Ornek 0.05: funding > %0.05 iken LONG, < -%0.05 iken SHORT acma
    # --- risk ---
    risk_yuzde: float = 1.0            # islem basi risk: stop olursa bakiyenin yuzde kaci kaybedilir
    bilesik: bool = False              # False: risk baslangic bakiyesine gore (bakiye dusunce kuculur, buyuyunce artmaz)
                                       # True : risk guncel bakiyeye gore (kazanc buyudukce pozisyon da buyur)
    gunluk_zarar_limiti: Optional[float] = 4.0   # % ; dolunca o gun (UTC) yeni pozisyon acilmaz. None = kapali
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
    # --- maliyet tahmini ---
    komisyon: float = 0.0005           # taker komisyonu (%0.05); pozisyon boyutunda maliyet payi olarak
    kayma: float = 0.0002              # tahmini kayma (%0.02); pozisyon boyutunda maliyet payi olarak
    # --- sadece bot (hesap kullanimi) ---
    baslangic_bakiye: float = 1000.0   # butce: botun demo hesaptaki sanal alt bakiyesi
    maks_kaldirac: int = 5             # ust sinir; likidasyon her zaman stoptan en az 2 kat uzakta tutulur
    margin_modu: str = "isolated"      # isolated | cross
    ad: str = ""                       # botun adi
    p: dict = field(default_factory=dict)  # stratejiye ozel parametreler (PARAMETRELER), sinyaller() icinde ayar.p["..."]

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


def boyut(ayar: BotAyarlari, bakiye: float, serbest: float, stop_pct: float, borsa_siniri: Optional[int] = None):
    """Risk bazli boyut: stop olursa (komisyon+kayma dahil) bakiyenin risk_yuzde'si kaybedilir.
    borsa_siniri: coinin borsadaki en yuksek kaldiraci (None = bilinmiyor).
    Doner: (pozisyon buyuklugu USDT, kaldirac, risk USDT)."""
    baz = bakiye if ayar.bilesik else min(bakiye, ayar.baslangic_bakiye)
    risk = baz * ayar.risk_yuzde / 100
    notional = risk / (stop_pct + 2 * (ayar.komisyon + ayar.kayma))
    kaldirac = max(1, min(ayar.maks_kaldirac, int(0.5 / stop_pct)))   # likidasyon ~1/kaldirac uzakta
    if borsa_siniri:
        kaldirac = min(kaldirac, borsa_siniri)
    if notional / kaldirac > serbest * 0.95:                            # marjin yetmiyorsa kucult
        notional = max(0.0, serbest * 0.95 * kaldirac)
    return notional, kaldirac, risk


class HesapTemel:
    """Ortak kurallar: giris izni, bekleme, gunluk zarar limiti, islem kaydi.
    kaydet(rec): kapanan islemi kalici kayda yazar (demo: SQLite). olay(tur, veri): loga yazdirmak icin."""

    def __init__(self, ayar: BotAyarlari, kaydet=None, olay=None):
        self.ayar = ayar
        self.pozlar: dict = {}
        self.islemler: list = []
        self.son_kapanis: dict = {}
        self.gun = None
        self.gun_bas_bakiye = 0.0
        self.gun_net = 0.0
        self.gun_kilit = False
        self.kaydet = kaydet
        self.olay = olay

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
            "sembol": p.sembol, "yon": "LONG" if p.yon == 1 else "SHORT",
            "giris_zamani": ms_tarih(p.giris_t), "cikis_zamani": ms_tarih(t),
            "giris": round(p.giris, 8), "cikis": round(cikis, 8), "adet": p.adet,
            "notional": round(p.adet * p.giris, 2), "kaldirac": p.kaldirac,
            "sl": round(p.sl, 8), "tp": round(p.tp, 8) if p.tp else None,
            "trail_baslangic": round(p.act, 8), "trail_pct": p.trail_pct, "atr": round(p.atr, 8),
            "neden": neden, "brut_kz": round(brut, 4), "komisyon": round(kom, 4), "funding": round(p.funding, 4),
            "net": round(net, 4), "risk": round(p.risk, 4), "r": round(net / p.risk, 3) if p.risk else 0.0,
            "sure_saat": round((t - p.giris_t) / 3_600_000, 2),
            "rejim": p.etiket.get("rejim", ""), "oynaklik": p.etiket.get("oynaklik", ""),
            "giris_t": int(p.giris_t), "cikis_t": int(t),
        }
        self.islemler.append(rec)
        self.son_kapanis[p.sembol] = t
        self.gun_net += net
        limit = self.ayar.gunluk_zarar_limiti
        if limit is not None and not self.gun_kilit and self.gun_net <= -self.gun_bas_bakiye * limit / 100:
            self.gun_kilit = True
            if self.olay:
                self.olay("LIMIT", {"gun_net": self.gun_net})
        if self.kaydet:
            self.kaydet(rec)
        return rec
