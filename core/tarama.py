"""Parametre tarama: bir ya da iki parametreyi bir aralikta dener, sonucu isi haritasi olarak raporlar.
Asiri uyuma (ezber) karsi uc onlem:
1) Coklu deneme duzeltmesi: N kombinasyon denendiyse 'anlamli' sayilmak icin gereken |t| buyur.
2) Plato kontrolu: tek iyi hucre degil, komsulariyla birlikte iyi olan bolge aranir.
3) Sadece egitim donemi kullanilir (varsayilan). Secilen ayar test doneminde ayrica dogrulanmalidir.
Olcutler:
  sinyal   : sinyalden `ufuk` mum sonraki yonlu getirinin, rastgele bir andaki getiriden farki (%). Hizli.
             Sadece giris sinyalini etkileyen (bota ozel) parametreler icin anlamlidir.
  backtest : tam backtest, islem basina ortalama R (sabit risk, gunluk limit yok). Yavas, her parametre."""
import html as _html
import math
import os
from dataclasses import replace
from statistics import NormalDist

import numpy as np
import pandas as pd

from .backtest import calistir, donem_araligi
from .parametre import ORTAK_ALANLAR, _tip_adi
from .rapor import CSS, ayar_html, ayar_metni
from .veri import acik_borsa, evren, ms_tarih, mumlar

MAKS_DEGER = 25


def parametre_bilgisi(paket, ad: str) -> dict:
    """Doner: tip (int/float), min, max, ozel mi. Sayisal olmayan parametre taranamaz."""
    if ad in paket.PARAMETRELER:
        p = paket.PARAMETRELER[ad]
        if p.tip not in ("int", "float"):
            raise ValueError(f"{ad} sayisal degil, taranamaz")
        return {"tip": p.tip, "min": p.min, "max": p.max, "ozel": True}
    if ad in ORTAK_ALANLAR and _tip_adi(ad) in ("int", "float", "float_bos"):
        m = ORTAK_ALANLAR[ad]
        return {"tip": "int" if _tip_adi(ad) == "int" else "float", "min": m["min"], "max": m["max"], "ozel": False}
    raise ValueError(f"'{ad}' taranabilir bir parametre degil")


def taranabilirler(paket) -> list:
    out = [k for k, p in paket.PARAMETRELER.items() if p.tip in ("int", "float")]
    out += [k for k in ORTAK_ALANLAR if _tip_adi(k) in ("int", "float")]
    return out


def deger_listesi(mn: float, mx: float, adim: float, tamsayi: bool) -> list:
    if adim <= 0 or mx < mn:
        raise ValueError("aralik gecersiz (adim > 0 ve max >= min olmali)")
    n = int(math.floor((mx - mn) / adim + 1e-9)) + 1
    if n > MAKS_DEGER:
        raise ValueError(f"cok fazla deger ({n}); en fazla {MAKS_DEGER}: adimi buyut")
    v = [round(mn + i * adim, 10) for i in range(n)]
    return sorted(set(int(round(x)) for x in v)) if tamsayi else v


def _sinyal_olc(paket, veri, kos_bas, kos_son, ufuk):
    a = paket.AYARLAR
    rets, yonler, baz = [], [], []
    for _, df, ust in veri:
        sig = paket.sinyaller(df, ust, a)
        t, o, c = df["t"].to_numpy(), df["o"].to_numpy(), df["c"].to_numpy()
        b = (t >= kos_bas) & (t <= kos_son) & (np.arange(len(df)) + ufuk < len(df))
        ret = (np.roll(c, -ufuk) / np.roll(o, -1) - 1) * 100
        baz.append(ret[b])
        L = sig["long"].to_numpy(dtype=bool) & b
        S = sig["short"].to_numpy(dtype=bool) & b
        rets += [ret[L], -ret[S]]
        yonler += [np.ones(int(L.sum())), -np.ones(int(S.sum()))]
    r = np.concatenate(rets) if rets else np.array([])
    if len(r) < 10:
        return {"n": int(len(r)), "deger": float("nan"), "t": float("nan"), "isabet": float("nan")}
    y, bz = np.concatenate(yonler), np.concatenate(baz)
    pay = (y == 1).mean()
    baz_ort = pay * bz.mean() - (1 - pay) * bz.mean()
    fark = r.mean() - baz_ort
    sd = r.std() or 1e-9
    return {"n": int(len(r)), "deger": float(fark), "t": float(fark / (sd / math.sqrt(len(r)))),
            "isabet": float((r > 0).mean() * 100)}


