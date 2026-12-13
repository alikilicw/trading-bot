"""Strateji / bot / parametre modeli.

STRATEJI: stratejiler/<ad>.py (sinyal kodu + parametre tanimlari). Parametre DEGERLERI SQLite'ta (stratejiler tablosu).
  Her degisiklik ONAY ister ve yeni surum olarak kaydedilir (strateji_surumleri).
BOT: bir stratejiden uretilen kopya. Stratejinin tum parametreleri kopyalanir, botta serbestce (onaysiz) degisir.
  Ayrica sadece bota ait ayarlar vardir: mod (demo | paper), fiyat kaynagi, coinler, butce, maks. kaldirac, margin modu.
  Calisan bota yapilan degisiklik yeniden baslatinca gecerli olur.

Parametreler kategorilere ayrilir (KATEGORILER). Motorun parametreleri (MOTOR_PARAMETRELERI) her stratejide vardir;
strateji dosyasi VARSAYILANLAR ile bunlarin varsayilanini degistirir, PARAMETRELER ile kendi parametrelerini ekler."""
import hashlib
import importlib
import importlib.util
import os
import re
import sys
from dataclasses import dataclass, fields, replace
from typing import Optional

from . import db
from .motor import BotAyarlari
from .veri import KOK, TF_MS, TOP_KALIBI

STRATEJI_KLASORU = os.path.join(KOK, "stratejiler")
AD_KALIBI = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
COIN_KALIBI = re.compile(r"^[A-Z0-9]{1,20}$")

# kategori -> (grup, alt baslik). Sira paneldeki siradir; panel ayni gruptakileri tek bir katlanir kutuda gosterir.
KATEGORILER = {
    "zaman": ("Sinyal", "Zaman dilimi"),
    "sinyal": ("Sinyal", "Strateji parametreleri"),
    "giris": ("Giriş", "Pozisyon sınırları"),
    "giris_filtre": ("Giriş", "Bekleme ve filtreler"),
    "risk": ("Risk", "Pozisyon boyutu"),
    "fren": ("Risk", "Zarar korumaları"),
    "stop": ("Çıkış", "Stop loss"),
    "koruma": ("Çıkış", "Kârı koruma (kademe / trailing)"),
    "tp": ("Çıkış", "Kâr alma ve süre"),
    "maliyet": ("Maliyet tahmini", ""),
    "bot_mod": ("Bot", "Mod"),
    "bot_coin": ("Bot", "Coinler"),
    "bot_hesap": ("Bot", "Bütçe ve marjin"),
}


@dataclass
class Param:
    """Bir parametre. Tip varsayilandan anlasilir (int, float, bool, str, liste); varsayilan None ise ya da ozel
    tipse (kademe: [[tetik, sl], ...]) `tip_` verilmeli. bos_olabilir=True: bos birakilabilir (None = kapali)."""
    varsayilan: object
    min: Optional[float] = None
    max: Optional[float] = None
    adim: Optional[float] = None
    aciklama: str = ""
    secenekler: Optional[list] = None
    kategori: str = "sinyal"
    etiket: str = ""
    tip_: Optional[str] = None
    bos_olabilir: bool = False

    @property
    def tip(self) -> str:
        if self.tip_:
            return self.tip_
        v = self.varsayilan
        return "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else \
            "float" if isinstance(v, float) else "liste" if isinstance(v, list) else "str"


_V = BotAyarlari()
_P = lambda ad, kategori, etiket, aciklama="", mn=None, mx=None, adim=None, sec=None, tip=None, bos=False: \
    (ad, Param(getattr(_V, ad), mn, mx, adim, aciklama, sec, kategori, etiket, tip, bos))
TFLER = list(TF_MS)

