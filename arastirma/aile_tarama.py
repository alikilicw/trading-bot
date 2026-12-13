"""Strateji aileleri taramasi: hangi tetikleyici + filtre kombinasyonu, sinyalden sonra 60 dk icinde %1.5-2 kazandiriyor?

Kullanim:
  python arastirma/aile_tarama.py                       # 5m + 15m, 15 coin, tam tarama (+ sans cizgisi)
  python arastirma/aile_tarama.py --tf 15m --coinler BTC,ETH,SOL --karistir 0     # hizli deneme

Aileler ve tanimlar: arastirma/aileler.py. Sadece GELISTIRME donemi; test yilina (2025-12-01 ->) dokunulmaz:
  A (secim)      2023-12-01 -> 2024-12-01 (ilk 14 gun gosterge isinmasi, kullanilmaz)
  B (dogrulama)  2024-12-01 -> 2025-12-01
Siralama ve eleme sadece A ile yapilir; B sonuclari sadece raporlanir ve 'ayakta' kontrolunde kullanilir.

Islem kurali (botun kurali gibi): sinyal mum KAPANISINDA, giris o kapanis fiyatindan (taker). Cikis 1m yol ile:
TP %1.5 (ya da %2) / SL %1, hangisine once dokunulursa; ayni dakikada ikisi birden -> SL (temkinli). En fazla 60 dk
(ya da 30 dk), sonra kapanis fiyatindan cikis. Maliyet %0.14 gidis-donus (taker 2*0.05 + kayma 2*0.02), funding yok.
Bir coinde ayni yonde 60 dk icinde tekrar eden sinyaller tek sayilir (o pencerede onceki sinyal varsa atlanir).

Rastgele karsilastirma: her sinyal, AYNI coin + ayni yari (A/B) + ayni yon + ayni 4 saatlik gun dilimi + ayni ATR
ondaligi (oynaklik) icindeki TUM mum kapanislarinin ortalamasiyla karsilastirilir. Avantaj = sinyal - rastgele: sadece
'o anda girmek'ten gelen etki (oynak ani secmek ya da piyasanin o yil yukseliyor olmasi avantaj sayilmaz).

Asamalar (her TF icin):
  1) her tetikleyici tek basina, 2) tetikleyici x 1 filtre (ayni aileden degil),
  3) A'da en iyi UST_K (tetikleyici, filtre, yon) x ikinci filtre.
Sans cizgisi: tetikleyici maskeleri her coinde rastgele 3-30 gun kaydirilip 1-2. asamalar tekrarlanir. Gercek taramada
'ayakta' kalan sayisi bundan belirgin fazla degilse, bulunanlar buyuk olasilikla sans eseridir.

Ciktilar: sonuclar/aile_tarama/sonuclar.csv (tum satirlar), ozet.md (okunacak rapor).
"""
import argparse
import os
import sys
import time
from multiprocessing import Pool

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.aileler import AILELER, btc_ozet, hesapla  # noqa: E402
from arastirma.veriseti import COINLER, KOK, fonlama, tarih_ms, yeniden_ornekle, yukle  # noqa: E402
from core.gostergeler import atr  # noqa: E402
from core.veri import TF_MS  # noqa: E402

BAS, ORTA, BIT = "2023-12-01", "2024-12-01", "2025-12-01"
ISINMA_GUN = 14
DK = 60_000
GUN_MS = 86_400_000
SL = 1.0                                              # %
AYARLAR = [("tp15_60", 1.5, 60), ("tp2_60", 2.0, 60), ("tp15_30", 1.5, 30)]   # (ad, TP %, en fazla dk)
ANA = "tp15_60"                                       # siralama bu ayarla
TUTMA = 60                                            # dk, etiket penceresi ve tekrar penceresi
MALIYET = 0.14                                        # % gidis-donus
MIN_N = 200                                           # A'da en az sinyal (15 coin toplam) siralamaya girmek icin
UST_K = 40                                            # 3. asamaya giden en iyi satir sayisi (TF basina)
CIKTI = os.path.join(KOK, "sonuclar", "aile_tarama")
YONLER = ("long", "short")


