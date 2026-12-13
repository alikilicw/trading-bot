"""4h EMA kesisimi ile trend takibi: islem simulasyonu (1m yol, komisyon + kayma + FUNDING dahil).
Kullanim: python arastirma/trend_4h.py [COIN ...]   (varsayilan: veri setinin 15 coini)

Sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01); test yilina dokunulmaz.
Sinyal: 4h mum kapanisinda hizli EMA yavas EMA'yi keser (trend filtresi yok); giris o mumun kapanis fiyatindan.
Ayarlar: 4h 9/21, 12/26, 20/50. Coin basina ayni anda tek pozisyon.

Cikis profilleri (onceden belirlendi, ATR = 4h ATR(14), stop mesafesi [min, maks] arasina kirpilir):
  bot        : botun bugunku ayarlari: stop 1.5 ATR [%0.7-%4], 1 ATR'de basabas, trailing 2/1 ATR, zaman 100 mum
  ters       : stop 2 ATR [%1-%15], ters kesisimde cik (basabas/trailing yok); pratikte hep piyasada
  trail      : stop 2 ATR [%1-%15], trailing 2 ATR'de baslar, 2 ATR geriden izler (basabas yok)
  trail+ters : trail + ters kesisimde cik
Trailing mesafesi, bottaki gibi Binance sinirina (%0.1-%5) kirpilir. En uzun tutma 90 gun; veri biterse son fiyattan
kapanir. Ayni dakikada once stop bakilir. Maliyet gidis-donus %0.14 + tutulan sure boyunca funding
(pozitif oran: long oder, short alir).
Rastgele kontrol: her sinyal icin ayni coinde, ayni 4h saatinde, ayni yonde rastgele bir 4h kapanisinda giris,
ayni cikis kurallari ('ters' cikisi: girisinden sonraki ilk ters yonlu GERCEK kesisim).
R = net / (stop mesafesi + maliyet): bot riski stop mesafesine gore boyutlandirdigi icin hesap getirisine yakin."""
import os
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veriseti import COINLER, fonlama, tarih_ms, yukle  # noqa: E402
from core.gostergeler import atr, ema  # noqa: E402

BAS, ORTA, BIT = "2023-12-01", "2024-12-01", "2025-12-01"
CIFTLER = [(9, 21), (12, 26), (20, 50)]
MALIYET = 0.0014
DK, H4 = 60_000, 14_400_000
MAKS_DK = 90 * 1440
ISINMA = 200


@dataclass(frozen=True)
class Profil:
    ad: str
    sl_atr: float
    min_sl: float
    maks_sl: float
    basabas_atr: float = None      # None = yok
    trail_bas: float = None        # None = trailing yok
    trail_mesafe: float = None
    zaman_mum: int = None          # 4h mum; None = yok (en fazla 90 gun)
    ters_cik: bool = False


PROFILLER = [
    Profil("bot", 1.5, 0.007, 0.04, basabas_atr=1.0, trail_bas=2.0, trail_mesafe=1.0, zaman_mum=100),
    Profil("ters", 2.0, 0.01, 0.15, ters_cik=True),
    Profil("trail", 2.0, 0.01, 0.15, trail_bas=2.0, trail_mesafe=2.0),
    Profil("trail+ters", 2.0, 0.01, 0.15, trail_bas=2.0, trail_mesafe=2.0, ters_cik=True),
]


