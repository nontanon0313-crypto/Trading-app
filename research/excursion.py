#!/usr/bin/env python3
"""利益が出ない原因の調査: 保有中の含み益・含み損の大きさと、ストップ狩りの後の値動き。

  python excursion.py run --base h1     # 1時間足・4時間足・日足(6銘柄)
  python excursion.py run --base m1     # 5分足(6銘柄)

定義(結果を見る前に固定。足・約定・売買禁止・コスト・決済はtrades.pyと同じ):
  1. 保有中の含み益・含み損
     - 対象: 全パターン(元の向き、禁止時の決済A、決済はヒゲ・実体)と、ランダムなエントリー(entry_exit.pyと同じ作り方)、
       ストップ狩り反発(下記)。
     - 最大の含み益: 約定した足〜決済の前の足の中値(売値と買値の平均)の高値(売りは安値)の、約定価格からの最大の伸び(bps)。
       最大の含み損: 同じく、逆向きへの最大の動き(bps、正の値)。実現損益: 決済時の値動き(bps、コストを引く前と後)。
     - 一度は含み益があった負け: 実現損益(コスト後)がマイナスで、最大の含み益が往復のスプレッドの2倍以上あった売買の割合。
       勝ちで取り逃した幅: 勝った売買の、最大の含み益−実現(コスト前)の平均。(これらは決済のルールの様子を示すだけで、比較には使わない。
       決済のルールが値動きの経路で決まるため、エントリーの場所が違うと、ランダムな値動きでも「伸び−逆行」に差が出てしまう。
       値動きがランダムな模擬データで確認済み)
  1b. 決まった本数の間の含み益・含み損(決済のルールを使わない。利確・損切りの置き方の比較に使う)
     - シグナルの始まり(entry_exit.pyと同じ。重なりを除く)から、h本(1・3・6・12・24本)の間の、
       最大の伸び(有利な向き)と最大の逆行(不利な向き)を、約定価格からのbpsで測る。
     - 基準: 売買禁止でない全ての足から同じように測った値を、向きを合わせて使う。
     - 「伸び−逆行」の、基準を超える分がプラスなら、シグナルの後は有利な向きに大きく動きやすい(利確を遠く・損切りを近くする余地がある)。
  2. ストップ狩り反発(損切りの注文を巻き込んで戻る動き)
     - 売り: 足の高値(売値)が、直前に確定した高値(波の定義38.2%)を超え、終値(売値)がその高値より下で終わった足。
       買い: 足の安値が、直前に確定した安値を下回り、終値がその安値より上で終わった足。
     - エントリーの力は、entry_exit.pyと同じ方法(1・3・6・12・24本後の値動き、基準を引く、重なりを除く)で測る。
出力: results/excursion_<base>.csv と、画面への要約。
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
import patterns as P
import research as R
import trades as TR

STOP_HUNT = "ストップ狩り反発"


def stop_hunt(cx):
    hv, lv = cx.S["hv"][:, -1], cx.S["lv"][:, -1]
    short = np.isfinite(hv) & (cx.h > hv) & (cx.c < hv)
    long = np.isfinite(lv) & (cx.l < lv) & (cx.c > lv)
    return long & ~short, short & ~long


def run_symbol(con, sym, base, t0, t1, envd, store, acc_sig, acc_base, acc_xs, acc_xb, period, rng):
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
        force = np.zeros(n, bool)
        mh, ml = TR.RangeMax((b["bh"] + b["ah"]) / 2), TR.RangeMax(-(b["bl"] + b["al"]) / 2)
        # --- ストップ狩り反発のエントリーの力 ---
        sl, ss = stop_hunt(cx)
        ok_e = np.r_[~ban[1:], False]
        for h in EE.HS:
            f = np.full(n, np.nan)
            f[:n - h] = (mid[h:] - mid[:-h]) / mid[:-h] * 1e4
            acc_base.add((tf, h, period, sym), f[np.flatnonzero(~ban[:n - h])])
            for d, sig in ((1, sl), (-1, ss)):
                st = np.flatnonzero(EE.onsets(sig) & ok_e) + 1
                e = EE.thin(st[st < n - h], h)
                if len(e):
                    acc_sig.add((tf, h, period, sym, d), d * f[e])
        # --- 1b. 決まった本数の間の最大の伸び・逆行(全パターン+ストップ狩り) ---
        hmid, lmid = (b["bh"] + b["ah"]) / 2, (b["bl"] + b["al"]) / 2
        upx, dnx = {}, {}
        for h in EE.HS:
            lo_i = np.arange(n - h)
            hi_i = lo_i + h - 1
            upx[h] = np.r_[(mh.query(lo_i, hi_i) - mid[:n - h]) / mid[:n - h] * 1e4, np.full(h, np.nan)]   # 足e〜e+h-1の高値の最大
            dnx[h] = np.r_[(mid[:n - h] + ml.query(lo_i, hi_i)) / mid[:n - h] * 1e4, np.full(h, np.nan)]   # 安値の最小までの下げ
            ok_b = np.flatnonzero(~ban[:n - h])
            acc_xb.add((tf, h, period, sym, 1), upx[h][ok_b] - dnx[h][ok_b])
        sigs = [(STOP_HUNT, (sl, ss))] + [(nm, fn(cx)) for nm, _, _, fn in P.SIGNALS]
        for nm, (lg, sh) in sigs:
            for d, sig in ((1, lg & ~sh), (-1, sh & ~lg)):
                st = np.flatnonzero(EE.onsets(sig) & ok_e) + 1
                for h in EE.HS:
                    e = EE.thin(st[st < n - h], h)
                    if len(e):
                        v = (upx[h][e] - dnx[h][e]) if d > 0 else (dnx[h][e] - upx[h][e])
                        acc_xs.add((nm, tf, h, period, sym, d), v)
        # --- 保有中の含み益・含み損 ---
        pick = rng.random(n) < EE.P_RANDOM
        rdir = rng.random(n) < 0.5
        kinds = [("ランダム", (pick & rdir, pick & ~rdir)), (STOP_HUNT, (sl, ss))] + [(nm, fn(cx)) for nm, _, _, fn in P.SIGNALS]
        for exd in TR.EXITS:
            up, dn = cx.brk[exd]
            for kind, (lg, sh) in kinds:
                tr = TR.simulate(lg, sh, dn, up, ban, nxt, force, "A", n)
                if not tr:
                    continue
                a = np.array(tr, dtype=np.int64)
                d, e, x = a[:, 0], a[:, 1], a[:, 2]
                hi = mh.query(e, np.maximum(x - 1, e))
                lo = -ml.query(e, np.maximum(x - 1, e))
                fav = np.where(d > 0, hi - mid[e], mid[e] - lo) / mid[e] * 1e4
                adv = np.where(d > 0, mid[e] - lo, hi - mid[e]) / mid[e] * 1e4
                gross = d * (mid[x] - mid[e]) / mid[e] * 1e4
                exit_half = np.where(ban[x], np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                rt = (cost_px / 2 + exit_half) / mid[e] * 1e4
                store.setdefault((kind, tf, exd, period), []).append(
                    np.c_[np.maximum(fav, 0), np.maximum(adv, 0), gross, gross - rt, cost_px / mid[e] * 1e4])


def describe(arr):
    fav, adv, gross, net, spr = arr.T
    n = len(fav)
    lose = net < 0
    d = fav - adv
    sd = float(d.std(ddof=1)) if n > 1 else 0.0
    return {"n": n, "fav": float(np.median(fav)), "adv": float(np.median(adv)), "fav_m": float(fav.mean()), "adv_m": float(adv.mean()),
            "d": float(d.mean()), "d_sd": sd, "gross": float(gross.mean()), "net": float(net.mean()), "win": float((net > 0).mean()),
            "lose_had": float((lose & (fav >= 2 * spr)).sum() / max(lose.sum(), 1)),
            "give": float((fav - gross)[net > 0].mean()) if (net > 0).any() else float("nan"),
            "loss_m": float(-net[lose].mean()) if lose.any() else float("nan"),
            "win_m": float(net[net > 0].mean()) if (net > 0).any() else float("nan")}


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    envd = TR.load_env(con)
    store, acc_sig, acc_base, acc_xs, acc_xb = {}, EE.Acc(), EE.Acc(), EE.Acc(), EE.Acc()
    rng = np.random.default_rng(20261208)
    for period, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            ts = time.time()
            try:
                run_symbol(con, sym, a.base, t0, t1, envd, store, acc_sig, acc_base, acc_xs, acc_xb, period, rng)
            except SystemExit as e:
                print(f"  {period} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {period} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
    res = {k: describe(np.vstack(v)) for k, v in store.items()}
    os.makedirs(R.OUT_DIR, exist_ok=True)
    path = os.path.join(R.OUT_DIR, f"excursion_{a.base}.csv")
    cols = ["n", "fav", "adv", "fav_m", "adv_m", "d", "d_sd", "gross", "net", "win", "lose_had", "give", "win_m", "loss_m"]
    names = ["件数", "最大含み益の中央値bps", "最大含み損の中央値bps", "最大含み益の平均", "最大含み損の平均", "伸び−逆行の平均",
             "伸び−逆行の標準偏差", "実現(コスト前)", "実現(コスト後)", "勝率", "一度は含み益があった負けの割合",
             "勝ちで取り逃した幅の平均", "平均利益", "平均損失"]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["エントリー", "時間足", "決済", "期間"] + names)
        for k in sorted(res, key=lambda k: tuple(map(str, k))):
            w.writerow(list(k) + [f"{res[k][c]:.4f}" if isinstance(res[k][c], float) else res[k][c] for c in cols])
    print("\n【1. 保有中の含み益・含み損】反対側へのブレイクで決済(禁止時A)。bpsは中値の動き。ランダムなエントリーと、ストップ狩り反発")
    for k in sorted(res):
        if k[0] not in ("ランダム", STOP_HUNT):
            continue
        v = res[k]
        print(f"  {k[0]} {k[1]}分 決済{k[2]} {k[3]}: {v['n']}件 最大含み益の中央値{v['fav']:.1f} 最大含み損の中央値{v['adv']:.1f} "
              f"実現(コスト後){v['net']:+.2f} 勝率{v['win'] * 100:.0f}% 平均利益{v['win_m']:.1f} 平均損失{v['loss_m']:.1f} "
              f"勝ちで取り逃した幅{v['give']:.1f} 一度は含み益があった負け{v['lose_had'] * 100:.0f}%")
    print("\n【1b. シグナルの後h本の間の「最大の伸び−最大の逆行」の、基準を超える分】(bps。探索の|t|上位25 | 確認)")
    agg = {}
    for (nm, tf, h, per, sym, d), r in acc_xs.d.items():
        bs = acc_xb.stats((tf, h, per, sym, 1))
        if not bs:
            continue
        bm = d * bs[1]
        g = agg.setdefault((nm, tf, h, per), [0, 0.0, 0.0])
        g[0] += r[0]
        g[1] += r[1] - r[0] * bm
        g[2] += r[2] - 2 * bm * r[1] + r[0] * bm * bm
    st = {}
    for k, (n, s1, s2) in agg.items():
        if n > 1:
            mm = s1 / n
            sd = math.sqrt(max(s2 / n - mm * mm, 0) * n / (n - 1))
            st[k] = (n, mm, mm / (sd / math.sqrt(n)) if sd > 0 else 0.0)
    tests = [(k, v) for k, v in st.items() if k[3] == "探索" and v[0] >= (60 if k[1] == 1440 else 200)]
    pas = [(k, v) for k, v in tests if abs(v[2]) >= 2]
    both = [(k, v) for k, v in pas if (c := st.get(k[:3] + ("確認",))) and c[2] * v[2] > 0]
    both2 = [(k, v) for k, v in both if abs(st[k[:3] + ("確認",)][2]) >= 2]
    print(f"  件数が足りた組み合わせ {len(tests)}通り / 探索で|t|≥2: {len(pas)}(偶然の目安 {len(tests) * 0.0455:.0f}) / "
          f"うち確認で同じ向き: {len(both)} / 確認でも|t|≥2: {len(both2)}")
    for k, v in sorted(tests, key=lambda kv: -abs(kv[1][2]))[:25]:
        c = st.get(k[:3] + ("確認",))
        cs = f"{c[0]}件 {c[1]:+.2f}bps t{c[2]:.2f}" if c else "-"
        print(f"  {k[0]} {k[1]}分 {k[2]}本: {v[0]}件 {v[1]:+.2f}bps t{v[2]:.2f} | {cs}")
    with open(os.path.join(R.OUT_DIR, f"excursion_fixed_{a.base}.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["パターン", "時間足", "h本", "期間", "件数", "伸び−逆行の超過bps", "t値"])
        for k in sorted(st, key=lambda k: tuple(map(str, k))):
            w.writerow(list(k) + [st[k][0], f"{st[k][1]:.3f}", f"{st[k][2]:.3f}"])
    print(f"\n【2. {STOP_HUNT}のエントリーの力】(基準を超える値動き、コスト引く前。プラス=戻る向きに動く)")
    for tf in TR.BASE_TFS[a.base]:
        for h in EE.HS:
            line = []
            for per in ("探索", "確認"):
                n = s = s2 = 0.0
                for sym in TR.SYMS:
                    bs = acc_base.stats((tf, h, per, sym))
                    for d in (1, -1):
                        r = acc_sig.d.get((tf, h, per, sym, d))
                        if not r or not bs:
                            continue
                        bm = d * bs[1]
                        n += r[0]
                        s += r[1] - r[0] * bm
                        s2 += r[2] - 2 * bm * r[1] + r[0] * bm * bm
                if n > 1:
                    mm = s / n
                    sd = math.sqrt(max(s2 / n - mm * mm, 0) * n / (n - 1))
                    line.append(f"{per} {int(n)}件 {mm:+.2f}bps t{mm / (sd / math.sqrt(n)) if sd > 0 else 0:.2f}")
            print(f"  {tf}分 {h}本後: " + " | ".join(line))
    print(f"\n({len(res)}行を {path} に保存しました)")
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
