#!/usr/bin/env python3
"""日足の2つの手法を、自動売買と同じ決まりで測る(倍率ごとの複利・最大下落・最悪の清算割合も)。ボット用のデータ取得もここで行う。

  python daily_pf.py run            # 2021〜2023年(探索)と2024〜2025年(確認)
  python daily_pf.py run --old      # 2003〜2011年と2012〜2020年(1時間足が揃ってから)
  python daily_pf.py fetch          # ボット用: 直近のVIX・3か月金利・10年金利をFREDから取り、macro_live表に保存する
                                    #  (研究用のmacro表には入れない。2026年のデータを検証に混ぜないため)

定義(ご確認いただいた内容):
  - 日足: 1時間足から作った日足(ニューヨーク市場の終了で区切る)。約定は、その日の売買禁止でない最初の1時間足の始値(通常9時)。
    足の日付 = 足の最初の1時間足の日本時間の日付。
  - 手法A: 日足の包み足(元の向き)で、スワップの向き(約定日の前月の3か月金利、高い通貨を買う向き)と同じものだけ。
    合図の次の日に約定し、保有日数(既定2日)後の約定時刻に決済。保有中・決済の日の合図は使わない(choose.py と同じ)。
  - 手法B: 長期金利の差の向き(約定日の2か月前までの最新の10年金利。月の値が翌月半ばに公表されるため)に保有。
    VIX(約定日の2日前の米国日付までの最新の終値。前日の終値は約定時点でまだFREDに載らないため)が20以上の日は持たない。
  - 年末年始(12/24〜1/3)はノーポジション: 次の約定日が年末年始に入る日の約定で、A・Bとも決済し、新規は入らない。
    毎日4〜9時・指標の時刻は持ち越す(新規の約定はしない)。約定できない日は、そのまま持ち続ける(Aの決済も次の約定日)。
  - 両建てはしない: 同じ日の処理は「Aの決済 → Bの向き → Aの新規」の順。Aの保有と逆向きのBは0にする(Aの決済後に持つ)。
    Bの保有と逆向きのAの合図は見送る。同じ向きなら両方持つ(量は足し合わせ)。
  - 量: 1つの手法・1組で、重み1 = 資金の6分の1(倍率1)。損益は6組の平均。コストは量の変化×スプレッドの半分(OANDAプロコース)。
    スワップは保有量×3か月金利の差×暦日数/365(choose.py と同じ)。
  - 倍率の表: 日次収益×倍率で複利。最悪の清算割合 = 証拠金率4%×倍率×建玉の重みの合計/6 ÷ (1 + 倍率×その日の最悪の含み損)。
    最悪の含み損は、約定から次の約定までの1時間足の高値・安値(中値)で、全ての組が同時に最も不利な値を付けたとして計算する。
    清算割合が100%以上でロスカット(OANDAのNYサーバー)。
  - 倍率の選び方(結果を見る前に決めた規則): 探索期間で最悪の清算割合が50%以下(2倍の余裕)の倍率のうち、
    探索期間の複利(スワップあり)が最も高いもの。確認期間の成績も並べる。
出力: 画面への要約。
"""
import argparse
import datetime as dt
import sqlite3
import sys

import numpy as np

import carry_trend as CT
import choose as C
import longterm as LT
import patterns as P
import research as R
import trades as TR

JST = 9 * 3600
DEFAULT = {"enabled": True, "倍率": 1.0, "証拠金率": 0.04, "清算割合の上限": 0.5, "調整の幅": 0.1, "symbols": list(TR.SYMS),
           "A": {"enabled": True, "保有日数": 2, "重み": 1.0}, "B": {"enabled": True, "VIX上限": 20.0, "重み": 1.0}}
LEVERAGES = (1, 2, 3, 4, 5, 6, 8, 10, 12, 15)
SIG_ENGULF = {nm: fn for nm, _, _, fn in P.SIGNALS}["包み足"]


