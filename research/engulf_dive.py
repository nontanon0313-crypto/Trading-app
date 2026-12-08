#!/usr/bin/env python3
"""日足の包み足の深掘り: どんな包み足の後に、包み足の向きへの値動きが続くか。

  python engulf_dive.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python engulf_dive.py run --old     # 2003〜2011年と2012〜2020年(区分の境目は2003〜2011年の値で決める)

定義(結果を見る前に固定。足・約定・売買禁止はtrades.pyと同じ):
  - 包み足: patterns.pyの「包み足」(陽線が直前の陰線の実体を包んだら買い、逆は売り)。日足(NY市場の終了で区切る)。元の向き。
  - 約定: 包み足の次の日足の、売買禁止でない最初の1時間足の始値(通常9時)。約定できない日は数えない。
  - その後の値動き: 約定価格から、1・3・6日後の同じ約定時刻の価格までの変化(bps、包み足の向きで符号)から、
    売買禁止でない全ての日から同じように測った平均(銘柄・期間ごと、向きを合わせる)を引いた超過分。コストは引かない。
    同じ銘柄・同じ向きで、前に数えた包み足からh日以内のものは数えない。
  - 特徴(包み足の確定時点で分かる情報。ATRは前日までの14日の平均値幅):
      前日の実体: 前日の始値と終値の差 ÷ ATR
      包み足の実体: 始値と終値の差 ÷ ATR / 包み足の値幅: 高値と安値の差 ÷ ATR
      逆側のヒゲ: 包み足の向きと逆側のヒゲ(買いなら下ヒゲ)÷ 値幅
      直前5日の逆向きの動き: 5日前の終値から前日の終値までの、包み足と逆向きの動き ÷ ATR
      極値の時刻: その日の中で、逆側の極値(買いなら安値)を付けた1時間足の、日の始まりからの時間(時間)
      極値から終値まで: 逆側の極値を付けてから、日の終わりまでの時間(時間)
  - 前の動き(20本): 20日前の終値から前日の終値までの動き ÷ ATR を、包み足の向きに揃えて
      +2以上=同じ向き(押し・戻りからの再開)、-2以下=逆向き(反転)、その間=レンジ に分ける。
      前の動きの区分ごとに、全体と、逆側のヒゲ・極値の時刻・極値から終値までの3等分(境目は上と同じ)を出す。
  - 買いと売りの別: 買いの包み足と売りの包み足を分け、全体・前の動きの区分ごと・銘柄ごとに出す(値は上と同じ超過分)。
  - 区分: 各特徴を、探索期間(2021〜2023年)の包み足の値で3等分した境目(小・中・大)で分け、確認期間(2024〜2025年)にも同じ境目を使う。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys
import time

import numpy as np

import patterns as P
import research as R
import trades as TR

HS = (1, 3, 6)
PRE_N = 20
PRE_TH = 2.0
PRE_LABS = ("逆向き(反転)", "レンジ", "同じ向き(再開)")
CROSS = ("逆側のヒゲ", "極値の時刻", "極値から終値まで")
FEATS = ("前日の実体", "包み足の実体", "包み足の値幅", "逆側のヒゲ", "直前5日の逆向きの動き", "極値の時刻", "極値から終値まで")
SIG = {nm: fn for nm, _, _, fn in P.SIGNALS}


def collect(con, sym, t0, t1, ev_hours):
    m = R.load_1m(con, sym, t0, t1, table="h1")
    bars = {tf: R.resample(m, tf) for tf in (60, 1440)}
    b, h1 = bars[1440], bars[60]
    n = len(b["ts"])
    cx = P.Ctx(b, sym, 1440)
    tm = TR.exec_view(b, 1440, bars, ev_hours)
    ban, mid = tm["ban"], tm["mid"]
    lg, sh = SIG["包み足"](cx)
    o, hi, lo, c = b["bo"], b["bh"], b["bl"], b["bc"]
    atr = np.r_[np.nan, cx.atr[:-1]]
    fwd = {}
    base = {}
    for h in HS:
        f = np.full(n, np.nan)
        f[:n - h] = (mid[h:] - mid[:-h]) / mid[:-h] * 1e4
        fwd[h] = f
        ok = np.flatnonzero(~ban[:n - h])
        base[h] = float(np.nanmean(f[ok])) if len(ok) else 0.0
    ev = []
    for i in np.flatnonzero(lg | sh):
        if i < PRE_N + 1 or i + 1 >= n or ban[i + 1] or not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        d = 1 if lg[i] else -1
        rng = hi[i] - lo[i]
        wick = ((min(o[i], c[i]) - lo[i]) if d > 0 else (hi[i] - max(o[i], c[i]))) / rng if rng > 0 else np.nan
        # その日の1時間足
        s = np.searchsorted(h1["t0"], b["ts"][i])
        e_ = np.searchsorted(h1["t0"], b["ts"][i + 1]) if i + 1 < n else len(h1["t0"])
        if e_ - s < 3:
            continue
        seg = slice(s, e_)
        k = s + (int(np.argmin(h1["bl"][seg])) if d > 0 else int(np.argmax(h1["bh"][seg])))
        t_ext = (h1["t0"][k] - b["ts"][i]) / 3600.0
        t_end = (h1["t0"][e_ - 1] + 3600 - h1["t0"][k]) / 3600.0
        feats = {"前日の実体": abs(c[i - 1] - o[i - 1]) / atr[i], "包み足の実体": abs(c[i] - o[i]) / atr[i],
                 "包み足の値幅": rng / atr[i], "逆側のヒゲ": wick,
                 "直前5日の逆向きの動き": -d * (c[i - 1] - c[i - 6]) / atr[i], "極値の時刻": t_ext, "極値から終値まで": t_end,
                 "前の動き": d * (c[i - 1] - c[i - 1 - PRE_N]) / atr[i], "向き": d, "銘柄": sym}
        ex = {h: (d * fwd[h][i + 1] - d * base[h]) if np.isfinite(fwd[h][i + 1]) else np.nan for h in HS}
        ev.append((sym, d, i + 1, feats, ex))
    return ev


def thin_events(evs, h):
    out = []
    last = {}
    for sym, d, e, feats, ex in sorted(evs, key=lambda z: (z[0], z[1], z[2])):
        k = (sym, d)
        if k in last and e - last[k] <= h:
            continue
        if not np.isfinite(ex[h]):
            continue
        last[k] = e
        out.append((feats, ex[h]))
    return out


def show(x):
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        return "-"
    m, sd = x.mean(), x.std(ddof=1)
    return f"{len(x)}件 {m:+.1f}bps t{m / (sd / math.sqrt(len(x))) if sd > 0 else 0:.2f}"


def cmd_run(a):
    if getattr(a, "old", False):
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    ev_ts = np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64)
    ev_hours = np.unique(ev_ts // 3600)
    data = {}
    for per, (t0, t1) in TR.PERIODS:
        evs = []
        for sym in TR.SYMS:
            ts = time.time()
            try:
                evs += collect(con, sym, t0, t1, ev_hours)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
        data[per] = evs
    print("\n【日足の包み足(元の向き)の後の、包み足の向きへの超過の値動き】(コスト引く前) 探索 | 確認")
    for h in HS:
        print(f"  全体 {h}日後: " + " | ".join(show([x for _, x in thin_events(data[p], h)]) for p, _ in TR.PERIODS))
    cuts = {}
    for f in FEATS:
        vals = np.array([e[3][f] for e in data["探索"] if np.isfinite(e[3][f])])
        if len(vals) < 9:
            continue
        q1, q2 = np.quantile(vals, [1 / 3, 2 / 3])
        cuts[f] = (q1, q2)
        unit = "時間" if "時刻" in f or "まで" in f else ("割" if f == "逆側のヒゲ" else "×ATR")
        print(f"\n  【{f}】境目: {q1:.2f} / {q2:.2f}({unit}{'、値幅に対する割合' if f == '逆側のヒゲ' else ''})")
        for h in HS:
            parts = []
            for lab, lo_, hi_ in (("小", -np.inf, q1), ("中", q1, q2), ("大", q2, np.inf)):
                row = []
                for p, _ in TR.PERIODS:
                    xs = [x for ft, x in thin_events(data[p], h) if np.isfinite(ft[f]) and lo_ <= ft[f] < hi_]
                    row.append(show(xs))
                parts.append(f"{lab}: {row[0]} | {row[1]}")
            print(f"    {h}日後  " + "  /  ".join(parts))
    print(f"\n【前の動き({PRE_N}本、包み足の向きに揃えて ±{PRE_TH:g}×ATRで区分)】 探索 | 確認")
    for lab, lo_, hi_ in ((PRE_LABS[0], -np.inf, -PRE_TH), (PRE_LABS[1], -PRE_TH, PRE_TH), (PRE_LABS[2], PRE_TH, np.inf)):
        print(f"\n  ■ 前の動き: {lab}")
        for h in HS:
            row = [show([x for ft, x in thin_events(data[p], h) if lo_ <= ft["前の動き"] < hi_]) for p, _ in TR.PERIODS]
            print(f"    全体 {h}日後: {row[0]} | {row[1]}")
        for f in CROSS:
            q1, q2 = cuts[f]
            print(f"    【{f}】")
            for h in HS:
                parts = []
                for lab2, a_, b_ in (("小", -np.inf, q1), ("中", q1, q2), ("大", q2, np.inf)):
                    row = [show([x for ft, x in thin_events(data[p], h)
                                 if lo_ <= ft["前の動き"] < hi_ and np.isfinite(ft[f]) and a_ <= ft[f] < b_]) for p, _ in TR.PERIODS]
                    parts.append(f"{lab2}: {row[0]} | {row[1]}")
                print(f"      {h}日後  " + "  /  ".join(parts))
    print("\n【買いと売りの別】 探索 | 確認")
    pres = ((PRE_LABS[0], -np.inf, -PRE_TH), (PRE_LABS[1], -PRE_TH, PRE_TH), (PRE_LABS[2], PRE_TH, np.inf))
    for dv, dl in ((1, "買い"), (-1, "売り")):
        print(f"\n  ■ {dl}の包み足")
        for h in HS:
            row = [show([x for ft, x in thin_events(data[p], h) if ft["向き"] == dv]) for p, _ in TR.PERIODS]
            print(f"    全体 {h}日後: {row[0]} | {row[1]}")
        for lab, lo_, hi_ in pres:
            for h in HS:
                row = [show([x for ft, x in thin_events(data[p], h) if ft["向き"] == dv and lo_ <= ft["前の動き"] < hi_])
                       for p, _ in TR.PERIODS]
                print(f"    前の動き {lab} {h}日後: {row[0]} | {row[1]}")
        for sym in TR.SYMS:
            for h in HS:
                row = [show([x for ft, x in thin_events(data[p], h) if ft["向き"] == dv and ft["銘柄"] == sym])
                       for p, _ in TR.PERIODS]
                print(f"    {sym} {h}日後: {row[0]} | {row[1]}")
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
