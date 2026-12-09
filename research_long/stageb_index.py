#!/usr/bin/env python3
"""指数の候補(パターンの一括検証の候補)を、証拠金・レバレッジ・GMOの維持率を含めた売買で測り、1つ選ぶ。

  python stageb_index.py explore     # 探索期間(2000〜2015年): 候補 × 建玉の大きさ(A・B・C) × 倍率1〜9 を測り、
                                     # 年率の高い順にランダム200回と比べ、条件を満たした最初の1つを選ぶ
  python stageb_index.py confirm     # 選んだ1つだけを確認期間(2016〜2025年)で測る

定義(結果を見る前に固定。README.md の「指数の候補の次の段階」):
  - 対象: 指数のグループの6銘柄(日本225・米国30・米国S500・米国NQ100ミニ・米国半導体ETF・3倍ETF)。資金20万円
  - 売買: 候補のパターンの売買(patterns_long.py と同じ。シグナルは足の終値、約定は翌営業日の始値、逆ブレイクで決済)
  - 建玉の大きさ(倍率 = 建玉の合計 ÷ 資産):
      A: 1銘柄ごとに 倍率 × 資産 ÷ 6
      B: 持っている銘柄の数で分ける。新しく入るとき・決済するときに、持っている全ての建玉を 倍率 × 資産 ÷ 銘柄数 に合わせる
      C: 1銘柄ごとに 倍率 × 資産
  - 維持率: その日の安値(売りは高値)でも判定(sim.py)。1回でも割れたら不合格
  - ランダムとの比較: 同じ銘柄ごとに、同じ回数・同じ保有日数・同じ向きの売買を、重ならないように期間内の
    ランダムな日に置いた場合を200回(同じ建玉の大きさ・倍率)
  - 選び方: 違反のないものを年率の高い順に見て、ランダム200回の上位5%(95番目の百分位)と、
    持ち続ける方法(米国30・2倍・毎月)の探索期間の年率4.91%の両方を上回った最初の1つ(最大10個まで調べる)
"""
import argparse
import csv
import datetime as dt
import json
import os
import random
import sqlite3
import sys
import time

import numpy as np

