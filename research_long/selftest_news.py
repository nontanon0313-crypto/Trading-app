#!/usr/bin/env python3
"""ニュースの記録(news_log.py)の自己テスト。模擬の配信・値動きのみ(通信なし)。

  python selftest_news.py
"""
import datetime as dt
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout

import news_log as NL

ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>x</title>
<item><title>日銀が利上げを決定</title><link>https://ex.jp/a</link><pubDate>Fri, 19 Dec 2025 12:30:00 +0900</pubDate></item>
<item><title>引け後の発表</title><link>https://ex.jp/b</link><pubDate>Fri, 19 Dec 2025 16:00:00 +0900</pubDate></item>
<item><title>時刻なし</title><link>https://ex.jp/c</link></item>
</channel></rss>""".encode("utf-8")
ATOM = b"""<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>y</title>
<entry><title>Fed raises rates</title><link href="https://ex.com/f"/><updated>2025-12-10T19:00:00Z</updated></entry>
</feed>"""
RDF = b"""<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
xmlns:dc="http://purl.org/dc/elements/1.1/"><item><title>RDF item</title><link>https://ex.jp/r</link>
<dc:date>2025-12-18T09:00:00+09:00</dc:date></item></rdf:RDF>"""

# 1) 配信の読み取り
r = NL.parse_feed(RSS)
expect([x[0] for x in r] == ["日銀が利上げを決定", "引け後の発表", "時刻なし"] and r[0][2] == "2025-12-19T03:30:00+00:00"
       and r[2][2] is None, "RSS: 見出し・リンク・公開時刻(UTCに直す)。時刻がないものも残す")
a = NL.parse_feed(ATOM)
expect(a == [("Fed raises rates", "https://ex.com/f", "2025-12-10T19:00:00+00:00")], "Atom: リンクは href から")
expect(NL.parse_feed(RDF)[0][2] == "2025-12-18T00:00:00+00:00", "RDF(dc:date)も読める")

# 2) 記録: 同じものは2回入れない
tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "news.sqlite")
con = NL.open_db(db)
feeds = [("模擬 日本", "JP", "u1"), ("模擬 米国", "US", "u2"), ("壊れた配信", "US", "u3")]


def getter(u):
    if u == "u3":
        raise RuntimeError("接続できません")
    return {"u1": RSS, "u2": ATOM}[u]


res = NL.fetch_news(con, feeds, getter, now="2025-12-20T00:00:00+00:00")
res2 = NL.fetch_news(con, feeds, getter, now="2025-12-20T01:00:00+00:00")
expect([x[2] for x in res] == [3, 1, 0] and [x[2] for x in res2] == [0, 0, 0] and "接続できません" in res[2][3],
       "1回目は4件を記録、2回目は0件(重複なし)。失敗した配信は理由を返し、他は続ける")
expect(con.execute("SELECT published FROM news WHERE title='時刻なし'").fetchone()[0] == "2025-12-20T00:00:00+00:00",
       "公開時刻のないものは、取得した時刻で記録する")

# 3) 反応の日
dates = ["2025-12-18", "2025-12-19", "2025-12-22", "2025-12-23"]
expect(dates[NL.reaction_day(dates, "2025-12-19T03:30:00+00:00", "JP")] == "2025-12-19", "日本: 12:30の発表はその日")
expect(dates[NL.reaction_day(dates, "2025-12-19T07:00:00+00:00", "JP")] == "2025-12-22", "日本: 16:00(取引の後)の発表は次の営業日")
expect(dates[NL.reaction_day(dates, "2025-12-19T20:00:00+00:00", "US")] == "2025-12-19", "米国: 冬時間 15:00(東部)はその日")
expect(dates[NL.reaction_day(dates, "2025-12-19T21:30:00+00:00", "US")] == "2025-12-22", "米国: 冬時間 16:30(東部)は次の営業日")
expect(NL.us_dst(dt.datetime(2025, 7, 1, tzinfo=dt.timezone.utc)) and not NL.us_dst(dt.datetime(2025, 12, 1, tzinfo=dt.timezone.utc))
       and NL.us_dst(dt.datetime(2025, 3, 9, 7, tzinfo=dt.timezone.utc)) and not NL.us_dst(dt.datetime(2025, 3, 9, 6, 59, tzinfo=dt.timezone.utc)),
       "米国の夏時間(2025年は3月9日から)")
expect(dates[NL.reaction_day(dates, "2025-07-01T19:30:00+00:00", "US") or 0] and
       NL.local_close_cut("2025-07-01T19:30:00+00:00", "US") == ("2025-07-01", False) and
       NL.local_close_cut("2025-07-01T20:30:00+00:00", "US") == ("2025-07-01", True), "米国: 夏時間は UTC 20:00 が取引の終わり")
expect(NL.reaction_day(dates, "2025-12-23T08:00:00+00:00", "JP") is None, "反応の日がまだ来ていなければ測らない")

# 4) 値動き: 模擬のYahooの応答から記録し、反応の日と後5日の上乗せを出す
days = [f"2025-12-{d:02d}" for d in (15, 16, 17, 18, 19, 22, 23, 24, 25, 26, 29, 30)]
ts = [int(dt.datetime.fromisoformat(d + "T00:00:00+00:00").timestamp()) for d in days]


def ygetter(u):
    s = u.split("/chart/")[1].split("?")[0]
    base = [100.0 + i for i in range(len(days))]
    if s == "1631.T":
        base = [b * (1.03 if d >= "2025-12-19" else 1.0) for b, d in zip(base, days)]   # 発表の日に +3%
    return json.dumps({"chart": {"result": [{"meta": {"gmtoffset": 32400}, "timestamp": ts,
                                             "indicators": {"quote": [{"close": base}], "adjclose": [{"adjclose": base}]}}]}})


ng = NL.update_prices(con, getter=ygetter, syms=["1306.T", "1631.T", "1617.T"])
expect(ng == [] and con.execute("SELECT COUNT(*) FROM px").fetchone()[0] == 36, "値動きを記録(3銘柄 × 12日)")
d0, mv = NL.moves(con, "2025-12-19T03:30:00+00:00", "JP")
expect(d0 == "2025-12-19" and abs(mv["銀行"][0] - 0.03 * 104 / 103) < 1e-9 and abs(mv["食品"][0]) < 1e-12
       and mv["銀行"][1] is not None and abs(mv["銀行"][1]) < 1e-9,
       f"銀行は反応の日に相手より約+3%({100 * mv['銀行'][0]:+.2f}%)、その後5日は相手と同じ")
buf = io.StringIO()
with redirect_stdout(buf):
    NL.cmd_find(con, "利上げ")
out = buf.getvalue()
expect("1件" in out and "銀行+3.0%" in out and "JP 銀行" in out, "find: 見出しと、業種ごとの動き・平均を表示")
buf = io.StringIO()
with redirect_stdout(buf):
    NL.cmd_show(con, "2025-12-19")
expect("日銀が利上げを決定" in buf.getvalue() and "銀行+3.0%" in buf.getvalue(), "show: その日の見出しと業種の動き")

print("自己テスト(ニュースの記録): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
