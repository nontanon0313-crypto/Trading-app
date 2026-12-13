#!/usr/bin/env python3
"""ma_trend.py の自己テスト(模擬データ)。

  python selftest_ma_trend.py

確かめること:
  1. 合図(まとめて計算)が1本ずつの判定と一致し、先読みがない
  2. 損益・本数が1本ずつの計算と一致する(売買禁止の待ちを含む)
  3. ランダムウォーク(続く性質がない価格)では、偶然の確率が偏らない(5%以下・95%以上が多すぎない)
  4. 続く性質がある価格(しばらく続く上げ・下げの流れ)では、偶然の確率が低くなる(見分けられる)
"""
import sys

import numpy as np

import dip as X
import ma_trend as T


def naive(c, ma, D, sig, d, end):
    n = len(c)
    out = []
    for i in sig:
        e = i + 1
        while e < n and D["ban"][e]:
            e += 1
        if e >= n:
            continue
        if end == "戻るまで":
            j = e
            while j < n and ((c[j] > ma[j]) if d == 1 else (c[j] < ma[j])):
                j += 1
            x0 = j + 1
        else:
            x0 = e + end
        x = min(x0, n)
        while x < n and D["ban"][x]:
            x += 1
        x = min(x, n - 1)
        out.append((d * (D["mid"][x] / D["mid"][e] - 1), (min(x0, n) - e) if end == "戻るまで" else (x - e)))
    return out


def bars(c, seed):
    r = np.random.default_rng(seed + 999)
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(r.normal(0, 0.0005, len(c))))
    lo = np.minimum(o, c) * (1 - np.abs(r.normal(0, 0.0005, len(c))))
    return h, lo


def walk(n, seed, trend=0.0):
    """trend>0: 上げ・下げの流れ(平均300本続く)があり、その間は1本あたり trend×ばらつき だけ流れの向きに動く"""
    r = np.random.default_rng(seed)
    z = r.normal(0, 0.002, n)
    if trend:
        sw = r.random(n) < 1 / 300
        sgn = np.where(np.cumsum(sw) % 2 == 0, 1.0, -1.0)
        z += trend * 0.002 * sgn
    return 100 * np.exp(np.cumsum(z))


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    c = walk(6000, 1)
    h, lo = bars(c, 1)
    atr = T.P.atr_sma(h, lo, c)
    same = prefix = True
    tot = 0
    for L in T.LS:
        ma = X.rolling_mean(c, L)
        for d in (1, -1):
            for k in T.KS:
                a, b = T.signals(c, ma, atr, d, k), T.signals_slow(c, ma, atr, d, k)
                tot += len(a)
                same &= np.array_equal(a, b)
                a2 = T.signals(c[:4000], ma[:4000], atr[:4000], d, k)
                prefix &= np.array_equal(a2, a[a < 4000])
    check(f"合図が1本ずつの判定と一致(18通り、合図{tot}回)", same and tot > 100)
    check("合図に先読みがない(4000本までで計算しても同じ)", prefix)

    r = np.random.default_rng(2)
    ban = r.random(len(c)) < 0.2
    nx = X.ban_next(ban)
    D = {"mid": c * (1 + r.normal(0, 1e-4, len(c))), "nxt_in": nx, "nxt_out": nx, "cost": 0.01, "ban": ban}
    good = True
    for L in (25, 200):
        ma = X.rolling_mean(c, L)
        for d in (1, -1):
            sig = T.signals(c, ma, atr, d, 1.0)
            sig = sig[sig >= 300]
            for end in T.NS + ("戻るまで",):
                nv = naive(c, ma, D, sig, d, end)
                v = T.measure(c, h, lo, D, 300)[(L, 1.0, end)]
                # measure は上向き・下向きを合わせた合計なので、両方を足して比べる
                if d == -1:
                    nv2 = naive(c, ma, D, T.signals(c, ma, atr, 1, 1.0)[T.signals(c, ma, atr, 1, 1.0) >= 300], 1, end) + nv
                    exp = [len(nv2), sum(x[0] for x in nv2), sum(x[1] for x in nv2), sum(x[1] >= T.LONG for x in nv2)]
                    if not (v[0] == exp[0] and abs(v[1] - exp[1]) < 1e-9 and v[3] == exp[2] and v[4] == exp[3]):
                        good = False
                        print("   不一致", L, end, v, exp)
    check("損益・本数・200本以上の回数が1本ずつの計算と一致(売買禁止の待ちを含む)", good)

    def pvals(phi, seeds, key=(75, 1.0, 50), col=1):
        ps = []
        for sd in range(seeds):
            rg = np.random.default_rng(100 + sd)
            cw = walk(8000, 300 + sd, phi)
            hw, lw = bars(cw, 300 + sd)
            nb = X.ban_next(np.zeros(len(cw), bool))
            Dw = {"mid": np.r_[cw[0], cw[:-1]], "nxt_in": nb, "nxt_out": nb, "cost": 0.0}
            g = T.measure(cw, hw, lw, Dw, 300)[key]
            ng = []
            for _ in range(20):
                cs, hs, ls, Ds = T.null_bars(cw, hw, lw, Dw, rg)
                z = T.measure(cs, hs, ls, Ds, 300)[key]
                ng.append(z[col] / max(z[0], 1))
            ps.append(float(((np.array(ng) >= g[col] / max(g[0], 1)).sum() + 1) / 21))
        return np.array(ps)

    # 偶然の確率 =(実際以上の回数+1)÷21。続く性質がなければ、最も低い値(約5%)になるのは 1/21 ≈ 5%、
    # 最も高い値(100%)は 1/21、95%以上は 2/21 ≈ 10%
    for key, col, nm in (((75, 1.0, 50), 1, "50本後の損益"), ((25, 1.0, "戻るまで"), 3, "平均線に戻るまでの本数")):
        p0 = pvals(0.0, 150, key, col)
        lo5, hi = (p0 <= .05).mean(), (p0 >= .99).mean()
        check(f"ランダムウォーク({nm})で、偶然の確率が最も低い値 {lo5 * 100:.0f}%・100% {hi * 100:.0f}%(150通り。目安は各5%、10%以下なら合格)",
              lo5 <= .10 and hi <= .10)
    p1 = pvals(0.15, 20)
    check(f"続く性質がある価格(平均300本続く流れ、1本あたりばらつきの15%)では偶然の確率5%以下が {(p1 <= .05).mean() * 100:.0f}%(多ければ見分けられる。50%以上で合格)",
          (p1 <= .05).mean() >= .5)
    print("\n全て合格" if ok else "\n不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
