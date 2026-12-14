#!/usr/bin/env python3
"""ラインを抜けたら抜けた向きに入る売買の損益(2026-12-14に定義を確認)。線は lines.py と同じ。

  python breaks.py run

線: 月足・週足・日足・4時間足の山・谷から、斜めの線と水平の線(lines.py と同じ。確定した時から次の山(谷)が確定するまで使う)。
  高値の線を上に抜けたら買い、安値の線を下に抜けたら売り(逆向きの抜けは測らない)。1本の線につき最初に抜けた1回。
  抜けた = 1本前の1時間足の終値が線の内側で、線を1pt(円の組は0.001、ドルの組は0.00001)でも越えた。
入り方:
  1. 抜けた瞬間: 線+1pt で入る(1時間足の始値で既に越えていれば始値)。
  2. 抜けた足の終値: 線を引いた足の終値が線を越えた(1本前の終値は内側)足の終値で入る。
  3. 下の足の調整後のブレイク: 抜けた瞬間の後、1つ下の足(月足→週足、週足→日足、日足→4時間足、4時間足→1時間足)が、
     抜けた足からの最高値(売りは最安値)に対して、抜けた足からの最安値との差の38.2%以上(ヒゲ込み)調整し、その後に
     最高値を1ptでも越えた瞬間に入る。それまでに損切りの条件に当たったら取り消し。期限なし。
  4. 線の足のトレンド: 3が成立した時点で、線を引いた足のトレンドが抜けた向きなら、そのまま3と同じ値で入る。
     逆なら、線を引いた足のトレンドが抜けた向きに転換した瞬間に入る。それまでに損切りの条件に当たったら取り消し。
損切り(線の反対側。斜めの線はその時点の線の値):
  瞬間: 線−余裕 を1ptでも越えて戻った瞬間(1時間足の安値・高値)。入った1時間足の中は、終値が損切りの値の外なら損切り。
  終値: 線を引いた足の終値が 線−余裕 の外に戻ったら、その終値。
  余裕: 0、または線を引いた足の平均の値幅(14本)の10%。
決済(損切りと、早く来たほう。同じ時は損切り):
  線の足のトレンド転換 / 下の足のトレンド転換: 入った後に、その足のトレンドが反対に転換した瞬間(転換の値)。
  追いかけ: 日足の終値の、入った日からの最も有利な値から、ATR(14日、入る前日まで)の1倍戻したら、その終値。最長40日(40本目の終値)。
トレンド(各時間足、ヒゲ込み。上昇の場合。下降は逆):
  - 上昇の波 安値S→最高値E。Eから(E−S)の38.2%以上下げたら調整(その最安値P)。調整の後にEを越えたら、Pを新しいSとして伸びが続く
    (Pが守る安値になる)。守る安値を1ptでも割ったら下降に転換(新しい波は 転換前の最高値→割った足の安値)。
  - 守る安値がない(転換後の最初の波)ときにSを割ったら全戻し(転換ではない)。全戻しの後、陽線(下降の場合は陰線)を付け、
    最安値Lから(E−L)の38.2%以上戻した後に、Lを1ptでも割ったら下降に転換(戻した最高値が守る高値)。戻す前にEを越えたら、Lを守る安値として上昇が続く。
  - 1本の足で高値と安値の両方が動いたときは、陽線なら安値→高値、陰線なら高値→安値の順とする。転換の時刻は、その足の中で
    転換の値に触れた最初の1時間足。
比べる相手: 線ごとに、線を使い始めてから5〜10本後(線を引いた足)に、同じ傾き・同じ距離(使い始めた時点の終値から線まで)の偽の線を作り、
  同じ期間だけ使って、同じ売買をする(4回)。差の t 値 =(実際の平均 − 偽の線の平均)÷ 標準誤差。
売買: 1組・1つの設定につき同時に1つだけ(持っている間の合図は見送る)。コストはOANDAプロコースのスプレッド(往復で1回分)。スワップなし。
  中値で計算。レバレッジなし。6組に資金を等しく分け、組ごとに複利。期間は入った時刻で 2003〜2013年 / 2014〜2025年。
出力: logs/breaks.csv(全ての設定)と画面への要約。
"""
import argparse
import csv
import os
import sqlite3
import sys
import time

