#!/data/data/com.termux/files/usr/bin/bash
# 2003〜2020年の1時間足が揃うのを待ってから、ラインの検証(lines.py)を行い、Trading-app に記録する。
#   termux-wake-lock; nohup bash ~/fx-research/run_lines.sh > ~/fx-research/data/run_lines.log 2>&1 &
D=$HOME/fx-research
REPO=$HOME/projects/Trading-app
cd "$D" || exit 1
echo "$(date +%m/%d_%H:%M) 1時間足が揃うのを待っています"
while true; do
  n=$(python -c "
import sqlite3; c=sqlite3.connect('data/candles.sqlite', timeout=120)
print(c.execute(\"SELECT count(*) FROM h1_months WHERE ym<'2021' AND symbol IN ('USDJPY','EURJPY','GBPJPY','AUDJPY','EURUSD','GBPUSD')\").fetchone()[0])
" 2>/dev/null)
  [ "$n" = "1296" ] && break
  sleep 600
done
echo "$(date +%m/%d_%H:%M) 揃いました。ラインの検証を始めます"
python lines.py run > "$REPO/research/logs/lines.txt" 2>&1
cd "$REPO" && git pull -q origin main && git add research/logs && git commit -qm "ラインの検証の結果" && git push -q
python "$D/notify.py" send "ラインの検証が終わりました"
echo "$(date +%m/%d_%H:%M) 完了"
