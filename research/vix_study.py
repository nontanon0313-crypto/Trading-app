#!/usr/bin/env python3
"""ボラティリティの大きさで、手法の成績が変わるか(VIX・為替そのものの荒さ)。

  python vix_study.py run      # 先に python fetch_rates.py run と python fetch_longterm.py run

定義(ご確認いただいた内容。結果を見る前に固定):
  - 手法: キャリー(3か月金利) / 長期金利の差(10年金利) / トレンド12か月 … longterm.py と同じ(FREDの日足、2003〜2025年、6組等配分)。
          日足の包み足(スワップの向きだけ・2日で決済) … choose.py と同じ(1時間足から作った日足、2021〜2025年)。
  - VIX: 前日(その日より前で最も新しい日)の値。15未満 / 15〜20 / 20〜25 / 25〜30 / 30以上。
  - VIXの向き: 前日のVIXが、その前の20日のVIXの平均より上(荒れ始め)か下(落ち着き始め)か。
  - 為替そのものの荒さ: その組の、前日までの20日の日次の値動き(終値の変化率)の標準偏差。組ごとに、全期間で5等分(1=最も穏やか)。
  - 出す数字: 区分ごとの日数の割合、1日あたりの平均損益を年率に(×252)したもの、t値。スワップなし・あり。
      VIXの区分は6組等配分の日次損益で、為替の荒さの区分は組ごとの日次損益(1組あたり資金の全部を重み1)で集計する
      (組どうしは同じ日に動くため、為替の荒さのt値は大きめに出る)。
      期間は 全体 と 2003〜2011年 / 2012〜2020年 / 2021〜2025年(包み足は 2021〜2023年 / 2024〜2025年)。
  - VIXがX未満のときだけ持つ: X=15・20・25・30。前日のVIXがX以上の日は持たず、持つ・持たないの切り替えのたびにスプレッドの半分を払う。
      FREDの3つの手法だけ(包み足は、保有が2日と短いため除く)。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys

import numpy as np

import carry_trend as CT
import ideas as I
import longterm as LT
import research as R
import trades as TR

VIX_BINS = ((0, 15, "15未満"), (15, 20, "15〜20"), (20, 25, "20〜25"), (25, 30, "25〜30"), (30, 1e9, "30以上"))
XS = (15, 20, 25, 30)
LONG_PERIODS = (("全体", 2003, 2026), ("2003〜2011年", 2003, 2012), ("2012〜2020年", 2012, 2021), ("2021〜2025年", 2021, 2026))
SHORT_PERIODS = (("全体", 2021, 2026), ("2021〜2023年", 2021, 2024), ("2024〜2025年", 2024, 2026))


def epoch_day(y):
    return R.epoch(y, 1, 1) // 86400


def prev_vix(vd, vv, days):
    """各日の前日までの最新のVIXと、その前20日の平均"""
    j = np.searchsorted(vd, days, side="left") - 1
    v = np.where(j >= 0, vv[np.maximum(j, 0)], np.nan)
    cs = np.r_[0.0, np.cumsum(vv)]
    lo = np.maximum(j - 20, 0)
    avg = np.where(j >= 20, (cs[np.maximum(j, 0)] - cs[lo]) / np.maximum(j - lo, 1), np.nan)
    return v, avg


def cell(x):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 20:
        return "-"
    sd = x.std(ddof=1)
    t = x.mean() / (sd / math.sqrt(len(x))) if sd > 0 else 0.0
    return f"{x.mean() * 252 * 100:+.1f}% t{t:.1f}"


def fx_vol_bins(r_px):
    """前日までの20日の標準偏差の5等分(1〜5)。計算できない日は0"""
    n = len(r_px)
    sd = np.full(n, np.nan)
    for i in range(21, n):
        sd[i] = r_px[i - 20:i].std(ddof=1)
    ok = np.isfinite(sd)
    q = np.quantile(sd[ok], [0.2, 0.4, 0.6, 0.8]) if ok.sum() > 50 else None
    out = np.zeros(n, dtype=np.int64)
    if q is not None:
        out[ok] = 1 + np.searchsorted(q, sd[ok], side="right")
    return out


def report(name, days, port, persym, vix, periods, filt=None):
    """port: 6組等配分の日次損益 {スワップ: 配列}、persym: [(日, {スワップ: 損益}, 荒さの区分)]"""
    vd, vv = vix
    v, avg = prev_vix(vd, vv, days)
    print(f"\n■ {name}")
    for sw in ("スワップなし", "スワップあり"):
        r = port[sw]
        print(f"  [{sw}] 期間: " + " | ".join(p for p, _, _ in periods))
        pm = [(days >= epoch_day(a)) & (days < epoch_day(b)) for _, a, b in periods]
        for lo, hi, lab in VIX_BINS:
            k = (v >= lo) & (v < hi)
            share = [f"{(k & m).sum() / max(m.sum(), 1) * 100:.0f}%" for m in pm]
            print(f"    VIX {lab}(日数{share[0]}): " + " | ".join(cell(r[k & m]) for m in pm))
        for lab, k in (("荒れ始め(20日平均より上)", v > avg), ("落ち着き始め(20日平均より下)", v <= avg)):
            print(f"    VIX {lab}: " + " | ".join(cell(r[k & m]) for m in pm))
        for b in range(1, 6):
            cells = []
            for _, a, bb in periods:
                xs = [x[sw][(d >= epoch_day(a)) & (d < epoch_day(bb)) & (vb == b)] for d, x, vb in persym]
                cells.append(cell(np.concatenate(xs)) if xs else "-")
            print(f"    為替の荒さ {b}{'(最も穏やか)' if b == 1 else '(最も荒い)' if b == 5 else ''}: " + " | ".join(cells))
    if filt:
        print("  [VIXがX未満のときだけ持つ](年率・シャープ・最大下落)")
        for lab, (d, rr) in filt.items():
            cells = []
            for _, a, b in periods:
                m = (d >= epoch_day(a)) & (d < epoch_day(b))
                s = CT.stats(d[m], rr[m])
                cells.append(f"{s['cagr'] * 100:+.1f}% {s['sharpe']:.2f} {s['maxdd'] * 100:.0f}%")
            print(f"    {lab}: " + " | ".join(cells))


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    vix = CT.load_vix(con)
    data, rates = I.load_fred(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    y10, reer, neer = LT.load_monthly(con, LT.Y10), LT.load_monthly(con, LT.REER), LT.load_monthly(con, LT.NEER)
    vd, vv = vix
    print("【ボラティリティの区分ごとの成績】1日あたりの平均損益を年率(×252)にしたもの と t値。")
    for kind in ("キャリー", "長期金利の差", "トレンド12か月"):
        persym = []
        ser = {"スワップなし": {}, "スワップあり": {}}
        filt_ser = {X: {} for X in XS}
        for s, D in data.items():
            me, mp = LT.make_signals(D, s, kind, y10, reer, neer, rates)
            day = D["ts"] // 86400
            out = {}
            for sw, rt in (("スワップなし", rates0), ("スワップあり", rates)):
                r, p = CT.daily_returns(D, s, rt, me, mp, 1, 0.0)
                out[sw] = r
                ser[sw][s] = (day, r)
                if sw == "スワップあり":
                    v, _ = prev_vix(vd, vv, day)
                    for X in XS:
                        mask = (v < X).astype(float)
                        mask[~np.isfinite(v)] = 1.0
                        tog = np.abs(np.diff(np.r_[mask[0], mask]))
                        filt_ser[X][s] = (day, r * mask - tog * np.abs(p) * D["hs"])
            px = np.r_[0.0, D["mc"][1:] / D["mc"][:-1] - 1]
            persym.append((day, out, fx_vol_bins(px)))
        port = {}
        for sw in ser:
            days, port[sw] = CT.portfolio(ser[sw])
        filt = {f"VIX<{X}(スワップあり)": CT.portfolio(filt_ser[X]) for X in XS}
        filt = {"常に持つ(スワップあり)": (days, port["スワップあり"]), **filt}
        report(kind, days, port, persym, vix, LONG_PERIODS, filt)
    # 日足の包み足(choose.py の手法A・2日で決済)
    import choose as C
    ser = {"スワップなし": {}, "スワップあり": {}}
    pxs = {}
    for per, (t0, t1) in ((p, (R.epoch(a, 1, 1), R.epoch(b, 1, 1))) for p, a, b in SHORT_PERIODS[1:]):
        dat = C.collect(con, t0, t1, rates)
        for s, (dn, sr) in dat.items():
            rn, rs = sr[("A", 2)]
            for sw, rr in (("スワップなし", rn), ("スワップあり", rs)):
                d0, r0 = ser[sw].get(s, (np.zeros(0, np.int64), np.zeros(0)))
                ser[sw][s] = (np.r_[d0, dn], np.r_[r0, rr])
            m = R.load_1m(con, s, t0, t1, table="h1")
            bb = R.resample(m, 1440)
            px = np.r_[0.0, np.diff(np.log((bb["ac"] + bb["bc"]) / 2))]
            pxs[s] = np.r_[pxs.get(s, np.zeros(0)), px[:len(dn)]]
    persym = []
    for s in ser["スワップなし"]:
        dn, rn = ser["スワップなし"][s]
        _, rs = ser["スワップあり"][s]
        vb = fx_vol_bins(pxs[s])
        k = min(len(vb), len(dn))
        persym.append((dn[:k], {"スワップなし": rn[:k], "スワップあり": rs[:k]}, vb[:k]))
    port = {}
    for sw in ser:
        days, port[sw] = CT.portfolio(ser[sw])
    report("日足の包み足(スワップの向きだけ・2日で決済)", days, port, persym, vix, SHORT_PERIODS)
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
