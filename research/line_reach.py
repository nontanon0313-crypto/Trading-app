#!/usr/bin/env python3
"""ラインを抜けた後に、どこまで伸びて、どこまで戻るか(2026-12-17に定義を確認)。線と抜けは breaks.py と同じ。

  python line_reach.py run

線: 月足・週足・日足・4時間足の山・谷から、斜めの線と水平の線(lines.py と同じ)。高値の線の上抜け(買いの向き)、
  安値の線の下抜け(売りの向き)。1本の線につき最初の1回。
基準の値:
  抜けた瞬間: 線+1pt(1時間足の始値で既に越えていれば始値)。その1時間足の中は前後が分からないため、次の1時間足から測る。
  抜けた足の終値: 線を引いた足の終値が線を越えた足の終値。その次の1時間足から測る。
測る期間: 基準の時刻を含む線を引いた足から、5本・10本・20本・200本先の足の終わりまで(データの終わりを越える場合は、その期間は数えない)。
測るもの(1時間足の中値の高値・安値):
  最大の伸び: 抜けた向きに最も動いた幅。最大の逆行: 反対に最も動いた幅(正の値)。
  単位は、線を引いた足の平均の値幅(抜けた時点までの14本)= W と、価格の%。
  先に届いた向き: 抜けた向きに k×W(k=1,2,3)動くのと、反対に k×W 動くのと、どちらが先か(同じ1時間足なら反対が先とする)。
    どちらにも届かなければ「届かず」。
比べる相手: breaks.py と同じ偽の線(線を使い始めてから5〜10本後に、同じ傾き・同じ距離)。4回。
  差の t 値: 平均の差 ÷ 標準誤差(割合は、割合の差 ÷ 標準誤差)。±2 以上で★。
期間: 抜けた時刻で 2003〜2013年 / 2014〜2025年。
出力: logs/line_reach.csv(全て)と画面の要約。
"""
import argparse
import csv
import os
import sqlite3
import sys
import time

import numpy as np

import breaks as BK
import lines as X
import research as R
import trades as TR

HORS = (5, 10, 20, 200)
KS = (1, 2, 3)
ENTRIES = ("抜けた瞬間", "抜けた足の終値")
NF = BK.NF


def break_points(M, LT, ln, d):
    """[(入り方, 基準の値, 測り始める1時間足, 基準の時刻)]"""
    H, pt = M["H"], M["pt"]
    LB = M["B"][LT]
    a, b = ln[0], ln[1]
    out = []
    i0 = int(np.searchsorted(H["t0"], a, side="left"))
    i1 = int(np.searchsorted(H["t0"], b, side="left"))
    if i0 >= 1 and i1 > i0:
        def cond(a_, b_):
            lv = X.line_val(ln, H["te"][a_:b_])
            lvp = X.line_val(ln, H["te"][a_ - 1:b_ - 1])
            if d == 1:
                return (H["c"][a_ - 1:b_ - 1] < lvp) & (H["h"][a_:b_] >= lv + pt)
            return (H["c"][a_ - 1:b_ - 1] > lvp) & (H["l"][a_:b_] <= lv - pt)
        ib = BK.first_idx(cond, i0, i1)
        if ib is not None:
            lvl = X.line_val(ln, H["te"][ib]) + d * pt
            pe = max(H["o"][ib], lvl) if d == 1 else min(H["o"][ib], lvl)
            out.append(("抜けた瞬間", float(pe), ib + 1, int(H["t0"][ib])))
    k0 = int(np.searchsorted(LB["t0"], a, side="left"))
    k1 = int(np.searchsorted(LB["t0"], b, side="left"))
    if k0 >= 1 and k1 > k0:
        def condc(a_, b_):
            lv = X.line_val(ln, LB["te"][a_:b_])
            lvp = X.line_val(ln, LB["te"][a_ - 1:b_ - 1])
            return (d * (LB["c"][a_ - 1:b_ - 1] - lvp) < 0) & (d * (LB["c"][a_:b_] - lv) > 0)
        kb = BK.first_idx(condc, k0, k1, step=16)
        if kb is not None:
            out.append(("抜けた足の終値", float(LB["c"][kb]), int(LB["he"][kb]), int(LB["te"][kb])))
    return out


