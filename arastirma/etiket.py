"""Hareket etiketleme: her 15m mumun KAPANISINDA girilseydi ne olurdu?
Yol 1 dakikalik mumlarla izlenir (ayni 15m mum icinde stop mu once, hedef mi once sorusu boylece cozulur).
Kurallar (long icin; short aynasi):
- Giris: mum kapanis fiyati. Maliyet: gidis-donus 2 * (komisyon + kayma), net getiriden dusulur.
- Stop: giris - sl_atr * ATR(14), mesafe [min_sl, maks_sl] araliginda.
- Hedef (TP): giris + hedef.
- Breakeven: fiyat giris + be_tetik'e ulasinca stop girisin maliyet kadar ustune (net ~0) tasinir.
  Tetiklendigi dakikadan SONRAKI dakikalarda gecerli olur.
- Zaman stopu: `pencere` mum (15m) icinde sonuc yoksa son dakikanin kapanisindan cikilir.
- Ayni 1m mumda hem stop hem hedef varsa STOP sayilir (temkinli)."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from core.gostergeler import atr

TP, SL, BE, ZAMAN = 1, -1, 0, 2          # sonuc kodlari
SONUC_AD = {TP: "hedef", SL: "stop", BE: "basabas", ZAMAN: "zaman"}


@dataclass
class EtiketAyar:
    hedef: float = 0.013          # +%1.3 fiyat hareketi (net ~%1.16)
    sl_atr: float = 1.5
    min_sl: float = 0.005
    maks_sl: float = 0.025
    be_tetik: float = 0.0065      # hedefin yarisi; None = breakeven yok
    pencere: int = 24             # 15m mum (6 saat)
    komisyon: float = 0.0005
    kayma: float = 0.0002

    @property
    def maliyet(self):
        return 2 * (self.komisyon + self.kayma)


def yon_etiketi(df: pd.DataFrame, m1: pd.DataFrame, esik: float = 0.013, pencere: int = 24) -> np.ndarray:
    """Stopsuz, saf yon sorusu: mum kapanisindan sonra `pencere` mum icinde once +esik mi, -esik mi geldi?
    +1 yukari once, -1 asagi once, 0 hicbiri, 9 ayni dakikada ikisi (belirsiz), -9 veri yok."""
    c = df["c"].to_numpy()
    giris_t = df["t"].to_numpy() + 900_000
    t1, h1, l1 = (m1[k].to_numpy() for k in ("t", "h", "l"))
    bas = np.searchsorted(t1, giris_t)
    W = pencere * 15
    out = np.full(len(df), -9, dtype=np.int8)
    for i in range(len(df)):
        b = bas[i]
        if b + W > len(t1) or t1[b] != giris_t[i]:
            continue
        u = np.flatnonzero(h1[b:b + W] >= c[i] * (1 + esik))
        d = np.flatnonzero(l1[b:b + W] <= c[i] * (1 - esik))
        fu, fd = (u[0] if len(u) else W), (d[0] if len(d) else W)
        out[i] = 0 if fu == fd == W else 9 if fu == fd else (1 if fu < fd else -1)
    return out


def etiketle(df: pd.DataFrame, m1: pd.DataFrame, ea: EtiketAyar, yon: int) -> pd.DataFrame:
    """df: 15m mumlar, m1: 1m mumlar. yon: +1 long, -1 short.
    Doner (df.index ile): sonuc, net (%), cikis_t (ms), sure_dk, mfe (%), mae (%), sl_mesafe (%)."""
    n = len(df)
    c = df["c"].to_numpy()
    giris_t = df["t"].to_numpy() + 900_000
    a = atr(df, 14).to_numpy()
    t1, h1, l1, c1 = (m1[k].to_numpy() for k in ("t", "h", "l", "c"))
    bas = np.searchsorted(t1, giris_t)                 # girisin ilk dakikasi
    W = ea.pencere * 15
    mal = ea.maliyet

    sonuc = np.full(n, -9, dtype=np.int8)
    net = np.full(n, np.nan)
    cikis_t = np.zeros(n, dtype=np.int64)
    sure = np.full(n, np.nan)
    mfe = np.full(n, np.nan)
    mae = np.full(n, np.nan)
    sl_m = np.clip(ea.sl_atr * a / c, ea.min_sl, ea.maks_sl)

    for i in range(n):
        b = bas[i]
        if np.isnan(a[i]) or b + W > len(t1) or t1[b] != giris_t[i]:
            continue                                   # veri eksik / pencere tamamlanmamis
        g = c[i]
        if yon > 0:
            iyi, kotu = h1[b:b + W] / g - 1, 1 - l1[b:b + W] / g
        else:
            iyi, kotu = 1 - l1[b:b + W] / g, h1[b:b + W] / g - 1
        d = sl_m[i]
        sl_j = np.flatnonzero(kotu >= d)
        tp_j = np.flatnonzero(iyi >= ea.hedef)
        f_sl = sl_j[0] if len(sl_j) else W
        f_tp = tp_j[0] if len(tp_j) else W
        f_be = W
        if ea.be_tetik:
            tr_j = np.flatnonzero(iyi[:min(f_sl, f_tp)] >= ea.be_tetik)
            if len(tr_j):
                k = tr_j[0]
                if k < f_tp:                            # tetik hedeften once (ayni dakika ise hedef zaten oldu)
                    be_j = np.flatnonzero(kotu[k + 1:] >= -mal)
                    f_be = k + 1 + be_j[0] if len(be_j) else W
        j = min(f_sl, f_tp, f_be)
        if j == W:
            s, j = ZAMAN, W - 1
            r = yon * (c1[b + j] / g - 1) - mal
        elif j == f_sl:
            s, r = SL, -d - mal
        elif j == f_be and f_be <= f_tp:
            s, r = BE, 0.0
        else:
            s, r = TP, ea.hedef - mal
        sonuc[i], net[i] = s, r * 100
        cikis_t[i] = t1[b + j]
        sure[i] = j + 1
        mfe[i] = iyi[:j + 1].max() * 100
        mae[i] = kotu[:j + 1].max() * 100

    return pd.DataFrame({"sonuc": sonuc, "net": net, "cikis_t": cikis_t, "sure_dk": sure,
                         "mfe": mfe, "mae": mae, "sl_mesafe": sl_m * 100}, index=df.index)
