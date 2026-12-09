#!/usr/bin/env python3
"""FXと同じパターン(research/patterns.py の定義をそのまま使う。ラウンドナンバーを除く61パターン)を、株・指数の日足・週足・月足で一括で測る。

  python patterns_long.py explore            # 探索期間(2000〜2015年)
  python patterns_long.py explore --workers 2 --symbols AAPL,^GSPC
  python patterns_long.py explore --sides     # シグナルを 両方 / 買い側のみ / 売り側のみ に分けて測る(結果は別のファイル)

定義(結果を見る前に固定。README.md の「パターンの一括検証」):
  - 足: 日足(Yahooの日足)、週足(月〜金で区切る)、月足(暦の月で区切る)。足の始値=最初の日の始値、終値=最後の日の終値。
  - シグナル: 足の終値の確定時点で判定し、次の足の始値で約定する。決済は、同じ時間足の逆ブレイク
    (買いは直前に確定した安値を、売りは直前に確定した高値を抜けたら。抜けの判定はヒゲと実体の2通り)。FXと同じ。
  - 上位足の条件: 上位足の現在の1波の向きが、売買の向きと一致するときだけ入る。
    日足 {なし, 週足, 月足, 週足・月足}、週足 {なし, 月足}、月足 {なし}。
  - 向き: 元の向きと逆向き(エントリーと決済のタイミングは同じ)。
  - 入れる条件: シグナルの日が探索期間内で、その銘柄が「売買の対象」の日(上場から250営業日、終値の±40%の急変・
    20営業日以上の欠けから250営業日を過ぎている)。期間の最後に持っている建玉は、最後の日の終値で決済する。
  - 損益(対数): 値動き + 配当 − 金利 − スプレッド(GMOの条件。sim.py と同じ料率)。現地の通貨で測る(円換算しない)。
    1回の配当が前日の終値の20%を超えるものは、データの誤りとして使わない(sim.clean_divs)。
      株式・ETFのCFD: スプレッド0.5%。金利 買い=米短期金利+(4.6%−今の金利)、売り=(2.0%+今の金利)−米短期金利。配当 買い90%・売り−100%
      指数CFD: 指数ETFの配当分(買い受取・売り支払)、短期金利(買い支払・売り受取)。スプレッドは2026年の平均の割合
      日本株(制度信用): 金利 買い2.75%(期限の7日前まで。その後は現引き)、売り1.10%。配当 源泉徴収後。
                        売りは期限の7日前を過ぎた最初の日の始値で決済する
  - ランダムとの比較: 1回の売買ごとに、同じ銘柄・同じ向き・同じ保有日数で、探索期間内の売買の対象の日の
    どこから入っても良い場合の平均(全ての入り方の平均を正確に計算)を引いた「超過」を求め、超過の平均のt値を出す。
  - 年率: 資金を銘柄数で等分し、銘柄ごとに売買を複利で積み重ねた、期間全体の収益の年率(レバレッジなし。FXと同じ)。
    比較用に、同じ銘柄を売買の対象になった日から持ち続けた場合(同じコスト)の年率も出す。
  - 候補: 売買30回以上、超過のt値2以上、年率が持ち続けた場合を上回る。
  - --sides(2026-12-10に追加): パターンの買いのシグナル(下げ止まり・上昇の合図)と売りのシグナル(上げ止まり・下落の合図)を分けて測る。
    買い側のみ = 売りのシグナルでは入らない(決済は同じ)。売り側のみ = 買いのシグナルでは入らない。
    逆向きは、それぞれのシグナルで反対に入る(買い側のみ・逆向き = 下げ止まりの合図で売る)。
グループ: 指数(指数CFD・SOXX・SOXL) / 米国株 / 日本株 に分けて集計する。
"""
import argparse
import csv
import datetime as dt
import math
import os
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.environ.get("FX_RESEARCH_DIR", ""), os.path.join(HERE, "..", "research"),
           os.path.expanduser("~/projects/Trading-app/research")):
    if _p and os.path.exists(os.path.join(_p, "patterns.py")):
        sys.path.insert(0, os.path.abspath(_p))
        break
import patterns as P  # noqa: E402
import trend as T  # noqa: E402

import check_data as CD  # noqa: E402
import sim as S  # noqa: E402

DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
PERIODS = {"explore": ("2000-01-01", "2015-12-31")}
WAIT = 250            # 売買の対象になるまでの営業日数
JUMP = 0.40           # 急変の基準
MISSING = 20          # 欠けの基準(市場の取引日)
TFS = ("D", "W", "M")
TF_MIN = {"D": 1440, "W": 10080, "M": 43200}
TF_NAME = {"D": "日足", "W": "週足", "M": "月足"}
FILTERS = {"D": [(), ("W",), ("M",), ("W", "M")], "W": [(), ("M",)], "M": [()]}
EXITS = ("ヒゲ", "実体")
MIN_TRADES = 30
T_MIN = 2.0
# ラウンドナンバーは、FXでは銘柄ごとの刻み(金100ドルなど)で定義しており、株・指数の刻みが決まっていないため使わない
SKIP = {"ラウンドナンバー"}
SIGNALS = [x for x in P.SIGNALS if x[0] not in SKIP]


def group_of(sym, market):
    return "指数" if market == "IDX" else ("米国株" if market == "US" else "日本株")


# ---------------- 売買の対象の日 ----------------
def eligible_days(dates, c, cal):
    """各日が売買の対象か(上場から WAIT 営業日、急変・欠けから WAIT 営業日を過ぎている)。
    cal: その市場の取引日(昇順)。欠けは、前の行と次の行の間に、市場の取引日が MISSING 日以上あるとき。"""
    n = len(dates)
    anomaly = np.zeros(n, dtype=bool)
    if cal:
        pos = np.searchsorted(np.array(cal), np.array(dates))
        for i in range(1, n):
            if pos[i] - pos[i - 1] - 1 >= MISSING:
                anomaly[i] = True
    with np.errstate(divide="ignore", invalid="ignore"):
        r = c[1:] / c[:-1] - 1
    anomaly[1:] |= np.abs(r) > JUMP
    last = -10 ** 9
    ok = np.zeros(n, dtype=bool)
    for i in range(n):
        if anomaly[i]:
            last = i
        ok[i] = i >= WAIT and i - last >= WAIT
    return ok


# ---------------- 足の作成 ----------------
def resample(dates, o, h, l, c, tf):
    """日足を週足・月足にまとめる。戻り値: bars(Ctx用), 各足の最初と最後の日の位置"""
    if tf == "D":
        first = last = np.arange(len(dates))
    else:
        keys = [dt.date.fromisoformat(d).isocalendar()[:2] if tf == "W" else d[:7] for d in dates]
        first, last = [0], []
        for i in range(1, len(dates)):
            if keys[i] != keys[i - 1]:
                last.append(i - 1)
                first.append(i)
        last.append(len(dates) - 1)
        first, last = np.array(first), np.array(last)
    bh = np.array([h[a:b + 1].max() for a, b in zip(first, last)]) if tf != "D" else h.copy()
    bl_ = np.array([l[a:b + 1].min() for a, b in zip(first, last)]) if tf != "D" else l.copy()
    ts = np.array([int(dt.datetime.fromisoformat(dates[b]).replace(tzinfo=dt.timezone.utc).timestamp())
                   for b in last], dtype=np.int64)
    bars = {"bo": o[first].astype(float), "bh": bh.astype(float), "bl": bl_.astype(float),
            "bc": c[last].astype(float), "ts": ts}
    return bars, first, last


def simulate(long, short, ok_l, ok_s, ex_l, ex_s, n):
    """patterns.simulate_sig と同じ規則の売買。期間の最後に持っている建玉は (向き, 入った足, None) で返す。"""
    ev = np.flatnonzero(long | short | ex_l | ex_s)
    trades, pos, entry = [], 0, -1
    for i in ev:
        e = i + 1
        if e >= n:
            break
        xl, xs = bool(ex_l[i] and not ex_s[i]), bool(ex_s[i] and not ex_l[i])
        if pos == 1 and xl:
            trades.append((1, entry, e))
            pos = 0
        elif pos == -1 and xs:
            trades.append((-1, entry, e))
            pos = 0
        if pos == 0 and not (long[i] and short[i]):
            if long[i] and ok_l[i]:
                pos, entry = 1, e
            elif short[i] and ok_s[i]:
                pos, entry = -1, e
    if pos != 0:
        trades.append((pos, entry, None))
    return trades


