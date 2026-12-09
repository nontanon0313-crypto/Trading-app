#!/usr/bin/env python3
"""指数の「売りの合図で買う」候補(売り側のみ・逆向き)を、リスクに応じた倍率とGMOの維持率で測り、1つ選ぶ。

  python stageb2_index.py explore    # 探索期間(2000〜2015年): 候補を全て測り、年率の高い順にランダム200回と比べて1つ選ぶ
  python stageb2_index.py confirm    # 選んだ1つだけを確認期間(2016〜2025年)で測る
  python stageb2_index.py pre        # 選んだ1つだけを1991〜1999年(まだ使っていない期間)で測る
  python stageb2_index.py final      # 選んだ1つだけを2026年で測る(先に2026年のデータを取得)

定義(結果を見る前に固定。README.md の「指数の売りの合図で買う方法」):
  - 候補: results/patterns_long_explore_sides.csv の 指数・売り側のみ・逆向き・候補 のうち、売買100回以上のもの
    (前回の指数の段階で、売買32回の組み合わせが偶然選ばれた教訓)
  - 対象: 日本225・米国30・米国S500・米国NQ100ミニ・米国半導体ETF(1倍)。3倍ETF(SOXL)は外す
  - 売買: そのパターンの売りのシグナル(上げ止まり・下落の合図)が出たら、翌営業日の始値で買う。決済は同じ時間足の逆ブレイク
  - 倍率(リスクに応じる): 銘柄ごとに、過去250営業日で最大の1日の下げの2倍を最悪の下げ x とし、
    倍率 = (1 ÷ 5) ÷ (x + 0.1 × (1 − x))(必要証拠金10%)。入るときに決め、毎日の終値で、その日の資産で計算し直した倍率を
    超えていたら、翌営業日の始値で許容まで減らす(増やさない)
  - 維持率: その日の安値でも判定。1回でも割れたら不合格
  - 比べる相手: ランダム200回(銘柄ごとに同じ回数・保有日数・向きの売買をランダムな日に置き、同じ倍率の決め方)の上位5%と、
    今の運用(米国S500・3倍・高値から10%)の探索期間の年率6.48%
  - 選び方: 違反のないものを年率の高い順に見て、両方を上回った最初の1つ。確認期間・1991〜1999年・2026年で確かめる
"""
import argparse
import csv
import json
import os
import random
import sys
import time

import numpy as np

import momentum_us as M
import sim as S
import stageb_index as SB

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
PERIODS = {"explore": ("2000-01-01", "2015-12-31"), "confirm": ("2016-01-01", "2025-12-31"),
           "pre": ("1991-01-01", "1999-12-31"), "final": ("2026-01-01", "2026-12-31")}
