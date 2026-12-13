"""Ortak motor: calisma ayarlari, pozisyon boyutu, SL / TP / trailing / kademeli stop seviyeleri, bekleme,
gunluk zarar limiti, zarar freni, islem kaydi. Emirleri canli.py (DemoHesap) gonderir; paper.py (PaperHesap) sanal
uygular. Strateji dosyalari sadece varsayilanlari ve giris sinyalini belirler.
Degerler strateji + bot ayarlarindan gelir (core/parametre.py); buradaki varsayilanlar son caredir."""
from dataclasses import dataclass, field, fields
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
    fren_zarar_serisi: Optional[int] = None      # ust uste bu kadar zararli islem (net < 0; net >= 0 seriyi sifirlar)
    fren_saat: float = 6.0                       # olunca bu kadar saat yeni pozisyon yok. None = fren kapali
    # --- cikis ---
    atr_periyot: int = 14
    sl_atr: float = 2.0
    min_sl_yuzde: float = 0.5          # stop mesafesi en az bu kadar (komisyon yemesin)
    maks_sl_yuzde: float = 5.0
    tp_atr: float = 3.0                # 0 = TP yok, sadece trailing
    tp_limit: bool = False             # TP limit emirle: maker komisyonu (%0.02), kayma yok
    stop_kademeleri: list = field(default_factory=list)   # [[tetik_atr, sl_atr], ...]: kar tetik ATR'ye ulasinca SL,
                                       # girisin sl_atr ATR karina (maliyet dahil) tasinir. [] = kapali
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
    mod: str = "demo"                  # demo: demo hesapta gercek emir | paper: sanal islem, emir yok
    fiyat_kaynagi: str = "gercek"      # paper botun fiyatlari: gercek (Binance) | demo
    coin_tanimi: str = ""              # "top20" gibi: coin listesi baslatinca ve her gun hacme gore. "" = sabit liste
    # --- sadece portfoy stratejileri (core/portfoy.py) ---
    rebalans_gun: int = 3              # kac gunde bir (00:00 UTC) yeniden siralama / esitleme
    kaldirac: float = 1.0              # portfoy kaldiraci: toplam pozisyon buyuklugu / ozvarlik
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
    kademe: int = 0          # uygulanan son stop kademesi (0 = ilk SL)
    sl_emir: Optional[str] = None   # demo: borsadaki SL emrinin id'si (kademede tasinir)


def pozisyon_oku(d: dict) -> Pozisyon:
    """Kayitli (JSON) pozisyonu geri kurar; bilinmeyen alanlar atlanir."""
    alanlar = {f.name for f in fields(Pozisyon)}
    return Pozisyon(**{k: v for k, v in d.items() if k in alanlar})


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


def kademe(ayar: BotAyarlari, p: Pozisyon, fiyat: float):
    """Kademeli stop: en iyi fiyatin (p.tepe) gectigi en yuksek yeni kademe. Doner: (kademe no, yeni SL) ya da None.
    Kademe SL'i: giris + sl_atr * ATR + maliyet payi (komisyon + kayma, giris ve cikis); 0 = basa bas.
    Yeni SL guncel fiyatin gerisinde kalmiyorsa (fiyat geri cekilmis) kademe beklenir, sonraki turda tekrar bakilir."""
    if not ayar.stop_kademeleri or not p.atr:
        return None
    kar_atr = p.yon * (p.tepe - p.giris) / p.atr
    maliyet = 2 * (ayar.komisyon + ayar.kayma) * p.giris
    sonuc = None
    for no, (tetik, sl_atr) in enumerate(ayar.stop_kademeleri, 1):
        if no > p.kademe and kar_atr >= tetik:
            sonuc = (no, p.giris + p.yon * (sl_atr * p.atr + maliyet))
    if sonuc is None or p.yon * (fiyat - sonuc[1]) <= 0:
        return None
    if p.yon * (sonuc[1] - p.sl) <= 0:                 # mevcut stoptan iyi degilse sadece kademe ilerler
        return sonuc[0], p.sl
    return sonuc


