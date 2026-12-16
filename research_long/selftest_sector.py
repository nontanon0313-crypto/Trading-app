#!/usr/bin/env python3
"""セクターの兆候の調査(sector_study.py)の自己テスト。模擬データのみ(通信なし)。

  python selftest_sector.py
"""
import datetime as dt
import os
import sqlite3
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import sector_study as SS

ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


def wdays(start, end):
    out, d = [], dt.date.fromisoformat(start)
    e = dt.date.fromisoformat(end)
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def make_db(path, after2015=1.0, cfnai_last=None):
    """模擬のデータ。仕込んだ関係:
    ・エネルギー(XLE): 月末に原油の3か月の変化が上昇なら、翌月 S&P500 を約+3%上回る(下落なら約−3%)
    ・生活必需品(XLP): 12月に S&P500 を約+3%上回る
    ・公益(XLU): S&P500 が1日で3%以上下げた日の後、5営業日で約+2%上回る
    ・ほかのセクターは関係なし(ばらつきだけ)"""
    g = np.random.default_rng(1)
    days = wdays("1997-01-01", "2025-12-31")
    n = len(days)
    spy = 100 * np.exp(np.cumsum(g.normal(0.0003, 0.012, n)))
    oil = 30 * np.exp(np.cumsum(g.normal(0, 0.03, n)))
    ym = [d[:7] for d in days]
    month_end = {}
    for i, m in enumerate(ym):
        month_end[m] = i
    mkeys = sorted(month_end)
    oil_up = {}
    for k, m in enumerate(mkeys):
        if k >= 3:
            oil_up[m] = oil[month_end[m]] > oil[month_end[mkeys[k - 3]]]
    prev = {mkeys[k]: mkeys[k - 1] for k in range(1, len(mkeys))}
    con = FP.open_db(path)
    con.execute("CREATE TABLE IF NOT EXISTS macro(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    rspy = np.r_[0, np.diff(np.log(spy))]
    shock = np.where(np.r_[0, spy[1:] / spy[:-1] - 1] <= -0.03)[0]

    def put(sym, logext):
        px = spy * np.exp(np.cumsum(logext))
        px = np.where(np.array(days) > "2015-12-31", px * after2015, px)
        FP.save(con, sym, [(d, x, x, x, x, x, 1) for d, x in zip(days, px)], [])

    for s in list(SS.US) + list(SS.JP):
        ext = g.normal(0, 0.006, n)
        if s == "XLE":
            for i, m in enumerate(ym):
                p = prev.get(m)
                if p in oil_up:
                    ext[i] += (0.0015 if oil_up[p] else -0.0015)
        if s == "XLP":
            ext += np.array([0.0015 if m[5:] == "12" else 0.0 for m in ym])
        if s == "XLU":
            for j in shock:
                ext[j + 1:j + 6] += 0.004
        put(s, ext)
    FP.save(con, "SPY", [(d, x, x, x, x, x, 1) for d, x in zip(days, spy)], [])
    tpx = np.where(np.array(days) >= "2015-01-07", spy / 10, spy)          # 記録のない 1/10 の分割
    FP.save(con, "1306.T", [(d, x, x, x, x, x, 1) for d, x in zip(days, tpx)], [])
    FP.save(con, "DX-Y.NYB", [(d, x, x, x, x, x, 1) for d, x in zip(days, 90 * np.exp(np.cumsum(g.normal(0, 0.004, n))))], [])
    FP.save(con, "JPY=X", [(d, x, x, x, x, x, 1) for d, x in zip(days, 110 * np.exp(np.cumsum(g.normal(0, 0.005, n))))], [])
    rows = [("F:OIL", d, float(v)) for d, v in zip(days, oil)]
    rows += [("F:DGS10", d, float(v)) for d, v in zip(days, 4 + np.cumsum(g.normal(0, 0.05, n)))]
    rows += [("F:T10Y2Y", d, float(v)) for d, v in zip(days, 1 + np.cumsum(g.normal(0, 0.03, n)))]
    mons = SS.months("1995-01", "2025-12")
    for name in ("COPPER", "CFNAI", "UMCSENT", "UNRATE", "CPI", "JGB10"):
        base = {"COPPER": 3000, "CFNAI": 0, "UMCSENT": 90, "UNRATE": 5, "CPI": 150, "JGB10": 1}[name]
        v = base + np.cumsum(g.normal(0, 1 if name != "CPI" else 0.3, len(mons)))
        if name == "CPI":
            v = 150 + np.cumsum(np.abs(g.normal(0.3, 0.2, len(mons))))
        if name == "CFNAI" and cfnai_last is not None:
            v[-1] = cfnai_last
        rows += [("F:" + name, m + "-01", float(x)) for m, x in zip(mons, v)]
    with con:
        con.executemany("INSERT OR REPLACE INTO macro VALUES(?,?,?)", rows)
    con.close()


tmp = tempfile.mkdtemp()
pa, pb, pc = (os.path.join(tmp, k, "p.sqlite") for k in "abc")
make_db(pa)
make_db(pb, after2015=1.7)
make_db(pc, cfnai_last=99.0)

st = SS.Store(sqlite3.connect(pa))
# 1) 発表の遅れ: 月次の指標は2か月後の初めから(月末 i では i−2 月の値)
i = st.mi["2010-05"]
expect(st.usable("CFNAI")[i] == st.mo["CFNAI"][st.mi["2010-03"]], "月次の指標: 2010年5月末に使えるのは3月の値")
stc = SS.Store(sqlite3.connect(pc))
expect(np.array_equal(np.nan_to_num(SS.signals(st, "US")["景気の水準"][0][:-2], nan=-1),
                      np.nan_to_num(SS.signals(stc, "US")["景気の水準"][0][:-2], nan=-1)),
       "最後の月の景気の値を変えても、それより前の月末の兆候は変わらない(先の情報を使わない)")
# 1b) 記録のない分割を直す
fx, f = SS.fix_splits(np.array([100.0, 101, 102, 10.25, 10.3, 20.6, 21.0]))
expect([(i, k) for i, k in f] == [(3, 10), (5, 0.5)] and abs(fx[2] / fx[3] - 102 / 102.5) < 1e-9,
       "1日で 1/10(分割)・2倍(併合)になった日を見つけ、前の価格を直す")
fx2, f2 = SS.fix_splits(np.array([100.0, 70, 75, 60]))
expect(f2 == [], "−30%などの普通の大きな動きは直さない")
expect(st.fixed.get("1306.T") and st.fixed["1306.T"][0][1] == 10 and not st.fixed.get("SPY"),
       "TOPIX(1306)の記録のない分割を直す")
jan = [r for r in SS.seasonal(st, "explore") if r["市場"] == "JP" and r["月"] == 1]
expect(jan and max(abs(r["差%"]) for r in jan) < 10, "分割を直すと、日本の1月だけ極端に強いという結果は出ない")

# 2) 上乗せの計算と期間
y = SS.excess_fwd(st, "XLE", "SPY", 3)
k = st.mi["2005-06"]
expect(abs(y[k] - (st.tr["XLE"][k + 3] / st.tr["XLE"][k] - st.tr["SPY"][k + 3] / st.tr["SPY"][k])) < 1e-12,
       "上乗せ = セクターの騰落 − S&P500の騰落(配当込みの値)")
m = SS.period_mask(st, "explore", 6)
expect(m[st.mi["2015-06"]] and not m[st.mi["2015-07"]] and not m[st.mi["1999-12"]],
       "探索期間は、6か月後が2015年12月を超えない月末まで")

# 3) 仕込んだ関係を見つけ、関係のないものはほとんど残らない
sig, sea, sho = SS.run_all(pa, "explore")
hit = [r for r in sig if r["銘柄"] == "XLE" and r["兆候"] == "原油" and r["期間(か月)"] == 1]
expect(hit and hit[0]["残る"] and hit[0]["差%"] > 3, f"エネルギー: 原油が上昇の時に翌月強い(差 {hit[0]['差%']:.2f}%)" if hit else "なし")
noise = [r for r in sig if r["銘柄"] not in ("XLE",) and r["兆候"] != "原油"]
rate = sum(r["残る"] for r in noise) / max(1, len(noise))
expect(rate < 0.12, f"関係のない組み合わせで残る割合 {100 * rate:.1f}%(偶然の約5%前後)")
dec = [r for r in sea if r["銘柄"] == "XLP" and r["月"] == 12]
expect(dec and dec[0]["残る"] and dec[0]["差%"] > 2, "季節性: 生活必需品の12月")
u = [r for r in sho if r["銘柄"] == "XLU" and r["出来事"] == "相手が3%以上下げた日" and r["営業日"] == 5]
expect(u and u[0]["残る"] and u[0]["平均%"] > 1, f"大きく下げた日の後: 公益が5日で上回る({u[0]['平均%']:.2f}%、{u[0]['回数']}回)" if u else "なし")
expect(len({r["銘柄"] for r in sig}) == 28, "米国11・日本17の全セクターを測る")

# 4) 2016年以降の価格を変えても、探索期間の結果は同じ
sig2, sea2, sho2 = SS.run_all(pb, "explore")
strip = lambda rows: [{k: (round(v, 9) if isinstance(v, float) else v) for k, v in r.items()} for r in rows]  # noqa: E731
expect(strip(sig) == strip(sig2) and strip(sea) == strip(sea2) and strip(sho) == strip(sho2),
       "2016年以降の価格を変えても、探索期間の結果は同じ")

# 5) 確認: 探索で残ったものだけを測る
only = {(r["市場"], r["銘柄"], r["兆候"], r["期間(か月)"]) for r in sig if r["残る"]}
c = SS.run_all(pa, "confirm", only)[0]
expect(c and all((r["市場"], r["銘柄"], r["兆候"], r["期間(か月)"]) in only for r in c), "確認では探索で残ったものだけを測る")
ce = [r for r in c if r["銘柄"] == "XLE" and r["兆候"] == "原油" and r["期間(か月)"] == 1]
expect(ce and ce[0]["差%"] > 3 and ce[0]["残る"], "仕込んだ関係は確認期間でも同じ向き")

print("自己テスト(セクターの兆候の調査): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
