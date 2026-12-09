#!/usr/bin/env python3
"""OANDAのREST API(v20)との接続。標準ライブラリのみで動作(Android/Termux向け)。

  python oanda.py selftest                 # 口座なしで、模擬サーバーを相手に全機能の動作を確認する(通信しない)
  python oanda.py setup                    # 接続設定(.oanda.json)の雛形を作る
  python oanda.py check                    # 口座の状態・6銘柄の現在値・スプレッド・売買禁止かどうかを表示
  python oanda.py price [USDJPY ...]       # 現在の売値・買値・スプレッド
  python oanda.py candles USDJPY 60 [--count 500]   # 足を取得してDB(oanda_bars)に保存(5/60/240/1440分)
  python oanda.py positions                # 保有中の売買
  python oanda.py order USDJPY 1000 [--send]        # 成行注文(正=買い、負=売り)。--sendが無ければ送らずに内容だけ表示
  python oanda.py close USDJPY [--send]             # その銘柄の保有を全て決済
  python oanda.py events                   # 今後の雇用統計・CPIの発表日(FRED)とFOMCの日程をDB(events_live)に保存

安全のための決まり:
  - 注文・決済は、--sendを付けたときだけ送る。付けなければ、送る内容を表示するだけ。
  - ~/fx-research/STOP というファイルがあると、全ての注文・決済を送らない(緊急停止)。
  - 1回の注文の数量は、設定のmax_unitsを超えられない。
  - 新規の注文は、売買禁止の時間(日本時間4:00〜8:59、指標の発表時刻を含む1時間、年末年始12/24〜1/3、
    スプレッドが基準の2倍以上)には送らない。決済は禁止の時間でも送れる。
  - 注文はタイムアウト等で結果が分からなくても自動で再送しない(二重注文を防ぐ)。
    注文ごとに識別番号(clientExtensions.id)を付け、結果が分からないときはその番号で約定を確認する。
  - 通信の内容(トークンを除く)は、DBのoanda_logに全て記録する。

接続設定(~/fx-research/.oanda.json。gitには入れない):
  {"token": "APIトークン", "account": "口座ID(例 001-009-1234567-001)", "env": "practice または live",
   "course": "pro", "max_units": 10000}
"""
import argparse
import datetime as dt
import http.server
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import env

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "candles.sqlite")
CONF_PATH = os.path.join(HERE, ".oanda.json")
STOP_PATH = os.path.join(HERE, "STOP")
URLS = {"practice": "https://api-fxpractice.oanda.com", "live": "https://api-fxtrade.oanda.com"}
SYMS = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "EURUSD", "GBPUSD")
GRAN = {5: "M5", 60: "H1", 240: "H4", 1440: "D", 10080: "W"}
# 基準のスプレッド(OANDA証券の公表値の下限。価格の単位)。REST APIはNYサーバーのプロコースのみ。
BASE_SPREAD = {
    "pro": {"USDJPY": 0.008, "EURJPY": 0.013, "GBPJPY": 0.028, "AUDJPY": 0.016, "EURUSD": 0.00008, "GBPUSD": 0.00013},
    "basic": {"USDJPY": 0.004, "EURJPY": 0.007, "GBPJPY": 0.014, "AUDJPY": 0.010, "EURUSD": 0.00005, "GBPUSD": 0.00011},
    "standard": {"USDJPY": 0.004, "EURJPY": 0.004, "GBPJPY": 0.009, "AUDJPY": 0.006, "EURUSD": 0.00005, "GBPUSD": 0.00008},
}
# FOMCの政策発表日(米国東部時間14:00)。出典: FRB公式の会合日程(2026年11月12日改定)。2027年10月の会合は政策発表なし。
FOMC_LIVE = ["2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15",
             "2027-11-17", "2028-01-26"]
FRED_RELEASE = {"雇用統計": 50, "CPI": 10}     # FREDのリリース番号(米国東部時間8:30発表)
JST = 9 * 3600


def inst(sym):
    return sym[:3] + "_" + sym[3:]


