"""Sinyal taramasi: hangi kosullardan sonra %1-1.5'lik hareketler gelmis?
Kullanim: python arastirma/tara.py [COIN]   (varsayilan SOL)
Cikti: sonuclar/arastirma/<COIN>_sonuc.json (+ ekranda ozet). Rapor: python arastirma/rapor.py [COIN]

Dort bakis:
1. hareket: kosuldan sonra 6 saat icinde +-hedef'lik bir hareket (yon fark etmez) gelme olasiligi.
2. yon: hareket geldiyse once kosulun yonunde mi geldi (stopsuz, saf yon isabeti; taban orana gore).
3. kor tarama: tekli + 2'li/3'lu kombinasyonlar, etiket.py'deki cikis kurallariyla islem simulasyonu.
   Egitimde (ilk %70) secilir, testte (son %30) bir kez olculur -> asiri uyumun ne kadar oldugunu gosterir.
4. hipotezler: onceden secilmis birkac kosul, birkac cikis ayarinda (stop genisligi, basabas).
Islem simulasyonu: kosul gelince gir, pozisyon kapanana kadar yeni giris yok (o yonde)."""
import itertools
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.etiket import BE, SL, TP, ZAMAN, EtiketAyar, etiketle, yon_etiketi  # noqa: E402
from arastirma.ozellikler import GRUPLAR, gorunen_ad, ozellikler  # noqa: E402
from arastirma.veri import KOK, mumlar  # noqa: E402
from core.veri import ms_tarih  # noqa: E402

ISINMA = 900               # gostergelerin oturmasi icin atlanan ilk mum
EGITIM_ORAN = 0.70
MIN_ISLEM_EGITIM = 30      # sim'de en az bu kadar islem olmayan kosul siralanmaz
TEK_ADAY = 22              # kombinasyona giren en iyi tekli kosul sayisi (yon basina)
UCLU_ADAY = 14

HIPOTEZLER = {             # taramadan ONCE, piyasa mantigiyla secilenler (long adlariyla; short aynasi)
    "EMA 9/21 kesişimi": ["EMA9/21 yeni kesisim"],
    "EMA 9/21 kesişimi + 4s trend": ["EMA9/21 yeni kesisim", "4s fiyat>EMA50"],
    "EMA 9/21 kesişimi + hacim >2x": ["EMA9/21 yeni kesisim", "hacim >2x"],
    "Günlük aralığın ucunda": ["gunluk aralik ust %20"],
    "Aralık ucu + 4s trend": ["gunluk aralik ust %20", "4s fiyat>EMA50"],
    "Aralık ucu + son 1s >%1": ["gunluk aralik ust %20", "son 1s > +1%"],
    "Aralık ucu + 96 mum kırılımı": ["gunluk aralik ust %20", "96 mum tepesi kirildi"],
    "96 mum kırılımı + 4s trend": ["96 mum tepesi kirildi", "4s fiyat>EMA50"],
    "48 mum kırılımı + hacim >2x": ["48 mum tepesi kirildi", "hacim >2x + yon mumu"],
    "RSI<30 dönüşü (tepki)": ["RSI 30'u yukari kesti"],
}
CIKISLAR = {
    "1.5 ATR stop + başabaş": EtiketAyar(),
    "1.5 ATR stop": EtiketAyar(be_tetik=None),
    "2.5 ATR stop + başabaş": EtiketAyar(sl_atr=2.5),
    "2.5 ATR stop": EtiketAyar(sl_atr=2.5, be_tetik=None),
    "1.0 ATR stop, hedef %1.0": EtiketAyar(sl_atr=1.0, hedef=0.010, be_tetik=None),
}
ANA_CIKIS = "1.5 ATR stop + başabaş"


def sim(idx, giris_t, cikis_t):
    """Sirali, cakismasiz islemler: sinyal mumlari (idx, artan) icinden pozisyon bosken gelenler."""
    sec, serbest = [], -1
    for i in idx:
        if giris_t[i] >= serbest:
            sec.append(i)
            serbest = cikis_t[i] + 60_000
    return np.asarray(sec, dtype=int)


