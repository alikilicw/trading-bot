"""Kontrol paneli sunucusu. Sadece Python standart kutuphanesi (ek paket yok).
Isler (backtest, analiz, tarama, paper, demo) ayri surec olarak runner.py ile calisir; panel kapansa da
kayitlar sonuclar/ altinda kalir. Giris tek sifreyle (PANEL_SIFRE)."""
import hmac
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KOK)

from core import parametre as P  # noqa: E402
from core.veri import TF_MS  # noqa: E402

SONUC = os.path.join(KOK, "sonuclar")
KAYIT = os.path.join(SONUC, "_isler.json")
STATIK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
OTURUM_SN = 7 * 24 * 3600
MOD_ADLARI = {"backtest": "Backtest", "analiz": "Analiz", "tarama": "Tarama", "paper": "Paper", "demo": "Demo"}


class Hata(Exception):
    def __init__(self, mesaj, kod=400):
        super().__init__(mesaj)
        self.kod = kod


# ======================= isler =======================
class Isler:
    def __init__(self):
        self.kilit = threading.Lock()
        self.isler, self.surecler = {}, {}
        os.makedirs(SONUC, exist_ok=True)
        if os.path.exists(KAYIT):
            try:
                with open(KAYIT, encoding="utf-8") as f:
                    self.isler = {i["id"]: i for i in json.load(f)}
            except (OSError, ValueError):
                self.isler = {}
        for i in self.isler.values():               # panel yeniden basladi: eski surecler artik bizim degil
            if i["durum"] in ("calisiyor", "durduruluyor"):
                i["durum"], i["bitis"] = "kesildi", i.get("bitis") or time.time()
        self._kaydet()

    def _kaydet(self):
        tmp = KAYIT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sorted(self.isler.values(), key=lambda i: i["baslangic"]), f, ensure_ascii=False, indent=1)
        os.replace(tmp, KAYIT)

    def liste(self):
        with self.kilit:
            out = []
            for i in sorted(self.isler.values(), key=lambda i: -i["baslangic"]):
                i = dict(i)
                i["rapor"] = os.path.exists(os.path.join(KOK, i["klasor"], "rapor.html"))
                out.append(i)
            return out

    def baslat(self, mod: str, botlar: list, secenek: dict) -> dict:
        if mod not in MOD_ADLARI:
            raise Hata("bilinmeyen mod")
        tum = P.botlari_bul(yeniden=True)
        if not botlar or any(b not in tum for b in botlar):
            raise Hata("gecersiz ya da pasif bot secimi")
        if mod in ("demo", "tarama") and len(botlar) != 1:
            raise Hata(f"{MOD_ADLARI[mod]} icin tek bot secilmeli")
        with self.kilit:
            if mod == "demo" and any(i["mod"] == "demo" and i["durum"] in ("calisiyor", "durduruluyor")
                                     for i in self.isler.values()):
                raise Hata("Zaten calisan bir demo isi var. Ayni anda tek demo botu calisabilir.")
            if mod == "demo":
                from dotenv import dotenv_values
                env = {**dotenv_values(os.path.join(KOK, ".env")), **os.environ}
                if not env.get("BINANCE_FUTURES_KEY") or not env.get("BINANCE_FUTURES_SECRET"):
                    raise Hata(".env dosyasinda BINANCE_FUTURES_KEY / BINANCE_FUTURES_SECRET yok")
            kimlik = secrets.token_hex(3)
            klasor = os.path.join("sonuclar", f"{mod}_{datetime.now():%Y%m%d_%H%M%S}_{kimlik}")
            os.makedirs(os.path.join(KOK, klasor), exist_ok=True)
            arg = [sys.executable, "-u", os.path.join(KOK, "runner.py"), mod, "--bot", ",".join(botlar),
                   "--klasor", os.path.join(KOK, klasor)]
            if mod in ("backtest", "analiz", "tarama"):
                arg += ["--donem", secenek.get("donem") or "egitim"]
                if secenek.get("baslangic") and secenek.get("bitis"):
                    arg += ["--baslangic", secenek["baslangic"], "--bitis", secenek["bitis"]]
            if mod == "analiz":
                arg += ["--tekrar", str(int(secenek.get("tekrar") or 10))]
            if mod == "tarama":
                for k in ("x", "xmin", "xmax", "xadim", "y", "ymin", "ymax", "yadim", "olcut", "ufuk"):
                    v = secenek.get(k)
                    if v not in (None, ""):
                        arg += [f"--{k}", str(v)]
            log = open(os.path.join(KOK, klasor, "konsol.log"), "ab")
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
            kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            proc = subprocess.Popen(arg, cwd=KOK, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    env=env, **kw)
            log.close()
            ozet = {k: v for k, v in secenek.items() if v not in (None, "")}
            is_ = {"id": kimlik, "mod": mod, "botlar": botlar, "secenek": ozet, "durum": "calisiyor",
                   "baslangic": time.time(), "bitis": None, "klasor": klasor, "pid": proc.pid, "kod": None}
            self.isler[kimlik], self.surecler[kimlik] = is_, proc
            self._kaydet()
        threading.Thread(target=self._izle, args=(kimlik, proc), daemon=True).start()
        return is_

    def _izle(self, kimlik, proc):
        kod = proc.wait()
        with self.kilit:
            i = self.isler.get(kimlik)
            if i:
                i["kod"], i["bitis"] = kod, time.time()
                i["durum"] = "durduruldu" if i["durum"] == "durduruluyor" else ("bitti" if kod == 0 else "hata")
                self._kaydet()
            self.surecler.pop(kimlik, None)

    def durdur(self, kimlik: str, pozisyonlar: str = "birak"):
        with self.kilit:
            i, proc = self.isler.get(kimlik), self.surecler.get(kimlik)
            if not i or not proc or i["durum"] not in ("calisiyor", "durduruluyor"):
                raise Hata("bu is calismiyor")
            i["durum"] = "durduruluyor"
            self._kaydet()
        if i["mod"] in ("paper", "demo"):            # duzgun kapanis: rapor yazilsin, demo'da pozisyon sorusu
            with open(os.path.join(KOK, i["klasor"], "KONTROL"), "w", encoding="utf-8") as f:
                f.write("kapat" if pozisyonlar == "kapat" else "birak")

            def zorla():
                time.sleep(120)
                if proc.poll() is None:
                    proc.terminate()
            threading.Thread(target=zorla, daemon=True).start()
        else:
            proc.terminate()

    def log(self, kimlik: str, ofset: int):
        i = self.isler.get(kimlik)
        if not i:
            raise Hata("is bulunamadi", 404)
        yol = os.path.join(KOK, i["klasor"], "konsol.log")
        metin, yeni = "", ofset
        if os.path.exists(yol):
            boy = os.path.getsize(yol)
            if ofset < 0:                       # ilk acilis: sadece son 200 KB (uzun calisan islerde)
                ofset = max(0, boy - 200_000)
            if ofset > boy:
                ofset = 0
            with open(yol, "rb") as f:
                f.seek(ofset)
                parca = f.read(400_000)
            yeni = ofset + len(parca)
            metin = parca.decode("utf-8", errors="replace")
        return {"metin": metin, "ofset": yeni, "durum": i["durum"],
                "rapor": os.path.exists(os.path.join(KOK, i["klasor"], "rapor.html"))}

    def sil(self, kimlik: str):
        with self.kilit:
            i = self.isler.get(kimlik)
            if not i:
                raise Hata("is bulunamadi", 404)
            if i["durum"] in ("calisiyor", "durduruluyor"):
                raise Hata("calisan is silinemez, once durdur")
            yol = os.path.realpath(os.path.join(KOK, i["klasor"]))
            if yol.startswith(os.path.realpath(SONUC) + os.sep) and os.path.isdir(yol):
                shutil.rmtree(yol, ignore_errors=True)
            del self.isler[kimlik]
            self._kaydet()


