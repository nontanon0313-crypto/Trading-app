#!/usr/bin/env python3
"""何度も止まった水平線・斜めの線では、次も止まりやすいか。抜けたら勢いがつくか。

  python levels.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python levels.py run --old     # 2003〜2011年と2012〜2020年

定義(ご確認いただいた内容。結果を見る前に固定):
  - 節目: ジグザグ(38.2%、breakout.pyと同じ)で確定した高値・安値。確定した足の時点で分かったものとして扱う。
  - 幅z: 前の足までの14本の平均値幅(ATR)の0.25倍。
  - 水平線: 節目の値。触れた回数=見る範囲の中で、その値から幅z以内にある節目(高値・安値どちらも)の数。
      見る範囲(線の古さ): 直近500本 / 直近2000本 / 期間の始めから全て、の3通り。
  - 斜めの線: 直近に確定した節目の安値と、それより前の同じ種類の節目(直近20個以内 / 100個以内の2通り)を結んだ線。
      結んだ2点の間で終値が線を割って(高値の線は上抜けて)いないものだけ。触れた回数=2点の間で線から幅z以内にある同じ種類の節目の数(2以上)。
      最も多く触れた線を使い、同じなら新しい(前の点が新しい)線。次の節目が確定するか、終値で抜けるまで使う。
  - 近づいた足: 前の足の終値が線から幅zより外にあり、その足の値幅が線の幅zの内側に入った足。1つの足で複数の水平線に入ったら、
      触れた回数が最も多い線を使う。上から近づいたら支え、下から近づいたら抵抗として数える(合算)。
  - 止まった: 終値で線を抜ける前に、線から反対側にATRの1倍離れた。抜けた: 終値で線を抜けた。100本以内に決まらなければ数えない。
    同じ足で両方なら抜けたとする。
  - 比べる相手(入れ替え): 各月の中で1時間足の順番をランダムに入れ替えた値動き(足ごとの窓・値幅・スプレッドはそのまま、
      線の記憶だけを消したもの)で、同じ集計をした値。止まった割合の差は二項の差のz値。
      (当初の「触れた回数0の水平線・平行に動かした斜めの線」は、ランダムな値動きでも止まった割合が10〜15ポイントずれたため使わない)
  - 抜けた後の勢い: 抜けた足の次の足で約定し、抜けた向きに1・3・6・12・24本後までの変化(bps)から、売買禁止でない全ての足の平均を
    引いた超過分(コスト引く前)。同じ区分で前に数えたものからh本以内のものは数えない。入れ替えた値動きの値も並べる。
  - 足: 1時間足・4時間足・日足。6組を合算。
出力: 画面への要約。
"""
import argparse
import math
import sqlite3
import sys
import time

import numpy as np

import entry_exit as EE
import patterns as P
import research as R
import sweep as S
import trades as TR

TFS = ((60, "1時間足"), (240, "4時間足"), (1440, "日足"))
HS = (1, 3, 6, 12, 24)
H_LB = ((500, "500本"), (2000, "2000本"), (10 ** 9, "全て"))
D_K = ((20, "20個"), (100, "100個"))
H_BINS = ((1, 1, "1回"), (2, 2, "2回"), (3, 3, "3回"), (4, 10 ** 9, "4回以上"))
D_BINS = ((2, 2, "2回"), (3, 3, "3回"), (4, 4, "4回"), (5, 10 ** 9, "5回以上"))
MAXW = 100


def bin_of(v, bins):
    for lo, hi, lab in bins:
        if lo <= v <= hi:
            return lab
    return None


def outcome(i, side, lvfn, h, l, c, atr):
    """side=+1: 上から近づいた(支え)、-1: 下から(抵抗)。戻り値: ("止まった"|"抜けた", 抜けた足) / None"""
    n = len(c)
    a = atr[i - 1]
    for k in range(i, min(n, i + MAXW)):
        lv = lvfn(k)
        if (side == 1 and c[k] < lv) or (side == -1 and c[k] > lv):
            return "抜けた", k
        if (side == 1 and h[k] >= lv + a) or (side == -1 and l[k] <= lv - a):
            return "止まった", k
    return None


