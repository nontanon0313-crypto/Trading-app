#!/usr/bin/env python3
"""セクターが強くなる兆候の調査(第1段階。売買の規則はまだ作らない)。

  python sector_study.py fetch      # セクターETF(Yahoo、2025年まで)と経済の指標(FRED)を取得する
  python sector_study.py check      # 取得した銘柄・指標の期間を表示する
  python sector_study.py explore    # 探索期間(米国2000〜2015年、日本はデータのある2008年〜2015年)で測る
  python sector_study.py confirm    # 探索期間で残ったものを、確認期間(2016〜2025年)で確かめる

定義(結果を見る前に固定。README.md の「セクターの兆候の調査」、理由の一覧は sector_drivers.md):
  - 対象: 米国11セクター(SPDRのセクターETF)を S&P500(SPY)と、日本17業種(TOPIX-17のETF 1617〜1633)を TOPIX(1306)と比べる。
    全て配当込み(Yahooの調整後終値)
  - 毎月末に各兆候を2つの状態に分け、その後 1・3・6か月の「セクター − 比べる相手」の上乗せを、状態ごとに平均する。
    差 = (状態Aの平均) − (状態Bの平均)
  - 兆候(月末の時点で分かっている値だけを使う):
      金利 米10年金利の3か月の変化(上昇/低下) / 長短金利差(10年−2年)の3か月の変化、逆転しているか /
      原油(WTI)の3か月の変化 / ドル指数の3か月の変化 / 銅の3か月の変化 /
      景気 シカゴ連銀の景気指数(3か月平均)がプラスか、3か月前より上か、回復期(マイナスだが3か月前より上)か /
      消費者信頼感の3か月の変化 / 失業率の3か月の変化 /
      インフレ 消費者物価の前年比が3か月前より上か / 勢い そのセクターの過去3・6・12か月の上乗せがプラスか /
      日本だけ ドル円の3か月の変化、日本10年金利の3か月の変化
  - 発表の遅れ: 月次の指標(景気・消費者信頼感・失業率・物価・銅・日本10年金利)は、ある月の値をその2か月後の初めから使う。
    日々の市場の値(金利・金利差・原油・ドル・ドル円)はその月末の値を使う
  - 季節性: 月ごとに、その月の1か月の上乗せの平均を、他の月の平均と比べる
  - 大きく動いた日の後: 比べる相手が1日で3%以上動いた日 / セクター自身が比べる相手より1日で4%以上動いた日の後、
    5・20営業日の上乗せの平均(上げた日と下げた日は別に)
  - 意味があるかの判断: 兆候の並びを、時期をずらした(循環させた)もの200回と比べ、差の絶対値が上位5%を上回るものを「探索で残った」とする。
    大きく動いた日は、同じ数のランダムな日200回と比べる。各状態が12か月(回)に満たないものは測らない
  - 確認: 探索で残ったものだけを確認期間で測り、同じ向きか、確認期間でも上位5%を上回るかを示す
  - 記録のない分割(1日で価格が1/k、kは2〜50の整数)は、それより前の価格をkで割って直す(1306.T の2015年1月の1/10など)
  - 組み合わせが多いため、偶然の当たりが混ざる(探索で残るものの約5%は偶然)。確認期間で同じ向きに出るものを重視する
"""
import argparse
import csv
import datetime as dt
import json
import os
import sqlite3
import sys
import time

import numpy as np

import fetch_prices as FP

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = FP.DB_PATH
US = {"XLK": "情報技術", "XLF": "金融", "XLE": "エネルギー", "XLV": "ヘルスケア", "XLY": "一般消費財",
      "XLP": "生活必需品", "XLI": "資本財", "XLB": "素材", "XLU": "公益", "XLRE": "不動産", "XLC": "通信サービス"}
