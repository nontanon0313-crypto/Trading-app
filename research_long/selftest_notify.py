#!/usr/bin/env python3
"""株・CFDの通知(notify_long.py)の自己テスト。模擬データのみ(通信なし・通知は送らない)。

  python selftest_notify.py
"""
import datetime as dt
import os
import sys
import tempfile

import numpy as np

import fetch_prices as FP
import hold_risk as HR
import notify_long as N
import sim as S

ok = True


def expect(cond, msg):
    global ok
    print(("[OK] " if cond else "[NG] ") + msg)
    ok = ok and cond


def wdays(start, n):
    out, d = [], dt.date.fromisoformat(start)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


# 1) 判定は検証(hold_risk.py の「高値から10%」)と同じ
D = wdays("2024-01-01", 400)
c = np.array([5000.0 + 3 * i for i in range(400)])
c[350:] = c[349] * 0.89
ser = S.Series(D, c, c, c, c)
data = S.Data({"^GSPC": ser}, None)
risk = HR.Risk(data, "高値から10%", [], np.array([]))
same = all(N.judge(list(zip(D[:i + 1], c[:i + 1])))["予兆"] == risk("^GSPC", D[i], "US") for i in range(260, 400))
expect(same, "予兆の判定が、検証の「高値から10%」と全ての日で一致する")

# 2) 数量: 資産 × 3 ÷ (終値 × ドル円) を0.1枚単位に切り捨て
expect(N.quantity(200000, 6900, 155.0) == 0.5 and N.quantity(None, 6900, 155) is None, "数量 = 20万円×3 ÷ (6900×155円) → 0.5枚")

# 3) 通知の種類: 開始 / 決済 / 再開 / 月初の調整 / 毎日
j_on = {"日付": "2026-12-09", "終値": 6900.0, "高値": 7000.0, "下げ": -0.014, "予兆": False}
j_off = dict(j_on, 下げ=-0.12, 予兆=True)
j_me = dict(j_on, 日付="2026-12-31")
t = lambda out: out[0][0].split("】")[0] + "】"  # noqa: E731
expect(t(N.decide(j_on, None, 155.0, 200000)) == "【開始】", "最初の実行は【開始】(今の状態と数量)")
expect(t(N.decide(j_off, {"予兆": False}, 155.0, 200000)) == "【決済】", "予兆が出た日は【決済】")
expect(t(N.decide(j_on, {"予兆": True}, 155.0, 200000)) == "【再開】" and "0.5枚" in N.decide(j_on, {"予兆": True}, 155.0, 200000)[0][0],
       "予兆が消えた日は【再開】と数量")
expect(t(N.decide(j_me, {"予兆": False}, 155.0, 200000)) == "【月初の調整】", "月末の最後の平日は【月初の調整】")
expect(t(N.decide(j_on, {"予兆": False}, 155.0, 200000)) == "【毎日】" and not N.decide(j_on, {"予兆": False}, 155, 2e5)[0][1],
       "それ以外は【毎日】(音なし)")
expect(N.month_start_next("2026-07-31") and N.month_start_next("2026-10-30") and not N.month_start_next("2026-12-09"),
       "次の平日が新しい月かの判定(金曜の月末も含む)")

# 3b) 押し目(USE_DIP = True の時): 判定は検証(hold_dip.py の Swing)と同じ。【押し目】(5倍で建て直し)と【押し目の終わり】
import hold_dip as HD  # noqa: E402
N.USE_DIP = True
Dd = wdays("2023-01-02", 520)
cd = np.array([4000.0 + 4 * i for i in range(400)] + [(4000 + 4 * 399) * 0.94] * 70 + [(4000 + 4 * 399) * 1.01] * 50)
datad = S.Data({"^GSPC": S.Series(Dd, cd, cd, cd, cd)}, None)
sw = HD.Swing(datad, 1, 0.05, 60, 200, floor=0.10)
ref = [sw("^GSPC", d, "US") for d in Dd]
rows_d = list(zip(Dd, cd))
got = [N.dip_state(rows_d[:i + 1])[0] for i in range(380, 520, 7)]
expect(got == [ref[i] for i in range(380, 520, 7)] and ref[400] and not ref[399] and ref[459] and not ref[460],
       "押し目の判定が検証と一致(5%下げた日から60営業日で終わる)")
