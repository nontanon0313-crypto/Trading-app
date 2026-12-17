#!/usr/bin/env python3
"""金融政策の発表(利上げ・利下げ)の前後で、各セクターがどう動いたか(予定されたイベントの調査)。

  python rate_events.py          # 米国(FRBの政策金利の変更)と日本(日銀の政策金利の変更)を測る

定義(結果を見る前に固定。README.md の「利上げ・利下げの発表の前後」):
  - 発表日: 下の一覧(出典: FRB「Open Market Operations」と同アーカイブ、日銀の決定会合の報道)。FRBの2015年12月以降は、
    一覧の日付(適用日)ではなく、その前日の発表日を使う。発表日が休みの日は、次の営業日を発表の日(0日目)とする
  - 窓(営業日。終値から終値): 発表の前20日(−21日 → −1日)/ 発表の日(−1日 → 0日)/ 後5日 / 後20日 / 後60日(0日 → +n日)
  - 値: 「セクター − 比べる相手」の上乗せ(米国は S&P500(SPY)、日本は TOPIX(1306))。配当込み。記録のない分割は直す
  - 比べ方: 同じ期間の、同じ数のランダムな日200回の平均の、下2.5%〜上2.5%の外にあれば「残る」
  - 米国は 利上げ・利下げ × 探索(2000〜2015年)・確認(2016〜2025年)に分ける。日本は2008年以降の8回だけのため、
    回ごとの値を示し、ランダムとの比較は参考
  - データは2025年まで。2026年の発表(最近の銀行株の上昇など)は、2026年のデータを取ってから別に測る
"""
import argparse
import datetime as dt
import sqlite3
import sys

import numpy as np

import sector_study as SS

# FRBの政策金利(目標)の変更の発表日(2015年12月以降は、一覧の適用日の前日)
US_HIKE = ["2000-02-02", "2000-03-21", "2000-05-16",
           "2004-06-30", "2004-08-10", "2004-09-21", "2004-11-10", "2004-12-14",
           "2005-02-02", "2005-03-22", "2005-05-03", "2005-06-30", "2005-08-09", "2005-09-20", "2005-11-01", "2005-12-13",
           "2006-01-31", "2006-03-28", "2006-05-10", "2006-06-29",
           "2015-12-16", "2016-12-14", "2017-03-15", "2017-06-14", "2017-12-13",
           "2018-03-21", "2018-06-13", "2018-09-26", "2018-12-19",
           "2022-03-16", "2022-05-04", "2022-06-15", "2022-07-27", "2022-09-21", "2022-11-02", "2022-12-14",
           "2023-02-01", "2023-03-22", "2023-05-03", "2023-07-26"]
US_CUT = ["2001-01-03", "2001-01-31", "2001-03-20", "2001-04-18", "2001-05-15", "2001-06-27", "2001-08-21",
          "2001-09-17", "2001-10-02", "2001-11-06", "2001-12-11", "2002-11-06", "2003-06-25",
          "2007-09-18", "2007-10-31", "2007-12-11",
          "2008-01-22", "2008-01-30", "2008-03-18", "2008-04-30", "2008-10-08", "2008-10-29", "2008-12-16",
          "2019-07-31", "2019-09-18", "2019-10-30", "2020-03-03", "2020-03-15",
          "2024-09-18", "2024-11-07", "2024-12-18", "2025-09-17", "2025-10-29", "2025-12-10"]
# 日銀の政策金利の変更(決定会合の日)。2008年3月より前は業種ETFのデータがない
JP_HIKE = ["2024-03-19", "2024-07-31", "2025-01-24", "2025-12-19"]
JP_CUT = ["2008-10-31", "2008-12-19", "2010-10-05", "2016-01-29"]
WINDOWS = (("前20日", -21, -1), ("発表の日", -1, 0), ("後5日", 0, 5), ("後20日", 0, 20), ("後60日", 0, 60))
TRIALS = 200
SEED = 0
PERIODS = {"探索 2000〜15年": ("2000-01-01", "2015-12-31"), "確認 2016〜25年": ("2016-01-01", "2025-12-31")}


def aligned(st, s, b):
    """セクターと比べる相手の、共通の営業日の配当込みの価格"""
    sd, sv = st.daily[s]
    bd, bv = st.daily[b]
    bi = {d: i for i, d in enumerate(bd)}
    si = {d: i for i, d in enumerate(sd)}
    common = [d for d in sd if d in bi]
    return common, np.array([sv[si[d]] for d in common]), np.array([bv[bi[d]] for d in common])


