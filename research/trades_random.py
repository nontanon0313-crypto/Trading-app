#!/usr/bin/env python3
"""trades.py --sides の候補を、シグナルの位置をランダムに並べ替えた売買と比べる(期間中の上昇・下落の流れを差し引くため)。

  python trades_random.py run            # 2021〜2023年(探索)・2024〜2025年(確認)
  python trades_random.py run --old      # 2003〜2011年・2012〜2020年(1時間足が揃ってから)
  python trades_random.py chart [--old] [--fine]  # チャートパターンの全ての設定(--fine は節目23.6%のパターン)(元の向き・売買禁止時の決済A・買い側のみ/売り側のみ・
                                         # 決済ヒゲ/実体・1時間足/4時間足/日足)を比べ、results/trades_random_chart[_old].csv に保存する
                                         # (chart_report.py が読む。候補を選ばないので、偶然の目安は各期間で設定の数×5%)

定義(結果を見る前に固定):
  - 候補: results/trades_h1_sides.csv.gz で、探索期間(2021〜2023年)に売買30回以上・t値2以上
    (高ボラ時間込み・条件なしの全体)の設定。--old でも同じ候補を使う。
  - ランダム: 銘柄・期間ごとに、シグナルの足の位置を、その銘柄のその期間の足の中でランダムに並べ替える
    (買いのシグナルと売りのシグナルは同じ並べ替えで動かす。回数と向きはそのまま)。決済(逆ブレイク等)・売買禁止・
    約定・コスト・向き(元の向き/逆向き)・分け方(両方/買い側のみ/売り側のみ)は実際と同じ。200回。
  - 比べるもの: 6銘柄をまとめた1回あたりの平均損益(bps、コスト込み、スワップなし。trades.py と同じ計算)。
    偶然の確率 = ランダムの平均が実際の平均以上だった割合。
  - 判定: 両方の期間で偶然の確率が5%以下なら「流れを除いても残った」。候補は1つ目の期間の成績で選んでいるため、
    偶然の目安は2つ目の期間だけで数える(候補の数×5%)。2021〜2025年では仮の判定
    (確認期間は「両方」の成績を既に見ているため)。本当の判定は --old。
  - 確かめ: 実際の平均と件数が、trades.py の集計(csv)と一致することを表示する(--old は trades_h1_sides_old.csv.gz と比べる)。
出力: 画面への要約。
"""
import argparse
import csv
import gzip
import os
import sqlite3
import sys
import time

import numpy as np

import patterns as P
import research as R
import trades as TR

NREP = 200
FNS = {nm: fn for nm, _, _, fn in P.SIGNALS}


def load_cands(path):
    """候補と、その csv 上の成績 {(期間): (件数, 平均)}"""
    rows = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["高ボラ時間"] != "高ボラ時間込み" or r["条件"] != "全体":
                continue
            key = (r["パターン"], int(r["時間足"]), r["決済"], r["禁止時間の決済"], r["向き"], r["シグナル"])
            rows.setdefault(key, {})[r["期間"]] = (int(r["件数"]), float(r["平均bps"]), float(r["t値"]))
    return [k for k, v in rows.items() if "探索" in v and v["探索"][0] >= 30 and v["探索"][2] >= 2], rows


