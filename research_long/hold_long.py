#!/usr/bin/env python3
"""指数CFDなどを、レバレッジをかけて持ち続ける方法の検証(GMOの維持率を、その日の安値でも保つ)。

  python hold_long.py explore     # 探索期間(2000〜2015年)で、対象×倍率×倍率の戻し方を全て測る
  python hold_long.py confirm     # 探索期間で選んだ1つ(違反なしで年率が最も高いもの)だけを、確認期間(2016〜2025年)で測る
  python hold_long.py final       # 同じ1つだけを、最終テスト(2026年)で測る(先に fetch_prices.py final で2026年を取得)

定義(結果を見る前に固定。README.md の「レバレッジをかけて持ち続ける方法」):
  - 対象: 日本225 / 米国30 / 米国S500 / 米国NQ100ミニ / 米国半導体ETF / 4つの指数を等分した組み合わせ
  - 倍率: 1〜9倍(建玉の合計 ÷ 資産)。資金20万円。数量は最小単位(指数0.1枚、ETF1株)に切り捨てる
  - 倍率の戻し方: 戻さない / 毎月初めの営業日に戻す / 毎日戻す。判断は前日の終値、売買は始値(スプレッドの半分)
  - 始め方: 期間の最初の、対象が全て売買の対象の日(上場・急変・欠けから250営業日)の終値で判断し、翌営業日の始値で買う
  - 維持率: その日の安値(売値)で評価した資産が、その時点の必要証拠金(安値での取引額 × 10%)を下回ったら違反
    (取引時間中のロスカットも避けるため)。違反したら、その組み合わせは不合格(その時点で終了)
  - コスト: sim.py と同じ(指数CFDは指数ETFの配当分の受け取り − 短期金利、ETFは金利調整額・権利調整額90%)
  - 年率: 始めた日の資産(20万円)から期間の最後の日の終値で評価した資産までの複利の年率
  - 選び方: 探索期間で違反がなく、年率が最も高いもの1つ。確認期間ではそれだけを測る
"""
import argparse
import csv
import datetime as dt
import math
import os
import sqlite3
import sys

import numpy as np

import check_data as CD
import patterns_long as PL
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
PERIODS = {"explore": ("2000-01-01", "2015-12-31"), "confirm": ("2016-01-01", "2025-12-31"),
           "final": ("2026-01-01", "2026-12-31"), "pre": ("1991-01-01", "1999-12-31")}
# pre: 探索期間より前の、まだ使っていない期間(選んだものの追加の確認だけに使う)
CAPITAL = 200000
TARGETS = {"日本225": ("^N225",), "米国30": ("^DJI",), "米国S500": ("^GSPC",), "米国NQ100ミニ": ("^NDX",),
           "米国半導体ETF": ("SOXX",), "4指数の等分": ("^N225", "^DJI", "^GSPC", "^NDX")}
LEVERAGES = range(1, 10)
POLICIES = ("戻さない", "毎月", "毎日")
RESULT = os.path.join(HERE, "results", "hold_explore.csv")


