#!/usr/bin/env python3
"""移動平均線から離れ始めたら、その向きにしばらく伸び続けるか(2026-12-11に定義を確認)。

  python ma_trend.py run [--old]   # 日足・4時間足・1時間足・15分足・5分足

定義:
  - 合図: 終値が移動平均線(L本の終値の平均、L = 25 / 75 / 200)から ATR(14本)の k 倍以上離れた最初の足(k = 0.5 / 1 / 2)。
    上に離れたら上向き、下に離れたら下向き。上向きの合図は、終値が平均線以下(同じか下)になった後の最初の1回だけ
    (一度出たら、終値が平均線以下に戻るまで次は出さない)。下向きは逆(平均線以上に戻るまで)。
  - 入り: 合図の次の足の始値(中値)。売買禁止(trades.py と同じ)の足は、禁止でない最初の足まで待つ(決済も同じ)。
  - 終わり: 10 / 50 / 200本後、または「平均線に戻るまで」(上向きは終値が平均線以下、下向きは以上になった足の次の足)。
    データの最後まで戻らなければ最後の足で決済(続いた本数は「最後まで」として数える)。
  - 損益: 向き×(決済の値÷入りの値−1)。スプレッドを引く前と、OANDAのスプレッドを1回分引いた後。スワップは含めない。
  - 比べる相手: 足の順番だけを並べ替えた価格(1本ごとの、前の終値からの終値・高値・安値の変化率を組のまま並べ替える。
    値動きの大きさ・足の形・ATR・期間全体の動きは同じで、続く性質がない価格)で、同じ合図・同じ測り方を20回行う。
    6組をまとめた値について「偶然の確率」=(並べ替えた価格で実際以上になった回数+1)÷21 とする
    (低いほど、実際の価格のほうが伸びる・長く続く。最も低い値は約5%。続く性質がなければ、各値が同じくらいの割合で出る)。
  - 測るもの: 回数、1回の損益(引く前・後)、平均線に戻るまでの本数の平均、200本以上続いた割合。
  - 時間足: 日足・4時間足・1時間足は1時間足から、15分足・5分足は1分足から作る(日足は9時に約定)。
    期間: 2021〜2023年(探索)・2024〜2025年(確認)(--old: 2003〜2011年・2012〜2020年。1時間足からの3つだけ)。
    合図は期間の中の足だけ。決済は期間の終わりまで。
出力: 画面への要約と results/ma_trend[_old].csv。
"""
import argparse
import csv
import os
import sqlite3
import sys
import time

import numpy as np

import dip as X
import patterns as P
import research as R
import trades as TR

LS = (25, 75, 200)
KS = (0.5, 1.0, 2.0)
NS = (10, 50, 200)
NNULL = 20
LONG = 200
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
TFS = ((1440, "日足"), (240, "4時間足"), (60, "1時間足"), (15, "15分足"), (5, "5分足"))


def signals(c, ma, atr, d, k):
    """合図の足(昇順)。d=1 上向き、-1 下向き"""
    n = len(c)
    with np.errstate(invalid="ignore"):
        dev = (c - ma) / atr
        reset = ~(c > ma) if d == 1 else ~(c < ma)               # 平均線の反対側(同じを含む)。平均がない足も含む
        hit = (dev >= k) if d == 1 else (dev <= -k)
    B = np.flatnonzero(reset)
    if len(B) == 0:
        return np.zeros(0, dtype=np.int64)
    H = np.flatnonzero(hit & ~reset)
    if len(H) == 0:
        return np.zeros(0, dtype=np.int64)
    # 反対側にいた足 b の後の最初の合図 s が、次に反対側に戻る足より前なら有効
    s = H[np.minimum(np.searchsorted(H, B, side="right"), len(H) - 1)]
    ok = (s > B) & (np.searchsorted(H, B, side="right") < len(H))
    nb = np.r_[B[1:], n]
    ok &= s < nb
    return np.unique(s[ok])


def signals_slow(c, ma, atr, d, k):
    out, armed = [], False
    for i in range(len(c)):
        if not ((c[i] > ma[i]) if d == 1 else (c[i] < ma[i])):
            armed = True
            continue
        dv = (c[i] - ma[i]) / atr[i]
        if armed and ((dv >= k) if d == 1 else (dv <= -k)):
            out.append(i)
            armed = False
    return np.array(out, dtype=np.int64)


