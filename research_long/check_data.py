#!/usr/bin/env python3
"""取得した日足の点検。銘柄ごとの期間・行数と、データの誤りの疑いがある行を数える。

  python check_data.py            # 全銘柄の一覧と、問題のある銘柄の詳細
  python check_data.py --symbol AAPL

点検の内容:
  高安の不整合 : 高値 < max(始値,終値) または 安値 > min(始値,終値)(0.5%を超える差だけ数える)
  空・0の値   : 始値・高値・安値・終値・調整後終値のどれかが空か0以下
  急変       : 終値が前日から ±40% を超えて動いた日(分割の調整漏れなどの疑い)
  空白期間     : 前の行から10日を超えて日付が飛んでいる箇所(上場前・上場廃止ではなく途中の欠け)
"""
import argparse
import datetime as dt
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")


def inspect(rows):
    """rows: (日付, 始値, 高値, 安値, 終値, 調整後終値) の日付順。問題ごとの日付の一覧を返す。"""
    bad = {"高安の不整合": [], "空・0の値": [], "急変": [], "空白期間": []}
    prev_c, prev_d = None, None
    for d, o, h, l, c, ac in rows:
        if any(x is None or x <= 0 for x in (o, h, l, c, ac)):
            bad["空・0の値"].append(d)
        elif h < max(o, c) * 0.995 or l > min(o, c) * 1.005:
            bad["高安の不整合"].append(d)
        if c and prev_c and abs(c / prev_c - 1) > 0.40:
            bad["急変"].append(d)
        dd = dt.date.fromisoformat(d)
        if prev_d and (dd - prev_d).days > 10:
            bad["空白期間"].append(f"{prev_d}〜{d}")
        prev_c, prev_d = (c or prev_c), dd
    return bad


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--symbol")
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    con = sqlite3.connect(a.db)
    logs = con.execute("SELECT symbol, status, n, first, last FROM fetch_log ORDER BY symbol").fetchall()
    if a.symbol:
        logs = [x for x in logs if x[0] == a.symbol]
    print(f"{'銘柄':<9}{'状態':<6}{'行数':>6}  {'最初':<10}  {'最後':<10}  問題")
    n_bad = 0
    detail = []
    for sym, st, n, first, last in logs:
        rows = con.execute("SELECT date, open, high, low, close, adjclose FROM bars WHERE symbol=? ORDER BY date",
                           (sym,)).fetchall()
        bad = inspect(rows)
        msg = " ".join(f"{k}{len(v)}" for k, v in bad.items() if v)
        if msg:
            n_bad += 1
            detail.append((sym, bad))
        print(f"{sym:<9}{st:<6}{n or 0:>6}  {first or '-':<10}  {last or '-':<10}  {msg}")
    for sym, bad in detail:
        print(f"\n[{sym}]")
        for k, v in bad.items():
            if v:
                print(f"  {k}: {', '.join(v[:8])}{' ...' if len(v) > 8 else ''}")
    print(f"\n銘柄 {len(logs)} / 問題あり {n_bad}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
