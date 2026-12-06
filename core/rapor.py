"""Istatistikler, piyasa durumuna gore kirilimlar, konsol ozeti, CSV kayitlari ve HTML rapor.
Backtest, paper ve demo ayni islem formatini kullandigi icin hepsi bu modulle raporlanir."""
import html as _html
import json
import math
import os

import numpy as np
import pandas as pd

from .veri import ms_tarih

AYIRAC = ";"


# ======================= hesaplar =======================
def _pf(net: pd.Series) -> float:
    kaz, kay = net[net > 0].sum(), net[net <= 0].sum()
    return float("inf") if kay == 0 and kaz > 0 else (kaz / -kay if kay < 0 else 0.0)


def _kayip_serisi(net: pd.Series) -> int:
    en, simdi = 0, 0
    for x in net:
        simdi = simdi + 1 if x <= 0 else 0
        en = max(en, simdi)
    return en


def ozet(isl: pd.DataFrame, egri: pd.DataFrame, bas_bakiye: float, bas_t: int, son_t: int, kilitli=None) -> dict:
    gun = max((son_t - bas_t) / 86_400_000, 1e-9)
    dd = dd_usdt = 0.0
    if egri is not None and len(egri):
        v = egri["v"].to_numpy(dtype=float)
        tepe = np.maximum.accumulate(v)
        dd = float(np.max((tepe - v) / tepe) * 100)
        dd_usdt = float(np.max(tepe - v))
    n = len(isl)
    o = {"Islem sayisi": n}
    if n == 0:
        o.update({"Net K/Z (USDT)": 0.0, "Getiri %": 0.0, "Maks. dusus %": dd})
        return o
    net = isl["net"].astype(float)
    kaz, kay = net[net > 0], net[net <= 0]
    o.update({
        "Net K/Z (USDT)": net.sum(),
        "Getiri %": net.sum() / bas_bakiye * 100,
        "Maks. dusus %": dd,
        "Maks. dusus (USDT)": dd_usdt,
        "Kazanma %": len(kaz) / n * 100,
        "Profit factor": _pf(net),
        "Beklenen R": isl["r"].astype(float).mean(),
        "Ort. kazanc": kaz.mean() if len(kaz) else 0.0,
        "Ort. kayip": kay.mean() if len(kay) else 0.0,
        "En uzun kayip serisi": _kayip_serisi(net),
        "Komisyon": isl["komisyon"].astype(float).sum(),
        "Funding": isl["funding"].astype(float).sum(),
        "Gunluk islem": n / gun,
        "Ort. sure (saat)": isl["sure_saat"].astype(float).mean(),
        "LONG / SHORT": f"{(isl['yon'] == 'LONG').sum()} / {(isl['yon'] == 'SHORT').sum()}",
    })
    if kilitli is not None:
        o["Limit dolan gun"] = kilitli
    return o


def kirilim(isl: pd.DataFrame, kolonlar) -> pd.DataFrame:
    if isl is None or isl.empty:
        return pd.DataFrame()
    kol = [kolonlar] if isinstance(kolonlar, str) else list(kolonlar)
    satir = []
    for anahtar, g in isl.groupby(kol, sort=True):
        net = g["net"].astype(float)
        anahtar = anahtar if isinstance(anahtar, tuple) else (anahtar,)
        satir.append(list(anahtar) + [len(g), (net > 0).mean() * 100, _pf(net), net.sum(), g["r"].astype(float).mean()])
    return pd.DataFrame(satir, columns=kol + ["Islem", "Kazanma %", "Profit F.", "Net", "Ort. R"])


def rejim_payi(rejim_df: pd.DataFrame, bas: int, son: int) -> dict:
    if rejim_df is None or rejim_df.empty:
        return {}
    r = rejim_df[(rejim_df["k"] >= bas) & (rejim_df["k"] <= son)]["rejim"]
    return (r.value_counts(normalize=True) * 100).to_dict() if len(r) else {}


