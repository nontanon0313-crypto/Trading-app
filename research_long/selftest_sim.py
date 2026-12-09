#!/usr/bin/env python3
"""検証の仕組み(sim.py)の自己テスト。模擬データのみ(通信なし・本番のDBは使わない)。

  python selftest_sim.py
"""
import datetime as dt
import sys

import sim as S

ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


def near(a, b, tol):
    return abs(a - b) <= tol


def days(start, n, weekdays=True):
    out, d = [], dt.date.fromisoformat(start)
    while len(out) < n:
        if not weekdays or d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def flat(dates, px, divs=None, o=None, h=None, l=None):
    n = len(dates)
    return S.Series(dates, o or [px] * n, h or [px] * n, l or [px] * n, [px] * n, divs)


class Script:
    """決めた日付の終値で決めた注文を出す戦略"""

    def __init__(self, plan):
        self.plan = plan   # 日付 -> 注文の一覧
        self.seen = []

    def on_close(self, eng, market, d):
        self.seen.append((market, d))
        mine = [o for o in self.plan.get(d, []) if eng.inst[o[1]].market == market]
        self.plan[d] = [o for o in self.plan.get(d, []) if o not in mine]
        return mine


def engine(series, universe, fx=161.24, rate=0.035, capital=200000, start=None, end=None, jpy_rate=0.0):
    dates = sorted({x for s in series.values() for x in s.dates})
    fxs = S.Series(dates, [fx] * len(dates), [fx] * len(dates), [fx] * len(dates), [fx] * len(dates))
    data = S.Data(series, fxs, {"USD": [("1990-01-01", rate)], "JPY": [("1990-01-01", jpy_rate)]},
                  {"USD": rate, "JPY": jpy_rate})
    return S.Engine(data, universe, capital, start or dates[0], end or dates[-1])


D = days("2025-01-06", 30)   # 月曜から30営業日

# 1) 金利調整額: GMOの実例(NVIDIA 1株、中値129.35ドル、161.24円)と一致する
e = engine({"NVDA": flat(D, 129.35)}, [("NVDA", "US")])
e.run(Script({D[0]: [("open", "NVDA", +1, 0.3, None)]}))
t = e.trades[0]
n_days = (dt.date.fromisoformat(D[-1]) - dt.date.fromisoformat(D[1])).days + 1
per_day = 129.35 * 161.24 * 0.046 / 365
expect(near(per_day, 2.62, 0.01), f"買いの金利調整額 1株1日 {per_day:.3f}円(GMOの実例 2.62円)")
expect(near(t["コスト"], per_day * t["数量"] * n_days, 0.5), f"保有中の金利を暦日(休日を含む)で計上 {n_days}日分")
per_day_s = 129.35 * 161.24 * 0.020 / 365
expect(near(per_day_s, 1.14, 0.01), f"売りの金利調整額 1株1日 {per_day_s:.3f}円(GMOの実例 1.14円)")

# 2) 約定の時刻: 終値で判断し、翌営業日の始値(スプレッドの半分を加える)で約定
o = [100.0] * 30
o[1] = 110.0
e = engine({"X": S.Series(D, o, [120] * 30, [90] * 30, [100] * 30)}, [("X", "US")])
e.run(Script({D[0]: [("open", "X", +1, 0.5, None)], D[2]: [("close", "X")]}))
t = e.trades[0]
expect(t["建日"] == D[1] and near(t["建値"], 110 * 1.0025, 1e-9), "翌営業日の始値+スプレッドの半分で買う")
expect(t["決済日"] == D[3] and near(t["決済値"], 100 * 0.9975, 1e-9), "決済は翌営業日の始値−スプレッドの半分")

# 3) スプレッドだけの損失: 価格が動かなければ往復で取引額の0.5%(+金利)
e = engine({"X": flat(D, 100.0)}, [("X", "US")], rate=0.0)
S.CFD_LONG_NOW_SAVE = S.CFD_LONG_NOW
S.CFD_LONG_NOW = 0.0
e.run(Script({D[0]: [("open", "X", +1, 1.0, None)], D[1]: [("close", "X")]}))
S.CFD_LONG_NOW = S.CFD_LONG_NOW_SAVE
t = e.trades[0]
expect(near(t["損益"], -t["数量"] * 100 * 161.24 * 0.005, 1e-6), "往復のスプレッドは取引額の0.5%")