class Coin:
    def __init__(self, coin):
        m1 = yukle(coin, "1m", BAS, BIT)
        self.ad = coin
        self.t = m1["t"].to_numpy()
        self.o, self.h, self.l, self.c = (m1[k].to_numpy() for k in ("o", "h", "l", "c"))
        self.df = yukle(coin, "4h", BAS, BIT)
        self.at = atr(self.df, 14).to_numpy()
        self.kapanis_dk = np.searchsorted(self.t, self.df["t"].to_numpy() + H4 - DK)
        f = fonlama(coin)
        f = f[(f["t"] >= tarih_ms(BAS)) & (f["t"] < tarih_ms(BIT))]
        self.ft = f["t"].to_numpy()
        self.fk = np.r_[0.0, np.cumsum(f["oran"].to_numpy())]

    def funding(self, i_giris, i_cikis):
        """(giris, cikis] arasindaki funding oranlarinin toplami (long icin odenen, pay)."""
        a = np.searchsorted(self.ft, self.t[i_giris] + DK, side="right")
        b = np.searchsorted(self.ft, self.t[i_cikis] + DK, side="right")
        return self.fk[b] - self.fk[a]

    def sinyaller(self, hizli, yavas):
        c = self.df["c"]
        f = (ema(c, hizli) - ema(c, yavas)).to_numpy()
        onceki = np.r_[np.nan, f[:-1]]
        yukari, asagi = (f > 0) & (onceki <= 0), (f < 0) & (onceki >= 0)
        k = np.flatnonzero((yukari | asagi) & (np.arange(len(f)) >= ISINMA))
        return k, np.where(yukari[k], 1, -1)


def islem(cn: Coin, i, yon, at_, p: Profil, ters_i):
    """Doner (net, R, cikis_1m, neden, funding, sure_gun). ters_i: ters kesisimin giris dakikasi (yoksa None)."""
    n = len(cn.c)
    b = i + 1
    e = min(b + MAKS_DK, n)
    if p.zaman_mum:
        e = min(e, b + p.zaman_mum * 240)
    if p.ters_cik and ters_i is not None:
        e = min(e, ters_i + 1)
    if e <= b:
        return None
    if yon > 0:
        o, h, l, c, gg = cn.o[b:e], cn.h[b:e], cn.l[b:e], cn.c[b:e], cn.c[i]
    else:
        o, h, l, c, gg = -cn.o[b:e], -cn.l[b:e], -cn.h[b:e], -cn.c[b:e], -cn.c[i]
    P = abs(gg)
    d = min(max(p.sl_atr * at_, p.min_sl * P), p.maks_sl * P)
    ae = d / p.sl_atr
    eniyi = np.maximum.accumulate(np.concatenate([[gg], h[:-1]]))
    sl = np.full(len(h), gg - d)
    if p.basabas_atr is not None:
        be = gg + MALIYET * P
        sl = np.where((eniyi >= gg + p.basabas_atr * ae) & (eniyi > be), be, sl)
    ts = np.full(len(h), -np.inf)
    if p.trail_bas is not None:
        tp = round(min(max(p.trail_mesafe * ae / P * 100, 0.1), 5.0), 1) / 100
        ts = np.where(eniyi >= gg + p.trail_bas * ae, eniyi - tp * np.abs(eniyi), -np.inf)
    stop = np.maximum(sl, ts)
    v = np.flatnonzero(l <= stop)
    if len(v):
        j = v[0]
        dolum = min(stop[j], o[j])
        neden = "trailing" if ts[j] >= sl[j] else ("basabas" if sl[j] > gg else "stop")
    else:
        j, dolum = len(c) - 1, c[-1]
        if p.ters_cik and ters_i is not None and b + j == ters_i:
            neden = "ters"
        elif p.zaman_mum and len(c) == p.zaman_mum * 240:
            neden = "zaman"
        else:
            neden = "veri_sonu" if b + j == n - 1 else "90gun"
    cikis = b + j
    fund = yon * cn.funding(i, cikis)
    net = (dolum - gg) / P - MALIYET - fund
    return net, net / (d / P + MALIYET), cikis, neden, fund, (cikis - i) / 1440


