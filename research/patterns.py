#!/usr/bin/env python3
"""全てのパターンを、客観的な定義にして、一括で測る。1時間足のデータ(fetch_hourly.py)を使う。

  python patterns.py definitions    # 全パターンの定義を表示(PATTERNS.mdと同じ内容)
  python patterns.py explore        # 探索期間(2021〜2023年)で、全パターン×時間足×上位足の組み合わせ×決済×向きを一括で測る(1時間足のデータ。8銘柄)
  python patterns.py explore --base m1 --symbols XAGUSD,EURUSD
                                    # 1分足のデータで、5分足・15分足を含めて測る(1分足がそろっている銘柄のみ)

共通のルール:
  - 節目 = 波動の38.2%の定義(現在のレッグの値幅に対して38.2%を超えて逆行したら確定)で確定した高値・安値。確定した時点より後の足でしか使わない。
  - シグナルは、足の終値の確定時点で判定し、次の足の始値で約定する(買いはask、売りはbid)。
  - 決済 = 逆ブレイク = 損切り(同じ理由)。買いは、直前に確定した安値を割ったとき、売りは、直前に確定した高値を超えたとき。
    抜けの判定は、ヒゲ(少しでも)と実体(終値)の2通り。
  - 向き: 元の向きと、逆向き(売買の向きだけを反転。エントリーと決済のタイミングは同じ)の両方を測る。
  - 上位足の条件(複数の時間足の複合): 上位足の「現在の1波の向き」(上昇/下降)が、売買の向きと一致するときだけエントリーする。
    条件は、なし / 上位足1つずつ / 1つ上から順に重ねたもの(全て一致)。
    1時間足のデータ: 1時間足は {なし, 4時間足, 日足, 4時間足・日足}、4時間足は {なし, 日足}。
    1分足のデータ(--base m1): 5分足は {なし, 15分, 1時間, 4時間, 日足, 15分・1時間, 15分・1時間・4時間, 15分・1時間・4時間・日足}、
    15分足は {なし, 1時間, 4時間, 日足, 1時間・4時間, 1時間・4時間・日足}。1分足は、取引のない時間の足(値動きなし・出来高0)を除く。
  - 収益: 1日・1か月・1年の複利。8銘柄に等配分(毎日配分を戻す)、レバレッジなし。
  - 比較用: 各足の向きをランダムにしたデータでも同じ測定を行い、実データの結果が、偶然の範囲かを見る。
"""
import argparse
import csv
import os
import sqlite3
import sys

import numpy as np

import breakout as B
import env
import research as R
import trend as T

TFS_BY_BASE = {"h1": (60, 240, 1440), "m1": (5, 15, 60, 240, 1440)}
TFS = TFS_BY_BASE["h1"]


def filters_for(tfs):
    """上位足の条件: なし / 上位足1つずつ / 1つ上から順に重ねたもの(例: 15分→15分・1時間→15分・1時間・4時間…)"""
    out = {}
    for tf in tfs:
        hi = [h for h in tfs if h > tf]
        out[tf] = [()] + [(h,) for h in hi] + [tuple(hi[:k]) for k in range(2, len(hi) + 1)]
    return out


FILTERS = filters_for(TFS)
EXITS = ("ヒゲ", "実体")
EPS = (0.25, 0.5, 1.0)          # 近さの目盛り(ATR14の倍率。全て並べる)
ROUND_STEP = {"XAGUSD": 5.0, "XAUUSD": 100.0, "USDJPY": 1.0, "EURJPY": 1.0, "GBPJPY": 1.0, "AUDJPY": 1.0,
              "EURUSD": 0.01, "GBPUSD": 0.01}
NP = 6


# ---------- 部品 ----------
def prev(x):
    y = np.empty(len(x), dtype=float)
    y[0] = np.nan
    y[1:] = x[:-1]
    return y


def bl(x):
    return np.asarray(x, dtype=bool)


