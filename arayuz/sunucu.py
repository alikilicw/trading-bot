"""Kontrol paneli sunucusu. Sadece Python standart kutuphanesi (ek paket yok). Giris tek sifreyle (PANEL_SIFRE).
Veriler SQLite'ta (core/db.py). Botlari panel degil MOTOR calistirir (runner.py motor, ayri surec): panel
calistirmalar + komutlar tablosuna yazar, motor alir. Panel motoru gerekirse kendisi baslatir; panel kapansa da
motor ve botlar calismaya devam eder."""
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KOK)

from core import db  # noqa: E402
from core import parametre as P  # noqa: E402
from core.veri import TF_MS, coin  # noqa: E402

STATIK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
MOTOR_LOG = os.path.join(KOK, "data", "motor.log")
OTURUM_SN = 7 * 24 * 3600


class Hata(Exception):
    def __init__(self, mesaj, kod=400):
        super().__init__(mesaj)
        self.kod = kod


# ======================= motor sureci =======================
_motor_kilit = threading.Lock()
_motor_son_baslatma = [0.0]


def motor_baslat() -> bool:
    """Motor canli degilse ayri surec olarak baslatir. Doner: yeni baslatildi mi."""
    with _motor_kilit:
        if db.motor_durumu()["canli"] or time.time() - _motor_son_baslatma[0] < 20:
            return False
        os.makedirs(os.path.dirname(MOTOR_LOG), exist_ok=True)
        log = open(MOTOR_LOG, "ab")
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        subprocess.Popen([sys.executable, "-u", os.path.join(KOK, "runner.py"), "motor"], cwd=KOK, stdout=log,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, **kw)
        log.close()
        _motor_son_baslatma[0] = time.time()
        return True


def _anahtarlar_var() -> bool:
    from dotenv import dotenv_values
    env = {**dotenv_values(os.path.join(KOK, ".env")), **os.environ}
    return bool(env.get("BINANCE_FUTURES_KEY") and env.get("BINANCE_FUTURES_SECRET"))


# ======================= demo hesap =======================
_DEMO = {"ex": None}


def _demo_ex():
    if _DEMO["ex"] is None:
        from core.canli import demo_borsa
        ex = demo_borsa()
        ex.load_markets()
        _DEMO["ex"] = ex
    return _DEMO["ex"]


def hesap_durumu():
    import ccxt
    try:
        ex = _demo_ex()
        bal = (ex.fetch_balance().get("USDT") or {})
        sahip = {c: a["bot_ad"] for a in db.aktif_calistirmalar() if a["mod"] == "demo" for c in a["coinler"]}
        poz = []
        for p in ex.fetch_positions():
            if float(p.get("contracts") or 0) > 0:
                c = coin(p["symbol"])
                poz.append({"coin": c, "yon": (p.get("side") or "").upper(), "adet": float(p["contracts"]),
                            "giris": float(p.get("entryPrice") or 0), "kaldirac": p.get("leverage"),
                            "kz": float(p.get("unrealizedPnl") or 0), "likidasyon": p.get("liquidationPrice"),
                            "bot": sahip.get(c)})
        emir = 0
        for prm in ({}, {"trigger": True}):
            try:
                emir += len(ex.fetch_open_orders(None, params=prm))
            except ccxt.BaseError:
                pass
        return {"toplam": float(bal.get("total") or 0), "bos": float(bal.get("free") or 0), "pozisyonlar": poz,
                "emir": emir, "zaman": time.strftime("%H:%M:%S")}
    except SystemExit as e:
        return {"hata": str(e)}
    except Exception as e:
        _DEMO["ex"] = None
        return {"hata": f"Demo hesaba baglanilamadi: {str(e)[:200]}"}


# ======================= stratejiler =======================
def _paket(ad):
    try:
        return P.strateji_yukle(ad, yeniden=True)
    except P.Hata as e:
        raise Hata(str(e), 404)
    except Exception as e:
        raise Hata(f"strateji yuklenemedi: {e}")


