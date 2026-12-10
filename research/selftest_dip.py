#!/usr/bin/env python3
"""dip.py の自己テスト(模擬データ)。

  python selftest_dip.py

確かめること:
  1. 合図(まとめて計算)が、1本ずつの判定(signals_slow)と全ての設定で一致する
  2. 合図に先読みがない(途中までのデータで計算した合図が、全体の合図の前半と一致する)
  3. 区間の検索(FirstLE)が、1つずつ探した結果と一致する
  4. 売買(約定・決済・損益)が、1本ずつ進める計算と一致する(売買禁止の待ちを含む)
  5. 上乗せなし(addon の材料)の日次収益が daily_pf.collect と一致する
  6. ランダムウォーク(先が読めない値動き)で、偶然の確率が5%以下・95%以上になる割合が、並べ替えた値動き(偶然の目安)と同じくらい
  7. run(d1・h1)と addon が模擬DBで最後まで動く
"""
import datetime as dt
import os
import sys
import tempfile

import numpy as np

import carry_trend as CT
import daily_pf as DP
import dip as X
import longterm as LT
import research as R
import selftest_sides as SS


def walk(n, seed):
    r = np.random.default_rng(seed)
    drift = np.repeat(r.normal(0, 0.002, n // 200 + 1), 200)[:n]       # 上げ下げの流れを作る
    return 100 * np.exp(np.cumsum(drift + r.normal(0, 0.004, n)))


def naive_first_le(a, lo, v):
    for j in range(lo, len(a)):
        if a[j] <= v:
            return j
    return len(a)


def naive_trades(c, hi250, lo250, D, sig, d, end):
    n = len(c)
    out = []
    for i in sig:
        e = i + 1
        while e < n and D["ban_in"][e]:
            e += 1
        if e >= n:
            continue
        if end == "更新":
            j = e
            while j < n and not ((d == 1 and c[j] >= hi250[i]) or (d == -1 and c[j] <= lo250[i])):
                j += 1
            x0 = j + 1
        else:
            x0 = e + end
        x = x0
        while x < n and D["ban_out"][x]:
            x += 1
        x = min(x, n - 1)
        out.append((e, x, d * (D["mid"][x] / D["mid"][e] - 1) - D["cost"] / D["mid"][e]))
    return out


def add_macro(path, y0, y1):
    import sqlite3
    con = sqlite3.connect(path)
    ms = [(y, m) for y in range(y0 - 1, y1) for m in range(1, 13)]
    for j, (cur, sid) in enumerate(LT.Y10.items()):
        val = 1 + j * 0.7 + np.cumsum(np.random.default_rng(50 + j).normal(0, 0.1, len(ms)))
        con.executemany("INSERT OR REPLACE INTO macro VALUES(?,?,?)", [(sid, f"{y}-{m:02d}-01", float(v)) for (y, m), v in zip(ms, val)])
    dd = [dt.date(y0, 1, 1) + dt.timedelta(days=i) for i in range((dt.date(y1 - 1, 12, 31) - dt.date(y0, 1, 1)).days + 1)]
    dd = [x for x in dd if x.weekday() < 5]
    for j, (sid, base) in enumerate((("DEXJPUS", 110), ("DEXUSEU", 1.2), ("DEXUSUK", 1.4), ("DEXUSAL", 0.75))):
        v = base * np.exp(np.cumsum(np.random.default_rng(70 + j).normal(0, 0.006, len(dd))))
        con.executemany("INSERT OR REPLACE INTO macro VALUES(?,?,?)", [(sid, x.isoformat(), float(p)) for x, p in zip(dd, v)])
    con.commit()
    con.close()


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    # 1・2. 合図
    c = walk(4000, 1)
    atr = X.rolling_mean(np.abs(np.diff(c, prepend=c[0])), 14)
    q = X.prep_symbol(c, atr)
    same, total, prefix = True, 0, True
    q2 = X.prep_symbol(c[:2500], atr[:2500])
    for d in (1, -1):
        for L in X.LS:
            for dp in X.DEPTHS:
                a, b = X.signals(q, d, L, dp), X.signals_slow(c, atr, d, L, dp)
                total += len(a)
                if not np.array_equal(a, b):
                    same = False
                    print("   不一致", d, L, dp, a[:10], b[:10])
                a2 = X.signals(q2, d, L, dp)
                if not np.array_equal(a2, a[a < 2500]):
                    prefix = False
    check(f"合図が1本ずつの判定と一致(全72通り、合図{total}回)", same and total > 100)
    check("合図に先読みがない(2500本までで計算しても同じ)", prefix)

    # 3. FirstLE
    r = np.random.default_rng(3)
    a = r.normal(0, 1, 777)
    fl = X.FirstLE(a)
    lo = r.integers(0, 778, 500)
    v = r.normal(-1.5, 1, 500)
    got = fl.query(lo, v)
    exp = [naive_first_le(a, int(l_), float(x)) for l_, x in zip(lo, v)]
    check("区間の検索が1つずつ探した結果と一致", np.array_equal(got, exp))

    # 4. 売買
    ban = r.random(len(c)) < 0.2
    nxt = X.ban_next(ban)
    D = {"mid": c * (1 + r.normal(0, 0.001, len(c))), "nxt_in": nxt, "nxt_out": nxt, "cost": 0.01,
         "ban_in": ban, "ban_out": ban}
    good = True
    for d in (1, -1):
        sig = X.signals(q, d, 50, ("%", 0.02))
        for end in X.ENDS:
            e, x, rr = X.trades(q, D, sig, d, end)
            nv = naive_trades(c, q["hi250"], q["lo250"], D, sig, d, end)
            if len(nv) != len(e) or not all(e_ == a_ and x_ == b_ and abs(r_ - c_) < 1e-12
                                            for e_, x_, r_, (a_, b_, c_) in zip(e, x, rr, nv)):
                good = False
            rs = np.sort(r.choice(np.arange(300, len(c) - 1), 80, replace=False))
            e, x, rr = X.trades(q, D, rs, d, end)
            nv = naive_trades(c, q["hi250"], q["lo250"], D, rs, d, end)
            if len(nv) != len(e) or not all(e_ == a_ and x_ == b_ and abs(r_ - c_) < 1e-12
                                            for e_, x_, r_, (a_, b_, c_) in zip(e, x, rr, nv)):
                good = False
    check("売買(約定・決済・損益、売買禁止の待ち、ランダムな足)が1本ずつの計算と一致", good)
    D2 = dict(D, nxt_in=X.ban_next(np.zeros(len(c), bool)), nxt_out=X.ban_next(np.zeros(len(c), bool)))
    sig = X.signals(q, 1, 50, ("%", 0.02))
    e, x, rr = X.trades(q, D2, sig, 1, 10)
    check("禁止がなければ約定は合図の次の足、10本後に決済", np.array_equal(e, sig + 1) and np.array_equal(x[x < len(c) - 1], (e + 10)[x < len(c) - 1]))

    # 6. ランダムウォークでの偶然の確率(並べ替えた値動きの目安と同じくらい偏るか)
    def pval(cw, atr_w, Dw, d, end, rg):
        qw = X.prep_symbol(cw, atr_w)
        sg = X.kept(qw, Dw, X.signals(qw, d, 50, ("ATR", 1.0)))
        if len(sg) < 3:
            return None
        e, x, rr = X.trades(qw, Dw, sg, d, end)
        rnd = [X.trades(qw, Dw, X.shifted(sg, X.LOOK, len(cw) - 1, rg), d, end, holds=x - e)[2].mean() for _ in range(200)]
        return (np.array(rnd) >= rr.mean()).mean()

    for end in (60, "更新"):
        pa, pn = [], []
        for seed in range(160):
            rg = np.random.default_rng(500 + seed)
            n = 2500
            cw = 100 * np.exp(np.cumsum(rg.normal(0, 0.006, n)))
            aw = X.rolling_mean(np.abs(np.diff(cw, prepend=cw[0])), 14)
            nb = X.ban_next(np.zeros(n, bool))
            Dw = {"mid": cw, "nxt_in": nb, "nxt_out": nb, "cost": 0.0}
            d = 1 if seed % 2 else -1
            v = pval(cw, aw, Dw, d, end, rg)
            cs, as_, Ds = X.null_series(cw, aw, Dw, rg)
            u = pval(cs, as_, Ds, d, end, rg)
            if v is not None and u is not None:
                pa.append(v)
                pn.append(u)
        pa, pn = np.array(pa), np.array(pn)
        a5, a95, n5, n95 = (pa <= .05).mean(), (pa >= .95).mean(), (pn <= .05).mean(), (pn >= .95).mean()
        check(f"ランダムウォーク(日足2500本・終わり{end})の偶然の確率5%以下・95%以上: 値動き {a5 * 100:.0f}%・{a95 * 100:.0f}% / "
              f"並べ替えた値動き {n5 * 100:.0f}%・{n95 * 100:.0f}%(同じくらい偏れば合格。差8%以内)",
              abs(a5 - n5) <= 0.08 and abs(a95 - n95) <= 0.08)

    # 5・7. 模擬DB
    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    X.OUT = os.path.join(tmp, "results")
    print("  模擬DBを作っています(2019〜2025年)", flush=True)
    SS.make_db(R.DB_PATH, 2019, 2026)
    add_macro(R.DB_PATH, 2003, 2026)
    import sqlite3
    con = sqlite3.connect(R.DB_PATH)
    cfg = DP.with_default({})
    t0, t1 = R.EXPLORE
    col = DP.collect(con, t0, t1, cfg)
    ad = X.addon_prepare(con, t0, t1, cfg)
    ser = X.addon_series(ad, {})
    same = True
    for sym in col:
        dn, s, adv, g = col[sym]
        dn2, s2, adv2, g2 = ser[sym]
        # collect は期間の最初から読み、addon は前に余裕を足して読む。期間の最初の日は前日からの損益の有無が違うため除く
        k = np.searchsorted(dn2, dn[1])
        m = len(dn) - 1
        if not (np.array_equal(dn[1:], dn2[k:k + m]) and np.allclose(s["A+B"][1][1:], s2["A+B"][1][k:k + m], atol=1e-12)
                and np.allclose(adv[1:], adv2[k:k + m]) and np.allclose(g[1:], g2[k:k + m])):
            # 手法A・Bの状態は読み始めの位置で変わり得るため、一致しない日の割合も見る
            diff = np.abs(s["A+B"][1][1:] - s2["A+B"][1][k:k + m]) > 1e-12
            print(f"   {sym}: 一致しない日 {diff.sum()}/{m}(最初の不一致 {np.argmax(diff) if diff.any() else -1})")
            same = same and diff[60:].sum() == 0
    check("上乗せなしの日次収益が daily_pf.collect と一致(読み始めの違いが残る最初の60日を除く)", same)
    con.close()
    for args in (["run", "--tf", "h1"], ["run", "--tf", "d1"], ["addon"]):
        sys.argv = ["dip.py"] + args
        X.NREP = 40
        X.NNULL = 1
        try:
            X.main()
            code = 0
        except SystemExit as e:
            code = e.code
        check(f"dip.py {' '.join(args)} が最後まで動く", not code)
    print("\n全て合格" if ok else "\n不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
