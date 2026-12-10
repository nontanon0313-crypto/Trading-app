#!/usr/bin/env python3
"""チャートパターン21種(画像「チャートパターン21選」)ごとの結果を、md の表にまとめる。

  python chart_report.py            # 2021〜2025年 → CHART_PATTERNS.md と CHART_PATTERNS_ALL.md
  python chart_report.py --old      # 2003〜2020年 → CHART_PATTERNS_OLD.md と CHART_PATTERNS_OLD_ALL.md

読むもの: results/trades_h1_sides_chart[_old].csv.gz(trades.py run --base h1 --sides --family チャートパターン)と
          results/trades_random_chart[_old].csv(trades_random.py chart)。
定義:
  - 21種と、測っているパターン・シグナルの対応は IMG の表のとおり(天井型・下降型=売り側のみ、底型・上昇型=買い側のみ。
    レクタングルは上抜けの買い・下抜けの売りの両方)。売買は元の向き、売買禁止時の決済はA、高ボラ時間込み。
  - 一覧(CHART_PATTERNS.md)は代表の設定(近さ0.5・勢い3・直近50本)で、決済ヒゲ・実体の両方を並べる。
    節目の戻りの割合38.2%と23.6%(patterns.FINE_TAG)を別々に並べる(ラウンドボトム/カップ・カップ&ハンドルは38.2%だけ)。
    全ての設定(近さ・勢い・直近の本数の全て)は CHART_PATTERNS_ALL.md。
  - 偶然の確率: 同じ回数のランダムな位置の売買(trades_random.py)の平均が、実際の平均以上だった割合。
    この表は候補を選ばずに全て並べるので、偶然だけでも各期間で設定の約5%は5%以下になる。
  - 30回未満は「回数不足」とし、平均・勝率・t値・偶然の確率を表に出すが判断に使わない(*を付ける)。
  - 相場の状態: シグナルの足(同じ時間足)と1つ上の時間足で判定(patterns.market_state)。
  - 結果の7分類: 探索と確認を合わせた割合(trades.py の定義)。
"""
import argparse
import csv
import gzip
import os
import sys

import patterns as P
import research as R
import trades as TR

E, K, N = 0.5, 3, 50          # 代表の設定(近さ・勢い・直近の本数)
IMG = [  # (画像の名前, パターン名の型, シグナル)
    ("上昇トライアングル", "上昇トライアングル(近さ{e})", "買い側のみ"),
    ("下降トライアングル", "下降トライアングル(近さ{e})", "売り側のみ"),
    ("上昇フラッグ", "フラッグ(勢い{k}・近さ{e})", "買い側のみ"),
    ("下降フラッグ", "フラッグ(勢い{k}・近さ{e})", "売り側のみ"),
    ("上昇ペナント", "ペナント(勢い{k}・近さ{e})", "買い側のみ"),
    ("下降ペナント", "ペナント(勢い{k}・近さ{e})", "売り側のみ"),
    ("上昇フラッグ(本数で判定)", "フラッグ(本数・勢い{k}・近さ{e})", "買い側のみ"),
    ("下降フラッグ(本数で判定)", "フラッグ(本数・勢い{k}・近さ{e})", "売り側のみ"),
    ("上昇ペナント(本数で判定)", "ペナント(本数・勢い{k}・近さ{e})", "買い側のみ"),
    ("下降ペナント(本数で判定)", "ペナント(本数・勢い{k}・近さ{e})", "売り側のみ"),
    ("ヘッド&ショルダーズ トップ", "ヘッドアンドショルダー(近さ{e})", "売り側のみ"),
    ("ヘッド&ショルダーズ ボトム", "ヘッドアンドショルダー(近さ{e})", "買い側のみ"),
    ("上昇レクタングル(上抜け)", "上昇レクタングル(近さ{e})", "買い側のみ"),
    ("上昇レクタングル(下抜け)", "上昇レクタングル(近さ{e})", "売り側のみ"),
    ("下降レクタングル(上抜け)", "下降レクタングル(近さ{e})", "買い側のみ"),
    ("下降レクタングル(下抜け)", "下降レクタングル(近さ{e})", "売り側のみ"),
    ("ダブルトップ", "ダブルトップ/ボトム(近さ{e})", "売り側のみ"),
    ("ダブルボトム", "ダブルトップ/ボトム(近さ{e})", "買い側のみ"),
    ("トリプルトップ", "トリプルトップ/ボトム(近さ{e})", "売り側のみ"),
    ("トリプルボトム", "トリプルトップ/ボトム(近さ{e})", "買い側のみ"),
    ("上昇ウェッジ(下に割れて売り)", "ウェッジブレイク", "売り側のみ"),
    ("下降ウェッジ(上に抜けて買い)", "ウェッジブレイク", "買い側のみ"),
    ("カップ&ハンドル", "カップ&ハンドル(直近{n}本)", "買い側のみ"),
    ("ソーサートップ", "ラウンドボトム/カップ(直近{n}本)", "売り側のみ"),
    ("ソーサーボトム", "ラウンドボトム/カップ(直近{n}本)", "買い側のみ"),
    ("スパイクトップ", "スパイクトップ/ボトム", "売り側のみ"),
    ("スパイクボトム", "スパイクトップ/ボトム", "買い側のみ"),
]
TFS = (60, 240, 1440)
TFN = {60: "1時間足", 240: "4時間足", 1440: "日足"}
STATE_KEYS = ("相場の状態", "相場の状態(上位足)")