def strateji_listesi():
    paketler = P.stratejileri_bul(yeniden=True)
    sayilar = {r["strateji"]: r["n"] for r in db.satirlar("SELECT strateji, COUNT(*) AS n FROM botlar GROUP BY strateji")}
    out = []
    for ad, pk in paketler.items():
        k = P.strateji_kaydi(pk)
        out.append({"ad": ad, "ozet": pk.aciklama.split("\n")[0], "surum": k["surum"], "guncelleme": k["guncelleme"],
                    "zaman_dilimi": _zaman_ozeti(k["degerler"]), "bot_sayisi": sayilar.get(ad, 0), "tur": pk.tur})
    return out


def _zaman_ozeti(degerler) -> str:
    """Listelerde gosterilen zaman: sinyal stratejisinde ana mum, portfoyde rebalans araligi."""
    if degerler.get("zaman_dilimi"):
        return degerler["zaman_dilimi"]
    return f"{degerler['rebalans_gun']}g rebalans" if degerler.get("rebalans_gun") else ""


def strateji_detay(ad):
    pk = _paket(ad)
    k = P.strateji_kaydi(pk)
    return {"ad": ad, "aciklama": pk.aciklama, "surum": k["surum"], "guncelleme": k["guncelleme"],
            "alanlar": P.alan_listesi(pk.tanimlar, k["degerler"]), "surumler": P.strateji_surumleri(ad),
            "uyarilar": P.uyarilar(k["degerler"]),
            "botlar": [{"id": b["id"], "ad": b["ad"], "strateji_surum": b["strateji_surum"]}
                       for b in P.botlar() if b["strateji"] == ad],
            "bot_coin_onerisi": pk.bot_varsayilan_coinler, "tur": pk.tur}


def _coin_tanimi_coz(tanim, kaynak="demo"):
    if isinstance(tanim, list):
        return tanim
    if not tanim:
        return []
    from core.veri import top_coinler
    try:
        return top_coinler(str(tanim), kaynak)
    except ValueError as e:
        raise Hata(str(e))
    except Exception as e:
        raise Hata(f"Coin listesi alinamadi (Binance): {str(e)[:150]}")


def coin_secenekleri(yenile=False, kaynak="demo"):
    """Coin secici icin: kaynakta islem gorebilen coinler (gercek hacme gore) + hangi botlarda kullanildiklari.
    'calisiyor': coin kilidi olan (calisan demo) bot."""
    from core.veri import coin_listesi
    if kaynak not in ("demo", "gercek"):
        raise Hata("kaynak demo ya da gercek olmali")
    try:
        liste = coin_listesi(yenile, kaynak)
    except Exception as e:
        raise Hata(f"Coin listesi alinamadi (Binance): {str(e)[:150]}")
    aktif = {a["bot_id"] for a in db.aktif_calistirmalar() if a["mod"] == "demo"}
    kullanan = {}
    for b in P.botlar():
        for c in b["bot_ayar"].get("coinler") or []:
            kullanan.setdefault(c, []).append({"id": b["id"], "ad": b["ad"], "calisiyor": b["id"] in aktif})
    return {"coinler": liste, "kullanan": kullanan}


# ======================= botlar =======================
def _bot(bot_id):
    try:
        return P.bot_oku(int(bot_id))
    except (P.Hata, ValueError):
        raise Hata("bot bulunamadi", 404)


def _aktif_haritasi():
    return {a["bot_id"]: a for a in db.aktif_calistirmalar()}


def bot_listesi():
    aktif = _aktif_haritasi()
    surumler = {r["ad"]: r["surum"] for r in db.satirlar("SELECT ad, surum FROM stratejiler")}
    out = []
    for b in P.botlar():
        a = aktif.get(b["id"])
        out.append({"id": b["id"], "ad": b["ad"], "strateji": b["strateji"], "strateji_surum": b["strateji_surum"],
                    "strateji_guncel_surum": surumler.get(b["strateji"]), "mod": b["bot_ayar"].get("mod", "demo"),
                    "zaman_dilimi": _zaman_ozeti(b["degerler"]),
                    "coin_sayisi": len(b["bot_ayar"].get("coinler") or []),
                    "coin_tanimi": b["bot_ayar"].get("coin_tanimi") or "",
                    "durum": a["durum"] if a else None, "calistirma_id": a["id"] if a else None})
    return out


