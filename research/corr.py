#!/usr/bin/env python3
"""為替(6組)と、原油・米国債の金利・日経平均・米国の経済指標との相関(同時と先行)。FREDの日足の為替で、2003〜2025年。

  python corr.py fetch     # FREDから取得して macro 表(日足)と corr_release 表(指標の初回発表値)に保存(2002〜2025年)
  python corr.py run       # 相関と、先行する相関の売買の成績

定義(結果を見る前に固定。ご確認済み):
  - 為替: FREDの日次レート(ニューヨーク正午の中値。carry_trend.py と同じ。クロス円は掛け算で作る)。
  - 対象(日足): 原油(WTI、DCOILWTICO、対数変化) / 米10年金利(DGS10、変化) / 米2年金利(DGS2、変化) /
    日経平均(NIKKEI225、対数変化)。ゴールドとS&P500は、Dukascopyのデータを取ってから別に測る。鉄鉱石は測らない。
  - 対象(指標、月1回): 非農業部門雇用者数(PAYEMS、前月からの増減) / 失業率(UNRATE、前月からの差) /
    CPI(CPIAUCSL、前月比%) / 小売売上高(RSAFS、前月比%)。発表時点の値(FREDの初回発表値)を使い、後の改定値は使わない。
    市場の予想は無料で手に入らないため、予想との差ではなく前月からの変化で測る。
  - 同時の相関: 週ごと(水曜の正午→次の水曜の正午)の為替の対数変化と、同じ週の対象の変化(各水曜の正午までに分かっている
    値どうしの変化。米国の終値の系列は火曜まで、日経平均は水曜まで)。
  - 先行する相関(売買に使えるか):
      日足: 為替の「t日の正午→次の日の正午」の変化と、t日の正午までに分かっている対象の直近の1日の変化
            (米国の終値の系列は t日より前の日の値まで、日経平均は t日の値まで(東京の終値はニューヨークの正午より前))。
      週足: 次の週の為替の変化と、前の週の対象の変化。
      指標: 発表日の正午(発表は8時30分で正午より前)から、1日後・5日後の正午までの為替の変化と、発表された変化。
            同時(発表の前の日の正午→発表日の正午)も出す。
  - 期間: 2003〜2011年 / 2012〜2020年 / 2021〜2025年(為替の変化の始まりの日で分ける)。2026年は使わない。
  - 相関のt値 = r×√(n-2)/√(1-r²)。「残った」= 先行する相関が3つの期間とも同じ符号で、t値の大きさが2以上。
  - 残った先行する相関の売買: 2003〜2011年の相関の符号の向きに、対象の変化の向きで持つ(日足は毎日、週足は毎週、
    指標は発表日の正午から1日・5日)。コストは向きが変わったとき(指標は1回ごと)にスプレッド(OANDAプロコース)。スワップなし。
出力: 画面への要約(logs/corr.txt)。
"""
import argparse
import math
import sqlite3
import sys

import numpy as np

import carry_trend as CT
import research as R

DAILY = {"原油(WTI)": ("DCOILWTICO", "log", "米国"), "米10年金利": ("DGS10", "diff", "米国"),
         "米2年金利": ("DGS2", "diff", "米国"), "日経平均": ("NIKKEI225", "log", "東京")}
INDIC = {"雇用統計(雇用者数の増減)": ("PAYEMS", "diff"), "失業率": ("UNRATE", "diff"),
         "CPI(前月比)": ("CPIAUCSL", "pct"), "小売売上高(前月比)": ("RSAFS", "pct")}
PERIODS = (("2003〜2011年", "2003-01-01", "2012-01-01"), ("2012〜2020年", "2012-01-01", "2021-01-01"),
           ("2021〜2025年", "2021-01-01", "2026-01-01"))
SYMS = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "EURUSD", "GBPUSD")