class Hold:
    """持ち続ける売買の計算。data は sim.Data。"""

    def __init__(self, data, syms, lev, policy, start, end, elig, capital=CAPITAL, risk=None, flip=None, boost=None, short=None,
                 gmo=False, base="資産"):
        self.d, self.syms, self.lev, self.policy = data, syms, lev, policy
        self.inst = {s: S.make_inst(s, "IDX") for s in syms}
        self.start, self.end, self.elig = start, end, elig
        self.cash = float(capital)
        self.capital = capital
        self.qty = {s: 0.0 for s in syms}
        self.px = {s: 0.0 for s in syms}       # 評価の基準の価格(中値)。損益は毎回 cash に入れて基準を更新する
        self.violation = None
        self.started = None
        self.curve = []
        self.costs = {"スプレッド": 0.0, "持ち越し": 0.0}
        self.n_trades = 0
        self.n_checks = 0        # 倍率を戻す判断をした回数
        self.log = []            # 売買の記録
        self.risk = risk         # risk(銘柄, 日付, 市場) が True なら「予兆あり」(翌営業日の始値で全て決済し、消えたら戻す)
        self.off = {s: False for s in syms}
        self.n_off = 0           # 予兆で決済した回数
        self.flip = flip         # 予兆の間、決済の代わりに売りに反転する倍率(None なら決済だけ。hold_flip.py)
        self.boost = boost       # boost(銘柄, 日付, 市場) が返す倍率の上乗せ(押し目で倍率を上げる。hold_dip.py)
        self.cur = {s: float(lev) for s in syms}      # 今の倍率
        self.want = {s: float(lev) for s in syms}     # 前日の終値で決めた倍率
        self.n_boost = 0
        self.short = short       # short(銘柄, 日付, 市場) が返す売りの倍率(予兆で何も持たない間だけ売る。0なら売らない。hold_dip.py)
        self.swant = {s: 0.0 for s in syms}
        self.n_short = 0
        # gmo=True: GMOの扱い(含み益は新しく建てる余力にも維持率にも入らず、含み損だけ入る)。px は建値(中値)のまま動かさず、
        #   倍率を上げる時(と売買の向きを変える時)は全て決済して建て直す(利益を確定して使う)。減らす時は一部を決済する
        # base="入金": 倍率をかける元を min(今の資産, 入金額) にする(増えた分は使わず、余裕として残す)
        self.gmo, self.base = gmo, base
        self.last = {s: 0.0 for s in syms}     # 最新の評価の価格(中値)
        self.n_rebuild = 0
        if flip or short:
            assert all(self.inst[s].kind == "idx" for s in syms), "売りへの反転は指数CFDだけ"

    def fx(self, s, d, strict):
        return 1.0 if self.inst[s].ccy == "JPY" else self.d.fx_at(d, strict=strict)

    def mark(self, s, price, d, strict):
        """建玉を price(中値)で評価し直し、差額を cash に入れる。gmo では損益を確定せず、最新の価格だけ覚える"""
        self.last[s] = price
        if self.gmo:
            return
        if self.qty[s]:
            self.cash += self.qty[s] * self.inst[s].unit * (price - self.px[s]) * self.fx(s, d, strict)
        self.px[s] = price

    def equity(self, prices, d, strict):
        """prices: {銘柄: 中値}。評価は売値(中値 − スプレッドの半分)。"""
        eq = self.cash
        for s in self.syms:
            if self.qty[s]:
                eq += self.unreal(s, prices, d, strict)
        return eq

    def ref(self, s):
        return self.last[s] if self.gmo else self.px[s]

    def unreal(self, s, prices, d, strict):
        """評価損益(買いは売値、売りは買値で評価)"""
        p = prices.get(s, self.ref(s))
        hs = self.inst[s].spread / 2 * (1 if self.qty[s] > 0 else -1)
        return self.qty[s] * self.inst[s].unit * (p * (1 - hs) - self.px[s]) * self.fx(s, d, strict)

    def maint_equity(self, prices, d, strict):
        """維持率の判定に使う資産。gmo では含み損だけ入れる(建玉ごと)"""
        if not self.gmo:
            return self.equity(prices, d, strict)
        return self.cash + sum(min(self.unreal(s, prices, d, strict), 0.0) for s in self.syms if self.qty[s])

    def required(self, prices, d, strict):
        return sum(abs(self.qty[s]) * self.inst[s].unit * prices.get(s, self.ref(s)) * self.fx(s, d, strict)
                   * self.inst[s].margin for s in self.syms)

    def rebalance(self, s, o, d, strict, prices, lev=None, reason=""):
        self.n_checks += 1
        inst = self.inst[s]
        eq = self.equity(prices, d, strict)
        if eq <= 0:
            return
        base = min(eq, self.capital) if self.base == "入金" else eq
        target = (self.cur[s] if lev is None else lev) * base / len(self.syms)
        unit_yen = inst.unit * o * self.fx(s, d, strict)
        sgn = -1 if target < 0 else 1
        q = sgn * round(math.floor(abs(target) / unit_yen / inst.step + 1e-6) * inst.step, 6)
        dq = q - self.qty[s]
        if abs(dq) < 1e-12:
            return
        self.log.append({"日付": d, "銘柄": s, "売買": "買い" if dq > 0 else "売り", "数量": round(abs(dq), 6),
                         "数量(後)": q, "始値": o, "約定値": o * (1 + inst.spread / 2) if dq > 0 else o * (1 - inst.spread / 2),
                         "理由": reason})
        cur = self.qty[s]
        if self.gmo:
            fx = self.fx(s, d, strict)
            self.last[s] = o
            if cur == 0 or cur * q < 0 or abs(q) > abs(cur):
                # 全て決済して建て直す(含み益は確定しないと使えないため)
                self.cash += cur * inst.unit * (o - self.px[s]) * fx
                vol = abs(cur) + abs(q)
                self.px[s] = o
                if cur:
                    self.n_rebuild += 1
                    self.log[-1]["理由"] += "(全て決済して建て直す)"
            else:
                # 一部を決済する(決済した分の損益を確定。残りの建値はそのまま)
                self.cash += (cur - q) * inst.unit * (o - self.px[s]) * fx
                vol = abs(dq)
                if q == 0:
                    self.px[s] = o
        else:
            self.mark(s, o, d, strict)
            vol = abs(dq)
        c = vol * unit_yen * inst.spread / 2
        self.cash -= c
        self.costs["スプレッド"] += c
        self.qty[s] = q
        self.n_trades += 1

    def latest(self, s, d, inclusive):
        """d の時点で分かっている最新の終値(inclusive=False なら d より前の日の終値)"""
        ser = self.d.s[s]
        i = ser.idx.get(d)
        if i is None or not inclusive:
            pdt = ser.prev_date(d)
            return float(ser.c[ser.idx[pdt]]) if pdt else None
        return float(ser.c[i])

    def known(self, d, market):
        """market の処理中に分かっている各銘柄の価格(日本の処理中は米国のその日の終値はまだ分からない)"""
        out = {}
        for s in self.syms:
            inc = market == "US" and self.inst[s].market == "JP"
            p = self.latest(s, d, inc)
            if p is not None:
                out[s] = p
        return out

    def run(self):
        series = {s: self.d.s[s] for s in self.syms}
        cal = sorted({x for s in self.syms for x in series[s].dates if self.start <= x <= self.end})
        waiting = False          # 開始を決め、まだ買っていない
        for d in cal:
            for market in ("JP", "US"):
                ms = [s for s in self.syms if self.inst[s].market == market and d in series[s].idx]
                if not ms:
                    continue
                strict = market == "JP"
                prices = self.known(d, market)
                # 始値: 開始の買い・倍率の戻し(判断は前日の終値。売買は始値)
                for s in ms:
                    o = float(series[s].o[series[s].idx[d]])
                    prices[s] = o
                    pdt = series[s].prev_date(d)
                    if self.off[s] and (self.flip or (self.short and (self.swant[s] or self.qty[s] < 0))):
                        k = self.flip if self.flip else self.swant[s]
                        if not k:
                            self.rebalance(s, o, d, strict, prices, lev=0.0, reason="戻り売りの終わり")
                        elif self.qty[s] >= 0:
                            if self.qty[s] > 0:
                                self.n_off += 1
                            if not self.flip:
                                self.n_short += 1
                            self.rebalance(s, o, d, strict, prices, lev=-k,
                                           reason="予兆で売りに反転" if self.flip else "戻り売り")
                        elif self.policy == "毎月" and pdt and pdt[:7] != d[:7]:
                            self.rebalance(s, o, d, strict, prices, lev=-k, reason="月初の調整(売り)")
                    elif self.off[s]:
                        if self.qty[s] > 0:
                            self.rebalance(s, o, d, strict, prices, lev=0.0, reason="予兆で決済")
                            self.n_off += 1
                    elif waiting and self.qty[s] == 0:
                        self.rebalance(s, o, d, strict, prices, reason="開始")
                    elif self.started and not waiting:
                        changed = self.want[s] != self.cur[s]
                        if changed and self.want[s] > self.cur[s]:
                            self.n_boost += 1
                        self.cur[s] = self.want[s]
                        if self.risk and self.qty[s] <= 0:
                            self.rebalance(s, o, d, strict, prices,
                                           reason="買いに戻す" if self.qty[s] < 0 else "再開")      # 予兆が消えたので戻す
                        elif changed and self.qty[s] > 0:
                            self.rebalance(s, o, d, strict, prices,
                                           reason="押し目で倍率を上げる" if self.cur[s] > self.lev else "倍率を戻す")
                        elif self.policy == "毎日" or (self.policy == "毎月" and pdt and pdt[:7] != d[:7]):
                            self.rebalance(s, o, d, strict, prices,
                                           reason="毎日の調整" if self.policy == "毎日" else "月初の調整")
                if waiting and all(self.qty[s] != 0 or self.off[s] for s in self.syms):
                    waiting = False
                # 安値での維持率(取引時間中のロスカットを避ける)
                if any(self.qty.values()):
                    low = dict(prices)
                    for s in ms:
                        ii = series[s].idx[d]
                        low[s] = float(series[s].l[ii] if self.qty[s] >= 0 else series[s].h[ii])   # 売りは高値
                    eq, req = self.maint_equity(low, d, strict), self.required(low, d, strict)
                    if eq < req:
                        self.violation = (d, eq, req)
                        break
                # 終値: 評価・持ち越し費用・予兆の判定
                for s in ms:
                    self.mark(s, float(series[s].c[series[s].idx[d]]), d, strict)
                    if self.qty[s]:
                        self.carry(s, d, strict)
                    if self.risk:
                        self.off[s] = bool(self.risk(s, d, market))
                    if self.boost:
                        self.want[s] = float(self.lev + self.boost(s, d, market))
                    if self.short:
                        self.swant[s] = float(self.short(s, d, market))
            if self.violation:
                break
            # 開始の判断: 全ての対象が、その日までの最新の日で売買の対象になった最初の日(終値の後)
            if not self.started:
                okk = True
                for s in self.syms:
                    ser = series[s]
                    last = d if d in ser.idx else ser.prev_date(d)
                    okk &= bool(last) and self.elig[s].get(last, False)
                if okk:
                    self.started, waiting = d, True
                    for s in self.syms:
                        self.px[s] = self.last[s] = self.latest(s, d, True)
            if self.started:
                self.curve.append((d, self.equity({s: self.latest(s, d, True) for s in self.syms}, d, False)))
        return self.result()

    def carry(self, s, d, strict):
        inst, ser = self.inst[s], self.d.s[s]
        fx = self.fx(s, d, strict)
        n = self.qty[s] * inst.unit * self.ref(s) * fx
        v = 0.0
        if inst.kind == "idx":
            ref = self.d.s.get(inst.ref)
            if ref is not None and d in ref.divs:
                pd_, pi = ref.prev_date(d), ser.prev_date(d)
                if pd_ and pi:
                    v += ref.divs[d] / float(ref.c[ref.idx[pd_]]) * float(ser.c[ser.idx[pi]]) * self.qty[s] * inst.unit * fx
            r = self.d.rate_at(inst.rate_ccy, d)
        else:
            if d in ser.divs:
                v += ser.divs[d] * self.qty[s] * inst.unit * fx * S.DIV_LONG
            rn = self.d.rate_now.get("USD", 0.0)
            r = self.d.rate_at("USD", d) + S.CFD_LONG_NOW - rn
        nd = ser.next_date(d)
        days = (dt.date.fromisoformat(nd) - dt.date.fromisoformat(d)).days if nd else 1
        c = n * r * days / 365
        self.cash += v - c
        self.costs["持ち越し"] += c - v

    def result(self):
        if not self.curve:
            return {"年率%": float("nan"), "違反": "", "開始": "", "最終資産": float("nan"), "最大下落%": float("nan")}
        d0, d1 = dt.date.fromisoformat(self.curve[0][0]), dt.date.fromisoformat(self.curve[-1][0])
        yrs = max((d1 - d0).days / 365.25, 1e-9)
        final = self.curve[-1][1]
        peak, mdd = -1e18, 0.0
        for _, v in self.curve:
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1) if peak > 0 else mdd
        cagr = (final / self.capital) ** (1 / yrs) - 1 if final > 0 else -1.0
        return {"年率%": 100 * cagr if not self.violation else float("nan"),
                "違反": self.violation[0] if self.violation else "", "開始": self.started or "",
                "最終資産": final, "最大下落%": 100 * mdd,
                "スプレッド": self.costs["スプレッド"], "持ち越し": self.costs["持ち越し"], "予兆で決済": self.n_off, "倍率を上げた": self.n_boost, "戻り売り": self.n_short, "建て直し": self.n_rebuild,
                "買い": sum(1 for x in self.log if x["理由"] in ("開始", "再開"))}


