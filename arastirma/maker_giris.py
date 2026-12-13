"""Limit emirle (maker) giris: komisyon tasarrufu, dolmayan emirler ve ters secim (sadece aleyhte hareketlerde dolma).
Kullanim: python arastirma/maker_giris.py [COIN ...]   (varsayilan: veri setinin 15 coini)

Sinyal yok: rastgele "sinyal" anlari (maliyet_tablosu.py ile ayni: GELISTIRME donemi, ARALIK_DK dakikada bir long ve
bir short, dakika ACILISINDA). Her sinyal aninda iki yol karsilastirilir:
  TAKER: hemen piyasa emri (komisyon + kayma), TP limit (maker), SL piyasa.       (botta tp_limit = acik)
  MAKER: o anki fiyatin OFSET kadar aleyhine limit emir (long: altina), SURE_DK dakika gecerli, dolmazsa iptal.
         Dolum: fiyat limitin ICINDEN gecmeli (long: low < limit; sadece dokunmak yetmez, sira garantisi yok).
         Dolum fiyati = limit, maker komisyonu, kayma yok. TP/SL dolum fiyatindan; TP limit (maker), SL piyasa.
         Temkinli: dolum dakikasinda SL olabilir, TP en erken bir sonraki dakikada.
Ayni dakikada TP ve SL: yarim sayilir. UFUK_DK icinde sonuclanmayanlar katilmaz.

Ters secim olcusu: ayni sinyal anlarinda TAKER girisin kazanma orani, emri DOLAN ve DOLMAYAN sinyallerde ayri ayri.
Dolmayanlarda yuksekse limit emir kazanan islemleri kaciriyor demektir (gercek sinyalde etkisi buyuk olur:
sinyalin dogru ciktigi anlarda fiyat limitine geri gelmez).
net/sinyal: dolmayan sinyal 0 sayilir; iki yontemi ayni sinyal sayisi uzerinden karsilastirir."""
import os
import sys

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.maliyet_tablosu import ARALIK_DK, BAS, BIT, MAKER, TAKER, UFUK_DK  # noqa: E402
from arastirma.veriseti import COINLER, yukle  # noqa: E402

OFSETLER = [0.0, 0.05, 0.1, 0.2]          # %, limitin o anki fiyattan uzakligi (aleyhte)
SURELER = [1, 5, 15]                       # dk, emrin gecerlilik suresi
KOMBOLAR = [(0.3, 0.3), (0.5, 0.5), (1.0, 1.0), (1.0, 0.5)]   # (TP %, SL %)
PARCA = 2000
W = UFUK_DK + max(SURELER)
MAKER_K, MAKER_Z = 2 * MAKER, MAKER + TAKER      # maker giris: kazancta / kayipta maliyet (oran)
TAKER_K, TAKER_Z = TAKER + MAKER, 2 * TAKER      # taker giris, TP limit


def ilk(maske):
    return np.where(maske.any(axis=1), maske.argmax(axis=1), W)


def sonuc(tp, sl, T, S, ck, cl):
    """Kazanma kodu (1 / 0 / 0.5 / nan) ve net getiri (%, nan = sonuclanmadi)."""
    kod = np.where(tp < sl, 1.0, np.where(sl < tp, 0.0, np.where(tp < W, 0.5, np.nan)))
    net = (kod * (T / 100 - ck) - (1 - kod) * (S / 100 + cl)) * 100
    return kod, net


def bos():
    return {k: {"n": 0, "dolan": 0, "mk": 0.0, "mk_n": 0, "mnet": 0.0, "td": 0.0, "td_n": 0, "tz": 0.0, "tz_n": 0,
                "tnet": 0.0, "tnet_n": 0}
            for k in [(o, v, T, S) for o in OFSETLER for v in SURELER for T, S in KOMBOLAR]}


