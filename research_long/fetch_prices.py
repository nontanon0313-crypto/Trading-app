#!/usr/bin/env python3
"""Yahoo Financeの日足(四本値・調整後終値・出来高)と、配当・分割を取得してDBに保存する(1990〜2025年)。

  python fetch_prices.py check    # 2銘柄(^GSPC と 7203.T)の短い期間だけ取得し、形式を確認する(DBへは書き込まない)
  python fetch_prices.py run      # universe_base.csv と universe_jp.csv の全銘柄を取得(中断しても再実行で続きから)
  python fetch_prices.py run --force          # 取得済みの銘柄も取り直す
  python fetch_prices.py run --symbols AAPL,7203.T
  python fetch_prices.py final --symbols ^DJI,DIA,JPY=X   # 最終テスト用: 指定の銘柄だけ、今日までの全期間を取り直す

保存先: data/prices.sqlite
  bars(symbol, date, open, high, low, close, adjclose, volume)
    close は分割だけを調整した終値、adjclose は分割と配当を調整した終値(Yahooの値をそのまま保存)
  events(symbol, date, kind, value)   kind='div'(1株あたりの配当額) / 'split'(分割の倍率。1株→2株なら2.0)
  fetch_log(symbol, fetched_at, status, n, first, last)
2026年は最終テスト用のため、run では取得しない(END)。final は、検証で選んだ方法の最終テストのときだけ使う。
標準ライブラリのみ使用。
"""
import argparse
import csv
import datetime as dt
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
START = dt.date(1990, 1, 1)
END = dt.date(2025, 12, 31)   # 2026年は最終テスト用のため取得しない
URL = ("https://query1.finance.yahoo.com/v8/finance/chart/{s}?period1={a}&period2={b}"
       "&interval=1d&events=div%2Csplit&includeAdjustedClose=true")
UTC = dt.timezone.utc
WAIT = 1.0   # 銘柄ごとの間隔(秒)


def epoch(d):
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def url_for(sym, start=START, end=END):
    return URL.format(s=urllib.parse.quote(sym, safe=""), a=epoch(start), b=epoch(end + dt.timedelta(days=2)))


def http_get(u, tries=4):
    """429(回数制限)と5xxは待ち時間を延ばして再試行。404は銘柄なしとして None を返す。"""
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
            time.sleep((30, 60, 120, 240)[i] if e.code == 429 else (5, 15, 30, 60)[i])
        except Exception as e:  # noqa
            err = e
            time.sleep((5, 15, 30, 60)[i])
    raise RuntimeError(f"取得失敗 {u}: {err}")


def parse(raw, end=END, start=START):
    """Yahooの応答(JSON)を (日足の行, 配当・分割の行, 取引所の時差[秒]) に変換する。
    日付は取引所の現地日付(時刻 + 時差)。終値が空の行は除く。期間外の行も除く。"""
    j = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    ch = j.get("chart") or {}
    if ch.get("error"):
        raise ValueError(f"Yahooのエラー: {ch['error']}")
    res = (ch.get("result") or [None])[0]
    if not res:
        raise ValueError("結果が空です")
    off = int((res.get("meta") or {}).get("gmtoffset") or 0)
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    adj = ((res.get("indicators") or {}).get("adjclose") or [{}])[0].get("adjclose") or [None] * len(ts)
    cols = [q.get(k) or [None] * len(ts) for k in ("open", "high", "low", "close", "volume")]
    for c in cols + [adj]:
        if len(c) != len(ts):
            raise ValueError("配列の長さが時刻の数と一致しません")
    bars = {}
    for i, t in enumerate(ts):
        o, h, l, c, v = (cols[k][i] for k in range(5))
        if c is None:
            continue
        d = dt.datetime.fromtimestamp(t + off, UTC).date()
        if d < start or d > end:
            continue
        bars[d.isoformat()] = (o, h, l, c, adj[i], v)   # 同じ日付が重なった場合は後の行を使う
    ev = []
    e = res.get("events") or {}
    for x in (e.get("dividends") or {}).values():
        d = dt.datetime.fromtimestamp(int(x["date"]) + off, UTC).date()
        if start <= d <= end:
            ev.append((d.isoformat(), "div", float(x["amount"])))
    for x in (e.get("splits") or {}).values():
        d = dt.datetime.fromtimestamp(int(x["date"]) + off, UTC).date()
        if start <= d <= end and float(x["denominator"]):
            ev.append((d.isoformat(), "split", float(x["numerator"]) / float(x["denominator"])))
    rows = [(k,) + bars[k] for k in sorted(bars)]
    return rows, sorted(ev), off