import numpy as np

import lines as X
import research as R
import trades as TR

LINE_TFS = ("月足", "週足", "日足", "4時間足")
LOWER = {"月足": "週足", "週足": "日足", "日足": "4時間足", "4時間足": "1時間足"}
ENTRIES = ("抜けた瞬間", "抜けた足の終値", "下の足の調整後のブレイク", "線の足のトレンド")
STOPS = (("瞬間", 0.0), ("瞬間", 0.1), ("終値", 0.0), ("終値", 0.1))
EXITS = ("線の足のトレンド転換", "下の足のトレンド転換", "追いかけ")
RATIO = 0.382
NF = 4
FAKE_U = (5, 10)
CHASE_ATR, CHASE_DAYS, ATR_N = 1.0, 40, 14
BIG = np.iinfo(np.int64).max


def pt_of(sym):
    return 0.001 if sym.endswith("JPY") else 0.00001


# ---------- トレンド ----------
def trend_events(B, pt):
    """[(足の番号, 新しい向き, 転換の値)]。B: o h l c の足"""
    o, h, l, c = B["o"], B["h"], B["l"], B["c"]
    n = len(h)
    ev = []
    if n < 2:
        return ev
    d = 1
    S, E = l[0], h[0]                      # 以下、向き d を掛けた値(大きいほど有利)
    adj, P, prot = False, 0.0, None
    fr, L, Q, bull, rb = False, 0.0, None, False, False
    for k in range(1, n):
        lo_first = c[k] > o[k]
        changed = False
        for side in ((0, 1) if lo_first else (1, 0)):          # 0: 安値、1: 高値
            x = l[k] if side == 0 else h[k]
            fav = (side == 1) == (d == 1)
            v = d * x
            if fav:
                if fr:
                    if v > E:
                        prot, S, E, adj, fr = L, L, v, False, False
                    else:
                        Q = v if Q is None else max(Q, v)
                        if d * (c[k] - o[k]) > 0:
                            bull = True
                        if bull and Q - L >= RATIO * (E - L):
                            rb = True
                elif v > E:
                    if adj:
                        prot, S, adj = P, P, False
                    E = v
            else:
                if fr:
                    if v < L:
                        if rb:
                            ev.append((k, -d, d * L - d * pt))
                            nd = -d
                            S, E, prot = -Q, -v, -Q
                            d, adj, fr, Q, bull, rb = nd, False, False, None, False, False
                            changed = True
                        else:
                            L, Q, bull = v, None, False
                elif prot is not None and v < prot:
                    ev.append((k, -d, d * prot - d * pt))
                    nd = -d
                    S, E = -E, -v
                    d, adj, prot, fr = nd, False, None, False
                    changed = True
                else:
                    if not adj and v <= E - RATIO * (E - S):
                        adj, P = True, v
                    elif adj:
                        P = min(P, v)
                    if prot is None and v < S:
                        fr, L, Q, bull, rb = True, v, None, False, False
            if changed:
                break
    return ev


def hour_of_touch(H, hs, he, lvl, up):
    """足の中で、値 lvl に触れた最初の1時間足(上向き: 高値>=lvl、下向き: 安値<=lvl)"""
    if up:
        idx = np.flatnonzero(H["h"][hs:he] >= lvl)
    else:
        idx = np.flatnonzero(H["l"][hs:he] <= lvl)
    return hs + int(idx[0]) if len(idx) else hs