JP = {"1617.T": "食品", "1618.T": "エネルギー資源", "1619.T": "建設・資材", "1620.T": "素材・化学", "1621.T": "医薬品",
      "1622.T": "自動車・輸送機", "1623.T": "鉄鋼・非鉄", "1624.T": "機械", "1625.T": "電機・精密",
      "1626.T": "情報通信・サービス", "1627.T": "電力・ガス", "1628.T": "運輸・物流", "1629.T": "商社・卸売",
      "1630.T": "小売", "1631.T": "銀行", "1632.T": "金融(除く銀行)", "1633.T": "不動産"}
BENCH = {"US": "SPY", "JP": "1306.T"}
YAHOO_EXTRA = ["SPY", "1306.T", "DX-Y.NYB", "JPY=X"]
# FREDの系列: (名前, 系列ID, 月次か)
FRED = [("DGS10", "DGS10", False), ("T10Y2Y", "T10Y2Y", False), ("OIL", "DCOILWTICO", False),
        ("COPPER", "PCOPPUSDM", True), ("CFNAI", "CFNAI", True), ("UMCSENT", "UMCSENT", True),
        ("UNRATE", "UNRATE", True), ("CPI", "CPIAUCSL", True), ("JGB10", "IRLTLT01JPM156N", True)]
PERIODS = {"explore": ("2000-01", "2015-12"), "confirm": ("2016-01", "2025-12")}
HORIZONS = (1, 3, 6)
TRIALS = 200
SEED = 0
MIN_N = 12
SHOCK_BENCH = 0.03
SHOCK_SECTOR = 0.04
EVENT_H = (5, 20)
OUT = os.path.join(HERE, "results")


# ---------------- 取得 ----------------
def cmd_fetch(_a):
    import fetch_rates as FR
    con = FP.open_db()
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    ng = []
    syms = list(US) + list(JP) + YAHOO_EXTRA
    for i, s in enumerate(syms, 1):
        if s == "JPY=X" and con.execute("SELECT COUNT(*) FROM bars WHERE symbol='JPY=X'").fetchone()[0]:
            print(f"[{i}/{len(syms)}] {s}: 取得済み(最終テスト用の行を残すため取り直さない)")
            continue
        try:
            raw = FP.http_get(FP.url_for(s))
            rows, ev, _o = FP.parse(raw) if raw else ([], [], 0)
            FP.save(con, s, rows, ev, "ok" if rows else "empty")
            print(f"[{i}/{len(syms)}] {s}: {len(rows)}行 {rows[0][0] if rows else '-'}〜{rows[-1][0] if rows else '-'}")
        except Exception as e:  # noqa
            ng.append(s)
            print(f"[{i}/{len(syms)}] {s}: 失敗 {e}")
        time.sleep(FP.WAIT)
    for name, sid, _m in FRED:
        try:
            obs = [(d, v) for d, v in FR.fetch(sid) if d <= "2025-12-31"]
            with con:
                con.execute("DELETE FROM macro WHERE series=?", ("F:" + name,))
                con.executemany("INSERT INTO macro VALUES(?,?,?)", [("F:" + name, d, v) for d, v in obs])
            print(f"{name}({sid}): {len(obs)}件 {obs[0][0] if obs else '-'}〜{obs[-1][0] if obs else '-'}")
        except Exception as e:  # noqa
            ng.append(name)
            print(f"{name}({sid}): 失敗 {e}")
    print("完了" + (f" / 失敗 {' '.join(ng)}(もう一度 fetch で取り直します)" if ng else ""))
    return 0 if not ng else 1


# ---------------- 月次のデータ ----------------
def months(a="1990-01", b="2025-12"):
    y, m = int(a[:4]), int(a[5:])
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def fix_splits(v):
    """記録のない分割(や併合)を直す。1日で価格が 1/k(または k 倍)になり、k が2〜50の整数に近い(5%以内)日は、
    分割とみなして、それより前の価格を k で割る(併合なら掛ける)。戻り値: (直した価格, [(位置, k)])"""
    v = v.copy()
    out = []
    for i in range(1, len(v)):
        r = v[i] / v[i - 1]
        for k in range(2, 51):
            if abs(r * k - 1) < 0.05:
                v[:i] /= k
                out.append((i, k))
                break
            if abs(r / k - 1) < 0.05:
                v[:i] *= k
                out.append((i, 1.0 / k))
                break
    return v, out