# Motorun parametreleri: her stratejide (ve ondan uretilen her botta) bulunur. Sinirlar sadece teknik/mantik sinirlari.
MOTOR_PARAMETRELERI = dict([
    _P("zaman_dilimi", "zaman", "Ana mum", "Kararlar bu mumun kapanışında verilir", sec=TFLER),
    _P("ust_zaman_dilimi", "zaman", "Üst zaman dilimi", "Trend filtresi için", sec=TFLER),
    _P("maks_pozisyon", "giris", "Maks. açık pozisyon", "", 1, 500, 1),
    _P("ayni_yon_maks", "giris", "Aynı yönde maks.", "Aynı anda en fazla kaç LONG (ya da SHORT)", 1, 500, 1),
    _P("bekleme_mum", "giris_filtre", "Bekleme (mum)", "Kapanıştan sonra aynı coinde bu kadar mum bekle", 0, 100000, 1),
    _P("funding_esik", "giris_filtre", "Funding eşiği %", "Boş = kapalı. Örnek 0.05: funding > %0.05 iken LONG açma",
       0, 10, 0.01, tip="float", bos=True),
    _P("risk_yuzde", "risk", "İşlem başı risk %", "Stop olursa bütçenin yüzde kaçı kaybedilir", 0.01, 100, 0.05),
    _P("bilesik", "risk", "Bileşik büyüme", "Açık: risk güncel bakiyeye göre. Kapalı: bütçeye göre"),
    _P("gunluk_zarar_limiti", "fren", "Günlük zarar limiti %", "Dolunca o gün (UTC) yeni pozisyon açılmaz. Boş = kapalı",
       0.1, 100, 0.5, tip="float", bos=True),
    _P("fren_zarar_serisi", "fren", "Zarar freni (seri)",
       "Üst üste bu kadar zararlı işlemden sonra yeni pozisyon açma. Boş = kapalı", 1, 1000, 1, tip="int", bos=True),
    _P("fren_saat", "fren", "Fren süresi (saat)", "Zarar freni devreye girince bu kadar saat yeni pozisyon yok",
       0.1, 10000, 0.5),
    _P("atr_periyot", "stop", "ATR periyodu", "SL / TP / trailing mesafelerinin ölçüsü", 2, 500, 1),
    _P("sl_atr", "stop", "Stop (ATR)", "Girişin kaç ATR aleyhine stop", 0.05, 50, 0.1),
    _P("min_sl_yuzde", "stop", "Min. stop %", "Stop mesafesi en az", 0.01, 50, 0.05),
    _P("maks_sl_yuzde", "stop", "Maks. stop %", "Stop mesafesi en fazla", 0.01, 90, 0.1),
    _P("tp_atr", "tp", "Take profit (ATR)", "0 = TP yok, sadece trailing", 0, 100, 0.1),
    _P("tp_limit", "tp", "TP limit emir", "Açık: TP maker komisyonuyla, kaymasız"),
    _P("stop_kademeleri", "koruma", "Kademeli stop (ATR)",
       "tetik:SL çiftleri, ör. 1:0, 2:1 → kâr 1 ATR olunca SL başa baş (maliyet dahil), 2 ATR olunca +1 ATR kâra. "
       "Boş = kapalı. Son aşama trailing", tip="kademe"),
    _P("trail_baslangic_atr", "koruma", "Trailing başlangıcı (ATR)", "Kâr bu kadar ATR olunca başlar", 0, 100, 0.1),
    _P("trail_mesafe_atr", "koruma", "Trailing mesafesi (ATR)",
       "En iyi fiyattan bu kadar geri gelince kapatır (borsa sınırı %0.1-5)", 0.01, 100, 0.1),
    _P("zaman_stopu_mum", "tp", "Zaman stopu (mum)", "Bu kadar mum sonra hâlâ açıksa kapat", 1, 1000000, 1),
    _P("komisyon", "maliyet", "Taker komisyon", "Pozisyon boyutunda maliyet payı. 0.0005 = %0.05", 0, 0.05, 0.0001),
    _P("kayma", "maliyet", "Tahmini kayma", "Pozisyon boyutunda maliyet payı. 0.0002 = %0.02", 0, 0.05, 0.0001),
])

