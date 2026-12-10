#!/data/data/com.termux/files/usr/bin/bash
# チャートパターン21種の結果を作り、Trading-app に記録する(時間がかかるので裏で動かす)。
#   termux-wake-lock; nohup bash ~/fx-research/run_chart.sh > ~/fx-research/data/run_chart.log 2>&1 &
#   進み具合: tail -3 ~/fx-research/data/run_chart.log
#   引数 --old で 2003〜2020年
O=${1:-}
S=$([ "$O" = "--old" ] && echo _old || echo "")
D=$HOME/fx-research
L=$HOME/projects/Trading-app/research/logs
cd "$D" || exit 1
echo "$(date +%H:%M) 1/3 パターンの売買を測っています"
python trades.py run --base h1 --sides --family チャートパターン $O > "$L/trades_h1_sides_chart$S.txt" 2>&1 || { echo 失敗; tail -5 "$L/trades_h1_sides_chart$S.txt"; exit 1; }
echo "$(date +%H:%M) 2/3 ランダムな位置と比べています(2〜4時間)"
python trades_random.py chart $O > "$L/trades_random_chart$S.txt" 2>&1 || { echo 失敗; tail -5 "$L/trades_random_chart$S.txt"; exit 1; }
echo "$(date +%H:%M) 3/3 表を作っています"
python chart_report.py $O > "$L/chart_report$S.txt" 2>&1 || { echo 失敗; tail -5 "$L/chart_report$S.txt"; exit 1; }
B=$([ "$O" = "--old" ] && echo CHART_PATTERNS_OLD || echo CHART_PATTERNS)
cp "$B.md" "${B}_ALL.md" "results/trades_random_chart$S.csv" "$HOME/projects/Trading-app/research/"
cd "$HOME/projects/Trading-app" && git pull -q origin main && git add research && git commit -qm "チャートパターン21種ごとの結果$S" && git push -q
python "$D/notify.py" send "チャートパターンの結果ができました" 2>/dev/null
echo "$(date +%H:%M) 完了"
cat "$L/chart_report$S.txt"