def _backtest_olc(paket, donem, bas, son, ex):
    paket.AYARLAR = replace(paket.AYARLAR, sabit_risk=10.0, baslangic_bakiye=1e12, gunluk_zarar_limiti=1e9)
    isl = calistir(paket, donem, bas, son, ex=ex, log=lambda *a: None)["islemler"]
    if isl.empty or len(isl) < 10:
        return {"n": int(len(isl)), "deger": float("nan"), "t": float("nan"), "pf": float("nan"), "isabet": float("nan")}
    r = isl["r"].astype(float)
    sd = r.std() or 1e-9
    neg = -r[r < 0].sum()
    return {"n": int(len(r)), "deger": float(r.mean()), "t": float(r.mean() / (sd / math.sqrt(len(r)))),
            "pf": float(r[r > 0].sum() / neg) if neg else float("inf"), "isabet": float((r > 0).mean() * 100)}


def _komsu_ort(izgara: np.ndarray) -> np.ndarray:
    out = np.full(izgara.shape, np.nan)
    ny, nx = izgara.shape
    for i in range(ny):
        for j in range(nx):
            blok = izgara[max(0, i - 1):i + 2, max(0, j - 1):j + 2]
            if np.isfinite(blok).any():
                out[i, j] = np.nanmean(blok)
    return out


def tara(paket, x: str, x_vals: list, y: str = None, y_vals: list = None, olcut: str = "sinyal", ufuk: int = 12,
         donem: str = "egitim", bas: str = None, son: str = None, ex=None, log=print) -> dict:
    ex = ex or acik_borsa()
    a = paket.AYARLAR
    kos_bas, kos_son, *_ = donem_araligi(a, donem, bas, son)
    for ad in [x] + ([y] if y else []):
        bilgi = parametre_bilgisi(paket, ad)
        if olcut == "sinyal" and not bilgi["ozel"]:
            raise ValueError(f"'{ad}' ortak bir ayar; giris sinyalini etkilemez. Bunun icin olcut 'backtest' secilmeli.")
    veri = []
    if olcut == "sinyal":
        log("Veri hazirlaniyor...")
        for s in evren(ex, a.coinler, a.ad):
            df = mumlar(ex, s, a.zaman_dilimi, kos_bas - 700 * a.tf_ms, kos_son, sessiz=True)
            if len(df) >= 300:
                veri.append((s, df, mumlar(ex, s, a.ust_zaman_dilimi, kos_bas - 600 * a.ust_tf_ms, kos_son, sessiz=True)))
    ys = y_vals if y else [None]
    N = len(x_vals) * len(ys)
    log(f"{N} kombinasyon deneniyor ({olcut}{f', {ufuk} mum' if olcut == 'sinyal' else ''})...")
    satirlar, k = [], 0
    for yv in ys:
        for xv in x_vals:
            k += 1
            deg = {x: xv, **({y: yv} if y else {})}
            pk = paket.kopya(deg)
            olc = _sinyal_olc(pk, veri, kos_bas, kos_son, ufuk) if olcut == "sinyal" else _backtest_olc(pk, donem, bas, son, ex)
            log(f"  [{k}/{N}] {', '.join(f'{kk}={vv}' for kk, vv in deg.items())} -> "
                f"{'fark %' if olcut == 'sinyal' else 'ort R'} {olc['deger']:+.4f}  (n={olc['n']}, t={olc['t']:.2f})")
            satirlar.append({**deg, **olc})
    tablo = pd.DataFrame(satirlar)
    izgara = np.array([[tablo[(tablo[x] == xv) & ((tablo[y] == yv) if y else True)]["deger"].iloc[0]
                        for xv in x_vals] for yv in ys], dtype=float)
    komsu = _komsu_ort(izgara)
    tablo["komsu_ort"] = [komsu[ys.index(r[y]) if y else 0, x_vals.index(r[x])] for _, r in tablo.iterrows()]
    t_krit = NormalDist().inv_cdf(1 - 0.025 / max(N, 1))
    maliyet = 2 * (a.komisyon + a.kayma) * 100
    return {"paket": paket, "x": x, "x_vals": x_vals, "y": y, "y_vals": y_vals or [], "olcut": olcut, "ufuk": ufuk,
            "donem": donem, "kos_bas": kos_bas, "kos_son": kos_son, "tablo": tablo, "izgara": izgara, "komsu": komsu,
            "t_krit": t_krit, "maliyet": maliyet, "N": N, "mevcut": {k: paket.AYARLAR.p.get(k, getattr(paket.AYARLAR, k, None))
                                                                      for k in [x] + ([y] if y else [])}}