# ---------- 共通の判定(検証とボットで同じものを使う) ----------
def is_ye(dn):
    """年末年始(12/24〜1/3)か。dn: 1970-01-01からの日数(日本時間の日付)"""
    d = np.asarray(dn).astype("datetime64[D]")
    m = d.astype("datetime64[M]").astype(np.int64) % 12 + 1
    md = (d - d.astype("datetime64[M]")).astype(np.int64) + 1
    return ((m == 12) & (md >= 24)) | ((m == 1) & (md <= 3))


def month_of(dn):
    return int(np.datetime64(int(dn), "D").astype("datetime64[M]").astype(np.int64))


def carry_dir(rates, sym, ym):
    """スワップの向き: 月ymの前月(なければ6か月前まで)の3か月金利で、高い通貨を買う向き"""
    return int(C.carry_sign(rates, sym, np.array([ym]))[0])


def y10_dir(y10, sym, ym):
    """長期金利の差の向き: 月ymの2か月前までの最新の10年金利で、高い通貨を買う向き"""
    b, q = CT.PAIR_CCY[sym]
    vb, vq = LT.val(y10.get(b, {}), ym - 2), LT.val(y10.get(q, {}), ym - 2)
    if vb is None or vq is None or vb == vq:
        return 0
    return 1 if vb > vq else -1


def vix_at(vd, vv, dn):
    """約定日dnの2日前(米国日付)までの最新のVIXと、その日付。なければ(nan, None)"""
    j = int(np.searchsorted(vd, dn - 1, side="left")) - 1
    return (float(vv[j]), int(vd[j])) if j >= 0 else (float("nan"), None)


def check_cfg(d):
    """strategies.json の daily の誤りのリスト"""
    errs = []
    for k in ("倍率", "証拠金率", "清算割合の上限", "調整の幅"):
        if not isinstance(d.get(k), (int, float)) or d[k] <= 0:
            errs.append(f"daily: {k} は正の数")
    if not d.get("symbols") or any(x not in TR.SYMS for x in d["symbols"]):
        errs.append(f"daily: symbols は {TR.SYMS} から選ぶ")
    a, b = d.get("A", {}), d.get("B", {})
    if not isinstance(a.get("保有日数"), int) or a["保有日数"] < 1:
        errs.append("daily: A の保有日数は1以上の整数")
    for nm, s in (("A", a), ("B", b)):
        if not isinstance(s.get("重み"), (int, float)) or s["重み"] <= 0:
            errs.append(f"daily: {nm} の重みは正の数")
    if not isinstance(b.get("VIX上限"), (int, float)):
        errs.append("daily: B の VIX上限は数")
    return errs


def with_default(d):
    out = dict(DEFAULT, **(d or {}))
    out["A"] = dict(DEFAULT["A"], **(d or {}).get("A", {}))
    out["B"] = dict(DEFAULT["B"], **(d or {}).get("B", {}))
    return out


# ---------- 検証(足をまとめて計算) ----------
def positions(b, tm, sym, rates, y10, vd, vv, cfg):
    """日ごとの手法A・Bの量(約定iから約定i+1まで)と、日ごとの約定の有無。cfg: daily の設定"""
    n = len(b["t0"])
    bd = (b["t0"] + JST) // 86400
    ye = is_ye(bd)
    flat = np.r_[~ye[:-1] & ye[1:], False]
    ban = tm["ban"] | ye
    lg, sh = SIG_ENGULF(P.Ctx(b, sym, 1440))
    ca, cb = cfg["A"], cfg["B"]
    nd = ca["保有日数"]
    posA, posB = np.zeros(n), np.zeros(n)
    a_dir, a_exit, last_exit, b_dir = 0, -1, -1, 0
    for i in range(n):
        if ban[i]:
            posA[i], posB[i] = a_dir * ca["重み"], b_dir * cb["重み"]
            continue
        ym = month_of(bd[i])
        if a_dir and (i >= a_exit or flat[i]):
            a_dir, last_exit = 0, i
        tb = 0
        if cb["enabled"] and not flat[i]:
            v, _ = vix_at(vd, vv, bd[i])
            if not (v >= cb["VIX上限"]):                 # 値がなければ持つ(vix_filter.py と同じ)
                tb = y10_dir(y10, sym, ym)
        if a_dir and tb == -a_dir:
            tb = 0
        b_dir = tb
        if ca["enabled"] and not a_dir and not flat[i] and i >= 1 and i - 1 >= last_exit:
            sig = 1 if (lg[i - 1] and not sh[i - 1]) else (-1 if (sh[i - 1] and not lg[i - 1]) else 0)
            if sig and carry_dir(rates, sym, ym) == sig and b_dir != -sig:
                a_dir, a_exit = sig, i + nd
        posA[i], posB[i] = a_dir * ca["重み"], b_dir * cb["重み"]
    return posA, posB, ~ban


