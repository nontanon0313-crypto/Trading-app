#!/usr/bin/env python3
"""手法A(日足の包み足×スワップの向き)の最適な保有期間。ボットと同じ量の決め方(通貨数・含み益込みの時価評価額)で測る。

  python hold.py run            # 2021〜2023年(探索)と2024〜2025年(確認)
  python hold.py run --old      # 2003〜2011年と2012〜2020年(1時間足が揃ってから)
  python hold.py random [--old] # 包み足の代わりにランダムな日に入った場合との比較(200回)
  python hold.py run --set 2 [--old]     # 追加の決済の候補(下記)。random --set 2 は探索の年率の上位6つだけランダムと比べる

定義(ご確認いただいた内容。結果を見る前に固定):
  - 決済の候補: 決まった日数(1・2・3・4・5・6・8・10・15・20日) / 反対側へのブレイク(ヒゲ・実体。trades.py と同じ節目) /
    ブレイクかN日の早いほう(Nは同じ10通り)。計32通り。
    ブレイクは、確定した日足でブレイクしたら、次の約定日に決済。保有中と決済の日の合図は使わない(全ての決済で同じ)。
  - それ以外の決まりは daily_pf.py と同じ(手法Bと同時に持つ・両建てしない・年末年始はノーポジション・約定は通常9時)。
  - 資金の動き(ボットと同じ): 日々、全ての組を約定値で時価評価(含み益込み)。量は 重み1=時価評価額×倍率÷6 の円換算の通貨数。
    Aは約定時に決めて決済まで変えない。Bは目標と10%以上ずれたら合わせる。新しい建玉で清算割合が50%を超える分は減らす。
    コストは通貨数×スプレッドの半分(OANDAプロコース)。スワップは通貨数×3か月金利の差×価格×暦日数/365。円以外は約定値で円に換算。
  - 清算割合 = 建玉の円換算×4% ÷ (時価評価額 + その日の最悪の含み損)。最悪の含み損は、約定から次の約定までの1時間足の
    高値・安値(中値)で、全ての組が同時に最も不利な値を付けたとして計算する。100%以上でロスカット(その日数を数える)。
  - 最適: 決済ごとに、探索期間で最悪の清算割合が50%以下の倍率(1〜15の10通り)のうち複利が最も高い倍率を使い、
    その複利(スワップあり)が最も高い決済。確認期間も同じ倍率で並べる。
  - 状況ごと(1回ごとの損益で比べる。重なりを許して、合図ごとに全ての決済を当てはめる。コスト・スワップ込み、bps):
      VIX(約定日の2日前の米国日付まで、探索期間の合図で3等分) / 週足のトレンド(週足の波の向きが売買と同じ・逆・不明) /
      前の動き(20日前の終値から前日の終値までの動き÷ATR、売買の向きに揃えて -2未満=逆向き・-2〜2=レンジ・2以上=同じ向き。
      engulf_dive.py と同じ) / 3か月金利の差の大きさ(探索期間の合図で3等分)。
    区分ごとに、1回あたりの損益と保有1日あたりの損益を出す。60回未満の区分は「回数不足」とし、最も良い決済を示さない。
  - ランダムとの比較(random): 銘柄・期間ごとに、包み足の買いの合図と売りの合図の位置を、それぞれ足の中でランダムに並べ替える
    (回数と買い・売りの割合は同じ。スワップの向きの絞り込み・手法B・決済・倍率は同じ)。倍率は決済ごとに run と同じ規則で
    探索期間から選んだもの。実際の年率以上になった割合を「偶然の確率」とする。200回。
  - 追加の決済の候補(--set 2、2026-12-11に確認。全て確定した日足の終値(中値)で判定し、次の約定日に決済):
      日数 30・40・60日 / 反対向きの包み足 / 損切り(約定値から不利にATR 1・2・3倍)・利確(有利にATR 1・2・3・5倍)・その両方の組み合わせ /
      最も有利な終値(約定日から)からATR 1・2・3倍戻したら / 終値が 5・10・20日平均を逆に越えたら /
      終値が直前 5・10・20日の安値(売りは高値)を越えたら / 以上の全てに「最長 10・15・20・40日」を付けたもの。計148通り。
      ATRは合図の足のATR(14日)。それ以外の決まり(倍率の選び方・手法B・年末年始など)は上と同じ。
出力: 画面への要約。
"""
import argparse
import sqlite3
import sys
import time

import numpy as np

import carry_trend as CT
import choose as C
import daily_pf as DP
import env
import patterns as P
import research as R
import trades as TR
import trend as T

JST = 9 * 3600
DAYS = (1, 2, 3, 4, 5, 6, 8, 10, 15, 20)
EXITS = [("日数", n) for n in DAYS] + [("ブレイク", "ヒゲ"), ("ブレイク", "実体")] + \
        [("ブレイクか日数", (k, n)) for k in ("ヒゲ", "実体") for n in DAYS]
