#!/usr/bin/env python3
"""予兆で売りに反転する方法(hold_flip.py / hold_long.py の flip)の自己テスト。模擬データのみ(通信なし)。

  python selftest_flip.py
"""
import datetime as dt
import os
import sys
import tempfile
import time

import numpy as np

import fetch_prices as FP
import hold_flip as F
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


def mkdata(c, h=None, l=None, rate=0.0, divs=None):
    n = len(c)
    D = wdays("2005-01-03", n)
    c = np.array(c, dtype=float)
    ser = S.Series(D, c, c if h is None else np.array(h, float), c if l is None else np.array(l, float), c)
    one = [100.0] * n
    spy = S.Series(D, one, one, one, one)
    if divs:
        spy.divs = {D[i]: v for i, v in divs.items()}
    fx = S.Series(D, one, one, one, one)
    return D, S.Data({"^GSPC": ser, "SPY": spy}, fx, {"USD": [("1990-01-01", rate)]}, {"USD": rate})


SP = S.INDEX["^GSPC"][3]
HS = SP / 2

# 1) 予兆の翌日の始値で、買い(2倍)を決済して売り(3倍)にする。消えた翌日の始値で買い戻して買い(2倍)に戻す
c = [1000.0] * 20 + [850.0] * 10 + [1000.0] * 10
D, data = mkdata(c)
ALL = {"^GSPC": {d: True for d in D}}
risk = R.Risk(data, "高値から10%", [], np.array([]))
h = H.Hold(data, ("^GSPC",), 2, "毎月", D[0], D[-1], ALL, risk=risk, flip=3)
qty = {}
om = h.mark


def mk(s, price, d, strict):
    om(s, price, d, strict)
    qty[d] = h.qty[s]


h.mark = mk
r = h.run()
q0 = qty[D[19]]
expect(q0 > 0 and qty[D[20]] == q0, "下げた日(終値で予兆)はまだ買いのまま")
qs = qty[D[21]]
expect(qs < 0 and qty[D[29]] == qs, f"翌営業日の始値で売りに反転し、予兆の間は売りを持つ(数量 {qs})")
expect(qty[D[30]] == qs and qty[D[31]] > 0, "戻った日(終値で予兆が消える)の翌営業日の始値で買いに戻す")
reasons = [x["理由"] for x in h.log]
expect(reasons == ["開始", "予兆で売りに反転", "買いに戻す"] and h.n_off == 1, f"売買の理由 {reasons}")

# 手で計算した資産と一致するか(金利0、配当なし)
cap = 200000.0
q1 = np.floor(2 * cap / (1000.0 * 100) / 0.1 + 1e-6) * 0.1                  # D[1] の始値1000で買う
cash = cap - q1 * 1000 * 100 * HS
cash += q1 * (850 - 1000) * 100                                       # D[21] の始値850まで評価
eq = cash - q1 * 850 * 100 * HS                                       # 売値で評価した資産
q2 = -np.floor(3 * eq / (850 * 100) / 0.1 + 1e-6) * 0.1
cash -= (q1 - q2) * 850 * 100 * HS                                    # 買いの決済 + 売り
cash += q2 * (1000 - 850) * 100                                       # D[31] の始値1000まで(売りなので損)
eq = cash + q2 * 1000 * 100 * HS                                      # 買値で評価
q3 = np.floor(2 * eq / (1000 * 100) / 0.1 + 1e-6) * 0.1
cash -= (q3 - q2) * 1000 * 100 * HS
final = cash - q3 * 1000 * 100 * HS
expect(abs(qs - q2) < 1e-9 and abs(r["最終資産"] - final) < 1e-3,
       f"資産が手計算と一致(計算 {r['最終資産']:,.2f}円 / 手計算 {final:,.2f}円)")
expect(r["最終資産"] < 200000, "下げた後に戻ると、売りは損になる(線の下で売り、線の上で買い戻すため)")

# 2) 下げ続けると売りで利益
c2 = [1000.0] * 20 + [850.0, 800.0, 700.0, 600.0, 500.0]
D2, data2 = mkdata(c2)
h2 = H.Hold(data2, ("^GSPC",), 1, "毎月", D2[0], D2[-1], {"^GSPC": {d: True for d in D2}},
            risk=R.Risk(data2, "高値から10%", [], np.array([])), flip=1)
r2 = h2.run()
expect(abs(r2["最終資産"] - 220000) < 4000 and not r2["違反"],
       f"下げ続けると売りで利益(最終 {r2['最終資産']:,.0f}円。買いの損4万円・売りの益6万円で約22万円)")

# 3) 売りの持ち越し: 短期金利を受け取り、配当分を支払う
c3 = [1000.0] * 20 + [850.0] * 30
D3, data3 = mkdata(c3, rate=0.05)
D4, data4 = mkdata(c3, rate=0.05)
pre = []
h4 = H.Hold(data4, ("^GSPC",), 1, "毎月", D4[0], D4[-1], {"^GSPC": {d: True for d in D4}},
            risk=R.Risk(data4, "高値から10%", [], np.array([])), flip=1)