def events_hours(H, B, pt):
    """転換の(時刻の1時間足の番号, 値)を、新しい向き(+1/-1)ごとに"""
    out = {1: ([], []), -1: ([], [])}
    for k, nd, lvl in trend_events(B, pt):
        i = hour_of_touch(H, B["hs"][k], B["he"][k], lvl, nd == 1)
        p = max(H["o"][i], lvl) if nd == 1 else min(H["o"][i], lvl)
        out[nd][0].append(i)
        out[nd][1].append(p)
    return {nd: (np.array(a, dtype=np.int64), np.array(b, dtype=np.float64)) for nd, (a, b) in out.items()}


def trend_at(EV, i):
    """1時間足 i の前までの転換で決まる向き(0=まだない)"""
    ku = int(np.searchsorted(EV[1][0], i, side="left")) - 1
    kd = int(np.searchsorted(EV[-1][0], i, side="left")) - 1
    tu = EV[1][0][ku] if ku >= 0 else -1
    td = EV[-1][0][kd] if kd >= 0 else -1
    if tu < 0 and td < 0:
        return 0
    return 1 if tu > td else -1


def next_event(EV, nd, i, inclusive=False):
    a = EV[nd][0]
    k = int(np.searchsorted(a, i, side="left" if inclusive else "right"))
    return (int(a[k]), float(EV[nd][1][k])) if k < len(a) else (None, None)


# ---------- 材料 ----------
def prepare(H, sym):
    pt = pt_of(sym)
    H = dict(H, te=H["t0"] + 3600)
    B = {"1時間足": dict(H, hs=np.arange(len(H["t0"])), he=np.arange(len(H["t0"])) + 1)}
    for tf in ("4時間足", "日足", "週足", "月足"):
        b = X.bars(H, tf)
        b["hs"] = np.searchsorted(H["t0"], b["t0"])
        b["he"] = np.searchsorted(H["t0"], b["te"])
        B[tf] = b
    EV = {tf: events_hours(H, B[tf], pt) for tf in B}
    D = B["日足"]
    pc = np.r_[D["c"][0], D["c"][:-1]]
    tr = np.maximum(D["h"], pc) - np.minimum(D["l"], pc)
    cs = np.r_[0.0, np.cumsum(tr)]
    atr = np.full(len(tr), np.nan)
    atr[ATR_N:] = (cs[ATR_N:-1] - cs[:-ATR_N - 1]) / ATR_N          # 足kの前日までの14本
    return {"H": H, "B": B, "EV": EV, "atr": atr, "pt": pt, "spread": TR.OANDA[sym], "rng": {tf: B[tf]["h"] - B[tf]["l"] for tf in B}}


def first_idx(cond_fn, start, end, step=256):
    """cond_fn(a, b) が返す真偽の配列(a〜b-1)で、最初に真になる番号(なければ None)"""
    a = start
    while a < end:
        b = min(end, a + step)
        m = cond_fn(a, b)
        idx = np.flatnonzero(m)
        if len(idx):
            return a + int(idx[0])
        a, step = b, step * 4
    return None


# ---------- 1本の線 ----------
def stop_times(M, LB, ln, d, buf, i_from, entry_hour, k_from):
    """損切り(瞬間: 1時間足の番号と値、終値: 1時間足の番号(終値の後の足)と値)。i_from から(entry_hour は入った足の扱い)"""
    H = M["H"]
    pt = M["pt"]
    n = len(H["t0"])
    res = {}
    # 瞬間
    def cond(a, b):
        lv = X.line_val(ln, H["te"][a:b]) - d * buf
        return (H["l"][a:b] <= lv - pt) if d == 1 else (H["h"][a:b] >= lv + pt)
    i = None
    if entry_hour is not None:
        lv0 = X.line_val(ln, H["te"][entry_hour]) - d * buf
        if d * (H["c"][entry_hour] - lv0) < 0:
            i, p = entry_hour, lv0 - d * pt
    if i is None:
        i = first_idx(cond, i_from, n)
        if i is not None:
            lvi = X.line_val(ln, H["te"][i]) - d * buf - d * pt
            p = min(H["o"][i], lvi) if d == 1 else max(H["o"][i], lvi)
    res["瞬間"] = (i, p) if i is not None else (None, None)
    # 終値
    nb = len(LB["c"])
    def condc(a, b):
        lv = X.line_val(ln, LB["te"][a:b]) - d * buf
        return d * (LB["c"][a:b] - lv) < 0
    k = first_idx(condc, k_from, nb, step=16)
    res["終値"] = (int(LB["he"][k]), float(LB["c"][k])) if k is not None else (None, None)
    return res