def yorum(so: dict) -> list:
    t = so["tablo"].dropna(subset=["deger"])
    if t.empty:
        return ["Hicbir kombinasyonda yeterli sinyal/islem yok (en az 10 gerekli)."]
    sinyal = so["olcut"] == "sinyal"
    esik = so["maliyet"] if sinyal else 0.0
    birim = "%" if sinyal else "R"
    en_iyi = t.loc[t["deger"].idxmax()]
    saglam = t.loc[t["komsu_ort"].idxmax()]
    anlamli = t[(t["t"] >= so["t_krit"]) & (t["deger"] > esik)]
    out = [f"{so['N']} kombinasyon denendi. Sans eseri olmamasi icin |t| >= {so['t_krit']:.2f} gerekli "
           f"(tek deneme olsaydi 1.96 yeterdi)."]
    ad = lambda r: ", ".join(f"{k}={r[k]}" for k in [so["x"]] + ([so["y"]] if so["y"] else []))
    out.append(f"En iyi hucre: {ad(en_iyi)} -> {en_iyi['deger']:+.4f}{birim} (t={en_iyi['t']:.2f}, n={int(en_iyi['n'])}).")
    out.append(f"En saglam bolge (komsularla birlikte en iyi): {ad(saglam)} -> komsu ortalamasi "
               f"{saglam['komsu_ort']:+.4f}{birim}.")
    if en_iyi["deger"] > 0 and en_iyi["komsu_ort"] < en_iyi["deger"] * 0.4:
        out.append("UYARI: en iyi hucre IZOLE bir tepe; komsulari belirgin sekilde kotu. Buyuk ihtimalle sans.")
    if sinyal:
        out.append(f"Islem maliyeti (gidis-donus) %{so['maliyet']:.2f}: fark bunun ustunde olmali.")
    if anlamli.empty:
        out.append("SONUC: Duzeltmeden sonra hem anlamli hem de " +
                   ("maliyeti asan" if sinyal else "pozitif") + " hicbir kombinasyon yok. Bu parametrelerle avantaj bulunamadi.")
    else:
        out.append(f"SONUC: {len(anlamli)} kombinasyon anlamli ve {'maliyeti asiyor' if sinyal else 'pozitif'}. "
                   "Komsulari da iyiyse, secilen ayari TEST doneminde bir kez dogrula.")
    return out


def _renk(v, enbuyuk):
    if not np.isfinite(v):
        return "transparent"
    g = min(abs(v) / enbuyuk, 1.0) if enbuyuk > 0 else 0
    return f"rgba(43,147,72,{0.12 + 0.6 * g:.2f})" if v > 0 else f"rgba(224,49,49,{0.12 + 0.6 * g:.2f})"