# ---------- DB ----------
def open_db(path=None):
    os.makedirs(os.path.dirname(path or DB_PATH), exist_ok=True)
    con = sqlite3.connect(path or DB_PATH, timeout=120)     # 取得の処理と同じデータを使うため、書き込み中は最大2分待つ
    con.executescript("""
    CREATE TABLE IF NOT EXISTS oanda_log(ts INTEGER, method TEXT, path TEXT, status INTEGER, req TEXT, res TEXT);
    CREATE TABLE IF NOT EXISTS oanda_bars(symbol TEXT, tf INTEGER, ts INTEGER, bo REAL, bh REAL, bl REAL, bc REAL,
        ao REAL, ah REAL, al REAL, ac REAL, v INTEGER, PRIMARY KEY(symbol, tf, ts));
    CREATE TABLE IF NOT EXISTS events_live(kind TEXT, ts INTEGER, PRIMARY KEY(kind, ts));
    """)
    return con


# ---------- 設定 ----------
def load_conf(path=None):
    p = path or CONF_PATH
    if not os.path.exists(p):
        raise SystemExit(f"接続設定がありません。python oanda.py setup で雛形を作り、{p} にトークンと口座IDを書いてください")
    c = json.load(open(p, encoding="utf-8"))
    for k in ("token", "account", "env"):
        if not c.get(k) or "ここに" in str(c.get(k)):
            raise SystemExit(f"{p} の {k} が未設定です")
    if c["env"] not in URLS and not c.get("url"):
        raise SystemExit("env は practice(デモ) か live(本番) を指定してください")
    c.setdefault("course", "pro")
    c.setdefault("max_units", 10000)
    return c


# ---------- 通信 ----------
class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status, self.body = status, body


class Oanda:
    def __init__(self, conf, con=None, timeout=20):
        self.c = conf
        self.base = conf.get("url") or URLS[conf["env"]]
        self.acc = conf["account"]
        self.con = con
        self.timeout = timeout

    def _log(self, method, path, status, req, res):
        if self.con is None:
            return
        self.con.execute("INSERT INTO oanda_log VALUES(?,?,?,?,?,?)",
                         (int(time.time()), method, path, status, req, (res or "")[:4000]))
        self.con.commit()

    def req(self, method, path, params=None, body=None, retry=True):
        """GETは混雑・一時的な障害で最大4回まで再試行する。POST・PUT(注文・決済)は再試行しない。"""
        u = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        hdr = {"Authorization": f"Bearer {self.c['token']}", "Content-Type": "application/json",
               "Accept-Datetime-Format": "UNIX"}
        tries = 4 if (retry and method == "GET") else 1
        err = None
        for k in range(tries):
            try:
                r = urllib.request.Request(u, data=data, headers=hdr, method=method)
                with urllib.request.urlopen(r, timeout=self.timeout) as f:
                    txt = f.read().decode()
                    self._log(method, path, f.status, data.decode() if data else "", txt)
                    return json.loads(txt) if txt else {}
            except urllib.error.HTTPError as e:
                txt = e.read().decode(errors="replace")
                self._log(method, path, e.code, data.decode() if data else "", txt)
                err = ApiError(e.code, txt)
                if e.code not in (429, 500, 502, 503, 504):
                    raise err
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
                self._log(method, path, 0, data.decode() if data else "", str(e))
                err = e
            if k < tries - 1:
                time.sleep((2, 5, 15)[k])
        raise err

    # --- 口座 ---
    def summary(self):
        return self.req("GET", f"/v3/accounts/{self.acc}/summary")["account"]

    def open_trades(self):
        return self.req("GET", f"/v3/accounts/{self.acc}/openTrades")["trades"]

    def open_positions(self):
        return self.req("GET", f"/v3/accounts/{self.acc}/openPositions")["positions"]

    # --- 価格 ---
    def pricing(self, syms):
        j = self.req("GET", f"/v3/accounts/{self.acc}/pricing", {"instruments": ",".join(inst(s) for s in syms)})
        out = {}
        for p in j["prices"]:
            s = p["instrument"].replace("_", "")
            bid, ask = float(p["bids"][0]["price"]), float(p["asks"][0]["price"])
            out[s] = {"bid": bid, "ask": ask, "spread": ask - bid, "time": float(p["time"]),
                      "tradeable": bool(p.get("tradeable", True))}
        return out

    def candles(self, sym, tf, count=500):
        """確定した足だけを返す。4時間足・日足はニューヨーク市場の終了(東部時間17:00)で区切る(検証と同じ)。"""
        params = {"granularity": GRAN[tf], "price": "BA", "count": count}
        if tf >= 240:
            params.update({"dailyAlignment": 17, "alignmentTimezone": "America/New_York", "weeklyAlignment": "Friday"})
        j = self.req("GET", f"/v3/instruments/{inst(sym)}/candles", params)
        rows = []
        for c in j["candles"]:
            if not c.get("complete"):
                continue
            b, a = c["bid"], c["ask"]
            rows.append((int(float(c["time"])), float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"]),
                         float(a["o"]), float(a["h"]), float(a["l"]), float(a["c"]), int(c.get("volume", 0))))
        return rows

    # --- 注文 ---
    def order_market(self, sym, units, cid, position_fill="DEFAULT"):
        body = {"order": {"type": "MARKET", "instrument": inst(sym), "units": str(int(units)), "timeInForce": "FOK",
                          "positionFill": position_fill, "clientExtensions": {"id": cid, "tag": "fx-research"}}}
        return self.req("POST", f"/v3/accounts/{self.acc}/orders", body=body, retry=False)

    def close_position(self, sym, side):
        body = {"longUnits": "ALL"} if side == "long" else {"shortUnits": "ALL"}
        return self.req("PUT", f"/v3/accounts/{self.acc}/positions/{inst(sym)}/close", body=body, retry=False)

    def close_trade(self, trade_id):
        """取引番号を指定して、その取引だけを全て決済する"""
        return self.req("PUT", f"/v3/accounts/{self.acc}/trades/{trade_id}/close", body={"units": "ALL"}, retry=False)

    def find_trade_by_cid(self, cid):
        j = self.req("GET", f"/v3/accounts/{self.acc}/trades", {"state": "ALL", "count": 50})
        for t in j.get("trades", []):
            if (t.get("clientExtensions") or {}).get("id") == cid:
                return t
        return None