class Store:
    """月末の値(配当込みの価格・市場の値)と、月次の指標(発表の遅れを入れた値)"""

    def __init__(self, con, end="2025-12-31"):
        self.M = months()
        self.mi = {m: i for i, m in enumerate(self.M)}
        n = len(self.M)
        self.tr, self.daily, self.fixed = {}, {}, {}
        for s in list(US) + list(JP) + list(BENCH.values()):
            rows = con.execute("SELECT date, adjclose FROM bars WHERE symbol=? AND date<=? AND adjclose>0 "
                               "ORDER BY date", (s, end)).fetchall()
            if rows:
                ds = [d for d, _ in rows]
                v, fixed = fix_splits(np.array([x for _, x in rows], float))
                self.fixed[s] = [(ds[i], k) for i, k in fixed]
                self.daily[s] = (ds, v)
                self.tr[s] = self._month_end(list(zip(ds, v)), n)
        self.mk = {}
        for s, name in (("DX-Y.NYB", "DOLLAR"), ("JPY=X", "USDJPY")):
            rows = con.execute("SELECT date, close FROM bars WHERE symbol=? AND date<=? AND close>0 ORDER BY date",
                               (s, end)).fetchall()
            self.mk[name] = self._month_end(rows, n)
        self.mo = {}
        for name, _sid, monthly in FRED:
            try:
                rows = con.execute("SELECT date, value FROM macro WHERE series=? AND date<=? ORDER BY date",
                                   ("F:" + name, end)).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if monthly:
                a = np.full(n, np.nan)
                for d, v in rows:
                    if d[:7] in self.mi:
                        a[self.mi[d[:7]]] = v
                self.mo[name] = a          # その月の値(使えるのは2か月後の初めから)
            else:
                self.mk[name] = self._month_end(rows, n)

    def _month_end(self, rows, n):
        a = np.full(n, np.nan)
        for d, v in rows:                  # 日付順なので、月の最後の値が残る
            if d[:7] in self.mi:
                a[self.mi[d[:7]]] = v
        return a

    def usable(self, name):
        """月末 i の時点で使える月次の指標の値。ある月の値は2か月後の初めから使うため、月末 i では i−2 月の値"""
        a = self.mo[name]
        out = np.full(len(a), np.nan)
        out[2:] = a[:-2]
        return out


def chg(a, k=3):
    out = np.full(len(a), np.nan)
    out[k:] = a[k:] - a[:-k]
    return out


def state_up(x):
    """x > 0 を True、x <= 0 を False、分からない時は None(NaN)の配列で返す"""
    s = np.where(np.isnan(x), np.nan, (x > 0).astype(float))
    return s


