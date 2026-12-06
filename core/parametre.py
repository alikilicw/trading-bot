"""Bot yukleme ve parametre sistemi.
- Her bot dosyasi: AYARLAR (ortak ayarlar), PARAMETRELER (bota ozel), sinyaller(df, ust, ayar).
- Panelden degistirilen degerler botlar/ayarlar/<bot>.json dosyasina yazilir; dosyadaki varsayilanlarin ustune gecer.
- Bota ozel parametreler sinyaller() icinde ayar.p["ad"] olarak okunur."""
import importlib
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, fields, replace
from typing import Optional

from .motor import BotAyarlari
from .veri import KOK, TF_MS

BOT_KLASORU = os.path.join(KOK, "botlar")
AYAR_KLASORU = os.path.join(BOT_KLASORU, "ayarlar")
AD_KALIBI = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


@dataclass
class Param:
    """Bota ozel bir parametre. Tipi varsayilan degerden anlasilir (int, float, bool, str)."""
    varsayilan: object
    min: Optional[float] = None
    max: Optional[float] = None
    adim: Optional[float] = None
    aciklama: str = ""
    secenekler: Optional[list] = None      # str parametreler icin secim listesi

    @property
    def tip(self) -> str:
        v = self.varsayilan
        return "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else \
            "float" if isinstance(v, float) else "str"


# Panelde gosterilen ortak ayarlar: (grup, etiket, aciklama, min, max, adim)
_A = lambda grup, etiket, aciklama="", mn=None, mx=None, adim=None, sec=None: dict(
    grup=grup, etiket=etiket, aciklama=aciklama, min=mn, max=mx, adim=adim, secenekler=sec)
ORTAK_ALANLAR = {
    "zaman_dilimi": _A("Zaman ve coinler", "Ana mum", "Kararlar bu mumun kapanışında verilir", sec=list(TF_MS)),
    "ust_zaman_dilimi": _A("Zaman ve coinler", "Üst zaman dilimi", "Trend filtresi için", sec=list(TF_MS)),
    "coinler": _A("Zaman ve coinler", "Coinler", "top20, top30_alt (BTC/ETH hariç) ya da BTC,ETH,SOL gibi liste"),
    "risk_yuzde": _A("Risk", "İşlem başı risk %", "Stop olursa bakiyenin yüzde kaçı kaybedilir", 0.05, 10, 0.05),
    "maks_kaldirac": _A("Risk", "Maks. kaldıraç", "Likidasyon her zaman stoptan en az 2 kat uzakta tutulur", 1, 50, 1),
    "maks_pozisyon": _A("Risk", "Maks. açık pozisyon", "", 1, 50, 1),
    "ayni_yon_maks": _A("Risk", "Aynı yönde maks.", "Aynı anda en fazla kaç LONG (ya da SHORT)", 1, 50, 1),
    "gunluk_zarar_limiti": _A("Risk", "Günlük zarar limiti %", "Dolunca o gün (UTC) yeni pozisyon açılmaz", 0.5, 100, 0.5),
    "baslangic_bakiye": _A("Risk", "Başlangıç bakiyesi (USDT)", "Backtest/paper; demo'da botun sanal alt bakiyesi", 50, 1e7, 50),
    "bilesik": _A("Risk", "Bileşik büyüme", "Açık: risk güncel bakiyeye göre. Kapalı: başlangıç bakiyesine göre"),
    "sl_atr": _A("Çıkış", "Stop (ATR)", "Girişin kaç ATR aleyhine stop", 0.2, 10, 0.1),
    "min_sl_yuzde": _A("Çıkış", "Min. stop %", "Stop mesafesi en az", 0.05, 10, 0.05),
    "maks_sl_yuzde": _A("Çıkış", "Maks. stop %", "Stop mesafesi en fazla", 0.1, 20, 0.1),
    "tp_atr": _A("Çıkış", "Take profit (ATR)", "0 = TP yok, sadece trailing", 0, 20, 0.1),
    "tp_limit": _A("Çıkış", "TP limit emir", "Açık: TP maker komisyonuyla, kaymasız"),
    "trail_baslangic_atr": _A("Çıkış", "Trailing başlangıcı (ATR)", "Kâr bu kadar ATR olunca başlar", 0.1, 20, 0.1),
    "trail_mesafe_atr": _A("Çıkış", "Trailing mesafesi (ATR)", "En iyi fiyattan bu kadar geri gelince kapatır", 0.1, 20, 0.1),
    "zaman_stopu_mum": _A("Çıkış", "Zaman stopu (mum)", "Bu kadar mum sonra hâlâ açıksa kapat", 1, 5000, 1),
    "bekleme_mum": _A("Çıkış", "Bekleme (mum)", "Kapanıştan sonra aynı coinde bekle", 0, 500, 1),
    "funding_esik": _A("Giriş", "Funding eşiği %", "Boş = kapalı. Örnek 0.05: funding > %0.05 iken LONG açma", 0, 1, 0.01),
    "backtest_baslangic": _A("Backtest", "Başlangıç tarihi", "YYYY-AA-GG"),
    "backtest_bitis": _A("Backtest", "Bitiş tarihi", "YYYY-AA-GG"),
    "egitim_orani": _A("Backtest", "Eğitim oranı", "Dönemin bu kadarı eğitim, kalanı test", 0.3, 0.95, 0.05),
    "komisyon": _A("Maliyet", "Taker komisyon", "0.0005 = %0.05", 0, 0.01, 0.0001),
    "maker_komisyon": _A("Maliyet", "Maker komisyon", "0.0002 = %0.02", 0, 0.01, 0.0001),
    "kayma": _A("Maliyet", "Tahmini kayma", "Her alım/satımda, 0.0002 = %0.02", 0, 0.01, 0.0001),
}
_TIPLER = {f.name: f.type for f in fields(BotAyarlari)}


