#!/usr/bin/env python3
"""hold.py の損切りと利確(--set 3)と risk.py の自己テスト(模擬データ)。

  python selftest_rr.py

確かめること:
  1. 損切り・利確に触れた時点の決済(1時間足、売値・買値、窓を開けたら始値、同じ足なら損切りが先)が手計算と一致
  2. 損切りの値(直近N日の安値−幅の10%、資金の%)が手計算と一致
  3. 最大下落から戻るまでの日数・月ごとの損益・連敗が手計算と一致
  4. hold.py run --set 3 と risk.py run が最後まで動く
"""
import io
import contextlib
import os
import sqlite3
import sys
import tempfile

import numpy as np

import daily_pf as DP
import hold as H
import research as R
import risk as K
import selftest_dip as SD
import selftest_sides as SS


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    SS.make_db(R.DB_PATH, 2020, 2026)
    SD.add_macro(R.DB_PATH, 2003, 2026)
    con = sqlite3.connect(R.DB_PATH)
    cfg = DP.with_default({})
    inputs = DP.load_inputs(con)
    evh = np.unique(np.array([r[0] for r in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    data = H.prepare(con, *R.EXPLORE, cfg, inputs, evh)
    D = data["USDJPY"]
    good, n = True, 0
    for d in (1, -1):
        for k0 in range(30, 300, 7):
            for w in (0.3, 0.6):
                stop, tp = D["mid"][k0] - d * w, D["mid"][k0] + d * w * 1.5
                h0, h1 = D["hs_idx"][k0], D["hs_idx"][k0 + 5]
                got = H.intrabar_exit(D, d, h0, h1, stop, tp)
                exp = None
                for t in range(h0, h1):
                    o, lo, hi = (D["hbo"][t], D["hbl"][t], D["hbh"][t]) if d == 1 else (D["hao"][t], D["hal"][t], D["hah"][t])
                    if (d == 1 and lo <= stop) or (d == -1 and hi >= stop):
                        exp = min(o, stop) if d == 1 else max(o, stop)
                        break
                    if (d == 1 and hi >= tp) or (d == -1 and lo <= tp):
                        exp = max(o, tp) if d == 1 else min(o, tp)
                        break
                good &= got == exp
                n += exp is not None
    check(f"触れた時点の決済が手計算と一致({n}回触れた)", good and n > 20)
    st = H.stop_price(("直近", 5, True), D, 1, 50, 200.0, None)
    ref = D["ml"][45:50].min()
    st2 = H.stop_price(("資金", 10, False), D, -1, 50, 150.0, (1e7, 1e5, 1.0))
    check("損切りの値(直近5日の安値−幅の10%、売り・資金10%=1000万円÷10万通貨で+10円)",
          abs(st - (ref - 0.1 * (200.0 - ref))) < 1e-9 and abs(st2 - 160.0) < 1e-9
          and H.stop_price(("包み足", 0, False), D, 1, 50, D["ml"][49] - 1, None) is None)
    r = np.array([0.1, -0.2, 0.05, 0.05, 0.2, -0.01, 0.0])
    days = np.array(["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02", "2024-03-01", "2024-03-04", "2024-03-05"],
                    dtype="datetime64[D]").astype(np.int64)
    mo, stk = K.month_stats(days, r)
    check("最大下落から戻るまで4日・最長4日、月ごと −12% / +10.25% / +18.8%、連敗1か月",
          K.recovery(r) == (4, 4) and np.allclose(mo, [-0.12, 0.1025, 0.188]) and stk == 1)
    for mod, args in ((H, ["hold.py", "run", "--set", "3"]), (K, ["risk.py", "run"])):
        sys.argv = args
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                mod.main()
            code = 0
        except SystemExit as e:
            code = e.code
        check(f"{' '.join(args[:2])} が最後まで動く", not code and len(buf.getvalue()) > 100)
    print("\n全て合格" if ok else "\n不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