def eligibility(con, data, syms, end):
    """銘柄ごとの {日付: 売買の対象か}(patterns_long.py と同じ規則)"""
    allsyms = [s for s, _ in S.load_universe(("IDX", "US", "JP", "REF"))]
    have = set(data.s) | {s for (s,) in con.execute("SELECT DISTINCT symbol FROM bars")}
    dts = {s: [d for (d,) in con.execute("SELECT date FROM bars WHERE symbol=? AND date<=? ORDER BY date", (s, end))]
           for s in allsyms if s in have}
    mk = {s: CD.market_of(s, "") for s in dts}
    cal = CD.calendars(dts, mk)
    out = {}
    for s in syms:
        ser = data.s[s]
        e = PL.eligible_days(ser.dates, ser.c, cal[CD.market_of(s, "")])
        out[s] = dict(zip(ser.dates, e.tolist()))
    return out


def run_all(db, period, only=None):
    start, end = PERIODS[period]
    need = sorted({s for v in TARGETS.values() for s in v} | {"SPY", "QQQ", "DIA", "1321.T", "JPY=X"})
    data = S.load_data(db, need, end=end)
    con = sqlite3.connect(db)
    elig = eligibility(con, data, sorted({s for v in TARGETS.values() for s in v}), end)
    con.close()
    rows = []
    for name, syms in TARGETS.items():
        if any(s not in data.s for s in syms):
            continue
        for pol in POLICIES:
            for lev in LEVERAGES:
                if only and (name, pol, lev) != only:
                    continue
                r = Hold(data, syms, lev, pol, start, end, elig).run()
                rows.append({"対象": name, "倍率": lev, "戻し方": pol, **r})
    return rows


