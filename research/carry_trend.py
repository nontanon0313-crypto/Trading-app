#!/usr/bin/env python3
"""長い期間のトレンドフォロー(時系列モメンタム)とキャリー(金利差)の検証。日足(fetch_daily.py)と金利・VIX(fetch_rates.py)を使う。

  python carry_trend.py run      # 2003〜2025年で、全ての戦略を測る(2026年は最終テスト用に残す)

定義(結果を見る前に固定):
  - 判断: 毎月の最後の日足の終値で判断し、翌月最初の日足の始値で売買する。翌月の判断まで保有する。向きが変わらなければ売買しない。
  - トレンド(Lか月): 判断する月末の終値が、Lか月前の月末の終値より高ければ買い、低ければ売り。L=12が本命、1・3・6は感度の確認。8銘柄全て。
  - キャリー: 判断する月の前月の短期金利で、買う通貨の金利が高い向きに保有する(例: ドル円は、ドルの金利が円より高ければ買い)。
    通貨ペアの6銘柄のみ(銀・金は金利差がないため対象外)。
  - キャリー(VIX<20): 判断日までのVIXの直近値が20以上なら、キャリーを持たない(ノーポジション)。
  - トレンド×キャリー: 通貨ペアの6銘柄で、トレンド(12か月)とキャリーの向きが一致するときだけ保有する。VIX<20の版も測る。
  - スワップ: 保有中は毎日、金利差(年率)×経過日数/365を受け取る(払う)。銀・金は、買いでドル金利を払い、売りで受け取る。
    使う金利は、その日の前月の値(公表の遅れを考慮)。証券会社の上乗せ分は、0%と年1%の2通りで測る。
  - コスト: 売買のたびに、その足の始値のスプレッドの半分(中値からの距離)を払う。1倍と3倍の2通りで測る。
  - 収益: 日々の損益は、中値で評価する。戦略が対象とする銘柄に資金を等しく配分し、毎日配分を戻す。レバレッジなし。
  - 偶然かの確認: 保有する月と銘柄はそのままで、向き(買い・売り)だけをランダムにした売買を200回行い、実際の収益を上回った割合を示す。
"""
import argparse
import csv
import datetime as dt
import math
import os
import sqlite3
import sys

import numpy as np

import research as R

