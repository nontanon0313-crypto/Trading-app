#!/usr/bin/env python3
"""ラインの上下で、反発する・揉み合う・割った後に伸びる傾向があるか(2026-12-14に定義を確認)。

  python lines.py run

線(線を引く足 = 月足・週足・日足・4時間足):
  - 山・谷: 前後2本より高い高値・低い安値(2本後の足が終わった時点で確定。同じ値が並ぶ場合は山・谷にしない)。
  - 斜めの線: 確定した山を2つ(直前の山と今の山)結んで延ばした線。谷も同じ。今の山が確定した時から、次の山が確定するまで使う。
  - 水平の線: 確定した山(谷)の値。確定した時から、次の山(谷)が確定するまで使う。
  - 線の値は時刻に比例して延ばす(足の始まりの時刻で結ぶ)。
線に来た(反応を見る足 = 同じ足、または細かい足: 月足・週足の線は日足と4時間足、日足・4時間足の線は1時間足):
  - 線を使い始めた後に始まった足で、1本前の終値が線より下、今の足の高値が線以上 = 下から来た(上からは逆)。
    1本の線につき、最初に来た1回だけ数える。
その後の分け方(来た足の終値から、線を引いた足で5本後の足の終わりまで(土日は数えない)、反応を見る足の終値で判定):
  - 反発: 終値が線を越えないまま、元の側へ基準の幅以上離れた
  - 割った後に伸びる: 終値が線を越え、その後、越えた側へ基準の幅以上離れた
  - 割った後に戻る: 終値が線を越えた後、元の側へ基準の幅以上離れた
  - 揉み合い: 時間内にどれも起きなかった
  基準の幅: 線を引いた足の「1本の平均の値幅」(来た時点までに終わった14本の 高値−安値 の平均)、または価格の0.5%・1%。
比べる相手(2026-12-14に変更): 実際に線に来た足ごとに、線を使い始めた後で、前後10本(線を引いた足)以内、
  結果を見る5本と重ならない所から、同じ向き・同じ距離(1本前の終値から線までの距離)にある偽の線(同じ傾き)に来た足を
  ランダムに1つ選び、同じように分ける(20回)。近い時期の同じ形の来かたと比べるので、値動きの大きさ(静かな時期・荒れる時期)や
  来かたは同じで、線の位置だけに意味がない。
  (並べ替えた価格・平行にずらした線・線を使い始める前の足も選ぶ方法・時間で数える方法は、線に意味がないランダムウォークで
  ★が出すぎた(14〜23%)ため使わない。線を使い始める前の足は線を決めた山・谷を含み、時間で数えると土日の前後で足の本数がずれる。
  今の方法は★が 4.5〜6.9%。selftest_lines.py)
  判定: 来かたごとに「実際の分け方 − 比べる相手20回の割合」を出し、その平均を標準誤差で割った t 値が 2 以上なら多い(★多)、
  −2 以下なら少ない(★少)。(比べる相手20回の割合をそのまま並べて比べると、同じ近くの時期から選ぶため、ばらつきを小さく見積もり、
  線に意味がない価格でも★が出すぎた)
価格: Dukascopy の1時間足(中値)。4時間足は協定世界時の4時間ごと、日足はニューヨークの夕方(協定世界時22時)で区切る、週足は月曜始まり、月足は暦の月。
期間: 来た時刻で 2003〜2013年 / 2014〜2025年 に分ける(線を引くのには、その前のデータも使う)。6組。
出力: 画面への要約。
"""
import argparse
import sqlite3
import sys
import time

import numpy as np

import research as R
import trades as TR

PIV = 2
NAVG = 14
HOR = 5
NNULL = 20
WIDTHS = (("平均の値幅", None), ("0.5%", 0.005), ("1%", 0.01))
OUTS = ("反発", "割った後に伸びる", "割った後に戻る", "揉み合い")
PAIRS = (("月足", "月足"), ("月足", "日足"), ("月足", "4時間足"), ("週足", "週足"), ("週足", "日足"), ("週足", "4時間足"),
         ("日足", "日足"), ("日足", "1時間足"), ("4時間足", "4時間足"), ("4時間足", "1時間足"))
KINDS = ("斜め", "水平")
SPLIT = R.epoch(2014, 1, 1)
PERS = (("2003〜2013年", R.epoch(2003, 1, 1), SPLIT), ("2014〜2025年", SPLIT, R.epoch(2026, 1, 1)))