ALL_NAMES = {nm for nm, _, _, _ in P.SIGNALS}
TAGS = (("", "節目38.2%"), (P.FINE_TAG, "節目23.6%"))     # 節目の戻りの割合


def variants(tmpl, tag=""):
    out = []
    for e in P.EPS:
        for k in (2, 3, 5):
            for n in (50, 100):
                nm = tmpl.format(e=e, k=k, n=n) + tag
                if nm not in out and nm in ALL_NAMES:
                    out.append(nm)
    return out


def rep_name(tmpl, tag=""):
    return tmpl.format(e=E, k=K, n=N) + tag


def load(old):
    sfx = "_old" if old else ""
    st, cats, states = {}, {}, {}
    names = {nm for _, t, _ in IMG for tag, _ in TAGS for nm in variants(t, tag)}
    paths = [os.path.join(R.OUT_DIR, f"trades_h1_sides_chart{fs}{sfx}.csv.gz") for fs in ("", "_fine")]
    for path in paths:
      if not os.path.exists(path):
        print(f"({path} がないため、その分は空欄になります)")
        continue
      with gzip.open(path, "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if (r["パターン"] not in names or r["向き"] != "元の向き" or r["禁止時間の決済"] != "A"
                    or r["高ボラ時間"] != "高ボラ時間込み" or r["シグナル"] == "両方"):
                continue
            key = (r["パターン"], int(r["時間足"]), r["決済"], r["シグナル"], r["期間"])
            v = (int(r["件数"]), float(r["平均bps"]), float(r["勝率"]), float(r["t値"]))
            if r["条件"] == "全体":
                st[key] = v
                cats[key] = [int(r[c]) for c in TR.CAT_LABELS]
            elif r["条件"] in STATE_KEYS:
                states[key + (r["条件"], int(r["値"]))] = v
    rnd = {}
    for fs in ("", "_fine"):
      p = os.path.join(R.OUT_DIR, f"trades_random_chart{fs}{sfx}.csv")
      if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rnd[(r["パターン"], int(r["時間足"]), r["決済"], r["シグナル"], r["期間"])] = (float(r["偶然の確率"]), float(r["ランダムの中央値"]))
    return st, cats, states, rnd


