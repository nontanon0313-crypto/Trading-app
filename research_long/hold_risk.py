#!/usr/bin/env python3
"""予兆で避けながら、指数CFDをレバレッジをかけて持ち続ける方法(hold_long.py に「予兆の規則」を加えたもの)。

  python hold_risk.py explore    # 探索期間(2000〜2015年)で 規則6 × 対象3 × 倍率1〜5 を測り、1つ選ぶ
  python hold_risk.py confirm    # 選んだ1つだけを確認期間(2016〜2025年)で測る
  python hold_risk.py final      # 選んだ1つだけを2026年で測る(先に2026年のデータを取得)
  python hold_risk.py pre        # 選んだ1つだけを1991〜1999年(探索期間より前の、まだ使っていない期間)で測る

定義(結果を見る前に固定。README.md の「予兆で避けながら持ち続ける方法」):
  - 対象: 米国30 / 米国S500 / 4つの指数の等分。倍率の戻し方は毎月初め(持ち続ける方法で選ばれた戻し方)
  - 予兆の規則(毎日の終値で銘柄ごとに判定。1つずつ測る):
      VIX20 / VIX25 / VIX30 : VIXの終値がその値以上(日本225は前日のVIX。日本の終値の時点では当日のVIXが出ていないため)
      高値から5% / 高値から10% : 指数の終値が、直近250営業日の最高の終値からその割合以上下げている
      200日平均より下        : 指数の終値が直近200営業日の終値の平均より下
  - 予兆が出たら翌営業日の始値でその銘柄を全て決済し、消えたら翌営業日の始値で決めた倍率に戻す
  - 倍率は予兆がない間 1〜5倍。維持率はその日の安値で判定し、1回でも割れたら不合格
  - 選び方: 探索期間で違反がなく、年率が最も高く、4.91%(予兆なしの 米国30・2倍・毎月)を上回る1つ
"""
import argparse
import csv
import json
import os
import sqlite3
import sys

import numpy as np

import hold_long as H
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
TARGETS = {"米国30": ("^DJI",), "米国S500": ("^GSPC",), "4指数の等分": ("^N225", "^DJI", "^GSPC", "^NDX")}
RULES = ("VIX20", "VIX25", "VIX30", "高値から5%", "高値から10%", "200日平均より下")
LEVERAGES = range(1, 6)
POLICY = "毎月"
HOLD_BAR = 4.91
OUT_CSV = os.path.join(HERE, "results", "hold_risk_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "hold_risk_selected.json")


def load_vix(db, end):
    con = sqlite3.connect(db)
    try:
        r = con.execute("SELECT date, value FROM macro WHERE series='VIX' AND date<=? ORDER BY date", (end,)).fetchall()
    except sqlite3.OperationalError:
        r = []
    con.close()
    return [x[0] for x in r], np.array([x[1] for x in r], dtype=float)


class Risk:
    """予兆の判定。rule は RULES のどれか。"""

    def __init__(self, data, rule, vix_dates, vix):
        self.d, self.rule = data, rule
        self.vd, self.vv = vix_dates, vix
        self.cache = {}

    def vix_at(self, d, strict):
        import bisect
        i = (bisect.bisect_left if strict else bisect.bisect_right)(self.vd, d) - 1
        return float(self.vv[i]) if i >= 0 else None

    def arrays(self, s):
        if s not in self.cache:
            c = self.d.s[s].c
            n = len(c)
            hi = np.array([c[max(0, i - 249):i + 1].max() for i in range(n)])
            cs = np.r_[0.0, np.cumsum(c)]
            ma = np.array([(cs[i + 1] - cs[i - 199]) / 200 if i >= 199 else np.nan for i in range(n)])
            self.cache[s] = (hi, ma)
        return self.cache[s]

    def __call__(self, s, d, market):
        if self.rule.startswith("VIX"):
            v = self.vix_at(d, strict=(market == "JP"))
            return v is not None and v >= float(self.rule[3:])
        ser = self.d.s[s]
        i = ser.idx[d]
        hi, ma = self.arrays(s)
        if self.rule.startswith("高値から"):
            x = float(self.rule[4:].rstrip("%")) / 100
            return ser.c[i] <= hi[i] * (1 - x)
        return not np.isnan(ma[i]) and ser.c[i] < ma[i]


def run_all(db, period, only=None):
    start, end = H.PERIODS[period]
    need = sorted({s for v in TARGETS.values() for s in v} | {"SPY", "QQQ", "DIA", "1321.T", "JPY=X"})
    data = S.load_data(db, need, end=end)
    con = sqlite3.connect(db)
    elig = H.eligibility(con, data, sorted({s for v in TARGETS.values() for s in v}), end)
    con.close()
    vd, vv = load_vix(db, end)
    rows = []
    for rule in RULES:
        risk = Risk(data, rule, vd, vv)
        for name, syms in TARGETS.items():
            if any(s not in data.s for s in syms):
                continue
            for lev in LEVERAGES:
                if only and (rule, name, lev) != only:
                    continue
                h = H.Hold(data, syms, lev, POLICY, start, end, elig, risk=risk)
                r = h.run()
                rows.append({"予兆の規則": rule, "対象": name, "倍率": lev, **r})
    return rows


def show(rows):
    for r in rows:
        y = "  違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
        print(f"{r['予兆の規則']:<12} {r['対象']:<8} {r['倍率']}倍 {y}  最大下落{r['最大下落%']:6.1f}%  "
              f"予兆で決済{r['予兆で決済']}回  開始{r['開始']}")


def pick(rows):
    ok = [r for r in rows if not r["違反"] and r["年率%"] == r["年率%"] and r["年率%"] > HOLD_BAR]
    return max(ok, key=lambda r: r["年率%"]) if ok else None


def cmd_explore(a):
    rows = run_all(a.db, "explore")
    show(rows)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    best = pick(rows)
    sel = {k: best[k] for k in ("予兆の規則", "対象", "倍率", "年率%", "最大下落%")} if best else None
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    print("\n選んだもの(違反なし・年率が最も高く4.91%超): " + (json.dumps(sel, ensure_ascii=False) if sel else "なし"))
    return 0


def cmd_check(a, period):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel:
        print("探索期間で選ばれたものがありません(先に explore)")
        return 1
    key = (sel["予兆の規則"], sel["対象"], int(sel["倍率"]))
    label = {"confirm": "確認期間", "final": "最終テスト(2026年)", "pre": "1991〜1999年(追加の確認)"}[period]
    print(f"{label}で測るもの: {key[0]} {key[1]} {key[2]}倍(探索の年率 {sel['年率%']:.2f}%)")
    rows = run_all(a.db, period, only=key)
    if not rows:
        print("データがありません")
        return 1
    show(rows)
    print(f"  最終資産 {rows[0]['最終資産']:,.0f}円(20万円から)")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm", "final", "pre"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    if a.cmd == "explore":
        return cmd_explore(a)
    return cmd_check(a, a.cmd)


if __name__ == "__main__":
    sys.exit(main())
