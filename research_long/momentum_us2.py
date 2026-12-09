#!/usr/bin/env python3
"""米国株の強い銘柄を持つ方法のやり直し: VIXが20以上なら持たない・決算の前に決済する・5〜10銘柄に分散する。

  python momentum_us2.py explore    # 探索期間(2005〜2015年)で8通りを測り、年率の高い順にランダム200回と比べて1つ選ぶ
  python momentum_us2.py confirm    # 選んだ1つだけを確認期間(2016〜2025年)で測る

定義(結果を見る前に固定。README.md の「米国株の強い銘柄を持つ方法のやり直し」)。momentum_us.py との違いだけ書く:
  - 探索期間は2005〜2015年(決算の日付がEDGARで取れるのが2004年8月から)
  - 対象は、決算の日付が1件以上取れた米国株(外国企業などは外す)
  - 組み合わせ(8通り): 上昇率の期間 6か月・12か月 × 持つ銘柄数 5・10 × 許容の倍率を超えたとき 減らす・決済。相場の条件(S&P500)は使わない
  - VIX: 終値が20以上の日は、翌営業日の始値で全て決済する。20を下回ったら、翌営業日の始値でその月に選んだ銘柄に入り直す
  - 決算: 決算の届出日(その日か、休場ならその次の営業日 = T)の前の営業日(T−1)と T には持たない。
    T−1 の始値で決済し、T+1 の始値から入り直してよい(その月に選ばれていて、他の条件も満たすとき)
  - 倍率は momentum_us.py と同じ(最悪の下げの式。銘柄数はその月に選んだ数)。入り直すときもその時点で計算する
  - 「決済」を選んだ場合、許容を超えて決済した銘柄は次の月末まで入らない(VIX・決算での決済の後の入り直しは可)
  - 比べる相手: ランダム200回(毎月同じ数の銘柄をランダムに選び、同じ規則)と 4.91%
"""
import argparse
import bisect
import csv
import json
import os
import random
import sqlite3
import sys
import time

import numpy as np