# ======================= yardimcilar =======================
def bot_bilgileri():
    from core.tarama import parametre_bilgisi, taranabilirler
    out = []
    for ad, b in P.botlari_bul(hepsi=True, yeniden=True).items():
        oz = P.ayar_ozeti(b)
        tb = []
        for k in taranabilirler(b):
            bi = parametre_bilgisi(b, k)
            meta = b.PARAMETRELER[k] if bi["ozel"] else None
            adim = (meta.adim if meta else P.ORTAK_ALANLAR[k]["adim"]) or (1 if bi["tip"] == "int" else 0.1)
            deger = b.AYARLAR.p.get(k) if bi["ozel"] else getattr(b.AYARLAR, k)
            tb.append({"ad": k, **bi, "adim": adim, "deger": deger,
                       "aciklama": meta.aciklama if meta else P.ORTAK_ALANLAR[k]["aciklama"]})
        oz["taranabilir"] = tb
        oz["zaman_dilimi"] = b.AYARLAR.zaman_dilimi
        oz["backtest"] = [b.AYARLAR.backtest_baslangic, b.AYARLAR.backtest_bitis]
        out.append(oz)
    return out


def ayar_kaydet(ad: str, ortak: dict, ozel: dict):
    paket = P.bot_yukle(ad, yeniden=True, ayar_dosyasi=False)
    t_ortak, t_ozel, hatalar = P.dogrula(paket, ortak, ozel)
    if hatalar:
        raise Hata("; ".join(hatalar))
    var = paket.modul.AYARLAR
    eski = P.oku_ayarlar(ad)
    fark_ortak = {k: v for k, v in t_ortak.items() if v != getattr(var, k)}
    fark_ozel = {k: v for k, v in t_ozel.items() if v != paket.PARAMETRELER[k].varsayilan}
    P.yaz_ayarlar(ad, {"aktif": eski["aktif"], "ortak": fark_ortak, "ozel": fark_ozel})


