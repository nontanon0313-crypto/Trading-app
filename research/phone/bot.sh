#!/data/data/com.termux/files/usr/bin/bash
# (リポジトリでは research/phone/bot.sh。端末では ~/fx-research/phone_bot.sh に置く)
# 端末(Termux)でボットを動かす。ボットは ~/fx-research で動く(データ・.oanda.json・.fred_key はそこにある)。
#   bash ~/fx-research/phone_bot.sh start    # 裏で動かす。止まったら通知して30秒後に自動で再起動。スリープさせない(termux-wake-lock)
#   bash ~/fx-research/phone_bot.sh stop     # 止める
#   bash ~/fx-research/phone_bot.sh status   # 動いているか + bot.py status
#   bash ~/fx-research/phone_bot.sh log      # 直近の記録
#   bash ~/fx-research/phone_bot.sh boot     # 端末の再起動後に自動で始める設定(Termux:Boot アプリが必要)
D=$HOME/fx-research
PIDF=$D/data/bot_runner.pid
LOG=$D/data/bot.log
running() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; }

case "${1:-status}" in
start)
  if running; then echo "既に動いています"; exit 0; fi
  [ -f "$D/.oanda.json" ] || { echo ".oanda.json がありません(口座の審査後に設定)"; exit 1; }
  cd "$D" || exit 1
  python bot.py check >/dev/null 2>&1 || { python bot.py check; echo "strategies.json に誤りがあるため始めません"; exit 1; }
  termux-wake-lock
  nohup bash -c '
    cd "'"$D"'"
    while true; do
      python bot.py run >> "'"$LOG"'" 2>&1
      python notify.py send "ボットが止まりました(30秒後に再起動します)" 重要
      sleep 30
    done' > /dev/null 2>&1 &
  echo $! > "$PIDF"
  sleep 3
  running && echo "動かしました(記録: $LOG)" || echo "始められませんでした"
  ;;
stop)
  if running; then kill "$(cat "$PIDF")"; fi
  pkill -f "python bot.py run" 2>/dev/null
  rm -f "$PIDF"
  termux-wake-unlock
  echo "止めました"
  ;;
status)
  running && echo "動いています" || echo "止まっています"
  cd "$D" && python bot.py status | head -30
  ;;
log)
  tail -n 40 "$LOG"
  ;;
boot)
  mkdir -p "$HOME/.termux/boot"
  printf '#!/data/data/com.termux/files/usr/bin/bash\nbash %s start\n' "$D/phone_bot.sh" > "$HOME/.termux/boot/fx-bot.sh"
  chmod +x "$HOME/.termux/boot/fx-bot.sh"
  echo "設定しました(Termux:Boot アプリを入れて、1回開いておく必要があります)"
  ;;
*)
  echo "使い方: bash ~/fx-research/phone_bot.sh start|stop|status|log|boot"
  ;;
esac