import hold_risk as HR
import momentum_us as M
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
PERIODS = {"explore": ("2005-01-01", "2015-12-31"), "confirm": ("2016-01-01", "2025-12-31")}
LOOKS = (6, 12)
TOPS = (5, 10)
ACTS = ("減らす", "決済")
VIX_BAN = 20.0
N_RANDOM = 200
HOLD_BAR = 4.91
OUT_CSV = os.path.join(HERE, "results", "momentum_us2_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "momentum_us2_selected.json")


def load_earnings(db, syms, end):
    con = sqlite3.connect(db)
    try:
        out = {s: [d for (d,) in con.execute("SELECT date FROM earnings WHERE symbol=? AND date<=? ORDER BY date",
                                            (s, end))] for s in syms}
    except sqlite3.OperationalError:
        out = {s: [] for s in syms}
    con.close()
    return out


def blackout_days(dates, earn):
    """持たない日(その銘柄の営業日の位置): 決算の届出日の営業日 T(休場なら次の営業日)と、その前の営業日 T−1"""
    out = set()
    for f in earn:
        t = bisect.bisect_left(dates, f)
        if t < len(dates):
            out.add(t)
            if t > 0:
                out.add(t - 1)
    return out


class Momentum2(M.Momentum):
    def __init__(self, data, syms, elig, look, top, act, black, vix, rng=None):
        super().__init__(data, syms, elig, look, top, "なし", rng, act)
        self.black = black                  # 銘柄 -> 持たない日の位置
        self.vd, self.vv = vix
        self.pick = []                      # その月に選んだ銘柄
        self.excluded = set()               # 「決済」で月末まで入らない銘柄
        self.n_vix = self.n_earn = 0

    def vix(self, d):
        i = bisect.bisect_right(self.vd, d) - 1
        return float(self.vv[i]) if i >= 0 else 0.0

    def blocked_next(self, s, d):
        """d の翌営業日に、その銘柄を持ってはいけないか(決算)"""
        ser = self.d.s[s]
        i = ser.idx.get(d)
        return i is not None and (i + 1) in self.black.get(s, ())

    def lev(self, s, d):
        ser = self.d.s[s]
        return M.leverage_for(M.RISK_MULT * M.worst_drop(ser, ser.idx[d]), max(len(self.pick), 1))

    def on_close(self, eng, market, d):
        if market != "US" or d not in self.spx.idx:
            return []
        busy = {o[1] for o in eng.pending}
        orders = []
        ban = self.vix(d) >= VIX_BAN
        if self.month_end(d):
            cand = self.candidates(d)
            if not cand:
                self.pick = []
            elif self.rng is None:
                self.pick = [s for _, s, _ in sorted(cand, key=lambda x: (-x[0], x[1]))[:self.top]]
            else:
                self.pick = self.rng.sample([s for _, s, _ in cand], min(self.top, len(cand)))
            self.excluded = set()
            self.months.append((d, list(self.pick)))
        for s in list(eng.pos):
            if s in busy:
                continue
            if ban or s not in self.pick or self.blocked_next(s, d):
                orders.append(("close", s))
                self.n_vix += ban
                self.n_earn += (not ban and s in self.pick and self.blocked_next(s, d))
        if ban:
            return orders
        closing = {o[1] for o in orders}
        held = [s for s in eng.pos if s not in closing and s not in busy]
        # 月の途中の見直し(月末は倍率を計算し直して合わせる)
        if self.month_end(d):
            for s in held:
                if d in self.d.s[s].idx:
                    orders.append(("resize", s, self.lev(s, d)))
        else:
            eq = eng.equity(d)
            for s in held:
                if d not in self.d.s[s].idx:
                    continue
                allowed = self.lev(s, d)
                cur = eng.notional(eng.pos[s], d) / eq if eq > 0 else float("inf")
                if cur > allowed:
                    self.n_adjust += 1
                    if self.act == "減らす":
                        orders.append(("resize", s, allowed))
                    else:
                        orders.append(("close", s))
                        self.excluded.add(s)
        # 入る(入り直す)
        for s in self.pick:
            if s in eng.pos or s in busy or s in self.excluded or d not in self.d.s[s].idx or self.blocked_next(s, d):
                continue
            orders.append(("open", s, +1, self.lev(s, d), None))
        return orders


def prepare(db, period):
    data, syms, elig, _s, _e = M.prepare(db, "explore" if period == "explore" else "confirm")
    start, end = PERIODS[period]
    earn = load_earnings(db, syms, end)
    syms = [s for s in syms if earn.get(s)]
    black = {s: blackout_days(data.s[s].dates, earn[s]) for s in syms}
    vix = HR.load_vix(db, end)
    return data, syms, elig, black, vix, start, end


def run_one(data, syms, elig, black, vix, start, end, look, top, act, rng=None):
    st = Momentum2(data, syms, elig, look, top, act, black, vix, rng)
    eng = S.Engine(data, [(s, "US") for s in syms], 200000, start, end, intraday=True)
    r = eng.run(st)
    return r, eng, st


def cmd_explore(a):
    data, syms, elig, black, vix, start, end = prepare(a.db, "explore")
    if not vix[0]:
        raise SystemExit("VIXのデータがありません(fetch_rates.py run)")
    if not syms:
        raise SystemExit("決算の日付がありません(fetch_earnings.py run)")
    print(f"探索期間 {start}〜{end} / 決算の日付がある米国株 {len(syms)}銘柄 / 8通り", flush=True)
    rows = []
    for look in LOOKS:
        for top in TOPS:
            for act in ACTS:
                r, eng, st = run_one(data, syms, elig, black, vix, start, end, look, top, act)
                rows.append({"上昇率の期間": look, "銘柄数": top, "超えたとき": act,
                             "年率%": 100 * r["年率"] if not r["違反"] else float("nan"),
                             "違反": eng.violations[0][0] if r["違反"] else "", "最大下落%": 100 * r["最大下落"],
                             "取引数": r["取引数"], "途中の調整": st.n_adjust, "VIXで決済": st.n_vix,
                             "決算で決済": st.n_earn, "最終資産": eng.cash})
                x = rows[-1]
                print(f"  {look}か月 {top}銘柄 {act:<3} " + (f"違反 {x['違反']}" if x["違反"] else f"年率{x['年率%']:7.2f}%")
                      + f"  落ち込み{x['最大下落%']:6.1f}%  取引{x['取引数']}回  途中の調整{x['途中の調整']}回  "
                        f"VIX{x['VIXで決済']}回  決算{x['決算で決済']}回", flush=True)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    ok = sorted([r for r in rows if not r["違反"] and r["取引数"] > 0], key=lambda r: -r["年率%"])
    sel = None
    for r in ok:
        if r["年率%"] <= HOLD_BAR:
            print(f"  年率が{HOLD_BAR}%以下のため、ここで終了")
            break
        rng = random.Random(2025)
        vals, t0 = [], time.time()
        for _ in range(N_RANDOM):
            rr, _, _ = run_one(data, syms, elig, black, vix, start, end, r["上昇率の期間"], r["銘柄数"], r["超えたとき"], rng)
            vals.append(-100.0 if rr["違反"] else 100 * rr["年率"])
        p95 = float(np.percentile(vals, 95))
        passed = r["年率%"] > p95
        print(f"  ランダム{N_RANDOM}回({time.time() - t0:.0f}秒): 上位5% {p95:.2f}% / 中央 {np.median(vals):.2f}% / "
              f"違反 {sum(1 for v in vals if v == -100.0)}回 → {'合格' if passed else '不合格'}"
              f"({r['上昇率の期間']}か月 {r['銘柄数']}銘柄 {r['超えたとき']} 年率{r['年率%']:.2f}%)", flush=True)
        if passed:
            sel = {k: r[k] for k in ("上昇率の期間", "銘柄数", "超えたとき", "年率%")}
            sel["ランダムの上位5%"] = p95
            break
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    print("\n選んだもの: " + (json.dumps(sel, ensure_ascii=False) if sel else "なし"))
    return 0


def cmd_confirm(a):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel:
        print("探索期間で選ばれたものがありません(先に explore)")
        return 1
    data, syms, elig, black, vix, start, end = prepare(a.db, "confirm")
    r, eng, st = run_one(data, syms, elig, black, vix, start, end, sel["上昇率の期間"], sel["銘柄数"], sel["超えたとき"])
    print(f"確認期間 {start}〜{end}: {sel['上昇率の期間']}か月 {sel['銘柄数']}銘柄 {sel['超えたとき']}(探索の年率 {sel['年率%']:.2f}%)")
    if r["違反"]:
        print(f"  違反 {eng.violations[0][0]}")
    else:
        print(f"  年率 {100 * r['年率']:.2f}% / 最大下落 {100 * r['最大下落']:.1f}% / 取引 {r['取引数']}回 / "
              f"途中の調整 {st.n_adjust}回 / VIXで決済 {st.n_vix}回 / 決算で決済 {st.n_earn}回 / 最終資産 {eng.cash:,.0f}円")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    return {"explore": cmd_explore, "confirm": cmd_confirm}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
