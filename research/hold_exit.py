#!/usr/bin/env python3
"""シグナルで入り、決まった本数で決済する売買を、コスト込みで測る(ブレイク直後の短い動きが、利益として残るか)。

  python hold_exit.py run --base h1     # 1時間足・4時間足・日足(6銘柄)
  python hold_exit.py run --base m1     # 5分足(6銘柄)

定義(結果を見る前に固定。足・約定・売買禁止・コスト(OANDAプロコース)はtrades.pyと同じ):
  - エントリー: そのパターンのシグナルの始まり(前の足では出ておらず、この足で出た足。entry_exit.pyと同じ)の、次の足の始値。
    約定する足が売買禁止なら入らない。保有中に出たシグナルでは入らない(1つの銘柄・1つの設定で、同時に1つだけ保有)。
  - 決済: 約定した足から N本後の足の始値(N = 1・2・3・6本。約定した足だけ持つのが1本)。
    決済する足が売買禁止の場合: A=そのまま決済(決済側のコストは、Dukascopyのその時のスプレッドとOANDAの最低値の大きい方の半分) /
    B=売買禁止でない最初の足の始値まで待って決済。
  - 向き: 元の向きと逆向き(逆向きは、同じ売買で向きだけ反対)。
  - 損益: 中値の変化からコストを引いたbps。スワップは含めない。
  - 年給: 銘柄ごとに売買を複利で積み重ね、期間全体の収益を1年あたりに換算(レバレッジなし)。6銘柄の結果と、銘柄ごとの結果を出す。
出力: results/hold_<base>.csv(設定×銘柄×期間) と、画面への要約。
"""
import argparse
import csv
import math
import os
import sqlite3
import sys
import time

import numpy as np

import entry_exit as EE
import excursion as X
import patterns as P
import research as R
import trades as TR

NS = (1, 2, 3, 6)


def simulate_hold(st, N, ban, nxt, var, n):
    """st: 約定の足の候補(昇順)。戻り値: (約定の足, 決済の足)の配列"""
    out = []
    free = -1
    for e in st:
        if e <= free:
            continue
        x = e + N
        if x >= n:
            break
        if var == "B" and ban[x]:
            x = int(nxt[x])
            if x >= n:
                break
        out.append((e, x))
        free = x - 1                     # 決済の足の始値で決済した後、その足で出たシグナルからは入れる
    return np.array(out, dtype=np.int64).reshape(-1, 2)


