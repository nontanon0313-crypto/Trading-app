#!/usr/bin/env python3
"""押し目買い・戻り売り(株・CFDの research_long/hold_dip.py をFXに合わせたもの)。

  python dip.py run --tf d1            # FREDの日足: 2003〜2011年(探索) / 2012〜2020年(確認) / 2021〜2025年(確認2)
  python dip.py run --tf h1 [--old]    # 1時間足: 2021〜2023年 / 2024〜2025年(--old は 2003〜2011年 / 2012〜2020年)
  python dip.py run --tf m5            # 5分足(1分足から作る): 2021〜2023年 / 2024〜2025年
  python dip.py addon [--old]          # 今の手法A・B(日足)に、押し目・戻りの間だけ量を上乗せする
  python dip.py tfcompare              # 日足・4時間足・1時間足・15分足・5分足で、スプレッドを引く前と後の1日あたりの損益を比べる
                                       # (2021〜2023 / 2024〜2025年、日足は1時間足から作り9時に約定。5つの時間足がそろった組だけ)
  python dip.py check --tf m5 --cfg 押し目買い,20,ATR2,更新 [--ncal 50]   # 1つの設定だけ補正の回数を増やして測り直す

定義(ご確認いただいた内容。結果を見る前に固定):
  - 押し目の合図(終値で判定、次の足で約定): 直近250本の終値の高値を更新した後の最初の押し目だけ(1回の上昇につき1回)。
    終値が L 本の平均より上(L = 20 / 50 / 200)、終値が高値から 深さ 以上下げている。
    深さ = 1% / 2% / 3%(高値に対して)、または ATR(14本)の 1 / 2 / 3 倍。
    高値の更新から合図までの間に終値が L 本の平均以下になったら、流れが途切れたとして次の高値の更新まで待つ。
    「高値の更新」= 終値が直前250本の終値の最高値以上。高値 = 最後に更新した終値。
  - 戻りの合図: 上の上下を逆にしたもの(250本の安値の更新の後の最初の戻り、L 本の平均より下、安値から 深さ 以上戻す)。
  - 終わり: 「更新」(押し目は、合図の足までの250本の終値の最高値を、約定後の足の終値が上回る(以上)。戻りは最安値を下回る(以下))
    の次の足 / 約定から 10 / 20 / 60 本後。更新が来なければ期間の最後の足で決済。
  - 価格: 1時間足・5分足はDukascopyの中値(売値と買値の平均)。約定は次の足の始値。売買禁止(trades.py と同じ: 毎日4〜9時・
    指標の時刻・年末年始・スプレッド2倍)の足は、禁止でない最初の足の始値まで待つ(入りも決済も。trades.py の B と同じ)。
    日足はFREDの日足(ニューヨーク正午、1日1本)で、合図の次の日の値で約定。年末年始(12/24〜1/3)には入らない(決済はする)。
    ATR は、1時間足・5分足は高値・安値・終値の14本平均(patterns.atr_sma、中値)、FREDの日足は終値の変化の大きさの14日平均。
  - コスト: OANDA NYサーバー・プロコースのスプレッドを1回の売買で1回分。スワップは含めない(タイミングの評価)。
  - 1回ごとの成績: 合図ごとに1回(重なりを許す)。損益は bps(レバレッジなし)。
  - 複利(時給・日給・月給・年給): 6組に資金を等しく分け、組ごとに、持っていない時の合図だけで売買し(重ならない)、
    1回ごとに複利で積み重ねる。期間の暦の長さで年率にし、1か月・1日・1時間に換算する。
  - ランダムとの比較(200回): 組・期間ごとに、合図の位置を、合図どうしの間隔を保ったまま期間内(250本の履歴がある足から)で
    ランダムな幅だけずらした足で入り、それぞれ実際の売買と同じ本数だけ持つ(端は反対側に回す。同じ回数・同じ向き・同じ保有の長さ)。
    1回あたりの損益の平均が、実際以上になった割合を「偶然の確率」とする。
  - 偶然の目安: 同じ組・期間の価格の、1本ごとの変化率の順番だけをランダムに並べ替えた価格(値動きの大きさ・期間全体の動きは同じで、
    合図に意味がない価格)で、同じ検証(合図・売買・ずらしたランダムとの比較)を2回行い、偶然の確率5%以下・95%以上の数の平均を並べる。
    理由(模擬のランダムウォークで確認、selftest_dip.py): 合図は高値・安値の更新の近くで出るため、同じ価格の上でずらした足と比べると、
    合図に意味がなくても偶然の確率が偏る(日足の長い保有では95%以上が多く、「更新」では5%以下が多い)。偏りの大きさは時間足・
    保有の長さで変わるため、5%という固定の目安ではなく、同じ検証を意味のない価格で行った数と比べる。
    選んだ設定(と探索・確認の両方で5%以下の設定、最大4つ)は、並べ替えた価格で同じ検証を20回(5分足は10回)行い、
    その偶然の確率が実際以下だった割合を「補正した偶然の確率」とする(判断はこちらで行う)。
    理由(模擬のランダムウォークで確認): 合図は上昇の途中などに固まって出るため、1本ずつ別々にランダムに選ぶと偶然の確率が
    低すぎ・高すぎに出る(5%以下・95%以上がそれぞれ10%・14%)。また「更新」の決まりのままランダムな足で入ると、高値から遠い足で
    入って長く持つため比べられない(ほぼ常にランダムが上になる)。保有の長さを揃えてずらす形で、目安の5%前後になる(selftest_dip.py)。
  - 選び方: 時間足と押し目・戻りごとに、探索期間で30回以上の設定のうち、複利の年率が最も高い1つ。確認期間は同じ設定を測る。
    偶然の目安: 偶然の確率5%以下の数を、探索期間は「30回以上の設定の数×5%」、両方の期間は「×5%×5%」と並べる。
  - 上乗せ(addon): 今の手法A・B(daily_pf.py と同じ決まり。1時間足から作った日足、約定は通常9時)に、押し目の合図で
    重み w(1 / 2)の買い(戻りは売り)を加える(日足の合図・決済は上と同じ。終わりの本数は日数)。重ならない(持っている間の合図は使わない)。
    両建てはしない: その日のA+Bが逆向きなら、その日の上乗せは0。年末年始の前の日に決済。
    倍率は daily_pf.py と同じ規則(探索期間で最悪の清算割合が50%以下のうち複利(スワップあり)が最も高い倍率)で、
    上乗せなし(今の方法)と比べる。最も良い上乗せは、合図の位置を上と同じようにずらした200回(保有の長さも同じ)とも比べる
    (倍率は同じ規則で選び直す)。
出力: 画面への要約と results/dip_<時間足>[_old].csv(設定×期間ごと)。
"""
import argparse
import csv
import math
import os
import sqlite3
import sys
import time

import numpy as np

import carry_trend as CT
import choose as C
import daily_pf as DP
import patterns as P
import research as R
import trades as TR

