#!/usr/bin/env python3
"""VIXが落ち着き始めのときだけ持つ(コスト込みの手法として)。

  python vix_filter.py run

定義(ご確認いただいた内容。結果を見る前に固定):
  - 落ち着き始め: 前日のVIX(その日より前で最も新しい値)が、その前20日のVIXの平均より下。vix_study.py と同じ。
  - 設定: 常に持つ / 落ち着き始めのときだけ / VIX<20のときだけ / 落ち着き始め かつ VIX<20 のときだけ。
  - キャリー・長期金利の差・トレンド12か月(FREDの日足、2003〜2025年、longterm.py と同じ向き): 毎日、条件を満たさない日は持たない。
    持つ量が変わるたびにスプレッドの半分を払う(carry_trend.py と同じ計算)。
  - 日足の包み足(スワップの向きだけ・2日で決済、choose.py と同じ。2021〜2025年): 約定する日が条件を満たす合図だけで入る。入った後は2日で決済。
  - 出す数字: 年率(複利)・シャープ・最大下落・切り替え(持つ量が変わった回数、1組あたり年平均)。スワップなし・あり。
  - 偶然の確率(スワップなし): 条件の日の並びを、そのまま60日以上ランダムにずらした200回(持つ日の割合と切り替えの多さは同じ)で、
    実際以上だった割合。「常に持つ」には出さない。
出力: 画面への要約。
"""
import argparse
import sqlite3
import sys

import numpy as np

import carry_trend as CT
import choose as C
import ideas as I
import longterm as LT
import patterns as P
import research as R
import trades as TR
import vix_study as VS

SETS = ("常に持つ", "落ち着き始めのときだけ", "VIX<20のときだけ", "落ち着き始め かつ VIX<20")
NRAND = 200


def masks(vd, vv, days):
    v, avg = VS.prev_vix(vd, vv, days)
    ok = np.isfinite(v)
    calm = np.where(ok & np.isfinite(avg), v < avg, True)
    low = np.where(ok, v < 20, True)
    return {"常に持つ": np.ones(len(days), bool), "落ち着き始めのときだけ": calm, "VIX<20のときだけ": low,
            "落ち着き始め かつ VIX<20": calm & low}


def fred_returns(D, sym, rates, p):
    """日ごとの持つ量pから日次収益(carry_trend.daily_returns と同じ計算)"""
    n = len(p)
    mo, mc, hs = D["mo"], D["mc"], D["hs"]
    pp = np.r_[0.0, p[:-1]]
    r = np.zeros(n)
    r[1:] = pp[1:] * (mo[1:] / mc[:-1] - 1) + p[1:] * (mc[1:] / mo[1:] - 1)
    r -= np.abs(p - pp) * hs
    days = np.r_[0, np.diff(D["ts"]) / 86400.0]
    r += p * CT.rate_diff(D, sym, rates) / 100.0 * days / 365.0
    return r


def shift_mask(m, rng):
    n = len(m)
    k = int(rng.integers(60, max(61, n - 60)))
    return np.roll(m, k)


def period_cells(days, r, periods):
    out = []
    for _, a, b in periods:
        k = (days >= VS.epoch_day(a)) & (days < VS.epoch_day(b))
        s = CT.stats(days[k], r[k])
        out.append((s, k))
    return out


def show(name, days, r, periods, switches, beat=None):
    cells = []
    for (s, k), (p, _, _) in zip(period_cells(days, r, periods), periods):
        b = f" 偶然{beat[p] * 100:.0f}%" if beat and p in beat else ""
        cells.append(f"{s['cagr'] * 100:+.1f}% {s['sharpe']:.2f} {s['maxdd'] * 100:.0f}%{b}")
    print(f"    {name}(切り替え 年{switches:.0f}回): " + " | ".join(cells))


