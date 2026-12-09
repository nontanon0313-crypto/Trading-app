#!/usr/bin/env python3
"""パターンの一括検証(patterns_long.py)の自己テスト。模擬データのみ(通信なし・本番のDBは使わない)。

  python selftest_patterns.py
"""
import argparse
import csv
import datetime as dt
import math
import os
import sqlite3
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import patterns_long as PL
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


rng = np.random.default_rng(7)

# 1) 売買: FXの simulate_sig と同じ。最後に持っている建玉は None で返す
for k in range(20):
    n = 300
    lo, sh, xl, xs = (rng.random(n) < 0.05 for _ in range(4))
    okl, oks = rng.random(n) < 0.8, rng.random(n) < 0.8
    a = PL.P.simulate_sig(lo, sh, okl, oks, xl, xs, n)
    b = PL.simulate(lo, sh, okl, oks, xl, xs, n)
    if [t for t in b if t[2] is not None] != a or (b and b[-1][2] is None and b[-1][1] < (a[-1][2] if a else 0)):
        break
expect(k == 19, "売買の規則はFXの simulate_sig と同じ(決済済みの売買が一致し、最後の建玉を加える)")

# 2) 週足・月足: 月〜金で区切る/暦の月で区切る。始値=最初の日、終値=最後の日、高安=期間の最大・最小
D = wdays("2024-12-30", 30)
o = np.arange(30, dtype=float) + 100
h, l, c = o + 5, o - 5, o + 1
bars, fi, la = PL.resample(D, o, h, l, c, "W")
expect(D[fi[0]] == "2024-12-30" and D[la[0]] == "2025-01-03" and bars["bo"][0] == 100 and bars["bc"][0] == 105
       and bars["bh"][0] == 109 and bars["bl"][0] == 95, "週足(2024/12/30〜2025/1/3 は同じ週)")
bars, fi, la = PL.resample(D, o, h, l, c, "M")
expect(D[la[0]] == "2024-12-31" and D[fi[1]] == "2025-01-01" and len(fi) == 3, "月足(暦の月で区切る)")

# 3) 売買の対象の日: 上場から250営業日、急変(±40%)・欠け(市場の取引日20日以上)から250営業日
D = wdays("2000-01-03", 1200)
c = np.full(1200, 100.0)
c[600:] = 150.0                      # 600日目に+50%
cal = list(D)
e = PL.eligible_days(D, c, cal)
expect(not e[249] and e[250] and e[599] and not e[600] and not e[849] and e[850], "上場・急変から250営業日")
D2 = D[:300] + D[325:]               # 25日欠ける
e2 = PL.eligible_days(D2, np.full(len(D2), 100.0), cal)
expect(e2[299] and not e2[300] and e2[550], "欠け(25日)のあと250営業日は対象外")
D3 = D[:300] + D[315:]               # 15日の欠けは対象外にしない
e3 = PL.eligible_days(D3, np.full(len(D3), 100.0), cal)
expect(e3[300], "20日未満の欠けは対象外にしない")

# 4) 1回の売買の損益(株式CFD): 値動き + 配当(買い90%) − 金利(暦日) + スプレッド
D = wdays("2010-01-04", 60)
o = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 60)))
c = o * 1.001
divs = {D[10]: 1.0}
rf = lambda d: 0.03  # noqa: E731
bk = PL.Book("X", "cfd", D, o, c, divs, rf, 0.04, None, 0.005)
r, x, fin = bk.trade(+1, 5, 20)
days = (dt.date.fromisoformat(D[20]) - dt.date.fromisoformat(D[5])).days
want = math.log(o[20] / o[5]) + 0.9 * 1.0 / c[9] - (0.03 + 0.046 - 0.04) * days / 365 + math.log(0.9975 / 1.0025)
expect(abs(r - want) < 1e-12, "買いの損益(配当90%、金利 = 米金利 + 今の料率 − 今の金利、暦日)")
r, x, fin = bk.trade(-1, 5, 20)
want = -math.log(o[20] / o[5]) - 1.0 / c[9] - (0.020 + 0.04 - 0.03) * days / 365 + math.log(0.9975 / 1.0025)
expect(abs(r - want) < 1e-12, "売りの損益(配当−100%、金利 = 今の料率 + 今の金利 − 米金利)")
r, x, fin = bk.trade(+1, 5, None)
want = math.log(c[59] / o[5]) + 0.9 / c[9] - (0.036) * (dt.date.fromisoformat(D[59]) -
                                                    dt.date.fromisoformat(D[5])).days / 365 + math.log(0.9975 / 1.0025)
expect(fin and x == 59 and abs(r - want) < 1e-12, "最後に持っている建玉は最後の日の終値で決済")
r, x, fin = bk.trade(+1, 10, 20)
expect(abs(r - (math.log(o[20] / o[10]) - 0.036 * (dt.date.fromisoformat(D[20]) - dt.date.fromisoformat(D[10])).days
                / 365 + math.log(0.9975 / 1.0025))) < 1e-12, "権利落ち日の始値で入ると配当なし")

# 5) ランダムとの比較: 入れる日のどこから入っても良い場合の平均を、全ての入り方の総当たりと照合
blocks = [(3, 15), (25, 40)]
for side in (1, -1):
    for L in (1, 5, 17):
        brute = [bk.trade(side, j, j + L)[0] - bk.spr for a, b in blocks for j in range(a, b + 1) if j + L <= 59]
        m = bk.random_mean(side, L, blocks)
        expect(abs(m - np.mean(brute)) < 1e-12, f"ランダムの平均が総当たりと一致(向き{side:+d}、{L}日)")