# ---------- 取得 ----------
def cmd_fetch(_a):
    import fetch_macro as FM
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    con.execute("CREATE TABLE IF NOT EXISTS corr_release(series TEXT, period TEXT, released TEXT, value REAL, PRIMARY KEY(series, period))")
    bad = 0
    for nm, (sid, _, _) in DAILY.items():
        try:
            j = FM.api("series/observations", series_id=sid, observation_start="2002-01-01", observation_end="2025-12-31")
            rows = [(sid, o["date"], float(o["value"])) for o in j["observations"] if o["value"] not in (".", "")]
            con.executemany("INSERT OR REPLACE INTO macro VALUES(?,?,?)", rows)
            print(f"  {nm}({sid}): {len(rows)}件 {rows[0][1]}〜{rows[-1][1]}")
        except Exception as e:  # noqa
            bad += 1
            print(f"  {nm}({sid}): 失敗 {e!r}")
    for nm, (sid, _) in INDIC.items():
        try:
            j = FM.api("series/observations", series_id=sid, observation_start="2001-01-01", observation_end="2025-12-31",
                       realtime_start="2001-01-01", realtime_end="2025-12-31", output_type=4)
            rows = [(sid, o["date"], o["realtime_start"], float(o["value"])) for o in j["observations"]
                    if o["value"] not in (".", "")]
            con.executemany("INSERT OR REPLACE INTO corr_release VALUES(?,?,?,?)", rows)
            print(f"  {nm}({sid}): 初回発表値 {len(rows)}件 {rows[0][1]}〜{rows[-1][1]}(発表 {rows[0][2]}〜{rows[-1][2]})")
        except Exception as e:  # noqa
            bad += 1
            print(f"  {nm}({sid}): 失敗 {e!r}")
    con.commit()
    return 1 if bad else 0


# ---------- 計算 ----------
def corr_t(x, y):
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    n = len(x)
    if n < 10 or x.std() == 0 or y.std() == 0:
        return float("nan"), n, float("nan")
    r = float(np.corrcoef(x, y)[0, 1])
    t = r * math.sqrt(n - 2) / math.sqrt(max(1 - r * r, 1e-12))
    return r, n, t


def load_series(con, sid):
    rows = con.execute("SELECT date, value FROM macro WHERE series=? ORDER BY date", (sid,)).fetchall()
    d = np.array([r[0] for r in rows], dtype="datetime64[D]")
    v = np.array([r[1] for r in rows], dtype=float)
    return d, v


def change(v, kind):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.r_[np.nan, np.diff(np.log(v)) if kind == "log" else np.diff(v)]


