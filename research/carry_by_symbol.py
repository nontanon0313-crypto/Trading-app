#!/usr/bin/env python3
"""carry_trend.pyの戦略を、銘柄ごとに分けて測る(等配分の全体ではなく、1銘柄だけで持った場合)。

  python carry_by_symbol.py run            # 6銘柄
  python carry_by_symbol.py run USDJPY     # 指定した銘柄だけ、年ごとの内訳も出す

出力:
  - 銘柄ごとの、買い持ち(常に買い、スワップ込み)と各戦略の年率(複利)・最大下落。コスト1倍・上乗せ0%。
  - 指定した銘柄の、年ごとの収益と、その年の買い・売り・ノーポジションの日数の割合。
定義・計算はcarry_trend.pyと同じ関数を使う。
"""
import sqlite3
import sys

import numpy as np

import carry_trend as C
import research as R


def one(D, s, rates, vix, kind, L):
    if kind == "hold":
        me = C.month_ends(D["ym"])
        mp = np.ones(len(me), dtype=np.int64)
    else:
        me, mp = C.signals(D, s, rates, vix, kind, L)
    r, p = C.daily_returns(D, s, rates, me, mp, 1, 0.0)
    return r, p


def main():
    if len(sys.argv) < 2 or sys.argv[1] != "run":
        raise SystemExit("使い方: python carry_by_symbol.py run [銘柄]")
    pick = sys.argv[2] if len(sys.argv) > 2 else None
    con = sqlite3.connect(R.DB_PATH)
    rates, vix = C.load_monthly_rates(con), C.load_vix(con)
    strats = [("買い持ち", "hold", 0)] + [(n, k, L) for n, k, L, _ in C.STRATS]
    syms = [pick] if pick else list(C.SYMS)
    print("【銘柄ごとの年率(複利) / 最大下落】2003〜2025年。コスト1倍・上乗せ0%")
    print("銘柄 | " + " | ".join(n for n, _, _ in strats))
    detail = {}
    for s in syms:
        D = C.load_daily(con, s)
        cells = []
        for n, k, L in strats:
            r, p = one(D, s, rates, vix, k, L)
            st = C.stats(D["ts"] // 86400, r)
            cells.append(f"{C.pct(st['cagr'])} / {C.pct(st['maxdd'])}")
            detail[n] = (st, p)
        print(f"{s} | " + " | ".join(cells))
    if pick:
        D = C.load_daily(con, pick)
        years = D["ts"].astype("datetime64[s]").astype("datetime64[Y]").astype(np.int64) + 1970
        print(f"\n【{pick} 年ごとの収益(複利) / その年の買い・売り・なしの日数の割合】")
        print("年 | 年初→年末の価格 | " + " | ".join(n for n, _, _ in strats))
        for y in sorted(set(years.tolist())):
            m = years == y
            px = D["mc"][m]
            row = [f"{px[0]:.2f}→{px[-1]:.2f}"]
            for n, _, _ in strats:
                st, p = detail[n]
                pp = p[m]
                row.append(f"{C.pct(st['years'][y])} (買{(pp > 0).mean() * 100:.0f}/売{(pp < 0).mean() * 100:.0f}/無{(pp == 0).mean() * 100:.0f})")
            print(f"{y} | " + " | ".join(row))
        print("\n【円とドルの短期金利(各年の平均、年率%)】キャリーの向きの根拠")
        ym0 = {y: [(y - 1970) * 12 + k for k in range(12)] for y in sorted(set(years.tolist()))}
        for y, ms in ym0.items():
            u = [rates["USD"][m] for m in ms if m in rates["USD"]]
            j = [rates["JPY"][m] for m in ms if m in rates["JPY"]]
            print(f"{y} | USD {np.mean(u):.2f} | JPY {np.mean(j):.2f}")


if __name__ == "__main__":
    main()
