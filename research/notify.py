#!/usr/bin/env python3
"""スマホへの通知(ntfy)。トピック名は research/.ntfy に1行で保存する(なければ何もしない)。

  python notify.py test      # 試しに1件送る
  python notify.py send 文 [重要]   # 1件送る(phone/bot.sh から使う)

通知の種類(bot.py から使う):
  重要(音・振動あり): エラー・失敗・注文が約定しない・決済できない・設定を読めない・緊急停止
  通常: ボットの開始・約定・決済、毎日9時半の状況報告
同じ内容(先頭の日時を除いた先頭40文字)は1時間に1回まで。送れなくてもボットは止めない。
"""
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TOPIC_PATH = os.path.join(HERE, ".ntfy")
SERVER = "https://ntfy.sh/"
IMPORTANT = ("エラー", "失敗", "約定しませんでした", "決済できませんでした", "読めない", "緊急停止")
NORMAL = ("開始", "約定", "決済")
_sent = {}


def topic():
    t = os.environ.get("NTFY_TOPIC", "").strip()
    if not t and os.path.exists(TOPIC_PATH):
        t = open(TOPIC_PATH, encoding="utf-8").read().strip()
    return t


def send(text, title="FXボット", important=False, now=None):
    """送れたらTrue。トピックがない・同じ内容を1時間以内に送った・通信の失敗はFalse"""
    t = topic()
    if not t:
        return False
    now = time.time() if now is None else now
    key = re.sub(r"^\d\d/\d\d \d\d:\d\d ", "", text)[:40]      # 先頭の日時は除く(毎分の同じエラーをまとめる)
    if now - _sent.get(key, -1e18) < 3600:
        return False
    _sent[key] = now
    body = json.dumps({"topic": t, "title": title, "message": text, "priority": 4 if important else 3}).encode("utf-8")
    req = urllib.request.Request(SERVER, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10).read()
        return True
    except Exception:  # noqa
        return False


def classify(text):
    """ボットの記録の1行を、重要 / 通常 / 送らない(None) に分ける"""
    if any(k in text for k in IMPORTANT):
        return "重要"
    if any(k in text for k in NORMAL) and "更新 " not in text:
        return "通常"
    return None


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "send":            # python notify.py send 文 [重要]
        send(sys.argv[2], important=(len(sys.argv) > 3 and sys.argv[3] == "重要"))
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        if not topic():
            sys.exit("トピックがありません(research/.ntfy)")
        ok = send("通知のテストです", important=False)
        print("送りました" if ok else "送れませんでした")
        sys.exit(0 if ok else 1)
    print(__doc__)
