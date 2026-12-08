#!/usr/bin/env python3
"""キャリー(金利差)の向きと、売買のタイミングの組み合わせ。スワップ込みとスワップなしの両方で測る。

  python carry_timing.py run

定義(結果を見る前に固定。足・約定・売買禁止・コスト(OANDAプロコース)・決済はtrades.pyと同じ):
  - キャリーの向き: 前月の短期金利(全通貨でOECDの3か月物インターバンク金利)で、金利の高い通貨を買う向き(+1/-1)。差が0なら持たない。
  - スワップ: 保有中、金利差(年率%)×保有時間/1年 を受け取る(払う)。その時点の月の前月の金利を使う。上乗せは含めない。
  - A(持ち続ける): 毎月、その月の最初の売買禁止でない1時間足の始値で、キャリーの向きに持つ(向きが変われば入れ替える)。
  - B(VIX<20のときだけ): Aと同じだが、毎日、その日の最初の売買禁止でない1時間足の始値で、前日までのVIXが20以上なら持たない。
  - C(パターンのタイミング): 全62パターン×1時間足・4時間足・日足×決済(ヒゲ/実体)。パターンの元の向きのシグナルのうち、
    その時点のキャリーの向きと同じものだけで入り、反対側へのブレイクで決済(禁止時A)。
  - 損益: 中値の変化からコストを引いたbps(スワップなし)と、それにスワップを足したbps(スワップ込み)。
  - 評価: 6銘柄に資金を等しく分ける(レバレッジなし)。年率(複利)・最大下落・保有している時間の割合・
    保有1日あたりの収益(bps)。Cは、件数・平均bps・t値も出す。
  - 期間: 探索(2021〜2023年)と確認(2024〜2025年)を別々に測る。
出力: results/carry_timing.csv と、画面への要約。
"""
import argparse
import csv
import math
import os
import sqlite3
import sys
import time

import numpy as np

import patterns as P
import research as R
import trades as TR

JST = 9 * 3600


def month_dir(rates, sym, ts):
    ym = (ts + JST).astype("datetime64[s]").astype("datetime64[M]").astype(np.int64)
    out_d, out_s = np.zeros(len(ts)), np.zeros(len(ts), dtype=np.int64)
    for y in np.unique(ym):
        diff = TR.rate_diff_month(rates, sym, int(y))
        m = ym == y
        out_d[m] = diff
        out_s[m] = int(np.sign(diff))
    return out_d, out_s


def hold_series(pos, mid, t0, diff, cost_px, spr, ban):
    """足ごとの保有(pos[k]は足kの始値から次の足の始値まで)から、足ごとの損益(bps、スワップなし・込み)"""
    n = len(mid)
    r = np.zeros(n)
    r[:-1] = pos[:-1] * (mid[1:] - mid[:-1]) / mid[:-1] * 1e4
    dpos = np.abs(np.diff(np.r_[0, pos]))
    half = np.where(ban, np.maximum(cost_px, spr), cost_px) / 2
    cost = dpos * half / mid * 1e4
    dt_h = np.r_[np.diff(t0), 0] / 3600.0
    swap = pos * diff * 100 * dt_h / 8766.0
    return r - cost, r - cost + swap


def stats_series(t0, rets_by_sym, hold_frac):
    """銘柄ごとの足の損益(bps)を、日ごとにまとめて等配分の複利にする"""
    days = {}
    for sym, (ts, r) in rets_by_sym.items():
        d = (ts + JST) // 86400
        u, inv = np.unique(d, return_inverse=True)
        s = np.bincount(inv, weights=r)
        for dd, vv in zip(u, s):
            days.setdefault(int(dd), []).append(vv)
    if not days:
        return None
    ks = sorted(days)
    nsym = len(rets_by_sym)
    port = np.array([sum(days[k]) / nsym for k in ks]) / 1e4
    eq = np.cumprod(1 + port)
    yrs = (ks[-1] - ks[0] + 1) / 365.25
    cagr = eq[-1] ** (1 / yrs) - 1 if eq[-1] > 0 else -1
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    return {"年率": cagr, "最大下落": dd, "保有割合": hold_frac,
            "保有1日あたりbps": (np.log(eq[-1]) * 1e4 / (yrs * 365.25 * hold_frac)) if hold_frac > 0 else float("nan")}