# 4) 配当: 権利落ち日の前の終値で持っていれば、買いは90%受け取り、売りは100%支払う
e = engine({"X": flat(D, 100.0, divs={D[5]: 1.0})}, [("X", "US")])
e.run(Script({D[0]: [("open", "X", +1, 0.5, None)], D[10]: [("close", "X")]}))
q = e.trades[0]["数量"]
expect(near(e.trades[0]["配当"], q * 1.0 * 161.24 * 0.9, 1e-6), "買いは配当の90%")
e = engine({"X": flat(D, 100.0, divs={D[5]: 1.0})}, [("X", "US")])
e.run(Script({D[0]: [("open", "X", -1, 0.5, None)], D[10]: [("close", "X")]}))
expect(near(e.trades[0]["配当"], -e.trades[0]["数量"] * 161.24, 1e-6), "売りは配当の100%を支払う")
e = engine({"X": flat(D, 100.0, divs={D[1]: 1.0})}, [("X", "US")])
e.run(Script({D[0]: [("open", "X", +1, 0.5, None)], D[10]: [("close", "X")]}))
expect(e.trades[0]["配当"] == 0.0, "権利落ち日の始値で買った場合は受け取らない")

# 5) 逆指値: 日中に届けば逆指値の価格、始値で越えていれば始値で決済
lo = [100.0] * 30
lo[3] = 80.0
e = engine({"X": S.Series(D, [100] * 30, [101] * 30, lo, [100] * 30)}, [("X", "US")])
e.run(Script({D[0]: [("open", "X", +1, 0.5, 0.10)]}))
t = e.trades[0]
expect(t["決済日"] == D[3] and t["理由"] == "逆指値" and near(t["決済値"], t["建値"] * 0.9, 1e-9),
       "日中に安値が届いたら逆指値の価格(建値の−10%)で決済")
op = [100.0] * 30
op[3] = 70.0
e = engine({"X": S.Series(D, op, [101] * 30, [60 if i == 3 else 100 for i in range(30)], [100] * 30)},
           [("X", "US")])
e.run(Script({D[0]: [("open", "X", +1, 0.5, 0.10)]}))
t = e.trades[0]
expect(t["理由"] == "逆指値(窓開け)" and near(t["決済値"], 70 * 0.9975, 1e-9), "窓開けで越えた場合は始値で決済")

# 6) 維持率: 5倍の買いで20%下がると、終値で違反を記録し、翌営業日の始値で全て決済
c = [100.0] * 5 + [79.0] * 25
e = engine({"X": S.Series(D, c, c, c, c)}, [("X", "US")])
r = e.run(Script({D[0]: [("open", "X", +1, 4.9, None)]}))
expect(r["違反"] >= 1 and e.violations[0][0] == D[5], "必要証拠金を割った日を違反として記録")
expect(e.trades[0]["理由"].startswith("維持率割れ") and e.trades[0]["決済日"] == D[6], "翌営業日の始値で決済")
# 取引時間中: 終値は戻っても、安値で割れたら違反(3倍の買い、安値−35%)
lo = [100.0] * 30
lo[8] = 65.0
e = engine({"X": S.Series(D, [100.0] * 30, [100.0] * 30, lo, [100.0] * 30)}, [("X", "US")])
r = e.run(Script({D[0]: [("open", "X", +1, 3.0, None)]}))
expect(r["違反"] == 1 and e.violations[0][0] == D[8] and "取引時間中" in e.violations[0][1],
       "終値が戻っても、その日の安値で割れたら違反(取引時間中のロスカットを避ける)")