def horizontal_events(h, l, c, atr, piv_e, piv_c, piv_v, rng):
    """[(見る範囲, 触れた回数, 側, 足, 結果, 抜けた足)]"""
    n = len(c)
    out = []
    order = np.argsort(piv_c, kind="stable")
    pe, pc, pv = piv_e[order], piv_c[order], piv_v[order]
    for i in range(1, n):
        a = atr[i - 1]
        if not np.isfinite(a) or a <= 0:
            continue
        z = 0.25 * a
        m = np.searchsorted(pc, i, side="left")          # 足iより前に確定した節目
        if m == 0:
            continue
        for lb, lab in H_LB:
            sel = pe[:m] >= i - lb
            vv = pv[:m][sel]
            if len(vv) == 0:
                continue
            inside = (vv >= l[i] - z) & (vv <= h[i] + z) & (np.abs(c[i - 1] - vv) > z)
            cand = vv[inside]
            for side in (1, -1):
                cs = cand[(c[i - 1] > cand + z)] if side == 1 else cand[(c[i - 1] < cand - z)]
                if len(cs) == 0:
                    continue
                cnt = np.array([(np.abs(vv - x) <= z).sum() for x in cs])
                lv = float(cs[np.argmax(cnt)])
                r = outcome(i, side, lambda k, lv=lv: lv, h, l, c, atr)
                if r:
                    out.append((lab, int(cnt.max()), side, i, r[0], r[1]))
    return out


def diagonal_events(h, l, c, atr, pivs, rng):
    """[(前の点の範囲, 触れた回数, 側, 足, 結果, 抜けた足)]。pivs: [(種類, 足, 確定した足, 値)] 種類 -1=安値(支え) 1=高値(抵抗)"""
    n = len(c)
    out = []
    lines = {}     # (種類, K) -> 線のリスト [(確定した足, 前の足, 前の値, 傾き, 回数, 使う最後の足)]
    for typ in (-1, 1):
        ps = [p for p in pivs if p[0] == typ]
        for k_new in range(1, len(ps)):
            _, e2, cf, v2 = ps[k_new]
            nxt = ps[k_new + 1][2] if k_new + 1 < len(ps) else n
            best = {K: None for K, _ in D_K}
            for k_old in range(k_new - 1, max(-1, k_new - 1 - D_K[-1][0]), -1):
                _, e1, _, v1 = ps[k_old]
                if e2 <= e1:
                    continue
                sl = (v2 - v1) / (e2 - e1)
                seg = c[e1:e2 + 1] - (v1 + sl * (np.arange(e1, e2 + 1) - e1))
                if (typ == -1 and seg.min() < 0) or (typ == 1 and seg.max() > 0):
                    continue
                inner = ps[k_old:k_new + 1]
                ee = np.array([p[1] for p in inner])
                vv = np.array([p[3] for p in inner])
                lvv = v1 + sl * (ee - e1)
                cnt = int((np.abs(vv - lvv) <= 0.25 * atr[np.maximum(ee - 1, 0)]).sum())
                for K, _ in D_K:
                    if k_new - k_old <= K and (best[K] is None or cnt > best[K][4]):
                        best[K] = (cf, e1, v1, sl, cnt, nxt)
            for K, _ in D_K:
                if best[K] is not None and best[K][4] >= 2:
                    cf_, e1, v1, sl, cnt, nx_ = best[K]
                    a = atr[max(e2 - 1, 0)]
                    lines.setdefault((typ, K), []).append(best[K])
    for key, ls in lines.items():
        typ, K = key[0], key[1]
        side = 1 if typ == -1 else -1
        lab = dict(D_K)[K]
        for cf, e1, v1, sl, cnt, end in ls:
            lv = lambda k, v1=v1, sl=sl, e1=e1: v1 + sl * (k - e1)
            for i in range(cf + 1, min(end, n)):
                a = atr[i - 1]
                if not np.isfinite(a) or a <= 0:
                    continue
                z = 0.25 * a
                if (side == 1 and c[i - 1] < lv(i - 1)) or (side == -1 and c[i - 1] > lv(i - 1)):
                    break                                       # 抜けた線は使わない
                outside = (c[i - 1] > lv(i - 1) + z) if side == 1 else (c[i - 1] < lv(i - 1) - z)
                enter = (l[i] <= lv(i) + z) if side == 1 else (h[i] >= lv(i) - z)
                if outside and enter:
                    r = outcome(i, side, lv, h, l, c, atr)
                    if r:
                        out.append((lab, cnt, side, i, r[0], r[1]))
    return out


