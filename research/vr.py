#!/usr/bin/env python3
"""値動きは戻りやすいか・続きやすいか(分散比)。パターンを使わず、相場全体の性質を測る。

  python vr.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python vr.py run --old     # 2003〜2011年と2012〜2020年

定義(結果を見る前に固定):
  - 価格: 1時間足から作った足(1時間足・4時間足・日足。日足はNY市場の終了で区切る)の終値の中値の対数。6組を別々に。
  - 分散比 VR(q) = q本分の変化(重なりあり)の分散 ÷ (1本分の変化の分散 × q)。q = 2・3・4・6・8・12・24・48本。
    1より小さい=戻りやすい、1より大きい=続きやすい、1=どちらでもない(コイン投げ)。
  - 比べる相手: 各月の中で1本ごとの変化の順番をランダムに入れ替えた値動き(戻り・続きの性質だけを消したもの)を200回作り、
    その分散比の平均と標準偏差から z=(実際-平均)÷標準偏差 を出す。
出力: 画面への要約。
"""
import argparse
import sqlite3
import sys

import numpy as np

import research as R
import trades as TR

TFS = ((60, "1時間足"), (240, "4時間足"), (1440, "日足"))
QS = (2, 3, 4, 6, 8, 12, 24, 48)
NSHUF = 200


def vr_all(r, qs):
    c = np.r_[0.0, np.cumsum(r)]
    v1 = r.var()
    out = []
    for q in qs:
        d = c[q:] - c[:-q]
        out.append(d.var() / (q * v1) if v1 > 0 else np.nan)
    return np.array(out)


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    rng = np.random.default_rng(3)
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            try:
                m = R.load_1m(con, sym, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            for tf, _ in TFS:
                b = R.resample(m, tf)
                mid = (b["ac"] + b["bc"]) / 2
                r = np.diff(np.log(mid))
                mon = (b["ts"][1:] // 86400).astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)
                groups = [np.flatnonzero(mon == mm) for mm in np.unique(mon)]
                qs = [q for q in QS if q < len(r) // 10]
                real = vr_all(r, qs)
                sims = np.empty((NSHUF, len(qs)))
                for s in range(NSHUF):
                    rr = r.copy()
                    for g in groups:
                        rr[g] = r[rng.permutation(g)]
                    sims[s] = vr_all(rr, qs)
                res[(per, sym, tf)] = (qs, real, sims.mean(0), sims.std(0, ddof=1), len(r))
            print(f"  {per} {sym}: 完了", flush=True)
    pers = [p for p, _ in TR.PERIODS]
    print("\n【分散比】VR(q本) 実際 (入れ替えの平均) z。1より小さい=戻りやすい、大きい=続きやすい。探索 | 確認")
    for tf, name in TFS:
        print(f"\n■ {name}")
        for sym in TR.SYMS:
            if any((p, sym, tf) not in res for p in pers):
                continue
            print(f"  {sym}  ({res[(pers[0], sym, tf)][4]}本 | {res[(pers[1], sym, tf)][4]}本)")
            qs = [q for q in res[(pers[0], sym, tf)][0] if q in res[(pers[1], sym, tf)][0]]
            for q in qs:
                cells = []
                for p in pers:
                    qq, real, mu, sd, _ = res[(p, sym, tf)]
                    k = qq.index(q)
                    z = (real[k] - mu[k]) / sd[k] if sd[k] > 0 else 0.0
                    cells.append(f"{real[k]:.3f} ({mu[k]:.3f}) z{z:+.1f}")
                print(f"    {q}本: {cells[0]} | {cells[1]}")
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
