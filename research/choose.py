#!/usr/bin/env python3
"""自動売買に組み込む候補の選定。残った2つの手法の設定を全て同じ条件で比べ、最も良いものを選ぶ。

  python choose.py run           # 2021〜2023年(探索)と2024〜2025年(確認)
  python choose.py run --old     # 2003〜2011年と2012〜2020年(1時間足が揃ってから)

定義(結果を見る前に固定):
  - データ: 1時間足から作った日足(NY市場の終了で区切る)。6組。約定は trades.py の exec_view と同じ
    (その日の売買禁止でない最初の1時間足の始値=通常9時の中値)。コストはOANDAプロコースのスプレッドの半分を、売買のたびに払う。
  - スワップの向き: 約定する日の前月の3か月金利(OECD、carry_trend.pyと同じ)で、金利の高い通貨を買う向き。
  - 手法A: 日足の包み足(元の向き)で、スワップの向きと同じものだけ。合図の次の日に約定。保有中の新しい合図は無視。
      決済: ヒゲ(反対側へのヒゲでのブレイク) / 実体(反対側への実体でのブレイク) / 1日・2日・3日・6日の保有(決まった日数)。
      ブレイクでの決済は trades.py の simulate と同じ(禁止時A: 決済の日が売買禁止でもその日の約定価格で決済)。
  - 手法B: スワップの向きに常に保有。量の重み:
      調整なし(重み1) / 荒さで調整(重み=直近252日の「直近60日の日次の値動きの標準偏差」の中央値÷直近60日の標準偏差、上限2または3。
      計算できない最初の期間は1)。重みの見直し: 毎日 / 5営業日ごと / 月初。重みや向きを変えた分のコストを払う。
      売買禁止の日は量を変えない。
  - 損益: 1組あたり資金の6分の1を重み1とした日次の収益率(6組の平均)。スワップは、保有量×金利差×暦日数/365。
  - 選び方(結果を見る前に決めた規則):
      手法Aは、探索期間のスワップなしのシャープが最も高い決済(売買のタイミングの良さで選ぶ)。
      手法Bは、探索期間のスワップありのシャープが最も高い設定(スワップを受け取ること自体が目的のため)。
      選んだ設定の確認期間の成績と、AとBを同時に持った場合(収益を足し合わせる)も出す。
  - 複利の利回り: 年率から、1か月・1日(365日)・1時間(365日×24時間)あたりに換算。
出力: 画面への要約。
"""
import argparse
import sqlite3
import sys
import time

import numpy as np

import carry_trend as CT
import patterns as P
import research as R
import trades as TR

SIG = {nm: fn for nm, _, _, fn in P.SIGNALS}
A_EXITS = ("ヒゲ", "実体", 1, 2, 3, 6)
B_SETS = [("調整なし", None, None)] + [(f"荒さで調整(見直し{f}・上限{c})", f, c)
                                      for f in ("毎日", "5営業日ごと", "月初") for c in (2, 3)]


def carry_sign(rates, sym, ym):
    b, q = CT.PAIR_CCY[sym]
    out = np.zeros(len(ym), dtype=np.int64)
    for i, m in enumerate(ym):
        rb, rq = CT.rate_at(rates, b, int(m)), CT.rate_at(rates, q, int(m))
        if rb is not None and rq is not None and rb != rq:
            out[i] = 1 if rb > rq else -1
    return out


def rate_diff(rates, sym, ym):
    b, q = CT.PAIR_CCY[sym]
    out = np.zeros(len(ym))
    for i, m in enumerate(ym):
        rb, rq = CT.rate_at(rates, b, int(m)), CT.rate_at(rates, q, int(m))
        if rb is not None and rq is not None:
            out[i] = (rb - rq) / 100
    return out


def daily_series(pos, mid, hs, diff, cal):
    """pos[i]: 約定iから約定i+1まで持つ量(符号つき)。戻り値: (スワップなし, スワップあり) の日次収益(長さn、先頭0)"""
    n = len(mid)
    ret = np.r_[0.0, mid[1:] / mid[:-1] - 1]
    held = np.r_[0.0, pos[:-1]]
    chg = np.abs(np.diff(np.r_[0.0, pos]))
    r = held * ret - chg * hs / mid
    sw = r + held * np.r_[0.0, diff[:-1]] * cal / 365
    return r, sw