# ---------------- etiket: her mum kapanisinda girilseydi ne olurdu ----------------
def etiketle(m1, df, tf):
    """Her base mum kapanisi x yon icin: net getiri (%) ve TP'ye ulasti mi (her ayar), 60 dk MFE (%)."""
    t1 = m1["t"].to_numpy()
    h1, l1, c1 = m1["h"].to_numpy(), m1["l"].to_numpy(), m1["c"].to_numpy()
    tc = df["t"].to_numpy() + TF_MS[tf]                       # kapanis zamani
    n1 = len(t1)
    e = np.searchsorted(t1, tc - DK)                          # base mumun son dakikasi
    ec = np.clip(e, 0, max(n1 - 1 - TUTMA, 0))
    ok = (e + TUTMA < n1) & (t1[ec] == tc - DK) & (t1[ec + TUTMA] == tc - DK + TUTMA * DK)
    g = c1[ec]
    out = {}
    for yon_ad, yon in (("long", 1), ("short", -1)):
        durum = {ad: np.zeros(len(tc), dtype=np.int8) for ad, _, _ in AYARLAR}   # 0 acik, 1 TP, -1 SL, 2 sure
        zaman = {ad: np.full(len(tc), np.nan) for ad, _, _ in AYARLAR}
        mfe = np.zeros(len(tc))
        for k in range(1, TUTMA + 1):
            hk, lk = h1[ec + k], l1[ec + k]
            if yon > 0:
                lehte, aleyhte = (hk / g - 1) * 100, (1 - lk / g) * 100
            else:
                lehte, aleyhte = (1 - lk / g) * 100, (hk / g - 1) * 100
            mfe = np.maximum(mfe, lehte)
            for ad, tp, sure in AYARLAR:
                if k > sure:
                    continue
                d = durum[ad]
                acik = d == 0
                sl_vur = acik & (aleyhte >= SL)
                tp_vur = acik & ~sl_vur & (lehte >= tp)
                d[sl_vur], d[tp_vur] = -1, 1
                if k == sure:
                    kalan = d == 0
                    zaman[ad][kalan] = yon * (c1[ec + k][kalan] / g[kalan] - 1) * 100
                    d[kalan] = 2
        for ad, tp, _ in AYARLAR:
            d = durum[ad]
            brut = np.where(d == 1, tp, np.where(d == -1, -SL, zaman[ad]))
            out[(yon_ad, ad, "net")] = np.where(ok, brut - MALIYET, np.nan).astype(np.float32)
            out[(yon_ad, ad, "tp")] = (d == 1) & ok
        out[(yon_ad, "mfe")] = np.where(ok, mfe, np.nan).astype(np.float32)
    return ok, out


# ---------------- coin hazirligi (paralel) ----------------
def _coin_hazirla(arg):
    coin, tf, btc = arg
    m1 = yukle(coin, "1m", BAS, BIT)
    df = yeniden_ornekle(m1, tf)
    ust = {u: yeniden_ornekle(m1, u) for u in ("1h", "4h")}
    try:
        fon = fonlama(coin)
    except FileNotFoundError:
        fon = None
    T, F = hesapla(df, tf, ust, btc=None if coin == "BTC" else btc, fon=fon)
    ok, et = etiketle(m1, df, tf)
    atrp = (atr(df, 14) / df["c"]).to_numpy(np.float32)
    return coin, df["t"].to_numpy() + TF_MS[tf], ok, atrp, T, F, et


