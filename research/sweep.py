#!/usr/bin/env python3
"""流動性スイープ(直近の高値・安値をヒゲで抜けて、終値で内側に戻る足)の後の値動き。反転の確認あり・なしを比べる。

  python sweep.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python sweep.py run --old     # 2003〜2011年と2012〜2020年

定義(ご指定のとおり。結果を見る前に固定):
  - 水準: 直前に確定した高値・安値(ジグザグ38.2%、breakout.pyと同じ)。1回の反発でも水準とする。幅は設けない。
  - スイープ足: 売り側(買いの合図)= 安値が直前の安値を下回り、終値がその安値より上。
               買い側(売りの合図)= 高値が直前の高値を上回り、終値がその高値より下。両方に当たる足は除く。
  - エントリーの時点(3通り。いずれも、その次の足の始値で約定。約定は trades.py の exec_view と同じ):
      確認なし: スイープ足の次の足。
      確認(a): スイープ足の次の足の終値が、スイープ足の高値(売りなら安値)を超えた。その次の足で約定。成立しなければ数えない。
      確認(b): ジグザグ(38.2%)で、スイープ足の安値(売りなら高値)を極値とする波が確定した(その後に安値を更新せずに
               38.2%戻した)。確定した足の次の足で約定。
               その波の中で、スイープ足の前に同じかより低い安値があった場合や、確定より先に安値を更新した場合は成立しない。
  - その後の値動き: 約定価格から1・3・6・12・24本後の約定価格までの変化(bps、向きで符号)から、
    売買禁止でない全ての足から同じように測った平均(銘柄・足・期間ごと、向きを合わせる)を引いた超過分。コストは引かない。
    同じ銘柄・同じ向き・同じ方法で、前に数えたものからh本以内のものは数えない。
  - 反転しなかった割合: スイープ足のうち、確認(b)が成立しなかった割合。
  - 参考: OANDAのPro口座の往復スプレッド(bps、約定価格に対する割合の平均)。
  - 足: 1時間足・4時間足・日足。銘柄: 6組を合算(銘柄ごとの件数も出す)。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys
import time

import numpy as np

import breakout as B
import entry_exit as EE
import patterns as P
import research as R
import trades as TR

TFS = ((60, "1時間足"), (240, "4時間足"), (1440, "日足"))
METHODS = ("確認なし", "確認(a)", "確認(b)")


def pivots(h, l, ratio=B.RATIO):
    """確定した節目の一覧: (波の向き, 極値の足, 確定した足)。breakout.zigzag_fullと同じ規則。"""
    n = len(h)
    out = []
    if n == 0:
        return out
    d = 1
    start = l[0]
    ext, e_i = h[0], 0
    for i in range(1, n):
        if d == 1:
            if h[i] > ext:
                ext, e_i = h[i], i
            if l[i] <= ext - ratio * (ext - start):
                out.append((1, e_i, i))
                d = -1
                start = ext
                ext, e_i = l[i], i
        else:
            if l[i] < ext:
                ext, e_i = l[i], i
            if h[i] >= ext + ratio * (start - ext):
                out.append((-1, e_i, i))
                d = 1
                start = ext
                ext, e_i = h[i], i
    return out


def signals(b, hp, lp):
    """{方法: (向き, 合図の足)の配列}。合図の足の次の足で約定する。"""
    o, h, l, c = b["bo"], b["bh"], b["bl"], b["bc"]
    n = len(c)
    with np.errstate(invalid="ignore"):
        lg = np.isfinite(lp) & (l < lp) & (c > lp)
        sh = np.isfinite(hp) & (h > hp) & (c < hp)
    lg, sh = lg & ~sh, sh & ~lg
    out = {m: [] for m in METHODS}
    conf_b = {}
    for d, e_i, i in pivots(h, l):
        # 下降の波が確定(d=-1)= 安値が極値、上昇の波が確定(d=1)= 高値が極値
        conf_b[(-d, e_i)] = i
    for d, sig in ((1, lg), (-1, sh)):
        for k in np.flatnonzero(sig):
            out["確認なし"].append((d, k))
            if k + 1 < n and ((d > 0 and c[k + 1] > h[k]) or (d < 0 and c[k + 1] < l[k])):
                out["確認(a)"].append((d, k + 1))
            i = conf_b.get((d, k))
            if i is not None:
                out["確認(b)"].append((d, i))
    return {m: np.array(v, dtype=np.int64).reshape(-1, 2) for m, v in out.items()}, int(lg.sum() + sh.sum())


def collect(con, sym, t0, t1, ev_hours, acc, cnt, cost):
    m = R.load_1m(con, sym, t0, t1, table="h1")
    bars = {tf: R.resample(m, tf) for tf in (60, 240, 1440)}
    for tf, _ in TFS:
        b = bars[tf]
        n = len(b["ts"])
        cx = P.Ctx(b, sym, tf)
        tm = TR.exec_view(b, tf, bars, ev_hours)
        ban, mid = tm["ban"], tm["mid"]
        sig, nsw = signals(b, cx.hp, cx.lp)
        cnt.setdefault(tf, {}).setdefault(sym, [0, 0, 0])
        cnt[tf][sym][0] += nsw
        cnt[tf][sym][1] += len(sig["確認(a)"])
        cnt[tf][sym][2] += len(sig["確認(b)"])
        cost.setdefault(tf, []).append(TR.OANDA[sym] / np.nanmean(mid) * 1e4)
        for h in EE.HS:
            f = np.full(n, np.nan)
            f[:n - h] = (mid[h:] - mid[:-h]) / mid[:-h] * 1e4
            ok = np.flatnonzero(~ban[:n - h])
            base = float(np.nanmean(f[ok])) if len(ok) else 0.0
            for meth, arr in sig.items():
                for d in (1, -1):
                    e = arr[arr[:, 0] == d, 1] + 1
                    e = np.unique(e[(e < n - h)])
                    e = e[~ban[e]]
                    e = EE.thin(e, h)
                    if len(e):
                        x = d * (f[e] - base)
                        acc.add((tf, meth, h), x[np.isfinite(x)])


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    ev_ts = np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64)
    ev_hours = np.unique(ev_ts // 3600)
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        acc, cnt, cost = EE.Acc(), {}, {}
        for sym in TR.SYMS:
            ts = time.time()
            try:
                collect(con, sym, t0, t1, ev_hours, acc, cnt, cost)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
        res[per] = (acc, cnt, cost)
    pers = [p for p, _ in TR.PERIODS]
    print("\n【流動性スイープの後の、合図の向きへの超過の値動き】(コスト引く前、6組合算) 探索 | 確認")
    for tf, name in TFS:
        print(f"\n■ {name}  参考: 往復スプレッド " + " | ".join(f"{np.mean(res[p][2][tf]):.1f}bps" for p in pers))
        for p in pers:
            cnt = res[p][1][tf]
            tot = np.sum([v for v in cnt.values()], axis=0)
            per_sym = "、".join(f"{s} {v[0]}" for s, v in cnt.items())
            print(f"  {p}: スイープ足 {tot[0]}本({per_sym}) / 確認(a)成立 {tot[1]}({tot[1] / max(tot[0], 1) * 100:.0f}%) / "
                  f"確認(b)成立 {tot[2]}({tot[2] / max(tot[0], 1) * 100:.0f}%) / 反転しなかった {(1 - tot[2] / max(tot[0], 1)) * 100:.0f}%")
        for meth in METHODS:
            for h in EE.HS:
                cells = []
                for p in pers:
                    s = res[p][0].stats((tf, meth, h))
                    cells.append(f"{s[0]}件 {s[1]:+.2f}bps t{s[3]:.2f}" if s else "-")
                print(f"  {meth} {h}本後: {cells[0]} | {cells[1]}")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
