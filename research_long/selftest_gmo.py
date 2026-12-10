#!/usr/bin/env python3
"""GMOの証拠金の扱い(hold_long.py の gmo・base、hold_gmo.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_gmo.py
"""
import datetime as dt
import os
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import hold_gmo as G
import hold_long as H
import hold_risk as R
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


def mkdata(c, rate=0.0):
    n = len(c)
    D = wdays("2005-01-03", n)
    c = np.array(c, dtype=float)
    ser = S.Series(D, c, c, c, c)
    one = [100.0] * n
    return D, S.Data({"^GSPC": ser, "SPY": S.Series(D, one, one, one, one)}, S.Series(D, one, one, one, one),
                     {"USD": [("1990-01-01", rate)]}, {"USD": rate})


HS = S.INDEX["^GSPC"][3] / 2
U = 100.0          # 取引単位1 × 為替100円

# 1) 倍率を戻さないなら、今までの計算と同じ結果(金利も含めて)
c = list(1000 * np.exp(np.cumsum(np.random.default_rng(1).normal(0.0003, 0.01, 300))))
D, data = mkdata(c, rate=0.03)
ALL = {"^GSPC": {d: True for d in D}}
a = H.Hold(data, ("^GSPC",), 2, "戻さない", D[0], D[-1], ALL).run()
b = H.Hold(data, ("^GSPC",), 2, "戻さない", D[0], D[-1], ALL, gmo=True).run()
expect(abs(a["最終資産"] - b["最終資産"]) < 1e-6 and a["違反"] == b["違反"] == "",
       f"倍率を戻さないなら今までの計算と同じ(最終 {a['最終資産']:,.2f} / {b['最終資産']:,.2f}円)")

# 2) 含み益は維持率に入らない: 5倍で価格が2倍を超えると、確定した資産が必要証拠金を下回る
c2 = [1000.0 + 6 * i for i in range(200)]
D2, data2 = mkdata(c2)
ALL2 = {"^GSPC": {d: True for d in D2}}
a2 = H.Hold(data2, ("^GSPC",), 5, "戻さない", D2[0], D2[-1], ALL2).run()
h2 = H.Hold(data2, ("^GSPC",), 5, "戻さない", D2[0], D2[-1], ALL2, gmo=True)
b2 = h2.run()
q = np.floor(5 * 200000 / (c2[1] * U) / 0.1 + 1e-6) * 0.1
cash = 200000 - q * c2[1] * U * HS
first = next(i for i, x in enumerate(c2) if i >= 1 and q * x * U * 0.10 > cash)
expect(a2["違反"] == "" and b2["違反"] == D2[first],
       f"今までの計算では違反しないが、GMOの扱いでは価格が約{c2[first] / 1000:.2f}倍の日に違反({b2['違反']})")

# 3) 含み損は維持率に入る(下げの違反の日は今までの計算と同じ)
c3 = [1000.0] * 5 + [1000.0 - 5 * i for i in range(40)]
D3, data3 = mkdata(c3)
ALL3 = {"^GSPC": {d: True for d in D3}}
a3 = H.Hold(data3, ("^GSPC",), 5, "戻さない", D3[0], D3[-1], ALL3).run()
b3 = H.Hold(data3, ("^GSPC",), 5, "戻さない", D3[0], D3[-1], ALL3, gmo=True).run()
expect(a3["違反"] != "" and a3["違反"] == b3["違反"], f"含み損は入る: 下げの違反の日は同じ({a3['違反']})")

# 4) 倍率を上げる時は全て決済して建て直す(毎月初め。上げ相場で倍率が下がった分を戻す)
c4 = [1000.0 + 5 * i for i in range(40)]
D4, data4 = mkdata(c4)
ALL4 = {"^GSPC": {d: True for d in D4}}
h4 = H.Hold(data4, ("^GSPC",), 3, "毎月", D4[0], D4[-1], ALL4, gmo=True)
h4.run()
feb = next(i for i, d in enumerate(D4) if d[:7] == "2005-02")
q1 = np.floor(3 * 200000 / (c4[1] * U) / 0.1 + 1e-6) * 0.1
cash = 200000 - q1 * c4[1] * U * HS
eq = cash + q1 * (c4[feb] * (1 - HS) - c4[1]) * U
q2 = np.floor(3 * eq / (c4[feb] * U) / 0.1 + 1e-6) * 0.1
cash += q1 * (c4[feb] - c4[1]) * U - (q1 + q2) * c4[feb] * U * HS
lg = [x for x in h4.log if x["日付"] == D4[feb]]
expect(lg and "建て直す" in lg[0]["理由"] and h4.qty["^GSPC"] == q2 and abs(h4.cash - cash) < 1e-6
       and h4.px["^GSPC"] == c4[feb] and h4.n_rebuild == 1,
       f"建て直し: 利益を確定し、スプレッドは往復分({q1}枚の決済 + {q2}枚の新規)、建値は2月の始値")