# ---------------- 損益 ----------------
class Book:
    """1銘柄の、損益の計算に使う累積の配列(日足の位置で数える)。"""

    def __init__(self, sym, kind, dates, o, c, divs, rates_fn, rate_now, ref=None, spread=None):
        self.sym, self.kind, self.dates = sym, kind, dates
        n = len(dates)
        self.n = n
        self.lo, self.lc = np.log(o), np.log(c)
        dd = np.array([dt.date.fromisoformat(d).toordinal() for d in dates])
        self.ord = dd
        gap = np.r_[np.diff(dd), 1].astype(float)
        # 配当(権利落ち日の、前日の終値に対する割合)
        y = np.zeros(n)
        src = ref if ref is not None else (dates, c, divs)
        rd, rc, rdiv = src
        ridx = {d: i for i, d in enumerate(rd)}
        for d, v in rdiv.items():
            i = ridx.get(d)
            if i is None or i == 0:
                continue
            k = np.searchsorted(dates, d)
            if k < n and k > 0:
                y[k] += v / rc[i - 1]
        if kind == "cfd":
            fl, fs = S.DIV_LONG, -S.DIV_SHORT
        elif kind == "idx":
            fl, fs = 1.0, -1.0
        else:
            fl, fs = 1 - S.JP_TAX, -(1 - S.JP_TAX)
        self.cyL = np.r_[0.0, np.cumsum(y * fl)]
        self.cyS = np.r_[0.0, np.cumsum(y * fs)]
        # 金利(暦日。終値から次の営業日の終値までの日数分を、その日に計上)
        r = np.array([rates_fn(d) for d in dates])
        if kind == "cfd":
            aL, aS = r + S.CFD_LONG_NOW - rate_now, S.CFD_SHORT_NOW + rate_now - r
        elif kind == "idx":
            aL, aS = r, -r
        else:
            aL, aS = np.zeros(n), np.zeros(n)    # 日本株は売買ごとに計算(期限・現引きがあるため)
        self.cfL = np.r_[0.0, np.cumsum(aL * gap / 365)]
        self.cfS = np.r_[0.0, np.cumsum(aS * gap / 365)]
        hs = (spread if spread is not None else 0.0) / 2
        self.spr = math.log((1 - hs) / (1 + hs))
        # ランダムとの比較に使う G(k) = 値動き + 配当 − 金利 の累積(始値で入り、始値で出る)
        self.GL = self.lo + self.cyL[1:] - self.cfL[:-1]
        self.GS = -self.lo + self.cyS[1:] - self.cfS[:-1]
        self.PGL = np.r_[0.0, np.cumsum(self.GL)]
        self.PGS = np.r_[0.0, np.cumsum(self.GS)]

    def jp_deadline_index(self, e):
        dl = S.add_months(dt.date.fromordinal(int(self.ord[e])), S.SHINYO_MONTHS) - dt.timedelta(days=S.SHINYO_BUFFER_DAYS)
        return int(np.searchsorted(self.ord, dl.toordinal()))

    def trade(self, side, e, x):
        """始値 e で入り、始値 x で出る(x が None なら最後の日の終値で出る)。戻り値: (対数損益, 実際の決済位置, 終値決済か)"""
        final = x is None
        if self.kind == "jp" and side < 0:
            k = self.jp_deadline_index(e)
            if k < self.n and (final or k < x):
                x, final = k, False
        if final:
            x = self.n - 1
            px = self.lc[x] - self.lo[e]
            div = (self.cyL if side > 0 else self.cyS)[self.n] - (self.cyL if side > 0 else self.cyS)[e + 1]
            fin = (self.cfL if side > 0 else self.cfS)[x] - (self.cfL if side > 0 else self.cfS)[e]
        else:
            px = self.lo[x] - self.lo[e]
            div = (self.cyL if side > 0 else self.cyS)[x + 1] - (self.cyL if side > 0 else self.cyS)[e + 1]
            fin = (self.cfL if side > 0 else self.cfS)[x] - (self.cfL if side > 0 else self.cfS)[e]
        r = side * px + div - fin + self.spr - self.jp_fin(side, e, x)
        return r, x, final

    def jp_fin(self, side, e, x):
        if self.kind != "jp":
            return 0.0
        days = int(self.ord[x] - self.ord[e])
        if side > 0:
            cap = int(self.ord[min(self.jp_deadline_index(e), self.n - 1)] - self.ord[e])
            return S.SHINYO_BUY * min(days, cap) / 365
        return S.SHINYO_SELL * days / 365

    def random_mean(self, side, L, blocks):
        """同じ向き・同じ保有日数 L(営業日)で、blocks(入れる日の区間の一覧)のどこから入っても良い場合の、
        G の差の平均(スプレッドと日本株の金利は、同じ売買の値を使うため差には入れない)。入れる日がなければ None。"""
        PG = self.PGL if side > 0 else self.PGS
        tot, cnt = 0.0, 0
        for a, b in blocks:
            b2 = min(b, self.n - 1 - L)
            if b2 < a:
                continue
            tot += (PG[b2 + L + 1] - PG[a + L]) - (PG[b2 + 1] - PG[a])
            cnt += b2 - a + 1
        return tot / cnt if cnt else None