def html(so: dict, yol: str):
    t, x, y = so["tablo"], so["x"], so["y"]
    sinyal = so["olcut"] == "sinyal"
    izg = so["izgara"]
    enbuyuk = float(np.nanmax(np.abs(izg))) if np.isfinite(izg).any() else 1.0
    tt = t.dropna(subset=["deger"])
    en_iyi = tt.loc[tt["deger"].idxmax()] if len(tt) else None
    saglam = tt.loc[tt["komsu_ort"].idxmax()] if len(tt) else None
    esik = so["maliyet"] if sinyal else 0.0
    ys = so["y_vals"] if y else [None]
    h = ["<table class='isi'><thead><tr><th>" + (_html.escape(f"{y} \\ {x}") if y else _html.escape(x)) + "</th>"]
    h += [f"<th>{v}</th>" for v in so["x_vals"]] + ["</tr></thead><tbody>"]
    for yv in ys:
        h.append(f"<tr><th>{'' if yv is None else yv}</th>")
        for xv in so["x_vals"]:
            r = t[(t[x] == xv) & ((t[y] == yv) if y else True)].iloc[0]
            v = r["deger"]
            isaret = ""
            if en_iyi is not None and r[x] == en_iyi[x] and (not y or r[y] == en_iyi[y]):
                isaret += "&#9733;"
            if saglam is not None and r[x] == saglam[x] and (not y or r[y] == saglam[y]):
                isaret += "&#9670;"
            guclu = np.isfinite(v) and r["t"] >= so["t_krit"] and v > esik
            mevcut = all(so["mevcut"].get(k) == r[k] for k in so["mevcut"])
            sinif = " class='guclu'" if guclu else (" class='mevcut'" if mevcut else "")
            deger = "-" if not np.isfinite(v) else f"{v:+.3f}{'%' if sinyal else 'R'}"
            h.append(f"<td{sinif} style='background:{_renk(v, enbuyuk)}' title='n={int(r['n'])}, t={r['t']:.2f}'>"
                     f"<b>{deger}</b> {isaret}<br><small>n={int(r['n'])} t={r['t']:.1f}</small></td>")
        h.append("</tr>")
    h.append("</tbody></table>")
    p = so["paket"]
    baslik = (f"Parametre tarama: {p.ad} | {x}" + (f" x {y}" if y else "") +
              f" | {'sinyal analizi, ' + str(so['ufuk']) + ' mum' if sinyal else 'backtest (ort. R)'} | "
              f"{so['donem']} {ms_tarih(so['kos_bas'], False)} -> {ms_tarih(so['kos_son'], False)}")
    ek_css = (".isi td,.isi th{text-align:center;min-width:64px}.isi td small{color:var(--mut)}"
              ".isi td.guclu{outline:2px solid #2b9348;outline-offset:-2px}"
              ".isi td.mevcut{outline:2px dashed var(--mut);outline-offset:-2px}")
    aciklama = ("<p class='bos'>Hucre: " + ("sinyal yonundeki getirinin rastgele ana gore farki" if sinyal else
                                            "islem basina ortalama R (sabit risk)") +
                ". &#9733; en iyi hucre, &#9670; en saglam bolge (komsularla birlikte), yesil cerceve: duzeltilmis "
                "esikte anlamli ve " + ("maliyeti asan" if sinyal else "pozitif") +
                ", kesikli cerceve: botun su anki ayari.</p>")
    with open(yol, "w", encoding="utf-8") as f:
        f.write(f"<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><title>Parametre tarama</title>"
                f"<style>{CSS}{ek_css}</style></head><body><h1>{_html.escape(baslik)}</h1>{aciklama}{''.join(h)}"
                "<h3>Yorum</h3><ul>" + "".join(f"<li>{_html.escape(s)}</li>" for s in yorum(so)) + "</ul>"
                + ayar_html({"ayar": p.AYARLAR}).replace("Kullanilan ayarlar", "Botun temel ayarlari (taranan parametreler haric)")
                + "</body></html>")


def kaydet(so: dict, klasor: str):
    os.makedirs(klasor, exist_ok=True)
    so["tablo"].to_csv(os.path.join(klasor, "tarama.csv"), sep=";", index=False, encoding="utf-8-sig")
    with open(os.path.join(klasor, "ozet.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(yorum(so)) + "\n\n--- Botun temel ayarlari (JSON) ---\n" + ayar_metni({"ayar": so["paket"].AYARLAR}))
    yol = os.path.join(klasor, "rapor.html")
    html(so, yol)
    return yol
