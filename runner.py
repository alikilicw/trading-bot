"""Bot sistemi - komut satiri. (Tarayici paneli icin: python panel.py; panel motoru kendisi baslatir.)
  python runner.py motor                      -> motoru on planda calistir (tum botlari bu surec calistirir)
  python runner.py liste                      -> stratejiler, botlar ve calisanlar
  python runner.py baslat <bot>               -> botu baslat (motor calismali)
  python runner.py durdur <bot> [--kapat]     -> botu durdur (--kapat: acik pozisyonlari da kapat)
  python runner.py rapor <calistirma_id>      -> HTML rapor (sonuclar/rapor_<id>.html)
Stratejiler stratejiler/ klasorunde; parametre degerleri, botlar ve kayitlar data/sistem.db'de.
Bot uretmek ve ayarlamak icin panel kullanilir."""
import argparse
import os
import sys

KOK = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KOK)

from core import db  # noqa: E402
from core import parametre as P  # noqa: E402


def _bot_bul(ad):
    r = db.satir("SELECT id FROM botlar WHERE ad=?", ad)
    if not r:
        raise SystemExit(f"Bot bulunamadi: {ad}. Botlar: {', '.join(b['ad'] for b in P.botlar()) or '-'}")
    return r["id"]


def liste():
    P.stratejileri_bul()
    print("\nStratejiler:")
    for r in db.satirlar("SELECT ad, surum FROM stratejiler ORDER BY ad"):
        print(f"  {r['ad']:<20} v{r['surum']}")
    aktif = {a["bot_id"]: a for a in db.aktif_calistirmalar()}
    print("\nBotlar:")
    for b in P.botlar():
        a = aktif.get(b["id"])
        coinler = b["bot_ayar"].get("coin_tanimi") or f"{len(b['bot_ayar'].get('coinler') or [])} coin"
        print(f"  {b['ad']:<20} {b['bot_ayar'].get('mod', 'demo'):<6} {b['strateji']} v{b['strateji_surum']:<4} {coinler:>9}"
              f"  {a['durum'] + ' (#' + str(a['id']) + ')' if a else ''}")
    m = db.motor_durumu()
    print(f"\nMotor: {'calisiyor (pid ' + str(m.get('pid')) + ')' if m['canli'] else 'calismiyor'}")


def baslat(ad):
    from arayuz.sunucu import Hata, bot_baslat
    if not db.motor_durumu()["canli"]:
        raise SystemExit("Motor calismiyor. Once baska bir terminalde: python runner.py motor (ya da python panel.py)")
    try:
        r = bot_baslat(_bot_bul(ad), onay=True)
    except (Hata, P.Hata) as e:
        raise SystemExit(str(e))
    print(f"Baslatma istegi gonderildi (calistirma #{r['calistirma_id']}). Loglar motor ekraninda ve panelde.")


def durdur(ad, kapat):
    from arayuz.sunucu import Hata, calistirma_durdur
    bid = _bot_bul(ad)
    a = next((x for x in db.aktif_calistirmalar() if x["bot_id"] == bid), None)
    if not a:
        raise SystemExit(f"{ad} calismiyor")
    try:
        r = calistirma_durdur(a["id"], "kapat" if kapat else "birak")
    except Hata as e:
        raise SystemExit(str(e))
    print(r.get("not") or "Durdurma istegi gonderildi.")


def rapor(cid):
    from core.rapor import calistirma_raporu
    try:
        html = calistirma_raporu(int(cid))
    except ValueError:
        raise SystemExit(f"Calistirma bulunamadi: {cid}")
    os.makedirs(os.path.join(KOK, "sonuclar"), exist_ok=True)
    yol = os.path.join(KOK, "sonuclar", f"rapor_{cid}.html")
    with open(yol, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML rapor: {yol}")


def main():
    p = argparse.ArgumentParser(description="Bot sistemi")
    alt = p.add_subparsers(dest="mod", required=True)
    alt.add_parser("motor", help="motoru on planda calistir")
    alt.add_parser("liste", help="stratejiler, botlar, calisanlar")
    b = alt.add_parser("baslat", help="botu baslat")
    b.add_argument("bot")
    d = alt.add_parser("durdur", help="botu durdur")
    d.add_argument("bot")
    d.add_argument("--kapat", action="store_true", help="acik pozisyonlari da kapat")
    r = alt.add_parser("rapor", help="calistirma raporu")
    r.add_argument("calistirma_id")
    a = p.parse_args()
    if a.mod == "motor":
        from core.canli import motor_calistir
        motor_calistir()
    elif a.mod == "liste":
        liste()
    elif a.mod == "baslat":
        baslat(a.bot)
    elif a.mod == "durdur":
        durdur(a.bot, a.kapat)
    elif a.mod == "rapor":
        rapor(a.calistirma_id)


if __name__ == "__main__":
    main()