def calistirma_listesi(bot_id=None, limit=200):
    kosul, a = ("WHERE c.bot_id=?", (bot_id,)) if bot_id is not None else ("", ())
    return db.satirlar(f"""SELECT c.id, c.bot_id, c.bot_ad, c.strateji, c.strateji_surum, c.durum, c.baslangic,
        c.bitis, c.neden, c.coinler, c.mod, COUNT(i.id) AS islem, COALESCE(SUM(i.net), 0) AS net
        FROM calistirmalar c LEFT JOIN islemler i ON i.calistirma_id=c.id {kosul}
        GROUP BY c.id ORDER BY c.id DESC LIMIT ?""", *a, limit)


def bot_detay(bot_id):
    b = _bot(bot_id)
    pk = _paket(b["strateji"])
    deg, ba = P.bot_tam(b, pk)
    sk = P.strateji_kaydi(pk)
    a = _aktif_haritasi().get(b["id"])
    calisma = None
    if a:
        snap = db.oku_json(db.satir("SELECT ayarlar FROM calistirmalar WHERE id=?", a["id"])["ayarlar"], {})
        bekleyen = P.farklar(snap.get("strateji_degerleri") or {}, deg, pk.tanimlar) + \
            P.farklar(snap.get("bot_ayar") or {}, ba, pk.bot_tanimlar)
        calisma = {"id": a["id"], "durum": a["durum"], "baslangic": a["baslangic"], "bekleyen": bekleyen}
    return {"id": b["id"], "ad": b["ad"], "strateji": b["strateji"], "strateji_surum": b["strateji_surum"],
            "strateji_guncel_surum": sk["surum"], "strateji_aciklama": pk.aciklama,
            "mod": ba["mod"], "kaynak": _kaynak(ba), "uyarilar": P.uyarilar(deg),
            "olusturma": b["olusturma"], "guncelleme": b["guncelleme"],
            "alanlar": P.alan_listesi(pk.tanimlar, deg, sk["degerler"]),
            "bot_alanlar": P.alan_listesi(pk.bot_tanimlar, ba), "tur": pk.tur,
            "strateji_farki": P.farklar(sk["degerler"], deg, pk.tanimlar),
            "calisma": calisma, "calistirmalar": calistirma_listesi(b["id"], 50),
            "json": {"bot": b["ad"], "strateji": b["strateji"], "strateji_degerleri": deg, "bot_ayar": ba}}


def _kaynak(ba) -> str:
    """Botun fiyat kaynagi: demo bot her zaman demo borsada (portfoy: demo_fon_gercek fiyati demodan alir)."""
    return "gercek" if ba["mod"] == "paper" and ba.get("fiyat_kaynagi") == "gercek" else "demo"