# Sadece botta olan ayarlar (stratejide yok)
BOT_PARAMETRELERI = {
    "mod": Param(_V.mod, aciklama="demo: demo.binance.com hesabında gerçek emir. paper: sanal işlem, emir yok "
                 "(coin kilidi yok, API anahtarı gerekmez)", secenekler=["demo", "paper"], kategori="bot_mod", etiket="Mod"),
    "fiyat_kaynagi": Param(_V.fiyat_kaynagi, aciklama="Sadece paper: fiyatlar gerçek Binance'ten mi, demo borsadan mı",
                           secenekler=["gercek", "demo"], kategori="bot_mod", etiket="Fiyat kaynağı (paper)"),
    "coinler": Param([], aciklama="Botun işlem yapacağı coinler. Çalışan başka bir demo botta olan coin kullanılamaz "
                     "(paper botlarda kilit yok)",
                     kategori="bot_coin", etiket="Coinler", tip_="liste"),
    "coin_tanimi": Param(_V.coin_tanimi, aciklama="top20, top30_alt gibi (BTC/ETH hariç: _alt). Doluysa coin listesi "
                         "başlatınca ve sonra her gün hacme göre yeniden seçilir, Coinler alanı kullanılmaz. Boş = Coinler",
                         kategori="bot_coin", etiket="Dinamik coin listesi"),
    "baslangic_bakiye": Param(_V.baslangic_bakiye, 10, 1e9, 50, "Botun demo hesaptaki sanal bakiyesi; risk buna göre",
                              kategori="bot_hesap", etiket="Bütçe (USDT)"),
    "maks_kaldirac": Param(_V.maks_kaldirac, 1, 125, 1, "Üst sınır; likidasyon her zaman stoptan en az 2 kat uzakta "
                           "tutulur. Coinin borsadaki sınırını aşamaz", kategori="bot_hesap", etiket="Maks. kaldıraç"),
    "margin_modu": Param(_V.margin_modu, aciklama="isolated: her pozisyon kendi marjiniyle. cross: ortak marjin",
                         secenekler=["isolated", "cross"], kategori="bot_hesap", etiket="Margin modu"),
}

# Portfoy stratejileri (strateji dosyasinda TUR = "portfoy"; motor: core/portfoy.py). Sinyal/SL/TP motoru yok:
# pozisyonlar sadece rebalans aninda hedef agirliga getirilir. Margin her zaman cross (izole marjin kaldiracla
# tek tek pozisyonlari tasfiye ettirir).
PORTFOY_MOTOR_PARAMETRELERI = dict([
    _P("rebalans_gun", "zaman", "Rebalans aralığı (gün)",
       "Kaç günde bir 00:00 UTC'de yeniden sıralama ve eşitleme yapılır. Bot başlatılınca hemen girer", 1, 7, 1),
    _P("komisyon", "maliyet", "Taker komisyon", "Paper: işlem maliyeti. 0.0005 = %0.05", 0, 0.05, 0.0001),
    _P("kayma", "maliyet", "Tahmini kayma", "Paper: işlem maliyeti. 0.0002 = %0.02", 0, 0.05, 0.0001),
])

PORTFOY_BOT_PARAMETRELERI = {
    "mod": BOT_PARAMETRELERI["mod"],
    "fiyat_kaynagi": Param("gercek", aciklama="gercek: fiyat ve funding gerçek Binance'ten. demo: ikisi de demo "
                           "borsadan. demo_fon_gercek: fiyat demo borsadan, funding gerçek Binance'ten. Demo modda "
                           "fiyat/emir her zaman demo borsada; bu ayar sadece sinyalin funding kaynağını seçer "
                           "(gercek ve demo_fon_gercek aynı)", secenekler=["gercek", "demo", "demo_fon_gercek"],
                           kategori="bot_mod", etiket="Fiyat / funding kaynağı"),
    "coinler": Param([], aciklama="Sıralamaya giren coinler. Bot hepsini kilitler (çalışan başka demo bot "
                     "kullanamaz). Paper botlarda kilit yok", kategori="bot_coin", etiket="Coinler", tip_="liste"),
    "baslangic_bakiye": Param(_V.baslangic_bakiye, 10, 1e9, 50, "Botun sanal bakiyesi; pozisyonlar buna göre",
                              kategori="bot_hesap", etiket="Bütçe (USDT)"),
    "kaldirac": Param(_V.kaldirac, 1, 20, 0.5, "Toplam pozisyon büyüklüğü / bakiye. Margin her zaman cross. "
                      "Backtest: 1-2x önerilir; 10x ve üstü geçmiş veride hesabı sıfırladı",
                      kategori="bot_hesap", etiket="Kaldıraç"),
}


class Hata(ValueError):
    pass