def shuffle_m(m, rng):
    """各月の中で1時間足の順番を入れ替えた値動き(線の記憶を消したもの)。足ごとの、前の終値からの窓・始値からの高値・安値・終値の比と、
    スプレッドをそのまま並べ替えて、価格をつなぎ直す。時刻は元のまま。"""
    n = len(m["ts"])
    prev = np.r_[m["bo"][0], m["bc"][:-1]]
    comp = np.c_[m["bo"] / prev, m["bh"] / m["bo"], m["bl"] / m["bo"], m["bc"] / m["bo"],
                 m["ao"] - m["bo"], m["ah"] - m["bh"], m["al"] - m["bl"], m["ac"] - m["bc"]]
    mon = (m["ts"] // 86400).astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)
    idx = np.arange(n)
    for mm in np.unique(mon):
        k = np.flatnonzero(mon == mm)
        idx[k] = rng.permutation(k)
    comp = comp[idx]
    out = {"ts": m["ts"].copy()}
    bo = np.empty(n)
    bc = np.empty(n)
    last = m["bo"][0]
    for i in range(n):
        bo[i] = last * comp[i, 0]
        bc[i] = bo[i] * comp[i, 3]
        last = bc[i]
    out["bo"], out["bc"] = bo, bc
    out["bh"], out["bl"] = bo * comp[:, 1], bo * comp[:, 2]
    out["ao"], out["ah"], out["al"], out["ac"] = bo + comp[:, 4], out["bh"] + comp[:, 5], out["bl"] + comp[:, 6], bc + comp[:, 7]
    return out


def collect(m, sym, evh, res, acc, rng):
    bars = {tf: R.resample(m, tf) for tf in (60, 240, 1440)}
    for tf, _ in TFS:
        b = bars[tf]
        h, l, c = b["bh"], b["bl"], b["bc"]
        n = len(c)
        atr = P.atr_sma(h, l, c)
        pv = S.pivots(h, l)
        pivs = [(d, e, cf, (h[e] if d == 1 else l[e])) for d, e, cf in pv]   # d=1(上昇の波が確定)=高値=種類1、-1=安値
        pe = np.array([p[1] for p in pivs], dtype=np.int64)
        pc = np.array([p[2] for p in pivs], dtype=np.int64)
        pvv = np.array([p[3] for p in pivs], dtype=float)
        tm = TR.exec_view(b, tf, bars, evh)
        ban, mid = tm["ban"], tm["mid"]
        fb = {}
        for hh in HS:
            f = np.full(n, np.nan)
            f[:n - hh] = (mid[hh:] - mid[:-hh]) / mid[:-hh] * 1e4
            ok = np.flatnonzero(~ban[:n - hh])
            fb[hh] = (f, float(np.nanmean(f[ok])) if len(ok) else 0.0)
        for kind, evs, bins in (("水平線", horizontal_events(h, l, c, atr, pe, pc, pvv, rng), H_BINS),
                                ("斜めの線", diagonal_events(h, l, c, atr, pivs, rng), D_BINS)):
            brk = {}
            for lab, cnt, side, i, res_, k in evs:
                bl = bin_of(cnt, bins)
                if bl is None:
                    continue
                r = res.setdefault((tf, kind, lab, bl), [0, 0])
                r[0 if res_ == "止まった" else 1] += 1
                if res_ == "抜けた":
                    brk.setdefault((lab, bl, -side), []).append(k + 1)
            for (lab, bl, d), es in brk.items():
                es = np.array(es, dtype=np.int64)
                for hh in HS:
                    f, base = fb[hh]
                    ee = np.unique(es[es < n - hh])
                    ee = ee[~ban[ee]]
                    ee = EE.thin(ee, hh)
                    if len(ee):
                        x = d * (f[ee] - base)
                        acc.add((tf, kind, lab, bl, hh), x[np.isfinite(x)])


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    out = {}
    for per, (t0, t1) in TR.PERIODS:
        res, acc, res0, acc0 = {}, EE.Acc(), {}, EE.Acc()
        rng = np.random.default_rng(5)
        for sym in TR.SYMS:
            ts = time.time()
            try:
                m = R.load_1m(con, sym, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            collect(m, sym, evh, res, acc, rng)
            collect(shuffle_m(m, rng), sym, evh, res0, acc0, rng)
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
        out[per] = (res, acc, res0, acc0)
    pers = [p for p, _ in TR.PERIODS]
    print("\n【線に近づいた後に止まった割合】止まった/(止まった+抜けた)。実際 / 入れ替え(線の記憶を消した値動き) / 差のz値。探索 | 確認")
    for tf, name in TFS:
        print(f"\n■ {name}")
        for kind, lbs, bins in (("水平線", H_LB, H_BINS), ("斜めの線", D_K, D_BINS)):
            for _, lab in lbs:
                print(f"  {kind} {'見る範囲' if kind == '水平線' else '前の点'} {lab}:")
                for _, _, bl in bins:
                    cells = []
                    for p in pers:
                        r = out[p][0].get((tf, kind, lab, bl))
                        r0 = out[p][2].get((tf, kind, lab, bl))
                        if not r or not r0 or sum(r) < 10 or sum(r0) < 10:
                            cells.append("-")
                            continue
                        n1, n0 = sum(r), sum(r0)
                        p1, p0 = r[0] / n1, r0[0] / n0
                        pp = (r[0] + r0[0]) / (n1 + n0)
                        se = math.sqrt(pp * (1 - pp) * (1 / n1 + 1 / n0))
                        zs = (p1 - p0) / se if se > 0 else 0.0
                        cells.append(f"{n1}件 {p1 * 100:.1f}% / {n0}件 {p0 * 100:.1f}% / z{zs:+.1f}")
                    print(f"    {bl}: {cells[0]} | {cells[1]}")
    print("\n【抜けた後、抜けた向きへの超過の値動き】(コスト引く前) 各h本後: 実際 探索|確認 (入れ替え 探索|確認)")
    for tf, name in TFS:
        print(f"\n■ {name}")
        for kind, lbs, bins in (("水平線", H_LB, H_BINS), ("斜めの線", D_K, D_BINS)):
            for _, lab in lbs:
                print(f"  {kind} {'見る範囲' if kind == '水平線' else '前の点'} {lab}:")
                for _, _, bl in bins:
                    cells = []
                    for hh in HS:
                        c2, c0 = [], []
                        for p in pers:
                            s1 = out[p][1].stats((tf, kind, lab, bl, hh))
                            s0 = out[p][3].stats((tf, kind, lab, bl, hh))
                            c2.append(f"{s1[1]:+.1f}(t{s1[3]:.1f})" if s1 else "-")
                            c0.append(f"{s0[1]:+.1f}" if s0 else "-")
                        cells.append(f"{hh}本 {c2[0]}|{c2[1]} ({c0[0]}|{c0[1]})")
                    print(f"    {bl}: " + " / ".join(cells))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
