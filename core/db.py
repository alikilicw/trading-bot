"""SQLite veri katmani (data/sistem.db). Panel ve motor ayri sureclerdir; ikisi de bu dosyayi kullanir (WAL modu).
Her thread kendi baglantisini kullanir (sqlite3 baglantisi thread'ler arasi paylasilmaz).

Tablolar:
  ayarlar             genel ayarlar ve motor durumu (anahtar -> JSON)
  stratejiler         strateji parametre degerleri (kod stratejiler/<ad>.py'de) ve surum
  strateji_surumleri  her onayli degisiklik: degerler + neyin degistigi
  botlar              stratejiden uretilen, parametreleri serbestce degistirilebilen kopyalar
  calistirmalar       bir botun her baslatilisi; o anki ayarlarin tam kopyasi (snapshot), mod (demo | paper),
                      acik pozisyonlar (motor yeniden baslayinca devam icin)
  islemler, bakiye    calistirmaya bagli kayitlar
  loglar              motor loglari (calistirma_id NULL = sistem)
  komutlar            panel -> motor istekleri (baslat / durdur)"""
import json
import os
import sqlite3
import threading
import time

from .veri import KOK

YOL = os.environ.get("BOT_DB") or os.path.join(KOK, "data", "sistem.db")
AKTIF_DURUMLAR = ("baslatiliyor", "calisiyor", "durduruluyor")

ISLEM_SUTUNLARI = ["sembol", "yon", "giris_zamani", "cikis_zamani", "giris", "cikis", "adet", "notional",
                   "kaldirac", "sl", "tp", "trail_baslangic", "trail_pct", "atr", "neden", "brut_kz", "komisyon",
                   "funding", "net", "risk", "r", "sure_saat", "rejim", "oynaklik", "giris_t", "cikis_t", "mfe_atr"]

SEMA = f"""
CREATE TABLE IF NOT EXISTS ayarlar(anahtar TEXT PRIMARY KEY, deger TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stratejiler(
  ad TEXT PRIMARY KEY, surum INTEGER NOT NULL, degerler TEXT NOT NULL, guncelleme INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS strateji_surumleri(
  id INTEGER PRIMARY KEY, strateji TEXT NOT NULL, surum INTEGER NOT NULL, degerler TEXT NOT NULL,
  degisiklikler TEXT NOT NULL, aciklama TEXT, zaman INTEGER NOT NULL, UNIQUE(strateji, surum));
CREATE TABLE IF NOT EXISTS botlar(
  id INTEGER PRIMARY KEY, ad TEXT UNIQUE NOT NULL, strateji TEXT NOT NULL, strateji_surum INTEGER NOT NULL,
  degerler TEXT NOT NULL, bot_ayar TEXT NOT NULL, olusturma INTEGER NOT NULL, guncelleme INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS calistirmalar(
  id INTEGER PRIMARY KEY, bot_id INTEGER REFERENCES botlar(id) ON DELETE SET NULL, bot_ad TEXT NOT NULL,
  strateji TEXT NOT NULL, strateji_surum INTEGER, ayarlar TEXT NOT NULL, coinler TEXT NOT NULL,
  durum TEXT NOT NULL, baslangic INTEGER NOT NULL, bitis INTEGER, neden TEXT);
CREATE INDEX IF NOT EXISTS calistirma_bot ON calistirmalar(bot_id);
CREATE TABLE IF NOT EXISTS islemler(
  id INTEGER PRIMARY KEY, calistirma_id INTEGER NOT NULL REFERENCES calistirmalar(id) ON DELETE CASCADE,
  {", ".join(ISLEM_SUTUNLARI)});
CREATE INDEX IF NOT EXISTS islem_calistirma ON islemler(calistirma_id);
CREATE TABLE IF NOT EXISTS bakiye(
  calistirma_id INTEGER NOT NULL REFERENCES calistirmalar(id) ON DELETE CASCADE, t INTEGER NOT NULL, ozvarlik REAL);
CREATE INDEX IF NOT EXISTS bakiye_calistirma ON bakiye(calistirma_id);
CREATE TABLE IF NOT EXISTS loglar(
  id INTEGER PRIMARY KEY, calistirma_id INTEGER, zaman INTEGER NOT NULL, kaynak TEXT, mesaj TEXT);
CREATE INDEX IF NOT EXISTS log_calistirma ON loglar(calistirma_id, id);
CREATE TABLE IF NOT EXISTS komutlar(
  id INTEGER PRIMARY KEY, tur TEXT NOT NULL, calistirma_id INTEGER, veri TEXT, zaman INTEGER NOT NULL,
  durum TEXT NOT NULL DEFAULT 'bekliyor');
"""
# Sonradan eklenen sutunlar: eski veritabanina ALTER TABLE ile eklenir
EK_SUTUNLAR = {
    "calistirmalar": [("mod", "TEXT NOT NULL DEFAULT 'demo'"), ("pozisyonlar", "TEXT")],
    "islemler": [("mfe_atr", "REAL")],
}

