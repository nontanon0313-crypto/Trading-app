#!/usr/bin/env python3
"""日足のローソク足のパターン(包み足・ピンバー・インサイドバー・アウトサイドバー)を、2003〜2020年で確かめる。
2021〜2025年で残った候補(日足の包み足)が、それより前の、検証に使っていない期間でも成り立つかを見る。

  python candle_check.py run

定義(結果を見る前に固定。足・約定・売買禁止・コスト(OANDAプロコース)・決済はtrades.py / hold_exit.pyと同じ):
  - データ: Dukascopyの1時間足(2003〜2020年)から作った日足(NY市場の終了で区切る)・週足。6銘柄。
  - 期間: 2003〜2011年と2012〜2020年を別々に測る(どちらも、候補を見つけた2021〜2025年とは重ならない)。
  - 売買: パターン(元の向き)のシグナルで、次の日足の、禁止でない最初の1時間足の始値で入る。
      決済1: 反対側へのブレイク(ヒゲ/実体)、禁止時A。
      決済2: 決まった本数(1・2・3・6本)で決済、禁止時A(hold_exit.pyと同じ。シグナルの始まりだけで入る)。
  - 条件: 週足のラインまでの距離(trades.pyと同じ定義)が0.5倍未満の売買だけの成績も出す(2021〜2025年で残った条件)。
    キャリーの向き(carry_timing.pyと同じ: 前月の短期金利で金利の高い通貨を買う向き)と同じ向きの売買だけの成績も出す。
  - 損益: 中値の変化からコストを引いたbps(スワップなし)。キャリーの向きの売買は、スワップ込み(金利差×保有日数/365.25)も出す。
  - 指標の発表時刻の売買禁止は、指標の日時を取得済みの期間(2020年以降)だけに効く。2003〜2020年は、それ以外の売買禁止だけを使う。
出力: 画面への要約(logs/candle_check.txtとして記録)。
"""
import argparse
import math
import sqlite3
import sys
import time

import numpy as np

import entry_exit as EE
import hold_exit as H
import patterns as P
import research as R
import trades as TR

