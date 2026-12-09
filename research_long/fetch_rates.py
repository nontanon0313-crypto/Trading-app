#!/usr/bin/env python3
"""持ち越し費用の計算に使う短期金利(月次、年率%)をFREDから取得してDBのmacro表に保存する。

  python fetch_rates.py run

  USD: TB3MS(米3か月物国債の利回り)
  JPY: IR3TIB01JPM156N(OECDの3か月物インターバンク金利)
  VIX: VIXCLS(恐怖指数の日々の終値。予兆の規則に使う。値はそのまま)
1990年〜最新まで取得する。2026年の値は「今のGMOの料率」との差を求めるためだけに使い(最新の月)、
検証(2025年まで)の計算には使わない。
FREDのAPIキーは ~/fx-research/.fred_key(FXの検証と共用)か、このフォルダの .fred_key から読む。
"""
import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import fetch_prices as FP

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.stlouisfed.org/fred/series/observations"
SERIES = {"USD": "TB3MS", "JPY": "IR3TIB01JPM156N", "VIX": "VIXCLS"}
KEY_PATHS = [os.path.join(HERE, ".fred_key"), os.path.expanduser("~/fx-research/.fred_key")]


def get_key():
    k = os.environ.get("FRED_API_KEY", "").strip()
    for p in KEY_PATHS:
        if not k and os.path.exists(p):
            k = open(p, encoding="utf-8").read().strip()
    if not k:
        raise SystemExit("FREDのAPIキーがありません(~/fx-research/.fred_key)")
    return k


def fetch(sid):
    q = urllib.parse.urlencode({"series_id": sid, "api_key": get_key(), "file_type": "json",
                                "observation_start": "1990-01-01"})
    err = None
    for i in range(4):
        try:
            req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                j = json.loads(r.read().decode("utf-8"))
            out = []
            for o in j.get("observations", []):
                try:
                    out.append((o["date"], float(o["value"])))
                except (ValueError, KeyError):
                    continue
            return out
        except Exception as e:  # noqa
            err = e
            time.sleep((5, 15, 30, 60)[i])
    raise RuntimeError(f"取得失敗 {sid}: {err}")


def cmd_run(_a):
    con = FP.open_db()
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    ok = True
    for cur, sid in SERIES.items():
        obs = fetch(sid)
        with con:
            con.execute("DELETE FROM macro WHERE series=?", (cur,))
            con.executemany("INSERT INTO macro VALUES(?,?,?)", [(cur, d, v) for d, v in obs])
        if obs:
            print(f"{cur}({sid}): {len(obs)}件 {obs[0][0]}〜{obs[-1][0]} 最新 {obs[-1][1]:.2f}")
        else:
            print(f"{cur}({sid}): 空です")
            ok = False
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["run"])
    return cmd_run(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
