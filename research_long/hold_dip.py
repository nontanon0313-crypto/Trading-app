#!/usr/bin/env python3
"""押し目買いの検証(上昇の流れの中で、一時的に下げたら買う / 今の方法の倍率を上げる)。

  python hold_dip.py explore    # 探索期間(2000〜2015年)で A・B を全て測り、それぞれ1つ選ぶ
  python hold_dip.py confirm    # 選んだものだけを確認期間(2016〜2025年)で測る(今の方法も同じ期間で測って比べる)
  python hold_dip.py pre        # 同じく1991〜1999年
  python hold_dip.py final      # 同じく2026年(2026年のデータは取得済みの ^GSPC・^DJI・SPY・DIA・JPY=X のみ)

定義(結果を見る前に固定。README.md の「押し目買い」):
  - 押し目の合図(終値で判定。翌営業日の始値で売買):
      ・直近250営業日の最高の終値(高値)を更新した後の、最初の押し目だけ(1回の上昇につき1回)
      ・終値が200営業日の平均より上(上昇の流れ)
      ・終値が高値から x 以上下げている(x = 3% / 5% / 7%)
  - 押し目の終わり(終値で判定。翌営業日の始値で売買): 「高値を更新したら」/「20営業日後」/「60営業日後」
  - A 押し目だけ持つ: 押し目の間だけ指数CFDを買い(倍率1〜5倍)、それ以外は持たない。
      対象 米国30 / 米国S500 / 4指数の等分。3 × 3 × 3 × 5 = 135通り
  - B 今の方法の倍率を上げる: 今の方法(米国S500・3倍・高値から10%で決済・毎月初めに戻す)に、押し目の間だけ
      倍率を +1 / +2(4倍 / 5倍)する。高値から10%下げたら押し目も終わり(今の方法どおり全て決済)。3 × 3 × 2 = 18通り
  - 維持率・コスト・倍率の戻し方(毎月初め)は hold_risk.py と同じ。維持率はその日の安値で判定し、1回でも割れたら不合格
  - 選び方: A・B それぞれ、探索期間で違反がなく、年率が最も高く、6.48%(今の方法の探索期間の年率)を上回る1つ。
    上回るものがなければ、その形は採用しない
"""
import argparse
import csv
import json
import math
import os
import sqlite3
import sys

import hold_long as H
import hold_risk as R
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
DIPS = (0.03, 0.05, 0.07)
EXITS = ("高値更新", 20, 60)
TARGETS_A = {k: R.TARGETS[k] for k in ("米国30", "米国S500", "4指数の等分")}
LEVERAGES = range(1, 6)
BOOSTS = (1, 2)
BASE = ("米国S500", 3, 0.10)          # 今の方法(対象・倍率・高値から10%で決済)
BAR = 6.48
OUT_CSV = os.path.join(HERE, "results", "hold_dip_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "hold_dip_selected.json")


_AR = {}


def shared_arrays(data):
    """高値・200日平均の配列(hold_risk.Risk.arrays)を、同じデータの間で使い回す"""
    if id(data) not in _AR:
        _AR.clear()
        _AR[id(data)] = R.Risk(data, "高値から10%", [], [])
    return _AR[id(data)]


class Dip:
    """押し目の判定(銘柄ごとの状態を持つ。1回の計算ごとに作り直す)。
    __call__ は、その日の終値の後に「押し目の間か」を返す。毎日、日付の順に呼ばれる前提。"""

    def __init__(self, data, x, exit_, floor=None):
        self.d, self.x, self.exit, self.floor = data, x, exit_, floor
        self.ar = shared_arrays(data)                     # 高値・200日平均の配列を使う
        self.st = {}

    def __call__(self, s, d, market):
        ser = self.d.s[s]
        i = ser.idx[d]
        hi, ma = self.ar.arrays(s)
        c, h, m = float(ser.c[i]), float(hi[i]), float(ma[i])
        st = self.st.setdefault(s, {"armed": False, "on": False, "n": 0})
        if st["on"]:
            st["n"] += 1
            end = ((self.exit == "高値更新" and c >= h) or (self.exit != "高値更新" and st["n"] >= self.exit)
                   or (self.floor is not None and c <= h * (1 - self.floor)))
            if end:
                st["on"] = False
        if not st["on"]:
            if c >= h:
                st["armed"] = True
            elif (st["armed"] and not math.isnan(m) and c > m and c <= h * (1 - self.x)
                  and (self.floor is None or c > h * (1 - self.floor))):
                st.update(on=True, armed=False, n=0)
        return st["on"]


def setup(db, period):
    start, end = H.PERIODS[period]
    need = sorted({s for v in R.TARGETS.values() for s in v} | {"SPY", "QQQ", "DIA", "1321.T", "JPY=X"})
    data = S.load_data(db, need, end=end)
    con = sqlite3.connect(db)
    elig = H.eligibility(con, data, sorted({s for v in R.TARGETS.values() for s in v if s in data.s}), end)
    con.close()
    return start, end, data, elig


def run_a(data, elig, start, end, syms, x, ex, lev):
    dip = Dip(data, x, ex)
    return H.Hold(data, syms, lev, R.POLICY, start, end, elig, risk=lambda s, d, m: not dip(s, d, m)).run()


def run_b(data, elig, start, end, x, ex, k):
    name, lev, fl = BASE
    dip = Dip(data, x, ex, floor=fl)
    base = R.Risk(data, "高値から10%", [], [])
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=base,
                  boost=lambda s, d, m: k if dip(s, d, m) else 0).run()