# 5) 倍率を下げる時は減らす分だけ決済(建値はそのまま)
c5 = [1000.0 - 5 * i for i in range(40)]
D5, data5 = mkdata(c5)
ALL5 = {"^GSPC": {d: True for d in D5}}
h5 = H.Hold(data5, ("^GSPC",), 3, "毎月", D5[0], D5[-1], ALL5, gmo=True)
h5.run()
q1 = np.floor(3 * 200000 / (c5[1] * U) / 0.1 + 1e-6) * 0.1
cash = 200000 - q1 * c5[1] * U * HS
eq = cash + q1 * (c5[feb] * (1 - HS) - c5[1]) * U
q2 = np.floor(3 * eq / (c5[feb] * U) / 0.1 + 1e-6) * 0.1
cash += (q1 - q2) * (c5[feb] - c5[1]) * U - (q1 - q2) * c5[feb] * U * HS
expect(abs(h5.qty["^GSPC"] - q2) < 1e-9 and q2 < q1 and abs(h5.cash - cash) < 1e-6 and h5.px["^GSPC"] == c5[1] and h5.n_rebuild == 0,
       f"減らす: {q1 - q2:.1f}枚だけ決済し、その分の損益を確定。残りの建値は最初の始値のまま")

# 6) 入金の形: 倍率をかける元は min(今の資産, 入金額)
c6 = [1000.0] * 5 + [2000.0] * 30
D6, data6 = mkdata(c6)
ALL6 = {"^GSPC": {d: True for d in D6}}
h6 = H.Hold(data6, ("^GSPC",), 1, "毎月", D6[0], D6[-1], ALL6, gmo=True, base="入金")
h6.run()
expect(abs(h6.qty["^GSPC"] - np.floor(200000 / (2000 * U) / 0.1 + 1e-6) * 0.1) < 1e-9,
       f"資産が増えても、建玉は入金額20万円 × 1倍分({h6.qty['^GSPC']}枚)")
c7 = [1000.0] * 5 + [800.0] * 30
D7, data7 = mkdata(c7)
h7 = H.Hold(data7, ("^GSPC",), 1, "毎月", D7[0], D7[-1], {"^GSPC": {d: True for d in D7}}, gmo=True, base="入金")
h7.run()
eq7 = h7.equity({"^GSPC": 800.0}, D7[-1], False)
expect(h7.qty["^GSPC"] < np.floor(200000 / (800 * U) / 0.1) * 0.1 and h7.qty["^GSPC"] * 800 * U <= eq7 * 1.0 + 1,
       "資産が入金額を下回ったら、今の資産に倍率をかける")

# 7) 全体の実行(模擬のDB)
tmp = tempfile.mkdtemp()
pth = os.path.join(tmp, "p.sqlite")
con = FP.open_db(pth)
con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
days = wdays("1990-01-01", 9500)
g = np.random.default_rng(4)
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1980-01-01", 3.0), ("JPY", "1980-01-01", 0.5)])
for sym in ("^N225", "^DJI", "^GSPC", "^NDX", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
    cl = (100 if sym == "JPY=X" else 1000) * np.exp(np.cumsum(g.normal(0.0003, 0.003 if sym == "JPY=X" else 0.01, len(days))))
    op = cl * np.exp(g.normal(0, 0.003, len(days)))
    FP.save(con, sym, [(d, x, max(x, y) * 1.005, min(x, y) * 0.995, y, y, 1) for d, x, y in zip(days, op, cl)], [])
con.close()
rows = G.measure(pth, "confirm")
expect(len(rows) == 9 and all(r["開始"] >= "2016-01-01" for r in rows), "3つの形 × 3つの計算を測る")
old = R.run_all(pth, "confirm", only=("高値から10%", "米国S500", 3))[0]
expect(abs(rows[0]["最終資産"] - old["最終資産"]) < 1e-6, "今の方法・今までの計算は hold_risk.py と同じ結果")
ex = G.measure(pth, "explore")
expect(ex[1]["建て直し"] > 0 and ex[0]["建て直し"] == 0, f"GMOの扱いでは建て直しがある(探索期間 {ex[1]['建て直し']}回)")

print("自己テスト(GMOの証拠金の扱い): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