LOOK = 250
LS = (20, 50, 200)
DEPTHS = (("%", 0.01), ("%", 0.02), ("%", 0.03), ("ATR", 1.0), ("ATR", 2.0), ("ATR", 3.0))
ENDS = ("更新", 10, 20, 60)
KINDS = ("押し目買い", "戻り売り")
WEIGHTS = (1, 2)
NREP = 200
NNULL = 2           # 値動きの順番を並べ替えた価格で同じ検証をする回数(偶然の目安)
NCAL = {"d1": 20, "h1": 20, "m5": 10}   # 選んだ設定の偶然の確率を補正するための回数
MIN_N = 30
JST = 9 * 3600
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")


def depth_name(dp):
    return f"{dp[1] * 100:g}%" if dp[0] == "%" else f"ATR{dp[1]:g}倍"


def cfg_name(kind, L, dp, end):
    return f"{kind} 平均{L}本 深さ{depth_name(dp)} 終わり{end if end == '更新' else str(end) + '本'}"


# ---------- 区間の検索(まとめて) ----------
class FirstLE:
    """a[j] <= v となる最初の j >= lo(なければ n)を、多数の (lo, v) について一度に求める"""

    def __init__(self, a):
        a = np.asarray(a, dtype=np.float64)
        self.n = len(a)
        self.t = [a]
        k = 1
        while 2 * k <= self.n:
            p = self.t[-1]
            self.t.append(np.minimum(p[:-k], p[k:]))
            k *= 2

    def query(self, lo, v):
        pos = np.asarray(lo, dtype=np.int64).copy()
        v = np.broadcast_to(np.asarray(v, dtype=np.float64), pos.shape)
        for k in range(len(self.t) - 1, -1, -1):
            L = 1 << k
            tk = self.t[k]
            ok = pos + L <= self.n
            idx = np.where(ok, pos, 0)
            skip = ok & (tk[np.minimum(idx, len(tk) - 1)] > v)
            pos = np.where(skip, pos + L, pos)
        return pos


def rolling_mean(x, L):
    out = np.full(len(x), np.nan)
    if len(x) >= L:
        cs = np.cumsum(np.r_[0.0, x])
        out[L - 1:] = (cs[L:] - cs[:-L]) / L
    return out


def rolling_ext(x, L, fn):
    """x[i-L+1..i] の最大(最小)。足りなければ nan"""
    out = np.full(len(x), np.nan)
    if len(x) >= L:
        w = np.lib.stride_tricks.sliding_window_view(x, L)
        out[L - 1:] = fn(w, axis=1)
    return out


# ---------- 合図 ----------
def prep_symbol(c, atr):
    """銘柄ごとに1回だけ計算する材料"""
    n = len(c)
    hi250 = rolling_ext(c, LOOK, np.max)
    lo250 = rolling_ext(c, LOOK, np.min)
    prev_hi = np.r_[np.nan, hi250[:-1]]                       # 直前250本の最高値
    prev_lo = np.r_[np.nan, lo250[:-1]]
    with np.errstate(invalid="ignore"):
        new_hi = np.where(np.isnan(prev_hi), False, c >= prev_hi)
        new_lo = np.where(np.isnan(prev_lo), False, c <= prev_lo)
    ma = {L: rolling_mean(c, L) for L in LS}
    q = {"c": c, "atr": atr, "hi250": hi250, "lo250": lo250, "n": n,
         "new": {1: np.flatnonzero(new_hi), -1: np.flatnonzero(new_lo)},
         "fc": FirstLE(c), "fnc": FirstLE(-c)}
    # 流れの途切れ: 押し目は c <= 平均(平均がまだない足も途切れ扱い)、戻りは c >= 平均
    brk = {}
    for L in LS:
        d = c - ma[L]
        d = np.where(np.isnan(d), -np.inf, d)
        brk[(1, L)] = FirstLE(d)                               # c - ma <= 0
        brk[(-1, L)] = FirstLE(np.where(np.isinf(d), -np.inf, -d))   # ma - c <= 0
    q["brk"] = brk
    a = np.where(np.isnan(atr), np.inf, atr)
    q["fatr"] = {}
    for kind, k in DEPTHS:
        if kind == "ATR":
            q["fatr"][(1, k)] = FirstLE(c + k * a)              # c + k*atr <= 高値
            q["fatr"][(-1, k)] = FirstLE(-(c - k * a))          # c - k*atr >= 安値 → -(c - k*atr) <= -安値
    return q


def base_q(c, atr):
    n = len(c)
    hi250 = rolling_ext(c, LOOK, np.max)
    lo250 = rolling_ext(c, LOOK, np.min)
    prev_hi, prev_lo = np.r_[np.nan, hi250[:-1]], np.r_[np.nan, lo250[:-1]]
    with np.errstate(invalid="ignore"):
        new = {1: np.flatnonzero(np.where(np.isnan(prev_hi), False, c >= prev_hi)),
               -1: np.flatnonzero(np.where(np.isnan(prev_lo), False, c <= prev_lo))}
    return {"c": c, "atr": atr, "hi250": hi250, "lo250": lo250, "n": n, "new": new, "fc": FirstLE(c), "fnc": FirstLE(-c)}


def add_tables(q, d, L, ks):
    c = q["c"]
    a = np.where(np.isnan(q["atr"]), np.inf, q["atr"])
    q["fatr"] = {(d, k): FirstLE(c + k * a if d == 1 else -(c - k * a)) for k in ks}
    dd = c - rolling_mean(c, L)
    dd = np.where(np.isnan(dd), -np.inf, dd)
    q["brk"] = {(d, L): FirstLE(dd if d == 1 else np.where(np.isinf(dd), -np.inf, -dd))}


def one_config(c, atr, D, start, cf, rng):
    """1つの設定だけ: (損益の合計, 回数, ランダムの損益の合計と回数)"""
    kind, L, dp, end = cf
    d = 1 if kind == "押し目買い" else -1
    q = base_q(c, atr)
    add_tables(q, d, L, [dp[1]] if dp[0] == "ATR" else [])
    sig = signals(q, d, L, dp)
    sig = kept(q, D, sig[sig >= start])
    e, x, r = trades(q, D, sig, d, end)
    rnd = np.zeros((2, NREP))
    if len(r):
        lo, hi = max(start, LOOK), q["n"] - 1
        for k in range(NREP):
            _, _, rr = trades(q, D, shifted(sig, lo, hi, rng), d, end, holds=x - e)
            rnd[0, k], rnd[1, k] = rr.sum(), len(rr)
    return r.sum(), len(r), rnd


def calibrated(raw, pnames, cf, summ, ncal):
    """並べ替えた値動きで同じ検証を ncal 回行い、偶然の確率がその中で何番目に低いか(補正した偶然の確率)"""
    out = {}
    for pn in pnames:
        pa = summ[(cf, pn)]["p"]
        ps = []
        for k in range(ncal):
            tot, cnt, rnd = 0.0, 0, np.zeros((2, NREP))
            for si, (sym, (c, atr, D, start)) in enumerate(sorted(raw[pn].items())):
                rng = np.random.default_rng(10_000 + 101 * k + si)
                cs, atr_s, Ds = null_series(c, atr, D, rng)
                a_, b_, r_ = one_config(cs, atr_s, Ds, start, cf, rng)
                tot, cnt, rnd = tot + a_, cnt + b_, rnd + r_
            if cnt:
                ps.append(float((rnd[0] / np.maximum(rnd[1], 1) >= tot / cnt - 1e-15).mean()))
        out[pn] = float(np.mean(np.array(ps) <= pa + 1e-12)) if ps else float("nan")
    return out