def blocks_of(mask):
    idx = np.flatnonzero(mask)
    if not len(idx):
        return []
    cut = np.flatnonzero(np.diff(idx) > 1)
    starts = np.r_[idx[0], idx[cut + 1]]
    ends = np.r_[idx[cut], idx[-1]]
    return list(zip(starts.tolist(), ends.tolist()))


# ---------------- 1銘柄の測定 ----------------
def load_symbol(con, sym, end):
    rows = con.execute("SELECT date, open, high, low, close FROM bars WHERE symbol=? AND date<=? AND open>0 AND "
                       "high>0 AND low>0 AND close>0 ORDER BY date", (sym, end)).fetchall()
    divs = {d: v for d, v in con.execute("SELECT date, value FROM events WHERE symbol=? AND kind='div' AND date<=?",
                                         (sym, end))}
    if not rows:
        return None
    d, o, h, l, c = zip(*rows)
    divs, _bad = S.clean_divs(list(d), list(c), divs)
    return list(d), np.array(o, float), np.array(h, float), np.array(l, float), np.array(c, float), divs


def rate_fn_from(rates, ccy):
    r = rates.get(ccy) or [("1900-01-01", 0.0)]
    ks = [x[0] for x in r]

    def f(d):
        i = max(np.searchsorted(ks, d, side="right") - 1, 0)
        return r[i][1]
    return f


