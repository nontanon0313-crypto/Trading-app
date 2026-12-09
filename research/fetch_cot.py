#!/usr/bin/env python3
"""CFTCの建玉明細(COT、従来形式・先物のみ)の年ごとの公開データから、円・ユーロ・ポンド・豪ドル先物の
投機筋(非商業)の持ち高を取得する(2003〜2025年)。

  python fetch_cot.py run      # DBの cot 表に保存し、通貨・年ごとの件数を表示(週1回で年52件前後)

取得元: https://www.cftc.gov/files/dea/history/deacot{年}.zip(中の annual.txt、カンマ区切り)
  使う列: 市場名 / 日付(火曜日の時点) / 建玉の合計 / 非商業の買い / 非商業の売り
  市場: シカゴ・マーカンタイル取引所の JAPANESE YEN / EURO FX / BRITISH POUND(古い名前 POUND STERLING) / AUSTRALIAN DOLLAR
       (「/」を含む組み合わせの先物と、小型(MINI)は除く)
"""
import argparse
import csv
import io
import sqlite3
import sys
import time
import urllib.request
import zipfile

import fetch_macro as FM

CCY = {"JPY": ("JAPANESE YEN",), "EUR": ("EURO FX",), "GBP": ("BRITISH POUND", "POUND STERLING"), "AUD": ("AUSTRALIAN DOLLAR",)}


def get(url):
    err = None
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception as e:
            err = e
            time.sleep(5 * (i + 1))
    raise SystemExit(f"取得失敗 {url}: {err}")


def col(header, *keys):
    for i, h in enumerate(header):
        hl = h.strip().lower()
        if all(k in hl for k in keys):
            return i
    raise SystemExit(f"列が見つかりません: {keys} / 列名の例: {header[:8]}")


def parse(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    name = [n for n in z.namelist() if n.lower().endswith(".txt")][0]
    rows = list(csv.reader(io.StringIO(z.read(name).decode("latin-1"))))
    h = rows[0]
    i_mk = col(h, "market and exchange")
    i_dt = col(h, "yyyy-mm-dd")
    i_oi = col(h, "open interest", "(all)")
    i_l = col(h, "noncommercial", "long", "(all)")
    i_s = col(h, "noncommercial", "short", "(all)")
    out = []
    for r in rows[1:]:
        if len(r) <= max(i_mk, i_dt, i_oi, i_l, i_s):
            continue
        mk = r[i_mk].strip().upper()
        if "CHICAGO MERCANTILE EXCHANGE" not in mk or "/" in mk or "MINI" in mk:
            if mk.startswith(("BRITISH POUND", "POUND STERLING")) and "/" not in mk and "MINI" not in mk:
                print(f"  (確認用) ポンドの市場名: {mk}", flush=True)
            continue
        for c, keys in CCY.items():
            if any(mk.startswith(k) for k in keys):
                try:
                    out.append((c, r[i_dt].strip(), float(r[i_oi]), float(r[i_l]), float(r[i_s])))
                except ValueError:
                    pass
    return out


def cmd_run(_a):
    con = sqlite3.connect(FM.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS cot(ccy TEXT, date TEXT, oi REAL, nc_long REAL, nc_short REAL, PRIMARY KEY(ccy, date))")
    for y in range(2003, 2026):
        rows = parse(get(f"https://www.cftc.gov/files/dea/history/deacot{y}.zip"))
        con.executemany("INSERT OR REPLACE INTO cot VALUES(?,?,?,?,?)", rows)
        con.commit()
        cnt = {c: sum(1 for r in rows if r[0] == c) for c in CCY}
        print(f"{y}年: " + " ".join(f"{c} {n}件" for c, n in cnt.items()), flush=True)
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
