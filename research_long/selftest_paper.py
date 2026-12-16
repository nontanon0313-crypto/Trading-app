#!/usr/bin/env python3
"""仮の自動売買(paper_long.py)と通知への組み込みの自己テスト。模擬データのみ(通信なし・通知は送らない)。

  python selftest_paper.py
"""
import csv
import datetime as dt
import json
import os
import sys
import tempfile

import fetch_prices as FP
import notify_long as N
import paper_long as P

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
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 4.0)])
D = wdays("2025-06-02", 400)
i0 = D.index([d for d in D if d >= "2026-11-02"][0])
c = [6000.0 + 4 * i for i in range(i0)]
top = c[-1]
c += [top * 0.99, top * 0.97, top * 0.88, top * 0.93, top * 0.95] + [top * 0.95 + k for k in range(len(D) - i0 - 5)]
FP.save(con, "^GSPC", [(d, x, x * 1.002, x * 0.998, x, x, 1) for d, x in zip(D, c)], [])
FP.save(con, "SPY", [(d, 600.0, 600.0, 600.0, 600.0, 600.0, 1) for d in D], [])
FP.save(con, "JPY=X", [(d, 155.0, 155.0, 155.0, 155.0, 155.0, 1) for d in D], [])
con.close()
P.CONFIG = os.path.join(tmp, "data", "paper_config.json")
P.TRADES = os.path.join(tmp, "data", "paper_trades.csv")
P.EQUITY = os.path.join(tmp, "data", "paper_equity.csv")
P.CHART = os.path.join(tmp, "data", "paper_chart.html")

# 1) 開始日の終値で判断し、翌営業日の始値で 資産×3倍 を買う
start = D[i0 - 10]
P.cmd_init(type("A", (), {"start": start, "capital": 200000})())
new, eq, cap, viol, last, qty = P.run(db, today=D[-1])
t0 = new[0]
expect(t0["日付"] == D[i0 - 9] and t0["売買"] == "買い" and t0["理由"] == "開始", f"開始の翌営業日({D[i0 - 9]})の始値で買う")
expect(abs(t0["数量"] - int(3 * 200000 / (c[i0 - 9] * 155) * 10) / 10) < 1e-9, f"数量は資産×3倍を0.1枚単位に切り捨て({t0['数量']}枚)")

# 2) 高値から10%以上下げた終値の翌営業日に全て決済、戻った翌営業日に再開、月初に調整。全て記録される
reasons = [t["理由"] for t in new]
sell = [t for t in new if t["理由"] == "予兆で決済"]
expect(sell and sell[0]["日付"] == D[i0 + 3] and sell[0]["数量(後)"] == 0, "−12%の終値(3日目)の翌営業日に全て決済")
re_ = [t for t in new if t["理由"] == "再開"]
expect(re_ and re_[0]["日付"] == D[i0 + 4], "−7%に戻った終値の翌営業日に再開")
expect(set(reasons) <= {"開始", "予兆で決済", "再開", "月初の調整"}, f"売買には理由が付く({sorted(set(reasons))})")

# 3) 2回目の実行では、新しい売買だけを返す。記録のファイルを書き出す
new2 = P.run(db, today=D[-1])[0]
h_days = [d for d in D if d >= start]
rows = list(csv.DictReader(open(P.TRADES, encoding="utf-8")))
eqs = list(csv.DictReader(open(P.EQUITY, encoding="utf-8")))
expect(new2 == [] and len(rows) == len(new) and len(eqs) == len(h_days), "2回目は新しい売買なし。売買と毎日の資産をファイルに書き出す")

# 4) 検証(hold_risk.py)と同じ計算: 同じ期間・同じ規則の Hold の結果と一致する
import hold_long as H  # noqa: E402
import hold_risk as HR  # noqa: E402
import numpy as np  # noqa: E402
data = H.S.load_data(db, ["^GSPC", "SPY", "JPY=X"], end=D[-1])
import hold_dip as HD  # noqa: E402
sw = HD.Swing(data, 1, 0.05, 60, 200, floor=0.10)
for d in D:
    if d >= start:
        break
    sw("^GSPC", d, "US")
h = H.Hold(data, ("^GSPC",), 3, "毎月", start, D[-1], {"^GSPC": {d: True for d in D}}, 200000,
           risk=HR.Risk(data, "高値から10%", [], np.array([])), gmo=True,
           boost=(lambda s, d, m: 2 if sw(s, d, m) else 0) if P.USE_DIP else None)
h.run()
expect(abs(h.curve[-1][1] - eq) < 1e-6 and len(h.log) == len(new), "検証と同じ計算(最後の資産と売買の数が一致)")