def fx(con, sym):
    D = CT.load_daily(con, sym)
    days = (D["ts"] // 86400).astype("datetime64[D]")
    return days, np.log(D["mc"]), D["hs"]


def known_before(ser_days, fx_days, where):
    """各為替の日の正午までに分かっている、対象の直近の観測の位置(なければ-1)"""
    side = "left" if where == "米国" else "right"      # 米国の終値はその日の正午より後、東京の終値は前
    return np.searchsorted(ser_days, fx_days, side=side) - 1


def period_mask(days, p):
    return (days >= np.datetime64(p[1])) & (days < np.datetime64(p[2]))


def weekly_index(days):
    """各水曜(の直前の観測)の位置"""
    wd = (days.astype(np.int64) + 3) % 7               # 0=月曜
    weds = np.arange(days[0], days[-1] + 1, dtype="datetime64[D]")
    weds = weds[((weds.astype(np.int64) + 3) % 7) == 2]
    _ = wd
    return weds


def strat(pos, ret, hs, flips_cost=True):
    """向き pos(-1/0/1)で持った損益(対数、コスト込み)。コストは向きが変わったときに 2×半スプレッド"""
    ch = np.abs(np.diff(np.r_[0, pos]))
    return pos * ret - (ch > 0) * 2 * hs if flips_cost else pos * ret - (pos != 0) * 2 * hs


def line(r):
    r = r[np.isfinite(r)]
    if len(r) < 10:
        return "回数不足"
    t = r.mean() / (r.std(ddof=1) / math.sqrt(len(r))) if r.std() > 0 else 0
    return f"{len(r)}回 平均{r.mean() * 1e4:+.2f}bps 合計{r.sum() * 100:+.1f}% t{t:.2f}"


def cmd_run(_a):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    fxd = {s: fx(con, s) for s in SYMS}
    leads, conts, strategies = [], [], []
    print("【同時の相関(週ごと)】r(t値)。2003〜2011年 / 2012〜2020年 / 2021〜2025年")
    for nm, (sid, kind, where) in DAILY.items():
        sd, sv = load_series(con, sid)
        if len(sd) < 100:
            print(f"  {nm}: データがありません(python corr.py fetch)")
            continue
        for sym in SYMS:
            days, lp, hs = fxd[sym]
            weds = weekly_index(days)
            fi = np.searchsorted(days, weds, side="right") - 1
            si = known_before(sd, weds, where)            # 水曜の正午までに分かっている値(米国の終値は前の日まで)
            ok = (fi >= 0) & (si >= 0)
            fw, sw, wd = lp[fi[ok]], sv[si[ok]], weds[ok]
            fr = np.r_[np.nan, np.diff(fw)]
            sr = change(sw, kind)
            parts = []
            for p in PERIODS:
                m = period_mask(wd, p)
                r, n, t = corr_t(sr[m], fr[m])
                parts.append(f"{r:+.2f}({t:+.1f})")
                conts.append((nm, sym, p[0], r, t))
            # 先行(週): 前の週の対象 → 次の週の為替
            lw = []
            for p in PERIODS:
                m = period_mask(wd, p)
                fr_next = np.r_[fr[1:], np.nan]
                lw.append(corr_t(sr[m], fr_next[m]))
            leads.append((nm, "週足", sym, lw, ("週", sid, kind, where)))
            # 先行(日): t日の正午までに分かっている直近の1日の変化 → t日の正午→次の日の正午
            k = known_before(sd, days, where)
            dx = change(sv, kind)
            x = np.where(k >= 1, dx[np.maximum(k, 0)], np.nan)
            ret = np.r_[np.diff(lp), np.nan]
            ld = []
            for p in PERIODS:
                m = period_mask(days, p)
                ld.append(corr_t(x[m], ret[m]))
            leads.append((nm, "日足", sym, ld, ("日", sid, kind, where)))
            print(f"  {nm} × {sym}: " + " / ".join(parts))
    # 指標
    print("\n【経済指標】発表された変化と、為替の変化の相関 r(t値)。同時=発表の前の日の正午→発表日の正午")
    for nm, (sid, kind) in INDIC.items():
        rows = con.execute("SELECT period, released, value FROM corr_release WHERE series=? ORDER BY period", (sid,)).fetchall()
        if len(rows) < 50:
            print(f"  {nm}: データがありません(python corr.py fetch)")
            continue
        val = np.array([r[2] for r in rows])
        rel = np.array([r[1] for r in rows], dtype="datetime64[D]")
        chg = np.r_[np.nan, np.diff(val) if kind == "diff" else np.diff(val) / val[:-1] * 100]
        for sym in SYMS:
            days, lp, hs = fxd[sym]
            i0 = np.searchsorted(days, rel, side="left")          # 発表日(またはその次の為替の日)の正午
            ok = (i0 >= 1) & (i0 + 5 < len(days))
            same = np.full(len(rel), np.nan)
            n1 = np.full(len(rel), np.nan)
            n5 = np.full(len(rel), np.nan)
            same[ok] = lp[i0[ok]] - lp[i0[ok] - 1]
            n1[ok] = lp[i0[ok] + 1] - lp[i0[ok]]
            n5[ok] = lp[i0[ok] + 5] - lp[i0[ok]]
            parts = []
            for lab, y in (("同時", same), ("1日後", n1), ("5日後", n5)):
                res = []
                for p in PERIODS:
                    m = period_mask(rel, p)
                    res.append(corr_t(chg[m], y[m]))
                parts.append(lab + " " + " / ".join(f"{r:+.2f}({t:+.1f})" for r, n, t in res))
                if lab != "同時":
                    leads.append((nm, lab, sym, res, ("指標", sid, kind, rel, chg, i0, 1 if lab == "1日後" else 5)))
            print(f"  {nm} × {sym}: " + " | ".join(parts))
    # 先行する相関のまとめ
    print("\n【先行する相関】3つの期間とも同じ符号で|t|≥2なら「残った」")
    n_tests = len(leads)
    surv = []
    for nm, lab, sym, res, info in leads:
        ts_ = [t for r, n, t in res]
        ok = all(np.isfinite(ts_)) and (all(t >= 2 for t in ts_) or all(t <= -2 for t in ts_))
        if ok:
            surv.append((nm, lab, sym, res, info))
    big = sum(1 for _, _, _, res, _ in leads for r, n, t in res if np.isfinite(t) and abs(t) >= 2)
    tot = sum(1 for _, _, _, res, _ in leads for r, n, t in res if np.isfinite(t))
    print(f"  先行する相関 {n_tests}通り×3期間のうち |t|≥2: {big}/{tot}(偶然の目安 約{tot * 0.0455:.0f})。残った: {len(surv)}通り")
    for nm, lab, sym, res, info in sorted(leads, key=lambda z: -min(abs(t) if np.isfinite(t) else 0 for _, _, t in z[3]))[:15]:
        print(f"  {nm} {lab} → {sym}: " + " / ".join(f"{r:+.3f}(t{t:+.1f}, {n}回)" for r, n, t in res)
              + ("  ← 残った" if any(s[:3] == (nm, lab, sym) for s in surv) else ""))
    # 残ったものの売買
    if surv:
        print("\n【残った先行する相関の売買】(2003〜2011年の符号の向き。コスト込み、スワップなし)")
    for nm, lab, sym, res, info in surv:
        sign = 1 if res[0][0] > 0 else -1
        days, lp, hs = fxd[sym]
        parts = []
        if info[0] == "指標":
            _, sid, kind, rel, chg, i0, h = info
            for p in PERIODS:
                m = period_mask(rel, p) & (i0 >= 1) & (i0 + h < len(days)) & np.isfinite(chg)
                pos = sign * np.sign(chg[m])
                rr = pos * (lp[i0[m] + h] - lp[i0[m]]) - (pos != 0) * 2 * hs[i0[m]]
                parts.append(f"{p[0]} {line(rr[pos != 0])}")
        else:
            _, sid, kind, where = info
            sd, sv = load_series(con, sid)
            if info[0] == "日":
                k = known_before(sd, days, where)
                dx = change(sv, kind)
                x = np.where(k >= 1, dx[np.maximum(k, 0)], np.nan)
                ret = np.r_[np.diff(lp), np.nan]
                pos = sign * np.sign(np.nan_to_num(x))
                rr = strat(pos, np.nan_to_num(ret), hs)
                for p in PERIODS:
                    m = period_mask(days, p) & np.isfinite(ret)
                    parts.append(f"{p[0]} {line(rr[m])}")
            else:
                weds = weekly_index(days)
                fi = np.searchsorted(days, weds, side="right") - 1
                si = known_before(sd, weds, where)
                ok = (fi >= 0) & (si >= 0)
                fw, sw, wd = lp[fi[ok]], sv[si[ok]], weds[ok]
                fr_next = np.r_[np.diff(fw), np.nan]
                sr = change(sw, kind)
                pos = sign * np.sign(np.nan_to_num(sr))
                rr = strat(pos, np.nan_to_num(fr_next), hs[fi[ok]])
                for p in PERIODS:
                    m = period_mask(wd, p) & np.isfinite(fr_next)
                    parts.append(f"{p[0]} {line(rr[m])}")
        print(f"  {nm} {lab} → {sym}(向き{'+' if sign > 0 else '-'}): " + " | ".join(parts))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"fetch": cmd_fetch, "run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
