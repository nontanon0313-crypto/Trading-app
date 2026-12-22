#!/data/data/com.termux/files/usr/bin/bash
# 見張り役: 株・CFDの通知(long_bot)とニュースの記録(news_bot)が止まっていれば動かし直す。何度呼んでもよい。
# Androidハーネスなどのスケジューラーから15分ごとに呼ぶ(Termux の RUN_COMMAND で):
#   /data/data/com.termux/files/usr/bin/bash /data/data/com.termux/files/home/stock-research/watchdog.sh
# 結果は1行ずつ data/watchdog.log に残る。最後の行の終了コード: 0 = 両方動いている、1 = 動かし直せなかったものがある
D=$HOME/stock-research
LOG=$D/data/watchdog.log
mkdir -p "$D/data"
rc=0
for b in long_bot news_bot; do
  out=$(bash "$D/$b.sh" ensure 2>&1 | tr '\n' ' ')
  case "$out" in
    OK*) ;;
    *動かしました*) echo "$(date '+%F %T') $b: $out" >> "$LOG" ;;
    *) echo "$(date '+%F %T') $b: 動かせません: $out" >> "$LOG"; rc=1 ;;
  esac
done
echo "$(date '+%F %T') 確認 終了コード $rc" >> "$LOG"
tail -n 500 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit $rc
