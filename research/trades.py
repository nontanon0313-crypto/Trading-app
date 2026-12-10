#!/usr/bin/env python3
"""全手法を、1回の売買ごとに記録し、売買の条件ごとに集計する(OANDA東京サーバー・スタンダードプランのコスト)。

  python trades.py run --base h1     # 1時間足のデータで、1時間足・4時間足・日足の売買(6銘柄)
  python trades.py run --base m1     # 1分足のデータで、5分足の売買(6銘柄)
  python trades.py run --base h1 --cost standard   # コストを東京サーバー・スタンダードプランにする(既定はNYサーバー・プロコース)
  python trades.py run --base h1 --sides    # シグナルを「両方・買い側のみ・売り側のみ」の3通りに分けて測る(下記)
  python trades.py run --base h1 --old      # 期間を 2003〜2011年(探索) / 2012〜2020年(確認) にする(1時間足が揃ってから)
  python trades.py run --base h1 --sides --family チャートパターン   # チャートパターンだけ(節目38.2%。→ trades_h1_sides_chart.csv.gz)
  python trades.py run --base h1 --sides --family チャートパターン --fine   # 節目23.6%だけ(→ trades_h1_sides_chart_fine.csv.gz)

対象: patterns.pyの全62パターン(決済はヒゲ・実体の2通り、向きは元の向き・逆向きの2通り)。銘柄は為替6銘柄(金・銀は除外)。
期間: 探索(2021〜2023年)と確認(2024〜2025年)を別々に測る。2026年は使わない。

定義(結果を見る前に固定):
  - 足: 4時間足・日足は、ニューヨーク市場の終了(東部時間17:00)で区切る(OANDAのMT5のチャートと同じ。日曜・土曜の短い足は作らない)。
  - 約定: シグナルは足の終値で判定し、次の足の始値で約定する。日足は、次の足の始まり(日本時間6〜7時)が売買禁止の時間のため、
    その日の売買禁止でない最初の1時間足の始値(通常は9時)で約定する。損益は、Dukascopyの中値(売値と買値の平均)の変化から、コストを引く。
  - コスト: OANDAのスプレッドの公表値の下限を、1回の売買(入ってから出るまで)で1回分払う(入りと出で半分ずつ)。
    既定(--cost pro)は、REST APIで使うNYサーバー・プロコース(ドル円0.8銭、ユーロ円1.3銭、ポンド円2.8銭、豪ドル円1.6銭、
    ユーロドル0.8pips、ポンドドル1.3pips)。--cost standard は東京サーバー・スタンダードプラン(ドル円0.4銭など)。
  - スワップ: 損益にも条件にも含めない(売買のタイミングの評価に、通貨選び・保有の効果を混ぜないため)。
  - 売買禁止(エントリーしない。約定する時刻=次の足の始値で判定。時刻は日本時間):
      毎日4:00〜8:59 / 雇用統計・CPI・FOMCの発表時刻を含む1時間 / 年末年始(12/24〜1/3) /
      約定する足の始値のDukascopyのスプレッドが、その銘柄のその期間の中央値の2倍以上(突発ニュース等で広がったとみなす)
  - 売買禁止の時間に決済が来た場合(3通りを別々に測る):
      A: そのまま決済する。決済側のコストは、Dukascopyのその時のスプレッドとOANDAの最低値の大きい方の半分。
      B: 売買禁止でない最初の足の始値まで待って決済する(待つ間の値動きも損益に含む)。4時間足は、禁止が明けた最初の
         1時間足の始値(通常9時)で決済する。
      C: 毎日4:00に入る前に必ず決済する(4:00以降の最初の足の始値で決済。コストはOANDAの最低値)。それ以外はAと同じ。
         4時間足・日足は、足が4:00をまたぐため対象外。
  - 高ボラ時間(含めた場合と除いた場合を別々に集計): 約定する時刻が、9時台(仲値)・10時台(東京オープン)・
    22時半を含む1時間(米国の指標。夏時間は21時半)・3時台(FOMC)。
  - 売買の条件(シグナルが出た足の確定時点で分かる情報。向きに関する条件は、売買の向きと同じ=+1、逆=-1、不明=0):
      時刻(約定する時刻、0〜23時) / 曜日(約定する日) / 同じ足のトレンド(波の定義38.2%の現在の波の向き) /
      上位足のトレンド(5分足→1時間足・4時間足、1時間足→4時間足・日足、4時間足→日足。確定した上位足の現在の波の向き) /
      経済指標(雇用統計・CPI・FOMCの発表前24時間以内=1、発表後24時間以内=2、それ以外=0) /
      VIX(前日までの値が20以上=+1、未満=-1) / 米実質金利(20営業日前より上昇=+1、低下=-1) /
      上位足ラインまでの距離(売買の向きにある上位足のライン(下記)までの距離÷直前の波形。0.5未満=0、0.5〜1=1、1〜2=2、2以上=3、ライン・波形なし=9) /
      直前の波形の大きさ(直前の波形÷約定前の足のATR(14)。1未満=0、1〜2=1、2〜4=2、4以上=3、なし=9) /
      相場の状態・相場の状態(上位足)(patterns.market_state。シグナルの足と、1つ上の時間足(1時間足→4時間足、4時間足→日足、
      日足→週足。確定した足)で判定。1急騰 2急落 3上昇からのレンジ 4下降からのレンジ 5上昇トレンド 6下降トレンド 0その他。
      売買の向きに揃えない)
  - 結果の7分類(決済したときの値動き=中値の変化で判定。上から順に当てはめる):
      上位足のライン: 約定した時点で確定している、上位足(5分足→1時間足、1時間足→4時間足、4時間足→日足、日足→週足)の
        直近3つの高値のうち約定価格より上で最も近いもの(レジスタンス)と、直近3つの安値のうち下で最も近いもの(サポート)。
        高値・安値は波の定義(38.2%の戻り)で決める。
      トレンド転換プラス/マイナス: 保有中(約定した足〜決済の前の足)に、売買の向き/逆向きの上位足のラインを、
        この売買の決済と同じブレイクの定義(ヒゲ=高値・安値、実体=終値)で抜け、決済時の値動きがプラス/マイナス。
      大きくプラス/マイナス: 値動きが、直前の波形(約定した時点で確定している、同じ時間足の最後の1波の値幅)の2倍以上。
      スプレッド以内: 値動きの大きさが、OANDAのスプレッド(ドル円0.8銭など)以内。
      僅かにプラス/マイナス: それ以外。
  - 損益の区分: 1回の売買の損益(%、レバレッジなし)を、-1%以下 / -1%〜0%を0.1%刻み / 0%〜1%を0.1%刻み / 1%以上 の22区分に分ける。
  - 時給・日給・月給・年給: 6銘柄に資金を等しく分け、銘柄ごとに売買を複利で積み重ねた、期間全体の収益を、
    1時間・1日・1か月・1年あたりの複利に換算する(暦の時間。レバレッジなし)。

  - シグナルの分け方(--sides。結果を見る前に固定):
      両方: 今までどおり(買いのシグナルで買い、売りのシグナルで売る)。
      買い側のみ: 売りのシグナルでは入らない。売り側のみ: 買いのシグナルでは入らない。決済は今までと同じ(逆ブレイク等)。
      逆向きは、それぞれのシグナルで反対に入る(買い側のみ・逆向き = 買いのシグナル(下げ止まり・上昇の合図)で売る)。
      それ以外の定義は上と同じ。「両方」の結果は、--sides なしの結果と完全に一致する(selftest_sides.py で確認)。
  - --sides の候補の規則(高ボラ時間込み・条件なしの全体):
      候補 = 探索期間で売買30回以上・t値2以上(元の向き・逆向きとも)。確認期間でもt値2以上なら「確認期間で残った」(仮の判定。
      確認期間は「両方」の成績を既に見ているため)。本当の判定は2003〜2020年(--old)で、両方の期間でt値2以上なら「残った」。
      偶然の目安: 元の向き・逆向きを別々に数え、t値2以上・-2以下の数を、それぞれ「30回以上売買した設定の数×2.28%」と並べる。
      分け方ごとに別々に数える。コストを引いているため、値動きがランダムでも平均はマイナスに寄り、t値-2以下は目安より
      多く、2以上は目安より少なく出る(模擬データで確認)。偶然との比較は、主にt値2以上の数で見る。

出力: results/trades_<base>.csv.gz(設定×期間×高ボラ時間の扱い×条件ごとの集計) と、画面への要約。
      --sides は results/trades_<base>_sides.csv.gz(「向き」の次に「シグナル」の列)。--old はファイル名の末尾に _old。
"""
import argparse
import csv
import datetime as dt
import gzip
import math
import os
import sqlite3
import sys
import time

