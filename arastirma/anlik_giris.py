"""Mum kapanisinda giris mi, mum icinde anlik giris mi? (gosterge stratejisi, EMA kesisimi + trend EMA)
Kullanim: python arastirma/anlik_giris.py [gun] [COIN ...]   (varsayilan 180 gun, botun 20 coini)

Sinyal (long; short aynasi): hizli EMA yavas EMA'yi yukari keser VE fiyat trend EMA'nin ustunde.
- KAPANIS: kosul 15m mum kapanisinda bakilir, kapanis fiyatindan girilir (botun su anki davranisi).
- ANLIK: mum icinde her 1m kapanista EMA'lar o anki fiyatla yeniden hesaplanir (kapanmamis mum, botun
  "surekli kontrol" yapsaydi gorecegi deger); kosulun ilk saglandigi dakikanin kapanisindan girilir.
  Mum kapandiginda kesisim kalmamissa bu giris "sahte" sayilir.
- KAPANIS + UZUN MUM FILTRESI: sinyal mumunun boyu (h-l) `uzun_kat` * ATR'den buyukse girilmez.
Cikis (botla ayni kurallar, 1m yolla): stop = sl_atr*ATR, [min_sl, maks_sl] arasina kirpilir; ATR birimi stop
mesafesine gore olceklenir. Kademe 1:0 (1 ATR kar -> stop giris+maliyet), trailing (baslangic/mesafe ATR),
zaman stopu. Ayni dakikada once stop bakilir (temkinli). Coin basina ayni anda tek pozisyon; portfoy
siniri (maks. pozisyon) yok. Maliyet: gidis-donus 2*(komisyon+kayma), taker giris ve cikis."""
import os
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veri import COINLER, mumlar  # noqa: E402
from core.gostergeler import atr, ema  # noqa: E402

ISINMA = 200          # ilk mumlar (EMA/ATR oturana kadar) kullanilmaz
DK = 60_000


@dataclass
class Ayar:                      # cok_agresif_bot ayarlari
    hizli: int = 9
    yavas: int = 21
    trend: int = 50
    sl_atr: float = 1.5
    min_sl: float = 0.007
    maks_sl: float = 0.04
    kademe_tetik: float = 1.0     # ATR; None = kademe yok
    trail_bas: float = 2.0
    trail_mesafe: float = 1.0
    zaman_mum: int = 100
    komisyon: float = 0.0005
    kayma: float = 0.0002
    uzun_kat: float = 2.0

    @property
    def maliyet(self):
        return 2 * (self.komisyon + self.kayma)


def dakikalar(df, m1):
    """Her 15m mum icin 15 dakikanin (o, h, l, c) matrisleri; eksik dakikasi olan mum `tam`=False."""
    t1 = m1["t"].to_numpy()
    bas = np.searchsorted(t1, df["t"].to_numpy())
    idx = np.clip(bas[:, None] + np.arange(15), 0, len(t1) - 1)
    tam = (idx[:, -1] - idx[:, 0] == 14) & (t1[idx[:, 0]] == df["t"].to_numpy()) & (t1[idx[:, -1]] == df["t"].to_numpy() + 14 * DK)
    return idx, tam


def sinyaller(df, m1, a: Ayar):
    """Doner: kapanis ve anlik sinyal listeleri: (yon, giris_1m_indeksi, giris_fiyati, atr, mum_no, sahte)."""
    c = df["c"]
    eh, ey, et = (ema(c, n).to_numpy() for n in (a.hizli, a.yavas, a.trend))
    at = atr(df, 14).to_numpy()
    cc, hh, ll = c.to_numpy(), df["h"].to_numpy(), df["l"].to_numpy()
    idx, tam = dakikalar(df, m1)
    c1 = m1["c"].to_numpy()
    fark = eh - ey
    kap, anl = [], []
    al = lambda n: 2 / (n + 1)
    for k in range(ISINMA, len(df)):
        if not tam[k]:
            continue
        # kapanis: botun su anki kurali
        for yon in (1, -1):
            if yon * fark[k] > 0 and yon * fark[k - 1] <= 0 and yon * (cc[k] - et[k]) > 0:
                kap.append((yon, idx[k, -1], cc[k], at[k], k, False, (hh[k] - ll[k]) / at[k]))
        # anlik: onceki kapanistaki EMA'lar + o anki fiyat
        p = c1[idx[k]]
        lh = eh[k - 1] + al(a.hizli) * (p - eh[k - 1])
        ly = ey[k - 1] + al(a.yavas) * (p - ey[k - 1])
        lt = et[k - 1] + al(a.trend) * (p - et[k - 1])
        for yon in (1, -1):
            if yon * fark[k - 1] > 0:
                continue
            j = np.flatnonzero((yon * (lh - ly) > 0) & (yon * (p - lt) > 0))
            if len(j):
                j = j[0]
                sahte = not (yon * fark[k] > 0 and yon * (cc[k] - et[k]) > 0)
                anl.append((yon, idx[k, j], p[j], at[k - 1], k, sahte, np.nan))
    return kap, anl


