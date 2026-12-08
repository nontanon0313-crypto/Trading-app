#!/usr/bin/env python3
"""エントリーの力と決済の力を、分けて測る。

  python entry_exit.py run --base h1     # 1時間足・4時間足・日足(6銘柄)
  python entry_exit.py run --base m1     # 5分足(6銘柄)

定義(結果を見る前に固定。足・約定・売買禁止・コストはtrades.pyと同じ):
  1. エントリーの力(決済のルールを使わない)
     - シグナルの始まり: そのパターンの買い(売り)のシグナルが、前の足では出ておらず、この足で出た足。
       約定する足(次の足)が売買禁止なら数えない。
     - 将来の値動き: 約定する足の始値(中値)から、h本後の足の始値(中値)までの変化(bps)を、シグナルの向きで符号を付ける。
       h = 1・3・6・12・24本。
     - 重なりを除く: 同じ銘柄・同じ向きで、前に数えたシグナルからh本以内のシグナルは数えない(値動きの重複で見かけの確かさが増えるのを防ぐ)。
     - 基準: 売買禁止でない全ての足から同じように測った値動きの平均(相場全体の上げ下げ)を、向きを合わせて引く。
       差(超過の値動き)がプラスなら、シグナルの向きに動きやすい。マイナスなら、逆向きに動きやすい。
     - コストは引かない(参考として、銘柄ごとのスプレッドをbpsで表示する)。
  2. 決済の力(エントリーはランダム)
     - ランダムなエントリー: 売買禁止でない足から、各足10%の確率でランダムに選び、向きもランダム(乱数の種は固定)。
       保有中は新しく入らない。決済は、反対側へのブレイク(ヒゲ/実体)、禁止時の決済はA。
     - 測るもの: 件数・勝率・平均損益(コスト込み)・平均利益÷平均損失・平均保有時間・結果の7分類(trades.pyと同じ定義)。
     - パターンの売買(元の向き、禁止時A)の平均損益から、同じ決済のランダムなエントリーの平均損益を引いた差を、
       そのパターンのエントリーの貢献とする。
出力: results/entry_<base>.csv.gz(エントリーの力)、results/exit_<base>.csv(決済の力)と、画面への要約。
"""
import argparse
import csv
import gzip
import math
import os
import sqlite3
import sys
import time

import numpy as np

import patterns as P
import research as R
import trades as TR

HS = (1, 3, 6, 12, 24)
P_RANDOM = 0.10


def onsets(sig):
    return sig & ~np.r_[False, sig[:-1]]


def thin(idx, h):
    """前に数えたものからh本以内のものを除く(idxは昇順)"""
    out, last = [], -10 ** 9
    for k in idx:
        if k - last > h:
            out.append(k)
            last = k
    return np.array(out, dtype=np.int64)


class Acc:
    def __init__(self):
        self.d = {}

    def add(self, key, x):
        r = self.d.setdefault(key, [0, 0.0, 0.0])
        r[0] += len(x)
        r[1] += float(np.sum(x))
        r[2] += float(np.sum(x * x))

    def stats(self, key):
        r = self.d.get(key)
        if not r or r[0] < 2:
            return None
        n, s, s2 = r
        m = s / n
        sd = math.sqrt(max(s2 / n - m * m, 0.0) * n / (n - 1))
        return n, m, sd, (m / (sd / math.sqrt(n)) if sd > 0 else 0.0)