def all_signals(c, atr):
    """全ての (向き, 平均の本数, 深さ) の合図と、決済に使う材料。区間の表を少しずつ作って消す(5分足でメモリを抑える)"""
    n = len(c)
    hi250 = rolling_ext(c, LOOK, np.max)
    lo250 = rolling_ext(c, LOOK, np.min)
    prev_hi, prev_lo = np.r_[np.nan, hi250[:-1]], np.r_[np.nan, lo250[:-1]]
    with np.errstate(invalid="ignore"):
        new = {1: np.flatnonzero(np.where(np.isnan(prev_hi), False, c >= prev_hi)),
               -1: np.flatnonzero(np.where(np.isnan(prev_lo), False, c <= prev_lo))}
    q = {"c": c, "atr": atr, "hi250": hi250, "lo250": lo250, "n": n, "new": new, "fc": FirstLE(c), "fnc": FirstLE(-c)}
    a = np.where(np.isnan(atr), np.inf, atr)
    out = {}
    for d in (1, -1):
        q["fatr"] = {(d, k): FirstLE(c + k * a if d == 1 else -(c - k * a)) for kind, k in DEPTHS if kind == "ATR"}
        for L in LS:
            dd = c - rolling_mean(c, L)
            dd = np.where(np.isnan(dd), -np.inf, dd)
            q["brk"] = {(d, L): FirstLE(dd if d == 1 else np.where(np.isinf(dd), -np.inf, -dd))}
            for dp in DEPTHS:
                out[(d, L, dp)] = signals(q, d, L, dp)
            del q["brk"]
        del q["fatr"]
    return q, out


def signals(q, d, L, dp):
    """合図の足の位置(昇順)。d=1 押し目買い、-1 戻り売り"""
    n, c = q["n"], q["c"]
    s = q["new"][d]
    if len(s) == 0:
        return s
    t = np.r_[s[1:], n]                                        # 次の更新の足(そこで区間が終わる)
    lo = s + 1
    b = q["brk"][(d, L)].query(np.minimum(lo, n), 0.0)         # 最初の途切れ
    lo_c = np.minimum(lo, n)
    if dp[0] == "%":
        if d == 1:
            j = q["fc"].query(lo_c, c[s] * (1 - dp[1]))
        else:
            j = q["fnc"].query(lo_c, -c[s] * (1 + dp[1]))
    else:
        if d == 1:
            j = q["fatr"][(1, dp[1])].query(lo_c, c[s])
        else:
            j = q["fatr"][(-1, dp[1])].query(lo_c, -c[s])
    ok = (j < t) & (j < b) & (j < n)
    return np.unique(j[ok])


def signals_slow(c, atr, d, L, dp):
    """確認用(1本ずつ)"""
    n = len(c)
    ma = rolling_mean(c, L)
    out = []
    armed, ext = False, None
    for i in range(n):
        if i >= LOOK:
            w = c[i - LOOK:i]
            if (d == 1 and c[i] >= w.max()) or (d == -1 and c[i] <= w.min()):
                armed, ext = True, c[i]
                continue
        if not armed:
            continue
        if np.isnan(ma[i]) or (d == 1 and not c[i] > ma[i]) or (d == -1 and not c[i] < ma[i]):
            armed = False
            continue
        if dp[0] == "%":
            hit = c[i] <= ext * (1 - dp[1]) if d == 1 else c[i] >= ext * (1 + dp[1])
        else:
            if np.isnan(atr[i]):
                continue
            hit = c[i] + dp[1] * atr[i] <= ext if d == 1 else c[i] - dp[1] * atr[i] >= ext
        if hit:
            out.append(i)
            armed = False
    return np.array(out, dtype=np.int64)


# ---------- 売買 ----------
def trades(q, D, sig, d, end, holds=None):
    """合図の足 sig から、(約定の足 e, 決済の足 x, 損益(比率)) を返す。D: 約定の材料(mid, nxt_in, nxt_out, cost)。
    holds を渡すと、決済は約定から holds 本後(sig と同じ並び。ランダムとの比較で保有の長さを揃えるため)"""
    n = q["n"]
    nx_in, nx_out, mid = D["nxt_in"], D["nxt_out"], D["mid"]
    e = nx_in[np.minimum(sig + 1, n)]
    keep = e < n
    sig, e = sig[keep], e[keep]
    if holds is not None:
        x0 = e + np.asarray(holds)[keep]
    elif end == "更新":
        if d == 1:
            j = q["fnc"].query(e, -q["hi250"][sig])             # c >= 最高値
        else:
            j = q["fc"].query(e, q["lo250"][sig])               # c <= 最安値
        x0 = j + 1
    else:
        x0 = e + end
    x = nx_out[np.minimum(x0, n)]
    x = np.minimum(x, n - 1)
    r = d * (mid[x] / mid[e] - 1) - D["cost"] / mid[e]
    return e, x, r


def compound(e, x, r):
    """重ならない売買だけを複利で積む。戻り値: 最終の資金(1から)"""
    eq, last = 1.0, -1
    for k in np.argsort(e, kind="stable"):
        if e[k] >= last:
            eq *= 1 + r[k]
            last = x[k]
    return eq


def tstat(r):
    if len(r) < 2 or r.std(ddof=1) == 0:
        return 0.0
    return float(r.mean() / (r.std(ddof=1) / math.sqrt(len(r))))


def rates_line(cagr):
    m = (1 + cagr) ** (1 / 12) - 1
    dd = (1 + cagr) ** (1 / 365) - 1
    h = (1 + cagr) ** (1 / (365 * 24)) - 1
    return f"年{cagr * 100:+.2f}% 月{m * 100:+.3f}% 日{dd * 100:+.4f}% 時{h * 100:+.5f}%"


# ---------- データ ----------
def ban_next(ban):
    """各位置以降で、禁止でない最初の位置(なければ n)。長さ n+1"""
    n = len(ban)
    out = np.full(n + 1, n, dtype=np.int64)
    for i in range(n - 1, -1, -1):
        out[i] = i if not ban[i] else out[i + 1]
    return out


