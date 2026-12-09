#!/usr/bin/env python3
"""週明けの窓の大きさが、1時間足(h1表)と1分足(m1表)で違う原因を調べるための一覧(EURJPY、2021〜2025年)。

  python gap_diag.py run [銘柄]

1時間足の窓(中値)が大きい順に10週を並べ、それぞれ金曜最後の足・週明け最初の足の時刻とbid/askを、1時間足と1分足で表示する。
"""
import sqlite3
import sys

import numpy as np

import patterns as P
import popular as PP
import research as R


def show(tag, m, i):
    f = lambda k: f"{str(np.datetime64(int(m['ts'][k]), 's'))[:16]}"
    return (f"{tag} 金曜最後 {f(i - 1)} 終値 bid{m['bc'][i - 1]:.3f} ask{m['ac'][i - 1]:.3f} / "
            f"週明け {f(i)} 始値 bid{m['bo'][i]:.3f} ask{m['ao'][i]:.3f}")


def main():
    sym = sys.argv[2] if len(sys.argv) > 2 else "EURJPY"
    con = sqlite3.connect(R.DB_PATH)
    t0, t1 = R.epoch(2021, 1, 1), R.epoch(2026, 1, 1)
    h = R.load_1m(con, sym, t0, t1, table="h1")
    m = P.load_m1_active(con, sym, t0, t1)
    hs, _ = PP.week_starts(h["ts"])
    ms, _ = PP.week_starts(m["ts"])
    mmap = {int(m["ts"][i]) // 86400: i for i in ms}
    gh = []
    for i in hs:
        mid_c = (h["ac"][i - 1] + h["bc"][i - 1]) / 2
        mid_o = (h["ao"][i] + h["bo"][i]) / 2
        gh.append(((mid_o - mid_c) / mid_c * 1e4, i))
    gh.sort(key=lambda x: -abs(x[0]))
    print(f"{sym} 1時間足の週明け {len(hs)}回 / 1分足の週明け {len(ms)}回。1時間足の窓が大きい順に10週:")
    for g, i in gh[:10]:
        print(f"\n  1時間足の窓 {g:+.1f}bps")
        print("   " + show("1時間足", h, i))
        k = mmap.get(int(h["ts"][i]) // 86400)
        if k is None:
            print("   1分足: 同じ日の週明けなし")
            continue
        mc = (m["ac"][k - 1] + m["bc"][k - 1]) / 2
        mo = (m["ao"][k] + m["bo"][k]) / 2
        print(f"   {show('1分足', m, k)} / 1分足の窓 {(mo - mc) / mc * 1e4:+.1f}bps")
    gs = np.array([abs(g) for g, _ in gh])
    print(f"\n1時間足の窓の大きさ(絶対値、bps): 中央値{np.median(gs):.1f} 上位10%{np.quantile(gs, 0.9):.1f}")


if __name__ == "__main__":
    main()