_yerel = threading.local()
_sema_kilit = threading.Lock()
_sema_hazir = False


def simdi() -> int:
    return int(time.time() * 1000)


def baglanti() -> sqlite3.Connection:
    """Bu thread'in baglantisi. autocommit: her ifade kendi islemi; toplu islem icin `islem()`."""
    global _sema_hazir
    c = getattr(_yerel, "c", None)
    if c is None:
        os.makedirs(os.path.dirname(YOL), exist_ok=True)
        c = sqlite3.connect(YOL, timeout=15, isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=NORMAL")
        with _sema_kilit:
            if not _sema_hazir:
                c.executescript(SEMA)
                _sutunlari_tamamla(c)
                _sema_hazir = True
        _yerel.c = c
    return c


def _sutunlari_tamamla(c):
    for tablo, sutunlar in EK_SUTUNLAR.items():
        var = {r[1] for r in c.execute(f"PRAGMA table_info({tablo})")}
        for ad, tip in sutunlar:
            if ad not in var:
                try:
                    c.execute(f"ALTER TABLE {tablo} ADD COLUMN {ad} {tip}")
                except sqlite3.OperationalError:     # diger surec (panel / motor) ayni anda ekledi
                    pass


class islem:
    """with islem() as c: ... -> BEGIN IMMEDIATE ... COMMIT (hata olursa ROLLBACK).
    IMMEDIATE: yazma kilidi hemen alinir; kontrol + yazma arasinda baska surec araya giremez."""

    def __enter__(self):
        self.c = baglanti()
        self.c.execute("BEGIN IMMEDIATE")
        return self.c

    def __exit__(self, tip, *_):
        self.c.execute("COMMIT" if tip is None else "ROLLBACK")
        return False


def j(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def oku_json(s, bos=None):
    if s is None:
        return bos
    try:
        return json.loads(s)
    except ValueError:
        return bos


def satir(sql, *a):
    r = baglanti().execute(sql, a).fetchone()
    return dict(r) if r else None


def satirlar(sql, *a) -> list:
    return [dict(r) for r in baglanti().execute(sql, a).fetchall()]


def calistir(sql, *a) -> int:
    """Doner: son eklenen satirin id'si."""
    return baglanti().execute(sql, a).lastrowid


# ---------------- genel ayarlar ----------------
def ayar_oku(anahtar, varsayilan=None):
    r = satir("SELECT deger FROM ayarlar WHERE anahtar=?", anahtar)
    return oku_json(r["deger"], varsayilan) if r else varsayilan


def ayar_yaz(anahtar, deger, c=None):
    (c or baglanti()).execute("INSERT INTO ayarlar(anahtar, deger) VALUES(?, ?) "
                              "ON CONFLICT(anahtar) DO UPDATE SET deger=excluded.deger", (anahtar, j(deger)))


# ---------------- loglar ----------------
def log_yaz(calistirma_id, kaynak, mesaj):
    try:
        calistir("INSERT INTO loglar(calistirma_id, zaman, kaynak, mesaj) VALUES(?,?,?,?)",
                 calistirma_id, simdi(), kaynak, mesaj)
    except sqlite3.Error:
        pass                                    # log yazilamadi diye motor durmasin


def loglar(calistirma_id, son_id=0, limit=2000) -> list:
    """calistirma_id None ise sistem loglari. son_id verilirse sadece yeniler."""
    kosul = "calistirma_id IS NULL" if calistirma_id is None else "calistirma_id=?"
    a = () if calistirma_id is None else (calistirma_id,)
    if son_id and son_id > 0:
        return satirlar(f"SELECT * FROM loglar WHERE {kosul} AND id>? ORDER BY id LIMIT ?", *a, son_id, limit)
    return list(reversed(satirlar(f"SELECT * FROM loglar WHERE {kosul} ORDER BY id DESC LIMIT ?", *a, limit)))


def eski_loglari_sil(gun=30):
    calistir("DELETE FROM loglar WHERE zaman < ?", simdi() - gun * 86_400_000)


# ---------------- calistirmalar ----------------
def aktif_calistirmalar(c=None) -> list:
    q = (c or baglanti()).execute(
        f"SELECT * FROM calistirmalar WHERE durum IN ({','.join('?' * len(AKTIF_DURUMLAR))})", AKTIF_DURUMLAR)
    out = []
    for r in q.fetchall():
        d = dict(r)
        d["coinler"] = oku_json(d["coinler"], [])
        out.append(d)
    return out


def calistirma_durum(cid, durum, neden=None, bitti=False):
    if bitti:
        calistir("UPDATE calistirmalar SET durum=?, neden=COALESCE(?, neden), bitis=? WHERE id=?",
                 durum, neden, simdi(), cid)
    else:
        calistir("UPDATE calistirmalar SET durum=?, neden=COALESCE(?, neden) WHERE id=?", durum, neden, cid)


def islem_ekle(cid, rec: dict):
    calistir(f"INSERT INTO islemler(calistirma_id, {', '.join(ISLEM_SUTUNLARI)}) "
             f"VALUES(?, {', '.join('?' * len(ISLEM_SUTUNLARI))})", cid, *[rec.get(k) for k in ISLEM_SUTUNLARI])


def islemler(cid) -> list:
    return satirlar(f"SELECT {', '.join(ISLEM_SUTUNLARI)} FROM islemler WHERE calistirma_id=? ORDER BY cikis_t", cid)


def pozisyon_yaz(cid, pozlar: dict):
    """Calistirmanin acik pozisyonlari (sembol -> pozisyon alanlari)."""
    calistir("UPDATE calistirmalar SET pozisyonlar=? WHERE id=?", j(pozlar), cid)


def calistirma_coinler(cid, coinler: list):
    """Dinamik coin listesi yenilenince (coin kilidi bu listeye bakar)."""
    calistir("UPDATE calistirmalar SET coinler=? WHERE id=?", j(coinler), cid)


def bakiye_ekle(cid, t, ozvarlik):
    calistir("INSERT INTO bakiye(calistirma_id, t, ozvarlik) VALUES(?,?,?)", cid, int(t), float(ozvarlik))


# ---------------- komutlar ----------------
def komut_ekle(tur, calistirma_id, veri=None, c=None):
    (c or baglanti()).execute("INSERT INTO komutlar(tur, calistirma_id, veri, zaman) VALUES(?,?,?,?)",
                              (tur, calistirma_id, j(veri or {}), simdi()))


def bekleyen_komutlar() -> list:
    out = satirlar("SELECT * FROM komutlar WHERE durum='bekliyor' ORDER BY id")
    for k in out:
        k["veri"] = oku_json(k["veri"], {})
    return out


def komut_bitti(kid, durum="tamam"):
    calistir("UPDATE komutlar SET durum=? WHERE id=?", durum, kid)


# ---------------- motor nabzi ----------------
MOTOR_ZAMAN_ASIMI_MS = 15_000


def motor_durumu() -> dict:
    m = ayar_oku("motor", {}) or {}
    m["canli"] = bool(m.get("nabiz") and simdi() - int(m["nabiz"]) < MOTOR_ZAMAN_ASIMI_MS)
    return m
