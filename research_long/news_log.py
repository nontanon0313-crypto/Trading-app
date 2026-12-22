#!/usr/bin/env python3
"""ニュースの見出しと、各セクターの値動きを、これから毎日記録していく(過去のニュースは無料で手に入らないため)。

  python news_log.py test            # 各配信を1回ずつ取得して、取れた件数・失敗を表示する(記録もする)
  python news_log.py run             # 全ての配信を1回取得する(その日の値動きの更新が済んでいなければ、それも行う)
  python news_log.py loop            # 1時間ごとに run を続ける(news_bot.sh から使う)
  python news_log.py status          # 記録の件数(配信ごと・日ごと)
  python news_log.py show 2026-12-20 # その日(日本時間)の見出しと、その日のセクターの動き
  python news_log.py find 利上げ      # 見出しに言葉を含むものと、その後のセクターの動き(反応の日と、後5営業日)

記録するもの(data/news.sqlite。株価の検証用のデータベースとは別):
  - 見出し・配信元・公開時刻(UTC)・取得時刻・リンクだけ(記事の本文や企業のIRの本体は保存しない)
  - セクターETF(米国11・日本17)と比べる相手(SPY・1306)の日足(終値・調整後終値)。毎日1回、直近3か月分で上書きする
反応の日(そのニュースを値動きに結びつける日):
  - 米国の配信: 公開が米国の取引時間の終わり(東部時間16:00)より前ならその日、後なら次の営業日
  - 日本の配信: 公開が東京の取引時間の終わり(15:30)より前ならその日、後なら次の営業日
  - 値は「セクター − 比べる相手」(米国は SPY、日本は 1306)の、反応の日(前日の終値 → その日の終値)と後5営業日
"""
import argparse
import datetime as dt
import email.utils
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