def _tip_adi(alan: str) -> str:
    v = getattr(BotAyarlari(), alan)
    if alan == "coinler":
        return "coinler"
    if alan == "funding_esik":
        return "float_bos"
    if alan in ("zaman_dilimi", "ust_zaman_dilimi"):
        return "secim"
    return "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else \
        "float" if isinstance(v, float) else "str"


class BotPaketi:
    """Backtest / canli / analiz modullerinin bekledigi arayuz: AYARLAR ve sinyaller()."""

    def __init__(self, ad, modul, ayar: BotAyarlari, parametreler: dict, aktif: bool):
        self.ad, self.modul, self.AYARLAR, self.PARAMETRELER, self.AKTIF = ad, modul, ayar, parametreler, aktif
        self.aciklama = (modul.__doc__ or "").strip()

    def sinyaller(self, df, ust, ayar):
        return self.modul.sinyaller(df, ust, ayar)

    def kopya(self, degisiklik: dict) -> "BotPaketi":
        """Bazi degerleri degistirilmis kopya (tarama icin). Ortak ve ozel parametreler karisik verilebilir."""
        ortak = {k: v for k, v in degisiklik.items() if k in _TIPLER and k != "p"}
        ozel = {k: v for k, v in degisiklik.items() if k not in ortak}
        ay = replace(self.AYARLAR, **ortak, p={**self.AYARLAR.p, **ozel})
        return BotPaketi(self.ad, self.modul, ay, self.PARAMETRELER, self.AKTIF)


# ---------------- ayar dosyalari ----------------
def ayar_yolu(ad: str) -> str:
    return os.path.join(AYAR_KLASORU, f"{ad}.json")


def oku_ayarlar(ad: str) -> dict:
    yol = ayar_yolu(ad)
    if os.path.exists(yol):
        with open(yol, encoding="utf-8") as f:
            d = json.load(f)
        return {"aktif": d.get("aktif"), "ortak": d.get("ortak") or {}, "ozel": d.get("ozel") or {}}
    return {"aktif": None, "ortak": {}, "ozel": {}}


def yaz_ayarlar(ad: str, veri: dict):
    os.makedirs(AYAR_KLASORU, exist_ok=True)
    with open(ayar_yolu(ad), "w", encoding="utf-8") as f:
        json.dump(veri, f, indent=1, ensure_ascii=False)


def _cevir(deger, tip, mn=None, mx=None, secenekler=None, alan=""):
    """Panelden gelen degeri tipine cevirir ve sinirlari kontrol eder. Hata: ValueError(mesaj)."""
    if tip == "bool":
        if isinstance(deger, str):
            return deger.strip().lower() in ("1", "true", "evet", "on", "acik")
        return bool(deger)
    if tip == "float_bos":
        if deger in (None, ""):
            return None
        tip = "float"
    if tip == "coinler":
        if isinstance(deger, list):
            liste = [str(x).strip().upper() for x in deger if str(x).strip()]
        else:
            s = str(deger).strip()
            if re.fullmatch(r"top\d{1,3}(_alt)?", s.lower()):
                return s.lower()
            liste = [x.strip().upper() for x in s.split(",") if x.strip()]
        if not liste or not all(re.fullmatch(r"[A-Z0-9]{1,20}", x) for x in liste):
            raise ValueError(f"{alan}: 'top20', 'top30_alt' ya da 'BTC,ETH' gibi olmali")
        return liste
    if tip in ("secim", "str"):
        s = str(deger).strip()
        if secenekler and s not in secenekler:
            raise ValueError(f"{alan}: su degerlerden biri olmali: {', '.join(map(str, secenekler))}")
        if alan.startswith("backtest_") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError(f"{alan}: tarih YYYY-AA-GG olmali")
        return s
    try:
        v = int(float(deger)) if tip == "int" else float(deger)
    except (TypeError, ValueError):
        raise ValueError(f"{alan}: sayi olmali")
    if mn is not None and v < mn:
        raise ValueError(f"{alan}: en az {mn} olmali")
    if mx is not None and v > mx:
        raise ValueError(f"{alan}: en fazla {mx} olmali")
    return v


