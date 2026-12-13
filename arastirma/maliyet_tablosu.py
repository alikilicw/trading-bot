"""Maliyet tablosu: kucuk hedeflerde (scalping) komisyon + kaymanin agirligi ve rastgele girise gore gereken avantaj.
Kullanim: python arastirma/maliyet_tablosu.py [COIN ...]   (varsayilan: veri setinin 15 coini)

Maliyet senaryolari (taraf basina; botun varsayilanlari: taker komisyon + kayma, maker komisyon):
  taker      : giris piyasa, TP piyasa, SL piyasa
  tp_limit   : giris piyasa, TP limit (maker, kaymasiz), SL piyasa        (botta tp_limit = acik)
  limit_giris: giris limit (maker, kaymasiz), TP limit, SL piyasa         (dolmama ve ters secim riski HESABA KATILMADI)
Basabas kazanma orani: p* = (S + C_kayip) / (T - C_kazanc + S + C_kayip); T <= C_kazanc ise imkansiz.

1) Teorik: hedef (TP %) x stop (SL %) icin her senaryoda basabas kazanma orani. Veri gerekmez.
2) Rastgele giris (beceri yok): sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01). Her coinde her ARALIK_DK
   dakikada bir long ve bir short, dakika ACILISINDAN. 1m mumlarla TP mi SL mi once gelir: ayni dakikada ikisi
   birden -> belirsiz (1m cozunurlugu yetmiyor; rastgele oranda yarim sayilir, orani ayrica yazilir). UFUK_DK
   icinde sonuclanmayanlar orana katilmaz (orani yazilir).
   Gereken avantaj = basabas - rastgele kazanma orani (yuzde puan): sinyal rastgele giristen bu kadar daha sik
   kazanmali ki maliyeti karsilasin."""
import os
import sys

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veriseti import COINLER, yukle  # noqa: E402
from core.motor import BotAyarlari  # noqa: E402
from core.paper import MAKER  # noqa: E402

BAS, BIT = "2023-12-01", "2025-12-01"
ARALIK_DK = 60                                   # rastgele girisler arasi dakika
UFUK_DK = 1440                                   # en fazla bu kadar dakika beklenir
PARCA = 2000                                     # bellek icin: bir seferde islenen giris sayisi
HEDEFLER = [0.1, 0.2, 0.3, 0.5, 0.75, 1.0, 1.5, 2.0]   # TP, %
STOPLAR = [0.2, 0.3, 0.5, 1.0]                          # SL, %
COIN_KARE = [0.2, 0.5, 1.0]                             # coin tablosu: TP = SL

_V = BotAyarlari.__dataclass_fields__
TAKER = _V["komisyon"].default + _V["kayma"].default
SENARYOLAR = {                                   # ad -> (kazancli islem maliyeti, zararli islem maliyeti), fiyat orani
    "taker": (2 * TAKER, 2 * TAKER),
    "tp_limit": (TAKER + MAKER, 2 * TAKER),
    "limit_giris": (2 * MAKER, MAKER + TAKER),
}


def basabas(T, S, ck, cl):
    """T, S yuzde; ck, cl oran. Gereken kazanma orani (%), imkansizsa nan."""
    t, s = T / 100, S / 100
    if t <= ck:
        return np.nan
    return (s + cl) / (t - ck + s + cl) * 100


def ilk(maske):
    """Her satirda ilk True'nun indeksi, hic yoksa UFUK_DK."""
    return np.where(maske.any(axis=1), maske.argmax(axis=1), UFUK_DK)


def bos():
    return {(T, S): {"kazan": 0, "kayip": 0, "belirsiz": 0, "acik": 0, "sure": []} for T in HEDEFLER for S in STOPLAR}


def coin_olc(coin):
    m = yukle(coin, "1m", bas=BAS, bit=BIT)
    o, h, l = (m[k].to_numpy(dtype=float) for k in ("o", "h", "l"))
    H, L = sliding_window_view(h, UFUK_DK), sliding_window_view(l, UFUK_DK)
    idx = np.arange(0, len(o) - UFUK_DK + 1, ARALIK_DK)
    sonuc = bos()
    for b in range(0, len(idx), PARCA):
        i = idx[b:b + PARCA]
        g = o[i][:, None]
        yuk, dus = H[i] / g - 1, 1 - L[i] / g          # girise gore en yuksek / en dusuk (oran), dakika dakika
        for lehte, aleyhte in ((yuk, dus), (dus, yuk)):   # long, short
            tp = {T: ilk(lehte >= T / 100) for T in HEDEFLER}
            sl = {S: ilk(aleyhte >= S / 100) for S in STOPLAR}
            for (T, S), r in sonuc.items():
                a, z = tp[T], sl[S]
                es = a == z
                r["kazan"] += int((a < z).sum())
                r["kayip"] += int((z < a).sum())
                r["belirsiz"] += int((es & (a < UFUK_DK)).sum())
                r["acik"] += int((es & (a == UFUK_DK)).sum())
                biten = np.minimum(a, z)
                r["sure"].append((biten[biten < UFUK_DK] + 1).astype(np.int16))
    aralik = float(np.median((h - l) / o)) * 100
    return sonuc, aralik


