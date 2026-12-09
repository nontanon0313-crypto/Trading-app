#!/usr/bin/env python3
"""株・CFDの売買を日々計算する検証の仕組み(GMOクリック証券のコストと証拠金のルール)。

売買の時刻:
  判断は各市場の終値が確定した後(戦略の on_close)。約定は翌営業日の通常取引の始値(スプレッド込み)。
  ロスカット(1建玉ごとの逆指値)は、その日の安値・高値が届いたら逆指値の価格で決済。
  始値の時点で既に越えていた場合(窓開け)は始値で決済。
  同じ日付では、日本市場(9:00〜15:00)→ 米国市場(日本時間の夜〜翌朝)の順に処理する。

口座(資金は口座ごとに固定せず、振替で融通する前提。各口座の条件を合計で判定する):
  CFD   : 必要証拠金 = 取引額(中値) × 証拠金率。維持率100%(資産 ≥ 必要証拠金)を終値ごとに判定
  信用取引: 新規建て = 建玉の30%かつ最低30万円。維持 = 建玉の20%(終値で判定)
  現物   : 制度信用の買いを6か月の期限前に現引きしたもの。代金の全額が必要
  維持の条件を割った場合は「違反」として記録し、翌営業日の始値で全建玉を決済する(GMOの強制決済に相当)。
  取引時間中のロスカットも避けるため、その日の安値(売りは高値)で評価した資産でも判定する(intraday=True、既定)。

コスト:
  スプレッド    : 片道でスプレッドの半分(中値からの差)
  金利調整額    : 株式・ETFのCFD。買い = 米短期金利 + (今の買い料率 − 今の米短期金利)、
                  売り = (今の売り料率 + 今の米短期金利) − 米短期金利。暦日ごと(休日の分も含む)
  価格調整額    : 先物を参照する指数CFD。買い = 指数ETFの配当分の受け取り − 短期金利(暦日ごと)。売りは逆
  権利調整額    : 株式・ETFのCFDの配当。買いは90%を受け取り、売りは100%を支払う(権利落ち日)
  信用取引      : 制度信用の買い金利2.75%・売りの貸株料1.10%(暦日ごと)。配当は買いが源泉徴収後の額を受け取り、
                  売りが同じ額を支払う。逆日歩は過去のデータがないため計算しない
  評価          : 買いは終値の売値(中値 − スプレッドの半分)、売りは買値で評価する
"""
import bisect
import csv
import datetime as dt
import math
import os
import sqlite3

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")

# ---- GMOクリック証券の条件(2026年12月に確認した値) ----
CFD_LONG_NOW = 0.046      # 株式・ETFのCFDの買いの金利調整額(年率)
CFD_SHORT_NOW = 0.020     # 同 売り(年率)
STOCK_SPREAD = 0.005      # 株式・ETFのCFDのスプレッド(価格の割合)
DIV_LONG = 0.90           # 権利調整額: 買いの受け取り割合
DIV_SHORT = 1.00          # 権利調整額: 売りの支払い割合
JP_TAX = 0.20315          # 信用取引の配当落調整金の源泉徴収相当
SHINYO_BUY = 0.0275       # 制度信用の買い金利(年率)
SHINYO_SELL = 0.0110      # 制度信用の貸株料(年率)
SHINYO_INIT = 0.30        # 新規建ての保証金率
SHINYO_MIN = 300000       # 新規建ての最低保証金(円)
SHINYO_MAINT = 0.20       # 追証の基準(維持率)
SHINYO_MONTHS = 6         # 制度信用の返済期限
SHINYO_BUFFER_DAYS = 7    # 期限の何日前に現引き・決済を決めるか
DIV_MAX_YIELD = 0.20      # 1回の配当が前日の終値の20%を超えるものは、データの誤り(分割の調整漏れなど)として使わない

# 指数CFD: (取引単位, 最小数量, 証拠金率, スプレッド(価格の割合), 通貨, 配当分の計算に使うETF, 金利の通貨)
# スプレッドは公式の2026年1〜10月の平均実績(日本225 約6.4円、米国S500 約0.44、米国NQ100ミニ 約1.74、
# 米国30 約3.57(1・2月のみ掲載))を、2026年12月の価格水準で割った割合
INDEX = {
    "^N225": (10.0, 0.1, 0.10, 6.4 / 64000, "JPY", "1321.T", "JPY"),
    "^DJI": (0.1, 0.1, 0.10, 3.57 / 48000, "USD", "DIA", "USD"),
    "^GSPC": (1.0, 0.1, 0.10, 0.44 / 6900, "USD", "SPY", "USD"),
    "^NDX": (0.1, 0.1, 0.10, 1.74 / 25000, "USD", "QQQ", "USD"),
}
ETF_CFD = {"SOXX": 0.10, "SOXL": 0.20}   # 証拠金率(米国半導体ETFは指数CFD扱いで10%、3倍ETFはバラエティCFDで20%)