# ======================= deger cevirme =======================
def cevir(prm: Param, deger, ad: str):
    """Panelden / JSON'dan gelen degeri tipine cevirir, sinirlari kontrol eder. Hata: Hata(mesaj)."""
    tip = prm.tip
    if tip == "kademe":
        return _kademe_cevir(deger, ad)
    if prm.bos_olabilir and (deger is None or (isinstance(deger, str) and not deger.strip())):
        return None
    if tip == "bool":
        if isinstance(deger, str):
            return deger.strip().lower() in ("1", "true", "evet", "on", "acik", "açık")
        return bool(deger)
    if tip == "liste":
        if isinstance(deger, str):
            deger = [x for x in re.split(r"[,\s]+", deger) if x]
        if not isinstance(deger, (list, tuple)):
            raise Hata(f"{ad}: liste olmali")
        liste = []
        for x in deger:
            x = str(x).strip().upper().replace("/USDT:USDT", "").replace("USDT", "") or str(x).strip().upper()
            if not COIN_KALIBI.fullmatch(x):
                raise Hata(f"{ad}: gecersiz coin '{x}'")
            if x not in liste:
                liste.append(x)
        return liste
    if tip == "str":
        s = str(deger).strip()
        if prm.secenekler and s not in prm.secenekler:
            raise Hata(f"{ad}: su degerlerden biri olmali: {', '.join(map(str, prm.secenekler))}")
        return s
    try:
        v = int(float(deger)) if tip == "int" else float(deger)
    except (TypeError, ValueError):
        raise Hata(f"{ad}: sayi olmali")
    if prm.min is not None and v < prm.min:
        raise Hata(f"{ad}: en az {prm.min} olmali")
    if prm.max is not None and v > prm.max:
        raise Hata(f"{ad}: en fazla {prm.max} olmali")
    return v


def _kademe_cevir(deger, ad) -> list:
    """'1:0, 2:1' ya da [[1, 0], [2, 1]] -> [[1.0, 0.0], [2.0, 1.0]] (tetige gore sirali). Bos -> []."""
    if deger is None:
        return []
    if isinstance(deger, str):
        deger = [x.split(":") for x in re.split(r"[,;\s]+", deger.strip()) if x]
    try:
        ciftler = sorted([float(t), float(sl)] for t, sl in deger)
    except (TypeError, ValueError):
        raise Hata(f"{ad}: 'tetik:SL' çiftleri olmalı, ör. 1:0, 2:1")
    for i, (tetik, sl) in enumerate(ciftler):
        if tetik <= 0 or sl >= tetik:
            raise Hata(f"{ad}: her kademede tetik 0'dan büyük, SL tetikten küçük olmalı ({tetik:g}:{sl:g})")
        if i and (tetik == ciftler[i - 1][0] or sl <= ciftler[i - 1][1]):
            raise Hata(f"{ad}: kademelerde tetik ve SL artmalı")
    return ciftler


def uyarilar(degerler: dict) -> list:
    """Kaydi engellemeyen ama muhtemelen istenmeyen ayarlar (panelde gosterilir)."""
    out = []
    trail = degerler.get("trail_baslangic_atr")
    gec = [t for t, _ in degerler.get("stop_kademeleri") or [] if trail is not None and t >= trail]
    if gec:
        out.append(f"Kademeli stop: {', '.join(f'{t:g}' for t in gec)} ATR tetiği trailing başlangıcından ({trail:g} ATR) "
                   f"küçük değil; bu bölgede trailing zaten kârı koruyor.")
    return out


def esit(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) < 1e-12
    return a == b


def farklar(eski: dict, yeni: dict, tanimlar: dict) -> list:
    out = []
    for k, prm in tanimlar.items():
        if k in yeni and not esit(eski.get(k), yeni[k]):
            out.append({"ad": k, "etiket": prm.etiket or k, "kategori": prm.kategori,
                        "eski": eski.get(k), "yeni": yeni[k]})
    return out


