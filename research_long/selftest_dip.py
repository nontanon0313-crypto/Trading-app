#!/usr/bin/env python3
"""押し目買い(hold_dip.py / hold_long.py の boost)の自己テスト。模擬データのみ(通信なし)。

  python selftest_dip.py
"""
import datetime as dt
import os
import sys
import tempfile
import time

import numpy as np

import fetch_prices as FP
import hold_dip as P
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


def mkdata(c):
    n = len(c)
    D = wdays("2005-01-03", n)
    c = np.array(c, dtype=float)
    ser = S.Series(D, c, c, c, c)
    one = [100.0] * n
    return D, S.Data({"^GSPC": ser, "SPY": S.Series(D, one, one, one, one)}, S.Series(D, one, one, one, one),
                     {"USD": [("1990-01-01", 0.0)]}, {"USD": 0.0})


def states(data, D, dip, sym="^GSPC"):
    return [dip(sym, d, "US") for d in D]


# 上げ続けて(250日)、4%下げ(5日)、高値を更新(3日)、また4%下げ(30日)、高値から12%下げる(10日)
up = [1000.0 + i for i in range(250)]
hi = up[-1]
c = up + [hi * 0.96] * 5 + [hi + 10] * 3 + [(hi + 10) * 0.96] * 30 + [(hi + 10) * 0.88] * 10
D, data = mkdata(c)

# 1) 押し目の判定
s3 = states(data, D, P.Dip(data, 0.03, "高値更新"))
expect(not any(s3[:250]) and all(s3[250:255]) and not s3[255], "高値から3%下げた日の終値から押し目。高値を更新した日の終値で終わり")
expect(all(s3[258:288]), "高値の更新の後、また3%下げたら次の押し目")
s5 = states(data, D, P.Dip(data, 0.05, "高値更新"))
expect(not any(s5[:288]), "高値から5%: 4%の下げは押し目にならない")
s20 = states(data, D, P.Dip(data, 0.03, 20))
expect(all(s20[250:270]) and not any(s20[270:]),
       "20営業日後: 途中で高値を更新しても続け、合図の日から20日目の終値で終わる。その後は高値を更新するまで次の押し目にならない")
c2 = [1000.0] * 250 + [1500.0] + [1000.0] * 5
D2, data2 = mkdata(c2)
expect(not any(states(data2, D2, P.Dip(data2, 0.03, "高値更新"))),
       "高値から下げても、200日平均より下なら押し目にならない")

# 2) A: 押し目の翌営業日の始値で買い、終わりの翌営業日の始値で決済
ALL = {"^GSPC": {d: True for d in D}}
dip = P.Dip(data, 0.03, "高値更新")
h = H.Hold(data, ("^GSPC",), 2, "毎月", D[0], D[-1], ALL, risk=lambda s, d, m: not dip(s, d, m))
h.run()
got = [(x["日付"], x["売買"], x["理由"]) for x in h.log]
expect(got == [(D[251], "買い", "再開"), (D[256], "売り", "予兆で決済"), (D[259], "買い", "再開")],
       f"A: 押し目の間だけ持つ(高値を更新するまで、さらに下げても持ち続ける) {got}")
q = [x for x in h.log if x["日付"] == D[251]][0]["数量"]
expect(abs(q - np.floor(2 * 200000 / (c[250] * 100) / 0.1 + 1e-6) * 0.1) < 1e-9, f"A: 倍率2倍の数量 {q}")

# 3) B: 今の方法(3倍)に、押し目の間だけ+1倍。高値から10%で全て決済
dipb = P.Dip(data, 0.03, "高値更新", floor=0.10)
hb = H.Hold(data, ("^GSPC",), 3, "毎月", D[0], D[-1], ALL, risk=R.Risk(data, "高値から10%", [], []),
            boost=lambda s, d, m: 1 if dipb(s, d, m) else 0)
qty = {}
om = hb.mark


def mk(s, price, d, strict):
    om(s, price, d, strict)
    qty[d] = hb.qty[s]


hb.mark = mk
rb = hb.run()
reasons = [(x["日付"], x["理由"]) for x in hb.log]
expect((D[251], "押し目で倍率を上げる") in reasons and (D[256], "倍率を戻す") in reasons
       and (D[259], "押し目で倍率を上げる") in reasons, "B: 押し目の翌日に倍率を上げ、高値の更新の翌日に戻す")
