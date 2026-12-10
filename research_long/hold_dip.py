#!/usr/bin/env python3
"""押し目買いと戻り売りの検証(流れの中の一時的な逆向きの動きで売買する / 今の方法に加える)。

  python hold_dip.py explore    # 探索期間(2000〜2015年)で全てを測り、形ごとに1つ選ぶ(押し目のBと戻り売りのBの組み合わせも)
  python hold_dip.py confirm    # 選んだものだけを確認期間(2016〜2025年)で測る(今の方法も同じ期間で測って比べる)
  python hold_dip.py pre        # 同じく1991〜1999年
  python hold_dip.py final      # 同じく2026年(2026年のデータは取得済みの ^GSPC・^DJI・SPY・DIA・JPY=X のみ)

定義(結果を見る前に固定。README.md の「押し目買いと戻り売り」):
  - 押し目の合図(終値で判定。翌営業日の始値で売買):
      ・直近250営業日の最高の終値(高値)を更新した後の、最初の押し目だけ(1回の上昇につき1回)
      ・終値が L 営業日の平均より上(上昇の流れ。L = 20 / 50 / 200)。高値の更新から合図までの間に、終値が L 日の平均以下に
        なったら流れが途切れたとして、次の高値の更新まで押し目にしない
      ・終値が高値から x 以上下げている(x = 3% / 5% / 7%)
  - 戻りの合図: 上の上下を逆にしたもの(250営業日の最安の終値(安値)を更新した後の最初の戻り、終値が L 日の平均より下、
      安値から x 以上戻している)
  - 終わり(終値で判定。翌営業日の始値で売買): 「更新」(押し目は高値、戻りは安値を更新したら)/ 10 / 20 / 60営業日後
  - 押し目 A 押し目だけ持つ: 押し目の間だけ買う(倍率1〜5倍)。対象 米国30 / 米国S500 / 4指数の等分。540通り
  - 押し目 B 倍率を上げる: 今の方法(米国S500・3倍・高値から10%で決済・毎月初めに戻す)に、押し目の間だけ +1 / +2 倍。
      高値から10%下げたら押し目も終わり。72通り
  - 戻り A 戻りだけ売る: 戻りの間だけ売る(倍率1〜5倍)。対象は押し目 A と同じ。540通り
  - 戻り B 今の方法に加える: 今の方法が予兆で何も持っていない間に、戻りが来たら 1〜3倍で売る。108通り
  - 組み合わせ: 選ばれた押し目 B と戻り B を一緒に使う(1通り)
  - 売りは買値で評価し、維持率はその日の高値で判定。売りの持ち越しは配当分を支払い、短期金利を受け取る
  - 維持率・コスト・倍率の戻し方(毎月初め)は hold_risk.py と同じ。維持率は1回でも割れたら不合格
  - 選び方: 4つの形それぞれ、探索期間で違反がなく、年率が最も高く、6.48%(今の方法の探索期間の年率)を上回る1つ。
    組み合わせは、押し目 B と戻り B が両方選ばれた時だけ測る
"""
import argparse
import csv
import json
import os
import sqlite3
import sys

import numpy as np

