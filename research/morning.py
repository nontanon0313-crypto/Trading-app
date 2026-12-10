#!/usr/bin/env python3
"""毎朝の判断の通知(手動で売買・記録するため)。手法A(包み足×スワップの向き)と手法B(長期金利の差×VIX)の、
今日の各組の判断を ntfy に送る。口座(OANDA)がなくても動く。

  python morning.py now        # 今すぐ1回判断して送る(確認用)
  python morning.py loop       # 毎朝(日本時間9時10分〜)判断して送り続ける(nohup で裏で動かす)

決まり(daily_pf.py・ボットと同じ):
  - 日足は Dukascopy の1分足(直近10日)から作る(ニューヨーク市場の終了で区切る。research.resample と同じ)。
    データはDBには保存しない(2026年のデータを検証に混ぜないため)。取り直しで同じ日を何度も取らないよう、
    終わった日の分だけ data/morning_cache に保存する(20日より古い分は消す)。
    最後に確定した日足の終わりまでのデータが揃っていないか、1組でも価格を取れなければ、15分ごとに取り直す(11時まで)。
  - 手法A: 最後に確定した日足が包み足で、その向きがスワップの向き(前月の3か月金利、高い通貨を買う向き)と同じなら
    「今日入る」。決済は strategies.json の daily.A(保有日数・決済の種類)に従う(保有中かどうかは自分で管理する)。
  - 手法B: 長期金利の差の向き(2か月前までの10年金利)。VIX(2日前の米国日付までの終値)が上限(20)以上なら持たない。
  - 年末年始(12/24〜1/3)と、その前の最後の日は、全てノーポジション。
  - 金利・VIXは daily_pf.py fetch で macro_live 表を更新してから使う。
  - VIXが上限以上から未満に変わった日は、その旨を先頭に書く(前の日の判断を data/morning_last.json に保存)。
"""
import datetime as dt
import json
import os
import sqlite3
import sys
import time

import numpy as np

import daily_pf as DP
import fetch_dukascopy as FD
import notify as NT
import patterns as P
import research as R

HERE = os.path.dirname(os.path.abspath(__file__))
LAST = os.path.join(HERE, "data", "morning_last.json")
JST = 9 * 3600
SYMS = ("USDJPY", "EURJPY", "GBPJPY", "AUDJPY", "EURUSD", "GBPUSD")
DAYS_BACK = 10          # 包み足は直近2本の日足で決まる。取得の数を減らす(Dukascopyの混雑を避ける)


CACHE = os.path.join(HERE, "data", "morning_cache")


def day_rows(sym, day, today):
    """1日分の1分足。終わった日(UTCで今日より前)は data/morning_cache に保存し、取り直しのときは保存した分を使う
    (取り直しで同じ日を何度も取らない。DBには入れない)"""
    path = os.path.join(CACHE, f"{sym}_{day.isoformat()}.json")
    if day < today and os.path.exists(path):
        return [tuple(r) for r in json.load(open(path, encoding="utf-8"))]
    time.sleep(0.5)                                        # 間隔を空けて取る(混雑で断られないように)
    rows = FD.fetch_day(sym, day)
    if day < today:
        os.makedirs(CACHE, exist_ok=True)
        json.dump(rows, open(path, "w", encoding="utf-8"))
        for f in os.listdir(CACHE):                        # 20日より古い分は消す
            try:
                if dt.date.fromisoformat(f.rsplit("_", 1)[1][:10]) < today - dt.timedelta(days=20):
                    os.remove(os.path.join(CACHE, f))
            except ValueError:
                pass
    return rows


def minute_bars(con, sym, now):
    """直近の1分足(取引のない足を除く)。{ts, bo..ac}"""
    div = float(con.execute("SELECT v FROM meta WHERE k=?", (f"divisor_{sym}",)).fetchone()[0])
    today = dt.datetime.fromtimestamp(now, dt.timezone.utc).date()
    rows = []
    for k in range(DAYS_BACK, -1, -1):
        day = today - dt.timedelta(days=k)
        base = FD.day_epoch(day)
        for r in day_rows(sym, day, today):
            if r[1] == r[2] == r[3] == r[4] and r[9] == 0:
                continue                                   # 取引のない足(週末の平らな足)
            rows.append((base + r[0],) + r[1:9])
    a = np.array(rows, dtype=np.float64)
    m = {"ts": a[:, 0].astype(np.int64)}
    for j, nm in enumerate(("bo", "bh", "bl", "bc", "ao", "ah", "al", "ac"), start=1):
        m[nm] = a[:, j] / div
    return m


def complete_daily(m, now):
    """確定した日足だけ(始まりが24時間以上前の足)。最後の足の終わり近くまでデータがあるか(足りなければ None)"""
    b = R.resample(m, 1440)
    keep = b["ts"] <= now - 86400
    b = {k: v[keep] for k, v in b.items()}
    end = int(b["ts"][-1]) + 86400
    last_min = int(m["ts"][(m["ts"] < end)].max())
    if last_min < end - 2 * 3600:                           # 終わりの2時間より前でデータが止まっている
        return None
    return b