e = engine({"X": S.Series(D, [100.0] * 30, [100.0] * 30, lo, [100.0] * 30)}, [("X", "US")], )
e.intraday = False
r = e.run(Script({D[0]: [("open", "X", +1, 3.0, None)]}))
expect(r["違反"] == 0, "安値の判定を外すと(終値だけなら)違反にならない")
# 数量の調整(resize): 減らす分は決済して損益を確定、増やす分は建値を平均する。帳尻が合う
c = [100.0] * 5 + [110.0] * 10 + [120.0] * 15
e = engine({"X": S.Series(D, c, c, c, c)}, [("X", "US")], rate=0.0)
S.CFD_LONG_NOW_SAVE = S.CFD_LONG_NOW
S.CFD_LONG_NOW = 0.0
e.run(Script({D[0]: [("open", "X", +1, 2.0, None)], D[6]: [("resize", "X", 1.0)], D[16]: [("resize", "X", 2.0)],
              D[20]: [("close", "X")]}))
S.CFD_LONG_NOW = S.CFD_LONG_NOW_SAVE
expect(abs(200000 + sum(t["損益"] for t in e.trades) - e.cash) < 1e-6 and len(e.trades) == 1,
       "数量を減らして増やしても帳尻が合う")
e = engine({"X": flat(D, 100.0)}, [("X", "US")])
r = e.run(Script({D[0]: [("open", "X", +1, 5.2, None)]}))
expect(r["取引数"] == 0 and r["見送り"] == 1, "必要証拠金が足りない新規注文は見送る(5倍を超える)")

# 7) 指数CFD: 先物の持ち越し費用(買いは配当分を受け取り、短期金利を支払う)
J = days("2025-01-06", 30)
etf = S.Series(J, [2000] * 30, [2000] * 30, [2000] * 30, [2000] * 30, {J[5]: 20.0})
idx = flat(J, 40000.0)
e = engine({"^N225": idx, "1321.T": etf}, [("^N225", "IDX")], jpy_rate=0.01)
e.run(Script({J[0]: [("open", "^N225", +1, 1.0, None)], J[10]: [("close", "^N225")]}))
t = e.trades[0]
lots = t["数量"]
div_pts = 20.0 * 40000 / 2000
cal = (dt.date.fromisoformat(J[11]) - dt.date.fromisoformat(J[1])).days
rate_cost = 40000 * 10 * lots * 0.01 * cal / 365
expect(near(t["コスト"], rate_cost - div_pts * 10 * lots, 1e-6),
       f"日本225の買い: 配当分 {div_pts:.0f}円/指数1単位を受け取り、金利1%を支払う")
expect(lots == 0.5, "数量は0.1枚単位(資産20万円 ÷ 1枚(指数×10)40万円 → 0.5枚)")

# 8) 日本株の信用取引: 資金30万円未満では建てない
J2 = days("2025-01-06", 200)
jp = flat(J2, 1000.0)
e = engine({"7203.T": jp}, [("7203.T", "JP")], capital=200000)
r = e.run(Script({J2[0]: [("open", "7203.T", +1, 1.0, None)]}))
expect(r["取引数"] == 0 and r["見送り"] == 1, "資金20万円では信用取引の新規建てを見送る(最低30万円)")
e = engine({"7203.T": jp}, [("7203.T", "JP")], capital=400000)
e.run(Script({J2[0]: [("open", "7203.T", +1, 0.9, None)]}))
t = e.trades[0]
expect(t["数量"] == 300 and t["理由"] == "期間終了", "40万円の0.9倍(36万円)を100株単位(300株)で建て、期限前に現引きして持ち続ける")
gb_day = [d for d in J2 if dt.date.fromisoformat(d) + dt.timedelta(days=7) >= S.add_months(dt.date(2025, 1, 7), 6)][0]
expect(near(t["コスト"], 300 * 1000 * 0.0275 * ((dt.date.fromisoformat(gb_day) - dt.date(2025, 1, 7)).days +
                                                 (dt.date.fromisoformat(e.d.s["7203.T"].next_date(gb_day)) -
                                                  dt.date.fromisoformat(gb_day)).days) / 365, 1.0),
       "金利は現引きの日まで(2.75%、暦日)")
