#!/usr/bin/env python3
"""手法Aの決済「追いかけ」の自己テスト(模擬データ)。

  python selftest_trail.py

確かめること:
  1. daily_pf.positions(ボット・毎朝の通知と同じ判定)の手法Aの向きが、hold.py の
     「最も有利な終値からATR1倍戻したら(最長40日)」(倍率1)と日ごとに一致する
  2. 戻したことによる決済と、40日での決済の両方が起きている
  3. 決済の線が手計算と一致する(買い: 終値の最高値 − ATR、売り: 最安値 + ATR)
"""
import os
import sqlite3
import sys
import tempfile

import numpy as np

import daily_pf as DP
import hold as H
import research as R
import selftest_dip as SD
import selftest_sides as SS
import trades as TR


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    SS.make_db(R.DB_PATH, 2020, 2026)
    SD.add_macro(R.DB_PATH, 2003, 2026)
    con = sqlite3.connect(R.DB_PATH)
    cfg = DP.with_default({"A": {"決済": "追いかけ", "保有日数": 40, "ATR倍": 1.0}})
    inputs = DP.load_inputs(con)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    t0, t1 = R.EXPLORE
    data = H.prepare(con, t0, t1, cfg, inputs, evh)
    tr = {}
    H.simulate(data, ("最長", (("追いかけ", 1), 40)), 1, cfg, trace=tr)
    bad = n = n_trail = n_days = 0
    for sym in data:
        m = R.load_1m(con, sym, t0, t1, table="h1")
        bars = {60: R.resample(m, 60), 1440: R.resample(m, 1440)}
        b = bars[1440]
        tm = TR.exec_view(b, 1440, bars, evh)
        pa, pb, okd = DP.positions(b, tm, sym, *inputs, cfg)
        for k in range(1, len(pa)):
            if (sym, k) in tr:
                n += 1
                bad += int(tr[(sym, k)][0] != int(np.sign(pa[k])))
        # 決済の理由を数える(向きが0になった日に、最長に達していたか)
        mc = (b["bc"] + b["ac"]) / 2
        cx = DP.P.Ctx(b, sym, 1440)
        e = None
        for k in range(1, len(pa)):
            if pa[k] and not pa[k - 1]:
                e = k
            if pa[k - 1] and not pa[k] and e is not None:
                _, _, hit = DP.trail_state(int(np.sign(pa[k - 1])), mc, e, k - 1, cx.atr[e - 1], 1.0)
                n_trail += int(hit)
                n_days += int(k >= e + 40)
                e = None
    check(f"手法Aの向きが hold.py と一致({n}日 / 違い{bad}日)", n > 300 and bad == 0)
    check(f"戻したことによる決済 {n_trail}回・40日での決済 {n_days}回が両方起きている", n_trail > 5 and n_days > 0)
    mc = np.array([100, 101, 103, 102, 101.9, 104, 102.5])
    b1 = DP.trail_state(1, mc, 1, 4, 1.0, 1.0)
    b2 = DP.trail_state(1, mc, 1, 6, 1.0, 1.0)
    s1 = DP.trail_state(-1, 200 - mc, 1, 4, 1.0, 1.0)
    check(f"決済の線が手計算と一致(買い: 最高値103→線102、終値101.9で決済 / 最高値104→線103、終値102.5で決済 / 最高値の日は決済しない / 売りは逆)",
          b1 == (103.0, 102.0, True) and b2 == (104.0, 103.0, True) and s1 == (97.0, 98.0, True)
          and DP.trail_state(1, mc, 1, 2, 1.0, 1.0)[2] is False)
    print("\n全て合格" if ok else "\n不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
