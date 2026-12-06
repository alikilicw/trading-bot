"""Bot sistemi - komut satiri. (Tarayici paneli icin: python panel.py)
  python runner.py                     -> menu
  python runner.py demo --bot normal   -> botu demo hesapta calistir (ayni anda tek bot)
  python runner.py rapor               -> son demo kaydindan HTML rapor
Botlar: botlar/ klasorundeki her .py dosyasi bir bottur. Panelden yapilan ayarlar botlar/ayarlar/<bot>.json'da."""
import argparse
import os
import sys

KOK = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KOK)

from core.parametre import botlari_bul  # noqa: E402


def _ac(yol):
    try:
        if sys.platform.startswith("win") and sys.stdin is not None and sys.stdin.isatty():
            os.startfile(yol)  # noqa
    except OSError:
        pass


def _secim(soru, secenekler):
    while True:
        s = input(soru).strip().lower()
        if s in secenekler:
            return s
        print("  Gecersiz secim.")


def _bot_sec(botlar: dict):
    adlar = list(botlar)
    print("\nBotlar:")
    for i, ad in enumerate(adlar, 1):
        a = botlar[ad].AYARLAR
        print(f"  {i}) {ad:<14} {a.zaman_dilimi:>4} | risk %{a.risk_yuzde} | maks {a.maks_pozisyon} pozisyon")
    s = _secim("Bot sec (numara): ", {str(i) for i in range(1, len(adlar) + 1)})
    return botlar[adlar[int(s) - 1]]


def demo(modul, klasor=None):
    from core.canli import calistir
    calistir(modul, klasor)


def rapor_klasorden(botlar, klasor=None):
    from core.rapor import html_rapor, klasorden_sonuclar
    kok = os.path.join(KOK, "sonuclar")
    if klasor is None:
        adaylar = sorted([d for d in os.listdir(kok) if d.startswith("demo_")] if os.path.isdir(kok) else [])
        if not adaylar:
            print("Demo kaydi bulunamadi.")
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
    print("  1) Demo   (demo borsada gercek emir, tek bot)")
    print("  2) Rapor  (demo kaydindan HTML rapor)")
    print("  (Ayarlar icin panel: python panel.py)")
    if _secim("Mod sec: ", {"1", "2"}) == "2":
        return rapor_klasorden(botlar)
    return demo(_bot_sec(botlar))


def main():
    botlar = botlari_bul()
    if not botlar:
        raise SystemExit("botlar/ klasorunde aktif bot yok.")
    if len(sys.argv) == 1:
        return menu(botlar)
    p = argparse.ArgumentParser(description="Bot sistemi")
    p.add_argument("mod", choices=["demo", "rapor"])
    p.add_argument("--bot", help="demo: calistirilacak bot (tek bot)")
    p.add_argument("--klasor", help="kayitlarin yazilacagi / raporlanacak klasor (panel kullanir)")
    a = p.parse_args()
    if a.mod == "rapor":
        return rapor_klasorden(botlar, a.klasor)
    if not a.bot or "," in a.bot:
        raise SystemExit(f"demo: tek bot ver (--bot ad). Aktif botlar: {', '.join(botlar)}")
    if a.bot not in botlar:
        raise SystemExit(f"Bilinmeyen ya da pasif bot: {a.bot}. Aktif: {', '.join(botlar)}")
    demo(botlar[a.bot], a.klasor)


if __name__ == "__main__":
    main()
