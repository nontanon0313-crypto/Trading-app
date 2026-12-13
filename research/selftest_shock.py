#!/usr/bin/env python3
"""shock.py と hold.py の「急な円高で手法Bの円売りを外す」の自己テスト(模擬データ)。

  python selftest_shock.py

確かめること:
  1. 急な円高の判定(直前h本の終値の最高値から今の安値までの下げ、%・ATR、24時間は1回)が1本ずつの判定と一致
  2. その後の円高(次の1時間足の始値からd日後)が手計算と一致
  3. 急な円高がなければ、手法Bを外す決まりを入れても資金の動きが今と同じ。急な円高があれば、手法Bの円売りを外して、決められた日数は持たない
  4. shock.py run が最後まで動く
"""
import copy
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
import selftest_dip as SD
import selftest_sides as SS
import shock as K


def main():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'OK' if cond else 'NG'} {name}", flush=True)

    r = np.random.default_rng(1)
    n = 3000
    c = 150 * np.exp(np.cumsum(r.normal(0, 0.002, n)))
    lo = c * (1 - np.abs(r.normal(0, 0.003, n)))
    Hh = {"t0": np.arange(n, dtype=np.int64) * 3600, "c": c, "lo": lo, "o": np.r_[c[0], c[:-1]],
          "atr": np.full(n, 1.2), "start": 100}
    good = True
    for kind, v in (("%", 1.0), ("ATR", 1.5)):
        for h in (1, 4, 24):
            got = K.detect(Hh, h, kind, v)
            exp, last = [], -10 ** 12
            for i in range(100, n):
                if i < h:
                    continue
                pv = c[i - h:i].max()
                thr = pv * v / 100 if kind == "%" else 1.2 * v
                if pv - lo[i] >= thr and Hh["t0"][i] + 3600 - last >= 86400:
                    exp.append(i)
                    last = Hh["t0"][i] + 3600
            good &= np.array_equal(got, exp)
    check("急な円高の判定が1本ずつの判定と一致", good)
    idx = np.array([200, 1000])
    f = K.forward(Hh, idx, 5)
    exp = [-(Hh["o"][i + 1 + 120] / Hh["o"][i + 1] - 1) * 100 for i in idx]
    check("その後の円高(5日後)が手計算と一致", np.allclose(f, exp))

    tmp = tempfile.mkdtemp()
    R.DB_PATH = os.path.join(tmp, "c.sqlite")
    SS.make_db(R.DB_PATH, 2020, 2026)
    SD.add_macro(R.DB_PATH, 2003, 2026)
    con = sqlite3.connect(R.DB_PATH)
    cfg = DP.with_default({})
    inputs = DP.load_inputs(con)
    evh = np.unique(np.array([q[0] for q in con.execute("SELECT ts FROM events")], dtype=np.int64) // 3600)
    data = H.prepare(con, *R.EXPLORE, cfg, inputs, evh)
    s0 = H.simulate(data, K.CURRENT, 6, cfg)
    c1 = copy.deepcopy(cfg)
    c1["_shock"] = (np.array([], dtype=np.int64), 20 * 86400)
    s1 = H.simulate(data, K.CURRENT, 6, c1)
    check("急な円高がなければ、資金の動きが今と同じ", np.allclose(s0["r"], s1["r"]))
    # 手法Bが円売り(買い)を持っている日を探し、その間に急な円高を置く
    tr = {}
    H.simulate(data, K.CURRENT, 6, cfg, trace=tr)
    D = data["USDJPY"]
    ks = [k for k in range(50, len(D["xt"]) - 45) if all(tr.get(("USDJPY", j), (0, 0))[1] == 1 for j in range(k - 1, k + 40))]
    if ks:
        k = ks[0]
        t_ev = int(D["xt"][k]) + 5 * 3600                                   # 約定の5時間後に急な円高を見た
        c2 = copy.deepcopy(cfg)
        c2["_shock"] = (np.array([t_ev]), 20 * 86400)
        tr2 = {}
        s2 = H.simulate(data, K.CURRENT, 6, c2, trace=tr2)
        held = [tr2.get(("USDJPY", j), (0, 0))[1] for j in range(k + 1, len(D["xt"])) if D["xt"][j] < t_ev + 20 * 86400]
        # 外す期間の後は戻る(手法Aが逆向きを持っている日は、両建てしない決まりで持たない)
        after = [tr2.get(("USDJPY", j), (0, 0))[1] for j in range(k + 1, k + 40)
                 if D["xt"][j] >= t_ev + 20 * 86400 and tr2.get(("USDJPY", j), (0, 0))[0] != -1]
        check(f"急な円高の後20日は手法Bの円売りを持たず({len(held)}日)、その後は戻る(外した回数{s2['n_shock']})",
              s2["n_shock"] >= 1 and all(v != 1 for v in held) and len(after) > 0 and all(v == 1 for v in after))
    else:
        check("手法Bが円売りを持つ日がある(模擬データ)", False)
    sys.argv = ["shock.py", "run"]
    K.NREP, K.NREP_B = 5, 3
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            K.main()
        code = 0
    except SystemExit as e:
        code = e.code
    check("shock.py run が最後まで動く", not code and "【3." in buf.getvalue())
    print("\n全て合格" if ok else "\n不合格があります")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
