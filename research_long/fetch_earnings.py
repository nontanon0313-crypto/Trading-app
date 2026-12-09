#!/usr/bin/env python3
"""米国株の決算発表の日付を、米国証券取引委員会(SEC)の公式の開示(EDGAR)から取得する(APIキー不要)。

  python fetch_earnings.py check    # Apple だけ取得して、件数と最初・最後の日付を表示する(DBへは書き込まない)
  python fetch_earnings.py run      # 米国株の全銘柄を取得して DB の earnings 表に保存する

決算の日付 = 様式8-Kのうち、項目2.02(Results of Operations and Financial Condition = 決算の発表)を含む届出の届出日(filingDate)。
項目2.02は2004年8月から使われているため、それより前の決算日はない。訂正の届出(8-K/A)は使わない。
SECは連絡先を求めるため、~/stock-research/.sec_contact(このフォルダの .sec_contact)に書いたメールアドレスを
User-Agent に入れる(gitには入れない)。SECの回数の制限(1秒10回)より遅く、0.2秒ずつ間を空ける。
外国企業(TSMCなど)は様式が違い(6-K)、決算の日付が取れないため、検証の対象から外す。
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.request

import fetch_prices as FP
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUB_URL = "https://data.sec.gov/submissions/{name}"
WAIT = 0.2


def contact():
    p = os.path.join(HERE, ".sec_contact")
    if not os.path.exists(p):
        raise SystemExit(".sec_contact がありません(メールアドレスを1行で保存してください)")
    c = open(p, encoding="utf-8").read().strip()
    if "@" not in c:
        raise SystemExit(".sec_contact にメールアドレスがありません")
    return c


def get_json(url, ua):
    err = None
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"TradingApp research {ua}",
                                                       "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa
            err = e
            time.sleep((2, 10, 30, 60)[i])
    raise RuntimeError(f"取得失敗 {url}: {err}")


def cik_map(tickers_json):
    """SECの一覧 {"0": {"cik_str": 320193, "ticker": "AAPL", ...}} → {ティッカー: CIK}"""
    return {v["ticker"].upper(): int(v["cik_str"]) for v in tickers_json.values()}


def sec_ticker(sym):
    """Yahoo のティッカー → SEC のティッカー(BRK-B はどちらも BRK-B)"""
    return sym.upper()


def earnings_from(block):
    """列ごとの配列(recent または追加のファイル)から、8-K で項目2.02を含む届出の届出日を返す。"""
    forms, dates, items = block.get("form", []), block.get("filingDate", []), block.get("items", [])
    out = []
    for f, d, it in zip(forms, dates, items):
        if f == "8-K" and "2.02" in [x.strip() for x in (it or "").split(",")]:
            out.append(d)
    return out


def fetch_symbol(cik, ua, getter=get_json):
    main = getter(SUB_URL.format(name=f"CIK{cik:010d}.json"), ua)
    dates = earnings_from(main.get("filings", {}).get("recent", {}))
    for f in main.get("filings", {}).get("files", []):
        time.sleep(WAIT)
        dates += earnings_from(getter(SUB_URL.format(name=f["name"]), ua))
    return sorted(set(dates))


def save(con, sym, dates):
    con.execute("CREATE TABLE IF NOT EXISTS earnings(symbol TEXT, date TEXT, PRIMARY KEY(symbol, date)) WITHOUT ROWID")
    with con:
        con.execute("DELETE FROM earnings WHERE symbol=?", (sym,))
        con.executemany("INSERT INTO earnings VALUES(?,?)", [(sym, d) for d in dates])


def cmd(a):
    ua = contact()
    cmap = cik_map(get_json(TICKERS_URL, ua))
    syms = ["AAPL"] if a.cmd == "check" else [s for s, _ in S.load_universe(("US",))]
    con = FP.open_db() if a.cmd == "run" else None
    ng = []
    for i, s in enumerate(syms, 1):
        cik = cmap.get(sec_ticker(s))
        if cik is None:
            print(f"[{i}/{len(syms)}] {s}: SECの一覧にありません(対象外)")
            if con:
                save(con, s, [])
            continue
        time.sleep(WAIT)
        try:
            ds = fetch_symbol(cik, ua)
        except Exception as e:  # noqa
            ng.append(s)
            print(f"[{i}/{len(syms)}] {s}: 失敗 {e}")
            continue
        if con:
            save(con, s, ds)
        print(f"[{i}/{len(syms)}] {s}: 決算 {len(ds)}件 {ds[0] if ds else '-'}〜{ds[-1] if ds else '-'}"
              + ("  最初の5件 " + " ".join(ds[:5]) if a.cmd == "check" else ""))
    print(f"完了 {dt.datetime.now():%H:%M} / 失敗 {len(ng)} {' '.join(ng)}")
    return 0 if not ng else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["check", "run"])
    return cmd(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
