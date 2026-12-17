#!/usr/bin/env python3
"""line_reach.py の自己テスト(模擬データ)。

  python selftest_line_reach.py

確かめること:
  1. 伸び・逆行・先に届いた向きが、1時間足を1本ずつ数えた別の書き方と全て一致(入り方2つ・本数4つ)
  2. 先読みなし: 測る期間より後の値動きを変えても、結果は変わらない
  3. ランダムウォーク(線に意味がない価格)では、偽の線との差の t 値が ±2 を超える割合が多すぎない
  4. 模擬DBで最後まで動く
"""
import contextlib
import io
import os
import sys
import tempfile

import numpy as np

import breaks as BK
import line_reach as LR
import lines as X
import research as R
import selftest_lines as SL
import selftest_sides as SS


def ref(M, LT, ln, d, rng_avg):
    H, pt = M["H"], M["pt"]
    LB = M["B"][LT]
    n = len(H["t0"])
    lv = lambda t: float(X.line_val(ln, t))
    W = X.width_at(LB, rng_avg, int(ln[0]), ln, None)
    out = {}
    if W is None or not W > 0:
        return out
    pts = []
    i0 = next((i for i in range(n) if H["t0"][i] >= ln[0]), n)
    i1 = next((i for i in range(n) if H["t0"][i] >= ln[1]), n)
    if i0 >= 1:
        for i in range(i0, i1):
            if d * (H["c"][i - 1] - lv(H["te"][i - 1])) < 0 and (
                    (d == 1 and H["h"][i] >= lv(H["te"][i]) + pt) or (d == -1 and H["l"][i] <= lv(H["te"][i]) - pt)):
                l0 = lv(H["te"][i]) + d * pt
                pts.append(("抜けた瞬間", max(H["o"][i], l0) if d == 1 else min(H["o"][i], l0), i + 1, int(H["t0"][i])))
                break
    nb = len(LB["c"])
    k0 = next((k for k in range(nb) if LB["t0"][k] >= ln[0]), nb)
    k1 = next((k for k in range(nb) if LB["t0"][k] >= ln[1]), nb)
    if k0 >= 1:
        for k in range(k0, k1):
            if d * (LB["c"][k - 1] - lv(LB["te"][k - 1])) < 0 and d * (LB["c"][k] - lv(LB["te"][k])) > 0:
                pts.append(("抜けた足の終値", float(LB["c"][k]), int(LB["he"][k]), int(LB["te"][k])))
                break
    for en, pe, i_s, t in pts:
        if i_s >= n:
            continue
        kr = next(k for k in range(nb) if LB["hs"][k] <= i_s - 1 < LB["he"][k])
        res = {}
        for N in LR.HORS:
            if kr + N >= nb:
                continue
            ie = int(LB["he"][kr + N])
            mf = ma = 0.0
            first = {k: 0 for k in LR.KS}
            for i in range(i_s, ie):
                f = (H["h"][i] - pe) if d == 1 else (pe - H["l"][i])
                a = (pe - H["l"][i]) if d == 1 else (H["h"][i] - pe)
                mf, ma = max(mf, f), max(ma, a)
                for k in LR.KS:
                    if first[k] == 0:
                        if a >= k * W:
                            first[k] = -1
                        elif f >= k * W:
                            first[k] = 1
            res[N] = (mf, ma, first)
        out[en] = (t, W, pe, res)
    return out


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    # 1. 別の書き方と一致
    nchk = nbad = 0
    seen = set()
    for sd, cl in ((1, False), (2, True)):
        Hw = SL.rw_hours(24 * 1500, sd, R.epoch(2010, 1, 4), cluster=cl)
        M = BK.prepare(Hw, "EURUSD")
        rng = np.random.default_rng(sd)
        for LT in ("週足", "日足", "4時間足"):
            LB = M["B"][LT]
            lds = BK.line_dirs(LB, "斜め") + BK.line_dirs(LB, "水平")
            for j in rng.choice(len(lds), size=min(10, len(lds)), replace=False):
                ln, d = lds[j]
                for l2 in (ln, BK.fake_line(LB, ln, rng)):
                    if l2 is None:
                        continue
                    g = LR.measure(M, LT, l2, d, M["rng"][LT])
                    e = ref(M, LT, l2, d, M["rng"][LT])
                    nchk += 1
                    same = set(g) == set(e)
                    for en in g if same else []:
                        a, b = g[en], e[en]
                        same &= a[0] == b[0] and a[2] == b[2] and set(a[3]) == set(b[3])
                        for N in a[3] if same else []:
                            x, y = a[3][N], b[3][N]
                            same &= abs(x[0] - y[0]) < 1e-12 and abs(x[1] - y[1]) < 1e-12 and x[2] == y[2]
                            seen.add((en, N))
                    nbad += int(not same)
    check(f"伸び・逆行・先に届いた向きが1本ずつ数えた結果と一致({nchk}本の線、不一致{nbad}。入り方×本数 {len(seen)}通り)",
          nbad == 0 and nchk > 40 and len(seen) == 8)

    # 2. 先読みなし
    Hw = SL.rw_hours(24 * 900, 5, R.epoch(2010, 1, 4))
    M = BK.prepare(Hw, "EURUSD")
    LB = M["B"]["日足"]
    good, tested = True, 0
    for ln, d in BK.line_dirs(LB, "水平")[5:30]:
        g = LR.measure(M, "日足", ln, d, M["rng"]["日足"])
        for en, (t, W, pe, rr) in g.items():
            if 10 not in rr:
                continue
            kr = int(np.searchsorted(LB["te"], t, side="left")) if en == "抜けた足の終値" else int(np.searchsorted(LB["te"], t, side="right"))
            cut = int(LB["he"][kr + 10])
            H2 = {k: v.copy() for k, v in Hw.items()}
            f = np.exp(np.cumsum(np.random.default_rng(cut).normal(0, 0.003, len(H2["c"]) - cut)))
            for k in ("o", "h", "l", "c"):
                H2[k][cut:] = H2[k][cut:] * f
            M2 = BK.prepare(H2, "EURUSD")
            g2 = LR.measure(M2, "日足", ln, d, M2["rng"]["日足"])
            tested += 1
            if en not in g2 or g2[en][3].get(10) != rr[10] or g2[en][3].get(5) != rr[5]:
                good = False
            break
    check(f"先読みなし: 測る期間(10本)より後の値動きを変えても、10本・5本の結果は変わらない({tested}本で確認)", good and tested >= 5)

    # 3. ランダムウォーク
    for cl, nm in ((False, "値動きの大きさが一定"), (True, "静かな時期・荒れる時期がある")):
        big = tot = 0
        allres = {}
        for sd in range(6):
            Hw = SL.rw_hours(24 * 365 * 6, 400 + sd, R.epoch(2004, 1, 5), cluster=cl)
            M = BK.prepare(Hw, "EURUSD")
            allres[sd] = LR.symbol_reach(M, LR.NF, np.random.default_rng(sd))
        for sd, res in allres.items():
            rows = LR.evaluate({sd: res}, LR.NF)
            for r in rows:
                if r["回数"] < 30 or r["線の足"] == "月足":
                    continue
                for c in ("伸び−逆行W差t", "1W(伸び−逆行)差t", "2W(伸び−逆行)差t"):
                    tot += 1
                    big += int(abs(r[c]) >= 2)
        check(f"ランダムウォーク({nm}): 偽の線との差 |t|≥2 の割合 {big / max(tot, 1) * 100:.1f}%({tot}通り。目安約5%、10%以下で合格)",
              tot > 100 and big / tot <= 0.10)

    # 4. 模擬DB
    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    SS.make_db(R.DB_PATH, 2020, 2026)
    out = os.path.join(tmp, "r.csv")
    sys.argv = ["line_reach.py", "run", "--out", out]
    LR.NF = 2
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = LR.main()
    except SystemExit as e:
        code = e.code
    check("模擬DBで最後まで動く", not code and os.path.exists(out) and "伸び−逆行の差t" in buf.getvalue())
    print("全て合格" if ok else "不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
