#!/usr/bin/env python3
"""決算の日付の取得(fetch_earnings.py)と、やり直しの強い銘柄を持つ方法(momentum_us2.py)の自己テスト。模擬データのみ。

  python selftest_earn.py
"""
import argparse
import datetime as dt
import os
import sys
import tempfile

import numpy as np

import fetch_earnings as FE
import fetch_prices as FP
import momentum_us as M
import momentum_us2 as M2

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


# 1) EDGARの読み取り: 8-K で項目2.02を含むものだけ(8-K/A や他の項目は使わない)。追加のファイルも読む
blk = {"form": ["8-K", "8-K", "10-Q", "8-K/A", "8-K"], "filingDate": ["2024-10-31", "2024-09-10", "2024-08-02",
                                                                     "2024-08-01", "2024-08-01"],
       "items": ["2.02,9.01", "5.07", "", "2.02", "2.02"]}
expect(FE.earnings_from(blk) == ["2024-10-31", "2024-08-01"], "8-K の項目2.02だけを決算の日付にする")
expect(FE.cik_map({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}}) == {"AAPL": 320193}, "ティッカーとCIKの対応")
pages = {"https://data.sec.gov/submissions/CIK0000320193.json":
         {"filings": {"recent": blk, "files": [{"name": "CIK0000320193-submissions-001.json"}]}},
         "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json":
         {"form": ["8-K"], "filingDate": ["2005-01-12"], "items": ["2.02,9.01"]}}
FE.WAIT = 0
got = FE.fetch_symbol(320193, "x@example.com", getter=lambda u, ua: pages[u])
expect(got == ["2005-01-12", "2024-08-01", "2024-10-31"], "古い届出の追加のファイルも読む")

# 2) 持たない日: 届出日 T(休場なら次の営業日)と T−1
D = wdays("2010-01-04", 30)
b = M2.blackout_days(D, ["2010-01-13", "2010-01-16"])          # 1/16 は土曜 → 1/18(月)
expect(b == {D.index("2010-01-12"), D.index("2010-01-13"), D.index("2010-01-15"), D.index("2010-01-18")},
       "持たない日は決算の営業日とその前の営業日(休日の届出は次の営業日)")

# 3) 全体(模擬のDB): 決算・VIXの規則どおりに持つ・持たない
tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "data", "p.sqlite")
con = FP.open_db(db)
con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
days = wdays("1997-01-01", 7400)
vix = np.full(len(days), 15.0)
ban_i = days.index([d for d in days if d >= "2008-06-10"][0])
vix[ban_i:ban_i + 3] = 25.0
con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0)] + list(zip(["VIX"] * len(days), days,
                                                                                            vix.tolist())))
g = np.random.default_rng(2)
syms = [f"S{i}" for i in range(12)]
for sym in syms + ["NOEARN", "^GSPC", "JPY=X"]:
    cl = (100 if sym == "JPY=X" else 50) * np.exp(np.cumsum(g.normal(0.0003, 0.002 if sym == "JPY=X" else 0.012,
                                                                      len(days))))
    op = cl * np.exp(g.normal(0, 0.002, len(days)))
    FP.save(con, sym, [(d, a, max(a, b_) * 1.003, min(a, b_) * 0.997, b_, b_, 1) for d, a, b_ in zip(days, op, cl)], [])
earn = {s: [d for i, d in enumerate(days) if i % 63 == (7 * k) % 63 and d >= "2004-09-01"] for k, s in enumerate(syms)}
con.execute("CREATE TABLE IF NOT EXISTS earnings(symbol TEXT, date TEXT, PRIMARY KEY(symbol, date)) WITHOUT ROWID")
con.executemany("INSERT INTO earnings VALUES(?,?)", [(s, d) for s in syms for d in earn[s]])
con.commit()
con.close()
M.S.load_universe = lambda markets=("US",): [(s, "US") for s in syms + ["NOEARN"]] if markets == ("US",) else \
    [(s, "US") for s in syms + ["NOEARN"]] + [("^GSPC", "IDX")]
data, us, elig, black, vx, start, end = M2.prepare(db, "explore")
expect("NOEARN" not in us and len(us) == 12, "決算の日付がない銘柄は対象から外す")
r, eng, st = M2.run_one(data, us, elig, black, vx, start, end, 12, 5, "減らす")
bad_earn = []
for t in eng.trades:
    ser = data.s[t["銘柄"]]
    a_, b_ = ser.idx[t["建日"]], ser.idx[t["決済日"]]
    held = range(a_, b_) if t["理由"] != "期間終了" else range(a_, b_ + 1)
    bad_earn += [ser.dates[i] for i in held if i in black[t["銘柄"]]]
expect(not bad_earn and st.n_earn > 0, f"決算の営業日とその前の営業日には持たない(決算で決済 {st.n_earn}回)")
reent = [t for t in eng.trades if t["建日"] > "2005-02-01"]
expect(any(data.s[t["銘柄"]].idx[t["建日"]] - 1 in black[t["銘柄"]] for t in reent), "決算の翌営業日に入り直す")
vd = days[ban_i]
held_ban = [t for t in eng.trades if t["建日"] <= days[ban_i + 1] < t["決済日"]]
expect(not held_ban and any(t["決済日"] == days[ban_i + 1] for t in eng.trades), "VIXが20以上の日の翌営業日に全て決済")
expect(any(t["建日"] == days[ban_i + 4] for t in eng.trades), "VIXが20を下回った翌営業日に入り直す")
expect(abs(200000 + sum(t["損益"] for t in eng.trades) - eng.cash) < 1e-3, "帳尻が合う")
expect(all(d <= "2015-12-31" for d in data.s["S0"].dates), "探索期間の計算は2015年までのデータだけを使う")

# 4) explore が通しで動く
M2.OUT_CSV = os.path.join(tmp, "o.csv")
M2.OUT_SEL = os.path.join(tmp, "s.json")
M2.N_RANDOM = 3
M2.cmd_explore(argparse.Namespace(db=db))
expect(os.path.exists(M2.OUT_SEL), "探索期間の8通りと選び方が動く")

print("自己テスト(決算・VIXの規則): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