_DEMO = {"ex": None}


def demo_durum():
    import ccxt
    from core.canli import demo_borsa
    try:
        if _DEMO["ex"] is None:
            _DEMO["ex"] = demo_borsa()
            _DEMO["ex"].load_markets()
        ex = _DEMO["ex"]
        bal = (ex.fetch_balance().get("USDT") or {})
        poz = []
        for p in ex.fetch_positions():
            if float(p.get("contracts") or 0) > 0:
                poz.append({"sembol": p["symbol"].split(":")[0], "yon": (p.get("side") or "").upper(),
                            "adet": float(p["contracts"]), "giris": float(p.get("entryPrice") or 0),
                            "kaldirac": p.get("leverage"), "kz": float(p.get("unrealizedPnl") or 0),
                            "likidasyon": p.get("liquidationPrice")})
        emir = 0
        for prm in ({}, {"trigger": True}):
            try:
                emir += len(ex.fetch_open_orders(None, params=prm))
            except ccxt.BaseError:
                pass
        return {"toplam": float(bal.get("total") or 0), "bos": float(bal.get("free") or 0), "pozisyonlar": poz,
                "emir": emir, "zaman": datetime.now().strftime("%H:%M:%S")}
    except SystemExit as e:
        return {"hata": str(e)}
    except Exception as e:
        _DEMO["ex"] = None
        return {"hata": f"Demo hesaba baglanilamadi: {str(e)[:200]}"}


def sonuc_listesi():
    out = []
    if not os.path.isdir(SONUC):
        return out
    for d in sorted(os.listdir(SONUC), reverse=True):
        yol = os.path.join(SONUC, d)
        if not os.path.isdir(yol) or d.startswith("_"):
            continue
        botlar = sorted(x for x in os.listdir(yol) if os.path.isdir(os.path.join(yol, x)))
        out.append({"ad": d, "tur": d.split("_")[0], "botlar": botlar,
                    "rapor": os.path.exists(os.path.join(yol, "rapor.html")),
                    "zaman": datetime.fromtimestamp(os.path.getmtime(yol)).strftime("%Y-%m-%d %H:%M")})
    return out


def rapor_guncelle(klasor_adi: str):
    """Calisan ya da biten paper/demo kaydindan rapor.html uret."""
    from core.rapor import html_rapor, klasorden_sonuclar
    yol = os.path.realpath(os.path.join(SONUC, klasor_adi))
    if not yol.startswith(os.path.realpath(SONUC) + os.sep) or not os.path.isdir(yol):
        raise Hata("klasor bulunamadi", 404)
    so = klasorden_sonuclar(yol, {ad: b.AYARLAR for ad, b in P.botlari_bul(hepsi=True, yeniden=True).items()})
    if not so:
        raise Hata("Bu kayitta henuz rapor edilecek veri yok (kapanan islem ya da bakiye kaydi bekleniyor).")
    html_rapor(so, os.path.join(yol, "rapor.html"), f"{klasor_adi} raporu")


