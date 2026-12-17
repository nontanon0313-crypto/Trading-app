#!/data/data/com.termux/files/usr/bin/bash
# 模擬の証券会社(sim_broker.py)とボット(bot.py、接続先は模擬の証券会社)を起動する。どちらかが止まったら起動し直す。
#   termux-wake-lock; nohup bash ~/fx-research/run_sim.sh > ~/fx-research/data/run_sim.log 2>&1 &
D=$HOME/fx-research
cd "$D" || exit 1
while true; do
  if ! pgrep -f "sim_broker.py serve" > /dev/null; then
    echo "$(date +%m/%d_%H:%M) 模擬の証券会社を起動"
    nohup python sim_broker.py serve >> data/sim_broker.log 2>&1 &
    for i in $(seq 1 60); do                # 待ち受けが始まるまで(最長10分)
      python -c 'import socket,sys;s=socket.socket();s.settimeout(2);sys.exit(0 if s.connect_ex(("127.0.0.1",8765))==0 else 1)' && break
      sleep 10
    done
  fi
  if ! pgrep -f "bot.py --conf .sim.json run" > /dev/null; then
    echo "$(date +%m/%d_%H:%M) ボットを起動"
    nohup python bot.py --conf .sim.json run >> data/bot_sim.log 2>&1 &
  fi
  sleep 300
done
