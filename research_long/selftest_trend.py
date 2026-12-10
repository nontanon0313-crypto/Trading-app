#!/usr/bin/env python3
"""上位足と切り替わりの押し目買い(hold_trend.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_trend.py
"""
import datetime as dt
import os
import sys
import tempfile
import time

import numpy as np

import fetch_prices as FP
import hold_long as H
import hold_risk as R
import hold_trend as T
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


def seg(a, b, n):
    return list(np.linspace(a, b, n + 1)[1:])


# 上げ(250日) → 押し(170) → 高値200 → 186 → 戻り193 → 185 → 205 → 190 → 184.8(谷185の下抜け。高値205から10%未満)
c = np.array([100.0] + seg(100, 180, 250) + seg(180, 170, 5) + seg(170, 200, 60) + seg(200, 186, 7) + seg(186, 193, 4)
             + seg(193, 185, 4) + seg(185, 205, 10) + seg(205, 190, 8) + seg(190, 184.8, 3) + [184.8] * 5)
n = len(c)

# 1) 山・谷(ジグザグ)
pk, tr = T.zigzag(c, 0.03)
expect([(e, f, round(v, 1)) for e, f, v in pk][:4] == [(250, 253, 180.0), (315, 318, 200.0), (326, 329, 193.0), (340, 344, 205.0)],
       "山: 最高値から3%下げた日に確定(極値の位置・確定の位置・値)")
expect([(e, f, round(v, 1)) for e, f, v in tr][:3] == [(255, 266, 170.0), (322, 326, 186.0), (330, 333, 185.0)],
       "谷: 最安値から3%上げた日に確定")

# 2) 日足の判定
d = T.daily_arrays(c, 0.03)
on_ = lambda a: [i for i in range(n) if a[i]]  # noqa: E731
expect(on_(d["s2"])[:1] == [326] and not d["s2"][333], "S2 安値の切り上げ: 谷186(>170)の確定から。谷185(<186)の確定で消える")
expect(on_(d["s1"])[:1] == [335] and not d["s1"][344], "S1 戻り高値の上抜け: 下げの途中の山193(<200)を終値で上抜けた日から")
expect(d["s2x"][329] and d["s1x"][330], "逆: 山193(<200)の確定(S2の逆)、谷186の下抜け(S1の逆)")
expect(abs(d["dep"][335] - 0.075) < 1e-9 and abs(d["ret"][335] - 0.5) < 1e-9 and d["above_t"][335],
       "下げの大きさ: 山200(2つの山の高い方)から185まで7.5%、上げの波170→200の50%を戻した、谷170は割っていない")
expect(abs(d["ret"][318] - 0.2) < 1e-9, "フィボの割合は、確定した山と、その前の谷で計算")

# 3) 合図と決済
D = wdays("2005-01-03", n)
cfg = ("W1", 13, "S1", "5%", 0.03)
sig = T.signal_array(D, c, cfg)
expect(on_(sig)[:1] == [335], "S1・5%: 条件がそろった最初の日(335)から押し目")
x = next(i for i in range(336, n) if not sig[i])
expect(x == next(i for i in range(336, n) if c[i] < 185 <= c[i - 1]), f"決済: 谷185を終値で下抜けた日(S1の逆、{x})")
sig2 = T.signal_array(D, c, ("W1", 13, "S2", "なし", 0.03))
expect(on_(sig2)[:1] == [326] and not sig2[329], "S2: 谷の切り上げの確定の日から、山の切り下げの確定(329)で決済")
sigf = T.signal_array(D, c, ("W1", 13, "S1", "フィボ38.2%", 0.03))
sige = T.signal_array(D, c, ("W1", 13, "S1", "エリオット", 0.03))
sigx = T.signal_array(D, c, ("W1", 13, "S1", "3%", 0.03))
expect(sigf[335] and sige[335] and sigx[335], "フィボ38.2%(50%戻し)・エリオット(38.2〜61.8%で谷を割らない)・3%も335で合図")
c_deep = c.copy()
c_deep[330] = 168.0                                     # 谷170を割る下げ
sig_d = T.signal_array(D, c_deep, ("W1", 13, "S1", "エリオット", 0.03))
expect(not any(sig_d[330:345]), "エリオット: 波の始まりの谷(170)を割ったら押し目にしない")
c_ma = c.copy()
c_ma[300:] = c_ma[300:] * 0.70                          # 200日平均より下
expect(not any(T.signal_array(D, c_ma, cfg)[300:]), "200日平均より下では買わない")

# 4) 週足: その日の前の週までに終わった週だけで判定(その週の値を変えても変わらない)
w = T.weekly_arrays(D, c, 0.03)
c_w = c.copy()
last_week = dt.date.fromisoformat(D[-1]).isocalendar()[:2]
for i in range(n):
    if dt.date.fromisoformat(D[i]).isocalendar()[:2] == last_week:
        c_w[i] = 1.0
