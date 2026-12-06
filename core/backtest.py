"""Backtest: botu gecmis veride, canli modla AYNI kurallarla calistirir.
- Sinyal mum kapanisinda hesaplanir, giris bir sonraki mumun acilisinda yapilir (gelecege bakmak yok).
- Komisyon, kayma ve gercek gecmis funding odemeleri hesaba katilir.
- Egitim / test ayrimi: donemin ilk %70'i egitim, kalani test."""
import numpy as np
import pandas as pd

from .gostergeler import atr
from .motor import SimHesap
from .strateji import btc_rejim, oynaklik_etiketi, rejim_hizala
from .veri import GUN_MS, TF_MS, acik_borsa, evren, fundingler, ms_tarih, mumlar, tarih_ms

BTC = "BTC/USDT:USDT"


def donem_araligi(ayar, donem: str = "egitim", bas: str = None, son: str = None):
    """Doner: (calisma_bas, calisma_son, donem_bas, bolme_ani, donem_son) ms cinsinden."""
    b = tarih_ms(bas or ayar.backtest_baslangic)
    s = tarih_ms(son or ayar.backtest_bitis) + GUN_MS - 1        # bitis gunu dahil
    bol = b + int((s - b) * ayar.egitim_orani)
    bol = bol // ayar.tf_ms * ayar.tf_ms
    if donem == "egitim":
        return b, bol - 1, b, bol, s
    if donem == "test":
        return bol, s, b, bol, s
    return b, s, b, bol, s


def _hazirla(bot, ayar, df, ust, fnd, rejim_df, kos_bas, kos_son):
    """Bir coinin verisini dongu icin hazirlar: sinyaller, ATR, etiketler, funding. Hepsi 1 mum kaydirilir:
    mum i'nin kapanisindaki bilgi, mum i+1'in acilisinda kullanilir."""
    tf = ayar.tf_ms
    sig = bot.sinyaller(df, ust, ayar)
    atr_s = atr(df, ayar.atr_periyot)
    kapanis = df["t"].to_numpy(dtype="int64") + tf
    ft, fo = fnd["t"].to_numpy(dtype="int64"), fnd["oran"].to_numpy(dtype=float)
    if len(ft):
        i_son = np.searchsorted(ft, kapanis, side="right") - 1           # kapanista bilinen son funding
        fr = np.where(i_son >= 0, fo[i_son.clip(0)], np.nan)
        acilis = df["t"].to_numpy(dtype="int64")
        odeme = (i_son >= 0) & (ft[i_son.clip(0)] > acilis)              # bu mumun icinde odeme var mi
        fund = np.where(odeme, fo[i_son.clip(0)], np.nan)
    else:
        fr = np.full(len(df), np.nan)
        fund = np.full(len(df), np.nan)
    tablo = pd.DataFrame({
        "t": df["t"].to_numpy(dtype="int64"),
        "o": df["o"].to_numpy(), "h": df["h"].to_numpy(), "l": df["l"].to_numpy(), "c": df["c"].to_numpy(),
        "long": pd.Series(sig["long"].to_numpy(dtype=bool)).shift(1, fill_value=False).to_numpy(),
        "short": pd.Series(sig["short"].to_numpy(dtype=bool)).shift(1, fill_value=False).to_numpy(),
        "atr": atr_s.shift(1).to_numpy(),
        "rejim": pd.Series(rejim_hizala(kapanis, rejim_df)).shift(1).to_numpy(),
        "oyn": pd.Series(oynaklik_etiketi(df, atr_s)).shift(1).to_numpy(),
        "fr": pd.Series(fr).shift(1).to_numpy(),
        "fund": fund,
    })
    return tablo[(tablo["t"] >= kos_bas) & (tablo["t"] <= kos_son)].reset_index(drop=True)


