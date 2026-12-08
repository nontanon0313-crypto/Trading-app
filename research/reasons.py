#!/usr/bin/env python3
"""trades.pyの集計(results/trades_<base>.csv.gz)から、各パターンの結果の7分類の内訳と、
勝った理由・負けた理由になっている条件を探す。

  python reasons.py results/trades_h1.csv.gz [--min 200] [--top 40]

定義(結果を見る前に固定):
  - 対象: 各パターン×時間足×決済(ヒゲ/実体)×向き×禁止時の決済(A/B/C)、高ボラ時間込み。
  - 良い結果 = 転換プラス+大きくプラス、悪い結果 = 転換マイナス+大きくマイナス。
  - 条件の値ごとに、平均損益・良い結果の割合・悪い結果の割合を、その設定の全体と比べる。
  - 理由として採用する条件: 探索期間・確認期間の両方で件数が最小件数以上(日足は60、確認期間はその半分)、かつ
    平均損益の全体との差が、探索期間で2標準誤差以上、確認期間でも同じ符号。
    (7分類の割合は判定に使わない。上位足のラインが近いほど「転換」に入りやすいという、分類の仕組みによる偏りがあるため。
     値動きがランダムな模擬データでも、ラインが近い条件で「良い結果」の割合が大きく上がることを確認済み)
  - 禁止時の決済(A/B/C)だけが違う設定と、向き(元の向き/逆向き)だけが反対の設定は、同じ結果の裏表なので、まとめて1つとして数える。
"""
import argparse
import csv
import gzip
import math
from collections import defaultdict

CATS = ["転換マイナス", "大きくマイナス", "僅かにマイナス", "スプレッド以内", "僅かにプラス", "大きくプラス", "転換プラス"]
COND_TEXT = {
    "時刻": lambda v: f"{v}時台に約定",
    "曜日": lambda v: "月火水木金土日"[v] + "曜に約定",
    "同じ足のトレンド": lambda v: {1: "同じ足の波が売買と同じ向き", -1: "同じ足の波が売買と逆向き", 0: "同じ足の波が不明"}[v],
    "上位足1のトレンド": lambda v: {1: "1つ上の足の波が売買と同じ向き", -1: "1つ上の足の波が売買と逆向き", 0: "1つ上の足の波が不明"}[v],
    "上位足2のトレンド": lambda v: {1: "2つ上の足の波が売買と同じ向き", -1: "2つ上の足の波が売買と逆向き", 0: "2つ上の足の波が不明"}[v],
    "経済指標": lambda v: {0: "指標の前後24時間以外", 1: "指標の発表前24時間以内", 2: "指標の発表後24時間以内"}[v],
    "VIX": lambda v: {1: "VIXが20以上", -1: "VIXが20未満", 0: "VIXが不明"}[v],
    "米実質金利": lambda v: {1: "米実質金利が上昇中", -1: "米実質金利が低下中", 0: "米実質金利が不明"}[v],
    "上位足ラインまでの距離": lambda v: {0: "上位足のラインまで直前の波形の0.5倍未満", 1: "上位足のラインまで0.5〜1倍",
                                     2: "上位足のラインまで1〜2倍", 3: "上位足のラインまで2倍以上", 9: "売買の向きに上位足のラインがない"}[v],
    "直前の波形の大きさ": lambda v: {0: "直前の波形がATRの1倍未満", 1: "直前の波形がATRの1〜2倍", 2: "直前の波形がATRの2〜4倍",
                                  3: "直前の波形がATRの4倍以上", 9: "直前の波形が不明"}[v],
}


def load(path):
    rows = defaultdict(dict)
    with gzip.open(path, "rt", encoding="utf-8") as f:
        r = csv.reader(f)
        h = next(r)
        ix = {k: i for i, k in enumerate(h)}
        for x in r:
            if x[ix["高ボラ時間"]] != "高ボラ時間込み":
                continue
            cfg = tuple(x[:6])
            cats = [int(x[ix[c]]) for c in CATS]
            rows[cfg][(x[ix["期間"]], x[ix["条件"]], int(x[ix["値"]]))] = {
                "n": int(x[ix["件数"]]), "mean": float(x[ix["平均bps"]]), "sd": float(x[ix["標準偏差bps"]]),
                "t": float(x[ix["t値"]]), "cats": cats}
    return rows


def score(c):
    n = sum(c)
    good, bad = (c[5] + c[6]) / n, (c[0] + c[1]) / n
    return good, bad, good - bad