def istatistik(net, sonuc, ay):
    n = len(net)
    if n == 0:
        return {"n": 0}
    kazanc, kayip = net[net > 0].sum(), -net[net < 0].sum()
    egri = np.cumsum(net)
    dd = float((np.maximum.accumulate(np.maximum(egri, 0)) - egri).max())
    sd = net.std(ddof=1) if n > 1 else 0
    return {"n": int(n), "hedef": round(float((sonuc == TP).mean() * 100), 1),
            "stop": round(float((sonuc == SL).mean() * 100), 1),
            "basabas": round(float((sonuc == BE).mean() * 100), 1),
            "zaman": round(float((sonuc == ZAMAN).mean() * 100), 1),
            "ort": round(float(net.mean()), 3), "toplam": round(float(net.sum()), 1),
            "pf": round(float(kazanc / kayip), 2) if kayip > 0 else None,
            "maks_dd": round(dd, 1), "aylik": round(n / ay, 1),
            "t": round(float(net.mean() / sd * np.sqrt(n)), 2) if sd > 0 else 0.0}


class Tarayici:
    def __init__(self, df, lab, F, bolum):
        self.df, self.F, self.bolum, self.lab = df, F, bolum, lab
        self.giris_t = df["t"].to_numpy() + 900_000
        self.gecerli = (lab[1]["sonuc"].to_numpy() != -9) & (lab[-1]["sonuc"].to_numpy() != -9)
        self.gecerli[:ISINMA] = False
        self.ay = {}
        for b in ("egitim", "test"):
            g = self.giris_t[(bolum == b) & self.gecerli]
            self.ay[b] = float((g.max() - g.min()) / (30.44 * 86_400_000))

    def maske(self, adlar, yon):
        k = 0 if yon > 0 else 1
        m = self.gecerli.copy()
        for ad in adlar:
            m &= self.F[ad][k]
        return m

    def olc(self, m, yon, bolum):
        """(mum bazli istatistik, islem bazli istatistik, islem indeksleri)"""
        L = self.lab[yon]
        mb = m & (self.bolum == bolum)
        net, sonuc = L["net"].to_numpy(), L["sonuc"].to_numpy()
        idx = sim(np.flatnonzero(mb), self.giris_t, L["cikis_t"].to_numpy())
        return (istatistik(net[mb], sonuc[mb], self.ay[bolum]),
                istatistik(net[idx], sonuc[idx], self.ay[bolum]), idx)

    def islemler(self, adlar, yon):
        L = self.lab[yon]
        idx = sim(np.flatnonzero(self.maske(adlar, yon)), self.giris_t, L["cikis_t"].to_numpy())
        return [[int(self.giris_t[i]), int(L["sonuc"].iat[i]), round(float(L["net"].iat[i]), 3),
                 int(L["cikis_t"].iat[i]), round(float(L["mfe"].iat[i]), 2), round(float(L["sl_mesafe"].iat[i]), 2)]
                for i in idx]


def yon_analizi(df, F, yl, bolum):
    """Her ozellik icin: hareket olasiligi ve yon isabeti, taban orana gore (egitim / test)."""
    gec = yl != -9
    gec[:ISINMA] = False
    hareket = np.isin(yl, [1, -1])
    taban = {}
    for b in ("egitim", "test"):
        mb = gec & (bolum == b)
        taban[b] = {"hareket": round(float(hareket[mb].mean() * 100), 1),
                    "yukari": round(float((yl[mb & hareket] == 1).mean() * 100), 1)}
    satirlar = []
    for ad, (L, S) in F.items():
        r = {"ad": ad, "grup": GRUPLAR[ad], "ad_long": gorunen_ad(ad, 1), "ad_short": gorunen_ad(ad, -1)}
        for b in ("egitim", "test"):
            mb = gec & (bolum == b)
            ml, ms = mb & L, mb & S
            r[b] = {"n": int(ml.sum()), "hareket": round(float(hareket[ml].mean() * 100), 1) if ml.sum() else None,
                    "long_n": int((ml & hareket).sum()),
                    "long": round(float((yl[ml & hareket] == 1).mean() * 100), 1) if (ml & hareket).sum() else None,
                    "short_n": int((ms & hareket).sum()),
                    "short": round(float((yl[ms & hareket] == -1).mean() * 100), 1) if (ms & hareket).sum() else None}
        satirlar.append(r)
    return taban, satirlar