class Inst:
    """銘柄ごとの条件。kind: idx(先物の指数CFD) / cfd(株式・ETFのCFD) / jp(日本株の信用取引)"""

    def __init__(self, sym, kind, ccy, unit, min_qty, step, margin, spread, ref=None, rate_ccy="USD"):
        self.sym, self.kind, self.ccy, self.unit = sym, kind, ccy, unit
        self.min_qty, self.step, self.margin, self.spread = min_qty, step, margin, spread
        self.ref, self.rate_ccy = ref, rate_ccy
        self.market = "JP" if (sym.endswith(".T") or sym == "^N225") else "US"


def make_inst(sym, market):
    if sym in INDEX:
        u, mq, m, sp, ccy, ref, rc = INDEX[sym]
        return Inst(sym, "idx", ccy, u, mq, mq, m, sp, ref, rc)
    if sym in ETF_CFD:
        return Inst(sym, "cfd", "USD", 1.0, 1, 1, ETF_CFD[sym], STOCK_SPREAD)
    if market == "US":
        return Inst(sym, "cfd", "USD", 1.0, 1, 1, 0.20, STOCK_SPREAD)
    if market == "JP":
        return Inst(sym, "jp", "JPY", 1.0, 100, 100, SHINYO_INIT, 0.0)
    raise ValueError(f"売買の対象ではありません: {sym}")


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return dt.date(y, m, min(d.day, last))


# ---------------- データ ----------------
class Series:
    """1銘柄の日足。dates は 'YYYY-MM-DD' の昇順。"""

    def __init__(self, dates, o, h, l, c, divs=None):
        self.dates = list(dates)
        self.idx = {d: i for i, d in enumerate(self.dates)}
        self.o, self.h, self.l, self.c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
        self.divs = divs or {}   # 日付 -> 1株あたりの配当額

    def next_date(self, d):
        i = bisect.bisect_right(self.dates, d)
        return self.dates[i] if i < len(self.dates) else None

    def prev_date(self, d):
        i = bisect.bisect_left(self.dates, d) - 1
        return self.dates[i] if i >= 0 else None


class Data:
    """価格・配当・為替・金利。end より後(2026年)の価格は読まない。"""

    def __init__(self, series, fx=None, rates=None, rate_now=None):
        self.s = series                      # 銘柄 -> Series
        self.fx = fx                         # Series(JPY=X)
        self.rates = rates or {}             # 通貨 -> [(YYYY-MM-01, 年率)] 昇順
        self.rate_now = rate_now or {}       # 通貨 -> 最新の年率(GMOの今の料率との差を求める)

    def fx_at(self, d, strict=False):
        if self.fx is None:
            return 1.0
        i = (bisect.bisect_left if strict else bisect.bisect_right)(self.fx.dates, d) - 1
        if i < 0:
            return float(self.fx.c[0])
        return float(self.fx.c[i])

    def rate_at(self, ccy, d):
        r = self.rates.get(ccy)
        if not r:
            return 0.0
        i = bisect.bisect_right([x[0] for x in r], d) - 1
        return r[max(i, 0)][1]


def clean_divs(dates, closes, divs):
    """配当のうち、前日の終値に対する割合が DIV_MAX_YIELD を超えるものを除く。戻り値: (使う配当, 除いた配当の一覧)"""
    keep, bad = {}, []
    for d, v in sorted(divs.items()):
        i = bisect.bisect_left(dates, d) - 1
        if i < 0:
            bad.append((d, v, None))
            continue
        if v / closes[i] > DIV_MAX_YIELD:
            bad.append((d, v, closes[i]))
        else:
            keep[d] = v
    return keep, bad