def measure(c, h, lo, D, start):
    """設定ごとの合計: {(L, k, 終わり): [回数, 引く前の合計, スプレッドの合計, 本数の合計, 200本以上の回数]}"""
    n = len(c)
    atr = P.atr_sma(h, lo, c)
    mid, nx = D["mid"], D["nxt_in"]
    out = {}
    for L in LS:
        ma = X.rolling_mean(c, L)
        for d in (1, -1):
            with np.errstate(invalid="ignore"):
                back = np.flatnonzero(~(c > ma) if d == 1 else ~(c < ma))
            for k in KS:
                sig = signals(c, ma, atr, d, k)
                sig = sig[sig >= start]
                e = nx[np.minimum(sig + 1, n)]
                e = e[e < n]
                if len(e) == 0:
                    for end in NS + ("戻るまで",):
                        out.setdefault((L, k, end), np.zeros(5))
                    continue
                cost = D["cost"] / mid[e]
                for end in NS + ("戻るまで",):
                    if end == "戻るまで":
                        j = back[np.minimum(np.searchsorted(back, e), len(back) - 1)] if len(back) else np.full(len(e), n)
                        j = np.where((len(back) > 0) & (np.searchsorted(back, e) < len(back)), j, n)
                        x0 = j + 1
                    else:
                        x0 = e + end
                    x = np.minimum(nx[np.minimum(x0, n)], n - 1)
                    g = d * (mid[x] / mid[e] - 1)
                    bars = (np.minimum(x0, n) - e) if end == "戻るまで" else (x - e)
                    v = out.setdefault((L, k, end), np.zeros(5))
                    v += [len(e), g.sum(), cost.sum(), bars.sum(), (bars >= LONG).sum()]
    return out


def tf_data(src, tf, h1bars, evh, start_t0, sym):
    """1つの時間足の材料: (終値, 高値, 安値, 約定の材料, 期間の最初の足)。中値"""
    b = R.resample(src, tf)
    if len(b["t0"]) < 300:
        return None
    c = (b["bc"] + b["ac"]) / 2
    h, lo = (b["bh"] + b["ah"]) / 2, (b["bl"] + b["al"]) / 2
    tm = TR.exec_view(b, tf, {tf: b, 60: h1bars}, evh)
    nxt = X.ban_next(tm["ban"])
    D = {"mid": tm["mid"], "nxt_in": nxt, "nxt_out": nxt, "cost": TR.OANDA[sym]}
    return c, h, lo, D, int(np.searchsorted(b["t0"], start_t0))


def null_bars(c, h, lo, D, rng):
    """足の順番だけを並べ替えた価格。1本ごとの (前の終値からの終値・高値・安値の変化率) を組のまま並べ替えるので、
    値動きの大きさ・足の形・ATRの作り方・期間全体の動きは同じで、続く性質だけがない"""
    lc = np.log(c)
    rc, rh, rl = np.diff(lc), np.log(h[1:]) - lc[:-1], np.log(lo[1:]) - lc[:-1]
    idx = rng.permutation(len(rc))
    cs = np.exp(lc[0] + np.r_[0.0, np.cumsum(rc[idx])])
    hs = np.r_[h[0], np.exp(np.log(cs[:-1]) + rh[idx])]
    ls = np.r_[lo[0], np.exp(np.log(cs[:-1]) + rl[idx])]
    return cs, hs, ls, dict(D, mid=np.r_[cs[0], cs[:-1]])      # 次の足の始値 = この足の終値とみなす