def load_tf(con, sym, tf, t0, t1, evh):
    """1時間足・5分足。期間の前に余裕(合図の準備)を足して読む。戻り値: (q の材料, 約定の材料, 期間の最初の足の位置, 足の時刻)"""
    warm = {60: 40 * 86400, 5: 5 * 86400}[tf]
    try:
        if tf == 5:
            m = P.load_m1_active(con, sym, max(t0 - warm, R.epoch(2003, 1, 1)), t1)
        else:
            m = R.load_1m(con, sym, max(t0 - warm, R.epoch(2003, 1, 1)), t1, table="h1")
    except SystemExit as e:
        print(f"  {sym}: 飛ばしました({e})", flush=True)
        return None
    b = R.resample(m, tf)
    del m
    if len(b["t0"]) < LOOK + 50:
        return None
    c = (b["bc"] + b["ac"]) / 2
    h, lo = (b["bh"] + b["ah"]) / 2, (b["bl"] + b["al"]) / 2
    atr = P.atr_sma(h, lo, c)
    tm = TR.exec_view(b, tf, {tf: b}, evh)
    nxt = ban_next(tm["ban"])
    D = {"mid": tm["mid"], "nxt_in": nxt, "nxt_out": nxt, "cost": TR.OANDA[sym]}
    start = int(np.searchsorted(b["t0"], t0))
    return c, atr, D, start, b["t0"]


def load_fred(con, sym, t0, t1):
    CT.T0, CT.T1 = max(t0 - 420 * 86400, R.epoch(2003, 1, 1)), t1
    F = CT.load_daily(con, sym)
    if F is None:
        return None
    c = F["mc"]
    ch = np.abs(np.diff(c, prepend=np.nan))
    atr = rolling_mean(np.where(np.isnan(ch), 0.0, ch), 14)
    atr[:14] = np.nan
    bd = (F["ts"] + JST) // 86400
    ye = DP.is_ye(bd)
    n = len(c)
    D = {"mid": c, "nxt_in": ban_next(ye), "nxt_out": np.r_[np.arange(n), n], "cost": TR.OANDA[sym]}
    start = int(np.searchsorted(F["ts"], t0))
    return c, atr, D, start, F["ts"]


