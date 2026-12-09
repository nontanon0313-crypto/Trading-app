#!/usr/bin/env python3
"""一般的に優位性があると言われる6つの検証。

  python popular.py dollarcarry   # 1. ドルキャリー(FREDの日足、2003〜2025年)
  python popular.py fomc          # 2. FOMCの日にドルを売る(先に python fetch_fomc.py run)
  python popular.py cot           # 3. CFTCの投機筋の持ち高(先に python fetch_cot.py run)
  python popular.py indicators    # 4. RSI・MACD・ストキャスティクス・一目均衡表・移動平均の交差(1時間足、2021〜2025年)
  python popular.py gap           # 5. 週明けの窓埋め(1時間足)
  python popular.py session       # 6. 東京時間のブレイク(1時間足)

定義(ご確認いただいた内容。結果を見る前に固定):
 共通(1〜3、FREDの日足): carry_trend.py と同じ価格・約定(ニューヨーク正午の中値)・コスト(スプレッドの半分を売買のたび)。
   豪ドル/ドルはFREDのDEXUSAL、スプレッドは豪ドル円とドル円のスプレッドから換算した0.00016(実際より大きめ)。
   ドルを売る = ドル円を売り、ユーロドル・ポンドドル・豪ドルドルを買う(4組に等しく配分)。期間は2003〜2011年 / 2012〜2020年 / 2021〜2025年。
 1. ドルキャリー: 月末に、前月の3か月金利で (円・ユーロ・ポンド・豪ドルの平均) - ドル がプラスならドルを売り、マイナスならドルを買う。
    翌月末まで。スワップなし・あり。偶然の確率=向きだけをランダムにした200回が実際以上だった割合(スワップなし)。
 2. FOMC: 定例会合の政策発表日(米国東部時間14時)。FREDの日足で、ドルを売った場合の
    「発表日の正午→翌営業日の正午」「前営業日の正午→翌営業日の正午」の損益(4組の平均、bps)を、FOMCに関係しない全ての日の
    同じ長さの損益と比べる(差とウェルチのt値)。往復のコスト(4組の平均)も並べる。
    1時間足(2021〜2025年、ドル円・ユーロドル・ポンドドル)では、ドルを売った場合の値動き(3組の平均、bps)を、発表の24〜12時間前 /
    12〜2時間前 / 2時間前〜発表 / 発表〜2時間後 / 2〜24時間後 に分けて、FOMCのない日の同じ時刻の値動きと比べる。
 3. CFTC: 通貨ごとに (非商業の買い - 売り) ÷ 建玉の合計。直近156週(当週を含む)の中での順位が上位10%ならその通貨を売り、
    下位10%なら買う(逆張り)。持ち高の時点(火曜)の6日後(公表の金曜の後の月曜)以降の最初の値で入り、4週間(20営業日)持つ。
    期間中に同じ通貨の新しい合図が出たら、合図の合計の向きにする。順張り(逆の向き)も出す。偶然の確率=合図ごとの向きをランダムにした200回。
 共通(4〜6、1時間足): trades.py と同じ約定(中値)・売買禁止。超過分=合図の向きへの h本後(h時間後)までの変化(bps)から、
   売買禁止でない全ての足の平均を引いたもの(コスト引く前)。同じ銘柄・同じ向き・同じ条件で、前に数えたものからh本以内は数えない。
   2021〜2023年(探索)| 2024〜2025年(確認)。6組を合算。
 4. 指標(1時間足・4時間足・日足、bidの終値): RSI(14、ワイルダー)が30を上抜け=買い・70を下抜け=売り(逆張り)/
    RSIが50を上抜け=買い・下抜け=売り(順張り) / MACD(12,26,9)がシグナルを上抜け=買い・下抜け=売り /
    ストキャスティクス(14,3): %Kが%Dを上抜け、かつ どちらかが20未満=買い、下抜け かつ どちらかが80超=売り /
    一目均衡表: 転換線(9)が基準線(26)を上抜け=買い・下抜け=売り、終値が雲(先行スパン1・2、26本先行)の上限を上抜け=買い・下限を下抜け=売り /
    移動平均(単純): 25本と75本、50本と200本のゴールデンクロス=買い・デッドクロス=売り。合図の次の足で約定。
 5. 窓埋め: 週明け最初の1時間足の始値と、前の足(金曜最後)の終値の差(中値)。その時点までの日足の14日ATRの0.1倍以上 / 0.3倍以上。
    週明け = 前の足が金曜(UTC)、その足が日曜か月曜(UTC)、間が24時間超〜4日未満(データの欠けや祝日の空きは除く)。
    週明けの、売買禁止でない最初の1時間足(通常は月曜9時)で、窓を埋める向き(金曜の終値の向き)に入る。
    それまでに金曜の終値に届いていたら(窓が埋まっていたら)入らず、その割合を出す。
 6. 東京時間のブレイク: 日本時間9時〜15時(9時台〜14時台の足)の高値・安値(bid)。15時台〜23時台の足で、終値が初めて高値を上回ったら買い、
    安値を下回ったら売り(1日1回、先に起きた方)。次の足で約定。超過分と、翌3時台の足の終値(中値)で決済した損益(OANDAの往復スプレッドを引く)。
出力: 画面への要約。
"""
import argparse
import datetime as dt
import math
import sqlite3
import sys
import time

