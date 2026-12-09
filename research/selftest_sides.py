#!/usr/bin/env python3
"""trades.py --sides の自己テスト(模擬データ。本物のデータは使わない・変えない)。

  python selftest_sides.py

確かめること:
  1. --sides の「両方」の行が、--sides なしの結果と完全に一致する(全ての列)。
  2. 買い側のみ・売り側のみで、simulate が片側の向きの売買しか作らない。
  3. --old(2003〜2011年・2012〜2020年)が動き、2021〜2023年の候補を読んで判定する。
"""
import csv
import datetime as dt
import gzip
import os
import sqlite3
import sys
import tempfile

import numpy as np

import carry_trend as CT
import patterns as P
import research as R


def make_db(path, y0, y1):
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE h1(symbol TEXT,ts INTEGER,bo INTEGER,bh INTEGER,bl INTEGER,bc INTEGER,ao INTEGER,ah INTEGER,al INTEGER,"
        "ac INTEGER,v REAL,PRIMARY KEY(symbol,ts)) WITHOUT ROWID; CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT);"
        "CREATE TABLE events(kind TEXT, ts INTEGER); CREATE TABLE macro(series TEXT,date TEXT,value REAL,PRIMARY KEY(series,date));")
    t0 = int(dt.datetime(y0, 1, 1, tzinfo=dt.timezone.utc).timestamp())
    t1 = int(dt.datetime(y1, 1, 1, tzinfo=dt.timezone.utc).timestamp())
    ts = np.arange(t0, t1, 3600)
    wd = ((ts // 86400) + 3) % 7
    hr = (ts // 3600) % 24
    ts = ts[~((wd == 5) | ((wd == 6) & (hr < 22)) | ((wd == 4) & (hr >= 22)))]
    import trades as TR
    for k, s in enumerate(TR.SYMS):
        r = np.random.default_rng(k)
        base, div = (100, 1000) if "JPY" in s else (1.2, 100000)
        mid = base * np.exp(np.cumsum(r.normal(0, 0.0015, len(ts))))
        o = np.r_[mid[0], mid[:-1]]
        c = mid
        h = np.maximum(o, c) * (1 + np.abs(r.normal(0, 0.0005, len(ts))))
        lo = np.minimum(o, c) * (1 - np.abs(r.normal(0, 0.0005, len(ts))))
        sp = base * 0.00005

        def q(x):
            return (x * div).round().astype(np.int64).tolist()
        con.execute("INSERT INTO meta VALUES(?,?)", (f"divisor_{s}", str(div)))
        con.executemany("INSERT INTO h1 VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        zip([s] * len(ts), ts.tolist(), q(o), q(h), q(lo), q(c), q(o + sp), q(h + sp), q(lo + sp), q(c + sp),
                            [1.0] * len(ts)))
    rows = []
    for y in range(y0, y1):
        for m in range(1, 13):
            rows.append(("雇用統計", int(dt.datetime(y, m, 6, 13, 30, tzinfo=dt.timezone.utc).timestamp())))
            rows.append(("CPI", int(dt.datetime(y, m, 15, 13, 30, tzinfo=dt.timezone.utc).timestamp())))
    con.executemany("INSERT INTO events VALUES(?,?)", rows)
    dd = [dt.date(y0 - 1, 1, 1) + dt.timedelta(days=i) for i in range((dt.date(y1 - 1, 12, 31) - dt.date(y0 - 1, 1, 1)).days + 1)]
    dd = [x for x in dd if x.weekday() < 5]
    r = np.random.default_rng(99)
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("VIXCLS", x.isoformat(), float(v)) for x, v in
                                                       zip(dd, 18 + 5 * np.sin(np.arange(len(dd)) / 30))])
    con.executemany("INSERT INTO macro VALUES(?,?,?)", [("DFII10", x.isoformat(), float(v)) for x, v in
                                                       zip(dd, 1 + np.cumsum(r.normal(0, 0.03, len(dd))))])
    ms = [(y, m) for y in range(y0 - 1, y1) for m in range(1, 13)]
    for j, (cur, sid) in enumerate(CT.RATE_SID.items()):
        val = 2 + j * 0.5 + np.cumsum(np.random.default_rng(j).normal(0, 0.1, len(ms)))
        con.executemany("INSERT INTO macro VALUES(?,?,?)", [(sid, f"{y}-{m:02d}-01", float(v)) for (y, m), v in zip(ms, val)])
    con.commit()
    con.close()


def read(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        rd = csv.reader(f)
        head = next(rd)
        return head, list(rd)


def run(args):
    import trades as TR
    sys.argv = ["trades.py", "run"] + args
    try:
        TR.main()
    except SystemExit as e:
        assert not e.code, f"trades.py {args} が失敗しました"


def main():
    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    R.OUT_DIR = os.path.join(tmp, "results")
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    print("模擬データを作っています(2009〜2025年、6銘柄)", flush=True)
    make_db(R.DB_PATH, 2009, 2026)
    run([])
    run(["--sides"])
    h0, r0 = read(os.path.join(R.OUT_DIR, "trades_h1.csv.gz"))
    h1, r1 = read(os.path.join(R.OUT_DIR, "trades_h1_sides.csv.gz"))
    k = h1.index("シグナル")
    both = [r[:k] + r[k + 1:] for r in r1 if r[k] == "両方"]
    check(f"列の並び: シグナルの列を除くと今までと同じ({len(h0)}列)", h1[:k] + h1[k + 1:] == h0)
    check(f"「両方」の行が --sides なしの結果と完全に一致する({len(r0)}行 / {len(both)}行)", sorted(both) == sorted(r0))
    n_side = {s: sum(1 for r in r1 if r[k] == s) for s in ("買い側のみ", "売り側のみ")}
    check(f"買い側のみ・売り側のみの行がある({n_side})", all(v > 0 for v in n_side.values()))
    # simulate が片側しか作らない
    import trades as TR
    con = sqlite3.connect(R.DB_PATH)
    m = R.load_1m(con, "USDJPY", R.epoch(2021, 1, 1), R.epoch(2024, 1, 1), table="h1")
    b = R.resample(m, 240)
    cx = P.Ctx(b, "USDJPY", 240)
    tm = TR.exec_view(b, 240, {60: R.resample(m, 60), 240: b}, np.array([], dtype=np.int64))
    ban, nxt = tm["ban"], TR.next_ok(tm["ban"])
    force = np.zeros(len(b["ts"]), bool)
    bad = cnt = 0
    for name, _, _, fn in P.SIGNALS:
        lg, sh = fn(cx)
        up, dn = cx.brk["実体"]
        for side, (l2, s2, want) in (("買い側のみ", (lg, np.zeros_like(sh), 1)), ("売り側のみ", (np.zeros_like(lg), sh, -1))):
            tr = TR.simulate(l2, s2, dn, up, ban, nxt, force, "A", len(b["ts"]))
            cnt += len(tr)
            bad += sum(1 for t in tr if t[0] != want)
    check(f"片側だけの売買になる(4時間足・{len(P.SIGNALS)}パターン・{cnt}回 / 違う向き{bad}回)", bad == 0 and cnt > 0)
    run(["--sides", "--old"])
    check("--old が動き、結果を保存する", os.path.exists(os.path.join(R.OUT_DIR, "trades_h1_sides_old.csv.gz")))
    print("結果: " + ("全て正常" if ok else "異常あり"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