def cell(v, rp=None):
    if not v:
        return "0回 | - | - | - | -"
    n, m, w, t = v
    mark = "*" if n < 30 else ""
    pr = f"{rp[0] * 100:.0f}%" if rp else "-"
    return f"{n}回{mark} | {m:+.1f} | {w * 100:.0f}% | {t:.2f} | {pr}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", action="store_true")
    a = ap.parse_args()
    st, cats, states, rnd = load(a.old)
    p1, p2 = ("2003〜2011年", "2012〜2020年") if a.old else ("探索 2021〜2023年", "確認 2024〜2025年")
    stem = "CHART_PATTERNS_OLD" if a.old else "CHART_PATTERNS"
    head = (f"| 時間足 | 決済 | {p1}: 件数 | 平均bps | 勝率 | t値 | 偶然の確率 | {p2}: 件数 | 平均bps | 勝率 | t値 | 偶然の確率 |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    L = [f"# チャートパターンごとの結果({p1} / {p2})\n",
         "定義は chart_report.py・trades.py・patterns.py の冒頭。元の向き・売買禁止時の決済A・高ボラ時間込み・コスト込み(OANDAプロコース)・スワップなし。",
         f"代表の設定(近さ{E}・勢い{K}・直近{N}本)。全ての設定は {stem}_ALL.md。",
         "偶然の確率 = 同じ回数のランダムな位置の売買(期間中の上昇・下落の流れを含む)の平均が、実際以上だった割合。"
         "候補を選ばずに全て並べているので、偶然だけでも約5%の行は5%以下になる。*は30回未満(回数不足、判断に使わない)。\n"]
    for title, tmpl, side in IMG:
        L.append(f"## {title}\n")
        for tag, tagname in TAGS:
            nm = rep_name(tmpl, tag)
            if nm not in ALL_NAMES:
                continue
            L.append(f"### {tagname}\n`{nm}`・{side}\n")
            L.append(head.rstrip("\n"))
            for tf in TFS:
                for exd in TR.EXITS:
                    c1 = cell(st.get((nm, tf, exd, side, "探索")), rnd.get((nm, tf, exd, side, "探索")))
                    c2 = cell(st.get((nm, tf, exd, side, "確認")), rnd.get((nm, tf, exd, side, "確認")))
                    L.append(f"| {TFN[tf]} | {exd} | {c1} | {c2} |")
            # 7分類(両期間の合計、実体決済)
            L.append("\n結果の7分類(実体決済、両期間の合計): " + " / ".join(
                f"{TFN[tf]} " + ("、".join(f"{lab}{v * 100 / max(sum(tot), 1):.0f}%" for lab, v in zip(TR.CAT_LABELS, tot))
                                 if sum(tot := [x + y for x, y in zip(cats.get((nm, tf, "実体", side, "探索"), [0] * 7),
                                                                  cats.get((nm, tf, "実体", side, "確認"), [0] * 7))]) else "なし")
                for tf in TFS))
            # 相場の状態(実体決済)
            for sk in STATE_KEYS:
                L.append(f"\n{sk}(実体決済。件数 平均bps、{p1} → {p2}。*は30回未満)\n")
                L.append("| 状態 | " + " | ".join(TFN[tf] for tf in TFS) + " |")
                L.append("|---|" + "---|" * len(TFS))
                for code in (1, 2, 3, 4, 5, 6, 0):
                    cells = []
                    for tf in TFS:
                        vv = []
                        for per in ("探索", "確認"):
                            v = states.get((nm, tf, "実体", side, per, sk, code))
                            vv.append(f"{v[0]}{'*' if v[0] < 30 else ''} {v[1]:+.1f}" if v else "0")
                        cells.append(" → ".join(vv))
                    L.append(f"| {P.STATE_NAMES[code]} | " + " | ".join(cells) + " |")
            L.append("")
    with open(stem + ".md", "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    # 全ての設定
    A = [f"# チャートパターンの全ての設定({p1} / {p2})\n", "列の意味は " + stem + ".md と同じ。\n"]
    for title, tmpl, side in IMG:
        A.append(f"## {title}({side})\n")
        A.append("| 設定 " + head.splitlines()[0])
        A.append("|---" + head.splitlines()[1])
        for nm in [x for tag, _ in TAGS for x in variants(tmpl, tag)]:
            for tf in TFS:
                for exd in TR.EXITS:
                    v1, v2 = st.get((nm, tf, exd, side, "探索")), st.get((nm, tf, exd, side, "確認"))
                    if not v1 and not v2:
                        continue
                    A.append(f"| {nm} | {TFN[tf]} | {exd} | {cell(v1, rnd.get((nm, tf, exd, side, '探索')))} | "
                             f"{cell(v2, rnd.get((nm, tf, exd, side, '確認')))} |")
        A.append("")
    with open(stem + "_ALL.md", "w", encoding="utf-8") as f:
        f.write("\n".join(A) + "\n")
    # 画面への要約: 両期間とも30回以上で、偶然の確率が両方5%以下の行
    print(f"{stem}.md と {stem}_ALL.md を作りました")
    hits = []
    for title, tmpl, side in IMG:
        for nm in [x for tag, _ in TAGS for x in variants(tmpl, tag)]:
            for tf in TFS:
                for exd in TR.EXITS:
                    v1, v2 = st.get((nm, tf, exd, side, "探索")), st.get((nm, tf, exd, side, "確認"))
                    r1, r2 = rnd.get((nm, tf, exd, side, "探索")), rnd.get((nm, tf, exd, side, "確認"))
                    if v1 and v2 and v1[0] >= 30 and v2[0] >= 30 and r1 and r2 and r1[0] <= 0.05 and r2[0] <= 0.05:
                        hits.append(f"  {title}: {nm} {TFN[tf]} 決済{exd} | {v1[0]}回 {v1[1]:+.1f}bps {r1[0] * 100:.0f}% | "
                                    f"{v2[0]}回 {v2[1]:+.1f}bps {r2[0] * 100:.0f}%")
    tested = sum(1 for _, tmpl, side in IMG for tag, _ in TAGS for nm in variants(tmpl, tag) for tf in TFS for exd in TR.EXITS
                 if (st.get((nm, tf, exd, side, "探索")) or (0,))[0] >= 30 and (st.get((nm, tf, exd, side, "確認")) or (0,))[0] >= 30)
    print(f"両方の期間で30回以上の設定: {tested}通り。両方の期間で偶然の確率5%以下: {len(hits)}通り"
          f"(偶然の目安 約{tested * 0.05 * 0.05:.1f}通り。候補を選んでいないので、両方の期間の確率を掛けた目安)")
    print("\n".join(hits))
    return 0


if __name__ == "__main__":
    sys.exit(main())