class Veri:
    """Bir TF icin tum coinlerin birlestirilmis dizileri."""

    def __init__(self, tf, coinler, isci):
        self.tf = tf
        self.n_tekil = TUTMA * DK // TF_MS[tf]
        bas = time.time()
        btc_m1 = yukle("BTC", "1m", BAS, BIT)
        btc = btc_ozet(yeniden_ornekle(btc_m1, tf), tf, yeniden_ornekle(btc_m1, "1h"))
        del btc_m1
        with Pool(isci) as p:
            parcalar = p.map(_coin_hazirla, [(c, tf, btc) for c in coinler])
        print(f"  [{tf}] {len(coinler)} coin hazir ({time.time() - bas:.0f} sn)")
        self.coinler = [p[0] for p in parcalar]
        bol = lambda i: np.concatenate([p[i] for p in parcalar])   # noqa: E731
        self.coin = np.concatenate([np.full(len(p[1]), k, dtype=np.int16) for k, p in enumerate(parcalar)])
        self.tc = bol(1)
        ok = bol(2)
        self.atrp = bol(3)
        self.T = {ad: (parcalar[0][4][ad][0], np.concatenate([p[4][ad][1] for p in parcalar]),
                       np.concatenate([p[4][ad][2] for p in parcalar])) for ad in parcalar[0][4]}
        self.F = {ad: (parcalar[0][5][ad][0], np.concatenate([p[5][ad][1] for p in parcalar]),
                       np.concatenate([p[5][ad][2] for p in parcalar])) for ad in parcalar[0][5]}
        et = {k: np.concatenate([p[6][k] for p in parcalar]) for k in parcalar[0][6]}
        del parcalar

        orta, bit = tarih_ms(ORTA), tarih_ms(BIT)
        isinma = tarih_ms(BAS) + ISINMA_GUN * GUN_MS
        self.yari = np.where(self.tc < orta, 0, 1).astype(np.int8)
        self.gecerli = ok & (self.tc >= isinma) & (self.tc <= bit)
        self.gun = {0: (orta - isinma) / GUN_MS, 1: (bit - orta) / GUN_MS}

        # rastgele: ayni coin + yari + yon + 4 saatlik dilim + ATR ondaligi icindeki tum kapanislarin ortalamasi
        dil = ((self.tc // 3_600_000) % 24 // 4).astype(np.int64)
        rk = pd.Series(self.atrp).groupby([self.coin, self.yari]).rank(pct=True).fillna(0.5).to_numpy()
        ond = np.minimum((rk * 10).astype(np.int64), 9)
        hucre = ((self.coin.astype(np.int64) * 2 + self.yari) * 6 + dil) * 10 + ond
        K = int(hucre.max()) + 1
        g = self.gecerli
        sayi = np.bincount(hucre[g], minlength=K)

        def ortalama(dizi):
            top = np.bincount(hucre[g], weights=dizi[g].astype(float), minlength=K)
            return (top / np.maximum(sayi, 1))[hucre].astype(np.float32)

        self.net, self.tp, self.rnet, self.rtp, self.mfe = {}, {}, {}, {}, {}
        for y in YONLER:
            for ad, _, _ in AYARLAR:
                self.net[(y, ad)] = et[(y, ad, "net")]
                self.tp[(y, ad)] = et[(y, ad, "tp")]
            self.mfe[y] = et[(y, "mfe")]
            self.rnet[y] = ortalama(self.net[(y, ANA)])
            self.rtp[y] = ortalama(self.tp[(y, ANA)])
        self.gecerli &= ~np.isnan(self.net[("long", ANA)])


# ---------------- olcum ----------------
def tekillestir(m, n):
    """Son n mum icinde (bu mum haric) ayni maskede sinyal varsa bu sinyali at."""
    c = np.cumsum(m, dtype=np.int32)
    cp = np.concatenate([np.zeros(n + 1, dtype=np.int32), c])
    pencere = cp[n:n + len(m)] - cp[:len(m)]
    return m & (pencere == 0)


def secim(V, ml, ms):
    return {"long": np.flatnonzero(tekillestir(ml & V.gecerli, V.n_tekil)),
            "short": np.flatnonzero(tekillestir(ms & V.gecerli, V.n_tekil))}


def olc(V, idx, yonler=("ikisi", "long", "short")):
    """Sinyal indeksleri ({yon: idx}) -> her yon icin A ve B olcumleri (dict listesi)."""
    satirlar = []
    for yon in yonler:
        par = ("long", "short") if yon == "ikisi" else (yon,)
        al = lambda d: np.concatenate([d[p][idx[p]] for p in par])                      # noqa: E731
        al2 = lambda d, ad: np.concatenate([d[(p, ad)][idx[p]] for p in par])           # noqa: E731
        ii = np.concatenate([idx[p] for p in par])
        yari, coin = V.yari[ii], V.coin[ii]
        net, tp, rnet, rtp, mfe = al2(V.net, ANA), al2(V.tp, ANA), al(V.rnet), al(V.rtp), al(V.mfe)
        net2, tp2, net30 = al2(V.net, "tp2_60"), al2(V.tp, "tp2_60"), al2(V.net, "tp15_30")
        r = {"yon": yon}
        for h, hn in ((0, "A"), (1, "B")):
            s = yari == h
            n = int(s.sum())
            r[f"{hn}_n"] = n
            r[f"{hn}_gun"] = n / V.gun[h]
            if n == 0:
                continue
            fark = net[s] - rnet[s]
            r[f"{hn}_tp"] = tp[s].mean() * 100
            r[f"{hn}_rtp"] = rtp[s].mean() * 100
            r[f"{hn}_avantaj_puan"] = r[f"{hn}_tp"] - r[f"{hn}_rtp"]
            r[f"{hn}_mfe15"] = (mfe[s] >= 1.5).mean() * 100
            r[f"{hn}_net"] = net[s].mean()
            r[f"{hn}_rnet"] = rnet[s].mean()
            r[f"{hn}_avantaj"] = fark.mean()
            r[f"{hn}_alt"] = fark.mean() - (fark.std() / np.sqrt(n) if n > 1 else np.inf)
            sayi = np.bincount(coin[s], minlength=len(V.coinler))
            top = np.bincount(coin[s], weights=net[s].astype(float), minlength=len(V.coinler))
            r[f"{hn}_coin_poz"] = int(((sayi >= 10) & (top > 0)).sum())
            r[f"{hn}_tp2"] = tp2[s].mean() * 100
            r[f"{hn}_net_tp2"] = net2[s].mean()
            r[f"{hn}_net_30dk"] = net30[s].mean()
        satirlar.append(r)
    return satirlar


def ayakta(df):
    """A'da secilebilir ve B'de de tutan satirlar."""
    return ((df["A_n"] >= MIN_N) & (df["B_n"] >= MIN_N / 2) & (df["A_net"] > 0) & (df["B_net"] > 0)
            & (df["A_avantaj"] > 0) & (df["B_avantaj"] > 0) & (df["A_coin_poz"] >= 10) & (df["B_coin_poz"] >= 8))


# ---------------- tarama ----------------
def tara(V, T, asama3=True, etiket=""):
    F = V.F
    satir = []

    def ekle(tn, f1, f2, ml, ms, yonler=("ikisi", "long", "short")):
        for r in olc(V, secim(V, ml, ms), yonler):
            r.update(tf=V.tf, tetik=tn, aile=T[tn][0], filtre1=f1, filtre2=f2,
                     asama=1 if not f1 else (2 if not f2 else 3))
            satir.append(r)

    bas = time.time()
    for tn, (ta, tl, ts) in T.items():
        ekle(tn, "", "", tl, ts)
    for tn, (ta, tl, ts) in T.items():
        for fn, (fa, fl, fs) in F.items():
            if fa == ta:
                continue
            ekle(tn, fn, "", tl & fl, ts & fs)
    print(f"  [{V.tf}{etiket}] asama 1-2: {len(satir)} satir ({time.time() - bas:.0f} sn)")
    if not asama3:
        return pd.DataFrame(satir)

    df = pd.DataFrame(satir)
    aday = df[(df["asama"] == 2) & (df["A_n"] >= MIN_N)].sort_values("A_alt", ascending=False).head(UST_K)
    goruldu = set()
    for _, a in aday.iterrows():
        tn, f1 = a["tetik"], a["filtre1"]
        ta = T[tn][0]
        f1a = F[f1][0]
        for f2, (f2a, f2l, f2s) in F.items():
            if f2 == f1 or f2a == ta or (f2a == f1a and f2a != "baglam"):
                continue
            istenen = ("ikisi", "long", "short") if a["yon"] == "ikisi" else (a["yon"],)
            yonler = tuple(y for y in istenen if (tn, frozenset((f1, f2)), y) not in goruldu)
            if not yonler:
                continue
            goruldu.update((tn, frozenset((f1, f2)), y) for y in yonler)
            ekle(tn, f1, f2, T[tn][1] & F[f1][1] & f2l, T[tn][2] & F[f1][2] & f2s, yonler)
    print(f"  [{V.tf}{etiket}] asama 3 dahil: {len(satir)} satir ({time.time() - bas:.0f} sn)")
    return pd.DataFrame(satir)


def kaydir(V, tohum):
    """Tetikleyici maskelerini her coinde rastgele 3-30 gun dairesel kaydirir (zamanlama bilgisini bozar)."""
    rng = np.random.default_rng(tohum)
    mum_gun = GUN_MS // TF_MS[V.tf]
    sinir = np.flatnonzero(np.diff(V.coin)) + 1
    parca = np.split(np.arange(len(V.coin)), sinir)
    oteleme = [int(rng.integers(3 * mum_gun, 30 * mum_gun)) for _ in parca]
    T = {}
    for ad, (aile, lg, sh) in V.T.items():
        T[ad] = (aile, np.concatenate([np.roll(lg[p], o) for p, o in zip(parca, oteleme)]),
                 np.concatenate([np.roll(sh[p], o) for p, o in zip(parca, oteleme)]))
    return T


# ---------------- rapor ----------------
def tablo(df, sutunlar):
    """Basit markdown tablosu."""
    def bicim(x):
        if isinstance(x, (float, np.floating)):
            return "" if np.isnan(x) else f"{x:.2f}"
        return str(x)
    satirlar = ["| " + " | ".join(sutunlar) + " |", "|" + "---|" * len(sutunlar)]
    for _, r in df.iterrows():
        satirlar.append("| " + " | ".join(bicim(r[s]) for s in sutunlar) + " |")
    return "\n".join(satirlar)


KISA = ["tf", "tetik", "filtre1", "filtre2", "yon",
        "A_n", "A_gun", "A_tp", "A_avantaj_puan", "A_net", "A_avantaj", "A_coin_poz",
        "B_n", "B_tp", "B_avantaj_puan", "B_net", "B_avantaj", "B_coin_poz", "B_net_tp2", "B_net_30dk"]


def temel_ozet(V):
    satir = []
    for h, hn in ((0, "A"), (1, "B")):
        s = V.gecerli & (V.yari == h)
        for y in YONLER:
            satir.append({"tf": V.tf, "yari": hn, "yon": y, "mum": int(s.sum()),
                          "tp_once_%": V.tp[(y, ANA)][s].mean() * 100,
                          "mfe>=1.5_%": (V.mfe[y][s] >= 1.5).mean() * 100,
                          "mfe>=2_%": (V.mfe[y][s] >= 2).mean() * 100,
                          "net_%": float(np.nanmean(V.net[(y, ANA)][s])),
                          "net_tp2_%": float(np.nanmean(V.net[(y, "tp2_60")][s]))})
    return pd.DataFrame(satir)


def rapor(sonuc, temel, sans, sure):
    os.makedirs(CIKTI, exist_ok=True)
    sonuc.to_csv(os.path.join(CIKTI, "sonuclar.csv"), index=False, float_format="%.4f")
    sonuc = sonuc.copy()
    sonuc["ayakta"] = ayakta(sonuc)
    sec = sonuc[sonuc["A_n"] >= MIN_N]
    md = ["# Aile taramasi", "",
          f"TP %1.5 / SL %{SL:g} / en fazla 60 dk, maliyet %{MALIYET} (taker). A = {BAS} -> {ORTA} (secim), "
          f"B = {ORTA} -> {BIT} (dogrulama). Test yili kullanilmadi. Sure: {sure / 60:.1f} dk.", "",
          "Sutunlar: n = sinyal (15 coin toplam), gun = gunluk sinyal (toplam), tp = TP'ye SL'den once ulasma %, "
          "avantaj_puan = tp - rastgele tp, net = islem basi net getiri %, avantaj = net - rastgele net (puan %), "
          "coin_poz = net > 0 olan coin sayisi (>=10 sinyalli), net_tp2 = TP %2 ile net, net_30dk = 30 dk sinirla net.",
          "", "## Aileler", ""]
    md += [f"- **{k}**: {v}" for k, v in AILELER.items()]
    md += ["", "## Rastgele giris (tum mum kapanislari)", "",
           tablo(temel, list(temel.columns)), "",
           "## Sans cizgisi (tetikleyiciler zamanda kaydirildi, asama 1-2)", "",
           tablo(sans, list(sans.columns)), ""]
    md += ["## Ayakta kalanlar (A ve B'de net > 0 ve rastgeleden iyi, A'da >=10, B'de >=8 coin pozitif)", ""]
    ay = sonuc[sonuc["ayakta"]].sort_values("A_alt", ascending=False)
    md += [f"{len(ay)} satir (toplam {len(sonuc)}).", "", tablo(ay.head(40), KISA) if len(ay) else "(yok)", ""]
    md += ["## A'da en iyi 40 (A_alt = avantaj - 1 standart hata, A_n >= %d)" % MIN_N, "",
           tablo(sec.sort_values("A_alt", ascending=False).head(40), KISA), ""]
    md += ["## A'da en cok sinyal + net > 0 (gunluk sinyale gore)", "",
           tablo(sec[sec["A_net"] > 0].sort_values("A_gun", ascending=False).head(25), KISA), ""]
    md += ["## Tetikleyiciler tek basina (asama 1, iki yon)", "",
           tablo(sonuc[(sonuc["asama"] == 1) & (sonuc["yon"] == "ikisi")].sort_values(["tf", "aile"]), KISA), ""]
    with open(os.path.join(CIKTI, "ozet.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    print("\nRastgele giris:\n", temel.round(2).to_string(index=False))
    print("\nSans cizgisi:\n", sans.round(3).to_string(index=False))
    print(f"\nAyakta kalan: {len(ay)} / {len(sonuc)}")
    if len(ay):
        print(ay.head(25)[KISA].round(2).to_string(index=False))
    print("\nA'da en iyi 20:")
    print(sec.sort_values("A_alt", ascending=False).head(20)[KISA].round(2).to_string(index=False))
    print(f"\nRapor: {os.path.join(CIKTI, 'ozet.md')}")


def sans_satiri(df, tf, etiket):
    d = df[df["A_n"] >= MIN_N]
    return {"tf": tf, "tarama": etiket, "satir": len(df), "A_n>=MIN": len(d),
            "A_net>0": int((d["A_net"] > 0).sum()), "A_alt>0": int((d["A_alt"] > 0).sum()),
            "en_iyi_A_alt": d["A_alt"].max() if len(d) else np.nan,
            "ayakta": int(ayakta(df).sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", default="5m,15m")
    ap.add_argument("--coinler", default=",".join(COINLER))
    ap.add_argument("--karistir", type=int, default=3, help="sans cizgisi tekrar sayisi (0 = yok)")
    ap.add_argument("--isci", type=int, default=min(8, os.cpu_count() or 2))
    a = ap.parse_args()
    coinler = [c.strip().upper() for c in a.coinler.split(",") if c.strip()]
    bas = time.time()
    tum, temel, sans = [], [], []
    for tf in a.tf.split(","):
        V = Veri(tf, coinler, a.isci)
        temel.append(temel_ozet(V))
        gercek = tara(V, V.T)
        tum.append(gercek)
        sans.append(sans_satiri(gercek[gercek["asama"] <= 2], tf, "gercek"))
        for k in range(a.karistir):
            sans.append(sans_satiri(tara(V, kaydir(V, 1000 + k), asama3=False, etiket=f" karistir {k + 1}"),
                                    tf, f"karistir {k + 1}"))
        del V
    rapor(pd.concat(tum, ignore_index=True), pd.concat(temel, ignore_index=True), pd.DataFrame(sans),
          time.time() - bas)


if __name__ == "__main__":
    main()
