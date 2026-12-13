"""Gercek sinyalde limit (maker) giris: kacan islemler sinyalin avantajini ne kadar goturuyor?
Kullanim: python arastirma/maker_sinyal.py [COIN ...]   (varsayilan: veri setinin 15 coini)

Sinyal: anlik_giris.py'deki 15m EMA 9/21 kesisimi + EMA 50 trend, iki giris zamanlamasiyla:
  KAPANIS (15m mum kapanisi) ve ANLIK (mum icinde, 1m kapanislarla; sonradan kaybolan "sahte" kesisimler dahil).
Sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01). Her sinyal bagimsiz olculur (pozisyon cakismasi yok sayilir).
Referans fiyat = sinyalin olustugu 1m mumun kapanisi; yol bir sonraki dakikadan baslar.
TAKER / MAKER kurallari, dolum ve TP/SL olcumu maker_giris.py ile ayni (sabit % TP/SL, botun ATR cikislari degil).

Okuma: taker_kazan% - S/(T+S)% = sinyalin avantaji (puan). kazan_maker% - S/(T+S)% = dolan limit emirlerde kalan
avantaj. taker_kazan_dolmayan% > taker_kazan_dolan% ise limit emir sinyalin iyi islemlerini kaciriyor.
Asil karsilastirma: net_maker/sinyal% ile net_taker/sinyal% (ayni sinyal sayisi uzerinden, dolmayan = 0)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.anlik_giris import Ayar, sinyaller  # noqa: E402
from arastirma.maker_giris import BAS, BIT, bos, olc, tablo  # noqa: E402
from arastirma.veriseti import COINLER, yukle  # noqa: E402


def calistir(coinler):
    a = Ayar()
    toplam = {"KAPANIS": bos(), "ANLIK": bos()}
    sayi = {"KAPANIS": 0, "ANLIK": 0}
    for coin in coinler:
        df, m1 = yukle(coin, "15m", BAS, BIT), yukle(coin, "1m", BAS, BIT)
        h, l = m1["h"].to_numpy(dtype=float), m1["l"].to_numpy(dtype=float)
        kap, anl = sinyaller(df, m1, a)
        for ad, liste in (("KAPANIS", kap), ("ANLIK", anl)):
            sayi[ad] += len(liste)
            for yon in (1, -1):
                s = [x for x in liste if x[0] == yon]
                if not s:
                    continue
                bas = np.array([x[1] for x in s], dtype=np.int64) + 1
                g = np.array([x[2] for x in s], dtype=float)
                olc(h, l, bas, g, yon, toplam[ad])
        print(f"  {coin} tamam ({len(kap)} kapanis, {len(anl)} anlik sinyal)", flush=True)
    for ad in ("KAPANIS", "ANLIK"):
        tablo(toplam[ad], f"{ad} giris | EMA {a.hizli}/{a.yavas} + trend {a.trend}, 15m | {BAS} -> {BIT}, "
                          f"{len(coinler)} coin, {sayi[ad]} sinyal")
    print("\nNot: sabit % TP/SL ile olculdu; botun ATR stop / kademe / trailing cikislari degil. Funding dahil degil.")


if __name__ == "__main__":
    calistir([c.upper() for c in sys.argv[1:]] or COINLER)