def beat_of(days, r, rl, periods):
    out = {}
    for p, a, b in periods:
        k = (days >= VS.epoch_day(a)) & (days < VS.epoch_day(b))
        act = np.prod(1 + r[k]) - 1
        out[p] = float(np.mean([np.prod(1 + x[k]) - 1 >= act for x in rl]))
    return out


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    vd, vv = CT.load_vix(con)
    data, rates = I.load_fred(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    y10, reer, neer = LT.load_monthly(con, LT.Y10), LT.load_monthly(con, LT.REER), LT.load_monthly(con, LT.NEER)
    rng = np.random.default_rng(17)
    print("【VIXの条件で持つ・持たないを切り替えた手法】年率(複利) シャープ 最大下落。期間: " +
          " | ".join(p for p, _, _ in VS.LONG_PERIODS))
    for kind in ("キャリー", "長期金利の差", "トレンド12か月"):
        print(f"\n■ {kind}")
        base = {}
        for s, D in data.items():
            me, mp = LT.make_signals(D, s, kind, y10, reer, neer, rates)
            _, p = CT.daily_returns(D, s, rates0, me, mp, 1, 0.0)
            day = D["ts"] // 86400
            base[s] = (day, p, masks(vd, vv, day))
        for sw, rt in (("スワップなし", rates0), ("スワップあり", rates)):
            print(f"  [{sw}]")
            for st in SETS:
                ser, sws = {}, []
                for s, (day, p, mk) in base.items():
                    pf = p * mk[st]
                    ser[s] = (day, fred_returns(data[s], s, rt, pf))
                    yrs = (day[-1] - day[0]) / 365.25
                    sws.append(np.sum(np.abs(np.diff(pf)) > 0) / yrs)
                days, pr = CT.portfolio(ser)
                beat = None
                if sw == "スワップなし" and st != "常に持つ":
                    rl = []
                    for _ in range(NRAND):
                        rs = {}
                        for s, (day, p, mk) in base.items():
                            rs[s] = (day, fred_returns(data[s], s, rt, p * shift_mask(mk[st], rng)))
                        rl.append(CT.portfolio(rs)[1])
                    beat = beat_of(days, pr, rl, VS.LONG_PERIODS)
                show(st, days, pr, VS.LONG_PERIODS, float(np.mean(sws)), beat)
    # 日足の包み足
    print("\n■ 日足の包み足(スワップの向きだけ・2日で決済)  期間: " + " | ".join(p for p, _, _ in VS.SHORT_PERIODS))
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    items = {}
    for _, ya, yb in VS.SHORT_PERIODS[1:]:
        t0, t1 = R.epoch(ya, 1, 1), R.epoch(yb, 1, 1)
        for s in TR.SYMS:
            try:
                m = R.load_1m(con, s, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {s}: 飛ばしました({e})", flush=True)
                continue
            bars = {60: R.resample(m, 60), 1440: R.resample(m, 1440)}
            b = bars[1440]
            cx = P.Ctx(b, s, 1440)
            tm = TR.exec_view(b, 1440, bars, evh)
            _, _, _, _, dd = TR.jst_parts(tm["t0"])
            ym = dd.astype("datetime64[M]").astype(np.int64)
            dn = dd.astype(np.int64)
            cal = np.r_[1.0, np.diff(dn).astype(float)]
            cs = C.carry_sign(rates, s, ym)
            diff = C.rate_diff(rates, s, ym)
            lg, sh = C.SIG["包み足"](cx)
            items.setdefault(s, []).append((cx, tm, dn, cal, cs, diff, lg, sh, masks(vd, vv, dn)))

    def run_eng(st, shuffle):
        ser = {0: {}, 1: {}}
        sws = []
        for s, parts in items.items():
            dall, r0, r1 = [], [], []
            for cx, tm, dn, cal, cs, diff, lg, sh, mk in parts:
                mm = shift_mask(mk[st], rng) if shuffle else mk[st]
                nxt = np.r_[mm[1:], False]            # 約定する日(合図の次の日)の条件
                pos = C.a_positions(cx, tm, lg & nxt, sh & nxt, cs, 2)
                rn, rs = C.daily_series(pos, tm["mid"], TR.OANDA[s] / 2, diff, cal)
                dall.append(dn), r0.append(rn), r1.append(rs)
                sws.append(np.sum(np.abs(np.diff(pos)) > 0) / max((dn[-1] - dn[0]) / 365.25, 0.1))
            ser[0][s] = (np.concatenate(dall), np.concatenate(r0))
            ser[1][s] = (np.concatenate(dall), np.concatenate(r1))
        return CT.portfolio(ser[0]), CT.portfolio(ser[1]), float(np.mean(sws))

    res = {st: run_eng(st, False) for st in SETS}
    for sw_i, sw in ((0, "スワップなし"), (1, "スワップあり")):
        print(f"  [{sw}]")
        for st in SETS:
            (d0, r0), (d1, r1), swc = res[st]
            d, r = (d0, r0) if sw_i == 0 else (d1, r1)
            beat = None
            if sw_i == 0 and st != "常に持つ":
                rl = [run_eng(st, True)[0][1] for _ in range(NRAND)]
                beat = beat_of(d, r, rl, VS.SHORT_PERIODS)
            show(st, d, r, VS.SHORT_PERIODS, swc, beat)
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