def show(rows):
    for r in rows:
        y = "  違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
        print(f"{r['対象']:<10} {r['倍率']}倍 {r['戻し方']:<4} {y}  最大下落{r['最大下落%']:6.1f}%  開始{r['開始']}")


def pick(rows):
    ok = [r for r in rows if not r["違反"] and r["年率%"] == r["年率%"]]
    return max(ok, key=lambda r: r["年率%"]) if ok else None


def cmd_explore(a):
    rows = run_all(a.db, "explore")
    show(rows)
    os.makedirs(os.path.dirname(RESULT), exist_ok=True)
    with open(RESULT, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    best = pick(rows)
    print("\n選んだもの(違反なしで年率が最も高い): " +
          (f"{best['対象']} {best['倍率']}倍 {best['戻し方']} 年率{best['年率%']:.2f}%" if best else "なし"))
    print(f"保存: {RESULT}")
    return 0


def cmd_confirm(a, period="confirm"):
    if not os.path.exists(RESULT):
        raise SystemExit("先に explore を実行してください")
    with open(RESULT, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["年率%"] = float(r["年率%"])
    best = pick(rows)
    if not best:
        print("探索期間で違反のないものがありません")
        return 1
    key = (best["対象"], best["戻し方"], int(best["倍率"]))
    label = {"confirm": "確認期間", "final": "最終テスト(2026年)"}[period]
    print(f"{label}で測るもの(探索期間で選んだ1つ): {key[0]} {key[2]}倍 {key[1]}(探索期間の年率 {best['年率%']:.2f}%)")
    rows = run_all(a.db, period, only=key)
    if not rows:
        print("データがありません(fetch_prices.py final で取得してください)")
        return 1
    show(rows)
    if period == "final":
        r = rows[0]
        print(f"  期間 {r['開始']}〜 / 最終資産 {r['最終資産']:,.0f}円(20万円から) / 違反 {r['違反'] or 'なし'}")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm", "final"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    if a.cmd == "final":
        return cmd_confirm(a, "final")
    return {"explore": cmd_explore, "confirm": cmd_confirm}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
