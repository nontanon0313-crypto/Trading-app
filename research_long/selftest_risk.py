#!/usr/bin/env python3
"""予兆で避けながら持ち続ける方法(hold_risk.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_risk.py
"""
import datetime as dt
import json
import os
import sys
import tempfile

import numpy as np

import fetch_prices as FP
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


D = wdays("2005-01-03", 400)
n = len(D)
c = np.array([1000.0 + i for i in range(n)])
c[300:] = c[299] * 0.85                      # 300日目から15%下げる
ser = S.Series(D, c, c, c, c)
fx = S.Series(D, [100.0] * n, [100.0] * n, [100.0] * n, [100.0] * n)
data = S.Data({"^GSPC": ser, "SPY": S.Series(D, [100.0] * n, [100.0] * n, [100.0] * n, [100.0] * n)}, fx,
              {"USD": [("1990-01-01", 0.0)]}, {"USD": 0.0})
vd = list(D)
vv = np.full(n, 15.0)
vv[100] = 26.0

# 1) 予兆の判定
r25 = R.Risk(data, "VIX25", vd, vv)
expect(r25("^GSPC", D[100], "US") and not r25("^GSPC", D[99], "US") and not r25("^GSPC", D[101], "US"),
       "VIX25: 当日のVIXの終値が25以上の日だけ予兆あり(米国)")
expect(r25("^GSPC", D[101], "JP") and not r25("^GSPC", D[100], "JP"), "日本の終値の時点では前日のVIXを使う")
r5 = R.Risk(data, "高値から5%", vd, vv)
expect(r5("^GSPC", D[300], "US") and not r5("^GSPC", D[299], "US"), "高値から5%: 直近250営業日の最高値から5%以上下げたら予兆あり")
rm = R.Risk(data, "200日平均より下", vd, vv)
expect(not rm("^GSPC", D[150], "US") and not rm("^GSPC", D[250], "US") and rm("^GSPC", D[300], "US"),
       "200日平均より下: 終値が直近200営業日の平均より下なら予兆あり(200日に満たない間は判定しない)")

# 2) 予兆が出た翌営業日の始値で全て決済し、消えた翌営業日の始値で戻す
ALL = {"^GSPC": {d: True for d in D}}
h = H.Hold(data, ("^GSPC",), 2, "毎月", D[0], D[-1], ALL, risk=r25)
qty = {}
orig_mark = h.mark


def mk(s, price, d, strict):
    orig_mark(s, price, d, strict)
    qty[d] = h.qty[s]


h.mark = mk
h.run()
expect(qty[D[100]] > 0 and qty[D[101]] == 0 and qty[D[102]] > 0 and h.n_off == 1,
       "VIXが25以上になった翌日に全て決済し、下がった翌日に戻す")
h2 = H.Hold(data, ("^GSPC",), 2, "毎月", D[0], D[-1], ALL, risk=r5)
h2.run()
expect(h2.qty["^GSPC"] == 0 and h2.n_off == 1, "高値から5%: 下げた後は持たない")

# 3) 全体の実行(模擬のDB): 規則6 × 対象3 × 倍率5。2016年以降を変えても探索の結果は同じ。確認・最終は選んだ1つだけ
tmp = tempfile.mkdtemp()


def make_db(path, mult):
    con = FP.open_db(path)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    days = wdays("1997-01-01", 7800)
    g = np.random.default_rng(4)
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0), ("JPY", "1990-01-01", 0.5)] +
                    [("VIX", d, float(v)) for d, v in zip(days, 15 + 10 * np.abs(np.sin(np.arange(len(days)) / 50)))])
    for sym in ("^N225", "^DJI", "^GSPC", "^NDX", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
        cl = (100 if sym == "JPY=X" else 1000) * np.exp(np.cumsum(g.normal(0.0002, 0.003 if sym == "JPY=X" else 0.01,
                                                                          len(days))))
        cl = np.where(np.array(days) > "2015-12-31", cl * mult, cl)
        op = cl * np.exp(g.normal(0, 0.003, len(days)))
        FP.save(con, sym, [(d, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for d, a, b in zip(days, op, cl)], [])
    con.close()


res = []
for k, m in (("a", 1.0), ("b", 2.0)):
    pth = os.path.join(tmp, k, "p.sqlite")
    make_db(pth, m)
    res.append(R.run_all(pth, "explore"))
expect(len(res[0]) == 6 * 3 * 5, f"組み合わせの数 {len(res[0])}(規則6 × 対象3 × 倍率5)")
strip = lambda rows: [{k: ("なし" if v != v else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(res[0]) == strip(res[1]), "2016年以降の価格を変えても、探索期間の結果は同じ")
best = R.pick(res[0])
if best:
    key = (best["予兆の規則"], best["対象"], best["倍率"])
    conf = R.run_all(os.path.join(tmp, "a", "p.sqlite"), "confirm", only=key)
    fin = R.run_all(os.path.join(tmp, "a", "p.sqlite"), "final", only=key)
    pre = R.run_all(os.path.join(tmp, "a", "p.sqlite"), "pre", only=key)
    expect(len(conf) == 1 and conf[0]["開始"] >= "2016-01-01" and len(fin) == 1 and fin[0]["開始"] >= "2026-01-01"
           and len(pre) == 1 and "1997-12-01" <= pre[0]["開始"] <= "1999-12-31",
           "確認期間・最終テスト・1991〜1999年は選んだ1つだけを測る(模擬データは1997年からのため、250営業日後の1997年12月に開始)")
vd2, _ = R.load_vix(os.path.join(tmp, "a", "p.sqlite"), "2015-12-31")
expect(vd2[-1] <= "2015-12-31", "VIXも期間の最後の日までしか読まない")

print("自己テスト(予兆で避ける方法): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