import numpy as np

import env
import patterns as P
import research as R
import trend as T

SYMS = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "EURUSD", "GBPUSD")
# コスト(スプレッドの公表値の下限、価格の単位)。pro=OANDA NYサーバー・プロコース(REST APIで使う口座)、standard=東京サーバー・スタンダードプラン
COSTS = {"pro": {"USDJPY": 0.008, "EURJPY": 0.013, "GBPJPY": 0.028, "AUDJPY": 0.016, "EURUSD": 0.00008, "GBPUSD": 0.00013},
         "standard": {"USDJPY": 0.004, "EURJPY": 0.004, "GBPJPY": 0.009, "AUDJPY": 0.006, "EURUSD": 0.00005, "GBPUSD": 0.00008}}
OANDA = dict(COSTS["pro"])
PAIR_CCY = {"USDJPY": ("USD", "JPY"), "EURJPY": ("EUR", "JPY"), "GBPJPY": ("GBP", "JPY"), "AUDJPY": ("AUD", "JPY"),
            "EURUSD": ("EUR", "USD"), "GBPUSD": ("GBP", "USD")}
RATE_SID = {"USD": "IR3TIB01USM156N", "JPY": "IR3TIB01JPM156N", "EUR": "IR3TIB01EZM156N",
            "GBP": "IR3TIB01GBM156N", "AUD": "IR3TIB01AUM156N"}