# ---------- 売買禁止 ----------
def ban_reasons(now, sym, spread, course, con):
    """新規の注文を送ってはいけない理由のリスト(空なら送ってよい)。時刻は日本時間で判定する。"""
    j = dt.datetime.fromtimestamp(now + JST, dt.timezone.utc)
    out = []
    if 4 <= j.hour <= 8:
        out.append("日本時間4:00〜8:59")
    if (j.month == 12 and j.day >= 24) or (j.month == 1 and j.day <= 3):
        out.append("年末年始(12/24〜1/3)")
    hour = int(now) // 3600
    for kind, ts in con.execute("SELECT kind, ts FROM events_live WHERE ts BETWEEN ? AND ?", (hour * 3600, hour * 3600 + 3599)):
        out.append(f"{kind}の発表時刻を含む1時間")
    base = BASE_SPREAD[course][sym]
    if spread >= 2 * base:
        out.append(f"スプレッドが基準の2倍以上({spread:.5g} ≥ {2 * base:.5g})")
    return out


def events_ahead(con, now, days=14):
    return con.execute("SELECT kind, ts FROM events_live WHERE ts BETWEEN ? AND ? ORDER BY ts",
                       (int(now), int(now) + days * 86400)).fetchall()


# ---------- 表示 ----------
def fmt_jst(ts):
    return dt.datetime.fromtimestamp(ts + JST, dt.timezone.utc).strftime("%m/%d %H:%M")


def pip(sym):
    return 0.01 if sym.endswith("JPY") else 0.0001


def spread_text(sym, s):
    return f"{s / pip(sym):.1f}{'銭' if sym.endswith('JPY') else 'pips'}"


# ---------- コマンド ----------
def ctx(a):
    conf = load_conf(getattr(a, "conf", None))
    con = open_db(getattr(a, "db", None))
    return conf, con, Oanda(conf, con)