def dogrula(tanimlar: dict, degerler: dict, taban: dict, kismi=True):
    """degerler'i tanimlara gore temizler. taban: verilmeyenler icin mevcut degerler.
    Doner: (tam_degerler, hatalar). kismi=False ise bilinmeyen alanlar hata."""
    temiz, hatalar = dict(taban), []
    for k, v in (degerler or {}).items():
        prm = tanimlar.get(k)
        if prm is None:
            if not kismi:
                hatalar.append(f"bilinmeyen alan: {k}")
            continue
        try:
            temiz[k] = cevir(prm, v, prm.etiket or k)
        except Hata as e:
            hatalar.append(str(e))
    if temiz.get("coin_tanimi"):
        temiz["coin_tanimi"] = temiz["coin_tanimi"].lower()
        if not TOP_KALIBI.fullmatch(temiz["coin_tanimi"]):
            hatalar.append("Dinamik coin listesi 'top20' ya da 'top30_alt' gibi olmalı")
    if "min_sl_yuzde" in temiz and "maks_sl_yuzde" in temiz and temiz["min_sl_yuzde"] > temiz["maks_sl_yuzde"]:
        hatalar.append("Min. stop %, maks. stop %'den büyük olamaz")
    return temiz, hatalar


# ======================= strateji yukleme =======================
class StratejiPaketi:
    """Strateji dosyasi: kod + parametre tanimlari (motor + stratejiye ozel), koddaki varsayilanlarla."""

    def __init__(self, ad, modul):
        self.ad, self.modul = ad, modul
        self.aciklama = (modul.__doc__ or "").strip()
        self.tur = getattr(modul, "TUR", "sinyal")             # sinyal | portfoy
        if self.tur not in ("sinyal", "portfoy"):
            raise ValueError(f"{ad}: TUR 'sinyal' ya da 'portfoy' olmali")
        motor_t = PORTFOY_MOTOR_PARAMETRELERI if self.portfoy else MOTOR_PARAMETRELERI
        self.bot_tanimlar = PORTFOY_BOT_PARAMETRELERI if self.portfoy else BOT_PARAMETRELERI
        vars_ = dict(getattr(modul, "VARSAYILANLAR", {}) or {})
        ozel = dict(getattr(modul, "PARAMETRELER", {}) or {})
        cakisan = set(ozel) & (set(MOTOR_PARAMETRELERI) | set(BOT_PARAMETRELERI) |
                               set(PORTFOY_MOTOR_PARAMETRELERI) | set(PORTFOY_BOT_PARAMETRELERI))
        if cakisan:
            raise ValueError(f"{ad}: PARAMETRELER motor/bot parametre adlarini kullanamaz: {', '.join(cakisan)}")
        bilinmeyen = set(vars_) - set(motor_t)
        if bilinmeyen:
            raise ValueError(f"{ad}: VARSAYILANLAR'da bilinmeyen alan: {', '.join(bilinmeyen)}")
        self.ozel = ozel
        self.tanimlar = {**ozel, **{k: replace(p, varsayilan=vars_[k]) if k in vars_ else p
                                    for k, p in motor_t.items()}}
        bv = dict(getattr(modul, "BOT_VARSAYILANLARI", {}) or {})
        self.bot_varsayilan = {k: (bv[k] if k in bv else p.varsayilan) for k, p in self.bot_tanimlar.items()
                               if k != "coinler"}
        self.bot_varsayilan_coinler = bv.get("coinler")      # "top20" gibi tanim ya da liste

    @property
    def portfoy(self) -> bool:
        return self.tur == "portfoy"

    def kod_varsayilanlari(self) -> dict:
        return {k: p.varsayilan for k, p in self.tanimlar.items()}

    def sinyaller(self, df, ust, ayar):
        return self.modul.sinyaller(df, ust, ayar)

    def baslatma_kontrol(self, degerler: dict, coinler: list) -> list:
        """Strateji dosyasindaki istege bagli kontrol(degerler, coinler) -> hata listesi (baslatmadan once)."""
        f = getattr(self.modul, "kontrol", None)
        return list(f(degerler, coinler) or []) if f else []


def _yol(ad: str) -> str:
    return os.path.join(STRATEJI_KLASORU, f"{ad}.py")


def _modul(ad: str, yeniden: bool, kopya: bool):
    isim = f"stratejiler.{ad}"
    if KOK not in sys.path:
        sys.path.insert(0, KOK)
    if kopya:             # calisan bot icin ayri kopya: dosya sonra degisir / yeniden yuklenirse bu bot etkilenmez
        spec = importlib.util.spec_from_file_location(isim, _yol(ad))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    if yeniden and isim in sys.modules:
        return importlib.reload(sys.modules[isim])
    return importlib.import_module(isim)