def judge(now):
    con = sqlite3.connect(R.DB_PATH, timeout=300)
    try:
        DP.cmd_fetch(None)
    except Exception as e:  # noqa
        print(f"金利・VIXの更新に失敗しました: {e!r}(前回までの値で判断します)")
    cfg = json.load(open(os.path.join(HERE, "strategies.json"), encoding="utf-8")).get("daily", {})
    cfg = DP.with_default(cfg)
    vals = {}
    for tbl in ("macro", "macro_live"):
        for s, d, v in con.execute(f"SELECT series, date, value FROM {tbl}"):
            vals[(s, d)] = v

    def monthly(sids):
        return {cur: {(int(d[:4]) - 1970) * 12 + int(d[5:7]) - 1: v for (s, d), v in vals.items() if s == sid}
                for cur, sid in sids.items()}
    import carry_trend as CT
    import longterm as LT
    rates, y10 = monthly(CT.RATE_SID), monthly(LT.Y10)
    vx = sorted(((dt.date.fromisoformat(d) - dt.date(1970, 1, 1)).days, v) for (s, d), v in vals.items() if s == "VIXCLS")
    vd = np.array([d for d, _ in vx], dtype=np.int64)
    vv = np.array([v for _, v in vx], dtype=np.float64)
    dn = (int(now) + JST) // 86400
    nxt = dn + 1
    while ((nxt + 3) % 7) >= 5:
        nxt += 1
    ye = bool(DP.is_ye(np.array([dn]))[0]) or bool(DP.is_ye(np.array([nxt]))[0])
    ym = DP.month_of(dn)
    v, vday = DP.vix_at(vd, vv, dn)
    lim = cfg["B"]["VIX上限"]
    lines, state = [], {"vix_ok": bool(v < lim) if np.isfinite(v) else None}
    for sym in SYMS:
        try:
            m = minute_bars(con, sym, now)
            b = complete_daily(m, now)
        except Exception as e:  # noqa
            print(f"{sym}: 価格を取れません({e!r})。後で取り直します", flush=True)
            return None                                     # 1組でも取れなければ、後で全部取り直す
        if b is None:
            return None                                     # まだ揃っていない(後で取り直す)
        lg, sh = DP.SIG_ENGULF(P.Ctx(b, sym, 1440))
        sig = 1 if (lg[-1] and not sh[-1]) else (-1 if (sh[-1] and not lg[-1]) else 0)
        cd = DP.carry_dir(rates, sym, ym)
        stale = vday is None or dn - 2 - vday > 10               # ボットと同じ: VIXが10日以上古ければ持たない
        tb = DP.y10_dir(y10, sym, ym) if not (v >= lim) and not stale else 0
        if ye:
            a_txt, b_txt = "年末年始のため入らない", "年末年始のためノーポジション"
        else:
            if sig and sig == cd and tb != -sig:
                a_txt = f"{'買い' if sig > 0 else '売り'}の合図(スワップの向きと同じ) → 今日入る"
            elif sig and sig == cd:
                a_txt = "合図あり(手法Bと逆向きのため見送り)"
            elif sig:
                a_txt = "合図あり(スワップの向きと逆のため見送り)"
            else:
                a_txt = "合図なし"
            b_txt = {1: "買いで持つ", -1: "売りで持つ", 0: "持たない"}[tb]
        bar_day = dt.datetime.fromtimestamp(int(b["t0"][-1]) + JST, dt.timezone.utc).strftime("%m/%d")
        lines.append(f"{sym}: B {b_txt} / A {a_txt}(日足 {bar_day} まで)")
    vtxt = f"VIX {v:.1f}({dt.date(1970, 1, 1) + dt.timedelta(days=int(vday))} の終値、上限{lim:g})" if vday is not None else "VIX 不明"
    head = []
    try:
        last = json.load(open(LAST, encoding="utf-8"))
    except Exception:  # noqa
        last = {}
    if last.get("vix_ok") is False and state["vix_ok"]:
        head.append("★ VIXが上限を下回りました(手法Bの待機が終わり)")
    a_cfg = cfg["A"]
    rule = f"手法Aの決済: {a_cfg['決済']}" + (f"・{a_cfg['保有日数']}日" if "日数" in a_cfg["決済"] else "")
    text = "\n".join(head + [vtxt + ("" if not ye else " / 年末年始"), *lines, rule])
    os.makedirs(os.path.dirname(LAST), exist_ok=True)
    json.dump(state, open(LAST, "w", encoding="utf-8"))
    return text


def run_once(now=None):
    t = judge(now or time.time())
    if t is None:
        return False
    print(t)
    NT.send(t, title="FX 今日の判断", now=time.time())
    return True


def cmd_loop():
    done = None
    tried = None                                           # 今日取りに行ったか(11時を過ぎてから起動した日は失敗の通知を送らない)
    while True:
        now = time.time()
        j = dt.datetime.fromtimestamp(now + JST, dt.timezone.utc)
        wd = j.weekday()
        if wd < 5 and done != j.date() and (9, 10) <= (j.hour, j.minute) < (11, 0):
            tried = j.date()
            try:
                ok = run_once(now)
            except Exception as e:  # noqa
                ok = False
                print(f"{j:%m/%d %H:%M} 失敗: {e!r}", flush=True)
            if ok:
                done = j.date()
            else:
                time.sleep(15 * 60)
                continue
        elif wd < 5 and done != j.date() and tried == j.date() and (j.hour, j.minute) >= (11, 0):
            NT.send(f"{j:%m/%d} 今日の判断を作れませんでした(価格のデータが揃いません)", important=True, now=now)
            done = j.date()
        time.sleep(60)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "now":
        if not run_once():
            print("価格を取れなかったか、最後に確定した日足のデータがまだ揃っていません。しばらくしてからもう一度実行してください")
    elif cmd == "loop":
        cmd_loop()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
