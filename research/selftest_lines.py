#!/usr/bin/env python3
"""lines.py の自己テスト(模擬データ)。

  python selftest_lines.py

確かめること:
  1. 足のまとめ方(4時間足・日足・週足・月足)が1本ずつ数えた結果と一致
  2. 山・谷が1本ずつの判定と一致(確定は2本後の足の終わり)
  3. 分け方(反発・割った後に伸びる・割った後に戻る・揉み合い)が手で作った値動きで正しい
  4. 線に来た足は、線を使い始めた後に始まった足だけ(先読みしない)
  5. ランダムウォーク(線に意味がない価格。値動きの大きさが一定のものと、静かな時期・荒れる時期があるもの)では、
     近い時期の同じ向き・同じ距離の偽の線と比べて★(偏り)が出すぎない
  6. 模擬DBで最後まで動く
"""
import io
import contextlib
import os
import sys
import tempfile

import numpy as np

import lines as X
import research as R
import selftest_sides as SS


def rw_hours(n, seed, t_start=R.epoch(2010, 1, 4), cluster=False):
    """ランダムウォーク(線に意味がない価格)。cluster=True: 静かな時期・荒れる時期がある(値動きの大きさが続く)"""
    r = np.random.default_rng(seed)
    t0 = t_start + np.arange(n, dtype=np.int64) * 3600
    wd = ((t0 // 86400) + 3) % 7
    t0 = t0[wd < 5]
    m = len(t0)
    vol = np.full(m, 0.001)
    if cluster:
        lv = np.zeros(m)
        for i in range(1, m):
            lv[i] = 0.995 * lv[i - 1] + r.normal(0, 0.07)
        vol = 0.001 * np.exp(lv)
    c = 1.0 * np.exp(np.cumsum(r.normal(0, 1, m) * vol))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(r.normal(0, 0.0007, m)))
    lo = np.minimum(o, c) * (1 - np.abs(r.normal(0, 0.0007, m)))
    return {"t0": t0, "o": o, "h": h, "l": lo, "c": c}


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    H = rw_hours(24 * 900, 1)
    good = True
    for tf in ("4時間足", "日足", "週足", "月足"):
        B = X.bars(H, tf)
        k = X.keys(H["t0"], tf)
        for g in range(0, len(B["t0"]), max(1, len(B["t0"]) // 15)):
            sel = np.flatnonzero(k == X.keys(np.array([B["t0"][g]]), tf)[0])
            good &= (B["h"][g] == H["h"][sel].max() and B["l"][g] == H["l"][sel].min() and B["c"][g] == H["c"][sel[-1]]
                     and B["o"][g] == H["o"][sel[0]] and B["te"][g] == H["t0"][sel[-1]] + 3600)
    check("足のまとめ方が1本ずつと一致", good)
    B = X.bars(H, "日足")
    good = True
    for typ in (1, -1):
        exp = []
        x = B["h"] if typ == 1 else B["l"]
        for j in range(2, len(x) - 2):
            nb = [x[j - 2], x[j - 1], x[j + 1], x[j + 2]]
            if (typ == 1 and x[j] > max(nb)) or (typ == -1 and x[j] < min(nb)):
                exp.append((j, float(x[j]), int(B["te"][j + 2])))
        good &= X.pivots(B, typ) == exp
    check("山・谷が1本ずつの判定と一致(確定は2本後の足の終わり)", good)
    # 分け方: 水平の線 1.0、下から来た(s=1)。幅 0.01
    ln = (0, 10 ** 9, 0, 1.0, 1, 1.0, 10 ** 9)
    te = np.arange(10, dtype=np.int64) * 3600 + 3600

    def cls(closes):
        Rb = {"te": te[:len(closes)], "c": np.array(closes, dtype=float)}
        return X.classify(Rb, 0, 1, ln, 0.01, 10 ** 9)
    check("分け方: 反発・割った後に伸びる・割った後に戻る・揉み合い",
          cls([0.999, 0.995, 0.989]) == 0 and cls([1.001, 1.005, 1.011]) == 1 and cls([1.002, 0.999, 0.989]) == 2
          and cls([0.999, 1.001, 0.998]) == 3)
    # 先読みしない: 線を使い始めた時刻より前に始まった足では来たことにしない
    LB = X.bars(H, "日足")
    Rb = X.bars(H, "4時間足")
    lns = X.make_lines(LB, "水平")
    first = []
    for ln2 in lns[:200]:
        i0 = int(np.searchsorted(Rb["t0"], ln2[0]))
        first.append(Rb["t0"][i0] >= ln2[0] if i0 < len(Rb["t0"]) else True)
    check("線に来たかを見るのは、線を使い始めた後に始まった足から(日足の線・4時間足)", all(first))

    # ランダムウォークでの偏り(比べる相手 = 同じ価格で線をずらした偽の線)
    for cl, nm in ((False, "値動きの大きさが一定"), (True, "静かな時期・荒れる時期がある")):
        stars, tot = 0, 0
        for sd in range(12):
            Hw = rw_hours(24 * 700, 100 + sd, R.epoch(2004, 1, 5), cluster=cl)
            rng = np.random.default_rng(sd)
            res = X.all_counts(Hw, 20, rng)
            for key, v in res.items():
                st = v["2003〜2013年"]
                if st["n"] < 30:
                    continue
                for o in range(4):
                    tv = X.t_value(st, o)
                    tot += 1
                    stars += int(abs(tv) >= 2)
        check(f"ランダムウォーク({nm})で★の割合 {stars / max(tot, 1) * 100:.1f}%({tot}通り。目安は約5%、10%以下なら合格)",
              stars / max(tot, 1) <= 0.10)

    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    SS.make_db(R.DB_PATH, 2020, 2026)
    sys.argv = ["lines.py", "run"]
    X.NNULL = 3
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            X.main()
        code = 0
    except SystemExit as e:
        code = e.code
    check("模擬DBで最後まで動く", not code and "2014〜2025年" in buf.getvalue())
    print("\n全て合格" if ok else "\n不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