def signals(st, market):
    """兆候の名前 → (状態の配列(1=状態A, 0=状態B, NaN=不明), 状態Aの名前, 状態Bの名前)。セクターによらない兆候"""
    sig = {}
    up = ("上昇", "低下")
    sig["米10年金利"] = (state_up(chg(st.mk["DGS10"])), *up)
    sig["長短金利差"] = (state_up(chg(st.mk["T10Y2Y"])), "拡大", "縮小")
    sig["金利差の逆転"] = (np.where(np.isnan(st.mk["T10Y2Y"]), np.nan, (st.mk["T10Y2Y"] < 0).astype(float)),
                      "逆転している", "していない")
    sig["原油"] = (state_up(chg(np.log(st.mk["OIL"].clip(min=0.01)))), *up)
    sig["ドル指数"] = (state_up(chg(np.log(st.mk["DOLLAR"]))), "ドル高", "ドル安")
    sig["銅"] = (state_up(chg(np.log(st.usable("COPPER")))), *up)
    cf = st.usable("CFNAI")
    ma3 = np.full(len(cf), np.nan)
    ma3[2:] = (cf[2:] + cf[1:-1] + cf[:-2]) / 3
    sig["景気の水準"] = (state_up(ma3), "拡大(プラス)", "縮小(マイナス)")
    sig["景気の勢い"] = (state_up(chg(ma3)), "良くなっている", "悪くなっている")
    c3 = chg(ma3)
    sig["景気の回復期"] = (np.where(np.isnan(ma3) | np.isnan(c3), np.nan, ((ma3 <= 0) & (c3 > 0)).astype(float)),
                      "回復期(縮小だが良くなっている)", "それ以外")
    sig["消費者信頼感"] = (state_up(chg(st.usable("UMCSENT"))), "改善", "悪化")
    sig["失業率"] = (state_up(chg(st.usable("UNRATE"))), "上昇(悪化)", "低下(改善)")
    cpi = st.usable("CPI")
    yoy = np.full(len(cpi), np.nan)
    yoy[12:] = cpi[12:] / cpi[:-12] - 1
    sig["インフレ"] = (state_up(chg(yoy)), "加速", "減速")
    if market == "JP":
        sig["ドル円"] = (state_up(chg(np.log(st.mk["USDJPY"]))), "円安", "円高")
        sig["日本10年金利"] = (state_up(chg(st.usable("JGB10"))), *up)
    return sig


def excess_fwd(st, s, b, h):
    """月末 i から h か月の上乗せ(セクター − 比べる相手)"""
    a, c = st.tr[s], st.tr[b]
    out = np.full(len(a), np.nan)
    out[:-h] = (a[h:] / a[:-h]) - (c[h:] / c[:-h])
    return out


def excess_past(st, s, b, k):
    a, c = st.tr[s], st.tr[b]
    out = np.full(len(a), np.nan)
    out[k:] = (a[k:] / a[:-k]) - (c[k:] / c[:-k])
    return out


def diff_stat(state, y):
    m = ~np.isnan(state) & ~np.isnan(y)
    a, b = y[m & (state == 1)], y[m & (state == 0)]
    if len(a) < MIN_N or len(b) < MIN_N:
        return None
    return float(a.mean() - b.mean()), float(a.mean()), float(b.mean()), len(a), len(b)


def shift_test(state, y, rng, trials=TRIALS):
    """兆候の並びを循環させた200回の |差| の上位5%(95パーセンタイル)"""
    m = ~np.isnan(state) & ~np.isnan(y)
    s, v = state[m], y[m]
    n = len(s)
    if n < 2 * MIN_N + 2:
        return None
    out = []
    for _ in range(trials):
        k = int(rng.integers(MIN_N, n - MIN_N))
        r = np.roll(s, k)
        a, b = v[r == 1], v[r == 0]
        if len(a) < 2 or len(b) < 2:
            continue
        out.append(abs(a.mean() - b.mean()))
    return float(np.percentile(out, 95)) if out else None


def period_mask(st, period, h):
    a, b = PERIODS[period]
    ia, ib = st.mi[a], st.mi[b]
    m = np.zeros(len(st.M), bool)
    m[ia:ib - h + 1] = True          # h か月後が期間の終わりを超えない月末だけ
    return m


def study(st, period, only=None):
    """月末の兆候。戻り値: 行の一覧"""
    rng = np.random.default_rng(SEED)
    rows = []
    for market, secs in (("US", US), ("JP", JP)):
        b = BENCH[market]
        if b not in st.tr:
            continue
        base = signals(st, market)
        for s, sname in secs.items():
            if s not in st.tr:
                continue
            sig = dict(base)
            for k in (3, 6, 12):
                sig[f"勢い{k}か月"] = (state_up(excess_past(st, s, b, k)), "強い", "弱い")
            for gname, (state, na, nb) in sig.items():
                for h in HORIZONS:
                    key = (market, s, gname, h)
                    if only is not None and key not in only:
                        continue
                    y = excess_fwd(st, s, b, h)
                    y = np.where(period_mask(st, period, h), y, np.nan)
                    d = diff_stat(state, y)
                    if d is None:
                        continue
                    thr = shift_test(state, y, rng)
                    if thr is None:
                        continue
                    rows.append({"市場": market, "銘柄": s, "セクター": sname, "兆候": gname, "期間(か月)": h,
                                 "状態A": na, "状態B": nb, "差%": 100 * d[0], "A平均%": 100 * d[1],
                                 "B平均%": 100 * d[2], "A数": d[3], "B数": d[4], "上位5%": 100 * thr,
                                 "残る": abs(d[0]) > thr})
    return rows