# 4b) 押し目: 高値の更新の後に5%下げた終値の翌営業日に、全て決済して5倍で建て直す(通知の【押し目】と同じ日の終値で判断)
db2 = os.path.join(tmp, "d2", "p.sqlite")
con2 = FP.open_db(db2)
con2.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
D2 = wdays("2025-01-02", 420)
k = 400
c2 = [5000.0 + 5 * i for i in range(k)] + [(5000 + 5 * (k - 1)) * 0.94] * 20
FP.save(con2, "^GSPC", [(d, x, x, x, x, x, 1) for d, x in zip(D2, c2)], [])
FP.save(con2, "SPY", [(d, 600.0, 600.0, 600.0, 600.0, 600.0, 1) for d in D2], [])
FP.save(con2, "JPY=X", [(d, 155.0, 155.0, 155.0, 155.0, 155.0, 1) for d in D2], [])
P.cmd_init(type("A", (), {"start": D2[k - 30], "capital": 200000})())
new_off = P.run(db2, today=D2[-1])[0]
expect(not any(t["理由"].startswith("押し目") for t in new_off), "押し目を止めている間(既定)は、5倍にしない")
P.USE_DIP = N.USE_DIP = True
P.cmd_init(type("A", (), {"start": D2[k - 30], "capital": 200000})())
new_b = P.run(db2, today=D2[-1])[0]
boost = [t for t in new_b if t["理由"].startswith("押し目で倍率を上げる")]
expect(boost and boost[0]["日付"] == D2[k + 1] and "全て決済して建て直す" in boost[0]["理由"]
       and N.dip_state(list(zip(D2, c2))[:k + 1])[0] and not N.dip_state(list(zip(D2, c2))[:k])[0],
       f"押し目の合図(終値 {D2[k]})の翌営業日に全て決済して5倍で建て直す。通知の判定と同じ日")
lev_after = boost[0]["数量(後)"] * c2[k] * 155 / 200000 if boost else 0
expect(4.0 < lev_after < 5.2, f"建て直した後の倍率はおよそ5倍(資産の増減込みで{lev_after:.2f}倍)")
P.USE_DIP = N.USE_DIP = False
P.cmd_init(type("A", (), {"start": start, "capital": 200000})())
P.run(db, today=D[-1])

# 5) 通知: 新しい仮の売買を【仮の売買】で知らせ、毎日の通知に仮の口座の資産を添える
cfg = json.load(open(P.CONFIG, encoding="utf-8"))
cfg["記録済みの売買"] = len(new) - 1
json.dump(cfg, open(P.CONFIG, "w", encoding="utf-8"), ensure_ascii=False)
N.STATE = os.path.join(tmp, "state.json")
N.EQUITY = os.path.join(tmp, "eq")
sent = []
N.run_once(FP.open_db(db), today=dt.date.fromisoformat(D[-1]), sender=lambda t, important=False: sent.append(t),
           do_update=False, paper_db=db)
expect(any(s.startswith("【仮の売買】") for s in sent) and any("仮の口座:" in s for s in sent),
       "通知に【仮の売買】と仮の口座の資産が入る")
last_eq = float(list(csv.DictReader(open(P.EQUITY, encoding="utf-8")))[-1]["資産(円)"])
main_msg = [t for t in sent if not t.startswith("【仮の売買】")][0]
expect(f"仮の口座の資産{last_eq:,.0f}円" in main_msg,
       "実際の資産(.long_equity)がない時は、仮の口座の資産で数量を計算する")
open(N.EQUITY, "w").write("300000")
N.STATE = os.path.join(tmp, "state2.json")
sent2 = []
N.run_once(FP.open_db(db), today=dt.date.fromisoformat(D[-1]), sender=lambda t, important=False: sent2.append(t),
           do_update=False, paper_db=db)
expect(any("資産300,000円" in t for t in sent2), ".long_equity がある時は、その値で数量を計算する")
os.remove(N.EQUITY)

# 6) グラフ: 横軸は日付、毎日の資産の折れ線と、売買の印。run のたびに作り直す
html = open(P.CHART, encoding="utf-8").read()
eq_rows = list(csv.DictReader(open(P.EQUITY, encoding="utf-8")))
tr_rows = list(csv.DictReader(open(P.TRADES, encoding="utf-8")))
pts = html.split("<polyline points='")[1].split("'")[0].split()
expect(len(pts) == len(eq_rows) and html.count("<polygon") == len(tr_rows),
       f"グラフの点の数 = 資産の記録の日数({len(eq_rows)})、印の数 = 売買の数({len(tr_rows)})")
xs = [float(p.split(",")[0]) for p in pts]
expect(xs == sorted(xs) and eq_rows[0]["日付"][5:] in html and "開始資金" in html, "横軸は日付の順、開始資金の線がある")
hv = [float(p.split(",")[1]) for p in pts]
vals = [float(r["資産(円)"]) for r in eq_rows]
expect(hv.index(min(hv)) == vals.index(max(vals)) and hv.index(max(hv)) == vals.index(min(vals)),
       "資産が最も高い日が一番上、最も低い日が一番下")

print("自己テスト(仮の自動売買): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
