#!/data/data/com.termux/files/usr/bin/bash
# 模擬の証券会社(sim_broker.py)とボット(bot.py、接続先は模擬の証券会社)を起動する。どちらかが止まったら起動し直す。
#   termux-wake-lock; nohup bash ~/fx-research/run_sim.sh > ~/fx-research/data/run_sim.log 2>&1 &
D=$HOME/fx-research
cd "$D" || exit 1
while true; do
  if ! pgrep -f "sim_broker.py serve" > /dev/null; then
    echo "$(date +%m/%d_%H:%M) 模擬の証券会社を起動"
    nohup python sim_broker.py serve >> data/sim_broker.log 2>&1 &
    for i in $(seq 1 120); do
      grep -q "待ち受け開始" data/sim_broker.log && break
      sleep 10
    done
  fi
  if ! pgrep -f "bot.py run --conf .sim.json" > /dev/null; then
    echo "$(date +%m/%d_%H:%M) ボットを起動"
    nohup python bot.py run --conf .sim.json >> data/bot_sim.log 2>&1 &
  fi
  sleep 300
done
