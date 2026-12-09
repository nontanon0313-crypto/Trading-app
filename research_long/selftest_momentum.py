#!/usr/bin/env python3
"""米国株の強い銘柄を持つ方法(momentum_us.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_momentum.py
"""
import argparse
import datetime as dt
import os
import random
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import momentum_us as M
import sim as S

ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


def wdays(start, n):
    out, d = [], dt.date.fromisoformat(start)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


# 1) 倍率: 最悪の下げ x が全銘柄に同じ日に来ても、維持率100%を保てる(必要証拠金20%)
for x in (0.1, 0.16, 0.3, 0.4):
    for k in (1, 2, 3, 5):
        L = M.leverage_for(x, k)
        eq = 1 - k * L * x
        req = k * L * (1 - x) * 0.20
        expect(eq >= req - 1e-12 and L <= 5, f"最悪の下げ{x:.0%}・{k}銘柄: 倍率{L:.2f}で、下げた後も資産≧必要証拠金") \
            if (x, k) in ((0.16, 1), (0.4, 1), (0.1, 3), (0.3, 5)) else None
        ok = ok and eq >= req - 1e-12
expect(abs(M.leverage_for(0.16, 1) - 1 / (0.16 + 0.2 * 0.84)) < 1e-12, "例: 1日の最大の下げ8%(最悪16%)・1銘柄 → 約3.05倍")

# 2) 最大の1日の下げ: 前日の終値からその日の安値まで、過去250営業日
D = wdays("2000-01-03", 400)
c = np.full(400, 100.0)
lo = c.copy()
lo[100] = 90.0     # 10%の下げ(350日目以降は250日の範囲外)
lo[200] = 95.0
ser = S.Series(D, c, c, lo, c)
expect(abs(M.worst_drop(ser, 360) - 0.05) < 1e-12 and abs(M.worst_drop(ser, 340) - 0.10) < 1e-12
       and abs(M.worst_drop(ser, 200) - 0.10) < 1e-12, "最大の1日の下げは過去250営業日の範囲で求める")

# 3) 全体: 上昇率の上位を月末に選び、翌営業日の始値で入れ替える。相場の条件。ランダム。違反の判定
tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "data", "p.sqlite")
con = FP.open_db(db)
con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0)])
days = wdays("1997-01-01", 7400)
g = np.random.default_rng(9)
syms = ["AAPL", "MSFT", "NVDA", "AMD", "INTC", "KO", "PG", "JPM"]
drift = {s: 0.0001 * i for i, s in enumerate(syms)}          # 後ろの銘柄ほど上がりやすい
for sym in syms + ["^GSPC", "JPY=X"]:
    vol = 0.002 if sym == "JPY=X" else 0.015
    cl = (100 if sym == "JPY=X" else 50) * np.exp(np.cumsum(g.normal(drift.get(sym, 0.0002), vol, len(days))))
    op = cl * np.exp(g.normal(0, 0.003, len(days)))
    FP.save(con, sym, [(d, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for d, a, b in zip(days, op, cl)], [])
con.close()
M.S.load_universe = lambda markets=("US",): [(s, "US") for s in syms] if markets == ("US",) else \
    [(s, "US") for s in syms] + [("^GSPC", "IDX")]
data, us, elig, start, end = M.prepare(db, "explore")
r, eng, st = M.run_one(data, us, elig, start, end, 12, 2, "なし")
d0, pick = st.months[0]
cand = st.candidates(d0)
top2 = [s for _, s, _ in sorted(cand, key=lambda x: (-x[0], x[1]))[:2]]
expect(pick == top2, f"最初の月末({d0})に上昇率の上位2銘柄を選ぶ: {pick}")
nd = data.s["^GSPC"].next_date(d0)
first = sorted((t["建日"], t["銘柄"]) for t in eng.trades)[:2]
expect(all(x[0] == nd for x in first), f"翌営業日({nd})の始値で建てる")
expect(all(M.Momentum.month_end(st, d) for d, _ in st.months), "判断は月末の営業日だけ")
s0 = pick[0]
i0 = data.s[s0].idx[d0]
r12 = data.s[s0].c[i0 - 21] / data.s[s0].c[i0 - 21 - 252] - 1
expect(abs(max(x[0] for x in cand) - r12) < 1e-12, "上昇率は直近21営業日を除いた252営業日")
r2, eng2, st2 = M.run_one(data, us, elig, start, end, 12, 2, "S&P500が10か月平均より上")
offs = [d for d, p in st2.months if not p]
okf = True
for d in offs[:20]:
    ends = [data.s["^GSPC"].c[j] for j in st2.ends if j <= data.s["^GSPC"].idx[d]][-10:]
    okf &= len(ends) < 10 or ends[-1] <= np.mean(ends)
expect(okf and all(p for d, p in st2.months if d not in offs), f"相場の条件: S&P500が10か月平均以下の月は持たない({len(offs)}か月)")
rng = random.Random(1)
r3, eng3, st3 = M.run_one(data, us, elig, start, end, 12, 2, "なし", rng)
expect(all(len(p) == 2 for _, p in st3.months) and [p for _, p in st3.months] != [p for _, p in st.months],
       "ランダム: 毎月同じ数の銘柄を、選べる銘柄からランダムに選ぶ")
expect(abs(200000 + sum(t["損益"] for t in eng.trades) - eng.cash) < 1e-3, "帳尻が合う")

# 3b) 毎日の見直し: 月の途中で1日1.2%の下げが続くと、見直しなしでは2日目に割れ、減らす・決済なら割れない
tmp2 = tempfile.mkdtemp()
db2 = os.path.join(tmp2, "data", "p.sqlite")
con = FP.open_db(db2)
con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 0.0)])
dd = wdays("1997-01-01", 900)
k0 = dd.index([x for x in dd if x >= "2000-02-07"][0])          # 2000年2月の途中から下げる
cl = [100 * 1.001 ** i for i in range(k0)] + [100 * 1.001 ** k0 * 0.988 ** (j + 1) for j in range(6)]
cl += [cl[-1]] * (len(dd) - len(cl))
rows = []
for i, d in enumerate(dd):
    o = cl[i - 1] if i else cl[0]
    lo = min(o, cl[i]) * (0.99 if i < k0 else 1.0)
    rows.append((d, o, max(o, cl[i]), lo, cl[i], cl[i], 1))
