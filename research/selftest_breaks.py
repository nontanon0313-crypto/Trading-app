#!/usr/bin/env python3
"""breaks.py の自己テスト(模擬データ)。

  python selftest_breaks.py

確かめること:
  1. トレンド(調整・伸び・守る安値割れの転換・全戻し・全戻しの後の転換)が手で作った値動きで正しい
  2. 売買(入り方4つ・損切り4つ・決済3つ)が、1本ずつ数える別の書き方と全て一致
  3. ランダムウォーク(線に意味がない価格)では、偽の線との差の t 値が ±2 を超える割合が多すぎない
  4. 模擬DBで最後まで動く
"""
import contextlib
import io
import os
import sys
import tempfile

import numpy as np

import breaks as BK
import lines as X
import research as R
import selftest_lines as SL
import selftest_sides as SS


def mk(rows):
    a = np.array(rows, dtype=float)
    return {"o": a[:, 0], "h": a[:, 1], "l": a[:, 2], "c": a[:, 3]}


def ref_line(M, LT, ln, d, rng_avg):
    """1本ずつ数える別の書き方"""
    H, pt = M["H"], M["pt"]
    LB, LoB = M["B"][LT], M["B"][BK.LOWER[LT]]
    n = len(H["t0"])
    lv = lambda t: float(X.line_val(ln, t))
    out = {}
    a, b = ln[0], ln[1]
    i0 = next((i for i in range(n) if H["t0"][i] >= a), n)
    i1 = next((i for i in range(n) if H["t0"][i] >= b), n)
    if i0 < 1 or i1 <= i0:
        return out
    W = X.width_at(LB, rng_avg, int(a), ln, None)
    if W is None:
        return out
    ib = None
    for i in range(i0, i1):
        if d * (H["c"][i - 1] - lv(H["te"][i - 1])) < 0 and (
                (d == 1 and H["h"][i] >= lv(H["te"][i]) + pt) or (d == -1 and H["l"][i] <= lv(H["te"][i]) - pt)):
            ib = i
            break
    nb = len(LB["c"])
    k0 = next((k for k in range(nb) if LB["t0"][k] >= a), nb)
    k1 = next((k for k in range(nb) if LB["t0"][k] >= b), nb)
    kb = None
    if k0 >= 1:
        for k in range(k0, k1):
            if d * (LB["c"][k - 1] - lv(LB["te"][k - 1])) < 0 and d * (LB["c"][k] - lv(LB["te"][k])) > 0:
                kb = k
                break
    if ib is None and kb is None:
        return out

    def stop_inst(buf, start, eh):
        if eh is not None and d * (H["c"][eh] - (lv(H["te"][eh]) - d * buf)) < 0:
            return eh, lv(H["te"][eh]) - d * buf - d * pt
        for i in range(start, n):
            s = lv(H["te"][i]) - d * buf - d * pt
            if (d == 1 and H["l"][i] <= s) or (d == -1 and H["h"][i] >= s):
                return i, (min(H["o"][i], s) if d == 1 else max(H["o"][i], s))
        return None, None

    def stop_close(buf, kf):
        for k in range(kf, nb):
            if d * (LB["c"][k] - (lv(LB["te"][k]) - d * buf)) < 0:
                return int(LB["he"][k]), float(LB["c"][k])
        return None, None

    def bar_of(B_, i):
        return next(k for k in range(len(B_["he"])) if B_["he"][k] > i)

    def wave(i_s):
        m0 = bar_of(LoB, ib)
        hh = [H["h"][i] for i in range(ib, LoB["he"][m0])]
        ll = [H["l"][i] for i in range(ib, LoB["he"][m0])]
        E = max(hh) if d == 1 else -min(ll)
        S = min(ll) if d == 1 else -max(hh)
        adj = False
        for m in range(m0 + 1, len(LoB["h"])):
            if i_s is not None and LoB["hs"][m] >= i_s:
                return None, None
            F = LoB["h"][m] if d == 1 else -LoB["l"][m]
            A = LoB["l"][m] if d == 1 else -LoB["h"][m]
            if adj and F >= E + pt:
                lvl = d * (E + pt)
                for i in range(LoB["hs"][m], LoB["he"][m]):
                    if (d == 1 and H["h"][i] >= lvl) or (d == -1 and H["l"][i] <= lvl):
                        break
                if i_s is not None and i >= i_s:
                    return None, None
                return i, (max(H["o"][i], lvl) if d == 1 else min(H["o"][i], lvl))
            if not adj and A <= E - BK.RATIO * (E - S):
                adj = True
            E = max(E, F)
            S = min(S, A)
        return None, None

    def ev_list(tf, nd):
        hs, ps = M["EV"][tf][nd]
        return list(zip(hs.tolist(), ps.tolist()))

    def exit_(ie, i_s, p_s, ex):
        if ex == "追いかけ":
            D = M["B"]["日足"]
            k0_ = bar_of(D, ie) if ie < D["he"][-1] else len(D["c"])
            if k0_ >= len(D["c"]) or not M["atr"][k0_] > 0:
                ix, px = n - 1, H["c"][n - 1]
            else:
                best = None
                ix = None
                for k in range(k0_, min(k0_ + BK.CHASE_DAYS, len(D["c"]))):
                    cc = D["c"][k]
                    best = cc if best is None else (max(best, cc) if d == 1 else min(best, cc))
                    kk = k
                    if d * (best - cc) >= BK.CHASE_ATR * M["atr"][k0_]:
                        break
                ix, px = int(min(D["he"][kk], n - 1)), float(D["c"][kk])
        else:
            tf = LT if ex == "線の足のトレンド転換" else BK.LOWER[LT]
            ix, px = next(((i, p) for i, p in ev_list(tf, -d) if i > ie), (n - 1, H["c"][n - 1]))
        if i_s is not None and i_s <= ix:
            return i_s, p_s
        return ix, px

    def trend_at(i):
        last, dd = -1, 0
        for nd in (1, -1):
            for h_, _ in ev_list(LT, nd):
                if h_ < i and h_ > last:
                    last, dd = h_, nd
        return dd

    for sb, bf in BK.STOPS:
        buf = bf * W
        ent = {}
        if ib is not None:
            if sb == "瞬間":
                i_s, p_s = stop_inst(buf, ib + 1, ib)
            else:
                i_s, p_s = stop_close(buf, bar_of(LB, ib))
            l0 = lv(H["te"][ib]) + d * pt
            ent["抜けた瞬間"] = (ib, max(H["o"][ib], l0) if d == 1 else min(H["o"][ib], l0), i_s, p_s)
            i3, p3 = wave(i_s)
            if i3 is not None:
                ent["下の足の調整後のブレイク"] = (i3, p3, i_s, p_s)
                if trend_at(i3) == d:
                    ent["線の足のトレンド"] = (i3, p3, i_s, p_s)
                else:
                    e4 = next(((i, p) for i, p in ev_list(LT, d) if i >= i3), None)
                    if e4 and (i_s is None or e4[0] < i_s):
                        ent["線の足のトレンド"] = (e4[0], e4[1], i_s, p_s)
        if kb is not None and LB["he"][kb] < n:
            ie = int(LB["he"][kb])
            i_s, p_s = stop_inst(buf, ie, None) if sb == "瞬間" else stop_close(buf, kb + 1)
            ent["抜けた足の終値"] = (ie, float(LB["c"][kb]), i_s, p_s)
        for en, (ie, pe, i_s, p_s) in ent.items():
            for ex in BK.EXITS:
                ix, px = exit_(ie, i_s, p_s, ex)
                ix = max(ix, ie)
                out[(en, sb, bf, ex)] = (ie, ix, d * (px - pe) / pe - M["spread"] / pe)
    return out


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    pt = 0.001
    # 1. トレンド: 上昇(S=100,E=110) → 調整(106以下) → 112(伸び、守る安値=P) → P割れで下降に転換
    B = mk([(100, 101, 100, 101), (101, 110, 101, 109), (109, 109, 105, 106), (106, 112, 106, 111),
            (111, 111, 104.9, 105), (105, 105.5, 103, 103.5)])
    ev = BK.trend_events(B, pt)
    check("トレンド: 調整・伸びの後、守る安値(105)を割ったら下降に転換(値=105−1pt)",
          len(ev) >= 1 and ev[0][0] == 4 and ev[0][1] == -1 and abs(ev[0][2] - (105 - pt)) < 1e-9)
    # 全戻し: 最初の波で S(100) を割っても転換しない。陽線で38.2%戻した後、最安値を割ったら転換
    B = mk([(100, 101, 100, 101), (101, 110, 101, 109), (109, 109, 99, 99.5), (99.5, 99.6, 97, 97.5),
            (97.5, 102, 97.4, 101.5), (101.5, 101.6, 98, 98.5), (98.5, 98.6, 96.9, 97)])
    ev = BK.trend_events(B, pt)
    check("トレンド: 全戻しでは転換しない", not any(k < 6 for k, _, _ in ev))
    check("トレンド: 全戻しの後、陽線で38.2%戻し、最安値(97)を割ったら下降に転換",
          any(k == 6 and nd == -1 and abs(p - (97 - pt)) < 1e-9 for k, nd, p in ev))
    B2 = mk([(100, 101, 100, 101), (101, 110, 101, 109), (109, 109, 99, 99.5), (99.5, 99.6, 97, 97.5),
             (97.5, 98.5, 97.4, 97.6), (97.6, 97.7, 96.5, 96.6)])
    ev2 = BK.trend_events(B2, pt)
    check("トレンド: 全戻しの後、38.2%戻す前に安値を更新しても転換しない", not ev2)
    # 下降側(上下反転)でも同じ
    Bm = {k: -v for k, v in mk([(100, 101, 100, 101), (101, 110, 101, 109), (109, 109, 105, 106), (106, 112, 106, 111),
                                (111, 111, 104.9, 105), (105, 105.5, 103, 103.5)]).items()}
    Bm["h"], Bm["l"] = Bm["l"].copy(), Bm["h"].copy()
    ev = BK.trend_events(Bm, pt)
    check("トレンド: 上下反転でも同じ(上昇に転換、値=−105+1pt)",
          any(k == 4 and nd == 1 and abs(p - (-105 + pt)) < 1e-9 for k, nd, p in ev))

    # 2. 売買が別の書き方と一致
    nchk, nbad, nent = 0, 0, {}
    for sd, cl in ((1, False), (2, True)):
        Hw = SL.rw_hours(24 * 900, sd, R.epoch(2010, 1, 4), cluster=cl)
        for sym in ("USDJPY", "EURUSD"):
            H = {k: (v * (100 if sym == "USDJPY" else 1) if k != "t0" else v) for k, v in Hw.items()}
            M = BK.prepare(H, sym)
            rng = np.random.default_rng(sd)
            for LT in ("週足", "日足", "4時間足"):
                LB = M["B"][LT]
                lds = BK.line_dirs(LB, "斜め") + BK.line_dirs(LB, "水平")
                for j in rng.choice(len(lds), size=min(12, len(lds)), replace=False):
                    ln, d = lds[j]
                    for l2 in (ln, BK.fake_line(LB, ln, rng)):
                        if l2 is None:
                            continue
                        got = BK.line_trades(M, LT, l2, d, M["rng"][LT])
                        exp = ref_line(M, LT, l2, d, M["rng"][LT])
                        nchk += 1
                        same = set(got) == set(exp) and all(
                            got[k][0] == exp[k][0] and got[k][1] == exp[k][1] and abs(got[k][2] - exp[k][2]) < 1e-12 for k in got)
                        nbad += int(not same)
                        for k in got:
                            nent[k[0]] = nent.get(k[0], 0) + 1
    check(f"売買が1本ずつ数えた結果と一致({nchk}本の線、不一致{nbad}。入り方ごとの件数 {nent})",
          nbad == 0 and nchk > 50 and all(nent.get(e, 0) > 0 for e in BK.ENTRIES))
    # 先読みなし: 線を使い始める前の値動きを変えても、使い始めた後の売買は変わらない、ではなく
    # 入った後の値動きだけを変えたとき、入った時刻と値は変わらない
    Hw = SL.rw_hours(24 * 900, 5, R.epoch(2010, 1, 4))
    M = BK.prepare(Hw, "EURUSD")
    LB = M["B"]["日足"]
    good = True
    for ln, d in (BK.line_dirs(LB, "水平")[5:25]):
        g = BK.line_trades(M, "日足", ln, d, M["rng"]["日足"])
        for k, (ie, ix, r) in g.items():
            if k[3] != "追いかけ" or ie + 2 >= len(Hw["t0"]):
                continue
            H2 = {kk: v.copy() for kk, v in Hw.items()}
            cut = ie + 1
            rr = np.random.default_rng(ie)
            f = np.exp(np.cumsum(rr.normal(0, 0.002, len(H2["c"]) - cut)))
            for kk in ("o", "h", "l", "c"):
                H2[kk][cut:] = H2[kk][cut:] * f
            M2 = BK.prepare(H2, "EURUSD")
            g2 = BK.line_trades(M2, "日足", ln, d, M2["rng"]["日足"])
            if k[0] in ("抜けた瞬間", "下の足の調整後のブレイク") and (k not in g2 or g2[k][0] != ie):
                good = False
            break
    check("先読みなし: 入った後の値動きを変えても、入った時刻は変わらない(抜けた瞬間・下の足の調整後のブレイク)", good)

    # 3. ランダムウォーク: 偽の線との差
    for cl, nm in ((False, "値動きの大きさが一定"), (True, "静かな時期・荒れる時期がある")):
        big, tot, big0, tot0 = 0, 0, 0, 0
        for sd in range(6):
            Hw = SL.rw_hours(24 * 365 * 6, 300 + sd, R.epoch(2004, 1, 5), cluster=cl)
            M = BK.prepare(Hw, "EURUSD")
            M["spread"] = 0.0
            res = BK.symbol_trades(M, BK.NF, np.random.default_rng(sd))
            for key, v in res.items():
                if key[0] == "月足":
                    continue
                real = np.array([r for _, _, r in BK.sequential(v[0])])
                fk = np.concatenate([np.array([r for _, _, r in BK.sequential(x)]) for x in v[1:]])
                if len(real) < 30 or len(fk) < 30:
                    continue
                tot += 1
                big += int(abs(BK.t_diff(real, fk)) >= 2)
                tot0 += 1
                tt = real.mean() / (real.std(ddof=1) / np.sqrt(len(real))) if real.std() > 0 else 0
                big0 += int(abs(tt) >= 2)
        check(f"ランダムウォーク({nm}): 偽の線との差 |t|≥2 の割合 {big / max(tot, 1) * 100:.1f}%({tot}通り。目安約5%、10%以下で合格)",
              tot > 50 and big / tot <= 0.10)
        print(f"     (参考: 平均がゼロと違う |t|≥2 の割合 {big0 / max(tot0, 1) * 100:.1f}%)")

    # 4. 模擬DB
    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    SS.make_db(R.DB_PATH, 2020, 2026)
    out = os.path.join(tmp, "b.csv")
    sys.argv = ["breaks.py", "run", "--out", out]
    BK.NF = 2
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = BK.main()
    except SystemExit as e:
        code = e.code
    check("模擬DBで最後まで動く", not code and os.path.exists(out) and "線の足・入り方ごと" in buf.getvalue())

    print("全て合格" if ok else "不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
