#!/usr/bin/env python3
"""模擬データによる自己テスト(通信なし・本番のDBは使わない)。

  python selftest.py
"""
import csv
import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile

import build_universe as BU
import check_data as CD
import fetch_prices as FP

HERE = os.path.dirname(os.path.abspath(__file__))
ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


def ts(y, m, d, h):
    return int(dt.datetime(y, m, d, h, tzinfo=dt.timezone.utc).timestamp())


def mock_chart(off, stamps, closes, adj=None, divs=(), splits=()):
    n = len(stamps)
    return json.dumps({"chart": {"error": None, "result": [{
        "meta": {"gmtoffset": off},
        "timestamp": stamps,
        "events": {
            "dividends": {str(t): {"amount": a, "date": t} for t, a in divs},
            "splits": {str(t): {"date": t, "numerator": nu, "denominator": de} for t, nu, de in splits}},
        "indicators": {
            "quote": [{"open": [None if c is None else c - 1 for c in closes],
                       "high": [None if c is None else c + 2 for c in closes],
                       "low": [None if c is None else c - 2 for c in closes],
                       "close": closes, "volume": [100] * n}],
            "adjclose": [{"adjclose": adj or closes}]}}]}})


# 1) 日本株: 取引所の時刻 9:00(日本時間)= 前日 0:00(UTC)。現地日付になること・空の行を除くこと
st = [ts(2025, 1, 6, 0), ts(2025, 1, 7, 0), ts(2025, 1, 8, 0)]
rows, ev, off = FP.parse(mock_chart(32400, st, [100.0, None, 110.0], divs=[(ts(2025, 1, 7, 0), 5.0)]))
expect(off == 32400, "時差(日本 +9時間)を読む")
expect([r[0] for r in rows] == ["2025-01-06", "2025-01-08"], "日本株の日付が現地の日付になり、終値が空の行を除く")
expect(ev == [("2025-01-07", "div", 5.0)], "配当を現地の日付で読む")

# 2) 米国: 9:30(ニューヨーク)= 14:30(UTC)、時差 -5時間。分割の倍率
st = [ts(2025, 6, 9, 14), ts(2025, 6, 10, 14)]
rows, ev, _ = FP.parse(mock_chart(-18000, st, [50.0, 51.0], splits=[(ts(2025, 6, 10, 14), 4, 1)]))
expect([r[0] for r in rows] == ["2025-06-09", "2025-06-10"], "米国株の日付が現地の日付になる")
expect(ev == [("2025-06-10", "split", 4.0)], "分割を倍率(1株→4株=4.0)で読む")

# 3) 2026年の行は保存しない(最終テスト用)
st = [ts(2025, 12, 30, 14), ts(2025, 12, 31, 14), ts(2026, 1, 2, 14)]
rows, _, _ = FP.parse(mock_chart(-18000, st, [1.0, 2.0, 3.0]))
expect([r[0] for r in rows] == ["2025-12-30", "2025-12-31"], "2026年の行を除く")

# 4) Yahooのエラー応答・配列の長さの不一致は止める
for bad, name in ((json.dumps({"chart": {"error": {"code": "Not Found"}, "result": None}}), "エラー応答"),
                  (mock_chart(0, [ts(2025, 1, 6, 0)], [1.0, 2.0]), "長さの不一致")):
    try:
        FP.parse(bad)
        expect(False, f"{name}で止まる")
    except ValueError:
        expect(True, f"{name}で止まる")

# 5) DBへの保存: 取り直しで行が置き換わる(重複しない)
with tempfile.TemporaryDirectory() as tmp:
    db = os.path.join(tmp, "data", "t.sqlite")
    con = FP.open_db(db)
    r1 = [("2025-01-06", 1, 2, 0.5, 1.5, 1.4, 10)]
    r2 = r1 + [("2025-01-07", 1.5, 2.5, 1.0, 2.0, 1.9, 10)]
    FP.save(con, "X", r1, [("2025-01-06", "div", 0.1)])
    FP.save(con, "X", r2, [])
    n = con.execute("SELECT COUNT(*) FROM bars WHERE symbol='X'").fetchone()[0]
    ne = con.execute("SELECT COUNT(*) FROM events WHERE symbol='X'").fetchone()[0]
    lg = con.execute("SELECT status, n, first, last FROM fetch_log WHERE symbol='X'").fetchone()
    expect(n == 2 and ne == 0, "取り直しで行が置き換わる")
    expect(lg == ("ok", 2, "2025-01-06", "2025-01-07"), "取得の記録(行数・期間)")
    con.close()

# 6) URL: ^ や = を符号化し、期間は1990-01-01〜2026-01-02(0時UTC)
u = FP.url_for("^GSPC")
expect("%5EGSPC" in u and f"period1={FP.epoch(dt.date(1990, 1, 1))}" in u
       and f"period2={FP.epoch(dt.date(2026, 1, 2))}" in u, "URLの銘柄の符号化と期間")
expect("JPY%3DX" in FP.url_for("JPY=X"), "JPY=X の符号化")

# 7) 日経225の一覧の読み取り(模擬のページ。年や他の数字が混ざっても表の行だけを読む)
codes = [f"{1000 + i * 37:04d}" for i in range(224)] + ["285A"]
cells = "".join(f'<tr><td class="c"><a href="#">{c}</a></td><td>銘柄{c}&amp;</td><td>社名(株)</td></tr>'
                for c in codes)