import hold_long as H
import hold_risk as R
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
MOVES = (0.03, 0.05, 0.07)
EXITS = ("更新", 10, 20, 60)
MAS = (20, 50, 200)
TARGETS_A = {k: R.TARGETS[k] for k in ("米国30", "米国S500", "4指数の等分")}
LEVERAGES = range(1, 6)
BOOSTS = (1, 2)
SHORTS = (1, 2, 3)
BASE = ("米国S500", 3, 0.10)          # 今の方法(対象・倍率・高値から10%で決済)
BAR = 6.48
FORMS = ("押し目A", "押し目B", "戻りA", "戻りB")
OUT_CSV = os.path.join(HERE, "results", "hold_dip_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "hold_dip_selected.json")

_AR = {}


def arrays(data, s, ma_len):
    """(250営業日の最高の終値, 同 最安の終値, ma_len 日の平均)。同じデータの間で使い回す"""
    key = (id(data), s, ma_len)
    if key not in _AR:
        if _AR and next(iter(_AR.values()))[0] is not data:
            _AR.clear()
        c = np.asarray(data.s[s].c, dtype=float)
        n = len(c)
        pad = np.r_[np.full(249, np.nan), c]
        win = np.lib.stride_tricks.sliding_window_view(pad, 250)
        hi, lo = np.nanmax(win, axis=1), np.nanmin(win, axis=1)
        cs = np.r_[0.0, np.cumsum(c)]
        ma = np.full(n, np.nan)
        if n >= ma_len:
            ma[ma_len - 1:] = (cs[ma_len:] - cs[:-ma_len]) / ma_len
        _AR[key] = (data, hi, lo, ma)
    return _AR[key][1:]


class Swing:
    """押し目(side=+1)・戻り(side=-1)の判定(銘柄ごとの状態を持つ。1回の計算ごとに作り直す)。
    __call__ は、その日の終値の後に「押し目(戻り)の間か」を返す。毎日、日付の順に呼ばれる前提。
    floor: 押し目 B で、高値から floor 以上下げたら押し目も終わり(今の方法の決済と同じ)"""

    def __init__(self, data, side, x, exit_, ma_len, floor=None):
        self.d, self.side, self.x, self.exit, self.L, self.floor = data, side, x, exit_, ma_len, floor
        self.st = {}

    def __call__(self, s, d, market):
        i = self.d.s[s].idx[d]
        hi, lo, ma = arrays(self.d, s, self.L)
        c, m = float(self.d.s[s].c[i]), float(ma[i])
        ext = float(hi[i]) if self.side > 0 else float(lo[i])
        new = c >= ext if self.side > 0 else c <= ext
        st = self.st.setdefault(s, {"armed": False, "on": False, "n": 0})
        if st["on"]:
            st["n"] += 1
            end = ((self.exit == "更新" and new) or (self.exit != "更新" and st["n"] >= self.exit)
                   or (self.floor is not None and c <= ext * (1 - self.floor)))
            if end:
                st["on"] = False
        if not st["on"]:
            trend = m == m and (c > m if self.side > 0 else c < m)
            if new:
                st["armed"] = True
            elif st["armed"] and m == m and not trend:
                st["armed"] = False            # 流れが途切れたら、次の高値(安値)の更新まで待つ
            elif st["armed"] and m == m:
                if self.side > 0:
                    hit = c > m and c <= ext * (1 - self.x) and (self.floor is None or c > ext * (1 - self.floor))
                else:
                    hit = c < m and c >= ext * (1 + self.x)
                if hit:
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


def base_risk(data):
    return R.Risk(data, "高値から10%", [], [])


def run_one(data, elig, start, end, form, target, x, ex, L, lev, combo=None):
    """form: 押し目A / 押し目B / 戻りA / 戻りB / 組み合わせ(combo = (押し目Bの設定, 戻りBの設定))"""
    if form == "押し目A":
        sw = Swing(data, 1, x, ex, L)
        return H.Hold(data, R.TARGETS[target], lev, R.POLICY, start, end, elig,
                      risk=lambda s, d, m: not sw(s, d, m)).run()
    if form == "戻りA":
        sw = Swing(data, -1, x, ex, L)
        return H.Hold(data, R.TARGETS[target], lev, R.POLICY, start, end, elig,
                      risk=lambda s, d, m: True, short=lambda s, d, m: lev if sw(s, d, m) else 0).run()
    name, blev, fl = BASE
    kw = {}
    if form in ("押し目B", "組み合わせ"):
        b = combo[0] if combo else (x, ex, L, lev)
        sb = Swing(data, 1, b[0], b[1], b[2], floor=fl)
        k = b[3] - blev
        kw["boost"] = lambda s, d, m: k if sb(s, d, m) else 0
    if form in ("戻りB", "組み合わせ"):
        r = combo[1] if combo else (x, ex, L, lev)
        sr = Swing(data, -1, r[0], r[1], r[2])
        kw["short"] = lambda s, d, m: r[3] if sr(s, d, m) else 0
    return H.Hold(data, R.TARGETS[name], blev, R.POLICY, start, end, elig, risk=base_risk(data), **kw).run()


def run_now(data, elig, start, end):
    name, lev, _ = BASE
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=base_risk(data)).run()


def grid():
    for form in FORMS:
        targets = TARGETS_A if form.endswith("A") else {BASE[0]: None}
        levs = LEVERAGES if form.endswith("A") else ([BASE[1] + k for k in BOOSTS] if form == "押し目B" else SHORTS)
        for t in targets:
            for x in MOVES:
                for ex in EXITS:
                    for L in MAS:
                        for lev in levs:
                            yield {"形": form, "対象": t, "動き": x, "終わり": ex, "平均": L, "倍率": lev}


def explore_rows(db):
    start, end, data, elig = setup(db, "explore")
    rows = []
    for g in grid():
        if any(s not in data.s for s in R.TARGETS[g["対象"]]):
            continue
        rows.append({**g, **run_one(data, elig, start, end, g["形"], g["対象"], g["動き"], g["終わり"], g["平均"],
                                    g["倍率"])})
    return rows, (start, end, data, elig)


