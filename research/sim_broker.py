#!/usr/bin/env python3
"""模擬の証券会社(デモ口座の代わり)。OANDAのREST API(v20)と同じ受け答えをし、ボット(bot.py)は本番と同じ手順で注文を送る。

  python sim_broker.py check                  # Dukascopyの1時間ごとのファイル(ティック)の形式を確認する(1分足から作った値と一致するか)
  python sim_broker.py init --cash 300000     # 口座を作る(資金30万円)。ボット用の接続設定 .sim.json も作る。--reset で作り直す
  python sim_broker.py serve                  # 価格を取り込みながら、模擬の証券会社として待ち受ける(止めるまで動く)
  python sim_broker.py status                 # 口座・保有・取引・価格の取り込み状況

ボットの起動: python bot.py --conf .sim.json run (strategies.json の mode は live。注文はこの模擬の証券会社へ送られる)

決まり:
  - 価格: Dukascopy(研究と同じ取得先)の1時間足。2025年までは研究用の h1 表、2026年以降はこの模擬用の sim_h1 表(研究用の表とは別。
    研究のプログラムは sim_h1 を読まないため、最終テスト用の2026年のデータは研究に混ざらない)。
    取り込み: 終わった月は月のファイル、終わった日は日の1分足ファイル、それ以外は1時間ごとのティックのファイル。5分ごとに新しい分を取り込む(6時間以上遅れている組があるときは1分ごと)。
    市場が閉まっている時間(週末)は飛ばす。ティックのない時間は、6時間たってもなければ取引のない時間として飛ばす。
    Dukascopyのファイルは1時間ごとにまとまるため、価格は1〜2時間遅れる(全ての時間を取り込み終えた時刻まで=「取り込み済みの時刻」)。
  - 足: 取り込み済みの時刻までに終わった足だけを、確定した足として返す(4時間足・日足はニューヨーク市場の終了で区切る。研究と同じ)。
  - 現在値: 取り込み済みの最後の1時間足の終値(中値)に、OANDAプロコースの基準のスプレッドを付けた売値・買値。
    市場が閉まっている時間(米国東部時間の金曜17時〜日曜17時)と、価格が4時間以上遅れているときは、取引できない(tradeable=false)。
  - 注文: 成行。買いは買値、売りは売値で約定。1組につき差し引きの1つの建玉(決済を先に当てる。REDUCE_FIRST と同じ)。
    取引できないときは約定せず、取り消し(orderCancelTransaction)を返す。
  - 損益: 円の組はそのまま、ドルの組(EURUSD・GBPUSD)はその時のUSDJPYの中値で円に換算。時価評価額 = 残高 + 含み損益
    (買いは売値、売りは買値で評価)。
  - スワップ: ニューヨーク市場の終了ごとに、建玉 × 基準通貨の円換算 × 3か月金利の差(前月) × 日数 ÷ 365 を残高に足す
    (金曜は3日分。研究と同じ金利。実際のOANDAのスワップとは差がある)。
  - 記録は candles.sqlite の sim_acc・sim_pos・sim_tx 表。
"""
import argparse
import datetime as dt
import http.server
import json
import lzma
import os
import sqlite3
import struct
import sys
import threading
import time
import traceback
import urllib.parse

import numpy as np

import carry_trend as CT
import choose as C
import env
import fetch_dukascopy as FD
import fetch_hourly as FH
import oanda as O
import research as R

HERE = os.path.dirname(os.path.abspath(__file__))
SIM_CONF = os.path.join(HERE, ".sim.json")
SYMS = O.SYMS
SPREAD = O.BASE_SPREAD["pro"]
START = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp())   # sim_h1 に入れる最初の時刻
TICK = struct.Struct(">IIIff")          # ミリ秒, 買値(ask), 売値(bid), 出来高2つ
GET = FH._get                            # テストで差し替える
LAG_OK = 4 * 3600
REFRESH = 300
REFRESH_BEHIND = 60                       # 6時間以上遅れている組があるときは、1分ごとに続きを取り込む
TOKEN = "SIM"
ACCOUNT = "SIM-001"