def wave_entry(M, LoB, d, ib, i_stop):
    """入り方3: 抜けた1時間足 ib の後、下の足の調整(38.2%)の後のブレイクの(1時間足の番号, 値)。i_stop より前だけ"""
    H, pt = M["H"], M["pt"]
    m0 = int(np.searchsorted(LoB["he"], ib, side="right"))        # ib を含む下の足
    nb = len(LoB["h"])
    if m0 >= nb:
        return None, None
    fav = LoB["h"] if d == 1 else LoB["l"]
    adv = LoB["l"] if d == 1 else LoB["h"]
    # 抜けた足は、抜けた1時間足以降だけを使う
    a0, e0 = ib, LoB["he"][m0]
    E = d * (H["h"][a0:e0].max() if d == 1 else H["l"][a0:e0].min())
    S = d * (H["l"][a0:e0].min() if d == 1 else H["h"][a0:e0].max())
    adj = False
    lim = i_stop if i_stop is not None else BIG
    for m in range(m0 + 1, nb):
        if LoB["hs"][m] >= lim:
            return None, None
        F, A = d * fav[m], d * adv[m]
        if adj and F >= E + pt:
            lvl = d * (E + pt)
            i = hour_of_touch(H, LoB["hs"][m], LoB["he"][m], lvl, d == 1)
            if i >= lim:
                return None, None
            p = max(H["o"][i], lvl) if d == 1 else min(H["o"][i], lvl)
            return i, p
        if not adj and A <= E - RATIO * (E - S):
            adj = True
        if F > E:
            E = F
        if A < S:
            S = A
    return None, None


def trade_exit(M, ie, pe, d, i_stop, p_stop, ex, LT, LoT):
    """決済の(1時間足の番号, 値)。損切りと比べて早いほう(同じなら損切り)"""
    H = M["H"]
    n = len(H["t0"])
    if ex == "追いかけ":
        D = M["B"]["日足"]
        k0 = int(np.searchsorted(D["he"], ie, side="right"))
        if k0 >= len(D["c"]) or not M["atr"][k0] > 0:
            ix, px = n - 1, H["c"][n - 1]
        else:
            k1 = min(k0 + CHASE_DAYS, len(D["c"]))
            cc = D["c"][k0:k1]
            best = np.maximum.accumulate(cc) if d == 1 else np.minimum.accumulate(cc)
            hit = np.flatnonzero(d * (best - cc) >= CHASE_ATR * M["atr"][k0])
            k = k0 + int(hit[0]) if len(hit) else k1 - 1
            ix, px = int(min(D["he"][k], n - 1)), float(D["c"][k])
    else:
        EV = M["EV"][LT if ex == "線の足のトレンド転換" else LoT]
        ix, px = next_event(EV, -d, ie)
        if ix is None:
            ix, px = n - 1, H["c"][n - 1]
    if i_stop is not None and i_stop <= ix:
        return i_stop, p_stop, True
    return ix, px, False


