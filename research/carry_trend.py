#!/usr/bin/env python3
"""長い期間のトレンドフォロー(時系列モメンタム)とキャリー(金利差)の検証。為替の日足・金利・VIXはFRED(fetch_rates.py)を使う。

  python carry_trend.py run      # 2003〜2025年で、全ての戦略を測る(2026年は最終テスト用に残す)

定義(結果を見る前に固定):
  - 価格: FREDの日次為替レート(ニューヨーク正午の中値、1日1本)。ドル円=DEXJPUS、ユーロドル=DEXUSEU、ポンドドル=DEXUSUK。
    クロス円は同じ日の値の掛け算で作る(ユーロ円=DEXUSEU×DEXJPUS、ポンド円=DEXUSUK×DEXJPUS、豪ドル円=DEXUSAL×DEXJPUS)。
    どれかの値が欠けている日(米国の祝日など)は使わない。銀・金はFREDに日次データがないため対象外。
  - 判断: 毎月の最後の値で判断し、翌営業日の値で売買する。翌月の判断まで保有する。向きが変わらなければ売買しない。
  - トレンド(Lか月): 判断する月末の値が、Lか月前の月末の値より高ければ買い、低ければ売り。L=12が本命、1・3・6は感度の確認。6銘柄全て。
  - キャリー: 判断する月の前月の短期金利で、買う通貨の金利が高い向きに保有する(例: ドル円は、ドルの金利が円より高ければ買い)。
  - キャリー(VIX<20): 判断日までのVIXの直近値が20以上なら、キャリーを持たない(ノーポジション)。
  - トレンド×キャリー: トレンド(12か月)とキャリーの向きが一致するときだけ保有する。VIX<20の版も測る。
  - スワップ: 保有中は毎日、金利差(年率)×経過日数/365を受け取る(払う)。
    使う金利は、その日の前月の値(公表の遅れを考慮)。証券会社の上乗せ分は、0%と年1%の2通りで測る。
  - コスト: 売買のたびに、スプレッドの半分(中値からの距離)を払う。FREDには売値・買値がないため、Dukascopyの1時間足(取得済みの期間)の
    始値のスプレッドの半分を中値で割った値の中央値を、銘柄ごとに全期間で使う。1倍と3倍の2通りで測る。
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
SYMS = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "EURUSD", "GBPUSD")
# 銘柄ごとの、FREDの系列の掛け算
FX_SID = {"USDJPY": ("DEXJPUS",), "EURUSD": ("DEXUSEU",), "GBPUSD": ("DEXUSUK",),
          "EURJPY": ("DEXUSEU", "DEXJPUS"), "GBPJPY": ("DEXUSUK", "DEXJPUS"), "AUDJPY": ("DEXUSAL", "DEXJPUS")}
PAIR_CCY = {"USDJPY": ("USD", "JPY"), "EURJPY": ("EUR", "JPY"), "GBPJPY": ("GBP", "JPY"), "AUDJPY": ("AUD", "JPY"),
            "EURUSD": ("EUR", "USD"), "GBPUSD": ("GBP", "USD")}
RATE_SID = {"USD": "IR3TIB01USM156N", "JPY": "IR3TIB01JPM156N", "EUR": "IR3TIB01EZM156N", "GBP": "IR3TIB01GBM156N", "AUD": "IR3TIB01AUM156N"}
T0 = R.epoch(2003, 1, 1)
T1 = R.epoch(2026, 1, 1)     # 2026年は最終テスト用
VIX_MAX = 20.0
N_RANDOM = 200


def half_spread(con, sym):
    """Dukascopyの1時間足の始値で、(売値-買値)/2/中値 の中央値"""
    r = con.execute("SELECT v FROM meta WHERE k=?", (f"divisor_{sym}",)).fetchone()
    if not r:
        return None
    a = np.array(con.execute("SELECT bo,ao FROM h1 WHERE symbol=? AND ts<?", (sym, T1)).fetchall(), dtype=np.float64)
    if len(a) < 1000:
        return None
    hs = (a[:, 1] - a[:, 0]) / (a[:, 1] + a[:, 0])
    return float(np.median(hs[hs > 0]))


def load_daily(con, sym):
    """FREDの日次為替レートから、1日1本の中値を作る。始値と終値は同じ値(その日の正午の値)として扱う。"""
    hs = half_spread(con, sym)
    if hs is None:
        return None
    sers = []
    for sid in FX_SID[sym]:
        sers.append(dict(con.execute("SELECT date,value FROM macro WHERE series=? AND value>0", (sid,)).fetchall()))
    dates = sorted(set.intersection(*(set(d) for d in sers)))
    t0, t1 = str(np.datetime64(T0, "s").astype("datetime64[D]")), str(np.datetime64(T1, "s").astype("datetime64[D]"))
    dates = [d for d in dates if t0 <= d < t1]
    if len(dates) < 300:
        return None
    px = np.array([math.prod(s[d] for s in sers) for d in dates])
    days = np.array(dates, dtype="datetime64[D]")
    ts = days.astype("datetime64[s]").astype(np.int64)
    ym = days.astype("datetime64[M]").astype(np.int64)   # 1970年1月からの月数
    return {"ts": ts, "mo": px, "mc": px, "hs": np.full(len(px), hs), "ym": ym, "hs1": hs}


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


_DIFF = {}


def rate_diff(D, sym, rates):
    """日ごとの金利差(年率%)。その日の前月の金利を使う。同じ銘柄では使い回す。"""
    key = (sym, id(D), id(rates))
    if key not in _DIFF:
        out = {}
        for ym in np.unique(D["ym"]):
            if sym in PAIR_CCY:
                b, q = PAIR_CCY[sym]
                rb, rq = rate_at(rates, b, ym), rate_at(rates, q, ym)
                out[ym] = (rb - rq) if (rb is not None and rq is not None) else 0.0
            else:
                ru = rate_at(rates, "USD", ym)
                out[ym] = -(ru if ru is not None else 0.0)
        _DIFF[key] = np.array([out[m] for m in D["ym"]])
    return _DIFF[key]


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
    diff = rate_diff(D, sym, rates)
    r += (p * diff - np.abs(p) * markup) / 100.0 * days / 365.0
    return r, p


STRATS = [("トレンド12か月", "trend", 12, SYMS), ("トレンド6か月", "trend", 6, SYMS), ("トレンド3か月", "trend", 3, SYMS),
          ("トレンド1か月", "trend", 1, SYMS), ("キャリー", "carry", 12, SYMS),
          ("キャリー(VIX<20)", "carry_vix", 12, SYMS), ("トレンド×キャリー", "combo", 12, SYMS),
          ("トレンド×キャリー(VIX<20)", "combo_vix", 12, SYMS)]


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
    lack = [s for s in SYMS if s not in data]
    if lack:
        raise SystemExit(f"為替の日足、または1時間足のスプレッドが不足しています({lack})。python fetch_rates.py run を実行してください")
    print("日足(FRED): " + " / ".join(f"{s} {dt.datetime.fromtimestamp(int(d['ts'][0]), UTC):%Y-%m-%d}〜"
                                     f"{dt.datetime.fromtimestamp(int(d['ts'][-1]), UTC):%Y-%m-%d} {len(d['ts'])}日" for s, d in data.items()))
    print("スプレッドの半分(中値比、Dukascopyの1時間足の中央値): " + " / ".join(f"{s} {d['hs1'] * 1e4:.2f}bp" for s, d in data.items()))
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
