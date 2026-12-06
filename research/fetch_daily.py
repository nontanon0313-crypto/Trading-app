#!/usr/bin/env python3
"""Dukascopyの日足(買値・売値)を、年ごとのファイルで取得してDBのd1表に保存する(2003〜2025年)。

  python fetch_daily.py check    # 形式の確認(1時間足から作った日足と一致するか)。DBへは書き込まない
  python fetch_daily.py run      # 全銘柄の2003〜2025年を取得(中断しても再実行で続きから)
"""
import argparse
import datetime as dt
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import fetch_dukascopy as FD
import fetch_hourly as FH

UTC = dt.timezone.utc
YEARS = range(2003, 2026)   # 2026年は最終テスト用のため取得しない


def year_url(sym, year, side):
    return f"{FD.BASE}/{sym}/{year}/{side}_candles_day_1.bi5"


def decode_year(raw, year):
    rows = FD.decode(raw)
    a = int(dt.datetime(year, 1, 1, tzinfo=UTC).timestamp())
    b = int(dt.datetime(year + 1, 1, 1, tzinfo=UTC).timestamp())
    last = -1
    for t, o, c, l, h, _v in rows:
        if not (0 <= t < b - a) or t % 86400 != 0 or t <= last:
            raise ValueError(f"{year}: 時刻が不正です(t={t})")
        if l > min(o, c) or h < max(o, c):
            raise ValueError(f"{year}: 高値/安値の整合性が取れません(t={t})")
        last = t
    return rows, a


def fetch_year(sym, year):
    """取引のない日(始値=高値=安値=終値で出来高0)は除く"""
    bid, a = decode_year(FH._get(year_url(sym, year, "BID"), timeout=180), year)
    ask, _ = decode_year(FH._get(year_url(sym, year, "ASK"), timeout=180), year)
    if not bid or not ask:
        return []
    am = {r[0]: r for r in ask}
    out = []
    for r in bid:
        x = am.get(r[0])
        if x and not FH.is_idle(r):
            out.append((a + r[0], r[1], r[4], r[3], r[2], x[1], x[4], x[3], x[2], float(r[5])))
    return out


def open_db():
    con = FD.open_db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS d1(
      symbol TEXT, ts INTEGER, bo INTEGER, bh INTEGER, bl INTEGER, bc INTEGER,
      ao INTEGER, ah INTEGER, al INTEGER, ac INTEGER, v REAL,
      PRIMARY KEY(symbol, ts)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS d1_years(symbol TEXT, y INTEGER, status TEXT, n INTEGER, PRIMARY KEY(symbol, y));
    """)
    return con


def cmd_check(_a):
    con = open_db()
    ok = True
    print("[形式] 2023年の日足を、全銘柄で取得し、1時間足から作った日足と照合します")
    names = ("買値始値", "買値高値", "買値安値", "買値終値", "売値始値", "売値高値", "売値安値", "売値終値")
    for sym in FD.RANGES:
        try:
            rows = fetch_year(sym, 2023)
            if not rows:
                raise ValueError("データが空です")
            div = int(con.execute("SELECT v FROM meta WHERE k=?", (f"divisor_{sym}",)).fetchone()[0])
            agg = {}
            for ts, bo, bh, bl, bc, ao, ah, al, ac in con.execute(
                    "SELECT ts,bo,bh,bl,bc,ao,ah,al,ac FROM h1 WHERE symbol=? AND ts>=? AND ts<? ORDER BY ts",
                    (sym, rows[0][0], rows[-1][0] + 86400)):
                k = ts - ts % 86400
                if k not in agg:
                    agg[k] = [bo, bh, bl, bc, ao, ah, al, ac]
                else:
                    x = agg[k]
                    x[1], x[2], x[3] = max(x[1], bh), min(x[2], bl), bc
                    x[5], x[6], x[7] = max(x[5], ah), min(x[6], al), ac
            d = {r[0]: r[1:9] for r in rows}
            common = sorted(set(d) & set(agg))
            if not common:
                raise ValueError("1時間足と共通する日がありません(日の区切りが違う可能性)")
            rates = [sum(1 for t in common if d[t][k] == agg[t][k]) / len(common) * 100 for k in range(8)]
            first = int(min(r[0] for r in rows))
            print(f"OK {sym}: 日足 {len(rows)}本 / 1時間足と共通 {len(common)}日 / 一致率% " +
                  " ".join(f"{n}{v:.0f}" for n, v in zip(names, rates)) + f" / 桁=1/{div}")
            if min(rates[1:4] + rates[5:8]) < 95:
                ok = False
                print("  NG: 高値・安値・終値の一致率が95%未満です(日の区切りが違う可能性)")
        except Exception as e:  # noqa
            ok = False
            print(f"NG {sym}: {e}")
    print("\n結果: 問題なし" if ok else "\n結果: 要確認")
    return 0 if ok else 1


def cmd_run(a):
    con = open_db()
    todo = []
    for sym in FD.RANGES:
        done = {r[0] for r in con.execute("SELECT y FROM d1_years WHERE symbol=?", (sym,))}
        todo += [(sym, y) for y in YEARS if y not in done]
    print(f"未取得 {len(todo)}年分(同時{a.workers}本)", flush=True)
    t0 = time.time()
    fail = 0

    def job(sym, y):
        try:
            return sym, y, fetch_year(sym, y), None
        except Exception as e:  # noqa
            return sym, y, None, str(e)
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(job, *t) for t in todo]
        for k, fu in enumerate(as_completed(futs), start=1):
            sym, y, rows, err = fu.result()
            if err:
                fail += 1
                print(f"  失敗 {sym} {y} ({k}/{len(todo)}): {err[-80:]}", flush=True)
                continue
            if rows:
                FD.get_divisor(con, sym, rows)
                con.executemany("INSERT OR REPLACE INTO d1 VALUES(?,?,?,?,?,?,?,?,?,?,?)", [(sym, *r) for r in rows])
            con.execute("INSERT OR REPLACE INTO d1_years VALUES(?,?,?,?)", (sym, y, "ok" if rows else "empty", len(rows)))
            con.commit()
            print(f"  成功 {sym} {y} {len(rows)}日 ({k}/{len(todo)}, {time.time() - t0:.0f}秒)", flush=True)
    for sym, n, a0, b0 in con.execute("SELECT symbol,COUNT(*),MIN(ts),MAX(ts) FROM d1 GROUP BY symbol"):
        f = lambda t: dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d")  # noqa
        print(f"{sym}: 日足 {n}本 {f(a0)}〜{f(b0)}")
    return 2 if fail else 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    sys.exit({"check": cmd_check, "run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