def a_positions(cx, tm, sig_long, sig_short, cs, ex):
    n = len(tm["mid"])
    ban = tm["ban"]
    # スワップの向きと同じ合図だけ(約定する日=合図の次の日の向き)
    cnext = np.r_[cs[1:], 0]
    long = sig_long & (cnext == 1)
    short = sig_short & (cnext == -1)
    pos = np.zeros(n)
    if ex in ("ヒゲ", "実体"):
        up, dn = cx.brk[ex]
        tr = TR.simulate(long, short, dn, up, ban, TR.next_ok(ban), np.zeros(n, bool), "A", n)
        for d, e, x, _, _ in tr:
            pos[e:x] = d
    else:
        i = 0
        while i < n - 1:
            if (long[i] or short[i]) and not (long[i] and short[i]) and not ban[i + 1]:
                e = i + 1
                x = min(e + ex, n - 1)
                pos[e:x] = 1 if long[i] else -1
                i = x - 1
            i += 1
    return pos


def b_positions(tm, cs, ym, freq, cap):
    mid = tm["mid"]
    n = len(mid)
    pos = cs.astype(float).copy()
    if freq is None:
        return hold_on_ban(pos, tm["ban"])
    ret = np.r_[0.0, mid[1:] / mid[:-1] - 1]
    sig = np.full(n, np.nan)
    for i in range(61, n):
        sig[i] = ret[i - 60:i].std(ddof=1)
    w = np.ones(n)
    last = 1.0
    for i in range(n):
        new_period = freq == "毎日" or (freq == "5営業日ごと" and i % 5 == 0) or (freq == "月初" and (i == 0 or ym[i] != ym[i - 1]))
        if new_period:
            past = sig[max(0, i - 252):i]
            past = past[np.isfinite(past)]
            if len(past) >= 20 and np.isfinite(sig[i]) and sig[i] > 0:
                last = float(np.clip(np.median(past) / sig[i], 0, cap))
        w[i] = last
    return hold_on_ban(pos * w, tm["ban"])


def hold_on_ban(pos, ban):
    """売買禁止の日は、量を前の日のままにする"""
    out = pos.copy()
    for i in range(1, len(out)):
        if ban[i]:
            out[i] = out[i - 1]
    return out


def collect(con, t0, t1, rates):
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    out = {}
    for sym in TR.SYMS:
        ts0 = time.time()
        try:
            m = R.load_1m(con, sym, t0, t1, table="h1")
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        bars = {60: R.resample(m, 60), 1440: R.resample(m, 1440)}
        b = bars[1440]
        cx = P.Ctx(b, sym, 1440)
        tm = TR.exec_view(b, 1440, bars, evh)
        _, _, _, _, days = TR.jst_parts(tm["t0"])
        ym = days.astype("datetime64[M]").astype(np.int64)
        dn = days.astype(np.int64)
        cal = np.r_[1.0, np.diff(dn).astype(float)]
        cs = carry_sign(rates, sym, ym)
        diff = rate_diff(rates, sym, ym)
        hs = TR.OANDA[sym] / 2
        lg, sh = SIG["包み足"](cx)
        ser = {}
        for ex in A_EXITS:
            pos = a_positions(cx, tm, lg, sh, cs, ex)
            ser[("A", ex)] = daily_series(pos, tm["mid"], hs, diff, cal)
        for name, f, c in B_SETS:
            pos = b_positions(tm, cs, ym, f, c)
            ser[("B", name)] = daily_series(pos, tm["mid"], hs, diff, cal)
        out[sym] = (dn, ser)
        print(f"  {sym}: 完了 ({time.time() - ts0:.0f}秒)", flush=True)
    return out


def portfolio(data, key, sw):
    allx = np.unique(np.concatenate([d for d, _ in data.values()]))
    tot = np.zeros(len(allx))
    for d, ser in data.values():
        r = ser[key][1 if sw else 0]
        k = np.searchsorted(allx, d)
        tot[k] += r / len(data)
    return allx, tot