# 決済の候補の追加(--set 2、2026-12-11に確認): 全て「確定した日足の終値で判定し、次の約定日に決済」
CAPS = (10, 15, 20, 40)
BASE2 = ([("逆の合図", None)] +
         [("損益", (ks, None)) for ks in (1, 2, 3)] + [("損益", (None, kt)) for kt in (1, 2, 3, 5)] +
         [("損益", (ks, kt)) for ks in (1, 2, 3) for kt in (1, 2, 3, 5)] +
         [("追いかけ", k) for k in (1, 2, 3)] + [("平均", L) for L in (5, 10, 20)] + [("安値", N) for N in (5, 10, 20)])
EXITS2 = [("日数", n) for n in (30, 40, 60)] + BASE2 + [("最長", (ex, X)) for ex in BASE2 for X in CAPS]
NTOP = 6            # --set 2 のランダムとの比較は、探索の年率の上位6つの決済
# 損切りと利確(--set 3、2026-12-13に確認): 値に触れた時点で決済(1時間足で判定)。利確 = 入った値から損切りまでの幅のR倍
STOPS = ([("包み足", 0)] + [("直近", N) for N in (5, 10, 20)] + [("谷", 0), ("週足", 0)])
STOPS3 = [(k, v, buf) for k, v in STOPS for buf in (False, True)] + [("資金", x, False) for x in (5, 10, 15, 20)]
RRS = (1.0, 1.5, 2.0, 3.0, 5.0, None)
EXITS3 = [("RR", (st, rr)) for st in STOPS3 for rr in RRS]
MIN_N = 60
NRAND = 200


def stop_label(st):
    k, v, buf = st
    t = {"包み足": "包み足の安値", "直近": f"直近{v}日の安値", "谷": "直前の谷", "週足": "前の週の安値",
         "資金": f"資金の{v}%"}[k]
    return t + ("−幅の10%" if buf else "")


def label(ex):
    kind, v = ex
    if kind == "RR":
        return f"損切り {stop_label(v[0])}・" + (f"利確 {v[1]:g}R" if v[1] else "利確なし")
    if kind == "最長":
        return f"{label(v[0])}(最長{v[1]}日)"
    if kind == "逆の合図":
        return "反対向きの包み足"
    if kind == "損益":
        ks, kt = v
        return "・".join(([f"損切りATR{ks}倍"] if ks else []) + ([f"利確ATR{kt}倍"] if kt else []))
    if kind == "追いかけ":
        return f"最も有利な終値からATR{v}倍戻したら"
    if kind == "平均":
        return f"終値が{v}日平均を逆に越えたら"
    if kind == "安値":
        return f"終値が直前{v}日の安値(売りは高値)を越えたら"
    if kind == "日数":
        return f"{v}日"
    if kind == "ブレイク":
        return f"{v}のブレイク"
    return f"{v[0]}のブレイクか{v[1]}日"


