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
その後の分け方(来た足の終値から、線を引いた足の5本分の時間まで、反応を見る足の終値で判定):
  - 反発: 終値が線を越えないまま、元の側へ基準の幅以上離れた
  - 割った後に伸びる: 終値が線を越え、その後、越えた側へ基準の幅以上離れた
  - 割った後に戻る: 終値が線を越えた後、元の側へ基準の幅以上離れた
  - 揉み合い: 時間内にどれも起きなかった
  基準の幅: 線を引いた足の「1本の平均の値幅」(来た時点までに終わった14本の 高値−安値 の平均)、または価格の0.5%・1%。
比べる相手: 1時間足の順番だけを並べ替えた価格(1本ごとの、前の終値からの終値・高値・安値の変化率を組のまま並べ替える。値動きの大きさは
  同じで、線に意味がない価格)から同じ決まりで足・線を作って数えたもの(20回)。
  割合が並べ替えより多い確率 =(並べ替えで実際以上になった回数+1)÷21(低いほど実際が多い)、少ない確率も同じように出す。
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
    """線: [(使い始め, 使い終わり, 時刻1, 値1, 時刻2, 値2)](水平は 時刻1=時刻2 の扱いで値は一定)"""
    out = []
    for typ in (1, -1):
        pv = pivots(B, typ)
        for a in range(len(pv)):
            end = pv[a + 1][2] if a + 1 < len(pv) else int(B["te"][-1])
            j2, p2, c2 = pv[a]
            if kind == "水平":
                out.append((c2, end, 0, p2, 1, p2))
            elif a >= 1:
                j1, p1, _ = pv[a - 1]
                out.append((c2, end, int(B["t0"][j1]), p1, int(B["t0"][j2]), p2))
    return out


def line_val(ln, t):
    _, _, t1, p1, t2, p2 = ln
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


def count(LB, Rb, lines, wdef):
    """{期間: 4つの分け方の回数}。LB: 線を引く足、Rb: 反応を見る足、lines: make_lines(LB, 種類)"""
    rng_avg = LB["h"] - LB["l"]
    dur = np.median(np.diff(LB["t0"])) if len(LB["t0"]) > 1 else 86400
    out = {p[0]: np.zeros(4, dtype=np.int64) for p in PERS}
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
        k = int(np.searchsorted(LB["te"], t_hit, side="right"))   # 来た時点までに終わった線の足
        if wdef is None:
            if k < NAVG:
                continue
            W = float(rng_avg[k - NAVG:k].mean())
        else:
            W = float(line_val(ln, t_hit)) * wdef
        out[per[0]][classify(Rb, i, s, ln, W, t_hit + HOR * dur)] += 1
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


def all_counts(H):
    B = {tf: (H if tf == "1時間足" else bars(H, tf)) for tf in ("1時間足", "4時間足", "日足", "週足", "月足")}
    if "te" not in B["1時間足"]:
        B["1時間足"] = dict(H, te=H["t0"] + 3600)
    LN = {(lt, kind): make_lines(B[lt], kind) for lt in ("4時間足", "日足", "週足", "月足") for kind in KINDS}
    return {(lt, rt, kind, wn): count(B[lt], B[rt], LN[(lt, kind)], wd)
            for lt, rt in PAIRS for kind in KINDS for wn, wd in WIDTHS}


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    t_s = time.time()
    act, nul = {}, [{} for _ in range(NNULL)]

    def add(dst, src):
        for key, v in src.items():
            for p, arr in v.items():
                dst[(key, p)] = dst.get((key, p), 0) + arr

    for si, sym in enumerate(TR.SYMS):
        try:
            H = load_hourly(con, sym)
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        add(act, all_counts(H))
        rng = np.random.default_rng(31 + si)
        for r in range(NNULL):
            add(nul[r], all_counts(shuffled(H, rng)))
        print(f"  {sym}: 完了({time.time() - t_s:.0f}秒)", flush=True)
    print("\n割合(%)。( )は並べ替えた価格20回の平均、[多い確率 / 少ない確率](低いほど、実際がその向きに偏っている)")
    for lt, rt in PAIRS:
        for kind in KINDS:
            for wn, _ in WIDTHS:
                key = (lt, rt, kind, wn)
                for p, _, _ in PERS:
                    v = act.get((key, p))
                    if v is None or v.sum() == 0:
                        continue
                    sh = v / v.sum()
                    ns = np.array([z[(key, p)] / max(z[(key, p)].sum(), 1) for z in nul])
                    parts = []
                    for o in range(4):
                        hi = ((ns[:, o] >= sh[o]).sum() + 1) / (NNULL + 1)
                        lo = ((ns[:, o] <= sh[o]).sum() + 1) / (NNULL + 1)
                        mark = " ★多" if hi <= 0.05 else (" ★少" if lo <= 0.05 else "")
                        parts.append(f"{OUTS[o]} {sh[o] * 100:.0f}({ns[:, o].mean() * 100:.0f})[{hi * 100:.0f}/{lo * 100:.0f}]{mark}")
                    print(f"  {lt}の{kind}の線・{rt}で見る・幅{wn} {p} {int(v.sum())}回: " + " ".join(parts), flush=True)
    print(f"\n(★は、並べ替えた価格20回の全てより多い・少ない。{time.time() - t_s:.0f}秒)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit(cmd_run(a))


if __name__ == "__main__":
    main()
