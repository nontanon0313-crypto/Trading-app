#!/usr/bin/env python3
"""キャリー(金利差)とVIXの検証に使う、各通貨の短期金利とVIXを、FREDから取得する(2002〜2025年)。

  python fetch_rates.py run      # 取得してDBのmacro表に保存し、系列ごとの期間を表示

通貨ごとの短期金利(月次、年率%):
  USD: TB3MS(米3か月物国債の利回り)、IR3TIB01USM156N(OECDの3か月物インターバンク金利。他の通貨と種類をそろえる) / JPY: IR3TIB01JPM156N / EUR: IR3TIB01EZM156N /
  GBP: IR3TIB01GBM156N / AUD: IR3TIB01AUM156N (OECDの3か月物インターバンク金利)
VIX: VIXCLS(日次)
為替(日次、ニューヨーク正午の中値。FRBのH.10): DEXJPUS(円/ドル) / DEXUSEU(ドル/ユーロ) / DEXUSUK(ドル/ポンド) / DEXUSAL(ドル/豪ドル)
"""
import argparse
import sqlite3
import sys

import fetch_macro as FM

SERIES = {"USD": "TB3MS", "USD(銀行間)": "IR3TIB01USM156N", "JPY": "IR3TIB01JPM156N", "EUR": "IR3TIB01EZM156N",
          "GBP": "IR3TIB01GBM156N", "AUD": "IR3TIB01AUM156N", "VIX": "VIXCLS",
          "円/ドル": "DEXJPUS", "ドル/ユーロ": "DEXUSEU", "ドル/ポンド": "DEXUSUK", "ドル/豪ドル": "DEXUSAL"}
START, END = "2002-01-01", "2025-12-31"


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
    for cur, sid in SERIES.items():
        obs = fetch(sid)
        if not obs:
            ok = False
            print(f"NG {cur}({sid}): データなし")
            continue
        con.executemany("INSERT OR REPLACE INTO macro VALUES(?,?,?)", [(sid, d, v) for d, v in obs])
        print(f"OK {cur}({sid}): {len(obs)}件 {obs[0][0]}〜{obs[-1][0]} 最後の値={obs[-1][1]}")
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