PERIODS = (("2003〜2011年", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("2012〜2020年", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
NAMES = ("包み足", "ピンバー", "インサイドバー", "アウトサイドバー")
SIG = {nm: fn for nm, _, _, fn in P.SIGNALS}


def add(acc, key, net):
    r = acc.setdefault(key, [0, 0.0, 0.0])
    r[0] += len(net)
    r[1] += float(net.sum())
    r[2] += float((net * net).sum())


def show(r):
    if not r or r[0] < 2:
        return "-"
    n, s, s2 = r
    m = s / n
    sd = math.sqrt(max(s2 / n - m * m, 0) * n / (n - 1))
    return f"{n}件 {m:+.1f}bps t{m / (sd / math.sqrt(n)) if sd > 0 else 0:.2f}"


def cmd_run(_a):
    con = sqlite3.connect(R.DB_PATH)
    ev = np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64)   # 指標の日時(取得済みの期間のみ)
    rates = TR.load_env(con)[0]
    acc = {}
    for per, (t0, t1) in PERIODS:
        for sym in TR.SYMS:
            ts = time.time()
            try:
                m = R.load_1m(con, sym, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            bars = {tf: R.resample(m, tf) for tf in (60, 1440, 10080)}
            b = bars[1440]
            n = len(b["ts"])
            cx = P.Ctx(b, sym, 1440)
            tm = TR.exec_view(b, 1440, bars, np.unique(ev // 3600))
            ban, mid = tm["ban"], tm["mid"]
            nxt = TR.next_ok(ban)
            cost_px = TR.OANDA[sym]
            upl, dnl = TR.line_view(b, bars[10080], mid)
            ym = (tm["t0"] + 9 * 3600).astype("datetime64[s]").astype("datetime64[M]").astype(np.int64)
            diff = np.zeros(n)
            for y in np.unique(ym):
                diff[ym == y] = TR.rate_diff_month(rates, sym, int(y))
            wave, _ = TR.wave_view(cx)
            for name in NAMES:
                lg, sh = SIG[name](cx)
                for exd in TR.EXITS:
                    up, dn = cx.brk[exd]
                    tr = TR.simulate(lg, sh, dn, up, ban, nxt, np.zeros(n, bool), "A", n)
                    if not tr:
                        continue
                    a = np.array(tr, dtype=np.int64)
                    d, e, x = a[:, 0], a[:, 1], a[:, 2]
                    exit_half = np.where(ban[x], np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                    net = d * (mid[x] - mid[e]) / mid[e] * 1e4 - (cost_px / 2 + exit_half) / mid[e] * 1e4
                    dist = np.where(d > 0, upl[e] - mid[e], mid[e] - dnl[e]) / wave[e]
                    near = np.isfinite(dist) & (dist < 0.5)
                    carry = d == np.sign(diff[e])
                    swap = net + d * diff[e] * 100 * (tm["t0"][x] - tm["t0"][e]) / 86400.0 / 365.25
                    for k, msk, v in (("全体", np.ones(len(net), bool), net), ("週足ラインまで0.5倍未満", near, net),
                                      ("キャリーの向き", carry, net), ("キャリーの向き・スワップ込み", carry, swap)):
                        add(acc, (name, f"ブレイク決済{exd}", k, per, sym), v[msk])
                        add(acc, (name, f"ブレイク決済{exd}", k, per, "6銘柄"), v[msk])
                ok_e = np.r_[~ban[1:], False]
                sl, ss = EE.onsets(lg & ~sh) & ok_e, EE.onsets(sh & ~lg) & ok_e
                st = np.flatnonzero(sl | ss) + 1
                dirs = np.where(sl[st - 1], 1, -1)
                for N in H.NS:
                    tr = H.simulate_hold(st, N, ban, nxt, "A", n)
                    if not len(tr):
                        continue
                    e, x = tr[:, 0], tr[:, 1]
                    d = dirs[np.searchsorted(st, e)]
                    exit_half = np.where(ban[x], np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                    net = d * (mid[x] - mid[e]) / mid[e] * 1e4 - (cost_px / 2 + exit_half) / mid[e] * 1e4
                    dist = np.where(d > 0, upl[e] - mid[e], mid[e] - dnl[e]) / wave[e]
                    near = np.isfinite(dist) & (dist < 0.5)
                    carry = d == np.sign(diff[e])
                    swap = net + d * diff[e] * 100 * (tm["t0"][x] - tm["t0"][e]) / 86400.0 / 365.25
                    for k, msk, v in (("全体", np.ones(len(net), bool), net), ("週足ラインまで0.5倍未満", near, net),
                                      ("キャリーの向き", carry, net), ("キャリーの向き・スワップ込み", carry, swap)):
                        add(acc, (name, f"{N}本で決済", k, per, sym), v[msk])
                        add(acc, (name, f"{N}本で決済", k, per, "6銘柄"), v[msk])
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒) 日足{n}本", flush=True)
    print("\n【日足のローソク足パターン(元の向き、コスト込み)】6銘柄の合計: 2003〜2011年 | 2012〜2020年")
    for name in NAMES:
        for ex in [f"ブレイク決済{e}" for e in TR.EXITS] + [f"{N}本で決済" for N in H.NS]:
            for k in ("全体", "週足ラインまで0.5倍未満", "キャリーの向き", "キャリーの向き・スワップ込み"):
                print(f"  {name} {ex} {k}: " + " | ".join(show(acc.get((name, ex, k, per, "6銘柄"))) for per, _ in PERIODS))
    print("\n【包み足の銘柄ごと】2003〜2011年 | 2012〜2020年")
    for ex in [f"ブレイク決済{e}" for e in TR.EXITS] + [f"{N}本で決済" for N in H.NS]:
        print(f"  {ex}")
        for sym in TR.SYMS:
            print(f"     {sym}: 全体 " + " | ".join(show(acc.get(("包み足", ex, "全体", per, sym))) for per, _ in PERIODS)
                  + " / キャリーの向き " + " | ".join(show(acc.get(("包み足", ex, "キャリーの向き", per, sym))) for per, _ in PERIODS))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
