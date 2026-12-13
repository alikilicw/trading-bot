"""Destek/direnc bolgesinden giris: fiyat bir seviyeye geldiginde seviyeden donus yonunde girilirse kar olasiligi.
Kullanim: python arastirma/destek_direnc.py [COIN ...]     (varsayilan: veri setinin 15 coini)

Sadece GELISTIRME donemi (2023-12-01 -> 2025-12-01), A = ilk yil, B = ikinci yil; test yilina dokunulmaz.

Seviye: pivot (fraktal) dip/tepe, KURULUMLAR'daki zaman diliminde, iki yaninda k mum. Pivot ancak k mum sonra
belli olur: seviye o mumun KAPANISINDAN itibaren gecerlidir (ileriye bakma yok). Seviyenin rolu o andaki fiyata
gore: fiyat ustundeyse destek (long), altindaysa direnc (short).
Yasam (1m mumlarla):
- Kurulma (arm): fiyat seviyeden rol tarafinda en az UZAK % uzaklasmali (destek: yuksek >= L*(1+UZAK)).
- Dokunma = giris: kurulmus seviyeye fiyat gelir (destek: dusuk < L). Giris LIMIT emirle tam L'den (maker).
  Dokunma sayisi: ilk, ikinci, ...; her dokunmadan sonra yeniden kurulma gerekir.
- Kirilma: 1m kapanis seviyeyi KIRILMA % gecerse rol degisir (destek -> direnc), en fazla MAKS_DONUSUM kez.
- Seviye YAS_GUN gun sonra silinir.
Sonuc: giris L, TP = L*(1 +- T), SL = L*(1 -+ S), UFUK_DK dakika icinde ilk gelen; dokunma dakikasinda SL
seviyesi de goruldiyse SL (o dakikada TP sayilmaz); ayni dakikada ikisi -> SL (temkinli); hicbiri -> sure
sonunda kapanistan cikis.
Kontrol (sahte seviye): her gercek seviye icin, ayni anda, ayni rolde, pivot OLMAYAN rastgele bir gecmis mumun
kapanisi (seviyeden onceki SAHTE_GERI mum icinden). Ayni yasam ve ayni sonuc kurali. Fark = gercek - sahte:
'pivot olmasi'ndan gelen etki. Teorik rastgele: TP-once orani = S/(T+S).
Maliyet (limit_giris): kazanc 2*maker, kayip/zaman maker + taker + kayma (botun varsayilanlari).
Guc: seviyeyle ayni bolgede (+-KUME %) son 90 gunde belli olmus diger pivot sayisi (tepe ve dip birlikte)."""
import os
import sys
from multiprocessing import Pool

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from arastirma.veriseti import COINLER, KOK, tarih_ms, yukle  # noqa: E402
from core.motor import BotAyarlari  # noqa: E402
from core.paper import MAKER  # noqa: E402
from core.veri import TF_MS  # noqa: E402

BAS, ORTA, BIT = "2023-12-01", "2024-12-01", "2025-12-01"
KURULUMLAR = [("1h", 5), ("1h", 12), ("4h", 3), ("4h", 6), ("1d", 3)]   # (zaman dilimi, pivot genisligi k)
YAS_GUN = {"1h": 14, "4h": 30, "1d": 90}
UZAK = 0.01            # kurulma uzakligi (oran)
KIRILMA = 0.01         # 1m kapanis bu kadar gecerse rol degisir
MAKS_DONUSUM = 2
KUME = 0.003           # guc: +-%0.3 icindeki diger pivotlar
SAHTE_GERI = 50        # sahte seviye: son 50 mumdan biri
UFUK_DK = 1440
HEDEFLER = [(0.3, 0.3), (0.5, 0.5), (1.0, 1.0), (2.0, 2.0), (1.0, 0.5), (2.0, 1.0)]   # (TP %, SL %)
ANA = (1.0, 1.0)
PARCA = 2000
DK = 60_000
_V = BotAyarlari.__dataclass_fields__
TAKER = _V["komisyon"].default + _V["kayma"].default
C_KAZANC, C_KAYIP = 2 * MAKER, MAKER + TAKER
CIKTI = os.path.join(KOK, "sonuclar", "destek_direnc")


def pivotlar(df, k):
    """Doner: [(pivot mum indeksi, fiyat, tur +1 tepe / -1 dip)]."""
    h, l = df["h"], df["l"]
    pen = 2 * k + 1
    tepe = (h == h.rolling(pen, center=True).max()).to_numpy()
    dip = (l == l.rolling(pen, center=True).min()).to_numpy()
    out = [(i, h.iat[i], 1) for i in np.flatnonzero(tepe)] + [(i, l.iat[i], -1) for i in np.flatnonzero(dip)]
    return sorted(out)


def ilk(maske):
    """Ilk True'nun indeksi, yoksa -1."""
    i = int(maske.argmax())
    return i if maske[i] else -1