# ======================= HTTP =======================
class Sunucu(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, adres, sifre):
        super().__init__(adres, Istek)
        self.sifre = sifre
        self.oturumlar = {}
        self.denemeler = {}
        self.isler = Isler()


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
            if yol.startswith("/dosya/") and yontem == "GET":
                return self._dosya(yol[len("/dosya/"):])
            return self._api(yontem, yol, parse_qs(u.query))
        except Hata as e:
            self._json({"hata": str(e)}, e.kod)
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

    def _dosya(self, goreli):
        yol = os.path.realpath(os.path.join(SONUC, goreli))
        if not yol.startswith(os.path.realpath(SONUC) + os.sep) or not os.path.isfile(yol):
            raise Hata("dosya bulunamadi", 404)
        tip = mimetypes.guess_type(yol)[0] or "application/octet-stream"
        if tip.startswith("text/") or tip in ("application/json",):
            tip += "; charset=utf-8"
        with open(yol, "rb") as f:
            self._gonder(200, f.read(), tip)

    def _api(self, yontem, yol, sorgu):
        p = [x for x in yol.split("/") if x][1:]       # /api/... -> parcalar
        isl = self.server.isler
        if yontem == "GET":
            if p == ["botlar"]:
                return self._json({"botlar": bot_bilgileri(), "zaman_dilimleri": list(TF_MS)})
            if p == ["isler"]:
                return self._json({"isler": isl.liste()})
            if len(p) == 3 and p[0] == "is" and p[2] == "log":
                return self._json(isl.log(p[1], int((sorgu.get("ofset") or ["0"])[0])))
            if p == ["sonuclar"]:
                return self._json({"sonuclar": sonuc_listesi()})
            if p == ["demo"]:
                return self._json(demo_durum())
        else:
            g = self._govde()
            if p == ["cikis"]:
                c = SimpleCookie(self.headers.get("Cookie") or "")
                if "oturum" in c:
                    self.server.oturumlar.pop(c["oturum"].value, None)
                return self._json({"tamam": True}, ek_baslik={"Set-Cookie": "oturum=; Max-Age=0; Path=/"})
            if len(p) == 3 and p[0] == "bot":
                ad, islem = p[1], p[2]
                if ad not in P.bot_adlari():
                    raise Hata("bot bulunamadi", 404)
                if islem == "kaydet":
                    ayar_kaydet(ad, g.get("ortak") or {}, g.get("ozel") or {})
                elif islem == "sifirla":
                    d = P.oku_ayarlar(ad)
                    P.yaz_ayarlar(ad, {"aktif": d["aktif"], "ortak": {}, "ozel": {}})
                elif islem == "aktif":
                    d = P.oku_ayarlar(ad)
                    d["aktif"] = bool(g.get("aktif"))
                    P.yaz_ayarlar(ad, d)
                elif islem in ("json_onizle", "json_uygula"):
                    paket = P.bot_yukle(ad, yeniden=True)
                    t_ortak, t_ozel, deg, hatalar, uyarilar = P.json_ayristir(paket, g.get("json"))
                    if islem == "json_onizle" or hatalar:
                        return self._json({"degisiklikler": deg, "hatalar": hatalar, "uyarilar": uyarilar},
                                          400 if hatalar and islem == "json_uygula" else 200)
                    ortak = {**{k: getattr(paket.AYARLAR, k) for k in P.ORTAK_ALANLAR}, **t_ortak}
                    ayar_kaydet(ad, ortak, {**paket.AYARLAR.p, **t_ozel})
                    return self._json({"tamam": True, "degisiklikler": deg})
                elif islem == "kopyala":
                    try:
                        P.bot_kopyala(ad, str(g.get("yeni") or "").strip())
                    except ValueError as e:
                        raise Hata(str(e))
                else:
                    raise Hata("bilinmeyen islem", 404)
                return self._json({"tamam": True})
            if p == ["calistir"]:
                return self._json(isl.baslat(g.get("mod"), list(g.get("botlar") or []), g.get("secenek") or {}))
            if len(p) == 3 and p[0] == "is" and p[2] == "durdur":
                isl.durdur(p[1], g.get("pozisyonlar") or "birak")
                return self._json({"tamam": True})
            if len(p) == 3 and p[0] == "is" and p[2] == "sil":
                isl.sil(p[1])
                return self._json({"tamam": True})
            if p == ["rapor"]:
                rapor_guncelle(str(g.get("klasor") or ""))
                return self._json({"tamam": True})
        raise Hata("bulunamadi", 404)


def calistir(host: str, port: int, sifre: str):
    s = Sunucu((host, port), sifre)
    print(f"Panel calisiyor: http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}  "
          f"(durdurmak icin Ctrl+C)", flush=True)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        print("\nPanel kapatildi. Calisan isler arka planda devam ediyor olabilir.")