def calistir(coin="SOL"):
    t0 = time.time()
    print("Veri:")
    df = mumlar(coin, "15m")
    m1 = mumlar(coin, "1m")
    btc = mumlar("BTC", "15m")
    df = df[df["t"].isin(btc["t"])].reset_index(drop=True)
    F = ozellikler(df, btc)

    print("Etiketleme (1m yol)...")
    labs = {ad: {y: etiketle(df, m1, ea, y) for y in (1, -1)} for ad, ea in CIKISLAR.items()}
    ea = CIKISLAR[ANA_CIKIS]
    yl = yon_etiketi(df, m1, ea.hedef, ea.pencere)

    lab = labs[ANA_CIKIS]
    gecerli = np.flatnonzero((lab[1]["sonuc"].to_numpy() != -9) & (np.arange(len(df)) >= ISINMA))
    sinir = int(df["t"].iloc[gecerli[int(len(gecerli) * EGITIM_ORAN)]])
    bolum = np.where(df["t"] < sinir, "egitim", "test")
    TT = {ad: Tarayici(df, labs[ad], F, bolum) for ad in CIKISLAR}
    T = TT[ANA_CIKIS]
    print(f"Egitim: {ms_tarih(df['t'].iloc[ISINMA])} -> {ms_tarih(sinir)} ({T.ay['egitim']:.1f} ay), "
          f"test: -> {ms_tarih(df['t'].iloc[-1])} ({T.ay['test']:.1f} ay)")

    sonuc = {"coin": coin, "etiket": {k: getattr(ea, k) for k in ea.__dataclass_fields__},
             "egitim_sinir": sinir, "ay": T.ay, "taban": {}, "tekli": {}, "kombinasyon": {}}

    # ---- 1-2. hareket ve yon ----
    sonuc["yon_taban"], sonuc["yon"] = yon_analizi(df, F, yl, bolum)

    # ---- taban: her mumda girilseydi ----
    for y, yad in ((1, "long"), (-1, "short")):
        m = T.maske([], y)
        sonuc["taban"][yad] = {b: dict(zip(("mum", "islem"), T.olc(m, y, b)[:2])) for b in ("egitim", "test")}

    # ---- 3. kor tarama: tekli ----
    for y, yad in ((1, "long"), (-1, "short")):
        taban_hedef = sonuc["taban"][yad]["egitim"]["mum"]["hedef"]
        liste = []
        for ad in F:
            m = T.maske([ad], y)
            e_mum, e_isl, _ = T.olc(m, y, "egitim")
            t_mum, t_isl, _ = T.olc(m, y, "test")
            liste.append({"ad": ad, "gad": gorunen_ad(ad, y), "grup": GRUPLAR[ad],
                          "egitim": {"mum": e_mum, "islem": e_isl}, "test": {"mum": t_mum, "islem": t_isl},
                          "kaldirac": round(e_mum.get("hedef", 0) / taban_hedef, 2) if e_mum["n"] else None})
        liste.sort(key=lambda x: -(x["egitim"]["islem"].get("t", -99)
                                   if x["egitim"]["islem"]["n"] >= MIN_ISLEM_EGITIM else -99))
        sonuc["tekli"][yad] = liste

    # ---- 3. kor tarama: kombinasyonlar ----
    toplam = 0
    for y, yad in ((1, "long"), (-1, "short")):
        taban_ort = sonuc["taban"][yad]["egitim"]["mum"]["ort"]
        iyi = [x["ad"] for x in sonuc["tekli"][yad]
               if x["egitim"]["islem"]["n"] >= MIN_ISLEM_EGITIM and x["egitim"]["mum"]["ort"] > taban_ort]
        kombler = list(itertools.combinations(iyi[:TEK_ADAY], 2)) + list(itertools.combinations(iyi[:UCLU_ADAY], 3))
        toplam += len(kombler)
        liste = []
        for k in kombler:
            m = T.maske(k, y)
            if (m & (bolum == "egitim")).sum() < MIN_ISLEM_EGITIM:
                continue
            e_mum, e_isl, _ = T.olc(m, y, "egitim")
            if e_isl["n"] >= MIN_ISLEM_EGITIM:
                liste.append({"kosullar": list(k), "gad": [gorunen_ad(a, y) for a in k],
                              "egitim": {"mum": e_mum, "islem": e_isl}})
        liste.sort(key=lambda x: -x["egitim"]["islem"]["t"])
        liste = liste[:20]
        for i, x in enumerate(liste):                       # test sadece egitimde secilenler icin, bir kez
            m = T.maske(x["kosullar"], y)
            t_mum, t_isl, _ = T.olc(m, y, "test")
            x["test"] = {"mum": t_mum, "islem": t_isl}
            if i < 2:
                x["islemler"] = T.islemler(x["kosullar"], y)
        sonuc["kombinasyon"][yad] = liste
    sonuc["denenen_kombinasyon"] = toplam

    # ---- 4. hipotezler x cikis ayarlari (long + short birlikte) ----
    hip = []
    for had, ks in [("Taban: her mumda gir", [])] + list(HIPOTEZLER.items()):
        r = {"ad": had, "kosullar": ks, "long_ad": " + ".join(gorunen_ad(a, 1) for a in ks),
             "short_ad": " + ".join(gorunen_ad(a, -1) for a in ks), "cikis": {}}
        for cad, Tc in TT.items():
            r["cikis"][cad] = {}
            for b in ("egitim", "test"):
                net, so = [], []
                for y in (1, -1):
                    _, _, idx = Tc.olc(Tc.maske(ks, y), y, b)
                    net += list(Tc.lab[y]["net"].to_numpy()[idx])
                    so += list(Tc.lab[y]["sonuc"].to_numpy()[idx])
                r["cikis"][cad][b] = istatistik(np.array(net), np.array(so), Tc.ay[b])
        if ks:
            r["islemler"] = {"long": T.islemler(ks, 1), "short": T.islemler(ks, -1)}
        hip.append(r)
    sonuc["hipotezler"] = hip
    sonuc["cikislar"] = {ad: {k: getattr(e, k) for k in e.__dataclass_fields__} for ad, e in CIKISLAR.items()}
    sonuc["ana_cikis"] = ANA_CIKIS

    # ---- ekran ozeti ----
    yt = sonuc["yon_taban"]
    print(f"\nHareket (6 saatte +-%{ea.hedef * 100:.1f}) taban: egitim %{yt['egitim']['hareket']}, "
          f"test %{yt['test']['hareket']}; yukari once: %{yt['egitim']['yukari']} / %{yt['test']['yukari']}")
    for yad in ("long", "short"):
        tb = sonuc["taban"][yad]
        print(f"TABAN {yad}: egitim ort {tb['egitim']['islem']['ort']}%, test ort {tb['test']['islem']['ort']}%")
    print("\nHipotezler (long+short, egitim ort | test ort, % net/islem):")
    for r in hip:
        print(f"  {r['ad'][:30]:30s} " + "  ".join(
            f"{c[:10]}: {r['cikis'][c]['egitim'].get('ort', 0):+.3f}|{r['cikis'][c]['test'].get('ort', 0):+.3f}"
            for c in CIKISLAR))
    for yad in ("long", "short"):
        print(f"\nKor tarama {yad} ilk 5 (egitim ort -> test ort):")
        for x in sonuc["kombinasyon"][yad][:5]:
            print(f"  {' + '.join(x['gad'])[:70]:70s} {x['egitim']['islem']['ort']:+.3f} -> "
                  f"{x['test']['islem'].get('ort', 0):+.3f} (n {x['egitim']['islem']['n']}/{x['test']['islem']['n']})")
    print(f"\nDenenen kombinasyon: {toplam}, sure {time.time() - t0:.0f} sn")

    yol = os.path.join(KOK, "sonuclar", "arastirma", f"{coin}_sonuc.json")
    with open(yol, "w", encoding="utf-8") as f:
        json.dump(sonuc, f, ensure_ascii=False, default=float)
    print("Yazildi:", yol)
    return sonuc


if __name__ == "__main__":
    calistir(sys.argv[1] if len(sys.argv) > 1 else "SOL")
