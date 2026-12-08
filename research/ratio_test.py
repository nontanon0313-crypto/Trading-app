#!/usr/bin/env python3
"""波の定義の比率(今は38.2%)を変えて、エントリーの力と決済の力(entry_exit.py)を測り直す。

  python ratio_test.py run --base h1 [--ratios 0.236,0.5,0.618]

定義(結果を見る前に固定):
  - 波の定義: 直前の波(高値→安値、または安値→高値)の値幅に対して、この比率以上戻したら、波が終わった(高値・安値が確定した)とする。
    比率は、高値・安値の確定(パターンの判定、決済の反対側へのブレイク、トレンドの向き)の全てに同じ値を使う。
    フィボナッチの戻りの水準(23.6%など)は、パターンの定義なので変えない。
  - 測るもの・測り方は entry_exit.py と全く同じ(エントリーの力: シグナルの後1〜24本の値動き / 決済の力: ランダムなエントリー+
    反対側へのブレイク、パターンの貢献)。38.2%の結果は、entry_exit.py の結果(logs/entry_exit_h1.txt)を使う。
  - 比較: 比率ごとに、「探索で|t|≥2」「確認でも同じ向き」「確認でも|t|≥2」の件数と、探索・確認のt値の相関を並べる。
    比率が正しくないことが原因なら、正しい比率では、確認でも再現する件数が偶然の目安を大きく超えるはず。
出力: results/ratio_<比率>/ に entry_exit.py と同じファイル、画面への要約。
"""
import argparse
import contextlib
import io
import os
import sys

import breakout as B
import entry_exit as EE
import patterns as P
import research as R
import trend as T


def set_ratio(r):
    B.RATIO = r
    B.zigzag_levels.__defaults__ = (r,)
    B.zigzag_full.__defaults__ = (r,)
    T.zigzag_dir.__defaults__ = (r,)
    P.pivot_state.__defaults__ = (r,)


def cmd_run(a):
    base_out = R.OUT_DIR
    summary = []
    for r in [float(x) for x in a.ratios.split(",")]:
        set_ratio(r)
        R.OUT_DIR = os.path.join(base_out, f"ratio_{r * 100:.1f}")
        print(f"=== 比率 {r * 100:.1f}% ===", flush=True)
        buf = io.StringIO()

        class Tee(io.TextIOBase):
            def write(self, s):
                sys.__stdout__.write(s)
                sys.__stdout__.flush()
                buf.write(s)
                return len(s)

        class Args:
            base = a.base
        with contextlib.redirect_stdout(Tee()):
            EE.cmd_run(Args())
        out = buf.getvalue()
        line = next((ln for ln in out.splitlines() if ln.startswith("探索で|t|≥2")), "")
        corr = next((ln for ln in out.splitlines() if ln.startswith("探索のt値と確認のt値の相関")), "")
        summary.append(f"比率{r * 100:.1f}%: {line} / {corr}")
    print("\n【比率ごとのまとめ】(エントリーの力。38.2%は logs/entry_exit_h1.txt を参照)")
    for s in summary:
        print("  " + s)
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--base", default="h1", choices=["h1", "m1"])
    r.add_argument("--ratios", default="0.236,0.5,0.618")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