def run_symbol(con, sym, base, t0, t1, envd, res, period):
    _, _, ev = envd
    tfs = TR.BASE_TFS[base]
    m = P.load_m1_active(con, sym, t0, t1) if base == "m1" else R.load_1m(con, sym, t0, t1, table="h1")
    bars = {tf: R.resample(m, tf) for tf in sorted(set(tfs) | ({60} if base == "h1" else set()))}
    del m
    ev_hours = np.unique(ev // 3600)
    cost_px = TR.OANDA[sym]
    for tf in tfs:
        b = bars[tf]
        n = len(b["ts"])
        cx = P.Ctx(b, sym, tf)
        tm = TR.exec_view(b, tf, bars, ev_hours)
        ban, mid = tm["ban"], tm["mid"]
        nxt = TR.next_ok(ban)
        ok_e = np.r_[~ban[1:], False]
        sigs = [(X.STOP_HUNT, X.stop_hunt(cx))] + [(nm, fn(cx)) for nm, _, _, fn in P.SIGNALS]
        for nm, (lg, sh) in sigs:
            sl, ss = EE.onsets(lg & ~sh) & ok_e, EE.onsets(sh & ~lg) & ok_e
            st = np.flatnonzero(sl | ss) + 1
            dirs = np.where(sl[st - 1], 1, -1)
            for N in NS:
                for var in ("A", "B"):
                    tr = simulate_hold(st, N, ban, nxt, var, n)
                    if not len(tr):
                        continue
                    e, x = tr[:, 0], tr[:, 1]
                    d = dirs[np.searchsorted(st, e)]
                    gross = d * (mid[x] - mid[e]) / mid[e] * 1e4
                    exit_half = np.where((var == "A") & ban[x], np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                    cost = (cost_px / 2 + exit_half) / mid[e] * 1e4
                    for dn, g in (("元の向き", gross), ("逆向き", -gross)):
                        net = g - cost
                        res[(base, nm, tf, N, var, dn, period, sym)] = (len(net), float(net.sum()), float((net * net).sum()),
                                                                     int((net > 0).sum()), float(np.prod(1 + net / 1e4)))


def stats(n, s, s2):
    mm = s / n
    sd = math.sqrt(max(s2 / n - mm * mm, 0.0) * n / (n - 1)) if n > 1 else 0.0
    return mm, (mm / (sd / math.sqrt(n)) if sd > 0 else 0.0)


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    envd = TR.load_env(con)
    res = {}
    years = {nm: (t1 - t0) / 86400 / 365.25 for nm, (t0, t1) in TR.PERIODS}
    for period, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            ts = time.time()
            try:
                run_symbol(con, sym, a.base, t0, t1, envd, res, period)
            except SystemExit as e:
                print(f"  {period} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {period} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
    # 6銘柄の合計
    allr = {}
    for k, (n, s, s2, w, comp) in res.items():
        g = allr.setdefault(k[:7], [0, 0.0, 0.0, 0, []])
        g[0] += n
        g[1] += s
        g[2] += s2
        g[3] += w
        g[4].append(comp)
    os.makedirs(R.OUT_DIR, exist_ok=True)
    path = os.path.join(R.OUT_DIR, f"hold_{a.base}.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["データ", "パターン", "時間足", "N本", "禁止時の決済", "向き", "期間", "銘柄", "件数", "平均bps", "t値", "勝率", "年給"])
        for k in sorted(list(res) + [kk + ("6銘柄",) for kk in allr], key=lambda k: tuple(map(str, k))):
            if k[7] == "6銘柄":
                n, s, s2, wn, comps = allr[k[:7]]
                comp = float(np.mean(comps + [1.0] * (len(TR.SYMS) - len(comps))))
            else:
                n, s, s2, wn, comp = res[k]
            mm, t = stats(n, s, s2)
            yr = comp ** (1 / years[k[6]]) - 1 if comp > 0 else -1.0
            w.writerow(list(k) + [n, f"{mm:.3f}", f"{t:.3f}", f"{wn / n:.4f}", f"{yr:.5f}"])
    tests = []
    for k, (n, s, s2, wn, comps) in allr.items():
        if k[6] != "探索" or n < (60 if k[2] == 1440 else 200):
            continue
        mm, t = stats(n, s, s2)
        c = allr.get(k[:6] + ("確認",))
        cm = stats(c[0], c[1], c[2]) + (c[0],) if c and c[0] > 1 else None
        tests.append((t, k, n, mm, wn / n, cm))
    pos = [z for z in tests if z[0] >= 2]
    both = [z for z in pos if z[5] and z[5][1] > 0]
    both2 = [z for z in pos if z[5] and z[5][1] >= 2]
    print(f"\n【決まった本数で決済した売買(コスト込み、6銘柄の合計)】件数が足りた設定 {len(tests)}通り")
    print(f"探索でt≥2(コスト込みでプラス): {len(pos)}通り(偶然の目安 {len(tests) * 0.0228:.0f}) / うち確認でもプラス: {len(both)} / 確認でもt≥2: {len(both2)}")
    print("探索のt値上位30 | 確認")
    for t, k, n, mm, wr, cm in sorted(tests, key=lambda z: -z[0])[:30]:
        cs = f"{cm[2]}件 {cm[0]:+.2f}bps t{cm[1]:.2f}" if cm else "-"
        print(f"  {k[1]} {k[2]}分 {k[3]}本 禁止時{k[4]} {k[5]}: {n}件 {mm:+.2f}bps 勝率{wr * 100:.0f}% t{t:.2f} | {cs}")
    print("\n【上位10設定の銘柄ごと】(探索 | 確認。平均bps・t値・年給)")
    for t, k, n, mm, wr, cm in sorted(tests, key=lambda z: -z[0])[:10]:
        parts = []
        for sym in TR.SYMS:
            q = []
            for per in ("探索", "確認"):
                r = res.get(k[:6] + (per, sym))
                if r and r[0] > 1:
                    m2, t2 = stats(r[0], r[1], r[2])
                    yr = r[4] ** (1 / years[per]) - 1 if r[4] > 0 else -1
                    q.append(f"{m2:+.1f}/t{t2:.1f}/{yr * 100:+.1f}%")
                else:
                    q.append("-")
            parts.append(f"{sym} {q[0]} | {q[1]}")
        print(f"  {k[1]} {k[2]}分 {k[3]}本 禁止時{k[4]} {k[5]}")
        for p_ in parts:
            print(f"     {p_}")
    print(f"\n({path} に保存しました)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--base", default="h1", choices=["h1", "m1"])
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