FP.save(con, "AAPL", rows, [])
for sym in ("MSFT", "^GSPC", "JPY=X"):
    FP.save(con, sym, [(d, 100.0, 100.0, 100.0, 100.0, 100.0, 1) for d in dd], [])
con.close()
M.S.load_universe = lambda markets=("US",): [("AAPL", "US"), ("MSFT", "US")] if markets == ("US",) else \
    [("AAPL", "US"), ("MSFT", "US"), ("^GSPC", "IDX")]
data2, us2, el2, _, _ = M.prepare(db2, "explore")
res = {}
for act in ("なし", "減らす", "決済"):
    r, e2, st2 = M.run_one(data2, us2, el2, "2000-01-01", "2000-03-31", 6, 1, "なし", act=act)
    res[act] = (r["違反"], st2.n_adjust, e2)
expect(res["なし"][0] >= 1 and res["減らす"][0] == 0 and res["決済"][0] == 0 and res["減らす"][1] >= 1,
       f"見直しなしは割れる / 減らす(調整{res['減らす'][1]}回)・決済は割れない")
t_exit = [t for t in res["決済"][2].trades if t["決済日"] < "2000-02-29"]
expect(len(t_exit) == 1, "決済: 許容を超えた銘柄を月の途中で全部決済し、月末まで入らない")
M.S.load_universe = lambda markets=("US",): [(s, "US") for s in syms] if markets == ("US",) else \
    [(s, "US") for s in syms] + [("^GSPC", "IDX")]

# 4) explore と confirm が通しで動く
M.OUT_CSV = os.path.join(tmp, "o.csv")
M.OUT_SEL = os.path.join(tmp, "s.json")
M.N_RANDOM = 5
M.cmd_explore(argparse.Namespace(db=db))
expect(os.path.exists(M.OUT_CSV) and os.path.exists(M.OUT_SEL), "探索期間の32通りと選び方が動く")
expect(data.s["AAPL"].dates[-1] <= "2015-12-31", "探索期間の計算は2015年までのデータだけを使う")

print("自己テスト(米国株の強い銘柄を持つ方法): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