oc = h4.carry


def cr(s, d, strict):
    before = h4.cash
    oc(s, d, strict)
    pre.append((d, h4.qty[s], h4.cash - before))


h4.carry = cr
h4.run()
short_days = [x for x in pre if x[1] < 0]
expect(short_days and all(x[2] > 0 for x in short_days), "金利5%・配当なし: 売りの間は毎日 金利を受け取る")
D5, data5 = mkdata(c3, rate=0.0, divs={30: 5.0})
pre = []
h4 = H.Hold(data5, ("^GSPC",), 1, "毎月", D5[0], D5[-1], {"^GSPC": {d: True for d in D5}},
            risk=R.Risk(data5, "高値から10%", [], np.array([])), flip=1)
oc = h4.carry
h4.carry = cr
h4.run()
dd = [x for x in pre if x[0] == D5[30]][0]
exp = -5.0 / 100.0 * 850 * abs(dd[1]) * 100
expect(dd[1] < 0 and abs(dd[2] - exp) < 1e-6, f"金利0・配当5%: 売りは配当分を支払う({dd[2]:,.0f}円 / 期待 {exp:,.0f}円)")

# 4) 維持率: 売りはその日の高値で判定する
c6 = [1000.0] * 20 + [850.0] * 10
hi = list(c6)
lo = list(c6)
hi[25] = 850 * 1.40          # 売り5倍なら高値+40%で割れる(安値では割れない)
D6, data6 = mkdata(c6, h=hi, l=lo)
h6 = H.Hold(data6, ("^GSPC",), 1, "毎月", D6[0], D6[-1], {"^GSPC": {d: True for d in D6}},
            risk=R.Risk(data6, "高値から10%", [], np.array([])), flip=5)
r6 = h6.run()
expect(r6["違反"] == D6[25], f"売りは高値で維持率を判定する(違反 {r6['違反']})")
h7 = H.Hold(data6, ("^GSPC",), 1, "毎月", D6[0], D6[-1], {"^GSPC": {d: True for d in D6}},
            risk=R.Risk(data6, "高値から10%", [], np.array([])))
expect(not h7.run()["違反"], "決済だけの方法では、持っていないので違反にならない")

# 5) 全体の実行(模擬のDB): 規則6 × 対象3 × 買い5 × 売り5。2016年以降を変えても探索の結果は同じ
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
t0 = time.time()
for k, m in (("a", 1.0), ("b", 2.0)):
    pth = os.path.join(tmp, k, "p.sqlite")
    make_db(pth, m)
    res.append(F.run_all(pth, "explore"))
print(f"  (探索1回の目安 {(time.time() - t0) / 2:.0f}秒)")
expect(len(res[0]) == 6 * 3 * 5 * 5, f"組み合わせの数 {len(res[0])}(規則6 × 対象3 × 買い5 × 売り5)")
strip = lambda rows: [{k: ("なし" if v != v else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(res[0]) == strip(res[1]), "2016年以降の価格を変えても、探索期間の結果は同じ")
fake = [{"売りの倍率": 1, "違反": "", "年率%": 7.0}, {"売りの倍率": 2, "違反": "2001-01-01", "年率%": float("nan")},
        {"売りの倍率": 3, "違反": "", "年率%": 6.0}, {"売りの倍率": 0, "違反": "", "年率%": 9.0}]
expect(F.pick(fake)["年率%"] == 7.0 and F.pick(fake[2:3]) is None,
       "選び方: 違反なしで年率が最も高く6.48%超の反転だけ(今の方法そのものは選ばない)")
best = F.pick(res[0]) or max([r for r in res[0] if not r["違反"]], key=lambda r: r["年率%"], default=None)
if best:
    key = (best["予兆の規則"], best["対象"], best["買いの倍率"], best["売りの倍率"])
    conf = F.run_all(os.path.join(tmp, "a", "p.sqlite"), "confirm", only=key, now=True)
    expect(len(conf) == 2 and sum(1 for r in conf if r["売りの倍率"] == 0) == 1 and conf[0]["開始"] >= "2016-01-01",
           "確認では選んだ1つと今の方法(米国S500・3倍・高値から10%・決済)だけを測る")

# 6) 反転しない場合は今までと同じ(hold_risk と同じ結果)
rr = R.run_all(os.path.join(tmp, "a", "p.sqlite"), "explore", only=("高値から10%", "米国S500", 3))
ff = F.run_all(os.path.join(tmp, "a", "p.sqlite"), "explore", only=("x",), now=True)
expect(len(ff) == 1 and abs(rr[0]["最終資産"] - ff[0]["最終資産"]) < 1e-6, "今の方法は hold_risk.py と同じ結果")

print("自己テスト(売りに反転する方法): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
