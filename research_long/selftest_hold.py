#!/usr/bin/env python3
"""レバレッジをかけて持ち続ける方法(hold_long.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_hold.py
"""
import datetime as dt
import sys

import hold_long as H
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


D = wdays("2005-01-03", 120)


def data(prices, lows=None, sym="^GSPC", fx=100.0, rate=0.0, extra=None):
    n = len(D)
    lows = lows or prices
    ser = {sym: S.Series(D, prices, [max(p, q) for p, q in zip(prices, prices)], lows, prices)}
    ser["SPY"] = S.Series(D, [100.0] * n, [100.0] * n, [100.0] * n, [100.0] * n)
    if extra:
        ser.update(extra)
    fxs = S.Series(D, [fx] * n, [fx] * n, [fx] * n, [fx] * n)
    return S.Data(ser, fxs, {"USD": [("1990-01-01", rate)], "JPY": [("1990-01-01", rate)]}, {"USD": rate, "JPY": rate})


ALL = {s: {d: True for d in D} for s in ("^GSPC", "^N225", "^DJI")}

# 1) 値動きなし・1倍・戻さない: 資産はスプレッドの半分と金利だけ減る。数量は最小単位(0.1枚)に切り捨て
h = H.Hold(data([1000.0] * 120, rate=0.02), ("^GSPC",), 1, "戻さない", D[0], D[-1], ALL)
r = h.run()
q = h.qty["^GSPC"]
expect(abs(q - 2.0) < 1e-9, f"数量 = 20万円 ÷ (1000×1×100円) を0.1枚単位に切り捨て → {q}枚")
days = (dt.date.fromisoformat(D[-1]) - dt.date.fromisoformat(D[1])).days + 1
want = 200000 - q * 1000 * 100 * S.INDEX["^GSPC"][3] / 2 - q * 1000 * 100 * 0.02 * days / 365
fin = h.curve[-1][1] + q * 1000 * 100 * S.INDEX["^GSPC"][3] / 2    # 最後の評価は売値(スプレッドの半分を引く)
expect(abs(fin - want) < 1.0 and h.started == D[0] and h.n_trades == 1, "資産 = 20万円 − スプレッド − 金利(暦日)")

# 2) 毎日戻す: 1日の安値が−12%の日、5倍は違反、3倍は違反しない(必要証拠金10%)
p = [1000.0] * 120
lo = list(p)
lo[60] = 880.0
for lev, bad in ((5, True), (3, False)):
    h = H.Hold(data(p, lo), ("^GSPC",), lev, "毎日", D[0], D[-1], ALL)
    r = h.run()
    expect(bool(r["違反"]) == bad and (r["違反"] == D[60] if bad else True),
           f"{lev}倍・毎日: 安値−12%の日に{'違反' if bad else '違反しない'}")

# 3) 戻さない場合は下がるほど倍率が上がる: 毎日−1%で15日下がると、5倍は違反、毎日戻すなら違反しない
p = [1000.0] * 30 + [1000.0 * 0.99 ** k for k in range(1, 16)] + [1000.0 * 0.99 ** 15] * 75
r1 = H.Hold(data(p), ("^GSPC",), 5, "戻さない", D[0], D[-1], ALL).run()
r2 = H.Hold(data(p), ("^GSPC",), 5, "毎日", D[0], D[-1], ALL).run()
expect(bool(r1["違反"]) and not r2["違反"], "5倍: 戻さないと違反、毎日戻すと違反しない(−14%の下げ)")

# 4) 毎月戻す: 月が変わった最初の営業日だけ売買する
p = [1000.0 + 5 * (k % 7) for k in range(120)]
h = H.Hold(data(p), ("^GSPC",), 3, "毎月", D[0], D[-1], ALL)
h.run()
months = len({d[:7] for d in D[1:]})
expect(h.n_checks == months, f"倍率を戻すのは、最初の買いと、月が変わった最初の営業日だけ({h.n_checks}回 / {months}か月)")

# 5) 開始は、売買の対象になった最初の日の終値で判断し、翌営業日の始値で買う
el = {"^GSPC": {d: (i >= 10) for i, d in enumerate(D)}}
h = H.Hold(data([1000.0] * 120), ("^GSPC",), 2, "毎日", D[0], D[-1], el)
h.run()
expect(h.started == D[10] and h.curve[0][0] == D[10], "売買の対象になった日に開始を決める")