def load_data(db=DB_PATH, symbols=None, end="2025-12-31"):
    con = sqlite3.connect(db)
    if symbols is None:
        symbols = [s for (s,) in con.execute("SELECT DISTINCT symbol FROM bars")]
    series = {}
    for s in symbols:
        rows = con.execute("SELECT date, open, high, low, close FROM bars WHERE symbol=? AND date<=? "
                           "AND open>0 AND high>0 AND low>0 AND close>0 ORDER BY date", (s, end)).fetchall()
        if not rows:
            continue
        divs = {d: v for d, v in con.execute(
            "SELECT date, value FROM events WHERE symbol=? AND kind='div' AND date<=?", (s, end))}
        d, o, h, l, c = zip(*rows)
        divs, _bad = clean_divs(list(d), list(c), divs)
        series[s] = Series(d, o, h, l, c, divs)
    fx = series.pop("JPY=X", None)
    rates, now = {}, {}
    try:
        for ccy in ("USD", "JPY"):
            r = con.execute("SELECT date, value FROM macro WHERE series=? ORDER BY date", (ccy,)).fetchall()
            if r:
                now[ccy] = r[-1][1] / 100
                rates[ccy] = [(x[0], x[1] / 100) for x in r if x[0] <= end]
    except sqlite3.OperationalError:
        pass
    return Data(series, fx, rates, now)


def load_universe(markets=("IDX", "US", "JP")):
    out = []
    for f in ("universe_base.csv", "universe_jp.csv"):
        p = os.path.join(HERE, f)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                out += [(r["symbol"], r["market"]) for r in csv.DictReader(fh) if r["market"] in markets]
    return out


# ---------------- 売買の計算 ----------------
class Pos:
    def __init__(self, inst, side, qty, px, date, stop):
        self.inst, self.side, self.qty, self.px, self.date, self.stop = inst, side, qty, px, date, stop
        self.genbiki = False      # 現引き済み(現物)
        self.deadline = add_months(dt.date.fromisoformat(date), SHINYO_MONTHS) if inst.kind == "jp" else None
        self.cost = 0.0           # 金利・価格調整額などの累計(円、支払いが正)
        self.div = 0.0            # 配当の受け払いの累計(円、受け取りが正)