def yasam(L, bas, son, rol, H, Lo, C):
    """Bir seviyenin dokunmalari. bas: gecerli oldugu ilk 1m indeks, son: silinme. rol: +1 destek, -1 direnc.
    Doner: [(dokunma 1m indeksi, rol, dokunma no, donusum sayisi)]."""
    out = []
    i, no, don, kurulu = bas, 1, 0, False
    while i < son:
        h, lo, c = H[i:son], Lo[i:son], C[i:son]
        if kurulu:
            j = ilk(lo < L) if rol > 0 else ilk(h > L)
            if j < 0:
                break
            out.append((i + j, rol, no, don))
            i, kurulu = i + j + 1, False
            no += 1
        else:
            a = ilk(h >= L * (1 + UZAK)) if rol > 0 else ilk(lo <= L * (1 - UZAK))
            k = ilk(c <= L * (1 - KIRILMA)) if rol > 0 else ilk(c >= L * (1 + KIRILMA))
            if a < 0 and k < 0:
                break
            if k >= 0 and (a < 0 or k < a):            # once kirildi: rol degisir (kirilma tarafinda zaten uzak)
                if don >= MAKS_DONUSUM:
                    break
                rol, don, no, kurulu = -rol, don + 1, 1, True
                i += k + 1
            else:
                kurulu = True
                i += a + 1
    return out


def sonuc(H, Lo, C, girisler):
    """girisler: DataFrame (j, L, rol). Her (T, S) icin sonuc kodu (1 TP, -1 SL, 0 zaman) ve getiri (%, brut)."""
    n = len(C)
    gH = sliding_window_view(H[1:], UFUK_DK)        # satir j -> j+1 .. j+UFUK_DK
    gL = sliding_window_view(Lo[1:], UFUK_DK)
    out = {}
    j_all, L_all, r_all = girisler["j"].to_numpy(), girisler["L"].to_numpy(), girisler["rol"].to_numpy()
    for T, S in HEDEFLER:
        kod = np.zeros(len(j_all), np.int8)
        get = np.zeros(len(j_all))
        for p in range(0, len(j_all), PARCA):
            j, L, r = j_all[p:p + PARCA], L_all[p:p + PARCA], r_all[p:p + PARCA]
            hh, ll = gH[j] / L[:, None] - 1, gL[j] / L[:, None] - 1
            lehte = np.where(r[:, None] > 0, hh, -ll) * 100
            aleyh = np.where(r[:, None] > 0, -ll, hh) * 100      # aleyhte hareket (pozitif)
            tp, sl = lehte >= T, aleyh >= S
            itp = np.where(tp.any(1), tp.argmax(1), UFUK_DK + 1)
            isl = np.where(sl.any(1), sl.argmax(1), UFUK_DK + 1)
            ilk_dk = np.where(r > 0, Lo[j] / L - 1 <= -S / 100, H[j] / L - 1 >= S / 100)   # dokunma dakikasinda SL
            k = np.where(ilk_dk | ((isl <= itp) & (isl <= UFUK_DK)), -1, np.where(itp <= UFUK_DK, 1, 0)).astype(np.int8)
            son = C[j + UFUK_DK] / L - 1
            g = np.where(k == 1, T, np.where(k == -1, -S, r * son * 100))
            kod[p:p + PARCA], get[p:p + PARCA] = k, g
        out[(T, S)] = (kod, get)
    return out


def coin_isle(coin):
    m1 = yukle(coin, "1m", BAS, BIT)
    t, H, Lo, C = (m1[s].to_numpy() for s in "thlc")
    n = len(C)
    rng = np.random.default_rng(sum(map(ord, coin)))
    kayitlar = []
    for tf, k in KURULUMLAR:
        df = yukle(coin, tf, BAS, BIT)
        pv = pivotlar(df, k)
        if not pv:
            continue
        pvi = np.array([p[0] for p in pv])
        pvf = np.array([p[1] for p in pv])
        pv_zaman = df["t"].to_numpy()[pvi + k] + TF_MS[tf] if len(pv) else []   # belli olma ani
        pv_set = set(pvi.tolist())
        yas = YAS_GUN[tf] * 1440
        tfc = df["c"].to_numpy()
        for (i, L, tur), z in zip(pv, pv_zaman):
            if i + k >= len(df):
                continue
            bas = int(np.searchsorted(t, z))
            if bas >= n - UFUK_DK - 2:
                continue
            son = min(bas + yas, n - UFUK_DK - 2)
            fiyat = C[bas - 1]
            rol = 1 if fiyat > L else -1
            ayni = (np.abs(pvf / L - 1) <= KUME) & (pv_zaman < z) & (pv_zaman >= z - 90 * 86_400_000)
            guc = int(ayni.sum()) + 1
            for j, r, no, don in yasam(L, bas, son, rol, H, Lo, C):
                kayitlar.append((tf, k, False, guc, j, L, r, no, don, j - bas))
            # sahte seviye: ayni rolde, pivot olmayan rastgele gecmis kapanis
            aday = [b for b in range(max(0, i - SAHTE_GERI), i) if b not in pv_set
                    and ((tfc[b] < fiyat) if rol > 0 else (tfc[b] > fiyat))]
            if aday:
                Ls = tfc[rng.choice(aday)]
                for j, r, no, don in yasam(Ls, bas, son, rol, H, Lo, C):
                    kayitlar.append((tf, k, True, 0, j, Ls, r, no, don, j - bas))
    g = pd.DataFrame(kayitlar, columns=["tf", "k", "sahte", "guc", "j", "L", "rol", "no", "donusum", "yas_dk"])
    g = g[g["j"] + UFUK_DK + 1 < n].reset_index(drop=True)
    s = sonuc(H, Lo, C, g)
    for (T, S), (kod, get) in s.items():
        g[f"k_{T}_{S}"] = kod
        g[f"g_{T}_{S}"] = get
    g["coin"] = coin
    g["donem"] = np.where(t[g["j"]] < tarih_ms(ORTA), "A", "B")
    return g