def measure_symbol(args):
    """1銘柄の全ての設定の集計。戻り値: (銘柄, グループ, {設定: [回数, 損益の和, 超過の和, 超過の2乗和, 超過の回数]},
    持ち続けた場合の対数損益, 期間内に売買の対象の日があったか)"""
    sym, market, start, end, cal, rates, rate_now, db = args[:8]
    sides = args[8] if len(args) > 8 else ("両方",)
    con = sqlite3.connect(db)
    got = load_symbol(con, sym, end)
    if got is None:
        return sym, group_of(sym, market), {}, 0.0, False
    dates, o, h, l, c, divs = got
    inst = S.make_inst(sym, market)
    ref = None
    if inst.kind == "idx":
        rr = load_symbol(con, inst.ref, end)
        if rr is not None:
            ref = (rr[0], rr[4], rr[5])
        else:
            ref = ([], np.array([]), {})
    con.close()
    ccy = inst.rate_ccy if inst.kind == "idx" else "USD"
    book = Book(sym, inst.kind, dates, o, c, divs, rate_fn_from(rates, ccy), rate_now.get(ccy, 0.0), ref,
                inst.spread)
    elig = eligible_days(dates, c, cal)
    inper = np.array([start <= d <= end for d in dates])
    can = elig & inper                                     # シグナルの日が入れる日か
    blocks = blocks_of(np.r_[False, can[:-1]] & inper)     # 約定する日(シグナルの翌日)で数えた入れる日
    res = {}
    # 持ち続けた場合: 最初に入れる日の翌日の始値で買い、最後の日の終値まで
    first = np.flatnonzero(can)
    hold = 0.0
    if len(first) and first[0] + 1 < book.n:
        hold = book.trade(+1, int(first[0]) + 1, None)[0]
    bars, ctxs, sigs, firsts, lasts, dirs = {}, {}, {}, {}, {}, {}
    for tf in TFS:
        b, fi, la = resample(dates, o, h, l, c, tf)
        bars[tf], firsts[tf], lasts[tf] = b, fi, la
        if len(b["bc"]) < 10:
            continue
        ctxs[tf] = P.Ctx(b, sym, TF_MIN[tf])
        sigs[tf] = {name: fn(ctxs[tf]) for name, _, _, fn in SIGNALS}
        dirs[tf] = T.zigzag_dir(b["bh"], b["bl"])
    for tf in TFS:
        if tf not in ctxs:
            continue
        n = len(bars[tf]["bc"])
        la, fi = lasts[tf], firsts[tf]
        can_tf = can[la]
        maps = {}
        for htf in ("W", "M"):
            if htf in dirs and TF_MIN[htf] > TF_MIN[tf]:
                j = np.searchsorted(lasts[htf], la, side="right") - 1
                maps[htf] = np.where(j >= 0, dirs[htf][np.maximum(j, 0)], 0)
        for flt in FILTERS[tf]:
            if any(f not in maps for f in flt):
                continue
            ok_l, ok_s = can_tf.copy(), can_tf.copy()
            for f in flt:
                ok_l &= maps[f] == 1
                ok_s &= maps[f] == -1
            for ex in EXITS:
                up, dn = ctxs[tf].brk[ex]
                for name, *_ in SIGNALS:
                    long, short = sigs[tf][name]
                    for sd in sides:
                        ol = ok_l if sd != "売り側のみ" else np.zeros_like(ok_l)
                        os_ = ok_s if sd != "買い側のみ" else np.zeros_like(ok_s)
                        trades = simulate(long, short, ol, os_, dn, up, n)
                        for inv in (False, True):
                            acc = [0, 0.0, 0.0, 0.0, 0]
                            for d_, e, x in trades:
                                side = -d_ if inv else d_
                                de = int(fi[e])
                                dx = None if x is None else int(fi[x])
                                r, xx, _ = book.trade(side, de, dx)
                                acc[0] += 1
                                acc[1] += r
                                m = book.random_mean(side, xx - de, blocks)
                                if m is not None:
                                    exr = r - (m + book.spr - book.jp_fin(side, de, xx))
                                    acc[2] += exr
                                    acc[3] += exr * exr
                                    acc[4] += 1
                            if acc[0]:
                                res[(name, tf, flt, ex, inv, sd)] = acc
    return sym, group_of(sym, market), res, hold, bool(can.any())


# ---------------- 集計 ----------------
def summarize(results, start, end):
    yrs = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days / 365.25
    fam = {name: f for name, f, *_ in P.SIGNALS}
    out = []
    for g in ("指数", "米国株", "日本株"):
        rs = [r for r in results if r[1] == g and r[4]]
        if not rs:
            continue
        N = len(rs)
        hold_mult = sum(math.exp(r[3]) for r in rs) / N
        hold_cagr = hold_mult ** (1 / yrs) - 1
        keys = set(k for r in rs for k in r[2])
        for k in keys:
            n = sum(r[2][k][0] for r in rs if k in r[2])
            sx = sum(r[2][k][2] for r in rs if k in r[2])
            sxx = sum(r[2][k][3] for r in rs if k in r[2])
            ne = sum(r[2][k][4] for r in rs if k in r[2])
            sr = sum(r[2][k][1] for r in rs if k in r[2])
            mult = sum(math.exp(r[2][k][1]) if k in r[2] else 1.0 for r in rs) / N
            cagr = mult ** (1 / yrs) - 1
            mean_ex = sx / ne if ne else 0.0
            sd = math.sqrt(max(sxx / ne - mean_ex ** 2, 0.0) * ne / (ne - 1)) if ne > 1 else 0.0
            t = mean_ex / (sd / math.sqrt(ne)) if sd > 0 else 0.0
            name, tf, flt, ex, inv, sd = k
            ok = n >= MIN_TRADES and t >= T_MIN and cagr > hold_cagr
            out.append({"グループ": g, "パターン": name, "分類": fam.get(name, ""), "時間足": TF_NAME[tf],
                        "上位足": "・".join(TF_NAME[f] for f in flt) or "なし", "決済": ex,
                        "向き": "逆向き" if inv else "元の向き", "シグナル": sd, "売買数": n,
                        "平均損益%": 100 * (math.exp(sr / n) - 1) if n else 0.0,
                        "平均超過%": 100 * (math.exp(mean_ex) - 1), "t値": t, "年率%": 100 * cagr,
                        "持ち続けた年率%": 100 * hold_cagr, "銘柄数": N, "候補": int(ok)})
    return out


