#!/usr/bin/env python3
"""押し目のタイミングの検証(dip_random.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_dip_random.py
"""
import datetime as dt
import os
import sys
import tempfile

import numpy as np

import dip_random as DR
import fetch_prices as FP
import hold_dip as P
import hold_long as H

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


# 1) 押し目の回の取り出し
on = np.array([0, 1, 1, 0, 0, 1, 1, 1, 0, 1], bool)
expect(DR.events(on, 0, 9) == [(1, 2), (5, 7), (9, 9)] and DR.events(on, 2, 6) == [(2, 2), (5, 6)],
       "連続した押し目の区間を1回と数える(期間の前から続く回は期間の初めから)")

# 2) ランダムな回: 回数・60営業日・重ならない・高値から10%で終わり・種で固定
n = 3000
floor = np.zeros(n, bool)
floor[1000:1010] = True
r1 = DR.random_on(8, 0, n - 1, floor, np.random.default_rng(0))
r2 = DR.random_on(8, 0, n - 1, floor, np.random.default_rng(0))
ev = DR.events(r1, 0, n - 1)
expect((r1 == r2).all(), "乱数の種が同じなら同じ結果")
expect(len(ev) >= 8 - 1 and all(e - s + 1 <= 60 for s, e in ev) and not r1[floor].any(),
       f"8回・各60営業日以内・高値から10%の日は5倍にしない(回 {len(ev)})")
full = [e - s + 1 for s, e in ev if not floor[s:e + 2].any() and e < n - 1]
expect(all(x == 60 for x in full), "途中で10%下げない回は、ちょうど60営業日")
starts = [s for s, _ in ev]
expect(all(b - a > 60 for a, b in zip(starts, starts[1:])), "回どうしは重ならない")

# 3) 模擬のDBで: 実際の押し目は、運用と同じ(Hold の中で Swing を動かした場合と同じ)結果
tmp = tempfile.mkdtemp()
pth = os.path.join(tmp, "p.sqlite")
con = FP.open_db(pth)
con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
days = wdays("1989-01-02", 9700)
g = np.random.default_rng(4)
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1980-01-01", 3.0), ("JPY", "1980-01-01", 0.5)])
for sym in ("^N225", "^DJI", "^GSPC", "^NDX", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
    cl = 100 * np.exp(np.cumsum(g.normal(0.0003, 0.003 if sym == "JPY=X" else 0.01, len(days))))
    op = cl * np.exp(g.normal(0, 0.003, len(days)))
    FP.save(con, sym, [(d, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for d, a, b in zip(days, op, cl)], [])
con.close()
st, en, data, elig = P.setup(pth, "confirm")
on = DR.actual_on(data, en)
a = DR.run_with(data, elig, st, en, on)
sw = P.Swing(data, 1, 0.05, 60, 200, floor=0.10)
for d in data.s["^GSPC"].dates:
    if d >= st:
        break
    sw("^GSPC", d, "US")
b = H.Hold(data, ("^GSPC",), 3, "毎月", st, en, elig, risk=P.base_risk(data), gmo=True,
           boost=lambda s, d, m: 2 if sw(s, d, m) else 0).run()
expect(abs(a["最終資産"] - b["最終資産"]) < 1e-6 and a["倍率を上げた"] == b["倍率を上げた"] and a["建て直し"] > 0
       and a["最終資産"] != 200000,
       f"実際の押し目は運用と同じ計算(最終 {a['最終資産']:,.0f}円、倍率上げ{a['倍率を上げた']}回)")
z = DR.run_with(data, elig, st, en, np.zeros(len(on), bool))
expect(abs(z["最終資産"] - DR.run_base(data, elig, st, en)["最終資産"]) < 1e-6, "5倍にしなければ3倍のままと同じ")

# 4) まとめ
m = DR.measure(pth, "confirm", trials=20)
expect(m["回数"] == len(m["回"]) and len(m["回"]) > 0 and m["ランダム平均"] == m["ランダム平均"], f"まとめ(押し目{m['回数']}回)")
m2 = DR.measure(pth, "confirm", trials=20)
expect(m == m2, "同じ条件なら同じ結果(乱数の種を固定)")

print("自己テスト(押し目のタイミング): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
