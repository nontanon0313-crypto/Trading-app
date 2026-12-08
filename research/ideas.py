#!/usr/bin/env python3
"""チャートの形以外の6つの案の検証。

  python ideas.py bigbar      # 1. 大きく動いた足の後(1時間足のデータ、2021〜2023年=探索 / 2024〜2025年=確認)
  python ideas.py calendar    # 2. 時間帯と暦(五十日の仲値、月末のロンドンの値決め、時間帯、曜日)(同上)
  python ideas.py event       # 3. 経済指標の発表直後の動き(同上)
  python ideas.py strength    # 4. 通貨の強弱の順位(FREDの日足、2003〜2011年 / 2012〜2020年 / 2021〜2025年)
  python ideas.py volcarry    # 5. 値動きの荒さに応じたキャリーの保有量(同上)
  python ideas.py ratechg     # 6. 金利差の変化(同上)
  python ideas.py weekday     # 曜日の偏りを、売買できる時刻(日本時間9時ごろ)の約定で測り直す
  bigbar・calendar・weekday に --old を付けると、2003〜2011年(探索)と2012〜2020年(確認)で測る。

定義(お任せいただいた内容。結果を見る前に固定):
 共通(1〜3): 約定は trades.py の exec_view と同じ(中値、売買禁止の足では約定しない)。「超過分」は、約定価格からh本後の約定価格までの
   変化(bps、合図の向きで符号)から、売買禁止でない全ての足から同じように測った平均(銘柄・足・期間ごと)を引いたもの。コストは引かない。
   同じ銘柄・同じ向き・同じ条件で、前に数えたものからh本以内のものは数えない。h=1・3・6・12・24本。
 1. 大きく動いた足: 足の動き=(終値-始値)÷前の足までの14本の平均値幅(ATR)。探索期間の各銘柄・各足の絶対値の上位5%・1%の境目を、
   確認期間にも使う。その足の向きを合図とし、次の足で約定(プラスなら同じ向きに続く、マイナスなら戻る)。
   円を含む4組とドルの2組に分け、上昇の足と下降の足を分ける。足は1時間足・4時間足・日足。
 2. 時間帯と暦(1時間足。中値の(終値-始値)、bps):
   a. 五十日: 日本時間で5・10・15・20・25日と月末日。土日なら直前の金曜。日本の祝日は考えない。
      9時の足(9:00〜10:00、仲値9:55を含む)と、10時〜12時の2本を、五十日とそれ以外の平日で比べる(差とウェルチのt値)。
      参考に8時の足(売買禁止の時間)も出す。6組全て。
   b. 月末のロンドンの値決め(ロンドン16時): 各月の最後の平日(ロンドン時間)の、15時の足(値決めの前の1時間)と16時の足。
      月初からその足の始値までの動きと逆の向きを合図とする(月末の資産配分の調整)。月末以外の日の同じ時間の足を、同じ規則で測った値と比べる。
      ロンドンの夏時間は3月最終日曜〜10月最終日曜(UTC 1時切り替え)。
   c. 時間帯(日本時間0〜23時)と曜日(日足、月〜金): 銘柄ごとに、その時間(曜日)の平均と、他の時間(曜日)の平均の差とt値(ウェルチ。
      期間全体の上げ下げの影響を除くため)。探索で|t|≥2のうち、確認でも同じ向きのものを数え、偶然の目安と比べる。
 3. 経済指標(雇用統計・CPI・FOMC): 発表を含む1時間足の動き(中値の終値-始値)の向きを合図とし、次の売買禁止でない1時間足で約定。
   ドルを含む3組とクロス円の3組に分ける。発表の足の動きの大きさが、探索期間のその指標・銘柄の中央値以上のものだけ、も出す。
 共通(4〜6): FREDの日足(carry_trend.pyと同じ。ニューヨーク正午の中値、コストはOANDAプロコースのスプレッド)。
   期間ごとに、年率(複利)・年率の変動・シャープ・最大下落・t値。スワップは「なし」と「あり」(金利差、上乗せ0%)。
 4. 通貨の強弱: 円・ドル・ユーロ・ポンド・豪ドルの対ドルの値(ドル=1、円=1/ドル円、豪ドル=DEXUSAL)。
   5営業日ごとに、直近L日(21日・63日)の上昇率(勢い)、または前月の短期金利(キャリー)で順位を付け、1位を買い・5位を売り、5営業日保有。
   コスト: 入れ替えのたびに、閉じる組と開く組のスプレッドの半分ずつ。各通貨の対ドルのスプレッド(ユーロ=ユーロドル、ポンド=ポンドドル、
   円=ドル円、豪ドル=豪ドル円+ドル円)を足して使う(直接の組より大きめ)。
   偶然の確認: 毎回ランダムに2通貨を選んだ売買を200回行い、実際の収益以上だった割合。
 5. キャリー(金利の高い向きに保有、carry_trend.pyのキャリーと同じ)の各銘柄の日次収益に、重み w = 基準 ÷ 直近60日の値動きの標準偏差 を掛ける。
   基準は、直近252日の標準偏差の中央値(その日までに分かる値)。wは0〜3。重みを変えたコストも払う。6組等配分。
 6. 金利差の変化: 月末に、(買う通貨-売る通貨)の金利差の、3か月前からの変化の向きに保有(翌月末まで)。金利はcarry_trend.pyと同じ前月の値。
   変化の向きとキャリーの向きが一致するときだけ保有、も測る。偶然の確認は向きだけをランダムにした200回。
 曜日(weekday): 日足の約定価格(trades.py の exec_view。その日の売買禁止でない最初の1時間足の始値=通常9時)から、
   翌営業日の約定価格までの変化(bps)を、約定した日の曜日(日本時間)で分ける。どちらかの日が売買禁止なら数えない。
   銘柄ごとに、その曜日の平均と他の曜日の平均の差とt値(ウェルチ)。円を含む4組の平均(同じ日の4組の平均を1つの値とする)も出す。
   参考: 往復スプレッド(bps)。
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
import patterns as P
import research as R
import trades as TR

HS = (1, 3, 6, 12, 24)
JPY4 = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY")
TFS = ((60, "1時間足"), (240, "4時間足"), (1440, "日足"))
LONG_PERIODS = (("2003〜2011年", R.epoch(2003, 1, 1), R.epoch(2012, 1, 1)),
                ("2012〜2020年", R.epoch(2012, 1, 1), R.epoch(2021, 1, 1)),
                ("2021〜2025年", R.epoch(2021, 1, 1), R.epoch(2026, 1, 1)))


def set_old(a):
    if getattr(a, "old", False):
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")


def fmt(s):
    return f"{s[0]}件 {s[1]:+.2f}bps t{s[3]:.2f}" if s else "-"


def welch(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    if len(x) < 2 or len(y) < 2:
        return np.nan, np.nan
    m = x.mean() - y.mean()
    se = math.sqrt(x.var(ddof=1) / len(x) + y.var(ddof=1) / len(y))
    return m, (m / se if se > 0 else 0.0)


def tstat(x):
    x = np.asarray(x, float)
    if len(x) < 2:
        return "-"
    sd = x.std(ddof=1)
    return f"{len(x)}件 {x.mean():+.2f}bps t{(x.mean() / (sd / math.sqrt(len(x))) if sd > 0 else 0):.2f}"


def ev_hours_of(con):
    ev_ts = np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64)
    return np.unique(ev_ts // 3600)


def load_bars(con, sym, t0, t1):
    m = R.load_1m(con, sym, t0, t1, table="h1")
    return {tf: R.resample(m, tf) for tf in (60, 240, 1440)}


def fwd_and_base(mid, ban, h):
    n = len(mid)
    f = np.full(n, np.nan)
    f[:n - h] = (mid[h:] - mid[:-h]) / mid[:-h] * 1e4
    ok = np.flatnonzero(~ban[:n - h])
    return f, (float(np.nanmean(f[ok])) if len(ok) else 0.0)


def add_events(acc, key, d, e, f, base, ban, h):
    """合図の向きd(配列)、約定足e(配列)。向きごとに重なりを除いて超過分を加える。"""
    n = len(f)
    for dv in (1, -1):
        ee = np.unique(e[(d == dv) & (e < n - h)])
        ee = ee[~ban[ee]]
        ee = EE.thin(ee, h)
        if len(ee):
            x = dv * (f[ee] - base)
            acc.add(key, x[np.isfinite(x)])


# ---------------------------------------------------------------- 1. 大きく動いた足
def cmd_bigbar(a):
    set_old(a)
    con = sqlite3.connect(R.DB_PATH)
    evh = ev_hours_of(con)
    thr = {}
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        acc = EE.Acc()
        for sym in TR.SYMS:
            ts = time.time()
            try:
                bars = load_bars(con, sym, t0, t1)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            grp = "円を含む4組" if sym in JPY4 else "ドルの2組"
            for tf, _ in TFS:
                b = bars[tf]
                tm = TR.exec_view(b, tf, bars, evh)
                ban, mid = tm["ban"], tm["mid"]
                atr = P.atr_sma(b["bh"], b["bl"], b["bc"])
                z = (b["bc"] - b["bo"]) / np.r_[np.nan, atr[:-1]]
                if per == TR.PERIODS[0][0]:
                    az = np.abs(z[np.isfinite(z)])
                    thr[(sym, tf)] = {q: float(np.quantile(az, 1 - q)) for q in (0.05, 0.01)}
                n = len(z)
                for q, th in thr[(sym, tf)].items():
                    with np.errstate(invalid="ignore"):
                        k = np.flatnonzero(np.abs(z) >= th)
                    k = k[k + 1 < n]
                    d = np.sign(z[k]).astype(np.int64)
                    for h in HS:
                        f, base = fwd_and_base(mid, ban, h)
                        for dv, lab in ((1, "上昇の足"), (-1, "下降の足")):
                            sel = d == dv
                            add_events(acc, (tf, grp, lab, q, h), d[sel], k[sel] + 1, f, base, ban, h)
            print(f"  {per} {sym}: 完了 ({time.time() - ts:.0f}秒)", flush=True)
        res[per] = acc
    pers = [p for p, _ in TR.PERIODS]
    print("\n【1. 大きく動いた足の後、その足の向きへの超過の値動き】プラス=続く、マイナス=戻る。探索 | 確認")
    for tf, name in TFS:
        print(f"\n■ {name}")
        for grp in ("円を含む4組", "ドルの2組"):
            for lab in ("上昇の足", "下降の足"):
                for q in (0.05, 0.01):
                    cells = []
                    for h in HS:
                        c = [fmt(res[p].stats((tf, grp, lab, q, h))) for p in pers]
                        cells.append(f"{h}本後 {c[0]} | {c[1]}")
                    print(f"  {grp} {lab} 上位{q * 100:g}%:")
                    for c in cells:
                        print(f"    {c}")
    return 0


# ---------------------------------------------------------------- 2. 時間帯と暦
def uk_is_dst(ts):
    """ロンドンの夏時間(3月最終日曜1時UTC〜10月最終日曜1時UTC)"""
    out = np.zeros(len(ts), dtype=bool)
    yrs = (ts.astype("datetime64[s]").astype("datetime64[Y]").astype(np.int64) + 1970)
    for y in np.unique(yrs):
        def last_sun(m):
            d = dt.date(int(y), m + 1, 1) - dt.timedelta(days=1) if m < 12 else dt.date(int(y), 12, 31)
            while d.weekday() != 6:
                d -= dt.timedelta(days=1)
            return int(dt.datetime(d.year, d.month, d.day, 1, tzinfo=dt.timezone.utc).timestamp())
        s, e = last_sun(3), last_sun(10)
        k = yrs == y
        out[k] = (ts[k] >= s) & (ts[k] < e)
    return out


def gotoubi_days(days):
    """日本時間の日付の配列(datetime64[D])から、五十日(土日なら直前の金曜)の集合"""
    out = set()
    u = np.unique(days)
    months = np.unique(u.astype("datetime64[M]"))
    for mth in months:
        first = mth.astype("datetime64[D]")
        last = (mth + 1).astype("datetime64[D]") - 1
        cands = [first + (dd - 1) for dd in (5, 10, 15, 20, 25)] + [last]
        for c in cands:
            c = dt.date.fromisoformat(str(c))
            while c.weekday() >= 5:
                c -= dt.timedelta(days=1)
            out.add(np.datetime64(c.isoformat(), "D"))
    return out


def cmd_calendar(a):
    set_old(a)
    con = sqlite3.connect(R.DB_PATH)
    pers = [p for p, _ in TR.PERIODS]
    go = {}
    fix = {}
    hour_t = {}
    wday_t = {}
    for per, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            ts0 = time.time()
            try:
                m = R.load_1m(con, sym, t0, t1, table="h1")
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            b = R.resample(m, 60)
            mo = (b["ao"] + b["bo"]) / 2
            mc = (b["ac"] + b["bc"]) / 2
            r = (mc - mo) / mo * 1e4
            hour, wday, month, mday, days = TR.jst_parts(b["ts"])
            wk = wday < 5
            # a. 五十日
            gset = gotoubi_days(days)
            isg = np.array([d in gset for d in days])
            for hh, lab in ((8, "8時の足(売買禁止の時間)"), (9, "9時の足(仲値を含む)"), (10, "10時の足"), (11, "11時の足")):
                k = (hour == hh) & wk
                go[(per, sym, lab)] = (r[k & isg], r[k & ~isg])
            # b. 月末のロンドンの値決め
            lon = b["ts"] + np.where(uk_is_dst(b["ts"]), 3600, 0)
            lh = (lon // 3600) % 24
            ld = (lon // 86400).astype("datetime64[D]")
            lwd = ((lon // 86400) + 3) % 7
            lm = ld.astype("datetime64[M]")
            # 各月の最後の平日
            last_wd = {}
            for dd in np.unique(ld[lwd < 5]):
                mm = dd.astype("datetime64[M]")
                if mm not in last_wd or dd > last_wd[mm]:
                    last_wd[mm] = dd
            is_last = np.array([last_wd.get(mm) == dd for mm, dd in zip(lm, ld)])
            # 月初の始値
            first_px = {}
            for i in range(len(lm)):
                if lm[i] not in first_px:
                    first_px[lm[i]] = mo[i]
            mtd = np.array([(mo[i] / first_px[lm[i]] - 1) for i in range(len(lm))])
            sgn = -np.sign(mtd)
            for hh in (15, 16):
                k = (lh == hh) & (lwd < 5) & (sgn != 0)
                fix[(per, sym, hh)] = (sgn[k & is_last] * r[k & is_last], sgn[k & ~is_last] * r[k & ~is_last])
            # c. 時間帯
            for hh in range(24):
                hour_t[(per, sym, hh)] = r[(hour == hh) & wk]
            bd = R.resample(m, 1440)
            rd = ((bd["ac"] + bd["bc"]) / 2 - (bd["ao"] + bd["bo"]) / 2) / ((bd["ao"] + bd["bo"]) / 2) * 1e4
            _, wd2, _, _, _ = TR.jst_parts(bd["t0"])
            for w in range(5):
                wday_t[(per, sym, w)] = rd[wd2 == w]
            print(f"  {per} {sym}: 完了 ({time.time() - ts0:.0f}秒)", flush=True)
    print("\n【2a. 五十日】五十日の平均 − それ以外の平日の平均(bps、中値の終値-始値)とt値。探索 | 確認")
    for sym in TR.SYMS:
        print(f"  ■ {sym}")
        for lab in ("8時の足(売買禁止の時間)", "9時の足(仲値を含む)", "10時の足", "11時の足"):
            cells = []
            for p in pers:
                if (p, sym, lab) not in go:
                    cells.append("-")
                    continue
                g, o = go[(p, sym, lab)]
                dm, tv = welch(g, o)
                cells.append(f"五十日{len(g)}日 平均{np.mean(g):+.2f} それ以外{np.mean(o):+.2f} 差{dm:+.2f} t{tv:.2f}")
            print(f"    {lab}: {cells[0]} | {cells[1]}")
    print("\n【2b. 月末のロンドンの値決め】月初からの動きと逆の向きを合図とした、その足の動き(bps)。月末 / 月末以外。探索 | 確認")
    for sym in TR.SYMS:
        for hh in (15, 16):
            cells = []
            for p in pers:
                if (p, sym, hh) not in fix:
                    cells.append("-")
                    continue
                g, o = fix[(p, sym, hh)]
                dm, tv = welch(g, o)
                cells.append(f"月末 {tstat(g)} / 月末以外 平均{np.mean(o):+.2f} 差{dm:+.2f} t{tv:.2f}")
            print(f"  {sym} ロンドン{hh}時の足: {cells[0]} | {cells[1]}")
    for title, tab, keys, unit in (("時間帯(日本時間、平日の1時間足)", hour_t, range(24), "時"), ("曜日(日足)", wday_t, range(5), "")):
        tests = pas = both = both2 = 0
        lines = []
        wn = "月火水木金"
        for sym in TR.SYMS:
            for k in keys:
                if (pers[0], sym, k) not in tab or (pers[1], sym, k) not in tab:
                    continue
                x0, x1 = tab[(pers[0], sym, k)], tab[(pers[1], sym, k)]
                o0 = np.concatenate([tab[(pers[0], sym, j)] for j in keys if j != k and (pers[0], sym, j) in tab])
                o1 = np.concatenate([tab[(pers[1], sym, j)] for j in keys if j != k and (pers[1], sym, j) in tab])
                if len(x0) < 30:
                    continue
                tests += 1
                d0, t0_ = welch(x0, o0)
                d1, t1_ = welch(x1, o1)
                if abs(t0_) >= 2:
                    pas += 1
                    if t0_ * t1_ > 0:
                        both += 1
                        both2 += abs(t1_) >= 2
                    lab = f"{k}{unit}" if unit else f"{wn[k]}曜"
                    lines.append(f"    {sym} {lab}: 平均{x0.mean():+.2f} 他との差{d0:+.2f} t{t0_:.2f} | 平均{x1.mean():+.2f} 他との差{d1:+.2f} t{t1_:.2f}")
        print(f"\n【2c. {title}】{tests}通り / 探索で|t|≥2: {pas}(偶然の目安 {tests * 0.0455:.1f}) / "
              f"うち確認で同じ向き: {both}(偶然の目安 {pas / 2:.1f}) / 確認でも|t|≥2: {both2}")
        for ln in lines:
            print(ln)
    return 0


# ---------------------------------------------------------------- 3. 経済指標
def cmd_event(a):
    con = sqlite3.connect(R.DB_PATH)
    evh = ev_hours_of(con)
    evs = {}
    for kind, ts in con.execute("SELECT kind, ts FROM events"):
        evs.setdefault(kind, []).append(ts)
    evs = {k: np.unique(np.array(v, dtype=np.int64) // 3600 * 3600) for k, v in evs.items()}
    kinds = sorted(evs)
    med = {}
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        acc = EE.Acc()
        for sym in TR.SYMS:
            ts0 = time.time()
            try:
                bars = load_bars(con, sym, t0, t1)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            b = bars[60]
            tm = TR.exec_view(b, 60, bars, evh)
            ban, mid = tm["ban"], tm["mid"]
            nx = np.r_[TR.next_ok(ban), len(ban)]
            mo = (b["ao"] + b["bo"]) / 2
            mc = (b["ac"] + b["bc"]) / 2
            react = (mc - mo) / mo * 1e4
            grp = "ドルを含む3組" if sym in ("USDJPY", "EURUSD", "GBPUSD") else "クロス円の3組"
            n = len(mid)
            for kind in kinds:
                k = np.array([kk for kk, t in zip(np.searchsorted(b["ts"], evs[kind]), evs[kind]) if kk < n and b["ts"][kk] == t],
                             dtype=np.int64)
                if not len(k):
                    continue
                if per == TR.PERIODS[0][0]:
                    med[(kind, sym)] = float(np.median(np.abs(react[k])))
                e = nx[np.minimum(k + 1, n)]
                okk = e < n
                k, e = k[okk], e[okk]
                d = np.sign(react[k]).astype(np.int64)
                big = np.abs(react[k]) >= med.get((kind, sym), np.inf)
                for h in HS:
                    f, base = fwd_and_base(mid, ban, h)
                    add_events(acc, (kind, grp, "全て", h), d, e, f, base, ban, h)
                    add_events(acc, (kind, grp, "反応が大きい半分", h), d[big], e[big], f, base, ban, h)
            print(f"  {per} {sym}: 完了 ({time.time() - ts0:.0f}秒)", flush=True)
        res[per] = acc
    pers = [p for p, _ in TR.PERIODS]
    print("\n【3. 経済指標の発表を含む1時間足の向きへの、その後の超過の値動き】プラス=続く。次の売買禁止でない足で約定。探索 | 確認")
    for kind in kinds:
        print(f"\n■ {kind}")
        for grp in ("ドルを含む3組", "クロス円の3組"):
            for sub in ("全て", "反応が大きい半分"):
                print(f"  {grp} {sub}:")
                for h in HS:
                    c = [fmt(res[p].stats((kind, grp, sub, h))) for p in pers]
                    print(f"    {h}本後 {c[0]} | {c[1]}")
    return 0


# ---------------------------------------------------------------- 4〜6 の共通
def period_stats(days, r):
    out = []
    for name, t0, t1 in LONG_PERIODS:
        k = (days >= t0 // 86400) & (days < t1 // 86400)
        if k.sum() < 60:
            out.append((name, None))
            continue
        out.append((name, CT.stats(days[k], r[k])))
    return out


def show_stats(title, days, r, beat=None):
    print(f"  {title}")
    for name, s in period_stats(days, r):
        if s is None:
            print(f"    {name}: -")
            continue
        ratio = s["cagr"] / abs(s["maxdd"]) if s["maxdd"] < 0 else float("nan")
        b = f" 偶然の確率{beat[name] * 100:.0f}%" if beat and name in beat else ""
        print(f"    {name}: 年率{s['cagr'] * 100:+.1f}% 変動{s['vol'] * 100:.1f}% シャープ{s['sharpe']:.2f} "
              f"最大下落{s['maxdd'] * 100:.1f}% 年率÷最大下落{ratio:.2f} t{s['t']:.2f}{b}")


def beat_by_period(days, r_actual, r_list):
    out = {}
    for name, t0, t1 in LONG_PERIODS:
        k = (days >= t0 // 86400) & (days < t1 // 86400)
        if k.sum() < 60:
            continue
        act = np.prod(1 + r_actual[k]) - 1
        out[name] = float(np.mean([np.prod(1 + rr[k]) - 1 >= act for rr in r_list]))
    return out


def load_fred(con):
    data = {s: CT.load_daily(con, s) for s in CT.SYMS}
    if any(v is None for v in data.values()):
        raise SystemExit("FREDの日足が不足しています。python fetch_rates.py run を実行してください")
    rates = CT.load_monthly_rates(con)
    return data, rates


# ---------------------------------------------------------------- 4. 通貨の強弱
CCYS = ("USD", "JPY", "EUR", "GBP", "AUD")


def currency_values(con):
    """{通貨: 対ドルの値の配列}, 日の通し番号, 月の配列, 半スプレッド(中値比)"""
    ser = {}
    for sid in ("DEXJPUS", "DEXUSEU", "DEXUSUK", "DEXUSAL"):
        ser[sid] = dict(con.execute("SELECT date,value FROM macro WHERE series=? AND value>0", (sid,)).fetchall())
    t0, t1 = "2003-01-01", "2026-01-01"
    dates = sorted(d for d in set.intersection(*(set(v) for v in ser.values())) if t0 <= d < t1)
    if len(dates) < 1000:
        raise SystemExit("FREDの日足が不足しています。python fetch_rates.py run を実行してください")
    jp = np.array([ser["DEXJPUS"][d] for d in dates])
    eu = np.array([ser["DEXUSEU"][d] for d in dates])
    uk = np.array([ser["DEXUSUK"][d] for d in dates])
    au = np.array([ser["DEXUSAL"][d] for d in dates])
    v = {"USD": np.ones(len(dates)), "JPY": 1 / jp, "EUR": eu, "GBP": uk, "AUD": au}
    hs = {"USD": np.zeros(len(dates)), "JPY": CT.SPREAD["USDJPY"] / 2 / jp, "EUR": CT.SPREAD["EURUSD"] / 2 / eu,
          "GBP": CT.SPREAD["GBPUSD"] / 2 / uk, "AUD": CT.SPREAD["AUDJPY"] / 2 / (au * jp) + CT.SPREAD["USDJPY"] / 2 / jp}
    days = np.array(dates, dtype="datetime64[D]")
    return v, days.astype(np.int64), days.astype("datetime64[M]").astype(np.int64), hs


def strength_returns(v, ym, hs, rates, choose, swap):
    """choose(i) -> (買う通貨, 売る通貨)。5営業日ごとに判断し、翌日から保有。日次の単純収益。"""
    n = len(ym)
    r = np.zeros(n)
    cur = None
    for i in range(1, n):
        held = cur
        if held:
            b, s = held
            r[i] = (v[b][i] / v[b][i - 1]) - (v[s][i] / v[s][i - 1])
            if swap:
                rb, rs = CT.rate_at(rates, b, ym[i]), CT.rate_at(rates, s, ym[i])
                if rb is not None and rs is not None:
                    r[i] += (rb - rs) / 100 / 365
        if i % 5 == 0:
            new = choose(i)
            if new != cur:
                c = 0.0
                if cur:
                    c += hs[cur[0]][i] + hs[cur[1]][i]
                if new:
                    c += hs[new[0]][i] + hs[new[1]][i]
                r[i] -= c
                cur = new
    return r


def cmd_strength(a):
    con = sqlite3.connect(R.DB_PATH)
    v, days, ym, hs = currency_values(con)
    rates = CT.load_monthly_rates(con)
    lv = {c: np.log(v[c]) for c in CCYS}
    rng = np.random.default_rng(7)

    def mom(L):
        def f(i):
            if i < L:
                return None
            sc = {c: lv[c][i] - lv[c][i - L] for c in CCYS}
            o = sorted(CCYS, key=lambda c: sc[c])
            return (o[-1], o[0])
        return f

    def carry(i):
        sc = {c: CT.rate_at(rates, c, ym[i] + 1) for c in CCYS}
        if any(x is None for x in sc.values()):
            return None
        o = sorted(CCYS, key=lambda c: sc[c])
        return (o[-1], o[0])

    print("【4. 通貨の強弱の順位】1位を買い・5位を売り、5営業日ごとに入れ替え。偶然の確率=ランダムな2通貨の売買(200回)が実際以上だった割合")
    rand = []
    for _ in range(200):
        picks = {}

        def rnd(i, picks=picks):
            if i not in picks:
                c = rng.choice(len(CCYS), 2, replace=False)
                picks[i] = (CCYS[c[0]], CCYS[c[1]])
            return picks[i]
        rand.append(strength_returns(v, ym, hs, rates, rnd, False))
    for name, fn, sw in (("勢い21日(スワップなし)", mom(21), False), ("勢い63日(スワップなし)", mom(63), False),
                         ("金利の順位(スワップなし)", carry, False), ("金利の順位(スワップあり)", carry, True)):
        r = strength_returns(v, ym, hs, rates, fn, sw)
        show_stats(name, days, r, beat_by_period(days, r, rand) if not sw else None)
    return 0


# ---------------------------------------------------------------- 5. 値動きの荒さに応じたキャリー
def cmd_volcarry(a):
    con = sqlite3.connect(R.DB_PATH)
    data, rates = load_fred(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    vix = CT.load_vix(con)
    print("【5. キャリーの保有量を値動きの荒さで調整】6組等配分。重み=直近252日の標準偏差の中央値÷直近60日の標準偏差(0〜3)")
    for sw_name, rt in (("スワップなし", rates0), ("スワップあり", rates)):
        ser_a, ser_v = {}, {}
        for s, D in data.items():
            me, mp = CT.signals(D, s, rates, vix, "carry")
            r, p = CT.daily_returns(D, s, rt, me, mp, 1, 0.0)
            pr = np.r_[0.0, D["mc"][1:] / D["mc"][:-1] - 1]
            n = len(pr)
            sig = np.full(n, np.nan)
            for i in range(61, n):
                sig[i] = pr[i - 60:i].std(ddof=1)
            ref = np.full(n, np.nan)
            for i in range(61 + 252, n):
                ref[i] = np.nanmedian(sig[i - 252:i])
            with np.errstate(invalid="ignore", divide="ignore"):
                w = np.clip(ref / sig, 0, 3)
            w = np.where(np.isfinite(w), w, 1.0)
            rv = w * r - np.abs(np.diff(np.r_[w[0], w])) * np.abs(p) * D["hs"]
            ser_a[s] = (D["ts"] // 86400, r)
            ser_v[s] = (D["ts"] // 86400, rv)
        d1, ra = CT.portfolio(ser_a)
        d2, rv = CT.portfolio(ser_v)
        show_stats(f"キャリー(調整なし・{sw_name})", d1, ra)
        show_stats(f"キャリー(荒さで調整・{sw_name})", d2, rv)
    return 0


# ---------------------------------------------------------------- 6. 金利差の変化
def ratechg_signals(D, sym, rates, both):
    me = CT.month_ends(D["ym"])
    pos = np.zeros(len(me), dtype=np.int64)
    b, q = CT.PAIR_CCY[sym]
    for k, i in enumerate(me):
        ym = D["ym"][i] + 1
        now = (CT.rate_at(rates, b, ym), CT.rate_at(rates, q, ym))
        old = (CT.rate_at(rates, b, ym - 3), CT.rate_at(rates, q, ym - 3))
        if None in now or None in old:
            continue
        dlt = (now[0] - now[1]) - (old[0] - old[1])
        sg = int(np.sign(round(dlt, 6)))
        if both:
            ca = int(np.sign(now[0] - now[1]))
            sg = sg if sg == ca else 0
        pos[k] = sg
    return me, pos


def cmd_ratechg(a):
    con = sqlite3.connect(R.DB_PATH)
    data, rates = load_fred(con)
    rates0 = {c: {} for c in CT.RATE_SID}
    rng = np.random.default_rng(11)
    print("【6. 金利差の変化】月末に、金利差の3か月前からの変化の向きに保有。6組等配分。偶然の確率=向きだけをランダムにした200回(スワップなし)")
    for name, both in (("金利差の変化", False), ("金利差の変化×キャリーの向き", True)):
        for sw_name, rt in (("スワップなし", rates0), ("スワップあり", rates)):
            ser, sigs = {}, {}
            for s, D in data.items():
                me, mp = ratechg_signals(D, s, rates, both)
                r, _ = CT.daily_returns(D, s, rt, me, mp, 1, 0.0)
                ser[s] = (D["ts"] // 86400, r)
                sigs[s] = (me, mp)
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
                beat = beat_by_period(days, pr, rl)
            show_stats(f"{name}({sw_name})", days, pr, beat)
    return 0


# ---------------------------------------------------------------- 曜日(売買できる時刻で約定)
def cmd_weekday(a):
    set_old(a)
    con = sqlite3.connect(R.DB_PATH)
    evh = ev_hours_of(con)
    pers = [p for p, _ in TR.PERIODS]
    tab = {}
    jp = {}
    cost = {}
    for per, (t0, t1) in TR.PERIODS:
        for sym in TR.SYMS:
            ts0 = time.time()
            try:
                bars = load_bars(con, sym, t0, t1)
            except SystemExit as e:
                print(f"  {per} {sym}: 飛ばしました({e})", flush=True)
                continue
            b = bars[1440]
            tm = TR.exec_view(b, 1440, bars, evh)
            ban, mid = tm["ban"], tm["mid"]
            _, wd, _, _, days = TR.jst_parts(tm["t0"])
            r = (mid[1:] - mid[:-1]) / mid[:-1] * 1e4
            ok = ~ban[:-1] & ~ban[1:]
            w = wd[:-1]
            for k in range(5):
                tab[(per, sym, k)] = r[ok & (w == k)]
            cost[(per, sym)] = TR.OANDA[sym] / np.nanmedian(mid) * 1e4
            if sym in JPY4:
                for dd, k, x in zip(days[:-1][ok], w[ok], r[ok]):
                    jp.setdefault(per, {}).setdefault((dd, k), []).append(x)
            print(f"  {per} {sym}: 完了 ({time.time() - ts0:.0f}秒)", flush=True)
    wn = "月火水木金"
    print("\n【曜日の偏り(約定=その日の売買禁止でない最初の1時間足の始値、翌営業日の約定まで)】その曜日の平均 / 他の曜日との差 t値。探索 | 確認")
    for sym in TR.SYMS:
        cs = " | ".join(f"{cost[(p, sym)]:.1f}" for p in pers if (p, sym) in cost)
        print(f"  ■ {sym}  往復スプレッド {cs}bps")
        for k in range(5):
            cells = []
            for p in pers:
                if (p, sym, k) not in tab:
                    cells.append("-")
                    continue
                x = tab[(p, sym, k)]
                o = np.concatenate([tab[(p, sym, j)] for j in range(5) if j != k])
                dm, tv = welch(x, o)
                cells.append(f"{len(x)}日 平均{x.mean():+.2f} 差{dm:+.2f} t{tv:.2f}")
            print(f"    {wn[k]}曜: {cells[0]} | {cells[1]}")
    print("  ■ 円を含む4組の平均(同じ日の4組の平均を1つの値とする)")
    for k in range(5):
        cells = []
        for p in pers:
            if p not in jp:
                cells.append("-")
                continue
            vals = {kk: np.array([np.mean(v) for (dd, w_), v in jp[p].items() if w_ == kk]) for kk in range(5)}
            x = vals[k]
            o = np.concatenate([vals[j] for j in range(5) if j != k])
            dm, tv = welch(x, o)
            cells.append(f"{len(x)}日 平均{x.mean():+.2f} 差{dm:+.2f} t{tv:.2f}")
        print(f"    {wn[k]}曜: {cells[0]} | {cells[1]}")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in ("bigbar", "calendar", "event", "strength", "volcarry", "ratechg", "weekday"):
        q = sub.add_parser(c)
        if c in ("bigbar", "calendar", "weekday"):
            q.add_argument("--old", action="store_true")
    a = p.parse_args()
    fn = {"bigbar": cmd_bigbar, "calendar": cmd_calendar, "event": cmd_event,
          "strength": cmd_strength, "volcarry": cmd_volcarry, "ratechg": cmd_ratechg, "weekday": cmd_weekday}[a.cmd]
    sys.exit(fn(a))


if __name__ == "__main__":
    main()