import numpy as np

import carry_trend as CT
import entry_exit as EE
import ideas as I
import patterns as P
import research as R
import trades as TR
import vix_filter as VF

CT.FX_SID["AUDUSD"] = ("DEXUSAL",)
CT.PAIR_CCY["AUDUSD"] = ("AUD", "USD")
CT.SPREAD["AUDUSD"] = 0.00016
USD_SHORT = {"USDJPY": -1, "EURUSD": 1, "GBPUSD": 1, "AUDUSD": 1}       # ドルを売るときの向き
CCY_PAIR = {"JPY": ("USDJPY", -1), "EUR": ("EURUSD", 1), "GBP": ("GBPUSD", 1), "AUD": ("AUDUSD", 1)}  # 通貨を買うときの銘柄と向き
HS = (1, 3, 6, 12, 24)


def load4(con):
    data = {s: CT.load_daily(con, s) for s in USD_SHORT}
    if any(v is None for v in data.values()):
        raise SystemExit("FREDの日足が不足しています。python fetch_rates.py run を実行してください")
    return data


def fmt_stats(days, r, beat=None):
    out = []
    for name, s in I.period_stats(days, r):
        if s is None:
            out.append(f"{name}: -")
            continue
        b = f" 偶然{beat[name] * 100:.0f}%" if beat and name in beat else ""
        out.append(f"{name}: 年率{s['cagr'] * 100:+.1f}% シャープ{s['sharpe']:.2f} 最大下落{s['maxdd'] * 100:.0f}% t{s['t']:.2f}{b}")
    return out


