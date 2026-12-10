#!/usr/bin/env python3
"""GMOクリック証券の証拠金の扱いで、今の方法と押し目Bを測り直す。

  python hold_gmo.py            # 4つの期間(探索・確認・1991〜1999年・2026年)をまとめて測る

GMOの扱い(ユーザーの確認による。README.md の「GMOの証拠金の扱いでの測り直し」):
  - 含み益は、新しく建てる余力にも維持率にも入らない。含み損だけ入る(維持率の判定は建玉ごとの含み損の合計)
  - 倍率を上げる時(毎月初めの調整・押し目・再開)は、全て決済して建て直す(利益を確定して使う。スプレッドは往復)
  - 倍率を下げる時は、減らす分だけ決済する(その分の損益を確定)
測る形(結果を見る前に固定。探索で選び直すことはしない):
  - 今の方法(米国S500・3倍・高値から10%で決済・毎月初めに戻す)
  - 押し目B 前回の形(高値から5%・60営業日後・200日平均・押し目で5倍)
  - 押し目B 今回選ばれた形(高値から3%・高値更新まで・200日平均・押し目で5倍)
計算の仕方(3通り):
  - 今まで: 含み益も証拠金に入る(今までの検証)
  - GMO・資産: GMOの扱いで、倍率をかける元は今の資産(建て直した後の、確定した資産)
  - GMO・入金: GMOの扱いで、倍率をかける元は min(今の資産, 入金額20万円)。増えた分は使わず、余裕として残す
判断(結果を見る前に固定):
  - 運用中の今の方法が、GMOの扱いで4つの期間とも違反しないかを確かめる
  - 押し目Bは、GMOの扱い(資産)で4つの期間とも違反がなく、確認期間で今の方法(同じ扱い)を上回る時だけ採用の候補にする
  - 入金の形は、違反の有無と年率の下がり方を示し、使うかどうかはユーザーが決める
"""
import sys

import hold_dip as P
import hold_long as H
import hold_risk as R

PERIODS = (("explore", "探索 2000〜15年"), ("confirm", "確認 2016〜25年"), ("pre", "1991〜99年"), ("final", "2026年"))
FORMS = (("今の方法", None), ("押し目B 5%・60日", (0.05, 60, 200, 5)), ("押し目B 3%・更新", (0.03, "更新", 200, 5)))
MODELS = (("今まで", False, "資産"), ("GMO・資産", True, "資産"), ("GMO・入金", True, "入金"))


def run(data, elig, start, end, dip, gmo, base):
    name, lev, _ = P.BASE
    kw = {}
    if dip:
        sw = P.Swing(data, 1, dip[0], dip[1], dip[2], floor=P.BASE[2])
        k = dip[3] - lev
        kw["boost"] = lambda s, d, m: k if sw(s, d, m) else 0
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=P.base_risk(data),
                  gmo=gmo, base=base, **kw).run()


def measure(db, period):
    start, end, data, elig = P.setup(db, period)
    rows = []
    for fname, dip in FORMS:
        for mname, gmo, base in MODELS:
            rows.append({"形": fname, "計算": mname, **run(data, elig, start, end, dip, gmo, base)})
    return rows


def main():
    db = sys.argv[1] if len(sys.argv) > 1 else P.DB_PATH
    for period, label in PERIODS:
        rows = measure(db, period)
        print(f"\n{label}")
        for r in rows:
            y = "違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
            print(f"  {r['形']:<12} {r['計算']:<7} {y:<16} 最大下落{r['最大下落%']:6.1f}%  建て直し{r['建て直し']:3d}回  "
                  f"最終資産 {r['最終資産']:>12,.0f}円")
    return 0


if __name__ == "__main__":
    sys.exit(main())