def run_symbol(con, sym, base, t0, t1, envd, acc_sig, acc_base, ex_rows, period, rng):
    _, _, ev = envd
    tfs = TR.BASE_TFS[base]
    m = P.load_m1_active(con, sym, t0, t1) if base == "m1" else R.load_1m(con, sym, t0, t1, table="h1")
    need = sorted(set(tfs) | {TR.LINE_TF[tf] for tf in tfs})
    bars = {tf: R.resample(m, tf) for tf in need}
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
        force = np.zeros(n, bool)
        # --- 1. エントリーの力 ---
        ok_e = np.r_[~ban[1:], False]                              # シグナルの足iの次の足が約定できる
        fwd = {}
        for h in HS:
            f = np.full(n, np.nan)
            f[:n - h] = (mid[h:] - mid[:-h]) / mid[:-h] * 1e4        # 約定の足eからh本後まで
            fwd[h] = f
            base_e = np.flatnonzero(~ban[:n - h])
            acc_base.add((base, tf, h, period, sym), f[base_e])     # 基準(買いの向き)
        spread_bps = cost_px / np.nanmedian(mid) * 1e4
        for name, _, _, fn in P.SIGNALS:
            long, short = fn(cx)
            for d, sig in ((1, long & ~short), (-1, short & ~long)):
                st = np.flatnonzero(onsets(sig) & ok_e) + 1          # 約定の足
                for h in HS:
                    e = thin(st[st < n - h], h)
                    if len(e):
                        acc_sig.add((base, name, tf, h, period, sym, d), d * fwd[h][e])
        # --- 2. 決済の力 ---
        up_line, dn_line = TR.line_view(b, bars[TR.LINE_TF[tf]], mid)
        wave, _ = TR.wave_view(cx)
        pick = (rng.random(n) < P_RANDOM)
        rdir = rng.random(n) < 0.5
        rl, rs = pick & rdir, pick & ~rdir
        for exd in TR.EXITS:
            up, dn = cx.brk[exd]
            rmx = {"ヒゲ": (TR.RangeMax(b["bh"]), TR.RangeMax(-b["bl"])), "実体": (TR.RangeMax(b["bc"]), TR.RangeMax(-b["bc"]))}[exd]
            for kind, (lg, sh) in [("ランダム", (rl, rs))] + [(name, fn(cx)) for name, _, _, fn in P.SIGNALS]:
                tr = TR.simulate(lg, sh, dn, up, ban, nxt, force, "A", n)
                if not tr:
                    continue
                a = np.array(tr, dtype=np.int64)
                d, e, x, xo = a[:, 0], a[:, 1], a[:, 2], a[:, 4]
                gross = d * (mid[x] - mid[e]) / mid[e] * 1e4
                exit_half = np.where(ban[x], np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                net = gross - (cost_px / 2 + exit_half) / mid[e] * 1e4
                hold = (tm["t0"][x] - tm["t0"][e]) / 3600.0
                hi = rmx[0].query(e, np.maximum(x - 1, e))
                lo = -rmx[1].query(e, np.maximum(x - 1, e))
                bu = np.isfinite(up_line[e]) & (hi > np.nan_to_num(up_line[e], nan=np.inf))
                bd = np.isfinite(dn_line[e]) & (lo < np.nan_to_num(dn_line[e], nan=-np.inf))
                lgs = d > 0
                cat = TR.classify(d, d * (mid[x] - mid[e]), cost_px, wave[e], np.where(lgs, bu, bd), np.where(lgs, bd, bu))
                ex_rows.setdefault((base, kind, tf, exd, period), []).append((net, hold, cat))


def summarize_exit(rows):
    out = {}
    for k, parts in rows.items():
        net = np.concatenate([p[0] for p in parts])
        hold = np.concatenate([p[1] for p in parts])
        cat = np.concatenate([p[2] for p in parts])
        n = len(net)
        win, loss = net[net > 0], net[net <= 0]
        sd = float(net.std(ddof=1)) if n > 1 else 0.0
        out[k] = {"n": n, "win": len(win) / n, "mean": float(net.mean()), "sd": sd,
                  "t": float(net.mean() / (sd / math.sqrt(n))) if sd > 0 else 0.0,
                  "pr": (float(win.mean()) / -float(loss.mean())) if len(win) and len(loss) and loss.mean() < 0 else float("nan"),
                  "hold": float(hold.mean()), "cats": np.bincount(cat + 3, minlength=7)}
    return out


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    envd = TR.load_env(con)
    acc_sig, acc_base, ex_rows = Acc(), Acc(), {}
    rng = np.random.default_rng(20261208)
    for period, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            ts = time.time()
            try:
                run_symbol(con, sym, a.base, t0, t1, envd, acc_sig, acc_base, ex_rows, period, rng)
            except SystemExit as e:
                print(f"  {period} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {period} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
    os.makedirs(R.OUT_DIR, exist_ok=True)
    # --- 1. エントリーの力: 銘柄ごとに基準を引いてから、銘柄を合わせる ---
    agg = {}
    for (base, name, tf, h, period, sym, d), r in acc_sig.d.items():
        bs = acc_base.stats((base, tf, h, period, sym))
        if not bs:
            continue
        n, s, s2 = r
        bm = d * bs[1]
        g = agg.setdefault((base, name, tf, h, period), [0, 0.0, 0.0])
        g[0] += n
        g[1] += s - n * bm                                   # 超過の値動きの合計
        g[2] += s2 - 2 * bm * s + n * bm * bm                # 超過の値動きの二乗和
    rows = []
    for k, (n, s, s2) in agg.items():
        if n < 2:
            continue
        mm = s / n
        sd = math.sqrt(max(s2 / n - mm * mm, 0.0) * n / (n - 1))
        rows.append(k + (n, mm, sd, mm / (sd / math.sqrt(n)) if sd > 0 else 0.0))
    path = os.path.join(R.OUT_DIR, f"entry_{a.base}.csv.gz")
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["データ", "パターン", "時間足", "h本後", "期間", "件数", "超過の平均bps", "標準偏差bps", "t値"])
        for r in sorted(rows, key=lambda r: tuple(map(str, r[:5]))):
            w.writerow(list(r[:6]) + [f"{r[6]:.3f}", f"{r[7]:.3f}", f"{r[8]:.3f}"])
    idx = {r[:5]: r for r in rows}
    tests = [r for r in rows if r[4] == "探索" and r[5] >= (60 if r[2] == 1440 else 200)]
    print(f"\n【1. エントリーの力】シグナルの向きへの、基準を超える値動き(コスト引く前)。件数が足りた組み合わせ: {len(tests)}通り")
    sig_e = [r for r in tests if abs(r[8]) >= 2]
    both = [r for r in sig_e if (c := idx.get(r[:4] + ("確認",))) and c[8] * r[8] > 0]
    both2 = [r for r in sig_e if (c := idx.get(r[:4] + ("確認",))) and c[8] * r[8] > 0 and abs(c[8]) >= 2]
    print(f"探索で|t|≥2: {len(sig_e)}通り(偶然の目安 {len(tests) * 0.0455:.0f}) / うち確認で同じ向き: {len(both)} / 確認でも|t|≥2: {len(both2)}")
    xs = [(r[8], idx[r[:4] + ("確認",)][8]) for r in tests if r[:4] + ("確認",) in idx]
    if len(xs) > 2:
        print(f"探索のt値と確認のt値の相関: {np.corrcoef(np.array(xs).T)[0, 1]:.3f}")
    print("探索の|t|上位30(プラス=シグナルの向きに動く、マイナス=逆向きに動く) | 確認")
    for r in sorted(tests, key=lambda r: -abs(r[8]))[:30]:
        c = idx.get(r[:4] + ("確認",))
        cs = f"{c[5]}件 {c[6]:+.2f}bps t{c[8]:.2f}" if c else "-"
        print(f"  {r[1]} {r[2]}分 {r[3]}本後: {r[5]}件 {r[6]:+.2f}bps t{r[8]:.2f} | {cs}")
    print("参考: スプレッド(往復のコスト) " + " / ".join(f"{s} {TR.OANDA[s]} " for s in TR.SYMS))
    # --- 2. 決済の力 ---
    ex = summarize_exit(ex_rows)
    path2 = os.path.join(R.OUT_DIR, f"exit_{a.base}.csv")
    with open(path2, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["データ", "エントリー", "時間足", "決済", "期間", "件数", "勝率", "平均bps", "標準偏差bps", "t値", "平均利益÷平均損失",
                    "平均保有時間"] + TR.CAT_LABELS)
        for k in sorted(ex, key=lambda k: tuple(map(str, k))):
            v = ex[k]
            w.writerow(list(k) + [v["n"], f"{v['win']:.4f}", f"{v['mean']:.3f}", f"{v['sd']:.3f}", f"{v['t']:.3f}",
                                  f"{v['pr']:.3f}", f"{v['hold']:.2f}"] + [int(c) for c in v["cats"]])
    print("\n【2. 決済の力】ランダムなエントリー+反対側へのブレイクで決済(禁止時A、コスト込み)")
    for k in sorted(ex):
        if k[1] != "ランダム":
            continue
        v = ex[k]
        cs = " ".join(f"{l}{c / v['n'] * 100:.0f}%" for l, c in zip(TR.CAT_LABELS, v["cats"]))
        print(f"  {k[2]}分 決済{k[3]} {k[4]}: {v['n']}件 勝率{v['win'] * 100:.0f}% 平均{v['mean']:+.2f}bps "
              f"利益÷損失{v['pr']:.2f} 保有{v['hold']:.0f}時間 | {cs}")
    print("\n【パターンのエントリーの貢献】パターン(元の向き)の平均 − 同じ決済のランダムの平均。探索の|差のt値|上位20 | 確認")
    diffs = []
    for k, v in ex.items():
        if k[1] == "ランダム" or k[4] != "探索":
            continue
        rk = (k[0], "ランダム", k[2], k[3], k[4])
        if rk not in ex or v["n"] < (60 if k[2] == 1440 else 200):
            continue
        r0 = ex[rk]
        se = math.sqrt(v["sd"] ** 2 / v["n"] + r0["sd"] ** 2 / r0["n"])
        diffs.append(((v["mean"] - r0["mean"]) / se if se > 0 else 0.0, k, v["mean"] - r0["mean"]))
    for t, k, dm in sorted(diffs, key=lambda z: -abs(z[0]))[:20]:
        kc = k[:4] + ("確認",)
        rc = (k[0], "ランダム", k[2], k[3], "確認")
        cs = "-"
        if kc in ex and rc in ex:
            v, r0 = ex[kc], ex[rc]
            se = math.sqrt(v["sd"] ** 2 / v["n"] + r0["sd"] ** 2 / r0["n"])
            cs = f"{v['mean'] - r0['mean']:+.2f}bps t{(v['mean'] - r0['mean']) / se:.2f}" if se > 0 else "-"
        print(f"  {k[1]} {k[2]}分 決済{k[3]}: {dm:+.2f}bps t{t:.2f} | {cs}")
    print(f"\n(エントリーの力 {len(rows)}行を {path}、決済の力 {len(ex)}行を {path2} に保存しました)")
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