def parcalar(sonuc: dict) -> list:
    """'ikisi' donemi icin egitim ve testi ayri ayri raporlar. Doner: [(etiket, islemler, egri, bas_bakiye, bas, son)]."""
    isl, egri, ayar = sonuc["islemler"], sonuc["egri"], sonuc["ayar"]
    if sonuc["donem"] != "ikisi":
        return [(sonuc["donem"], isl, egri, ayar.baslangic_bakiye, sonuc["kos_bas"], sonuc["kos_son"])]
    bol = sonuc["bol"]
    e1, e2 = egri[egri["t"] <= bol], egri[egri["t"] >= bol]
    bas2 = float(e1["v"].iloc[-1]) if len(e1) else ayar.baslangic_bakiye
    if not getattr(ayar, "bilesik", False):
        # bilesik degilse test donemi de baslangic bakiyesiyle basliyormus gibi olculur (karsilastirilabilir)
        e2 = e2.assign(v=e2["v"] - bas2 + ayar.baslangic_bakiye)
        bas2 = ayar.baslangic_bakiye
    sec = (lambda d: isl[isl["donem"] == d]) if len(isl) else (lambda d: isl)
    return [("egitim", sec("egitim"), e1, ayar.baslangic_bakiye, sonuc["kos_bas"], bol),
            ("test", sec("test"), e2, bas2, bol, sonuc["kos_son"])]


# ======================= bicimlendirme =======================
def _f(v, ondalik=2):
    if isinstance(v, str):
        return v
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    if isinstance(v, float) and math.isinf(v):
        return "inf"
    if isinstance(v, (int, np.integer)):
        return str(int(v))
    return f"{v:,.{ondalik}f}"