def yurut(cn: Coin, girisler, sinyal_i, sinyal_y, p: Profil):
    """girisler: [(1m indeksi, yon, 4h mum no)] zamana gore. Ters kesisim: girisinden sonraki ilk ters yonlu gercek sinyal."""
    out, serbest = [], -1
    for i, yon, k in girisler:
        if i < serbest:
            continue
        sonraki = np.flatnonzero((sinyal_i > i) & (sinyal_y == -yon))
        ters_i = sinyal_i[sonraki[0]] if len(sonraki) else None
        r = islem(cn, i, yon, cn.at[k], p, ters_i)
        if r is None:
            continue
        serbest = r[2]
        out.append({"coin": cn.ad, "yil": "2024" if cn.t[i] < tarih_ms(ORTA) else "2025", "yon": yon,
                    "net": r[0] * 100, "R": r[1], "neden": r[3], "funding": r[4] * 100, "gun": r[5]})
    return out


def ozet(t: pd.DataFrame, coin_sayisi) -> dict:
    if t.empty:
        return {"islem": 0}
    k, z = t[t.net > 0], t[t.net <= 0]
    n = t["neden"].value_counts(normalize=True) * 100
    yilR = t.groupby(["coin", "yil"])["R"].sum().groupby("yil").mean()
    coinR = t.groupby("coin")["R"].sum()
    return {"islem": len(t), "islem/coin/ay": round(len(t) / coin_sayisi / 24, 1),
            "kazanan%": round(len(k) / len(t) * 100, 1),
            "ort_kazanc%": round(k.net.mean(), 2) if len(k) else 0, "ort_kayip%": round(z.net.mean(), 2) if len(z) else 0,
            "islem_basi%": round(t.net.mean(), 3), "funding%": round(t.funding.mean(), 3), "ort_R": round(t.R.mean(), 3),
            "R/coin/yil 2024": round(yilR.get("2024", np.nan), 1), "2025": round(yilR.get("2025", np.nan), 1),
            "kazandiran_coin": f"{int((coinR > 0).sum())}/{coin_sayisi}", "medyan_gun": round(t.gun.median(), 1),
            "cikis": " ".join(f"{a}:{v:.0f}" for a, v in n.items())}


def calistir(coinler=COINLER, tohum=7):
    rng = np.random.default_rng(tohum)
    print("Veri yukleniyor...", flush=True)
    veri = {c: Coin(c) for c in coinler}
    satir = []
    for h, y in CIFTLER:
        sonuc = {(p.ad, tur): [] for p in PROFILLER for tur in ("sinyal", "rastgele")}
        for cn in veri.values():
            k, yon = cn.sinyaller(h, y)
            si = cn.kapanis_dk[k]
            gercek = list(zip(si, yon, k))
            saat = (cn.df["t"].to_numpy() // 3_600_000) % 24
            adaylar = {hh: np.flatnonzero((saat == hh) & (np.arange(len(saat)) >= ISINMA)) for hh in np.unique(saat)}
            rk = np.array([rng.choice(adaylar[saat[x]]) for x in k])
            rastgele = sorted(zip(cn.kapanis_dk[rk], yon, rk))
            for p in PROFILLER:
                sonuc[(p.ad, "sinyal")] += yurut(cn, gercek, si, yon, p)
                sonuc[(p.ad, "rastgele")] += yurut(cn, rastgele, si, yon, p)
        for (pad, tur), l in sonuc.items():
            satir.append({"ema": f"4h {h}/{y}", "profil": pad, "giris": tur, **ozet(pd.DataFrame(l), len(veri))})
        print(f"  4h {h}/{y}: tamam", flush=True)
    pd.set_option("display.width", 300)
    pd.set_option("display.max_columns", 40)
    t = pd.DataFrame(satir).sort_values(["ema", "profil", "giris"], kind="stable")
    print(f"\n=== 4h EMA kesisimi, islem simulasyonu | net = komisyon+kayma (%{MALIYET * 100:.2f}) ve funding dahil ===")
    print(t.to_string(index=False))


if __name__ == "__main__":
    calistir([c.upper() for c in sys.argv[1:]] or COINLER)