def symbol_ctx(con, sym, t0, t1, tfs, ev):
    m = R.load_1m(con, sym, t0, t1, table="h1")
    need = sorted(set(tfs) | {60})
    bars = {tf: R.resample(m, tf) for tf in need}
    ev_hours = np.unique(ev // 3600)
    h1v = TR.h1_view(bars, ev_hours)
    out = {}
    for tf in tfs:
        b = bars[tf]
        tm = TR.exec_view(b, tf, bars, ev_hours)
        out[tf] = {"b": b, "cx": P.Ctx(b, sym, tf), "tm": tm, "ban": tm["ban"], "nxt": TR.next_ok(tm["ban"]),
                   "force": np.r_[tm["night"][1:] & ~tm["night"][:-1], False], "h1v": h1v}
    return out


def nets(c, long, short, exd, var, inv, tf, cost_px):
    """trades.py の run_symbol と同じ計算で、1回ごとの損益(bps)"""
    cx, tm = c["cx"], c["tm"]
    up, dn = cx.brk[exd]
    n = len(c["b"]["ts"])
    tr = TR.simulate(long, short, dn, up, c["ban"], c["nxt"], c["force"], var, n)
    if not tr:
        return np.zeros(0)
    a = np.array(tr, dtype=np.int64)
    d, e, x, fo, xo = a[:, 0], a[:, 1], a[:, 2], a[:, 3].astype(bool), a[:, 4]
    _, mx = TR.exit_points(tm, x, xo, var, tf, c["h1v"])
    mid = tm["mid"]
    gross = (mx - mid[e]) / mid[e] * 1e4
    exit_half = np.where((var != "B") & c["ban"][x] & ~fo, np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
    cost = (cost_px / 2 + exit_half) / mid[e] * 1e4
    dd = -d if inv else d
    return dd * gross - cost


def chart_cands(fine=False):
    fam = {nm: g for nm, g, _, _ in P.SIGNALS}
    return [(nm, tf, exd, "A", "元の向き", side) for nm in fam if fam[nm] == "チャートパターン" and nm.endswith(P.FINE_TAG) == fine
            for tf in TR.BASE_TFS["h1"] for exd in TR.EXITS for side in ("買い側のみ", "売り側のみ")]


def cmd_run(a, chart=False):
    periods = TR.PERIODS
    if a.old:
        periods = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    fs = "_fine" if chart and a.fine else ""
    ref = os.path.join(R.OUT_DIR, "trades_h1_sides" + ("_chart" if chart else "") + fs + ".csv.gz")
    if not os.path.exists(ref):
        print(f"{ref} がありません。先に python trades.py run --base h1 --sides"
              + (" --family チャートパターン" if chart else "") + (" --fine" if fs else "") + " を実行してください")
        return 1
    cands = chart_cands(a.fine) if chart else load_cands(ref)[0]
    chk_path = ref.replace(".csv.gz", "_old.csv.gz") if a.old else ref
    chk = load_cands(chk_path)[1] if os.path.exists(chk_path) else {}
    print(f"{'チャートパターンの設定' if chart else '候補(探索期間で30回以上・t値2以上)'}: {len(cands)}通り。ランダム{NREP}回", flush=True)
    TR.OANDA.clear()
    TR.OANDA.update(TR.COSTS["pro"])
    con = sqlite3.connect(R.DB_PATH, timeout=300)   # 取得の処理が書き込み中なら最大5分待つ
    ev = TR.load_env(con)[2]
    tfs = sorted({c[1] for c in cands})
    act = {(k, p): [0.0, 0] for k in cands for p, _ in periods}
    rnd = {(k, p): np.zeros((NREP, 2)) for k in cands for p, _ in periods}
    for pn_i, (per, (t0, t1)) in enumerate(periods):
        for si, sym in enumerate(TR.SYMS):
            t_s = time.time()
            try:
                ctx = symbol_ctx(con, sym, t0, t1, tfs, ev)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            cost_px = TR.OANDA[sym]
            sig_cache = {}
            for ci, k in enumerate(cands):
                name, tf, exd, var, d, side = k
                c = ctx[tf]
                if (name, tf) not in sig_cache:
                    sig_cache[(name, tf)] = FNS[name](c["cx"])
                lg0, sh0 = sig_cache[(name, tf)]
                lg = lg0 if side != "売り側のみ" else np.zeros_like(lg0)
                sh = sh0 if side != "買い側のみ" else np.zeros_like(sh0)
                if not (lg.any() or sh.any()):
                    continue
                inv = d == "逆向き"
                v = nets(c, lg, sh, exd, var, inv, tf, cost_px)
                act[(k, per)][0] += float(v.sum())
                act[(k, per)][1] += len(v)
                rng = np.random.default_rng(pn_i * 1_000_000 + si * 10_000 + ci)
                n = len(lg)
                for r in range(NREP):
                    p = rng.permutation(n)
                    w = nets(c, lg[p], sh[p], exd, var, inv, tf, cost_px)
                    rnd[(k, per)][r, 0] += float(w.sum())
                    rnd[(k, per)][r, 1] += len(w)
            print(f"  {per} {sym}: 完了 ({time.time() - t_s:.0f}秒)", flush=True)
    pn = [p for p, _ in periods]
    if chart:
        return chart_save(a, cands, pn, act, rnd, chk)
    print(f"\n【ランダムとの比較】設定 | 各期間: 件数 実際の平均bps / ランダムの中央値(下から5%〜上から5%) / 偶然の確率")
    rows, mism = [], 0
    for k in cands:
        parts, ps = [], []
        for p in pn:
            s, n = act[(k, p)]
            m = s / n if n else float("nan")
            rr = rnd[(k, p)]
            rm = np.where(rr[:, 1] > 0, rr[:, 0] / np.maximum(rr[:, 1], 1), np.nan)
            rm = rm[np.isfinite(rm)]
            pv = float((rm >= m).mean()) if len(rm) and n else float("nan")
            ps.append(pv)
            ref_v = chk.get(k, {}).get(p)
            if ref_v and (ref_v[0] != n or abs(ref_v[1] - m) > 0.002):
                mism += 1
            lo, md, hi = np.percentile(rm, [5, 50, 95]) if len(rm) else (np.nan,) * 3
            parts.append(f"{n} {m:+.2f} / {md:+.2f}({lo:+.2f}〜{hi:+.2f}) / {pv * 100:.0f}%")
        ok = all(np.isfinite(x) and x <= 0.05 for x in ps)
        rows.append((ps[0], k, parts, ok, ps[1] if len(ps) > 1 else float("nan")))
    rows.sort(key=lambda z: z[0])
    for _, k, parts, ok, _p2 in rows:
        print(f"  {k[0]} {k[1]}分 決済{k[2]} 禁止時{k[3]} {k[4]} {k[5]} | " + " | ".join(parts) + ("  ← 残った" if ok else ""))
    kept = sum(1 for r in rows if r[3])
    print(f"\n流れを除いても残った(両方の期間で偶然の確率5%以下): {kept}通り / {len(rows)}通り"
          f"(候補は1つ目の期間の成績で選んでいるため、1つ目の期間の確率は低く出る。偶然の目安は2つ目の期間だけで数え、"
          f"約{len(rows) * 0.05:.1f}通り。2つ目の期間で5%以下: {sum(1 for r in rows if np.isfinite(r[4]) and r[4] <= 0.05)}通り)")
    print(f"確かめ: trades.py の集計と件数・平均が違った設定×期間 {mism}件" + ("" if chk else "(比べる集計がありません)"))
    return 0


def chart_save(a, cands, pn, act, rnd, chk):
    path = os.path.join(R.OUT_DIR, "trades_random_chart" + ("_fine" if a.fine else "") + ("_old" if a.old else "") + ".csv")
    mism, rows = 0, 0
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["パターン", "時間足", "決済", "禁止時間の決済", "向き", "シグナル", "期間", "件数", "平均bps",
                    "ランダムの中央値", "ランダムの下から5%", "ランダムの上から5%", "偶然の確率"])
        for k in cands:
            for p in pn:
                s, n = act[(k, p)]
                if n == 0:
                    continue
                m = s / n
                rr = rnd[(k, p)]
                rm = rr[:, 0][rr[:, 1] > 0] / rr[:, 1][rr[:, 1] > 0]
                pv = float((rm >= m).mean()) if len(rm) else float("nan")
                lo, md, hi = np.percentile(rm, [5, 50, 95]) if len(rm) else (np.nan,) * 3
                ref_v = chk.get(k, {}).get(p)
                if ref_v and (ref_v[0] != n or abs(ref_v[1] - m) > 0.002):
                    mism += 1
                w.writerow(list(map(str, k)) + [p, n, f"{m:.3f}", f"{md:.3f}", f"{lo:.3f}", f"{hi:.3f}", f"{pv:.4f}"])
                rows += 1
    print(f"{rows}行を {path} に保存しました")
    print(f"確かめ: trades.py の集計と件数・平均が違った設定×期間 {mism}件" + ("" if chk else "(比べる集計がありません)"))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for nm in ("run", "chart"):
        r = sub.add_parser(nm)
        r.add_argument("--old", action="store_true")
        r.add_argument("--fine", action="store_true", help="chart と一緒に: 節目23.6%%のパターンだけ")
    a = p.parse_args()
    sys.exit(cmd_run(a, chart=(a.cmd == "chart")))


if __name__ == "__main__":
    main()
