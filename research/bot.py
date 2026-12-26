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

日足の2つの手法(strategies.json の "daily"。決まりは daily_pf.py の冒頭と同じで、selftestで検証と日ごとの向きの一致を確かめる):
  - 手法A: 日足の包み足のうち、スワップの向き(前月の3か月金利)と同じものだけ。決済は「日数」(保有日数後の約定時刻) /
    「ヒゲ」「実体」(確定した日足が反対側へブレイクしたら次の約定日) / 「ヒゲか日数」「実体か日数」(早いほう)。
  - 手法B: 長期金利の差の向き(2か月前までの10年金利)に保有。VIX(2日前の米国日付までの終値)が上限(既定20)以上の日は持たない。
  - 毎日、その日の売買禁止でない最初の時間(通常9時)に、銘柄ごとに1回だけ判定・約定する。
  - 年末年始(12/24〜1/3)はノーポジション(その前の最後の約定日に全て決済)。毎日4〜9時・指標の時刻は持ち越す。
  - 同じ銘柄のA・Bは同時に持てるが、逆向きにはしない(Aの保有と逆のBは持たない。Bの保有と逆のAの合図は見送る)。
    注文は銘柄ごとに差し引きの1つにまとめ、決済を先に当てる(REDUCE_FIRST)。daily の銘柄を他の有効な手法で売買しないこと。
  - 量: 重み1 = 時価評価額(NAV)×倍率÷6 を円換算した通貨数。Aは約定時に決め、Bは毎日目標と比べて「調整の幅」以上ずれたら合わせる。
    建玉の円換算×証拠金率÷NAV(清算割合)が上限(既定50%)を超える新しい建玉は減らす。
  - 金利・VIXは macro_live 表(daily_pf.py fetch で取得。毎日8時台に自動で更新)を使う。VIXが10日以上古いときは手法Bを持たない。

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
import carry_trend as CT
import daily_pf as DP
import notify as NT
import longterm as LT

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
    if "daily" in cfg:
        cfg["daily"] = DP.with_default(cfg["daily"])
        errs += DP.check_cfg(cfg["daily"])
        if cfg["daily"]["enabled"]:
            both = {x for s in cfg.get("strategies", []) if s.get("enabled", True) for x in s.get("symbols", [])} & set(cfg["daily"]["symbols"])
            if both:
                errs.append(f"daily と同じ銘柄({','.join(sorted(both))})を、有効な他の手法でも売買しています(注文の差し引きが崩れるため不可)")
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
    CREATE TABLE IF NOT EXISTS macro_live(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date));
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
        self.pf = DailyPF(self)

    def log(self, now, text):
        self.con.execute("INSERT INTO bot_log VALUES(?,?)", (int(now), text))
        self.con.commit()
        if not self.quiet:
            print(f"{jst(now):%m/%d %H:%M} {text}", flush=True)
            kind = NT.classify(text)
            if kind:
                NT.send(f"{jst(now):%m/%d %H:%M} {text}", important=(kind == "重要"), now=now)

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
        syms = {x for s in sts for x in s["symbols"]}
        dly = self.cfg.get("daily")
        if dly and dly["enabled"]:
            syms |= set(dly["symbols"]) | {x[:3] + "JPY" for x in dly["symbols"]}    # 円への換算に使う組も
        syms = sorted(syms & set(TR.SYMS))
        if not syms:
            return
        prices = self.api.pricing(syms)
        self.pf.step(now, prices)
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


