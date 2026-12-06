"""Sinyal kalitesi analizi ve rastgele giris kiyasi.
1) Sinyal analizi: her sinyalden sonra fiyat 1, 3, 6, 12, 24 mumda ne kadar hareket etmis?
   Ayni donemdeki TUM mumlarin ortalama hareketiyle (baz) karsilastirilir. Sinyalin degeri = fark.
2) Rastgele kiyas: ayni bot, ayni cikis kurallari, ayni sayida islem; ama giris zamanlari RASTGELE.
   Strateji rastgele girislerden belirgin sekilde iyi degilse, giris sinyalinin bir avantaji yoktur."""
import zlib
from dataclasses import replace

import numpy as np
import pandas as pd

from .backtest import calistir, donem_araligi
from .gostergeler import atr
from .veri import acik_borsa, evren, mumlar

UFUKLAR = (1, 3, 6, 12, 24)


def _sure(dk: float) -> str:
    return f"{dk:.0f}dk" if dk < 60 else (f"{dk / 60:.0f}s" if dk < 1440 else f"{dk / 1440:.1f}g")


# ======================= 1) sinyal analizi =======================
def sinyal_analizi(bot, donem="egitim", bas=None, son=None, ex=None, log=print) -> dict:
    ayar = bot.AYARLAR
    ex = ex or acik_borsa()
    kos_bas, kos_son, *_ = donem_araligi(ayar, donem, bas, son)
    tf, utf = ayar.tf_ms, ayar.ust_tf_ms
    sig_kayit = {n: {"ret": [], "mfe": [], "mae": [], "yon": []} for n in UFUKLAR}
    baz = {n: [] for n in UFUKLAR}
    toplam_l = toplam_s = 0
    for s in evren(ex, ayar.coinler, ayar.ad):
        df = mumlar(ex, s, ayar.zaman_dilimi, kos_bas - 700 * tf, kos_son, sessiz=True)
        if len(df) < 300:
            continue
        ust = mumlar(ex, s, ayar.ust_zaman_dilimi, kos_bas - 600 * utf, kos_son, sessiz=True)
        sig = bot.sinyaller(df, ust, ayar)
        t = df["t"].to_numpy()
        o, c = df["o"].to_numpy(), df["c"].to_numpy()
        a = atr(df, ayar.atr_periyot).to_numpy()
        donemde = (t >= kos_bas) & (t <= kos_son)
        L = sig["long"].to_numpy(dtype=bool) & donemde
        S = sig["short"].to_numpy(dtype=bool) & donemde
        toplam_l += int(L.sum())
        toplam_s += int(S.sum())
        giris = np.roll(o, -1)                                   # sinyal mumundan sonraki mumun acilisi
        for n in UFUKLAR:
            gecerli = np.arange(len(df)) + n < len(df)
            cikis = np.roll(c, -n)
            ret = (cikis / giris - 1) * 100
            maxh = df["h"].rolling(n).max().shift(-n).to_numpy()  # sonraki n mumun en yuksegi
            minl = df["l"].rolling(n).min().shift(-n).to_numpy()
            b = donemde & gecerli
            baz[n].append(ret[b])
            for maske, yon in ((L & gecerli, 1), (S & gecerli, -1)):
                if not maske.any():
                    continue
                r = ret[maske] * yon
                mfe = ((maxh - giris) if yon == 1 else (giris - minl))[maske] / a[maske]
                mae = ((giris - minl) if yon == 1 else (maxh - giris))[maske] / a[maske]
                sig_kayit[n]["ret"].append(r)
                sig_kayit[n]["mfe"].append(mfe)
                sig_kayit[n]["mae"].append(mae)
                sig_kayit[n]["yon"].append(np.full(len(r), yon))
    n_sig = toplam_l + toplam_s
    satir = []
    for n in UFUKLAR:
        if not sig_kayit[n]["ret"]:
            continue
        r = np.concatenate(sig_kayit[n]["ret"])
        yon = np.concatenate(sig_kayit[n]["yon"])
        b = np.concatenate(baz[n]) if baz[n] else np.array([0.0])
        m_b = float(np.nanmean(b))
        pay_l = (yon == 1).mean()
        baz_ort = pay_l * m_b + (1 - pay_l) * (-m_b)              # ayni LONG/SHORT karisimiyla rastgele beklenti
        baz_isabet = (pay_l * (b > 0).mean() + (1 - pay_l) * (b < 0).mean()) * 100
        ort = float(np.nanmean(r))
        sd = float(np.nanstd(r)) or 1e-9
        satir.append({
            "Ufuk": f"{n} mum", "Sure": _sure(n * tf / 60_000),
            "Sinyal ort %": ort, "Baz ort %": baz_ort, "Fark %": ort - baz_ort,
            "Isabet %": float((r > 0).mean() * 100), "Baz isabet %": baz_isabet,
            "t": (ort - baz_ort) / (sd / np.sqrt(len(r))),
            "Lehte hareket (ATR)": float(np.nanmean(np.concatenate(sig_kayit[n]["mfe"]))),
            "Aleyhte hareket (ATR)": float(np.nanmean(np.concatenate(sig_kayit[n]["mae"]))),
        })
    maliyet = 2 * (ayar.komisyon + ayar.kayma) * 100
    return {"ayar": ayar, "donem": donem, "kos_bas": kos_bas, "kos_son": kos_son, "sinyal": n_sig,
            "long": toplam_l, "short": toplam_s, "tablo": pd.DataFrame(satir), "maliyet": maliyet}