page = (f"<div>更新日付:2026.10.01</div><p>2026</p><table>{cells}"
        f'<tr><td class="c">{codes[0]}</td><td>重複</td></tr></table><footer>© 2026 Nikkei</footer>')
items, upd = BU.parse(page)
expect(len(items) == 225 and items[-1] == ("285A", "銘柄285A&"), "225銘柄を読み、英字入りのコード(285A)と記号も扱う")
expect(upd == "2026.10.01", "更新日付を読む")
items2, _ = BU.parse(page.replace(cells.split("</tr>")[5] + "</tr>", ""))
expect(len(items2) == 224, "1行欠けると224になる(225でなければ書き出さない)")

# 7b) Wikipedia: 本文中の「TYO: コード」(リンクのタグ・&#160; を挟む形、英字入りコード)を読む
wiki = ("<p>Exchange TYO is ... 2026</p><ul>"
        + "".join(f'<li>会社{c} (<a href="/wiki/TSE">TYO</a>:&#160;<a class="external" href="x?c={c}">{c}</a>)</li>'
                  for c in codes)
        + '<li>重複 (TYO: 7203X)</li><li>dup (TYO: ' + codes[3] + ")</li></ul>")
w = BU.parse_wiki(wiki)
expect(len(w) == 225 and w[-1] == ("285A", ""), "Wikipediaの「TYO: コード」を225銘柄読む(5桁の誤読・重複なし)")

# 7c) 取得元の順: 日経が拒否(403)ならWikipedia。どちらも225でなければ止まる
import urllib.error as UE  # noqa: E402


def fake_fetch(pages):
    def f(url):
        v = pages[url]
        if isinstance(v, Exception):
            raise v
        return v
    return f


orig = BU.fetch_html
BU.fetch_html = fake_fetch({BU.URL_NIKKEI: UE.HTTPError(BU.URL_NIKKEI, 403, "Forbidden", None, None),
                            BU.URL_WIKI: wiki})
it, src = BU.get_items()
expect(it is not None and len(it) == 225 and src.startswith("Wikipedia"), "日経が拒否のときWikipediaを使う")
BU.fetch_html = fake_fetch({BU.URL_NIKKEI: page, BU.URL_WIKI: wiki})
it, src = BU.get_items()
expect(src.startswith("日経") and it[-1][1] == "銘柄285A&", "日経が使えるときは日経を使う(銘柄名つき)")
BU.fetch_html = fake_fetch({BU.URL_NIKKEI: UE.HTTPError(BU.URL_NIKKEI, 403, "Forbidden", None, None),
                            BU.URL_WIKI: wiki.replace(f">{codes[7]}<", "><")})
it, src = BU.get_items()
expect(it is None, "どちらも225銘柄でなければ止まる")
BU.fetch_html = orig

# 8) 点検: 高安の不整合・急変・空の値と、市場の取引日に対する欠けた日を数える(市場全体の休みは数えない)
rows = [("2025-01-06", 10, 11, 9, 10, 10), ("2025-01-07", 10, 9, 8, 10, 10),
        ("2025-01-08", 10, 16, 9, 15, 15), ("2025-01-10", 15, 16, 14, 15, 15), ("2025-01-14", 0, 16, 14, 15, 15)]
cal = ["2025-01-03", "2025-01-06", "2025-01-07", "2025-01-08", "2025-01-09", "2025-01-10", "2025-01-14", "2025-01-15"]
b = CD.inspect(rows, cal)
expect(b["高安の不整合"] == ["2025-01-07"] and b["急変"] == ["2025-01-08"]
       and b["欠けた日"] == ["2025-01-09"] and b["空・0の値"] == ["2025-01-14"], "点検の各項目(欠けた日は上場期間内のみ)")
b = CD.inspect(rows, cal, {"2025-01-08": 5.0, "2025-01-10": 0.5})
expect(b["配当の異常"] == ["2025-01-08(5/10)"], "配当の異常(前日の終値の20%超)を数える")
by = {"A": ["2025-01-06", "2025-01-07", "2025-01-08"], "B": ["2025-01-06", "2025-01-08"],
      "C": ["2025-01-06", "2025-01-08"], "D": ["2025-01-08"]}
c = CD.calendars(by, {k: "US" for k in by})["US"]
expect(c == ["2025-01-06", "2025-01-08"], "市場の取引日は、上場している銘柄の半数以上が取引した日")

# 9) 銘柄一覧(universe_base.csv)の整合性
with open(os.path.join(HERE, "universe_base.csv"), encoding="utf-8") as fh:
    rs = list(csv.DictReader(fh))
syms = [r["symbol"] for r in rs]
expect(len(syms) == len(set(syms)), f"銘柄の重複なし({len(syms)}行)")
us = [r for r in rs if r["market"] == "US"]
expect(len(us) == 79 and all(r["gmo"] == "株式CFD" and r["leverage"] == "5" and r["indices"] for r in us),
       f"米国個別株 {len(us)}銘柄(すべてGMOの株式CFD・5倍・指数の構成銘柄)")
expect({"^N225", "^DJI", "^GSPC", "^NDX", "SOXX", "SOXL", "JPY=X"} <= set(syms), "指数・ETF・円換算の銘柄がある")

print("自己テスト: " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