def _tablo_metin(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "  (islem yok)"
    satirlar = [[str(c) for c in df.columns]] + [[_f(x) for x in r] for r in df.itertuples(index=False)]
    gen = [max(len(s[i]) for s in satirlar) for i in range(len(df.columns))]
    return "\n".join("  " + "  ".join(s[i].rjust(gen[i]) if i else s[i].ljust(gen[i]) for i in range(len(s)))
                     for s in satirlar)


def metin(sonuc: dict) -> str:
    ayar = sonuc["ayar"]
    out = [f"\n############ {ayar.ad.upper()} ({ayar.zaman_dilimi}) ############"]
    for etiket, isl, egri, bas_bak, b, s in parcalar(sonuc):
        o = ozet(isl, egri, bas_bak, b, s, sonuc.get("kilitli_gun") if sonuc["donem"] != "ikisi" else None)
        out.append(f"\n--- {etiket.upper()}: {ms_tarih(b, False)} -> {ms_tarih(s, False)} ---")
        out += [f"  {k:<22} {_f(v)}" for k, v in o.items()]
        if len(isl):
            pay = rejim_payi(sonuc.get("rejim_df"), b, s)
            kr = kirilim(isl, "rejim")
            if len(kr) and pay:
                kr["Piyasa %"] = kr["rejim"].map(pay).fillna(0.0)
            out += ["\n  Piyasa durumuna gore:", _tablo_metin(kr)]
            out += ["\n  Piyasa durumu x yon:", _tablo_metin(kirilim(isl, ["rejim", "yon"]))]
            out += ["\n  Oynakliga gore:", _tablo_metin(kirilim(isl, "oynaklik"))]
            out += ["\n  Cikis nedenine gore:", _tablo_metin(kirilim(isl, "neden"))]
    return "\n".join(out)


def karsilastirma(sonuclar: list) -> pd.DataFrame:
    satir = []
    for so in sonuclar:
        for etiket, isl, egri, bas_bak, b, s in parcalar(so):
            o = ozet(isl, egri, bas_bak, b, s)
            satir.append([so["ayar"].ad, etiket, o.get("Islem sayisi", 0), o.get("Getiri %", 0.0),
                          o.get("Maks. dusus %", 0.0), o.get("Profit factor", 0.0), o.get("Kazanma %", 0.0),
                          o.get("Beklenen R", 0.0), o.get("Komisyon", 0.0)])
    return pd.DataFrame(satir, columns=["Bot", "Donem", "Islem", "Getiri %", "Maks. dusus %", "Profit F.",
                                        "Kazanma %", "Ort. R", "Komisyon"])


def karsilastirma_metin(sonuclar: list) -> str:
    return "\n============ KARSILASTIRMA ============\n" + _tablo_metin(karsilastirma(sonuclar))


# ======================= kayit =======================
def ayar_sozlugu(sonuc: dict) -> dict:
    if sonuc.get("ayar_json"):
        return sonuc["ayar_json"]
    from .parametre import ayar_json
    return ayar_json(sonuc["ayar"])


def ayar_metni(sonuc: dict) -> str:
    return json.dumps(ayar_sozlugu(sonuc), ensure_ascii=False, indent=1, default=str)


def ayar_html(sonuc: dict) -> str:
    return ("<details class='ayarlar'><summary>Kullanilan ayarlar (JSON) - panelde Botlar > JSON'a yapistirilabilir</summary>"
            f"<pre>{_html.escape(ayar_metni(sonuc))}</pre></details>")


def kaydet(sonuc: dict, klasor: str, metin_ozet: str):
    os.makedirs(klasor, exist_ok=True)
    with open(os.path.join(klasor, "ayarlar.json"), "w", encoding="utf-8") as f:
        f.write(ayar_metni(sonuc))
    metin_ozet += "\n\n--- Kullanilan ayarlar (JSON) ---\n" + ayar_metni(sonuc)
    if len(sonuc["islemler"]):
        sonuc["islemler"].to_csv(os.path.join(klasor, "islemler.csv"), sep=AYIRAC, index=False, encoding="utf-8-sig")
    eg = sonuc["egri"].copy()
    eg.insert(0, "zaman", eg["t"].map(ms_tarih))
    eg.rename(columns={"v": "ozvarlik"}).to_csv(os.path.join(klasor, "bakiye.csv"), sep=AYIRAC, index=False,
                                                 encoding="utf-8-sig")
    with open(os.path.join(klasor, "ozet.txt"), "w", encoding="utf-8") as f:
        f.write(metin_ozet)


# ======================= HTML =======================
RENK = {"YUKSELIS": "rgba(34,160,90,0.13)", "DUSUS": "rgba(215,60,60,0.13)", "YATAY": "rgba(140,140,140,0.10)"}
CIZGI = ["#2f7ef7", "#e8590c", "#2b9348", "#9c36b5", "#c92a2a"]


def _bantlar(rejim_df, b, s):
    if rejim_df is None or rejim_df.empty:
        return []
    r = rejim_df[(rejim_df["k"] >= b) & (rejim_df["k"] <= s)]
    out, bas, onceki = [], None, None
    for k, e in zip(r["k"].to_numpy(), r["rejim"].to_numpy()):
        if e != onceki:
            if onceki is not None:
                out.append((bas, int(k), onceki))
            bas, onceki = int(k), e
    if onceki is not None:
        out.append((bas, s, onceki))
    return out


def _svg(seriler, bantlar=(), w=960, h=260, yuzde=False, alan=False, bolme=None):
    """seriler: [(ad, t_dizisi, v_dizisi, renk)] -> SVG cizgi grafigi (harici kutuphane yok)."""
    seriler = [x for x in seriler if len(x[1])]
    if not seriler:
        return "<p class='bos'>Veri yok</p>"
    pl, pr, pt, pb = 64, 12, 12, 26
    t0 = min(float(x[1][0]) for x in seriler)
    t1 = max(float(x[1][-1]) for x in seriler)
    vs = np.concatenate([np.asarray(x[2], float) for x in seriler])
    v0, v1 = float(np.nanmin(vs)), float(np.nanmax(vs))
    if alan:
        v1 = max(v1, 0.0)
    if v1 - v0 < 1e-9:
        v0, v1 = v0 - 1, v1 + 1
    pad = (v1 - v0) * 0.06
    v0, v1 = v0 - (0 if alan else pad), v1 + pad
    t1 = t1 if t1 > t0 else t0 + 1
    X = lambda t: pl + (t - t0) / (t1 - t0) * (w - pl - pr)
    Y = lambda v: pt + (v1 - v) / (v1 - v0) * (h - pt - pb)
    p = [f'<svg viewBox="0 0 {w} {h}" class="grafik" xmlns="http://www.w3.org/2000/svg">']
    for a, b, e in bantlar:
        a, b = max(a, t0), min(b, t1)
        if b > a:
            p.append(f'<rect x="{X(a):.1f}" y="{pt}" width="{X(b) - X(a):.1f}" height="{h - pt - pb}" '
                     f'fill="{RENK.get(e, "transparent")}"/>')
    for i in range(5):
        v = v0 + (v1 - v0) * i / 4
        y = Y(v)
        p.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y:.1f}" y2="{y:.1f}" class="izgara"/>')
        p.append(f'<text x="{pl - 6}" y="{y + 4:.1f}" text-anchor="end" class="eksen">'
                 f'{v:,.1f}{"%" if yuzde else ""}</text>')
    for i in range(5):
        t = t0 + (t1 - t0) * i / 4
        p.append(f'<text x="{X(t):.1f}" y="{h - 8}" text-anchor="middle" class="eksen">{ms_tarih(t, False)}</text>')
    if bolme and t0 < bolme < t1:
        p.append(f'<line x1="{X(bolme):.1f}" x2="{X(bolme):.1f}" y1="{pt}" y2="{h - pb}" class="bolme"/>'
                 f'<text x="{X(bolme) + 4:.1f}" y="{pt + 12}" class="eksen">test</text>')
    for ad, ts, vs_, renk in seriler:
        n = len(ts)
        adim = max(1, n // 1500)
        noktalar = " ".join(f"{X(float(t)):.1f},{Y(float(v)):.1f}" for t, v in zip(ts[::adim], vs_[::adim]))
        if alan:
            p.append(f'<polygon points="{X(float(ts[0])):.1f},{Y(0):.1f} {noktalar} {X(float(ts[-1])):.1f},{Y(0):.1f}" '
                     f'fill="{renk}" fill-opacity="0.25" stroke="{renk}" stroke-width="1"/>')
        else:
            p.append(f'<polyline points="{noktalar}" fill="none" stroke="{renk}" stroke-width="1.6"/>')
    p.append("</svg>")
    return "".join(p)


def _tablo_html(df: pd.DataFrame, renkli=("Net", "Getiri %", "Ort. R")) -> str:
    if df is None or df.empty:
        return "<p class='bos'>Islem yok</p>"
    h = ["<table><thead><tr>"] + [f"<th>{_html.escape(str(c))}</th>" for c in df.columns] + ["</tr></thead><tbody>"]
    for r in df.itertuples(index=False):
        h.append("<tr>")
        for c, v in zip(df.columns, r):
            sinif = ""
            if c in renkli and isinstance(v, (int, float, np.number)) and not isinstance(v, bool):
                sinif = " class='poz'" if v > 0 else (" class='neg'" if v < 0 else "")
            h.append(f"<td{sinif}>{_html.escape(_f(v))}</td>")
        h.append("</tr>")
    return "".join(h) + "</tbody></table>"


def _ozet_html(sonuc) -> str:
    sutun = []
    for etiket, isl, egri, bas_bak, b, s in parcalar(sonuc):
        o = ozet(isl, egri, bas_bak, b, s, sonuc.get("kilitli_gun") if sonuc["donem"] != "ikisi" else None)
        sutun.append((f"{etiket.upper()}<br><small>{ms_tarih(b, False)} &rarr; {ms_tarih(s, False)}</small>", o))
    anahtar = list(dict.fromkeys(k for _, o in sutun for k in o))
    h = ["<table class='ozet'><thead><tr><th></th>"] + [f"<th>{b}</th>" for b, _ in sutun] + ["</tr></thead><tbody>"]
    for k in anahtar:
        h.append(f"<tr><td>{k}</td>")
        for _, o in sutun:
            v = o.get(k, "-")
            sinif = ""
            if k in ("Net K/Z (USDT)", "Getiri %", "Beklenen R") and isinstance(v, (int, float)):
                sinif = " class='poz'" if v > 0 else (" class='neg'" if v < 0 else "")
            h.append(f"<td{sinif}>{_f(v)}</td>")
        h.append("</tr>")
    return "".join(h) + "</tbody></table>"


def _bot_html(sonuc, renk) -> str:
    ayar, isl, egri = sonuc["ayar"], sonuc["islemler"], sonuc["egri"]
    b, s = sonuc["kos_bas"], sonuc["kos_son"]
    bant = _bantlar(sonuc.get("rejim_df"), b, s)
    bolme = sonuc["bol"] if sonuc["donem"] == "ikisi" else None
    h = [f"<section><h2>{_html.escape(ayar.ad)} <small>{ayar.zaman_dilimi} &middot; {sonuc['donem']}</small></h2>",
         _ozet_html(sonuc), "<h3>Bakiye</h3>",
         _svg([(ayar.ad, egri["t"].to_numpy(), egri["v"].to_numpy(), renk)], bant, bolme=bolme)]
    if len(egri):
        v = egri["v"].to_numpy(dtype=float)
        dd = -(np.maximum.accumulate(v) - v) / np.maximum.accumulate(v) * 100
        h += ["<h3>Dusus (zirveden uzaklik)</h3>",
              _svg([("dusus", egri["t"].to_numpy(), dd, "#d6336c")], bant, h=150, yuzde=True, alan=True, bolme=bolme)]
    if len(isl):
        pay = rejim_payi(sonuc.get("rejim_df"), b, s)
        kr = kirilim(isl, "rejim")
        if len(kr) and pay:
            kr["Piyasa %"] = kr["rejim"].map(pay).fillna(0.0)
        h += ["<div class='izgara2'>",
              "<div><h3>Piyasa durumuna gore</h3>", _tablo_html(kr), "</div>",
              "<div><h3>Piyasa durumu x yon</h3>", _tablo_html(kirilim(isl, ["rejim", "yon"])), "</div>",
              "<div><h3>Oynakliga gore</h3>", _tablo_html(kirilim(isl, "oynaklik")), "</div>",
              "<div><h3>Cikis nedenine gore</h3>", _tablo_html(kirilim(isl, "neden")), "</div>",
              "</div>"]
        if sonuc["donem"] == "ikisi":
            h += ["<h3>Donem x piyasa durumu</h3>", _tablo_html(kirilim(isl, ["donem", "rejim"]))]
        ay = isl.assign(ay=isl["giris_zamani"].str[:7])
        coin = kirilim(isl, "sembol").sort_values("Net", ascending=False)
        h += ["<div class='izgara2'>",
              "<div><h3>Aylara gore</h3>", _tablo_html(kirilim(ay, "ay")), "</div>",
              "<div><h3>Coinlere gore</h3>", _tablo_html(coin), "</div>", "</div>"]
    h.append(ayar_html(sonuc))
    h.append("</section>")
    return "".join(h)


CSS = """
:root{--bg:#fff;--fg:#1d2330;--mut:#6b7280;--cizgi:#e5e7eb;--kart:#f8fafc}
@media(prefers-color-scheme:dark){:root{--bg:#111418;--fg:#e6e8eb;--mut:#9aa3ae;--cizgi:#2a2f36;--kart:#171b21}}
body{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;max-width:1040px;margin:24px auto;padding:0 16px}
h1{font-size:22px}h2{font-size:18px;margin-top:40px;border-bottom:1px solid var(--cizgi);padding-bottom:6px}
h2 small,h1 small{color:var(--mut);font-weight:400;font-size:13px}h3{font-size:14px;margin:20px 0 6px;color:var(--mut)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:13px}
th,td{padding:5px 8px;border-bottom:1px solid var(--cizgi);text-align:right}th:first-child,td:first-child{text-align:left}
th{color:var(--mut);font-weight:600}.poz{color:#2b9348}.neg{color:#e03131}
.ozet{max-width:620px}.grafik{width:100%;height:auto;background:var(--kart);border-radius:8px}
.izgara{stroke:var(--cizgi);stroke-width:1}.eksen{fill:var(--mut);font-size:11px}
.bolme{stroke:var(--mut);stroke-dasharray:4 4}.izgara2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.lejant span{display:inline-block;margin-right:14px;font-size:12px;color:var(--mut)}
.lejant i{display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:4px;vertical-align:-2px}
.bos{color:var(--mut)}
.ayarlar{margin-top:24px}.ayarlar summary{cursor:pointer;color:var(--mut)}
.ayarlar pre{background:var(--kart);border:1px solid var(--cizgi);border-radius:8px;padding:12px;font-size:12px;overflow:auto;max-height:420px}
@media(max-width:720px){.izgara2{grid-template-columns:1fr}}
"""


def html_rapor(sonuclar: list, yol: str, baslik: str):
    lejant = ("<div class='lejant'><span><i style='background:rgba(34,160,90,.35)'></i>Yukselis</span>"
              "<span><i style='background:rgba(215,60,60,.35)'></i>Dusus</span>"
              "<span><i style='background:rgba(140,140,140,.3)'></i>Yatay</span>"
              "<span>(arka plan: BTC 4s piyasa durumu)</span></div>")
    h = ["<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'>",
         "<meta name='viewport' content='width=device-width,initial-scale=1'>",
         f"<title>{_html.escape(baslik)}</title><style>{CSS}</style></head><body>",
         f"<h1>{_html.escape(baslik)}</h1>", lejant]
    if len(sonuclar) > 1:
        h += ["<h2>Karsilastirma</h2>", _tablo_html(karsilastirma(sonuclar))]
        normal = [(so["ayar"].ad, so["egri"]["t"].to_numpy(),
                   so["egri"]["v"].to_numpy() / so["ayar"].baslangic_bakiye * 100 - 100, CIZGI[i % len(CIZGI)])
                  for i, so in enumerate(sonuclar)]
        h += ["<h3>Getiri % (hepsi ayni grafikte)</h3>", _svg(normal, yuzde=True),
              "<div class='lejant'>" + "".join(f"<span><i style='background:{r}'></i>{a}</span>" for a, _, _, r in normal)
              + "</div>"]
    for i, so in enumerate(sonuclar):
        h.append(_bot_html(so, CIZGI[i % len(CIZGI)]))
    h.append("<p class='bos' style='margin-top:40px'>Gecmis sonuclar gelecegi garanti etmez. "
             "Komisyon, tahmini kayma ve funding dahildir.</p></body></html>")
    with open(yol, "w", encoding="utf-8") as f:
        f.write("".join(h))


# ======================= paper / demo kayitlarindan rapor =======================
def klasorden_sonuclar(klasor: str, ayarlar: dict) -> list:
    """sonuclar/<paper|demo>_.../<bot>/ altindaki islemler.csv ve bakiye.csv dosyalarindan rapor verisi."""
    sonuclar = []
    for ad in sorted(os.listdir(klasor)):
        alt = os.path.join(klasor, ad)
        if not os.path.isdir(alt):
            continue
        yol_i, yol_b = os.path.join(alt, "islemler.csv"), os.path.join(alt, "bakiye.csv")
        isl = pd.read_csv(yol_i, sep=AYIRAC, encoding="utf-8-sig") if os.path.exists(yol_i) else pd.DataFrame()
        egri = (pd.read_csv(yol_b, sep=AYIRAC, encoding="utf-8-sig")[["t", "ozvarlik"]].rename(columns={"ozvarlik": "v"})
                if os.path.exists(yol_b) else pd.DataFrame(columns=["t", "v"]))
        meta = {}
        if os.path.exists(os.path.join(alt, "meta.json")):
            with open(os.path.join(alt, "meta.json"), encoding="utf-8") as f:
                meta = json.load(f)
        ayar = ayarlar.get(ad)
        if ayar is None or (isl.empty and egri.empty):
            continue
        b = int(meta.get("baslangic_t", egri["t"].min() if len(egri) else 0))
        s = int(egri["t"].max()) if len(egri) else b + 1
        aj = None
        if meta.get("ayarlar"):
            from .parametre import ORTAK_ALANLAR
            m = meta["ayarlar"]
            aj = {"bot": ad, "ortak": {k: m.get(k) for k in ORTAK_ALANLAR if k in m}, "ozel": m.get("p") or {}}
        sonuclar.append({"ayar": ayar, "donem": meta.get("mod", "canli"), "islemler": isl, "egri": egri,
                         "kos_bas": b, "kos_son": max(s, b + 1), "bol": b, "kilitli_gun": None, "rejim_df": None,
                         "ayar_json": aj})
    return sonuclar