def islem(m1o, m1h, m1l, m1c, s, a: Ayar):
    """Tek islemi 1m yolla yurutur. Doner: (net %, R, cikis_1m_indeksi, neden)."""
    yon, i, g, at_, _, _, _ = s
    W = a.zaman_mum * 15
    b, e = i + 1, min(i + 1 + W, len(m1c))
    if e - b < W:
        return None
    # yon uzayi: short icin fiyatlar eksiyle carpilir (iyi yon hep yukari)
    if yon > 0:
        o, h, l, c, gg = m1o[b:e], m1h[b:e], m1l[b:e], m1c[b:e], g
    else:
        o, h, l, c, gg = -m1o[b:e], -m1l[b:e], -m1h[b:e], -m1c[b:e], -g
    P = abs(g)
    d = min(max(a.sl_atr * at_, a.min_sl * P), a.maks_sl * P)
    ae = d / a.sl_atr
    trail = round(min(max(a.trail_mesafe * ae / P * 100, 0.1), 5.0), 1) / 100
    eniyi = np.maximum.accumulate(np.concatenate([[gg], h[:-1]]))      # dakika basinda bilinen en iyi fiyat
    sl = np.full(len(h), gg - d)
    if a.kademe_tetik:
        sl = np.where(eniyi >= gg + a.kademe_tetik * ae, np.maximum(sl, gg + a.maliyet * P), sl)
    ts = np.where(eniyi >= gg + a.trail_bas * ae, eniyi - trail * np.abs(eniyi), -np.inf)
    stop = np.maximum(sl, ts)
    v = np.flatnonzero(l <= stop)
    if len(v):
        j = v[0]
        dolum = min(stop[j], o[j])
        neden = "trailing" if ts[j] >= sl[j] else ("kademe" if sl[j] > gg else "stop")
    else:
        j, dolum, neden = len(c) - 1, c[-1], "zaman"
    net = (dolum - gg) / P - a.maliyet
    return net * 100, net / (d / P + a.maliyet), b + j, neden


def yurut(sinyal, m1, a: Ayar, filtre=None):
    """Coin basina ayni anda tek pozisyon: acikken gelen sinyal atlanir."""
    o, h, l, c = (m1[k].to_numpy() for k in ("o", "h", "l", "c"))
    out, serbest = [], -1
    for s in sorted(sinyal, key=lambda x: x[1]):
        if s[1] <= serbest or (filtre and not filtre(s)):
            continue
        r = islem(o, h, l, c, s, a)
        if r is None:
            continue
        out.append({"yon": s[0], "giris_i": s[1], "mum": s[4], "sahte": s[5], "net": r[0], "R": r[1], "neden": r[3]})
        serbest = r[2]
    return pd.DataFrame(out)


def ozet(t: pd.DataFrame) -> dict:
    if t.empty:
        return {"islem": 0}
    n = t["neden"].value_counts(normalize=True) * 100
    return {"islem": len(t), "kazanan%": round((t["net"] > 0).mean() * 100, 1),
            "ort_net%": round(t["net"].mean(), 3), "toplam_net%": round(t["net"].sum(), 1),
            "ort_R": round(t["R"].mean(), 3), "sahte%": round(t["sahte"].mean() * 100, 1),
            **{f"{k}%": round(n.get(k, 0), 1) for k in ("stop", "kademe", "trailing", "zaman")}}


def calistir(gun=180, coinler=COINLER, a: Ayar = Ayar()):
    satir, tum = [], {"KAPANIS": [], "ANLIK": [], "KAPANIS+FILTRE": []}
    fark_listesi = []
    for coin in coinler:
        try:
            df, m1 = mumlar(coin, "15m", gun), mumlar(coin, "1m", gun)
        except Exception as e:
            print(f"  {coin}: veri yok ({e})")
            continue
        if len(df) < ISINMA + 100:
            print(f"  {coin}: veri yetersiz, atlandi")
            continue
        kap, anl = sinyaller(df, m1, a)
        sonuc = {"KAPANIS": yurut(kap, m1, a), "ANLIK": yurut(anl, m1, a),
                 "KAPANIS+FILTRE": yurut(kap, m1, a, lambda s: s[6] <= a.uzun_kat)}
        for ad, t in sonuc.items():
            t["coin"] = coin
            tum[ad].append(t)
            satir.append({"coin": coin, "yontem": ad, **ozet(t)})
        # ayni kesisim icin giris fiyati farki: anlik giris (gercek kesisimler) vs kapanis girisi
        kp = {(s[0], s[4]): s[2] for s in kap}
        for s in anl:
            if not s[5] and (s[0], s[4]) in kp:
                fark_listesi.append(s[0] * (kp[(s[0], s[4])] / s[2] - 1) * 100)
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    pd.set_option("display.max_rows", 200)
    print(f"\n=== Coin bazinda ({gun} gun) ===")
    print(pd.DataFrame(satir).to_string(index=False))
    print("\n=== Toplam ===")
    toplam = []
    for ad, l in tum.items():
        t = pd.concat(l, ignore_index=True)
        toplam.append({"yontem": ad, **ozet(t)})
        if ad == "ANLIK":
            for sahte in (False, True):
                toplam.append({"yontem": f"  ANLIK {'sahte' if sahte else 'gercek'} kesisim", **ozet(t[t['sahte'] == sahte])})
    print(pd.DataFrame(toplam).to_string(index=False))
    f = np.array(fark_listesi)
    if len(f):
        print(f"\nGercek kesisimlerde anlik giris, kapanis girisine gore ortalama %{f.mean():.3f} daha iyi fiyat "
              f"(medyan %{np.median(f):.3f}, {len(f)} sinyal). Pozitif = anlik daha ucuz alis / pahali satis.")


if __name__ == "__main__":
    g = int(sys.argv[1]) if len(sys.argv) > 1 else 180
    calistir(g, [c.upper() for c in sys.argv[2:]] or COINLER)
