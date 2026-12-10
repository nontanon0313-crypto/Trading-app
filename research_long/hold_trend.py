#!/usr/bin/env python3
"""上位足(週足)が上昇トレンドの時に、日足が下落から上昇に切り替わったら倍率を上げる押し目買い。

  python hold_trend.py explore   # 探索期間(2000〜2015年)で全てを測り、1つ選ぶ
  python hold_trend.py confirm   # 選んだものを確認期間(2016〜2025年)で測る(今の方法・採用中の方法と比べる)
  python hold_trend.py pre       # 同じく1991〜1999年
  python hold_trend.py final     # 同じく2026年

定義(結果を見る前に固定。README.md の「上位足と切り替わりの押し目買い」。全て終値で判定し、翌営業日の始値で売買):
  - 山・谷(ジグザグ): 直近の最高値から Z 以上下げたらその最高値を山、最安値から Z 以上上げたらその最安値を谷と確定する(Z = 3% / 5%)
  - 上位足(週足。その日の前の週までに終わった週の終値で判定):
      W1 週足の終値が M 週の平均より上(M = 13 / 26 / 52) / W2 週足の山と谷がどちらも切り上がっている / W1+W2 両方
  - 日足の切り替わり(全て、終値が200日平均より上の時だけ):
      S1 戻り高値の上抜け: 直近の山が1つ前の山より低く(下げの途中の山)、終値がその山より上
      S2 安値の切り上げ: 直近の谷が1つ前の谷より高い
      S3 200日平均の上抜け: 終値が200日平均より上
      S1 / S2 / S3 / 全部(S1+S2+S3)。選んだ条件(上位足・日足・下げの大きさ)が全てそろった最初の日が合図
  - 下げの大きさ(合図の日に満たしているか): なし / 3%以上 / 5%以上 / フィボナッチ38.2%以上 / エリオット(38.2〜61.8%で、
      波の始まりの谷を割らない)。下げは、直近の2つの山の高い方(P)から、その後の最安の終値(L)まで。
      上げの波は、P の前の谷(T)から P まで。戻した割合 = (P − L) ÷ (P − T)
  - 使い方: 今の方法(米国S500・3倍・高値から10%で決済・毎月初めに戻す・GMOの証拠金の扱い)に、合図から決済まで +1 / +2倍
  - 決済(日足の下降への転換。入りに使った日足の条件の逆のどれか1つが、合図の後に起きたら 3倍に戻す):
      S1 の逆 直近の谷を終値で下抜けた / S2 の逆 新しく確定した山が1つ前の山より低い / S3 の逆 終値が200日平均を下抜けた
      高値から10%下げたら、今までどおり全て決済(上乗せも終わり)
  - 組み合わせ: 上位足7 × 日足4 × 下げの大きさ5 × Z2 × 上乗せ2 = 560通り
  - 選び方: 探索期間で違反がなく、年率が最も高く、10.48%(採用中の方法 = 押し目B 5%・60日 の、GMOの扱いでの探索期間の年率)を
    上回る1つ。確認期間・1991〜1999年・2026年は、選んだものと今の方法・採用中の方法を同じ期間で測って比べる
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

import numpy as np

import hold_dip as P
import hold_long as H
import hold_risk as R

HERE = os.path.dirname(os.path.abspath(__file__))
WEEKLY = (("W1", 13), ("W1", 26), ("W1", 52), ("W2", 0), ("W1+W2", 13), ("W1+W2", 26), ("W1+W2", 52))
DAILY = ("S1", "S2", "S3", "S1+S2+S3")
DEPTHS = ("なし", "3%", "5%", "フィボ38.2%", "エリオット")
ZS = (0.03, 0.05)
BOOSTS = (1, 2)
BAR = 10.48
ADOPTED = (0.05, 60, 200, 5)          # 採用中の方法(押し目B 5%・60日・200日平均・5倍)
OUT_CSV = os.path.join(HERE, "results", "hold_trend_explore.csv")
OUT_SEL = os.path.join(HERE, "results", "hold_trend_selected.json")


def zigzag(c, z):
    """確定した山・谷の一覧。[(極値の位置, 確定した位置, 値)]"""
    peaks, troughs = [], []
    up, ext, ei = True, float(c[0]), 0
    for i in range(1, len(c)):
        x = float(c[i])
        if up:
            if x > ext:
                ext, ei = x, i
            elif x <= ext * (1 - z):
                peaks.append((ei, i, ext))
                up, ext, ei = False, x, i
        else:
            if x < ext:
                ext, ei = x, i
            elif x >= ext * (1 + z):
                troughs.append((ei, i, ext))
                up, ext, ei = True, x, i
    return peaks, troughs


def last_two(lst, n):
    """位置 0..n-1 ごとに、その日までに確定した直近2つ(新しい順)。戻り値: [(直近, 1つ前)]"""
    out, k = [], 0
    a = b = None
    for i in range(n):
        while k < len(lst) and lst[k][1] <= i:
            a, b = lst[k], a
            k += 1
        out.append((a, b))
    return out


_CACHE = {}


def daily_arrays(c, z):
    """日足の判定に使う配列(同じ終値・Z の間で使い回す)"""
    key = ("d", id(c), z)
    if key in _CACHE:
        return _CACHE[key][1]
    n = len(c)
    peaks, troughs = zigzag(c, z)
    lp, lt = last_two(peaks, n), last_two(troughs, n)
    cs = np.r_[0.0, np.cumsum(c)]
    ma = np.full(n, np.nan)
    if n >= 200:
        ma[199:] = (cs[200:] - cs[:-200]) / 200
    s1 = np.zeros(n, bool)
    s2 = np.zeros(n, bool)
    s1x = np.zeros(n, bool)      # S1 の逆(直近の谷の下抜け)
    s2x = np.zeros(n, bool)      # S2 の逆(新しく確定した山が1つ前より低い)
    dep = np.full(n, np.nan)     # (P − L) ÷ P
    ret = np.full(n, np.nan)     # (P − L) ÷ (P − T)
    above_t = np.zeros(n, bool)  # L > T
    tr_ext = [t[0] for t in troughs]
    import bisect
    for i in range(n):
        p1, p0 = lp[i]
        t1, t0 = lt[i]
        if p1 and p0 and p1[2] < p0[2] and c[i] > p1[2]:
            s1[i] = True
        if t1 and t0 and t1[2] > t0[2]:
            s2[i] = True
        if i and t1 and c[i] < t1[2] <= c[i - 1]:
            s1x[i] = True
        if p1 and p0 and p1[1] == i and p1[2] < p0[2]:
            s2x[i] = True
        if p1:
            pk = p0 if (p0 and p0[2] > p1[2]) else p1
            L = float(np.min(c[pk[0]:i + 1]))
            dep[i] = (pk[2] - L) / pk[2]
            j = bisect.bisect_left(tr_ext, pk[0]) - 1
            if j >= 0 and troughs[j][1] <= i and pk[2] > troughs[j][2]:
                T = troughs[j][2]
                ret[i] = (pk[2] - L) / (pk[2] - T)
                above_t[i] = L > T
    s3 = ~np.isnan(ma) & (c > np.nan_to_num(ma, nan=np.inf))
    s3x = np.zeros(n, bool)
    s3x[1:] = (c[1:] < ma[1:]) & (c[:-1] >= ma[:-1])
    win = np.lib.stride_tricks.sliding_window_view(np.r_[np.full(249, np.nan), c], 250)
    hi = np.nanmax(win, axis=1)
    res = {"s1": s1, "s2": s2, "s3": s3, "s1x": s1x, "s2x": s2x, "s3x": s3x, "dep": dep, "ret": ret,
           "above_t": above_t, "floor": c <= hi * 0.9}
    _CACHE[key] = (c, res)
    return res


def weekly_arrays(dates, c, z):
    """週足の判定を日足の位置に写したもの(その日の前の週までに終わった週で判定)"""
    key = ("w", id(c), z)
    if key in _CACHE:
        return _CACHE[key][1]
    wk = [dt.date.fromisoformat(d).isocalendar()[:2] for d in dates]
    wc, wid = [], []
    for i, k in enumerate(wk):
        if not wc or wk[i - 1] != k:
            wc.append(float(c[i]))
        else:
            wc[-1] = float(c[i])
        wid.append(len(wc) - 1)
    wc = np.array(wc)
    m = len(wc)
    cs = np.r_[0.0, np.cumsum(wc)]
    wma = {}
    for M in (13, 26, 52):
        a = np.full(m, np.nan)
        if m >= M:
            a[M - 1:] = (cs[M:] - cs[:-M]) / M
        wma[M] = a
    peaks, troughs = zigzag(wc, z)
    lp, lt = last_two(peaks, m), last_two(troughs, m)
    w2 = np.array([bool(p[0] and p[1] and t[0] and t[1] and p[0][2] > p[1][2] and t[0][2] > t[1][2])
                   for p, t in zip(lp, lt)])
    n = len(c)
    res = {}
    for M in (13, 26, 52):
        w1 = ~np.isnan(wma[M]) & (wc > np.nan_to_num(wma[M], nan=np.inf))
        res[("W1", M)] = np.array([wid[i] > 0 and w1[wid[i] - 1] for i in range(n)])
    res["W2"] = np.array([wid[i] > 0 and w2[wid[i] - 1] for i in range(n)])
    _CACHE[key] = (c, res)
    return res


def signal_array(dates, c, cfg):
    """押し目の間か(日ごと)。cfg = (上位足, M, 日足, 下げの大きさ, Z)"""
    wname, M, dname, depth, z = cfg
    d = daily_arrays(c, z)
    w = weekly_arrays(dates, c, z)
    n = len(c)
    if wname == "W1":
        wok = w[("W1", M)]
    elif wname == "W2":
        wok = w["W2"]
    else:
        wok = w[("W1", M)] & w["W2"]
    used = ("S1", "S2", "S3") if dname == "S1+S2+S3" else (dname,)
    dok = d["s3"].copy()                                   # 200日平均より上の時だけ
    for s in used:
        dok &= d[s.lower()]
    if depth == "なし":
        pok = np.ones(n, bool)
    elif depth in ("3%", "5%"):
        pok = np.nan_to_num(d["dep"], nan=0) >= float(depth[:-1]) / 100
    elif depth == "フィボ38.2%":
        pok = np.nan_to_num(d["ret"], nan=0) >= 0.382
    else:
        r = np.nan_to_num(d["ret"], nan=0)
        pok = (r >= 0.382) & (r <= 0.618) & d["above_t"]
    cond = wok & dok & pok
    ex = np.zeros(n, bool)
    for s in used:
        ex |= d[s.lower() + "x"]
    on = np.zeros(n, bool)
    state = False
    for i in range(n):
        if state and (ex[i] or d["floor"][i]):
            state = False
        elif not state and cond[i] and not (i and cond[i - 1]) and not d["floor"][i]:
            state = True
        on[i] = state
    return on


class Trend:
    """Hold の boost に渡す: その日の終値の後に上乗せの倍率を返す"""

    def __init__(self, data, sym, cfg, k):
        ser = data.s[sym]
        self.on = signal_array(ser.dates, ser.c, cfg)
        self.idx, self.k = ser.idx, k

    def __call__(self, s, d, m):
        return self.k if self.on[self.idx[d]] else 0


def run_cfg(data, elig, start, end, cfg, k):
    name, lev, _ = P.BASE
    tr = Trend(data, R.TARGETS[name][0], cfg, k)
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=P.base_risk(data), gmo=True,
                  boost=tr).run()


def run_adopted(data, elig, start, end):
    name, lev, fl = P.BASE
    sw = P.Swing(data, 1, ADOPTED[0], ADOPTED[1], ADOPTED[2], floor=fl)
    sym = R.TARGETS[name][0]
    for d in data.s[sym].dates:          # 運用と同じく、期間の前の履歴から押し目の判定を動かしておく
        if d >= start:
            break
        sw(sym, d, "US")
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=P.base_risk(data), gmo=True,
                  boost=lambda s, d, m: ADOPTED[3] - lev if sw(s, d, m) else 0).run()


def run_now(data, elig, start, end):
    name, lev, _ = P.BASE
    return H.Hold(data, R.TARGETS[name], lev, R.POLICY, start, end, elig, risk=P.base_risk(data), gmo=True).run()


def grid():
    for wname, M in WEEKLY:
        for dname in DAILY:
            for depth in DEPTHS:
                for z in ZS:
                    for k in BOOSTS:
                        yield {"上位足": wname + (f"({M}週)" if M else ""), "W": wname, "M": M, "日足": dname,
                               "下げ": depth, "Z": z, "上乗せ": k}


def cfg_of(g):
    return (g["W"], int(g["M"]), g["日足"], g["下げ"], float(g["Z"]))


def label(r):
    if r.get("形"):
        return r["形"]
    return (f"{r['上位足']:<12} {r['日足']:<8} 下げ{r['下げ']:<6} Z{int(round(float(r['Z']) * 100))}% "
            f"押し目で{3 + int(r['上乗せ'])}倍")


def show(rows):
    for r in rows:
        y = "  違反 " + r["違反"] if r["違反"] else f"年率{r['年率%']:7.2f}%"
        print(f"{label(r)} {y}  最大下落{r['最大下落%']:6.1f}%  倍率上げ{r['倍率を上げた']}回")


def pick(rows):
    ok = [r for r in rows if not r["違反"] and r["年率%"] == r["年率%"] and r["年率%"] > BAR]
    return max(ok, key=lambda r: r["年率%"]) if ok else None


def cmd_explore(a):
    start, end, data, elig = P.setup(a.db, "explore")
    rows = [{**g, **run_cfg(data, elig, start, end, cfg_of(g), g["上乗せ"])} for g in grid()]
    ok = sorted([r for r in rows if not r["違反"]], key=lambda r: -r["年率%"])
    print(f"測った数 {len(rows)} / 違反なし {len(ok)}。違反なしの上位15:")
    show(ok[:15])
    for key, vals in (("上位足", sorted({r["上位足"] for r in rows})), ("日足", DAILY), ("下げ", DEPTHS)):
        print(f"\n{key}ごとの最良(違反なし):")
        for v in vals:
            b = [r for r in ok if r[key] == v]
            print(f"  {v:<12} " + (f"年率{b[0]['年率%']:6.2f}%  {label(b[0])}" if b else "なし"))
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    best = pick(rows)
    sel = {k: best[k] for k in ("上位足", "W", "M", "日足", "下げ", "Z", "上乗せ", "年率%", "最大下落%")} if best else None
    with open(OUT_SEL, "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)
    print(f"\n選んだもの(違反なし・年率が最も高く{BAR}%超): " + (label(best) + f" 年率{best['年率%']:.2f}%" if best else "なし"))
    return 0


def check_rows(db, period, sel):
    start, end, data, elig = P.setup(db, period)
    rows = [{"形": "今の方法(3倍)", **run_now(data, elig, start, end)},
            {"形": "採用中(押し目B 5%・60日)", **run_adopted(data, elig, start, end)}]
    if sel:
        rows.append({**sel, **run_cfg(data, elig, start, end, cfg_of(sel), int(sel["上乗せ"]))})
    return rows


def cmd_check(a, period):
    sel = json.load(open(OUT_SEL, encoding="utf-8")) if os.path.exists(OUT_SEL) else None
    if not sel:
        print("探索期間で選ばれたものがありません(採用しない)")
        return 1
    print({"confirm": "確認期間", "final": "最終テスト(2026年)", "pre": "1991〜1999年(追加の確認)"}[period] +
          "で、選んだものと今の方法・採用中の方法を測ります(全てGMOの扱い)")
    rows = check_rows(a.db, period, sel)
    show(rows)
    for r in rows:
        print(f"  {label(r).strip()}: 最終資産 {r['最終資産']:,.0f}円(20万円から)")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["explore", "confirm", "final", "pre"])
    p.add_argument("--db", default=P.DB_PATH)
    a = p.parse_args()
    if a.cmd == "explore":
        return cmd_explore(a)
    return cmd_check(a, a.cmd)


if __name__ == "__main__":
    sys.exit(main())
