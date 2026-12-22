#!/usr/bin/env python3
"""sim_broker.py の自己テスト(模擬データ。通信しない)。

  python selftest_sim.py

確かめること:
  0. 通知: 同じエラーが毎分出ても、通知は1時間に1回まで
  1. Dukascopyの3種類のファイル(月の1時間足・日の1分足・1時間ごとのティック)のどれから取り込んでも、同じ1時間足になる。
     公開の遅れ(まだないファイル)では先に進まず、取引のない時間は飛ばす
  2. 注文: 差し引きの建玉(決済を先に当てる)・平均価格・確定した損益・時価評価額が手計算と一致。市場が閉まっていれば約定しない
  3. スワップ: ニューヨーク市場の終了ごとに、建玉×円換算×金利の差×日数÷365(金曜は3日分)
  4. ボット(bot.py)を本番(live)の手順で、この模擬の証券会社につないで2か月半動かす:
     ボットの記録(手法A・Bの保有の合計)と証券会社の建玉が一致、ボットの約定と証券会社の取引が1件ずつ一致、土日は約定しない、
     時価評価額 = 開始資金 + 確定した損益 + スワップ + 含み損益
"""
import datetime as dt
import json
import lzma
import os
import shutil
import struct
import sys
import tempfile
import threading
import http.server

import numpy as np

import bot as BT
import daily_pf as DP
import fetch_dukascopy as FD
import fetch_hourly as FH
import longterm as LT
import carry_trend as CT
import oanda as O
import research as R
import sim_broker as SB

UTC = dt.timezone.utc
DIV = {"USDJPY": 1000, "EURJPY": 1000, "GBPJPY": 1000, "AUDJPY": 1000, "EURUSD": 100000, "GBPUSD": 100000}
P0 = {"USDJPY": 150.0, "EURJPY": 160.0, "GBPJPY": 190.0, "AUDJPY": 100.0, "EURUSD": 1.08, "GBPUSD": 1.27}


def ep(y, m, d, h=0):
    return int(dt.datetime(y, m, d, h, tzinfo=UTC).timestamp())


def open_hour(t):
    return SB.market_open(t + 1800)


