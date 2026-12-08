#!/usr/bin/env python3
"""上昇と下降の動き方の違い(上昇は少しずつ、下降は短期間で激しい、か)。

  python asym.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python asym.py run --old     # 2003〜2011年と2012〜2020年
  python asym.py tail [--old]  # 大きく動いた足・速い波だけで上昇と下降を比べる

定義(結果を見る前に固定):
  - 銘柄: 手元にある6組(USDJPY・EURJPY・GBPJPY・AUDJPY・EURUSD・GBPUSD)を別々に見る。合算しない。
    向きは表記どおり(USDJPYの上昇=ドル高・円安)。
  - 足: 1時間足・4時間足・日足(NY市場の終了で区切る。research.pyと同じ)。bidの高値・安値・終値。
  - 波: ジグザグ(38.2%の戻しで区切る。breakout.pyと同じ規則)で確定した波。最初の波は数えない。
    始点=前の節目の足、終点=その波の極値を付けた足。
  - 所要本数: 終点の足の番号 - 始点の足の番号(同じ足なら1本とする)。
  - 値幅: |終点の値 - 始点の値|。bpsと、始点の足までの14本の平均値幅(ATR)の何倍か、の2通り。
  - 速さ: 値幅(bps) ÷ 所要本数。
  - 比べ方:
      (1) 値幅(ATR倍)を探索期間の全ての波(上昇・下降合算)で3等分した境目で分け、区分ごとに上昇と下降の所要本数の平均。
          確認期間にも同じ境目を使う。
      (2) 速さの対数の平均の差(上昇 - 下降)とt値(ウェルチ)。マイナスなら下降の方が速い。
  - 期間全体の値動き(期間の最初と最後の終値の変化、bps)も併記する(上げ相場では上昇の波が長くなりやすいため)。
  - tail(大きく動いた側だけを比べる):
      足ごとの値動き: 各足の始値から終値までの変化(bps、bid)。
      波の速さ: 上と同じ。
      各銘柄・各足・各期間で、大きさ(絶対値)が上位5%・1%・0.1%に入ったものについて、
      上昇と下降の件数、下降の割合と、対称(50%)からのずれのz値(二項分布の正規近似)、平均の大きさを出す。
      境目は期間ごとに、その期間の全ての足(または波)の絶対値で決める。件数が5件未満の区分は省略。
      日足は、期間内で最も大きく下げた日と上げた日を3つずつ日付つきで出す(為替介入などの確認用)。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys
import time

import numpy as np

import breakout as B
import patterns as P
import research as R
import trades as TR

TFS = ((60, "1時間足"), (240, "4時間足"), (1440, "日足"))


def waves(h, l, ratio=B.RATIO):
    """確定した波の一覧: (向き, 始点の足, 終点の足, 始点の値, 終点の値)。breakout.zigzag_fullと同じ規則。"""
    n = len(h)
    out = []
    if n == 0:
        return out
    d = 1
    start, s_i = l[0], 0
    ext, e_i = h[0], 0
    for i in range(1, n):
        if d == 1:
            if h[i] > ext:
                ext, e_i = h[i], i
            if l[i] <= ext - ratio * (ext - start):
                out.append((1, s_i, e_i, start, ext))
                d = -1
                start, s_i = ext, e_i
                ext, e_i = l[i], i
        else:
            if l[i] < ext:
                ext, e_i = l[i], i
            if h[i] >= ext + ratio * (start - ext):
                out.append((-1, s_i, e_i, start, ext))
                d = 1
                start, s_i = ext, e_i
                ext, e_i = h[i], i
    return out[1:]


def wave_table(b):
    h, l, c = b["bh"], b["bl"], b["bc"]
    atr = P.atr_sma(h, l, c)
    rows = []
    for d, s, e, v0, v1 in waves(h, l):
        a = atr[s]
        if not np.isfinite(a) or a <= 0:
            continue
        bars = max(e - s, 1)
        size = abs(v1 - v0)
        bps = size / v0 * 1e4
        rows.append((d, bars, size / a, bps, bps / bars))
    return np.array(rows, dtype=float).reshape(-1, 5)


def welch(x, y):
    if len(x) < 2 or len(y) < 2:
        return np.nan, np.nan
    m = x.mean() - y.mean()
    se = math.sqrt(x.var(ddof=1) / len(x) + y.var(ddof=1) / len(y))
    return m, (m / se if se > 0 else 0.0)


def avg(x):
    return f"{np.mean(x):.1f}本({len(x)})" if len(x) else "-"


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    print("【上昇の波と下降の波の比較】 各行 探索 | 確認。本数は平均(かっこ内は波の数)")
    for sym in TR.SYMS:
        tab = {}
        drift = {}
        for per, (t0, t1) in TR.PERIODS:
            ts = time.time()
            try:
                m = R.load_1m(con, sym, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            drift[per] = (m["bc"][-1] / m["bc"][0] - 1) * 1e4
            for tf, _ in TFS:
                tab[(per, tf)] = wave_table(R.resample(m, tf))
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
        if len(drift) < len(TR.PERIODS):
            continue
        print(f"\n■ {sym}  期間全体の値動き: " + " | ".join(f"{drift[p]:+.0f}bps" for p, _ in TR.PERIODS))
        for tf, name in TFS:
            ex = tab[("探索", tf)]
            if len(ex) < 9:
                print(f"  {name}: 波が少ないため省略")
                continue
            q1, q2 = np.quantile(ex[:, 2], [1 / 3, 2 / 3])
            print(f"  {name}  値幅の境目 {q1:.2f} / {q2:.2f}×ATR")
            for lab, lo, hi in (("小", -np.inf, q1), ("中", q1, q2), ("大", q2, np.inf)):
                cells = []
                for p, _ in TR.PERIODS:
                    t = tab[(p, tf)]
                    k = (t[:, 2] >= lo) & (t[:, 2] < hi)
                    cells.append(f"上昇 {avg(t[k & (t[:, 0] > 0), 1])} 下降 {avg(t[k & (t[:, 0] < 0), 1])}")
                print(f"    値幅{lab}: " + " | ".join(cells))
            cells = []
            for p, _ in TR.PERIODS:
                t = tab[(p, tf)]
                up, dn = t[t[:, 0] > 0, 4], t[t[:, 0] < 0, 4]
                dm, tv = welch(np.log(up), np.log(dn))
                cells.append(f"上昇 {np.median(up):.1f} 下降 {np.median(dn):.1f}bps/本 差{dm:+.3f} t{tv:.2f}")
            print("    速さ: " + " | ".join(cells))
    return 0


TOPS = (0.05, 0.01, 0.001)


def tail_line(v):
    """v: 符号つきの値の配列。上位ごとの「上昇件数/下降件数 下降の割合 z 平均の大きさ」"""
    out = []
    a = np.abs(v)
    for q in TOPS:
        k = a >= np.quantile(a, 1 - q)
        n = int(k.sum())
        if n < 5:
            out.append(f"上位{q * 100:g}%: -")
            continue
        up, dn = v[k & (v > 0)], v[k & (v < 0)]
        z = (len(dn) - n / 2) / math.sqrt(n / 4)
        mu = f"{np.mean(up):.0f}" if len(up) else "-"
        md = f"{-np.mean(dn):.0f}" if len(dn) else "-"
        out.append(f"上位{q * 100:g}%: 上{len(up)}/下{len(dn)} 下降{len(dn) / n * 100:.0f}% z{z:+.1f} 大きさ上{mu}/下{md}bps")
    return out


def cmd_tail(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    print("【大きく動いた足・速い波の上昇と下降】 z値はプラスなら下降が多い")
    for sym in TR.SYMS:
        print(f"\n■ {sym}")
        for per, (t0, t1) in TR.PERIODS:
            try:
                m = R.load_1m(con, sym, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {per}: 飛ばしました({e})")
                continue
            for tf, name in TFS:
                b = R.resample(m, tf)
                mv = (b["bc"] - b["bo"]) / b["bo"] * 1e4
                wt = wave_table(b)
                sp = wt[:, 4] * wt[:, 0]
                print(f"  {per} {name} 足ごと({len(mv)}本): " + " / ".join(tail_line(mv)))
                print(f"  {per} {name} 波の速さ({len(sp)}波): " + " / ".join(tail_line(sp)))
                if tf == 1440:
                    o = np.argsort(mv)
                    day = lambda i: time.strftime("%Y-%m-%d", time.gmtime(int(b["ts"][i]) + 9 * 3600))
                    print("    最も下げた日: " + "、".join(f"{day(i)} {mv[i]:+.0f}" for i in o[:3]))
                    print("    最も上げた日: " + "、".join(f"{day(i)} {mv[i]:+.0f}" for i in o[::-1][:3]))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    t = sub.add_parser("tail")
    t.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit({"run": cmd_run, "tail": cmd_tail}[a.cmd](a))


if __name__ == "__main__":
    main()
