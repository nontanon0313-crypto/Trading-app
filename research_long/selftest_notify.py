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