def seasonal(st, period):
    rng = np.random.default_rng(SEED)
    rows = []
    for market, secs in (("US", US), ("JP", JP)):
        b = BENCH[market]
        if b not in st.tr:
            continue
        mon = np.array([int(m[5:]) for m in st.M])
        for s, sname in secs.items():
            if s not in st.tr:
                continue
            y = np.where(period_mask(st, period, 1), excess_fwd(st, s, b, 1), np.nan)
            for mo in range(1, 13):
                state = np.where(np.isnan(y), np.nan, ((mon % 12) + 1 == mo).astype(float))   # 月末の翌月が mo
                a, bb = y[state == 1], y[state == 0]
                if len(a) < 6:
                    continue
                d = a.mean() - bb.mean()
                thr = shift_test(state, y, rng)
                rows.append({"市場": market, "銘柄": s, "セクター": sname, "月": mo, "差%": 100 * d,
                             "その月の平均%": 100 * a.mean(), "回数": len(a), "上位5%": 100 * (thr or np.nan),
                             "残る": thr is not None and abs(d) > thr})
    return rows


def shocks(st, period):
    """大きく動いた日の後の上乗せ"""
    rng = np.random.default_rng(SEED)
    a, b = PERIODS[period]
    rows = []
    for market, secs in (("US", US), ("JP", JP)):
        bs = BENCH[market]
        if bs not in st.daily:
            continue
        bd, bv = st.daily[bs]
        bi = {d: i for i, d in enumerate(bd)}
        for s, sname in secs.items():
            if s not in st.daily:
                continue
            sd, sv = st.daily[s]
            common = [d for d in sd if d in bi]
            si = {d: i for i, d in enumerate(sd)}
            S = np.array([sv[si[d]] for d in common])
            B = np.array([bv[bi[d]] for d in common])
            dates = np.array(common)
            rb = np.r_[np.nan, B[1:] / B[:-1] - 1]
            rs = np.r_[np.nan, S[1:] / S[:-1] - 1]
            for h in EVENT_H:
                fwd = np.full(len(S), np.nan)
                fwd[:-h] = (S[h:] / S[:-h]) - (B[h:] / B[:-h])
                inside = (dates >= a + "-01") & (dates <= b + "-31")
                inside[len(S) - h:] = False
                ends = np.zeros(len(S), bool)
                ends[:len(S) - h] = dates[h:] <= b + "-31"
                ok = inside & ends & ~np.isnan(fwd)
                pool = np.where(ok)[0]
                for kind, ev in (("相手が3%以上上げた日", rb >= SHOCK_BENCH), ("相手が3%以上下げた日", rb <= -SHOCK_BENCH),
                                 ("セクターが4%以上上回った日", rs - rb >= SHOCK_SECTOR),
                                 ("セクターが4%以上下回った日", rs - rb <= -SHOCK_SECTOR)):
                    idx = np.where(ok & np.nan_to_num(ev, nan=False).astype(bool))[0]
                    if len(idx) < MIN_N or len(pool) <= len(idx):
                        continue
                    m = float(fwd[idx].mean())
                    rnd = np.array([fwd[rng.choice(pool, size=len(idx), replace=False)].mean() for _ in range(TRIALS)])
                    lo, hi = np.percentile(rnd, 2.5), np.percentile(rnd, 97.5)
                    rows.append({"市場": market, "銘柄": s, "セクター": sname, "出来事": kind, "営業日": h,
                                 "回数": len(idx), "平均%": 100 * m, "ランダム中央%": 100 * float(np.median(rnd)),
                                 "ランダム下2.5%": 100 * lo, "ランダム上2.5%": 100 * hi, "残る": m < lo or m > hi})
    return rows