def bot_baslat(bot_id, onay: bool):
    b = _bot(bot_id)
    pk = _paket(b["strateji"])
    deg, ba = P.bot_tam(b, pk)
    paper = ba["mod"] == "paper"
    coinler = _coin_tanimi_coz(ba["coin_tanimi"], _kaynak(ba)) if ba.get("coin_tanimi") else (ba.get("coinler") or [])
    if not coinler:
        raise Hata("Bota coin atanmamış. Önce coin listesini doldur ve kaydet.")
    engel = pk.baslatma_kontrol(deg, coinler)
    if engel:
        raise Hata("Başlatılamadı: " + "; ".join(engel))
    if not paper and not _anahtarlar_var():
        raise Hata(".env dosyasinda BINANCE_FUTURES_KEY / BINANCE_FUTURES_SECRET yok")

    def cakismalar(aktif):
        """Coin kilidi sadece calisan demo botlar arasinda."""
        out = []
        for a in aktif:
            if a["bot_id"] == b["id"]:
                raise Hata("Bu bot zaten çalışıyor.")
            if paper or a["mod"] == "paper":
                continue
            ortak = sorted(set(a["coinler"]) & set(coinler))
            if ortak:
                out.append(f"'{a['bot_ad']}' botu şu coinlerde çalışıyor: {', '.join(ortak)}")
        return out

    engel = cakismalar(db.aktif_calistirmalar())
    if engel:
        raise Hata("Başlatılamadı. " + " | ".join(engel) + ". Bu coinleri bottan çıkar ya da diğer botu durdur.", 409)
    if not onay:
        uyarilar = []
        aktif = [a for a in db.aktif_calistirmalar() if a["mod"] == "demo"]
        toplam = ba["baslangic_bakiye"] + sum(
            float((db.oku_json(a["ayarlar"], {}).get("bot_ayar") or {}).get("baslangic_bakiye") or 0) for a in aktif)
        h = {} if paper else hesap_durumu()
        if h.get("hata"):
            uyarilar.append(f"Hesap bakiyesi kontrol edilemedi: {h['hata']}")
        elif not paper and toplam > h["toplam"]:
            uyarilar.append(f"Çalışan botların bütçe toplamı ({toplam:,.0f}$) hesap bakiyesini ({h['toplam']:,.0f}$) "
                            f"aşıyor. Botlar marjin için birbirleriyle yarışabilir.")
        if pk.portfoy and not paper and aktif:
            uyarilar.append("Bu portföy botu cross margin kullanır: demo hesaptaki diğer botlarla teminatı paylaşır. "
                            "Bir botun kaybı diğerinin teminatını azaltır.")
        if not db.motor_durumu()["canli"]:
            uyarilar.append("Motor şu an çalışmıyor; başlatılacak.")
        if uyarilar:
            return {"onay_gerekli": True, "uyarilar": uyarilar}
    with db.islem() as c:                           # kontrol + kayit tek islemde: iki baslatma yarisamaz
        engel = cakismalar(db.aktif_calistirmalar(c))
        if engel:
            raise Hata("Başlatılamadı. " + " | ".join(engel), 409)
        snap = {"strateji_degerleri": deg, "bot_ayar": ba, "kod": P.kod_ozeti(b["strateji"])}
        cid = c.execute("INSERT INTO calistirmalar(bot_id, bot_ad, strateji, strateji_surum, ayarlar, coinler, mod, "
                        "durum, baslangic) VALUES(?,?,?,?,?,?,?, 'baslatiliyor', ?)",
                        (b["id"], b["ad"], b["strateji"], b["strateji_surum"], db.j(snap), db.j(coinler), ba["mod"],
                         db.simdi())).lastrowid
        db.komut_ekle("baslat", cid, c=c)
    motor_baslat()
    return {"tamam": True, "calistirma_id": cid}


# ---------------- acik pozisyonlar (bot detayi, canli) ----------------
_FIYAT = {}                 # kaynak -> {"ex", "t", "fiyat": {sembol: son fiyat}}
_FIYAT_KILIT = threading.Lock()
FIYAT_ONBELLEK_SN = 3


def _fiyatlar(kaynak: str) -> dict:
    """Tum USDT-M son fiyatlari (tek hafif istek, anahtarsiz). kaynak: gercek | demo. 3 sn onbellek."""
    import ccxt
    from core.veri import acik_borsa, tekrar
    with _FIYAT_KILIT:
        o = _FIYAT.get(kaynak)
        if o and time.time() - o["t"] < FIYAT_ONBELLEK_SN:
            return o["fiyat"]
        ex = o["ex"] if o else None
        if ex is None:
            ex = acik_borsa() if kaynak == "gercek" else ccxt.binanceusdm({"enableRateLimit": True})
            if kaynak != "gercek":
                ex.enable_demo_trading(True)
            tekrar(ex.load_markets)
        ham = tekrar(ex.fapiPublicGetTickerPrice)
        idler = ex.markets_by_id
        fiyat = {}
        for r in ham:
            m = idler.get(r["symbol"])
            if m:
                fiyat[(m[0] if isinstance(m, list) else m)["symbol"]] = float(r["price"])
        _FIYAT[kaynak] = {"ex": ex, "t": time.time(), "fiyat": fiyat}
        return fiyat