expect(bk.random_mean(1, 59, blocks) is None, "入れる日がなければ比較しない")

# 6) 指数CFD: 指数ETFの配当分(前日の終値に対する割合)を受け取り、短期金利を支払う
ref = (D, np.full(60, 50.0), {D[10]: 0.5})
bi = PL.Book("^GSPC", "idx", D, o, c, {}, rf, 0.04, ref, 0.0)
r, _, _ = bi.trade(+1, 5, 20)
expect(abs(r - (math.log(o[20] / o[5]) + 0.5 / 50 - 0.03 * days / 365)) < 1e-12, "指数CFDの持ち越し(配当分 − 金利)")

# 7) 日本株(制度信用): 売りは期限の7日前を過ぎた最初の日に決済、買いの金利は期限の7日前まで
DJ = wdays("2010-01-04", 300)
oj = np.full(300, 1000.0)
bj = PL.Book("7203.T", "jp", DJ, oj, oj, {}, rf, 0.0, None, 0.0)
r, x, fin = bj.trade(-1, 0, 250)
dl = S.add_months(dt.date(2010, 1, 4), 6) - dt.timedelta(days=7)
expect(dt.date.fromisoformat(DJ[x]) >= dl and dt.date.fromisoformat(DJ[x - 1]) < dl and not fin, "売りは期限の前に決済")
r, x, fin = bj.trade(+1, 0, 250)
cap = (dt.date.fromisoformat(DJ[bj.jp_deadline_index(0)]) - dt.date(2010, 1, 4)).days
expect(abs(r - (-0.0275 * cap / 365)) < 1e-12, "買いの金利は現引き(期限の7日前)まで")

# 8) 全体を通した実行(模擬のDB): 結果が出る。2016年以降の価格を変えても結果は変わらない(未来の値を使わない)
tmp = tempfile.mkdtemp()


def make_db(path, future_mult):
    con = FP.open_db(path)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("USD", "1990-01-01", 3.0), ("JPY", "1990-01-01", 0.5)])
    days = wdays("1996-01-01", 5400)
    g = np.random.default_rng(11)
    for sym in ("AAPL", "MSFT", "^GSPC", "SPY", "7203.T", "JPY=X"):
        cl = 100 * np.exp(np.cumsum(g.normal(0.0003, 0.015, len(days))))
        cl = np.where(np.array(days) > "2015-12-31", cl * future_mult, cl)
        op = cl * np.exp(g.normal(0, 0.005, len(days)))
        rows = [(d, a, max(a, b) * 1.01, min(a, b) * 0.99, b, b, 1000) for d, a, b in zip(days, op, cl)]
        FP.save(con, sym, rows, [(days[i], "div", 0.5) for i in range(300, len(days), 250)])
    con.close()


make_db(os.path.join(tmp, "a", "p.sqlite"), 1.0)
make_db(os.path.join(tmp, "b", "p.sqlite"), 3.0)
here_res = os.path.join(PL.HERE, "results", "patterns_long_explore.csv")
saved = open(here_res, encoding="utf-8").read() if os.path.exists(here_res) else None
outs = []
for k in ("a", "b"):
    PL.cmd_explore(argparse.Namespace(symbols="AAPL,MSFT,^GSPC,7203.T", workers=1,
                                      db=os.path.join(tmp, k, "p.sqlite")))
    with open(here_res, encoding="utf-8") as fh:
        outs.append(list(csv.DictReader(fh)))
if saved is not None:
    open(here_res, "w", encoding="utf-8").write(saved)
else:
    os.remove(here_res)
groups = {r["グループ"] for r in outs[0]}
expect(len(outs[0]) > 1000 and groups == {"指数", "米国株", "日本株"}, f"全体の実行で結果が出る({len(outs[0])}行、3グループ)")
expect(outs[0] == outs[1], "2016年以降の価格を変えても、探索期間の結果は同じ")

# 9) シグナルを分けて測る(--sides): 両方の行は分けない場合と同じ。買い側のみの元の向きは買いだけ、逆向きは売りだけ
r_both = PL.measure_symbol(("AAPL", "US", "2000-01-01", "2015-12-31", None, {"USD": [("1990-01-01", 0.03)]},
                            {"USD": 0.03}, os.path.join(tmp, "a", "p.sqlite")))
r_side = PL.measure_symbol(("AAPL", "US", "2000-01-01", "2015-12-31", None, {"USD": [("1990-01-01", 0.03)]},
                            {"USD": 0.03}, os.path.join(tmp, "a", "p.sqlite"), ("両方", "買い側のみ", "売り側のみ")))
same = all(r_side[2].get(k) == v for k, v in r_both[2].items())
n_b = sum(1 for k in r_side[2] if k[5] == "買い側のみ")
n_s = sum(1 for k in r_side[2] if k[5] == "売り側のみ")
expect(same and n_b > 100 and n_s > 100, f"両方の結果は分けない場合と同じ。買い側のみ {n_b}・売り側のみ {n_s} の設定")
lo_only = PL.simulate(np.array([True, False, False, True, False] * 20), np.array([False, True, False, False, True] * 20),
                      np.ones(100, bool), np.zeros(100, bool), np.zeros(100, bool), np.zeros(100, bool), 100)
expect(all(t[0] == 1 for t in lo_only), "買い側のみでは、売りのシグナルで入らない")

print("自己テスト(パターンの一括検証): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