def line_trades(M, LT, ln, d, rng_avg):
    """1本の線の、全ての(入り方, 損切り, 決済)の売買: {(入り方, 損切り, 余裕, 決済): (入った1時間足, 決済の1時間足, 損益)}"""
    H, pt = M["H"], M["pt"]
    LB = M["B"][LT]
    LoT = LOWER[LT]
    a, b = ln[0], ln[1]
    out = {}
    i0 = int(np.searchsorted(H["t0"], a, side="left"))
    i1 = int(np.searchsorted(H["t0"], b, side="left"))
    if i0 < 1 or i1 <= i0:
        return out
    W = X.width_at(LB, rng_avg, int(a), ln, None)
    if W is None:
        return out
    # 抜けた瞬間
    def cond(a_, b_):
        lv = X.line_val(ln, H["te"][a_:b_])
        lvp = X.line_val(ln, H["te"][a_ - 1:b_ - 1])
        if d == 1:
            return (H["c"][a_ - 1:b_ - 1] < lvp) & (H["h"][a_:b_] >= lv + pt)
        return (H["c"][a_ - 1:b_ - 1] > lvp) & (H["l"][a_:b_] <= lv - pt)
    ib = first_idx(cond, i0, i1)
    # 抜けた足の終値
    k0 = int(np.searchsorted(LB["t0"], a, side="left"))
    k1 = int(np.searchsorted(LB["t0"], b, side="left"))
    kb = None
    if k0 >= 1 and k1 > k0:
        def condc(a_, b_):
            lv = X.line_val(ln, LB["te"][a_:b_])
            lvp = X.line_val(ln, LB["te"][a_ - 1:b_ - 1])
            return (d * (LB["c"][a_ - 1:b_ - 1] - lvp) < 0) & (d * (LB["c"][a_:b_] - lv) > 0)
        kb = first_idx(condc, k0, k1, step=16)
    if ib is None and kb is None:
        return out
    cost = M["spread"]
    EVL = M["EV"][LT]
    for sb, bf in STOPS:
        buf = bf * W
        ent = {}
        if ib is not None:
            st = stop_times(M, LB, ln, d, buf, ib + 1, ib, int(np.searchsorted(LB["he"], ib, side="right")))
            i_s, p_s = st[sb]
            lvl = X.line_val(ln, H["te"][ib]) + d * pt
            pe = max(H["o"][ib], lvl) if d == 1 else min(H["o"][ib], lvl)
            ent["抜けた瞬間"] = (ib, pe, i_s, p_s)
            i3, p3 = wave_entry(M, M["B"][LoT], d, ib, i_s)
            if i3 is not None:
                ent["下の足の調整後のブレイク"] = (i3, p3, i_s, p_s)
                if trend_at(EVL, i3) == d:
                    ent["線の足のトレンド"] = (i3, p3, i_s, p_s)
                else:
                    i4, p4 = next_event(EVL, d, i3, inclusive=True)
                    if i4 is not None and (i_s is None or i4 < i_s):
                        ent["線の足のトレンド"] = (i4, p4, i_s, p_s)
        if kb is not None:
            ie = int(LB["he"][kb])
            if ie < len(H["t0"]):
                st = stop_times(M, LB, ln, d, buf, ie, None, kb + 1)
                i_s, p_s = st[sb]
                ent["抜けた足の終値"] = (ie, float(LB["c"][kb]), i_s, p_s)
        for en, (ie, pe, i_s, p_s) in ent.items():
            for ex in EXITS:
                ix, px, _ = trade_exit(M, ie, pe, d, i_s, p_s, ex, LT, LoT)
                if ix < ie:
                    ix = ie
                r = d * (px - pe) / pe - cost / pe
                out[(en, sb, bf, ex)] = (ie, ix, r)
    return out


def line_dirs(LB, kind):
    """make_lines と同じ順の線に、高値の線(+1)・安値の線(-1)を付ける"""
    lns = X.make_lines(LB, kind)
    n1 = len(X.pivots(LB, 1)) - (0 if kind == "水平" else 1)
    n1 = max(n1, 0)
    return [(ln, 1 if j < n1 else -1) for j, ln in enumerate(lns)]