def acik_pozisyonlar(cid) -> dict:
    """Calisan botun motorun kaydettigi acik pozisyonlari + anlik fiyatla K/Z ve ozvarlik.
    Pozisyonlar degistikce (ve en gec 15 dk'da bir) kaydedilir; fiyat panelden anlik alinir."""
    r = db.satir("SELECT durum, mod, pozisyonlar, ayarlar FROM calistirmalar WHERE id=?", int(cid))
    if not r:
        raise Hata("calistirma bulunamadi", 404)
    ba = db.oku_json(r["ayarlar"], {}).get("bot_ayar") or {}
    kayit = db.oku_json(r["pozisyonlar"], {}) or {}
    meta = kayit.pop("_meta", None)
    kaynak = _kaynak({"mod": r["mod"] or ba.get("mod"), "fiyat_kaynagi": ba.get("fiyat_kaynagi")})
    gerceklesen = float(db.satir("SELECT COALESCE(SUM(net), 0) AS n FROM islemler WHERE calistirma_id=?",
                                 int(cid))["n"])
    bakiye = float(ba.get("baslangic_bakiye") or 0) + gerceklesen
    hata, fiyat = None, {}
    if kayit:
        try:
            fiyat = _fiyatlar(kaynak)
        except Exception as e:
            hata = f"Fiyat alınamadı: {str(e)[:120]}"
    simdi = db.simdi()
    poz, acik_kz, buyukluk = [], 0.0, 0.0
    for s, d in kayit.items():
        yon, adet, giris = int(d["yon"]), float(d["adet"]), float(d["giris"])
        px = fiyat.get(s)
        kom = float(d.get("komisyon", d.get("giris_komisyon")) or 0)
        fon = float(d.get("funding") or 0)
        kz = yon * (px - giris) * adet if px else None
        net = kz - kom - fon if kz is not None else None
        acik_kz += net or 0.0
        buyukluk += adet * (px or giris)
        poz.append({"coin": coin(s), "yon": "LONG" if yon == 1 else "SHORT", "adet": adet, "giris": giris,
                    "fiyat": px, "buyukluk": round(adet * (px or giris), 2),
                    "kz": None if kz is None else round(kz, 4),
                    "kz_yuzde": None if kz is None else round(yon * (px / giris - 1) * 100, 3),
                    "maliyet": round(kom + fon, 4), "funding": round(fon, 4), "net": None if net is None else round(net, 4),
                    "sl": d.get("sl"), "tp": d.get("tp"), "sure_saat": round((simdi - int(d["giris_t"])) / 3_600_000, 1)})
    poz.sort(key=lambda x: (x["yon"], x["coin"]))
    ozv = bakiye + acik_kz
    return {"durum": r["durum"], "kaynak": kaynak, "pozisyonlar": poz, "bakiye": round(bakiye, 2),
            "gerceklesen": round(gerceklesen, 2), "acik_kz": round(acik_kz, 2), "ozvarlik": round(ozv, 2),
            "baslangic": float(ba.get("baslangic_bakiye") or 0), "buyukluk": round(buyukluk, 2),
            "kaldirac": round(buyukluk / ozv, 2) if ozv > 0 else None,
            "sonraki_rebalans": (meta or {}).get("sonraki"), "hata": hata, "zaman": time.strftime("%H:%M:%S")}


def calistirma_durdur(cid, pozisyonlar):
    with db.islem() as c:
        r = c.execute("SELECT durum FROM calistirmalar WHERE id=?", (cid,)).fetchone()
        if not r or r[0] not in db.AKTIF_DURUMLAR:
            raise Hata("bu calistirma calismiyor")
        if not db.motor_durumu()["canli"]:
            c.execute("UPDATE calistirmalar SET durum='kesildi', bitis=?, neden='motor calismiyordu' WHERE id=?",
                      (db.simdi(), cid))
            return {"tamam": True, "not": "Motor çalışmıyordu; kayıt kapatıldı (motor açılınca devam etmez). "
                                          "Açık demo pozisyonu varsa Hesap sekmesinden bak."}
        c.execute("UPDATE calistirmalar SET durum='durduruluyor' WHERE id=?", (cid,))
        db.komut_ekle("durdur", cid, {"pozisyonlar": "kapat" if pozisyonlar == "kapat" else "birak"}, c=c)
    return {"tamam": True}


def calistirma_sil(cid):
    r = db.satir("SELECT durum FROM calistirmalar WHERE id=?", cid)
    if not r:
        raise Hata("calistirma bulunamadi", 404)
    if r["durum"] in db.AKTIF_DURUMLAR:
        raise Hata("calisan kayit silinemez, once durdur")
    db.calistir("DELETE FROM loglar WHERE calistirma_id=?", cid)
    db.calistir("DELETE FROM calistirmalar WHERE id=?", cid)