def oranlar(r):
    sonuclanan = r["kazan"] + r["kayip"] + r["belirsiz"]
    tum = sonuclanan + r["acik"]
    sure = np.concatenate(r["sure"]) if r["sure"] else np.array([], dtype=np.int16)
    return {
        "rastgele%": (r["kazan"] + 0.5 * r["belirsiz"]) / sonuclanan * 100 if sonuclanan else np.nan,
        "belirsiz%": r["belirsiz"] / tum * 100 if tum else np.nan,
        "acik%": r["acik"] / tum * 100 if tum else np.nan,
        "medyan_dk": float(np.median(sure)) if len(sure) else np.nan,
        "n": tum,
    }


def calistir(coinler):
    print(f"Maliyet (gidis-donus, fiyat %): " + " | ".join(
        f"{ad}: kazancta %{ck * 100:.2f}, kayipta %{cl * 100:.2f}" for ad, (ck, cl) in SENARYOLAR.items()))

    print("\n=== 1) Teorik basabas kazanma orani (%) | '-' = hedef maliyeti bile karsilamiyor ===")
    satir = []
    for T in HEDEFLER:
        for S in STOPLAR:
            d = {"TP%": T, "SL%": S, "maliyet/TP (taker)%": round(SENARYOLAR["taker"][0] * 100 / T * 100, 0)}
            for ad, (ck, cl) in SENARYOLAR.items():
                d[f"bb_{ad}"] = round(basabas(T, S, ck, cl), 1)
            satir.append(d)
    teorik = pd.DataFrame(satir)
    print(teorik.to_string(index=False, na_rep="-"))

    toplam, coin_satir = bos(), []
    for coin in coinler:
        s, aralik = coin_olc(coin)
        d = {"coin": coin, "1m aralik medyan%": round(aralik, 3)}
        for k in COIN_KARE:
            o = oranlar(s[(k, k)])
            d[f"dk {k}/{k}"] = o["medyan_dk"]
        d["belirsiz% 0.2/0.2"] = round(oranlar(s[(0.2, 0.2)])["belirsiz%"], 1)
        coin_satir.append(d)
        for key, r in s.items():
            t = toplam[key]
            for k in ("kazan", "kayip", "belirsiz", "acik"):
                t[k] += r[k]
            t["sure"] += r["sure"]
        print(f"  {coin} tamam", flush=True)

    print(f"\n=== 2) Rastgele giris ({BAS} -> {BIT}, {len(coinler)} coin, {ARALIK_DK} dk'da bir long + short) ===")
    print("rastgele% = beceri olmadan TP'nin once gelme orani | avantaj_X = basabas - rastgele (puan) | "
          "S/(T+S) = rastgele yuruyuste beklenen")
    satir = []
    for (T, S), r in toplam.items():
        o = oranlar(r)
        d = {"TP%": T, "SL%": S, "n": o["n"], "rastgele%": round(o["rastgele%"], 1),
             "S/(T+S)%": round(S / (T + S) * 100, 1)}
        for ad, (ck, cl) in SENARYOLAR.items():
            d[f"avantaj_{ad}"] = round(basabas(T, S, ck, cl) - o["rastgele%"], 1)
        d.update({"medyan_dk": o["medyan_dk"], "belirsiz%": round(o["belirsiz%"], 1), "acik%": round(o["acik%"], 2)})
        satir.append(d)
    print(pd.DataFrame(satir).to_string(index=False, na_rep="-"))

    print("\n=== 3) Coin bazinda: tipik 1m mum araligi ve TP = SL icin medyan sonuclanma suresi (dk) ===")
    print(pd.DataFrame(coin_satir).to_string(index=False, na_rep="-"))
    print("\nNot: 'belirsiz' = TP ve SL ayni 1m mumda; bu oran yuksekse o hedef icin 1m veriyle yapilan her test "
          "guvenilmezdir. limit_giris senaryosunda emrin dolmamasi ve sadece aleyhte hareketlerde dolma (ters secim) "
          "yok sayildi: gercekte daha kotudur. Funding dahil degil.")


if __name__ == "__main__":
    calistir([c.upper() for c in sys.argv[1:]] or COINLER)