def save_csv(path, rows):
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def show_signals(rows, title, limit=60):
    kept = sorted([r for r in rows if r["残る"]], key=lambda r: -abs(r["差%"]))
    print(f"\n{title}: 測った数 {len(rows)} / 残ったもの {len(kept)}(偶然でも約{len(rows) * 0.05:.0f}個は残る)")
    for r in kept[:limit]:
        a = r["状態A"] if r["差%"] > 0 else r["状態B"]
        print(f"  {r['市場']} {r['セクター']:<10} {r['兆候']:<10} {r['期間(か月)']}か月: 「{a}」の時に強い "
              f"差 {abs(r['差%']):5.2f}%(上位5% {r['上位5%']:.2f}%)")


def cmd_check(a):
    con = sqlite3.connect(a.db)
    st = Store(con)
    for s, f in st.fixed.items():
        for d, k in f:
            print(f"[記録のない分割を直しました] {s} {d}: 1株 → {k:g}株とみなす")
    for s in list(US) + list(JP) + YAHOO_EXTRA:
        r = con.execute("SELECT COUNT(*), MIN(date), MAX(date) FROM bars WHERE symbol=?", (s,)).fetchone()
        print(f"{s:<9} {US.get(s) or JP.get(s) or '':<12} {r[0]:6d}行 {r[1] or '-'}〜{r[2] or '-'}")
    for name, sid, _m in FRED:
        try:
            r = con.execute("SELECT COUNT(*), MIN(date), MAX(date) FROM macro WHERE series=?", ("F:" + name,)).fetchone()
        except sqlite3.OperationalError:
            r = (0, None, None)
        print(f"{name:<9} {sid:<18} {r[0]:6d}件 {r[1] or '-'}〜{r[2] or '-'}")
    return 0


def run_all(db, period, only=None):
    con = sqlite3.connect(db)
    st = Store(con)
    return study(st, period, only), seasonal(st, period), shocks(st, period)


def cmd_explore(a):
    sig, sea, sho = run_all(a.db, "explore")
    show_signals(sig, "月末の兆候(探索期間)")
    ks = [r for r in sea if r["残る"]]
    print(f"\n季節性(探索期間): 測った数 {len(sea)} / 残ったもの {len(ks)}")
    for r in sorted(ks, key=lambda r: -abs(r["差%"])):
        print(f"  {r['市場']} {r['セクター']:<10} {r['月']:2d}月: 他の月より {r['差%']:+.2f}%(その月の平均 {r['その月の平均%']:+.2f}%、{r['回数']}回)")
    kh = [r for r in sho if r["残る"]]
    print(f"\n大きく動いた日の後(探索期間): 測った数 {len(sho)} / 残ったもの {len(kh)}")
    for r in sorted(kh, key=lambda r: -abs(r["平均%"] - r["ランダム中央%"])):
        print(f"  {r['市場']} {r['セクター']:<10} {r['出来事']} の後 {r['営業日']}日: 平均 {r['平均%']:+.2f}%"
              f"(ランダム {r['ランダム中央%']:+.2f}%、{r['回数']}回)")
    save_csv(os.path.join(OUT, "sector_signals_explore.csv"), sig)
    save_csv(os.path.join(OUT, "sector_seasonal_explore.csv"), sea)
    save_csv(os.path.join(OUT, "sector_shocks_explore.csv"), sho)
    keep = {"兆候": [[r["市場"], r["銘柄"], r["兆候"], r["期間(か月)"], r["差%"]] for r in sig if r["残る"]],
            "季節性": [[r["市場"], r["銘柄"], r["月"], r["差%"]] for r in ks],
            "大きく動いた日": [[r["市場"], r["銘柄"], r["出来事"], r["営業日"], r["平均%"] - r["ランダム中央%"]] for r in kh]}
    json.dump(keep, open(os.path.join(OUT, "sector_explore_kept.json"), "w", encoding="utf-8"), ensure_ascii=False)
    return 0