def olc(h, l, bas, g, yon, acc):
    """Tek yonlu girisler: bas = yolun ilk 1m indeksi, g = referans (sinyal) fiyati. Sonuclar acc'ye eklenir."""
    ok = bas + W <= len(h)
    bas, g = bas[ok], g[ok]
    Hw, Lw = sliding_window_view(h, W), sliding_window_view(l, W)
    ar = np.arange(W)[None, :]
    for p in range(0, len(bas), PARCA):
        gg = g[p:p + PARCA][:, None]
        ust, alt = Hw[bas[p:p + PARCA]] / gg, Lw[bas[p:p + PARCA]] / gg     # referansa gore fiyat (oran)
        if yon == 1:   # long: lehte = yukari
            tp_esik = lambda x, T: ust >= x * (1 + T)           # noqa: E731
            sl_esik = lambda x, S: alt <= x * (1 - S)           # noqa: E731
            dolum = lambda x: alt < x                           # noqa: E731
        else:          # short: lehte = asagi
            tp_esik = lambda x, T: alt <= x * (1 - T)           # noqa: E731
            sl_esik = lambda x, S: ust >= x * (1 + S)           # noqa: E731
            dolum = lambda x: ust > x                           # noqa: E731
        taker = {}     # TAKER: referans fiyattan hemen giris (1.0)
        for T, S in KOMBOLAR:
            taker[(T, S)] = sonuc(ilk(tp_esik(1.0, T / 100)), ilk(sl_esik(1.0, S / 100)), T, S, TAKER_K, TAKER_Z)
        for ofs in OFSETLER:
            x = 1 - yon * ofs / 100                    # limit fiyati (oran)
            f = ilk(dolum(x))[:, None]                  # ilk dolum dakikasi
            for T, S in KOMBOLAR:
                tp = ilk(tp_esik(x, T / 100) & (ar > f))
                sl = ilk(sl_esik(x, S / 100) & (ar >= f))
                kod, net = sonuc(tp, sl, T, S, MAKER_K, MAKER_Z)
                tkod, tnet = taker[(T, S)]
                for v in SURELER:
                    a = acc[(ofs, v, T, S)]
                    d = f[:, 0] < v
                    a["n"] += len(d)
                    a["dolan"] += int(d.sum())
                    k = kod[d]
                    a["mk"] += float(np.nansum(k)); a["mk_n"] += int((~np.isnan(k)).sum())
                    a["mnet"] += float(np.nansum(net[d]))
                    for grup, ad in ((d, "td"), (~d, "tz")):
                        k = tkod[grup]
                        a[ad] += float(np.nansum(k)); a[ad + "_n"] += int((~np.isnan(k)).sum())
                    a["tnet"] += float(np.nansum(tnet)); a["tnet_n"] += int((~np.isnan(tnet)).sum())


def coin_olc(coin):
    """Rastgele sinyal: ARALIK_DK dakikada bir, dakika acilisindan long ve short."""
    m = yukle(coin, "1m", bas=BAS, bit=BIT)
    o, h, l = (m[k].to_numpy(dtype=float) for k in ("o", "h", "l"))
    idx = np.arange(0, len(o) - W + 1, ARALIK_DK)
    acc = bos()
    for yon in (1, -1):
        olc(h, l, idx, o[idx], yon, acc)
    return acc


def yuzde(a, b):
    return round(a / b * 100, 1) if b else np.nan


def tablo(toplam, baslik):
    print(f"\n=== {baslik} ===")
    print(f"Maliyet: maker giris kazancta %{MAKER_K * 100:.2f} / kayipta %{MAKER_Z * 100:.2f} | "
          f"taker giris kazancta %{TAKER_K * 100:.2f} / kayipta %{TAKER_Z * 100:.2f} (TP her ikisinde limit)")
    satir = []
    for (ofs, v, T, S), a in toplam.items():
        mnet_islem = a["mnet"] / a["mk_n"] if a["mk_n"] else np.nan
        satir.append({
            "ofset%": ofs, "sure_dk": v, "TP%": T, "SL%": S,
            "dolum%": yuzde(a["dolan"], a["n"]),
            "kazan_maker%": yuzde(a["mk"], a["mk_n"]),
            "S/(T+S)%": round(S / (T + S) * 100, 1),
            "taker_kazan%": yuzde(a["td"] + a["tz"], a["td_n"] + a["tz_n"]),
            "taker_kazan_dolan%": yuzde(a["td"], a["td_n"]),
            "taker_kazan_dolmayan%": yuzde(a["tz"], a["tz_n"]),
            "net_maker/islem%": round(mnet_islem, 3),
            "net_maker/sinyal%": round(a["mnet"] / a["n"], 3),
            "net_taker/sinyal%": round(a["tnet"] / a["tnet_n"], 3),
        })
    print(pd.DataFrame(satir).to_string(index=False, na_rep="-"))


def calistir(coinler):
    toplam = bos()
    for coin in coinler:
        for key, r in coin_olc(coin).items():
            for k, v in r.items():
                toplam[key][k] += v
        print(f"  {coin} tamam", flush=True)
    tablo(toplam, f"Limit (maker) giris vs piyasa (taker) giris | {BAS} -> {BIT}, {len(coinler)} coin, rastgele sinyal")
    print("\nOkuma: kazan_maker% < S/(T+S)% -> dolan emirlerin devami aleyhte (ters secim). taker_kazan_dolmayan% yuksek "
          "-> kacan sinyaller kazanandi. Rastgele sinyalde iki yontemin net'i de maliyet kadar negatiftir; asil soru "
          "maker'in maliyet tasarrufunun ters secimden buyuk olup olmadigi. Gercek bir sinyalde kacan islemler "
          "rastgeleden daha cok kazanan olur: bu tablo maker icin iyimser bir ust sinirdir. Funding dahil degil.")


if __name__ == "__main__":
    calistir([c.upper() for c in sys.argv[1:]] or COINLER)
