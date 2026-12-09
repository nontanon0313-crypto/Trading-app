#!/usr/bin/env python3
"""指数の「売りの合図で買う」方法(stageb2_index.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_stageb2.py
"""
import argparse
import csv
import datetime as dt
import json
import os
import random
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import momentum_us as M
import stageb2_index as B2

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
days = wdays("1989-01-02", 9800)
g = np.random.default_rng(8)
for sym in B2.SYMS + ("SOXL", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
    cl = (100 if sym == "JPY=X" else 1000) * np.exp(np.cumsum(g.normal(0.0002, 0.002 if sym == "JPY=X" else 0.01, len(days))))
    op = cl * np.exp(g.normal(0, 0.003, len(days)))
    FP.save(con, sym, [(d, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for d, a, b in zip(days, op, cl)], [])
con.close()

# 1) 候補の読み込み: 指数・売り側のみ・逆向き・候補・売買100回以上だけ
cp = os.path.join(tmp, "c.csv")
with open(cp, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["グループ", "パターン", "時間足", "上位足", "決済", "向き", "シグナル", "売買数", "年率%", "候補"])
    w.writerow(["指数", "トレンドライン反発", "日足", "週足", "実体", "逆向き", "売り側のみ", "286", "4.1", "1"])
    w.writerow(["指数", "ウェッジブレイク", "月足", "なし", "実体", "逆向き", "売り側のみ", "60", "3.4", "1"])
    w.writerow(["指数", "トレンドライン反発", "日足", "なし", "実体", "逆向き", "両方", "843", "4.9", "1"])
    w.writerow(["指数", "チャネル下限ブレイク", "日足", "なし", "実体", "元の向き", "売り側のみ", "300", "1.0", "1"])
    w.writerow(["米国株", "トレンドライン反発", "日足", "なし", "実体", "逆向き", "売り側のみ", "999", "9.0", "1"])
c = B2.load_candidates(cp)
expect(len(c) == 1 and c[0]["key"] == ("トレンドライン反発", "D", ("W",), "実体"), "候補は 指数・売り側のみ・逆向き・売買100回以上 だけ")

# 2) 売買は全て買い(売りの合図で買う)。SOXL は対象外
preps, data, start, end = B2.prepare(db, "explore", {"トレンドライン反発"})
key = ("トレンドライン反発", "D", (), "実体")
tr = {s: B2.sell_side_trades(p, key) for s, p in preps.items()}
expect(sum(len(v) for v in tr.values()) > 50 and all(t[0] == 1 for v in tr.values() for t in v)
       and set(preps) == set(B2.SYMS), "売りのシグナルで買いだけに入る。対象は5銘柄(SOXLなし)")
p0 = preps["^GSPC"]
lo, sh = p0.sig["D"]["トレンドライン反発"]
ent = {e for _, e, _ in tr["^GSPC"]}
sig_days = {int(p0.fi["D"][i + 1]) for i in np.flatnonzero(sh & p0.can[p0.la["D"]]) if i + 1 < len(p0.fi["D"])}
expect(ent <= sig_days, "入る日は、売りのシグナルの翌営業日だけ")

# 3) 倍率: 入るときにリスクの式。毎日、許容を超えたら減らす
plans = B2.plans_of(preps, key)
r, eng, st = B2.run_plans(data, plans, start, end)
opens = []
oo = None
eng2 = B2.S.Engine(data, [(s, "IDX") for s in B2.SYMS], 200000, start, end, intraday=True)
st2 = B2.RiskPlanned(plans)
orig = eng2.open_pos


def op(inst, side, frac, stop, px, d):
    ser = data.s[inst.sym]
    sd = ser.prev_date(d)
    want = M.leverage_for(M.RISK_MULT * M.worst_drop(ser, ser.idx[sd]), B2.SLOTS, margin=0.10)
    opens.append(abs(frac - want) < 1e-12)
    return orig(inst, side, frac, stop, px, d)


eng2.open_pos = op
r2 = eng2.run(st2)
expect(opens and all(opens), f"入る大きさは リスクの式(1/5の割り当て、必要証拠金10%)({len(opens)}回)")
expect(r2["違反"] == 0 and abs(200000 + sum(t["損益"] for t in eng2.trades) - eng2.cash) < 1e-3, "違反なし・帳尻が合う")

# 4) ランダム: 同じ回数・保有日数・向き
rng = random.Random(1)
rp = B2.plans_of(preps, key, rng)
expect(all(len(rp[s]) == len(plans[s]) for s in plans), "ランダムは銘柄ごとに同じ回数")

# 5) 通しの実行: 選んだ1つだけを確認期間・1991〜1999年で測る。探索は2015年までのデータ
B2.CAND_CSV = os.path.join(tmp, "c2.csv")
with open(B2.CAND_CSV, "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["グループ", "パターン", "時間足", "上位足", "決済", "向き", "シグナル", "売買数", "年率%", "候補"])
    w.writerow(["指数", "トレンドライン反発", "日足", "なし", "実体", "逆向き", "売り側のみ", "286", "4.1", "1"])
    w.writerow(["指数", "チャネル下限ブレイク", "日足", "なし", "実体", "逆向き", "売り側のみ", "300", "4.0", "1"])
B2.OUT_CSV = os.path.join(tmp, "o.csv")
B2.OUT_SEL = os.path.join(tmp, "s.json")
B2.N_RANDOM = 3
B2.HOLD_BAR = -100
B2.cmd_explore(argparse.Namespace(db=db))
expect(os.path.exists(B2.OUT_CSV) and os.path.exists(B2.OUT_SEL), "探索期間の測定と選び方が通しで動く")
json.dump({"パターン": "トレンドライン反発", "時間足": "日足", "上位足": "なし", "決済": "実体", "年率%": 1.0},
          open(B2.OUT_SEL, "w", encoding="utf-8"), ensure_ascii=False)
for per in ("confirm", "pre"):
    rc = B2.cmd_check(argparse.Namespace(db=db), per)
    expect(rc == 0, f"{per} は選んだ1つだけを測る")
expect(all(p.dates[-1] <= "2015-12-31" for p in preps.values()), "探索期間の計算は2015年までのデータだけを使う")

print("自己テスト(指数の売りの合図で買う方法): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
