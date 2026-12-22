#!/usr/bin/env python3
"""見張り: 模擬の証券会社・ボット・起動の繰り返し(run_sim.sh)が動いているかを確かめ、止まっていれば起動し直して知らせる。

  python watchdog_sim.py            # 1回確かめる(ハーネスの定期タスクから15分ごとに呼ぶ)。正常なら終了コード0、異常なら1
  python watchdog_sim.py setup      # (予備)Termuxの定期実行 termux-job-scheduler に15分ごとで登録する
  python watchdog_sim.py cancel     # (予備)その登録を取り消す

決まり:
  - run_sim.sh が動いていなければ、起動し直す(run_sim.sh が模擬の証券会社とボットを起動する)。
  - 模擬の証券会社・ボットのどちらかが止まっている、または待ち受けにつながらないときは「異常」。
  - 通知は、利用者の対応が必要なときだけ: 異常が2回続けて(起動し直しても直らない)見つかったときに通知する(notify.py)。
    1回目の異常は、起動し直すだけで通知しない(次の確認で直っていれば終わり)。
  - 見張りサービス(Healthchecks.io): ~/fx-research/.hc に確認用のURLを1行で書いておくと、正常なら そのURL、2回続けて異常なら
    URL/fail に送る。送られてこなくなった(端末ごと止まった・見張りも止められた)ときは、見張りサービスが知らせる。
  - 続けて異常だった回数は data/watchdog_state.json に記録する。
  - 記録: data/watchdog.log
"""
import datetime as dt
import json
import os
import socket
import subprocess
import sys
import urllib.request

import notify as NT

HERE = os.path.dirname(os.path.abspath(__file__))
HC_PATH = os.path.join(HERE, ".hc")
PORT = 8765
PAT_RUN = "run_sim.sh"
PAT_SIM = "sim_broker.py serve"
PAT_BOT = "bot.py --conf .sim.json run"
JOB_ID = 717
STATE_PATH = os.path.join(HERE, "data", "watchdog_state.json")


def load_fails(path):
    try:
        return int(json.load(open(path, encoding="utf-8")).get("fails", 0))
    except Exception:  # noqa
        return 0


def save_fails(path, n):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({"fails": n}, open(path, "w", encoding="utf-8"))


def running(pat):
    r = subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True)
    return r.returncode == 0 and any(x.strip() and int(x) != os.getpid() for x in r.stdout.split())


def port_open(port=PORT):
    s = socket.socket()
    s.settimeout(3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def start_run_sim():
    subprocess.run(["termux-wake-lock"], capture_output=True)
    log = open(os.path.join(HERE, "data", "run_sim.log"), "a")
    subprocess.Popen(["bash", os.path.join(HERE, "run_sim.sh")], cwd=HERE, stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True)


def ping(ok, text):
    if not os.path.exists(HC_PATH):
        return False
    url = open(HC_PATH, encoding="utf-8").read().strip()
    if not url:
        return False
    try:
        req = urllib.request.Request(url if ok else url.rstrip("/") + "/fail", data=text.encode("utf-8"), method="POST")
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except Exception:  # noqa
        return False


def check_once(fn=None, state_path=None):
    """1回確かめる。戻り値: (正常か, 文)。fn は テストで差し替える部品 {running, port_open, start_run_sim, ping, send}"""
    state_path = state_path or STATE_PATH
    f = {"running": running, "port_open": port_open, "start_run_sim": start_run_sim, "ping": ping, "send": NT.send}
    f.update(fn or {})
    msgs = []
    restarted = False
    if not f["running"](PAT_RUN):
        f["start_run_sim"]()
        restarted = True
        msgs.append("起動の繰り返し(run_sim.sh)が止まっていたため、起動し直しました")
    sim, bot, port = f["running"](PAT_SIM), f["running"](PAT_BOT), f["port_open"]()
    ok = sim and bot and port and not restarted
    if not restarted:
        if not sim:
            msgs.append("模擬の証券会社が止まっています(5分以内に起動し直されます)")
        if not bot:
            msgs.append("ボットが止まっています(5分以内に起動し直されます)")
        if sim and not port:
            msgs.append("模擬の証券会社の待ち受けにつながりません")
    fails = 0 if ok else load_fails(state_path) + 1
    save_fails(state_path, fails)
    text = "見張り: " + (" / ".join(msgs) if msgs else "正常") + (f"(続けて{fails}回目)" if fails else "")
    if ok:
        f["ping"](True, text)
    elif fails >= 2:
        f["ping"](False, text)
        f["send"](text + "。起動し直しても直りません。確認が必要です", important=True)
    return ok, text


def setup():
    sh = os.path.join(HERE, "watchdog_sim.sh")
    with open(sh, "w", encoding="utf-8") as fh:
        fh.write("#!/data/data/com.termux/files/usr/bin/bash\n"
                 f"cd {HERE} && python watchdog_sim.py >> data/watchdog.log 2>&1\n")
    os.chmod(sh, 0o755)
    r = subprocess.run(["termux-job-scheduler", "--job-id", str(JOB_ID), "--period-ms", "900000", "--persisted", "true",
                        "--script", sh], capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip() or "登録しました")
    return r.returncode


def cancel():
    r = subprocess.run(["termux-job-scheduler", "--cancel", "--job-id", str(JOB_ID)], capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip() or "取り消しました")
    return r.returncode


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        return setup()
    if len(sys.argv) > 1 and sys.argv[1] == "cancel":
        return cancel()
    ok, text = check_once()
    print(f"{dt.datetime.now():%m/%d %H:%M} {text}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
