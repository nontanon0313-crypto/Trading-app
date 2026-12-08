#!/usr/bin/env python3
"""安値の切り上げ(売りは高値の切り下げ)が続く流れの中の、「塊」の包み足の後の値動き。

  python stairs.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python stairs.py run --old     # 2003〜2011年と2012〜2020年

定義(ご確認いただいた内容。結果を見る前に固定):
  - 節目: ジグザグ(38.2%、breakout.pyと同じ)で確定した安値・高値。確定した足の時点で分かったものとして扱う。
  - 上昇の流れ(買い):
      始まり: 新しく確定した安値が、1つ前に確定した安値より高い。基準の安値=その安値、切り上げ回数=1、
             流れの始まりの足=1つ前の安値の足。
      続く間: 新しい安値が確定するたびに、基準の安値より高ければ回数+1で基準をその安値に上げる。
             基準より低い(ヒゲで一時的に下回った)ときは、回数も基準も変えない(塊で見る)。
      終わり: 終値が基準の安値を下回った足。
    下降の流れ(売り)は高値で逆に同じ。
  - 高値の条件: 「問わない」と「高値も切り上げ」(合図の時点で、直前に確定した高値が1つ前の高値より高い。売りは安値の切り下げ)。
  - 塊: 同じ色の足が続いたら1つにまとめる(始値=最初の足の始値)。始値と終値が同じ足は直前の塊に含める。bidの始値・終値。
  - 合図(買い): 陽線の塊の途中で、終値が直前の陰線の塊の始値を上回った最初の足。上昇の流れが続いている間のものだけ。
    次の足で約定(trades.pyのexec_viewと同じ。売買禁止の足では約定しない)。売りは逆。
  - 分け方: 切り上げ回数(1・2・3〜4・5〜8・9以上)、流れの始まりからの本数(〜24・25〜99・100以上)。
  - その後の値動き: 1・3・6・12・24本後の約定価格までの変化(bps、向きで符号)から、売買禁止でない全ての足の平均を引いた超過分。
    コストは引かない。同じ銘柄・同じ向き・同じ区分で、前に数えたものからh本以内のものは数えない。
  - 流れの終わりまで保有: 合図で入り、流れが終わった足の次の足で決済(売買禁止なら次の約定できる足)。保有中の新しい合図は数えない。
    損益はOANDAプロコースの往復スプレッドを引いたbps(スワップなし)。基準は引かない(買いと売りを並べて比べる)。
  - 足: 1時間足・4時間足・日足。6組を合算。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys
import time

import numpy as np

import entry_exit as EE
import research as R
import sweep as S
import trades as TR

TFS = ((60, "1時間足"), (240, "4時間足"), (1440, "日足"))
HS = (1, 3, 6, 12, 24)
CNT_BINS = ((1, 1, "1回"), (2, 2, "2回"), (3, 4, "3〜4回"), (5, 8, "5〜8回"), (9, 10 ** 9, "9回以上"))
AGE_BINS = ((0, 24, "〜24本"), (25, 99, "25〜99本"), (100, 10 ** 9, "100本以上"))
SIDES = ((1, "買い(安値の切り上げ)"), (-1, "売り(高値の切り下げ)"))
HHS = ("問わない", "高値も切り上げ")


def run_state(h, l, c):
    """各足の時点での流れの状態。戻り値: {向き: (有効, 回数, 始まりの足, 基準, 高値の条件)} の配列の組"""
    n = len(c)
    conf = {}
    for d, e_i, i in S.pivots(h, l):
        conf.setdefault(i, []).append((d, e_i))
    out = {}
    for side in (1, -1):
        act = np.zeros(n, bool)
        cnt = np.zeros(n, np.int64)
        start = np.zeros(n, np.int64)
        hh = np.zeros(n, bool)
        on, k, st, ref = False, 0, 0, np.nan
        lows, highs = [], []          # 確定した(足, 値)
        for i in range(n):
            for d, e_i in conf.get(i, []):
                if d == -1:
                    lows.append((e_i, l[e_i]))
                else:
                    highs.append((e_i, h[e_i]))
                # 買いの流れは安値、売りの流れは高値で判定
                piv = lows if side == 1 else highs
                if (side == 1 and d == -1) or (side == -1 and d == 1):
                    v = piv[-1][1]
                    if on:
                        if (side == 1 and v > ref) or (side == -1 and v < ref):
                            k += 1
                            ref = v
                    elif len(piv) >= 2 and ((side == 1 and v > piv[-2][1]) or (side == -1 and v < piv[-2][1])):
                        on, k, st, ref = True, 1, piv[-2][0], v
            if on and ((side == 1 and c[i] < ref) or (side == -1 and c[i] > ref)):
                on = False
            act[i] = on
            cnt[i] = k if on else 0
            start[i] = st
            other = highs if side == 1 else lows
            hh[i] = len(other) >= 2 and ((side == 1 and other[-1][1] > other[-2][1]) or (side == -1 and other[-1][1] < other[-2][1]))
        out[side] = (act, cnt, start, hh)
    return out


def block_signals(o, c):
    """{向き: 合図の足の配列}。塊の包み足。"""
    n = len(c)
    col = np.sign(c - o).astype(np.int64)
    sig = {1: np.zeros(n, bool), -1: np.zeros(n, bool)}
    cur, cur_open = 0, np.nan
    prev_open = {1: np.nan, -1: np.nan}       # 直前の(色)の塊の始値
    done = False
    for i in range(n):
        cl = col[i]
        if cl != 0 and cl != cur:
            if cur != 0:
                prev_open[cur] = cur_open
            cur, cur_open, done = cl, o[i], False
        if cur == 1 and not done and np.isfinite(prev_open[-1]) and c[i] > prev_open[-1]:
            sig[1][i] = True
            done = True
        elif cur == -1 and not done and np.isfinite(prev_open[1]) and c[i] < prev_open[1]:
            sig[-1][i] = True
            done = True
    return sig


def hl_label(side, hl):
    if side == 1:
        return "高値は問わない" if hl == "問わない" else "高値も切り上げ"
    return "安値は問わない" if hl == "問わない" else "安値も切り下げ"


def bin_of(v, bins):
    for lo, hi, lab in bins:
        if lo <= v <= hi:
            return lab
    return None


def collect(con, sym, t0, t1, evh, acc, hold):
    m = R.load_1m(con, sym, t0, t1, table="h1")
    bars = {tf: R.resample(m, tf) for tf in (60, 240, 1440)}
    for tf, _ in TFS:
        b = bars[tf]
        n = len(b["ts"])
        tm = TR.exec_view(b, tf, bars, evh)
        ban, mid = tm["ban"], tm["mid"]
        nx = np.r_[TR.next_ok(ban), n]
        st = run_state(b["bh"], b["bl"], b["bc"])
        sg = block_signals(b["bo"], b["bc"])
        cost = TR.OANDA[sym] / np.nanmedian(mid) * 1e4
        fb = {}
        for h in HS:
            f = np.full(n, np.nan)
            f[:n - h] = (mid[h:] - mid[:-h]) / mid[:-h] * 1e4
            ok = np.flatnonzero(~ban[:n - h])
            fb[h] = (f, float(np.nanmean(f[ok])) if len(ok) else 0.0)
        for side, _ in SIDES:
            act, cnt, start, hh = st[side]
            idx = np.flatnonzero(sg[side] & act)
            idx = idx[idx + 1 < n]
            labels = []
            for i in idx:
                ks = []
                for hl in HHS:
                    if hl == "高値も切り上げ" and not hh[i]:
                        continue
                    ks += [(hl, "全体"), (hl, "回数 " + bin_of(cnt[i], CNT_BINS)), (hl, "本数 " + bin_of(i - start[i], AGE_BINS))]
                labels.append(ks)
            groups = {}
            for i, ks in zip(idx, labels):
                for k in ks:
                    groups.setdefault(k, []).append(i + 1)
            for k, es in groups.items():
                es = np.array(es, dtype=np.int64)
                for h in HS:
                    f, base = fb[h]
                    ee = es[es < n - h]
                    ee = ee[~ban[ee]]
                    ee = EE.thin(np.unique(ee), h)
                    if len(ee):
                        x = side * (f[ee] - base)
                        acc.add((tf, side) + k + (h,), x[np.isfinite(x)])
            # 流れの終わりまで保有
            for hl in HHS:
                busy = -1
                for i in idx:
                    if i < busy or (hl == "高値も切り上げ" and not hh[i]):
                        continue
                    e = i + 1
                    if ban[e]:
                        continue
                    j = e
                    while j < n and act[j]:
                        j += 1
                    if j + 1 >= n:
                        break
                    x = int(nx[j + 1])
                    if x >= n:
                        break
                    pnl = side * (mid[x] - mid[e]) / mid[e] * 1e4 - cost
                    hold.setdefault((tf, side, hl), []).append((pnl, x - e))
                    busy = x


def tstr(v):
    v = np.asarray(v, float)
    if len(v) < 2:
        return "-"
    sd = v.std(ddof=1)
    return f"{len(v)}件 {v.mean():+.2f}bps t{(v.mean() / (sd / math.sqrt(len(v))) if sd > 0 else 0):.2f}"


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        acc, hold = EE.Acc(), {}
        for sym in TR.SYMS:
            ts = time.time()
            try:
                collect(con, sym, t0, t1, evh, acc, hold)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
        res[per] = (acc, hold)
    pers = [p for p, _ in TR.PERIODS]
    print("\n【流れの中の塊の包み足の後、合図の向きへの超過の値動き】(コスト引く前、6組合算) 各h本後: 探索 | 確認")
    keys = ["全体"] + ["回数 " + b[2] for b in CNT_BINS] + ["本数 " + b[2] for b in AGE_BINS]
    for tf, name in TFS:
        print(f"\n■ {name}")
        for side, sl in SIDES:
            for hl in HHS:
                print(f"  {sl} {hl_label(side, hl)}")
                for k in keys:
                    cells = []
                    for h in HS:
                        c = []
                        for p in pers:
                            s = res[p][0].stats((tf, side, hl, k, h))
                            c.append(f"{s[1]:+.1f}(t{s[3]:.1f},{s[0]})" if s else "-")
                        cells.append(f"{h}本 {c[0]}|{c[1]}")
                    print(f"    {k}: " + " / ".join(cells))
        print(f"  流れの終わりまで保有(コスト込み、基準は引かない): 探索 | 確認")
        for side, sl in SIDES:
            for hl in HHS:
                cells = []
                for p in pers:
                    v = res[p][1].get((tf, side, hl), [])
                    pnl = [x for x, _ in v]
                    bars_ = [y for _, y in v]
                    cells.append(f"{tstr(pnl)} 勝率{np.mean(np.array(pnl) > 0) * 100:.0f}% 平均保有{np.mean(bars_):.0f}本" if len(v) > 1 else "-")
                print(f"    {sl} {hl_label(side, hl)}: {cells[0]} | {cells[1]}")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