def day0(dates, d):
    """発表の日(0日目)の位置。休みなら次の営業日。データの範囲外なら None"""
    import bisect
    k = bisect.bisect_left(dates, d)
    return k if k < len(dates) and (dt.date.fromisoformat(dates[k]) - dt.date.fromisoformat(d)).days <= 5 else None


def window_excess(S, B, k, a, b):
    if k + a < 0 or k + b >= len(S):
        return np.nan
    return (S[k + b] / S[k + a]) - (B[k + b] / B[k + a])


def measure(st, s, bench, events, lo, hi, rng, trials=TRIALS):
    """1つのセクター・1つの出来事の一覧について、窓ごとの (平均, 上がった回数, 回数, ランダム下2.5%, 上2.5%, 回ごとの値)"""
    dates, S, B = aligned(st, s, bench)
    ks = [day0(dates, d) for d in events if lo <= d <= hi]
    ks = [k for k in ks if k is not None]
    pool_all = [i for i, d in enumerate(dates) if lo <= d <= hi]
    out = {}
    for name, a, b in WINDOWS:
        vals = np.array([window_excess(S, B, k, a, b) for k in ks])
        ok = ~np.isnan(vals)
        v = vals[ok]
        if len(v) == 0:
            out[name] = None
            continue
        pool = np.array([i for i in pool_all if not np.isnan(window_excess(S, B, i, a, b))])
        rnd = [np.mean([window_excess(S, B, int(i), a, b) for i in rng.choice(pool, size=len(v), replace=False)])
               for _ in range(trials)] if len(pool) > len(v) else []
        out[name] = {"平均": float(v.mean()), "上がった": int((v > 0).sum()), "回数": len(v),
                     "下": float(np.percentile(rnd, 2.5)) if rnd else np.nan,
                     "上": float(np.percentile(rnd, 97.5)) if rnd else np.nan,
                     "回ごと": [(dates[k], float(x)) for k, x in zip(ks, vals) if not np.isnan(x)]}
        r = out[name]
        r["残る"] = bool(rnd) and (r["平均"] < r["下"] or r["平均"] > r["上"])
    return out


def fmt(r):
    if r is None:
        return "     —     "
    mark = "*" if r["残る"] else " "
    return f"{100 * r['平均']:+6.2f}%{mark}({r['上がった']}/{r['回数']})"


def run(db):
    st = SS.Store(sqlite3.connect(db))
    rng = np.random.default_rng(SEED)
    res = {}
    print("値: セクター − 比べる相手 の平均(上回った回数/回数)。* はランダム200回の下2.5%〜上2.5%の外\n")
    head = "  " + " ".join(f"{n:^16}" for n, _a, _b in WINDOWS)
    for label, events in (("米国 利上げ", US_HIKE), ("米国 利下げ", US_CUT)):
        for pname, (lo, hi) in PERIODS.items():
            n = sum(lo <= d <= hi for d in events)
            print(f"【{label}・{pname}】{n}回(比べる相手 S&P500)")
            print(f"  {'':<12}" + head)
            for s, sname in SS.US.items():
                if s not in st.daily:
                    continue
                r = measure(st, s, "SPY", events, lo, hi, rng)
                res[(label, pname, s)] = r
                print(f"  {sname:<12}" + " ".join(f"{fmt(r[w]):^16}" for w, _a, _b in WINDOWS))
            print()
    for label, events in (("日本 利上げ", JP_HIKE), ("日本 利下げ", JP_CUT)):
        print(f"【{label}】{len(events)}回(比べる相手 TOPIX。回数が少ないため参考)")
        print(f"  {'':<14}" + head)
        for s, sname in SS.JP.items():
            if s not in st.daily:
                continue
            r = measure(st, s, "1306.T", events, "2008-01-01", "2025-12-31", rng)
            res[(label, "全期間", s)] = r
            print(f"  {sname:<14}" + " ".join(f"{fmt(r[w]):^16}" for w, _a, _b in WINDOWS))
        print("  回ごと(銀行・金融(除く銀行)):")
        for s in ("1631.T", "1632.T"):
            r = res.get((label, "全期間", s))
            if not r:
                continue
            by = {}
            for w, _a, _b in WINDOWS:
                for d, x in (r[w] or {"回ごと": []})["回ごと"]:
                    by.setdefault(d, {})[w] = x
            for d in sorted(by):
                print(f"    {SS.JP[s]:<10} {d} " + " ".join(
                    f"{w} {100 * by[d][w]:+6.2f}%" if w in by[d] else f"{w}   —   " for w, _a, _b in WINDOWS))
        print()
    return res


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--db", default=SS.DB_PATH)
    a = p.parse_args()
    run(a.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
