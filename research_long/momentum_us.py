#!/usr/bin/env python3
"""米国株の「強い銘柄を持つ」方法(上昇率の上位を毎月入れ替える)を、GMOの株式CFDの条件で測る。

  python momentum_us.py explore    # 探索期間(2000〜2015年): 32通りを測り、年率の高い順にランダム200回と比べて1つ選ぶ
  python momentum_us.py confirm    # 選んだ1つだけを確認期間(2016〜2025年)で測る

定義(結果を見る前に固定。README.md の「米国株の強い銘柄を持つ方法」):
  - 対象: GMOの株式CFDで取引できる米国株(universe_base.csv の米国株)。売買の対象の日の規則を満たすもの。資金20万円
  - 判断: 毎月の最後の営業日(米国)の終値。翌営業日の始値で入れ替える。買いのみ
  - 上昇率: 直近1か月(21営業日)を除いた、過去6か月(126営業日)または12か月(252営業日)の終値の上昇率
  - 持つ銘柄数: 1・2・3・5(上昇率の上位から)
  - 相場の条件: なし / S&P500の月末の終値が、直近10か月の月末の終値の平均より上のときだけ持つ(下なら全て決済)
  - 倍率(リスクに応じる): 銘柄ごとに、過去250営業日で最大の1日の下げ(前日の終値からその日の安値)の2倍を「最悪の下げ x」とし、
    倍率 = (1 ÷ 持つ銘柄数) ÷ (x + 0.2 × (1 − x))、上限5倍。全銘柄に同じ日に最悪の下げが来ても維持率100%を保てる大きさ。
    毎月の入れ替えのときに、持ち続ける銘柄も含めて計算し直す
  - 毎日の見直し(2026-12-10に追加): 毎日の終値で、各建玉の倍率(取引額 ÷ 資産)を、その日の資産・最悪の下げで計算し直した
    許容の倍率と比べ、超えていれば翌営業日の始値で次のどちらかを行う(どちらも測る)。増やすのは月末だけ
      減らす: 許容の倍率まで一部を決済して持ち続ける
      決済:   その銘柄を全部決済し、次の月末まで入らない
  - 維持率: その日の安値でも判定(sim.py)。1回でも割れたら不合格
  - ランダムとの比較: 毎月、同じ数の銘柄を、その時点で選べる銘柄からランダムに選ぶ(相場の条件・倍率の決め方は同じ)。200回
  - 選び方: 違反のないものを年率の高い順に見て、ランダム200回の上位5%と4.91%(持ち続ける方法の探索期間の年率)の
    両方を上回った最初の1つ
"""
import argparse
import csv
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
LOOKBACKS = {6: 126, 12: 252}
SKIP = 21
TOPS = (1, 2, 3, 5)
FILTERS = ("なし", "S&P500が10か月平均より上")
ACTS = ("減らす", "決済")
RISK_DAYS = 250
RISK_MULT = 2.0
LEV_MAX = 5.0
HOLD_BAR = 4.91
N_RANDOM = 200
MAX_TRY = 32
OUT_CSV = os.path.join(HERE, "results", "momentum_us_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "momentum_us_selected.json")


def worst_drop(ser, i):
    """i の日までの過去 RISK_DAYS 営業日で最大の1日の下げ(前日の終値からその日の安値)"""
    a = max(1, i - RISK_DAYS + 1)
    if i < 1:
        return None
    pc = ser.c[a - 1:i]
    lo = ser.l[a:i + 1]
    return float(np.max((pc - lo) / pc))


def leverage_for(x, k, margin=0.20):
    return min(LEV_MAX, (1.0 / k) / (x + margin * (1 - x)))


class Momentum:
    """月末に上昇率の上位 top 銘柄を選ぶ(rng があればランダムに選ぶ)戦略"""

    def __init__(self, data, syms, elig, look, top, flt, rng=None, act="減らす"):
        self.d, self.syms, self.elig, self.act = data, syms, elig, act
        self.n_adjust = 0    # 月の途中で減らした・決済した回数
        self.look, self.top, self.flt, self.rng = LOOKBACKS[look], top, flt, rng
        self.spx = data.s["^GSPC"]
        self.months = []     # (日付, 選んだ銘柄)
        dd = self.spx.dates
        self.ends = [j for j in range(len(dd)) if j + 1 >= len(dd) or dd[j + 1][:7] != dd[j][:7]]   # 月末の位置

    def month_end(self, d):
        nd = self.spx.next_date(d)
        return nd is None or nd[:7] != d[:7]

    def market_ok(self, d):
        if self.flt == "なし":
            return True
        i = self.spx.idx.get(d)
        ends = [self.spx.c[j] for j in self.ends if j <= i][-10:]
        if len(ends) < 10:
            return False
        return ends[-1] > np.mean(ends)

    def candidates(self, d):
        out = []
        for s in self.syms:
            ser = self.d.s[s]
            i = ser.idx.get(d)
            if i is None or not self.elig[s][i] or i - SKIP - self.look < 0:
                continue
            r = ser.c[i - SKIP] / ser.c[i - SKIP - self.look] - 1
            out.append((float(r), s, i))
        return out

    def daily(self, eng, d):
        """毎日の見直し: 許容の倍率を超えた建玉を、翌営業日に減らす(または全部決済する)"""
        if self.act == "なし" or not eng.pos:
            return []
        busy = {o[1] for o in eng.pending}
        held = [s for s in eng.pos if s not in busy]
        k = len(eng.pos)
        eq = eng.equity(d)
        out = []
        for s in held:
            ser = self.d.s[s]
            i = ser.idx.get(d)
            if i is None:
                continue
            allowed = leverage_for(RISK_MULT * worst_drop(ser, i), k)
            lev = eng.notional(eng.pos[s], d) / eq if eq > 0 else float("inf")
            if lev > allowed:
                self.n_adjust += 1
                out.append(("resize", s, allowed) if self.act == "減らす" else ("close", s))
        return out

    def on_close(self, eng, market, d):
        if market != "US" or d not in self.spx.idx:
            return []
        if not self.month_end(d):
            return self.daily(eng, d)
        cand = self.candidates(d)
        if not self.market_ok(d) or not cand:
            pick = []
        elif self.rng is None:
            pick = [s for _, s, _ in sorted(cand, key=lambda x: (-x[0], x[1]))[:self.top]]
        else:
            pick = self.rng.sample([s for _, s, _ in cand], min(self.top, len(cand)))
        self.months.append((d, pick))
        orders = [("close", s) for s in eng.pos if s not in pick]
        k = len(pick)
        for s in pick:
            ser = self.d.s[s]
            x = RISK_MULT * worst_drop(ser, ser.idx[d])
            lev = leverage_for(x, k)
            orders.append(("resize", s, lev) if s in eng.pos else ("open", s, +1, lev, None))
        return orders


def prepare(db, period):
    start, end = PERIODS[period]
    data = S.load_data(db, end=end)
    syms = [s for s, m in S.load_universe(("US",)) if s in data.s]
    con = sqlite3.connect(db)
    allsyms = [s for s, _ in S.load_universe(("IDX", "US", "JP", "REF"))]
    have = {s for (s,) in con.execute("SELECT DISTINCT symbol FROM bars")}
    dts = {s: [d for (d,) in con.execute("SELECT date FROM bars WHERE symbol=? AND date<=? ORDER BY date", (s, end))]
           for s in allsyms if s in have}
    con.close()
    cal = CD.calendars(dts, {s: CD.market_of(s, "") for s in dts})["US"]
    elig = {s: PL.eligible_days(data.s[s].dates, data.s[s].c, cal) for s in syms}
    return data, syms, elig, start, end


def run_one(data, syms, elig, start, end, look, top, flt, rng=None, act="減らす"):
    strat = Momentum(data, syms, elig, look, top, flt, rng, act)
    eng = S.Engine(data, [(s, "US") for s in syms], 200000, start, end, intraday=True)
    r = eng.run(strat)
    return r, eng, strat


def cmd_explore(a):
    data, syms, elig, start, end = prepare(a.db, "explore")
    print(f"探索期間 {start}〜{end} / 米国株 {len(syms)}銘柄 / {len(LOOKBACKS) * len(TOPS) * len(FILTERS) * len(ACTS)}通り",
          flush=True)
    rows = []
    for look in LOOKBACKS:
        for top in TOPS:
            for flt in FILTERS:
                for act in ACTS:
                    r, eng, st = run_one(data, syms, elig, start, end, look, top, flt, act=act)
                    rows.append({"上昇率の期間": f"{look}か月", "銘柄数": top, "相場の条件": flt, "超えたとき": act,
                                 "途中の調整": st.n_adjust,
                                 "年率%": 100 * r["年率"] if not r["違反"] else float("nan"),
                                 "違反": eng.violations[0][0] if r["違反"] else "", "最大下落%": 100 * r["最大下落"],
                                 "取引数": r["取引数"], "見送り": r["見送り"], "最終資産": eng.cash})
                    x = rows[-1]
                    print(f"  {x['上昇率の期間']} {top}銘柄 {flt:<16} {act:<3} " +
                          (f"違反 {x['違反']}" if x["違反"] else f"年率{x['年率%']:7.2f}%") +
                          f"  落ち込み{x['最大下落%']:6.1f}%  取引{x['取引数']}回  途中の調整{x['途中の調整']}回", flush=True)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    ok = sorted([r for r in rows if not r["違反"] and r["取引数"] > 0], key=lambda r: -r["年率%"])
    sel = None
    for r in ok[:MAX_TRY]:
        if r["年率%"] <= HOLD_BAR:
            print(f"  年率が{HOLD_BAR}%以下のため、ここで終了")
            break
        look, top, flt, act = int(r["上昇率の期間"].rstrip("か月")), r["銘柄数"], r["相場の条件"], r["超えたとき"]
        rng = random.Random(2024)
        vals, t0 = [], time.time()
        for _ in range(N_RANDOM):
            rr, _, _ = run_one(data, syms, elig, start, end, look, top, flt, rng, act)
            vals.append(-100.0 if rr["違反"] else 100 * rr["年率"])
        p95 = float(np.percentile(vals, 95))
        passed = r["年率%"] > p95
        print(f"  ランダム{N_RANDOM}回({time.time() - t0:.0f}秒): 上位5% {p95:.2f}% / 中央 {np.median(vals):.2f}% / "
              f"違反 {sum(1 for v in vals if v == -100.0)}回 → {'合格' if passed else '不合格'}"
              f"({r['上昇率の期間']} {top}銘柄 {flt} {act} 年率{r['年率%']:.2f}%)", flush=True)
        if passed:
            sel = {"上昇率の期間": look, "銘柄数": top, "相場の条件": flt, "超えたとき": act, "年率%": r["年率%"],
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
    data, syms, elig, start, end = prepare(a.db, "confirm")
    r, eng, st = run_one(data, syms, elig, start, end, sel["上昇率の期間"], sel["銘柄数"], sel["相場の条件"],
                         act=sel["超えたとき"])
    print(f"確認期間 {start}〜{end}: {sel['上昇率の期間']}か月 {sel['銘柄数']}銘柄 {sel['相場の条件']} {sel['超えたとき']}"
          f"(探索の年率 {sel['年率%']:.2f}%)")
    if r["違反"]:
        print(f"  違反 {eng.violations[0][0]}")
    else:
        print(f"  年率 {100 * r['年率']:.2f}% / 最大下落 {100 * r['最大下落']:.1f}% / 取引 {r['取引数']}回 / "
              f"最終資産 {eng.cash:,.0f}円")
    print("  最後の3か月に選んだ銘柄: " + " / ".join(f"{d} {','.join(p) or 'なし'}" for d, p in st.months[-3:]))
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    return {"explore": cmd_explore, "confirm": cmd_confirm}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