class World:
    """1時間ごとのティック(各時間12本、分は 0,5,...,55)を持つ模擬の市場"""

    def __init__(self, t0, t1, seed=1):
        rng = np.random.default_rng(seed)
        self.ticks = {}
        for s in SB.SYMS:
            p = P0[s]
            sp = SB.SPREAD[s]
            d = {}
            for t in range(t0, t1, 3600):
                if not open_hour(t):
                    continue
                rows = []
                for k in range(12):
                    p *= np.exp(rng.normal(0, 0.0004))
                    bid = int(round((p - sp / 2) * DIV[s]))
                    ask = int(round((p + sp / 2) * DIV[s])) + int(rng.integers(0, 3))
                    rows.append((k * 300000 + int(rng.integers(0, 1000)), ask, bid, 1.0, 1.0))
                d[t] = rows
            self.ticks[s] = d

    def hour(self, s, t):
        return SB.hour_from_ticks(self.ticks[s][t])

    def minutes(self, s, day0):
        """日の1分足(fetch_day の行の形)"""
        out = []
        for t in range(day0, day0 + 86400, 3600):
            for ms, ask, bid, _a, _b in self.ticks[s].get(t, []):
                out.append((t - day0 + ms // 60000 * 60, bid, ask))
        rows = {}
        for off, bid, ask in out:
            r = rows.get(off)
            if r is None:
                rows[off] = [bid, bid, bid, bid, ask, ask, ask, ask]
            else:
                r[1], r[2], r[3] = max(r[1], bid), min(r[2], bid), bid
                r[5], r[6], r[7] = max(r[5], ask), min(r[6], ask), ask
        return [(off,) + tuple(v) + (1.0,) for off, v in sorted(rows.items())]


def enc(recs, st):
    data = b"".join(st.pack(*r) for r in recs)
    return lzma.compress(data, format=lzma.FORMAT_ALONE) if data else b""


class FakeGet:
    """公開の遅れ: 月のファイルは月末の1日後、日のファイルは日の終わりの1時間後、ティックは時間の終わりの30分後から取れる"""

    def __init__(self, world, clock):
        self.w, self.clock, self.n = world, clock, 0

    def __call__(self, u):
        self.n += 1
        now = self.clock[0]
        parts = u[len(FD.BASE) + 1:].split("/")
        sym, y, mo = parts[0], int(parts[1]), int(parts[2]) + 1
        name = parts[-1]
        if name.endswith("_candles_hour_1.bi5"):
            a, b = FH.month_range(y, mo)
            if b + 86400 > now:
                return b""
            side = name.split("_")[0]
            recs = []
            for t in range(a, b, 3600):
                if t in self.w.ticks[sym]:
                    bo, bh, bl, bc, ao, ah, al, ac = self.w.hour(sym, t)
                    o, h, l, c = (bo, bh, bl, bc) if side == "BID" else (ao, ah, al, ac)
                    recs.append((t - a, o, c, l, h, 1.0))
            return enc(recs, FD.REC)
        if name.endswith("_candles_min_1.bi5"):
            day = int(parts[3])
            d0 = ep(y, mo, day)
            if d0 + 86400 + 3600 > now:
                return b""
            side = name.split("_")[0]
            recs = []
            for off, bo, bh, bl, bc, ao, ah, al, ac, v in self.w.minutes(sym, d0):
                o, h, l, c = (bo, bh, bl, bc) if side == "BID" else (ao, ah, al, ac)
                recs.append((off, o, c, l, h, v))
            return enc(recs, FD.REC)
        if name.endswith("h_ticks.bi5"):
            day, hh = int(parts[3]), int(name[:2])
            t = ep(y, mo, day, hh)
            if t + 3600 + 1800 > now or t not in self.w.ticks[sym]:
                return b""
            return enc(self.w.ticks[sym][t], SB.TICK)
        raise AssertionError(u)


def make_db(path, world, t_hist0):
    BT.open_db(path).close()
    con = SB.open_db(path)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS h1(symbol TEXT, ts INTEGER, bo INTEGER, bh INTEGER, bl INTEGER, bc INTEGER,
      ao INTEGER, ah INTEGER, al INTEGER, ac INTEGER, v REAL, PRIMARY KEY(symbol, ts)) WITHOUT ROWID;
    """)
    rng = np.random.default_rng(5)
    for s in SB.SYMS:
        con.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (f"divisor_{s}", str(DIV[s])))
        rows = []
        p = P0[s] * 0.97
        sp = SB.SPREAD[s]
        for t in range(t_hist0, SB.START, 3600):
            if not open_hour(t):
                continue
            o = p
            p *= np.exp(rng.normal(0, 0.0015))
            hi, lo = max(o, p) * 1.0005, min(o, p) * 0.9995
            q = lambda x, d: int(round((x + d) * DIV[s]))
            rows.append((s, t, q(o, -sp / 2), q(hi, -sp / 2), q(lo, -sp / 2), q(p, -sp / 2),
                         q(o, sp / 2), q(hi, sp / 2), q(lo, sp / 2), q(p, sp / 2), 1.0))
        con.executemany("INSERT INTO h1 VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
    # 金利・VIX
    rows = []
    months = [(y, m) for y in range(2023, 2027) for m in range(1, 13)]
    for cur, base in (("USD", 4.0), ("JPY", 0.5), ("EUR", 2.5), ("GBP", 4.2), ("AUD", 3.8)):
        for sids in (CT.RATE_SID, LT.Y10):
            v = base + np.cumsum(rng.normal(0, 0.1, len(months)))
            rows += [(sids[cur], f"{y}-{m:02d}-01", float(x)) for (y, m), x in zip(months, v)]
    d0 = dt.date(2024, 1, 1)
    days = [d0 + dt.timedelta(days=k) for k in range(1000)]
    rows += [("VIXCLS", x.isoformat(), 15.0) for x in days if x.weekday() < 5]
    con.executemany("INSERT OR REPLACE INTO macro_live VALUES(?,?,?)", rows)
    con.commit()
    return con


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    # 0. 通知: 毎分同じエラーが出ても、通知は1時間に1回まで(先頭の日時は除いて比べる)
    import notify as NT
    sent = []

    class _R:
        def read(self):
            return b""
    o_open, o_topic, o_sent = NT.urllib.request.urlopen, NT.topic, dict(NT._sent)
    NT.urllib.request.urlopen = lambda req, timeout=10: (sent.append(req.data), _R())[1]
    NT.topic = lambda: "t"
    NT._sent.clear()
    t0 = 1_800_000_000
    for k in range(120):
        NT.send(f"12/17 {9 + k // 60:02d}:{k % 60:02d} エラー(続けます): URLError(ConnectionRefusedError(111))", now=t0 + 60 * k)
    n_err = len(sent)
    NT.send("12/17 11:00 約定 USDJPY 買い", now=t0 + 7200)
    NT.send("12/17 11:01 約定 EURJPY 買い", now=t0 + 7260)
    check(f"通知: 毎分同じエラーが2時間続いても{n_err}件(1時間に1回)、別の内容は送る", n_err == 2 and len(sent) == 4)
    NT.urllib.request.urlopen, NT.topic = o_open, o_topic
    NT._sent.clear()
    NT._sent.update(o_sent)

    # 0b. 見張り(watchdog_sim.py)
    import watchdog_sim as WD
    st_path = os.path.join(tempfile.mkdtemp(), "wd.json")

    def wd(state):
        calls = {"start": 0, "ping": [], "send": []}
        fn = {"running": lambda pat: state[pat], "port_open": lambda: state["port"],
              "start_run_sim": lambda: calls.__setitem__("start", calls["start"] + 1),
              "ping": lambda ok, t: calls["ping"].append(ok), "send": lambda t, important=False: calls["send"].append(t)}
        ok, text = WD.check_once(fn, st_path)
        return ok, text, calls
    base = {WD.PAT_RUN: True, WD.PAT_SIM: True, WD.PAT_BOT: True, "port": True}
    down = dict(base, **{WD.PAT_RUN: False, WD.PAT_SIM: False, WD.PAT_BOT: False, "port": False})
    ok1, t1, c1 = wd(base)
    ok2, t2, c2 = wd(down)
    ok3, t3, c3 = wd(base)
    check("見張り: 全て動いていれば正常(見張りサービスへ正常を送る・通知しない)", ok1 and c1["ping"] == [True] and not c1["send"] and not c1["start"])
    check(f"見張り: 止まっていたら起動し直すだけで、1回目は通知しない({t2})", not ok2 and c2["start"] == 1 and not c2["ping"] and not c2["send"])
    check("見張り: 次の確認で直っていれば正常に戻る(通知なし)", ok3 and c3["ping"] == [True] and not c3["send"])
    ok4, t4, c4 = wd(dict(base, **{WD.PAT_BOT: False}))
    ok5, t5, c5 = wd(dict(base, **{WD.PAT_BOT: False}))
    check(f"見張り: 2回続けて異常なら、見張りサービスへ異常を送り、通知する({t5})",
          not ok4 and not c4["send"] and not ok5 and c5["ping"] == [False] and len(c5["send"]) == 1 and "ボット" in c5["send"][0])
    ok6, t6, c6 = wd(dict(base, port=False))
    check(f"見張り: 待ち受けにつながらないのも異常({t6})", not ok6 and "待ち受け" in t6)
    check("見張り: 自分自身を「動いている」と数えない", not WD.running("watchdog_selftest_" + str(os.getpid())))

    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "c.sqlite")
    t_end = ep(2026, 3, 21)
    world = World(SB.START, t_end + 7 * 86400)
    clock = [ep(2026, 3, 9, 1) + 1200]                 # 月曜 日本時間10:20
    fake = FakeGet(world, clock)
    SB.GET = fake
    con = make_db(db, world, ep(2024, 1, 1))
    R.DB_PATH = db

    # 1. 取り込み
    for s in SB.SYMS:
        SB.update_feed(con, s, clock[0], log=lambda t: None)
    hz = SB.acc_get(con, "horizon_USDJPY")
    exp_hz = ep(2026, 3, 9, 0)                         # 0時(UTC)の時間は終わって30分たっていない
    got = {(s, t): v for s, t, *v in con.execute("SELECT symbol, ts, bo,bh,bl,bc,ao,ah,al,ac FROM sim_h1")}
    want = {(s, t): world.hour(s, t) for s in SB.SYMS for t in world.ticks[s] if t < hz}
    same = set(got) == set(want) and all(tuple(got[k]) == tuple(want[k]) for k in want)
    check(f"取り込み: 月・日・ティックのファイルから作った1時間足が、全ての時間で模擬の市場と一致({len(got)}時間)", same)
    check(f"取り込み: 公開されていない時間で止まる(取り込み済み {SB.fmt(hz)}、期待 {SB.fmt(exp_hz)})", hz == exp_hz)
    n0 = fake.n
    clock[0] += 3600
    for s in SB.SYMS:
        SB.update_feed(con, s, clock[0], log=lambda t: None)
    check(f"取り込み: 1時間後は新しい時間だけを取る(通信{fake.n - n0}回)", SB.acc_get(con, "horizon_USDJPY") == exp_hz + 3600
          and fake.n - n0 <= 12)
    # 土曜をまたぐ
    sat = ep(2026, 3, 14, 12)
    for s in SB.SYMS:
        SB.update_feed(con, s, sat, log=lambda t: None)
    hz2 = SB.acc_get(con, "horizon_USDJPY")
    check(f"取り込み: 週末は取引のない時間を飛ばす(土曜12時UTCで 取り込み済み {SB.fmt(hz2)})", ep(2026, 3, 14, 5) <= hz2 <= ep(2026, 3, 14, 12))

    # 通信の失敗: 2月の月のファイルが取れない → 日ごとのファイルで取り込む。日のファイルが取れない → そこで止まり、
    # それまでの分は確定していて、データベースを使ったままにしない
    db2 = os.path.join(tmp, "c2.sqlite")
    con2 = make_db(db2, world, ep(2025, 12, 1))
    fail = {"month": FH.month_url("USDJPY", 2026, 2, "BID"), "day": FD.url("USDJPY", dt.date(2026, 3, 4), "BID")}

    def failing(u):
        if u in fail.values():
            raise RuntimeError(f"取得失敗 {u}: HTTP Error 503")
        return fake(u)
    SB.GET = failing
    msgs = []
    clock[0] = ep(2026, 3, 9, 1) + 1200
    err = None
    try:
        SB.update_feed(con2, "USDJPY", clock[0], log=msgs.append)
    except RuntimeError as e:
        err = e
    hz3 = SB.acc_get(con2, "horizon_USDJPY")
    other = SB.open_db(db2)
    try:
        other.execute("INSERT OR REPLACE INTO sim_acc VALUES('test', 1)")
        other.commit()
        free = True
    except Exception:  # noqa
        free = False
    other.close()
    got2 = {t: v for t, *v in con2.execute("SELECT ts, bo,bh,bl,bc,ao,ah,al,ac FROM sim_h1 WHERE symbol='USDJPY'")}
    want2 = {t: world.hour("USDJPY", t) for t in world.ticks["USDJPY"] if t < hz3}
    check(f"通信の失敗: 月のファイルが取れない月は日ごとのファイルで取り込み、日のファイルが取れない日で止まる"
          f"(取り込み済み {SB.fmt(hz3)}、{len(got2)}時間が一致)",
          err is not None and hz3 == ep(2026, 3, 4) and set(got2) == set(want2)
          and all(tuple(got2[k]) == tuple(want2[k]) for k in want2) and any("日ごとのファイル" in m for m in msgs))
    check("通信の失敗: それまでの分は確定し、データベースを使ったままにしない(別の接続から書き込める)", free)
    SB.GET = fake
    SB.update_feed(con2, "USDJPY", clock[0], log=lambda t: None)
    check("通信の失敗: 次の取り込みで続きから", SB.acc_get(con2, "horizon_USDJPY") == ep(2026, 3, 9))
    con2.close()
    # 起動の手順(run_sim.sh)のボットの指定を、ボットが受け付ける
    import subprocess
    sh = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sim.sh"), encoding="utf-8").read()
    cmd = next(l.split("nohup python ")[1].split(" >>")[0] for l in sh.splitlines() if "nohup python bot.py" in l)
    r = subprocess.run([sys.executable] + cmd.split() + ["--help"], cwd=os.path.dirname(os.path.abspath(__file__)),
                       capture_output=True, text=True)
    check(f"起動の手順: run_sim.sh のボットの指定({cmd})を受け付ける", r.returncode == 0 and "--once" in r.stdout)

    # 起動: 価格の取り込みが終わる前から待ち受ける(取り込みが遅くても、ボットがつながる)
    import argparse
    import socket
    import time as _t
    gate = threading.Event()

    def slow(u):
        gate.wait(30)
        raise RuntimeError("取得失敗 timed out")
    SB.GET = slow
    db3 = os.path.join(tmp, "c3.sqlite")
    con3 = make_db(db3, world, ep(2025, 12, 1))
    SB.acc_set(con3, "balance", 300000.0)
    con3.commit()
    con3.close()
    sk = socket.socket()
    sk.bind(("127.0.0.1", 0))
    port = sk.getsockname()[1]
    sk.close()
    old_conf = SB.SIM_CONF
    SB.REFRESH = 10 ** 6                                  # この模擬の証券会社の取り込みは1回だけ(テストの間に動かさない)
    SB.SIM_CONF = os.path.join(tmp, "sim.json")
    threading.Thread(target=SB.cmd_serve, args=(argparse.Namespace(db=db3, port=port),), daemon=True).start()
    t0 = _t.time()
    up = False
    while _t.time() - t0 < 10:
        c = socket.socket()
        c.settimeout(1)
        if c.connect_ex(("127.0.0.1", port)) == 0:
            up = True
            c.close()
            break
        c.close()
        _t.sleep(0.2)
    api3 = O.Oanda(json.load(open(SB.SIM_CONF)), None)
    try:
        nav3 = float(api3.summary()["NAV"])
        px3 = api3.pricing(["USDJPY"])["USDJPY"]
    except Exception as e:  # noqa
        nav3, px3 = None, {"tradeable": None, "err": e}
    check(f"起動: 取り込みが終わる前に待ち受けを始め({_t.time() - t0:.1f}秒)、価格が古い間は取引できない扱い",
          up and nav3 == 300000.0 and px3.get("tradeable") is False)
    SB.SIM_CONF = old_conf

    def main_only(u):                                     # この後は、テストの本体(主のスレッド)だけが取得できる
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("取得失敗(テスト: 待ち受けの確認用の模擬の証券会社)")
        return fake(u)
    SB.GET = main_only

    # 2. 足と注文
    con.execute("DELETE FROM sim_h1 WHERE ts>=?", (ep(2026, 3, 9),))
    for s in SB.SYMS:
        SB.acc_set(con, f"horizon_{s}", ep(2026, 3, 9))
    SB.acc_set(con, "balance", 300000.0)
    SB.acc_set(con, "start_cash", 300000.0)
    con.commit()
    clock[0] = ep(2026, 3, 9, 0) + 600
    br = SB.Broker(con, clock=lambda: clock[0])
    b = br.feed.bars("USDJPY", 1440)
    m = br.feed.hourly("USDJPY")
    ref = R.resample(m, 1440)
    done = ref["ts"] + 86400 <= ep(2026, 3, 9)
    check("足: 日足はニューヨーク区切りで研究と同じ作り方、終わった足だけ",
          np.array_equal(b["ts"], ref["ts"][done]) and np.allclose(b["bc"], ref["bc"][done]) and b["ts"][-1] + 86400 <= ep(2026, 3, 9))
    q = br.feed.quote("USDJPY", clock[0])
    mid = br.feed.mid("USDJPY")
    check(f"価格: 最後の終値の中値±基準のスプレッドの半分(売{q['bid']} 買{q['ask']})、取引できる",
          abs((q["ask"] - q["bid"]) - 0.008) < 0.0015 and abs((q["bid"] + q["ask"]) / 2 - mid) < 0.001 and q["tradeable"])
    r1 = br.order("USDJPY", 10000, "c1")
    p1 = float(r1["orderFillTransaction"]["price"])
    r2 = br.order("USDJPY", 5000, "c2")
    p2 = float(r2["orderFillTransaction"]["price"])
    pos = con.execute("SELECT units, avg FROM sim_pos WHERE symbol='USDJPY'").fetchone()
    check("注文: 買い増しで平均価格", pos[0] == 15000 and abs(pos[1] - (10000 * p1 + 5000 * p2) / 15000) < 1e-9)
    # 価格を動かして一部決済・反対向き
    con.execute("UPDATE sim_h1 SET bc=bc+500, ac=ac+500 WHERE symbol='USDJPY' AND ts=(SELECT MAX(ts) FROM sim_h1 WHERE symbol='USDJPY')")
    con.commit()
    r3 = br.order("USDJPY", -20000, "c3")
    p3 = float(r3["orderFillTransaction"]["price"])
    pl = float(r3["orderFillTransaction"]["pl"])
    pos = con.execute("SELECT units, avg FROM sim_pos WHERE symbol='USDJPY'").fetchone()
    check(f"注文: 反対の注文は決済を先に当て、残りで新規(確定損益{pl:+,.0f}円)",
          pos[0] == -5000 and abs(pos[1] - p3) < 1e-12 and abs(pl - 15000 * (p3 - (10000 * p1 + 5000 * p2) / 15000)) < 0.006)
    r4 = br.order("EURUSD", 10000, "c4")
    p4 = float(r4["orderFillTransaction"]["price"])
    con.execute("UPDATE sim_h1 SET bc=bc+200, ac=ac+200 WHERE symbol='EURUSD' AND ts=(SELECT MAX(ts) FROM sim_h1 WHERE symbol='EURUSD')")
    con.commit()
    r5 = br.order("EURUSD", -10000, "c5")
    pl5 = float(r5["orderFillTransaction"]["pl"])
    exp5 = 10000 * (float(r5["orderFillTransaction"]["price"]) - p4) * br.feed.mid("USDJPY")
    check(f"注文: ドルの組の損益はUSDJPYで円に換算({pl5:+,.0f}円)", abs(pl5 - exp5) < 0.006)
    s = br.summary()
    qq = br.feed.quote("USDJPY", clock[0])
    upl = -5000 * (qq["ask"] - p3)
    check("口座: 時価評価額 = 残高 + 含み損益(売りは買値で評価)",
          abs(float(s["balance"]) - (300000 + pl + pl5)) < 0.02 and abs(float(s["NAV"]) - (float(s["balance"]) + upl)) < 0.02)
    clock[0] = ep(2026, 3, 14, 3)
    r6 = br.order("USDJPY", 1000, "c6")
    check("注文: 市場が閉まっている(土曜)ときは約定しない", "orderCancelTransaction" in r6)
    # 3. スワップ
    con.execute("DELETE FROM sim_pos")
    con.execute("INSERT INTO sim_pos VALUES('USDJPY', 10000, 150.0)")
    con.execute("INSERT INTO sim_pos VALUES('EURUSD', -10000, 1.08)")
    SB.acc_set(con, "swap_ts", ep(2026, 3, 12, 0))          # 木曜
    con.commit()
    bal0 = SB.acc_get(con, "balance")
    clock[0] = ep(2026, 3, 16, 12)                          # 月曜: 木曜・金曜の終了(1日+3日)
    br.swap(log=lambda t: None)
    rates = SB.load_rates(con)
    ym = int(np.datetime64(ep(2026, 3, 13), "s").astype("datetime64[M]").astype(np.int64))
    import choose as Cc
    du = float(Cc.rate_diff(rates, "USDJPY", np.array([ym]))[0])
    de = float(Cc.rate_diff(rates, "EURUSD", np.array([ym]))[0])
    exp = (10000 * br.base_jpy("USDJPY") * du - 10000 * br.base_jpy("EURUSD") * de) * 4 / 365
    n_sw = con.execute("SELECT COUNT(*) FROM sim_tx WHERE kind='スワップ'").fetchone()[0]
    check(f"スワップ: 木曜1日分+金曜3日分 = {exp:+,.1f}円({n_sw}件)", abs(SB.acc_get(con, "balance") - bal0 - exp) < 1e-6 and n_sw == 4)

    # 4. ボットをつないで動かす
    con.close()
    shutil.copy(db, db + ".bak")
    os.remove(db)
    con = make_db(db, world, ep(2024, 1, 1))
    SB.acc_set(con, "balance", 300000.0)
    SB.acc_set(con, "start_cash", 300000.0)
    con.commit()
    clock[0] = ep(2026, 1, 5, 0)
    br = SB.Broker(con, clock=lambda: clock[0])
    SB.TOKEN = "SIM"
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SB.make_handler(br))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    conf = {"token": "SIM", "account": "SIM-001", "env": "sim", "course": "pro", "max_units": 10 ** 7,
            "url": f"http://127.0.0.1:{srv.server_port}"}
    bcon = BT.open_db(db)
    api = O.Oanda(conf, bcon)
    cfg = {"mode": "live", "strategies": [], "daily": DP.with_default({"倍率": 4.0, "A": {"決済": "追いかけ", "保有日数": 40, "ATR倍": 1.0},
                                                                     "B": {"重み": 0.75}})}
    bot = BT.Bot(api, bcon, cfg, "pro", quiet=True)
    weekend_fill = 0
    for t in range(ep(2026, 1, 5, 0), t_end, 3600):
        clock[0] = t + 2100
        for s in SB.SYMS:
            SB.update_feed(con, s, clock[0], log=lambda x: None)
        br.swap(log=lambda x: None)
        n_before = con.execute("SELECT COUNT(*) FROM sim_tx WHERE kind='注文'").fetchone()[0]
        bot.step(clock[0])
        n_after = con.execute("SELECT COUNT(*) FROM sim_tx WHERE kind='注文'").fetchone()[0]
        if n_after > n_before and not SB.market_open(clock[0]):
            weekend_fill += 1
    srv.shutdown()
    fills = bcon.execute("SELECT ts, symbol, units, px FROM pf_fills ORDER BY ts, symbol").fetchall()
    txs = con.execute("SELECT ts, symbol, units, price FROM sim_tx WHERE kind='注文' ORDER BY ts, symbol").fetchall()
    same_f = len(fills) == len(txs) and all(a[1] == b[1] and a[2] == b[2] and abs(a[3] - b[3]) < 1e-9 and abs(a[0] - b[0]) <= 1
                                            for a, b in zip(fills, txs))
    errs = bcon.execute("SELECT COUNT(*) FROM bot_log WHERE text LIKE '%エラー%' OR text LIKE '%約定しませんでした%'").fetchone()[0]
    check(f"ボット: 約定がボットの記録と証券会社の取引で1件ずつ一致({len(fills)}件、エラー{errs}件)",
          same_f and len(fills) >= 10 and errs == 0)
    net_bot = {}
    for sym, d, u in bcon.execute("SELECT symbol, dir, units FROM pf_pos"):
        net_bot[sym] = net_bot.get(sym, 0) + d * u
    net_br = {sym: u for sym, u in con.execute("SELECT symbol, units FROM sim_pos WHERE units<>0")}
    check(f"ボット: 手法A・Bの保有の合計と証券会社の建玉が一致({net_br})",
          {k: v for k, v in net_bot.items() if v} == net_br and len(net_br) >= 3)
    check(f"ボット: 市場が閉まっている時間に約定しない({weekend_fill}回)", weekend_fill == 0)
    days = bcon.execute("SELECT COUNT(DISTINCT sig_bar) FROM pf_day").fetchone()[0]
    a_n = bcon.execute("SELECT COUNT(*) FROM pf_trades WHERE kind='A'").fetchone()[0] + \
        bcon.execute("SELECT COUNT(*) FROM pf_pos WHERE kind='A'").fetchone()[0]
    check(f"ボット: 毎日判定する({days}日、手法Aの売買{a_n}回)", days >= 45)
    # 時価評価額の内訳
    s = br.summary()
    realized = con.execute("SELECT COALESCE(SUM(pl),0) FROM sim_tx WHERE kind='注文'").fetchone()[0]
    swap = con.execute("SELECT COALESCE(SUM(pl),0) FROM sim_tx WHERE kind='スワップ'").fetchone()[0]
    check(f"口座: 時価評価額 {float(s['NAV']):,.0f}円 = 30万円 + 確定{realized:+,.0f} + スワップ{swap:+,.0f} + 含み{float(s['unrealizedPL']):+,.0f}",
          abs(float(s["NAV"]) - (300000 + realized + swap + float(s["unrealizedPL"]))) < 0.02)
    nav_bot = bcon.execute("SELECT nav FROM pf_day ORDER BY ts DESC LIMIT 1").fetchone()[0]
    check(f"ボット: 量の計算に証券会社の時価評価額を使う(最後の判定 {nav_bot:,.0f}円)", 200000 < nav_bot < 400000 and nav_bot != 10000000)
    con.close()
    bcon.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print("全て合格" if ok else "不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