def measure(M, LT, ln, d, rng_avg):
    """{入り方: (時刻, W, 価格, {本数: (伸び, 逆行, {k: 先(1=抜けた向き,-1=反対,0=届かず)})})}"""
    H = M["H"]
    LB = M["B"][LT]
    n = len(H["t0"])
    out = {}
    W = X.width_at(LB, rng_avg, int(ln[0]), ln, None)
    if W is None or not W > 0:
        return out
    for en, pe, i_s, t_ref in break_points(M, LT, ln, d):
        if i_s >= n:
            continue
        kr = int(np.searchsorted(LB["he"], i_s - 1, side="right"))     # 基準の時刻を含む線の足
        res = {}
        kmax = kr + max(HORS)
        i_end_max = int(LB["he"][min(kmax, len(LB["he"]) - 1)])
        hh = H["h"][i_s:i_end_max]
        ll = H["l"][i_s:i_end_max]
        fav = (hh - pe) if d == 1 else (pe - ll)
        adv = (pe - ll) if d == 1 else (hh - pe)
        cf = np.maximum.accumulate(fav) if len(fav) else fav
        ca = np.maximum.accumulate(adv) if len(adv) else adv
        for N in HORS:
            k_end = kr + N
            if k_end >= len(LB["he"]):
                continue
            ie = int(LB["he"][k_end])
            if ie > n or ie <= i_s:
                continue
            m = ie - i_s
            mf = max(float(cf[m - 1]), 0.0)
            ma = max(float(ca[m - 1]), 0.0)
            first = {}
            for k in KS:
                hf = np.flatnonzero(fav[:m] >= k * W)
                ha = np.flatnonzero(adv[:m] >= k * W)
                jf = hf[0] if len(hf) else m
                ja = ha[0] if len(ha) else m
                first[k] = 0 if jf == m and ja == m else (1 if jf < ja else -1)
            res[N] = (mf, ma, first)
        out[en] = (t_ref, W, pe, res)
    return out


def symbol_reach(M, nf=NF, rng=None):
    """{(線の足, 種類, 入り方, 本数): [実際の記録のリスト, 偽の線1, ...]} 記録 = (時刻, 伸び/W, 逆行/W, 伸び%, 逆行%, (先1,先2,先3))"""
    res = {}
    for LT in BK.LINE_TFS:
        LB = M["B"][LT]
        rng_avg = M["rng"][LT]
        for kind in X.KINDS:
            for ln, d in BK.line_dirs(LB, kind):
                lns = [ln] + [BK.fake_line(LB, ln, rng) for _ in range(nf)]
                for r, l2 in enumerate(lns):
                    if l2 is None:
                        continue
                    for en, (t, W, pe, rr) in measure(M, LT, l2, d, rng_avg).items():
                        for N, (mf, ma, first) in rr.items():
                            rec = (t, mf / W, ma / W, mf / pe * 100, ma / pe * 100, tuple(first[k] for k in KS))
                            res.setdefault((LT, kind, en, N), [[] for _ in range(nf + 1)])[r].append(rec)
    return res


def tdiff(a, b):
    if len(a) < 2 or len(b) < 2:
        return 0.0
    se = np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    return float((a.mean() - b.mean()) / se) if se > 0 else 0.0


