#!/usr/bin/env python3
"""長い期間の合図(長期金利の差・実質金利の差・割安/割高・組み合わせ)。carry_trend.py と同じ枠組みで測る。

  python longterm.py run      # 先に python fetch_longterm.py run

定義(ご確認いただいた内容。結果を見る前に固定):
  - 価格・約定・コスト・スワップ・収益: carry_trend.py と同じ(FREDの日足=ニューヨーク正午の中値、月末に判断して翌日の値で売買、
    翌月末まで保有、コストはOANDAプロコースのスプレッドの半分を売買のたび、6組に等しく配分、レバレッジなし)。
  - データの遅れ: 月末(月ym)の判断には、前月(ym-1)までの月次の値を使う(公表の遅れのため)。キャリーとトレンドも同じ。
  - 長期金利の差: 10年金利(OECD)の高い通貨を買う向き。
  - 実質金利の差: 物価上昇率の近似 = log(実質実効÷名目実効) の12か月の変化(貿易相手と比べた物価の上がり方)。
    3か月金利 - 物価上昇率 が高い通貨を買う向き。
  - 割安・割高: 割高度 = log(実質実効) - その通貨の過去60か月の log(実質実効) の平均。割高度が低い(より割安な)通貨を買う向き。
  - キャリー: 3か月金利(OECD)の高い通貨を買う向き。 トレンド: 12か月前の月末より高ければ買い。
  - 組み合わせ: キャリー・トレンド・割安/割高・実質金利の差の4つの向きの合計の符号(0なら持たない)。
  - 期間: 2003〜2011年 / 2012〜2020年 / 2021〜2025年。スワップなし・ありの両方。
  - 偶然の確認: 保有する月と銘柄はそのままで、向きだけをランダムにした200回(スワップなし)で、実際以上だった割合。
出力: 画面への要約。
"""
import argparse
import sqlite3
import sys

import numpy as np

import carry_trend as CT
import ideas as I
import research as R

Y10 = {"USD": "IRLTLT01USM156N", "JPY": "IRLTLT01JPM156N", "EUR": "IRLTLT01EZM156N", "GBP": "IRLTLT01GBM156N", "AUD": "IRLTLT01AUM156N"}
REER = {"USD": "RBUSBIS", "JPY": "RBJPBIS", "EUR": "RBXMBIS", "GBP": "RBGBBIS", "AUD": "RBAUBIS"}
NEER = {"USD": "NBUSBIS", "JPY": "NBJPBIS", "EUR": "NBXMBIS", "GBP": "NBGBBIS", "AUD": "NBAUBIS"}
KINDS = ("長期金利の差", "実質金利の差", "割安・割高", "キャリー", "トレンド12か月", "組み合わせ")


def load_monthly(con, sids):
    out = {}
    for cur, sid in sids.items():
        d = {}
        for date, v in con.execute("SELECT date,value FROM macro WHERE series=?", (sid,)):
            d[(int(date[:4]) - 1970) * 12 + int(date[5:7]) - 1] = v
        if not d:
            raise SystemExit(f"{sid} のデータがありません。python fetch_longterm.py run を実行してください")
        out[cur] = d
    return out


def val(d, m):
    """月m以前で最も新しい値(6か月以内)"""
    for k in range(0, 6):
        if m - k in d:
            return d[m - k]
    return None


def scores(cur, m, y10, reer, neer, rates):
    """月mまでの値で、通貨curの各点数。分からなければNone"""
    out = {}
    out["長期金利の差"] = val(y10[cur], m)
    r3 = val(rates.get(cur, {}), m)
    a, b = val(reer[cur], m), val(neer[cur], m)
    a0, b0 = val(reer[cur], m - 12), val(neer[cur], m - 12)
    infl = None
    if None not in (a, b, a0, b0):
        infl = (np.log(a / b) - np.log(a0 / b0)) * 100
    out["実質金利の差"] = (r3 - infl) if (r3 is not None and infl is not None) else None
    hist = [reer[cur][k] for k in range(m - 59, m + 1) if k in reer[cur]]
    out["割安・割高"] = (-(np.log(a) - np.mean(np.log(hist)))) if (a is not None and len(hist) >= 48) else None  # 大きいほど割安
    out["キャリー"] = r3
    return out


def make_signals(D, sym, kind, y10, reer, neer, rates):
    me = CT.month_ends(D["ym"])
    pos = np.zeros(len(me), dtype=np.int64)
    b, q = CT.PAIR_CCY[sym]
    mc = D["mc"]
    for k, i in enumerate(me):
        m = int(D["ym"][i]) - 1          # 前月までの値
        sb, sq = scores(b, m, y10, reer, neer, rates), scores(q, m, y10, reer, neer, rates)
        dirs = {}
        for nm in ("長期金利の差", "実質金利の差", "割安・割高", "キャリー"):
            if sb[nm] is None or sq[nm] is None or sb[nm] == sq[nm]:
                dirs[nm] = 0
            else:
                dirs[nm] = 1 if sb[nm] > sq[nm] else -1
        # トレンド: 前月末の値と、その12か月前の月末の値(判断月の値は使わない)
        dirs["トレンド12か月"] = int(np.sign(mc[me[k - 1]] - mc[me[k - 13]])) if k >= 13 else 0
        if kind == "組み合わせ":
            s = dirs["キャリー"] + dirs["トレンド12か月"] + dirs["割安・割高"] + dirs["実質金利の差"]
            pos[k] = int(np.sign(s))
        else:
            pos[k] = dirs[kind]
    return me, pos


def cmd_run(a):
    con = sqlite3.connect(R.DB_PATH)
    data, rates = I.load_fred(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    y10, reer, neer = load_monthly(con, Y10), load_monthly(con, REER), load_monthly(con, NEER)
    rng = np.random.default_rng(13)
    print("【長い期間の合図】月末に判断して翌月末まで保有。6組等配分。偶然の確率=向きだけをランダムにした200回(スワップなし)が実際以上だった割合")
    for kind in KINDS:
        sigs = {s: make_signals(D, s, kind, y10, reer, neer, rates) for s, D in data.items()}
        held = np.mean([np.mean(mp != 0) for _, mp in sigs.values()])
        for sw_name, rt in (("スワップなし", rates0), ("スワップあり", rates)):
            ser = {}
            for s, D in data.items():
                me, mp = sigs[s]
                r, _ = CT.daily_returns(D, s, rt, me, mp, 1, 0.0)
                ser[s] = (D["ts"] // 86400, r)
            days, pr = CT.portfolio(ser)
            beat = None
            if sw_name == "スワップなし":
                rl = []
                for _ in range(200):
                    rs = {}
                    for s, (me, mp) in sigs.items():
                        flip = np.where(rng.random(len(mp)) < 0.5, -1, 1)
                        rr, _ = CT.daily_returns(data[s], s, rt, me, mp * flip, 1, 0.0)
                        rs[s] = (data[s]["ts"] // 86400, rr)
                    rl.append(CT.portfolio(rs)[1])
                beat = I.beat_by_period(days, pr, rl)
            I.show_stats(f"{kind}({sw_name}、保有している月の割合{held * 100:.0f}%)", days, pr, beat)
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