def sma(x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        cs = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def ema(x, n):
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    a = 2.0 / (n + 1)
    v = float(np.mean(x[:n]))
    out[n - 1] = v
    for i in range(n, len(x)):
        v += a * (x[i] - v)
        out[i] = v
    return out


def rolling_std(x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        x0 = x - x[0]          # 先頭の値で中心化(未来の値を使わない)
        c1 = np.cumsum(np.insert(x0, 0, 0.0))
        c2 = np.cumsum(np.insert(x0 * x0, 0, 0.0))
        m = (c1[n:] - c1[:-n]) / n
        out[n - 1:] = np.sqrt(np.maximum((c2[n:] - c2[:-n]) / n - m * m, 0.0))
    return out


def atr_sma(h, l, c, n=14):
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    out = np.full(len(h), np.nan)
    if len(h) >= n:
        cs = np.cumsum(np.insert(tr, 0, 0.0))
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def cross_up(x, y):
    with np.errstate(invalid="ignore"):
        return bl((prev(x) <= prev(y)) & (x > y))


def cross_dn(x, y):
    with np.errstate(invalid="ignore"):
        return bl((prev(x) >= prev(y)) & (x < y))


def pivot_state(h, l, ratio=B.RATIO):
    """各足の判定に使える状態(その足より前の足までに確定した節目だけ。未来の情報は使わない)。
    pv/pi: 直近6個の節目の価格・極値の足の位置(古い→新しい) / pk: 最新の節目の種類(+1高値,-1安値)
    hv/hi, lv/li: 直近3個の高値・安値の価格と位置 / sm,sx: 最新の節目の確定後の最安値・最高値
    ld,ls,le: 現在のレッグの向き・始点・これまでの極値 / newp: 前の足で節目が確定したか"""
    n = len(h)
    pv = np.full((n, NP), np.nan)
    pi = np.full((n, NP), -1, dtype=np.int64)
    pk = np.zeros(n, dtype=np.int8)
    hv = np.full((n, 3), np.nan)
    hi = np.full((n, 3), -1, dtype=np.int64)
    lv = np.full((n, 3), np.nan)
    li = np.full((n, 3), -1, dtype=np.int64)
    sm = np.full(n, np.nan)
    sx = np.full(n, np.nan)
    ld = np.zeros(n, dtype=np.int8)
    ls = np.full(n, np.nan)
    le = np.full(n, np.nan)
    newp = np.zeros(n, dtype=bool)
    P, PI, K, HV, HI, LV, LI = [], [], [], [], [], [], []
    d, start, ext, ext_i = 1, l[0], h[0], 0
    smin, smax, conf = np.nan, np.nan, False
    for i in range(n):
        m = len(P)
        if m:
            pv[i, NP - m:] = P
            pi[i, NP - m:] = PI
            pk[i] = K[-1]
            sm[i], sx[i] = smin, smax
        if HV:
            hv[i, 3 - len(HV):] = HV
            hi[i, 3 - len(HI):] = HI
        if LV:
            lv[i, 3 - len(LV):] = LV
            li[i, 3 - len(LI):] = LI
        ld[i], ls[i], le[i], newp[i] = d, start, ext, conf
        conf = False
        if i == 0:
            continue
        if m:
            smin, smax = min(smin, l[i]), max(smax, h[i])
        if d == 1:
            if h[i] > ext:
                ext, ext_i = h[i], i
            if l[i] <= ext - ratio * (ext - start):
                P.append(ext), PI.append(ext_i), K.append(1), HV.append(ext), HI.append(ext_i)
                d, start, ext, ext_i, conf, smin, smax = -1, ext, l[i], i, True, l[i], h[i]
        else:
            if l[i] < ext:
                ext, ext_i = l[i], i
            if h[i] >= ext + ratio * (start - ext):
                P.append(ext), PI.append(ext_i), K.append(-1), LV.append(ext), LI.append(ext_i)
                d, start, ext, ext_i, conf, smin, smax = 1, ext, h[i], i, True, l[i], h[i]
        for q in (P, PI, K):
            del q[:-NP]
        for q in (HV, HI, LV, LI):
            del q[:-3]
    return {"pv": pv, "pi": pi, "pk": pk, "hv": hv, "hi": hi, "lv": lv, "li": li, "sm": sm, "sx": sx,
            "ld": ld, "ls": ls, "le": le, "newp": newp}


class Ctx:
    """1銘柄・1つの時間足の、シグナル判定に使う配列"""

    def __init__(self, bars, symbol, tf):
        self.b, self.sym, self.tf = bars, symbol, tf
        self.o, self.h, self.l, self.c = bars["bo"], bars["bh"], bars["bl"], bars["bc"]
        self.ts = bars["ts"]
        self.n = len(self.c)
        self.atr = atr_sma(self.h, self.l, self.c)
        self.S = pivot_state(self.h, self.l)
        self.hp, self.lp = B.zigzag_levels(self.h, self.l)
        self.brk = B.break_variants(self.h, self.l, self.c, self.hp, self.lp)
        self.i = np.arange(self.n, dtype=float)


def line_at(v, idx, x):
    """2点(価格v[...,0],v[...,1]、位置idx[...,0],idx[...,1])を通る直線の、位置xでの値"""
    with np.errstate(invalid="ignore", divide="ignore"):
        return v[:, 0] + (v[:, 1] - v[:, 0]) / (idx[:, 1] - idx[:, 0]) * (x - idx[:, 0])


# ---------- シグナルの定義(名前, 分類, 定義文, 関数) ----------
SIGNALS = []


def sig(name, family, text):
    def deco(fn):
        SIGNALS.append((name, family, text, fn))
        return fn
    return deco


def add_ma():
    for kind, fn in (("SMA", sma), ("EMA", ema)):
        for n in (20, 50, 200):
            def cross(cx, fn=fn, n=n):
                m = fn(cx.c, n)
                return cross_up(cx.c, m), cross_dn(cx.c, m)

            def touch(cx, fn=fn, n=n):
                m = fn(cx.c, n)
                with np.errstate(invalid="ignore"):
                    return bl((cx.l <= m) & (cx.c > m)), bl((cx.h >= m) & (cx.c < m))
            SIGNALS.append((f"{kind}{n}ブレイク", "トレンド", f"終値が{kind}{n}を上抜けたら買い、下抜けたら売り", cross))
            SIGNALS.append((f"{kind}{n}タッチ反発", "トレンド", f"安値が{kind}{n}以下で、終値が{kind}{n}より上なら買い。高値が{kind}{n}以上で、終値が下なら売り", touch))


add_ma()


def add_bb():
    for k in (1, 2, 3):
        def f(cx, k=k):
            m, sd = sma(cx.c, 20), rolling_std(cx.c, 20)
            return cross_up(cx.c, m + k * sd), cross_dn(cx.c, m - k * sd)
        SIGNALS.append((f"BB{k}σブレイク", "ボリンジャーバンド", f"20本の移動平均±{k}σ。終値が+{k}σを上抜けたら買い、-{k}σを下抜けたら売り", f))


add_bb()


@sig("包み足", "プライスアクション", "陽線が直前の陰線の実体を包んだら買い、陰線が直前の陽線の実体を包んだら売り")
def f_engulf(cx):
    o, c = cx.o, cx.c
    po, pc = prev(o), prev(c)
    with np.errstate(invalid="ignore"):
        return (bl((c > o) & (po > pc) & (o <= pc) & (c >= po)), bl((c < o) & (po < pc) & (o >= pc) & (c <= po)))


@sig("ピンバー", "プライスアクション", "下ヒゲが実体の2倍以上かつ値幅の60%以上なら買い、上ヒゲが同じ条件なら売り")
def f_pin(cx):
    o, h, l, c = cx.o, cx.h, cx.l, cx.c
    body, rng = np.abs(c - o), h - l
    up, lo = h - np.maximum(o, c), np.minimum(o, c) - l
    return bl((rng > 0) & (lo >= 2 * body) & (lo >= 0.6 * rng)), bl((rng > 0) & (up >= 2 * body) & (up >= 0.6 * rng))


@sig("インサイドバー", "プライスアクション", "直前の足が、その前の足の高値・安値の内側に収まる(インサイドバー)とき、終値が親足の高値を超えたら買い、安値を割ったら売り")
def f_inside(cx):
    h, l, c = cx.h, cx.l, cx.c
    ph, pl = prev(h), prev(l)
    pph, ppl = prev(ph), prev(pl)
    with np.errstate(invalid="ignore"):
        inside = (ph < pph) & (pl > ppl)
        return bl(inside & (c > pph)), bl(inside & (c < ppl))


@sig("アウトサイドバー", "プライスアクション", "高値も安値も直前の足を超えた足の終値が、直前の高値より上なら買い、安値より下なら売り")
def f_outside(cx):
    h, l, c = cx.h, cx.l, cx.c
    ph, pl = prev(h), prev(l)
    with np.errstate(invalid="ignore"):
        o = (h > ph) & (l < pl)
        return bl(o & (c > ph)), bl(o & (c < pl))


@sig("ラウンドナンバー", "サポレジ", "終値がラウンドナンバー(銀5ドル、金100ドル、円クロス1円、ドルストレート0.01)を上に跨いだら買い、下に跨いだら売り")
def f_round(cx):
    s = ROUND_STEP[cx.sym]
    f = np.floor(cx.c / s)
    pf = prev(f)
    with np.errstate(invalid="ignore"):
        return bl(f > pf), bl(f < pf)


@sig("ギャップ", "サポレジ", "休場(6時間以上かつ足の1.5倍以上)明けの始値が、直前の終値から0.05%以上上なら買い、下なら売り")
def f_gap(cx):
    dts = np.r_[0.0, np.diff(cx.ts).astype(float)]
    closed = dts >= max(6 * 3600, 1.5 * cx.tf * 60)
    g = (cx.o - prev(cx.c)) / prev(cx.c)
    with np.errstate(invalid="ignore"):
        return bl(closed & (g >= 0.0005)), bl(closed & (g <= -0.0005))


def add_break():
    for k, nm in (("実体", "実体"), ("維持1", "維持1")):
        def f(cx, k=k):
            return cx.brk[k]
        SIGNALS.append((f"高値安値ブレイク{nm}", "トレンド", f"直前に確定した高値を上に(安値を下に)、{'終値で' if k == '実体' else '終値で抜け、次の足の終値も基準の外側にとどまったら'}抜けたら買い(売り)", f))


add_break()


def add_fib():
    for r in (0.236, 0.382, 0.5, 0.618, 0.786):
        def f(cx, r=r):
            S = cx.S
            d, st, ex = S["ld"], S["ls"], S["le"]
            A = np.abs(ex - st)
            lvl_up = ex - r * (ex - st)       # 上昇レッグの高値から、r戻した水準
            lvl_dn = ex + r * (st - ex)       # 下降レッグの安値から、r戻した水準
            with np.errstate(invalid="ignore"):
                longs = (d == 1) & (A > 0) & (cx.l <= lvl_up) & (cx.c > lvl_up) & (lvl_up > st)
                shorts = (d == -1) & (A > 0) & (cx.h >= lvl_dn) & (cx.c < lvl_dn) & (lvl_dn < st)
            return bl(longs), bl(shorts)
        SIGNALS.append((f"フィボナッチ{r * 100:.1f}%反発", "フィボナッチ",
                        f"現在のレッグ(上昇なら、直前に確定した安値からの上昇)の値幅の{r * 100:.1f}%戻した水準に、安値が届き、終値がその上で引けたら買い。下降レッグは逆で売り", f))


add_fib()


@sig("トレンドライン反発", "トレンドライン", "直前に確定した2つの安値を通る上昇線(2つの高値を通る下降線)に、安値(高値)が届き、終値がその上(下)で引けたら、買い(売り)")
def f_tl_bounce(cx):
    S = cx.S
    sup = line_at(S["lv"][:, 1:], S["li"][:, 1:], cx.i)
    res = line_at(S["hv"][:, 1:], S["hi"][:, 1:], cx.i)
    with np.errstate(invalid="ignore"):
        rising = S["lv"][:, 2] > S["lv"][:, 1]
        falling = S["hv"][:, 2] < S["hv"][:, 1]
        return bl(rising & (cx.l <= sup) & (cx.c > sup)), bl(falling & (cx.h >= res) & (cx.c < res))


@sig("トレンドライン割れ", "トレンドライン", "上昇線(直前に確定した2つの安値)を終値が割ったら売り、下降線(2つの高値)を終値が上抜けたら買い")
def f_tl_break(cx):
    S = cx.S
    sup = line_at(S["lv"][:, 1:], S["li"][:, 1:], cx.i)
    res = line_at(S["hv"][:, 1:], S["hi"][:, 1:], cx.i)
    with np.errstate(invalid="ignore"):
        rising = S["lv"][:, 2] > S["lv"][:, 1]
        falling = S["hv"][:, 2] < S["hv"][:, 1]
    return bl(falling & cross_up(cx.c, res)), bl(rising & cross_dn(cx.c, sup))


def channel_lines(cx):
    """上昇チャネル: 上昇線に平行で、最新の確定した高値を通る上限線。下降チャネル: 下降線に平行で、最新の確定した安値を通る下限線"""
    S = cx.S
    sup = line_at(S["lv"][:, 1:], S["li"][:, 1:], cx.i)
    res = line_at(S["hv"][:, 1:], S["hi"][:, 1:], cx.i)
    top = sup + (S["hv"][:, 2] - line_at(S["lv"][:, 1:], S["li"][:, 1:], S["hi"][:, 2].astype(float)))
    bot = res - (line_at(S["hv"][:, 1:], S["hi"][:, 1:], S["li"][:, 2].astype(float)) - S["lv"][:, 2])
    rising = S["lv"][:, 2] > S["lv"][:, 1]
    falling = S["hv"][:, 2] < S["hv"][:, 1]
    return top, bot, rising, falling


@sig("チャネル上限反発", "トレンドライン", "上昇チャネルの上限線に高値が届き、終値がその下で引けたら売り")
def f_ch_top_rej(cx):
    top, _, rising, _ = channel_lines(cx)
    with np.errstate(invalid="ignore"):
        return np.zeros(cx.n, bool), bl(rising & (cx.h >= top) & (cx.c < top))


@sig("チャネル上限ブレイク", "トレンドライン", "上昇チャネルの上限線を、終値が上抜けたら買い")
def f_ch_top_brk(cx):
    top, _, rising, _ = channel_lines(cx)
    return bl(rising & cross_up(cx.c, top)), np.zeros(cx.n, bool)


@sig("チャネル下限反発", "トレンドライン", "下降チャネルの下限線に安値が届き、終値がその上で引けたら買い")
def f_ch_bot_rej(cx):
    _, bot, _, falling = channel_lines(cx)
    with np.errstate(invalid="ignore"):
        return bl(falling & (cx.l <= bot) & (cx.c > bot)), np.zeros(cx.n, bool)


@sig("チャネル下限ブレイク", "トレンドライン", "下降チャネルの下限線を、終値が下抜けたら売り")
def f_ch_bot_brk(cx):
    _, bot, _, falling = channel_lines(cx)
    return np.zeros(cx.n, bool), bl(falling & cross_dn(cx.c, bot))


def add_hline():
    for e in EPS:
        def f(cx, e=e):
            S = cx.S
            L, H = S["lv"][:, 2], S["hv"][:, 2]
            with np.errstate(invalid="ignore"):
                return (bl((cx.l <= L + e * cx.atr) & (cx.c > L + e * cx.atr)),
                        bl((cx.h >= H - e * cx.atr) & (cx.c < H - e * cx.atr)))
        SIGNALS.append((f"水平線反発(近さ{e})", "サポレジ",
                        f"直前に確定した安値(高値)の、ATR14×{e}以内まで安値(高値)が届き、終値がその外側で引けたら、買い(売り)", f))


add_hline()


def role_reversal(cx):
    """上方ブレイク(終値が確定した高値を上抜け)後、その高値が支持に変わる。再テスト(安値が水準以下、終値が水準より上)で買い。
    終値が水準を割ったら無効。下方ブレイクは逆。"""
    n, c, l, h = cx.n, cx.c, cx.l, cx.h
    up, dn = cx.brk["実体"]
    longs, shorts = np.zeros(n, bool), np.zeros(n, bool)
    lvl_l = lvl_s = np.nan
    for i in range(n):
        if not np.isnan(lvl_l):
            if c[i] < lvl_l:
                lvl_l = np.nan
            elif l[i] <= lvl_l:
                longs[i] = True
        if not np.isnan(lvl_s):
            if c[i] > lvl_s:
                lvl_s = np.nan
            elif h[i] >= lvl_s:
                shorts[i] = True
        if up[i] and not np.isnan(cx.hp[i]):
            lvl_l = cx.hp[i]
        if dn[i] and not np.isnan(cx.lp[i]):
            lvl_s = cx.lp[i]
    return longs, shorts


SIGNALS.append(("ロールリバーサル(バックテスト)", "サポレジ",
                "終値が確定した高値を上抜けた後、その高値まで戻って(安値が水準以下)、終値が水準より上なら買い(水準を終値で割ったら無効)。安値を下抜けた後は逆で売り", role_reversal))


def order_blocks(cx, breaker):
    """オーダーブロック: 上方ブレイク(実体)の直前の、最後の陰線の値幅(高値〜安値)。その後、安値がブロックの上端以下で、終値が上端より上なら買い。
    終値がブロックの下端を割ったら無効。無効になったブロックは、ブレイカーブロックとして、下から戻って(高値が下端以上)終値が下端より下なら売り。
    下方ブレイクと陽線は逆。"""
    n, o, c, h, l = cx.n, cx.o, cx.c, cx.h, cx.l
    up, dn = cx.brk["実体"]
    longs, shorts = np.zeros(n, bool), np.zeros(n, bool)
    bull, bear = None, None          # (下端, 上端)
    bk_s, bk_l = None, None          # ブレイカー
    for i in range(n):
        if bull is not None:
            if c[i] < bull[0]:
                bk_s, bull = bull, None
            elif not breaker and l[i] <= bull[1] < c[i]:
                longs[i] = True
        if bear is not None:
            if c[i] > bear[1]:
                bk_l, bear = bear, None
            elif not breaker and h[i] >= bear[0] > c[i]:
                shorts[i] = True
        if bk_s is not None:
            if c[i] > bk_s[1]:
                bk_s = None
            elif breaker and h[i] >= bk_s[0] > c[i]:
                shorts[i] = True
        if bk_l is not None:
            if c[i] < bk_l[0]:
                bk_l = None
            elif breaker and l[i] <= bk_l[1] < c[i]:
                longs[i] = True
        if up[i]:
            j = i - 1
            while j >= 0 and not c[j] < o[j]:
                j -= 1
            if j >= 0:
                bull = (l[j], h[j])
        if dn[i]:
            j = i - 1
            while j >= 0 and not c[j] > o[j]:
                j -= 1
            if j >= 0:
                bear = (l[j], h[j])
    return longs, shorts


SIGNALS.append(("オーダーブロック", "サポレジ", order_blocks.__doc__.split("\n")[0] + " " + " ".join(order_blocks.__doc__.split("\n")[1:]).strip(),
                lambda cx: order_blocks(cx, False)))
SIGNALS.append(("ブレイカーブロック", "サポレジ", "無効になったオーダーブロック(終値が下端を割った買いのブロック)を、下から戻って(高値が下端以上)終値が下端より下なら売り。逆も同様",
                lambda cx: order_blocks(cx, True)))


def piv(cx, k):
    """最新からk番目(0=最新)の節目の価格と位置"""
    return cx.S["pv"][:, NP - 1 - k], cx.S["pi"][:, NP - 1 - k]


def neck_events(cx, hs, n_tops, eps):
    """ダブル/トリプルトップ・ボトム、ヘッドアンドショルダー(逆)。最新の節目が高値なら天井型→ネックライン割れで売り。安値なら底型→ネックライン上抜けで買い。"""
    S, atr, c = cx.S, cx.atr, cx.c
    pk = S["pk"]
    p = [piv(cx, k)[0] for k in range(NP)]      # p[0]=最新
    tol = eps * atr
    longs, shorts = np.zeros(cx.n, bool), np.zeros(cx.n, bool)
    with np.errstate(invalid="ignore"):
        if not hs:
            idx = [0, 2, 4][:n_tops]            # 同じ種類の節目
            mid = [1, 3][:n_tops - 1]           # その間の反対の節目
            same = np.vstack([p[k] for k in idx])
            ok = (same.max(axis=0) - same.min(axis=0)) <= tol
            neck_top = np.vstack([p[k] for k in mid]).min(axis=0)
            neck_bot = np.vstack([p[k] for k in mid]).max(axis=0)
        else:
            tops = np.vstack([p[0], p[4]])
            head = p[2]
            ok_t = ((head - np.maximum(p[0], p[4])) > tol) & (np.abs(p[0] - p[4]) <= tol)
            bots = np.vstack([p[0], p[4]])
            ok_b = ((np.minimum(p[0], p[4]) - head) > tol) & (np.abs(p[0] - p[4]) <= tol)
            neck_top = np.minimum(p[1], p[3])
            neck_bot = np.maximum(p[1], p[3])
        if hs:
            top_ok, bot_ok = ok_t, ok_b
        else:
            top_ok = bot_ok = ok
        shorts = bl((pk == 1) & top_ok) & cross_dn(c, neck_top)
        longs = bl((pk == -1) & bot_ok) & cross_up(c, neck_bot)
    return longs, shorts


def add_neck():
    for e in EPS:
        SIGNALS.append((f"ダブルトップ/ボトム(近さ{e})", "チャートパターン",
                        f"直前に確定した2つの高値(安値)の差がATR14×{e}以内で、間の安値(高値)=ネックラインを、終値が割ったら売り(上抜けたら買い)",
                        lambda cx, e=e: neck_events(cx, False, 2, e)))
        SIGNALS.append((f"トリプルトップ/ボトム(近さ{e})", "チャートパターン",
                        f"直前に確定した3つの高値(安値)の幅がATR14×{e}以内で、間の2つの安値(高値)の低い(高い)方=ネックラインを、終値が割ったら売り(上抜けたら買い)",
                        lambda cx, e=e: neck_events(cx, False, 3, e)))
        SIGNALS.append((f"ヘッドアンドショルダー(近さ{e})", "チャートパターン",
                        f"直前に確定した3つの高値で、中央(頭)が両側(肩)よりATR14×{e}より高く、両肩の差がATR14×{e}以内。間の2つの安値の低い方=ネックラインを、終値が割ったら売り。逆ヘッドアンドショルダーは、安値で、上抜けたら買い",
                        lambda cx, e=e: neck_events(cx, True, 3, e)))


add_neck()


def box_events(cx, eps):
    S, c, atr = cx.S, cx.c, cx.atr
    p = [piv(cx, k)[0] for k in range(4)]
    pk = S["pk"]
    with np.errstate(invalid="ignore"):
        hi_a = np.where(pk == 1, p[0], p[1])
        hi_b = np.where(pk == 1, p[2], p[3])
        lo_a = np.where(pk == -1, p[0], p[1])
        lo_b = np.where(pk == -1, p[2], p[3])
        ok = (np.abs(hi_a - hi_b) <= eps * atr) & (np.abs(lo_a - lo_b) <= eps * atr)
        top, bot = np.maximum(hi_a, hi_b), np.minimum(lo_a, lo_b)
        return bl(ok) & cross_up(c, top), bl(ok) & cross_dn(c, bot)


for _e in EPS:
    SIGNALS.append((f"ボックス相場ブレイク(近さ{_e})", "チャートパターン",
                    f"直前に確定した2つの高値の差と、2つの安値の差が、ともにATR14×{_e}以内なら、ボックス。終値が上限を上抜けたら買い、下限を下抜けたら売り",
                    lambda cx, e=_e: box_events(cx, e)))


def lines4(cx):
    """直前4つの節目から、2つの高値を通る上の線と、2つの安値を通る下の線(現在の足での値と傾き)を求める"""
    S = cx.S
    hv, hi, lv, li = S["hv"][:, 1:], S["hi"][:, 1:], S["lv"][:, 1:], S["li"][:, 1:]
    up_line, lo_line = line_at(hv, hi, cx.i), line_at(lv, li, cx.i)
    with np.errstate(invalid="ignore", divide="ignore"):
        sh = (hv[:, 1] - hv[:, 0]) / (hi[:, 1] - hi[:, 0])
        sl = (lv[:, 1] - lv[:, 0]) / (li[:, 1] - li[:, 0])
    return up_line, lo_line, sh, sl


@sig("三角持ち合いブレイク", "チャートパターン", "直前の2つの高値が切り下がり、2つの安値が切り上がる(収束)とき、高値を結ぶ線を終値が上抜けたら買い、安値を結ぶ線を下抜けたら売り")
def f_tri(cx):
    S = cx.S
    up_line, lo_line, sh, sl = lines4(cx)
    with np.errstate(invalid="ignore"):
        ok = (sh < 0) & (sl > 0)
    return bl(ok) & cross_up(cx.c, up_line), bl(ok) & cross_dn(cx.c, lo_line)


@sig("ウェッジブレイク", "チャートパターン", "直前の2つの高値と2つの安値が、ともに切り上がり、上の線の傾きが下の線より小さい(上昇ウェッジ)とき、下の線を終値が割ったら売り。ともに切り下がり、上の線の傾きが下の線より小さい(下降ウェッジ)とき、上の線を終値が上抜けたら買い")
def f_wedge(cx):
    up_line, lo_line, sh, sl = lines4(cx)
    with np.errstate(invalid="ignore"):
        conv = sh < sl
        rising, falling = (sh > 0) & (sl > 0) & conv, (sh < 0) & (sl < 0) & conv
    return bl(falling) & cross_up(cx.c, up_line), bl(rising) & cross_dn(cx.c, lo_line)


def flag_base(cx, k):
    """フラッグ/ペナント(勢いk)の元のシグナル。1波 = 2つ前の節目→1つ前の節目(値幅がATR14×k以上)、調整 = 1つ前の節目→最新の節目
    (戻りが1波の61.8%以内)。終値が1波の終点(1つ前の節目)を抜けたら、1波の向きに入る。
    (2026年12月に訂正: 以前は「最新の節目=1波の終点」としていたが、終点が節目として確定するのは38.2%戻った後で、
    その後に終点を抜けると調整側の節目が先に確定するため、シグナルがほぼ出なかった)"""
    S, c, atr = cx.S, cx.c, cx.atr
    p0, p1, p2 = piv(cx, 0)[0], piv(cx, 1)[0], piv(cx, 2)[0]
    pk = S["pk"]
    with np.errstate(invalid="ignore"):
        A = np.abs(p1 - p2)
        up_ok = (pk == -1) & (p1 > p2) & (A >= k * atr) & ((p1 - p0) <= 0.618 * A)
        dn_ok = (pk == 1) & (p1 < p2) & (A >= k * atr) & ((p0 - p1) <= 0.618 * A)
    return bl(up_ok) & cross_up(c, p1), bl(dn_ok) & cross_dn(c, p1)


def add_flag():
    for k in (2, 3, 5):
        SIGNALS.append((f"フラッグ/ペナント(勢い{k})", "チャートパターン",
                        f"直前の1波(2つ前の節目→1つ前の節目)の値幅がATR14×{k}以上で、その後の調整(→最新の節目)が1波の61.8%以内。"
                        "終値が1波の終点を上抜けたら買い(下降の1波なら、下抜けたら売り)", lambda cx, k=k: flag_base(cx, k)))


add_flag()


def add_round():
    for N in (50, 100):
        def f(cx, N=N):
            n, c = cx.n, cx.c
            longs, shorts = np.zeros(n, bool), np.zeros(n, bool)
            if n <= N + 5:
                return longs, shorts
            x = np.linspace(0, 1, N)
            X = np.vstack([x * x, x, np.ones(N)]).T
            inv = np.linalg.inv(X.T @ X)
            cc = c - c[0]                                    # 先頭の値で中心化(未来の値を使わない。係数a,bと決定係数は変わらない)
            bvec = np.vstack([np.correlate(cc, X[:, k], "valid") for k in range(3)]).T
            coef = bvec @ inv.T
            s1 = np.convolve(cc, np.ones(N), "valid")
            s2 = np.convolve(cc * cc, np.ones(N), "valid")
            ss_res = s2 - (bvec * coef).sum(axis=1)
            ss_tot = s2 - s1 * s1 / N
            with np.errstate(invalid="ignore", divide="ignore"):
                r2 = 1 - ss_res / ss_tot
                vx = -coef[:, 1] / (2 * coef[:, 0])
            u = (coef[:, 0] > 0) & (r2 >= 0.8) & (vx >= 0.25) & (vx <= 0.75)
            nu = (coef[:, 0] < 0) & (r2 >= 0.8) & (vx >= 0.25) & (vx <= 0.75)
            rim_hi = np.lib.stride_tricks.sliding_window_view(cx.h, N).max(axis=1)
            rim_lo = np.lib.stride_tricks.sliding_window_view(cx.l, N).min(axis=1)
            idx = np.arange(len(coef)) + N                  # 窓j(終端j+N-1)を、足 j+N の判定に使う
            ok = idx < n
            idx, uu, nn, rh, rl_ = idx[ok], u[ok], nu[ok], rim_hi[ok], rim_lo[ok]
            longs[idx] = uu & (c[idx] > rh) & (c[idx - 1] <= rh)
            shorts[idx] = nn & (c[idx] < rl_) & (c[idx - 1] >= rl_)
            return longs, shorts
        SIGNALS.append((f"ラウンドボトム/カップ(直近{N}本)", "チャートパターン",
                        f"直近{N}本の終値を放物線で近似し、下に凸(U字)で、決定係数0.8以上、底が窓の25〜75%の位置。終値が、窓の高値を上抜けたら買い。上に凸(逆U字)は、窓の安値を下抜けたら売り(カップウィズハンドルは、これに含める)", f))


add_round()


# ---------- 2026年12月に追加したチャートパターン(画像の21パターンに合わせる。定義は結果を見る前に確認済み) ----------
def tri_flat_events(cx, eps, ascending):
    """上昇トライアングル: 直前2つの高値の差がATR14×近さ以内(上辺が水平)で、2つの安値が切り上がり。上辺を終値が上抜けたら買い。
    下降トライアングル: 直前2つの安値の差が近さ以内(下辺が水平)で、2つの高値が切り下がり。下辺を終値が割ったら売り。"""
    S, c, atr = cx.S, cx.c, cx.atr
    h0, h1, l0, l1 = S["hv"][:, 1], S["hv"][:, 2], S["lv"][:, 1], S["lv"][:, 2]
    z = np.zeros(cx.n, bool)
    with np.errstate(invalid="ignore"):
        if ascending:
            ok = (np.abs(h1 - h0) <= eps * atr) & (l1 > l0)
            return bl(ok) & cross_up(c, np.maximum(h0, h1)), z
        ok = (np.abs(l1 - l0) <= eps * atr) & (h1 < h0)
        return z, bl(ok) & cross_dn(c, np.minimum(l0, l1))


for _e in EPS:
    SIGNALS.append((f"上昇トライアングル(近さ{_e})", "チャートパターン",
                    f"直前に確定した2つの高値の差がATR14×{_e}以内(上辺が水平)で、2つの安値が切り上がっているとき、上辺を終値が上抜けたら買い",
                    lambda cx, e=_e: tri_flat_events(cx, e, True)))
    SIGNALS.append((f"下降トライアングル(近さ{_e})", "チャートパターン",
                    f"直前に確定した2つの安値の差がATR14×{_e}以内(下辺が水平)で、2つの高値が切り下がっているとき、下辺を終値が割ったら売り",
                    lambda cx, e=_e: tri_flat_events(cx, e, False)))


def flag_shape_events(cx, k, eps, kind):
    """フラッグ/ペナント(勢いk)のシグナルのうち、調整の形で分ける。調整 = 1波の終点(1つ前の節目)の次の足〜シグナルの前の足。
    調整の中の節目は1つ(最新の節目)しかないため、調整の足の高値と安値にそれぞれ直線を当てはめ(最小二乗)、2本の線の開き方
    (傾きの差×調整の本数)で分ける。平行(開き方の大きさがATR14×近さ以内)=フラッグ、
    収束(上の線が下の線に近づき、その差が近さより大きい)=ペナント。調整が3本未満なら、どちらでもない。"""
    h, l, atr = cx.h, cx.l, cx.atr
    i1 = piv(cx, 1)[1]
    lg0, sh0 = flag_base(cx, k)
    lg, sh = np.zeros(cx.n, bool), np.zeros(cx.n, bool)
    for out, src in ((lg, lg0), (sh, sh0)):
        for i in np.flatnonzero(src):
            a, b_ = int(i1[i]) + 1, i                   # 調整の足 a〜b_-1(1波の終点の次の足〜シグナルの前の足)
            m = b_ - a
            if m < 3:
                continue
            x = np.arange(m, dtype=float)
            sh_ = np.polyfit(x, h[a:b_], 1)[0]
            sl_ = np.polyfit(x, l[a:b_], 1)[0]
            gap = (sh_ - sl_) * m                       # 正=開く、負=収束
            if kind == "フラッグ" and abs(gap) <= eps * atr[i]:
                out[i] = True
            elif kind == "ペナント" and gap < -eps * atr[i]:
                out[i] = True
    return lg, sh


for _k in (2, 3, 5):
    for _e in EPS:
        for _kind in ("フラッグ", "ペナント"):
            SIGNALS.append((f"{_kind}(勢い{_k}・近さ{_e})", "チャートパターン",
                            f"フラッグ/ペナント(勢い{_k})のシグナルのうち、調整の足の高値・安値に当てはめた2本の直線が、"
                            + ("平行(開き方がATR14×%s以内)のもの" % _e if _kind == "フラッグ" else "収束(上の線が下の線に、ATR14×%sより多く近づく)もの" % _e)
                            + "。上昇の1波の後は上抜けで買い、下降の1波の後は下抜けで売り",
                            lambda cx, k=_k, e=_e, kind=_kind: flag_shape_events(cx, k, e, kind)))


def rect_events(cx, eps, rising):
    """上昇(下降)レクタングル: ボックス相場ブレイク(近さ)の条件に加え、ボックスに入る直前の1波(4つ前の節目→3つ前の節目)が
    上昇(下降)。上限を上抜けたら買い、下限を割ったら売り。"""
    lg, sh = box_events(cx, eps)
    p3, p4 = piv(cx, 3)[0], piv(cx, 4)[0]
    with np.errstate(invalid="ignore"):
        ok = (p3 > p4) if rising else (p3 < p4)
    return lg & bl(ok), sh & bl(ok)


for _e in EPS:
    for _r, _nm in ((True, "上昇レクタングル"), (False, "下降レクタングル")):
        SIGNALS.append((f"{_nm}(近さ{_e})", "チャートパターン",
                        f"ボックス相場ブレイク(近さ{_e})で、ボックスに入る直前の1波が{'上昇' if _r else '下降'}のもの。上限を上抜けたら買い、下限を割ったら売り",
                        lambda cx, e=_e, r=_r: rect_events(cx, e, r)))


def cup_handle_events(cx, N):
    """カップ&ハンドル: ラウンドボトム/カップ(直近N本)のU字の窓が見つかった足で、まだ窓の高値(縁)を上抜けていないとき、
    取っ手を待つ。その後、安値が「縁 - カップの深さ×50%」を割らないまま、終値が縁を上抜けたら買い(取っ手は1本以上)。
    割ったら無効。新しいU字が見つかったら、そちらに置き換える。売りのシグナルはない。"""
    n, c, h, l = cx.n, cx.c, cx.h, cx.l
    longs, shorts = np.zeros(n, bool), np.zeros(n, bool)
    if n <= N + 5:
        return longs, shorts
    x = np.linspace(0, 1, N)
    X = np.vstack([x * x, x, np.ones(N)]).T
    inv = np.linalg.inv(X.T @ X)
    cc = c - c[0]
    bvec = np.vstack([np.correlate(cc, X[:, k], "valid") for k in range(3)]).T
    coef = bvec @ inv.T
    s1 = np.convolve(cc, np.ones(N), "valid")
    s2 = np.convolve(cc * cc, np.ones(N), "valid")
    ss_res = s2 - (bvec * coef).sum(axis=1)
    ss_tot = s2 - s1 * s1 / N
    with np.errstate(invalid="ignore", divide="ignore"):
        r2 = 1 - ss_res / ss_tot
        vx = -coef[:, 1] / (2 * coef[:, 0])
    u = (coef[:, 0] > 0) & (r2 >= 0.8) & (vx >= 0.25) & (vx <= 0.75)
    rim_hi = np.lib.stride_tricks.sliding_window_view(h, N).max(axis=1)
    bot = np.lib.stride_tricks.sliding_window_view(l, N).min(axis=1)
    cup = None                                       # (縁, 取っ手の下限, 見つかった足)
    for i in range(N, n):
        j = i - N                                    # 窓j(足 j〜i-1)を足iの判定に使う
        if cup is not None:
            rim, floor_, t0 = cup
            if l[i] < floor_:
                cup = None
            elif c[i] > rim:
                if i > t0:
                    longs[i] = True
                cup = None
        if u[j] and c[i] <= rim_hi[j]:
            cup = (rim_hi[j], rim_hi[j] - 0.5 * (rim_hi[j] - bot[j]), i)
    return longs, shorts


for _N in (50, 100):
    SIGNALS.append((f"カップ&ハンドル(直近{_N}本)", "チャートパターン",
                    f"ラウンドボトム/カップ(直近{_N}本)のU字が見つかった後、安値がカップの深さの50%より下がらない取っ手(1本以上)を経て、"
                    "終値が縁(窓の高値)を上抜けたら買い",
                    lambda cx, N=_N: cup_handle_events(cx, N)))


def spike_events(cx):
    """スパイクトップ: 直前の1波(1つ前の節目の安値→最新の節目の高値)が、ATR14×3以上の値幅を5本以内で上がり、
    その後、同じ本数以内に終値が起点(1つ前の節目の安値)を割ったら売り。スパイクボトムはその逆で、起点を上抜けたら買い。"""
    S, c, atr = cx.S, cx.c, cx.atr
    p0, i0 = piv(cx, 0)
    p1, i1 = piv(cx, 1)
    pk = S["pk"]
    span = (i0 - i1).astype(float)
    since = cx.i - i0
    with np.errstate(invalid="ignore"):
        base = (i1 >= 0) & (np.abs(p0 - p1) >= 3 * atr) & (span <= 5) & (span >= 1) & (since <= span)
        top = base & (pk == 1)
        bot = base & (pk == -1)
    return bl(bot) & cross_up(c, p1), bl(top) & cross_dn(c, p1)


SIGNALS.append(("スパイクトップ/ボトム", "チャートパターン",
                "直前の1波がATR14×3以上の値幅を5本以内で動き、その後、同じ本数以内に終値が起点を割ったら売り(スパイクトップ)、"
                "上抜けたら買い(スパイクボトム)", spike_events))


def market_state(cx):
    """相場の状態(足iの確定時点で分かる情報。上から順に当てはめる):
    1 急騰: 直近5本で終値がATR14×3以上上昇 / 2 急落: 同じく下落 /
    3 上昇からのレンジ: 直前2つの高値の差と2つの安値の差がともにATR14×1以内で、その前の1波が上昇 / 4 下降からのレンジ: 同じく下降 /
    5 上昇トレンド: 直前2つの高値と2つの安値がともに切り上がり / 6 下降トレンド: ともに切り下がり / 0 その他"""
    S, c, atr, n = cx.S, cx.c, cx.atr, cx.n
    st = np.zeros(n, dtype=np.int64)
    ch = np.full(n, np.nan)
    ch[5:] = c[5:] - c[:-5]
    p = [piv(cx, k)[0] for k in range(5)]
    pk = S["pk"]
    with np.errstate(invalid="ignore"):
        hi_a = np.where(pk == 1, p[0], p[1])
        hi_b = np.where(pk == 1, p[2], p[3])
        lo_a = np.where(pk == -1, p[0], p[1])
        lo_b = np.where(pk == -1, p[2], p[3])
        rng = (np.abs(hi_a - hi_b) <= atr) & (np.abs(lo_a - lo_b) <= atr)
        h0, h1, l0, l1 = S["hv"][:, 1], S["hv"][:, 2], S["lv"][:, 1], S["lv"][:, 2]
        conds = [(ch >= 3 * atr, 1), (ch <= -3 * atr, 2), (rng & (p[3] > p[4]), 3), (rng & (p[3] < p[4]), 4),
                 ((h1 > h0) & (l1 > l0), 5), ((h1 < h0) & (l1 < l0), 6)]
    for m, code in reversed(conds):
        st[bl(m)] = code
    return st


STATE_NAMES = {0: "その他", 1: "急騰", 2: "急落", 3: "上昇からのレンジ", 4: "下降からのレンジ", 5: "上昇トレンド", 6: "下降トレンド"}


# ---------- 本数と値幅で決めるフラッグ・ペナント(2026年12月追加。節目に頼らない。結果を見る前に確認済み) ----------
BAR_IMPULSE = 10          # 1波の本数
BAR_CORR = (3, 15)        # 調整の本数(最小・最大)
BAR_RETRACE = 0.5         # 調整の戻りの上限(1波の値幅に対する割合)


def bar_flag_base(cx, k):
    """1波: 足jの終値が10本前の終値からATR14(足j)×k以上上昇。調整: 足j+1〜i-1(3〜15本)で、その安値が
    「1波の高値(足j-9〜jの高値の最大) − 1波の値幅×50%」を割らず、高値が1波の高値を超えない。
    シグナル: 足iの終値が調整の高値(足j+1〜i-1の高値の最大)を上抜けたら買い。下降は逆。
    当てはまる調整の本数が複数あるときは、短いほうを使う。戻り値: 買い, 売り, 調整の始まりの足(j+1)"""
    n, c, h, l, atr = cx.n, cx.c, cx.h, cx.l, cx.atr
    N = BAR_IMPULSE
    lg, sh = np.zeros(n, bool), np.zeros(n, bool)
    start = np.full(n, -1)
    idx = np.arange(n)
    for m in range(BAR_CORR[0], BAR_CORR[1] + 1):
        j = idx - m - 1
        ok = j - N >= 0
        jj = np.where(ok, j, 0)
        A = np.where(ok, c[jj] - c[np.maximum(jj - N, 0)], np.nan)
        top = np.full(n, np.nan)
        bot = np.full(n, np.nan)
        hh = np.lib.stride_tricks.sliding_window_view(h, N)       # 足 t-N+1〜t
        ll = np.lib.stride_tricks.sliding_window_view(l, N)
        top[N - 1:] = hh.max(axis=1)
        bot[N - 1:] = ll.min(axis=1)
        top_j, bot_j = np.where(ok, top[jj], np.nan), np.where(ok, bot[jj], np.nan)
        ch = np.full(n, np.nan)
        cl = np.full(n, np.nan)
        hw = np.lib.stride_tricks.sliding_window_view(h, m)        # 足 t-m+1〜t
        lw = np.lib.stride_tricks.sliding_window_view(l, m)
        ch[m:] = hw.max(axis=1)[:n - m]                            # 足 i-m〜i-1
        cl[m:] = lw.min(axis=1)[:n - m]
        aj = np.where(ok, atr[jj], np.nan)
        with np.errstate(invalid="ignore"):
            up = (A >= k * aj) & (cl >= top_j - BAR_RETRACE * A) & (ch <= top_j) & (c > ch)
            dn = (-A >= k * aj) & (ch <= bot_j + BAR_RETRACE * (-A)) & (cl >= bot_j) & (c < cl)
        new_up = up & ~lg & ~sh
        new_dn = dn & ~lg & ~sh
        start[new_up | new_dn] = (idx - m)[new_up | new_dn]
        lg |= new_up
        sh |= new_dn
    return lg, sh, start


def bar_flag_events(cx, k, eps, kind):
    """bar_flag_base のシグナルを、調整の足の高値・安値に当てはめた2本の直線の形で分ける(flag_shape_events と同じ判定)"""
    h, l, atr = cx.h, cx.l, cx.atr
    lg0, sh0, start = bar_flag_base(cx, k)
    lg, sh = np.zeros(cx.n, bool), np.zeros(cx.n, bool)
    for out, src in ((lg, lg0), (sh, sh0)):
        for i in np.flatnonzero(src):
            a, b_ = int(start[i]), i
            m = b_ - a
            x = np.arange(m, dtype=float)
            gap = (np.polyfit(x, h[a:b_], 1)[0] - np.polyfit(x, l[a:b_], 1)[0]) * m
            if kind == "フラッグ" and abs(gap) <= eps * atr[i]:
                out[i] = True
            elif kind == "ペナント" and gap < -eps * atr[i]:
                out[i] = True
    return lg, sh


for _k in (2, 3, 5):
    for _e in EPS:
        for _kind in ("フラッグ", "ペナント"):
            SIGNALS.append((f"{_kind}(本数・勢い{_k}・近さ{_e})", "チャートパターン",
                            f"1波={BAR_IMPULSE}本で終値がATR14×{_k}以上動き、その後{BAR_CORR[0]}〜{BAR_CORR[1]}本の調整が1波の"
                            f"{int(BAR_RETRACE * 100)}%以内(1波の高値・安値を超えない)。調整の高値(安値)を終値で抜けたら1波の向きに入る。"
                            + ("調整の高値・安値の2本の直線が平行(開き方がATR14×%s以内)" % _e if _kind == "フラッグ"
                               else "調整の高値・安値の2本の直線が収束(ATR14×%sより多く近づく)" % _e),
                            lambda cx, k=_k, e=_e, kind=_kind: bar_flag_events(cx, k, e, kind)))


# ---------- 節目の戻りの割合を23.6%にしたチャートパターン(2026年12月追加。結果を見る前に確認済み) ----------
# 38.2%の節目では、フラッグの調整やヘッドアンドショルダーの肩のような細かい波が節目にならず、シグナルがほとんど出なかった。
# 節目(cx.S と piv)だけを23.6%で決め直し、それ以外(ATR・決済のブレイク・相場の状態・パターンの数値)は変えない。
# 節目を使わないパターン(ラウンドボトム/カップ、カップ&ハンドル、本数で決めるフラッグ・ペナント)は、38.2%と同じ結果になるため加えない。
FINE_RATIO = 0.236
FINE_TAG = "[節目23.6%]"


class _FineCtx:
    """cx の節目(S)だけを23.6%で決め直したもの。それ以外は cx をそのまま使う"""

    def __init__(self, cx):
        self._cx = cx
        if not hasattr(cx, "_S_fine"):
            cx._S_fine = pivot_state(cx.h, cx.l, FINE_RATIO)
        self.S = cx._S_fine

    def __getattr__(self, k):
        return getattr(self._cx, k)


def _add_fine():
    base = [(nm, g, t, fn) for nm, g, t, fn in SIGNALS
            if g == "チャートパターン" and not nm.startswith(("ラウンドボトム/カップ", "カップ&ハンドル")) and "本数" not in nm]
    for nm, g, t, fn in base:
        SIGNALS.append((nm + FINE_TAG, g, t + "(節目は戻り23.6%で決める)", lambda cx, fn=fn: fn(_FineCtx(cx))))


_add_fine()


def ew_events(cx, kind):
    S, c = cx.S, cx.c
    pk = S["pk"]
    p = [piv(cx, k)[0] for k in range(NP)]      # p[0]=最新 ... p[5]=最古
    with np.errstate(invalid="ignore"):
        if kind == "w3":
            # 最新=波2の終点(安値)。P0(p[2])<波2の終点(p[0])、P1=p[1]を終値が上抜けたら買い。下降は逆。
            up_ok = (pk == -1) & (p[0] > p[2])
            dn_ok = (pk == 1) & (p[0] < p[2])
            return bl(up_ok) & cross_up(c, p[1]), bl(dn_ok) & cross_dn(c, p[1])
        if kind == "w5":
            # 最新=波4の終点(安値)。P0=p[4],P1=p[3],P2=p[2],P3=p[1],P4=p[0]。波2はP0を割らず、波3はP1を超え、波4はP1に重ならず、波3は波1より短くない。P3を終値が上抜けたら買い。
            w1, w3 = p[3] - p[4], p[1] - p[2]
            up_ok = (pk == -1) & (p[2] > p[4]) & (p[1] > p[3]) & (p[0] > p[3]) & (w3 >= w1)
            w1d, w3d = p[4] - p[3], p[2] - p[1]
            dn_ok = (pk == 1) & (p[2] < p[4]) & (p[1] < p[3]) & (p[0] < p[3]) & (w3d >= w1d)
            return bl(up_ok) & cross_up(c, p[1]), bl(dn_ok) & cross_dn(c, p[1])
        # 修正a: 5波が完了(最新=波5の終点)した直後(節目の確定の次の足)に、逆向きに入る。
        w1, w3, w5 = p[4] - p[5], p[2] - p[3], p[0] - p[1]
        up5 = (pk == 1) & (p[3] > p[5]) & (p[2] > p[4]) & (p[1] > p[4]) & (p[0] > p[2]) & (w3 >= np.minimum(w1, w5))
        w1d, w3d, w5d = p[5] - p[4], p[3] - p[2], p[1] - p[0]
        dn5 = (pk == -1) & (p[3] < p[5]) & (p[2] < p[4]) & (p[1] < p[4]) & (p[0] < p[2]) & (w3d >= np.minimum(w1d, w5d))
        return bl(dn5) & cx.S["newp"], bl(up5) & cx.S["newp"]


SIGNALS.append(("エリオット波動 推進3波", "エリオット波動",
                "波2の終点(確定した安値)が、波1の起点より上で、終値が波1の終点(確定した高値)を上抜けたら買い。下降は逆(推進1〜2波・6〜9波、修正b〜gは、標準的な定義がないため対象外)",
                lambda cx: ew_events(cx, "w3")))
SIGNALS.append(("エリオット波動 推進5波", "エリオット波動",
                "波2が起点を割らず、波3が波1の終点を超え、波3が波1より短くなく、波4が波1に重ならない(波4の終点が確定した安値)とき、終値が波3の終点を上抜けたら買い。下降は逆",
                lambda cx: ew_events(cx, "w5")))
SIGNALS.append(("エリオット波動 修正a", "エリオット波動",
                "5波が完了(波2が起点を割らず、波3が波1・波5より短くなく、波4が波1に重ならない)し、波5の終点(高値)が確定した次の足で、売り。下降の5波は、買い",
                lambda cx: ew_events(cx, "a")))


def definitions_text():
    lines = ["# 全パターンの定義", ""]
    doc = __doc__.strip().split("\n")
    k = next(i for i, l in enumerate(doc) if l.startswith("共通のルール"))
    lines += ["## 共通のルール"] + [l for l in doc[k + 1:] if l.strip()] + [""]
    fam = {}
    for name, family, text, _ in SIGNALS:
        fam.setdefault(family, []).append((name, text))
    for family, items in fam.items():
        lines.append(f"## {family}")
        for name, text in items:
            lines.append(f"- **{name}**: {text}")
        lines.append("")
    return "\n".join(lines)


# ---------- 検証 ----------
def fast_lr(trades, b):
    """売買の損益を足ごとの対数収益に分ける(trend.bar_log_returnsと同じ結果を、一括計算で求める)"""
    n = len(b["ts"])
    lr = np.zeros(n)
    if not trades:
        return lr
    tr = np.asarray(trades, dtype=np.int64)
    d, e, x = tr[:, 0], tr[:, 1], tr[:, 2]
    L = x - e + 1
    tot = int(L.sum())
    st = np.repeat(np.cumsum(L) - L, L)
    k = np.arange(tot) - st
    t = np.repeat(e, L) + k
    dd = np.repeat(d, L)
    last = t == np.repeat(x, L)
    ep = np.repeat(np.where(d == 1, b["ao"][e], b["bo"][e]), L)
    v = np.where(dd == 1, np.where(last, b["bo"][t], b["bc"][t]) / ep, 2.0 - np.where(last, b["ao"][t], b["ac"][t]) / ep)
    lv = np.log(v)
    pv = np.r_[0.0, lv[:-1]]
    pv[k == 0] = 0.0
    np.add.at(lr, t, lv - pv)
    return lr


def load_m1_active(con, sym, t0, t1):
    """1分足を読み込む。取引のない時間の足(始値=高値=安値=終値で出来高0)は除く(1時間足と同じ基準)"""
    if t1 > R.LOCK_END:
        raise SystemExit("2026年以降のデータは最終テスト用のため読み込めません")
    r = con.execute("SELECT v FROM meta WHERE k=?", (f"divisor_{sym}",)).fetchone()
    if not r:
        raise SystemExit(f"{sym}のデータがありません")
    div = float(r[0])
    q = ("SELECT ts,bo,bh,bl,bc,ao,ah,al,ac FROM m1 WHERE symbol=? AND ts>=? AND ts<? "
         "AND NOT (bo=bh AND bo=bl AND bo=bc AND v=0) ORDER BY ts")
    rows = []
    cur = con.execute(q, (sym, t0, t1))
    while True:
        ch = cur.fetchmany(200000)
        if not ch:
            break
        rows.append(np.array(ch, dtype=np.int64))
    if not rows:
        raise SystemExit(f"{sym}の指定期間に1分足がありません")
    arr = np.vstack(rows)
    m = {"ts": arr[:, 0]}
    for k, name in enumerate(("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac"), start=1):
        m[name] = arr[:, k].astype(np.float64) / div
    return m
def simulate_sig(long, short, ok_l, ok_s, ex_l, ex_s, n):
    ev = np.flatnonzero(long | short | ex_l | ex_s)
    trades, pos, entry = [], 0, -1
    for i in ev:
        e = i + 1
        if e >= n:
            break
        xl, xs = bool(ex_l[i] and not ex_s[i]), bool(ex_s[i] and not ex_l[i])
        if pos == 1 and xl:
            trades.append((1, entry, e))
            pos = 0
        elif pos == -1 and xs:
            trades.append((-1, entry, e))
            pos = 0
        if pos == 0 and not (long[i] and short[i]):
            if long[i] and ok_l[i]:
                pos, entry = 1, e
            elif short[i] and ok_s[i]:
                pos, entry = -1, e
    return trades


def prepare_symbol(con, sym, t0, t1, null, seed, base, tfs):
    m = load_m1_active(con, sym, t0, t1) if base == "m1" else R.load_1m(con, sym, t0, t1, table="h1")
    if null:
        m = T.signflip_h1(m, seed)
    bars = {tf: R.resample(m, tf) for tf in tfs}
    del m
    ctx = {tf: Ctx(bars[tf], sym, tf) for tf in tfs}
    sigs = {tf: {name: fn(ctx[tf]) for name, _, _, fn in SIGNALS} for tf in tfs}
    dirs = {tf: T.zigzag_dir(bars[tf]["bh"], bars[tf]["bl"]) for tf in tfs[1:]}
    maps = {}
    for tf in tfs:
        for htf in tfs:
            if htf > tf:
                maps[(tf, htf)] = env.map_to_lower(bars[tf]["ts"], tf * 60, bars[htf]["ts"], htf * 60, dirs[htf])
    return bars, ctx, sigs, maps


def config_list(tfs=TFS):
    flt = filters_for(tfs)
    out = []
    for tf in tfs:
        for f in flt[tf]:
            for ex in EXITS:
                for name, *_ in SIGNALS:
                    out.append((name, tf, f, ex))
    return out


def evaluate(con, t0, t1, syms, base="h1", tfs=TFS, null=False):
    import time
    d0, nd = t0 // 86400, (t1 - t0) // 86400
    cfgs = config_list(tfs)
    daily = {(c, inv): [] for c in cfgs for inv in (False, True)}
    gross = {(c, inv): [] for c in cfgs for inv in (False, True)}
    used = 0
    for sym in syms:
        t_s = time.time()
        try:
            bars, ctx, sigs, maps = prepare_symbol(con, sym, t0, t1, null, 2 + used, base, tfs)
        except SystemExit as e:
            print(f"  {sym}: 読み込めませんでした({e})", flush=True)
            continue
        used += 1
        for cfg in cfgs:
            name, tf, flt, ex = cfg
            b, cx = bars[tf], ctx[tf]
            long, short = sigs[tf][name]
            n = len(b["ts"])
            ok_l = np.ones(n, bool)
            ok_s = np.ones(n, bool)
            for htf in flt:
                ok_l &= maps[(tf, htf)] == 1
                ok_s &= maps[(tf, htf)] == -1
            up, dn = cx.brk[ex]
            trades = simulate_sig(long, short, ok_l, ok_s, dn, up, n)
            for inv in (False, True):
                if not trades:
                    daily[(cfg, inv)].append(np.zeros(nd))
                    continue
                tr = [(-d, e, x) for d, e, x in trades] if inv else trades
                lr = fast_lr(tr, b)
                _, net, gr, co, *_ = B.trade_results(tr, b)
                daily[(cfg, inv)].append(T.daily_from_bars(lr, b["ts"], d0, nd))
                gross[(cfg, inv)].append(np.column_stack([net, gr, co]))
        del bars, ctx, sigs, maps
        print(f"  {sym}{'(比較用)' if null else ''}: 完了 ({time.time() - t_s:.0f}秒)", flush=True)
    out = []
    for key, dl in daily.items():
        if not dl:
            continue
        st = T.portfolio_stats(dl, d0)
        g = np.vstack(gross[key]) if gross[key] else np.zeros((0, 3))
        st.update({"cfg": key[0], "inv": key[1], "n_trades": len(g),
                   "trade_mean": float(g[:, 0].mean()) if len(g) else 0.0,
                   "gross_mean": float(g[:, 1].mean()) if len(g) else 0.0,
                   "cost_mean": float(g[:, 2].mean()) if len(g) else 0.0})
        out.append(st)
    return out


def label(r):
    name, tf, flt, ex = r["cfg"]
    up = "上位足なし" if not flt else "・".join(f"{h}分" for h in flt) + "のトレンド"
    return f"{name} | {tf}分足 | {up} | 決済{ex} | {'逆向き' if r['inv'] else '元の向き'}"


def cmd_explore(a):
    con = sqlite3.connect(R.DB_PATH)
    tfs = TFS_BY_BASE[a.base]
    if a.symbols:
        syms = [x.strip().upper() for x in a.symbols.split(",")]
    else:
        syms = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM h1 ORDER BY symbol")]
    if not syms:
        raise SystemExit("データがありません")
    t0, t1 = R.EXPLORE
    print(f"データ: {'1分足' if a.base == 'm1' else '1時間足'} / 銘柄: {','.join(syms)} / 時間足: {','.join(map(str, tfs))}分", flush=True)
    res = evaluate(con, t0, t1, syms, a.base, tfs)
    nul = evaluate(con, t0, t1, syms, a.base, tfs, null=True)
    flags = R.bh_flags([{"p": r["p"]} for r in res])
    for r, f in zip(res, flags):
        r["bh_pass"] = int(f)
    tn = np.array([r["t"] for r in nul])
    res.sort(key=lambda r: -r["t"])
    os.makedirs(R.OUT_DIR, exist_ok=True)
    path = os.path.join(R.OUT_DIR, f"patterns_explore{'_m1' if a.base == 'm1' else ''}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["pattern", "tf", "htf", "exit", "inverse", "n_trades", "trade_mean_bps", "gross_bps", "cost_bps",
                    "total", "years", "month_mean", "month_pos", "day_mean", "maxdd", "t", "p", "bh_pass"])
        for r in res:
            nm, tf, flt, ex = r["cfg"]
            w.writerow([nm, tf, "+".join(map(str, flt)), ex, int(r["inv"]), r["n_trades"], round(r["trade_mean"], 2),
                        round(r["gross_mean"], 2), round(r["cost_mean"], 2), round(r["total"], 4),
                        " ".join(f"{y}:{v:+.3f}" for y, v in sorted(r["years"].items())), round(r["month_mean"], 5),
                        round(r["month_pos"], 3), round(r["day_mean"], 6), round(r["maxdd"], 4), round(r["t"], 3),
                        round(r["p"], 5), r["bh_pass"]])
    passed = [r for r in res if r["bh_pass"] and r["total"] > 0]
    print(f"{len(syms)}銘柄に等配分 / {len(SIGNALS)}パターン / {len(res)}通り(時間足×上位足の条件×決済×向き) / 多重検定補正後も、収益がプラスと言えるもの: {len(passed)}")
    p99 = np.percentile(tn, 99)
    k99 = sum(1 for r in res if r["t"] > p99)
    print(f"t値の目安: 実データの最大 {res[0]['t']:.2f} / 比較用(向きをランダムにしたデータ)の最大 {tn.max():.2f}、上位1% {p99:.2f}、上位5% {np.percentile(tn, 95):.2f}")
    print(f"比較用の上位1%を超えた実データの組み合わせ: {k99}/{len(res)}(偶然なら約{len(res) // 100})")
    print("\n上位15(t値の順)\nパターン | 足 | 上位足 | 決済 | 向き | 売買 | 1回の平均bps | 年ごとの複利収益 | 月: 平均 プラス月 | 最大下落 | t値")
    for r in res[:15]:
        ys = " ".join(f"{y}年{T.pct(v)}" for y, v in sorted(r["years"].items()))
        print(f"{label(r)} | {r['n_trades']} | {r['trade_mean']:+.1f} | {ys} | {T.pct(r['month_mean'])} {r['month_pos'] * 100:.0f}% | {T.pct(r['maxdd'])} | {r['t']:.2f}")
    # パターンごと: 最良のt値、元の向きと逆向きの平均収益
    by = {}
    for r in res:
        by.setdefault(r["cfg"][0], []).append(r)
    nby = {}
    for r in nul:
        nby.setdefault(r["cfg"][0], []).append(r)
    print("\nパターンごと(最良のt値の順) | 最良のt値 | 元の向きの収益の平均 | 逆向きの収益の平均 | 比較用: 元の向き 逆向き | 中値の1回の平均bps コスト")
    rows = []
    for nm, rs in by.items():
        o = [r["total"] for r in rs if not r["inv"]]
        v = [r["total"] for r in rs if r["inv"]]
        no = [r["total"] for r in nby[nm] if not r["inv"]]
        nv = [r["total"] for r in nby[nm] if r["inv"]]
        rows.append((max(r["t"] for r in rs), nm, T.mean(o), T.mean(v), T.mean(no), T.mean(nv),
                     T.mean(r["gross_mean"] for r in rs if not r["inv"]), T.mean(r["cost_mean"] for r in rs)))
    for t, nm, o, v, no, nv, g, c in sorted(rows, reverse=True)[:25]:
        print(f"{nm} | {t:.2f} | {T.pct(o)} | {T.pct(v)} | {T.pct(no)} {T.pct(nv)} | {g:+.1f} {c:.1f}")
    # 上位足の複合の効果(時間足ごと)
    flt_all = filters_for(tfs)
    for tf in tfs:
        if len(flt_all[tf]) < 2:
            continue
        print(f"\n上位足の条件ごと({tf}分足の売買): 収益の平均 元の向き 逆向き | 比較用 元の向き 逆向き")
        for flt in flt_all[tf]:
            sel = [r for r in res if r["cfg"][1] == tf and r["cfg"][2] == flt]
            ns = [r for r in nul if r["cfg"][1] == tf and r["cfg"][2] == flt]
            nm = "なし" if not flt else "・".join(f"{h}分" for h in flt)
            print(f"{nm} | {T.pct(T.mean(r['total'] for r in sel if not r['inv']))} {T.pct(T.mean(r['total'] for r in sel if r['inv']))} | "
                  f"{T.pct(T.mean(r['total'] for r in ns if not r['inv']))} {T.pct(T.mean(r['total'] for r in ns if r['inv']))}")
    print(f"\n(全組み合わせは {path} に保存しました)")
    return 0


def cmd_definitions(a):
    print(definitions_text())
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("explore")
    e.add_argument("--base", default="h1", choices=["h1", "m1"])
    e.add_argument("--symbols")
    sub.add_parser("definitions")
    a = p.parse_args()
    sys.exit({"explore": cmd_explore, "definitions": cmd_definitions}[a.cmd](a))


if __name__ == "__main__":
    main()
