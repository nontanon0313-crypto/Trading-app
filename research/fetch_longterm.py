#!/usr/bin/env python3
"""長い期間の合図(長期金利の差・実質金利の差・割安/割高)に使う月次データを、FREDから取得する(1995〜2025年)。

  python fetch_longterm.py run      # 取得してDBのmacro表に保存し、系列ごとの期間を表示

10年金利(OECD、月次、年率%): IRLTLT01USM156N / IRLTLT01JPM156N / IRLTLT01EZM156N / IRLTLT01GBM156N / IRLTLT01AUM156N
実効為替レート(BIS、広い範囲の貿易相手、月次、2020年=100):
  実質 RBUSBIS / RBJPBIS / RBXMBIS(ユーロ圏) / RBGBBIS / RBAUBIS
  名目 NBUSBIS / NBJPBIS / NBXMBIS / NBGBBIS / NBAUBIS
"""
import argparse
import sqlite3
import sys

import fetch_macro as FM

CCY = {"USD": "US", "JPY": "JP", "EUR": "EZ", "GBP": "GB", "AUD": "AU"}
BIS = {"USD": "US", "JPY": "JP", "EUR": "XM", "GBP": "GB", "AUD": "AU"}
SERIES = {}
for c, k in CCY.items():
    SERIES[f"{c} 10年金利"] = f"IRLTLT01{k}M156N"
for c, k in BIS.items():
    SERIES[f"{c} 実質実効"] = f"RB{k}BIS"
    SERIES[f"{c} 名目実効"] = f"NB{k}BIS"
START, END = "1995-01-01", "2025-12-31"


def fetch(sid):
    j = FM.api("series/observations", series_id=sid, observation_start=START, observation_end=END)
    out = []
    for o in j.get("observations", []):
        try:
            out.append((o["date"], float(o["value"])))
        except (ValueError, KeyError):
            continue
    return out


def cmd_run(_a):
    con = sqlite3.connect(FM.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    ok = True
    for name, sid in SERIES.items():
        try:
            obs = fetch(sid)
        except (Exception, SystemExit) as e:      # 系列がない場合など
            obs = []
            print(f"NG {name}({sid}): {e}")
        if not obs:
            ok = False
            print(f"NG {name}({sid}): データなし")
            continue
        con.executemany("INSERT OR REPLACE INTO macro VALUES(?,?,?)", [(sid, d, v) for d, v in obs])
        print(f"OK {name}({sid}): {len(obs)}件 {obs[0][0]}〜{obs[-1][0]} 最後の値={obs[-1][1]}")
    con.commit()
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
