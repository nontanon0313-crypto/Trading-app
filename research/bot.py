#!/usr/bin/env python3
"""自動売買の本体。手法は strategies.json に書き、日々の研究に合わせて書き換える(プログラムの変更は不要)。

  python bot.py selftest        # 口座なしで、模擬の価格を相手に動かし、検証(trades.py)と同じ売買になるかを確かめる
  python bot.py check           # strategies.json の書き方を確認する(通信しない)
  python bot.py run             # 1分ごとに判定し続ける(止めるまで動く)
  python bot.py run --once      # 1回だけ判定する
  python bot.py status          # 保有中・待機中の売買と、これまでの成績

売買の決まり(検証のtrades.pyと同じ):
  - 足が確定したら、その足でシグナルを判定し、すぐ(次の足の始まり)に約定する。決済は、反対側へのブレイク(ヒゲ/実体)。
  - 売買禁止(日本時間4:00〜8:59、指標の発表時刻を含む1時間、12/24〜1/3、スプレッドが基準の2倍以上)には新規の注文をしない。
    禁止で入れなかったシグナルは捨てる。日足は、その日の禁止でない時間(通常9時)まで待って約定する。
  - 禁止の時間に決済が来た場合: A=そのまま決済 / B=禁止が明けるまで待つ / C=毎日4:00の前(3:58以降)に必ず決済し、それ以外はA。
  - 条件(conditions)は、検証の集計(trades.py)と同じ名前・値で書く。複数の値はいずれかに一致すればよい。全ての条件を満たしたときだけ入る。
      時刻(約定する時刻 0〜23) / 曜日(月=0〜金=4) / 同じ足のトレンド・上位足1のトレンド・上位足2のトレンド(売買の向きと同じ=1、逆=-1、不明=0) /
      経済指標(発表前24時間=1、発表後24時間=2、それ以外=0) / VIX(20以上=1、未満=-1) / 米実質金利(上昇=1、低下=-1) /
      上位足ラインまでの距離(0.5未満=0、0.5〜1=1、1〜2=2、2以上=3、なし=9) / 直前の波形の大きさ(ATR比 1未満=0、1〜2=1、2〜4=2、4以上=3、なし=9)
  - 1つの銘柄は、同時に1つの手法だけが保有する(他の手法が保有中なら入らない)。
  - mode が paper なら注文を送らず、その時の売値・買値で約定したものとして記録する(デモの代わり)。live なら注文を送る。
  - ~/fx-research/STOP があると、新規・決済とも何もしない。

strategies.json の例:
  {"mode": "paper",
   "strategies": [
     {"id": "fib236-4h", "enabled": true, "pattern": "フィボナッチ23.6%反発", "tf": 240, "exit": "実体",
      "direction": "逆向き", "ban_exit": "B", "exclude_hv": false, "symbols": ["USDJPY", "EURJPY"], "units": 1000,
      "conditions": {"スワップ": [1]}}]}
"""
import argparse
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time
import traceback

import numpy as np

import env
import oanda as O
import patterns as P
import trades as TR
import trend as T

HERE = os.path.dirname(os.path.abspath(__file__))
STRAT_PATH = os.path.join(HERE, "strategies.json")
COUNT = 5000                     # 判定に使う足の本数(OANDAの1回の上限。波の判定が全期間で計算した場合と一致する長さ)
JST = 9 * 3600
SIGNAL_FN = {name: fn for name, _, _, fn in P.SIGNALS}
TIME_CONDS = ("時刻", "曜日")
EXEC_CONDS = TIME_CONDS + ("上位足ラインまでの距離", "直前の波形の大きさ")   # 約定する時点(現在値)で判定する条件