import sector_study as SS

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "data", "news.sqlite")
HEARTBEAT = os.path.join(HERE, "data", "news_bot.heartbeat")   # 動いている印(1分ごと。見張り役が見る)
JST = dt.timezone(dt.timedelta(hours=9))
# (名前, 地域, URL)。地域は反応の日を決めるのに使う
FEEDS = [
    ("NHK 経済", "JP", "https://www3.nhk.or.jp/rss/news/cat5.xml"),
    ("NHK 主要", "JP", "https://www3.nhk.or.jp/rss/news/cat0.xml"),
    ("NHK 国際", "JP", "https://www3.nhk.or.jp/rss/news/cat6.xml"),
    ("Yahoo!ニュース 経済", "JP", "https://news.yahoo.co.jp/rss/topics/business.xml"),
    ("Yahoo!ニュース 国際", "JP", "https://news.yahoo.co.jp/rss/topics/world.xml"),
    ("日銀 新着", "JP", "https://www.boj.or.jp/rss/whatsnew.xml"),
    ("適時開示(TDnet)", "JP", "https://webapi.yanoshin.jp/webapi/tdnet/list/recent.rss?limit=1000"),
    ("CNBC トップ", "US", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    ("CNBC 経済", "US", "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
    ("CNBC 金融", "US", "https://www.cnbc.com/id/10000664/device/rss/rss.html"),
    ("CNBC 世界", "US", "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    ("MarketWatch", "US", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("WSJ マーケット", "US", "https://feeds.a.dj.com/rss/RSSMarketsMain.xml"),
    ("WSJ 経済", "US", "https://feeds.a.dj.com/rss/WSJcomUSBusiness.xml"),
    ("Investing.com", "US", "https://www.investing.com/rss/news.rss"),
    ("FRB 発表", "US", "https://www.federalreserve.gov/feeds/press_all.xml"),
]
PRICE_SYMS = list(SS.US) + list(SS.JP) + ["SPY", "1306.T"]
BENCH = {"US": "SPY", "JP": "1306.T"}


def open_db(path=None):
    os.makedirs(os.path.dirname(path or DB), exist_ok=True)
    con = sqlite3.connect(path or DB)
    con.execute("CREATE TABLE IF NOT EXISTS news(key TEXT PRIMARY KEY, feed TEXT, area TEXT, published TEXT, "
                "fetched TEXT, title TEXT, link TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS px(symbol TEXT, date TEXT, close REAL, adjclose REAL, "
                "PRIMARY KEY(symbol, date))")
    con.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    return con


def get(url, tries=2):
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:  # noqa
            err = e
            time.sleep(5)
    raise RuntimeError(str(err))


def to_utc(s):
    """RSS(RFC 822)・Atom(ISO 8601)の時刻を UTC の ISO 文字列に。読めなければ None"""
    if not s:
        return None
    s = s.strip()
    try:
        t = email.utils.parsedate_to_datetime(s)
    except Exception:  # noqa
        try:
            t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:  # noqa
            return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def parse_feed(raw):
    """RSS / RDF / Atom の見出し。[(見出し, リンク, 公開時刻(UTC) または None)]"""
    root = ET.fromstring(raw)
    out = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        title = link = pub = None
        for c in el:
            ct = c.tag.split("}")[-1]
            if ct == "title":
                title = (c.text or "").strip()
            elif ct == "link":
                link = (c.text or "").strip() or c.attrib.get("href")
            elif ct in ("pubDate", "date", "published", "updated", "issued") and pub is None:
                pub = to_utc(c.text)
        if title:
            out.append((title, link or "", pub))
    return out


def store(con, feed, area, items, now):
    n = 0
    with con:
        for title, link, pub in items:
            key = hashlib.sha1(f"{feed}|{link or title}".encode("utf-8")).hexdigest()
            cur = con.execute("INSERT OR IGNORE INTO news VALUES(?,?,?,?,?,?,?)",
                              (key, feed, area, pub or now, now, title, link))
            n += cur.rowcount
    return n


def fetch_news(con, feeds=FEEDS, getter=get, now=None):
    now = now or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    res = []
    for name, area, url in feeds:
        try:
            items = parse_feed(getter(url))
            res.append((name, len(items), store(con, name, area, items, now), ""))
        except Exception as e:  # noqa
            res.append((name, 0, 0, str(e)[:80]))
    return res


def update_prices(con, getter=get, syms=PRICE_SYMS):
    """セクターETFの日足(直近3か月)を上書きする"""
    ng = []
    for s in syms:
        try:
            raw = getter(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?range=3mo&interval=1d")
            j = json.loads(raw)["chart"]["result"][0]
            off = j["meta"].get("gmtoffset", 0)
            q = j["indicators"]["quote"][0]
            adj = (j["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q["close"]
            rows = [(s, dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date().isoformat(), c, a)
                    for t, c, a in zip(j["timestamp"], q["close"], adj) if c is not None and a is not None]
            with con:
                con.executemany("INSERT OR REPLACE INTO px VALUES(?,?,?,?)", rows)
        except Exception as e:  # noqa
            ng.append(f"{s}({str(e)[:40]})")
        time.sleep(1)
    return ng


def us_dst(t):
    """米国の夏時間か(3月の第2日曜 2:00 〜 11月の第1日曜 2:00、東部時間)"""
    y = t.year
    mar = dt.date(y, 3, 8 + (6 - dt.date(y, 3, 8).weekday()) % 7)
    nov = dt.date(y, 11, 1 + (6 - dt.date(y, 11, 1).weekday()) % 7)
    start = dt.datetime(mar.year, mar.month, mar.day, 7, tzinfo=dt.timezone.utc)    # 2:00 EST = 7:00 UTC
    end = dt.datetime(nov.year, nov.month, nov.day, 6, tzinfo=dt.timezone.utc)      # 2:00 EDT = 6:00 UTC
    return start <= t < end


def local_close_cut(pub_utc, area):
    """(現地の日付, 取引時間の終わりの後か)"""
    t = dt.datetime.fromisoformat(pub_utc)
    if area == "US":
        lt = t + dt.timedelta(hours=-4 if us_dst(t) else -5)
        return lt.date().isoformat(), (lt.hour, lt.minute) >= (16, 0)
    lt = t.astimezone(JST)
    return lt.date().isoformat(), (lt.hour, lt.minute) >= (15, 30)


def reaction_day(dates, pub_utc, area):
    """反応の日の位置(dates は営業日の昇順)。まだその日がなければ None"""
    import bisect
    d, after = local_close_cut(pub_utc, area)
    k = bisect.bisect_left(dates, d)
    if k < len(dates) and dates[k] == d and after:
        k += 1
    return k if k < len(dates) else None


def series(con, s):
    rows = con.execute("SELECT date, adjclose FROM px WHERE symbol=? ORDER BY date", (s,)).fetchall()
    return [d for d, _ in rows], {d: v for d, v in rows}


def moves(con, pub_utc, area, h=5):
    """各セクターの (反応の日の上乗せ, 後 h 日の上乗せ)。分からないものは None"""
    b = BENCH[area]
    bd, bv = series(con, b)
    k = reaction_day(bd, pub_utc, area)
    out = {}
    if k is None or k == 0:
        return None, out
    secs = SS.US if area == "US" else SS.JP
    for s, name in secs.items():
        _sd, sv = series(con, s)
        d0, dm = bd[k], bd[k - 1]
        if d0 not in sv or dm not in sv:
            continue
        r0 = (sv[d0] / sv[dm]) - (bv[d0] / bv[dm])
        r5 = None
        if k + h < len(bd) and bd[k + h] in sv:
            dh = bd[k + h]
            r5 = (sv[dh] / sv[d0]) - (bv[dh] / bv[d0])
        out[name] = (r0, r5)
    return bd[k], out


def cmd_run(con, verbose=False, getter=get):
    res = fetch_news(con, getter=getter)
    new = sum(r[2] for r in res)
    msg = [f"{dt.datetime.now(JST):%Y-%m-%d %H:%M} 見出し {new}件を追加"]
    if verbose:
        for name, n, m, e in res:
            msg.append(f"  {name:<18} {'失敗 ' + e if e else f'{n}件(新しく {m}件)'}")
    else:
        bad = [f"{name}({e})" for name, _n, _m, e in res if e]
        if bad:
            msg.append("  失敗: " + " / ".join(bad))
    today = dt.datetime.now(JST).date().isoformat()
    last = con.execute("SELECT v FROM meta WHERE k='prices'").fetchone()
    if verbose or ((last is None or last[0] != today) and dt.datetime.now(JST).hour >= 9):
        ng = update_prices(con, getter=getter)
        with con:
            con.execute("INSERT OR REPLACE INTO meta VALUES('prices', ?)", (today,))
        msg.append("  値動きを更新" + (f"(失敗 {' '.join(ng)})" if ng else ""))
    print("\n".join(msg), flush=True)
    return res


def cmd_status(con, path=DB):
    print("配信ごとの件数:")
    for f, n, a, b in con.execute("SELECT feed, COUNT(*), MIN(published), MAX(published) FROM news GROUP BY feed "
                                  "ORDER BY feed"):
        print(f"  {f:<18} {n:6d}件 {a[:10]}〜{b[:10]}")
    print("日ごとの件数(直近7日、日本時間):")
    rows = con.execute("SELECT published FROM news").fetchall()
    cnt = {}
    for (p,) in rows:
        d = dt.datetime.fromisoformat(p).astimezone(JST).date().isoformat()
        cnt[d] = cnt.get(d, 0) + 1
    for d in sorted(cnt)[-7:]:
        print(f"  {d} {cnt[d]}件")
    r = con.execute("SELECT COUNT(DISTINCT symbol), MIN(date), MAX(date) FROM px").fetchone()
    print(f"値動き: {r[0]}銘柄 {r[1]}〜{r[2]}")
    sz = os.path.getsize(path) if os.path.exists(path) else 0
    print(f"記録の大きさ: {sz / 1e6:.1f}MB")


def top(mv, i, n=3):
    items = [(k, v[i]) for k, v in mv.items() if v[i] is not None]
    items.sort(key=lambda x: -abs(x[1]))
    return " ".join(f"{k}{100 * v:+.1f}%" for k, v in items[:n])


def cmd_show(con, day):
    rows = con.execute("SELECT published, feed, area, title FROM news ORDER BY published").fetchall()
    sel = [r for r in rows if dt.datetime.fromisoformat(r[0]).astimezone(JST).date().isoformat() == day]
    print(f"{day}(日本時間)の見出し {len(sel)}件")
    for p, f, _a, t in sel:
        print(f"  {dt.datetime.fromisoformat(p).astimezone(JST):%H:%M} [{f}] {t}")
    for area, name in (("JP", "日本"), ("US", "米国")):
        d0, mv = moves(con, f"{day}T16:00:00+00:00" if area == "US" else f"{day}T03:00:00+00:00", area)   # 現地の昼
        if mv:
            print(f"{name}の反応の日 {d0}: 相手より動いた業種 {top(mv, 0, 5)}")


def cmd_find(con, word, limit=40):
    rows = con.execute("SELECT published, feed, area, title FROM news WHERE title LIKE ? ORDER BY published DESC",
                       (f"%{word}%",)).fetchall()
    print(f"「{word}」を含む見出し {len(rows)}件(新しい順に最大{limit}件)")
    agg = {}
    for p, f, a, t in rows[:limit]:
        d0, mv = moves(con, p, a)
        line = f"  {dt.datetime.fromisoformat(p).astimezone(JST):%Y-%m-%d %H:%M} [{f}] {t}"
        if mv:
            line += f"\n      反応の日 {d0}: {top(mv, 0)} / 後5日: {top(mv, 1) or '(まだ)'}"
            for k, v in mv.items():
                agg.setdefault((a, k), []).append(v)
        print(line)
    if agg:
        print("業種ごとの平均(相手との差。反応の日 / 後5日、回数):")
        for (a, k), vs in sorted(agg.items(), key=lambda x: -abs(sum(v[0] for v in x[1]) / len(x[1]))):
            r5 = [v[1] for v in vs if v[1] is not None]
            print(f"  {a} {k:<12} {100 * sum(v[0] for v in vs) / len(vs):+5.2f}% / "
                  + (f"{100 * sum(r5) / len(r5):+5.2f}%" if r5 else "  —  ") + f"({len(vs)}回)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["test", "run", "loop", "status", "show", "find"])
    p.add_argument("arg", nargs="?")
    p.add_argument("--db", default=DB)
    a = p.parse_args()
    con = open_db(a.db)
    if a.cmd == "test":
        cmd_run(con, verbose=True)
    elif a.cmd == "run":
        cmd_run(con)
    elif a.cmd == "loop":
        last = None
        while True:              # 1分ごとに動いている印を書き、前回の取得から1時間たったら取得する
            now = time.time()
            with open(HEARTBEAT, "w") as fh:
                fh.write(dt.datetime.now(JST).isoformat(timespec="seconds"))
            if last is None or now - last >= 3600:
                last = now
                try:
                    cmd_run(con)
                except Exception as e:  # noqa
                    print(f"{dt.datetime.now(JST):%Y-%m-%d %H:%M} 失敗 {e}", flush=True)
            time.sleep(60)
    elif a.cmd == "status":
        cmd_status(con, a.db)
    elif a.cmd == "show":
        cmd_show(con, a.arg or dt.datetime.now(JST).date().isoformat())
    elif a.cmd == "find":
        if not a.arg:
            print("調べる言葉を指定してください(例: python news_log.py find 利上げ)")
            return 1
        cmd_find(con, a.arg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