expect(N.dip_state(rows_d[:411]) == (True, 10), "押し目の合図からの日数")
jd = dict(j_on, 押し目=True, 押し目の日数=0)
m = N.decide(jd, {"予兆": False, "押し目": False}, 155.0, 200000)[0][0]
expect(m.startswith("【押し目】") and "全て決済" in m and "0.9枚" in m, "押し目の合図は【押し目】: 全て決済して 資産×5倍(0.9枚)で建て直す")
m = N.decide(j_on, {"予兆": False, "押し目": True}, 155.0, 200000)[0][0]
expect(m.startswith("【押し目の終わり】") and "0.5枚" in m, "押し目の終わりは【押し目の終わり】: 3倍(0.5枚)まで減らす")
m = N.decide(dict(j_me, 押し目=True, 押し目の日数=20), {"予兆": False, "押し目": True}, 155.0, 200000)[0][0]
expect(m.startswith("【月初の調整】") and "0.9枚" in m, "押し目の間の月初の調整は5倍の数量")
m = N.decide(dict(j_off, 押し目=False), {"予兆": False, "押し目": True}, 155.0, 200000)[0][0]
expect(m.startswith("【決済】"), "押し目の間に高値から10%下げたら【決済】")
m = N.decide(dict(j_on, 押し目=True, 押し目の日数=5), {"予兆": False, "押し目": True}, 155.0, 200000)[0][0]
expect(m.startswith("【毎日】") and "5営業日目" in m, "押し目の間の【毎日】に日数を出す")

N.USE_DIP = False
expect(N.dip_state(rows_d[:411]) == (False, 0), "押し目を止めている間(既定)は、押し目の判定をしない")

# 3c) 毎朝の実行: 8:00を過ぎて今日まだなら実行。止まって8:00を過ぎてから動き直した時もすぐ実行(取り戻し)
import tempfile as _tf  # noqa: E402
_d = _tf.mkdtemp()
N.LAST_RUN, N.HEARTBEAT = os.path.join(_d, "last"), os.path.join(_d, "hb")
_times = [dt.datetime(2026, 12, 22, 7, 58, tzinfo=N.JST), dt.datetime(2026, 12, 22, 7, 59, tzinfo=N.JST),
          dt.datetime(2026, 12, 22, 8, 0, tzinfo=N.JST), dt.datetime(2026, 12, 22, 8, 1, tzinfo=N.JST),
          dt.datetime(2026, 12, 23, 10, 37, tzinfo=N.JST), dt.datetime(2026, 12, 23, 10, 38, tzinfo=N.JST)]
_it, _ran = iter(_times), []
_now = {}


def _clock():
    _now["t"] = next(_it)
    return _now["t"]


N.cmd_loop(None, clock=_clock, sleep=lambda s: None, runner=lambda: _ran.append(_now["t"]), max_iter=len(_times))
expect([t.strftime("%m-%d %H:%M") for t in _ran] == ["12-22 08:00", "12-23 10:37"],
       "8:00に1回だけ実行。翌日は止まっていて10:37に動き直した時にすぐ実行(取り戻し)")
expect(open(N.HEARTBEAT).read().startswith("2026-12-23T10:38"), "1分ごとに動いている印を書く")
_fail = iter([RuntimeError("一時的な失敗"), None])
_cnt = []


def _runner():
    _cnt.append(1)
    e = next(_fail)
    if e:
        raise e


_sent = []
_orig_send = N.send
N.send = lambda t, important=False: _sent.append(t)
os.remove(N.LAST_RUN)
_it = iter([dt.datetime(2026, 12, 24, 8, 0, tzinfo=N.JST), dt.datetime(2026, 12, 24, 8, 1, tzinfo=N.JST),
            dt.datetime(2026, 12, 24, 8, 2, tzinfo=N.JST)])
N.cmd_loop(None, clock=_clock, sleep=lambda s: None, runner=_runner, max_iter=3)
N.send = _orig_send
expect(len(_cnt) == 2 and any("やり直します" in t for t in _sent), "失敗したら知らせて、1分後にやり直す(成功したらその日は終わり)")

# 4) 通しの実行: 同じ終値で2回通知しない。データの更新は過去の行を残す
tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "data", "p.sqlite")
con = FP.open_db(db)
FP.save(con, "^GSPC", [(d, x, x, x, x, x, 1) for d, x in zip(D, c)], [])
FP.save(con, "JPY=X", [(d, 155.0, 155.0, 155.0, 155.0, 155.0, 1) for d in D], [])
N.STATE = os.path.join(tmp, "state.json")
N.EQUITY = os.path.join(tmp, "eq")
open(N.EQUITY, "w").write("200,000\n")
sent = []
N.run_once(con, sender=lambda text, important=False: sent.append(text), do_update=False)
N.run_once(con, sender=lambda text, important=False: sent.append(text), do_update=False)
expect(len(sent) == 1 and sent[0].startswith("【開始】") and "予兆あり" in sent[0], "同じ終値では2回通知しない(最初は【開始】)")
N.upsert(con, "^GSPC", [(D[-1], 1, 1, 1, 9000.0, 9000.0, 1)], [])
n = con.execute("SELECT COUNT(*) FROM bars WHERE symbol='^GSPC'").fetchone()[0]
expect(n == 400, "データの更新は取得した期間だけを入れ替え、それより前の行は残す")

print("自己テスト(株・CFDの通知): " + ("すべてOK" if ok else "NGあり"))
sys.exit(0 if ok else 1)