def line(s):
    c = s["cagr"]
    m = (1 + c) ** (1 / 12) - 1
    d = (1 + c) ** (1 / 365) - 1
    h = (1 + c) ** (1 / (365 * 24)) - 1
    return (f"年率{c * 100:+.2f}% (1か月{m * 100:+.3f}% 1日{d * 100:+.4f}% 1時間{h * 100:+.5f}%) "
            f"シャープ{s['sharpe']:.2f} 最大下落{s['maxdd'] * 100:.1f}% t{s['t']:.2f}")


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    rates = CT.load_monthly_rates(con)
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        print(f"{per}:", flush=True)
        data = collect(con, t0, t1, rates)
        if not data:
            continue
        res[per] = {}
        keys = [("A", ex) for ex in A_EXITS] + [("B", nm) for nm, _, _ in B_SETS]
        for k in keys:
            for sw in (False, True):
                d, r = portfolio(data, k, sw)
                res[per][(k, sw)] = (d, r, CT.stats(d, r))
    pers = [p for p, _ in TR.PERIODS if p in res]
    if len(pers) < 2:
        print("データが足りません")
        return 1
    ex_p, cf_p = pers
    print("\n【全ての設定】 探索 | 確認(6組の平均、重み1=1組あたり資金の6分の1)")
    for k in [("A", ex) for ex in A_EXITS] + [("B", nm) for nm, _, _ in B_SETS]:
        lab = f"手法A 決済{k[1] if isinstance(k[1], str) else str(k[1]) + '日'}" if k[0] == "A" else f"手法B {k[1]}"
        print(f"  {lab}")
        for sw in (False, True):
            s0, s1 = res[ex_p][(k, sw)][2], res[cf_p][(k, sw)][2]
            print(f"    スワップ{'あり' if sw else 'なし'}: シャープ{s0['sharpe']:.2f} 年率{s0['cagr'] * 100:+.2f}% 最大下落{s0['maxdd'] * 100:.1f}% | "
                  f"シャープ{s1['sharpe']:.2f} 年率{s1['cagr'] * 100:+.2f}% 最大下落{s1['maxdd'] * 100:.1f}%")
    best_a = max([("A", ex) for ex in A_EXITS], key=lambda k: res[ex_p][(k, False)][2]["sharpe"])
    best_b = max([("B", nm) for nm, _, _ in B_SETS], key=lambda k: res[ex_p][(k, True)][2]["sharpe"])
    print("\n【選んだ設定】(規則: Aは探索のスワップなしのシャープ、Bは探索のスワップありのシャープが最も高いもの)")
    print(f"  手法A: 決済 {best_a[1] if isinstance(best_a[1], str) else str(best_a[1]) + '日'}")
    print(f"  手法B: {best_b[1]}")
    for per in pers:
        print(f"\n  ■ {per}")
        for lab, k in (("手法A", best_a), ("手法B", best_b)):
            for sw in (False, True):
                print(f"    {lab} スワップ{'あり' if sw else 'なし'}: {line(res[per][(k, sw)][2])}")
        for sw in (False, True):
            da, ra, _ = res[per][(best_a, sw)]
            db, rb, _ = res[per][(best_b, sw)]
            allx = np.union1d(da, db)
            tot = np.zeros(len(allx))
            tot[np.searchsorted(allx, da)] += ra
            tot[np.searchsorted(allx, db)] += rb
            s = CT.stats(allx, tot)
            ca = np.corrcoef(ra[np.isin(da, db)], rb[np.isin(db, da)])[0, 1]
            print(f"    AとBを同時に スワップ{'あり' if sw else 'なし'}: {line(s)} (AとBの日次の相関{ca:.2f})")
        yrs = res[per][(best_b, True)][2]["years"]
        ya = res[per][(best_a, True)][2]["years"]
        print("    年ごと(スワップあり) A / B: " + "、".join(f"{y}年 {ya.get(y, 0) * 100:+.1f}% / {yrs[y] * 100:+.1f}%" for y in sorted(yrs)))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