def sinyal_yorum(so: dict) -> str:
    t = so["tablo"]
    if t.empty:
        return "Sinyal yok."
    en_iyi = t.loc[t["Fark %"].idxmax()]
    anlamli = (t["t"].abs() >= 2).any()
    y = []
    if en_iyi["Fark %"] <= 0:
        y.append("Sinyalden sonraki hareket, rastgele bir andan sonraki hareketten IYI DEGIL.")
    elif en_iyi["Fark %"] < so["maliyet"]:
        y.append(f"En iyi ufukta ({en_iyi['Ufuk']}) sinyal tabana gore +%{en_iyi['Fark %']:.3f} avantajli; "
                 f"ama bu, islem maliyetinin (%{so['maliyet']:.2f}) ALTINDA. Komisyondan sonra kar beklenmez.")
    else:
        y.append(f"En iyi ufukta ({en_iyi['Ufuk']}) sinyal tabana gore +%{en_iyi['Fark %']:.3f} avantajli ve "
                 f"islem maliyetinin (%{so['maliyet']:.2f}) ustunde: umut verici.")
    y.append("Fark istatistiksel olarak anlamli (|t| >= 2 olan ufuk var)." if anlamli else
             "Hicbir ufukta fark istatistiksel olarak anlamli degil (|t| < 2): sans eseri olabilir.")
    return " ".join(y)


# ======================= 2) rastgele kiyas =======================
class RastgeleBot:
    """Orijinal botla AYNI sayida LONG/SHORT sinyali, ama rastgele zamanlarda. Cikis kurallari ayni."""

    def __init__(self, bot, tohum: int):
        self.AYARLAR, self._bot, self.tohum = bot.AYARLAR, bot, tohum

    def sinyaller(self, df, ust, ayar):
        s = self._bot.sinyaller(df, ust, ayar)
        n_l, n_s = int(s["long"].sum()), int(s["short"].sum())
        anahtar = zlib.crc32(f"{int(df['t'].iloc[0])}-{len(df)}-{float(df['c'].iloc[0])}".encode())
        rng = np.random.default_rng(self.tohum * 1_000_003 + anahtar)
        uygun = np.arange(min(300, len(df)), len(df))
        sec = rng.choice(uygun, size=min(n_l + n_s, len(uygun)), replace=False)
        L = np.zeros(len(df), dtype=bool)
        S = np.zeros(len(df), dtype=bool)
        L[sec[:n_l]] = True
        S[sec[n_l:]] = True
        return pd.DataFrame({"long": L, "short": S}, index=df.index)