def keys(t0, tf):
    """1時間足の時刻 → 足の番号(同じ番号の1時間足をまとめる)"""
    if tf == "1時間足":
        return t0 // 3600
    if tf == "4時間足":
        return t0 // 14400
    day = (t0 + 2 * 3600) // 86400                      # 協定世界時22時で日が変わる
    if tf == "日足":
        return day
    if tf == "週足":
        return (day + 3) // 7                           # 月曜始まり
    d = day.astype("datetime64[D]")
    return d.astype("datetime64[M]").astype(np.int64)  # 月足


def bars(H, tf):
    """1時間足 H(t0, o, h, l, c)から tf の足。t0 = 最初の1時間足の時刻、te = 最後の1時間足の終わり"""
    k = keys(H["t0"], tf)
    st = np.r_[0, np.flatnonzero(np.diff(k)) + 1]
    en = np.r_[st[1:], len(k)]
    return {"t0": H["t0"][st], "te": H["t0"][en - 1] + 3600, "o": H["o"][st], "c": H["c"][en - 1],
            "h": np.maximum.reduceat(H["h"], st), "l": np.minimum.reduceat(H["l"], st)}


def pivots(B, typ):
    """確定した山(typ=1)・谷(-1): [(足の番号, 値, 確定した時刻)]"""
    x = B["h"] if typ == 1 else B["l"]
    n = len(x)
    if n < 2 * PIV + 1:
        return []
    w = np.lib.stride_tricks.sliding_window_view(x, 2 * PIV + 1)      # w[j-PIV] = x[j-PIV..j+PIV]
    mid = w[:, PIV]
    other = np.delete(w, PIV, axis=1)
    ok = (mid > other.max(axis=1)) if typ == 1 else (mid < other.min(axis=1))
    js = np.flatnonzero(ok) + PIV
    return [(int(j), float(x[j]), int(B["te"][j + PIV])) for j in js]


def make_lines(B, kind):
    """線: [(使い始め, 使い終わり, 時刻1, 値1, 時刻2, 値2, 反対側の使い終わり)](水平は値が一定)。
    反対側の使い終わり = 使い始めた後に、反対の種類(山なら谷)が次に確定した時刻(偽の線で使う)"""
    out = []
    pvs = {typ: pivots(B, typ) for typ in (1, -1)}
    last = int(B["te"][-1])
    for typ in (1, -1):
        pv = pvs[typ]
        opp = np.array([c for _, _, c in pvs[-typ]], dtype=np.int64)
        for a in range(len(pv)):
            end = pv[a + 1][2] if a + 1 < len(pv) else last
            j2, p2, c2 = pv[a]
            k = int(np.searchsorted(opp, c2, side="right"))
            end_o = int(opp[k]) if k < len(opp) else last
            if kind == "水平":
                out.append((c2, end, 0, p2, 1, p2, end_o))
            elif a >= 1:
                j1, p1, _ = pv[a - 1]
                out.append((c2, end, int(B["t0"][j1]), p1, int(B["t0"][j2]), p2, end_o))
    return out


def line_val(ln, t):
    t1, p1, t2, p2 = ln[2], ln[3], ln[4], ln[5]
    return p1 + (p2 - p1) * (np.asarray(t, dtype=np.float64) - t1) / (t2 - t1)


def classify(Rb, i, s, ln, W, t_end):
    """来た足 i(s=1: 下から、-1: 上から)からの分け方"""
    crossed = False
    j = i
    n = len(Rb["c"])
    while j < n and Rb["te"][j] <= t_end:
        d = s * (line_val(ln, Rb["te"][j]) - Rb["c"][j])     # 元の側が正
        if not crossed:
            if d >= W:
                return 0
            if d < 0:
                crossed = True
        if crossed:
            if -d >= W:
                return 1
            if d >= W:
                return 2
        j += 1
    return 3


def width_at(LB, rng_avg, t, ln, wdef):
    """時刻 t までに終わった足で決める基準の幅(足りなければ None)"""
    k = int(np.searchsorted(LB["te"], t, side="right"))
    if wdef is None:
        return float(rng_avg[k - NAVG:k].mean()) if k >= NAVG else None
    return float(line_val(ln, t)) * wdef


CTL_WIN = 10        # 比べる相手の足を探す範囲(線を引いた足の本数分の時間、前後)