def strateji_adlari() -> list:
    if not os.path.isdir(STRATEJI_KLASORU):
        return []
    return sorted(f[:-3] for f in os.listdir(STRATEJI_KLASORU)
                  if f.endswith(".py") and not f.startswith("_") and AD_KALIBI.match(f[:-3]))


def kod_ozeti(ad: str) -> str:
    """Strateji dosyasinin kisa ozeti (calistirma kaydina yazilir: hangi kodla calistigi raporda gorunur)."""
    with open(_yol(ad), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


def strateji_yukle(ad: str, yeniden: bool = False, kopya: bool = False) -> StratejiPaketi:
    """yeniden: dosyadaki guncel kodu yukle (panel). kopya: sadece bu cagirana ait ayri modul (calisan bot)."""
    if ad not in strateji_adlari():
        raise Hata(f"strateji bulunamadi: {ad}")
    m = _modul(ad, yeniden, kopya)
    paket = StratejiPaketi(ad, m)
    gerekli = ("agirliklar", "fon_gunu") if paket.portfoy else ("sinyaller",)
    eksik = [f for f in gerekli if not hasattr(m, f)]
    if eksik:
        raise ValueError(f"{ad}: {', '.join(f + '()' for f in eksik)} tanimli olmali")
    _strateji_kaydi(paket)
    return paket


def stratejileri_bul(yeniden: bool = False) -> dict:
    out = {}
    for ad in strateji_adlari():
        try:
            out[ad] = strateji_yukle(ad, yeniden)
        except Exception as e:                      # bozuk bir strateji dosyasi digerlerini engellemesin
            print(f"UYARI strateji {ad} yuklenemedi: {e}")
    return out


def _strateji_kaydi(paket: StratejiPaketi):
    """Strateji DB'de yoksa koddaki varsayilanlarla surum 1 olarak ekle (yeni strateji: onay gerekmez)."""
    if db.satir("SELECT 1 AS x FROM stratejiler WHERE ad=?", paket.ad):
        return
    d = paket.kod_varsayilanlari()
    with db.islem() as c:
        if c.execute("SELECT 1 FROM stratejiler WHERE ad=?", (paket.ad,)).fetchone():
            return
        c.execute("INSERT INTO stratejiler(ad, surum, degerler, guncelleme) VALUES(?,1,?,?)",
                  (paket.ad, db.j(d), db.simdi()))
        c.execute("INSERT INTO strateji_surumleri(strateji, surum, degerler, degisiklikler, aciklama, zaman) "
                  "VALUES(?,1,?,?,?,?)", (paket.ad, db.j(d), "[]", "İlk kayıt (koddaki varsayılanlar)", db.simdi()))


def _tamamla(paket: StratejiPaketi, kayitli: dict) -> dict:
    """DB'deki degerleri koddaki tanimlarla birlestir: yeni eklenen parametre -> kod varsayilani,
    silinen parametre -> atilir, artik gecersiz deger -> kod varsayilani."""
    out = {}
    for k, prm in paket.tanimlar.items():
        if k in kayitli:
            try:
                out[k] = cevir(prm, kayitli[k], k)
                continue
            except Hata:
                pass
        out[k] = prm.varsayilan
    return out


def strateji_kaydi(paket: StratejiPaketi) -> dict:
    r = db.satir("SELECT * FROM stratejiler WHERE ad=?", paket.ad)
    return {"surum": r["surum"], "guncelleme": r["guncelleme"],
            "degerler": _tamamla(paket, db.oku_json(r["degerler"], {}))}


def strateji_degistir(paket: StratejiPaketi, yeni: dict, onay: bool, aciklama: str = "", kismi=True) -> dict:
    """Strateji degerlerini degistirir. Her degisiklik onay ister:
    onay=False -> sadece {"onay_gerekli": True, "degisiklikler": [...]} doner, hicbir sey yazilmaz.
    onay=True  -> yeni surum yazilir."""
    mevcut = strateji_kaydi(paket)
    tam, hatalar = dogrula(paket.tanimlar, yeni, mevcut["degerler"], kismi)
    if hatalar:
        raise Hata("; ".join(hatalar))
    deg = farklar(mevcut["degerler"], tam, paket.tanimlar)
    if not deg:
        return {"degisiklikler": [], "surum": mevcut["surum"]}
    if not onay:
        return {"onay_gerekli": True, "degisiklikler": deg, "surum": mevcut["surum"]}
    with db.islem() as c:
        surum = c.execute("SELECT surum FROM stratejiler WHERE ad=?", (paket.ad,)).fetchone()[0] + 1
        c.execute("UPDATE stratejiler SET surum=?, degerler=?, guncelleme=? WHERE ad=?",
                  (surum, db.j(tam), db.simdi(), paket.ad))
        c.execute("INSERT INTO strateji_surumleri(strateji, surum, degerler, degisiklikler, aciklama, zaman) "
                  "VALUES(?,?,?,?,?,?)", (paket.ad, surum, db.j(tam), db.j(deg), aciklama or "", db.simdi()))
    return {"tamam": True, "degisiklikler": deg, "surum": surum}


def strateji_surumleri(ad: str) -> list:
    out = db.satirlar("SELECT surum, degisiklikler, aciklama, zaman FROM strateji_surumleri "
                      "WHERE strateji=? ORDER BY surum DESC", ad)
    for r in out:
        r["degisiklikler"] = db.oku_json(r["degisiklikler"], [])
    return out


def strateji_surum_degerleri(ad: str, surum: int) -> dict:
    r = db.satir("SELECT degerler FROM strateji_surumleri WHERE strateji=? AND surum=?", ad, surum)
    if not r:
        raise Hata("surum bulunamadi")
    return db.oku_json(r["degerler"], {})


# ======================= botlar =======================
def _bot_satir(r) -> dict:
    if not r:
        return None
    r = dict(r)
    r["degerler"] = db.oku_json(r["degerler"], {})
    r["bot_ayar"] = db.oku_json(r["bot_ayar"], {})
    return r


def bot_oku(bot_id: int) -> dict:
    r = _bot_satir(db.satir("SELECT * FROM botlar WHERE id=?", bot_id))
    if not r:
        raise Hata("bot bulunamadi")
    return r


def botlar() -> list:
    return [_bot_satir(r) for r in db.satirlar("SELECT * FROM botlar ORDER BY ad")]


def bot_tam(bot: dict, paket: StratejiPaketi):
    """Botun etkin degerleri, koddaki tanimlarla tamamlanmis: (strateji_degerleri, bot_ayar)."""
    deg = _tamamla(paket, bot["degerler"])
    ba = {}
    for k, prm in paket.bot_tanimlar.items():
        try:
            ba[k] = cevir(prm, bot["bot_ayar"][k], k) if k in bot["bot_ayar"] else prm.varsayilan
        except Hata:
            ba[k] = prm.varsayilan
    return deg, ba


def ad_kontrol(ad: str):
    if not AD_KALIBI.match(ad or ""):
        raise Hata("Ad küçük harf, rakam ve _ içermeli, harfle başlamalı (2-31 karakter)")
    if db.satir("SELECT 1 AS x FROM botlar WHERE ad=?", ad):
        raise Hata(f"'{ad}' adında bir bot zaten var")


def bot_uret(paket: StratejiPaketi, ad: str, coinler=None) -> int:
    """Stratejinin GUNCEL degerlerinin kopyasiyla yeni bot."""
    ad_kontrol(ad)
    k = strateji_kaydi(paket)
    ba = dict(paket.bot_varsayilan)
    ba["coinler"] = cevir(paket.bot_tanimlar["coinler"], coinler or [], "coinler")
    t = db.simdi()
    return db.calistir("INSERT INTO botlar(ad, strateji, strateji_surum, degerler, bot_ayar, olusturma, guncelleme) "
                       "VALUES(?,?,?,?,?,?,?)", ad, paket.ad, k["surum"], db.j(k["degerler"]), db.j(ba), t, t)


def bot_kopyala(bot: dict, ad: str) -> int:
    ad_kontrol(ad)
    t = db.simdi()
    return db.calistir("INSERT INTO botlar(ad, strateji, strateji_surum, degerler, bot_ayar, olusturma, guncelleme) "
                       "VALUES(?,?,?,?,?,?,?)", ad, bot["strateji"], bot["strateji_surum"], db.j(bot["degerler"]),
                       db.j(bot["bot_ayar"]), t, t)


def bot_kaydet(bot: dict, paket: StratejiPaketi, degerler: dict = None, bot_ayar: dict = None,
               kismi=True, strateji_surum: int = None) -> list:
    """Bot degerlerini yazar (onay YOK). Doner: degisiklik listesi."""
    deg, ba = bot_tam(bot, paket)
    yeni_deg, h1 = dogrula(paket.tanimlar, degerler or {}, deg, kismi)
    yeni_ba, h2 = dogrula(paket.bot_tanimlar, bot_ayar or {}, ba, kismi)
    if h1 or h2:
        raise Hata("; ".join(h1 + h2))
    degisen = farklar(deg, yeni_deg, paket.tanimlar) + farklar(ba, yeni_ba, paket.bot_tanimlar)
    db.calistir("UPDATE botlar SET degerler=?, bot_ayar=?, strateji_surum=COALESCE(?, strateji_surum), guncelleme=? "
                "WHERE id=?", db.j(yeni_deg), db.j(yeni_ba), strateji_surum, db.simdi(), bot["id"])
    return degisen


def bot_sil(bot: dict):
    if any(c["bot_id"] == bot["id"] for c in db.aktif_calistirmalar()):
        raise Hata("Çalışan bot silinemez, önce durdur")
    db.calistir("DELETE FROM botlar WHERE id=?", bot["id"])


def json_ayristir(bot: dict, paket: StratejiPaketi, veri) -> tuple:
    """Bota yapistirilan JSON. Bicimler: {"strateji_degerleri": {...}, "bot_ayar": {...}} ya da duz
    {"risk_yuzde": 1, "ema_n": 30, "coinler": [...]}. Kismi olabilir.
    Doner: (degerler, bot_ayar, hatalar). Dogrulama bot_kaydet'te."""
    import json
    if isinstance(veri, str):
        try:
            veri = json.loads(veri)
        except ValueError as e:
            return {}, {}, [f"JSON okunamadi: {e}"]
    if not isinstance(veri, dict):
        return {}, {}, ["JSON bir nesne olmali: { ... }"]
    if "strateji_degerleri" in veri or "bot_ayar" in veri:
        return dict(veri.get("strateji_degerleri") or {}), dict(veri.get("bot_ayar") or {}), []
    deg, ba, hatalar = {}, {}, []
    for k, v in veri.items():
        if k in ("bot", "strateji", "strateji_surum"):
            continue
        if k in paket.tanimlar:
            deg[k] = v
        elif k in paket.bot_tanimlar:
            ba[k] = v
        else:
            hatalar.append(f"bilinmeyen alan: {k}")
    return deg, ba, hatalar


# ======================= calisma ayarlari =======================
def ayar_olustur(paket: StratejiPaketi, degerler: dict, bot_ayar: dict, ad: str) -> BotAyarlari:
    """Strateji degerleri + bot ayarlari -> motorun kullandigi BotAyarlari (p: stratejiye ozel parametreler)."""
    alanlar = {f.name for f in fields(BotAyarlari)}
    ortak = {k: v for k, v in degerler.items() if k in alanlar}
    ortak.update({k: v for k, v in bot_ayar.items() if k in alanlar})
    p = {k: degerler.get(k, prm.varsayilan) for k, prm in paket.ozel.items()}
    return BotAyarlari(**ortak, ad=ad, p=p)


def alan_listesi(tanimlar: dict, degerler: dict, karsilastir: dict = None) -> list:
    """Panel icin alan bilgileri. karsilastir: 'referans' degerler (bot icin strateji degerleri)."""
    out = []
    for k, p in tanimlar.items():
        a = {"ad": k, "etiket": p.etiket or k, "kategori": p.kategori, "tip": p.tip, "deger": degerler.get(k),
             "varsayilan": p.varsayilan, "min": p.min, "max": p.max, "adim": p.adim, "aciklama": p.aciklama,
             "secenekler": p.secenekler, "bos_olabilir": p.bos_olabilir}
        if karsilastir is not None:
            a["referans"] = karsilastir.get(k)
            a["farkli"] = not esit(karsilastir.get(k), degerler.get(k))
        out.append(a)
    return out
