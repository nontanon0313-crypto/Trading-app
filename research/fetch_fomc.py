#!/usr/bin/env python3
"""FOMCの定例会合の政策発表日(会合の最終日)を、FRB公式の過去の会合ページから取得する(2003〜2020年)。
2021〜2025年は fetch_macro.py の FOMC_STATEMENTS(FRB公式の日程から作成済み)を使う。

  python fetch_fomc.py run      # DBの fomc 表に保存し、年ごとの件数を表示(定例会合は年8回)

取得元: https://www.federalreserve.gov/monetarypolicy/fomchistorical{年}.htm
  見出し「January 26-27 Meeting - 2010」「April 30-May 1 Meeting - 2013」の最終日を発表日とする。
  「Conference Call」(臨時の電話会議)と「(unscheduled)」(臨時会合)は定例会合ではないため含めない。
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


def parse(text, year):
    t = html.unescape(re.sub(r"<[^>]+>", " ", text))
    t = t.replace("–", "-").replace("—", "-")
    t = re.sub(r"\s+", " ", t)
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
    allv = []
    for y in range(2003, 2021):
        ds = parse(get(f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{y}.htm"), y)
        print(f"{y}年: {len(ds)}件 {' '.join(d[5:] for d in ds)}", flush=True)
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
