#!/usr/bin/env python3
"""短い時間の急な円高(介入など)の後に、円高が続くか。手法Bの円売りを外すと最大下落が減るか(2026-12-13に確認)。

  python shock.py run [--old]

定義:
  - 急な円高: ドル円・ユーロ円・ポンド円・豪ドル円のどれかで、直前 h 時間の終値の最高値から、今の1時間足の安値までの下げが
    x% 以上(x = 1 / 1.5 / 2 / 3%)、または日足のATR(14日、前の日までの日足)の k 倍以上(k = 1 / 1.5 / 2 / 3)。h = 1 / 4 / 24時間。
    1時間足(中値)で判定し、その1時間足が終わった時点で「見た」とする。一度見たら24時間は同じ急な円高として数えない。
  - その後の円の動き: 見た後の最初の1時間足の始値から、1・5・20・60日後の始値までの、その組の円高の大きさ(%、円高が正)。
    比べる相手: 同じ組の、ランダムな1時間足(同じ回数、200回)から同じように測ったもの。偶然の確率 = ランダムの平均が実際以上の割合。
  - 手法Bへの決まり: 急な円高を見たら、手法Bのクロス円・ドル円の買い(円売り)を、次の1時間足の始値(売値)で決済し、
    見てから N 日(10 / 20 / 60日)は持たない(円買いの向きの手法B、ユーロドル・ポンドドル、手法Aは今のまま)。
    倍率は今の設定(6)のまま。今の決済(追いかけ・最長40日)。
    比べる相手: 急な円高の時刻を、間隔を保ったまま期間の中でランダムにずらした100回(同じ回数・同じ日数だけ外す)。
    探索期間で最大下落が最も小さくなった5つの決まりについて、確認期間も含めて比べる。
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
import patterns as P
import research as R

JPYS = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY")
HS = (1, 4, 24)
XS = (1.0, 1.5, 2.0, 3.0)
KS = (1.0, 1.5, 2.0, 3.0)
NS = (10, 20, 60)
DAYS = (1, 5, 20, 60)
COOL = 24 * 3600
NREP = 200
NREP_B = 100
TOP = 5
CURRENT = ("最長", (("追いかけ", 1), 40))
LEV = 6


def hourly(con, sym, t0, t1):
    m = R.load_1m(con, sym, t0 - 40 * 86400, t1, table="h1")
    h = R.resample(m, 60)
    d = R.resample(m, 1440)
    del m
    c = (h["bc"] + h["ac"]) / 2
    lo = (h["bl"] + h["al"]) / 2
    o = (h["bo"] + h["ao"]) / 2
    atr = P.atr_sma((d["bh"] + d["ah"]) / 2, (d["bl"] + d["al"]) / 2, (d["bc"] + d["ac"]) / 2)
    # 1時間足ごとに、前の日までの日足のATR
    k = np.searchsorted(d["t0"] + 86400, h["t0"], side="right") - 1
    hatr = np.where(k >= 0, atr[np.maximum(k, 0)], np.nan)
    return {"t0": h["t0"].astype(np.int64), "c": c, "lo": lo, "o": o, "atr": hatr, "start": int(np.searchsorted(h["t0"], t0))}


def detect(Hh, h, kind, v):
    """急な円高を見た時刻(1時間足の終わり)と、その足の位置"""
    c, lo = Hh["c"], Hh["lo"]
    n = len(c)
    prev = np.full(n, np.nan)
    if n > h:
        w = np.lib.stride_tricks.sliding_window_view(c, h)          # w[i] = c[i..i+h-1]
        prev[h:] = w.max(axis=1)[:n - h]                            # 直前 h 本の終値の最高値
    drop = prev - lo
    with np.errstate(invalid="ignore"):
        hit = drop >= (prev * v / 100 if kind == "%" else Hh["atr"] * v)
    idx = np.flatnonzero(hit)
    idx = idx[idx >= Hh["start"]]
    out, last = [], -10 ** 12
    for i in idx:
        t = int(Hh["t0"][i]) + 3600
        if t - last >= COOL:
            out.append(i)
            last = t
    return np.array(out, dtype=np.int64)


def forward(Hh, idx, d):
    """位置 idx の次の1時間足の始値から d 日後の始値までの円高(%)。足りなければ nan"""
    t0, o = Hh["t0"], Hh["o"]
    s = idx + 1
    ok = s < len(t0)
    s = np.where(ok, s, len(t0) - 1)
    e = np.searchsorted(t0, t0[s] + d * 86400)
    ok &= e < len(t0)
    e = np.minimum(e, len(t0) - 1)
    return np.where(ok, -(o[e] / o[s] - 1) * 100, np.nan)


def cmd_run(a):
    import sqlite3
    cfg = DP.with_default({})
    data, pers = H.load_periods(a, cfg)
    if len(pers) < 2:
        print("データが足りません")
        return 1
    import trades as TR
    perd = dict(TR.PERIODS)
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    hh = {p: {s: hourly(con, s, *perd[p]) for s in JPYS} for p in pers}
    rules = [(kind, h, v) for kind, vals in (("%", XS), ("ATR", KS)) for h in HS for v in vals]
    t_s = time.time()
    rng = np.random.default_rng(0)
    evs = {}
    print("【1. 急な円高の後の円の動き】回数、その後の円高(%、平均)と(ランダムの平均、偶然の確率)。 " + " | ".join(pers))
    for kind, h, v in rules:
        parts = []
        for p in pers:
            times, fw = [], {d: [] for d in DAYS}
            rnd = {d: np.zeros(NREP) for d in DAYS}
            cnt = 0
            for s in JPYS:
                Hh = hh[p][s]
                idx = detect(Hh, h, kind, v)
                times += [int(Hh["t0"][i]) + 3600 for i in idx]
                cnt += len(idx)
                for d in DAYS:
                    f = forward(Hh, idx, d)
                    fw[d] += list(f[np.isfinite(f)])
                    if len(idx):
                        cand = np.arange(Hh["start"], len(Hh["t0"]) - 1)
                        for r in range(NREP):
                            g = forward(Hh, rng.choice(cand, len(idx)), d)
                            rnd[d][r] += np.nansum(g)
            # 4つの組で同じ時間に起きたものは1回にまとめる(手法Bの決まり用)
            times = np.array(sorted(times), dtype=np.int64)
            merged, last = [], -10 ** 12
            for t in times:
                if t - last >= COOL:
                    merged.append(t)
                    last = t
            evs[(kind, h, v, p)] = np.array(merged, dtype=np.int64)
            txt = []
            for d in DAYS:
                m = np.mean(fw[d]) if fw[d] else float("nan")
                rm = rnd[d] / max(len(fw[d]), 1)
                txt.append(f"{d}日 {m:+.2f}%({np.mean(rm):+.2f}、{(rm >= m).mean() * 100:.0f}%)" if fw[d] else f"{d}日 -")
            parts.append(f"{cnt}回(まとめて{len(merged)}回) " + " ".join(txt))
        nm = f"{h}時間で{v:g}%" if kind == "%" else f"{h}時間で日足ATRの{v:g}倍"
        print(f"  {nm}: " + " | ".join(parts), flush=True)
    print(f"  ({time.time() - t_s:.0f}秒)")

    print(f"\n【2. 手法Bの円売りを外す】倍率{LEV}・今の決済。年率(最大下落) 手法Bを外した回数。 " + " | ".join(pers))
    base = {p: H.simulate(data[p], CURRENT, LEV, cfg) for p in pers}
    bst = {p: CT.stats(base[p]["days"], base[p]["r"]) for p in pers}
    print("  外さない(今): " + " | ".join(f"{bst[p]['cagr'] * 100:+.1f}%({bst[p]['maxdd'] * 100:.0f}%)" for p in pers))
    res = []
    for kind, h, v in rules:
        for N in NS:
            parts, sts = [], {}
            for p in pers:
                c = copy.deepcopy(cfg)
                c["_shock"] = (evs[(kind, h, v, p)], N * 86400)
                s = H.simulate(data[p], CURRENT, LEV, c)
                st = CT.stats(s["days"], s["r"])
                sts[p] = st
                parts.append(f"{st['cagr'] * 100:+.1f}%({st['maxdd'] * 100:.0f}%) {len(evs[(kind, h, v, p)])}回・外した{s['n_shock']}")
            nm = (f"{h}時間で{v:g}%" if kind == "%" else f"{h}時間でATRの{v:g}倍") + f"・{N}日"
            res.append((sts[pers[0]]["maxdd"], nm, kind, h, v, N, sts))
            print(f"  {nm}: " + " | ".join(parts), flush=True)
    print(f"  ({time.time() - t_s:.0f}秒)")

    print(f"\n【3. 探索で最大下落が最も小さい{TOP}つ】急な円高の時刻をランダムにずらした{NREP_B}回との比較。"
          "最大下落: 実際 / ランダムの中央 / 偶然の確率(ランダムの下落が実際以下だった割合)。 " + " | ".join(pers))
    for dd0, nm, kind, h, v, N, sts in sorted(res, key=lambda z: -z[0])[:TOP]:
        parts = []
        for p in pers:
            ev = evs[(kind, h, v, p)]
            t0, t1 = perd[p]
            dds = []
            for r in range(NREP_B):
                off = int(rng.integers(1, t1 - t0))
                sh = np.sort(t0 + (ev - t0 + off) % (t1 - t0))
                c = copy.deepcopy(cfg)
                c["_shock"] = (sh, N * 86400)
                s = H.simulate(data[p], CURRENT, LEV, c)
                dds.append(CT.stats(s["days"], s["r"])["maxdd"])
            dds = np.array(dds)
            act = sts[p]["maxdd"]
            parts.append(f"{act * 100:.0f}% / {np.median(dds) * 100:.0f}% / {(dds >= act).mean() * 100:.0f}%")
        print(f"  {nm}: " + " | ".join(parts) + f"  ({time.time() - t_s:.0f}秒)", flush=True)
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