def load_all(con, t0, t1, evh, tfs):
    """{(時間足, 組): (終値, ATR, 約定の材料, 期間の最初の足)}"""
    out = {}
    for sym in TR.SYMS:
        try:
            h = R.load_1m(con, sym, t0 - 400 * 86400, t1, table="h1")
        except SystemExit as e:
            print(f"  {sym}: 1時間足を飛ばしました({e})", flush=True)
            continue
        h1b = R.resample(h, 60)
        for tf, _ in TFS[:3]:
            if tf in tfs:
                got = tf_data(h, tf, h1b, evh, t0, sym)
                if got:
                    out[(tf, sym)] = got
        del h
        if any(tf in tfs for tf, _ in TFS[3:]):
            try:
                m = P.load_m1_active(con, sym, t0 - 7 * 86400, t1)
            except (SystemExit, sqlite3.OperationalError) as e:
                print(f"  {sym}: 1分足を飛ばしました({e})", flush=True)
                continue
            for tf, _ in TFS[3:]:
                if tf in tfs:
                    got = tf_data(m, tf, h1b, evh, t0, sym)
                    if got:
                        out[(tf, sym)] = got
            del m
    return out


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    if a.old:
        pers = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        tfs = (1440, 240, 60)
    else:
        pers = (("探索", R.EXPLORE), ("確認", R.CONFIRM))
        tfs = tuple(tf for tf, _ in TFS)
    t_s = time.time()
    rows = []
    print("単位: 損益は1回あたりのbps(レバレッジなし)。( )は並べ替えた価格20回の平均、偶然 = 並べ替えた価格で実際以上になった割合")
    for pn, (t0, t1) in pers:
        print(f"\n■ {pn}", flush=True)
        data = load_all(con, t0, t1, evh, tfs)
        for tf, nm in TFS:
            if tf not in tfs:
                continue
            syms = [s for s in TR.SYMS if (tf, s) in data]
            if not syms:
                continue
            act, nul = {}, [{} for _ in range(NNULL)]
            for si, s in enumerate(syms):
                c, h, lo, D, start = data[(tf, s)]
                for key, v in measure(c, h, lo, D, start).items():
                    act[key] = act.get(key, 0) + v
                rng = np.random.default_rng(7919 * si + tf)
                for r in range(NNULL):
                    cs, hs, ls, Ds = null_bars(c, h, lo, D, rng)
                    for key, v in measure(cs, hs, ls, Ds, start).items():
                        nul[r][key] = nul[r].get(key, 0) + v
            print(f"  {nm}({', '.join(syms)}、{time.time() - t_s:.0f}秒)", flush=True)
            for L in LS:
                for k in KS:
                    parts = []
                    for end in NS + ("戻るまで",):
                        v = act[(L, k, end)]
                        if v[0] == 0:
                            continue
                        g = v[1] / v[0] * 1e4
                        net = (v[1] - v[2]) / v[0] * 1e4
                        ng = np.array([z[(L, k, end)][1] / max(z[(L, k, end)][0], 1) * 1e4 for z in nul])
                        p = float(((ng >= g).sum() + 1) / (NNULL + 1))
                        row = [pn, nm, L, k, end, int(v[0]), f"{g:.2f}", f"{net:.2f}", f"{ng.mean():.2f}", f"{p:.2f}"]
                        if end == "戻るまで":
                            mb = v[3] / v[0]
                            nb = np.array([z[(L, k, end)][3] / max(z[(L, k, end)][0], 1) for z in nul])
                            lg = v[4] / v[0]
                            nl = np.array([z[(L, k, end)][4] / max(z[(L, k, end)][0], 1) for z in nul])
                            row += [f"{mb:.1f}", f"{nb.mean():.1f}", f"{((nb >= mb).sum() + 1) / (NNULL + 1):.2f}",
                                    f"{lg:.4f}", f"{nl.mean():.4f}", f"{((nl >= lg).sum() + 1) / (NNULL + 1):.2f}"]
                            parts.append(f"戻るまで {g:+.1f}({ng.mean():+.1f})偶然{p * 100:.0f}% "
                                         f"平均{mb:.0f}本({nb.mean():.0f})偶然{((nb >= mb).sum() + 1) / (NNULL + 1) * 100:.0f}% "
                                         f"200本以上{lg * 100:.1f}%({nl.mean() * 100:.1f}%)偶然{((nl >= lg).sum() + 1) / (NNULL + 1) * 100:.0f}%")
                        else:
                            row += [""] * 6
                            parts.append(f"{end}本 {g:+.1f}({ng.mean():+.1f})偶然{p * 100:.0f}%")
                        rows.append(row)
                    n0 = int(act[(L, k, NS[0])][0])
                    print(f"    平均{L}本・ATR{k:g}倍 {n0}回: " + " / ".join(parts), flush=True)
                    nets = [(act[(L, k, e)][1] - act[(L, k, e)][2]) / max(act[(L, k, e)][0], 1) * 1e4 for e in NS + ("戻るまで",)]
                    print(f"      スプレッドを引いた後: " + " / ".join(f"{e if e == '戻るまで' else str(e) + '本'} {v:+.1f}"
                                                         for e, v in zip(NS + ("戻るまで",), nets)), flush=True)
        del data
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"ma_trend{'_old' if a.old else ''}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["期間", "時間足", "平均の本数", "ATR倍", "終わり", "回数", "引く前bps", "引いた後bps", "並べ替えの引く前bps",
                    "偶然の確率", "戻るまでの本数", "並べ替えの本数", "本数の偶然の確率", "200本以上の割合", "並べ替えの割合", "割合の偶然の確率"])
        w.writerows(rows)
    print(f"\n(結果は {path}、{time.time() - t_s:.0f}秒)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit(cmd_run(a))


if __name__ == "__main__":
    main()