def open_db(path=DB_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path, timeout=120)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS bars(symbol TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL,
      adjclose REAL, volume REAL, PRIMARY KEY(symbol, date)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS events(symbol TEXT, date TEXT, kind TEXT, value REAL,
      PRIMARY KEY(symbol, date, kind)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS fetch_log(symbol TEXT PRIMARY KEY, fetched_at TEXT, status TEXT,
      n INTEGER, first TEXT, last TEXT);
    """)
    return con


def save(con, sym, rows, ev, status="ok"):
    """銘柄ごとに全行を置き換える(Yahooは過去の調整後終値を配当のたびに更新するため)。"""
    with con:
        con.execute("DELETE FROM bars WHERE symbol=?", (sym,))
        con.execute("DELETE FROM events WHERE symbol=?", (sym,))
        con.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)", [(sym,) + r for r in rows])
        con.executemany("INSERT INTO events VALUES(?,?,?,?)", [(sym,) + e for e in ev])
        con.execute("INSERT OR REPLACE INTO fetch_log VALUES(?,?,?,?,?,?)",
                    (sym, dt.datetime.now().isoformat(timespec="seconds"), status, len(rows),
                     rows[0][0] if rows else None, rows[-1][0] if rows else None))


def load_symbols(files=("universe_base.csv", "universe_jp.csv")):
    out = []
    for f in files:
        p = os.path.join(HERE, f)
        if not os.path.exists(p):
            if f == "universe_jp.csv":
                print("[注意] universe_jp.csv がないため、日本の個別株は取得しません"
                      "(python build_universe.py run で作成後、もう一度 run)")
                continue
            raise SystemExit(f"{f} がありません")
        with open(p, encoding="utf-8") as fh:
            out += [r["symbol"] for r in csv.DictReader(fh)]
    if len(out) != len(set(out)):
        raise SystemExit("銘柄一覧に重複があります")
    return out


def cmd_check(_a):
    ok = True
    # 休場日: 米国 12/25・1/1 / 東証 12/31〜1/3
    for sym, a, b, hol in (("^GSPC", dt.date(2024, 12, 23), dt.date(2025, 1, 10), ("2024-12-25", "2025-01-01")),
                           ("7203.T", dt.date(2024, 12, 23), dt.date(2025, 1, 10),
                            ("2024-12-31", "2025-01-01", "2025-01-02", "2025-01-03"))):
        raw = http_get(url_for(sym, a, b))
        if raw is None:
            print(f"[NG] {sym}: 銘柄が見つかりません")
            ok = False
            continue
        rows, ev, off = parse(raw, end=b, start=a)
        print(f"[{sym}] 時差 {off / 3600:+.0f}時間 / {len(rows)}行 / 配当・分割 {len(ev)}件")
        for r in rows:
            print("  ", r[0], " ".join("-" if x is None else f"{x:.2f}" for x in r[1:]))
        dates = [r[0] for r in rows]
        if not rows or any(h in dates for h in hol):
            print("  [NG] 休場日が含まれているか、行がありません")
            ok = False
        time.sleep(WAIT)
    print("形式の確認: " + ("OK" if ok else "NG"))
    return 0 if ok else 1


def cmd_final(a):
    """最終テスト用。指定の銘柄だけ、1990年〜今日までを取り直す(2026年の行も保存する)。"""
    end = dt.date.today()
    ng = []
    con = open_db()
    for s in a.symbols.split(","):
        try:
            raw = http_get(url_for(s, START, end))
            rows, ev, _off = parse(raw, end=end) if raw else ([], [], 0)
            save(con, s, rows, ev, "ok" if rows else "empty")
            n26 = sum(1 for r in rows if r[0] >= "2026-01-01")
            print(f"{s}: {len(rows)}行 {rows[0][0] if rows else '-'}〜{rows[-1][0] if rows else '-'} (2026年 {n26}行)")
        except Exception as e:  # noqa
            ng.append(s)
            print(f"{s}: 失敗 {e}")
        time.sleep(WAIT)
    return 0 if not ng else 1


def cmd_run(a):
    syms = a.symbols.split(",") if a.symbols else load_symbols()
    con = open_db()
    done = {s for s, st in con.execute("SELECT symbol, status FROM fetch_log") if st in ("ok", "empty")}
    todo = [s for s in syms if a.force or s not in done]
    print(f"対象 {len(syms)}銘柄 / 取得 {len(todo)}銘柄(取得済み {len(syms) - len(todo)})")
    t0 = time.time()
    ng = []
    for i, s in enumerate(todo, 1):
        try:
            raw = http_get(url_for(s))
            if raw is None:
                save(con, s, [], [], "empty")
                print(f"[{i}/{len(todo)}] {s}: 見つかりません(404)")
            else:
                rows, ev, _off = parse(raw)
                save(con, s, rows, ev, "ok" if rows else "empty")
                print(f"[{i}/{len(todo)}] {s}: {len(rows)}行 {rows[0][0] if rows else '-'}〜"
                      f"{rows[-1][0] if rows else '-'} 配当・分割{len(ev)}件")
        except Exception as e:  # noqa
            ng.append(s)
            print(f"[{i}/{len(todo)}] {s}: 失敗 {e}")
        time.sleep(WAIT)
    print(f"完了 {time.time() - t0:.0f}秒 / 失敗 {len(ng)}銘柄 {' '.join(ng)}")
    print("失敗した銘柄は、もう一度 run を実行すると取り直します")
    return 0 if not ng else 1


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("check")
    r = sp.add_parser("run")
    r.add_argument("--force", action="store_true")
    r.add_argument("--symbols")
    f = sp.add_parser("final")
    f.add_argument("--symbols", required=True)
    a = p.parse_args()
    return {"check": cmd_check, "run": cmd_run, "final": cmd_final}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