def main():
    p = argparse.ArgumentParser()
    p.add_argument("path")
    p.add_argument("--min", type=int, default=200)
    p.add_argument("--top", type=int, default=40)
    a = p.parse_args()
    rows = load(a.path)
    found = []
    summary = []
    elig = set()
    for cfg, d in rows.items():
        tf = int(cfg[2])
        mn = 60 if tf == 1440 else a.min
        ae, ac = d.get(("探索", "全体", 0)), d.get(("確認", "全体", 0))
        if not ae or not ac or ae["n"] < mn:
            continue
        summary.append((cfg, ae, ac))
        ge, be, se = score(ae["cats"])
        gc, bc, sc = score(ac["cats"])
        for (per, cond, val), r in d.items():
            if per != "探索" or cond == "全体" or r["n"] < mn:
                continue
            r2 = d.get(("確認", cond, val))
            if not r2 or r2["n"] < mn // 2:
                continue
            elig.add((cfg[1], cfg[2], cfg[3], cond, val))
            g1, b1, s1 = score(r["cats"])
            g2, b2, s2 = score(r2["cats"])
            se_m = r["sd"] / math.sqrt(r["n"]) if r["sd"] > 0 else 0.0
            z = (r["mean"] - ae["mean"]) / se_m if se_m > 0 else 0.0
            dm1, dm2 = r["mean"] - ae["mean"], r2["mean"] - ac["mean"]
            if abs(z) >= 2 and dm1 * dm2 > 0:
                found.append((abs(z), cfg, cond, val, r, r2, dm1, dm2, g1, b1, g2, b2, ge, be, gc, bc))
    # 禁止時の決済だけが違う設定と、向きだけが反対の設定(元の向きで勝ちやすい=逆向きで負けやすい。同じ結果の裏表)は、まとめる
    seen = set()
    out = []
    for f in sorted(found, key=lambda z: -z[0]):
        k = (f[1][1], f[1][2], f[1][3], f[2], f[3])
        if k in seen:
            continue
        seen.add(k)
        out.append(f)
    print(f"対象の設定: {len(summary)}通り / 件数が足りて試した条件: {len(elig)}通り(禁止時の決済・向きの違いをまとめた数) / "
          f"理由として採用した条件: {len(out)}件 / 偶然だけでも現れる目安: 約{len(elig) * 0.0455 * 0.5:.0f}件"
          f"(探索で2標準誤差を超える確率4.55%×確認で同じ符号になる確率50%)")
    print("\n【結果の7分類の内訳(探索期間、全設定の合計)】")
    tot = [0] * 7
    for _, ae, _ in summary:
        tot = [x + y for x, y in zip(tot, ae["cats"])]
    s = max(sum(tot), 1)
    print(" / ".join(f"{c} {v / s * 100:.1f}%" for c, v in zip(CATS, tot)))
    print(f"\n【勝ちやすい・負けやすい条件 上位{a.top}件】(平均損益で判定。良い=転換プラス+大きくプラス、悪い=転換マイナス+大きくマイナス)")
    for f in out[:a.top]:
        z, cfg, cond, val, r, r2, d1, d2, g1, b1, g2, b2, ge, be, gc, bc = f
        txt = COND_TEXT.get(cond, lambda v: f"{cond}={v}")(val)
        side = "勝ちやすい" if d1 > 0 else "負けやすい"
        print(f"{cfg[1]} {cfg[2]}分 決済{cfg[3]} {cfg[5]} 禁止時{cfg[4]}: 「{txt}」と{side}")
        print(f"   探索 {r['n']}件 平均{r['mean']:+.1f}bps(全体{f[1] and rows[cfg][('探索', '全体', 0)]['mean']:+.1f}) "
              f"良い{g1 * 100:.0f}%(全体{ge * 100:.0f}%) 悪い{b1 * 100:.0f}%(全体{be * 100:.0f}%)"
              f" / 確認 {r2['n']}件 平均{r2['mean']:+.1f}bps(全体{rows[cfg][('確認', '全体', 0)]['mean']:+.1f}) "
              f"良い{g2 * 100:.0f}%(全体{gc * 100:.0f}%) 悪い{b2 * 100:.0f}%(全体{bc * 100:.0f}%)")
    # 条件ごとに、何回「理由」に現れたか
    cnt = defaultdict(lambda: [0, 0])
    for f in out:
        cnt[(f[2], f[3])][0 if f[6] > 0 else 1] += 1
    print("\n【理由として現れた回数(勝ちやすい / 負けやすい)】")
    for (cond, val), (w, l) in sorted(cnt.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:25]:
        print(f"  {COND_TEXT.get(cond, lambda v: f'{cond}={v}')(val)}: {w} / {l}")


if __name__ == "__main__":
    main()
