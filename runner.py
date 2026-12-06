"""Bot sistemi - komut satiri. (Tarayici paneli icin: python panel.py)
  python runner.py                     -> menu
  python runner.py backtest --bot hepsi --donem egitim
  python runner.py backtest --bot cok_agresif,normal --baslangic 2026-06-01 --bitis 2026-09-30
  python runner.py analiz --bot hepsi --tekrar 10
  python runner.py tarama --bot cok_agresif --x rsi_long_alt --xmin 45 --xmax 60 --xadim 5 [--y ... ] --olcut sinyal --ufuk 12
  python runner.py paper --bot hepsi
  python runner.py demo --bot normal
  python runner.py rapor               -> son paper/demo kaydindan HTML rapor
Botlar: botlar/ klasorundeki her .py dosyasi bir bottur. Panelden yapilan ayarlar botlar/ayarlar/<bot>.json'da."""
import argparse
import os
import sys
from datetime import datetime

KOK = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KOK)

from core.parametre import botlari_bul  # noqa: E402


def _klasor(on_ek, klasor=None):
    k = klasor or os.path.join(KOK, "sonuclar", f"{on_ek}_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(k, exist_ok=True)
    return k


def _ac(yol):
    try:
        if sys.platform.startswith("win") and sys.stdin is not None and sys.stdin.isatty():
            os.startfile(yol)  # noqa
    except OSError:
        pass


def _secim(soru, secenekler, varsayilan=None):
    while True:
        s = input(soru).strip().lower()
        if not s and varsayilan is not None:
            return varsayilan
        if s in secenekler:
            return s
        print("  Gecersiz secim.")


def _bot_sec(botlar: dict, tek=False) -> list:
    adlar = list(botlar)
    print("\nBotlar:")
    for i, ad in enumerate(adlar, 1):
        a = botlar[ad].AYARLAR
        print(f"  {i}) {ad:<14} {a.zaman_dilimi:>4} | risk %{a.risk_yuzde} | maks {a.maks_pozisyon} pozisyon")
    while True:
        s = input("Bot sec (" + ("numara" if tek else "numara, birden fazla icin 1,3 / hepsi icin h") + "): ").strip().lower()
        if not tek and s in ("h", "hepsi"):
            return [botlar[a] for a in adlar]
        try:
            sec = [adlar[int(x) - 1] for x in s.replace(" ", "").split(",") if x]
            if sec and (not tek or len(sec) == 1):
                return [botlar[a] for a in dict.fromkeys(sec)]
        except (ValueError, IndexError):
            pass
        print("  Gecersiz secim.")


def _tarih_sor(moduller):
    print("\nVarsayilan tarih araliklari:")
    for m in moduller:
        print(f"  {m.AYARLAR.ad:<14} {m.AYARLAR.backtest_baslangic} -> {m.AYARLAR.backtest_bitis}")
    while True:
        s = input("Enter = varsayilan, ya da 'YYYY-AA-GG YYYY-AA-GG': ").strip()
        if not s:
            return None, None
        p = s.split()
        try:
            if len(p) == 2 and all(datetime.strptime(x, "%Y-%m-%d") for x in p) and p[0] < p[1]:
                return p[0], p[1]
        except ValueError:
            pass
        print("  Gecersiz tarih.")


def _donem_sor():
    print("\nDonem:  1) Egitim (varsayilan)   2) Test   3) Ikisi")
    donem = {"1": "egitim", "2": "test", "3": "ikisi"}[_secim("Donem sec (Enter = egitim): ", {"1", "2", "3"}, "1")]
    if donem != "egitim" and _secim("Test donemini kullanmak istedigine emin misin? (e/h): ", {"e", "h"}) == "h":
        donem = "egitim"
    return donem


# ======================= modlar =======================
def backtest(moduller, donem, bas=None, son=None, klasor=None):
    from core import rapor
    from core.backtest import calistir
    from core.veri import acik_borsa
    if donem in ("test", "ikisi"):
        print("\nNOT: Test donemi son kontrol icindir. Ayar denemelerini egitim doneminde yap.")
    ex = acik_borsa()
    klasor = _klasor("backtest", klasor)
    sonuclar = []
    for m in moduller:
        so = calistir(m, donem, bas, son, ex=ex)
        txt = rapor.metin(so)
        print(txt, flush=True)
        rapor.kaydet(so, os.path.join(klasor, m.AYARLAR.ad), txt)
        sonuclar.append(so)
    if len(sonuclar) > 1:
        print(rapor.karsilastirma_metin(sonuclar))
    yol = os.path.join(klasor, "rapor.html")
    rapor.html_rapor(sonuclar, yol, f"Backtest raporu - {donem}")
    print(f"\nKayitlar: {klasor}\nHTML rapor: {yol}")
    _ac(yol)


def analiz(moduller, donem, bas=None, son=None, tekrar=10, klasor=None):
    import html as h
    from core import analiz as A
    from core.rapor import CSS, _tablo_html, _tablo_metin, ayar_html, ayar_metni
    from core.veri import acik_borsa, ms_tarih
    ex = acik_borsa()
    klasor = _klasor("analiz", klasor)
    metin, govde = [], []
    for m in moduller:
        ad = m.AYARLAR.ad
        print(f"\n=== {ad}: sinyal analizi ({donem}) ===", flush=True)
        so = A.sinyal_analizi(m, donem, bas, son, ex=ex)
        print(f"=== {ad}: rastgele giris kiyasi ({tekrar} deneme) ===", flush=True)
        k = A.rastgele_kiyas(m, donem, bas, son, tekrar=tekrar, ex=ex)
        baslik = (f"{ad} ({m.AYARLAR.zaman_dilimi}) | {donem} {ms_tarih(so['kos_bas'], False)} -> "
                  f"{ms_tarih(so['kos_son'], False)} | {so['sinyal']} sinyal (L {so['long']} / S {so['short']})")
        t = [f"\n############ {baslik}",
             "\n1) SINYALDEN SONRA FIYAT NE YAPMIS? (yonlu %, baz = rastgele bir andan sonraki ortalama)",
             _tablo_metin(so["tablo"]), f"  Islem maliyeti (gidis-donus): %{so['maliyet']:.2f}",
             "  -> " + A.sinyal_yorum(so),
             f"\n2) RASTGELE GIRIS KIYASI (ayni cikis kurallari, ayni islem sayisi, {tekrar} deneme)",
             _tablo_metin(A.kiyas_tablo(k)), "  -> " + A.kiyas_yorum(k),
             "\n--- Kullanilan ayarlar (JSON) ---", ayar_metni({"ayar": m.AYARLAR})]
        txt = "\n".join(t)
        print(txt, flush=True)
        metin.append(txt)
        so["tablo"].to_csv(os.path.join(klasor, f"{ad}_sinyal.csv"), sep=";", index=False, encoding="utf-8-sig")
        govde += [f"<section><h2>{h.escape(baslik)}</h2>",
                  "<h3>1) Sinyalden sonra fiyat ne yapmis? (yonlu %, baz = rastgele bir andan sonra)</h3>",
                  _tablo_html(so["tablo"], renkli=("Fark %", "Sinyal ort %", "t")),
                  f"<p>Islem maliyeti (gidis-donus): %{so['maliyet']:.2f}<br><b>{h.escape(A.sinyal_yorum(so))}</b></p>",
                  f"<h3>2) Rastgele giris kiyasi ({tekrar} deneme, ayni cikis kurallari)</h3>",
                  _tablo_html(A.kiyas_tablo(k), renkli=("Ort. R",)),
                  f"<p><b>{h.escape(A.kiyas_yorum(k))}</b></p>", ayar_html({"ayar": m.AYARLAR}), "</section>"]
    with open(os.path.join(klasor, "ozet.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(metin))
    aciklama = ("<p>Ufuk: sinyalden sonraki mum sayisi. <b>Fark %</b>: sinyalin rastgele bir ana gore avantaji. "
                "<b>t</b>: |t| 2'nin ustundeyse fark buyuk ihtimalle sans degil. <b>Lehte / aleyhte hareket</b>: "
                "o sure icinde fiyatin en fazla lehe ve aleyhe gittigi mesafe (ATR cinsinden).</p>")
    yol = os.path.join(klasor, "rapor.html")
    with open(yol, "w", encoding="utf-8") as f:
        f.write(f"<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><title>Sinyal analizi</title>"
                f"<style>{CSS}</style></head><body><h1>Sinyal analizi ve rastgele kiyas</h1>{aciklama}"
                + "".join(govde) + "</body></html>")
    print(f"\nKayitlar: {klasor}\nHTML rapor: {yol}")
    _ac(yol)


def tarama(paket, x, xmin, xmax, xadim, y=None, ymin=None, ymax=None, yadim=None, olcut="sinyal", ufuk=12,
           donem="egitim", bas=None, son=None, klasor=None):
    from core import tarama as T
    from core.veri import acik_borsa
    try:
        bx = T.parametre_bilgisi(paket, x)
        xv = T.deger_listesi(xmin, xmax, xadim, bx["tip"] == "int")
        yv = None
        if y:
            by = T.parametre_bilgisi(paket, y)
            yv = T.deger_listesi(ymin, ymax, yadim, by["tip"] == "int")
    except ValueError as e:
        raise SystemExit(f"HATA: {e}")
    klasor = _klasor("tarama", klasor)
    try:
        so = T.tara(paket, x, xv, y, yv, olcut, ufuk, donem, bas, son, ex=acik_borsa(),
                    log=lambda m: print(m, flush=True))
    except ValueError as e:
        raise SystemExit(f"HATA: {e}")
    yol = T.kaydet(so, klasor)
    print("\n" + "\n".join(T.yorum(so)))
    print(f"\nKayitlar: {klasor}\nHTML rapor: {yol}")
    _ac(yol)


def rapor_klasorden(botlar, klasor=None):
    from core.rapor import html_rapor, klasorden_sonuclar
    kok = os.path.join(KOK, "sonuclar")
    if klasor is None:
        adaylar = sorted([d for d in os.listdir(kok) if d.startswith(("paper_", "demo_"))] if os.path.isdir(kok) else [])
        if not adaylar:
            print("Paper/demo kaydi bulunamadi.")
            return
        print("\nKayitlar:")
        for i, d in enumerate(adaylar, 1):
            print(f"  {i}) {d}")
        s = input("Hangisi (Enter = en son): ").strip()
        klasor = os.path.join(kok, adaylar[int(s) - 1] if s.isdigit() and 0 < int(s) <= len(adaylar) else adaylar[-1])
    so = klasorden_sonuclar(klasor, {ad: m.AYARLAR for ad, m in botlar.items()})
    if not so:
        print("Bu kayitta rapor edilecek veri yok.")
        return
    yol = os.path.join(klasor, "rapor.html")
    html_rapor(so, yol, f"{os.path.basename(klasor)} raporu")
    print(f"HTML rapor: {yol}")
    _ac(yol)


def menu(botlar):
    print("\n=========== BOT SISTEMI ===========")
    print("  1) Backtest   (gecmis veriyle hizli test)")
    print("  2) Paper      (canli fiyat, sanal islem, birden fazla bot)")
    print("  3) Demo       (demo borsada gercek emir, tek bot)")
    print("  4) Rapor      (paper/demo kaydindan HTML rapor)")
    print("  5) Analiz     (sinyal kalitesi + rastgele giris kiyasi)")
    print("  (Parametre tarama ve ayarlar icin panel: python panel.py)")
    mod = _secim("Mod sec: ", {"1", "2", "3", "4", "5"})
    if mod == "4":
        return rapor_klasorden(botlar)
    moduller = _bot_sec(botlar, tek=(mod == "3"))
    if mod == "5":
        donem = _donem_sor()
        s = input("Rastgele deneme sayisi (Enter = 10): ").strip()
        return analiz(moduller, donem, tekrar=int(s) if s.isdigit() and int(s) > 0 else 10)
    if mod == "1":
        donem = _donem_sor()
        bas, son = _tarih_sor(moduller)
        return backtest(moduller, donem, bas, son)
    from core.canli import calistir
    return calistir(moduller, "paper" if mod == "2" else "demo")


def main():
    botlar = botlari_bul()
    if not botlar:
        raise SystemExit("botlar/ klasorunde aktif bot yok.")
    if len(sys.argv) == 1:
        return menu(botlar)
    p = argparse.ArgumentParser(description="Bot sistemi")
    p.add_argument("mod", choices=["backtest", "paper", "demo", "rapor", "analiz", "tarama"])
    p.add_argument("--bot", default="hepsi", help="bot adi, virgulle birden fazla, veya 'hepsi'")
    p.add_argument("--donem", default="egitim", choices=["egitim", "test", "ikisi"])
    p.add_argument("--baslangic")
    p.add_argument("--bitis")
    p.add_argument("--tekrar", type=int, default=10, help="analiz: rastgele deneme sayisi")
    p.add_argument("--klasor", help="sonuclarin yazilacagi klasor (panel kullanir)")
    p.add_argument("--x")
    p.add_argument("--xmin", type=float)
    p.add_argument("--xmax", type=float)
    p.add_argument("--xadim", type=float)
    p.add_argument("--y")
    p.add_argument("--ymin", type=float)
    p.add_argument("--ymax", type=float)
    p.add_argument("--yadim", type=float)
    p.add_argument("--olcut", default="sinyal", choices=["sinyal", "backtest"])
    p.add_argument("--ufuk", type=int, default=12)
    a = p.parse_args()
    if a.mod == "rapor":
        return rapor_klasorden(botlar, a.klasor)
    adlar = list(botlar) if a.bot == "hepsi" else [x.strip() for x in a.bot.split(",")]
    eksik = [x for x in adlar if x not in botlar]
    if eksik:
        raise SystemExit(f"Bilinmeyen ya da pasif bot: {', '.join(eksik)}. Aktif: {', '.join(botlar)}")
    moduller = [botlar[x] for x in adlar]
    if a.mod == "backtest":
        return backtest(moduller, a.donem, a.baslangic, a.bitis, a.klasor)
    if a.mod == "analiz":
        return analiz(moduller, a.donem, a.baslangic, a.bitis, a.tekrar, a.klasor)
    if a.mod == "tarama":
        if len(moduller) != 1 or not a.x or a.xmin is None or a.xmax is None or not a.xadim:
            raise SystemExit("tarama: tek bot ve --x --xmin --xmax --xadim gerekli")
        if a.y and (a.ymin is None or a.ymax is None or not a.yadim):
            raise SystemExit("tarama: --y verildiyse --ymin --ymax --yadim de gerekli")
        return tarama(moduller[0], a.x, a.xmin, a.xmax, a.xadim, a.y, a.ymin, a.ymax, a.yadim, a.olcut, a.ufuk,
                      a.donem, a.baslangic, a.bitis, a.klasor)
    from core.canli import calistir
    calistir(moduller, a.mod, a.klasor)


if __name__ == "__main__":
    main()