def fake_line(LB, ln, rng):
    """線を使い始めてから5〜10本後に、同じ傾き・同じ距離の偽の線"""
    ka = int(np.searchsorted(LB["te"], ln[0], side="left"))
    if ka >= len(LB["te"]):
        return None
    u = int(rng.integers(FAKE_U[0], FAKE_U[1] + 1))
    kf = ka + u
    if kf >= len(LB["te"]):
        return None
    d0 = X.line_val(ln, LB["te"][ka]) - LB["c"][ka]
    af = int(LB["te"][kf])
    off = LB["c"][kf] + d0 - X.line_val(ln, af)
    return (af, af + (ln[1] - ln[0]), ln[2], ln[3] + off, ln[4], ln[5] + off, ln[6])


def symbol_trades(M, nf=NF, rng=None):
    """{(線の足, 種類, 入り方, 損切り, 余裕, 決済): [実際の売買のリスト, 偽の線1, ...]} 売買 = (入った, 決済, 損益)"""
    res = {}
    for LT in LINE_TFS:
        LB = M["B"][LT]
        rng_avg = M["rng"][LT]
        for kind in X.KINDS:
            for ln, d in line_dirs(LB, kind):
                lines_ = [ln] + [fake_line(LB, ln, rng) for _ in range(nf)]
                for r, l2 in enumerate(lines_):
                    if l2 is None:
                        continue
                    for key, tr in line_trades(M, LT, l2, d, rng_avg).items():
                        res.setdefault((LT, kind) + key, [[] for _ in range(nf + 1)])[r].append(tr)
    return res


def sequential(trs):
    """同時に1つだけ(入った順に、持っている間は見送る)"""
    out, last = [], -1
    for ie, ix, r in sorted(trs):
        if ie <= last:
            continue
        out.append((ie, ix, r))
        last = ix
    return out


# ---------- 集計 ----------
def summarize(per_sym, t_of, per):
    """per_sym: {銘柄: 売買のリスト}。期間 per の(回数, 平均bps, t値, 勝率, 平均保有日数, 年率, 損益の配列)"""
    _, p0, p1 = per
    rs, hold, wealth = [], [], []
    for sym, trs in per_sym.items():
        t0 = t_of[sym]
        w = 1.0
        for ie, ix, r in trs:
            if p0 <= t0[ie] < p1:
                rs.append(r)
                hold.append((t0[ix] - t0[ie]) / 86400)
                w *= 1 + r
        wealth.append(w)
    rs = np.array(rs)
    n = len(rs)
    yrs = (p1 - p0) / (365.25 * 86400)
    cagr = (np.mean(wealth) ** (1 / yrs) - 1) if wealth else 0.0
    if n == 0:
        return 0, 0.0, 0.0, 0.0, 0.0, cagr, rs
    sd = rs.std(ddof=1) if n > 1 else 0.0
    t = rs.mean() / (sd / np.sqrt(n)) if sd > 0 else 0.0
    return n, rs.mean() * 1e4, t, (rs > 0).mean() * 100, float(np.mean(hold)), cagr, rs


def t_diff(a, b):
    if len(a) < 2 or len(b) < 2:
        return 0.0
    se = np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    return float((a.mean() - b.mean()) / se) if se > 0 else 0.0


def conv(c):
    """年率 → 月・日・時間あたり(暦)"""
    g = 1 + c
    return c * 100, (g ** (1 / 12) - 1) * 100, (g ** (1 / 365.25) - 1) * 100, (g ** (1 / 8766) - 1) * 100