# ---------------------------------------------------------------- 1. ドルキャリー
def cmd_dollarcarry(a):
    con = sqlite3.connect(R.DB_PATH)
    data = load4(con)
    rates = CT.load_monthly_rates(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    import longterm as LT
    rng = np.random.default_rng(21)
    sig = {}
    for s, D in data.items():
        me = CT.month_ends(D["ym"])
        mp = np.zeros(len(me), dtype=np.int64)
        for k, i in enumerate(me):
            m = int(D["ym"][i]) - 1
            fr = [LT.val(rates[c], m) for c in ("JPY", "EUR", "GBP", "AUD")]
            us = LT.val(rates["USD"], m)
            if None in fr or us is None:
                continue
            fd = np.mean(fr) - us
            mp[k] = USD_SHORT[s] * int(np.sign(round(fd, 6)))
        sig[s] = (me, mp)
    print("【1. ドルキャリー】4組等配分。月末に判断して翌月末まで")
    for sw, rt in (("スワップなし", rates0), ("スワップあり", rates)):
        ser = {s: (D["ts"] // 86400, CT.daily_returns(D, s, rt, *sig[s], 1, 0.0)[0]) for s, D in data.items()}
        days, pr = CT.portfolio(ser)
        beat = None
        if sw == "スワップなし":
            rl = []
            for _ in range(200):
                fm = {}                               # 月ごとに同じ向きの入れ替え(4組そろえる)
                rs = {}
                for s, D in data.items():
                    me, mp = sig[s]
                    flip = np.array([fm.setdefault(int(D["ym"][i]), 1 if rng.random() < 0.5 else -1) for i in me])
                    rs[s] = (D["ts"] // 86400, CT.daily_returns(D, s, rt, me, mp * flip, 1, 0.0)[0])
                rl.append(CT.portfolio(rs)[1])
            beat = I.beat_by_period(days, pr, rl)
        print(f"  [{sw}]")
        for ln in fmt_stats(days, pr, beat):
            print(f"    {ln}")
        held = np.mean([np.mean(mp != 0) for _, mp in sig.values()])
        if sw == "スワップなし":
            ndollar = np.mean(sig["EURUSD"][1] > 0)
            print(f"    (ドルを売っていた月の割合 {ndollar * 100:.0f}%、持っていた月の割合 {held * 100:.0f}%)")
    return 0


# ---------------------------------------------------------------- 2. FOMC
def load_fomc(con):
    try:
        ds = [r[0] for r in con.execute("SELECT date FROM fomc ORDER BY date")]
    except sqlite3.OperationalError:
        ds = []
    if not ds:
        raise SystemExit("FOMCの日付がありません。python fetch_fomc.py run を実行してください")
    return ds


def cmd_fomc(a):
    con = sqlite3.connect(R.DB_PATH)
    data = load4(con)
    fomc = load_fomc(con)
    fd = np.array([np.datetime64(d, "D").astype(np.int64) for d in fomc])
    # 4組共通の日付
    common = None
    for D in data.values():
        dd = D["ts"] // 86400
        common = dd if common is None else np.intersect1d(common, dd)
    px = {}
    for s, D in data.items():
        dd = D["ts"] // 86400
        k = np.searchsorted(dd, common)
        px[s] = (D["mc"][k], D["hs"][k])
    n = len(common)

    def basket(i0, i1):
        """日i0の正午→日i1の正午、ドルを売った場合(4組の平均、bps)と往復コスト(bps)"""
        r = np.mean([USD_SHORT[s] * (px[s][0][i1] / px[s][0][i0] - 1) for s in px]) * 1e4
        c = np.mean([2 * px[s][1][i0] for s in px]) * 1e4
        return r, c

    fi = np.searchsorted(common, fd)
    ok = (fi < n) & (common[np.minimum(fi, n - 1)] == fd)
    fi = fi[ok]
    print(f"【2. FOMCの日にドルを売る】FREDの日足。FOMC {len(fi)}回(日足の日付と一致したもの)。損益は4組の平均(bps)")
    near = set()
    for i in fi:
        near.update(range(i - 2, i + 3))
    for lab, a0, a1 in (("発表日の正午→翌営業日の正午", 0, 1), ("前営業日の正午→翌営業日の正午", -1, 1)):
        print(f"  ■ {lab}")
        for pname, y0, y1 in (("全体", 2003, 2026), ("2003〜2011年", 2003, 2012), ("2012〜2020年", 2012, 2021), ("2021〜2025年", 2021, 2026)):
            d0, d1 = R.epoch(y0, 1, 1) // 86400, R.epoch(y1, 1, 1) // 86400
            ev = [basket(i + a0, i + a1) for i in fi if 0 <= i + a0 and i + a1 < n and d0 <= common[i] < d1]
            base = [basket(i, i + (a1 - a0))[0] for i in range(n - (a1 - a0))
                    if d0 <= common[i] < d1 and not any(j in near for j in range(i, i + (a1 - a0) + 1))]
            if len(ev) < 5:
                print(f"    {pname}: -")
                continue
            x = np.array([e[0] for e in ev])
            dm, tv = I.welch(x, base)
            print(f"    {pname}: {len(x)}回 平均{x.mean():+.1f}bps(勝率{np.mean(x > 0) * 100:.0f}%) / それ以外の日 平均{np.mean(base):+.1f}bps / "
                  f"差{dm:+.1f} t{tv:.2f} / 往復コスト{np.mean([e[1] for e in ev]):.1f}bps")
    # 1時間足(2021〜2025年)
    import env
    ann = [env.et_to_utc_ts(dt.date.fromisoformat(d), 14, 0) for d in fomc if d >= "2021-01-01"]
    t0, t1 = R.epoch(2021, 1, 1), R.epoch(2026, 1, 1)
    syms = ("USDJPY", "EURUSD", "GBPUSD")
    hr = {}
    for s in syms:
        try:
            m = R.load_1m(con, s, t0, t1, table="h1")
        except SystemExit as e:
            print(f"  1時間足 {s}: 飛ばしました({e})")
            return 0
        b = R.resample(m, 60)
        mid_o = (b["ao"] + b["bo"]) / 2
        mid_c = (b["ac"] + b["bc"]) / 2
        hr[s] = dict(zip(b["ts"].tolist(), (USD_SHORT[s] * (mid_c / mid_o - 1) * 1e4).tolist()))
    wins = (("24〜12時間前", -24, -12), ("12〜2時間前", -12, -2), ("2時間前〜発表", -2, 0), ("発表〜2時間後", 0, 2), ("2〜24時間後", 2, 24))
    print(f"\n  ■ 1時間足(2021〜2025年、ドル円・ユーロドル・ポンドドルの平均)。FOMC {len(ann)}回。各時間帯の合計(bps)")
    allts = sorted(set.intersection(*(set(v) for v in hr.values())))
    basket_h = {t: np.mean([hr[s][t] for s in syms]) for t in allts}
    ann_h = [a_ // 3600 * 3600 for a_ in ann]
    for lab, w0, w1 in wins:
        ev = []
        for a_ in ann_h:
            v = [basket_h.get(a_ + k * 3600) for k in range(w0, w1)]
            v = [x for x in v if x is not None]
            if v:
                ev.append(np.sum(v))
        base = []
        anns = set(ann_h)
        for a_ in ann_h:
            for dd in range(-28, 29, 7):      # 前後4週の同じ曜日・同じ時刻(FOMCの日を除く)
                c = a_ + dd * 86400
                if dd == 0 or any(abs(c - x) < 3 * 86400 for x in anns):
                    continue
                v = [basket_h.get(c + k * 3600) for k in range(w0, w1)]
                v = [x for x in v if x is not None]
                if v:
                    base.append(np.sum(v))
        dm, tv = I.welch(ev, base)
        print(f"    {lab}: FOMC 平均{np.mean(ev):+.1f}bps({len(ev)}回) / 前後の週の同じ時刻 平均{np.mean(base):+.1f}bps / 差{dm:+.1f} t{tv:.2f}")
    return 0


# ---------------------------------------------------------------- 3. CFTC
def cmd_cot(a):
    con = sqlite3.connect(R.DB_PATH)
    data = load4(con)
    rates = CT.load_monthly_rates(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    try:
        rows = con.execute("SELECT ccy, date, oi, nc_long, nc_short FROM cot ORDER BY ccy, date").fetchall()
    except sqlite3.OperationalError:
        rows = []
    if not rows:
        raise SystemExit("CFTCのデータがありません。python fetch_cot.py run を実行してください")
    rng = np.random.default_rng(23)
    events = {}       # 銘柄 -> [(入る日の位置, 向き(逆張り))]
    for c, (s, dirc) in CCY_PAIR.items():
        rr = [(d, (l - sh) / oi) for cc, d, oi, l, sh in rows if cc == c and oi > 0]
        D = data[s]
        dd = D["ts"] // 86400
        ev = []
        for k in range(155, len(rr)):
            hist = np.array([x for _, x in rr[k - 155:k + 1]])
            rank = (hist < rr[k][1]).mean()
            sgn = -1 if rank >= 0.9 else (1 if rank <= 0.1 else 0)     # 上位10%=その通貨を売る
            if sgn == 0:
                continue
            day = np.datetime64(rr[k][0], "D").astype(np.int64) + 6
            j = np.searchsorted(dd, day)
            if j < len(dd):
                ev.append((j, sgn * dirc))
        events[s] = ev

    def positions(s, flips=None):
        n = len(data[s]["ts"])
        acc = np.zeros(n)
        for q, (j, d) in enumerate(events[s]):
            f = flips[q] if flips is not None else 1
            acc[j:min(n, j + 20)] += d * f
        return np.sign(acc)

    print("【3. CFTCの投機筋の持ち高】4組等配分。合図の数: " + "、".join(f"{s} {len(v)}回" for s, v in events.items()))
    for lab, mul in (("逆張り(偏りと反対)", 1), ("順張り(偏りと同じ)", -1)):
        for sw, rt in (("スワップなし", rates0), ("スワップあり", rates)):
            ser = {s: (D["ts"] // 86400, VF.fred_returns(D, s, rt, mul * positions(s))) for s, D in data.items()}
            days, pr = CT.portfolio(ser)
            beat = None
            if sw == "スワップなし":
                rl = []
                for _ in range(200):
                    rs = {s: (D["ts"] // 86400, VF.fred_returns(D, s, rt, mul * positions(
                        s, np.where(rng.random(len(events[s])) < 0.5, -1, 1)))) for s, D in data.items()}
                    rl.append(CT.portfolio(rs)[1])
                beat = I.beat_by_period(days, pr, rl)
            held = np.mean([np.mean(positions(s) != 0) for s in data])
            print(f"  [{lab}・{sw}](持っていた日の割合{held * 100:.0f}%)")
            for ln in fmt_stats(days, pr, beat):
                print(f"    {ln}")
    return 0


# ---------------------------------------------------------------- 4〜6 の共通
def week_starts(ts):
    """週明けの最初の足の位置。前の足が金曜(UTC)で、その足が日曜か月曜(UTC)、間が24時間超〜4日未満のものだけ
    (データの欠けや祝日で空いた所は除く)。戻り値: (位置の配列, 除いた空きの数)"""
    gap = np.diff(ts)
    cand = np.flatnonzero(gap > 24 * 3600) + 1
    wd = ((ts // 86400) + 3) % 7          # 0=月 … 4=金 5=土 6=日
    ok = (wd[cand - 1] == 4) & np.isin(wd[cand], (6, 0)) & (gap[cand - 1] < 4 * 86400)
    return cand[ok], int((~ok).sum())


def h1_loop(con, fn):
    """期間・銘柄ごとに fn(per, sym, bars, tm_by_tf) を呼ぶ"""
    evh = I.ev_hours_of(con)
    for per, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            ts = time.time()
            try:
                bars = I.load_bars(con, sym, t0, t1)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            tms = {tf: TR.exec_view(bars[tf], tf, bars, evh) for tf in (60, 240, 1440)}
            fn(per, sym, bars, tms)
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)


def add_excess(acc, key, d, e, mid, ban):
    for h in HS:
        f, base = I.fwd_and_base(mid, ban, h)
        I.add_events(acc, key + (h,), d, e, f, base, ban, h)


def print_excess(res, keys, title):
    pers = [p for p, _ in TR.PERIODS]
    print(title)
    for k, lab in keys:
        cells = []
        for h in HS:
            c = [res[p].stats(k + (h,)) if p in res else None for p in pers]
            cells.append(f"{h}本 " + "|".join(f"{s[1]:+.1f}(t{s[3]:.1f},{s[0]})" if s else "-" for s in c))
        print(f"  {lab}: " + " / ".join(cells))


# ---------------------------------------------------------------- 4. 指標
def wilder_rsi(c, n=14):
    d = np.diff(c, prepend=c[0])
    up, dn = np.maximum(d, 0), np.maximum(-d, 0)
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    au, ad = up[1:n + 1].mean(), dn[1:n + 1].mean()
    for i in range(n + 1, len(c)):
        au = (au * (n - 1) + up[i]) / n
        ad = (ad * (n - 1) + dn[i]) / n
        out[i] = 100 if ad == 0 else 100 - 100 / (1 + au / ad)
    return out


def roll_max(x, n):
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        out[i] = x[i - n + 1:i + 1].max()
    return out


def roll_min(x, n):
    out = np.full(len(x), np.nan)
    for i in range(n - 1, len(x)):
        out[i] = x[i - n + 1:i + 1].min()
    return out


def cross_up(a, b):
    with np.errstate(invalid="ignore"):
        return np.r_[False, (a[1:] > b[1:]) & (a[:-1] <= b[:-1])]


def cross_dn(a, b):
    with np.errstate(invalid="ignore"):
        return np.r_[False, (a[1:] < b[1:]) & (a[:-1] >= b[:-1])]


def indicator_signals(b):
    h, l, c = b["bh"], b["bl"], b["bc"]
    n = len(c)
    out = {}
    rsi = wilder_rsi(c)
    out["RSI 30・70(逆張り)"] = (cross_up(rsi, np.full(n, 30.0)), cross_dn(rsi, np.full(n, 70.0)))
    out["RSI 50(順張り)"] = (cross_up(rsi, np.full(n, 50.0)), cross_dn(rsi, np.full(n, 50.0)))
    macd = P.ema(c, 12) - P.ema(c, 26)
    sig = np.full(n, np.nan)
    ok = np.flatnonzero(np.isfinite(macd))
    if len(ok) > 9:
        sig[ok] = P.ema(macd[ok], 9)
    out["MACD"] = (cross_up(macd, sig), cross_dn(macd, sig))
    hh, ll = roll_max(h, 14), roll_min(l, 14)
    with np.errstate(invalid="ignore", divide="ignore"):
        k = 100 * (c - ll) / (hh - ll)
    d = P.sma(np.nan_to_num(k, nan=50.0), 3)
    d[:16] = np.nan
    with np.errstate(invalid="ignore"):
        out["ストキャスティクス"] = (cross_up(k, d) & (np.minimum(k, d) < 20), cross_dn(k, d) & (np.maximum(k, d) > 80))
    tenkan = (roll_max(h, 9) + roll_min(l, 9)) / 2
    kijun = (roll_max(h, 26) + roll_min(l, 26)) / 2
    out["一目 転換線と基準線"] = (cross_up(tenkan, kijun), cross_dn(tenkan, kijun))
    sa = (tenkan + kijun) / 2
    sb = (roll_max(h, 52) + roll_min(l, 52)) / 2
    top = np.r_[np.full(26, np.nan), np.fmax(sa, sb)[:-26]]
    bot = np.r_[np.full(26, np.nan), np.fmin(sa, sb)[:-26]]
    out["一目 雲抜け"] = (cross_up(c, top), cross_dn(c, bot))
    for f, s in ((25, 75), (50, 200)):
        a1, a2 = P.sma(c, f), P.sma(c, s)
        out[f"移動平均 {f}と{s}"] = (cross_up(a1, a2), cross_dn(a1, a2))
    return out


INDS = ("RSI 30・70(逆張り)", "RSI 50(順張り)", "MACD", "ストキャスティクス", "一目 転換線と基準線", "一目 雲抜け",
        "移動平均 25と75", "移動平均 50と200")


def cmd_indicators(a):
    con = sqlite3.connect(R.DB_PATH)
    res = {}

    def fn(per, sym, bars, tms):
        acc = res.setdefault(per, EE.Acc())
        for tf in (60, 240, 1440):
            b = bars[tf]
            sg = indicator_signals(b)
            mid, ban = tms[tf]["mid"], tms[tf]["ban"]
            n = len(mid)
            for nm, (lg, sh) in sg.items():
                for dv, m in ((1, lg), (-1, sh)):
                    i = np.flatnonzero(m)
                    i = i[i + 1 < n]
                    add_excess(acc, (tf, nm), np.full(len(i), dv), i + 1, mid, ban)
    h1_loop(con, fn)
    for tf, name in ((60, "1時間足"), (240, "4時間足"), (1440, "日足")):
        print_excess(res, [((tf, nm), nm) for nm in INDS],
                     f"\n【4. 指標の合図の向きへの超過の値動き】{name}(コスト引く前) h本後: 探索|確認(t値,件数)")
    return 0


# ---------------------------------------------------------------- 5. 窓埋め
def cmd_gap(a):
    con = sqlite3.connect(R.DB_PATH)
    res, fill, skip_n = {}, {}, {}

    def fn(per, sym, bars, tms):
        acc = res.setdefault(per, EE.Acc())
        b, bd = bars[60], bars[1440]
        tm = tms[60]
        mid, ban = tm["mid"], tm["ban"]
        nx = np.r_[TR.next_ok(ban), len(ban)]
        n = len(mid)
        mo = (b["ao"] + b["bo"]) / 2
        mc = (b["ac"] + b["bc"]) / 2
        mh, ml = (b["ah"] + b["bh"]) / 2, (b["al"] + b["bl"]) / 2
        atr_d = P.atr_sma(bd["bh"], bd["bl"], bd["bc"])
        starts, skipped = week_starts(b["ts"])
        skip_n[per] = skip_n.get(per, 0) + skipped
        for th in (0.1, 0.3):
            ds, es = [], []
            for i in starts:
                j = np.searchsorted(bd["ts"], b["ts"][i], side="right") - 2     # 週明けより前に終わった日足
                if j < 0 or not np.isfinite(atr_d[j]):
                    continue
                gap = mo[i] - mc[i - 1]
                if abs(gap) < th * atr_d[j]:
                    continue
                e = int(nx[i]) if i < n else n
                if e >= n:
                    continue
                f = fill.setdefault((per, th), [0, 0])
                f[1] += 1
                fc = mc[i - 1]
                seg_h, seg_l = mh[i:e].max() if e > i else -np.inf, ml[i:e].min() if e > i else np.inf
                if (gap > 0 and seg_l <= fc) or (gap < 0 and seg_h >= fc):
                    f[0] += 1
                    continue
                ds.append(-int(np.sign(gap)))
                es.append(e)
            if es:
                add_excess(acc, (th,), np.array(ds), np.array(es), mid, ban)
    h1_loop(con, fn)
    pers = [p for p, _ in TR.PERIODS]
    print("\n【5. 週明けの窓埋め】(週明け以外の24時間超の空き(データの欠け・祝日)は除外: " +
          " | ".join(f"{p} {skip_n.get(p, 0)}か所" for p in pers) + ")")
    for th in (0.1, 0.3):
        print(f"  窓がATRの{th}倍以上: " + " | ".join(
            f"{p} {fill.get((p, th), [0, 0])[1]}回 うち入る前に埋まっていた {fill.get((p, th), [0, 1])[0] / max(fill.get((p, th), [0, 1])[1], 1) * 100:.0f}%"
            for p in pers))
    print_excess(res, [((0.1,), "ATRの0.1倍以上"), ((0.3,), "ATRの0.3倍以上")],
                 "  窓を埋める向きへの超過の値動き(コスト引く前) h時間後: 探索|確認(t値,件数)")
    return 0


# ---------------------------------------------------------------- 6. 東京時間のブレイク
def cmd_session(a):
    con = sqlite3.connect(R.DB_PATH)
    res, pnl = {}, {}

    def fn(per, sym, bars, tms):
        acc = res.setdefault(per, EE.Acc())
        b = bars[60]
        tm = tms[60]
        mid, ban = tm["mid"], tm["ban"]
        n = len(mid)
        hour, wday, _, _, days = TR.jst_parts(b["ts"])
        mc = (b["ac"] + b["bc"]) / 2
        cost = TR.OANDA[sym] / np.nanmedian(mid) * 1e4
        ds, es = [], []
        for dd in np.unique(days):
            idx = np.flatnonzero(days == dd)
            if wday[idx[0]] >= 5:
                continue
            tk = idx[(hour[idx] >= 9) & (hour[idx] <= 14)]
            if len(tk) < 4:
                continue
            hi, lo = b["bh"][tk].max(), b["bl"][tk].min()
            ev = idx[(hour[idx] >= 15) & (hour[idx] <= 23)]
            for i in ev:
                d = 1 if b["bc"][i] > hi else (-1 if b["bc"][i] < lo else 0)
                if d == 0:
                    continue
                e = i + 1
                if e >= n or ban[e]:
                    break
                ds.append(d)
                es.append(e)
                # 翌3時台の足の終値で決済
                ex = np.flatnonzero((b["ts"] > b["ts"][e]) & (b["ts"] <= b["ts"][e] + 15 * 3600) & (hour == 3))
                if len(ex):
                    x = ex[0]
                    pnl.setdefault(per, []).append(d * (mc[x] - mid[e]) / mid[e] * 1e4 - cost)
                break
        if es:
            add_excess(acc, ("全て",), np.array(ds), np.array(es), mid, ban)
    h1_loop(con, fn)
    print_excess(res, [(("全て",), "東京時間の高値・安値を抜けた向き")],
                 "\n【6. 東京時間のブレイク】超過の値動き(コスト引く前) h時間後: 探索|確認(t値,件数)")
    pers = [p for p, _ in TR.PERIODS]
    cells = []
    for p in pers:
        v = np.array(pnl.get(p, []))
        if len(v) > 1:
            cells.append(f"{len(v)}回 平均{v.mean():+.2f}bps t{v.mean() / (v.std(ddof=1) / math.sqrt(len(v))):.2f} 勝率{np.mean(v > 0) * 100:.0f}%")
        else:
            cells.append("-")
    print("  翌3時台の終値で決済(コスト込み): " + " | ".join(cells))
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in ("dollarcarry", "fomc", "cot", "indicators", "gap", "session"):
        sub.add_parser(c)
    a = p.parse_args()
    fn = {"dollarcarry": cmd_dollarcarry, "fomc": cmd_fomc, "cot": cmd_cot, "indicators": cmd_indicators,
          "gap": cmd_gap, "session": cmd_session}[a.cmd]
    sys.exit(fn(a))


if __name__ == "__main__":
    main()
