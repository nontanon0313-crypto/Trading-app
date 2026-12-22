#!/usr/bin/env python3
"""「米国S500・3倍・高値から10%」の売買の通知(ntfy)。売買は手動で行う。
(押し目で5倍は 2026-12-10 に採用したが、同日、タイミングに意味があるとは言えない結果(dip_random.py)のため止めた。
 USE_DIP = True で戻せる)

  python notify_long.py run      # 1回だけ: データを更新し、最新の終値で判定して、必要なら通知する
  python notify_long.py loop     # 毎日 日本時間8:00 に run を繰り返す(long_bot.sh から使う)
  python notify_long.py status   # 今の状態を表示する(通知しない)
  python notify_long.py test     # 通知のテスト

規則(hold_risk.py・hold_gmo.py で合格したもの。README.md の「予兆で避けながら持ち続ける方法」「GMOの証拠金の扱いでの測り直し」):
  - 予兆: 米国S500(S&P500)の終値が、直近250営業日の最高の終値から10%以上下げている
  - 予兆が出たら、次の取引開始(通常取引の始値。日本時間23:30、夏は22:30)で米国S500を全て決済
  - 予兆が消えたら、次の取引開始で 資産 × 倍率 分を買う
  - 倍率: 通常は3倍。押し目の間は5倍(押し目 = 250営業日の高値の更新の後の最初の、高値から5%以上の下げ。終値が200日平均より上。
    高値の更新から合図までに200日平均以下になったら次の高値の更新まで待つ。60営業日後か、高値から10%の予兆で終わり。hold_dip.py)
  - 押し目が始まったら全て決済して 資産 × 5倍 で建て直す(GMOでは含み益は確定しないと使えないため)。終わったら3倍まで減らす
  - 予兆がない間は、毎月初めの営業日の取引開始で、建玉を 資産 × 倍率 に合わせる(増やす時は全て決済して建て直す)
  - 数量 = 資産 × 倍率 ÷ (S&P500の終値 × 取引単位 × ドル円) を0.1枚単位に切り捨て(取引単位は sim.py の値)
資産は、GMOのCFD口座の資産(円)を ~/stock-research/.long_equity に1行で書いておく(変わったら書き直す)。
通知のトピックは FXのボットと同じ ~/fx-research/.ntfy(このフォルダに .ntfy があればそちら)。
状態は data/notify_long_state.json に保存し、同じ終値で2回通知しない。
仮の自動売買(paper_long.py)を設定している場合は、毎朝その計算もし直し、新しい仮の売買と仮の口座の資産も知らせる。
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
import time
import urllib.request

import numpy as np

import fetch_prices as FP
import hold_dip as HD
import sim as S

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "data", "notify_long_state.json")
LAST_RUN = os.path.join(HERE, "data", "long_last_run")       # 最後に毎朝の実行を終えた日(日本時間)
HEARTBEAT = os.path.join(HERE, "data", "long_bot.heartbeat")  # 動いている印(1分ごとに時刻を書く。見張り役が見る)
EQUITY = os.path.join(HERE, ".long_equity")
NTFY_PATHS = [os.path.join(HERE, ".ntfy"), os.path.expanduser("~/fx-research/.ntfy")]
SYMS = ("^GSPC", "SPY", "JPY=X")
LEV = 3.0
USE_DIP = False          # 押し目で5倍にするか(dip_random.py の結果で止めた)
DIP_LEV = 5.0
DIP = (0.05, 60, 200)    # 押し目: 高値から5%・60営業日後に終わり・200日平均
DROP = 0.10
LOOK = 250
STEP = 0.1
UNIT = S.INDEX["^GSPC"][0]   # 米国S500の取引単位(1枚 = 指数 × UNIT)。検証と同じ値
RUN_AT = (8, 0)        # 日本時間
JST = dt.timezone(dt.timedelta(hours=9))


# ---------------- 通知 ----------------
def topic():
    for p in NTFY_PATHS:
        if os.path.exists(p):
            t = open(p, encoding="utf-8").read().strip()
            if t:
                return t
    return ""


def send(text, title="株・CFD(米国S500)", important=False):
    t = topic()
    if not t:
        print("[通知なし] トピックがありません")
        return False
    body = json.dumps({"topic": t, "title": title, "message": text, "priority": 4 if important else 3}).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh/", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except Exception as e:  # noqa
        print(f"[通知の失敗] {e}")
        return False


# ---------------- データ ----------------
def upsert(con, sym, rows, ev):
    """取得した期間の行だけを入れ替える(それより前の行は残す)。"""
    if not rows:
        return
    with con:
        con.execute("DELETE FROM bars WHERE symbol=? AND date>=?", (sym, rows[0][0]))
        con.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?,?,?)", [(sym,) + r for r in rows])
        for d, k, v in ev:
            con.execute("INSERT OR REPLACE INTO events VALUES(?,?,?,?)", (sym, d, k, v))


def update(con, today):
    start = today - dt.timedelta(days=500)
    for s in SYMS:
        raw = FP.http_get(FP.url_for(s, start, today))
        if raw:
            rows, ev, _ = FP.parse(raw, end=today, start=start)
            upsert(con, s, rows, ev)
        time.sleep(1)


def closes(con, sym, n=LOOK + 5):
    rows = con.execute("SELECT date, close FROM bars WHERE symbol=? ORDER BY date DESC LIMIT ?", (sym, n)).fetchall()
    return list(reversed(rows))


# ---------------- 判定 ----------------
def judge(rows):
    """rows: [(日付, 終値)] の日付順(最後が最新)。戻り値: 予兆の有無と数値"""
    last_d, last_c = rows[-1]
    hi = max(c for _, c in rows[-LOOK:])
    dd = last_c / hi - 1
    return {"日付": last_d, "終値": last_c, "高値": hi, "下げ": dd, "予兆": dd <= -DROP, "日数": len(rows[-LOOK:])}


def dip_state(rows):
    """rows: 全ての [(日付, 終値)]。押し目の判定を最初の日から順に動かし、(最新の日が押し目の間か, 合図からの日数) を返す"""
    if not USE_DIP:
        return False, 0
    D = [d for d, _ in rows]
    c = np.array([x for _, x in rows], dtype=float)
    data = type("Data", (), {})()
    data.s = {"^GSPC": S.Series(D, c, c, c, c)}
    sw = HD.Swing(data, 1, DIP[0], DIP[1], DIP[2], floor=DROP)
    on = False
    for d in D:
        on = sw("^GSPC", d, "US")
    st = sw.st.get("^GSPC", {})
    return on, (st.get("n", 0) if on else 0)


def month_start_next(d):
    """d の次の平日が新しい月か(次の取引開始が月初めか)"""
    x = dt.date.fromisoformat(d) + dt.timedelta(days=1)
    while x.weekday() >= 5:
        x += dt.timedelta(days=1)
    return x.month != dt.date.fromisoformat(d).month


def quantity(equity, price, fx, lev=LEV):
    if not equity or not price or not fx:
        return None
    return round(math.floor(lev * equity / (price * UNIT * fx) / STEP + 1e-6) * STEP, 1)


def read_equity():
    """数量の計算に使う資産。.long_equity があればその値(実際の口座)、なければ None(仮の口座の資産を使う)"""
    if os.path.exists(EQUITY):
        try:
            return float(open(EQUITY, encoding="utf-8").read().strip().replace(",", ""))
        except ValueError:
            return None
    return None


def decide(j, prev, fx, equity, src="資産"):
    """前回の状態 prev と今回の判定 j から、送る通知の一覧を返す。[(文, 重要か)]"""
    dip = bool(j.get("押し目")) and not j["予兆"]
    lev = DIP_LEV if dip else LEV
    q = quantity(equity, j["終値"], fx, lev)
    qtxt = (f"{q:.1f}枚({src}{equity:,.0f}円 × {lev:.0f}倍 ÷ 終値{j['終値']:,.0f} × {fx:.2f}円)" if q is not None
            else "資産が分からないため数量を出せません(.long_equity に資産を書くか、仮の口座を始めてください)")
    when = "次の取引開始(日本時間23:30、夏は22:30)の始値で"
    head = f"{j['日付']} 終値 {j['終値']:,.2f} / 250日高値 {j['高値']:,.2f} から {100 * j['下げ']:+.1f}%"
    state = ("予兆あり(持たない)" if j["予兆"] else
             (f"押し目の間(5倍、合図から{j.get('押し目の日数', 0)}営業日目/60)" if dip else "保有中(3倍)"))
    prev_dip = bool(prev and prev.get("押し目")) and not (prev and prev.get("予兆"))
    out = []
    if prev is None:
        out.append((f"【開始】{head}\n今の状態: {state}" + ("" if j["予兆"] else f"。{when}米国S500を合計 {qtxt}"), True))
    elif j["予兆"] and not prev.get("予兆"):
        out.append((f"【決済】{head}\n予兆が出ました。{when}米国S500を全て決済してください", True))
    elif not j["予兆"] and prev.get("予兆"):
        out.append((f"【再開】{head}\n予兆が消えました。{when}米国S500を {qtxt} 買ってください", True))
    elif dip and not prev_dip:
        out.append((f"【押し目】{head}\n押し目の合図です(60営業日、5倍)。{when}米国S500を全て決済し、"
                    f"合計 {qtxt} で建て直してください(含み益を確定して使うため)", True))
    elif not dip and prev_dip:
        out.append((f"【押し目の終わり】{head}\n{when}米国S500の建玉を合計 {qtxt} まで減らしてください"
                    "(減らす分だけ決済)", True))
    elif month_start_next(j["日付"]):
        out.append((f"【月初の調整】{head}\n{when}米国S500の建玉を合計 {qtxt} にしてください。"
                    "今より増やす場合は全て決済して建て直し、減らす場合は減らす分だけ決済", True))
    else:
        out.append((f"【毎日】{head} / {state}", False))
    return out


def load_state():
    if os.path.exists(STATE):
        return json.load(open(STATE, encoding="utf-8"))
    return None


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)


def run_once(con=None, today=None, sender=send, do_update=True, paper_db=None):
    con = con or FP.open_db()
    today = today or dt.datetime.now(JST).date()
    if do_update:
        update(con, today)
    allrows = closes(con, "^GSPC", 100000)
    rows = allrows[-(LOOK + 5):]
    if len(rows) < LOOK:
        sender("【エラー】S&P500のデータが足りません", True)
        return 1
    j = judge(rows)
    j["押し目"], j["押し目の日数"] = dip_state(allrows)
    prev = load_state()
    if prev and prev.get("日付") == j["日付"]:
        print(f"{j['日付']} は通知済み")
        return 0
    fxr = closes(con, "JPY=X", 1)
    fx = fxr[-1][1] if fxr else None
    paper_line = ""
    paper_eq = None
    try:
        import paper_long as PP
        res = PP.run(paper_db or PP.DB_PATH)
        if res is not None:
            new, eq, cap, viol, last, qty = res
            paper_eq = eq
            for t in new:
                msg = "【仮の売買】" + PP.describe(t)
                print(msg)
                sender(msg, important=False)
            paper_line = (f"\n仮の口座: {eq:,.0f}円(開始から {100 * (eq / cap - 1):+.1f}%)・建玉 {qty:.1f}枚"
                          + (f"・違反 {viol}" if viol else ""))
    except Exception as e:  # noqa
        paper_line = f"\n仮の口座: 計算できませんでした({e})"
    real = read_equity()
    equity, src = (real, "資産") if real is not None else (paper_eq, "仮の口座の資産")
    for text, imp in decide(j, prev, fx, equity, src):
        text += paper_line
        print(text)
        sender(text, important=imp)
    save_state({"日付": j["日付"], "予兆": j["予兆"], "押し目": j["押し目"]})
    return 0


def due(now, last):
    """毎朝の実行をすべきか: 日本時間 RUN_AT を過ぎていて、今日まだ実行していない(止まっていた後の取り戻しも含む)"""
    return (now.hour, now.minute) >= RUN_AT and last != now.date().isoformat()


def read_text(path):
    try:
        return open(path, encoding="utf-8").read().strip()
    except OSError:
        return ""


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def cmd_loop(_a, clock=lambda: dt.datetime.now(JST), sleep=time.sleep, runner=None, max_iter=None):
    """1分ごとに時刻を確かめ、8:00を過ぎて今日まだなら実行する。止まって8:00を過ぎてから動き直した時も、すぐ実行する。
    長い sleep は端末の省電力で遅れることがあるため、1分ずつ確かめる"""
    runner = runner or run_once
    i = 0
    while max_iter is None or i < max_iter:
        i += 1
        now = clock()
        write_text(HEARTBEAT, now.isoformat(timespec="seconds"))
        if due(now, read_text(LAST_RUN)):
            try:
                runner()
                write_text(LAST_RUN, now.date().isoformat())
            except Exception as e:  # noqa
                send(f"【エラー】株・CFDの通知に失敗しました(次の1分後にやり直します): {e}", important=True)
        sleep(60)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["run", "loop", "status", "test"])
    a = p.parse_args()
    if a.cmd == "test":
        print("送りました" if send("株・CFDの通知のテストです") else "送れませんでした")
        return 0
    if a.cmd == "status":
        con = FP.open_db()
        allrows = closes(con, "^GSPC", 100000)
        j = judge(allrows[-(LOOK + 5):])
        j["押し目"], j["押し目の日数"] = dip_state(allrows)
        print(json.dumps({**j, "前回": load_state(), "資産": read_equity()}, ensure_ascii=False, default=str))
        return 0
    if a.cmd == "loop":
        return cmd_loop(a)
    return run_once()


if __name__ == "__main__":
    sys.exit(main())
