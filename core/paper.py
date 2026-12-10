"""Paper (sanal) hesap: hic emir gondermez, API anahtari kullanmaz. Giris anlik fiyattan yapilir; cikislari
(SL, kademeli stop, TP, trailing, zaman stopu) motor fiyat takibiyle uygular.
- Fiyat ~0.5 sn'de bir okunur; aradaki en dusuk / en yuksek islem fiyati (websocket) da dikkate alinir
  (yeni acilan pozisyonda ilk turda alinmaz: aralik giristen onceki fiyatlari da icerir).
  Ayni aralikta hem stop hem hedef gorulduyse stop sayilir (kotumser).
- Komisyon ve kayma ayarlardaki tahminlerle (komisyon, kayma), TP limit emirde maker komisyonu. Funding yok.
- Demo'daki gibi stop/TP emri borsada beklemez: motor kapaliyken olan fiyat hareketi kacirilir; motor yeniden
  baslayinca pozisyon guncel fiyatla degerlendirilir."""
import ccxt

from .motor import HesapTemel, Pozisyon, boyut, kademe, seviyeler, stop_nedeni

MAKER = 0.0002         # TP limit emir komisyonu (%0.02)


class PaperHesap(HesapTemel):
    def __init__(self, ayar, ex, kaydet=None, sakla=None, olay=None):
        super().__init__(ayar, kaydet, sakla, olay)
        self.ex = ex                      # anahtarsiz borsa nesnesi: sadece fiyat / miktar hassasiyeti icin
        self.son_fiyat: dict = {}
        self._yeni: set = set()           # son senkron'dan sonra acilan pozisyonlar

    def serbest(self) -> float:
        return self.bakiye - sum(p.marjin for p in self.pozlar.values())

    def hazirla(self, semboller, kayitli: dict):
        """Kayitli sanal pozisyonlari devral (motor yeniden basladiysa). Doner: (semboller, dislanan)."""
        self.pozlar.update(kayitli)
        return list(semboller), []

    def ac(self, s, yon, fiyat, atr_deger, t, etiket):
        a, ex = self.ayar, self.ex
        giris = fiyat * (1 + yon * a.kayma)
        sv = seviyeler(a, yon, giris, atr_deger)
        notional, kaldirac, risk = boyut(a, self.bakiye, self.serbest(), sv["stop_pct"])
        min_cost = ((ex.markets[s].get("limits") or {}).get("cost") or {}).get("min") or 5
        if notional < max(5, min_cost) * 1.05:
            return None
        try:
            adet = float(ex.amount_to_precision(s, notional / giris))
        except ccxt.InvalidOrder:
            return None
        px = lambda x: float(ex.price_to_precision(s, x))
        p = Pozisyon(s, yon, giris, adet, kaldirac, adet * giris / kaldirac, px(sv["sl"]),
                     px(sv["tp"]) if sv["tp"] else None, px(sv["act"]), sv["trail_pct"], sv["atr"], risk,
                     t, adet * giris * a.komisyon, dict(etiket), tepe=giris)
        self._acildi(p)
        self._yeni.add(s)
        return p

    def senkron(self, fiyatlar: dict, araliklar: dict, t: int):
        """Her turda: acik pozisyonlarin cikis kosullari."""
        for s in list(self.pozlar):
            p, px = self.pozlar[s], fiyatlar.get(s)
            if not px:
                continue
            self.son_fiyat[s] = px
            dusuk, yuksek = (px, px) if s in self._yeni else araliklar.get(s, (px, px))
            dusuk, yuksek = min(dusuk, px), max(yuksek, px)
            aleyhte, lehte = (dusuk, yuksek) if p.yon == 1 else (yuksek, dusuk)
            stop, neden = self._stop(p)
            if p.yon * (aleyhte - stop) <= 0:
                self._kapat(s, t, neden, stop if p.yon * (px - stop) >= 0 else px)   # bosluk varsa daha kotu fiyat
                continue
            if p.tp and p.yon * (lehte - p.tp) >= 0:
                self._kapat(s, t, "TAKE PROFIT", p.tp, limit=self.ayar.tp_limit)
                continue
            p.tepe = max(p.tepe, lehte) if p.yon == 1 else min(p.tepe, lehte)
            if p.yon * (p.tepe - p.act) >= 0:
                p.trail_aktif = True
                p.tstop = p.tepe * (1 - p.yon * p.trail_pct / 100)
            k = kademe(self.ayar, p, px)
            if k:
                sl = float(self.ex.price_to_precision(s, k[1]))
                tasindi, p.kademe, p.sl = sl != p.sl, k[0], sl
                self.pozlari_sakla()
                if tasindi and self.olay:
                    self.olay("KADEME", p)
            if t - p.giris_t >= self.ayar.zaman_stopu_mum * self.ayar.tf_ms:
                self._kapat(s, t, "ZAMAN STOPU", px)
        self._yeni.clear()

    @staticmethod
    def _stop(p: Pozisyon):
        """Gecerli stop seviyesi ve kapanis nedeni (SL ya da trailing, hangisi daha yakinsa)."""
        if p.tstop is not None and p.yon * (p.tstop - p.sl) > 0:
            return p.tstop, "TRAILING STOP"
        return p.sl, stop_nedeni(p)

    def kapat(self, s, t, neden):
        p = self.pozlar[s]
        return self._kapat(s, t, neden, self.son_fiyat.get(s, p.giris))

    def _kapat(self, s, t, neden, fiyat, limit=False):
        p = self.pozlar.pop(s)
        a = self.ayar
        cikis = fiyat if limit else fiyat * (1 - p.yon * a.kayma)
        brut = p.yon * (cikis - p.giris) * p.adet
        kom = p.adet * cikis * (MAKER if limit else a.komisyon)
        return self.kapanis_kaydet(p, cikis, t, neden, brut, kom)