def ozet(d, T, S):
    """TP-once orani (zamanla bitenler haric), zaman orani, net beklenti (%, maliyet dahil)."""
    kod, get = d[f"k_{T}_{S}"], d[f"g_{T}_{S}"]
    tp, sl = (kod == 1).sum(), (kod == -1).sum()
    maliyet = np.where(kod == 1, C_KAZANC, C_KAYIP) * 100
    return {"n": len(d), "tp_once": 100 * tp / max(tp + sl, 1), "zaman": 100 * (kod == 0).mean(),
            "net": (get - maliyet).mean() if len(d) else np.nan}


def tablo(g, gruplar, T, S, baslik):
    satirlar = []
    for anahtar, d in g.groupby(gruplar, observed=True):
        gercek, sahte = d[~d["sahte"]], d[d["sahte"]]
        if len(gercek) < 50:
            continue
        a, b = ozet(gercek, T, S), ozet(sahte, T, S)
        anahtar = anahtar if isinstance(anahtar, tuple) else (anahtar,)
        satirlar.append(dict(zip(gruplar, anahtar)) | {
            "n": a["n"], "tp_once%": a["tp_once"], "sahte%": b["tp_once"], "fark": a["tp_once"] - b["tp_once"],
            "zaman%": a["zaman"], "net%": a["net"], "sahte_net%": b["net"]})
    df = pd.DataFrame(satirlar)
    print(f"\n== {baslik}  (TP %{T} / SL %{S}, teorik rastgele TP-once %{100 * S / (T + S):.1f}) ==")
    if len(df):
        print(df.to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    return df


def main():
    coinler = [c.upper() for c in sys.argv[1:]] or COINLER
    with Pool(min(len(coinler), 8)) as p:
        g = pd.concat(p.map(coin_isle, coinler), ignore_index=True)
    os.makedirs(CIKTI, exist_ok=True)
    g.to_parquet(os.path.join(CIKTI, "girisler.parquet")) if _parquet() else g.to_csv(
        os.path.join(CIKTI, "girisler.csv.gz"), index=False)
    g["kurulum"] = g["tf"] + "_k" + g["k"].astype(str)
    g["yon"] = np.where(g["rol"] > 0, "long(destek)", "short(direnc)")
    g["dokunma"] = pd.cut(g["no"], [0, 1, 2, 99], labels=["1", "2", "3+"])
    g["guc_k"] = pd.cut(g["guc"], [-1, 0, 1, 2, 999], labels=["sahte", "1", "2", "3+"])
    g["donusmus"] = np.where(g["donusum"] > 0, "evet", "hayir")
    print(f"{len(coinler)} coin, {BAS} -> {BIT}; giris: gercek {(~g['sahte']).sum()}, sahte {g['sahte'].sum()}")
    T, S = ANA
    for T2, S2 in HEDEFLER:
        tablo(g, ["kurulum"], T2, S2, "Kurulum")
    tablo(g, ["kurulum", "donem"], T, S, "Kurulum x donem (A/B tutarliligi)")
    tablo(g, ["kurulum", "yon"], T, S, "Kurulum x yon")
    tablo(g, ["kurulum", "dokunma"], T, S, "Kurulum x dokunma no")
    tablo(g, ["kurulum", "donusmus"], T, S, "Rol degisimi (kirilan destek -> direnc)")
    # guc: sahte seviyelerin gucu yok; karsilastirma icin sahteyi tum kuruluma gore ver
    gr = g[~g["sahte"]]
    sat = []
    for (kr, gk), d in gr.groupby(["kurulum", "guc_k"], observed=True):
        if len(d) >= 50:
            a = ozet(d, T, S)
            sat.append({"kurulum": kr, "guc": gk, "n": a["n"], "tp_once%": a["tp_once"], "net%": a["net"]})
    print(f"\n== Guc (ayni bolgedeki pivot sayisi), TP %{T} / SL %{S} ==")
    print(pd.DataFrame(sat).to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    tablo(g, ["coin"], T, S, "Coin (tum kurulumlar)")


def _parquet():
    try:
        import pyarrow  # noqa: F401
        return True
    except ImportError:
        return False


if __name__ == "__main__":
    main()
