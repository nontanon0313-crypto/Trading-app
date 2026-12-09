#!/usr/bin/env python3
"""指数の候補の次の段階(stageb_index.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_stageb.py
"""
import datetime as dt
import os
import random
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import sim as S
import stageb_index as SB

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


tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "data", "p.sqlite")
con = FP.open_db(db)
con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0), ("JPY", "1990-01-01", 0.5)])
days = wdays("1997-01-01", 7400)
g = np.random.default_rng(3)
for sym in SB.SYMS + ("SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
    base = 100.0 if sym == "JPY=X" else 1000.0
    cl = base * np.exp(np.cumsum(g.normal(0.0002, 0.01 if sym != "JPY=X" else 0.002, len(days))))
    op = cl * np.exp(g.normal(0, 0.003, len(days)))
    FP.save(con, sym, [(d, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for d, a, b in zip(days, op, cl)], [])
con.close()

name = "トレンドライン反発"
preps, data, start, end = SB.prepare(db, "explore", {name})
key = (name, "D", ("W",), "実体", True)
plans = SB.plans_for(preps, key)
n_plan = sum(len(v) for v in plans.values())

# 1) 資金が十分なら、決めた売買がすべて、決めた日付で約定する(建玉A)
eng = S.Engine(data, [(s, "IDX") for s in SB.SYMS], 10 ** 10, start, end)
eng.run(SB.Planned(plans, "A", 1))
got = sorted((t["銘柄"], t["向き"], t["建日"], t["決済日"]) for t in eng.trades)
want = sorted((s, side, ed) for s, v in plans.items() for side, ed, _, _ in v)
expect(len(eng.trades) == n_plan and [g_[:3] for g_ in got] == want, f"計画した{n_plan}回の売買が、計画の日付・向きで約定する")
ends = {(s, ed): xd for s, v in plans.items() for _, ed, xd, _ in v}
expect(all(t["決済日"] == ends[(t["銘柄"], t["建日"])] or (ends[(t["銘柄"], t["建日"])] is None and t["理由"] == "期間終了")
           for t in eng.trades), "決済も計画の日付(最後まで持つものは期間の最後)")

# 2) 建玉B: 持っている銘柄の数で分け、合計がおよそ倍率になる
eng = S.Engine(data, [(s, "IDX") for s in SB.SYMS], 10 ** 10, start, end)
ratios = []
orig = eng.on_close


def spy(market, d, today, strategy):
    orig(market, d, today, strategy)
    if market == "US" and eng.pos and not eng.pending:
        eq = eng.equity(d)
        ratios.append(sum(eng.notional(p, d) for p in eng.pos.values()) / eq)


eng.on_close = spy
eng.run(SB.Planned(plans, "B", 3))
r = np.array(ratios)
expect(len(r) > 100 and abs(np.median(r) - 3) < 0.3, f"建玉B: 建玉の合計 ÷ 資産 の中央値 {np.median(r):.2f}(倍率3)")

# 3) 建玉A・Cの大きさ: A は 倍率 ÷ 6、C は 倍率
for sz, want_f in (("A", 3 / 6), ("C", 3.0)):
    eng = S.Engine(data, [(s, "IDX") for s in SB.SYMS], 10 ** 10, start, end)
    first = []
    oo = eng.open_pos

    def op(inst, side, frac, stop, px, d):
        first.append(frac)
        return oo(inst, side, frac, stop, px, d)

    eng.open_pos = op
    eng.run(SB.Planned(plans, sz, 3))
    expect(first and all(abs(f - want_f) < 1e-12 for f in first), f"建玉{sz}: 1銘柄の割合 {want_f:g}")

# 4) ランダムの売買: 同じ回数・同じ保有日数・同じ向き、重ならず、期間内の入れる日から
rng = random.Random(1)
okr = True
for s, p in preps.items():
    t = p.trades(*key)
    rt = SB.random_trades(p, t, rng)
    L = lambda lst: sorted(((x if x is not None else p.n - 1) - e, sd) for sd, e, x in lst)  # noqa: E731
    first_ok = np.flatnonzero(np.r_[False, p.can[:-1]] & p.inper)[0]
    okr &= len(rt) == len(t) and L(rt) == L(t) and all(e >= first_ok for _, e, _ in rt)
    okr &= all(rt[i][2] is not None and rt[i][2] <= rt[i + 1][1] for i in range(len(rt) - 1))
    okr &= all(p.dates[e] <= end for _, e, _ in rt)
expect(okr, "ランダムの売買は同じ回数・保有日数・向きで、重ならず、期間内")

# 5) 探索期間の売買は、2016年以降の価格に影響されない(期間の最後の日までのデータで計算)
expect(all(p.dates[-1] <= "2015-12-31" for p in preps.values()), "探索期間の計算は2015年までのデータだけを使う")

print("自己テスト(指数の候補の次の段階): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
