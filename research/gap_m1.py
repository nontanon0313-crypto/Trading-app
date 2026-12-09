#!/usr/bin/env python3
"""週明けの窓を、1分足(5分足)で細かく確かめる。取得済みの1分足がある銘柄(EURJPYなど)だけ。

  python gap_m1.py run

定義(popular.py の窓埋めと同じ。結果を見る前に固定):
  - 窓: 週明け最初の足の始値(中値)と、その前の足(金曜最後)の終値(中値)の差。週明けより前に終わった日足の14日ATRの0.1倍以上 / 0.3倍以上。
  - 埋まるまでの時間: 週明けの始値から、5分足の高値・安値が金曜の終値に届くまでの時間。5分以内 / 15分 / 30分 / 1時間 / 2時間 / 6時間 / 24時間以内 / それ以降。
  - 9時の時点で埋まっていない窓: 週明けの売買禁止でない最初の5分足(通常は月曜9時)で、窓を埋める向き(金曜の終値の向き)に入る。
    1・3・6・12・24時間後(12・36・72・144・288本後)の約定価格までの変化(bps)から、売買禁止でない全ての5分足の平均を引いた超過分。
    プラス=埋まる向き、マイナス=開いた向きに続く。コストは引かない。
  - 期間: その銘柄の1分足がある全ての期間。年ごとの件数も出す。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys

import numpy as np

import patterns as P
import research as R
import trades as TR

H_BARS = ((1, 12), (3, 36), (6, 72), (12, 144), (24, 288))
FILL_MIN = (5, 15, 30, 60, 120, 360, 1440)


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    syms = con.execute("SELECT symbol, MIN(ts), MAX(ts), COUNT(*) FROM m1 GROUP BY symbol").fetchall()
    print("【週明けの窓(1分足・5分足)】")
    for sym, t0, t1, cnt in syms:
        if cnt < 100000:
            continue
        m = R.load_1m(con, sym, int(t0), int(t1) + 60, table="m1")
        b = R.resample(m, 5)
        bd = R.resample(m, 1440)
        tm = TR.exec_view(b, 5, {5: b}, evh)
        ban, mid = tm["ban"], tm["mid"]
        nx = np.r_[TR.next_ok(ban), len(ban)]
        n = len(mid)
        mo = (b["ao"] + b["bo"]) / 2
        mc = (b["ac"] + b["bc"]) / 2
        mh, ml = (b["ah"] + b["bh"]) / 2, (b["al"] + b["bl"]) / 2
        atr = P.atr_sma(bd["bh"], bd["bl"], bd["bc"])
        starts = np.flatnonzero(np.diff(b["ts"]) > 24 * 3600) + 1
        d0 = np.datetime64(int(t0), "s").astype("datetime64[D]")
        d1 = np.datetime64(int(t1), "s").astype("datetime64[D]")
        print(f"\n■ {sym}  1分足の期間 {d0}〜{d1}(週明け {len(starts)}回)")
        base = {}
        for hh, k in H_BARS:
            f = np.full(n, np.nan)
            f[:n - k] = (mid[k:] - mid[:-k]) / mid[:-k] * 1e4
            ok = np.flatnonzero(~ban[:n - k])
            base[k] = (f, float(np.nanmean(f[ok])))
        for th in (0.1, 0.3):
            fills, res, yrs = [], {k: [] for _, k in H_BARS}, {}
            for i in starts:
                j = np.searchsorted(bd["ts"], b["ts"][i], side="right") - 2
                if j < 0 or not np.isfinite(atr[j]):
                    continue
                fc = mc[i - 1]
                gap = mo[i] - fc
                if abs(gap) < th * atr[j]:
                    continue
                y = str(np.datetime64(int(b["ts"][i]), "s").astype("datetime64[Y]"))
                yrs[y] = yrs.get(y, 0) + 1
                # 埋まるまでの時間
                end = min(n, i + 288 * 2)
                hit = np.flatnonzero((ml[i:end] <= fc) if gap > 0 else (mh[i:end] >= fc))
                mins = (b["ts"][i + hit[0]] - b["ts"][i]) / 60 + 5 if len(hit) else np.inf
                fills.append(mins)
                e = int(nx[i])
                if e >= n:
                    continue
                if len(hit) and i + hit[0] < e:
                    continue                      # 入る前に埋まった
                d = -int(np.sign(gap))
                for _, k in H_BARS:
                    f, bs = base[k]
                    if e < n - k and np.isfinite(f[e]):
                        res[k].append(d * (f[e] - bs))
            fills = np.array(fills)
            print(f"  窓がATRの{th}倍以上: {len(fills)}回(" + "、".join(f"{y}年 {c}回" for y, c in sorted(yrs.items())) + ")")
            if len(fills):
                cum = "、".join(f"{x}分以内 {np.mean(fills <= x) * 100:.0f}%" for x in FILL_MIN)
                print(f"    埋まるまでの時間(累計): {cum}、24時間以内に埋まらない {np.mean(fills > 1440) * 100:.0f}%")
            cells = []
            for hh, k in H_BARS:
                v = np.array(res[k])
                if len(v) >= 2:
                    t = v.mean() / (v.std(ddof=1) / math.sqrt(len(v))) if v.std() > 0 else 0.0
                    cells.append(f"{hh}時間後 {v.mean():+.1f}bps(t{t:.2f},{len(v)}回)")
                else:
                    cells.append(f"{hh}時間後 -")
            print("    9時に埋まっていない窓の、埋まる向きへの超過分: " + " / ".join(cells))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
