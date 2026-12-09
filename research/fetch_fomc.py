#!/usr/bin/env python3
"""FOMCの定例会合の政策発表日(会合の最終日)を、FRB公式の過去の会合ページから取得する(2003〜2020年)。
2021〜2025年は fetch_macro.py の FOMC_STATEMENTS(FRB公式の日程から作成済み)を使う。

  python fetch_fomc.py run      # DBの fomc 表に保存し、年ごとの件数を表示(定例会合は年8回)

取得元: https://www.federalreserve.gov/monetarypolicy/fomchistorical{年}.htm
  各会合の議事要旨(Minutes)へのリンクの日付(会合の最終日=政策発表日。例: fomcminutes20170201.htm、minutes/20030916.htm)を使う。
  見出しが「(unscheduled)」(臨時会合)または「Conference Call」(電話会議)の日付は、定例会合ではないため除く。
  2日以内に次の日付がある日付は、会合の初日の資料などとして除く(例: 2012年10月23日)。
  確認のため、見出し(「January 26-27 Meeting - 2010」など)から読んだ日付との違いも表示する。
"""
import argparse
import datetime as dt
import html
import re
import sqlite3
import sys
import time
import urllib.request

import fetch_macro as FM

MONTHS = {m: i for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"), start=1)}
PAT = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})"
                 r"(?:\s*-\s*(?:(January|February|March|April|May|June|July|August|September|October|November|December)\s+)?(\d{1,2}))?"
                 r"\s*Meeting\s*-\s*(\d{4})")


def get(url):
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:          # 一時的な失敗は少し待って再試行
            err = e
            time.sleep(3 * (i + 1))
    raise SystemExit(f"取得失敗 {url}: {err}")


UNSCHED = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})"
                     r"\s*(?:\(unscheduled\)\s*Meeting|Conference Call)")
DASHES = ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2212")


def clean(text):
    t = html.unescape(re.sub(r"<[^>]+>", " ", text))
    for ch in DASHES:
        t = t.replace(ch, "-")
    return re.sub(r"\s+", " ", t)


def parse_minutes(text, year):
    """議事要旨へのリンクの日付から、臨時会合・電話会議の日付を除いたもの"""
    ds = {f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in re.findall(r"(?:fomcminutes|minutes/)(\d{8})", text) if int(d[:4]) == year}
    t = clean(text)
    ex = {dt.date(year, MONTHS[m], int(d)).isoformat() for m, d in UNSCHED.findall(t)}
    out = sorted(ds - ex)
    # 2日以内に次の日付があれば、会合の初日などの別の資料の日付として除く(会合の最終日だけを残す)
    keep = [d for k, d in enumerate(out)
            if not (k + 1 < len(out) and (dt.date.fromisoformat(out[k + 1]) - dt.date.fromisoformat(d)).days <= 2)]
    return keep


def parse(text, year):
    t = clean(text)
    out = set()
    for m1, d1, m2, d2, y in PAT.findall(t):
        if int(y) != year:
            continue
        mon = MONTHS[m2 or m1]
        day = int(d2 or d1)
        out.add(dt.date(year, mon, day).isoformat())
    return sorted(out)


def cmd_run(_a):
    con = sqlite3.connect(FM.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS fomc(date TEXT PRIMARY KEY)")
    con.execute("DELETE FROM fomc")
    allv = []
    for y in range(2003, 2021):
        page = get(f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{y}.htm")
        ds = parse_minutes(page, y)
        hd = parse(page, y)
        diff = ""
        if set(ds) != set(hd):
            diff = f" (見出しとの違い: 議事要旨のみ {sorted(set(ds) - set(hd))} / 見出しのみ {sorted(set(hd) - set(ds))})"
        print(f"{y}年: {len(ds)}件 {' '.join(d[5:] for d in ds)}{diff}", flush=True)
        allv += ds
    allv += list(FM.FOMC_STATEMENTS)
    con.executemany("INSERT OR REPLACE INTO fomc VALUES(?)", [(d,) for d in allv])
    con.commit()
    print(f"合計 {len(allv)}件(2021〜2025年はfetch_macro.pyの{len(FM.FOMC_STATEMENTS)}件を含む)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