cv = dict(hb.curve)
lev251 = qty[D[251]] * c[251] * 100 / cv[D[251]]
expect(3.9 < lev251 <= 4.0 and 2.9 < qty[D[249]] * c[249] * 100 / cv[D[249]] < 3.1, f"B: 倍率は3倍 → 押し目で4倍({lev251:.2f}倍)")
expect(qty[D[289]] == 0 and (D[289], "予兆で決済") in reasons and rb["倍率を上げた"] == 2,
       "B: 高値から10%下げたら(押し目も終わり)全て決済")
h0 = H.Hold(data, ("^GSPC",), 3, "毎月", D[0], D[-1], ALL, risk=R.Risk(data, "高値から10%", [], []))
h00 = H.Hold(data, ("^GSPC",), 3, "毎月", D[0], D[-1], ALL, risk=R.Risk(data, "高値から10%", [], []),
             boost=lambda s, d, m: 0)
expect(abs(h0.run()["最終資産"] - h00.run()["最終資産"]) < 1e-9, "上乗せ0なら今の方法と同じ結果")

# 4) 全体の実行(模擬のDB)
tmp = tempfile.mkdtemp()


def make_db(path, mult):
    con = FP.open_db(path)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    days = wdays("1997-01-01", 7800)
    g = np.random.default_rng(4)
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0), ("JPY", "1990-01-01", 0.5)])
    for sym in ("^N225", "^DJI", "^GSPC", "^NDX", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
        cl = (100 if sym == "JPY=X" else 1000) * np.exp(np.cumsum(g.normal(0.0003, 0.003 if sym == "JPY=X" else 0.01,
                                                                          len(days))))
        cl = np.where(np.array(days) > "2015-12-31", cl * mult, cl)
        op = cl * np.exp(g.normal(0, 0.003, len(days)))
        FP.save(con, sym, [(d, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for d, a, b in zip(days, op, cl)], [])
    con.close()


res = []
t0 = time.time()
for k, m in (("a", 1.0), ("b", 2.0)):
    pth = os.path.join(tmp, k, "p.sqlite")
    make_db(pth, m)
    res.append(P.explore_rows(pth))
print(f"  (探索1回の目安 {(time.time() - t0) / 2:.0f}秒)")
expect(sum(r["形"] == "A" for r in res[0]) == 135 and sum(r["形"] == "B" for r in res[0]) == 18,
       "組み合わせの数 A 135(対象3 × 押し目3 × 終わり3 × 倍率5)・B 18(押し目3 × 終わり3 × 上乗せ2)")
strip = lambda rows: [{k: ("なし" if v != v else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(res[0]) == strip(res[1]), "2016年以降の価格を変えても、探索期間の結果は同じ")
fake = [{"形": "A", "違反": "", "年率%": 7.0}, {"形": "A", "違反": "x", "年率%": float("nan")},
        {"形": "B", "違反": "", "年率%": 6.0}]
expect(P.pick(fake, "A")["年率%"] == 7.0 and P.pick(fake, "B") is None, "選び方: 形ごとに、違反なしで6.48%超の最高の1つ")
okA = [r for r in res[0] if r["形"] == "A" and not r["違反"]]
okB = [r for r in res[0] if r["形"] == "B" and not r["違反"]]
sel = {"A": max(okA, key=lambda r: r["年率%"]) if okA else None, "B": max(okB, key=lambda r: r["年率%"]) if okB else None}
rows = P.check_rows(os.path.join(tmp, "a", "p.sqlite"), "confirm", sel)
expect(rows[0]["形"] == "今" and len(rows) == 1 + sum(1 for v in sel.values() if v) and rows[0]["開始"] >= "2016-01-01",
       "確認では選んだものと今の方法だけを測る")
if sel["A"]:
    same = [r for r in res[0] if r is sel["A"]][0]
    again = P.check_rows(os.path.join(tmp, "a", "p.sqlite"), "explore", {"A": sel["A"]})[1]
    expect(abs(again["最終資産"] - same["最終資産"]) < 1e-6, "選んだものを測り直すと探索と同じ結果(状態が残らない)")

print("自己テスト(押し目買い): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
