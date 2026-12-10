#!/usr/bin/env python3
"""採用中の押し目(押し目B 5%・60日)のタイミングに意味があるかを、ランダムな時期に5倍にした場合と比べる。

  python dip_random.py           # 探索・確認・1991〜1999年・2026年をまとめて測る

定義(結果を見る前に固定。README.md の「押し目のタイミングに意味があるか」):
  - 実際: 採用中の方法(米国S500・3倍・高値から10%で決済・毎月初めに戻す・GMOの扱い)に、押し目の間だけ+2倍(5倍)。
    押し目の判定は運用と同じく、期間の前の履歴から動かす
  - ランダム: 同じ期間に、実際と同じ回数だけ、ランダムな日から60営業日、5倍にする(200回、乱数の種は0で固定)。
    始める日は「高値から10%の予兆が出ていない日」から選ぶ。回どうしは重ならない(重ならない並べ方を一様に選ぶ)。途中で高値から10%下げたら、
    その回の5倍は終わり(実際の押し目と同じ)。期間の最後で60営業日に満たない回は、そこで終わり
  - 比べ方: 実際の年率が、ランダム200回の上位5%(95パーセンタイル)を上回るか。違反したランダムは年率 −100% として数える
  - 判断: 探索・確認・1991〜1999年の3つ全てで上位5%を上回れば「タイミングに意味がある」。
    1つでも上回らなければ「意味があるとは言えない」(2026年は何度も見たデータのため、参考として示すだけ)
  - あわせて、実際の押し目1回ごとに、合図の日・終わりの日・その間のS&P500の動きを示す
"""
import sys

import numpy as np

import hold_dip as P
import hold_long as H
import hold_risk as R

PERIODS = (("explore", "探索 2000〜15年"), ("confirm", "確認 2016〜25年"), ("pre", "1991〜99年"), ("final", "2026年(参考)"))
DIP = (0.05, 60, 200)
K = 2
LEN = 60
TRIALS = 200
SEED = 0
SYM = "^GSPC"


def actual_on(data, end):
    """押し目の間か(全ての日)。運用と同じく、最初の日から順に判定する"""
    ser = data.s[SYM]
    sw = P.Swing(data, 1, DIP[0], DIP[1], DIP[2], floor=0.10)
    return np.array([sw(SYM, d, "US") for d in ser.dates])


def floor_array(data):
    hi, _, _ = P.arrays(data, SYM, 200)
    return data.s[SYM].c <= hi * 0.9


def events(on, i0, i1):
    """[i0, i1] の中の押し目の回(連続して True の区間)。[(始まりの位置, 終わりの位置)]"""
    out, s = [], None
    for i in range(i0, i1 + 1):
        if on[i] and s is None:
            s = i
        if not on[i] and s is not None:
            out.append((s, i - 1))
            s = None
    if s is not None:
        out.append((s, i1))
    return out


def random_on(n_ev, i0, i1, floor, rng, length=LEN):
    """ランダムな日から length 営業日の回を n_ev 回(重ならない)。高値から10%で、その回は終わり"""
    n = len(floor)
    on = np.zeros(n, bool)
    if n_ev == 0:
        return on
    cand = [i for i in range(i0, i1 + 1) if not floor[i]]    # 始まりの日は、高値から10%の予兆が出ていない日
    span = len(cand) - n_ev * length          # 重ならない並べ方を一様に選ぶ(間を詰めた位置を選んでから広げる)
    if span < n_ev:
        raise RuntimeError("期間が短く、重ならない回を並べられません")
    v = np.sort(rng.choice(span, size=n_ev, replace=False))
    starts = [cand[int(x) + k * length] for k, x in enumerate(v)]
    for s in starts:
        for i in range(s, min(s + length, i1 + 1)):
            if floor[i]:
                break
            on[i] = True
    return on


def run_with(data, elig, start, end, on):
    idx = data.s[SYM].idx
    name, lev, _ = P.BASE
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=P.base_risk(data), gmo=True,
                  boost=lambda s, d, m: K if on[idx[d]] else 0).run()


def run_base(data, elig, start, end):
    name, lev, _ = P.BASE
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=P.base_risk(data), gmo=True).run()


def measure(db, period, trials=TRIALS):
    start, end, data, elig = P.setup(db, period)
    ser = data.s[SYM]
    dates = ser.dates
    i0 = next(i for i, d in enumerate(dates) if d >= start)
    i1 = max(i for i, d in enumerate(dates) if d <= end)
    on = actual_on(data, end)
    ev = events(on, i0, i1)
    act = run_with(data, elig, start, end, on)
    base = run_base(data, elig, start, end)
    fl = floor_array(data)
    rng = np.random.default_rng(SEED)
    rnd = []
    for _ in range(trials):
        r = run_with(data, elig, start, end, random_on(len(ev), i0, i1, fl, rng))
        rnd.append(-100.0 if r["違反"] else r["年率%"])
    rnd = np.array(rnd)
    a = -100.0 if act["違反"] else act["年率%"]
    return {"期間": period, "実際": a, "3倍のまま": base["年率%"], "ランダム平均": float(rnd.mean()),
            "ランダム中央": float(np.median(rnd)), "ランダム上位5%": float(np.percentile(rnd, 95)),
            "ランダムの違反": int((rnd == -100.0).sum()), "実際より良いランダム": int((rnd >= a).sum()),
            "回数": len(ev), "回": [(dates[s], dates[e], float(ser.c[s]), float(ser.c[e])) for s, e in ev]}


def main():
    db = sys.argv[1] if len(sys.argv) > 1 else P.DB_PATH
    res = {}
    for period, label in PERIODS:
        m = measure(db, period)
        res[period] = m
        print(f"\n{label}: 押し目 {m['回数']}回")
        print(f"  実際 {m['実際']:6.2f}% / 3倍のまま {m['3倍のまま']:6.2f}% / ランダム 平均 {m['ランダム平均']:6.2f}% "
              f"中央 {m['ランダム中央']:6.2f}% 上位5% {m['ランダム上位5%']:6.2f}%(違反 {m['ランダムの違反']}回)")
        print(f"  実際以上だったランダム: {m['実際より良いランダム']} / {TRIALS}回 → "
              + ("上位5%を上回る" if m["実際"] > m["ランダム上位5%"] else "上位5%を上回らない"))
        for s, e, cs, ce in m["回"]:
            print(f"    {s} 〜 {e}  S&P500 {cs:,.2f} → {ce:,.2f}({100 * (ce / cs - 1):+.1f}%)")
    ok = all(res[p]["実際"] > res[p]["ランダム上位5%"] for p in ("explore", "confirm", "pre"))
    print("\n判断: " + ("タイミングに意味がある(3つの期間とも上位5%を上回る)" if ok else
                        "タイミングに意味があるとは言えない(上位5%を上回らない期間がある)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
