#!/usr/bin/env python3
"""取得した日足の点検。銘柄ごとの期間・行数と、データの誤りの疑いがある行を数える。

  python check_data.py            # 問題の種類ごとの件数、問題のある銘柄の一覧と詳細
  python check_data.py --symbol AAPL
  python check_data.py --from 2000-01-01   # 検証に使う期間だけを点検する

点検の内容:
  高安の不整合 : 高値 < max(始値,終値) または 安値 > min(始値,終値)(0.5%を超える差だけ数える)
  空・0の値   : 始値・高値・安値・終値・調整後終値のどれかが空か0以下
  急変       : 終値が前日から ±40% を超えて動いた日(分割の調整漏れなどの疑い。実際の急騰・急落もある)
  配当の異常   : 1回の配当が前日の終値の20%を超える(分割の調整漏れなど。検証では使わない)
  欠けた日     : その銘柄の最初の日〜最後の日の間で、同じ市場の銘柄の半数以上が取引しているのに行がない日
               (連休など市場全体の休みは数えない)
"""
import argparse
import csv
import os
import sqlite3
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
KINDS = ("高安の不整合", "空・0の値", "急変", "欠けた日", "配当の異常")


def market_of(sym, mk):
    if mk == "FX":
        return "FX"
    return "JP" if sym.endswith(".T") or sym == "^N225" else "US"


def calendars(rows_by_sym, market):
    """市場ごとの取引日: 同じ市場の銘柄のうち、その日に取引がある銘柄が半数以上の日(その日に上場していた銘柄の数で割る)"""
    cal = {}
    for m in set(market.values()):
        syms = [s for s in rows_by_sym if market[s] == m and rows_by_sym[s]]
        cnt = Counter(d for s in syms for d in rows_by_sym[s])
        live = Counter()
        spans = [(rows_by_sym[s][0], rows_by_sym[s][-1]) for s in syms]
        for d in cnt:
            live[d] = sum(1 for a, b in spans if a <= d <= b)
        cal[m] = sorted(d for d, c in cnt.items() if c * 2 >= live[d])
    return cal


def inspect(rows, cal=None, divs=None):
    """rows: (日付, 始値, 高値, 安値, 終値, 調整後終値) の日付順。問題ごとの日付の一覧を返す。"""
    bad = {k: [] for k in KINDS}
    prev_c = None
    for d, o, h, l, c, ac in rows:
        if any(x is None or x <= 0 for x in (o, h, l, c, ac)):
            bad["空・0の値"].append(d)
        elif h < max(o, c) * 0.995 or l > min(o, c) * 1.005:
            bad["高安の不整合"].append(d)
        if c and prev_c and abs(c / prev_c - 1) > 0.40:
            bad["急変"].append(d)
        prev_c = c or prev_c
    if divs and rows:
        import sim as S
        _keep, bad_d = S.clean_divs([r[0] for r in rows], [r[4] for r in rows], divs)
        bad["配当の異常"] = [f"{d}({v:g}/{p if p is None else round(p, 2)})" for d, v, p in bad_d]
    if cal and rows:
        have = {r[0] for r in rows}
        bad["欠けた日"] = [d for d in cal if rows[0][0] <= d <= rows[-1][0] and d not in have]
    return bad


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--symbol")
    p.add_argument("--from", dest="start", default="0000")
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    mk = {}
    for f in ("universe_base.csv", "universe_jp.csv"):
        fp = os.path.join(HERE, f)
        if os.path.exists(fp):
            with open(fp, encoding="utf-8") as fh:
                mk.update({r["symbol"]: r["market"] for r in csv.DictReader(fh)})
    con = sqlite3.connect(a.db)
    logs = con.execute("SELECT symbol, status, n, first, last FROM fetch_log ORDER BY symbol").fetchall()
    rows = {s: con.execute("SELECT date, open, high, low, close, adjclose FROM bars WHERE symbol=? AND date>=? "
                           "ORDER BY date", (s, a.start)).fetchall() for s, *_ in logs}
    market = {s: market_of(s, mk.get(s, "")) for s in rows}
    cal = calendars({s: [r[0] for r in v] for s, v in rows.items() if market[s] != "FX"},
                    {s: m for s, m in market.items() if m != "FX"})
    if a.symbol:
        logs = [x for x in logs if x[0] == a.symbol]
    total = Counter()
    detail = []
    print(f"{'銘柄':<9}{'状態':<6}{'行数':>6}  {'最初':<10}  {'最後':<10}  問題")
    for sym, st, n, first, last in logs:
        divs = dict(con.execute("SELECT date, value FROM events WHERE symbol=? AND kind='div' AND date>=?",
                                (sym, a.start)).fetchall())
        bad = inspect(rows[sym], cal.get(market[sym]), divs)
        msg = " ".join(f"{k}{len(v)}" for k, v in bad.items() if v)
        for k, v in bad.items():
            if v:
                total[k] += 1
        if msg:
            detail.append((sym, bad))
        print(f"{sym:<9}{st:<6}{n or 0:>6}  {first or '-':<10}  {last or '-':<10}  {msg}")
    for sym, bad in detail:
        print(f"\n[{sym}]")
        for k, v in bad.items():
            if v:
                print(f"  {k}: {', '.join(v[:8])}{' ...' if len(v) > 8 else ''}")
    print(f"\n点検の期間: {a.start if a.start != '0000' else '全期間'}")
    print(f"銘柄 {len(logs)} / 問題あり {len(detail)} / 種類ごとの銘柄数: "
          + (" ".join(f"{k}{total[k]}" for k in KINDS) or "なし"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
