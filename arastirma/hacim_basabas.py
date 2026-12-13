"""Kesisim anindaki hacim sonraki hareketi tahmin ediyor mu? Erken basabas stopu kaybi azaltiyor mu?
Kullanim: python arastirma/hacim_basabas.py [COIN ...]   (varsayilan: veri setinin 15 coini)

Sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01) kullanilir; test yilina dokunulmaz.
Strateji sabit: anlik_giris.py'deki 15m EMA 9/21 kesisimi + EMA 50 trend, botun stop/trailing ayarlari.
Giris: KAPANIS (15m mum kapanisi) ve ANLIK (mum icinde, 1m kapanislarla).

Hacim orani: giristen onceki son 15 dakikanin hacmi / onceki 20 adet 15m mumun ortalama hacmi.
(KAPANIS'ta bu, sinyal mumunun kendi hacmi; ANLIK'ta giris anina kadar bilinen hacim. Gelecek kullanilmaz.)
Gruplar: her giris yonteminde oranin alt/orta/ust ucte biri (esikler ciktida yazilir).

1) Hareket olcumu (butun sinyaller, pozisyon cakismasi yok sayilir): ilk stop (sl_atr*ATR, kirpili) gelmeden once
   fiyatin ulastigi en iyi seviye (MFE, ATR birimi), maliyet / 0.5 / 1 / 2 / 3 ATR'ye ulasma orani, ilk 10 dk MFE.
2) Cikis varyantlari (coin basina tek pozisyon, botun kurallari): basabas tetigi yok / 0.2 / 0.3 / 0.5 / 1 ATR;
   basabas = stop giris+maliyete cekilir, sadece fiyat o seviyenin ustundeyken (bot da boyle bekler).
   Hacme gore iki onceden belirlenmis varyant: dusuk hacimde hizli cikis (0.3 ATR basabas + 1 ATR TP), dusuk
   hacimde hic girmeme. Ayni dakikada once stop bakilir, TP'ye dokunulan dakikada TP fiyatindan cikilir."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.anlik_giris import ISINMA, Ayar, sinyaller  # noqa: E402
from arastirma.veriseti import COINLER, yukle  # noqa: E402

BAS, BIT = "2023-12-01", "2025-12-01"
TETIKLER = [None, 0.2, 0.3, 0.5, 1.0]
SEVIYELER = [("maliyet", None), ("0.5ATR", 0.5), ("1ATR", 1.0), ("2ATR", 2.0), ("3ATR", 3.0)]


def yol(m, s, a: Ayar):
    """Islemin 1m yolu 'iyi yon yukari' uzayinda: (o, h, l, c, giris, P, d, ae, b) ya da yetersizse None."""
    yon, i, g, at_ = s[0], s[1], s[2], s[3]
    W = a.zaman_mum * 15
    b, e = i + 1, i + 1 + W
    if e > len(m["c"]) or not np.isfinite(at_):
        return None
    if yon > 0:
        o, h, l, c, gg = m["o"][b:e], m["h"][b:e], m["l"][b:e], m["c"][b:e], g
    else:
        o, h, l, c, gg = -m["o"][b:e], -m["l"][b:e], -m["h"][b:e], -m["c"][b:e], -g
    P = abs(g)
    d = min(max(a.sl_atr * at_, a.min_sl * P), a.maks_sl * P)
    return o, h, l, c, gg, P, d, d / a.sl_atr, b


def hareket(m, s, a: Ayar):
    """Ilk stop gelmeden onceki en iyi hareket (stopun vurdugu dakika dahil degil: temkinli)."""
    y = yol(m, s, a)
    if y is None:
        return None
    o, h, l, c, gg, P, d, ae, _ = y
    v = np.flatnonzero(l <= gg - d)
    son = v[0] if len(v) else len(h)
    mfe = (h[:son].max() - gg) if son > 0 else 0.0
    ilk10 = (h[:10].max() - gg) / P * 100
    r = {"mfe_atr": mfe / ae, "mfe_pct": mfe / P * 100, "ilk10_pct": ilk10, "stop_oldu": len(v) > 0}
    for ad, k in SEVIYELER:
        hedef = a.maliyet * P if k is None else k * ae
        r[ad] = mfe >= hedef
    return r


def islem(m, s, a: Ayar, tetik, tp_atr=None):
    """Botun cikis kurallari + basabas tetigi + istege bagli TP. Doner (net %, cikis_1m, neden) ya da None."""
    y = yol(m, s, a)
    if y is None:
        return None
    o, h, l, c, gg, P, d, ae, b = y
    be = gg + a.maliyet * P
    trail = round(min(max(a.trail_mesafe * ae / P * 100, 0.1), 5.0), 1) / 100
    eniyi = np.maximum.accumulate(np.concatenate([[gg], h[:-1]]))   # dakika basinda bilinen en iyi fiyat
    sl = np.full(len(h), gg - d)
    if tetik is not None:
        sl = np.where((eniyi >= gg + tetik * ae) & (eniyi > be), be, sl)
    ts = np.where(eniyi >= gg + a.trail_bas * ae, eniyi - trail * np.abs(eniyi), -np.inf)
    stop = np.maximum(sl, ts)
    vs = np.flatnonzero(l <= stop)
    js = vs[0] if len(vs) else len(h)
    jt = len(h)
    if tp_atr is not None:
        vt = np.flatnonzero(h >= gg + tp_atr * ae)
        jt = vt[0] if len(vt) else len(h)
    if js <= jt and js < len(h):                    # ayni dakikada once stop
        j, dolum = js, min(stop[js], o[js])
        neden = "trailing" if ts[j] >= sl[j] else ("basabas" if sl[j] > gg else "stop")
    elif jt < len(h):
        j, dolum, neden = jt, max(gg + tp_atr * ae, o[jt]), "tp"
    else:
        j, dolum, neden = len(c) - 1, c[-1], "zaman"
    return ((dolum - gg) / P - a.maliyet) * 100, b + j, neden


def yurut(sinyal, m, a: Ayar, kural):
    """kural(s) -> (tetik, tp_atr) ya da None (girme). Coin basina ayni anda tek pozisyon."""
    out, serbest = [], -1
    for s in sinyal:
        if s["i"] <= serbest:
            continue
        k = kural(s)
        if k is None:
            continue
        r = islem(m, s["s"], a, *k)
        if r is None:
            continue
        out.append({"net": r[0], "neden": r[2], "grup": s["grup"], "sahte": s["s"][5]})
        serbest = r[1]
    return out


def ozet(t: pd.DataFrame) -> dict:
    if t.empty:
        return {"islem": 0}
    n = t["neden"].value_counts(normalize=True) * 100
    k, z = t[t.net > 0], t[t.net <= 0]
    return {"islem": len(t), "kazanan%": round(len(k) / len(t) * 100, 1),
            "ort_kazanc%": round(k.net.mean(), 3) if len(k) else 0, "ort_kayip%": round(z.net.mean(), 3) if len(z) else 0,
            "islem_basi%": round(t.net.mean(), 3), "toplam%": round(t.net.sum(), 0),
            **{f"{x}%": round(n.get(x, 0), 1) for x in ("stop", "basabas", "trailing", "tp", "zaman")}}


def calistir(coinler=COINLER, a: Ayar = Ayar()):
    olcum = {"KAPANIS": [], "ANLIK": []}
    veri = {}
    for coin in coinler:
        df, m1 = yukle(coin, "15m", BAS, BIT), yukle(coin, "1m", BAS, BIT)
        kap, anl = sinyaller(df, m1, a)
        ort = df["v"].rolling(20).mean().shift(1).to_numpy()
        cs = np.concatenate([[0.0], np.cumsum(m1["v"].to_numpy())])
        m = {k: m1[k].to_numpy() for k in ("o", "h", "l", "c")}
        for ad, liste in (("KAPANIS", kap), ("ANLIK", anl)):
            for s in liste:
                i, k = s[1], s[4]
                if k < ISINMA or not np.isfinite(ort[k]) or ort[k] <= 0:
                    continue
                oran = (cs[i + 1] - cs[i - 14]) / ort[k]
                h = hareket(m, s, a)
                if h is None:
                    continue
                olcum[ad].append({"coin": coin, "i": i, "s": s, "oran": oran, "sahte": s[5], **h})
        veri[coin] = m
        print(f"  {coin}: {len(kap)} kapanis, {len(anl)} anlik sinyal", flush=True)

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    for ad, liste in olcum.items():
        t = pd.DataFrame(liste)
        e1, e2 = np.quantile(t["oran"], [1 / 3, 2 / 3])
        t["grup"] = np.where(t["oran"] <= e1, "dusuk", np.where(t["oran"] <= e2, "orta", "yuksek"))
        for r, g in zip(liste, t["grup"]):
            r["grup"] = g
        print(f"\n================ {ad} ({len(t)} sinyal) | hacim orani esikleri: dusuk <= {e1:.2f} < orta <= {e2:.2f} < yuksek")
        print("--- 1) Ilk stoptan once ulasilan seviye (% sinyal) ve hareket buyuklugu ---")
        satir = []
        gruplar = [("hepsi", t)] + [(g, t[t.grup == g]) for g in ("dusuk", "orta", "yuksek")]
        if ad == "ANLIK":
            gruplar += [("gercek kesisim", t[~t.sahte]), ("sahte kesisim", t[t.sahte])]
        for gad, x in gruplar:
            satir.append({"grup": gad, "sinyal": len(x), **{f"{s}%": round(x[s].mean() * 100, 1) for s, _ in SEVIYELER},
                          "mfe_medyan_ATR": round(x["mfe_atr"].median(), 2), "mfe_medyan%": round(x["mfe_pct"].median(), 2),
                          "ilk10dk_medyan%": round(x["ilk10_pct"].median(), 3)})
        print(pd.DataFrame(satir).to_string(index=False))

        print("--- 2) Cikis varyantlari (coin basina tek pozisyon) ---")
        varyant = {f"basabas {'yok' if tt is None else f'{tt} ATR'}": (lambda s, tt=tt: (tt, None)) for tt in TETIKLER}
        varyant["hacme gore: dusukte 0.3 basabas + 1 ATR TP"] = lambda s: (0.3, 1.0) if s["grup"] == "dusuk" else (1.0, None)
        varyant["hacme gore: dusukte girme"] = lambda s: None if s["grup"] == "dusuk" else (1.0, None)
        tum = {v: [] for v in varyant}
        for coin in coinler:
            sl_ = sorted((r for r in liste if r["coin"] == coin), key=lambda r: r["i"])
            for v, kural in varyant.items():
                tum[v] += yurut(sl_, veri[coin], a, kural)
        satir = []
        for v, l in tum.items():
            x = pd.DataFrame(l)
            satir.append({"varyant": v, **ozet(x)})
            for g in ("dusuk", "orta", "yuksek"):
                satir.append({"varyant": f"   {g} hacim", **ozet(x[x.grup == g])})
        print(pd.DataFrame(satir).to_string(index=False))
    print(f"\nNot: maliyet gidis-donus %{a.maliyet * 100:.2f}; bot ayarlari: stop {a.sl_atr} ATR [%{a.min_sl * 100:.1f}-%{a.maks_sl * 100:.0f}], "
          f"trailing {a.trail_bas}/{a.trail_mesafe} ATR, zaman {a.zaman_mum} mum. Bot varsayilani = 'basabas 1.0 ATR'.")


if __name__ == "__main__":
    calistir([c.upper() for c in sys.argv[1:]] or COINLER)