def periods(tf, old):
    if tf == "d1":
        return (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))),
                ("確認2", (R.epoch(2021, 1, 1), R.epoch(2026, 1, 1))))
    if old:
        return (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
    return (("探索", R.EXPLORE), ("確認", R.CONFIRM))


def configs():
    return [(kind, L, dp, end) for kind in KINDS for L in LS for dp in DEPTHS for end in ENDS]


# ---------- run ----------
def shifted(sig, lo, hi, rng):
    """合図の位置を、間隔を保ったまま [lo, hi) の中でずらす(端は反対側に回す)。並びは sig と同じ(並べ替えない)"""
    if len(sig) == 0 or hi - lo < 2:
        return sig
    off = int(rng.integers(1, hi - lo))
    return lo + (sig - lo + off) % (hi - lo)


def kept(q, D, sig):
    """約定できる合図だけ(trades と同じ)"""
    return sig[D["nxt_in"][np.minimum(sig + 1, q["n"])] < q["n"]]


def measure_symbol(c, atr, D, start, rng):
    """設定ごとに: (損益の配列, 複利の最終資金, 合図の数, 保有本数の配列, ランダムの損益の合計と回数)"""
    q, sigs = all_signals(c, atr)
    n = q["n"]
    lo, hi = max(start, LOOK), n - 1
    out = {}
    for cf in configs():
        kind, L, dp, end = cf
        d = 1 if kind == "押し目買い" else -1
        sig = sigs[(d, L, dp)]
        sig = kept(q, D, sig[sig >= start])
        e, x, r = trades(q, D, sig, d, end)
        eq = compound(e, x, r) if len(r) else 1.0
        rnd = np.zeros((2, NREP))                             # ランダムの損益の合計と回数(組をまとめてから割る)
        if len(r):
            for k in range(NREP):
                rs = shifted(sig, lo, hi, rng)
                ee, xx, rr = trades(q, D, rs, d, end, holds=x - e)
                rnd[0, k], rnd[1, k] = rr.sum(), len(rr)
        out[cf] = (r, eq, len(r), (x - e).astype(float), rnd)
    return out


def null_series(c, atr, D, rng):
    """値動きの順番だけを並べ替えた価格(1本ごとの変化率の大きさ・向き・期間全体の動きは同じ)。ATR は元の比率で合わせる"""
    lr = np.diff(np.log(c))
    cs = c[0] * np.exp(np.r_[0.0, np.cumsum(rng.permutation(lr))])
    ch = rolling_mean(np.abs(np.diff(c, prepend=c[0])), 14)
    with np.errstate(invalid="ignore", divide="ignore"):
        k = float(np.nanmedian(atr / ch))
    atr_s = rolling_mean(np.abs(np.diff(cs, prepend=cs[0])), 14) * k
    atr_s[np.isnan(atr)] = np.nan
    mid = cs if D["mid"] is c else np.r_[cs[0], cs[:-1]]      # 1時間足・5分足は、次の足の始値 = この足の終値とみなす
    return cs, atr_s, dict(D, mid=mid)


def summarize(res, pnames):
    summ = {}
    for cf in configs():
        for pn in pnames:
            per, years = res[pn]
            rs = [per[s][cf][0] for s in per]
            r = np.concatenate(rs) if rs else np.zeros(0)
            nn = len(r)
            eq = float(np.mean([per[s][cf][1] for s in per]))
            rs_ = np.sum([per[s][cf][4] for s in per], axis=0)
            rnd = rs_[0] / np.maximum(rs_[1], 1) if nn else np.full(NREP, np.nan)
            mean = float(r.mean()) if nn else 0.0
            summ[(cf, pn)] = {"n": nn, "p": float((rnd >= mean - 1e-15).mean()) if nn else float("nan"),
                              "cagr": eq ** (1 / years) - 1 if eq > 0 else -1.0}
    return summ


def counts(summ, pnames, kind):
    """(期間ごとの 5%以下・95%以上・30回以上の数, 探索と他の期間の両方で5%以下の数)"""
    ex = pnames[0]
    cfs = [cf for cf in configs() if cf[0] == kind]
    out = {}
    for pn in pnames:
        m = [cf for cf in cfs if summ[(cf, pn)]["n"] >= MIN_N]
        out[pn] = (sum(summ[(cf, pn)]["p"] <= 0.05 for cf in m), sum(summ[(cf, pn)]["p"] >= 0.95 for cf in m), len(m))
    both = {pn: sum(summ[(cf, ex)]["n"] >= MIN_N and summ[(cf, pn)]["n"] >= MIN_N and summ[(cf, ex)]["p"] <= 0.05
                    and summ[(cf, pn)]["p"] <= 0.05 for cf in cfs) for pn in pnames[1:]}
    return out, both


def cmd_run(a):
    tf = a.tf
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    pers = periods(tf, a.old)
    res, nres, raw = {}, [{} for _ in range(NNULL)], {}
    t_s = time.time()
    for pn, (t0, t1) in pers:
        years = (t1 - t0) / (365.25 * 86400)
        per, nper = {}, [{} for _ in range(NNULL)]
        for si, sym in enumerate(TR.SYMS):
            got = load_fred(con, sym, t0, t1) if tf == "d1" else load_tf(con, sym, {"h1": 60, "m5": 5}[tf], t0, t1, evh)
            if got is None:
                continue
            c, atr, D, start, _ = got
            raw.setdefault(pn, {})[sym] = (c, atr, D, start)
            rng = np.random.default_rng(1000 * si + 17 * len(pn) + int(t0 // 86400))
            per[sym] = measure_symbol(c, atr, D, start, rng)
            for k in range(NNULL):
                cs, atr_s, Ds = null_series(c, atr, D, rng)
                nper[k][sym] = measure_symbol(cs, atr_s, Ds, start, rng)
            print(f"  {pn} {sym}: 完了 ({time.time() - t_s:.0f}秒)", flush=True)
        if per:
            res[pn] = (per, years)
            for k in range(NNULL):
                nres[k][pn] = (nper[k], years)
    if not res:
        print("データが足りません")
        return 1
    pnames = [p for p, _ in pers if p in res]
    nsumm = [summarize(nr, pnames) for nr in nres]
    rows = []
    summ = {}
    for cf in configs():
        for pn in pnames:
            per, years = res[pn]
            rs = [per[s][cf][0] for s in per]
            r = np.concatenate(rs) if rs else np.zeros(0)
            eqs = [per[s][cf][1] for s in per]
            eq = float(np.mean(eqs))                               # 6組に等しく分けた資金の合計
            cagr = eq ** (1 / years) - 1 if eq > 0 else -1.0
            nn = len(r)
            rs_ = np.sum([per[s][cf][4] for s in per], axis=0)
            rnd = rs_[0] / np.maximum(rs_[1], 1) if nn else np.full(NREP, np.nan)
            hb = np.concatenate([per[s][cf][3] for s in per]) if nn else np.zeros(0)
            mean = float(r.mean()) if nn else 0.0
            pb = float(r.sum() / max(hb.sum(), 1)) if nn else 0.0      # 保有1本あたり
            p = float((rnd >= mean - 1e-15).mean()) if nn else float("nan")
            hold = float(hb.mean()) if nn else 0.0
            v = {"n": nn, "mean": mean * 1e4, "t": tstat(r), "win": float((r > 0).mean()) if nn else 0.0,
                 "cagr": cagr, "p": p, "pb": pb * 1e4, "rmed": float(np.nanmedian(rnd)) * 1e4 if nn else float("nan"), "hold": hold}
            summ[(cf, pn)] = v
            kind, L, dp, end = cf
            rows.append([kind, L, depth_name(dp), end, pn, nn, f"{v['mean']:.2f}", f"{v['t']:.2f}", f"{v['win']:.3f}",
                         f"{cagr * 100:.3f}", f"{v['pb']:.3f}", f"{v['rmed']:.3f}", f"{p:.3f}", f"{hold:.1f}"])
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"dip_{tf}{'_old' if a.old else ''}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["種類", "平均の本数", "深さ", "終わり", "期間", "回数", "1回の平均bps", "t値", "勝率", "複利の年率%",
                    "保有1本あたりbps", "ランダムの1回の平均bps(中央)", "偶然の確率", "保有本数の平均"])
        w.writerows(rows)
    ex = pnames[0]
    label = {"d1": "FREDの日足", "h1": "1時間足", "m5": "5分足"}[tf]
    print(f"\n【{label}】期間: " + " / ".join(pnames) + f"(結果は {path})")
    for kind in KINDS:
        cfs = [cf for cf in configs() if cf[0] == kind]
        okc = [cf for cf in cfs if summ[(cf, ex)]["n"] >= MIN_N]
        print(f"\n■ {kind}: 探索で{MIN_N}回以上の設定 {len(okc)}/{len(cfs)}")
        ca, cb = counts(summ, pnames, kind)
        nc = [counts(ns, pnames, kind) for ns in nsumm]
        for pn in pnames:
            n5, n95, m = ca[pn]
            z5 = np.mean([x[0][pn][0] for x in nc])
            z95 = np.mean([x[0][pn][1] for x in nc])
            print(f"  {pn}: 偶然の確率5%以下 {n5} / 95%以上 {n95}(30回以上 {m})。"
                  f"並べ替えた値動き(偶然の目安、{NNULL}回の平均): 5%以下 {z5:.1f} / 95%以上 {z95:.1f}")
        for pn in pnames[1:]:
            both = [cf for cf in okc if summ[(cf, pn)]["n"] >= MIN_N and summ[(cf, ex)]["p"] <= 0.05 and summ[(cf, pn)]["p"] <= 0.05]
            zb = np.mean([x[1][pn] for x in nc])
            print(f"  {ex}と{pn}の両方で5%以下: {len(both)}(並べ替えた値動き {zb:.1f})")
            for cf in both:
                print("    " + cfg_name(*cf))
        if okc:
            best = max(okc, key=lambda cf: summ[(cf, ex)]["cagr"])
            ncal = NCAL[tf]
            cal = calibrated(raw, pnames, best, summ, ncal)
            print(f"  【選んだ設定】{cfg_name(*best)}(補正: 並べ替えた値動き{ncal}回の中で、偶然の確率が実際以下だった割合)")
            for pn in pnames:
                v = summ[(best, pn)]
                print(f"    {pn}: {v['n']}回 1回{v['mean']:+.2f}bps(t{v['t']:.2f}、勝率{v['win'] * 100:.0f}%、保有{v['hold']:.0f}本) "
                      f"ランダム{v['rmed']:+.2f}bps 偶然の確率{v['p'] * 100:.0f}%(補正{cal[pn] * 100:.0f}%) 複利 {rates_line(v['cagr'])}")
            cand = [cf for cf in okc if cf != best and all(summ[(cf, pn)]["n"] >= MIN_N and summ[(cf, pn)]["p"] <= 0.05
                                                           for pn in pnames[:2])][:4]
            for cf in cand:
                cal = calibrated(raw, pnames, cf, summ, ncal)
                print(f"  【{ex}と{pnames[1]}の両方で5%以下】{cfg_name(*cf)}: " + " | ".join(
                    f"{pn} {summ[(cf, pn)]['n']}回 {summ[(cf, pn)]['mean']:+.2f}bps 偶然{summ[(cf, pn)]['p'] * 100:.0f}%(補正{cal[pn] * 100:.0f}%)"
                    for pn in pnames))
        top = sorted(okc, key=lambda cf: summ[(cf, ex)]["p"])[:5]
        print("  探索で偶然の確率が低い5つ(" + " / ".join(pnames) + "):")
        for cf in top:
            print("    " + cfg_name(*cf) + ": " + " | ".join(
                f"{summ[(cf, pn)]['n']}回 {summ[(cf, pn)]['mean']:+.1f}bps(ランダム{summ[(cf, pn)]['rmed']:+.1f}) {summ[(cf, pn)]['p'] * 100:.0f}%" for pn in pnames))
    return 0


# ---------- addon(今の手法A・Bに上乗せ) ----------
def addon_prepare(con, t0, t1, cfg):
    """銘柄ごとの日足の材料(daily_pf.collect と同じ)と、押し目の合図の材料"""
    rates, y10, vd, vv = DP.load_inputs(con)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    out = {}
    warm = 420 * 86400
    for sym in cfg["symbols"]:
        try:
            m = R.load_1m(con, sym, max(t0 - warm, R.epoch(2003, 1, 1)), t1, table="h1")
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        bars = {60: R.resample(m, 60), 1440: R.resample(m, 1440)}
        del m
        b, h = bars[1440], bars[60]
        tm = TR.exec_view(b, 1440, bars, evh)
        st = int(np.searchsorted(b["t0"], t0))
        days = ((tm["t0"] + JST) // 86400).astype("datetime64[D]")
        ym = days.astype("datetime64[M]").astype(np.int64)
        dn = days.astype(np.int64)
        cal = np.r_[1.0, np.diff(dn).astype(float)]
        diff = C.rate_diff(rates, sym, ym)
        pa, pb, _ = DP.positions(b, tm, sym, rates, y10, vd, vv, cfg)
        c = (b["bc"] + b["ac"]) / 2
        atr = P.atr_sma((b["bh"] + b["ah"]) / 2, (b["bl"] + b["al"]) / 2, c)
        bd = (b["t0"] + JST) // 86400
        ye = DP.is_ye(bd)
        flat = np.r_[~ye[:-1] & ye[1:], False]
        ban = tm["ban"] | ye
        hi, lo = (h["bh"] + h["ah"]) / 2, (h["bl"] + h["al"]) / 2
        s = np.searchsorted(h["t0"], tm["t0"])
        e = np.r_[s[1:], len(h["t0"])]
        ext_hi, ext_lo = tm["mid"].copy(), tm["mid"].copy()
        for i in range(len(s)):
            if e[i] > s[i]:
                ext_hi[i], ext_lo[i] = hi[s[i]:e[i]].max(), lo[s[i]:e[i]].min()
        nxt = ban_next(ban)
        out[sym] = {"dn": dn[st:], "pa": pa, "pb": pb, "mid": tm["mid"], "hs": TR.OANDA[sym] / 2, "diff": diff, "cal": cal,
                    "q": prep_symbol(c, atr), "nxt": nxt, "flat": flat, "st": st, "ext_hi": ext_hi, "ext_lo": ext_lo}
    return out


def dip_pos(A, sig, d, end, w, holds=None):
    """押し目の上乗せの量(約定iから約定i+1まで)。重ならない・年末年始の前の日に決済・A+Bと逆向きの日は0"""
    q, n = A["q"], A["q"]["n"]
    D = {"mid": A["mid"], "nxt_in": A["nxt"], "nxt_out": A["nxt"], "cost": 0.0}
    e, x, _ = trades(q, D, sig, d, end, holds)
    pos = np.zeros(n)
    last = -1
    fl = np.flatnonzero(A["flat"])
    for k in np.argsort(e, kind="stable"):
        if e[k] < last:
            continue
        xe = x[k]
        f = fl[np.searchsorted(fl, e[k])] if np.searchsorted(fl, e[k]) < len(fl) else n
        xe = min(xe, f)
        if xe > e[k]:
            pos[e[k]:xe] = d * w
        last = xe
    base = A["pa"] + A["pb"]
    pos[np.sign(base) == -np.sign(pos)] = 0.0
    return pos


def addon_series(data, extra):
    """daily_pf.collect と同じ形 {組: (日, {"A+B": (なし, あり)}, 不利な動き, 建玉)}。extra: {組: 上乗せの量}(なければ0)"""
    out = {}
    for sym, A in data.items():
        p = A["pa"] + A["pb"] + (extra.get(sym, 0.0) if extra else 0.0)
        r, sw = C.daily_series(p, A["mid"], A["hs"], A["diff"], A["cal"])
        mid0 = A["mid"]
        x = np.where(p > 0, A["ext_lo"], A["ext_hi"])
        adv = np.minimum(0.0, p * (x / mid0 - 1))
        adv[p == 0] = 0.0
        st = A["st"]
        adv = np.r_[0.0, adv[:-1]]
        g = np.r_[0.0, np.abs(p[:-1])]
        out[sym] = (A["dn"], {"A+B": (r[st:], sw[st:])}, adv[st:], g[st:])
    return out


def pick(tabs_ex, cfg):
    ok = [(L, s) for L, s, worst, _ in tabs_ex if s is not None and worst <= cfg["清算割合の上限"]]
    return max(ok, key=lambda z: z[1]["cagr"]) if ok else None


def evaluate(datas, extras, pnames, cfg):
    """期間ごとの倍率の表と、探索で選んだ倍率での成績"""
    tabs = {}
    for pn in pnames:
        d, r, adv, g = DP.combine(addon_series(datas[pn], extras.get(pn)), "A+B", True)
        tabs[pn] = DP.lev_table(d, r, adv, g, cfg["証拠金率"])
    b = pick(tabs[pnames[0]], cfg)
    if b is None:
        return None
    L = b[0]
    k = DP.LEVERAGES.index(L)
    return L, {pn: tabs[pn][k] for pn in pnames}


def cmd_addon(a):
    cfg = DP.with_default({})
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    pers = periods("h1", a.old)
    datas = {}
    for pn, (t0, t1) in pers:
        print(f"{pn}: 準備", flush=True)
        d = addon_prepare(con, t0, t1, cfg)
        if d and "USDJPY" in d:
            datas[pn] = d
    pnames = [p for p, _ in pers if p in datas]
    if len(pnames) < 2:
        print("データが足りません")
        return 1
    ex = pnames[0]
    base = evaluate(datas, {}, pnames, cfg)

    def show(name, ev):
        if ev is None:
            print(f"  {name}: 倍率1でも清算割合の上限を超える")
            return
        L, tb = ev
        parts = []
        for pn in pnames:
            s_ = tb[pn][1]
            parts.append(f"{pn} 破綻" if s_ is None else
                         f"{pn} 年率{s_['cagr'] * 100:+.1f}% 最大下落{s_['maxdd'] * 100:.0f}% 最悪の清算割合{tb[pn][2] * 100:.0f}%")
        print(f"  {name} 倍率{L}: " + " | ".join(parts))

    print("\n【今の手法A・B(上乗せなし)】倍率は探索で最悪の清算割合50%以下のうち複利(スワップあり)が最も高いもの")
    show("今の方法", base)
    print("\n【上乗せ】(" + " | ".join(pnames) + ")")
    results = []
    t_s = time.time()
    sigs = {}
    for pn in pnames:
        for sym, A in datas[pn].items():
            for kind in KINDS:
                d = 1 if kind == "押し目買い" else -1
                for L in LS:
                    for dp in DEPTHS:
                        s = signals(A["q"], d, L, dp)
                        D = {"mid": A["mid"], "nxt_in": A["nxt"], "nxt_out": A["nxt"], "cost": 0.0}
                        sigs[(pn, sym, kind, L, dp)] = kept(A["q"], D, s[s >= A["st"]])
    for cf in configs():
        kind, L, dp, end = cf
        d = 1 if kind == "押し目買い" else -1
        for w in WEIGHTS:
            extras = {pn: {sym: dip_pos(A, sigs[(pn, sym, kind, L, dp)], d, end, w) for sym, A in datas[pn].items()}
                      for pn in pnames}
            ev = evaluate(datas, extras, pnames, cfg)
            nsig = sum(len(sigs[(ex, sym, kind, L, dp)]) for sym in datas[ex])
            if ev is not None:
                results.append((ev[1][ex][1]["cagr"] if ev[1][ex][1] else -1, cf, w, ev, nsig))
    print(f"  (計算 {time.time() - t_s:.0f}秒)")
    results.sort(key=lambda z: -z[0])
    rows = []
    for cg, cf, w, ev, nsig in results:
        L, tb = ev
        rows.append([cf[0], cf[1], depth_name(cf[2]), cf[3], w, L, nsig] +
                    [f"{tb[pn][1]['cagr'] * 100:.2f}" if tb[pn][1] else "破綻" for pn in pnames] +
                    [f"{tb[pn][2] * 100:.0f}" for pn in pnames])
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"dip_addon{'_old' if a.old else ''}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        wr.writerow(["種類", "平均の本数", "深さ", "終わり", "重み", "倍率", f"{ex}の合図の数"] +
                    [f"{pn}の年率%" for pn in pnames] + [f"{pn}の最悪の清算割合%" for pn in pnames])
        wr.writerows(rows)
    for kind in KINDS:
        rk = [z for z in results if z[1][0] == kind and z[4] >= MIN_N]
        print(f"\n■ {kind}(探索で合図{MIN_N}回以上 {len(rk)}通り、結果は {path})。探索の年率の上位5つ:")
        for cg, cf, w, ev, nsig in rk[:5]:
            show(cfg_name(*cf) + f" 重み{w}(合図{nsig}回)", ev)
        if not rk:
            continue
        cg, cf, w, ev, nsig = rk[0]
        kind_, L_, dp, end = cf
        d = 1 if kind_ == "押し目買い" else -1
        print(f"  【選んだ上乗せ】{cfg_name(*cf)} 重み{w} → 合図の位置をずらした{NREP}回と比較(倍率は同じ規則で選び直す)")
        act = {pn: ev[1][pn][1]["cagr"] if ev[1][pn][1] else -1 for pn in pnames}
        rnd = {pn: [] for pn in pnames}
        rng = np.random.default_rng(7 if d == 1 else 8)
        for k in range(NREP):
            extras = {}
            for pn in pnames:
                extras[pn] = {}
                for sym, A in datas[pn].items():
                    s = sigs[(pn, sym, kind_, L_, dp)]
                    D = {"mid": A["mid"], "nxt_in": A["nxt"], "nxt_out": A["nxt"], "cost": 0.0}
                    e, x, _ = trades(A["q"], D, s, d, end)
                    rs = shifted(s, max(A["st"], LOOK), A["q"]["n"] - 1, rng)
                    extras[pn][sym] = dip_pos(A, rs, d, end, w, holds=x - e)
            evr = evaluate(datas, extras, pnames, cfg)
            for pn in pnames:
                rnd[pn].append(evr[1][pn][1]["cagr"] if evr and evr[1][pn][1] else -1)
        for pn in pnames:
            rr = np.array(rnd[pn])
            print(f"    {pn}: 実際{act[pn] * 100:+.1f}% ランダムの中央{np.median(rr) * 100:+.1f}%"
                  f"(下から5%〜上から5% {np.percentile(rr, 5) * 100:+.1f}〜{np.percentile(rr, 95) * 100:+.1f}%) "
                  f"偶然の確率{(rr >= act[pn]).mean() * 100:.0f}%", flush=True)
    return 0


def parse_cfg(t):
    """ "押し目買い,20,ATR2,更新" → 設定"""
    kind, L, dp, end = [x.strip() for x in t.split(",")]
    assert kind in KINDS and int(L) in LS, t
    dp = ("ATR", float(dp[3:])) if dp.startswith("ATR") else ("%", float(dp.rstrip("%")) / 100)
    assert dp in DEPTHS, t
    end = end if end == "更新" else int(end)
    assert end in ENDS, t
    return kind, int(L), dp, end


def cmd_check(a):
    """1つの設定だけを、補正の回数を増やして測り直す(組ごとの内訳も出す)"""
    cf = parse_cfg(a.cfg)
    tf = a.tf
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    pers = periods(tf, a.old)
    raw, summ, pnames = {}, {}, []
    t_s = time.time()
    label = {"d1": "FREDの日足", "h1": "1時間足", "m5": "5分足"}[tf]
    print(f"{cfg_name(*cf)}({label}、補正{a.ncal}回)", flush=True)
    for pn, (t0, t1) in pers:
        tot, cnt, rnd = 0.0, 0, np.zeros((2, NREP))
        for si, sym in enumerate(TR.SYMS):
            got = load_fred(con, sym, t0, t1) if tf == "d1" else load_tf(con, sym, {"h1": 60, "m5": 5}[tf], t0, t1, evh)
            if got is None:
                continue
            c, atr, D, start, _ = got
            raw.setdefault(pn, {})[sym] = (c, atr, D, start)
            a_, b_, r_ = one_config(c, atr, D, start, cf, np.random.default_rng(1000 * si + 17 * len(pn) + int(t0 // 86400)))
            tot, cnt, rnd = tot + a_, cnt + b_, rnd + r_
            rm = float(np.median(r_[0] / np.maximum(r_[1], 1))) if b_ else float("nan")
            print(f"  {pn} {sym}: {b_}回 1回{(a_ / b_ if b_ else 0) * 1e4:+.2f}bps(ランダムの中央{rm * 1e4:+.2f})", flush=True)
        if cnt:
            pnames.append(pn)
            rr = rnd[0] / np.maximum(rnd[1], 1)
            summ[(cf, pn)] = {"p": float((rr >= tot / cnt - 1e-15).mean()), "n": cnt, "mean": tot / cnt * 1e4,
                              "rmed": float(np.median(rr)) * 1e4}
    if not pnames:
        print("データが足りません")
        return 1
    cal = calibrated(raw, pnames, cf, summ, a.ncal)
    print("\n(組: " + " / ".join(f"{pn} {','.join(sorted(raw[pn]))}" for pn in pnames) + f"、{time.time() - t_s:.0f}秒)")
    for pn in pnames:
        v = summ[(cf, pn)]
        print(f"  {pn}: {v['n']}回 1回{v['mean']:+.2f}bps(ランダム{v['rmed']:+.2f}) 偶然の確率{v['p'] * 100:.1f}% "
              f"補正した偶然の確率{cal[pn] * 100:.0f}%(並べ替えた値動き{a.ncal}回)")
    return 0


# ---------- 時間軸ごとの比較(スプレッドを引く前と後) ----------
TFC = ((1440, "日足"), (240, "4時間足"), (60, "1時間足"), (15, "15分足"), (5, "5分足"))
TFC_NREP = 50


def tf_data(src, tf, h1bars, evh, start_t0, sym):
    """1つの時間足の材料: (終値, ATR, 約定の材料, 期間の最初の足, 約定の時刻)"""
    b = R.resample(src, tf)
    if len(b["t0"]) < LOOK + 50:
        return None
    c = (b["bc"] + b["ac"]) / 2
    atr = P.atr_sma((b["bh"] + b["ah"]) / 2, (b["bl"] + b["al"]) / 2, c)
    tm = TR.exec_view(b, tf, {tf: b, 60: h1bars}, evh)
    nxt = ban_next(tm["ban"])
    D = {"mid": tm["mid"], "nxt_in": nxt, "nxt_out": nxt, "cost": TR.OANDA[sym]}
    return c, atr, D, int(np.searchsorted(b["t0"], start_t0)), tm["t0"].astype(np.int64)


def tfc_measure(c, atr, D, start, tt, rng):
    """設定ごとに [回数, 引く前の合計, スプレッドの合計, 保有日数の合計, ランダムの引く前の合計, ランダムのスプレッドの合計, ランダムの保有日数の合計]
    (ランダムは TFC_NREP 回の平均。合図の位置を間隔を保ってずらし、保有の本数は実際と同じ)"""
    q, sigs = all_signals(c, atr)
    n = q["n"]
    lo, hi = max(start, LOOK), n - 1
    out = {}
    for cf in configs():
        kind, L, dp, end = cf
        d = 1 if kind == "押し目買い" else -1
        sig = kept(q, D, sigs[(d, L, dp)][sigs[(d, L, dp)] >= start])
        e, x, r = trades(q, D, sig, d, end)
        cost = D["cost"] / D["mid"][e]
        days = (tt[x] - tt[e]) / 86400
        v = [len(r), float((r + cost).sum()), float(cost.sum()), float(days.sum()), 0.0, 0.0, 0.0]
        if len(r):
            for _ in range(TFC_NREP):
                ee, xx, rr = trades(q, D, shifted(sig, lo, hi, rng), d, end, holds=x - e)
                cc = D["cost"] / D["mid"][ee]
                v[4] += float((rr + cc).sum()) / TFC_NREP
                v[5] += float(cc.sum()) / TFC_NREP
                v[6] += float(((tt[xx] - tt[ee]) / 86400).sum()) / TFC_NREP
        out[cf] = np.array(v)
    return out


def cmd_tfcompare(a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    pers = (("探索", R.EXPLORE), ("確認", R.CONFIRM))
    res = {}                                                   # (期間, 時間足, 組) → 設定ごとの合計
    t_s = time.time()
    for pn, (t0, t1) in pers:
        for si, sym in enumerate(TR.SYMS):
            try:
                h = R.load_1m(con, sym, t0 - 400 * 86400, t1, table="h1")         # 日足の250本の履歴のため約1年前から
            except SystemExit as e:
                print(f"  {pn} {sym}: 1時間足を飛ばしました({e})", flush=True)
                continue
            h1b = R.resample(h, 60)
            for tf, nm in TFC[:3]:
                got = tf_data(h, tf, h1b, evh, t0, sym)
                if got:
                    c, atr, D, start, tt = got
                    res[(pn, tf, sym)] = tfc_measure(c, atr, D, start, tt, np.random.default_rng(si * 100 + tf))
            del h
            try:
                m = P.load_m1_active(con, sym, t0 - 7 * 86400, t1)
            except (SystemExit, sqlite3.OperationalError) as e:
                print(f"  {pn} {sym}: 1分足を飛ばしました({e})", flush=True)
                continue
            for tf, nm in TFC[3:]:
                got = tf_data(m, tf, h1b, evh, t0, sym)
                if got:
                    c, atr, D, start, tt = got
                    res[(pn, tf, sym)] = tfc_measure(c, atr, D, start, tt, np.random.default_rng(si * 100 + tf))
            del m
            print(f"  {pn} {sym}: 完了 ({time.time() - t_s:.0f}秒)", flush=True)
    rows = []
    print("\n単位: bps/日(保有1日あたり)。引く前 = スプレッドを引く前の損益。各値は、その時間足で30回以上の設定の中央値")
    for pn, _ in pers:
        syms = [s_ for s_ in TR.SYMS if all((pn, tf, s_) in res for tf, _ in TFC)]
        print(f"\n■ {pn}(5つの時間足がそろった組: {', '.join(syms) if syms else 'なし'})")
        if not syms:
            continue
        for kind in KINDS:
            for ends, en in ((ENDS, "全て"), (("更新",), "更新"), ((10, 20, 60), "10・20・60本")):
                print(f"  {kind}(終わり: {en})")
                for tf, nm in TFC:
                    vals = []
                    for cf in configs():
                        if cf[0] != kind or cf[3] not in ends:
                            continue
                        v = sum(res[(pn, tf, s_)][cf] for s_ in syms)
                        if v[0] < MIN_N or v[3] <= 0:
                            continue
                        g, cst, dy = v[1] / v[3] * 1e4, v[2] / v[3] * 1e4, v[3] / v[0]
                        rg = v[4] / v[6] * 1e4 if v[6] > 0 else float("nan")
                        vals.append((g, rg, cst, g - cst, rg - v[5] / v[6] * 1e4 if v[6] > 0 else float("nan"), dy, v[2] / v[0] * 1e4))
                        if en == "全て":
                            rows.append([pn, nm, kind, cf[1], depth_name(cf[2]), cf[3], int(v[0]), f"{dy:.3f}", f"{v[2] / v[0] * 1e4:.3f}",
                                         f"{g:.3f}", f"{cst:.3f}", f"{g - cst:.3f}", f"{rg:.3f}", f"{vals[-1][4]:.3f}"])
                    if not vals:
                        print(f"    {nm}: 30回以上の設定なし")
                        continue
                    md = np.nanmedian(np.array(vals), axis=0)
                    print(f"    {nm}({len(vals)}通り): 合図 引く前{md[0]:+.2f} / ランダム 引く前{md[1]:+.2f} / スプレッド{md[2]:.2f} → "
                          f"引いた後 合図{md[3]:+.2f}・ランダム{md[4]:+.2f}(保有{md[5]:.2f}日、1回のスプレッド{md[6]:.2f}bps)")
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "dip_tfcompare.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["期間", "時間足", "種類", "平均の本数", "深さ", "終わり", "回数", "保有日数の平均", "1回のスプレッドbps",
                    "引く前bps/日", "スプレッドbps/日", "引いた後bps/日", "ランダムの引く前bps/日", "ランダムの引いた後bps/日"])
        w.writerows(rows)
    print(f"\n(結果は {path}、{time.time() - t_s:.0f}秒)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--tf", choices=("d1", "h1", "m5"), required=True)
    r.add_argument("--old", action="store_true")
    r2 = sub.add_parser("addon")
    r2.add_argument("--old", action="store_true")
    sub.add_parser("tfcompare")
    r3 = sub.add_parser("check")
    r3.add_argument("--tf", choices=("d1", "h1", "m5"), required=True)
    r3.add_argument("--cfg", required=True, help="例: 押し目買い,20,ATR2,更新")
    r3.add_argument("--ncal", type=int, default=50)
    r3.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit({"run": cmd_run, "addon": cmd_addon, "check": cmd_check, "tfcompare": cmd_tfcompare}[a.cmd](a))


if __name__ == "__main__":
    main()