def cmd_setup(a):
    p = getattr(a, "conf", None) or CONF_PATH
    if os.path.exists(p):
        print(f"{p} は既にあります(上書きしません)")
        return 0
    json.dump({"token": "ここにAPIトークン", "account": "ここに口座ID", "env": "practice", "course": "pro",
               "max_units": 10000}, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.chmod(p, 0o600)
    print(f"{p} を作りました。トークンと口座IDを書き込んでください(このファイルはgitに入れません)")
    return 0


def cmd_check(a):
    conf, con, api = ctx(a)
    s = api.summary()
    print(f"接続先: {conf['env']}  口座: {conf['account']}  コース: {conf['course']}")
    print(f"残高 {float(s['balance']):,.0f} {s['currency']} / 時価評価 {float(s['NAV']):,.0f} / "
          f"必要証拠金 {float(s['marginUsed']):,.0f} / 保有 {s['openTradeCount']}件")
    now = time.time()
    pr = api.pricing(SYMS)
    for sym in SYMS:
        p = pr.get(sym)
        if not p:
            print(f"  {sym}: 価格なし")
            continue
        why = ban_reasons(now, sym, p["spread"], conf["course"], con)
        print(f"  {sym}: 売{p['bid']} 買{p['ask']} スプレッド{spread_text(sym, p['spread'])} "
              f"{'取引可' if p['tradeable'] else '取引不可'} {'売買禁止: ' + ' / '.join(why) if why else '新規注文可'}")
    ev = events_ahead(con, now)
    print("今後14日の指標: " + (" / ".join(f"{k} {fmt_jst(t)}" for k, t in ev) if ev else
                             "なし(python oanda.py events で日程を取得してください)"))
    if os.path.exists(STOP_PATH):
        print(f"緊急停止中です({STOP_PATH} があります)。注文・決済は送りません")
    return 0


def cmd_price(a):
    _, _, api = ctx(a)
    syms = [s.upper() for s in a.syms] or list(SYMS)
    for sym, p in api.pricing(syms).items():
        print(f"{sym}: 売{p['bid']} 買{p['ask']} スプレッド{spread_text(sym, p['spread'])} ({fmt_jst(p['time'])})")
    return 0


def cmd_candles(a):
    _, con, api = ctx(a)
    sym = a.sym.upper()
    rows = api.candles(sym, a.tf, a.count)
    con.executemany("INSERT OR REPLACE INTO oanda_bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", [(sym, a.tf, *r) for r in rows])
    con.commit()
    print(f"{sym} {a.tf}分足 確定した足{len(rows)}本を保存しました")
    for r in rows[-3:]:
        print(f"  {fmt_jst(r[0])} 売 始{r[1]} 高{r[2]} 安{r[3]} 終{r[4]} / 買 始{r[5]} 終{r[8]}")
    return 0


def cmd_positions(a):
    _, _, api = ctx(a)
    tr = api.open_trades()
    if not tr:
        print("保有中の売買はありません")
    for t in tr:
        print(f"  {t['instrument']} 数量{t['currentUnits']} 約定{t['price']} ({fmt_jst(float(t['openTime']))}) "
              f"評価損益{t.get('unrealizedPL')} 識別番号{(t.get('clientExtensions') or {}).get('id', '-')}")
    return 0


def cmd_order(a):
    conf, con, api = ctx(a)
    sym, units = a.sym.upper(), int(a.units)
    if sym not in SYMS:
        raise SystemExit(f"対象外の銘柄です: {sym}")
    if units == 0 or abs(units) > conf["max_units"]:
        raise SystemExit(f"数量は1〜{conf['max_units']}(設定のmax_units)の範囲で指定してください")
    p = api.pricing([sym])[sym]
    why = ban_reasons(time.time(), sym, p["spread"], conf["course"], con)
    cid = "fxr-" + uuid.uuid4().hex[:12]
    print(f"{'買い' if units > 0 else '売り'} {sym} {abs(units)} 成行 (売{p['bid']} 買{p['ask']} "
          f"スプレッド{spread_text(sym, p['spread'])}) 識別番号 {cid}")
    if why:
        print("売買禁止のため送りません: " + " / ".join(why))
        return 1
    if not p["tradeable"]:
        print("今は取引できない時間のため送りません")
        return 1
    if not a.send:
        print("(--send が無いため、送っていません)")
        return 0
    if os.path.exists(STOP_PATH):
        print("緊急停止中のため送りません")
        return 1
    try:
        r = api.order_market(sym, units, cid)
    except ApiError as e:
        print(f"注文が拒否されました: {e}")
        return 1
    except Exception as e:  # noqa  結果が分からない(タイムアウト等)。再送せず、識別番号で確認する
        print(f"結果が分かりません({e})。識別番号で約定を確認します")
        t = api.find_trade_by_cid(cid)
        print(f"  約定しています: 約定{t['price']} 数量{t['initialUnits']}" if t else "  約定は見つかりませんでした(再送はしません)")
        return 2
    fill = r.get("orderFillTransaction")
    if fill:
        print(f"約定しました: 価格{fill['price']} 数量{fill['units']} 取引番号{fill['id']}")
        return 0
    print("約定しませんでした: " + str(r.get("orderCancelTransaction", {}).get("reason", r)))
    return 1


def cmd_close(a):
    _, _, api = ctx(a)
    sym = a.sym.upper()
    pos = [p for p in api.open_positions() if p["instrument"] == inst(sym)]
    if not pos:
        print(f"{sym}の保有はありません")
        return 0
    p = pos[0]
    sides = [s for s in ("long", "short") if int(float(p[s]["units"])) != 0]
    for s in sides:
        print(f"{sym} {'買い' if s == 'long' else '売り'} {p[s]['units']} を全て決済します")
    if not a.send:
        print("(--send が無いため、送っていません)")
        return 0
    if os.path.exists(STOP_PATH):
        print("緊急停止中のため送りません")
        return 1
    for s in sides:
        r = api.close_position(sym, s)
        f = r.get(f"{s}OrderFillTransaction")
        print(f"  決済しました: 価格{f['price']} 損益{f.get('pl')}" if f else f"  決済できませんでした: {r}")
    return 0


def fred_future_dates(release_id, start):
    import fetch_macro as FM
    j = FM.api("release/dates", release_id=release_id, realtime_start=start, realtime_end="9999-12-31",
               include_release_dates_with_no_data="true", sort_order="asc", limit=1000)
    return sorted({d["date"] for d in j.get("release_dates", []) if d["date"] >= start})


def cmd_events(a):
    con = open_db(getattr(a, "db", None))
    today = dt.date.today().isoformat()
    since = (dt.date.today() - dt.timedelta(days=3)).isoformat()    # 発表後24時間以内の判定のため、直近の発表も残す
    rows = []
    for kind, rid in FRED_RELEASE.items():
        ds = fred_future_dates(rid, since)
        rows += [(kind, env.et_to_utc_ts(dt.date.fromisoformat(d), 8, 30)) for d in ds]
        print(f"{kind}: {len(ds)}件 " + " ".join(ds[:6]) + (" …" if len(ds) > 6 else ""))
    fo = [d for d in FOMC_LIVE if d >= since]
    rows += [("FOMC", env.et_to_utc_ts(dt.date.fromisoformat(d), 14, 0)) for d in fo]
    print(f"FOMC: {len(fo)}件 " + " ".join(fo))
    con.execute("DELETE FROM events_live")
    con.executemany("INSERT OR REPLACE INTO events_live VALUES(?,?)", rows)
    con.commit()
    if not [d for d in fo if d >= today]:
        print("FOMCの日程が残っていません。oanda.pyのFOMC_LIVEに次の年の日程を追加してください")
    return 0


# ---------- 模擬サーバーでの動作確認 ----------
class Mock(http.server.BaseHTTPRequestHandler):
    state = {"orders": [], "trades": [], "fail_next_order": False}

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if self.headers.get("Authorization") != "Bearer TEST":
            return self._send(401, {"errorMessage": "Insufficient authorization"})
        if u.path.endswith("/summary"):
            return self._send(200, {"account": {"balance": "300000", "currency": "JPY", "NAV": "300000",
                                                "marginUsed": "0", "openTradeCount": len(self.state["trades"])}})
        if u.path.endswith("/pricing"):
            ps = []
            for i in q["instruments"][0].split(","):
                mid = 150.0 if i.endswith("JPY") else 1.1
                sp = 0.008 if i == "USD_JPY" else (0.05 if i == "GBP_JPY" else 0.0001)
                ps.append({"instrument": i, "time": "1765000000.0", "tradeable": True,
                           "bids": [{"price": f"{mid - sp / 2:.5f}"}], "asks": [{"price": f"{mid + sp / 2:.5f}"}]})
            return self._send(200, {"prices": ps})
        if "/candles" in u.path:
            assert q["price"] == ["BA"], q
            if q["granularity"][0] in ("H4", "D", "W"):
                assert q["dailyAlignment"] == ["17"] and q["alignmentTimezone"] == ["America/New_York"], q
            cs = [{"time": f"{1765000000 + k * 3600}.000000000", "complete": k < 2, "volume": 10,
                   "bid": {"o": "150.0", "h": "150.2", "l": "149.9", "c": "150.1"},
                   "ask": {"o": "150.01", "h": "150.21", "l": "149.91", "c": "150.11"}} for k in range(3)]
            return self._send(200, {"candles": cs})
        if u.path.endswith("/openTrades") or u.path.endswith("/trades"):
            return self._send(200, {"trades": self.state["trades"]})
        if u.path.endswith("/openPositions"):
            pos = {}
            for t in self.state["trades"]:
                p = pos.setdefault(t["instrument"], {"instrument": t["instrument"], "long": {"units": "0"}, "short": {"units": "0"}})
                side = "long" if int(t["currentUnits"]) > 0 else "short"
                p[side]["units"] = str(int(p[side]["units"]) + int(t["currentUnits"]))
            return self._send(200, {"positions": list(pos.values())})
        return self._send(404, {"errorMessage": "not found"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        o = body["order"]
        assert o["type"] == "MARKET" and o["timeInForce"] == "FOK" and o["units"].lstrip("-").isdigit(), o
        t = {"id": str(len(self.state["trades"]) + 1), "instrument": o["instrument"], "currentUnits": o["units"],
             "initialUnits": o["units"], "price": "150.004", "openTime": "1765000000.0", "unrealizedPL": "0",
             "clientExtensions": o["clientExtensions"]}
        self.state["trades"].append(t)
        if self.state["fail_next_order"]:          # 約定したが応答が届かない場合を再現
            self.state["fail_next_order"] = False
            time.sleep(3)
            return
        return self._send(201, {"orderFillTransaction": {"id": t["id"], "price": t["price"], "units": o["units"]}})

    def do_PUT(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        i = self.path.split("/positions/")[1].split("/")[0]
        side = "long" if "longUnits" in body else "short"
        self.state["trades"] = [t for t in self.state["trades"]
                                if not (t["instrument"] == i and (int(t["currentUnits"]) > 0) == (side == "long"))]
        return self._send(200, {f"{side}OrderFillTransaction": {"price": "150.1", "pl": "96"}})


def cmd_selftest(_a):
    import tempfile
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = tempfile.mkdtemp()
    conf_p, db_p = os.path.join(tmp, "c.json"), os.path.join(tmp, "t.sqlite")
    json.dump({"token": "TEST", "account": "001-TEST", "env": "practice", "course": "pro", "max_units": 5000,
               "url": f"http://127.0.0.1:{srv.server_port}"}, open(conf_p, "w"))

    class A:
        conf, db, send = conf_p, db_p, True
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}")

    conf, con, api = ctx(A)
    s = api.summary()
    check("口座の状態を読める", s["currency"] == "JPY")
    pr = api.pricing(["USDJPY", "GBPJPY"])
    check("価格とスプレッドを読める", abs(pr["USDJPY"]["spread"] - 0.008) < 1e-9)
    noon = int(dt.datetime(2026, 12, 8, 3, 0, tzinfo=dt.timezone.utc).timestamp())      # 日本時間12:00
    check("通常の時間・基準のスプレッドなら売買禁止にならない", ban_reasons(noon, "USDJPY", 0.008, "pro", con) == [])
    check("日本時間5時は売買禁止", ban_reasons(noon - 7 * 3600, "USDJPY", 0.008, "pro", con) != [])
    check("スプレッド2倍以上は売買禁止", ban_reasons(noon, "GBPJPY", 0.056, "pro", con) != [])
    check("年末年始は売買禁止", ban_reasons(int(dt.datetime(2026, 12, 25, 3, tzinfo=dt.timezone.utc).timestamp()),
                                         "USDJPY", 0.008, "pro", con) != [])
    con.execute("INSERT INTO events_live VALUES('雇用統計', ?)", (noon + 1800,))
    check("指標の発表時刻を含む1時間は売買禁止", ban_reasons(noon + 60, "USDJPY", 0.008, "pro", con) != [])
    con.execute("DELETE FROM events_live")
    rows = api.candles("USDJPY", 240, 3)
    check("確定した足だけを取得し、4時間足はNY区切りで要求する", len(rows) == 2 and rows[0][1] == 150.0)
    r = api.order_market("USDJPY", 1000, "fxr-test1")
    check("成行注文が約定する", r["orderFillTransaction"]["units"] == "1000")
    check("保有中の売買を読める", len(api.open_trades()) == 1)
    Mock.state["fail_next_order"] = True
    api2 = Oanda(conf, con, timeout=1)
    try:
        api2.order_market("USDJPY", -500, "fxr-test2")
        check("応答が届かない注文は例外になる", False)
    except Exception:
        check("応答が届かない注文は例外になり、再送しない", sum(1 for t in Mock.state["trades"]
                                                    if t["clientExtensions"]["id"] == "fxr-test2") == 1)
    t = api.find_trade_by_cid("fxr-test2")
    check("識別番号で約定を確認できる", t is not None and t["currentUnits"] == "-500")
    r = api.close_position("USDJPY", "long")
    check("買いの保有を決済できる", r["longOrderFillTransaction"]["pl"] == "96" and
          all(int(t["currentUnits"]) < 0 for t in Mock.state["trades"]))
    bad = Oanda(dict(conf, token="WRONG"), con)
    try:
        bad.summary()
        check("トークンが違えば拒否される", False)
    except ApiError as e:
        check("トークンが違えば拒否され、再試行しない", e.status == 401)
    n = con.execute("SELECT COUNT(*) FROM oanda_log").fetchone()[0]
    tok = con.execute("SELECT COUNT(*) FROM oanda_log WHERE instr(req, 'TEST') > 0 OR instr(res, 'TEST') > 0 OR instr(req, 'Bearer') > 0").fetchone()[0]
    check(f"通信を記録し({n}件)、トークンは記録しない", n >= 9 and tok == 0)
    print("  --- 画面に出す命令の動作 ---")
    A.sym, A.units, A.send, A.syms = "USDJPY", "1000", False, []
    rc = [cmd_check(A), cmd_price(A), cmd_positions(A), cmd_order(A), cmd_close(A)]
    A.tf, A.count = 60, 10
    rc.append(cmd_candles(A))
    check("各命令がエラーなく動く(--sendなしでは送らない)", all(r in (0, 1) for r in rc) and
          len(Mock.state["trades"]) == 1)
    srv.shutdown()
    con.close()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    print("結果: " + ("全て正常" if ok else "異常あり"))
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--conf")
    p.add_argument("--db")
    sub = p.add_subparsers(dest="cmd", required=True)
    for n in ("selftest", "setup", "check", "positions", "events"):
        sub.add_parser(n)
    r = sub.add_parser("price")
    r.add_argument("syms", nargs="*")
    r = sub.add_parser("candles")
    r.add_argument("sym")
    r.add_argument("tf", type=int, choices=sorted(GRAN))
    r.add_argument("--count", type=int, default=500)
    r = sub.add_parser("order")
    r.add_argument("sym")
    r.add_argument("units")
    r.add_argument("--send", action="store_true")
    r = sub.add_parser("close")
    r.add_argument("sym")
    r.add_argument("--send", action="store_true")
    a = p.parse_args()
    fn = {"selftest": cmd_selftest, "setup": cmd_setup, "check": cmd_check, "price": cmd_price, "candles": cmd_candles,
          "positions": cmd_positions, "order": cmd_order, "close": cmd_close, "events": cmd_events}[a.cmd]
    sys.exit(fn(a))


if __name__ == "__main__":
    main()