# ---------- 手法の設定 ----------
def load_strategies(path=None):
    p = path or STRAT_PATH
    if not os.path.exists(p):
        raise SystemExit(f"{p} がありません")
    cfg = json.load(open(p, encoding="utf-8"))
    errs = []
    if cfg.get("mode") not in ("paper", "live"):
        errs.append("mode は paper か live")
    ids = set()
    for k, s in enumerate(cfg.get("strategies", [])):
        w = f"{k + 1}番目({s.get('id', '?')})"
        if not s.get("id") or s["id"] in ids:
            errs.append(f"{w}: id が無いか重複")
        ids.add(s.get("id"))
        if s.get("pattern") not in SIGNAL_FN:
            errs.append(f"{w}: pattern '{s.get('pattern')}' はpatterns.pyにありません")
        if s.get("tf") not in TR.HTF_OF:
            errs.append(f"{w}: tf は 5/60/240/1440")
        if s.get("exit") not in TR.EXITS:
            errs.append(f"{w}: exit は ヒゲ か 実体")
        if s.get("direction") not in ("元の向き", "逆向き"):
            errs.append(f"{w}: direction は 元の向き か 逆向き")
        if s.get("ban_exit") not in ("A", "B", "C") or (s.get("ban_exit") == "C" and s.get("tf", 0) > 60):
            errs.append(f"{w}: ban_exit は A/B/C(Cは5分足・1時間足のみ)")
        if not s.get("symbols") or any(x not in TR.SYMS for x in s["symbols"]):
            errs.append(f"{w}: symbols は {TR.SYMS} から選ぶ")
        if not isinstance(s.get("units"), int) or s["units"] <= 0:
            errs.append(f"{w}: units は正の整数")
        for c, v in (s.get("conditions") or {}).items():
            if c not in TR.COND_NAMES or not isinstance(v, list) or not all(isinstance(x, int) for x in v):
                errs.append(f"{w}: 条件 '{c}' は {TR.COND_NAMES} のいずれかで、値は整数のリスト")
        s.setdefault("conditions", {})
        s.setdefault("exclude_hv", False)
        s.setdefault("enabled", True)
    if errs:
        raise SystemExit("strategies.json の誤り:\n  " + "\n  ".join(errs))
    return cfg