SYMS = ("^N225", "^DJI", "^GSPC", "^NDX", "SOXX")
SLOTS = 5
MARGIN = 0.10
MIN_TRADES = 100
HOLD_BAR = 6.48
N_RANDOM = 200
CAND_CSV = os.path.join(HERE, "results", "patterns_long_explore_sides.csv")
OUT_CSV = os.path.join(HERE, "results", "stageb2_index_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "stageb2_index_selected.json")


def load_candidates(path=None):
    with open(path or CAND_CSV, encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["グループ"] == "指数" and r.get("シグナル") == "売り側のみ"
                and r["向き"] == "逆向き" and r["候補"] == "1" and int(r["売買数"]) >= MIN_TRADES]
    return [{"パターン": r["パターン"], "時間足": r["時間足"], "上位足": r["上位足"], "決済": r["決済"],
             "探索の年率%(レバレッジなし)": float(r["年率%"]), "売買数(探索)": int(r["売買数"]),
             "key": (r["パターン"], SB.TF_CODE[r["時間足"]], SB.FLT_CODE[r["上位足"]], r["決済"])} for r in rows]


def sell_side_trades(prep, key):
    """売りのシグナルだけで、逆向き(=買い)に入る売買 [(+1, 約定の日の位置, 決済の日の位置 or None)]"""
    name, tf, flt, ex = key
    if not prep.ok or tf not in prep.ctx:
        return []
    la, fi = prep.la[tf], prep.fi[tf]
    n = len(la)
    ok_s = prep.can[la].copy()
    for f in flt:
        if f not in prep.dirs:
            return []
        j = np.searchsorted(prep.la[f], la, side="right") - 1
        m = np.where(j >= 0, prep.dirs[f][np.maximum(j, 0)], 0)
        ok_s &= m == -1
    up, dn = prep.ctx[tf].brk[ex]
    long, short = prep.sig[tf][name]
    out = []
    for d_, e, x in M.PL.simulate(long, short, np.zeros(n, bool), ok_s, dn, up, n):
        out.append((-d_, int(fi[e]), None if x is None else int(fi[x])))
    return out


class RiskPlanned(SB.Planned):
    """計画した売買を、リスクに応じた倍率で行い、毎日の終値で許容を超えた建玉を減らす"""

    def __init__(self, plans):
        super().__init__(plans, "A", 1)
        self.n_adjust = 0

    def allowed(self, eng, s, d):
        ser = eng.d.s[s]
        x = M.RISK_MULT * M.worst_drop(ser, ser.idx[d])
        return M.leverage_for(x, SLOTS, margin=MARGIN)

    def on_close(self, eng, market, d):
        orders = []
        held = self.held_after(eng)
        busy = {o[1] for o in eng.pending}
        eq = eng.equity(d)
        for sym, inst in eng.inst.items():
            if inst.market != market or d not in eng.d.s[sym].idx:
                continue
            nd = eng.d.s[sym].next_date(d)
            if nd and (sym, nd) in self.ext and sym in held:
                orders.append(("close", sym))
                held.discard(sym)
                continue
            if (sym, d) in self.ent and sym not in held:
                orders.append(("open", sym, +1, self.allowed(eng, sym, d), None))
                held.add(sym)
                continue
            if sym in eng.pos and sym not in busy and eq > 0:
                a = self.allowed(eng, sym, d)
                if eng.notional(eng.pos[sym], d) / eq > a:
                    self.n_adjust += 1
                    orders.append(("resize", sym, a))
        return orders


def prepare(db, period, names):
    start, end = PERIODS[period]
    SB.PERIODS[period] = (start, end)
    old = SB.SYMS
    SB.SYMS = SYMS
    try:
        preps, data, _s, _e = SB.prepare(db, period, names)
    finally:
        SB.SYMS = old
    return preps, data, start, end


def run_plans(data, plans, start, end):
    eng = S.Engine(data, [(s, "IDX") for s in SYMS if s in data.s], 200000, start, end, intraday=True)
    st = RiskPlanned(plans)
    r = eng.run(st)
    return r, eng, st


def plans_of(preps, key, rng=None):
    out = {}
    for s, p in preps.items():
        t = sell_side_trades(p, key)
        if rng is not None:
            t = SB.random_trades(p, t, rng)
        out[s] = SB.to_dates(p, t)
    return out


def cmd_explore(a):
    cands = load_candidates()
    print(f"候補 {len(cands)}(指数・売り側のみ・逆向き・売買{MIN_TRADES}回以上)", flush=True)
    if not cands:
        return 1
    preps, data, start, end = prepare(a.db, "explore", {c["key"][0] for c in cands})
    rows = []
    for c in cands:
        r, eng, st = run_plans(data, plans_of(preps, c["key"]), start, end)
        rows.append({**{k: v for k, v in c.items() if k != "key"},
                     "年率%": 100 * r["年率"] if not r["違反"] else float("nan"),
                     "違反": eng.violations[0][0] if r["違反"] else "", "最大下落%": 100 * r["最大下落"],
                     "取引数": r["取引数"], "途中の調整": st.n_adjust, "最終資産": eng.cash})
        x = rows[-1]
        print(f"  {x['パターン']} | {x['時間足']} | 上位足{x['上位足']} | 決済{x['決済']} | " +
              (f"違反 {x['違反']}" if x["違反"] else f"年率{x['年率%']:6.2f}%") +
              f"  落ち込み{x['最大下落%']:6.1f}%  取引{x['取引数']}回  途中の調整{x['途中の調整']}回", flush=True)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    ok = sorted([r for r in rows if not r["違反"] and r["取引数"] > 0], key=lambda r: -r["年率%"])
    keymap = {(c["パターン"], c["時間足"], c["上位足"], c["決済"]): c["key"] for c in cands}
    sel = None
    for r in ok:
        if r["年率%"] <= HOLD_BAR:
            print(f"  年率が{HOLD_BAR}%以下のため、ここで終了")
            break
        key = keymap[(r["パターン"], r["時間足"], r["上位足"], r["決済"])]
        rng = random.Random(777)
        vals, t0 = [], time.time()
        for _ in range(N_RANDOM):
            rr, _, _ = run_plans(data, plans_of(preps, key, rng), start, end)
            vals.append(-100.0 if rr["違反"] else 100 * rr["年率"])
        p95 = float(np.percentile(vals, 95))
        passed = r["年率%"] > p95
        print(f"  ランダム{N_RANDOM}回({time.time() - t0:.0f}秒): 上位5% {p95:.2f}% / 中央 {np.median(vals):.2f}% / "
              f"違反 {sum(1 for v in vals if v == -100.0)}回 → {'合格' if passed else '不合格'}"
              f"({r['パターン']} {r['時間足']} 年率{r['年率%']:.2f}%)", flush=True)
        if passed:
            sel = {k: r[k] for k in ("パターン", "時間足", "上位足", "決済", "年率%")}
            sel["ランダムの上位5%"] = p95
            break
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    print("\n選んだもの: " + (json.dumps(sel, ensure_ascii=False) if sel else "なし"))
    return 0


def cmd_check(a, period):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel:
        print("探索期間で選ばれたものがありません(先に explore)")
        return 1
    key = (sel["パターン"], SB.TF_CODE[sel["時間足"]], SB.FLT_CODE[sel["上位足"]], sel["決済"])
    preps, data, start, end = prepare(a.db, period, {key[0]})
    r, eng, st = run_plans(data, plans_of(preps, key), start, end)
    label = {"confirm": "確認期間", "pre": "1991〜1999年", "final": "最終テスト(2026年)"}[period]
    print(f"{label} {start}〜{end}: {sel['パターン']} | {sel['時間足']} | 上位足{sel['上位足']} | 決済{sel['決済']}"
          f"(探索の年率 {sel['年率%']:.2f}%)")
    if r["違反"]:
        print(f"  違反 {eng.violations[0][0]}")
    elif not r["取引数"]:
        print("  売買なし")
    else:
        print(f"  年率 {100 * r['年率']:.2f}% / 最大下落 {100 * r['最大下落']:.1f}% / 取引 {r['取引数']}回 / "
              f"途中の調整 {st.n_adjust}回 / 最終資産 {eng.cash:,.0f}円")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm", "pre", "final"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    return cmd_explore(a) if a.cmd == "explore" else cmd_check(a, a.cmd)


if __name__ == "__main__":
    sys.exit(main())