def calistir(bot, donem: str = "egitim", bas: str = None, son: str = None, ex=None, log=print) -> dict:
    ayar = bot.AYARLAR
    ex = ex or acik_borsa()
    kos_bas, kos_son, d_bas, bol, d_son = donem_araligi(ayar, donem, bas, son)
    tf, utf = ayar.tf_ms, ayar.ust_tf_ms
    log(f"\n=== {ayar.ad} | {donem.upper()} | {ms_tarih(kos_bas, False)} -> {ms_tarih(kos_son, False)} | "
        f"{ayar.zaman_dilimi} ===")

    semboller = evren(ex, ayar.coinler, ayar.ad)
    log(f"Veri hazirlaniyor ({len(semboller)} coin)...")
    btc4h = mumlar(ex, BTC, "4h", kos_bas - 120 * TF_MS["4h"], kos_son, sessiz=True)
    rejim_df = btc_rejim(btc4h)

    veri = {}
    for s in semboller:
        df = mumlar(ex, s, ayar.zaman_dilimi, kos_bas - 700 * tf, kos_son)
        if len(df) < 300:
            log(f"  atlandi (yetersiz veri): {s}")
            continue
        ust = mumlar(ex, s, ayar.ust_zaman_dilimi, kos_bas - 600 * utf, kos_son, sessiz=True)
        fnd = fundingler(ex, s, kos_bas - GUN_MS, kos_son)
        tablo = _hazirla(bot, ayar, df, ust, fnd, rejim_df, kos_bas, kos_son)
        if len(tablo):
            veri[s] = tablo
    if not veri:
        raise RuntimeError("Hic veri yok: tarihleri ve coin listesini kontrol et")

    # ortak zaman ekseni ve hizalanmis diziler
    zaman = np.unique(np.concatenate([v["t"].to_numpy() for v in veri.values()]))
    A = {}
    adaylar = {}                        # mum indeksi -> [(sembol, yon)]
    for s, v in veri.items():
        r = v.set_index("t").reindex(zaman)
        A[s] = {k: r[k].to_numpy() for k in ("o", "h", "l", "c", "atr", "fr", "fund", "rejim", "oyn")}
        lg = r["long"].fillna(False).to_numpy(dtype=bool)
        sh = r["short"].fillna(False).to_numpy(dtype=bool)
        for i in np.nonzero(lg | sh)[0]:
            adaylar.setdefault(int(i), []).append((s, 1 if lg[i] else -1))
    sira = {s: k for k, s in enumerate(semboller)}    # ayni anda sinyal gelirse hacmi yuksek coin once
    for i in adaylar:
        adaylar[i].sort(key=lambda x: sira.get(x[0], 999))

    hesap = SimHesap(ayar)
    esik = ayar.funding_esik / 100 if ayar.funding_esik is not None else None
    son_c, egri = {}, []
    ornek = max(1, len(zaman) // 4000)
    log(f"Simulasyon: {len(zaman)} mum x {len(veri)} coin ...")
    for i, t in enumerate(zaman):
        t = int(t)
        hesap.gun_kontrol(t)
        # 1) girisler: onceki mumun kapanisindaki sinyal, bu mumun acilisinda
        for s, yon in adaylar.get(i, ()):
            a = A[s]
            o = a["o"][i]
            if not np.isfinite(o):
                continue
            if esik is not None and np.isfinite(a["fr"][i]):
                if (yon == 1 and a["fr"][i] > esik) or (yon == -1 and a["fr"][i] < -esik):
                    continue
            if not hesap.giris_mumkun(s, yon, t)[0]:
                continue
            hesap.ac(s, yon, float(o), float(a["atr"][i]), t,
                     {"rejim": a["rejim"][i] if isinstance(a["rejim"][i], str) else "BILINMIYOR",
                      "oynaklik": a["oyn"][i] if isinstance(a["oyn"][i], str) else "BILINMIYOR",
                      "donem": "egitim" if t < bol else "test"})
        # 2) acik pozisyonlar: bu mumun fiyat hareketi
        for s in list(hesap.pozlar):
            a = A[s]
            o = a["o"][i]
            if not np.isfinite(o):
                continue
            c = float(a["c"][i])
            hesap.mum_isle(s, float(o), float(a["h"][i]), float(a["l"][i]), c, t + tf)
            if s in hesap.pozlar and np.isfinite(a["fund"][i]):
                hesap.funding_uygula(s, float(a["fund"][i]), c)
            son_c[s] = c
        if i % ornek == 0 or i == len(zaman) - 1:
            egri.append((t + tf, hesap.ozvarlik(son_c)))

    bitis_t = int(zaman[-1]) + tf
    for s in list(hesap.pozlar):
        hesap.kapat(s, son_c.get(s, hesap.pozlar[s].giris), bitis_t, "DONEM SONU")
    egri.append((bitis_t, hesap.bakiye))

    islemler = pd.DataFrame(hesap.islemler)
    log(f"Bitti: {len(islemler)} islem, son bakiye {hesap.bakiye:.2f} USDT")
    return {
        "ayar": ayar, "donem": donem, "islemler": islemler,
        "egri": pd.DataFrame(egri, columns=["t", "v"]),
        "kos_bas": kos_bas, "kos_son": bitis_t, "bol": bol, "d_bas": d_bas, "d_son": d_son,
        "kilitli_gun": len(hesap.kilitli_gunler), "rejim_df": rejim_df, "semboller": list(veri),
    }