def setting(r):
    ex = r["終わり"] if r["終わり"] == "更新" else int(r["終わり"])
    return (float(r["動き"]), ex, int(r["平均"]), int(r["倍率"]))


def label(r):
    f = r["形"]
    if f == "今":
        return f"今の方法 {r['対象']} {r['倍率']}倍"
    if f == "組み合わせ":
        return "組み合わせ(押し目B + 戻りB)"
    word = "高値から" if f.startswith("押し目") else "安値から"
    lev = {"押し目A": "買い", "押し目B": "押し目で", "戻りA": "売り", "戻りB": "売り"}[f]
    return (f"{f:<5} {r['対象']:<7} {word}{int(round(float(r['動き']) * 100))}% 終わり{r['終わり']!s:<3} "
            f"{r['平均']}日平均 {lev}{r['倍率']}倍")


def show(rows):
    for r in rows:
        y = "  違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
        cnt = f"買い{r['買い']}回 倍率上げ{r['倍率を上げた']}回 戻り売り{r['戻り売り']}回"
        print(f"{label(r)} {y}  最大下落{r['最大下落%']:6.1f}%  {cnt}")


def pick(rows, form):
    ok = [r for r in rows if r["形"] == form and not r["違反"] and r["年率%"] == r["年率%"] and r["年率%"] > BAR]
    return max(ok, key=lambda r: r["年率%"]) if ok else None


KEYS = ("形", "対象", "動き", "終わり", "平均", "倍率", "年率%", "最大下落%")


def cmd_explore(a):
    rows, (start, end, data, elig) = explore_rows(a.db)
    for form in FORMS:
        ok = sorted([r for r in rows if r["形"] == form and not r["違反"]], key=lambda r: -r["年率%"])
        n = sum(1 for r in rows if r["形"] == form)
        print(f"\n{form}: 測った数 {n} / 違反なし {len(ok)}。違反なしの上位10:")
        show(ok[:10])
        for L in MAS:
            b = [r for r in ok if int(r["平均"]) == L]
            print(f"  {L}日平均の最良: " + (f"{label(b[0])} 年率{b[0]['年率%']:.2f}%" if b else "なし"))
    sel = {}
    for form in FORMS:
        b = pick(rows, form)
        sel[form] = {k: b[k] for k in KEYS} if b else None
        print(f"\n選んだもの {form}(違反なし・年率が最も高く{BAR}%超): " + (label(b) + f" 年率{b['年率%']:.2f}%" if b else "なし"))
    sel["組み合わせ"] = None
    if sel["押し目B"] and sel["戻りB"]:
        r = run_one(data, elig, start, end, "組み合わせ", BASE[0], 0, 0, 0, 0,
                    combo=(setting(sel["押し目B"]), setting(sel["戻りB"])))
        sel["組み合わせ"] = {"年率%": r["年率%"], "最大下落%": r["最大下落%"], "違反": r["違反"]}
        rows.append({"形": "組み合わせ", "対象": BASE[0], "動き": "", "終わり": "", "平均": "", "倍率": "", **r})
        print("組み合わせ(押し目B + 戻りB)の探索期間: ", end="")
        show([rows[-1]])
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    return 0


def check_rows(db, period, sel):
    start, end, data, elig = setup(db, period)
    rows = [{"形": "今", "対象": BASE[0], "動き": "", "終わり": "", "平均": "", "倍率": BASE[1],
             **run_now(data, elig, start, end)}]
    for form in FORMS:
        v = sel.get(form)
        if not v:
            continue
        x, ex, L, lev = setting(v)
        rows.append({**{k: v[k] for k in KEYS[:6]}, **run_one(data, elig, start, end, form, v["対象"], x, ex, L, lev)})
    if sel.get("組み合わせ"):
        r = run_one(data, elig, start, end, "組み合わせ", BASE[0], 0, 0, 0, 0,
                    combo=(setting(sel["押し目B"]), setting(sel["戻りB"])))
        rows.append({"形": "組み合わせ", "対象": BASE[0], "動き": "", "終わり": "", "平均": "", "倍率": "", **r})
    return rows


def cmd_check(a, period):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel or not any(sel.get(f) for f in FORMS):
        print("探索期間で選ばれたものがありません")
        return 1
    print({"confirm": "確認期間", "final": "最終テスト(2026年)", "pre": "1991〜1999年(追加の確認)"}[period] +
          "で、選んだものと今の方法を測ります")
    rows = check_rows(a.db, period, sel)
    show(rows)
    for r in rows:
        print(f"  {label(r)}: 最終資産 {r['最終資産']:,.0f}円(20万円から)")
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