def new_stat():
    """act: 実際の分け方の回数(全て)。比べる相手が見つかった来かただけで: pa 実際の回数、pc 比べる相手の割合の合計、
    d1・d2 (実際 − 比べる相手)の合計と2乗の合計、n 回数"""
    return {"act": np.zeros(4), "pa": np.zeros(4), "pc": np.zeros(4), "d1": np.zeros(4), "d2": np.zeros(4), "n": 0}


def t_value(st, o):
    """実際と比べる相手の差の t 値(来かたごとの差の平均 ÷ 標準誤差)"""
    n = st["n"]
    if n < 10:
        return 0.0
    m = st["d1"][o] / n
    v = st["d2"][o] / n - m * m
    return float(m / np.sqrt(v / (n - 1))) if v > 0 else 0.0


def count(LB, Rb, lines, wdef, nctl=0, rng=None):
    """({期間: 4つの分け方の回数}, 比べる相手 nctl 回分の同じもの)。LB: 線を引く足、Rb: 反応を見る足、lines: make_lines(LB, 種類)。
    比べる相手: 実際に線に来た足ごとに、前後 CTL_WIN 本分の時間(結果を見る時間と重ならない所)から、同じ向き・同じ距離
    (1本前の終値から線までの距離)の偽の線(同じ傾き)に来た足をランダムに1つ選び、同じように分ける"""
    rng_avg = LB["h"] - LB["l"]
    LTE = LB["te"]
    nl = len(LTE)

    def t_end(t):                                                   # 来た時点から線を引いた足で HOR 本後の終わり(土日を数えない)
        return int(LTE[min(int(np.searchsorted(LTE, t, side="left")) + HOR, nl - 1)])
    out = {p[0]: new_stat() for p in PERS}
    n = len(Rb["c"])
    for ln in lines:
        a, b = ln[0], ln[1]
        i0 = int(np.searchsorted(Rb["t0"], a, side="left"))       # 線を使い始めた後に始まる足から(先読みしない)
        i1 = int(np.searchsorted(Rb["t0"], b, side="left"))
        if i1 - i0 < 1 or i0 < 1:
            continue
        idx = np.arange(i0, i1)
        lv = line_val(ln, Rb["te"][idx])
        lvp = line_val(ln, Rb["te"][idx - 1])
        up = (Rb["c"][idx - 1] < lvp) & (Rb["h"][idx] >= lv)
        dn = (Rb["c"][idx - 1] > lvp) & (Rb["l"][idx] <= lv)
        hit = np.flatnonzero(up | dn)
        if not len(hit):
            continue
        i = int(idx[hit[0]])
        s = 1 if up[hit[0]] else -1
        t_hit = int(Rb["te"][i])
        per = next((p for p in PERS if p[1] <= t_hit < p[2]), None)
        if per is None:
            continue
        W = width_at(LB, rng_avg, t_hit, ln, wdef)                 # 来た時点までに終わった線の足で決める
        if W is None:
            continue
        oa = classify(Rb, i, s, ln, W, t_end(t_hit))
        st = out[per[0]]
        st["act"][oa] += 1
        if not nctl:
            continue
        dprev = s * (float(lvp[hit[0]]) - Rb["c"][i - 1])            # 1本前の終値から線までの距離(正)
        kh = int(np.searchsorted(LTE, t_hit, side="left"))
        j0 = int(np.searchsorted(Rb["te"], LTE[max(kh - CTL_WIN, 0)]))
        j1 = int(np.searchsorted(Rb["te"], LTE[min(kh + CTL_WIN, nl - 1)], side="right"))
        cand = np.arange(max(j0, i0, 1), min(j1, n))                # 線を使い始めた後の足だけ(線を決めた足より後)
        cand = cand[np.abs(np.searchsorted(LTE, Rb["te"][cand], side="left") - kh) >= HOR]   # 結果を見る足と重ならない
        if not len(cand):
            continue
        off = Rb["c"][cand - 1] + s * dprev - line_val(ln, Rb["te"][cand - 1])
        fv = line_val(ln, Rb["te"][cand]) + off
        okc = (Rb["h"][cand] >= fv) if s == 1 else (Rb["l"][cand] <= fv)
        el, eo = cand[okc], off[okc]
        if not len(el):
            continue
        cc = np.zeros(4)
        for r in range(nctl):
            q = int(rng.integers(len(el)))
            j, o = int(el[q]), float(eo[q])
            lnf = (ln[0], ln[1], ln[2], ln[3] + o, ln[4], ln[5] + o, ln[6])
            Wf = width_at(LB, rng_avg, int(Rb["te"][j]), lnf, wdef)
            if Wf is None:
                continue
            cc[classify(Rb, j, s, lnf, Wf, t_end(int(Rb["te"][j])))] += 1
        if cc.sum() == 0:
            continue
        d = np.eye(4)[oa] - cc / cc.sum()                           # 実際 − 比べる相手(その来かたごと)
        st["pa"][oa] += 1
        st["pc"] += cc / cc.sum()
        st["d1"] += d
        st["d2"] += d * d
        st["n"] += 1
    return out


