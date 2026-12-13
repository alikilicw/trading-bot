"""Giris sinyali fiyati gercekten o yone goturuyor mu? Cikis kurali YOK: sadece sinyalden sonraki fiyat.
Kullanim:
  python arastirma/sinyal_kalitesi.py                 # tum EMA ciftleri x zaman dilimleri (ozet tablo)
  python arastirma/sinyal_kalitesi.py 15m 9 21 50     # tek ayar, ayrintili tablo (son sayi: trend EMA, istege bagli)

Sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01); test yilina dokunulmaz. 15 coin.
Sinyal: hizli EMA yavas EMA'yi keser (long yukari, short asagi), mum KAPANISINDA (botun kurali); trend verilirse
kapanis trend EMA'nin islem yonunde tarafinda olmali. Giris fiyati = sinyal mumunun kapanisi.
Her sinyal icin, islem yonunde ve MALIYETSIZ (brut), sabit surelerde: getiri (sure sonundaki fiyat), MFE (lehte en
iyi), MAE (aleyhte en kotu); 1m mumlarla.
Rastgele giris: her sinyal icin ayni coinde, ayni zaman diliminde, ayni gun saatinde (UTC) ve ayni yonde N_RASTGELE
rastgele mum kapanisi. Fark = sinyal - rastgele: sadece 'kesisim aninda girmek'ten gelen etki.
Not: sureler ust uste bindigi icin t-degeri iyimserdir; cok sayida ayar x sure denendiginde birkac |t| > 2 sans
eseri de cikar."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veriseti import COINLER, tarih_ms, yukle  # noqa: E402
from core.gostergeler import ema  # noqa: E402
from core.veri import TF_MS  # noqa: E402

BAS, ORTA, BIT = "2023-12-01", "2024-12-01", "2025-12-01"
SURELER = [("15dk", 15), ("1s", 60), ("4s", 240), ("12s", 720), ("24s", 1440), ("3g", 4320), ("7g", 10080)]
N_RASTGELE = 5
MALIYET = 0.14                                   # % gidis-donus (taker 2*0.05 + kayma 2*0.02)
CIFTLER = [(3, 5), (5, 13), (9, 21), (12, 26), (20, 50), (50, 100), (50, 200)]
ZAMANLAR = ["15m", "1h", "4h"]
DK = 60_000


class Coin1m:
    """Bir coinin 1m verisi + her sure icin onceden hesaplanmis kayan en yuksek/en dusuk (hizli MFE/MAE)."""

    def __init__(self, coin):
        m1 = yukle(coin, "1m", BAS, BIT)
        self.t = m1["t"].to_numpy()
        self.c = m1["c"].to_numpy()
        h, l = m1["h"], m1["l"]
        # pencere (i, i+s]: i+s'de biten s uzunlukta pencere
        self.ust = {s: h.rolling(s).max().to_numpy(np.float32) for _, s in SURELER}   # bellek: float32 yeterli
        self.alt = {s: l.rolling(s).min().to_numpy(np.float32) for _, s in SURELER}

    def olc(self, i, yon):
        """Doner {sure: (getiri, mfe, mae)} % dizileri; veri disina tasan = nan."""
        out = {}
        n = len(self.c)
        for ad, s in SURELER:
            j = i + s
            gecerli = j < n
            jj = np.where(gecerli, j, 0)
            g = self.c[i]
            getiri = yon * (self.c[jj] / g - 1)
            ust, alt = self.ust[s][jj] / g - 1, self.alt[s][jj] / g - 1
            mfe = np.where(yon > 0, ust, -alt)
            mae = np.where(yon > 0, alt, -ust)
            v = np.vstack([getiri, mfe, mae]) * 100
            v[:, ~gecerli] = np.nan
            out[ad] = v
        return out


def sinyal_bul(df, hizli, yavas, trend=None):
    """Mum kapanisinda kesisim. Doner: (mum indeksleri, yonler)."""
    c = df["c"]
    eh, ey = ema(c, hizli).to_numpy(), ema(c, yavas).to_numpy()
    f = eh - ey
    yukari = (f > 0) & (np.r_[np.nan, f[:-1]] <= 0)
    asagi = (f < 0) & (np.r_[np.nan, f[:-1]] >= 0)
    if trend:
        et = ema(c, trend).to_numpy()
        yukari &= c.to_numpy() > et
        asagi &= c.to_numpy() < et
    isinma = max(200, 3 * max(yavas, trend or 0))
    k = np.flatnonzero((yukari | asagi) & (np.arange(len(df)) >= isinma))
    return k, np.where(yukari[k], 1, -1), isinma


def coin_olc(veri: Coin1m, coin, tf, hizli, yavas, trend, rng):
    df = yukle(coin, tf, BAS, BIT)
    adim = TF_MS[tf]
    k, yon, isinma = sinyal_bul(df, hizli, yavas, trend)
    kapanis_dk = np.searchsorted(veri.t, df["t"].to_numpy() + adim - DK)      # mumun son dakikasi
    saat = (df["t"].to_numpy() // 3_600_000) % 24
    adaylar = {hh: kapanis_dk[isinma:][saat[isinma:] == hh] for hh in np.unique(saat)}
    si = kapanis_dk[k]
    ri = np.concatenate([rng.choice(adaylar[saat[x]], N_RASTGELE) for x in k]) if len(k) else np.array([], int)
    ry = np.repeat(yon, N_RASTGELE)
    orta = tarih_ms(ORTA)
    return veri.olc(si, yon), veri.t[si] < orta, veri.olc(ri, ry), veri.t[ri] < orta


def ayar_olc(veriler, tf, hizli, yavas, trend=None, tohum=7):
    rng = np.random.default_rng(tohum)
    S, R = {ad: [] for ad, _ in SURELER}, {ad: [] for ad, _ in SURELER}
    Y, YR, C, CR = [], [], [], []
    for coin, v in veriler.items():
        s, ys, r, yr = coin_olc(v, coin, tf, hizli, yavas, trend, rng)
        for ad, _ in SURELER:
            S[ad].append(s[ad])
            R[ad].append(r[ad])
        Y.append(ys)
        YR.append(yr)
        C += [coin] * len(ys)
        CR += [coin] * len(yr)
    Y, YR, C, CR = np.concatenate(Y), np.concatenate(YR), np.array(C), np.array(CR)
    sonuc = {}
    for ad, _ in SURELER:
        s, r = np.concatenate(S[ad], axis=1), np.concatenate(R[ad], axis=1)
        gs, gr = ~np.isnan(s[0]), ~np.isnan(r[0])
        sg, rg = s[0][gs], r[0][gr]
        fark = sg.mean() - rg.mean()
        se = np.sqrt(sg.var() / len(sg) + rg.var() / len(rg))
        cs, cr = C[gs], CR[gr]
        coin_ust = sum(sg[cs == c].mean() > rg[cr == c].mean() for c in veriler if (cs == c).any())
        y24 = sg[Y[gs]].mean() - rg[YR[gr]].mean()
        y25 = sg[~Y[gs]].mean() - rg[~YR[gr]].mean()
        sonuc[ad] = {"n": len(sg), "sinyal": sg.mean(), "rastgele": rg.mean(), "fark": fark, "t": fark / se,
                     "coin": coin_ust, "y24": y24, "y25": y25,
                     "pozitif": (sg > 0).mean() * 100, "rast_pozitif": (rg > 0).mean() * 100,
                     "mfe": np.nanmean(s[1]), "mae": np.nanmean(s[2]), "rmfe": np.nanmean(r[1]), "rmae": np.nanmean(r[2])}
    return sonuc


def ayrintili(veriler, tf, hizli, yavas, trend):
    s = ayar_olc(veriler, tf, hizli, yavas, trend)
    print(f"\n=== {tf} EMA {hizli}/{yavas}" + (f" + trend {trend}" if trend else "") +
          f" | {s[SURELER[0][0]]['n']} sinyal | brut, islem yonunde (maliyet %{MALIYET}) ===")
    satir = [{"sure": ad, "sinyal%": round(x["sinyal"], 3), "rastgele%": round(x["rastgele"], 3), "fark%": round(x["fark"], 3),
              "t": round(x["t"], 1), f"coin(>{'rast'})": f"{x['coin']}/{len(veriler)}", "fark_2024": round(x["y24"], 3),
              "fark_2025": round(x["y25"], 3), "pozitif%": round(x["pozitif"], 1), "rast_poz%": round(x["rast_pozitif"], 1),
              "MFE/MAE": f"{x['mfe']:.2f}/{x['mae']:.2f}", "rast MFE/MAE": f"{x['rmfe']:.2f}/{x['rmae']:.2f}"}
             for ad, x in s.items()]
    print(pd.DataFrame(satir).to_string(index=False))


def tarama(veriler):
    satir = []
    ayarlar = [("15m", 9, 21, 50)] + [(tf, h, y, None) for tf in ZAMANLAR for h, y in CIFTLER]
    for tf, h, y, tr in ayarlar:
        s = ayar_olc(veriler, tf, h, y, tr)
        r = {"tf": tf, "ema": f"{h}/{y}" + (f"+{tr}" if tr else ""), "sinyal": s["1s"]["n"],
             "sinyal/coin/ay": round(s["1s"]["n"] / len(veriler) / 24, 1)}
        for ad, _ in SURELER:
            r[ad] = round(s[ad]["fark"], 3)
        eniyi = max(SURELER, key=lambda x: s[x[0]]["t"])[0]
        r["en_iyi_sure"] = eniyi
        r["t"] = round(s[eniyi]["t"], 1)
        r["coin"] = f"{s[eniyi]['coin']}/{len(veriler)}"
        r["2024/2025"] = f"{s[eniyi]['y24']:+.2f}/{s[eniyi]['y25']:+.2f}"
        satir.append(r)
        print(f"  {tf} {r['ema']}: tamam", flush=True)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(f"\n=== Sinyal - rastgele giris farki (% brut, islem yonunde) her surede | maliyet %{MALIYET} ===")
    print("(en_iyi_sure: t-degeri en yuksek sure; t, coin tutarliligi ve yillara gore fark o sure icin)")
    print(pd.DataFrame(satir).to_string(index=False))


if __name__ == "__main__":
    print("Veri yukleniyor...", flush=True)
    veriler = {c: Coin1m(c) for c in COINLER}
    if len(sys.argv) >= 4:
        ayrintili(veriler, sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else None)
    else:
        tarama(veriler)