def evaluate(allres, t_of, nf):
    rows = []
    keys = sorted({k for res in allres.values() for k in res})
    for key in keys:
        for per in X.PERS:
            real = {s: sequential(res.get(key, [[]] * (nf + 1))[0]) for s, res in allres.items()}
            n, m, t, wr, hd, cagr, rs = summarize(real, t_of, per)
            fk_rs, fk_c, fk_m = [], [], []
            for r in range(1, nf + 1):
                fk = {s: sequential(res[key][r]) if key in res else [] for s, res in allres.items()}
                fn, fm, _, _, _, fc, frs = summarize(fk, t_of, per)
                fk_rs.append(frs)
                fk_c.append(fc)
            frs = np.concatenate(fk_rs) if fk_rs else np.array([])
            rows.append({"線の足": key[0], "種類": key[1], "入り方": key[2], "損切り": key[3], "余裕": key[4], "決済": key[5],
                         "期間": per[0], "回数": n, "平均bps": round(m, 2), "t値": round(t, 2), "勝率%": round(wr, 1),
                         "平均保有日": round(hd, 1), "年率%": round(cagr * 100, 2),
                         "偽の線の平均bps": round(frs.mean() * 1e4, 2) if len(frs) else 0.0,
                         "偽の線の年率%": round(float(np.median(fk_c)) * 100, 2) if fk_c else 0.0,
                         "偽の線との差のt値": round(t_diff(rs, frs), 2)})
    return rows


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    t_s = time.time()
    allres, t_of = {}, {}
    for si, sym in enumerate(TR.SYMS):
        try:
            H = X.load_hourly(con, sym)
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        M = prepare(H, sym)
        allres[sym] = symbol_trades(M, NF, np.random.default_rng(71 + si))
        t_of[sym] = M["H"]["t0"]
        print(f"  {sym}: 完了({time.time() - t_s:.0f}秒)", flush=True)
    rows = evaluate(allres, t_of, NF)
    os.makedirs("logs", exist_ok=True)
    out = a.out
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\n全ての設定: {out}(コスト込み・スワップなし・レバレッジなし)")
    print("両方の期間で、平均がプラスで、偽の線との差のt値が2以上の設定:")
    by = {}
    for r in rows:
        by.setdefault(tuple(r[k] for k in ("線の足", "種類", "入り方", "損切り", "余裕", "決済")), {})[r["期間"]] = r
    hit = 0
    for key, v in by.items():
        if len(v) == 2 and all(x["平均bps"] > 0 and x["偽の線との差のt値"] >= 2 and x["回数"] >= 30 for x in v.values()):
            hit += 1
            print(f"  {'・'.join(map(str, key[:4]))}・余裕{key[4]:g}・{key[5]}")
            for p, x in v.items():
                y, mo, dy, hr = conv(x["年率%"] / 100)
                print(f"    {p} {x['回数']}回 平均{x['平均bps']:+.1f}bps(偽の線{x['偽の線の平均bps']:+.1f}) t{x['t値']:+.1f} 差t{x['偽の線との差のt値']:+.1f} "
                      f"勝率{x['勝率%']:.0f}% 保有{x['平均保有日']:.1f}日 複利 年{y:+.1f}% 月{mo:+.2f}% 日{dy:+.3f}% 時{hr:+.4f}%(偽の線 年{x['偽の線の年率%']:+.1f}%)")
    if not hit:
        print("  なし")
    print("\n線の足・入り方ごとの、最も良い設定(両方の期間の平均bpsの小さいほうで選ぶ):")
    for LT in LINE_TFS:
        for en in ENTRIES:
            cands = [(min(x["平均bps"] for x in v.values()), key, v) for key, v in by.items()
                     if key[0] == LT and key[2] == en and len(v) == 2 and all(x["回数"] >= 30 for x in v.values())]
            if not cands:
                continue
            _, key, v = max(cands, key=lambda z: z[0])
            print(f"  {LT}・{en}: {key[1]}・損切り{key[3]}・余裕{key[4]:g}・{key[5]}")
            for p, x in v.items():
                print(f"    {p} {x['回数']}回 平均{x['平均bps']:+.1f}bps(偽の線{x['偽の線の平均bps']:+.1f}) 差t{x['偽の線との差のt値']:+.1f} "
                      f"勝率{x['勝率%']:.0f}% 保有{x['平均保有日']:.1f}日 年{x['年率%']:+.1f}%(偽の線{x['偽の線の年率%']:+.1f}%)")
    print(f"\n({time.time() - t_s:.0f}秒)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run")
    r.add_argument("--out", default="logs/breaks.csv")
    a = ap.parse_args()
    return cmd_run(a)


if __name__ == "__main__":
    sys.exit(main())