def evaluate(allres, nf):
    rows = []
    keys = sorted({k for res in allres.values() for k in res}, key=lambda k: (BK.LINE_TFS.index(k[0]), k[1], k[2], k[3]))
    for key in keys:
        for pname, p0, p1 in X.PERS:
            real, fake = [], []
            for res in allres.values():
                v = res.get(key)
                if not v:
                    continue
                real += [x for x in v[0] if p0 <= x[0] < p1]
                for r in range(1, nf + 1):
                    fake += [x for x in v[r] if p0 <= x[0] < p1]
            if len(real) < 2 or len(fake) < 2:
                continue
            ra, fa = np.array([x[1:5] for x in real]), np.array([x[1:5] for x in fake])
            rf, ff = np.array([x[5] for x in real]), np.array([x[5] for x in fake])
            row = {"線の足": key[0], "種類": key[1], "入り方": key[2], "本数": key[3], "期間": pname,
                   "回数": len(real), "偽の線の回数": len(fake)}
            for j, nm in enumerate(("伸びW", "逆行W", "伸び%", "逆行%")):
                row[f"{nm}平均"] = round(float(ra[:, j].mean()), 3)
                row[f"{nm}中央値"] = round(float(np.median(ra[:, j])), 3)
                row[f"偽の線の{nm}平均"] = round(float(fa[:, j].mean()), 3)
                row[f"{nm}差t"] = round(tdiff(ra[:, j], fa[:, j]), 2)
            row["伸び−逆行W平均"] = round(float((ra[:, 0] - ra[:, 1]).mean()), 3)
            row["偽の線の伸び−逆行W平均"] = round(float((fa[:, 0] - fa[:, 1]).mean()), 3)
            row["伸び−逆行W差t"] = round(tdiff(ra[:, 0] - ra[:, 1], fa[:, 0] - fa[:, 1]), 2)
            for j, k in enumerate(KS):
                pr = (rf[:, j] == 1).astype(float)
                pf = (ff[:, j] == 1).astype(float)
                qr = (rf[:, j] == -1).astype(float)
                qf = (ff[:, j] == -1).astype(float)
                row[f"{k}W先に伸び%"] = round(pr.mean() * 100, 1)
                row[f"{k}W先に逆行%"] = round(qr.mean() * 100, 1)
                row[f"偽の線の{k}W先に伸び%"] = round(pf.mean() * 100, 1)
                row[f"偽の線の{k}W先に逆行%"] = round(qf.mean() * 100, 1)
                row[f"{k}W(伸び−逆行)差t"] = round(tdiff(pr - qr, pf - qf), 2)
            rows.append(row)
    return rows


def print_summary(rows):
    print("\n要約(水平・斜めを合わせず、線の種類ごと)。W=線を引いた足の平均の値幅。( )は偽の線。差tが±2以上で★")
    for r in rows:
        if r["回数"] < 30:
            continue
        st = lambda t: " ★" if abs(t) >= 2 else ""
        print(f"  {r['線の足']}・{r['種類']}・{r['入り方']}・{r['本数']}本 {r['期間']} {r['回数']}回:"
              f" 伸び {r['伸びW平均']:.2f}W({r['偽の線の伸びW平均']:.2f}) [{r['伸び%平均']:.2f}%]"
              f" 逆行 {r['逆行W平均']:.2f}W({r['偽の線の逆行W平均']:.2f}) [{r['逆行%平均']:.2f}%]"
              f" 伸び−逆行 {r['伸び−逆行W平均']:+.2f}W({r['偽の線の伸び−逆行W平均']:+.2f}) t{r['伸び−逆行W差t']:+.1f}{st(r['伸び−逆行W差t'])}"
              + "".join(f" | {k}W先 伸び{r[f'{k}W先に伸び%']:.0f}%・逆行{r[f'{k}W先に逆行%']:.0f}%"
                        f"({r[f'偽の線の{k}W先に伸び%']:.0f}%・{r[f'偽の線の{k}W先に逆行%']:.0f}%){st(r[f'{k}W(伸び−逆行)差t'])}"
                        for k in KS), flush=True)
    cnt = [r for r in rows if r["回数"] >= 30]
    tt = [r["伸び−逆行W差t"] for r in cnt]
    print(f"\n伸び−逆行の差tが ±2 以上: {sum(t >= 2 for t in tt)}通り(+)・{sum(t <= -2 for t in tt)}通り(−) / {len(tt)}通り")


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    t_s = time.time()
    allres = {}
    for si, sym in enumerate(TR.SYMS):
        try:
            H = X.load_hourly(con, sym)
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        M = BK.prepare(H, sym)
        allres[sym] = symbol_reach(M, NF, np.random.default_rng(91 + si))
        print(f"  {sym}: 完了({time.time() - t_s:.0f}秒)", flush=True)
    rows = evaluate(allres, NF)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"全て: {a.out}")
    print_summary(rows)
    print(f"\n({time.time() - t_s:.0f}秒)")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run")
    r.add_argument("--out", default="logs/line_reach.csv")
    a = ap.parse_args()
    return cmd_run(a)


if __name__ == "__main__":
    sys.exit(main())