def run_period(con, envd, period, t0, t1, out, tr_acc):
    rates, macro, ev = envd
    vix_days, vix_state = macro["VIXCLS"]
    ev_hours = np.unique(ev // 3600)
    series = {"A": ({}, {}), "B": ({}, {})}
    held = {"A": [0, 0], "B": [0, 0]}
    trade_eq = {}
    for sym in TR.SYMS:
        ts_ = time.time()
        try:
            m = R.load_1m(con, sym, t0, t1, table="h1")
        except SystemExit as e:
            print(f"  {period} {sym}: 飛ばしました({e})", flush=True)
            continue
        bars = {tf: R.resample(m, tf) for tf in (60, 240, 1440)}
        h = bars[60]
        th = TR.time_masks(h, ev_hours)
        mid_h = (h["ao"] + h["bo"]) / 2
        diff_h, cdir_h = month_dir(rates, sym, h["t0"])
        cost_px = TR.OANDA[sym]
        # --- A・B ---
        jd = (h["t0"] + JST) // 86400
        jm = (h["t0"] + JST).astype("datetime64[s]").astype("datetime64[M]").astype(np.int64)
        okb = ~th["ban"]
        vix_hi = np.zeros(len(h["t0"]), bool)
        k = np.searchsorted(vix_days, ((h["t0"] + JST) // 86400), side="left") - 1      # 前日までのVIX
        vix_hi[k >= 0] = vix_state[k[k >= 0]] == 1
        for name, key in (("A", jm), ("B", jd)):
            pos = np.zeros(len(h["t0"]))
            cur = 0
            last = None
            for q in range(len(pos)):
                if key[q] != last and okb[q]:
                    last = key[q]
                    cur = cdir_h[q] if name == "A" else (0 if vix_hi[q] else cdir_h[q])
                pos[q] = cur
            r0, r1 = hold_series(pos, mid_h, h["t0"], diff_h, cost_px, th["spr"], th["ban"])
            series[name][0][sym] = (h["t0"], r0)
            series[name][1][sym] = (h["t0"], r1)
            held[name][0] += int((pos != 0).sum())
            held[name][1] += len(pos)
        # --- C ---
        for tf in (60, 240, 1440):
            b = bars[tf]
            n = len(b["ts"])
            cx = P.Ctx(b, sym, tf)
            tm = TR.exec_view(b, tf, bars, ev_hours)
            ban, mid = tm["ban"], tm["mid"]
            nxt = TR.next_ok(ban)
            diff, cdir = month_dir(rates, sym, tm["t0"])
            cdir_sig = np.r_[cdir[1:], 0]                    # シグナルの足iで、約定する足i+1のキャリーの向き
            span = (tm["t0"][-1] - tm["t0"][0]) / 86400.0
            for nm, _, _, fn in P.SIGNALS:
                lg, sh = fn(cx)
                lg, sh = lg & (cdir_sig > 0), sh & (cdir_sig < 0)
                for exd in TR.EXITS:
                    up, dn = cx.brk[exd]
                    tr = TR.simulate(lg, sh, dn, up, ban, nxt, np.zeros(n, bool), "A", n)
                    if not tr:
                        continue
                    a = np.array(tr, dtype=np.int64)
                    d, e, x = a[:, 0], a[:, 1], a[:, 2]
                    exit_half = np.where(ban[x], np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                    net0 = d * (mid[x] - mid[e]) / mid[e] * 1e4 - (cost_px / 2 + exit_half) / mid[e] * 1e4
                    days_held = (tm["t0"][x] - tm["t0"][e]) / 86400.0
                    net1 = net0 + d * diff[e] * 100 * days_held / 365.25
                    key = (nm, tf, exd, period)
                    g = tr_acc.setdefault(key, {"n": 0, "s0": 0.0, "q0": 0.0, "s1": 0.0, "q1": 0.0, "days": 0.0, "span": 0.0,
                                                 "eq0": [], "eq1": []})
                    g["n"] += len(net0)
                    g["s0"] += float(net0.sum())
                    g["q0"] += float((net0 ** 2).sum())
                    g["s1"] += float(net1.sum())
                    g["q1"] += float((net1 ** 2).sum())
                    g["days"] += float(days_held.sum())
                    g["span"] += span
                    g["eq0"].append(float(np.prod(1 + net0 / 1e4)))
                    g["eq1"].append(float(np.prod(1 + net1 / 1e4)))
        print(f"  {period} {sym}: 完了 ({time.time() - ts_:.0f}秒)", flush=True)
    for name in ("A", "B"):
        for sw, idx in (("スワップなし", 0), ("スワップ込み", 1)):
            st = stats_series(None, series[name][idx], held[name][0] / max(held[name][1], 1))
            if st:
                out.append((name, "-", "-", "-", period, sw, st))


def cmd_run(_a):
    con = sqlite3.connect(R.DB_PATH)
    envd = TR.load_env(con)
    out, tr_acc = [], {}
    years = {nm: (t1 - t0) / 86400 / 365.25 for nm, (t0, t1) in TR.PERIODS}
    for period, (t0, t1) in TR.PERIODS:
        run_period(con, envd, period, t0, t1, out, tr_acc)
    nsym = len(TR.SYMS)
    rows = []
    for (nm, tf, exd, per), g in tr_acc.items():
        n = g["n"]
        if n < 2:
            continue
        r = {"件数": n}
        for sw, s, q, eqk in (("スワップなし", g["s0"], g["q0"], "eq0"), ("スワップ込み", g["s1"], g["q1"], "eq1")):
            mm = s / n
            sd = math.sqrt(max(q / n - mm * mm, 0) * n / (n - 1))
            comp = (sum(g[eqk]) + (nsym - len(g[eqk]))) / nsym
            r[sw] = {"平均bps": mm, "t値": mm / (sd / math.sqrt(n)) if sd > 0 else 0.0,
                     "年率": comp ** (1 / years[per]) - 1 if comp > 0 else -1,
                     "保有1日あたりbps": s / g["days"] if g["days"] > 0 else float("nan")}
        r["保有割合"] = g["days"] / g["span"] if g["span"] > 0 else 0
        rows.append(((nm, tf, exd, per), r))
    os.makedirs(R.OUT_DIR, exist_ok=True)
    path = os.path.join(R.OUT_DIR, "carry_timing.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["戦略", "時間足", "決済", "期間", "件数", "保有割合",
                    "平均bps(スワップなし)", "t値(スワップなし)", "年率(スワップなし)", "保有1日あたりbps(スワップなし)",
                    "平均bps(スワップ込み)", "t値(スワップ込み)", "年率(スワップ込み)", "保有1日あたりbps(スワップ込み)"])
        for (nm, tf, exd, per), r in sorted(rows, key=lambda z: tuple(map(str, z[0]))):
            w.writerow([nm, tf, exd, per, r["件数"], f"{r['保有割合']:.3f}"] +
                       [f"{r[sw][k]:.4f}" for sw in ("スワップなし", "スワップ込み") for k in ("平均bps", "t値", "年率", "保有1日あたりbps")])
    print("\n【A: キャリーの向きで持ち続ける / B: VIX<20のときだけ】(6銘柄等配分、レバレッジなし)")
    for name, _, _, _, per, sw, st in out:
        print(f"  {name} {per} {sw}: 年率{st['年率'] * 100:+.2f}% 最大下落{st['最大下落'] * 100:.1f}% 保有割合{st['保有割合'] * 100:.0f}% "
              f"保有1日あたり{st['保有1日あたりbps']:+.2f}bps")
    base = {(o[0], o[4], o[5]): o[6] for o in out}
    print("\n【C: キャリーの向きのパターンで入り、反対側へのブレイクで決済】探索のt値(スワップなし)上位25 | 確認")
    idx = {k: r for k, r in rows}
    ex = [(k, r) for k, r in rows if k[3] == "探索" and r["件数"] >= (60 if k[1] == 1440 else 200)]
    for k, r in sorted(ex, key=lambda z: -z[1]["スワップなし"]["t値"])[:25]:
        c = idx.get(k[:3] + ("確認",))

        def fmt(x):
            return (f"{x['件数']}件 なし{x['スワップなし']['平均bps']:+.1f}bps(t{x['スワップなし']['t値']:.1f}, 年率{x['スワップなし']['年率'] * 100:+.1f}%) "
                    f"込み{x['スワップ込み']['平均bps']:+.1f}bps(年率{x['スワップ込み']['年率'] * 100:+.1f}%, 1日{x['スワップ込み']['保有1日あたりbps']:+.2f}) "
                    f"保有{x['保有割合'] * 100:.0f}%")
        print(f"  {k[0]} {k[1]}分 決済{k[2]}: {fmt(r)} | {fmt(c) if c else '-'}")
    pos_e = [k for k, r in ex if r["スワップなし"]["t値"] >= 2]
    pos_b = [k for k in pos_e if (c := idx.get(k[:3] + ("確認",))) and c["スワップなし"]["t値"] > 0]
    print(f"\n  スワップなしで探索t≥2: {len(pos_e)}通り(偶然の目安 {len(ex) * 0.0228:.0f}) / うち確認でもプラス: {len(pos_b)}")
    for per in ("探索", "確認"):
        a = base.get(("A", per, "スワップ込み"))
        if not a:
            continue
        better = [k for k, r in rows if k[3] == per and r["件数"] >= (60 if k[1] == 1440 else 200)
                  and r["スワップ込み"]["保有1日あたりbps"] > a["保有1日あたりbps"]]
        print(f"  {per}: 保有1日あたりの収益(スワップ込み)がAを上回ったC: {len(better)}通り(Aは{a['保有1日あたりbps']:+.2f}bps)")
    print(f"\n({path} に保存しました)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