e = engine({"7203.T": jp}, [("7203.T", "JP")], capital=400000)
e.run(Script({J2[0]: [("open", "7203.T", +1, 1.0, None)]}))
t = e.trades[0]
expect(t["理由"] == "信用期限" and dt.date.fromisoformat(t["決済日"]) < S.add_months(dt.date(2025, 1, 7), 6),
       "現引きの資金が足りなければ(40万円で400株、金利の支払いで不足)、期限の前に決済する")
e = engine({"7203.T": jp}, [("7203.T", "JP")], capital=400000)
e.run(Script({J2[0]: [("open", "7203.T", -1, 1.0, None)]}))
expect(e.trades[0]["理由"] == "信用期限", "売りは期限の前に決済する")

# 9) 未来の値を使わない: 戦略に渡す日足は判断する日の終値まで
seen_ok = []


class Peek:
    def on_close(self, eng, market, d):
        dates, *_ = eng.hist("X", d)
        seen_ok.append(dates[-1] == d)
        return []


e = engine({"X": flat(D, 100.0)}, [("X", "US")])
e.run(Peek())
expect(all(seen_ok) and len(seen_ok) == len(D) - 1, "判断に渡す日足は、その日の終値まで")

# 10) 帳尻: 複数市場・ランダムな売買で、初期資金 + 全取引の損益 = 最終の資金
import random  # noqa: E402

import numpy as np  # noqa: E402

rng = np.random.default_rng(1)
R = days("2005-01-03", 1500)
ser = {}
for sym in ["A", "B", "C", "7203.T", "^GSPC", "^N225", "SPY", "1321.T"]:
    cl = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, len(R))))
    op = cl * np.exp(rng.normal(0, 0.01, len(R)))
    ser[sym] = S.Series(R, op, np.maximum(op, cl) * 1.01, np.minimum(op, cl) * 0.99, cl,
                        {R[i]: cl[i] * 0.005 for i in range(50, len(R), 63)})


class Rand:
    def on_close(self, eng, market, d):
        out = []
        for sym, inst in eng.inst.items():
            if inst.market != market:
                continue
            if sym in eng.pos:
                if random.random() < 0.02:
                    out.append(("close", sym))
            elif random.random() < 0.02:
                out.append(("open", sym, random.choice([1, -1]), 0.8, random.choice([None, 0.1])))
        return out


random.seed(3)
e = engine(ser, [("A", "US"), ("B", "US"), ("C", "US"), ("7203.T", "JP"), ("^GSPC", "IDX"), ("^N225", "IDX")],
           capital=1_000_000)
r = e.run(Rand())
expect(r["取引数"] > 50 and abs(1_000_000 + sum(t["損益"] for t in e.trades) - e.cash) < 1e-3,
       f"帳尻が合う(取引{r['取引数']}回、日米・指数・信用取引を含む)")

# 11) 配当の誤り: 前日の終値の20%を超える配当(1321の2013〜2015年の 187円/終値145円 など)は使わない
keep, bad = S.clean_divs(["2015-07-07", "2015-07-08", "2016-07-07", "2016-07-08"], [207.6, 200.0, 155.5, 150.0],
                         {"2015-07-08": 230.0, "2016-07-08": 2.69})
expect(keep == {"2016-07-08": 2.69} and bad == [("2015-07-08", 230.0, 207.6)], "配当の誤り(終値の20%超)を除く")
import tempfile, os  # noqa: E401,E402
import fetch_prices as FP  # noqa: E402
tdb = os.path.join(tempfile.mkdtemp(), "data", "t.sqlite")
con = FP.open_db(tdb)
FP.save(con, "1321.T", [("2015-07-07", 207.6, 208, 207, 207.6, 207.6, 1), ("2015-07-08", 200, 201, 199, 200, 200, 1),
                        ("2016-07-07", 155.5, 156, 155, 155.5, 155.5, 1), ("2016-07-08", 150, 151, 149, 150, 150, 1)],
        [("2015-07-08", "div", 230.0), ("2016-07-08", "div", 2.69)])
con.close()
expect(S.load_data(tdb).s["1321.T"].divs == {"2016-07-08": 2.69}, "データの読み込みで誤った配当を除く(指数CFD・パターンの検証で共通)")

print("自己テスト(検証の仕組み): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