# 6) 4指数の等分(日本と米国): 最初の買いで両方の市場に建てる。日本225は円、米国はドル換算(3指数で確認)
extra = {"^N225": S.Series(D, [20000.0] * 120, [20000.0] * 120, [20000.0] * 120, [20000.0] * 120),
         "^DJI": S.Series(D, [10000.0] * 120, [10000.0] * 120, [10000.0] * 120, [10000.0] * 120),
         "1321.T": S.Series(D, [2000.0] * 120, [2000.0] * 120, [2000.0] * 120, [2000.0] * 120),
         "DIA": S.Series(D, [100.0] * 120, [100.0] * 120, [100.0] * 120, [100.0] * 120)}
h = H.Hold(data([1000.0] * 120, extra=extra), ("^N225", "^DJI", "^GSPC"), 3, "毎日", D[0], D[1], ALL)
h.run()
expect(abs(h.qty["^N225"] - 1.0) < 1e-9 and abs(h.qty["^DJI"] - 1.9) < 1e-9 and abs(h.qty["^GSPC"] - 1.9) < 1e-9,
       f"等分: 日本225 {h.qty['^N225']}枚(20万円分)、米国30(日本225のスプレッドで資産がわずかに減り1.9枚) {h.qty['^DJI']}枚、米国S500 {h.qty['^GSPC']}枚")

# 7) 価格が上がれば、倍率に応じて資産が増える(2倍・毎日戻す、+10%)
p = [1000.0] * 60 + [1100.0] * 60
h = H.Hold(data(p), ("^GSPC",), 2, "毎日", D[0], D[-1], ALL)
r = h.run()
expect(1.18 < h.curve[-1][1] / 200000 < 1.21, f"2倍で+10% → 資産 {h.curve[-1][1] / 200000:.3f}倍")

# 8) 全体を通した実行(模擬のDB): 6対象×3通り×9倍率。2016年以降の価格を変えても探索期間の結果は同じ。確認期間は選んだ1つだけ
import os  # noqa: E402
import tempfile  # noqa: E402

import numpy as np  # noqa: E402

import fetch_prices as FP  # noqa: E402


def make_db(path, mult):
    con = FP.open_db(path)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0), ("JPY", "1990-01-01", 0.5)])
    days = wdays("1997-01-01", 7800)
    g = np.random.default_rng(5)
    for sym in ("^N225", "^DJI", "^GSPC", "^NDX", "SOXX", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
        cl = 1000 * np.exp(np.cumsum(g.normal(0.0002, 0.01, len(days))))
        cl = np.where(np.array(days) > "2015-12-31", cl * mult, cl)
        op = cl * np.exp(g.normal(0, 0.003, len(days)))
        FP.save(con, sym, [(d, a, max(a, b) * 1.01, min(a, b) * 0.99, b, b, 1) for d, a, b in zip(days, op, cl)], [])
    con.close()


tmp = tempfile.mkdtemp()
res = []
for k, m in (("a", 1.0), ("b", 2.0)):
    pth = os.path.join(tmp, k, "p.sqlite")
    make_db(pth, m)
    res.append(H.run_all(pth, "explore"))
expect(len(res[0]) == 162, f"探索期間の組み合わせの数 {len(res[0])}(6対象×3通り×9倍率)")
strip = lambda rows: [{k: ("なし" if v != v else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(res[0]) == strip(res[1]), "2016年以降の価格を変えても、探索期間の結果は同じ")
best = H.pick(res[0])
conf = H.run_all(os.path.join(tmp, "a", "p.sqlite"), "confirm", only=(best["対象"], best["戻し方"], best["倍率"]))
expect(len(conf) == 1 and conf[0]["開始"] >= "2016-01-01", "確認期間は選んだ1つだけを、2016年から測る")
fin = H.run_all(os.path.join(tmp, "a", "p.sqlite"), "final", only=(best["対象"], best["戻し方"], best["倍率"]))
expect(len(fin) == 1 and fin[0]["開始"] >= "2026-01-01", "最終テストは選んだ1つだけを、2026年から測る")
expect(H.S.load_data(os.path.join(tmp, "a", "p.sqlite"), ["^DJI"]).s["^DJI"].dates[-1] <= "2025-12-31",
       "最終テスト以外の読み込みは2025年まで(2026年の値は使わない)")

print("自己テスト(持ち続ける方法): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