def _r_ozet(isl: pd.DataFrame) -> dict:
    if isl is None or isl.empty:
        return {"Islem": 0, "Ort. R": 0.0, "PF (R)": 0.0, "Kazanma %": 0.0}
    r = isl["r"].astype(float)
    neg = -r[r < 0].sum()
    return {"Islem": len(isl), "Ort. R": float(r.mean()), "PF (R)": float(r[r > 0].sum() / neg) if neg else float("inf"),
            "Kazanma %": float((r > 0).mean() * 100)}


class _AyarliBot:
    def __init__(self, bot, ayar):
        self.AYARLAR, self._bot = ayar, bot

    def sinyaller(self, df, ust, ayar):
        return self._bot.sinyaller(df, ust, ayar)


def rastgele_kiyas(bot, donem="egitim", bas=None, son=None, tekrar=10, ex=None, log=print) -> dict:
    """R bazli karsilastirma. Adil olsun diye iki taraf da sabit riskle ve gunluk limitsiz calisir:
    kaybeden tarafin bakiyesi eriyip daha az islem acmasi sonucu bozmasin."""
    ex = ex or acik_borsa()
    sessiz = lambda *a: None
    ay = replace(bot.AYARLAR, sabit_risk=10.0, baslangic_bakiye=1e12, gunluk_zarar_limiti=1e9)
    sb = _AyarliBot(bot, ay)
    strateji = _r_ozet(calistir(sb, donem, bas, son, ex=ex, log=sessiz)["islemler"])
    rastgele = []
    for k in range(1, tekrar + 1):
        log(f"  rastgele deneme {k}/{tekrar}...")
        rastgele.append(_r_ozet(calistir(RastgeleBot(sb, k), donem, bas, son, ex=ex, log=sessiz)["islemler"]))
    rdf = pd.DataFrame(rastgele)
    yuzdelik = float((rdf["Ort. R"] < strateji["Ort. R"]).mean() * 100)
    return {"ayar": bot.AYARLAR, "strateji": strateji, "rastgele": rdf, "yuzdelik": yuzdelik}


def kiyas_tablo(k: dict) -> pd.DataFrame:
    r = k["rastgele"]
    satir = [["Strateji"] + [k["strateji"][c] for c in ("Islem", "Ort. R", "PF (R)", "Kazanma %")],
             ["Rastgele (ortalama)"] + [r[c].mean() for c in ("Islem", "Ort. R", "PF (R)", "Kazanma %")],
             ["Rastgele (en kotu)", r["Islem"].min(), r["Ort. R"].min(), r["PF (R)"].min(), r["Kazanma %"].min()],
             ["Rastgele (en iyi)", r["Islem"].max(), r["Ort. R"].max(), r["PF (R)"].max(), r["Kazanma %"].max()]]
    return pd.DataFrame(satir, columns=["", "Islem", "Ort. R", "PF (R)", "Kazanma %"])


def kiyas_yorum(k: dict) -> str:
    y = k["yuzdelik"]
    fark = k["strateji"]["Ort. R"] - k["rastgele"]["Ort. R"].mean()
    if y >= 90 and fark > 0.05:
        return f"Strateji rastgele denemelerin %{y:.0f}'inden iyi (+{fark:.2f}R): giris sinyali GERCEK bir avantaj sagliyor olabilir."
    if y >= 70:
        return f"Strateji rastgele denemelerin %{y:.0f}'inden iyi ama fark kucuk ({fark:+.2f}R): zayif/belirsiz avantaj."
    return f"Strateji rastgele denemelerin sadece %{y:.0f}'inden iyi ({fark:+.2f}R): giris sinyalinin AVANTAJI YOK."