import check_data as CD
import patterns_long as PL
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
PERIODS = {"explore": ("2000-01-01", "2015-12-31"), "confirm": ("2016-01-01", "2025-12-31")}
SYMS = ("^N225", "^DJI", "^GSPC", "^NDX", "SOXX", "SOXL")
SIZINGS = ("A", "B", "C")
LEVERAGES = range(1, 10)
HOLD_BAR = 4.91          # 持ち続ける方法(米国30・2倍・毎月)の探索期間の年率(%)
N_RANDOM = 200
MAX_TRY = 10
CAND_CSV = os.path.join(HERE, "results", "patterns_long_explore.csv")
OUT_CSV = os.path.join(HERE, "results", "stageb_index_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "stageb_index_selected.json")
TF_CODE = {"日足": "D", "週足": "W", "月足": "M"}
FLT_CODE = {"なし": (), "週足": ("W",), "月足": ("M",), "週足・月足": ("W", "M")}


# ---------------- 候補の売買の日付 ----------------
class Prep:
    """1銘柄の、全ての時間足の足・シグナル・上位足の向き・売買の対象の日(期間 [start, end]、end までのデータ)"""

    def __init__(self, con, sym, start, end, cal, names):
        got = PL.load_symbol(con, sym, end)
        self.ok = got is not None
        if not self.ok:
            return
        self.dates, o, h, l, c, _divs = got
        self.n = len(self.dates)
        elig = PL.eligible_days(self.dates, c, cal)
        inper = np.array([start <= d <= end for d in self.dates])
        self.can = elig & inper
        self.inper = inper
        self.bars, self.fi, self.la, self.sig, self.dirs, self.ctx = {}, {}, {}, {}, {}, {}
        for tf in PL.TFS:
            b, fi, la = PL.resample(self.dates, o, h, l, c, tf)
            if len(b["bc"]) < 10:
                continue
            self.bars[tf], self.fi[tf], self.la[tf] = b, fi, la
            self.ctx[tf] = PL.P.Ctx(b, sym, PL.TF_MIN[tf])
            self.sig[tf] = {nm: fn(self.ctx[tf]) for nm, _, _, fn in PL.SIGNALS if nm in names}
            self.dirs[tf] = PL.T.zigzag_dir(b["bh"], b["bl"])

    def trades(self, name, tf, flt, ex, inv):
        """[(向き, 約定の日の位置, 決済の日の位置 or None)](日足の位置)"""
        if not self.ok or tf not in self.ctx:
            return []
        la, fi = self.la[tf], self.fi[tf]
        n = len(la)
        ok_l, ok_s = self.can[la].copy(), self.can[la].copy()
        for f in flt:
            if f not in self.dirs:
                return []
            j = np.searchsorted(self.la[f], la, side="right") - 1
            m = np.where(j >= 0, self.dirs[f][np.maximum(j, 0)], 0)
            ok_l &= m == 1
            ok_s &= m == -1
        up, dn = self.ctx[tf].brk[ex]
        long, short = self.sig[tf][name]
        out = []
        for d_, e, x in PL.simulate(long, short, ok_l, ok_s, dn, up, n):
            out.append((-d_ if inv else d_, int(fi[e]), None if x is None else int(fi[x])))
        return out


def to_dates(prep, trades):
    return [(s, prep.dates[e], None if x is None else prep.dates[x], prep.dates[e - 1]) for s, e, x in trades]


def random_trades(prep, trades, rng):
    """同じ回数・同じ保有日数・同じ向きの売買を、重ならないように、期間内の入れる日からランダムに置く。"""
    if not trades:
        return []
    allowed = np.flatnonzero(np.r_[False, prep.can[:-1]] & prep.inper)
    if not len(allowed):
        return []
    a, b = int(allowed[0]), prep.n - 1
    lens = [((x if x is not None else b) - e) for _, e, x in trades]
    sides = [s for s, _, _ in trades]
    order = list(range(len(trades)))
    rng.shuffle(order)
    total = sum(lens)
    free = (b - a) - total
    if free < 0:
        return []
    k = len(order)
    cuts = sorted(rng.sample(range(free + k), k))
    out, pos = [], a
    prev = 0
    for i, idx in enumerate(order):
        gap = cuts[i] - i - prev
        prev = cuts[i] - i
        e = pos + gap
        x = e + lens[idx]
        out.append((sides[idx], e, None if x >= b else x))
        pos = x
    return out


# ---------------- 建玉の大きさ ----------------
class Planned:
    """決まった売買の日付で注文を出す戦略。sizing: A/B/C、lev: 倍率"""

    def __init__(self, plans, sizing, lev):
        self.sizing, self.lev = sizing, lev
        self.ent, self.ext = {}, {}
        for sym, lst in plans.items():
            for side, ed, xd, sigd in lst:
                self.ent[(sym, sigd)] = side
                if xd is not None:
                    self.ext[(sym, xd)] = True
        self.prev_of = {}

    def held_after(self, eng):
        """注文がすべて約定した後に持っている銘柄"""
        held = set(eng.pos)
        for o in eng.pending:
            if o[0] == "open":
                held.add(o[1])
            elif o[0] == "close":
                held.discard(o[1])
        return held

    def on_close(self, eng, market, d):
        orders = []
        changed = False
        held = self.held_after(eng)
        for sym, inst in eng.inst.items():
            if inst.market != market or d not in eng.d.s[sym].idx:
                continue
            nd = eng.d.s[sym].next_date(d)
            if nd and (sym, nd) in self.ext and sym in held:
                orders.append(("close", sym))
                held.discard(sym)
                changed = True
            if (sym, d) in self.ent and sym not in held:
                side = self.ent[(sym, d)]
                if self.sizing == "A":
                    frac = self.lev / 6
                elif self.sizing == "C":
                    frac = self.lev
                else:
                    frac = self.lev / (len(held) + 1)
                orders.append(("open", sym, side, frac, None))
                held.add(sym)
                changed = True
        if self.sizing == "B" and changed and held:
            frac = self.lev / len(held)
            new = {o[1] for o in orders if o[0] == "open"}
            for sym in held - new:
                orders.append(("resize", sym, frac))
        # 決済の日付: 決済は「シグナルの日の翌営業日の始値」。ext は決済の約定日で持つため、前日の終値で注文する
        return orders


def run_one(data, plans, sizing, lev, start, end):
    eng = S.Engine(data, [(s, "IDX") for s in SYMS], 200000, start, end, intraday=True)
    r = eng.run(Planned(plans, sizing, lev))
    return r, eng


# ---------------- 実行 ----------------
def load_candidates():
    with open(CAND_CSV, encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["グループ"] == "指数" and r["候補"] == "1"
                and r.get("シグナル", "両方") == "両方"]
    out = []
    for r in rows:
        out.append({"パターン": r["パターン"], "時間足": r["時間足"], "上位足": r["上位足"], "決済": r["決済"],
                    "向き": r["向き"], "探索の年率%": float(r["年率%"]),
                    "key": (r["パターン"], TF_CODE[r["時間足"]], FLT_CODE[r["上位足"]], r["決済"], r["向き"] == "逆向き")})
    return out


def prepare(db, period, names):
    start, end = PERIODS[period]
    con = sqlite3.connect(db)
    allsyms = [s for s, _ in S.load_universe(("IDX", "US", "JP", "REF"))]
    have = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM bars")}
    dts = {s: [d for (d,) in con.execute("SELECT date FROM bars WHERE symbol=? AND date<=? ORDER BY date", (s, end))]
           for s in allsyms if s in have}
    cal = CD.calendars(dts, {s: CD.market_of(s, "") for s in dts})
    preps = {s: Prep(con, s, start, end, cal[CD.market_of(s, "")], names) for s in SYMS if s in have}
    con.close()
    data = S.load_data(db, list(SYMS) + ["SPY", "QQQ", "DIA", "1321.T", "JPY=X"], end=end)
    return preps, data, start, end


def plans_for(preps, key):
    return {s: to_dates(p, p.trades(*key)) for s, p in preps.items() if p.ok}


def cmd_explore(a):
    cands = load_candidates()
    if a.limit:
        cands = cands[:a.limit]
    preps, data, start, end = prepare(a.db, "explore", {c["key"][0] for c in cands})
    print(f"探索期間 {start}〜{end} / 候補 {len(cands)} × 建玉の大きさ {len(SIZINGS)} × 倍率 {len(LEVERAGES)}", flush=True)
    rows, t0 = [], time.time()
    for ci, c in enumerate(cands, 1):
        plans = plans_for(preps, c["key"])
        for sz in SIZINGS:
            for lev in LEVERAGES:
                r, _ = run_one(data, plans, sz, lev, start, end)
                rows.append({**{k: v for k, v in c.items() if k != "key"}, "建玉": sz, "倍率": lev,
                             "年率%": 100 * r["年率"] if not r["違反"] else float("nan"), "違反": r["違反"],
                             "取引数": r["取引数"], "最大下落%": 100 * r["最大下落"], "見送り": r["見送り"]})
        print(f"  {ci}/{len(cands)} 候補 ({time.time() - t0:.0f}秒)", flush=True)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    ok = sorted([r for r in rows if not r["違反"] and r["取引数"] > 0], key=lambda r: -r["年率%"])
    print(f"\n違反なし {len(ok)} / 全体 {len(rows)}")
    for r in ok[:10]:
        print(f"  年率{r['年率%']:6.2f}% {r['建玉']} {r['倍率']}倍 落ち込み{r['最大下落%']:6.1f}% {r['取引数']}回 | "
              f"{r['パターン']} | {r['時間足']} | 上位足{r['上位足']} | 決済{r['決済']} | {r['向き']}")
    # 選び方: 年率の高い順に、ランダム200回の上位5%と4.91%を上回る最初の1つ
    keymap = {(c["パターン"], c["時間足"], c["上位足"], c["決済"], c["向き"]): c["key"] for c in cands}
    sel = None
    for r in ok[:MAX_TRY]:
        if r["年率%"] <= HOLD_BAR:
            print(f"  年率が{HOLD_BAR}%以下のため、ここで終了")
            break
        key = keymap[(r["パターン"], r["時間足"], r["上位足"], r["決済"], r["向き"])]
        base = {s: p.trades(*key) for s, p in preps.items() if p.ok}
        rng = random.Random(12345)
        vals = []
        for _ in range(N_RANDOM):
            plans = {s: to_dates(preps[s], random_trades(preps[s], t, rng)) for s, t in base.items()}
            rr, _ = run_one(data, plans, r["建玉"], r["倍率"], start, end)
            vals.append(-100.0 if rr["違反"] else 100 * rr["年率"])
        p95 = float(np.percentile(vals, 95))
        viol = sum(1 for v in vals if v == -100.0)
        passed = r["年率%"] > p95
        print(f"  ランダム200回: 上位5% {p95:.2f}% / 中央 {np.median(vals):.2f}% / 違反 {viol}回 → "
              f"{'合格' if passed else '不合格'}({r['パターン']} {r['時間足']} {r['建玉']} {r['倍率']}倍)", flush=True)
        if passed:
            sel = {**{k: r[k] for k in ("パターン", "時間足", "上位足", "決済", "向き", "建玉", "倍率", "年率%")},
                   "ランダムの上位5%": p95}
            break
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    print("\n選んだもの: " + (json.dumps(sel, ensure_ascii=False) if sel else "なし"))
    return 0


def cmd_confirm(a):
    if not os.path.exists(OUT_SEL):
        raise SystemExit("先に explore を実行してください")
    sel = json.load(open(OUT_SEL, encoding="utf-8"))
    if not sel:
        print("探索期間で選ばれたものがありません")
        return 1
    key = (sel["パターン"], TF_CODE[sel["時間足"]], FLT_CODE[sel["上位足"]], sel["決済"], sel["向き"] == "逆向き")
    preps, data, start, end = prepare(a.db, "confirm", {key[0]})
    plans = plans_for(preps, key)
    r, eng = run_one(data, plans, sel["建玉"], int(sel["倍率"]), start, end)
    print(f"確認期間 {start}〜{end}: {sel['パターン']} | {sel['時間足']} | 上位足{sel['上位足']} | 決済{sel['決済']} | "
          f"{sel['向き']} | 建玉{sel['建玉']} {sel['倍率']}倍(探索の年率 {sel['年率%']:.2f}%)")
    if r["違反"]:
        print(f"  違反 {eng.violations[0][0]}")
    else:
        print(f"  年率 {100 * r['年率']:.2f}% / 最大下落 {100 * r['最大下落']:.1f}% / 取引 {r['取引数']}回 / "
              f"最終資産 {eng.cash:,.0f}円")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm"])
    p.add_argument("--db", default=DB_PATH)
    p.add_argument("--limit", type=int, default=0)
    a = p.parse_args()
    return {"explore": cmd_explore, "confirm": cmd_confirm}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
