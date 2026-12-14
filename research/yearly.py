#!/usr/bin/env python3
"""手法A・B(今のボットの決まり)の、候補の設定ごとの年ごとの損益(2026-12-14)。

  python yearly.py run

候補: Bの重み1・倍率3 / Bの重み0.75・倍率4 / Bの重み0.5・倍率5(最大下落−49%以内の候補)と、参考に Bの重み1・倍率4 / 倍率6(今)。
手法Aの決済は今のボットと同じ(追いかけ ATR1倍・最長40日)。スワップあり。期間は 2003〜2011 / 2012〜2020 / 2021〜2023 / 2024〜2025年
(lev_check.py と同じ計算。期間ごとに資金を始め直す)。年ごとの損益は、その年の日々の損益を掛け合わせたもの。
出力: 画面(年ごとの表、負けた年の数・割合、最悪の年、日・月・年の勝率(期間ごとと全体))。
"""
import argparse
import copy
import sys

import numpy as np

import carry_trend as CT
import daily_pf as DP
import hold as H
import trades as TR

CURRENT = ("最長", (("追いかけ", 1), 40))
CANDS = ((1.0, 3), (0.75, 4), (0.5, 5), (1.0, 4), (1.0, 6))


def cmd_run(a):
    cfg = DP.with_default({})
    base = TR.PERIODS
    years = {}
    wins = {}                                                       # (重み, 倍率) → {期間: (日の損益, 月の損益)}
    for old in (True, False):
        TR.PERIODS = base
        data, pers = H.load_periods(argparse.Namespace(old=old), cfg)
        for w, L in CANDS:
            c = copy.deepcopy(cfg)
            c["B"]["重み"] = w
            for p in pers:
                s = H.simulate(data[p], CURRENT, L, c)
                dd = (s["days"] + 0).astype("datetime64[D]")
                mo = dd.astype("datetime64[M]").astype(np.int64)
                mr = np.array([np.prod(1 + s["r"][mo == m]) - 1 for m in np.unique(mo) if (mo == m).sum() >= 5])
                pname = ("2003〜2011年" if p == "探索" else "2012〜2020年") if old else ("2021〜2023年" if p == "探索" else "2024〜2025年")
                wins.setdefault((w, L), {})[pname] = (s["r"], mr)
                yr = (s["days"] + 0).astype("datetime64[D]").astype("datetime64[Y]").astype(np.int64) + 1970
                for y, v in CT.stats(s["days"], s["r"])["years"].items():
                    if (yr == y).sum() >= 20:                       # 期間の端の数日だけの年は除く
                        years.setdefault((w, L), {})[y] = v
    TR.PERIODS = base
    ys = sorted({y for v in years.values() for y in v})
    if not ys:
        print("データが足りません")
        return 1
    print("\n年ごとの損益(%)。Bの重み・倍率")
    print("  年    " + "".join(f"{f'重み{w:g}・倍率{L}':>14s}" for w, L in CANDS))
    for y in ys:
        print(f"  {y}  " + "".join(f"{years[k].get(y, float('nan')) * 100 + 0.0:+13.1f} " for k in CANDS))
    print("\n負けた年(年の損益がマイナス)")
    for w, L in CANDS:
        v = [years[(w, L)][y] for y in ys if y in years[(w, L)]]
        neg = [x for x in v if x < 0]
        worst = min(v)
        wy = [y for y in ys if years[(w, L)].get(y) == worst][0]
        print(f"  重み{w:g}・倍率{L}: {len(neg)}年 / {len(v)}年({len(neg) / len(v) * 100:.0f}%)"
              f" 負けた年の平均 {sum(neg) / len(neg) * 100 if neg else 0:+.1f}% 最悪の年 {wy}年 {worst * 100:+.1f}%")
    print("\n勝率(プラスの割合)。日: 損益がゼロでない日のうち / 月: 5日以上ある月 / 年: 20日以上ある年")
    for w, L in CANDS:
        print(f"  重み{w:g}・倍率{L}:")
        allr, allm = [], []
        for pname, (r, mr) in wins[(w, L)].items():
            rz = r[r != 0]
            yv = [v for y, v in years[(w, L)].items() if int(pname[:4]) <= y <= int(pname[5:9])]
            print(f"    {pname}: 日 {(rz > 0).mean() * 100:.0f}%({len(rz)}日) 月 {(mr > 0).mean() * 100:.0f}%({len(mr)}か月)"
                  f" 年 {sum(v > 0 for v in yv)}/{len(yv)}年")
            allr.append(rz)
            allm.append(mr)
        rz, mr = np.concatenate(allr), np.concatenate(allm)
        yv = list(years[(w, L)].values())
        print(f"    全体: 日 {(rz > 0).mean() * 100:.0f}%({len(rz)}日) 月 {(mr > 0).mean() * 100:.0f}%({len(mr)}か月)"
              f" 年 {sum(v > 0 for v in yv) / len(yv) * 100:.0f}%({sum(v > 0 for v in yv)}/{len(yv)}年)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit(cmd_run(a))


if __name__ == "__main__":
    main()