# ---------- 銘柄ごとの日々の材料 ----------
def prepare(con, t0, t1, cfg, inputs, evh):
    rates, y10, vd, vv = inputs
    out = {}
    for sym in cfg["symbols"]:
        try:
            m = R.load_1m(con, sym, t0, t1, table="h1")
        except SystemExit as e:
            print(f"  {sym}: 飛ばしました({e})", flush=True)
            continue
        bars = {60: R.resample(m, 60), 1440: R.resample(m, 1440)}
        b, h = bars[1440], bars[60]
        n = len(b["t0"])
        tm = TR.exec_view(b, 1440, bars, evh)
        bd = (b["t0"] + JST) // 86400
        ye = DP.is_ye(bd)
        cx = P.Ctx(b, sym, 1440)
        lg, sh = DP.SIG_ENGULF(cx)
        ym = np.array([DP.month_of(x) for x in bd])
        carry = np.array([DP.carry_dir(rates, sym, int(x)) for x in ym])
        vix = np.array([DP.vix_at(vd, vv, int(x))[0] for x in bd])
        tb = np.array([DP.y10_dir(y10, sym, int(x)) for x in ym])
        days = ((tm["t0"] + JST) // 86400).astype("datetime64[D]")
        diff = C.rate_diff(rates, sym, days.astype("datetime64[M]").astype(np.int64))   # 年率(小数)、choose.py と同じ
        hi, lo = (h["bh"] + h["ah"]) / 2, (h["bl"] + h["al"]) / 2
        s = np.searchsorted(h["t0"], tm["t0"])
        e = np.r_[s[1:], len(h["t0"])]
        ext_hi, ext_lo = tm["mid"].copy(), tm["mid"].copy()
        for i in range(n):
            if e[i] > s[i]:
                ext_hi[i], ext_lo[i] = hi[s[i]:e[i]].max(), lo[s[i]:e[i]].min()
        wk = R.resample(m, 10080)
        wdir = env.map_to_lower(b["ts"], 86400, wk["ts"], 7 * 86400, T.zigzag_dir(wk["bh"], wk["bl"])).astype(int)
        c, atr = cx.c, cx.atr
        pre = np.full(n, np.nan)
        pre[21:] = (c[20:-1] - c[:-21]) / atr[21:]                 # 合図の足iで (c[i-1]-c[i-21])/atr[i]
        mc, mh, ml = (b["bc"] + b["ac"]) / 2, (b["bh"] + b["ah"]) / 2, (b["bl"] + b["al"]) / 2
        ma = {L: X_rolling_mean(mc, L) for L in (5, 10, 20)}
        lowp = {N: np.r_[np.full(N, np.nan), np.lib.stride_tricks.sliding_window_view(ml, N).min(axis=1)[:-1]] for N in (5, 10, 20)}
        highp = {N: np.r_[np.full(N, np.nan), np.lib.stride_tricks.sliding_window_view(mh, N).max(axis=1)[:-1]] for N in (5, 10, 20)}
        # 損切りの材料: 直前の谷・山(前後2本より安い安値・高い高値。2本後に確定)、前の週の安値・高値
        frl, frh = np.full(n, np.nan), np.full(n, np.nan)             # 足iの終わりまでに確定した、最も新しい谷・山
        lastl = lasth = np.nan
        for i in range(n):
            j = i - 2
            if j >= 2:
                if ml[j] < ml[j - 1] and ml[j] < ml[j - 2] and ml[j] < ml[j + 1] and ml[j] < ml[j + 2]:
                    lastl = ml[j]
                if mh[j] > mh[j - 1] and mh[j] > mh[j - 2] and mh[j] > mh[j + 1] and mh[j] > mh[j + 2]:
                    lasth = mh[j]
            frl[i], frh[i] = lastl, lasth
        wkid = (bd + 3) // 7                                          # 月曜始まりの週
        wl, wh = {}, {}
        for i in range(n):
            wl[wkid[i]] = min(wl.get(wkid[i], np.inf), ml[i])
            wh[wkid[i]] = max(wh.get(wkid[i], -np.inf), mh[i])
        pwl = np.array([wl.get(w - 1, np.nan) for w in wkid])        # 前の週(足iの週の1つ前)の安値
        pwh = np.array([wh.get(w - 1, np.nan) for w in wkid])
        out[sym] = {"ml": ml, "mh": mh, "frl": frl, "frh": frh, "pwl": pwl, "pwh": pwh, "hs_idx": s, "xt": tm["t0"].astype(np.int64), "ht0": h["t0"].astype(np.int64),
                    "hbo": h["bo"], "hbh": h["bh"], "hbl": h["bl"], "hao": h["ao"], "hah": h["ah"], "hal": h["al"],
                    "mc": mc, "atr": atr, "ma": ma, "lowp": lowp, "highp": highp,
                    "bd": bd, "ban": tm["ban"] | ye, "flat": np.r_[~ye[:-1] & ye[1:], False], "mid": tm["mid"],
                    "lg": lg, "sh": sh, "brk": cx.brk, "carry": carry, "vix": vix, "tb": tb, "diff": diff,
                    "hs": TR.OANDA[sym] / 2, "ext_hi": ext_hi, "ext_lo": ext_lo, "wdir": wdir, "pre": pre}
    return out


def X_rolling_mean(x, L):
    out = np.full(len(x), np.nan)
    if len(x) >= L:
        cs = np.cumsum(np.r_[0.0, x])
        out[L - 1:] = (cs[L:] - cs[:-L]) / L
    return out


def stop_price(st, D, d, e, entry, nav_units_q):
    """損切りの値(入りの約定足e、入った値entry)。損切りが入った値より不利な側になければ None(入らない)。
    nav_units_q: (資金, 建玉の量, 円への換算) — 資金の%の損切り用"""
    k, v, buf = st
    j = e - 1                                                          # 合図の足
    if k == "資金":
        nav, units, q = nav_units_q
        if units <= 0:
            return None
        return entry - d * (v / 100) * nav / (units * q)
    if k == "包み足":
        ref = D["ml"][j] if d == 1 else D["mh"][j]
    elif k == "直近":
        ref = D["ml"][max(0, j - v + 1):j + 1].min() if d == 1 else D["mh"][max(0, j - v + 1):j + 1].max()
    elif k == "谷":
        ref = D["frl"][j] if d == 1 else D["frh"][j]
    else:
        ref = D["pwl"][e] if d == 1 else D["pwh"][e]
    if not np.isfinite(ref) or d * (entry - ref) <= 0:
        return None
    return ref - d * 0.1 * abs(entry - ref) if buf else ref


def intrabar_exit(D, d, h0, h1, stop, tp):
    """1時間足 h0..h1-1 の中で損切り・利確に触れた最初の値(売値・買値。窓を開けたら始値)。なければ None。
    同じ足で両方に触れたら損切りが先とする(不利な側)"""
    for t in range(h0, h1):
        if d == 1:
            o, lo, hi = D["hbo"][t], D["hbl"][t], D["hbh"][t]            # 買いは売値で決済
            if lo <= stop:
                return min(o, stop)
            if tp is not None and hi >= tp:
                return max(o, tp)
        else:
            o, lo, hi = D["hao"][t], D["hal"][t], D["hah"][t]            # 売りは買値で決済
            if hi >= stop:
                return max(o, stop)
            if tp is not None and lo <= tp:
                return min(o, tp)
    return None


def exit_due(ex, D, d, e, i):
    """手法A(向きd、約定足e)を、約定日iに決済するか(足i-1までの情報で)"""
    kind, v = ex
    if kind == "RR":
        return False                                                  # 値に触れた時点で決済(simulate の中)
    if kind == "最長":
        return i >= e + v[1] or exit_due(v[0], D, d, e, i)
    j = i - 1
    if kind == "逆の合図":
        return bool((d == 1 and D["sh"][j] and not D["lg"][j]) or (d == -1 and D["lg"][j] and not D["sh"][j]))
    if kind in ("損益", "追いかけ"):
        if j < e:
            return False
        a = D["atr"][e - 1]                                   # 合図の足のATR
        if not a > 0:
            return False
        c = D["mc"][j]
        if kind == "損益":
            ks, kt = v
            mv = d * (c - D["mid"][e])                        # 約定値からの動き(有利な向きが正)
            return bool((ks and mv <= -ks * a) or (kt and mv >= kt * a))
        best = D["mc"][e:j + 1].max() if d == 1 else D["mc"][e:j + 1].min()
        return bool(d * (best - c) >= v * a)
    if kind == "平均":
        m = D["ma"][v][j]
        return bool(m == m and ((d == 1 and D["mc"][j] < m) or (d == -1 and D["mc"][j] > m)))
    if kind == "安値":
        ref = D["lowp"][v][j] if d == 1 else D["highp"][v][j]
        return bool(ref == ref and ((d == 1 and D["mc"][j] < ref) or (d == -1 and D["mc"][j] > ref)))
    nd = v if kind == "日数" else (v[1] if kind == "ブレイクか日数" else None)
    if nd is not None and i >= e + nd:
        return True
    if kind in ("ブレイク", "ブレイクか日数"):
        k = v if kind == "ブレイク" else v[0]
        up, dn = D["brk"][k]
        if (d == 1 and dn[i - 1] and not up[i - 1]) or (d == -1 and up[i - 1] and not dn[i - 1]):
            return True
    return False


# ---------- 資金の動き(全ての組をまとめて) ----------
def simulate(data, ex, L, cfg, swap=True, trace=None):
    syms = list(data)
    allx = np.unique(np.concatenate([data[s]["bd"] for s in syms]))
    idx = {s: {int(x): k for k, x in enumerate(data[s]["bd"])} for s in syms}
    jpy_of = {s: (s if s.endswith("JPY") else s[:3] + "JPY") for s in syms}
    usd = "USDJPY"
    last_mid = {s: None for s in syms}
    st = {s: {"a_dir": 0, "a_u": 0, "a_e": -1, "last_exit": -1, "b_dir": 0, "b_u": 0, "stop": None, "tp": None, "kp": None,
              "xp": None, "block": -1} for s in syms}
    shock = cfg.get("_shock")                                          # (急な円高の時刻の配列, 手法Bの円売りを持たない秒数)
    n_shock = 0
    rr = ex[0] == "RR"
    eq, eqs, worst, n_lc, n_a = 1e7, [], 0.0, 0, 0
    n_skip = n_stop = n_tp = 0
    gl, al = [], []                                                    # 日ごとの 建玉の大きさ÷資金、不利な動き÷資金(リスクの計算用)
    lim = cfg["清算割合の上限"]
    for x in allx:
        x = int(x)
        # 時価評価(前の約定値から今日の約定値まで)とスワップ
        qjpy = {}
        for s in syms:
            k = idx[s].get(x)
            if k is None:
                continue
            D = data[s]
            mid = D["mid"][k]
            q = 1.0 if s.endswith("JPY") else None
            if q is None:
                ku = idx.get(usd, {}).get(x)
                q = data[usd]["mid"][ku] if ku is not None else None
            qjpy[s] = q
            S0 = st[s]
            if rr and S0["a_dir"] and S0["kp"] is not None and q is not None and last_mid[s] is not None:
                px = intrabar_exit(D, S0["a_dir"], D["hs_idx"][S0["kp"]], D["hs_idx"][k], S0["stop"], S0["tp"])
                if px is not None:
                    eq += S0["a_dir"] * S0["a_u"] * (px - last_mid[s][0]) * q     # 決済の値まで(売値・買値なのでスプレッド込み)
                    hit_tp = S0["tp"] is not None and S0["a_dir"] * (px - S0["tp"]) >= 0
                    n_tp += int(hit_tp)
                    n_stop += int(not hit_tp)
                    S0["a_dir"], S0["a_u"], S0["last_exit"] = 0, 0, k
            S0["kp"] = k
            if shock is not None and s.endswith("JPY") and S0["xp"] is not None:
                ev, blk = shock
                j0 = np.searchsorted(ev, S0["xp"], side="right")
                if j0 < len(ev) and ev[j0] <= D["xt"][k]:                 # 前の約定から今の約定までに急な円高
                    e0 = int(ev[j0])
                    S0["block"] = max(S0["block"], int(ev[np.searchsorted(ev, D["xt"][k], side="right") - 1]) + blk)
                    if S0["b_dir"] == 1 and S0["b_u"] and q is not None and last_mid[s] is not None:
                        hi = int(np.searchsorted(D["ht0"], e0))               # 急な円高を見た次の1時間足の始値(売値)で手法Bを決済
                        if hi < D["hs_idx"][k]:
                            eq += S0["b_u"] * (D["hbo"][hi] - last_mid[s][0]) * q
                            S0["b_dir"], S0["b_u"] = 0, 0
                            n_shock += 1
            S0["xp"] = int(D["xt"][k])
            if last_mid[s] is not None and q is not None:
                u = st[s]["a_dir"] * st[s]["a_u"] + st[s]["b_dir"] * st[s]["b_u"]
                eq += u * (mid - last_mid[s][0]) * q
                if swap:
                    eq += u * D["diff"][k] * last_mid[s][0] * (x - last_mid[s][1]) / 365 * q
            last_mid[s] = (mid, x)
        nav = eq
        if nav <= 0:
            eqs.append(max(eq, 1e-9))
            continue
        # 判定と約定
        for s in syms:
            k = idx[s].get(x)
            if k is None or qjpy.get(s) is None:
                continue
            D, S = data[s], st[s]
            if D["ban"][k]:
                continue
            kj = idx.get(jpy_of[s], {}).get(x)
            if kj is None:
                continue
            conv = data[jpy_of[s]]["mid"][kj]
            old = S["a_dir"] * S["a_u"] + S["b_dir"] * S["b_u"]
            flat = D["flat"][k]
            if S["a_dir"] and (flat or exit_due(ex, D, S["a_dir"], S["a_e"], k)):
                S["a_dir"], S["a_u"], S["last_exit"] = 0, 0, k
            tb = 0
            if not flat and not (D["vix"][k] >= cfg["B"]["VIX上限"]):
                tb = int(D["tb"][k])
            if S["a_dir"] and tb == -S["a_dir"]:
                tb = 0
            if shock is not None and s.endswith("JPY") and tb == 1 and D["xt"][k] < S["block"]:
                tb = 0                                                    # 急な円高の後は、手法Bの円売りを持たない
            unit = nav * L / 6 / conv
            want = int(unit * cfg["B"]["重み"])
            if tb == 0:
                b_dir, b_u = 0, 0
            elif S["b_dir"] == tb and abs(S["b_u"] - want) < cfg["調整の幅"] * want:
                b_dir, b_u = S["b_dir"], S["b_u"]
            else:
                b_dir, b_u = tb, want
            a_new = 0
            if not S["a_dir"] and not flat and k >= 1 and k - 1 >= S["last_exit"]:
                sig = 1 if (D["lg"][k - 1] and not D["sh"][k - 1]) else (-1 if (D["sh"][k - 1] and not D["lg"][k - 1]) else 0)
                if sig and D["carry"][k] == sig and b_dir != -sig:
                    a_new = sig
            a_u = int(unit * cfg["A"]["重み"]) if a_new else S["a_u"]
            if a_new and rr and cfg.get("_risk") and ex[1][0][0] != "資金":
                # 1回の損を資金の _risk にそろえる: 量 = 資金×_risk ÷(入った値から損切りまでの幅×円への換算)
                stp0 = stop_price(ex[1][0], D, a_new, k, D["mid"][k], None)
                a_u = int(cfg["_risk"] * nav / (abs(D["mid"][k] - stp0) * qjpy[s])) if stp0 is not None else 0
            a_dir = a_new or S["a_dir"]
            new = a_dir * a_u + b_dir * b_u
            if abs(new) > abs(old):                                       # 清算割合の上限
                other = sum(abs(st[o]["a_dir"] * st[o]["a_u"] + st[o]["b_dir"] * st[o]["b_u"]) *
                            (last_mid[jpy_of[o]][0] if last_mid.get(jpy_of[o]) else 0) for o in syms if o != s)
                allowed = max(0.0, lim * nav / cfg["証拠金率"] - other) / conv
                if abs(new) > allowed:
                    if (b_dir, b_u) != (S["b_dir"], S["b_u"]):
                        b_u = min(b_u, int(allowed))
                    if a_new:
                        a_u = max(0, min(a_u, int(allowed - b_u)))
                        if a_u == 0:
                            a_dir, a_new = 0, 0
                    new = a_dir * a_u + b_dir * b_u
            if a_new and rr:
                stp = stop_price(ex[1][0], D, a_dir, k, D["mid"][k], (nav, a_u, qjpy[s]))
                if stp is None or a_u <= 0:
                    n_skip += 1
                    a_dir = a_new = 0
                    a_u = 0
                    new = b_dir * b_u
                else:
                    S["stop"] = stp
                    S["tp"] = None if ex[1][1] is None else D["mid"][k] + a_dir * ex[1][1] * abs(D["mid"][k] - stp)
            if a_new:
                S["a_e"] = k
                n_a += 1
            eq -= abs(new - old) * D["hs"] * qjpy[s]
            S["a_dir"], S["a_u"], S["b_dir"], S["b_u"] = a_dir, a_u, b_dir, b_u
            if trace is not None:
                trace[(s, k)] = (a_dir, b_dir)
        # その日の最悪の清算割合
        adv, gross = 0.0, 0.0
        for s in syms:
            k = idx[s].get(x)
            u = st[s]["a_dir"] * st[s]["a_u"] + st[s]["b_dir"] * st[s]["b_u"]
            if k is None or u == 0 or qjpy.get(s) is None or last_mid.get(jpy_of[s]) is None:
                continue
            D = data[s]
            px = D["ext_lo"][k] if u > 0 else D["ext_hi"][k]
            adv += min(0.0, u * (px - D["mid"][k]) * qjpy[s])
            gross += abs(u) * last_mid[jpy_of[s]][0]
        if gross > 0:
            den = eq + adv
            ratio = cfg["証拠金率"] * gross / den if den > 0 else np.inf
            worst = max(worst, ratio)
            n_lc += int(ratio >= 1)
        gl.append(gross / eq if eq > 0 else 0.0)
        al.append(adv / eq if eq > 0 else 0.0)
        eqs.append(eq)
    eqs = np.array(eqs)
    r = np.r_[eqs[0] / 1e7 - 1, eqs[1:] / eqs[:-1] - 1]
    return {"days": allx, "r": r, "worst": worst, "n_lc": n_lc, "n_a": n_a, "gross": np.array(gl), "adv": np.array(al),
            "n_skip": n_skip, "n_stop": n_stop, "n_tp": n_tp, "n_shock": n_shock}


# ---------- 状況ごと(1回ごと) ----------
def per_trade(data, cfg):
    """合図ごと(重なりを許す)の、決済ごとの損益(bps)と保有日数。状況の値も返す"""
    rows = []
    for s, D in data.items():
        n = len(D["bd"])
        for e in range(1, n):
            if D["ban"][e] or D["flat"][e]:
                continue
            sig = 1 if (D["lg"][e - 1] and not D["sh"][e - 1]) else (-1 if (D["sh"][e - 1] and not D["lg"][e - 1]) else 0)
            if not sig or D["carry"][e] != sig:
                continue
            tb = int(D["tb"][e]) if not (D["vix"][e] >= cfg["B"]["VIX上限"]) else 0
            if tb == -sig:
                continue
            res = {}
            for ex in EXITS:
                x = None
                for i in range(e + 1, n):
                    if D["ban"][i]:
                        continue
                    if D["flat"][i] or exit_due(ex, D, sig, e, i):
                        x = i
                        break
                if x is None:
                    res = None
                    break
                gross = sig * (D["mid"][x] / D["mid"][e] - 1)
                cost = D["hs"] / D["mid"][e] + D["hs"] / D["mid"][x]
                sw = sig * D["diff"][e] * (D["bd"][x] - D["bd"][e]) / 365
                res[ex] = ((gross - cost + sw) * 1e4, x - e)
            if res is None:
                continue
            rows.append({"銘柄": s, "日": int(D["bd"][e]), "VIX": D["vix"][e], "週足のトレンド": int(D["wdir"][e - 1]) * sig,
                         "前の動き": sig * D["pre"][e - 1], "金利差": abs(D["diff"][e]), "res": res})
    return rows


def groups(rows, cuts):
    def g_vix(r):
        v = r["VIX"]
        return "不明" if not np.isfinite(v) else ("低い" if v < cuts["VIX"][0] else ("中くらい" if v < cuts["VIX"][1] else "高い"))

    def g_trend(r):
        return {1: "同じ向き", -1: "逆向き"}.get(r["週足のトレンド"], "不明")

    def g_pre(r):
        v = r["前の動き"]
        return "不明" if not np.isfinite(v) else ("逆向き(反転)" if v < -2 else ("同じ向き(再開)" if v >= 2 else "レンジ"))

    def g_rate(r):
        v = r["金利差"]
        return "小さい" if v < cuts["金利差"][0] else ("中くらい" if v < cuts["金利差"][1] else "大きい")
    return {"VIX": g_vix, "週足のトレンド": g_trend, "前の動き": g_pre, "金利差の大きさ": g_rate}


def show_group(rows, fn, name, per):
    keys = sorted({fn(r) for r in rows})
    for k in keys:
        sub = [r for r in rows if fn(r) == k]
        n = len(sub)
        line = []
        best = None
        for ex in EXITS:
            v = np.array([r["res"][ex][0] for r in sub])
            hd = np.array([r["res"][ex][1] for r in sub])
            m = v.mean() if n else np.nan
            t = m / (v.std(ddof=1) / np.sqrt(n)) if n > 2 and v.std() > 0 else 0.0
            line.append((ex, m, t, m / hd.mean() if n else np.nan))
            if best is None or m > best[1]:
                best = (ex, m, t)
        top = sorted(line, key=lambda z: -z[1])[:3]
        txt = " / ".join(f"{label(ex)} {m:+.1f}bps(t{t:.1f}, 1日{d:+.1f})" for ex, m, t, d in top)
        print(f"    {name}={k}: {n}回 " + ("回数不足 " if n < MIN_N else "") + f"上位3つ: {txt}")
    return


def pick_L(data_ex, ex, cfg):
    """探索期間で最悪の清算割合が上限以下のうち、複利が最も高い倍率。なければNone"""
    res = []
    for L in DP.LEVERAGES:
        s = simulate(data_ex, ex, L, cfg)
        if s["worst"] > cfg["清算割合の上限"]:
            break
        res.append((CT.stats(s["days"], s["r"])["cagr"], L, s))
    return max(res, key=lambda z: z[0]) if res else None


def shuffled(data, rng):
    out = {}
    for s, D in data.items():
        E = dict(D)
        E["lg"], E["sh"] = rng.permutation(D["lg"]), rng.permutation(D["sh"])
        out[s] = E
    return out


def load_periods(a, cfg):
    if a.old:
        TR.PERIODS = (("探索", (R.epoch(2003, 1, 1), R.epoch(2012, 1, 1))), ("確認", (R.epoch(2012, 1, 1), R.epoch(2021, 1, 1))))
        print("期間: 探索=2003〜2011年、確認=2012〜2020年")
    con = sqlite3.connect(R.DB_PATH)
    inputs = DP.load_inputs(con)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    data = {}
    for per, (t0, t1) in TR.PERIODS:
        print(f"{per}: 準備", flush=True)
        d = prepare(con, t0, t1, cfg, inputs, evh)
        if d and "USDJPY" in d:
            data[per] = d
    return data, [p for p, _ in TR.PERIODS if p in data]


def cmd_random(a):
    cfg = DP.with_default({})
    data, pers = load_periods(a, cfg)
    if len(pers) < 2:
        print("データが足りません")
        return 1
    ex_p, cf_p = pers
    rng = np.random.default_rng(0)
    sh_data = [{p: shuffled(data[p], rng) for p in pers} for _ in range(NRAND)]
    exits = EXITS
    if a.set in (2, 3):
        sc = []
        for ex in (EXITS2 if a.set == 2 else EXITS3):
            b = pick_L(data[ex_p], ex, cfg)
            if b is not None:
                sc.append((b[0], ex))
        exits = [ex for _, ex in sorted(sc, key=lambda z: -z[0])[:NTOP]]
        print(f"(追加の決済の候補のうち、探索の年率の上位{NTOP}つ)")
    print(f"\n【ランダムな日に入った場合との比較】{NRAND}回。年率(スワップあり、決済ごとに探索で選んだ倍率) 探索 | 確認")
    print("  実際 / ランダムの中央値(下から5%〜上から5%) / 偶然の確率(ランダムが実際以上だった割合)")
    t_s = time.time()
    for ex in exits:
        b = pick_L(data[ex_p], ex, cfg)
        if b is None:
            print(f"  {label(ex)}: 倍率1でも清算割合の上限を超える")
            continue
        L = b[1]
        parts = []
        for p in pers:
            s = simulate(data[p], ex, L, cfg)
            act = CT.stats(s["days"], s["r"])["cagr"]
            rnd = []
            for k in range(NRAND):
                q = simulate(sh_data[k][p], ex, L, cfg)
                rnd.append(CT.stats(q["days"], q["r"])["cagr"])
            rnd = np.array(rnd)
            lo, md, hi = np.percentile(rnd, [5, 50, 95])
            parts.append(f"{act * 100:+.1f}% / {md * 100:+.1f}%({lo * 100:+.1f}〜{hi * 100:+.1f}%) / {(rnd >= act).mean() * 100:.0f}%")
        print(f"  {label(ex)} 倍率{L}: " + " | ".join(parts) + f"  ({time.time() - t_s:.0f}秒)", flush=True)
    return 0


def cmd_run(a):
    cfg = DP.with_default({})
    data, pers = load_periods(a, cfg)
    if len(pers) < 2:
        print("データが足りません")
        return 1
    ex_p, cf_p = pers
    exits = {1: EXITS, 2: EXITS2, 3: EXITS3}[a.set]
    print("\n【決済ごと】倍率は、探索で最悪の清算割合が50%以下のうち複利が最も高いもの。スワップあり。探索 | 確認(同じ倍率)")
    best_all = []
    t_s = time.time()
    for ex in exits:
        b = pick_L(data[ex_p], ex, cfg)
        if b is None:
            print(f"  {label(ex)}: 倍率1でも清算割合の上限を超える")
            continue
        cagr, L, s0 = b
        st0 = CT.stats(s0["days"], s0["r"])
        s1 = simulate(data[cf_p], ex, L, cfg)
        st1 = CT.stats(s1["days"], s1["r"])
        n0 = simulate(data[ex_p], ex, 1, cfg, swap=False)
        n1 = simulate(data[cf_p], ex, 1, cfg, swap=False)
        sn0, sn1 = CT.stats(n0["days"], n0["r"]), CT.stats(n1["days"], n1["r"])
        best_all.append((st0["cagr"], ex, L, st0, st1))
        print(f"  {label(ex)}: 倍率{L} 年率{st0['cagr'] * 100:+.1f}% 最大下落{st0['maxdd'] * 100:.0f}% 最悪の清算割合{s0['worst'] * 100:.0f}% "
              f"Aの新規{s0['n_a']}回 | 年率{st1['cagr'] * 100:+.1f}% 最大下落{st1['maxdd'] * 100:.0f}% 最悪の清算割合{s1['worst'] * 100:.0f}% "
              f"ロスカット{s1['n_lc']}日  (倍率1・スワップなし: {sn0['cagr'] * 100:+.2f}% | {sn1['cagr'] * 100:+.2f}%)"
              + (f" 損切り{s0['n_stop']}・利確{s0['n_tp']}・入らず{s0['n_skip']} | {s1['n_stop']}・{s1['n_tp']}・{s1['n_skip']}" if ex[0] == "RR" else ""),
              flush=True)
    print(f"  (計算 {time.time() - t_s:.0f}秒)")
    if best_all:
        cagr, ex, L, st0, st1 = max(best_all, key=lambda z: z[0])
        print(f"\n【最適な決済】{label(ex)} 倍率{L}")
        print(f"  {ex_p}: {C.line(st0)}")
        print(f"  {cf_p}: {C.line(st1)}")
        print("  年ごと: " + "、".join(f"{y}年 {v * 100:+.1f}%" for y, v in sorted({**st0['years'], **st1['years']}.items()) if y < 2026))
    if a.set in (2, 3):
        fam = {}
        for z in best_all:
            if a.set == 3:
                k = stop_label(z[1][1][0])
            else:
                k = z[1][0] if z[1][0] != "最長" else "最長:" + z[1][1][0][0]
            fam.setdefault(k, []).append(z)
        print("\n【種類ごとの最も良い決済】(探索の年率で選び、確認は同じ倍率)")
        for k, zs in fam.items():
            cagr, ex, L, st0, st1 = max(zs, key=lambda z: z[0])
            print(f"  {label(ex)} 倍率{L}: 年率{st0['cagr'] * 100:+.1f}% 最大下落{st0['maxdd'] * 100:.0f}% | "
                  f"年率{st1['cagr'] * 100:+.1f}% 最大下落{st1['maxdd'] * 100:.0f}%")
        top = sorted(best_all, key=lambda z: -z[0])[:10]
        print("\n【探索の年率の上位10】")
        for cagr, ex, L, st0, st1 in top:
            print(f"  {label(ex)} 倍率{L}: 年率{st0['cagr'] * 100:+.1f}% | 年率{st1['cagr'] * 100:+.1f}%")
        return 0
    print("\n【状況ごと】1回あたりの損益(コスト・スワップ込み、bps)の上位3つの決済。( )はt値と保有1日あたり")
    rows = {p: per_trade(data[p], cfg) for p in pers}
    r0 = rows[ex_p]
    cuts = {"VIX": np.nanpercentile([r["VIX"] for r in r0], [100 / 3, 200 / 3]),
            "金利差": np.percentile([r["金利差"] for r in r0], [100 / 3, 200 / 3])}
    print(f"  3等分の境目(探索の合図): VIX {cuts['VIX'][0]:.1f}・{cuts['VIX'][1]:.1f} / "
          f"金利差 {cuts['金利差'][0] * 100:.2f}%・{cuts['金利差'][1] * 100:.2f}%")
    gs = groups(r0, cuts)
    for p in pers:
        print(f"\n  ■ {p}(合図{len(rows[p])}回)")
        show_group(rows[p], lambda r: "全て", "全体", p)
        for name, fn in gs.items():
            show_group(rows[p], fn, name, p)
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for nm in ("run", "random"):
        r = sub.add_parser(nm)
        r.add_argument("--old", action="store_true")
        r.add_argument("--set", type=int, default=1, choices=(1, 2, 3), help="2: 追加の決済の候補(EXITS2)、3: 損切りと利確(EXITS3)")
    a = p.parse_args()
    sys.exit({"run": cmd_run, "random": cmd_random}[a.cmd](a))


if __name__ == "__main__":
    main()