# ---------- 日足の2つの手法(手法A: 包み足×スワップの向き / 手法B: 長期金利の差×VIX) ----------
class DailyPF:
    """毎日、その日の売買禁止でない最初の時間(通常9時)に、銘柄ごとに1回だけ判定・約定する。
    決まりは daily_pf.py の docstring と同じ(検証の positions と、ここを別々に書き、selftestで一致を確かめる)。
    量: 重み1 = 時価評価額(NAV)×倍率÷6 を円で持つ通貨数。Aは約定時に決め、Bは毎日目標と比べ、調整の幅以上ずれたら合わせる。
    同じ銘柄の手法A・Bの注文は、差し引きの1つの注文で送る(両建てにならないよう、決済を先に当てる)。"""

    def __init__(self, bot):
        self.bot = bot
        con = bot.con
        con.executescript("""
        CREATE TABLE IF NOT EXISTS pf_pos(kind TEXT, symbol TEXT, dir INTEGER, units INTEGER, entry_ts INTEGER, entry_px REAL,
            sig_bar INTEGER, PRIMARY KEY(kind, symbol));
        CREATE TABLE IF NOT EXISTS pf_state(symbol TEXT PRIMARY KEY, done_bar INTEGER, last_exit_bar INTEGER);
        CREATE TABLE IF NOT EXISTS pf_trades(kind TEXT, symbol TEXT, dir INTEGER, units INTEGER, entry_ts INTEGER, entry_px REAL,
            exit_ts INTEGER, exit_px REAL, pnl_bps REAL, reason TEXT, mode TEXT);
        CREATE TABLE IF NOT EXISTS pf_fills(ts INTEGER, symbol TEXT, units INTEGER, px REAL, mode TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS pf_day(symbol TEXT, sig_bar INTEGER, ts INTEGER, a_dir INTEGER, b_dir INTEGER,
            a_units INTEGER, b_units INTEGER, nav REAL, note TEXT, PRIMARY KEY(symbol, sig_bar));
        CREATE TABLE IF NOT EXISTS macro_live(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date));
        """)
        self.inputs = None

    def load_inputs(self):
        """3か月金利・10年金利・VIX(macro_live を優先し、なければ macro)"""
        con = self.bot.con
        vals = {}
        for tbl in ("macro", "macro_live"):
            for s, d, v in con.execute(f"SELECT series, date, value FROM {tbl}"):
                vals[(s, d)] = v

        def monthly(sids):
            out = {}
            for cur, sid in sids.items():
                out[cur] = {(int(d[:4]) - 1970) * 12 + int(d[5:7]) - 1: v for (s, d), v in vals.items() if s == sid}
            return out
        vx = sorted(((dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days, v) for (s, d), v in vals.items() if s == "VIXCLS")
        return (monthly(CT.RATE_SID), monthly(LT.Y10), np.array([d for d, _ in vx], dtype=np.int64),
                np.array([v for _, v in vx], dtype=np.float64))

    def daily(self, sym):
        k = ("pf", sym)
        if k not in self.bot.cache:
            rows = self.bot.api.candles(sym, 1440, 400)
            a = np.array(rows, dtype=np.float64).reshape(-1, 10)
            b = {"ts": a[:, 0].astype(np.int64)}
            for j, n in enumerate(("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac")):
                b[n] = a[:, j + 1]
            b["t0"] = b["ts"]
            self.bot.cache[k] = b
        return self.bot.cache[k]

    @staticmethod
    def jpy_per_base(sym, prices):
        base = sym[:3] + "JPY"
        p = prices.get(sym if sym.endswith("JPY") else base)
        return None if p is None else (p["bid"] + p["ask"]) / 2

    def step(self, now, prices):
        d = self.bot.cfg.get("daily")
        if not d or not d["enabled"]:
            return
        self.inputs = None
        for sym in d["symbols"]:
            try:
                self.step_one(d, sym, now, prices)
            except Exception as e:  # noqa
                self.bot.log(now, f"日足 {sym} エラー: {e!r}")
                if not self.bot.quiet:
                    traceback.print_exc()

    def step_one(self, d, sym, now, prices):
        con, bot = self.bot.con, self.bot
        p = prices.get(sym)
        if p is None or not p.get("tradeable", True):
            return
        b = self.daily(sym)
        if len(b["ts"]) < 3:
            return
        S = int(b["ts"][-1])                                   # 最後に確定した日足(合図の足)
        st = con.execute("SELECT done_bar, last_exit_bar FROM pf_state WHERE symbol=?", (sym,)).fetchone()
        if st is None:                                        # 起動直後: 次の日足から判定する
            con.execute("INSERT INTO pf_state VALUES(?,?,?)", (sym, S, -1))
            con.commit()
            return
        done, last_exit = st
        if S <= done:
            return
        if O.ban_reasons(now, sym, p["spread"], bot.course, con):
            return                                            # その日の売買禁止でない時間まで待つ
        conv = self.jpy_per_base(sym, prices)
        if conv is None:
            return
        if self.inputs is None:
            self.inputs = self.load_inputs()
        rates, y10, vd, vv = self.inputs
        dn = (int(now) + JST - 5 * 3600) // 86400              # この日の足の日付(約定は9時〜翌4時の間)
        if DP.is_ye(np.array([dn]))[0]:
            return                                            # 年末年始の日付の足では約定しない(翌0時以降にずれ込んでも)
        nxt = dn + 1
        while ((nxt + 3) % 7) >= 5:                            # 次の平日
            nxt += 1
        flat = bool(DP.is_ye(np.array([nxt]))[0])
        ym = DP.month_of(dn)
        ca, cb = d["A"], d["B"]
        notes = []
        pos = {r[0]: r for r in con.execute("SELECT * FROM pf_pos WHERE symbol=?", (sym,))}
        newA, newB = pos.get("A"), pos.get("B")
        a_dir = newA[2] if newA else 0
        # 1) 手法Aの決済(保有日数が来たか、年末年始の前)
        closeA = False
        cx = None
        if newA:
            cnt = int(((b["ts"] > newA[6]) & (b["ts"] <= S)).sum())
            bk, use_days = DP.a_exit_kind(ca)
            brk = False
            if bk:
                cx = P.Ctx(b, sym, 1440)
                b_up, b_dn = cx.brk[bk]
                brk = DP.broke_against(newA[2], b_up[-1], b_dn[-1])
            days_up = use_days and cnt >= ca["保有日数"]
            trl = False
            if ca["決済"] == "追いかけ":
                cx = cx or P.Ctx(b, sym, 1440)
                ks = int(np.searchsorted(b["ts"], newA[6]))    # 合図の足
                if ks < len(b["ts"]) and int(b["ts"][ks]) == int(newA[6]):
                    mc = (b["bc"] + b["ac"]) / 2
                    _, line, trl = DP.trail_state(newA[2], mc, ks + 1, len(b["ts"]) - 1, cx.atr[ks], ca["ATR倍"])
            if flat or days_up or brk or trl:
                closeA, a_dir, last_exit = True, 0, S         # 決済の日の合図(足S)は使わない
                notes.append("A決済" + ("(年末年始の前)" if flat else ("(ブレイク)" if brk else
                                                              ("(最も有利な終値から戻した)" if trl else f"({cnt}日)"))))
        # 2) 手法Bの向き
        tb = 0
        if cb["enabled"] and not flat:
            v, vday = DP.vix_at(vd, vv, dn)
            if vday is not None and dn - 2 - vday > 10:
                notes.append(f"VIXが古い({vday}日)ため持たない")
            elif not (v >= cb["VIX上限"]):
                tb = DP.y10_dir(y10, sym, ym)
        if a_dir and tb == -a_dir:
            tb = 0
            notes.append("Aと逆向きのためBは持たない")
        # 3) 手法Aの新規(前の決済の日までの合図は使わない)
        openA = 0
        if ca["enabled"] and not a_dir and not flat and S > last_exit:
            lg, sh = DP.SIG_ENGULF(cx or P.Ctx(b, sym, 1440))
            sig = 1 if (lg[-1] and not sh[-1]) else (-1 if (sh[-1] and not lg[-1]) else 0)
            if sig and DP.carry_dir(rates, sym, ym) == sig:
                if tb == -sig:
                    notes.append("Bと逆向きのためAは見送り")
                else:
                    openA = sig
        # 量
        nav = float(bot.api.summary()["NAV"])
        unit = nav * d["倍率"] / 6 / conv                      # 重み1の通貨数
        curA = (newA[2] * newA[3]) if (newA and not closeA) else 0
        tgtA = curA if not openA else openA * int(unit * ca["重み"])
        curB = (newB[2] * newB[3]) if newB else 0
        want = int(unit * cb["重み"])
        if tb == 0:
            tgtB = 0
        elif newB and newB[2] == tb and abs(newB[3] - want) < d["調整の幅"] * want:
            tgtB = curB                                       # ずれが小さいので変えない
        else:
            tgtB = tb * want
        # 証拠金の確認(建玉を増やす場合だけ): 清算割合の上限を超えるなら、新しい分を減らす
        old_net = ((newA[2] * newA[3]) if newA else 0) + curB
        new_net = tgtA + tgtB
        if abs(new_net) > abs(old_net):
            other = 0.0
            for s2, dd, uu in con.execute("SELECT symbol, dir, units FROM pf_pos WHERE symbol<>?", (sym,)):
                c2 = self.jpy_per_base(s2, prices)
                other += abs(dd * uu) * (c2 or 0)
            lim = d["清算割合の上限"] * nav / d["証拠金率"]        # 持ってよい建玉の円換算の合計
            room = max(0.0, lim - other)
            if abs(new_net) * conv > room:
                allowed = room / conv                         # この銘柄で持ってよい通貨数
                if tgtB != curB:
                    tgtB = int(np.sign(tgtB)) * min(abs(tgtB), int(allowed))
                if openA:
                    tgtA = openA * max(0, min(abs(tgtA), int(allowed - abs(tgtB))))
                notes.append(f"清算割合の上限のため量を減らした(上限{int(allowed)}通貨)")
                new_net = tgtA + tgtB
        delta = new_net - old_net
        px = None
        if delta:
            px = self.fill(sym, delta, now, p, ",".join(notes))
            if px is None:
                return                                         # 約定しなければ、次の判定でやり直す
        else:
            px = (p["bid"] + p["ask"]) / 2
        # 記録(手法ごと)
        if closeA:
            self.close_rec("A", sym, newA, now, px, notes[0])
        if openA and tgtA:
            con.execute("INSERT OR REPLACE INTO pf_pos VALUES(?,?,?,?,?,?,?)", ("A", sym, openA, abs(tgtA), int(now), px, S))
        if newB and (tgtB == 0 or newB[2] != np.sign(tgtB)):
            self.close_rec("B", sym, newB, now, px, "向きの変化・VIX・年末年始")
        if tgtB and not (newB and newB[2] == np.sign(tgtB)):
            con.execute("INSERT OR REPLACE INTO pf_pos VALUES(?,?,?,?,?,?,?)", ("B", sym, int(np.sign(tgtB)), abs(tgtB), int(now), px, S))
        elif tgtB and tgtB != curB:
            con.execute("UPDATE pf_pos SET units=? WHERE kind='B' AND symbol=?", (abs(tgtB), sym))
        ad = int(np.sign(tgtA)) if openA else (newA[2] if (newA and not closeA) else 0)
        con.execute("INSERT OR REPLACE INTO pf_day VALUES(?,?,?,?,?,?,?,?,?)",
                    (sym, S, int(now), ad, int(np.sign(tgtB)), abs(tgtA) if ad else 0, abs(tgtB), nav, ",".join(notes)))
        con.execute("UPDATE pf_state SET done_bar=?, last_exit_bar=? WHERE symbol=?", (S, last_exit, sym))
        con.commit()

    def fill(self, sym, units, now, p, note):
        bot = self.bot
        if bot.cfg["mode"] == "live":
            r = bot.api.order_market(sym, units, "fxr-pf-" + sym + "-" + str(int(now)), position_fill="REDUCE_FIRST")
            f = r.get("orderFillTransaction")
            if not f:
                bot.log(now, f"日足 {sym} 注文{units:+d}が約定しませんでした: {r.get('orderCancelTransaction', r)}")
                return None
            px = float(f["price"])
        else:
            px = p["ask"] if units > 0 else p["bid"]
        bot.con.execute("INSERT INTO pf_fills VALUES(?,?,?,?,?,?)", (int(now), sym, int(units), px, bot.cfg["mode"], note))
        bot.log(now, f"日足 {sym} {'買い' if units > 0 else '売り'} {abs(units)} 約定 {px} {note}")
        return px

    def close_rec(self, kind, sym, row, now, px, reason):
        d, units, ets, epx = row[2], row[3], row[4], row[5]
        pnl = d * (px - epx) / epx * 1e4
        self.bot.con.execute("INSERT INTO pf_trades VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                             (kind, sym, d, units, ets, epx, int(now), px, pnl, reason, self.bot.cfg["mode"]))
        self.bot.con.execute("DELETE FROM pf_pos WHERE kind=? AND symbol=?", (kind, sym))


# ---------- 日々の更新(指標の日程・金利・VIX) ----------
def report_day(j):
    """毎日の報告を送る日か(j: 日本時間の日時)。土日と年末年始(12/24〜1/3)は売買しないため送らない"""
    dn = (j.date() - dt.date(1970, 1, 1)).days
    return j.weekday() < 5 and not bool(DP.is_ye(dn))


def daily_report(bot, api, now):
    """毎日9時半の報告: 時価評価額・保有・この24時間の約定・失敗"""
    con = bot.con
    try:
        s = api.summary()
        nav = f"時価評価額 {float(s['NAV']):,.0f}円(含み損益 {float(s.get('unrealizedPL', 0)):+,.0f}円)"
    except Exception as e:  # noqa
        nav = f"口座の情報を取れません: {e!r}"
    pos = [f"{r[1]} 手法{r[0]} {'買い' if r[2] > 0 else '売り'}{r[3]}" for r in
           con.execute("SELECT kind, symbol, dir, units FROM pf_pos ORDER BY symbol, kind")]
    since = int(now) - 86400
    fills = con.execute("SELECT COUNT(*) FROM pf_fills WHERE ts>=?", (since,)).fetchone()[0]
    bad = con.execute("SELECT COUNT(*) FROM bot_log WHERE ts>=? AND (text LIKE '%エラー%' OR text LIKE '%失敗%' "
                      "OR text LIKE '%約定しませんでした%')", (since,)).fetchone()[0]
    return (f"mode={bot.cfg['mode']} {nav}\n保有: {'、'.join(pos) if pos else 'なし'}\n"
            f"この24時間: 約定{fills}回・エラーや失敗{bad}件")


def daily_refresh(log):
    for cmd in (["python", "fetch_macro.py", "run"], ["python", "fetch_rates.py", "run"], ["python", "oanda.py", "events"],
                ["python", "daily_pf.py", "fetch"]):
        try:
            r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=600)
            log(f"更新 {' '.join(cmd[1:])}: {'成功' if r.returncode == 0 else '失敗 ' + r.stderr[-200:]}")
        except Exception as e:  # noqa
            log(f"更新 {' '.join(cmd[1:])}: 失敗 {e!r}")


# ---------- コマンド ----------
def cmd_check(a):
    cfg = load_strategies(a.strategies)
    print(f"mode: {cfg['mode']}  手法 {len(cfg['strategies'])}件")
    d = cfg.get("daily")
    if d:
        print(f"  {'有効' if d['enabled'] else '無効'} 日足の手法: 倍率{d['倍率']} 証拠金率{d['証拠金率']} 清算割合の上限{d['清算割合の上限']} "
              f"調整の幅{d['調整の幅']} {','.join(d['symbols'])}")
        print(f"    手法A(包み足×スワップの向き): {'有効' if d['A']['enabled'] else '無効'} 決済{d['A']['決済']} "
              f"保有{d['A']['保有日数']}日 重み{d['A']['重み']}")
        print(f"    手法B(長期金利の差×VIX): {'有効' if d['B']['enabled'] else '無効'} VIX{d['B']['VIX上限']}未満 重み{d['B']['重み']}")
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
    last_refresh = last_report = None
    while True:
        now = time.time()
        j = jst(now)
        if (j.hour, j.minute) >= (9, 30) and last_report != j.date():                # 毎日の状況報告(届かなければ止まっている)
            last_report = j.date()
            if report_day(j):                                              # 土日・年末年始は送らない
                NT.send(daily_report(bot, api, now), title="FXボット 毎日の報告", now=now)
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
    if con.execute("SELECT name FROM sqlite_master WHERE name='pf_pos'").fetchone():
        print("【日足の手法 保有中】")
        for r in con.execute("SELECT kind, symbol, dir, units, entry_ts, entry_px FROM pf_pos ORDER BY symbol, kind"):
            print(f"  手法{r[0]} {r[1]} {'買い' if r[2] > 0 else '売り'} {r[3]} 約定{r[5]} ({jst(r[4]):%m/%d %H:%M})")
        print("【日足の手法 これまでの成績】手法 銘柄: 件数 勝率 平均bps 合計bps")
        for r in con.execute("SELECT kind, symbol, mode, COUNT(*), AVG(pnl_bps>0), AVG(pnl_bps), SUM(pnl_bps) FROM pf_trades "
                             "GROUP BY kind, symbol, mode ORDER BY kind, symbol"):
            print(f"  手法{r[0]} {r[1]} ({r[2]}): {r[3]}件 {r[4] * 100:.0f}% {r[5]:+.1f} {r[6]:+.1f}")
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

    def summary(self):
        return {"NAV": "10000000", "balance": "10000000", "currency": "JPY"}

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
    for s, p0 in (("USDJPY", 150.0), ("EURJPY", 160.0), ("EURUSD", 1.08), ("GBPJPY", 190.0), ("AUDJPY", 100.0), ("GBPUSD", 1.27)):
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


def selftest_daily(h1, tmp, check):
    ok = True
    for ex, nd in (("日数", 2), ("実体", 2), ("ヒゲか日数", 5), ("追いかけ", 40)):
        ok &= selftest_daily_one(h1, tmp, check, ex, nd)
    return ok


def selftest_daily_one(h1, tmp, check, exit_kind, hold_days):
    """日足の手法: 模擬の価格・金利・VIXで本体を毎時動かし、検証(daily_pf.positions)と日ごとの向きが一致するかを確かめる"""
    import research as R
    rng = np.random.default_rng(7)
    con = open_db(os.path.join(tmp, f"pf_{exit_kind}.sqlite"))
    rows = []
    months = [(y, m) for y in range(2022, 2026) for m in range(1, 13)]
    for cur, base in (("USD", 3.0), ("JPY", 2.8), ("EUR", 3.1), ("GBP", 2.9), ("AUD", 3.0)):
        for sids in (CT.RATE_SID, LT.Y10):                  # 通貨どうしの金利が近く、向きがときどき入れ替わる
            v = base + np.cumsum(rng.normal(0, 0.25, len(months)))
            rows += [(sids[cur], f"{y}-{m:02d}-01", float(x)) for (y, m), x in zip(months, v)]
    d0 = dt.date(2023, 6, 1)
    days = [d0 + dt.timedelta(days=k) for k in range(800)]
    days = [x for x in days if x.weekday() < 5]
    vix = 19 + np.cumsum(rng.normal(0, 0.6, len(days))) * 0.5
    vix = 19 + (vix - vix.mean())
    rows += [("VIXCLS", x.isoformat(), float(v)) for x, v in zip(days, vix)]
    con.executemany("INSERT INTO macro_live VALUES(?,?,?)", rows)
    con.commit()
    cfg = {"mode": "paper", "strategies": [], "daily": DP.with_default({"A": {"決済": exit_kind, "保有日数": hold_days}})}
    api = FakeApi(h1, "pro")
    bot = Bot(api, con, cfg, "pro", quiet=True)
    t_s = int(dt.datetime(2024, 10, 1, tzinfo=dt.timezone.utc).timestamp())
    t_e = int(dt.datetime(2025, 3, 31, tzinfo=dt.timezone.utc).timestamp())
    for t in range(t_s, t_e, 3600):
        api.now = t + 30
        bot.step(api.now)
    rates, y10, vd, vv = bot.pf.load_inputs()
    bad = n_days = n_a = n_bchg = n_skip = 0
    for sym in cfg["daily"]["symbols"]:
        m = h1[sym]
        b = R.resample(m, 1440)
        tm = TR.exec_view(b, 1440, {60: m, 1440: b}, np.array([], dtype=np.int64))
        pa, pb, ok = DP.positions(b, tm, sym, rates, y10, vd, vv, cfg["daily"])
        got = {int(np.searchsorted(b["ts"], S)) + 1: (a, bb, note) for S, a, bb, note in
               con.execute("SELECT sig_bar, a_dir, b_dir, note FROM pf_day WHERE symbol=? ORDER BY sig_bar", (sym,))}
        # 起動前から検証側が持っていた手法Aが終わる(2日続けて持っていない)まで比べない
        first = next(k + 1 for k in range(min(got) + 1, len(pa)) if pa[k] == 0 and pa[k - 1] == 0)
        want_days = [i for i in range(first, len(b["ts"])) if ok[i] and t_s <= tm["t0"][i] < t_e - 86400]
        got_days = [i for i in got if i >= first and tm["t0"][i] < t_e - 86400]
        if sorted(want_days) != sorted(got_days):
            bad += 1
            print(f"     {sym}: 約定した日が違う 検証{len(want_days)} / 本体{len(got_days)}")
            for i in sorted(set(want_days) ^ set(got_days))[:3]:
                print(f"       {jst(int(tm['t0'][i])):%Y/%m/%d %H:%M} {'検証のみ' if i in want_days else '本体のみ'} ban={bool(tm['ban'][i])}")
        for i in want_days:
            if i not in got:
                continue
            n_days += 1
            a, bb, note = got[i]
            if (a, bb) != (int(np.sign(pa[i])), int(np.sign(pb[i]))):
                bad += 1
                if bad <= 8:
                    print(f"     違い {sym} {jst(int(tm['t0'][i])):%Y/%m/%d}: 検証 A{int(np.sign(pa[i])):+d} B{int(np.sign(pb[i])):+d} / "
                          f"本体 A{a:+d} B{bb:+d} {note}")
            n_a += int(a != 0 and np.sign(pa[i - 1]) != a)
            n_bchg += int(np.sign(pb[i - 1]) != bb)
            n_skip += int("逆向き" in (note or ""))
    check(f"日足の手法(A決済{exit_kind}・{hold_days}日): 検証と日ごとの向きが一致する({n_days}日・6組 / 違い{bad}件。Aの新規{n_a}回・Bの切り替え{n_bchg}回・"
          f"逆向きの見送り{n_skip}回)", bad == 0 and n_a > 10 and n_bchg > 10 and n_skip > 0)
    # 年末年始: 12/24の前の最後の約定日で全て決済し、1/3まで約定しない
    ye0 = int(dt.datetime(2024, 12, 23, 15, tzinfo=dt.timezone.utc).timestamp())      # 日本時間12/24 0時
    ye1 = int(dt.datetime(2025, 1, 3, 15, tzinfo=dt.timezone.utc).timestamp())        # 日本時間1/4 0時
    last = {r[0]: (r[1], r[2]) for r in con.execute(
        "SELECT symbol, a_dir, b_dir FROM pf_day WHERE ts<? AND ts=(SELECT MAX(ts) FROM pf_day p WHERE p.symbol=pf_day.symbol AND p.ts<?)",
        (ye0, ye0))}
    before = con.execute("SELECT COUNT(*) FROM pf_day WHERE ts BETWEEN ? AND ? AND (a_dir<>0 OR b_dir<>0)",
                         (ye0 - 6 * 86400, ye0 - 2 * 86400)).fetchone()[0]
    inside = con.execute("SELECT COUNT(*) FROM pf_fills WHERE ts BETWEEN ? AND ?", (ye0, ye1 + 86400)).fetchone()[0]
    check(f"日足の手法: 年末年始の前日に全て決済し、期間中は約定しない(直前の保有{before}件 / 最後の日の保有"
          f"{sum(1 for v in last.values() if v != (0, 0))}組 / 期間中の約定{inside}回)",
          before > 0 and len(last) == 6 and all(v == (0, 0) for v in last.values()) and inside == 0)
    # 量: 重み1 = NAV×倍率÷6 の円換算
    pr = api.pricing(["USDJPY"])["USDJPY"]
    unit = 10000000 / 6 / ((pr["bid"] + pr["ask"]) / 2)
    us = [u for (u,) in con.execute("SELECT units FROM pf_pos WHERE symbol='USDJPY'")]
    check(f"日足の手法: 量が資金×倍率÷6の円換算に近い(USDJPY 重み1={unit:,.0f}通貨 / 保有{us})",
          all(abs(u - unit) / unit < 0.15 for u in us))
    # 両建てにならない: 銘柄ごとのA・Bの向きが逆にならない
    opp = con.execute("SELECT COUNT(*) FROM pf_day WHERE a_dir*b_dir<0").fetchone()[0]
    check(f"日足の手法: 同じ銘柄でAとBが逆向きの日がない({opp}日)", opp == 0)
    con.close()
    if exit_kind != "日数":
        return True
    # 清算割合の上限: 倍率を大きくしても、建玉の円換算×証拠金率÷NAVが上限を超えない
    con = open_db(os.path.join(tmp, "pf2.sqlite"))
    con.executemany("INSERT INTO macro_live VALUES(?,?,?)", rows)
    cfg2 = {"mode": "paper", "strategies": [], "daily": DP.with_default({"倍率": 40.0})}
    api = FakeApi(h1, "pro")
    bot = Bot(api, con, cfg2, "pro", quiet=True)
    worst = 0.0
    for t in range(t_s, t_s + 40 * 86400, 3600):
        api.now = t + 30
        bot.step(api.now)
        pr = api.pricing(list(TR.SYMS))
        if len(pr) == 6:
            tot = sum(abs(u) * DailyPF.jpy_per_base(s2, pr) for s2, u in con.execute("SELECT symbol, units FROM pf_pos"))
            worst = max(worst, tot * 0.04 / 10000000)
    scaled = con.execute("SELECT COUNT(*) FROM pf_day WHERE note LIKE '%清算割合%'").fetchone()[0]
    check(f"日足の手法: 倍率40でも清算割合が上限50%を大きく超えない(最大{worst * 100:.1f}% / 量を減らした{scaled}回)",
          scaled > 0 and worst <= 0.5 * 1.05)
    con.close()
    return True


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
    ok &= selftest_daily(h1, tmp, check)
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