def cmd_confirm(a):
    p = os.path.join(OUT, "sector_explore_kept.json")
    if not os.path.exists(p):
        print("先に explore を実行してください")
        return 1
    keep = json.load(open(p, encoding="utf-8"))
    only = {(m, s, g, int(h)) for m, s, g, h, _d in keep["兆候"]}
    sign = {(m, s, g, int(h)): d for m, s, g, h, d in keep["兆候"]}
    sig, sea, sho = run_all(a.db, "confirm", only)
    same = [r for r in sig if np.sign(r["差%"]) == np.sign(sign[(r["市場"], r["銘柄"], r["兆候"], r["期間(か月)"])])]
    strong = [r for r in same if r["残る"]]
    print(f"月末の兆候: 探索で残った {len(only)} / 確認期間で測れた {len(sig)} / 同じ向き {len(same)}"
          f"(偶然なら約半分) / 同じ向きで上位5%も上回る {len(strong)}")
    for r in sorted(same, key=lambda r: (-r["残る"], -abs(r["差%"]))):
        a_, b_ = (r["状態A"], r["状態B"]) if r["差%"] > 0 else (r["状態B"], r["状態A"])
        print(f"  {'◎' if r['残る'] else '○'} {r['市場']} {r['セクター']:<10} {r['兆候']:<10} {r['期間(か月)']}か月: "
              f"「{a_}」の時に強い 差 {abs(r['差%']):5.2f}%(探索 {abs(sign[(r['市場'], r['銘柄'], r['兆候'], r['期間(か月)'])]):.2f}%)")
    ks = {(m, s, int(mo)): d for m, s, mo, d in keep["季節性"]}
    sea2 = [r for r in sea if (r["市場"], r["銘柄"], r["月"]) in ks]
    s_same = [r for r in sea2 if np.sign(r["差%"]) == np.sign(ks[(r["市場"], r["銘柄"], r["月"])])]
    print(f"\n季節性: 探索で残った {len(ks)} / 同じ向き {len(s_same)}")
    for r in s_same:
        print(f"  {'◎' if r['残る'] else '○'} {r['市場']} {r['セクター']:<10} {r['月']:2d}月: {r['差%']:+.2f}%"
              f"(探索 {ks[(r['市場'], r['銘柄'], r['月'])]:+.2f}%)")
    kh = {(m, s, e, int(h)): d for m, s, e, h, d in keep["大きく動いた日"]}
    sho2 = [r for r in sho if (r["市場"], r["銘柄"], r["出来事"], r["営業日"]) in kh]
    h_same = [r for r in sho2 if np.sign(r["平均%"] - r["ランダム中央%"]) == np.sign(kh[(r["市場"], r["銘柄"], r["出来事"], r["営業日"])])]
    print(f"\n大きく動いた日の後: 探索で残った {len(kh)} / 確認期間で測れた {len(sho2)} / 同じ向き {len(h_same)}")
    for r in h_same:
        print(f"  {'◎' if r['残る'] else '○'} {r['市場']} {r['セクター']:<10} {r['出来事']} の後 {r['営業日']}日: "
              f"{r['平均%']:+.2f}%(ランダム {r['ランダム中央%']:+.2f}%、{r['回数']}回)")
    save_csv(os.path.join(OUT, "sector_signals_confirm.csv"), sig)
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["fetch", "check", "explore", "confirm"])
    p.add_argument("--db", default=DB_PATH)
    a = p.parse_args()
    return {"fetch": cmd_fetch, "check": cmd_check, "explore": cmd_explore, "confirm": cmd_confirm}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