UTC = dt.timezone.utc
SYMS = ("XAGUSD", "XAUUSD", "USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "EURUSD", "GBPUSD")
PAIR_CCY = {"USDJPY": ("USD", "JPY"), "EURJPY": ("EUR", "JPY"), "GBPJPY": ("GBP", "JPY"), "AUDJPY": ("AUD", "JPY"),
            "EURUSD": ("EUR", "USD"), "GBPUSD": ("GBP", "USD")}
RATE_SID = {"USD": "TB3MS", "JPY": "IR3TIB01JPM156N", "EUR": "IR3TIB01EZM156N", "GBP": "IR3TIB01GBM156N", "AUD": "IR3TIB01AUM156N"}
T0 = R.epoch(2003, 1, 1)
T1 = R.epoch(2026, 1, 1)     # 2026年は最終テスト用
VIX_MAX = 20.0
N_RANDOM = 200


def load_daily(con, sym):
    r = con.execute("SELECT v FROM meta WHERE k=?", (f"divisor_{sym}",)).fetchone()
    if not r:
        return None
    div = float(r[0])
    rows = con.execute("SELECT ts,bo,bc,ao,ac FROM d1 WHERE symbol=? AND ts>=? AND ts<? ORDER BY ts", (sym, T0, T1)).fetchall()
    if len(rows) < 300:
        return None
    a = np.array(rows, dtype=np.float64)
    ts = a[:, 0].astype(np.int64)
    bo, bc, ao, ac = a[:, 1] / div, a[:, 2] / div, a[:, 3] / div, a[:, 4] / div
    mo, mc = (ao + bo) / 2, (ac + bc) / 2
    ym = (ts.astype("datetime64[s]").astype("datetime64[M]").astype(np.int64))   # 1970年1月からの月数
    return {"ts": ts, "mo": mo, "mc": mc, "hs": (ao - bo) / 2 / mo, "ym": ym}


def load_monthly_rates(con):
    """{通貨: {月数(1970年1月から): 年率%}}"""
    out = {}
    for cur, sid in RATE_SID.items():
        d = {}
        for date, v in con.execute("SELECT date,value FROM macro WHERE series=?", (sid,)):
            y, m = int(date[:4]), int(date[5:7])
            d[(y - 1970) * 12 + m - 1] = v
        out[cur] = d
    return out


def load_vix(con):
    rows = con.execute("SELECT date,value FROM macro WHERE series='VIXCLS' ORDER BY date").fetchall()
    days = np.array([(dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days for d, _ in rows], dtype=np.int64)
    return days, np.array([v for _, v in rows])


def rate_at(rates, cur, ym):
    """月ymの前月の金利(なければ、それより前の直近の月)"""
    d = rates.get(cur, {})
    for k in range(1, 7):
        if ym - k in d:
            return d[ym - k]
    return None


def month_ends(ym):
    """各月の最後の足の位置"""
    return np.flatnonzero(np.r_[ym[1:] != ym[:-1], True])


def signals(D, sym, rates, vix, kind, L=12):
    """月末ごとの向き(+1/-1/0)。戻り値: (月末の位置の配列, 向きの配列)"""
    me = month_ends(D["ym"])
    pos = np.zeros(len(me), dtype=np.int64)
    mc = D["mc"]
    vd, vv = vix
    for k, i in enumerate(me):
        tr = 0
        if k >= L:
            tr = int(np.sign(mc[i] - mc[me[k - L]]))
        ca = 0
        if sym in PAIR_CCY:
            b, q = PAIR_CCY[sym]
            rb, rq = rate_at(rates, b, D["ym"][i] + 1), rate_at(rates, q, D["ym"][i] + 1)
            if rb is not None and rq is not None and rb != rq:
                ca = 1 if rb > rq else -1
        day = int(D["ts"][i] // 86400)
        j = np.searchsorted(vd, day, side="right") - 1
        calm = j >= 0 and vv[j] < VIX_MAX
        if kind == "trend":
            pos[k] = tr
        elif kind == "carry":
            pos[k] = ca
        elif kind == "carry_vix":
            pos[k] = ca if calm else 0
        elif kind == "combo":
            pos[k] = tr if tr == ca else 0
        elif kind == "combo_vix":
            pos[k] = tr if (tr == ca and calm) else 0
    return me, pos


def daily_returns(D, sym, rates, me, mpos, cost_mult, markup):
    """日次の収益(単純収益)。月末meの判断mposを、翌日の始値から適用する。"""
    n = len(D["ts"])
    p = np.zeros(n)
    for k, i in enumerate(me):
        end = me[k + 1] + 1 if k + 1 < len(me) else n
        p[i + 1:end] = mpos[k]
    mo, mc, hs = D["mo"], D["mc"], D["hs"]
    r = np.zeros(n)
    pp = np.r_[0.0, p[:-1]]
    r[1:] = pp[1:] * (mo[1:] / mc[:-1] - 1) + p[1:] * (mc[1:] / mo[1:] - 1)
    r -= np.abs(p - pp) * hs * cost_mult
    days = np.r_[0, np.diff(D["ts"]) / 86400.0]
    for t in range(1, n):
        if p[t] == 0:
            continue
        ym = D["ym"][t]
        if sym in PAIR_CCY:
            b, q = PAIR_CCY[sym]
            rb, rq = rate_at(rates, b, ym), rate_at(rates, q, ym)
            diff = (rb - rq) if (rb is not None and rq is not None) else 0.0
        else:
            ru = rate_at(rates, "USD", ym)
            diff = -(ru if ru is not None else 0.0)
        r[t] += (p[t] * diff - abs(p[t]) * markup) / 100.0 * days[t] / 365.0
    return r, p


STRATS = [("トレンド12か月", "trend", 12, SYMS), ("トレンド6か月", "trend", 6, SYMS), ("トレンド3か月", "trend", 3, SYMS),
          ("トレンド1か月", "trend", 1, SYMS), ("キャリー", "carry", 12, tuple(PAIR_CCY)),
          ("キャリー(VIX<20)", "carry_vix", 12, tuple(PAIR_CCY)), ("トレンド×キャリー", "combo", 12, tuple(PAIR_CCY)),
          ("トレンド×キャリー(VIX<20)", "combo_vix", 12, tuple(PAIR_CCY))]


def portfolio(series):
    """{銘柄: (日の通し番号, 日次収益)} → 全銘柄の日付で、等配分の日次収益"""
    alld = np.unique(np.concatenate([d for d, _ in series.values()]))
    tot = np.zeros(len(alld))
    cnt = np.zeros(len(alld))
    for d, r in series.values():
        idx = np.searchsorted(alld, d)
        tot[idx] += r
        cnt[idx] += 1
    return alld, np.where(cnt > 0, tot / np.maximum(cnt, 1), 0.0)


def stats(days, r):
    eq = np.cumprod(1 + r)
    years = (days + 0).astype("datetime64[D]").astype("datetime64[Y]").astype(np.int64) + 1970
    months = (days + 0).astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)
    yr = {int(y): float(np.prod(1 + r[years == y]) - 1) for y in np.unique(years)}
    mr = np.array([np.prod(1 + r[months == m]) - 1 for m in np.unique(months)])
    span = (days[-1] - days[0]) / 365.25
    cagr = eq[-1] ** (1 / span) - 1 if span > 0 else 0.0
    vol = float(r.std(ddof=1) * math.sqrt(252))
    t = float(r.mean() / (r.std(ddof=1) / math.sqrt(len(r)))) if r.std() > 0 else 0.0
    dd = float((eq / np.maximum.accumulate(eq) - 1).min())
    return {"years": yr, "total": float(eq[-1] - 1), "cagr": float(cagr), "vol": vol, "t": t,
            "sharpe": float(r.mean() / r.std(ddof=1) * math.sqrt(252)) if r.std() > 0 else 0.0,
            "maxdd": dd, "m_pos": float((mr > 0).mean()), "m_worst": float(mr.min()), "m_mean": float(mr.mean())}


def pct(x):
    return f"{x * 100:+.1f}%"


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    data = {s: load_daily(con, s) for s in SYMS}
    data = {s: d for s, d in data.items() if d is not None}
    rates = load_monthly_rates(con)
    vix = load_vix(con)
    print("日足: " + " / ".join(f"{s} {dt.datetime.fromtimestamp(int(d['ts'][0]), UTC):%Y-%m}〜" for s, d in data.items()))
    print("金利: " + " / ".join(f"{c} {len(v)}か月" for c, v in rates.items()) + f" / VIX {len(vix[0])}日")
    missing = [c for c, v in rates.items() if not v]
    if missing or not len(vix[0]):
        raise SystemExit(f"金利・VIXが不足しています({missing})。python fetch_rates.py run を実行してください")
    rng = np.random.default_rng(1)
    results = []
    for name, kind, L, syms in STRATS:
        for cost_mult, markup, tag in ((1, 0.0, "コスト1倍・上乗せ0%"), (3, 1.0, "コスト3倍・上乗せ年1%")):
            ser, mpos_all = {}, {}
            for s in syms:
                if s not in data:
                    continue
                D = data[s]
                me, mp = signals(D, s, rates, vix, kind, L)
                r, _ = daily_returns(D, s, rates, me, mp, cost_mult, markup)
                ser[s] = (D["ts"] // 86400, r)
                mpos_all[s] = (me, mp)
            days, pr = portfolio(ser)
            st = stats(days, pr)
            beat = None
            if tag.startswith("コスト1倍"):
                cnt = 0
                for _ in range(N_RANDOM):
                    rs = {}
                    for s, (me, mp) in mpos_all.items():
                        flip = np.where(rng.random(len(mp)) < 0.5, -1, 1)
                        rr, _ = daily_returns(data[s], s, rates, me, mp * flip, cost_mult, markup)
                        rs[s] = (data[s]["ts"] // 86400, rr)
                    _, prr = portfolio(rs)
                    cnt += int(np.prod(1 + prr) - 1 >= st["total"])
                beat = cnt / N_RANDOM
            st.update({"name": name, "tag": tag, "beat": beat, "days": days, "r": pr})
            results.append(st)
        print(f"  {name}: 完了", flush=True)
    base = [r for r in results if r["tag"].startswith("コスト1倍")]
    stress = {r["name"]: r for r in results if r["tag"].startswith("コスト3倍")}
    print("\n【まとめ】2003〜2025年。等配分・レバレッジなし。偶然の確率=向きだけをランダムにした売買(200回)が、実際の収益以上だった割合")
    print("戦略 | 年率(複利) | 期間全体 | 年率の変動 | シャープ | 最大下落 | プラスの月 | 最悪の月 | t値 | 偶然の確率 | 厳しい条件の年率(コスト3倍・上乗せ年1%)")
    for r in base:
        s2 = stress[r["name"]]
        print(f"{r['name']} | {pct(r['cagr'])} | {pct(r['total'])} | {r['vol'] * 100:.1f}% | {r['sharpe']:.2f} | {pct(r['maxdd'])} | "
              f"{r['m_pos'] * 100:.0f}% | {pct(r['m_worst'])} | {r['t']:.2f} | {r['beat'] * 100:.1f}% | {pct(s2['cagr'])}")
    yrs = sorted({y for r in base for y in r["years"]})
    print("\n【年ごとの複利収益】(コスト1倍・上乗せ0%)")
    print("年 | " + " | ".join(r["name"] for r in base))
    for y in yrs:
        print(f"{y} | " + " | ".join(pct(r["years"][y]) if y in r["years"] else "-" for r in base))
    print("\n【期間ごとの年率】")
    print("戦略 | 2003〜2012 | 2013〜2020 | 2021〜2025")
    for r in base:
        cells = []
        for a0, b0 in ((2003, 2012), (2013, 2020), (2021, 2025)):
            ys = [r["years"][y] for y in range(a0, b0 + 1) if y in r["years"]]
            cells.append(pct(np.prod([1 + v for v in ys]) ** (1 / len(ys)) - 1) if ys else "-")
        print(f"{r['name']} | " + " | ".join(cells))
    os.makedirs(R.OUT_DIR, exist_ok=True)
    path = os.path.join(R.OUT_DIR, "carry_trend_daily.csv")
    alld = np.unique(np.concatenate([r["days"] for r in base]))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date"] + [r["name"] for r in base])
        cols = []
        for r in base:
            m = dict(zip(r["days"].tolist(), r["r"].tolist()))
            cols.append(m)
        for d in alld:
            w.writerow([str(np.datetime64(int(d), "D"))] + [round(c.get(int(d), 0.0), 6) for c in cols])
    print(f"\n(日次の収益は {path} に保存しました)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
