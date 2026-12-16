#!/usr/bin/env python3
"""仮の自動売買(デモ): 「米国S500・3倍・高値から10%(GMOの証拠金の扱い)」を、実際のお金を使わずに、検証と同じ計算で日々売買したことにして記録する。

  python paper_long.py init --start 2026-12-09 --capital 200000   # 始める(開始日の終値で判断し、翌営業日の始値から売買)
  python paper_long.py run      # 最新のデータで計算し直し、記録を書き出す(notify_long.py の毎朝の実行から自動で呼ばれる)
  python paper_long.py show     # どこでどう売買したか・資産の推移を表示する
  python paper_long.py chart    # 資産の推移のグラフ(横軸は日付)を作って開く(run のたびにも作り直す)

計算は hold_long.py の Hold(検証と同じもの)を、開始日から今日まで毎回最初から動かす。そのため、検証と同じ約定・コスト
(スプレッド・持ち越し費用)・維持率の判定(その日の安値)・月初の調整・予兆の規則で売買したことになる。
記録: data/paper_trades.csv(売買)、data/paper_equity.csv(毎日の終値での資産)、data/paper_chart.html(グラフ)。
設定: data/paper_config.json
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

import numpy as np

import hold_dip as HD
import hold_long as H
import hold_risk as HR
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "prices.sqlite")
CONFIG = os.path.join(HERE, "data", "paper_config.json")
TRADES = os.path.join(HERE, "data", "paper_trades.csv")
EQUITY = os.path.join(HERE, "data", "paper_equity.csv")
CHART = os.path.join(HERE, "data", "paper_chart.html")
SYM = "^GSPC"
LEV = 3
POLICY = "毎月"
RULE = "高値から10%"
USE_DIP = False          # 押し目で5倍にするか(notify_long.py と同じ。dip_random.py の結果で止めた)
DIP_LEV = 5
DIP = (0.05, 60, 200)    # 押し目: 高値から5%・60営業日後に終わり・200日平均(notify_long.py と同じ)
JST = dt.timezone(dt.timedelta(hours=9))


def load_config():
    if not os.path.exists(CONFIG):
        return None
    return json.load(open(CONFIG, encoding="utf-8"))


def simulate(db, start, capital, today):
    data = S.load_data(db, [SYM, "SPY", "JPY=X"], end=today)
    elig = {SYM: {d: True for d in data.s[SYM].dates}}
    risk = HR.Risk(data, RULE, [], np.array([]))
    sw = HD.Swing(data, 1, DIP[0], DIP[1], DIP[2], floor=0.10)
    for d in data.s[SYM].dates:          # 押し目の判定は、開始日より前の履歴から動かしておく(通知と同じ)
        if d >= start:
            break
        sw(SYM, d, "US")
    h = H.Hold(data, (SYM,), LEV, POLICY, start, today, elig, capital=capital, risk=risk, gmo=True,
               boost=(lambda s, d, m: DIP_LEV - LEV if sw(s, d, m) else 0) if USE_DIP else None)
    r = h.run()
    return h, r


def write_files(h):
    os.makedirs(os.path.dirname(TRADES), exist_ok=True)
    with open(TRADES, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["日付", "銘柄", "売買", "数量", "数量(後)", "始値", "約定値", "理由"])
        w.writeheader()
        w.writerows(h.log)
    with open(EQUITY, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["日付", "資産(円)"])
        for d, v in h.curve:
            w.writerow([d, round(v)])


def chart_html(curve, log, capital, title="仮の口座の資産"):
    """資産の推移の折れ線グラフ(SVG。横軸は日付、縦軸は資産)。売買の日に印(買い▲・売り▼)を付ける"""
    W, Hh, L, R, T, B = 560, 400, 78, 12, 24, 56
    if not curve:
        return f"<html><meta charset='utf-8'><body><p>{title}: まだ記録がありません</p></body></html>"
    ds = [d for d, _ in curve]
    vs = [v for _, v in curve]
    lo, hi = min(vs + [capital]), max(vs + [capital])
    pad = (hi - lo) * 0.08 or capital * 0.02
    lo, hi = lo - pad, hi + pad
    n = len(ds)
    x = (lambda i: L + (W - L - R) * (i / (n - 1) if n > 1 else 0.5))
    y = (lambda v: T + (Hh - T - B) * (1 - (v - lo) / (hi - lo)))
    pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vs))
    g = []
    for k in range(6):                               # 縦軸の目盛り
        v = lo + (hi - lo) * k / 5
        g.append(f"<line x1='{L}' x2='{W - R}' y1='{y(v):.1f}' y2='{y(v):.1f}' stroke='#ddd'/>"
                 f"<text x='{L - 6}' y='{y(v) + 4:.1f}' text-anchor='end' font-size='14'>{v:,.0f}</text>")
    step = max(1, n // 5)                            # 横軸の目盛り(日付)
    ticks = list(range(0, n, step))
    if (n - 1) - ticks[-1] >= max(1, step * 0.6):
        ticks.append(n - 1)
    for i in ticks:
        g.append(f"<line x1='{x(i):.1f}' x2='{x(i):.1f}' y1='{T}' y2='{Hh - B}' stroke='#f0f0f0'/>"
                 f"<text x='{x(i):.1f}' y='{Hh - B + 18}' text-anchor='middle' font-size='14'>{ds[i][5:]}</text>")
    g.append(f"<text x='{(L + W - R) / 2}' y='{Hh - 12}' text-anchor='middle' font-size='14'>日付({ds[0][:4]}"
             + (f"〜{ds[-1][:4]}" if ds[-1][:4] != ds[0][:4] else "") + "年)</text>")
    g.append(f"<line x1='{L}' x2='{W - R}' y1='{y(capital):.1f}' y2='{y(capital):.1f}' stroke='#888' "
             f"stroke-dasharray='5,4'/><text x='{W - R}' y='{y(capital) - 5:.1f}' text-anchor='end' font-size='13' "
             f"fill='#666'>開始資金 {capital:,.0f}円</text>")
    idx = {d: i for i, d in enumerate(ds)}
    marks = []
    for t in log:
        i = idx.get(t["日付"])
        if i is None:
            continue
        buy = t["売買"] == "買い"
        cx, cy = x(i), y(vs[i])
        tri = (f"{cx - 8:.1f},{cy + 18:.1f} {cx + 8:.1f},{cy + 18:.1f} {cx:.1f},{cy + 5:.1f}" if buy else
               f"{cx - 8:.1f},{cy - 18:.1f} {cx + 8:.1f},{cy - 18:.1f} {cx:.1f},{cy - 5:.1f}")
        marks.append(f"<polygon points='{tri}' fill='{'#1a9850' if buy else '#d73027'}'><title>{t['日付']} "
                     f"{t['売買']} {t['数量']:.1f}枚 → 建玉 {t['数量(後)']:.1f}枚({t['理由']})</title></polygon>")
    last = vs[-1]
    head = (f"{title}: {ds[-1]} 終値で {last:,.0f}円(開始から {100 * (last / capital - 1):+.1f}%)"
            f" / 最高 {max(vs):,.0f}円 / 最低 {min(vs):,.0f}円")
    rows = "".join(f"<tr><td>{t['日付']}</td><td>{t['売買']}</td><td>{t['数量']:.1f}</td><td>{t['数量(後)']:.1f}</td>"
                   f"<td>{t['約定値']:,.2f}</td><td>{t['理由']}</td></tr>" for t in log)
    return ("<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,"
            "initial-scale=1'><title>" + title + "</title><style>body{font-family:sans-serif;margin:12px}"
            "table{border-collapse:collapse;font-size:13px}td,th{border:1px solid #ccc;padding:3px 6px}</style></head>"
            f"<body><p>{head}</p><svg viewBox='0 0 {W} {Hh}' width='100%'>{''.join(g)}"
            f"<polyline points='{pts}' fill='none' stroke='#2166ac' stroke-width='2'/>{''.join(marks)}</svg>"
            "<p style='font-size:12px'>▲ 買い / ▼ 売り(印に触れると内容を表示)。縦軸は毎日の終値での資産(円)</p>"
            "<table><tr><th>日付</th><th>売買</th><th>数量</th><th>建玉(後)</th><th>約定値</th><th>理由</th></tr>"
            + rows + "</table></body></html>")


def write_chart(h, capital):
    os.makedirs(os.path.dirname(CHART), exist_ok=True)
    with open(CHART, "w", encoding="utf-8") as fh:
        fh.write(chart_html([(d, float(v)) for d, v in h.curve], h.log, capital))


def run(db=DB_PATH, today=None):
    """計算し直して記録を書き出す。戻り値: (新しい売買の一覧, 最新の資産, 開始資金, 違反) または None(未設定)"""
    cfg = load_config()
    if not cfg:
        return None
    today = today or dt.datetime.now(JST).date().isoformat()
    h, r = simulate(db, cfg["開始"], cfg["資金"], today)
    write_files(h)
    write_chart(h, cfg["資金"])
    seen = cfg.get("記録済みの売買", 0)
    new = h.log[seen:]
    cfg["記録済みの売買"] = len(h.log)
    json.dump(cfg, open(CONFIG, "w", encoding="utf-8"), ensure_ascii=False)
    eq = h.curve[-1][1] if h.curve else cfg["資金"]
    return new, eq, cfg["資金"], r["違反"], (h.curve[-1][0] if h.curve else None), h.qty[SYM]


def describe(t):
    return (f"{t['日付']} 米国S500 {t['売買']} {t['数量']:.1f}枚(始値 {t['始値']:,.2f}、約定 {t['約定値']:,.2f})"
            f" → 建玉 {t['数量(後)']:.1f}枚 / 理由: {t['理由']}")


def cmd_init(a):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    json.dump({"開始": a.start, "資金": a.capital, "記録済みの売買": 0}, open(CONFIG, "w", encoding="utf-8"),
              ensure_ascii=False)
    print(f"仮の自動売買を設定しました: 開始 {a.start}(この日の終値で判断し、翌営業日の始値から売買) / 資金 {a.capital:,.0f}円")
    return 0


def cmd_run(a):
    res = run(a.db)
    if res is None:
        print("未設定です(python paper_long.py init)")
        return 1
    new, eq, cap, viol, last, qty = res
    for t in new:
        print("新しい売買: " + describe(t))
    print(f"{last} 終値での資産 {eq:,.0f}円(開始から {100 * (eq / cap - 1):+.1f}%)/ 建玉 {qty:.1f}枚"
          + (f" / 違反 {viol}" if viol else ""))
    return 0


def cmd_show(a):
    cfg = load_config()
    if not cfg:
        print("未設定です(python paper_long.py init)")
        return 1
    h, r = simulate(a.db, cfg["開始"], cfg["資金"], dt.datetime.now(JST).date().isoformat())
    print(f"仮の自動売買: 開始 {cfg['開始']} / 資金 {cfg['資金']:,.0f}円 / 規則 米国S500・{LEV}倍・{RULE}・{POLICY}・"
          + (f"押し目で{DIP_LEV}倍・" if USE_DIP else "") + "GMOの証拠金の扱い")
    print("\n[売買]")
    for t in h.log:
        print("  " + describe(t))
    if not h.log:
        print("  まだありません")
    print("\n[毎日の終値での資産]")
    for d, v in h.curve:
        print(f"  {d} {v:,.0f}円({100 * (v / cfg['資金'] - 1):+.1f}%)")
    c = h.costs
    print(f"\nコストの合計: スプレッド {c['スプレッド']:,.0f}円 / 持ち越し(金利−配当分) {c['持ち越し']:,.0f}円"
          + (f"\n違反: {h.violation[0]}" if h.violation else ""))
    return 0


def cmd_chart(a):
    cfg = load_config()
    if not cfg:
        print("未設定です(python paper_long.py init)")
        return 1
    h, _r = simulate(a.db, cfg["開始"], cfg["資金"], dt.datetime.now(JST).date().isoformat())
    write_chart(h, cfg["資金"])
    print(f"グラフを作りました: {CHART}")
    if os.system(f"termux-open '{CHART}' >/dev/null 2>&1") != 0:
        print("ブラウザで開けませんでした。上のファイルをブラウザで開いてください")
    return 0


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    i = sp.add_parser("init")
    i.add_argument("--start", required=True)
    i.add_argument("--capital", type=float, default=200000)
    for n in ("run", "show", "chart"):
        sp.add_parser(n)
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    return {"init": cmd_init, "run": cmd_run, "show": cmd_show, "chart": cmd_chart}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