def load_hourly(con, sym):
    m = R.load_1m(con, sym, R.epoch(2003, 1, 1), R.epoch(2026, 1, 1), table="h1")
    h = R.resample(m, 60)
    del m
    return {"t0": h["t0"].astype(np.int64), "o": (h["bo"] + h["ao"]) / 2, "h": (h["bh"] + h["ah"]) / 2,
            "l": (h["bl"] + h["al"]) / 2, "c": (h["bc"] + h["ac"]) / 2}


def shuffled(H, rng):
    lc = np.log(H["c"])
    rc, rh, rl = np.diff(lc), np.log(H["h"][1:]) - lc[:-1], np.log(H["l"][1:]) - lc[:-1]
    idx = rng.permutation(len(rc))
    c = np.exp(lc[0] + np.r_[0.0, np.cumsum(rc[idx])])
    h = np.r_[H["h"][0], np.exp(np.log(c[:-1]) + rh[idx])]
    lo = np.r_[H["l"][0], np.exp(np.log(c[:-1]) + rl[idx])]
    return {"t0": H["t0"], "o": np.r_[H["o"][0], c[:-1]], "h": h, "l": lo, "c": c}


def all_counts(H, nctl=0, rng=None):
    """{(線の足, 反応の足, 種類, 幅): {期間: 集計(new_stat)}}"""
    B = {tf: (H if tf == "1時間足" else bars(H, tf)) for tf in ("1時間足", "4時間足", "日足", "週足", "月足")}
    if "te" not in B["1時間足"]:
        B["1時間足"] = dict(H, te=H["t0"] + 3600)
    LN = {(lt, kind): make_lines(B[lt], kind) for lt in ("4時間足", "日足", "週足", "月足") for kind in KINDS}
    return {(lt, rt, kind, wn): count(B[lt], B[rt], LN[(lt, kind)], wd, nctl, rng)
            for lt, rt in PAIRS for kind in KINDS for wn, wd in WIDTHS}


def merge(dst, src):
    for key, v in src.items():
        for p, st in v.items():
            d = dst.setdefault((key, p), new_stat())
            for k2 in ("act", "pa", "pc", "d1", "d2"):
                d[k2] = d[k2] + st[k2]
            d["n"] += st["n"]


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    t_s = time.time()
    tot = {}
    for si, sym in enumerate(TR.SYMS):
        try:
            H = load_hourly(con, sym)
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        merge(tot, all_counts(H, NNULL, np.random.default_rng(31 + si)))
        print(f"  {sym}: 完了({time.time() - t_s:.0f}秒)", flush=True)
    print("\n割合(%)。( )は比べる相手(近い時期の、同じ向き・同じ距離の偽の線)、[t値](来かたごとの差。2以上で多い★、−2以下で少ない★)")
    for lt, rt in PAIRS:
        for kind in KINDS:
            for wn, _ in WIDTHS:
                key = (lt, rt, kind, wn)
                for p, _, _ in PERS:
                    st = tot.get((key, p))
                    if st is None or st["n"] < 10:
                        continue
                    parts = []
                    for o in range(4):
                        tv = t_value(st, o)
                        mark = " ★多" if tv >= 2 else (" ★少" if tv <= -2 else "")
                        parts.append(f"{OUTS[o]} {st['pa'][o] / st['n'] * 100:.0f}({st['pc'][o] / st['n'] * 100:.0f})[{tv:+.1f}]{mark}")
                    print(f"  {lt}の{kind}の線・{rt}で見る・幅{wn} {p} {st['n']}回: " + " ".join(parts), flush=True)
    print(f"\n({time.time() - t_s:.0f}秒)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit(cmd_run(a))


if __name__ == "__main__":
    main()