# ---------- DB ----------
def open_db(path=None):
    con = O.open_db(path)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS bot_pos(sid TEXT, symbol TEXT, dir INTEGER, units INTEGER, entry_ts INTEGER, entry_px REAL,
        trade_id TEXT, exit_pending INTEGER, mode TEXT, PRIMARY KEY(sid, symbol));
    CREATE TABLE IF NOT EXISTS bot_pend(sid TEXT, symbol TEXT, dir INTEGER, expiry INTEGER, info TEXT, PRIMARY KEY(sid, symbol));
    CREATE TABLE IF NOT EXISTS bot_seen(sid TEXT, symbol TEXT, bar_ts INTEGER, PRIMARY KEY(sid, symbol));
    CREATE TABLE IF NOT EXISTS bot_trades(sid TEXT, symbol TEXT, dir INTEGER, units INTEGER, entry_ts INTEGER, entry_px REAL,
        exit_ts INTEGER, exit_px REAL, pnl_bps REAL, reason TEXT, mode TEXT);
    CREATE TABLE IF NOT EXISTS bot_log(ts INTEGER, text TEXT);
    CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date));
    """)
    if "info" not in [r[1] for r in con.execute("PRAGMA table_info(bot_pend)")]:
        con.execute("ALTER TABLE bot_pend ADD COLUMN info TEXT")
    return con


def jst(ts):
    return dt.datetime.fromtimestamp(ts + JST, dt.timezone.utc)


# ---------- 本体 ----------
class Bot:
    def __init__(self, api, con, cfg, course, quiet=False):
        self.api, self.con, self.cfg, self.course, self.quiet = api, con, cfg, course, quiet
        self.cache = {}

    def log(self, now, text):
        self.con.execute("INSERT INTO bot_log VALUES(?,?)", (int(now), text))
        self.con.commit()
        if not self.quiet:
            print(f"{jst(now):%m/%d %H:%M} {text}", flush=True)

    def bars(self, sym, tf):
        k = (sym, tf)
        if k not in self.cache:
            rows = self.api.candles(sym, tf, COUNT)
            a = np.array(rows, dtype=np.float64).reshape(-1, 10)
            b = {"ts": a[:, 0].astype(np.int64)}
            for j, n in enumerate(("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac")):
                b[n] = a[:, j + 1]
            b["t0"] = b["ts"]
            self.cache[k] = b
        return self.cache[k]

    # --- 判定 ---
    def macro_states(self, now):
        """VIX・米実質金利の、前日までの最新の状態(10日以上古ければ不明=0)"""
        out = {}
        for key, fn, name in (("VIXCLS", env.vix_state, "VIX"), ("DFII10", env.real_rate_state, "米実質金利")):
            rows = self.con.execute("SELECT date, value FROM macro WHERE series=? ORDER BY date DESC LIMIT 40", (key,)).fetchall()
            today = (int(now) // 86400)
            rows = [(d, v) for d, v in rows[::-1] if (dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days < today]
            if not rows or today - (dt.date.fromisoformat(rows[-1][0]) - dt.date(1970, 1, 1)).days > 10:
                out[name] = 0
            else:
                out[name] = int(fn([v for _, v in rows])[-1])
        return out

    def rate_diff(self, sym, now):
        ym = int(np.datetime64(int(now) + JST, "s").astype("datetime64[M]").astype(np.int64))
        rates = {}
        for cur, sid in TR.RATE_SID.items():
            rates[cur] = {(int(d[:4]) - 1970) * 12 + int(d[5:7]) - 1: v
                          for d, v in self.con.execute("SELECT date, value FROM macro WHERE series=?", (sid,))}
        if any(not v for v in rates.values()):
            return None
        return TR.rate_diff_month(rates, sym, ym)

    def evaluate(self, st, sym, now):
        """確定した最後の足で、シグナル・決済・条件(時刻以外)を判定する"""
        tf = st["tf"]
        b = self.bars(sym, tf)
        cx = P.Ctx(b, sym, tf)
        long, short = SIGNAL_FN[st["pattern"]](cx)
        up, dn = cx.brk[st["exit"]]
        i = len(b["ts"]) - 1
        inv = -1 if st["direction"] == "逆向き" else 1
        # 逆向きは、買いと売りのシグナル、上下のブレイクによる決済を入れ替える(検証と同じ: 向きだけ反対)
        sig_long, sig_short = (bool(long[i]), bool(short[i])) if inv == 1 else (bool(short[i]), bool(long[i]))
        ex_long, ex_short = (bool(dn[i]), bool(up[i])) if inv == 1 else (bool(up[i]), bool(dn[i]))
        dirs = T.zigzag_dir(b["bh"], b["bl"])
        htf = []
        for h in TR.HTF_OF[tf]:
            hb = self.bars(sym, h)
            htf.append(int(env.map_to_lower(b["ts"][i:], tf * 60, hb["ts"], h * 60, T.zigzag_dir(hb["bh"], hb["bl"]))[0]))
        while len(htf) < 2:
            htf.append(0)
        ev = np.array([r[0] for r in self.con.execute("SELECT ts FROM events_live ORDER BY ts")], dtype=np.int64)
        evs = int(env.event_state(b["ts"][i:], tf * 60, ev)[0]) if len(ev) else 0
        ms = self.macro_states(now)
        conds = {}
        for d in (1, -1):
            conds[d] = {"同じ足のトレンド": int(dirs[i]) * d, "上位足1のトレンド": htf[0] * d, "上位足2のトレンド": htf[1] * d,
                        "経済指標": evs, "VIX": ms["VIX"], "米実質金利": ms["米実質金利"]}
        # 約定する足の時点の状態(確定した足だけを使う): 末尾に仮の足を1本足し、その足の位置の状態を読む(その足自身は使われない)
        lb = self.bars(sym, TR.LINE_TF[tf])
        hs = P.pivot_state(np.r_[lb["bh"], lb["bh"][-1]], np.r_[lb["bl"], lb["bl"][-1]])
        ws = P.pivot_state(np.r_[b["bh"], b["bh"][-1]], np.r_[b["bl"], b["bl"][-1]])
        pv = ws["pv"][-1]
        info = {"hv": [float(v) for v in hs["hv"][-1]], "lv": [float(v) for v in hs["lv"][-1]],
                "w": float(abs(pv[-1] - pv[-2])), "atr": float(cx.atr[-1])}
        return {"long": sig_long, "short": sig_short, "ex_long": ex_long, "ex_short": ex_short, "conds": conds,
                "bar": int(b["ts"][i]), "info": info}

    @staticmethod
    def exec_conds(info, d, mid, j):
        """約定する時点の条件: 時刻・曜日・上位足ラインまでの距離・直前の波形の大きさ(検証のtrades.pyと同じ区分)"""
        hv = [v for v in info["hv"] if np.isfinite(v) and v > mid]
        lv = [v for v in info["lv"] if np.isfinite(v) and v < mid]
        line = (min(hv) if hv else np.nan) if d > 0 else (max(lv) if lv else np.nan)
        dist = (line - mid if d > 0 else mid - line) / info["w"] if info["w"] else np.nan
        wv = info["w"] / info["atr"] if info["atr"] else np.nan
        return {"時刻": j.hour, "曜日": j.weekday(),
                "上位足ラインまでの距離": int(TR.bin_code(np.array([dist]), [0.5, 1, 2])[0]),
                "直前の波形の大きさ": int(TR.bin_code(np.array([wv]), [1, 2, 4])[0])}

    def conds_ok(self, st, vals, names):
        for c, want in st["conditions"].items():
            if c in names and vals.get(c) not in want:
                return False
        return True

    # --- 約定 ---
    def enter(self, st, sym, d, now, price):
        units = st["units"] * d
        if self.cfg["mode"] == "live":
            cid = "fxr-" + st["id"][:20] + "-" + str(int(now))
            r = self.api.order_market(sym, units, cid)
            f = r.get("orderFillTransaction")
            if not f:
                self.log(now, f"{st['id']} {sym} 注文が約定しませんでした: {r.get('orderCancelTransaction', r)}")
                return
            px = float(f["price"])
            tid = str((f.get("tradeOpened") or {}).get("tradeID", f.get("id")))
        else:
            px, tid = (price["ask"] if d > 0 else price["bid"]), ""
        self.con.execute("INSERT OR REPLACE INTO bot_pos VALUES(?,?,?,?,?,?,?,?,?)",
                         (st["id"], sym, d, st["units"], int(now), px, tid, 0, self.cfg["mode"]))
        self.con.commit()
        self.log(now, f"{st['id']} {sym} {'買い' if d > 0 else '売り'} {st['units']} 約定 {px}")

    def exit(self, st, sym, pos, now, price, reason):
        d, units, ets, epx, tid = pos[2], pos[3], pos[4], pos[5], pos[6]
        if self.cfg["mode"] == "live":
            r = self.api.close_trade(tid)
            f = r.get("orderFillTransaction")
            if not f:
                self.log(now, f"{st['id']} {sym} 決済できませんでした: {r}")
                return
            px = float(f["price"])
        else:
            px = price["bid"] if d > 0 else price["ask"]
        pnl = d * (px - epx) / epx * 1e4
        self.con.execute("INSERT INTO bot_trades VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (st["id"], sym, d, units, ets, epx, int(now), px, pnl, reason, self.cfg["mode"]))
        self.con.execute("DELETE FROM bot_pos WHERE sid=? AND symbol=?", (st["id"], sym))
        self.con.commit()
        self.log(now, f"{st['id']} {sym} 決済 {px} ({reason}) 損益 {pnl:+.1f}bps")

    # --- 1回分の判定 ---
    def step(self, now):
        self.cache = {}
        if os.path.exists(O.STOP_PATH):
            self.log(now, "緊急停止中(STOPがあります)。何もしません")
            return
        sts = [s for s in self.cfg["strategies"] if s["enabled"]]
        syms = sorted({x for s in sts for x in s["symbols"]})
        if not syms:
            return
        prices = self.api.pricing(syms)
        j = jst(now)
        for st in sts:
            tf = st["tf"]
            for sym in st["symbols"]:
                try:
                    self.step_one(st, sym, tf, now, j, prices.get(sym))
                except Exception as e:  # noqa  1つの手法・銘柄の失敗で全体を止めない
                    self.log(now, f"{st['id']} {sym} エラー: {e!r}")
                    if not self.quiet:
                        traceback.print_exc()

    def step_one(self, st, sym, tf, now, j, price):
        sid = st["id"]
        b = self.bars(sym, tf)
        if len(b["ts"]) < 300:
            self.log(now, f"{sid} {sym} 足が足りません({len(b['ts'])}本)")
            return
        last = int(b["ts"][-1])
        seen = self.con.execute("SELECT bar_ts FROM bot_seen WHERE sid=? AND symbol=?", (sid, sym)).fetchone()
        pos = self.con.execute("SELECT * FROM bot_pos WHERE sid=? AND symbol=?", (sid, sym)).fetchone()
        if seen is None:                                   # 起動直後は、すでに確定していた足では売買しない
            self.con.execute("INSERT INTO bot_seen VALUES(?,?,?)", (sid, sym, last))
            self.con.commit()
        elif last > seen[0]:
            # 前の足のシグナルは、次の足の始まりでしか約定しない(日足は、その日のうち)。新しい足が来たら捨てる
            self.con.execute("DELETE FROM bot_pend WHERE sid=? AND symbol=?", (sid, sym))
            e = self.evaluate(st, sym, now)
            exiting = bool(pos and pos[7])                  # 決済を待っている保有は、決済されたものとして新規を判定する
            if pos and ((pos[2] == 1 and e["ex_long"] and not e["ex_short"]) or (pos[2] == -1 and e["ex_short"] and not e["ex_long"])):
                self.con.execute("UPDATE bot_pos SET exit_pending=1 WHERE sid=? AND symbol=?", (sid, sym))
                exiting = True
            if (not pos or exiting) and e["long"] != e["short"]:
                d = 1 if e["long"] else -1
                if self.conds_ok(st, e["conds"][d], set(TR.COND_NAMES) - set(EXEC_CONDS)):
                    expiry = last + 7 * 86400 if tf == 1440 else last + tf * 60 + 120
                    self.con.execute("INSERT OR REPLACE INTO bot_pend VALUES(?,?,?,?,?)",
                                     (sid, sym, d, expiry, json.dumps(e["info"])))
            self.con.execute("UPDATE bot_seen SET bar_ts=? WHERE sid=? AND symbol=?", (last, sid, sym))
            self.con.commit()
        if price is None or not price.get("tradeable", True):
            return                                          # 市場が閉まっている間は約定しない
        why = O.ban_reasons(now, sym, price["spread"], self.course, self.con)
        pos = self.con.execute("SELECT * FROM bot_pos WHERE sid=? AND symbol=?", (sid, sym)).fetchone()
        delayed = False
        if pos and pos[7]:
            if why and tf == 1440:
                return                                      # 日足は、決済も新規も、その日の禁止でない時間まで待つ
            if why and st["ban_exit"] == "B":
                delayed = True                              # 禁止が明けるまで待つ(この間のシグナルでは入らない)
            else:
                self.exit(st, sym, pos, now, price, "決済シグナル")
                pos = None
        if pos and st["ban_exit"] == "C" and j.hour == 3 and j.minute >= 58:
            self.exit(st, sym, pos, now, price, "4時前の強制決済")
            pos = None
        pend = self.con.execute("SELECT dir, expiry, info FROM bot_pend WHERE sid=? AND symbol=?", (sid, sym)).fetchone()
        if not pend:
            return
        d, expiry, info = pend
        drop = now > expiry or delayed or pos is not None
        if not drop and why:
            if tf == 1440:
                return                                      # 日足は、その日の禁止でない時間まで待つ
            drop = True
        if not drop:
            hv = j.hour in (9, 10, 3) or j.hour == (21 if env.us_is_dst(j.date()) else 22)
            other = self.con.execute("SELECT sid FROM bot_pos WHERE symbol=? AND sid<>?", (sym, sid)).fetchone()
            if (st["exclude_hv"] and hv) or other or not price.get("tradeable", True):
                drop = True
            elif not self.conds_ok(st, self.exec_conds(json.loads(info), d, (price["bid"] + price["ask"]) / 2, j), EXEC_CONDS):
                drop = True
            else:
                self.enter(st, sym, d, now, price)
        self.con.execute("DELETE FROM bot_pend WHERE sid=? AND symbol=?", (sid, sym))
        self.con.commit()


# ---------- 日々の更新(指標の日程・金利・VIX) ----------
def daily_refresh(log):
    for cmd in (["python", "fetch_macro.py", "run"], ["python", "fetch_rates.py", "run"], ["python", "oanda.py", "events"]):
        try:
            r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=600)
            log(f"更新 {' '.join(cmd[1:])}: {'成功' if r.returncode == 0 else '失敗 ' + r.stderr[-200:]}")
        except Exception as e:  # noqa
            log(f"更新 {' '.join(cmd[1:])}: 失敗 {e!r}")


# ---------- コマンド ----------
def cmd_check(a):
    cfg = load_strategies(a.strategies)
    print(f"mode: {cfg['mode']}  手法 {len(cfg['strategies'])}件")
    for s in cfg["strategies"]:
        print(f"  {'有効' if s['enabled'] else '無効'} {s['id']}: {s['pattern']} {s['tf']}分足 決済{s['exit']} {s['direction']} "
              f"禁止時{s['ban_exit']} {','.join(s['symbols'])} {s['units']}通貨 条件{s['conditions'] or 'なし'}"
              f"{' 高ボラ時間除外' if s['exclude_hv'] else ''}")
    return 0


def cmd_run(a):
    cfg = load_strategies(a.strategies)
    conf = O.load_conf(a.conf)
    con = open_db(a.db)
    api = O.Oanda(conf, con)
    if cfg["mode"] == "live" and conf["env"] != "live":
        print("注意: mode は live ですが、接続先はデモ(practice)です")
    bot = Bot(api, con, cfg, conf["course"])
    bot.log(time.time(), f"開始 mode={cfg['mode']} 接続先={conf['env']} 手法{len(cfg['strategies'])}件")
    last_refresh = None
    while True:
        now = time.time()
        j = jst(now)
        if j.hour == 8 and j.minute >= 10 and last_refresh != j.date():      # 売買禁止の時間に、1日1回更新する
            last_refresh = j.date()
            daily_refresh(lambda t: bot.log(time.time(), t))
        try:
            bot.cfg = load_strategies(a.strategies)       # 手法の書き換えを、止めずに反映する
            bot.step(now)
        except SystemExit as e:
            bot.log(now, f"strategies.json を読めないため、前の設定のまま続けます: {e}")
        except Exception as e:  # noqa
            bot.log(now, f"エラー(続けます): {e!r}")
        if a.once:
            return 0
        time.sleep(max(5.0, 60 - (time.time() % 60) + 5))   # 毎分5秒に判定する


def cmd_status(a):
    con = open_db(a.db)
    print("【保有中】")
    for r in con.execute("SELECT sid, symbol, dir, units, entry_ts, entry_px, exit_pending, mode FROM bot_pos"):
        print(f"  {r[0]} {r[1]} {'買い' if r[2] > 0 else '売り'} {r[3]} 約定{r[5]} ({jst(r[4]):%m/%d %H:%M}) "
              f"{'決済待ち ' if r[6] else ''}{r[7]}")
    print("【待機中の注文】")
    for r in con.execute("SELECT sid, symbol, dir, expiry FROM bot_pend"):
        print(f"  {r[0]} {r[1]} {'買い' if r[2] > 0 else '売り'} 期限{jst(r[3]):%m/%d %H:%M}")
    print("【これまでの成績】手法 銘柄: 件数 勝率 平均bps 合計bps")
    for r in con.execute("SELECT sid, symbol, mode, COUNT(*), AVG(pnl_bps>0), AVG(pnl_bps), SUM(pnl_bps) FROM bot_trades "
                         "GROUP BY sid, symbol, mode ORDER BY sid, symbol"):
        print(f"  {r[0]} {r[1]} ({r[2]}): {r[3]}件 {r[4] * 100:.0f}% {r[5]:+.1f} {r[6]:+.1f}")
    print("【直近の記録】")
    for r in list(con.execute("SELECT ts, text FROM bot_log ORDER BY rowid DESC LIMIT 10"))[::-1]:
        print(f"  {jst(r[0]):%m/%d %H:%M} {r[1]}")
    return 0


# ---------- 模擬の価格での動作確認 ----------
class FakeApi:
    """1時間足の模擬の価格から、確定した足・現在値を返す。注文は記録するだけ。"""

    def __init__(self, h1, course):
        self.h1, self.course, self.now = h1, course, 0
        self.orders = []
        import research as R
        self.R = R
        self.full = {}

    def _bars(self, sym, tf):
        if (sym, tf) not in self.full:
            m = self.h1[sym]
            self.full[(sym, tf)] = m if tf == 60 else self.R.resample(m, tf)
        return self.full[(sym, tf)]

    def candles(self, sym, tf, count=500):
        b = self._bars(sym, tf)
        k = np.searchsorted(b["ts"] + tf * 60, self.now, side="right")    # 確定時刻が今以前の足
        s = max(0, k - count)
        return [(int(b["ts"][q]), b["bo"][q], b["bh"][q], b["bl"][q], b["bc"][q],
                 b["ao"][q], b["ah"][q], b["al"][q], b["ac"][q], 0) for q in range(s, k)]

    def pricing(self, syms):
        out = {}
        for s in syms:
            m = self.h1[s]
            q = np.searchsorted(m["ts"], self.now, side="right") - 1
            if q < 0 or self.now - m["ts"][q] >= 3600:
                continue                                                    # 市場が閉まっている
            out[s] = {"bid": m["bo"][q], "ask": m["ao"][q], "spread": m["ao"][q] - m["bo"][q], "time": self.now,
                      "tradeable": True}
        return out


def make_h1(seed, t0, t1, course):
    rng = np.random.default_rng(seed)
    out = {}
    for s, p0 in (("USDJPY", 150.0), ("EURJPY", 160.0), ("EURUSD", 1.08)):
        ts = np.arange(t0, t1, 3600)
        wd, h = ((ts // 86400) + 3) % 7, (ts // 3600) % 24
        ts = ts[(wd < 4) | ((wd == 4) & (h < 21)) | ((wd == 6) & (h >= 22))]
        mid = p0 * np.exp(np.cumsum(rng.normal(0, 0.0015, len(ts))))
        o = np.r_[p0, mid[:-1]]
        hi = np.maximum(o, mid) * (1 + np.abs(rng.normal(0, 0.0008, len(ts))))
        lo = np.minimum(o, mid) * (1 - np.abs(rng.normal(0, 0.0008, len(ts))))
        sp = O.BASE_SPREAD[course][s]
        out[s] = {"ts": ts, "t0": ts, "bo": o - sp / 2, "bh": hi - sp / 2, "bl": lo - sp / 2, "bc": mid - sp / 2,
                  "ao": o + sp / 2, "ah": hi + sp / 2, "al": lo + sp / 2, "ac": mid + sp / 2}
    return out


def backtest_trades(h1, sym, st, t_start):
    """検証(trades.py)と同じ関数で売買を作る(条件は、シグナルの足での判定でシグナルを絞る)"""
    m = h1[sym]
    tf = st["tf"]
    import research as R
    b = m if tf == 60 else R.resample(m, tf)
    n = len(b["ts"])
    cx = P.Ctx(b, sym, tf)
    long, short = SIGNAL_FN[st["pattern"]](cx)
    up, dn = cx.brk[st["exit"]]
    if st["direction"] == "逆向き":
        long, short, up, dn = short, long, dn, up
    if "上位足1のトレンド" in st["conditions"]:
        h = TR.HTF_OF[tf][0]
        hb = R.resample(m, h)
        hd = env.map_to_lower(b["ts"], tf * 60, hb["ts"], h * 60, T.zigzag_dir(hb["bh"], hb["bl"]))
        want = st["conditions"]["上位足1のトレンド"]
        long = long & np.isin(hd * 1, want)
        short = short & np.isin(hd * -1, want)
    tm = TR.exec_view(b, tf, {60: m}, np.array([], dtype=np.int64))
    c = st["conditions"]
    if "上位足ラインまでの距離" in c or "直前の波形の大きさ" in c:
        upl, dnl = TR.line_view(b, R.resample(m, TR.LINE_TF[tf]), tm["mid"])
        w, atr = TR.wave_view(cx)
        nx = lambda a: np.r_[a[1:], np.nan]                                  # シグナルの足iに、約定の足i+1の値を並べる
        okl = np.ones(n, bool)
        oks = np.ones(n, bool)
        if "上位足ラインまでの距離" in c:
            okl &= np.isin(TR.bin_code(nx((upl - tm["mid"]) / w), [0.5, 1, 2]), c["上位足ラインまでの距離"])
            oks &= np.isin(TR.bin_code(nx((tm["mid"] - dnl) / w), [0.5, 1, 2]), c["上位足ラインまでの距離"])
        if "直前の波形の大きさ" in c:
            wb = np.isin(TR.bin_code(nx(w / atr), [1, 2, 4]), c["直前の波形の大きさ"])
            okl &= wb
            oks &= wb
        long, short = long & okl, short & oks
    force = np.r_[tm["night"][1:] & ~tm["night"][:-1], False]
    tr = TR.simulate(long, short, dn, up, tm["ban"], TR.next_ok(tm["ban"]), force, st["ban_exit"], n)
    if not tr:
        return []
    a = np.array(tr, dtype=np.int64)
    tx, _ = TR.exit_points(tm, a[:, 2], a[:, 4], st["ban_exit"], tf, TR.h1_view({60: m}, np.array([], dtype=np.int64)))
    return sorted((int(d), int(tm["t0"][e]), int(t)) for (d, e), t in zip(a[:, :2], tx) if tm["t0"][e] > t_start)


def cmd_selftest(_a):
    import tempfile
    import shutil
    tmp = tempfile.mkdtemp()
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}")

    t0 = int(dt.datetime(2023, 9, 1, tzinfo=dt.timezone.utc).timestamp())
    t_start = int(dt.datetime(2025, 2, 3, tzinfo=dt.timezone.utc).timestamp())
    t_end = int(dt.datetime(2025, 5, 30, tzinfo=dt.timezone.utc).timestamp())
    h1 = make_h1(1, t0, t_end + 86400 * 3, "pro")
    cases = [
        {"id": "a60", "pattern": "高値安値ブレイク実体", "tf": 60, "exit": "実体", "direction": "元の向き", "ban_exit": "A",
         "symbols": ["USDJPY"], "units": 1000},
        {"id": "b60", "pattern": "高値安値ブレイク実体", "tf": 60, "exit": "ヒゲ", "direction": "逆向き", "ban_exit": "B",
         "symbols": ["EURJPY"], "units": 1000},
        {"id": "c60", "pattern": "高値安値ブレイク実体", "tf": 60, "exit": "実体", "direction": "元の向き", "ban_exit": "C",
         "symbols": ["EURUSD"], "units": 1000},
        {"id": "b240", "pattern": "高値安値ブレイク実体", "tf": 240, "exit": "実体", "direction": "元の向き", "ban_exit": "B",
         "symbols": ["USDJPY"], "units": 1000, "conditions": {"上位足1のトレンド": [1]}},
        {"id": "d1440", "pattern": "高値安値ブレイク実体", "tf": 1440, "exit": "ヒゲ", "direction": "元の向き", "ban_exit": "B",
         "symbols": ["EURJPY"], "units": 1000},
        {"id": "line60", "pattern": "高値安値ブレイク実体", "tf": 60, "exit": "実体", "direction": "逆向き", "ban_exit": "A",
         "symbols": ["EURUSD"], "units": 1000, "conditions": {"上位足ラインまでの距離": [1, 2, 3], "直前の波形の大きさ": [1, 2]}},
        {"id": "line240", "pattern": "高値安値ブレイク実体", "tf": 240, "exit": "ヒゲ", "direction": "逆向き", "ban_exit": "B",
         "symbols": ["EURJPY"], "units": 1000, "conditions": {"上位足ラインまでの距離": [0, 1, 9], "直前の波形の大きさ": [1, 2, 3]}},
    ]
    for cs in cases:
        cs.setdefault("conditions", {})
        cs.setdefault("exclude_hv", False)
        cs.setdefault("enabled", True)
        con = open_db(os.path.join(tmp, f"{cs['id']}.sqlite"))
        api = FakeApi(h1, "pro")
        bot = Bot(api, con, {"mode": "paper", "strategies": [cs]}, "pro", quiet=True)
        now = t_start
        while now < t_end:                     # 毎時0分30秒と、毎日3時58分30秒(日本時間)に判定する
            for t in (now + 30, now + 3600 - 90):
                if t == now + 3600 - 90 and jst(t).hour != 3:
                    continue
                api.now = t
                bot.step(t)
            now += 3600
        got = sorted((d, (ets // 3600) * 3600, (xts // 3600) * 3600 + (3600 if r.startswith("4時前") else 0))
                     for d, ets, xts, r in con.execute("SELECT dir, entry_ts, exit_ts, reason FROM bot_trades"))
        allw = backtest_trades(h1, cs["symbols"][0], cs, 0)
        # 起動前から検証側が保有していた売買が終わるまで(本体は起動時に保有なしで始まる)と、最後は比べない
        lo = max([t_start + 3 * 86400] + [w[2] for w in allw if w[1] < t_start + 3 * 86400 < w[2] or w[1] < t_start < w[2]])
        hi = t_end - 3600
        want = [w for w in allw if lo <= w[1] and w[2] < hi]
        got = [g for g in got if lo <= g[1] and g[2] < hi]
        miss = sorted(set(want) ^ set(got))
        check(f"{cs['id']}: 検証と同じ売買になる(検証{len(want)}件 / 本体{len(got)}件 / 違い{len(miss)}件)",
              len(want) > 3 and not miss)
        if miss:
            for x in miss[:5]:
                print("     違い:", x[0], jst(x[1]).strftime("%m/%d %H:%M"), jst(x[2]).strftime("%m/%d %H:%M"),
                      "検証のみ" if x in want else "本体のみ")
        con.close()
    # 売買禁止・緊急停止・設定の誤り
    con = open_db(os.path.join(tmp, "x.sqlite"))
    api = FakeApi(h1, "pro")
    st = dict(cases[0], symbols=["USDJPY"])
    bot = Bot(api, con, {"mode": "paper", "strategies": [st]}, "pro", quiet=True)
    open(O.STOP_PATH + ".selftest", "w").close()
    real = O.STOP_PATH
    O.STOP_PATH = O.STOP_PATH + ".selftest"
    api.now = t_start + 30
    bot.step(api.now)
    check("STOPがあると何もしない", con.execute("SELECT COUNT(*) FROM bot_seen").fetchone()[0] == 0)
    os.remove(O.STOP_PATH)
    O.STOP_PATH = real
    p = os.path.join(tmp, "s.json")
    json.dump({"mode": "paper", "strategies": [dict(st, pattern="存在しない手法", tf=30)]}, open(p, "w"))
    try:
        load_strategies(p)
        check("strategies.jsonの誤りを見つける", False)
    except SystemExit as e:
        check("strategies.jsonの誤りを見つける", "pattern" in str(e) and "tf" in str(e))
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print("結果: " + ("全て正常" if ok else "異常あり"))
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--conf")
    p.add_argument("--db")
    p.add_argument("--strategies")
    sub = p.add_subparsers(dest="cmd", required=True)
    for n in ("selftest", "check", "status"):
        sub.add_parser(n)
    r = sub.add_parser("run")
    r.add_argument("--once", action="store_true")
    a = p.parse_args()
    sys.exit({"selftest": cmd_selftest, "check": cmd_check, "run": cmd_run, "status": cmd_status}[a.cmd](a))


if __name__ == "__main__":
    main()
