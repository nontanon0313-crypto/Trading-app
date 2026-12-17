#!/usr/bin/env python3
"""利上げ・利下げの発表の前後の調査(rate_events.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_rate_events.py
"""
import datetime as dt
import io
import os
import sqlite3
import sys
import tempfile
from contextlib import redirect_stdout

import numpy as np

import fetch_prices as FP
import rate_events as RE
import sector_study as SS

ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


days = []
d = dt.date(1998, 1, 1)
while d <= dt.date(2025, 12, 31):
    if d.weekday() < 5:
        days.append(d.isoformat())
    d += dt.timedelta(days=1)
n = len(days)
g = np.random.default_rng(3)
spy = 100 * np.exp(np.cumsum(g.normal(0.0003, 0.01, n)))
idx = {x: i for i, x in enumerate(days)}


def k0(e):
    return RE.day0(days, e)


# 仕込む関係: 米国の利上げの発表の日に 金融が +2%、その後20日で さらに +3%(1日 0.15%)。日本の利上げの発表の日に 銀行が +3%
tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "p.sqlite")
con = FP.open_db(db)
for s in list(SS.US) + list(SS.JP) + ["SPY", "1306.T"]:
    ext = g.normal(0, 0.004, n)
    if s == "XLF":
        for e in RE.US_HIKE:
            k = k0(e)
            ext[k] += 0.02
            ext[k + 1:k + 21] += 0.0015
    if s == "1631.T":
        for e in RE.JP_HIKE:
            ext[k0(e)] += 0.03
    px = spy * np.exp(np.cumsum(ext)) if s not in ("SPY", "1306.T") else spy
    FP.save(con, s, [(x, v, v, v, v, v, 1) for x, v in zip(days, px)], [])
con.close()

# 1) 発表の日の位置: 休みなら次の営業日
expect(days[RE.day0(days, "2020-03-15")] == "2020-03-16", "日曜日の発表(2020-03-15)は、月曜日を発表の日とする")
expect(days[RE.day0(days, "2022-03-16")] == "2022-03-16" and RE.day0(days, "2030-01-01") is None, "平日はその日。範囲外は除く")
# 2) 窓の計算
S = np.array([100.0, 101, 103, 106, 110])
B = np.array([100.0, 100, 101, 101, 102])
expect(abs(RE.window_excess(S, B, 2, -1, 0) - (103 / 101 - 101 / 100)) < 1e-12 and np.isnan(RE.window_excess(S, B, 2, 0, 5)),
       "上乗せ = セクターの騰落 − 相手の騰落。データの外にかかる窓は測らない")
# 3) 仕込んだ関係を見つける
buf = io.StringIO()
with redirect_stdout(buf):
    res = RE.run(db)
out = buf.getvalue()
r = res[("米国 利上げ", "探索 2000〜15年", "XLF")]
expect(r["発表の日"]["残る"] and abs(r["発表の日"]["平均"] - 0.02) < 0.005 and r["発表の日"]["回数"] == 21,
       f"米国の利上げ(探索21回): 金融は発表の日に約+2%({100 * r['発表の日']['平均']:+.2f}%)")
expect(r["後20日"]["残る"] and r["後20日"]["平均"] > 0.02 and not r["前20日"]["残る"],
       f"発表の後20日も上回る({100 * r['後20日']['平均']:+.2f}%)。発表の前は関係なし")
expect(res[("米国 利上げ", "確認 2016〜25年", "XLF")]["発表の日"]["回数"] == 19, "確認期間の利上げは19回")
others = [res[k][w]["残る"] for k in res if k[0] == "米国 利下げ" for w, _a, _b in RE.WINDOWS if res[k][w]]
expect(np.mean(others) < 0.15, f"関係のない組み合わせで残る割合 {100 * np.mean(others):.0f}%(偶然なら約5%)")
j = res[("日本 利上げ", "全期間", "1631.T")]
expect(abs(j["発表の日"]["平均"] - 0.03) < 0.01 and j["発表の日"]["回数"] == 4 and j["後20日"]["回数"] == 3,
       "日本の利上げ: 銀行は発表の日に約+3%(4回。2025年12月の回は後20日が2025年中に終わらないため3回)")
expect("2024-03-19" in out and "回ごと" in out, "日本は回ごとの値も表示する")

print("自己テスト(利上げ・利下げの発表の前後): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