class Engine:
    """strategy.on_close(engine, market, date) が注文を返す。
    注文: ("open", 銘柄, 向き(+1/-1), 資産に対する取引額の割合, 逆指値の幅(割合、なしはNone)) /
          ("close", 銘柄) / ("resize", 銘柄, 資産に対する取引額の割合)(持っている建玉の数量を増減する)"""

    def __init__(self, data, universe, capital=200000, start="2000-01-01", end="2015-12-31", intraday=True):
        self.d = data
        self.inst = {}
        for s, m in universe:
            if s in data.s:
                self.inst[s] = make_inst(s, m)
        self.capital, self.cash = capital, float(capital)
        self.start, self.end = start, end
        self.pos = {}                 # 銘柄 -> Pos
        self.pending = []             # 翌営業日の始値で執行する注文
        self.trades, self.violations, self.curve = [], [], []
        self.cost_total = {"スプレッド": 0.0, "金利・価格調整額": 0.0, "配当(受取−支払)": 0.0}
        self.skipped = 0              # 証拠金不足で見送った新規注文
        self.phase = None             # 処理中の (市場, 'open'/'close')。まだ確定していない価格を使わないため
        self.intraday = intraday

    # ---- 価格と評価 ----
    def fx(self, inst, d):
        # 日本市場の処理中は、その日の為替の終値(日本時間の夜以降に確定)を使わない
        return 1.0 if inst.ccy == "JPY" else self.d.fx_at(d, strict=bool(self.phase and self.phase[0] == "JP"))

    def strict(self, inst):
        """その日の終値がまだ確定していない時点か(同じ市場の始値の時点、または日本市場の処理中の米国の銘柄)"""
        if not self.phase:
            return False
        m, stage = self.phase
        return (stage == "open" and inst.market == m) or (m == "JP" and inst.market == "US")

    def last_close(self, sym, d):
        s = self.d.s[sym]
        i = (bisect.bisect_left if self.strict(self.inst[sym]) else bisect.bisect_right)(s.dates, d) - 1
        return float(s.c[i]) if i >= 0 else None

    def value(self, p, d):
        """評価損益(円)。買いは売値、売りは買値で評価。"""
        c = self.last_close(p.inst.sym, d)
        hs = p.inst.spread / 2
        mark = c * (1 - hs) if p.side > 0 else c * (1 + hs)
        return p.side * p.qty * p.inst.unit * (mark - p.px) * self.fx(p.inst, d)

    def notional(self, p, d):
        return p.qty * p.inst.unit * self.last_close(p.inst.sym, d) * self.fx(p.inst, d)

    def equity(self, d):
        return self.cash + sum(self.value(p, d) for p in self.pos.values())

    def req(self, d, mode="maint", extra=None):
        """必要額(円)を口座の種類ごとに返す。mode='maint'(維持)/'init'(新規建て)。"""
        cfd = shinyo = genbutsu = 0.0
        items = list(self.pos.values()) + ([extra] if extra else [])
        for p in items:
            n = self.notional(p, d)
            if p.inst.kind == "jp":
                if p.genbiki:
                    genbutsu += n
                else:
                    shinyo += n * (SHINYO_INIT if mode == "init" else SHINYO_MAINT)
            else:
                cfd += n * p.inst.margin
        return cfd, shinyo, genbutsu

    def hist(self, sym, d):
        """戦略が使う、d の終値までの日足(未来の値を含まない)。(日付, 始値, 高値, 安値, 終値)"""
        s = self.d.s[sym]
        i = bisect.bisect_right(s.dates, d)
        return s.dates[:i], s.o[:i], s.h[:i], s.l[:i], s.c[:i]

    # ---- 約定 ----
    def fill_px(self, inst, side, px, opening):
        hs = inst.spread / 2
        if opening:
            return px * (1 + hs) if side > 0 else px * (1 - hs)
        return px * (1 - hs) if side > 0 else px * (1 + hs)

    def spread_cost(self, inst, qty, px, d):
        return qty * inst.unit * px * inst.spread / 2 * self.fx(inst, d)

    def close_pos(self, sym, px_mid, d, reason):
        p = self.pos.pop(sym)
        px = self.fill_px(p.inst, p.side, px_mid, opening=False)
        pnl = p.side * p.qty * p.inst.unit * (px - p.px) * self.fx(p.inst, d)
        self.cash += pnl
        pnl += getattr(p, "realized", 0.0)
        self.cost_total["スプレッド"] += self.spread_cost(p.inst, p.qty, px_mid, d)
        self.trades.append({"銘柄": sym, "向き": p.side, "数量": p.qty, "建値": p.px, "建日": p.date,
                            "決済値": px, "決済日": d, "理由": reason, "売買損益": pnl,
                            "コスト": p.cost, "配当": p.div, "損益": pnl - p.cost + p.div})

    def open_pos(self, inst, side, frac, stop_frac, px_mid, d):
        eq = self.equity(d)
        if eq <= 0:
            return False
        px = self.fill_px(inst, side, px_mid, opening=True)
        unit_yen = inst.unit * px_mid * self.fx(inst, d)
        qty = round(math.floor(frac * eq / unit_yen / inst.step + 1e-6) * inst.step, 6)
        if qty < inst.min_qty - 1e-9:
            self.skipped += 1
            return False
        stop = None if stop_frac is None else (px * (1 - stop_frac) if side > 0 else px * (1 + stop_frac))
        p = Pos(inst, side, qty, px, d, stop)
        cfd, sh, gb = self.req(d, "init", extra=p)
        if inst.kind == "jp":
            avail = eq - cfd - gb
            if avail < max(SHINYO_MIN, sh) or eq < cfd + sh + gb:
                self.skipped += 1
                return False
        elif eq < cfd + sh + gb:
            self.skipped += 1
            return False
        self.pos[inst.sym] = p
        self.cost_total["スプレッド"] += self.spread_cost(inst, qty, px_mid, d)
        return True

    def resize_pos(self, sym, frac, px_mid, d):
        """建玉の数量を「資産 × frac」に合わせる。減らす分はその場で決済(売買損益を確定)、増やす分は平均の建値に加える。"""
        p = self.pos[sym]
        inst = p.inst
        eq = self.equity(d)
        unit_yen = inst.unit * px_mid * self.fx(inst, d)
        q = round(math.floor(max(frac, 0) * max(eq, 0) / unit_yen / inst.step + 1e-6) * inst.step, 6)
        dq = q - p.qty
        if abs(dq) < 1e-9:
            return
        if q < inst.min_qty - 1e-9:
            self.close_pos(sym, px_mid, d, "数量の調整")
            return
        if dq < 0:
            px = self.fill_px(inst, p.side, px_mid, opening=False)
            pnl = p.side * (-dq) * inst.unit * (px - p.px) * self.fx(inst, d)
            self.cash += pnl
            p.realized = getattr(p, "realized", 0.0) + pnl
            p.qty = q
        else:
            px = self.fill_px(inst, p.side, px_mid, opening=True)
            new = Pos(inst, p.side, dq, px, d, None)
            cfd, sh, gb = self.req(d, "init", extra=new)
            if eq < cfd + sh + gb:
                self.skipped += 1
                return
            p.px = (p.px * p.qty + px * dq) / q
            p.qty = q
        self.cost_total["スプレッド"] += self.spread_cost(inst, abs(dq), px_mid, d)

    def check_intraday(self, market, d, sym_today):
        """その日の安値(売りは高値)で、この市場の建玉を評価した資産が、必要額を下回っていないか。"""
        if not self.pos:
            return
        eq, cfd, sh, gb = self.cash, 0.0, 0.0, 0.0
        for sym, p in self.pos.items():
            s = self.d.s[sym]
            hs = p.inst.spread / 2
            if p.inst.market == market and sym in sym_today:
                i = s.idx[d]
                mid = float(s.l[i]) if p.side > 0 else float(s.h[i])
            else:
                mid = self.last_close(sym, d)
            mark = mid * (1 - hs) if p.side > 0 else mid * (1 + hs)
            fx = self.fx(p.inst, d)
            eq += p.side * p.qty * p.inst.unit * (mark - p.px) * fx
            n = p.qty * p.inst.unit * mid * fx
            if p.inst.kind == "jp":
                if p.genbiki:
                    gb += n
                else:
                    sh += n * SHINYO_MAINT
            else:
                cfd += n * p.inst.margin
        if eq < cfd + sh + gb:
            self.violations.append((d, market + "(取引時間中)", eq, cfd + sh + gb))
            for sym in self.pos:
                if not any(o[0] == "close" and o[1] == sym for o in self.pending):
                    self.pending.append(("close", sym, "維持率割れ(取引時間中)"))

    # ---- 1市場の1日 ----
    def on_open(self, market, d, sym_today):
        todo, keep = [], []
        for o in self.pending:
            inst = self.inst.get(o[1])
            if inst and inst.market == market and o[1] in sym_today:
                todo.append(o)
            else:
                keep.append(o)
        self.pending = keep
        self.phase = (market, "open")
        for o in todo:                       # 決済を先に
            if o[0] == "close" and o[1] in self.pos:
                self.close_pos(o[1], float(self.d.s[o[1]].o[self.d.s[o[1]].idx[d]]), d, o[2] if len(o) > 2 else "決済")
        for o in todo:
            if o[0] == "resize" and o[1] in self.pos:
                s = self.d.s[o[1]]
                self.resize_pos(o[1], o[2], float(s.o[s.idx[d]]), d)
        for o in todo:
            if o[0] == "open" and o[1] not in self.pos:
                s = self.d.s[o[1]]
                self.open_pos(self.inst[o[1]], o[2], o[3], o[4], float(s.o[s.idx[d]]), d)
        self.phase = (market, "close")

    def on_stops(self, market, d, sym_today):
        for sym in [s for s, p in self.pos.items() if p.inst.market == market and s in sym_today]:
            p = self.pos[sym]
            if p.stop is None:
                continue
            s = self.d.s[sym]
            i = s.idx[d]
            hs = p.inst.spread / 2
            if p.side > 0:
                # 逆指値は売値(中値 − スプレッドの半分)で判定
                if s.o[i] * (1 - hs) <= p.stop:
                    self.close_pos(sym, float(s.o[i]), d, "逆指値(窓開け)")
                elif s.l[i] * (1 - hs) <= p.stop:
                    self.close_pos(sym, p.stop / (1 - hs), d, "逆指値")
            else:
                if s.o[i] * (1 + hs) >= p.stop:
                    self.close_pos(sym, float(s.o[i]), d, "逆指値(窓開け)")
                elif s.h[i] * (1 + hs) >= p.stop:
                    self.close_pos(sym, p.stop / (1 + hs), d, "逆指値")

    def on_close(self, market, d, sym_today, strategy):
        for sym, p in list(self.pos.items()):
            if p.inst.market != market or sym not in sym_today:
                continue
            s = self.d.s[sym]
            fx = self.fx(p.inst, d)
            # 配当(権利落ち日に、前日の終値の時点で持っていた建玉)
            if d in s.divs and p.date < d:
                amt = s.divs[d] * p.qty * p.inst.unit * fx
                if p.inst.kind == "jp":
                    v = amt * (1 - JP_TAX) * p.side
                elif p.inst.kind == "cfd":
                    v = amt * (DIV_LONG if p.side > 0 else -DIV_SHORT)
                else:
                    v = 0.0
                self.cash += v
                p.div += v
                self.cost_total["配当(受取−支払)"] += v
            if p.inst.kind == "idx":
                ref = self.d.s.get(p.inst.ref)
                if ref is not None and d in ref.divs and p.date < d:
                    pd_ = ref.prev_date(d)
                    pi = s.prev_date(d)
                    if pd_ and pi:
                        pts = ref.divs[d] * float(s.c[s.idx[pi]]) / float(ref.c[ref.idx[pd_]])
                        v = p.side * pts * p.qty * p.inst.unit * fx
                        self.cash += v
                        p.cost -= v
                        self.cost_total["金利・価格調整額"] -= v
            # 金利(暦日。次の営業日までの日数分を、この終値で計上)
            nd = s.next_date(d)
            days = (dt.date.fromisoformat(nd) - dt.date.fromisoformat(d)).days if nd else 1
            n = self.notional(p, d)
            r = self.d.rate_at(p.inst.rate_ccy, d)
            rn = self.d.rate_now.get(p.inst.rate_ccy, r)
            if p.inst.kind == "cfd":
                ann = (r + CFD_LONG_NOW - rn) if p.side > 0 else (CFD_SHORT_NOW + rn - r)
            elif p.inst.kind == "idx":
                ann = r if p.side > 0 else -r
            elif p.genbiki:
                ann = 0.0
            else:
                ann = SHINYO_BUY if p.side > 0 else SHINYO_SELL
            c = n * ann * days / 365
            self.cash -= c
            p.cost += c
            self.cost_total["金利・価格調整額"] += c
            # 制度信用の期限: 期限の7日前を過ぎたら、買いは現引き(資金があれば)、それ以外は翌営業日に決済
            if p.inst.kind == "jp" and not p.genbiki and \
                    dt.date.fromisoformat(d) + dt.timedelta(days=SHINYO_BUFFER_DAYS) >= p.deadline:
                eq = self.equity(d)
                cfd, sh, gb = self.req(d)
                if p.side > 0 and eq - cfd - gb - (sh - n * SHINYO_MAINT) >= n:
                    p.genbiki = True
                elif not any(o[0] == "close" and o[1] == sym for o in self.pending):
                    self.pending.append(("close", sym, "信用期限"))
        # 維持の判定
        eq = self.equity(d)
        cfd, sh, gb = self.req(d)
        if self.pos and eq < cfd + sh + gb:
            self.violations.append((d, market, eq, cfd + sh + gb))
            for sym in self.pos:
                if not any(o[0] == "close" and o[1] == sym for o in self.pending):
                    self.pending.append(("close", sym, "維持率割れ"))
        # 戦略の判断
        if strategy is not None and self.start <= d <= self.end:
            for o in strategy.on_close(self, market, d) or []:
                self.pending.append(o)

    def run(self, strategy):
        cal = {"JP": set(), "US": set()}
        for sym, inst in self.inst.items():
            cal[inst.market].update(x for x in self.d.s[sym].dates if self.start <= x <= self.end)
        days = sorted(cal["JP"] | cal["US"])
        for d in days:
            for m in ("JP", "US"):
                if d not in cal[m]:
                    continue
                today = {s for s, i in self.inst.items() if i.market == m and d in self.d.s[s].idx}
                self.on_open(m, d, today)
                self.on_stops(m, d, today)
                if self.intraday:
                    self.check_intraday(m, d, today)
                self.on_close(m, d, today, strategy if d < days[-1] else None)
            self.phase = None
            self.curve.append((d, self.equity(d)))
        # 期間の最終日に残っている建玉は、最終日の終値で決済したものとする
        last = days[-1] if days else self.end
        for sym in list(self.pos):
            self.close_pos(sym, self.last_close(sym, last), last, "期間終了")
        if self.curve:
            self.curve[-1] = (last, self.cash)
        return self.result()

    def result(self):
        if not self.curve:
            return {"年率": 0.0, "最終資産": self.cash, "違反": len(self.violations)}
        d0, d1 = dt.date.fromisoformat(self.curve[0][0]), dt.date.fromisoformat(self.curve[-1][0])
        yrs = max((d1 - d0).days / 365.25, 1e-9)
        final = self.curve[-1][1]
        cagr = (final / self.capital) ** (1 / yrs) - 1 if final > 0 else -1.0
        peak, mdd = -1e18, 0.0
        for _, v in self.curve:
            peak = max(peak, v)
            if peak > 0:
                mdd = min(mdd, v / peak - 1)
        return {"年率": cagr, "最終資産": final, "最大下落": mdd, "違反": len(self.violations),
                "取引数": len(self.trades), "見送り": self.skipped, "コスト": dict(self.cost_total)}
