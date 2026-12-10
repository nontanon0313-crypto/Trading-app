#!/usr/bin/env python3
"""仮の自動売買(デモ): 「米国S500・3倍・高値から10%(GMOの証拠金の扱い)」を、実際のお金を使わずに、検証と同じ計算で日々売買したことにして記録する。

  python paper_long.py init --start 2026-12-09 --capital 200000   # 始める(開始日の終値で判断し、翌営業日の始値から売買)
  python paper_long.py run      # 最新のデータで計算し直し、記録を書き出す(notify_long.py の毎朝の実行から自動で呼ばれる)
  python paper_long.py show     # どこでどう売買したか・資産の推移を表示する

計算は hold_long.py の Hold(検証と同じもの)を、開始日から今日まで毎回最初から動かす。そのため、検証と同じ約定・コスト
(スプレッド・持ち越し費用)・維持率の判定(その日の安値)・月初の調整・予兆の規則で売買したことになる。
記録: data/paper_trades.csv(売買)、data/paper_equity.csv(毎日の終値での資産)。設定: data/paper_config.json
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

import numpy as np

import hold_dip as HD
import hold_long as H
import hold_risk as HR
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
CONFIG = os.path.join(HERE, "data", "paper_config.json")
TRADES = os.path.join(HERE, "data", "paper_trades.csv")
EQUITY = os.path.join(HERE, "data", "paper_equity.csv")
SYM = "^GSPC"
LEV = 3
POLICY = "毎月"
RULE = "高値から10%"
USE_DIP = False          # 押し目で5倍にするか(notify_long.py と同じ。dip_random.py の結果で止めた)
DIP_LEV = 5
DIP = (0.05, 60, 200)    # 押し目: 高値から5%・60営業日後に終わり・200日平均(notify_long.py と同じ)
JST = dt.timezone(dt.timedelta(hours=9))


def load_config():
    if not os.path.exists(CONFIG):
        return None
    return json.load(open(CONFIG, encoding="utf-8"))


def simulate(db, start, capital, today):
    data = S.load_data(db, [SYM, "SPY", "JPY=X"], end=today)
    elig = {SYM: {d: True for d in data.s[SYM].dates}}
    risk = HR.Risk(data, RULE, [], np.array([]))
    sw = HD.Swing(data, 1, DIP[0], DIP[1], DIP[2], floor=0.10)
    for d in data.s[SYM].dates:          # 押し目の判定は、開始日より前の履歴から動かしておく(通知と同じ)
        if d >= start:
            break
        sw(SYM, d, "US")
    h = H.Hold(data, (SYM,), LEV, POLICY, start, today, elig, capital=capital, risk=risk, gmo=True,
               boost=(lambda s, d, m: DIP_LEV - LEV if sw(s, d, m) else 0) if USE_DIP else None)
    r = h.run()
    return h, r


def write_files(h):
    os.makedirs(os.path.dirname(TRADES), exist_ok=True)
    with open(TRADES, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["日付", "銘柄", "売買", "数量", "数量(後)", "始値", "約定値", "理由"])
        w.writeheader()
        w.writerows(h.log)
    with open(EQUITY, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["日付", "資産(円)"])
        for d, v in h.curve:
            w.writerow([d, round(v)])


def run(db=DB_PATH, today=None):
    """計算し直して記録を書き出す。戻り値: (新しい売買の一覧, 最新の資産, 開始資金, 違反) または None(未設定)"""
    cfg = load_config()
    if not cfg:
        return None
    today = today or dt.datetime.now(JST).date().isoformat()
    h, r = simulate(db, cfg["開始"], cfg["資金"], today)
    write_files(h)
    seen = cfg.get("記録済みの売買", 0)
    new = h.log[seen:]
    cfg["記録済みの売買"] = len(h.log)
    json.dump(cfg, open(CONFIG, "w", encoding="utf-8"), ensure_ascii=False)
    eq = h.curve[-1][1] if h.curve else cfg["資金"]
    return new, eq, cfg["資金"], r["違反"], (h.curve[-1][0] if h.curve else None), h.qty[SYM]


def describe(t):
    return (f"{t['日付']} 米国S500 {t['売買']} {t['数量']:.1f}枚(始値 {t['始値']:,.2f}、約定 {t['約定値']:,.2f})"
            f" → 建玉 {t['数量(後)']:.1f}枚 / 理由: {t['理由']}")


def cmd_init(a):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    json.dump({"開始": a.start, "資金": a.capital, "記録済みの売買": 0}, open(CONFIG, "w", encoding="utf-8"),
              ensure_ascii=False)
    print(f"仮の自動売買を設定しました: 開始 {a.start}(この日の終値で判断し、翌営業日の始値から売買) / 資金 {a.capital:,.0f}円")
    return 0


def cmd_run(a):
    res = run(a.db)
    if res is None:
        print("未設定です(python paper_long.py init)")
        return 1
    new, eq, cap, viol, last, qty = res
    for t in new:
        print("新しい売買: " + describe(t))
    print(f"{last} 終値での資産 {eq:,.0f}円(開始から {100 * (eq / cap - 1):+.1f}%)/ 建玉 {qty:.1f}枚"
          + (f" / 違反 {viol}" if viol else ""))
    return 0


def cmd_show(a):
    cfg = load_config()
    if not cfg:
        print("未設定です(python paper_long.py init)")
        return 1
    h, r = simulate(a.db, cfg["開始"], cfg["資金"], dt.datetime.now(JST).date().isoformat())
    print(f"仮の自動売買: 開始 {cfg['開始']} / 資金 {cfg['資金']:,.0f}円 / 規則 米国S500・{LEV}倍・{RULE}・{POLICY}・"
          + (f"押し目で{DIP_LEV}倍・" if USE_DIP else "") + "GMOの証拠金の扱い")
    print("\n[売買]")
    for t in h.log:
        print("  " + describe(t))
    if not h.log:
        print("  まだありません")
    print("\n[毎日の終値での資産]")
    for d, v in h.curve:
        print(f"  {d} {v:,.0f}円({100 * (v / cfg['資金'] - 1):+.1f}%)")
    c = h.costs
    print(f"\nコストの合計: スプレッド {c['スプレッド']:,.0f}円 / 持ち越し(金利−配当分) {c['持ち越し']:,.0f}円"
          + (f"\n違反: {h.violation[0]}" if h.violation else ""))
    return 0


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    i = sp.add_parser("init")
    i.add_argument("--start", required=True)
    i.add_argument("--capital", type=float, default=200000)
    for n in ("run", "show"):
        sp.add_parser(n)
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    return {"init": cmd_init, "run": cmd_run, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
