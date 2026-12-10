#!/usr/bin/env python3
"""押し目買いと戻り売り(hold_dip.py / hold_long.py の boost・short)の自己テスト。模擬データのみ(通信なし)。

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


def mkdata(c, h=None):
    n = len(c)
    D = wdays("2005-01-03", n)
    c = np.array(c, dtype=float)
    ser = S.Series(D, c, c if h is None else np.array(h, float), c, c)
    one = [100.0] * n
    return D, S.Data({"^GSPC": ser, "SPY": S.Series(D, one, one, one, one)}, S.Series(D, one, one, one, one),
                     {"USD": [("1990-01-01", 0.0)]}, {"USD": 0.0})


def on_days(data, D, sw):
    return [i for i, d in enumerate(D) if sw("^GSPC", d, "US")]


# ---- 押し目 ----
# 上げ続けて(250日)、4%下げ(5日)、高値を更新(3日)、また4%下げ(30日)、高値から12%下げる(10日)
up = [1000.0 + i for i in range(250)]
hi = up[-1]
c = up + [hi * 0.96] * 5 + [hi + 10] * 3 + [(hi + 10) * 0.96] * 30 + [(hi + 10) * 0.88] * 10
D, data = mkdata(c)
s3 = on_days(data, D, P.Swing(data, 1, 0.03, "更新", 200))
expect(s3[:5] == list(range(250, 255)) and 255 not in s3, "押し目: 高値から3%下げた日の終値から。高値を更新した日の終値で終わり")
expect(all(i in s3 for i in range(258, 298)), "高値の更新の後、また3%下げたら次の押し目(更新で終わる形なので、さらに下げても続く)")
expect(not any(i < 288 for i in on_days(data, D, P.Swing(data, 1, 0.05, "更新", 200))), "高値から5%: 4%の下げは押し目にならない")
s10 = on_days(data, D, P.Swing(data, 1, 0.03, 10, 200))
expect(s10 == list(range(250, 260)), "10営業日後で終わり、高値を更新するまで次の押し目にならない")
c2 = [1000.0] * 250 + [1500.0] + [1000.0] * 5
D2, data2 = mkdata(c2)
expect(on_days(data2, D2, P.Swing(data2, 1, 0.03, "更新", 200)) == [], "200日平均より下なら押し目にならない")
c3 = [1000.0] * 230 + [800.0] * 19 + [1001.0] + [970.0] * 5        # 急に高値を更新し、3%下げる
D3, data3 = mkdata(c3)
expect(on_days(data3, D3, P.Swing(data3, 1, 0.03, "更新", 200)) == [] and
       on_days(data3, D3, P.Swing(data3, 1, 0.03, "更新", 20))[:1] == [250],
       "平均の長さ: 200日平均より下でも、20日平均より上なら(20日の時だけ)押し目になる")

# ---- 戻り(上下を逆に) ----
dn = [2000.0 - i for i in range(250)]
lo = dn[-1]
cd = dn + [lo * 1.04] * 5 + [lo - 10] * 3 + [(lo - 10) * 1.04] * 30
Dd, datad = mkdata(cd)
r3 = on_days(datad, Dd, P.Swing(datad, -1, 0.03, "更新", 200))
expect(r3[:5] == list(range(250, 255)) and 255 not in r3 and all(i in r3 for i in range(258, 288)),
       "戻り: 安値から3%戻した日の終値から。安値を更新した日の終値で終わり、次の戻りへ")
expect(on_days(datad, Dd, P.Swing(datad, -1, 0.05, "更新", 200)) == [], "安値から5%: 4%の戻りは戻りにならない")
cu = [1000.0 - i for i in range(100)] + [901.0 + 2 * i for i in range(200)] + [1299 * 0.80] * 5
Du, datau = mkdata(cu)
expect(on_days(datau, Du, P.Swing(datau, -1, 0.03, "更新", 200)) == [],
       "安値の更新の後、平均より上に戻ったら流れが途切れる(その後の下げで平均を割っても戻り売りにしない)")

# ---- 戻りA: 戻りの間だけ売る ----
ALLd = {"^GSPC": {d: True for d in Dd}}
r = P.Swing(datad, -1, 0.03, "更新", 200)
h = H.Hold(datad, ("^GSPC",), 2, "毎月", Dd[0], Dd[-1], ALLd, risk=lambda s, d, m: True,
           short=lambda s, d, m: 2 if r(s, d, m) else 0)
h.run()
got = [(x["日付"], x["売買"], x["理由"]) for x in h.log]
expect(got == [(Dd[251], "売り", "戻り売り"), (Dd[256], "買い", "戻り売りの終わり"), (Dd[259], "売り", "戻り売り")],
       f"戻りA: 戻りの翌日の始値で売り、終わりの翌日に買い戻す {got}")
q = got and h.log[0]["数量"]
expect(abs(q - np.floor(2 * 200000 / (cd[250] * 100) / 0.1 + 1e-6) * 0.1) < 1e-9, f"戻りA: 倍率2倍の数量 {q}")
hh = list(cd)
hh[270] = cd[270] * 1.20                           # 売り5倍で高値+20%なら維持率を割る
Dh, datah = mkdata(cd, h=hh)
r = P.Swing(datah, -1, 0.03, "更新", 200)
hv = H.Hold(datah, ("^GSPC",), 5, "毎月", Dh[0], Dh[-1], {"^GSPC": {d: True for d in Dh}}, risk=lambda s, d, m: True,
            short=lambda s, d, m: 5 if r(s, d, m) else 0)
expect(hv.run()["違反"] == Dh[270], "戻りA: 売りはその日の高値で維持率を判定")

# ---- 戻りB: 今の方法が何も持たない間だけ売る ----
cb = [1000.0 + i for i in range(300)] + [1299 * 0.85 - i for i in range(250)] + [(1299 * 0.85 - 249) * 1.04] * 5 \
     + [1299 * 1.01] * 5
Db, datab = mkdata(cb)
ALLb = {"^GSPC": {d: True for d in Db}}
rr = P.Swing(datab, -1, 0.03, "更新", 200)
hb = H.Hold(datab, ("^GSPC",), 3, "毎月", Db[0], Db[-1], ALLb, risk=R.Risk(datab, "高値から10%", [], []),
            short=lambda s, d, m: 1 if rr(s, d, m) else 0)
rb = hb.run()
reasons = [(x["日付"], x["理由"]) for x in hb.log if x["理由"] != "月初の調整"]
expect((Db[301], "予兆で決済") in reasons and (Db[551], "戻り売り") in reasons and (Db[556], "買いに戻す") in reasons
       and rb["戻り売り"] == 1, f"戻りB: 決済して何も持たない間に戻りで売り、予兆が消えたら買い戻して買いに戻す {reasons}")
hb2 = H.Hold(datab, ("^GSPC",), 3, "毎月", Db[0], Db[-1], ALLb, risk=lambda s, d, m: False,
             short=lambda s, d, m: 1)
hb2.run()
expect(all(x["売買"] == "買い" or x["理由"] == "月初の調整" for x in hb2.log) and min(hb2.qty.values()) > 0,
       "戻りB: 今の方法が買いを持っている間は売らない")

# ---- 押し目B と 組み合わせ ----
ALL = {"^GSPC": {d: True for d in D}}
res_b = P.run_one(data, ALL, D[0], D[-1], "押し目B", "x", 0.03, "更新", 200, 4)
h0 = H.Hold(data, ("^GSPC",), 3, "毎月", D[0], D[-1], ALL, risk=R.Risk(data, "高値から10%", [], []))
r0 = h0.run()
expect(res_b["倍率を上げた"] == 2 and res_b["最終資産"] != r0["最終資産"], "押し目B: 押し目で2回、倍率を上げる")
h00 = H.Hold(data, ("^GSPC",), 3, "毎月", D[0], D[-1], ALL, risk=R.Risk(data, "高値から10%", [], []),
             boost=lambda s, d, m: 0, short=lambda s, d, m: 0)
expect(abs(h00.run()["最終資産"] - r0["最終資産"]) < 1e-9, "上乗せ0・売り0なら今の方法と同じ結果")
comb = P.run_one(datab, ALLb, Db[0], Db[-1], "組み合わせ", "x", 0, 0, 0, 0,
                 combo=((0.03, "更新", 200, 4), (0.03, "更新", 200, 1)))
only_r = P.run_one(datab, ALLb, Db[0], Db[-1], "戻りB", "x", 0.03, "更新", 200, 1)
expect(comb["戻り売り"] == only_r["戻り売り"] == 1, "組み合わせ: 押し目Bと戻りBを一緒に使う")

# ---- 全体の実行(模擬のDB) ----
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
    res.append(P.explore_rows(pth)[0])
print(f"  (探索1回の目安 {(time.time() - t0) / 2:.0f}秒)")
cnt = {f: sum(r["形"] == f for r in res[0]) for f in P.FORMS}
expect(cnt == {"押し目A": 540, "押し目B": 72, "戻りA": 540, "戻りB": 108},
       f"組み合わせの数 {cnt}(対象3 × 動き3 × 終わり4 × 平均3 × 倍率5 / 押し目B ×2 / 戻りB ×3)")
strip = lambda rows: [{k: ("なし" if v != v else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(res[0]) == strip(res[1]), "2016年以降の価格を変えても、探索期間の結果は同じ")
fake = [{"形": "押し目A", "違反": "", "年率%": 7.0}, {"形": "押し目A", "違反": "x", "年率%": float("nan")},
        {"形": "戻りB", "違反": "", "年率%": 6.0}]
expect(P.pick(fake, "押し目A")["年率%"] == 7.0 and P.pick(fake, "戻りB") is None, "選び方: 形ごとに、違反なしで6.48%超の最高の1つ")
sel = {}
for f in P.FORMS:
    okf = [r for r in res[0] if r["形"] == f and not r["違反"]]
    sel[f] = {k: v for k, v in max(okf, key=lambda r: r["年率%"]).items() if k in P.KEYS} if okf else None
sel["組み合わせ"] = {"年率%": 0} if sel["押し目B"] and sel["戻りB"] else None
rows = P.check_rows(os.path.join(tmp, "a", "p.sqlite"), "confirm", sel)
expect(rows[0]["形"] == "今" and len(rows) == 1 + sum(1 for v in sel.values() if v) and rows[0]["開始"] >= "2016-01-01",
       "確認では選んだものと今の方法(と組み合わせ)だけを測る")
again = P.check_rows(os.path.join(tmp, "a", "p.sqlite"), "explore", sel)
same = all(any(r["形"] == a["形"] and abs(r["最終資産"] - a["最終資産"]) < 1e-6 for r in res[0]) for a in again[1:]
           if a["形"] in P.FORMS)
expect(same, "選んだものを測り直すと探索と同じ結果(状態が残らない)")

print("自己テスト(押し目買いと戻り売り): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