def cmd_explore(a):
    start, end = PERIODS["explore"]
    uni = S.load_universe(("IDX", "US", "JP"))
    if a.symbols:
        want = set(a.symbols.split(","))
        uni = [x for x in uni if x[0] in want]
    db = a.db
    con = sqlite3.connect(db)
    have = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM bars")}
    rates, rate_now = {}, {}
    for ccy in ("USD", "JPY"):
        r = con.execute("SELECT date, value FROM macro WHERE series=? ORDER BY date", (ccy,)).fetchall()
        if r:
            rate_now[ccy] = r[-1][1] / 100
            rates[ccy] = [(x[0], x[1] / 100) for x in r if x[0] <= end]
    # 市場の取引日(全銘柄から作る。check_data.py と同じ定義)
    allsyms = [s for s, m in S.load_universe(("IDX", "US", "JP", "REF"))]
    dts = {s: [d for (d,) in con.execute("SELECT date FROM bars WHERE symbol=? AND date<=? ORDER BY date", (s, end))]
           for s in allsyms if s in have}
    con.close()
    mk = {s: CD.market_of(s, "") for s in dts}
    cal = CD.calendars(dts, mk)
    sides = ("両方", "買い側のみ", "売り側のみ") if getattr(a, "sides", False) else ("両方",)
    jobs = [(s, m, start, end, cal[CD.market_of(s, "")], rates, rate_now, db, sides) for s, m in uni if s in have]
    print(f"探索期間 {start}〜{end} / 銘柄 {len(jobs)} / パターン {len(SIGNALS)} / 並列 {a.workers}", flush=True)
    t0 = time.time()
    results = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for i, r in enumerate(ex.map(measure_symbol, jobs, chunksize=1), 1):
            results.append(r)
            if i % 10 == 0 or i == len(jobs):
                print(f"  {i}/{len(jobs)} 銘柄 ({time.time() - t0:.0f}秒)", flush=True)
    rows = summarize(results, start, end)
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    path = os.path.join(HERE, "results", "patterns_long_explore_sides.csv" if len(sides) > 1 else
                        "patterns_long_explore.csv")
    if rows:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    report(rows)
    print(f"保存: {path}")
    return 0


def report(rows):
    sides = sorted({r["シグナル"] for r in rows}, key=["両方", "買い側のみ", "売り側のみ"].index)
    for g in ("指数", "米国株", "日本株"):
        for sd in sides:
            rs = [r for r in rows if r["グループ"] == g and r["シグナル"] == sd]
            if not rs:
                continue
            valid = [r for r in rs if r["売買数"] >= MIN_TRADES]
            tpass = [r for r in valid if r["t値"] >= T_MIN]
            tneg = [r for r in valid if r["t値"] <= -T_MIN]
            cand = sorted([r for r in rs if r["候補"]], key=lambda r: -r["年率%"])
            tag = "" if len(sides) == 1 else f" シグナル:{sd}"
            print(f"\n[{g}{tag}] 銘柄 {rs[0]['銘柄数']} / 持ち続けた場合の年率 {rs[0]['持ち続けた年率%']:.2f}%")
            print(f"  売買{MIN_TRADES}回以上の設定 {len(valid)} / 超過のt値{T_MIN:g}以上 {len(tpass)}・{-T_MIN:g}以下 {len(tneg)}"
                  f"(偶然だけでもそれぞれ約{0.023 * len(valid):.0f}は出る目安) / 候補 {len(cand)}")
            for r in cand[:10]:
                print(f"  年率{r['年率%']:6.2f}% t{r['t値']:5.2f} 超過{r['平均超過%']:+.2f}% {r['売買数']:5d}回 | "
                      f"{r['パターン']} | {r['時間足']} | 上位足{r['上位足']} | 決済{r['決済']} | {r['向き']}")


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    e = sp.add_parser("explore")
    e.add_argument("--workers", type=int, default=max((os.cpu_count() or 2) - 1, 1))
    e.add_argument("--symbols")
    e.add_argument("--db", default=DB_PATH)
    e.add_argument("--sides", action="store_true")
    a = p.parse_args()
    return {"explore": cmd_explore}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
