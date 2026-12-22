#!/data/data/com.termux/files/usr/bin/bash
# 株・CFD(米国S500・3倍・高値から10%)の通知を、端末で毎日 日本時間8:00 に動かす。売買は手動。
#   bash ~/stock-research/long_bot.sh start    # 裏で動かす(止まったら通知して30秒後に再起動。スリープさせない)
#   bash ~/stock-research/long_bot.sh stop     # 止める
#   bash ~/stock-research/long_bot.sh status   # 動いているか + 今の状態
#   bash ~/stock-research/long_bot.sh log      # 直近の記録
#   bash ~/stock-research/long_bot.sh ensure   # 止まっていれば動かし直す(見張り役 watchdog.sh から使う)
D=$HOME/stock-research
PIDF=$D/data/long_bot.pid
LOG=$D/data/long_bot.log
running() {   # 記録した番号の処理が生きているか(止められて残骸(ゾンビ)になったものは止まっているとみなす)
  [ -f "$PIDF" ] || return 1
  p=$(cat "$PIDF"); kill -0 "$p" 2>/dev/null || return 1
  [ "$(awk '{print $3}' "/proc/$p/stat" 2>/dev/null)" != "Z" ]
}

case "${1:-status}" in
start)
  if running; then echo "既に動いています"; exit 0; fi
  cd "$D" || exit 1
  termux-wake-lock
  nohup bash -c '
    cd "'"$D"'"
    while true; do
      python notify_long.py loop >> "'"$LOG"'" 2>&1
      python -c "import notify_long as N; N.send(\"株・CFDの通知が止まりました(30秒後に再起動します)\", important=True)"
      sleep 30
    done' > /dev/null 2>&1 &
  echo $! > "$PIDF"
  sleep 2
  running && echo "動かしました(記録: $LOG)" || echo "始められませんでした"
  ;;
stop)
  if running; then kill "$(cat "$PIDF")"; fi
  pkill -f "python notify_long.py loop" 2>/dev/null
  rm -f "$PIDF"
  echo "止めました(FXのボットが動いている場合、スリープ防止はそのままにします)"
  ;;
ensure)
  # 見張り役から呼ぶ: 止まっている、または動いている印が10分以上古ければ、動かし直す
  HB=$D/data/long_bot.heartbeat
  age=999999
  [ -f "$HB" ] && age=$(( $(date +%s) - $(date -d "$(cat "$HB")" +%s 2>/dev/null || echo 0) ))
  if running && [ "$age" -lt 600 ]; then echo "OK"; exit 0; fi
  echo "動かし直します(動いている: $(running && echo はい || echo いいえ)、印から ${age}秒)"
  bash "$0" stop > /dev/null
  bash "$0" start
  ;;
status)
  running && echo "動いています" || echo "止まっています"
  cd "$D" && python notify_long.py status
  ;;
log)
  tail -n 40 "$LOG"
  ;;
*)
  echo "使い方: bash ~/stock-research/long_bot.sh start|stop|status|log"
  ;;
esac
