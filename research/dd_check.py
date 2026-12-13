#!/usr/bin/env python3
"""損切りを近くしても最大下落が小さくならない理由の確認(2026-12-13)。

  python dd_check.py run [--old]

1. 分解: 今の決済(追いかけ・最長40日)と、安値で損切りする72通り(hold.py --set 3 のうち資金の%以外)について、
   倍率は hold.py と同じ規則で選び、その倍率で「手法A+B(いつもの)」「手法Aだけ(手法Bの量を0。向きの決まりは同じ)」
   「手法Bだけ(手法Aの合図をなくす)」の最大下落と、最も深く下げた日を出す。損切りの回数も出す。
2. 量の決め方を変える: 安値で損切りする72通りで、手法Aの1回の量を「損切りに触れた時の損が資金の1%・2%・3%になる量」にする
   (量 = 資金×% ÷(入った値から損切りまでの幅×円への換算)。清算割合の上限で減らすのは同じ)。手法Bは今のまま。
   倍率(手法Bの量と、清算割合の上限の計算に使う)は同じ規則で選ぶ。
期間: 探索 2021〜2023年 / 確認 2024〜2025年(--old: 2003〜2011年 / 2012〜2020年)。スワップあり。
出力: 画面への要約。
"""
import argparse
import copy
import sys
import time

import numpy as np

import carry_trend as CT
import daily_pf as DP
import hold as H

CURRENT = ("最長", (("追いかけ", 1), 40))
RISKS = (0.01, 0.02, 0.03)


def dd_info(s):
    eq = np.cumprod(1 + s["r"])
    dd = eq / np.maximum.accumulate(eq) - 1
    i = int(np.argmin(dd))
    day = np.datetime64(int(s["days"][i]), "D")
    return float(dd[i]), str(day)


def no_a(data):
    out = {}
    for sym, D in data.items():
        E = dict(D)
        E["lg"], E["sh"] = np.zeros_like(D["lg"]), np.zeros_like(D["sh"])
        out[sym] = E
    return out


def cmd_run(a):
    cfg = DP.with_default({})
    data, pers = H.load_periods(a, cfg)
    if len(pers) < 2:
        print("データが足りません")
        return 1
    ex_p = pers[0]
    cfg_a = copy.deepcopy(cfg)
    cfg_a["B"]["重み"] = 0.0
    data_b = {p: no_a(data[p]) for p in pers}
    exits = [CURRENT] + [ex for ex in H.EXITS3 if ex[1][0][0] != "資金"]
    t_s = time.time()
    print("【1. 分解】最大下落(最も深く下げた日)。倍率は規則で選んだもの。 " + " | ".join(pers))
    for ex in exits:
        b = H.pick_L(data[ex_p], ex, cfg)
        if b is None:
            print(f"  {H.label(ex)}: 倍率1でも清算割合の上限を超える")
            continue
        L = b[1]
        parts = []
        for p in pers:
            s_ab = H.simulate(data[p], ex, L, cfg)
            s_a = H.simulate(data[p], ex, L, cfg_a)
            s_b = H.simulate(data_b[p], ex, L, cfg)
            (d1, t1), (d2, t2), (d3, t3) = dd_info(s_ab), dd_info(s_a), dd_info(s_b)
            stop = f" 損切り{s_ab['n_stop']}回" if ex[0] == "RR" else ""
            parts.append(f"A+B {d1 * 100:.0f}%({t1}) Aだけ {d2 * 100:.0f}%({t2}) Bだけ {d3 * 100:.0f}%({t3}){stop}")
        nm = H.label(ex) if ex[0] == "RR" else "今の決済(追いかけ・最長40日)"
        print(f"  {nm} 倍率{L}: " + " | ".join(parts), flush=True)
    print(f"  ({time.time() - t_s:.0f}秒)")
    print("\n【2. 1回の損を資金の1・2・3%にそろえた場合】年率(最大下落)。倍率は規則で選んだもの(手法Bの量に使う)。 " + " | ".join(pers))
    for ex in exits[1:]:
        parts = []
        for rk in RISKS:
            c = copy.deepcopy(cfg)
            c["_risk"] = rk
            b = H.pick_L(data[ex_p], ex, c)
            if b is None:
                parts.append(f"{rk * 100:.0f}%: 上限超え")
                continue
            L = b[1]
            sp = []
            for p in pers:
                s = H.simulate(data[p], ex, L, c)
                st = CT.stats(s["days"], s["r"])
                sp.append(f"{st['cagr'] * 100:+.0f}%({st['maxdd'] * 100:.0f}%)")
            parts.append(f"{rk * 100:.0f}% 倍率{L} " + "/".join(sp))
        print(f"  {H.label(ex)}: " + " | ".join(parts), flush=True)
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