def dogrula(paket: BotPaketi, ortak: dict, ozel: dict):
    """Doner: (temiz_ortak, temiz_ozel, hatalar)."""
    t_ortak, t_ozel, hatalar = {}, {}, []
    for k, v in (ortak or {}).items():
        if k not in ORTAK_ALANLAR:
            hatalar.append(f"bilinmeyen ayar: {k}")
            continue
        m = ORTAK_ALANLAR[k]
        try:
            t_ortak[k] = _cevir(v, _tip_adi(k), m["min"], m["max"], m["secenekler"], k)
        except ValueError as e:
            hatalar.append(str(e))
    for k, v in (ozel or {}).items():
        prm = paket.PARAMETRELER.get(k)
        if prm is None:
            hatalar.append(f"bilinmeyen parametre: {k}")
            continue
        try:
            t_ozel[k] = _cevir(v, prm.tip, prm.min, prm.max, prm.secenekler, k)
        except ValueError as e:
            hatalar.append(str(e))
    birlesik = {**{k: getattr(paket.AYARLAR, k) for k in ORTAK_ALANLAR}, **t_ortak}
    if birlesik["min_sl_yuzde"] > birlesik["maks_sl_yuzde"]:
        hatalar.append("min. stop %, maks. stop %'den buyuk olamaz")
    if birlesik["backtest_baslangic"] >= birlesik["backtest_bitis"]:
        hatalar.append("backtest baslangici bitisten once olmali")
    return t_ortak, t_ozel, hatalar


# ---------------- yukleme ----------------
def _modul(ad: str, yeniden: bool):
    isim = f"botlar.{ad}"
    if KOK not in sys.path:
        sys.path.insert(0, KOK)
    if yeniden and isim in sys.modules:
        return importlib.reload(sys.modules[isim])
    return importlib.import_module(isim)


def bot_yukle(ad: str, yeniden: bool = False, ayar_dosyasi: bool = True) -> BotPaketi:
    m = _modul(ad, yeniden)
    if not hasattr(m, "AYARLAR") or not hasattr(m, "sinyaller"):
        raise ValueError(f"{ad}: AYARLAR ve sinyaller() tanimli olmali")
    prm = dict(getattr(m, "PARAMETRELER", {}) or {})
    p = {k: v.varsayilan for k, v in prm.items()}
    ay = replace(m.AYARLAR, ad=ad, p=p)
    aktif = bool(getattr(m, "AKTIF", True))
    paket = BotPaketi(ad, m, ay, prm, aktif)
    if ayar_dosyasi:
        d = oku_ayarlar(ad)
        ortak, ozel, hatalar = dogrula(paket, d["ortak"], d["ozel"])
        if hatalar:
            print(f"UYARI {ad} ayar dosyasinda gecersiz degerler atlandi: {'; '.join(hatalar)}")
        paket.AYARLAR = replace(ay, **ortak, p={**p, **ozel})
        if d["aktif"] is not None:
            paket.AKTIF = bool(d["aktif"])
    return paket


def bot_adlari() -> list:
    return sorted(f[:-3] for f in os.listdir(BOT_KLASORU)
                  if f.endswith(".py") and not f.startswith("_") and AD_KALIBI.match(f[:-3]))


def botlari_bul(hepsi: bool = False, yeniden: bool = False) -> dict:
    out = {}
    for ad in bot_adlari():
        try:
            b = bot_yukle(ad, yeniden)
        except Exception as e:                      # bozuk bir bot dosyasi digerlerini engellemesin
            print(f"UYARI {ad} yuklenemedi: {e}")
            continue
        if hepsi or b.AKTIF:
            out[ad] = b
    return out