def genel_durum():
    return {"genel": db.ayar_oku("genel", {}) or {}, "motor": db.motor_durumu(),
            "hesap_gun": db.ayar_oku("hesap_gun", {}) or {}}


def genel_kaydet(g):
    lim = g.get("hesap_gunluk_zarar_limiti")
    if lim in (None, ""):
        lim = None
    else:
        try:
            lim = float(lim)
        except (TypeError, ValueError):
            raise Hata("Hesap günlük zarar limiti sayı olmalı")
        if not 0.1 <= lim <= 100:
            raise Hata("Hesap günlük zarar limiti 0.1 ile 100 arasında olmalı")
    d = db.ayar_oku("genel", {}) or {}
    d["hesap_gunluk_zarar_limiti"] = lim
    db.ayar_yaz("genel", d)


# ======================= HTTP =======================
class Sunucu(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, adres, sifre):
        super().__init__(adres, Istek)
        self.sifre = sifre
        self.oturumlar = {}
        self.denemeler = {}


class Istek(BaseHTTPRequestHandler):
    server: Sunucu
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):       # sessiz (her istek konsola yazilmasin)
        pass

    # ---------- yardimcilar ----------
    def _gonder(self, kod, govde: bytes, tip="application/json; charset=utf-8", ek_baslik=None):
        self.send_response(kod)
        self.send_header("Content-Type", tip)
        self.send_header("Content-Length", str(len(govde)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (ek_baslik or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(govde)

    def _json(self, veri, kod=200, ek_baslik=None):
        self._gonder(kod, json.dumps(veri, ensure_ascii=False, default=str).encode("utf-8"), ek_baslik=ek_baslik)

    def _govde(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise Hata("istek cok buyuk")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise Hata("gecersiz JSON")

    def _ip(self):
        # X-Forwarded-For sadece guvenilir bir HTTPS proxy arkasindaysa (PANEL_PROXY=1) dikkate alinir;
        # yoksa saldirgan bu basligi uydurup hatali giris sinirini atlatabilir.
        if os.environ.get("PANEL_PROXY") == "1" and self.headers.get("X-Forwarded-For"):
            return self.headers["X-Forwarded-For"].split(",")[0].strip()
        return self.client_address[0]

    def _oturum(self) -> bool:
        c = SimpleCookie(self.headers.get("Cookie") or "")
        tok = c["oturum"].value if "oturum" in c else None
        bit = self.server.oturumlar.get(tok) if tok else None
        return bool(bit and bit > time.time())

    # ---------- yonlendirme ----------
    def do_GET(self):
        self._isle("GET")

    def do_POST(self):
        self._isle("POST")

    def _isle(self, yontem):
        try:
            u = urlparse(self.path)
            yol = unquote(u.path)
            if yol == "/favicon.ico":
                return self._gonder(204, b"", "image/x-icon")
            if yontem == "GET" and yol in ("/", "/index.html"):
                with open(STATIK, "rb") as f:
                    return self._gonder(200, f.read(), "text/html; charset=utf-8")
            if yol == "/api/giris" and yontem == "POST":
                return self._giris()
            if yol == "/api/ben":
                return self._json({"giris": self._oturum()})
            if not self._oturum():
                raise Hata("giris gerekli", 401)
            if yontem == "POST" and self.headers.get("Origin") and \
                    urlparse(self.headers["Origin"]).netloc != self.headers.get("Host"):
                raise Hata("izin verilmeyen kaynak", 403)
            if yontem == "GET" and yol.startswith("/rapor/"):
                return self._rapor(yol[len("/rapor/"):])
            return self._api(yontem, yol, parse_qs(u.query))
        except Hata as e:
            self._json({"hata": str(e)}, e.kod)
        except P.Hata as e:
            self._json({"hata": str(e)}, 400)
        except Exception as e:                     # beklenmeyen hata: paneli dusurme
            self._json({"hata": f"sunucu hatasi: {e}"}, 500)

    def _giris(self):
        ip, simdi = self._ip(), time.time()
        d = [t for t in self.server.denemeler.get(ip, []) if simdi - t < 600]
        if len(d) >= 10:
            raise Hata("Cok fazla hatali deneme. 10 dakika sonra tekrar dene.", 429)
        sifre = str(self._govde().get("sifre") or "")
        if not hmac.compare_digest(sifre.encode(), self.server.sifre.encode()):
            d.append(simdi)
            self.server.denemeler[ip] = d
            time.sleep(1)
            raise Hata("Sifre yanlis", 401)
        self.server.denemeler.pop(ip, None)
        tok = secrets.token_urlsafe(32)
        self.server.oturumlar = {k: v for k, v in self.server.oturumlar.items() if v > simdi}
        self.server.oturumlar[tok] = simdi + OTURUM_SN
        guvenli = "; Secure" if os.environ.get("PANEL_PROXY") == "1" and \
            self.headers.get("X-Forwarded-Proto") == "https" else ""
        self._json({"tamam": True}, ek_baslik={
            "Set-Cookie": f"oturum={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={OTURUM_SN}{guvenli}"})

    def _rapor(self, kimlik):
        from core.rapor import calistirma_raporu
        try:
            html = calistirma_raporu(int(kimlik))
        except ValueError:
            raise Hata("calistirma bulunamadi", 404)
        self._gonder(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def _api(self, yontem, yol, sorgu):
        p = [x for x in yol.split("/") if x][1:]       # /api/... -> parcalar
        q = lambda k, v=None: (sorgu.get(k) or [v])[0]
        if yontem == "GET":
            if p == ["ozet"]:
                return self._json({"kategoriler": P.KATEGORILER, "zaman_dilimleri": list(TF_MS),
                                   "motor": db.motor_durumu()})
            if p == ["stratejiler"]:
                return self._json({"stratejiler": strateji_listesi()})
            if len(p) == 2 and p[0] == "strateji":
                return self._json(strateji_detay(p[1]))
            if p == ["botlar"]:
                return self._json({"botlar": bot_listesi(), "motor": db.motor_durumu()})
            if len(p) == 2 and p[0] == "bot":
                return self._json(bot_detay(p[1]))
            if p == ["calistirmalar"]:
                return self._json({"calistirmalar": calistirma_listesi()})
            if len(p) == 3 and p[0] == "calistirma" and p[2] == "log":
                cid = None if p[1] == "sistem" else int(p[1])
                r = db.satir("SELECT durum FROM calistirmalar WHERE id=?", cid) if cid else None
                return self._json({"loglar": db.loglar(cid, int(q("son", 0) or 0)),
                                   "durum": r["durum"] if r else None})
            if len(p) == 3 and p[0] == "calistirma" and p[2] == "pozisyonlar":
                return self._json(acik_pozisyonlar(p[1]))
            if p == ["hesap"]:
                return self._json(hesap_durumu())
            if p == ["coinler"]:
                return self._json(coin_secenekleri(q("yenile") == "1", q("kaynak", "demo")))
            if p == ["genel"]:
                return self._json(genel_durum())
        else:
            g = self._govde()
            if p == ["cikis"]:
                c = SimpleCookie(self.headers.get("Cookie") or "")
                if "oturum" in c:
                    self.server.oturumlar.pop(c["oturum"].value, None)
                return self._json({"tamam": True}, ek_baslik={"Set-Cookie": "oturum=; Max-Age=0; Path=/"})
            if len(p) == 3 and p[0] == "strateji":
                return self._json(self._strateji_islem(p[1], p[2], g))
            if len(p) == 3 and p[0] == "bot":
                return self._json(self._bot_islem(p[1], p[2], g))
            if len(p) == 3 and p[0] == "calistirma":
                cid = int(p[1])
                if p[2] == "durdur":
                    return self._json(calistirma_durdur(cid, g.get("pozisyonlar") or "birak"))
                if p[2] == "sil":
                    calistirma_sil(cid)
                    return self._json({"tamam": True})
            if p == ["genel", "kaydet"]:
                genel_kaydet(g)
                return self._json({"tamam": True})
            if p == ["motor", "baslat"]:
                return self._json({"baslatildi": motor_baslat(), "motor": db.motor_durumu()})
        raise Hata("bulunamadi", 404)

    def _strateji_islem(self, ad, islem, g):
        pk = _paket(ad)
        onay, aciklama = bool(g.get("onay")), str(g.get("aciklama") or "")[:500]
        if islem == "kaydet":                         # her degisiklik onay ister (onay=False -> sadece fark listesi)
            return P.strateji_degistir(pk, g.get("degerler") or {}, onay, aciklama)
        if islem == "varsayilan":
            return P.strateji_degistir(pk, pk.kod_varsayilanlari(), onay, aciklama or "Koddaki varsayılanlara dönüldü")
        if islem == "surume_don":
            surum = int(g.get("surum") or 0)
            return P.strateji_degistir(pk, P.strateji_surum_degerleri(ad, surum), onay,
                                       aciklama or f"v{surum} değerlerine dönüldü")
        if islem == "bot_uret":
            ad = str(g.get("ad") or "").strip()
            P.ad_kontrol(ad)                       # coin listesi icin Binance'e gitmeden once
            if g.get("coin_tanim"):
                coinler = _coin_tanimi_coz(str(g["coin_tanim"]))
            elif g.get("coinler") is not None:
                coinler = g["coinler"]
            else:
                coinler = _coin_tanimi_coz(pk.bot_varsayilan_coinler)
            bid = P.bot_uret(pk, ad, coinler)
            return {"tamam": True, "id": bid}
        raise Hata("bilinmeyen islem", 404)

    def _bot_islem(self, bot_id, islem, g):
        b = _bot(bot_id)
        if islem == "baslat":
            return bot_baslat(b["id"], bool(g.get("onay")))
        if islem == "kopyala":
            return {"tamam": True, "id": P.bot_kopyala(b, str(g.get("ad") or "").strip())}
        if islem == "sil":
            P.bot_sil(b)
            return {"tamam": True}
        pk = _paket(b["strateji"])
        if islem == "kaydet":                         # bot degisikligi: onay YOK
            return {"tamam": True, "degisiklikler": P.bot_kaydet(b, pk, g.get("degerler"), g.get("bot_ayar"))}
        if islem == "stratejiden_guncelle":
            sk = P.strateji_kaydi(pk)
            return {"tamam": True, "degisiklikler": P.bot_kaydet(b, pk, sk["degerler"], strateji_surum=sk["surum"])}
        if islem == "stratejiye_aktar":               # strateji degisikligi: onay ister
            deg, _ = P.bot_tam(b, pk)
            r = P.strateji_degistir(pk, deg, bool(g.get("onay")),
                                    str(g.get("aciklama") or "")[:500] or f"'{b['ad']}' botundan aktarıldı")
            if r.get("tamam"):
                db.calistir("UPDATE botlar SET strateji_surum=? WHERE id=?", r["surum"], b["id"])
            return r
        if islem in ("json_onizle", "json_uygula"):
            deg, ba, hatalar = P.json_ayristir(b, pk, g.get("json"))
            if not hatalar:
                mevcut_deg, mevcut_ba = P.bot_tam(b, pk)
                d1, h1 = P.dogrula(pk.tanimlar, deg, mevcut_deg)
                d2, h2 = P.dogrula(pk.bot_tanimlar, ba, mevcut_ba)
                hatalar = h1 + h2
            if hatalar or islem == "json_onizle":
                deg_listesi = [] if hatalar else (P.farklar(mevcut_deg, d1, pk.tanimlar) +
                                                  P.farklar(mevcut_ba, d2, pk.bot_tanimlar))
                if hatalar and islem == "json_uygula":
                    raise Hata("; ".join(hatalar))
                return {"degisiklikler": deg_listesi, "hatalar": hatalar}
            return {"tamam": True, "degisiklikler": P.bot_kaydet(b, pk, deg, ba)}
        raise Hata("bilinmeyen islem", 404)


def calistir(host: str, port: int, sifre: str):
    s = Sunucu((host, port), sifre)
    motor_baslat()            # onceki calisan botlar motorla devam eder (anahtarsiz motor da calisir: paper)
    print(f"Panel calisiyor: http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}  "
          f"(durdurmak icin Ctrl+C)", flush=True)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        print("\nPanel kapatildi. Motor ve calisan botlar arka planda devam eder.")