def load_inputs(con):
    rates = CT.load_monthly_rates(con)
    y10 = LT.load_monthly(con, LT.Y10)
    vx = sorted((int((dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days), v)
                for d, v in con.execute("SELECT date, value FROM macro WHERE series='VIXCLS'"))
    vd = np.array([d for d, _ in vx], dtype=np.int64)
    vv = np.array([v for _, v in vx], dtype=np.float64)
    return rates, y10, vd, vv


def collect(con, t0, t1, cfg):
    rates, y10, vd, vv = load_inputs(con)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    out = {}
    for sym in cfg["symbols"]:
        try:
            m = R.load_1m(con, sym, t0, t1, table="h1")
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        bars = {60: R.resample(m, 60), 1440: R.resample(m, 1440)}
        b, h = bars[1440], bars[60]
        tm = TR.exec_view(b, 1440, bars, evh)
        days = ((tm["t0"] + JST) // 86400).astype("datetime64[D]")
        ym = days.astype("datetime64[M]").astype(np.int64)
        dn = days.astype(np.int64)
        cal = np.r_[1.0, np.diff(dn).astype(float)]
        diff = C.rate_diff(rates, sym, ym)
        hs = TR.OANDA[sym] / 2
        pa, pb, _ = positions(b, tm, sym, rates, y10, vd, vv, cfg)
        ser = {k: C.daily_series(p, tm["mid"], hs, diff, cal) for k, p in (("A", pa), ("B", pb), ("A+B", pa + pb))}
        # 約定から次の約定までの最も不利な値動き(合計の量で)
        p = pa + pb
        mid0 = tm["mid"]
        hi, lo = (h["bh"] + h["ah"]) / 2, (h["bl"] + h["al"]) / 2
        s = np.searchsorted(h["t0"], tm["t0"])
        e = np.r_[s[1:], len(h["t0"])]
        adv = np.zeros(len(p))
        for i in range(len(p)):
            if p[i] == 0 or e[i] <= s[i]:
                continue
            x = lo[s[i]:e[i]].min() if p[i] > 0 else hi[s[i]:e[i]].max()
            adv[i] = min(0.0, p[i] * (x / mid0[i] - 1))
        # 日次収益の日付は「約定iの日」に、その前の日からの損益が入る。不利な動きは約定iの後の分なので、翌日の行に合わせる
        out[sym] = (dn, ser, np.r_[0.0, adv[:-1]], np.r_[0.0, np.abs(p[:-1])])
        print(f"  {sym}: 完了 (Aの保有{(pa != 0).mean() * 100:.0f}% Bの保有{(pb != 0).mean() * 100:.0f}%)", flush=True)
    return out


def combine(data, key, sw):
    allx = np.unique(np.concatenate([d[0] for d in data.values()]))
    tot, adv, gross = np.zeros(len(allx)), np.zeros(len(allx)), np.zeros(len(allx))
    for dn, ser, a, g in data.values():
        k = np.searchsorted(allx, dn)
        tot[k] += ser[key][1 if sw else 0] / 6
        adv[k] += a / 6
        gross[k] += g / 6
    return allx, tot, adv, gross


def lev_table(days, r, adv, gross, rate):
    rows = []
    for L in LEVERAGES:
        rl = r * L
        if (rl <= -1).any():
            rows.append((L, None, None, float("inf")))
            continue
        s = CT.stats(days, rl)
        den = 1 + L * adv
        ratio = np.where(den > 0, rate * L * gross / np.maximum(den, 1e-12), np.inf)
        rows.append((L, s, float(ratio.max()), int((ratio >= 1).sum())))
    return rows


def cmd_run(a):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    cfg = with_default({})
    con = sqlite3.connect(R.DB_PATH)
    res = {}
    for per, (t0, t1) in TR.PERIODS:
        print(f"{per}:", flush=True)
        data = collect(con, t0, t1, cfg)
        if data:
            res[per] = data
    pers = [p for p, _ in TR.PERIODS if p in res]
    if not pers:
        print("データが足りません")
        return 1
    print("\n【成績】(6組の平均、重み1=1組あたり資金の6分の1、倍率1)")
    for per in pers:
        print(f"  ■ {per}")
        for key in ("A", "B", "A+B"):
            for sw in (False, True):
                d, r, _, _ = combine(res[per], key, sw)
                print(f"    {key} スワップ{'あり' if sw else 'なし'}: {C.line(CT.stats(d, r))}")
        d, r, _, _ = combine(res[per], "A+B", True)
        yrs = CT.stats(d, r)["years"]
        print("    年ごと(A+B、スワップあり): " + "、".join(f"{y}年 {v * 100:+.1f}%" for y, v in sorted(yrs.items()) if y < 2026))
    print(f"\n【倍率ごと】(A+B、スワップあり。清算割合=証拠金率{cfg['証拠金率'] * 100:.0f}%で、100%以上でロスカット)")
    tabs = {}
    for per in pers:
        d, r, adv, g = combine(res[per], "A+B", True)
        tabs[per] = lev_table(d, r, adv, g, cfg["証拠金率"])
    for k, L in enumerate(LEVERAGES):
        parts = []
        for per in pers:
            _, s, worst, nlc = tabs[per][k]
            parts.append(f"{per}: 破綻" if s is None else
                         f"{per}: 年率{s['cagr'] * 100:+.1f}% 最大下落{s['maxdd'] * 100:.0f}% 最悪の清算割合{worst * 100:.0f}% ロスカット{nlc}日")
        print(f"  倍率{L:>2}: " + " | ".join(parts))
    ex = pers[0]
    ok = [(L, s) for L, s, worst, _ in tabs[ex] if s is not None and worst <= cfg["清算割合の上限"]]
    if ok:
        L, s = max(ok, key=lambda x: x[1]["cagr"])
        print(f"\n【選んだ倍率】{L} (規則: {ex}で最悪の清算割合が{cfg['清算割合の上限'] * 100:.0f}%以下のうち、{ex}の複利が最も高いもの)")
        for per in pers:
            s = tabs[per][LEVERAGES.index(L)][1]
            if s:
                print(f"  {per}: {C.line(s)}")
    else:
        print("\n【選んだ倍率】該当なし(倍率1でも清算割合の上限を超える)")
    return 0


# ---------- ボット用のデータ取得 ----------
def cmd_fetch(_a):
    import fetch_macro as FM
    con = sqlite3.connect(R.DB_PATH)
    con.execute("CREATE TABLE IF NOT EXISTS macro_live(series TEXT, date TEXT, value REAL, PRIMARY KEY(series, date))")
    today = dt.date.today()
    sids = ["VIXCLS"] + list(CT.RATE_SID.values()) + list(LT.Y10.values())
    bad = []
    for sid in sids:
        start = (today - dt.timedelta(days=60 if sid == "VIXCLS" else 400)).isoformat()
        try:
            j = FM.api("series/observations", series_id=sid, observation_start=start, observation_end=today.isoformat())
            rows = []
            for o in j.get("observations", []):
                try:
                    rows.append((sid, o["date"], float(o["value"])))
                except (ValueError, KeyError):
                    continue
            con.executemany("INSERT OR REPLACE INTO macro_live VALUES(?,?,?)", rows)
            con.commit()
            print(f"  {sid}: {len(rows)}件 最新{rows[-1][1] if rows else 'なし'}")
        except Exception as e:  # noqa
            bad.append(sid)
            print(f"  {sid}: 失敗 {e!r}")
    return 1 if bad else 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--old", action="store_true")
    sub.add_parser("fetch")
    a = p.parse_args()
    sys.exit({"run": cmd_run, "fetch": cmd_fetch}[a.cmd](a))


if __name__ == "__main__":
    main()