def bot_kopyala(kaynak: str, yeni: str):
    if not AD_KALIBI.match(yeni):
        raise ValueError("Bot adi kucuk harf, rakam ve _ icermeli, harfle baslamali (2-31 karakter)")
    hedef = os.path.join(BOT_KLASORU, f"{yeni}.py")
    if os.path.exists(hedef):
        raise ValueError(f"'{yeni}' adinda bir bot zaten var")
    shutil.copyfile(os.path.join(BOT_KLASORU, f"{kaynak}.py"), hedef)
    if os.path.exists(ayar_yolu(kaynak)):
        os.makedirs(AYAR_KLASORU, exist_ok=True)
        shutil.copyfile(ayar_yolu(kaynak), ayar_yolu(yeni))


def ayar_json(ayar: BotAyarlari) -> dict:
    """Botun etkin ayarlari, panelden geri yapistirilabilecek formatta."""
    return {"bot": ayar.ad, "ortak": {k: getattr(ayar, k) for k in ORTAK_ALANLAR}, "ozel": dict(ayar.p)}


def _esit(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) < 1e-12
    return a == b


def json_ayristir(paket: BotPaketi, veri):
    """Panele yapistirilan JSON'u dogrular. Iki bicim kabul edilir:
    {"bot": ..., "ortak": {...}, "ozel": {...}}  ya da duz {"risk_yuzde": 1, "rsi_long_alt": 55}.
    Kismi olabilir: verilmeyen ayarlar aynen kalir.
    Doner: (temiz_ortak, temiz_ozel, degisiklikler, hatalar, uyarilar)."""
    hatalar, uyarilar = [], []
    if isinstance(veri, str):
        try:
            veri = json.loads(veri)
        except ValueError as e:
            return {}, {}, [], [f"JSON okunamadi: {e}"], []
    if not isinstance(veri, dict):
        return {}, {}, [], ["JSON bir nesne olmali: { ... }"], []
    ortak, ozel = {}, {}
    if "ortak" in veri or "ozel" in veri:
        fazla = set(veri) - {"bot", "ortak", "ozel"}
        if fazla:
            hatalar.append(f"bilinmeyen ust alan: {', '.join(sorted(fazla))}")
        ortak, ozel = dict(veri.get("ortak") or {}), dict(veri.get("ozel") or {})
    else:
        for k, v in veri.items():
            if k == "bot":
                continue
            if k in ORTAK_ALANLAR:
                ortak[k] = v
            elif k in paket.PARAMETRELER:
                ozel[k] = v
            else:
                hatalar.append(f"bilinmeyen alan: {k}")
    bot = veri.get("bot")
    if bot and bot != paket.ad:
        uyarilar.append(f"Bu JSON '{bot}' botuna ait; '{paket.ad}' botuna uygulanacak.")
    t_ortak, t_ozel, h = dogrula(paket, ortak, ozel)
    hatalar += h
    degisiklik = []
    for k, v in t_ortak.items():
        eski = getattr(paket.AYARLAR, k)
        if not _esit(eski, v):
            degisiklik.append({"alan": k, "tur": "ortak", "eski": eski, "yeni": v})
    for k, v in t_ozel.items():
        eski = paket.AYARLAR.p.get(k)
        if not _esit(eski, v):
            degisiklik.append({"alan": k, "tur": "ozel", "eski": eski, "yeni": v})
    return t_ortak, t_ozel, degisiklik, hatalar, uyarilar


def ayar_ozeti(paket: BotPaketi) -> dict:
    """Panel icin: ortak ve ozel ayarlarin mevcut degerleri, varsayilanlari ve aciklamalari."""
    varsayilan = paket.modul.AYARLAR
    ortak = []
    for k, m in ORTAK_ALANLAR.items():
        ortak.append({**m, "ad": k, "tip": _tip_adi(k), "deger": getattr(paket.AYARLAR, k),
                      "varsayilan": getattr(varsayilan, k)})
    ozel = [{"ad": k, "tip": p.tip, "deger": paket.AYARLAR.p.get(k, p.varsayilan), "varsayilan": p.varsayilan,
             "min": p.min, "max": p.max, "adim": p.adim, "aciklama": p.aciklama, "secenekler": p.secenekler}
            for k, p in paket.PARAMETRELER.items()]
    return {"ad": paket.ad, "aktif": paket.AKTIF, "aciklama": paket.aciklama, "ortak": ortak, "ozel": ozel,
            "degisti": bool(oku_ayarlar(paket.ad)["ortak"] or oku_ayarlar(paket.ad)["ozel"])}
