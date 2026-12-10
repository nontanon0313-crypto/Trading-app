#!/usr/bin/env python3
"""予兆が出たら決済する代わりに、売りに反転する方法(hold_risk.py の「決済」を「売り」に変えたもの)。

  python hold_flip.py explore    # 探索期間(2000〜2015年)で 規則6 × 対象3 × 買いの倍率1〜5 × 売りの倍率1〜5 を測り、1つ選ぶ
  python hold_flip.py confirm    # 選んだ1つだけを確認期間(2016〜2025年)で測る
  python hold_flip.py pre        # 選んだ1つだけを1991〜1999年で測る
  python hold_flip.py final      # 選んだ1つだけを2026年で測る(2026年のデータは取得済みの ^GSPC・^DJI・SPY・DIA・JPY=X のみ)

定義(結果を見る前に固定。README.md の「予兆で売りに反転する方法」):
  - 対象・予兆の規則・倍率の戻し方(毎月初め)・維持率・コストは hold_risk.py と同じ
  - 予兆が出たら翌営業日の始値で、買いを全て決済し、決めた売りの倍率で売る(1回の売買)
  - 予兆が続く間は売りを持ち、毎月初めに売りの倍率に戻す。消えたら翌営業日の始値で買い戻し、買いの倍率で買う
  - 売りの評価は買値(中値 + スプレッドの半分)。維持率はその日の高値で判定し、1回でも割れたら不合格
  - 売りの持ち越し: 指数ETFの配当分を支払い、短期金利を受け取る(sim.py の指数CFDの売りと同じ)
  - 選び方: 探索期間で違反がなく、年率が最も高く、6.48%(今の方法 = 米国S500・3倍・高値から10%・決済 の探索期間の年率)を
    上回る1つ。上回るものがなければ「反転は採用しない」
"""
import argparse
import csv
import json
import os
import sqlite3
import sys

import hold_long as H
import hold_risk as R
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
LEVERAGES = range(1, 6)
FLIPS = range(1, 6)
BAR = 6.48
NOW = ("高値から10%", "米国S500", 3)        # 今の方法(比べるため、確認でも同じ期間で測る)
OUT_CSV = os.path.join(HERE, "results", "hold_flip_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "hold_flip_selected.json")


def run_all(db, period, only=None, now=False):
    """only: (規則, 対象, 買いの倍率, 売りの倍率)。now=True なら今の方法(決済だけ)も一緒に測る"""
    start, end = H.PERIODS[period]
    need = sorted({s for v in R.TARGETS.values() for s in v} | {"SPY", "QQQ", "DIA", "1321.T", "JPY=X"})
    data = S.load_data(db, need, end=end)
    con = sqlite3.connect(db)
    elig = H.eligibility(con, data, sorted({s for v in R.TARGETS.values() for s in v if s in data.s}), end)
    con.close()
    vd, vv = R.load_vix(db, end)
    rows = []
    for rule in R.RULES:
        risk = R.Risk(data, rule, vd, vv)
        for name, syms in R.TARGETS.items():
            if any(s not in data.s for s in syms):
                continue
            for lev in LEVERAGES:
                if now and (rule, name, lev) == NOW:
                    r = H.Hold(data, syms, lev, R.POLICY, start, end, elig, risk=risk).run()
                    rows.append({"予兆の規則": rule, "対象": name, "買いの倍率": lev, "売りの倍率": 0, **r})
                for fl in FLIPS:
                    if only and (rule, name, lev, fl) != only:
                        continue
                    r = H.Hold(data, syms, lev, R.POLICY, start, end, elig, risk=risk, flip=fl).run()
                    rows.append({"予兆の規則": rule, "対象": name, "買いの倍率": lev, "売りの倍率": fl, **r})
    return rows


def show(rows):
    for r in rows:
        y = "  違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
        kind = f"売り{r['売りの倍率']}倍" if r["売りの倍率"] else "決済(今の方法)"
        print(f"{r['予兆の規則']:<12} {r['対象']:<8} 買い{r['買いの倍率']}倍 {kind:<10} {y}  "
              f"最大下落{r['最大下落%']:6.1f}%  反転{r['予兆で決済']}回  開始{r['開始']}")


def pick(rows):
    ok = [r for r in rows if r["売りの倍率"] and not r["違反"] and r["年率%"] == r["年率%"] and r["年率%"] > BAR]
    return max(ok, key=lambda r: r["年率%"]) if ok else None


def cmd_explore(a):
    rows = run_all(a.db, "explore")
    ok = sorted([r for r in rows if not r["違反"]], key=lambda r: -r["年率%"])
    print(f"測った数 {len(rows)} / 違反なし {len(ok)}")
    print("違反なしの上位20:")
    show(ok[:20])
    for rule in R.RULES:      # 規則ごとの最良(違反なし)
        b = [r for r in ok if r["予兆の規則"] == rule]
        print(f"  {rule:<12} 違反なし{len(b):3d}件  最良 " +
              (f"{b[0]['対象']} 買い{b[0]['買いの倍率']}倍 売り{b[0]['売りの倍率']}倍 年率{b[0]['年率%']:.2f}%" if b else "なし"))
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    best = pick(rows)
    sel = {k: best[k] for k in ("予兆の規則", "対象", "買いの倍率", "売りの倍率", "年率%", "最大下落%")} if best else None
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    print(f"\n選んだもの(違反なし・年率が最も高く{BAR}%超): " + (json.dumps(sel, ensure_ascii=False) if sel else "なし(反転は採用しない)"))
    return 0


def cmd_check(a, period):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel:
        print("探索期間で選ばれたものがありません(反転は採用しない)")
        return 1
    key = (sel["予兆の規則"], sel["対象"], int(sel["買いの倍率"]), int(sel["売りの倍率"]))
    label = {"confirm": "確認期間", "final": "最終テスト(2026年)", "pre": "1991〜1999年(追加の確認)"}[period]
    print(f"{label}で測るもの: {key[0]} {key[1]} 買い{key[2]}倍 売り{key[3]}倍(探索の年率 {sel['年率%']:.2f}%)")
    rows = run_all(a.db, period, only=key, now=True)
    if not rows:
        print("データがありません")
        return 1
    show(rows)
    for r in rows:
        print(f"  {'反転' if r['売りの倍率'] else '今の方法'}: 最終資産 {r['最終資産']:,.0f}円(20万円から)")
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
