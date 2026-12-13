#!/usr/bin/env python3
"""最大下落を減らして倍率を上げた場合(2026-12-13)。

  python lev_check.py run [--old]

今のボットの決まり(手法A: 包み足・決済「追いかけ」(ATR1倍・最長40日)、手法B)を元に、最大下落を減らす方法を入れ、
倍率を1〜20まで上げて、同じ最大下落ならどれが最も年率が高いかを比べる。
  - 最大下落を減らす方法: 手法Bの重み 1(今)・0.75・0.5・0.25・0(手法Aだけ)、
    急な円高で手法Bの円売りを外す(shock.py の決まりのうち、確認期間の最大下落が小さかった 4時間で1%・10日 / 24時間で1%・60日 /
    1時間で日足ATRの1倍・60日。手法Bの重みは1)。
  - 倍率ごとに、年率・最大下落・最悪の清算割合(探索 | 確認)。
  - 倍率の規則(探索で最悪の清算割合50%以下のうち年率最大)で選んだ倍率と、
    探索の最大下落が −20%・−30% 以内に収まる最も高い倍率での、確認期間の年率・最大下落と、ありえた1年(risk.py と同じ)。
期間: 探索 2021〜2023年 / 確認 2024〜2025年(--old: 2003〜2011年 / 2012〜2020年)。スワップあり。
出力: 画面への要約。
"""
import argparse
import copy
import sqlite3
import sys
import time

import numpy as np

import carry_trend as CT
import daily_pf as DP
import hold as H
import research as R
import risk as RK
import shock as SK

CURRENT = ("最長", (("追いかけ", 1), 40))
LEVS = tuple(range(1, 21))
WEIGHTS = (1.0, 0.75, 0.5, 0.25, 0.0)
SHOCKS = (("%", 4, 1.0, 10), ("%", 24, 1.0, 60), ("ATR", 1, 1.0, 60))
TARGETS = (-0.20, -0.30)


def events(con, per, kind, h, v):
    times = []
    for s in SK.JPYS:
        Hh = SK.hourly(con, s, *per)
        times += [int(Hh["t0"][i]) + 3600 for i in SK.detect(Hh, h, kind, v)]
    merged, last = [], -10 ** 12
    for t in sorted(times):
        if t - last >= SK.COOL:
            merged.append(t)
            last = t
    return np.array(merged, dtype=np.int64)


def cmd_run(a):
    cfg = DP.with_default({})
    data, pers = H.load_periods(a, cfg)
    if len(pers) < 2:
        print("データが足りません")
        return 1
    import trades as TR
    perd = dict(TR.PERIODS)
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    ex_p = pers[0]
    variants = []
    for w in WEIGHTS:
        c = copy.deepcopy(cfg)
        c["B"]["重み"] = w
        variants.append((f"手法Bの重み{w:g}", {p: c for p in pers}))
    for kind, h, v, N in SHOCKS:
        cs = {}
        for p in pers:
            c = copy.deepcopy(cfg)
            c["_shock"] = (events(con, perd[p], kind, h, v), N * 86400)
            cs[p] = c
        nm = f"{h}時間で{v:g}%" if kind == "%" else f"{h}時間で日足ATRの{v:g}倍"
        variants.append((f"急な円高で手法Bの円売りを外す({nm}・{N}日)", cs))
    t_s = time.time()
    rng = np.random.default_rng(0)
    summary = []
    for name, cs in variants:
        print(f"\n■ {name}")
        rows = {}
        for L in LEVS:
            sims = {p: H.simulate(data[p], CURRENT, L, cs[p]) for p in pers}
            sts = {p: CT.stats(sims[p]["days"], sims[p]["r"]) for p in pers}
            rows[L] = (sims, sts)
            print(f"  倍率{L:2d}: " + " | ".join(
                f"年率{sts[p]['cagr'] * 100:+6.1f}% 最大下落{sts[p]['maxdd'] * 100:4.0f}% 清算割合{sims[p]['worst'] * 100:3.0f}%"
                + (f" ロスカット{sims[p]['n_lc']}日" if sims[p]["n_lc"] else "") for p in pers), flush=True)
        ok = [L for L in LEVS if rows[L][0][ex_p]["worst"] <= cfg["清算割合の上限"]]
        picks = []
        if ok:
            picks.append(("規則", max(ok, key=lambda L: rows[L][1][ex_p]["cagr"])))
        for tg in TARGETS:
            fit = [L for L in LEVS if rows[L][1][ex_p]["maxdd"] >= tg]
            if fit:
                picks.append((f"探索の最大下落{tg * 100:.0f}%以内", max(fit)))
        for lab, L in picks:
            sims, sts = rows[L]
            r_all = np.concatenate([sims[p]["r"] for p in pers])
            boot = RK.bootstrap(r_all, 1, rng)
            print(f"  【{lab}】倍率{L}: " + " | ".join(f"{p} 年率{sts[p]['cagr'] * 100:+.1f}% 最大下落{sts[p]['maxdd'] * 100:.0f}%" for p in pers))
            print(f"    ありえた{boot}")
            summary.append((name, lab, L, sts))
        print(f"  ({time.time() - t_s:.0f}秒)")
    print("\n【まとめ】確認期間の 年率(最大下落)")
    for lab in ["規則"] + [f"探索の最大下落{tg * 100:.0f}%以内" for tg in TARGETS]:
        print(f"  {lab}:")
        for name, lb, L, sts in summary:
            if lb == lab:
                s1 = sts[pers[1]]
                print(f"    {name} 倍率{L}: {s1['cagr'] * 100:+.1f}%({s1['maxdd'] * 100:.0f}%)  探索 {sts[pers[0]]['cagr'] * 100:+.1f}%({sts[pers[0]]['maxdd'] * 100:.0f}%)")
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