def stop_nedeni(p: Pozisyon) -> str:
    """SL girisin kar tarafindaysa kademeyle tasinmistir."""
    return "KADEME STOP" if p.yon * (p.sl - p.giris) >= 0 else "STOP LOSS"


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
    """Ortak kurallar: giris izni, bekleme, gunluk zarar limiti, zarar freni, islem kaydi.
    Bakiye: botun sanal butcesi + kapanan islemlerin neti (hesapta baska botlar olsa da bot kendi riskini olcer).
    kaydet(rec): kapanan islemi kalici kayda yazar. sakla(pozlar): acik pozisyonlari kalici kayda yazar
    (motor yeniden baslayinca devam icin). olay(tur, veri): loga yazdirmak icin."""

    def __init__(self, ayar: BotAyarlari, kaydet=None, sakla=None, olay=None):
        self.ayar = ayar
        self.bakiye = float(ayar.baslangic_bakiye)
        self.pozlar: dict = {}
        self.islemler: list = []
        self.son_kapanis: dict = {}
        self.gun = None
        self.gun_bas_bakiye = 0.0
        self.gun_net = 0.0
        self.gun_kilit = False
        self.zarar_serisi = 0
        self.fren_bitis = 0              # ms; bu zamana kadar yeni pozisyon yok
        self.kaydet = kaydet
        self.sakla = sakla
        self.olay = olay

    def gun_kontrol(self, t: int):
        g = int(t) // GUN_MS
        if g != self.gun:
            self.gun, self.gun_bas_bakiye, self.gun_net, self.gun_kilit = g, self.bakiye, 0.0, False

    def gecmis_yukle(self, kayitlar: list, t: int):
        """Yeniden baslatmada calistirmanin onceki islemleri: bakiye, bekleme, zarar freni ve bugunku K/Z
        geri kurulur."""
        self.gun_kontrol(t)
        for rec in kayitlar:
            self.islemler.append(rec)
            self.bakiye += rec["net"]
            self._sonuc_isle(rec, bildir=False)
        self.gun_bas_bakiye = self.bakiye - self.gun_net
        self._limit_kontrol(bildir=False)

    def giris_mumkun(self, sembol: str, yon: int, t: int):
        a = self.ayar
        if self.gun is None:
            self.gun_kontrol(t)
        if sembol in self.pozlar:
            return False, "pozisyon var"
        if self.gun_kilit:
            return False, "gunluk zarar limiti"
        if t < self.fren_bitis:
            return False, "zarar freni"
        if len(self.pozlar) >= a.maks_pozisyon:
            return False, "maks pozisyon"
        if sum(1 for p in self.pozlar.values() if p.yon == yon) >= a.ayni_yon_maks:
            return False, "ayni yon maks"
        k = self.son_kapanis.get(sembol)
        if k is not None and t < k + a.bekleme_mum * a.tf_ms:
            return False, "bekleme"
        return True, ""

    def ozvarlik(self, fiyatlar) -> float:
        return self.bakiye + sum(p.yon * (fiyatlar.get(s, p.giris) - p.giris) * p.adet
                                 for s, p in self.pozlar.items())

    def pozlari_sakla(self):
        if self.sakla:
            self.sakla(self.pozlar)

    def _acildi(self, p: Pozisyon):
        self.pozlar[p.sembol] = p
        self.pozlari_sakla()
        if self.olay:
            self.olay("ACILIS", p)

    def kapanis_kaydet(self, p: Pozisyon, cikis: float, t: int, neden: str, brut: float, cikis_kom: float) -> dict:
        """Pozisyon self.pozlar'dan cikarilmis olmali."""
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
            "mfe_atr": round(p.yon * (p.tepe - p.giris) / p.atr, 3) if p.atr else None,   # en iyi kar (ATR)
        }
        self.islemler.append(rec)
        self.bakiye += net
        self._sonuc_isle(rec)
        self._limit_kontrol()
        if self.kaydet:
            self.kaydet(rec)
        self.pozlari_sakla()
        if self.olay:
            self.olay("KAPANIS", rec)
        return rec

    def _sonuc_isle(self, rec: dict, bildir=True):
        """Kapanan islemin kurallara etkisi: bekleme, bugunku K/Z, zarar serisi."""
        t = int(rec["cikis_t"])
        self.son_kapanis[rec["sembol"]] = t
        if t // GUN_MS == self.gun:
            self.gun_net += rec["net"]
        self.zarar_serisi = self.zarar_serisi + 1 if rec["net"] < 0 else 0
        n = self.ayar.fren_zarar_serisi
        if n and self.zarar_serisi >= n:
            self.zarar_serisi = 0
            self.fren_bitis = t + int(self.ayar.fren_saat * 3_600_000)
            if bildir and self.olay:
                self.olay("FREN", self.fren_bitis)

    def _limit_kontrol(self, bildir=True):
        limit = self.ayar.gunluk_zarar_limiti
        if limit is not None and not self.gun_kilit and self.gun_net <= -self.gun_bas_bakiye * limit / 100:
            self.gun_kilit = True
            if bildir and self.olay:
                self.olay("LIMIT", {"gun_net": self.gun_net})