w2 = T.weekly_arrays(D, c_w, 0.03)
expect(all((w[k] == w2[k]).all() for k in w), "週足の判定は、その週の値を変えても変わらない(先の情報を使わない)")
expect(w[("W1", 13)][200] and not w[("W1", 13)][5], "週足の終値が13週平均より上(13週分たまるまでは判定しない)")

# 5) Hold への組み込み: 合図の翌営業日に全て決済して建て直し、決済の翌営業日に3倍へ戻す(GMOの扱い)
one = [100.0] * n
data = S.Data({"^GSPC": S.Series(D, c, c, c, c), "SPY": S.Series(D, one, one, one, one)}, S.Series(D, one, one, one, one),
              {"USD": [("1990-01-01", 0.0)]}, {"USD": 0.0})
ALL = {"^GSPC": {dd: True for dd in D}}
h = H.Hold(data, ("^GSPC",), 3, "毎月", D[0], D[-1], ALL, risk=R.Risk(data, "高値から10%", [], []), gmo=True,
           boost=T.Trend(data, "^GSPC", cfg, 2))
h.run()
up = [x for x in h.log if x["理由"].startswith("押し目で倍率を上げる")]
dn = [x for x in h.log if x["理由"] == "倍率を戻す"]
expect(up and up[0]["日付"] == D[336] and "建て直す" in up[0]["理由"], f"合図の翌営業日({D[336]})に全て決済して5倍で建て直す")
expect(dn and dn[-1]["日付"] == D[x + 1], "決済の合図の翌営業日に3倍へ戻す")

# 6) 全体の実行(模擬のDB)
tmp = tempfile.mkdtemp()


def make_db(path, mult):
    con = FP.open_db(path)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    days = wdays("1989-01-02", 9700)
    g = np.random.default_rng(4)
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1980-01-01", 3.0), ("JPY", "1980-01-01", 0.5)])
    for sym in ("^N225", "^DJI", "^GSPC", "^NDX", "SPY", "QQQ", "DIA", "1321.T", "JPY=X"):
        cl = (100 if sym == "JPY=X" else 1000) * np.exp(np.cumsum(g.normal(0.0004, 0.003 if sym == "JPY=X" else 0.01,
                                                                          len(days))))
        cl = np.where(np.array(days) > "2015-12-31", cl * mult, cl)
        op = cl * np.exp(g.normal(0, 0.003, len(days)))
        FP.save(con, sym, [(dd, a, max(a, b) * 1.005, min(a, b) * 0.995, b, b, 1) for dd, a, b in zip(days, op, cl)], [])
    con.close()


import hold_dip as P  # noqa: E402
res = []
t0 = time.time()
for k, m in (("a", 1.0), ("b", 2.0)):
    pth = os.path.join(tmp, k, "p.sqlite")
    make_db(pth, m)
    st, en, dat, el = P.setup(pth, "explore")
    res.append([{**g, **T.run_cfg(dat, el, st, en, T.cfg_of(g), g["上乗せ"])} for g in T.grid()])
print(f"  (探索1回の目安 {(time.time() - t0) / 2:.0f}秒)")
expect(len(res[0]) == 7 * 4 * 5 * 2 * 2, f"組み合わせの数 {len(res[0])}(上位足7 × 日足4 × 下げ5 × Z2 × 上乗せ2)")
strip = lambda rows: [{k: ("なし" if v != v else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(res[0]) == strip(res[1]), "2016年以降の価格を変えても、探索期間の結果は同じ")
expect(sum(r["倍率を上げた"] > 0 for r in res[0]) > 100, "多くの組み合わせで押し目の合図が出る")
fake = [{"違反": "", "年率%": 11.0}, {"違反": "x", "年率%": float("nan")}, {"違反": "", "年率%": 10.0}]
expect(T.pick(fake)["年率%"] == 11.0 and T.pick(fake[2:]) is None, "選び方: 違反なしで10.48%超の最高の1つ")
okr = [r for r in res[0] if not r["違反"]]
sel = max(okr, key=lambda r: r["年率%"])
rows = T.check_rows(os.path.join(tmp, "a", "p.sqlite"), "confirm", sel)
expect(len(rows) == 3 and all(r["開始"] >= "2016-01-01" for r in rows), "確認では 今の方法・採用中・選んだもの の3つを測る")
again = T.check_rows(os.path.join(tmp, "a", "p.sqlite"), "explore", sel)[2]
expect(abs(again["最終資産"] - sel["最終資産"]) < 1e-6, "選んだものを測り直すと探索と同じ結果")

print("自己テスト(上位足と切り替わりの押し目買い): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
