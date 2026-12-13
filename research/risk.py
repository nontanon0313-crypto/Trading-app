#!/usr/bin/env python3
"""今の手法(手法A+手法B)のリスクとリターン(2026-12-13に確認)。

  python risk.py run [--old]

対象: 今のボットの設定(手法A: 包み足・決済「追いかけ」(ATR1倍・最長40日)、手法B、daily_pf.py と同じ決まり。hold.py の simulate で計算)と、
      損切り・利確の候補(hold.py --set 3 の96通り)のうち、倍率の規則(探索期間で最悪の清算割合50%以下のうち年率最大)で選んだ最も良いもの。
      それぞれ倍率1〜10で測る(規則で選ばれる倍率に印)。

測るもの(期間ごと。探索 2021〜2023年 / 確認 2024〜2025年、--old: 2003〜2011年 / 2012〜2020年):
  - 年率(複利、スワップあり)、最大下落、最大下落の始まり(最高値)から元の最高値に戻るまでの約定日数(期間の終わりまでに戻らなければ「戻らず」)
  - シャープ・レシオ(日ごとの損益の平均÷ばらつき×√(1年の約定日数))、年率÷最大下落
  - 月ごと: 負けた月の割合、最も悪い月、最も長い連続して負けた月数
  - 最悪の清算割合、ロスカットになった日数(OANDA NYサーバー: 清算割合100%以上)
  - ロスカットになる値動き: 建玉が最も大きかった日に、全ての建玉が同じ向きに不利に動いたとして、何%動けばロスカットか
  - ありえた1年・2年(ブロック・ブートストラップ): 両期間の日ごとの損益を20日ずつの塊にし、ランダムに並べて作った1年・2年を5000通り。
    最後の資金(悪い方から5%・真ん中・良い方から5%)と、途中で資金が最も多かった時から5・10・15・20・30・50%減る確率。
    (建玉の大きさは資金に比例させているため、過去にない大きさの値動きがない限りロスカットは起きない。ロスカットの危険は上の「ロスカットになる値動き」で見る)
出力: 画面への要約。
"""
import argparse
import sys
import time

import numpy as np

import carry_trend as CT
import daily_pf as DP
import hold as H

CURRENT = ("最長", (("追いかけ", 1), 40))
LEVS = tuple(range(1, 11))
NBOOT = 5000
BLOCK = 20
DDS = (5, 10, 15, 20, 30, 50)


def month_stats(days, r):
    """月ごとの損益(複利)"""
    m = (np.asarray(days).astype("datetime64[D]").astype("datetime64[M]")).astype(np.int64)
    out = []
    for k in np.unique(m):
        out.append(float(np.prod(1 + r[m == k]) - 1))
    out = np.array(out)
    streak = cur = 0
    for v in out:
        cur = cur + 1 if v < 0 else 0
        streak = max(streak, cur)
    return out, streak


def recovery(r):
    """最大下落の谷から、元の最高値に戻るまでの約定日数(戻らなければ None)と、最高値から戻るまでの最長の日数"""
    eq = np.cumprod(1 + r)
    peak = np.maximum.accumulate(eq)
    dd = eq / peak - 1
    i_trough = int(np.argmin(dd))
    i_peak = int(np.argmax(eq[:i_trough + 1])) if i_trough > 0 else 0
    rec = np.flatnonzero(eq[i_trough:] >= peak[i_trough])
    back = int(rec[0]) + (i_trough - i_peak) if len(rec) else None
    longest, start = 0, 0
    for i in range(len(eq)):
        if eq[i] >= peak[i]:
            longest = max(longest, i - start)
            start = i
    return back, max(longest, len(eq) - 1 - start)


def sharpe(r):
    return float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else 0.0


def report(name, s, cfg):
    st = CT.stats(s["days"], s["r"])
    mo, streak = month_stats(s["days"], s["r"])
    back, longest = recovery(s["r"])
    g = float(s["gross"].max()) if len(s["gross"]) else 0.0
    move = (1 - cfg["証拠金率"] * g) / g * 100 if g > 0 else float("nan")
    calmar = st["cagr"] / abs(st["maxdd"]) if st["maxdd"] < 0 else float("nan")
    return (f"{name}: 年率{st['cagr'] * 100:+.1f}% 最大下落{st['maxdd'] * 100:.0f}% "
            f"最大下落から戻るまで{'戻らず' if back is None else str(back) + '日'}(最高値を更新しない最長{longest}日) "
            f"シャープ{sharpe(s['r']):.2f} 年率÷最大下落{calmar:.2f} | 負けた月{(mo < 0).mean() * 100:.0f}% 最悪の月{mo.min() * 100:+.1f}% "
            f"連敗{streak}か月 | 最悪の清算割合{s['worst'] * 100:.0f}% ロスカット{s['n_lc']}日 ロスカットになる値動き{move:.1f}%")


def bootstrap(r, years, rng):
    n = int(252 * years)
    nb = n // BLOCK + 1
    starts = rng.integers(0, len(r) - BLOCK, size=(NBOOT, nb))
    idx = (starts[:, :, None] + np.arange(BLOCK)[None, None, :]).reshape(NBOOT, -1)[:, :n]
    eq = np.cumprod(1 + r[idx], axis=1)
    dd = (eq / np.maximum.accumulate(eq, axis=1) - 1).min(axis=1)
    fin = eq[:, -1] - 1
    lo, md, hi = np.percentile(fin, [5, 50, 95])
    p = " ".join(f"{x}%減 {(dd <= -x / 100).mean() * 100:.0f}%" for x in DDS)
    return f"{years}年後の資金 悪い方5% {lo * 100:+.0f}% / 真ん中 {md * 100:+.0f}% / 良い方5% {hi * 100:+.0f}%。途中で最高値から: {p}"


def cmd_run(a):
    cfg = DP.with_default({})
    data, pers = H.load_periods(a, cfg)
    if len(pers) < 2:
        print("データが足りません")
        return 1
    ex_p = pers[0]
    t_s = time.time()
    cands = [("今のボット(" + H.label(CURRENT) + ")", CURRENT)]
    best = None
    for ex in H.EXITS3:
        b = H.pick_L(data[ex_p], ex, cfg)
        if b and (best is None or b[0] > best[0]):
            best = (b[0], ex)
    if best:
        cands.append(("損切り・利確で最も良いもの(" + H.label(best[1]) + ")", best[1]))
    print(f"(候補の選択 {time.time() - t_s:.0f}秒)")
    rng = np.random.default_rng(0)
    for name, ex in cands:
        b = H.pick_L(data[ex_p], ex, cfg)
        Lr = b[1] if b else None
        print(f"\n■ {name}。規則で選ばれる倍率: {Lr}")
        for L in LEVS:
            sims = {p: H.simulate(data[p], ex, L, cfg) for p in pers}
            mark = " ←規則" if L == Lr else ""
            print(f"  倍率{L}{mark}")
            for p in pers:
                print("    " + report(p, sims[p], cfg), flush=True)
            r_all = np.concatenate([sims[p]["r"] for p in pers])
            if L in (1, 3, 6) or L == Lr:
                for y in (1, 2):
                    print("    ありえた" + bootstrap(r_all, y, rng), flush=True)
        print(f"  ({time.time() - t_s:.0f}秒)")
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
