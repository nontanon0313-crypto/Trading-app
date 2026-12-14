#!/data/data/com.termux/files/usr/bin/bash
# ラインを抜けたら入る売買の損益(breaks.py)を測り、Trading-app に記録する。
#   termux-wake-lock; nohup bash ~/fx-research/run_breaks.sh > ~/fx-research/data/run_breaks.log 2>&1 &
D=$HOME/fx-research
REPO=$HOME/projects/Trading-app
cd "$D" || exit 1
echo "$(date +%m/%d_%H:%M) 始めます"
python breaks.py run --out "$REPO/research/logs/breaks.csv" > "$REPO/research/logs/breaks.txt" 2>&1
cd "$REPO" && git pull -q origin main && git add research/logs && git commit -qm "ラインを抜けたら入る売買の結果" && git push -q
python "$D/notify.py" send "ラインを抜けたら入る売買の検証が終わりました"
echo "$(date +%m/%d_%H:%M) 完了"