def run_now(data, elig, start, end):
    name, lev, _ = BASE
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig,
                  risk=R.Risk(data, "高値から10%", [], [])).run()


def explore_rows(db):
    start, end, data, elig = setup(db, "explore")
    rows = []
    for name, syms in TARGETS_A.items():
        if any(s not in data.s for s in syms):
            continue
        for x in DIPS:
            for ex in EXITS:
                for lev in LEVERAGES:
                    rows.append({"形": "A", "対象": name, "押し目": x, "終わり": ex, "倍率": lev,
                                 **run_a(data, elig, start, end, syms, x, ex, lev)})
    for x in DIPS:
        for ex in EXITS:
            for k in BOOSTS:
                rows.append({"形": "B", "対象": BASE[0], "押し目": x, "終わり": ex, "倍率": BASE[1] + k,
                             **run_b(data, elig, start, end, x, ex, k)})
    return rows


def label(r):
    head = "A 押し目だけ持つ" if r["形"] == "A" else ("B 倍率を上げる" if r["形"] == "B" else "今の方法")
    if r["形"] == "今":
        return f"{head:<10} {r['対象']} {r['倍率']}倍"
    return (f"{head:<10} {r['対象']:<8} 高値から{int(round(r['押し目'] * 100))}% 終わり{r['終わり']!s:<4} "
            f"{'押し目で' if r['形'] == 'B' else ''}{r['倍率']}倍")


def show(rows):
    for r in rows:
        y = "  違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
        cnt = f"買い{r['買い']}回" if r["形"] == "A" else f"倍率を上げた{r['倍率を上げた']}回"
        print(f"{label(r)} {y}  最大下落{r['最大下落%']:6.1f}%  {cnt}")


def pick(rows, form):
    ok = [r for r in rows if r["形"] == form and not r["違反"] and r["年率%"] == r["年率%"] and r["年率%"] > BAR]
    return max(ok, key=lambda r: r["年率%"]) if ok else None


def cmd_explore(a):
    rows = explore_rows(a.db)
    for form in ("A", "B"):
        ok = sorted([r for r in rows if r["形"] == form and not r["違反"]], key=lambda r: -r["年率%"])
        n = sum(1 for r in rows if r["形"] == form)
        print(f"\n{form}: 測った数 {n} / 違反なし {len(ok)}。違反なしの上位10:")
        show(ok[:10])
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    sel = {}
    for form in ("A", "B"):
        b = pick(rows, form)
        sel[form] = {k: b[k] for k in ("形", "対象", "押し目", "終わり", "倍率", "年率%", "最大下落%")} if b else None
        print(f"\n選んだもの {form}(違反なし・年率が最も高く{BAR}%超): " +
              (json.dumps(sel[form], ensure_ascii=False) if sel[form] else "なし(採用しない)"))
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    return 0


def check_rows(db, period, sel):
    start, end, data, elig = setup(db, period)
    rows = [{"形": "今", "対象": BASE[0], "押し目": "", "終わり": "", "倍率": BASE[1], **run_now(data, elig, start, end)}]
    for form, v in sel.items():
        if not v:
            continue
        ex = v["終わり"] if v["終わり"] == "高値更新" else int(v["終わり"])
        if form == "A":
            r = run_a(data, elig, start, end, R.TARGETS[v["対象"]], float(v["押し目"]), ex, int(v["倍率"]))
        else:
            r = run_b(data, elig, start, end, float(v["押し目"]), ex, int(v["倍率"]) - BASE[1])
        rows.append({**{k: v[k] for k in ("形", "対象", "押し目", "終わり", "倍率")}, **r})
    return rows


def cmd_check(a, period):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel or not any(sel.values()):
        print("探索期間で選ばれたものがありません(押し目買いは採用しない)")
        return 1
    print({"confirm": "確認期間", "final": "最終テスト(2026年)", "pre": "1991〜1999年(追加の確認)"}[period] +
          "で、選んだものと今の方法を測ります")
    rows = check_rows(a.db, period, sel)
    for r in rows:
        r.setdefault("買い", 0)
    show(rows)
    for r in rows:
        print(f"  {label(r).split()[0]}: 最終資産 {r['最終資産']:,.0f}円(20万円から)")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm", "final", "pre"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    if a.cmd == "explore":
        return cmd_explore(a)
    return cmd_check(a, a.cmd)


if __name__ == "__main__":
    sys.exit(main())