PERIODS = (("探索", R.EXPLORE), ("確認", R.CONFIRM))
BASE_TFS = {"h1": (60, 240, 1440), "m1": (5,)}
HTF_OF = {5: (60, 240), 60: (240, 1440), 240: (1440,), 1440: ()}
EXITS = ("ヒゲ", "実体")
JST = 9 * 3600
EDGES = np.round(np.r_[np.arange(-1.0, 0.0, 0.1), np.arange(0.0, 1.01, 0.1)], 1)   # 21個の境界 → 22区分
BIN_LABELS = ["-1%以下"] + [f"{EDGES[k]:+.1f}〜{EDGES[k + 1]:+.1f}%" for k in range(len(EDGES) - 1)] + ["+1%以上"]
COND_NAMES = ("時刻", "曜日", "同じ足のトレンド", "上位足1のトレンド", "上位足2のトレンド", "経済指標", "VIX", "米実質金利",
              "上位足ラインまでの距離", "直前の波形の大きさ")
DIR_CONDS = {"同じ足のトレンド", "上位足1のトレンド", "上位足2のトレンド", "上位足ラインまでの距離"}
CAT_LABELS = ["転換マイナス", "大きくマイナス", "僅かにマイナス", "スプレッド以内", "僅かにプラス", "大きくプラス", "転換プラス"]
LINE_TF = {5: 60, 60: 240, 240: 1440, 1440: 10080}       # トレンド転換の判定に使う上位足