# ---------- DB ----------
def open_db(path=None):
    con = sqlite3.connect(path or R.DB_PATH, timeout=120, check_same_thread=False)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS sim_h1(symbol TEXT, ts INTEGER, bo INTEGER, bh INTEGER, bl INTEGER, bc INTEGER,
        ao INTEGER, ah INTEGER, al INTEGER, ac INTEGER, PRIMARY KEY(symbol, ts)) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS sim_acc(k TEXT PRIMARY KEY, v REAL);
    CREATE TABLE IF NOT EXISTS sim_pos(symbol TEXT PRIMARY KEY, units INTEGER, avg REAL);
    CREATE TABLE IF NOT EXISTS sim_tx(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, kind TEXT, symbol TEXT,
        units INTEGER, price REAL, pl REAL, cid TEXT, balance REAL);
    """)
    return con


def acc_get(con, k, default=None):
    r = con.execute("SELECT v FROM sim_acc WHERE k=?", (k,)).fetchone()
    return r[0] if r else default


def acc_set(con, k, v):
    con.execute("INSERT OR REPLACE INTO sim_acc VALUES(?,?)", (k, v))


def divisor(con, sym):
    r = con.execute("SELECT v FROM meta WHERE k=?", (f"divisor_{sym}",)).fetchone()
    if not r:
        raise SystemExit(f"{sym}の桁の情報がありません(先に研究用のデータを取得してください)")
    return float(r[0])


# ---------- Dukascopy ----------
def tick_url(sym, t):
    d = dt.datetime.fromtimestamp(t, dt.timezone.utc)
    return f"{FD.BASE}/{sym}/{d.year}/{d.month - 1:02d}/{d.day:02d}/{d.hour:02d}h_ticks.bi5"


def decode_ticks(raw):
    if not raw:
        return []
    data = lzma.LZMADecompressor(format=lzma.FORMAT_AUTO).decompress(raw)
    if len(data) % TICK.size:
        raise ValueError(f"ティックのデータ長が{TICK.size}の倍数ではありません({len(data)})")
    out = [TICK.unpack_from(data, i) for i in range(0, len(data), TICK.size)]
    last = -1
    for ms, ask, bid, _a, _b in out:
        if not (0 <= ms < 3600000) or ms < last or ask < bid or bid <= 0:
            raise ValueError(f"ティックが不正です(ms={ms}, ask={ask}, bid={bid})")
        last = ms
    return out


def hour_from_ticks(ticks):
    """(bo,bh,bl,bc,ao,ah,al,ac)"""
    b = [x[2] for x in ticks]
    a = [x[1] for x in ticks]
    return (b[0], max(b), min(b), b[-1], a[0], max(a), min(a), a[-1])


def hours_from_minutes(rows, day0):
    """1分足(fetch_day の行)を1時間足に。値動き・出来高のない時間は除く(fetch_hourly と同じ基準)"""
    out, busy = {}, set()
    for t, bo, bh, bl, bc, ao, ah, al, ac, v in rows:
        k = day0 + t - t % 3600
        if bo != bh or bo != bl or bo != bc or v > 0:
            busy.add(k)
        if k not in out:
            out[k] = [bo, bh, bl, bc, ao, ah, al, ac]
        else:
            x = out[k]
            x[1], x[2], x[3] = max(x[1], bh), min(x[2], bl), bc
            x[5], x[6], x[7] = max(x[5], ah), min(x[6], al), ac
    return {k: tuple(v) for k, v in out.items() if k in busy}


def fetch_day_rows(sym, day):
    bid = FD.decode(GET(FD.url(sym, day, "BID")))
    ask = FD.decode(GET(FD.url(sym, day, "ASK")))
    if not bid or not ask:
        return None
    FD.validate(bid, f"{sym} {day} BID")
    FD.validate(ask, f"{sym} {day} ASK")
    a = {r[0]: r for r in ask}
    return [(r[0], r[1], r[4], r[3], r[2], x[1], x[4], x[3], x[2], float(r[5])) for r in bid if (x := a.get(r[0]))]


def fetch_month_rows(sym, y, m):
    bid = FH.decode_month(GET(FH.month_url(sym, y, m, "BID")), y, m)
    ask = FH.decode_month(GET(FH.month_url(sym, y, m, "ASK")), y, m)
    if not bid or not ask:
        return None
    base = FH.month_range(y, m)[0]
    a = {r[0]: r for r in ask}
    return {base + r[0]: (r[1], r[4], r[3], r[2], x[1], x[4], x[3], x[2]) for r in bid
            if (x := a.get(r[0])) and not FH.is_idle(r)}


def update_feed(con, sym, now, log=print):
    """取り込み済みの時刻(horizon)から、取り込める分を取り込む。戻り値: 新しい取り込み済みの時刻。
    1つ進むごとに書き込みを確定する(途中で通信に失敗しても、そこまでの分は残り、データベースを使ったままにしない)"""
    key = f"horizon_{sym}"
    h = int(acc_get(con, key, START))
    limit = int(now) // 3600 * 3600                       # 今の時間の始まり(この時間はまだ終わっていない)
    added = 0

    def step(rows, nh):
        nonlocal added, h
        if rows:
            con.executemany("INSERT OR REPLACE INTO sim_h1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                            [(sym, int(t)) + tuple(int(x) for x in v) for t, v in sorted(rows.items())])
            added += len(rows)
        h = nh
        acc_set(con, key, h)
        con.commit()

    try:
        while h < limit:
            d = dt.datetime.fromtimestamp(h, dt.timezone.utc)
            if d.day == 1 and d.hour == 0:
                m_end = FH.month_range(d.year, d.month)[1]
                if m_end <= now - 2 * 86400:
                    try:
                        rows = fetch_month_rows(sym, d.year, d.month)
                    except Exception as e:  # noqa
                        log(f"{sym}: {d.year}年{d.month}月のファイルを取得できないため、日ごとのファイルで取り込みます({e})")
                        rows = None
                    if rows:
                        step(rows, m_end)
                        continue
            if d.hour == 0:
                d_end = h + 86400
                if d_end <= now - 3 * 3600:
                    rows = fetch_day_rows(sym, d.date())
                    if rows is not None:
                        step(hours_from_minutes(rows, h), d_end)
                        continue
                    if d.weekday() == 5 or d_end <= now - 2 * 86400:
                        step(None, d_end)                     # 土曜・古い日でファイルがない: 取引なし
                        continue
            if not market_open(h + 1800):
                step(None, h + 3600)                          # 市場が閉まっている時間(週末)
                continue
            ticks = decode_ticks(GET(tick_url(sym, h)))
            if ticks:
                step({h: hour_from_ticks(ticks)}, h + 3600)
            elif h + 3600 <= now - 6 * 3600:
                step(None, h + 3600)                          # 6時間たってもない: 取引のない時間
            else:
                break                                         # まだ公開されていない
    except Exception:
        con.rollback()
        raise
    finally:
        if added:
            log(f"{sym}: {added}時間分を取り込み(取り込み済み {fmt(h)})")
    return h


def fmt(t):
    return f"{dt.datetime.fromtimestamp(int(t) + O.JST, dt.timezone.utc):%m/%d %H:%M}"


# ---------- 足・価格 ----------
class Feed:
    def __init__(self, con):
        self.con = con
        self.base = {}                 # 研究用の h1 表の部分(変わらないので読み込みは1回)
        self.cache = {}

    def hourly(self, sym):
        con = self.con
        div = divisor(con, sym)
        if sym not in self.base:
            rows = con.execute("SELECT ts,bo,bh,bl,bc,ao,ah,al,ac FROM h1 WHERE symbol=? AND ts>=? AND ts<? ORDER BY ts",
                               (sym, START - 900 * 86400, START)).fetchall()
            self.base[sym] = rows
        new = con.execute("SELECT ts,bo,bh,bl,bc,ao,ah,al,ac FROM sim_h1 WHERE symbol=? ORDER BY ts", (sym,)).fetchall()
        a = np.array(self.base[sym] + new, dtype=np.float64).reshape(-1, 9)
        m = {"ts": a[:, 0].astype(np.int64)}
        for j, n in enumerate(("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac"), start=1):
            m[n] = a[:, j] / div
        return m

    def horizon(self, sym):
        return int(acc_get(self.con, f"horizon_{sym}", START))

    def bars(self, sym, tf):
        hz = self.horizon(sym)
        k = (sym, tf)
        if k in self.cache and self.cache[k][0] == hz:
            return self.cache[k][1]
        m = self.hourly(sym)
        b = m if tf == 60 else R.resample(m, tf)
        dur = 86400 if tf == 1440 else tf * 60
        done = b["ts"] + dur <= hz                            # 取り込み済みの時刻までに終わった足
        out = {n: b[n][done] for n in ("ts", "bo", "bh", "bl", "bc", "ao", "ah", "al", "ac")}
        self.cache[k] = (hz, out)
        return out

    def mid(self, sym):
        r = self.con.execute("SELECT bc, ac FROM sim_h1 WHERE symbol=? ORDER BY ts DESC LIMIT 1", (sym,)).fetchone()
        if r is None:
            r = self.con.execute("SELECT bc, ac FROM h1 WHERE symbol=? ORDER BY ts DESC LIMIT 1", (sym,)).fetchone()
        return (r[0] + r[1]) / 2 / divisor(self.con, sym)

    def quote(self, sym, now):
        m = self.mid(sym)
        s = SPREAD[sym]
        nd = 3 if sym.endswith("JPY") else 5
        bid, ask = round(m - s / 2, nd), round(m + s / 2, nd)
        hz = self.horizon(sym)
        return {"bid": bid, "ask": ask, "time": hz, "tradeable": market_open(now) and now - hz <= LAG_OK}


def market_open(now):
    """米国東部時間の 金曜17時〜日曜17時 は閉まっている"""
    u = dt.datetime.fromtimestamp(int(now), dt.timezone.utc)
    off = 4 if env.us_is_dst(u.date()) else 5
    ny = u - dt.timedelta(hours=off)
    wd, hr = ny.weekday(), ny.hour
    return not ((wd == 4 and hr >= 17) or wd == 5 or (wd == 6 and hr < 17))


# ---------- 口座 ----------
class Broker:
    def __init__(self, con, clock=time.time):
        self.con = con
        self.feed = Feed(con)
        self.clock = clock
        self.lock = threading.RLock()

    def jpy(self, ccy_amount, sym):
        """建値の通貨(円の組は円、ドルの組はドル)の金額を円に"""
        return ccy_amount if sym.endswith("JPY") else ccy_amount * self.feed.mid("USDJPY")

    def base_jpy(self, sym):
        return self.feed.mid(sym) if sym.endswith("JPY") else self.feed.mid(sym) * self.feed.mid("USDJPY")

    def summary(self):
        con = self.con
        now = self.clock()
        bal = acc_get(con, "balance", 0.0)
        upl, margin, n = 0.0, 0.0, 0
        for sym, u, avg in con.execute("SELECT symbol, units, avg FROM sim_pos WHERE units<>0"):
            q = self.feed.quote(sym, now)
            px = q["bid"] if u > 0 else q["ask"]
            upl += self.jpy(u * (px - avg), sym)
            margin += abs(u) * self.base_jpy(sym) * 0.04
            n += 1
        return {"currency": "JPY", "balance": f"{bal:.2f}", "NAV": f"{bal + upl:.2f}", "unrealizedPL": f"{upl:.2f}",
                "marginUsed": f"{margin:.2f}", "openTradeCount": n, "openPositionCount": n}

    def order(self, sym, units, cid):
        with self.lock:
            con = self.con
            now = self.clock()
            q = self.feed.quote(sym, now)
            if not q["tradeable"]:
                return {"orderCancelTransaction": {"reason": "MARKET_HALTED", "type": "ORDER_CANCEL"}}
            px = q["ask"] if units > 0 else q["bid"]
            r = con.execute("SELECT units, avg FROM sim_pos WHERE symbol=?", (sym,)).fetchone()
            cur, avg = (r[0], r[1]) if r else (0, 0.0)
            pl = 0.0
            if cur and np.sign(units) != np.sign(cur):
                closed = min(abs(units), abs(cur)) * int(np.sign(cur))      # 決済する量(建玉の向きの符号)
                pl = self.jpy(closed * (px - avg), sym)
            new = cur + units
            if new == 0:
                navg = 0.0
            elif cur == 0 or np.sign(new) != np.sign(cur):
                navg = px                                             # 新規、または反対向きに変わった
            elif np.sign(units) == np.sign(cur):
                navg = (cur * avg + units * px) / new                 # 買い増し
            else:
                navg = avg                                            # 一部決済
            con.execute("INSERT OR REPLACE INTO sim_pos VALUES(?,?,?)", (sym, int(new), float(navg)))
            bal = acc_get(con, "balance", 0.0) + pl
            acc_set(con, "balance", bal)
            cur_tx = con.execute("INSERT INTO sim_tx(ts,kind,symbol,units,price,pl,cid,balance) VALUES(?,?,?,?,?,?,?,?)",
                                 (int(now), "注文", sym, int(units), px, pl, cid, bal))
            con.commit()
            tid = str(cur_tx.lastrowid)
            f = {"id": tid, "type": "ORDER_FILL", "instrument": O.inst(sym), "units": str(int(units)), "price": f"{px}",
                 "pl": f"{pl:.2f}", "time": f"{now:.6f}", "clientExtensions": {"id": cid}}
            if new and (cur == 0 or np.sign(new) != np.sign(cur) or np.sign(units) == np.sign(cur)):
                f["tradeOpened"] = {"tradeID": tid, "units": str(int(units))}
            return {"orderFillTransaction": f, "lastTransactionID": tid}

    def close(self, sym, cid="close"):
        r = self.con.execute("SELECT units FROM sim_pos WHERE symbol=?", (sym,)).fetchone()
        if not r or not r[0]:
            return {"errorMessage": "建玉がありません"}
        return self.order(sym, -r[0], cid)

    def trades(self):
        out = []
        for tid, ts, sym, u, px, cid in self.con.execute(
                "SELECT id, ts, symbol, units, price, cid FROM sim_tx WHERE kind='注文' ORDER BY id DESC LIMIT 50"):
            out.append({"id": str(tid), "instrument": O.inst(sym), "currentUnits": str(u), "initialUnits": str(u),
                        "price": f"{px}", "openTime": f"{ts}.0", "clientExtensions": {"id": cid}})
        return out

    def open_trades(self):
        return [{"id": sym, "instrument": O.inst(sym), "currentUnits": str(u), "price": f"{avg}",
                 "clientExtensions": {"id": ""}} for sym, u, avg in
                self.con.execute("SELECT symbol, units, avg FROM sim_pos WHERE units<>0")]

    def swap(self, log=print):
        """ニューヨーク市場の終了ごとに、スワップを残高に足す"""
        with self.lock:
            con = self.con
            now = self.clock()
            last = int(acc_get(con, "swap_ts", now))
            closes = ny_closes(last, now)
            if not closes:
                if acc_get(con, "swap_ts") is None:
                    acc_set(con, "swap_ts", now)
                    con.commit()
                return
            rates = load_rates(con)
            for t in closes:
                days = 3 if dt.datetime.fromtimestamp(t - 5 * 3600, dt.timezone.utc).weekday() == 4 else 1
                ym = int(np.datetime64(int(t) + O.JST, "s").astype("datetime64[M]").astype(np.int64))
                for sym, u, _ in con.execute("SELECT symbol, units, avg FROM sim_pos WHERE units<>0").fetchall():
                    diff = float(C.rate_diff(rates, sym, np.array([ym]))[0])
                    amt = u * self.base_jpy(sym) * diff * days / 365
                    bal = acc_get(con, "balance", 0.0) + amt
                    acc_set(con, "balance", bal)
                    con.execute("INSERT INTO sim_tx(ts,kind,symbol,units,price,pl,cid,balance) VALUES(?,?,?,?,?,?,?,?)",
                                (int(t), "スワップ", sym, int(u), diff, amt, f"{days}日", bal))
            acc_set(con, "swap_ts", closes[-1])
            con.commit()


def ny_closes(a, b):
    """時刻 a より後、b 以前の、平日のニューヨーク市場の終了(東部時間17時)の時刻"""
    out = []
    d = dt.datetime.fromtimestamp(int(a), dt.timezone.utc).date() - dt.timedelta(days=1)
    end = dt.datetime.fromtimestamp(int(b), dt.timezone.utc).date() + dt.timedelta(days=1)
    while d <= end:
        if d.weekday() < 5:
            t = env.et_to_utc_ts(d, 17, 0)
            if a < t <= b:
                out.append(t)
        d += dt.timedelta(days=1)
    return out


def load_rates(con):
    vals = {}
    for tbl in ("macro", "macro_live"):
        if con.execute("SELECT name FROM sqlite_master WHERE name=?", (tbl,)).fetchone():
            for s, d, v in con.execute(f"SELECT series, date, value FROM {tbl}"):
                vals[(s, d)] = v
    out = {}
    for cur, sid in CT.RATE_SID.items():
        out[cur] = {(int(d[:4]) - 1970) * 12 + int(d[5:7]) - 1: v for (s, d), v in vals.items() if s == sid}
    return out


# ---------- 待ち受け ----------
def make_handler(br):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _auth(self):
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self._send(401, {"errorMessage": "Insufficient authorization"})
                return False
            return True

        def do_GET(self):
            if not self._auth():
                return
            with br.lock:
                return self._get()

        def do_POST(self):
            if not self._auth():
                return
            with br.lock:
                return self._post()

        def do_PUT(self):
            if not self._auth():
                return
            with br.lock:
                return self._put()

        def _get(self):
            try:
                u = urllib.parse.urlparse(self.path)
                q = urllib.parse.parse_qs(u.query)
                p = u.path
                if p.endswith("/summary"):
                    return self._send(200, {"account": br.summary()})
                if p.endswith("/pricing"):
                    now = br.clock()
                    ps = []
                    for i in q["instruments"][0].split(","):
                        x = br.feed.quote(i.replace("_", ""), now)
                        ps.append({"instrument": i, "time": f"{x['time']}.000000000", "tradeable": x["tradeable"],
                                   "bids": [{"price": f"{x['bid']}"}], "asks": [{"price": f"{x['ask']}"}]})
                    return self._send(200, {"prices": ps})
                if "/candles" in p:
                    sym = p.split("/instruments/")[1].split("/")[0].replace("_", "")
                    tf = {v: k for k, v in O.GRAN.items()}[q["granularity"][0]]
                    cnt = int(q.get("count", ["500"])[0])
                    b = br.feed.bars(sym, tf)
                    k = len(b["ts"])
                    cs = [{"time": f"{int(b['ts'][j])}.000000000", "complete": True, "volume": 1,
                           "bid": {x: f"{b['b' + x][j]}" for x in "ohlc"}, "ask": {x: f"{b['a' + x][j]}" for x in "ohlc"}}
                          for j in range(max(0, k - cnt), k)]
                    return self._send(200, {"instrument": O.inst(sym), "granularity": q["granularity"][0], "candles": cs})
                if p.endswith("/openTrades"):
                    return self._send(200, {"trades": br.open_trades()})
                if p.endswith("/trades"):
                    return self._send(200, {"trades": br.trades()})
                if p.endswith("/openPositions"):
                    ps = []
                    for t in br.open_trades():
                        u = int(t["currentUnits"])
                        side = "long" if u > 0 else "short"
                        ps.append({"instrument": t["instrument"], "long": {"units": str(max(u, 0))},
                                   "short": {"units": str(min(u, 0))}, side: {"units": str(u), "averagePrice": t["price"]}})
                    return self._send(200, {"positions": ps})
                return self._send(404, {"errorMessage": "not found"})
            except Exception as e:  # noqa
                traceback.print_exc()
                return self._send(500, {"errorMessage": repr(e)})

        def _post(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                o = body["order"]
                if o.get("type") != "MARKET":
                    return self._send(400, {"errorMessage": "成行注文だけに対応しています"})
                sym = o["instrument"].replace("_", "")
                units = int(o["units"])
                if sym not in SYMS or units == 0:
                    return self._send(400, {"errorMessage": "銘柄・数量が不正です"})
                r = br.order(sym, units, (o.get("clientExtensions") or {}).get("id", ""))
                return self._send(201, r)
            except Exception as e:  # noqa
                traceback.print_exc()
                return self._send(500, {"errorMessage": repr(e)})

        def _put(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else {}
                if "/positions/" in self.path:
                    sym = self.path.split("/positions/")[1].split("/")[0].replace("_", "")
                    r = br.close(sym)
                    f = r.get("orderFillTransaction")
                    side = "long" if "longUnits" in body else "short"
                    return self._send(200, {f"{side}OrderFillTransaction": f} if f else r)
                if "/trades/" in self.path:
                    tid = self.path.split("/trades/")[1].split("/")[0]
                    sym = tid if tid in SYMS else None
                    if sym is None:
                        row = br.con.execute("SELECT symbol FROM sim_tx WHERE id=?", (tid,)).fetchone()
                        sym = row[0] if row else None
                    if sym is None:
                        return self._send(404, {"errorMessage": "取引がありません"})
                    return self._send(200, br.close(sym))
                return self._send(404, {"errorMessage": "not found"})
            except Exception as e:  # noqa
                traceback.print_exc()
                return self._send(500, {"errorMessage": repr(e)})
    return H


def refresher(br, stop, log, db=None):
    while not stop.is_set():
        try:
            con = open_db(db or R.DB_PATH)
            for s in SYMS:
                try:
                    update_feed(con, s, time.time(), log)
                except Exception as e:  # noqa
                    log(f"{s}: 取り込みの失敗(5分後に続きから): {e!r}")
            behind = any(time.time() - int(acc_get(con, f"horizon_{s}", START)) > 6 * 3600 for s in SYMS)
            con.close()
            br.swap(log)
        except Exception as e:  # noqa
            log(f"取り込みの失敗(続けます): {e!r}")
            behind = False
        stop.wait(REFRESH_BEHIND if behind else REFRESH)


# ---------- コマンド ----------
def log_print(t):
    print(f"{dt.datetime.now():%m/%d %H:%M} {t}", flush=True)


def cmd_check(a):
    """3日前(平日)の数時間を、ティックのファイルと1分足のファイルの両方から作り、一致するか確かめる"""
    day = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=3)
    while day.weekday() >= 5:
        day -= dt.timedelta(days=1)
    day0 = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
    ok = True
    for sym in ("USDJPY", "EURUSD"):
        try:
            rows = fetch_day_rows(sym, day)
        except Exception as e:  # noqa
            print(f"  {sym} {day}: 取得できません({e})")
            ok = False
            continue
        if not rows:
            print(f"  {sym} {day}: 1分足のファイルがありません")
            ok = False
            continue
        hm = hours_from_minutes(rows, day0)
        n_same = 0
        for hh in (2, 9, 14):
            t = day0 + hh * 3600
            try:
                tk = decode_ticks(GET(tick_url(sym, t)))
            except Exception as e:  # noqa
                print(f"  {sym} {day} {hh}時(UTC): 取得できません({e})")
                ok = False
                continue
            if not tk or t not in hm:
                print(f"  {sym} {day} {hh}時(UTC): データがありません")
                ok = False
                continue
            got, exp = hour_from_ticks(tk), hm[t]
            same = got == tuple(exp)
            n_same += same
            print(f"  {sym} {day} {hh}時(UTC): ティック{len(tk)}件 {'一致' if same else '不一致'} ティック{got} 1分足{tuple(exp)}")
            ok &= same
    print("結果: " + ("一致(ティックのファイルを使えます)" if ok else "不一致あり"))
    return 0 if ok else 1


def write_conf(port):
    json.dump({"token": TOKEN, "account": ACCOUNT, "env": "sim", "course": "pro", "max_units": 10000000,
               "url": f"http://127.0.0.1:{port}"}, open(SIM_CONF, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def cmd_init(a):
    con = open_db(a.db)
    if acc_get(con, "balance") is not None and not a.reset:
        print("口座はすでにあります(作り直すときは --reset)")
        return 1
    con.execute("DELETE FROM sim_acc WHERE k IN ('balance','start_cash','start_ts','swap_ts')")
    con.execute("DELETE FROM sim_pos")
    con.execute("DELETE FROM sim_tx")
    acc_set(con, "balance", float(a.cash))
    acc_set(con, "start_cash", float(a.cash))
    acc_set(con, "start_ts", time.time())
    con.commit()
    write_conf(a.port)
    print(f"口座を作りました(資金{a.cash:,.0f}円)。ボットの接続設定: {SIM_CONF}")
    return 0


def cmd_serve(a):
    con = open_db(a.db)
    if acc_get(con, "balance") is None:
        print("先に python sim_broker.py init --cash 300000 を実行してください")
        return 1
    br = Broker(con)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(br))
    stop = threading.Event()
    log_print("価格の取り込みを始めます(初回は数分〜数十分。取り込みが追いつくまでは、価格が古いため取引できない扱い)")
    threading.Thread(target=refresher, args=(br, stop, log_print, a.db), daemon=True).start()
    write_conf(a.port)
    log_print(f"待ち受け開始 http://127.0.0.1:{a.port}")
    try:
        srv.serve_forever()
    finally:
        stop.set()
    return 0


def cmd_status(a):
    con = open_db(a.db)
    br = Broker(con)
    s = br.summary()
    start = acc_get(con, "start_cash", 0.0)
    nav = float(s["NAV"])
    st = acc_get(con, "start_ts")
    print(f"時価評価額 {nav:,.0f}円(開始 {start:,.0f}円、{(nav / start - 1) * 100 if start else 0:+.2f}%)"
          f" 残高 {float(s['balance']):,.0f}円 含み損益 {float(s['unrealizedPL']):+,.0f}円"
          f"{'  開始 ' + fmt(st) if st else ''}")
    print("【保有】")
    for sym, u, avg in con.execute("SELECT symbol, units, avg FROM sim_pos WHERE units<>0"):
        print(f"  {sym} {'買い' if u > 0 else '売り'} {abs(u):,} 平均{avg}")
    print("【直近の取引・スワップ】")
    for r in list(con.execute("SELECT ts, kind, symbol, units, price, pl, balance FROM sim_tx ORDER BY id DESC LIMIT 15"))[::-1]:
        print(f"  {fmt(r[0])} {r[1]} {r[2]} {r[3]:+,} {r[4]} 損益{r[5]:+,.0f}円 残高{r[6]:,.0f}円")
    print("【価格の取り込み済みの時刻(日本時間)】")
    now = time.time()
    for sym in SYMS:
        hz = int(acc_get(con, f"horizon_{sym}", START))
        print(f"  {sym}: {fmt(hz)}(遅れ {(now - hz) / 3600:.1f}時間)")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--db")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    r = sub.add_parser("init")
    r.add_argument("--cash", type=float, default=300000)
    r.add_argument("--reset", action="store_true")
    r.add_argument("--port", type=int, default=8765)
    r = sub.add_parser("serve")
    r.add_argument("--port", type=int, default=8765)
    sub.add_parser("status")
    a = p.parse_args()
    fn = {"check": cmd_check, "init": cmd_init, "serve": cmd_serve, "status": cmd_status}[a.cmd]
    sys.exit(fn(a))


if __name__ == "__main__":
    main()