# ---------- 時刻 ----------
def jst_parts(ts):
    j = ts + JST
    hour = (j // 3600) % 24
    wday = ((j // 86400) + 3) % 7            # 月曜=0
    days = (j // 86400).astype("datetime64[D]")
    month = days.astype("datetime64[M]").astype(np.int64) % 12 + 1
    mday = (days - days.astype("datetime64[M]")).astype(np.int64) + 1
    return hour, wday, month, mday, days


def us_data_hour(days):
    """米国の指標(東部時間8:30)の日本時間の時(冬22時、夏21時)"""
    out = np.empty(len(days), dtype=np.int64)
    cache = {}
    for k, d in enumerate(days.astype(np.int64)):
        if d not in cache:
            cache[d] = 21 if env.us_is_dst(dt.date(1970, 1, 1) + dt.timedelta(days=int(d))) else 22
        out[k] = cache[d]
    return out


def time_masks(b, ev_hours):
    ts = b["t0"]                                 # 約定する時刻 = 足の最初の実際の足の時刻
    hour, wday, month, mday, days = jst_parts(ts)
    night = (hour >= 4) & (hour <= 8)
    yearend = ((month == 12) & (mday >= 24)) | ((month == 1) & (mday <= 3))
    event = np.isin(ts // 3600, ev_hours)
    spr = b["ao"] - b["bo"]
    spike = spr >= 2 * np.median(spr)
    ban = night | yearend | event | spike
    hv = (hour == 9) | (hour == 10) | (hour == 3) | (hour == us_data_hour(days))
    return {"hour": hour, "wday": wday, "night": night, "ban": ban, "hv": hv, "spr": spr,
            "n_ban": {"4〜9時": int(night.sum()), "年末年始": int(yearend.sum()), "指標": int(event.sum()), "スプレッド2倍": int(spike.sum())}}


def exec_view(b, tf, bars, ev_hours):
    """約定する時刻・価格の配列(足ごと)。日足は、足の始まり(ニューヨーク市場の終了=日本時間6〜7時)が売買禁止の時間に入るため、
    その日の売買禁止でない最初の1時間足の始値(通常は9時)で約定する。その日のうちに約定できなければ、その足は売買禁止とする。"""
    tm = time_masks(b, ev_hours)
    tm["mid"] = (b["ao"] + b["bo"]) / 2
    tm["t0"] = b["t0"]
    if tf != 1440 or 60 not in bars:
        return tm
    h = bars[60]
    th = time_masks(h, ev_hours)
    nh = len(h["t0"])
    nx = np.r_[next_ok(th["ban"]), nh]
    j = nx[np.searchsorted(h["t0"], b["t0"])]
    jj = np.minimum(j, nh - 1)
    nextstart = np.r_[b["t0"][1:], np.iinfo(np.int64).max]
    ok = (j < nh) & (h["t0"][jj] < nextstart)
    out = {k: th[k][jj] for k in ("hour", "wday", "night", "hv", "spr")}
    out["ban"] = ~ok
    out["mid"] = ((h["ao"] + h["bo"]) / 2)[jj]
    out["t0"] = h["t0"][jj]
    out["n_ban"] = {"その日に約定できない": int((~ok).sum())}
    return out


class RangeMax:
    """区間[l, r]の最大値を一度に多数求める(スパーステーブル)"""

    def __init__(self, a):
        self.t = [np.asarray(a, dtype=np.float64)]
        k = 1
        while 2 * k <= len(a):
            p = self.t[-1]
            self.t.append(np.maximum(p[:-k], p[k:]))
            k *= 2

    def query(self, lo, hi):
        ln = hi - lo + 1
        j = np.floor(np.log2(np.maximum(ln, 1))).astype(np.int64)
        out = np.empty(len(lo))
        for q in np.unique(j):
            m = j == q
            tq = self.t[q]
            out[m] = np.maximum(tq[lo[m]], tq[hi[m] - (1 << q) + 1])
        return out


def line_view(b, hb, mid):
    """各足を約定の足としたときの、上位足のライン(上・下)。上位足の足の始まりが約定時刻以前のものの状態(確定した節目のみ)"""
    hs = P.pivot_state(hb["bh"], hb["bl"])
    k = np.searchsorted(hb["ts"], b["t0"], side="right") - 1
    ok = k >= 0
    kk = np.maximum(k, 0)
    hv, lv = hs["hv"][kk], hs["lv"][kk]
    m = mid[:, None]
    up = np.where(np.isfinite(hv) & (hv > m), hv, np.inf).min(axis=1)
    dn = np.where(np.isfinite(lv) & (lv < m), lv, -np.inf).max(axis=1)
    up = np.where(ok & np.isfinite(up), up, np.nan)
    dn = np.where(ok & np.isfinite(dn), dn, np.nan)
    return up, dn


def wave_view(cx):
    """各足を約定の足としたときの、直前の波形(確定した最後の2つの節目の差)と、約定前の足のATR"""
    pv = cx.S["pv"]
    w = np.abs(pv[:, -1] - pv[:, -2])
    atr = np.r_[np.nan, cx.atr[:-1]]
    return w, atr


def bin_code(v, edges):
    """edgesで区切った区分(0,1,2,...)。値がない場合は9"""
    out = np.searchsorted(np.asarray(edges), v, side="right").astype(np.int64)
    return np.where(np.isfinite(v), out, 9)


def classify(dd, move, spread, wave, brk_fav, brk_adv):
    """結果の7分類(-3〜+3)。move: 売買の向きの値動き(価格)"""
    c = np.where(move > 0, 1, -1)
    c = np.where(np.abs(move) <= spread, 0, c)
    big = np.isfinite(wave) & (np.abs(move) >= 2 * wave)
    c = np.where(big, np.where(move > 0, 2, -2), c)
    c = np.where((move > 0) & brk_fav, 3, c)
    c = np.where((move < 0) & brk_adv, -3, c)
    return c


def h1_view(bars, ev_hours):
    """1時間足の、約定できる最初の足を探すための配列(4時間足のBで、決済を待つ場合に使う)"""
    if 60 not in bars:
        return None
    h = bars[60]
    th = time_masks(h, ev_hours)
    return {"t0": h["t0"], "mid": (h["ao"] + h["bo"]) / 2, "nx": np.r_[next_ok(th["ban"]), len(h["t0"])]}


def exit_points(tm, x, xo, var, tf, hv):
    """決済の時刻と中値。4時間足でBのとき、禁止の時間で決済を待った場合は、禁止が明けた最初の1時間足の始値
    (通常は日本時間9時)で決済する(4時間足の次の足を待たない。実際の運用と同じ)。"""
    t, px = tm["t0"][x].astype(np.int64), tm["mid"][x].astype(np.float64)
    if var != "B" or tf != 240 or hv is None:
        return t, px
    dl = np.flatnonzero(x != xo)
    if len(dl):
        nh = len(hv["t0"])
        j = hv["nx"][np.searchsorted(hv["t0"], tm["t0"][xo[dl]])]
        jj = np.minimum(j, nh - 1)
        ok = (j < nh) & (hv["t0"][jj] < t[dl])
        t[dl[ok]] = hv["t0"][jj[ok]]
        px[dl[ok]] = hv["mid"][jj[ok]]
    return t, px


# ---------- 売買 ----------
def next_ok(ban):
    n = len(ban)
    idx = np.where(~ban, np.arange(n), n)
    return np.minimum.accumulate(idx[::-1])[::-1]


def simulate(long, short, exl, exs, ban, nxt, force, variant, n):
    """戻り値: [(向き, 約定足, 決済足, 強制決済か, 本来の決済足)]。決済済みのみ。Bで待った場合は、決済足≠本来の決済足。"""
    trades = []
    pos, entry, wait = 0, -1, -1
    ev = np.flatnonzero(long | short | exl | exs | force)
    for i in ev:
        e = i + 1
        if e >= n:
            break
        if e < wait:
            continue
        if pos != 0:
            forced = variant == "C" and force[i]
            hit = (pos == 1 and exl[i] and not exs[i]) or (pos == -1 and exs[i] and not exl[i])
            if hit or forced:
                x = e
                if variant == "B" and ban[x]:
                    x = int(nxt[x])
                    if x >= n:
                        break
                trades.append((pos, entry, x, bool(forced and not hit), e))
                pos = 0
                if x > e:
                    wait = x
                    continue
        if pos == 0 and not (long[i] and short[i]) and not ban[e]:
            if long[i]:
                pos, entry = 1, e
            elif short[i]:
                pos, entry = -1, e
    return trades


# ---------- 金利・VIX・実質金利・指標 ----------
def load_env(con):
    rates = {}
    for cur, sid in RATE_SID.items():
        d = {}
        for date, v in con.execute("SELECT date,value FROM macro WHERE series=?", (sid,)):
            d[(int(date[:4]) - 1970) * 12 + int(date[5:7]) - 1] = v
        if not d:
            raise SystemExit(f"金利({cur}: {sid})がありません。python fetch_rates.py run を実行してください")
        rates[cur] = d
    macro = {}
    for key in ("DFII10", "VIXCLS"):
        rows = con.execute("SELECT date,value FROM macro WHERE series=? ORDER BY date", (key,)).fetchall()
        if not rows:
            raise SystemExit(f"{key}がありません。python fetch_macro.py run を実行してください")
        days = np.array([(dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days for d, _ in rows], dtype=np.int64)
        vals = [v for _, v in rows]
        macro[key] = (days, env.real_rate_state(vals) if key == "DFII10" else env.vix_state(vals))
    ev = np.array([r[0] for r in con.execute("SELECT ts FROM events ORDER BY ts")], dtype=np.int64)
    if not len(ev):
        raise SystemExit("経済指標の日時がありません。python fetch_macro.py run を実行してください")
    return rates, macro, ev


def rate_diff_month(rates, sym, ym):
    b, q = PAIR_CCY[sym]
    for k in range(1, 7):
        rb, rq = rates[b].get(ym - k), rates[q].get(ym - k)
        if rb is not None and rq is not None:
            return rb - rq
    return 0.0


# ---------- 集計 ----------
class Agg:
    """キー → [件数, 合計, 二乗和, 勝ち数, 保有時間の合計, 22区分の件数, 7分類の件数]"""

    def __init__(self):
        self.d = {}

    def add(self, key, net, hold, groups, cat):
        """groups: {条件名: 値の配列}。全体と、条件ごとの値で集計する。cat: 結果の7分類(-3〜+3)"""
        bins = np.searchsorted(EDGES, net / 100.0, side="right")     # 0..21(区分は%で判定)
        self._add(key + ("全体", 0), net, hold, bins, cat)
        for name, vals in groups.items():
            for v in np.unique(vals):
                m = vals == v
                self._add(key + (name, int(v)), net[m], hold[m], bins[m], cat[m])

    def _add(self, key, net, hold, bins, cat):
        r = self.d.get(key)
        if r is None:
            r = self.d[key] = [0, 0.0, 0.0, 0, 0.0, np.zeros(22, dtype=np.int64), np.zeros(7, dtype=np.int64)]
        r[0] += len(net)
        r[1] += float(net.sum())
        r[2] += float((net * net).sum())
        r[3] += int((net > 0).sum())
        r[4] += float(hold.sum())
        r[5] += np.bincount(bins, minlength=22)
        r[6] += np.bincount(cat + 3, minlength=7)


SIDES = ("両方", "買い側のみ", "売り側のみ")
P_CHANCE = 0.0228          # t値2以上(片側)が偶然に出る割合の目安


def run_symbol(con, sym, base, t0, t1, envd, agg, comp, period, sides=("両方",), side_key=False, family=None, fine=None):
    rates, macro, ev = envd
    tfs = BASE_TFS[base]
    m = P.load_m1_active(con, sym, t0, t1) if base == "m1" else R.load_1m(con, sym, t0, t1, table="h1")
    need = sorted(set(tfs) | {h for tf in tfs for h in HTF_OF[tf]} | {LINE_TF[tf] for tf in tfs})
    bars = {tf: R.resample(m, tf) for tf in need}
    del m
    dirs = {tf: T.zigzag_dir(bars[tf]["bh"], bars[tf]["bl"]) for tf in need}
    ev_hours = np.unique(ev // 3600)
    h1v = h1_view(bars, ev_hours)
    cost_px = OANDA[sym]
    info = []
    for tf in tfs:
        b = bars[tf]
        n = len(b["ts"])
        cx = P.Ctx(b, sym, tf)
        tm = exec_view(b, tf, bars, ev_hours)
        ban, nxt = tm["ban"], next_ok(tm["ban"])
        force = np.r_[tm["night"][1:] & ~tm["night"][:-1], False]          # 次の足が4時台の最初の足
        mid = tm["mid"]
        # 条件(シグナルの足iで分かる情報。約定の時刻に関するものは足i+1)
        htf = [env.map_to_lower(b["ts"], tf * 60, bars[h]["ts"], h * 60, dirs[h]) for h in HTF_OF[tf]]
        while len(htf) < 2:
            htf.append(np.zeros(n, dtype=np.int8))
        evs = env.event_state(b["ts"], tf * 60, ev)
        vix = env.map_daily_to_bars(b["ts"], tf * 60, *macro["VIXCLS"])
        rr = env.map_daily_to_bars(b["ts"], tf * 60, *macro["DFII10"])
        up_line, dn_line = line_view(b, bars[LINE_TF[tf]], mid)
        wave, atr_prev = wave_view(cx)
        wave_bin = bin_code(wave / atr_prev, [1, 2, 4])
        state = P.market_state(cx)
        hs_tf = LINE_TF[tf]
        state_h = env.map_to_lower(b["ts"], tf * 60, bars[hs_tf]["ts"], hs_tf * 60,
                                   P.market_state(P.Ctx(bars[hs_tf], sym, hs_tf))).astype(np.int64)
        rmax = {"ヒゲ": (RangeMax(b["bh"]), RangeMax(-b["bl"])), "実体": (RangeMax(b["bc"]), RangeMax(-b["bc"]))}
        variants = ("A", "B", "C") if tf <= 60 else ("A", "B")
        info.append(f"{tf}分足{n}本 売買禁止の足: " + " ".join(f"{k}{v}" for k, v in tm["n_ban"].items()))
        for name, fam_, _, fn in P.SIGNALS:
            if family and fam_ != family:
                continue
            if fine is not None and name.endswith(P.FINE_TAG) != fine:
                continue
            long0, short0 = fn(cx)
            for side in sides:
                long = long0 if side != "売り側のみ" else np.zeros_like(long0)
                short = short0 if side != "買い側のみ" else np.zeros_like(short0)
                for exd in EXITS:
                    up, dn = cx.brk[exd]
                    for var in variants:
                        tr = simulate(long, short, dn, up, ban, nxt, force, var, n)
                        if not tr:
                            continue
                        a = np.array(tr, dtype=np.int64)
                        d, e, x, fo, xo = a[:, 0], a[:, 1], a[:, 2], a[:, 3].astype(bool), a[:, 4]
                        i = e - 1
                        tx, mx = exit_points(tm, x, xo, var, tf, h1v)
                        gross = (mx - mid[e]) / mid[e] * 1e4
                        exit_half = np.where((var != "B") & ban[x] & ~fo, np.maximum(cost_px, tm["spr"][x]), cost_px) / 2
                        cost = (cost_px / 2 + exit_half) / mid[e] * 1e4
                        hold = (tx - tm["t0"][e]) / 3600.0
                        hi_max = rmax[exd][0].query(e, np.maximum(x - 1, e))         # 保有中の高値(実体なら終値)の最大
                        lo_min = -rmax[exd][1].query(e, np.maximum(x - 1, e))        # 保有中の安値(実体なら終値)の最小
                        brk_up = np.isfinite(up_line[e]) & (hi_max > np.nan_to_num(up_line[e], nan=np.inf))
                        brk_dn = np.isfinite(dn_line[e]) & (lo_min < np.nan_to_num(dn_line[e], nan=-np.inf))
                        move_long = mx - mid[e]
                        for inv in (False, True):
                            dd = -d if inv else d
                            net = dd * gross - cost
                            long_side = dd > 0
                            cat = classify(dd, dd * move_long, cost_px, wave[e],
                                           np.where(long_side, brk_up, brk_dn), np.where(long_side, brk_dn, brk_up))
                            dist = np.where(long_side, up_line[e] - mid[e], mid[e] - dn_line[e]) / wave[e]
                            groups = {"時刻": tm["hour"][e], "曜日": tm["wday"][e],
                                      "同じ足のトレンド": dirs[tf][i] * dd, "上位足1のトレンド": htf[0][i] * dd,
                                      "上位足2のトレンド": htf[1][i] * dd, "経済指標": evs[i], "VIX": vix[i],
                                      "米実質金利": rr[i], "上位足ラインまでの距離": bin_code(dist, [0.5, 1, 2]),
                                      "直前の波形の大きさ": wave_bin[e], "相場の状態": state[i],
                                      "相場の状態(上位足)": state_h[i]}
                            groups = {k: np.asarray(v, dtype=np.int64) for k, v in groups.items()}
                            cfg = (base, name, tf, exd, var, "逆向き" if inv else "元の向き") + ((side,) if side_key else ())
                            hvm = tm["hv"][e]
                            for hv_mode, msk in (("高ボラ時間込み", np.ones(len(net), bool)), ("高ボラ時間除外", ~hvm)):
                                if not msk.any():
                                    continue
                                agg.add(cfg + (period, hv_mode), net[msk], hold[msk], {k: v[msk] for k, v in groups.items()},
                                        cat[msk])
                                key = cfg + (period, hv_mode)
                                comp.setdefault(key, {})[sym] = float(np.prod(1 + net[msk] / 1e4))
    return info


def write_csv(path, agg, comp, years, side_key=False):
    k = 1 if side_key else 0
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["データ", "パターン", "時間足", "決済", "禁止時間の決済", "向き"] + (["シグナル"] if side_key else [])
                   + ["期間", "高ボラ時間", "条件", "値",
                    "件数", "平均bps", "標準偏差bps", "t値", "勝率", "平均保有時間", "年給", "月給", "日給", "時給"] + BIN_LABELS
                   + CAT_LABELS)
        for key, r in sorted(agg.d.items(), key=lambda kv: tuple(map(str, kv[0]))):
            n, s, s2, wins, hold, bins, cats = r
            mean = s / n
            sd = math.sqrt(max(s2 / n - mean * mean, 0.0) * n / (n - 1)) if n > 1 else 0.0
            t = mean / (sd / math.sqrt(n)) if sd > 0 else 0.0
            yr = mo = dy = hr = ""
            if key[8 + k] == "全体":
                c = comp.get(key[:8 + k], {})
                if c:
                    tot = float(np.mean([c.get(s_, 1.0) for s_ in SYMS]))
                    y = years[key[6 + k]]
                    a = tot ** (1 / y) - 1 if tot > 0 else -1.0
                    yr, mo = f"{a:.5f}", f"{(1 + a) ** (1 / 12) - 1:.6f}" if a > -1 else ""
                    dy, hr = (f"{(1 + a) ** (1 / 365.25) - 1:.7f}", f"{(1 + a) ** (1 / 8766) - 1:.8f}") if a > -1 else ("", "")
            w.writerow(list(map(str, key)) + [n, f"{mean:.3f}", f"{sd:.3f}", f"{t:.3f}", f"{wins / n:.4f}", f"{hold / n:.2f}",
                                              yr, mo, dy, hr] + [int(v) for v in bins] + [int(v) for v in cats])


def summary(agg, comp, years, base):
    """全体の成績(探索期間の t値の上位)と、確認期間の同じ設定の成績"""
    rows = []
    for key, r in agg.d.items():
        if key[8] != "全体" or key[6] != "探索" or key[7] != "高ボラ時間込み":
            continue
        n, s, s2 = r[0], r[1], r[2]
        if n < 30:
            continue
        mean = s / n
        sd = math.sqrt(max(s2 / n - mean * mean, 0.0) * n / (n - 1))
        rows.append((mean / (sd / math.sqrt(n)) if sd > 0 else 0.0, key, n, mean, r[3] / n))
    rows.sort(key=lambda x: -x[0])
    print(f"\n【全体の成績 上位20】({base}、高ボラ時間込み。t値は探索期間) 設定 | 探索: 件数 平均bps 勝率 t値 | 確認: 件数 平均bps 勝率 t値")
    for t, key, n, mean, wr in rows[:20]:
        k2 = key[:6] + ("確認", key[7], "全体", 0)
        r2 = agg.d.get(k2)
        if r2 and r2[0] > 1:
            m2 = r2[1] / r2[0]
            sd2 = math.sqrt(max(r2[2] / r2[0] - m2 * m2, 0.0) * r2[0] / (r2[0] - 1))
            t2 = m2 / (sd2 / math.sqrt(r2[0])) if sd2 > 0 else 0.0
            c2 = f"{r2[0]} {m2:+.2f} {r2[3] / r2[0] * 100:.0f}% {t2:.2f}"
        else:
            c2 = "-"
        print(f"{key[1]} {key[2]}分 決済{key[3]} 禁止時{key[4]} {key[5]} | {n} {mean:+.2f} {wr * 100:.0f}% {t:.2f} | {c2}")
    print(f"(探索期間で30回以上売買した設定: {len(rows)}通り。うち平均がプラス: {sum(1 for r in rows if r[3] > 0)}通り)")


def tstat(r):
    n, s, s2 = r[0], r[1], r[2]
    if n < 2:
        return 0.0
    m = s / n
    sd = math.sqrt(max(s2 / n - m * m, 0.0) * n / (n - 1))
    return m / (sd / math.sqrt(n)) if sd > 0 else 0.0


def sides_summary(agg, base, old, ref_path=None):
    """分け方ごとの、偶然の目安との比較と、候補(探索期間で30回以上・t値2以上)の確認期間の成績"""
    p1, p2 = ("2003〜2011年", "2012〜2020年") if old else ("探索(2021〜2023年)", "確認(2024〜2025年)")
    print(f"\n【シグナルの分け方ごと】({base}、高ボラ時間込み・条件なし。( )は偶然の目安=30回以上の設定の数×{P_CHANCE * 100:.2f}%。"
          "コストを引いているため、ランダムでもt≤-2は目安より多く、t≥2は少なく出る)")
    print(f"  分け方 向き: 30回以上の設定 | {p1} t≥2 (目安) t≤-2 (目安) | {p2} t≥2 (目安) t≤-2 (目安)")
    for side in SIDES:
        for d in ("元の向き", "逆向き"):
            parts = []
            for per in ("探索", "確認"):
                ts_ = [tstat(r) for key, r in agg.d.items() if key[6] == side and key[5] == d and key[7] == per
                       and key[8] == "高ボラ時間込み" and key[9] == "全体" and r[0] >= 30]
                e = len(ts_) * P_CHANCE
                parts.append((len(ts_), sum(t >= 2 for t in ts_), sum(t <= -2 for t in ts_), e))
            print(f"  {side} {d}: {parts[0][0]}/{parts[1][0]} | {parts[0][1]} ({parts[0][3]:.1f}) {parts[0][2]} ({parts[0][3]:.1f}) | "
                  f"{parts[1][1]} ({parts[1][3]:.1f}) {parts[1][2]} ({parts[1][3]:.1f})")

    def get(key6, per):
        return agg.d.get(key6 + (per, "高ボラ時間込み", "全体", 0))

    if not old:
        cands = [key[:7] for key, r in agg.d.items() if key[7] == "探索" and key[8] == "高ボラ時間込み" and key[9] == "全体"
                 and r[0] >= 30 and tstat(r) >= 2]
        print(f"\n【候補】{p1}で30回以上・t値2以上: {len(cands)}通り。設定 | 探索: 件数 平均bps t値 | 確認: 件数 平均bps t値")
    else:
        cands = []
        if ref_path and os.path.exists(ref_path):
            with gzip.open(ref_path, "rt", encoding="utf-8") as f:
                rd = csv.DictReader(f)
                for r in rd:
                    if (r["期間"] == "探索" and r["高ボラ時間"] == "高ボラ時間込み" and r["条件"] == "全体"
                            and int(r["件数"]) >= 30 and float(r["t値"]) >= 2):
                        cands.append((r["データ"], r["パターン"], int(r["時間足"]), r["決済"], r["禁止時間の決済"], r["向き"], r["シグナル"]))
            print(f"\n【2021〜2023年の候補の、2003〜2020年での成績】{len(cands)}通り(両方の期間でt値2以上なら「残った」)")
        else:
            print(f"\n(2021〜2025年の結果 {ref_path} がないため、候補の判定はしません)")
    kept = 0
    for c in sorted(cands, key=lambda c: -tstat(get(c, "探索") or (0, 0, 0))):
        r1, r2 = get(c, "探索"), get(c, "確認")
        f = lambda r: f"{r[0]} {r[1] / r[0]:+.2f} {tstat(r):.2f}" if r and r[0] else "-"
        ok = bool(r2 and r2[0] >= 2 and tstat(r2) >= 2 and (not old or (r1 and tstat(r1) >= 2)))
        kept += ok
        print(f"  {c[1]} {c[2]}分 決済{c[3]} 禁止時{c[4]} {c[5]} {c[6]} | {f(r1)} | {f(r2)}{' ← 残った' if ok else ''}")
    print(f"  残った: {kept}通り")


def cmd_run(a):
    global PERIODS
    if a.old:
        PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    sides = SIDES if a.sides else ("両方",)
    OANDA.clear()
    OANDA.update(COSTS[a.cost])
    print(f"コスト: {a.cost} " + " / ".join(f"{s} {v}" for s, v in OANDA.items()), flush=True)
    con = sqlite3.connect(R.DB_PATH, timeout=300)   # 取得の処理が書き込み中なら最大5分待つ
    envd = load_env(con)
    agg, comp = Agg(), {}
    years = {name: (t1 - t0) / 86400 / 365.25 for name, (t0, t1) in PERIODS}
    for period, (t0, t1) in PERIODS:
        for sym in SYMS:
            t_s = time.time()
            try:
                info = run_symbol(con, sym, a.base, t0, t1, envd, agg, comp, period, sides, a.sides, a.family,
                                  (a.fine if a.family else None))
            except SystemExit as e:
                print(f"  {period} {sym}: 飛ばしました({e})", flush=True)
                continue
            print(f"  {period} {sym}: 完了 ({time.time() - t_s:.0f}秒) " + " / ".join(info), flush=True)
    os.makedirs(R.OUT_DIR, exist_ok=True)
    stem = f"trades_{a.base}" + ("_sides" if a.sides else "") + ("_chart" if a.family == "チャートパターン" else "") + ("_fine" if a.family and a.fine else "")
    path = os.path.join(R.OUT_DIR, stem + ("_old" if a.old else "") + ".csv.gz")
    write_csv(path, agg, comp, years, a.sides)
    if a.sides:
        sides_summary(agg, a.base, a.old, os.path.join(R.OUT_DIR, stem + ".csv.gz"))
    else:
        summary(agg, comp, years, a.base)
    print(f"\n(設定×期間×高ボラ時間の扱い×条件ごとの集計 {len(agg.d)}行を {path} に保存しました)")
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--base", default="h1", choices=["h1", "m1"])
    r.add_argument("--cost", default="pro", choices=sorted(COSTS))
    r.add_argument("--sides", action="store_true")
    r.add_argument("--old", action="store_true")
    r.add_argument("--family", default=None, help="このグループのパターンだけを測る(例: チャートパターン。メモリと時間を減らすため)")
    r.add_argument("--fine", action="store_true", help="--family と一緒に: 節目23.6%%のパターンだけを測る(付けなければ38.2%%だけ)")
    a = p.parse_args()
    sys.exit({"run": cmd_run}[a.cmd](a))


if __name__ == "__main__":
    main()
