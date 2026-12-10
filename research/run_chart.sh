#!/data/data/com.termux/files/usr/bin/bash
# チャートパターン21種の結果を作り、Trading-app に記録する(時間がかかるので裏で動かす)。
#   termux-wake-lock; nohup bash ~/fx-research/run_chart.sh [--old] [--fine] > ~/fx-research/data/run_chart.log 2>&1 &
#   進み具合: tail -3 ~/fx-research/data/run_chart.log
#   --old: 2003〜2020年 / --fine: 節目23.6%のパターン(メモリを抑えるため、38.2%とは別に測る。表には両方が入る)
O=""; F=""
for x in "$@"; do [ "$x" = "--old" ] && O="--old"; [ "$x" = "--fine" ] && F="--fine"; done
S=$([ -n "$O" ] && echo _old || echo "")
FS=$([ -n "$F" ] && echo _fine || echo "")
D=$HOME/fx-research
L=$HOME/projects/Trading-app/research/logs
cd "$D" || exit 1
echo "$(date +%H:%M) 1/3 パターンの売買を測っています"
python trades.py run --base h1 --sides --family チャートパターン $F $O > "$L/trades_h1_sides_chart$FS$S.txt" 2>&1 || { echo 失敗; tail -5 "$L/trades_h1_sides_chart$FS$S.txt"; exit 1; }
echo "$(date +%H:%M) 2/3 ランダムな位置と比べています(1〜3時間)"
python trades_random.py chart $F $O > "$L/trades_random_chart$FS$S.txt" 2>&1 || { echo 失敗; tail -5 "$L/trades_random_chart$FS$S.txt"; exit 1; }
echo "$(date +%H:%M) 3/3 表を作っています"
python chart_report.py $O > "$L/chart_report$S.txt" 2>&1 || { echo 失敗; tail -5 "$L/chart_report$S.txt"; exit 1; }
B=$([ -n "$O" ] && echo CHART_PATTERNS_OLD || echo CHART_PATTERNS)
cp "$B.md" "${B}_ALL.md" results/trades_random_chart*$S.csv "$HOME/projects/Trading-app/research/" 2>/dev/null
cd "$HOME/projects/Trading-app" && git pull -q origin main && git add research && git commit -qm "チャートパターン21種ごとの結果$FS$S" && git push -q
python "$D/notify.py" send "チャートパターンの結果ができました$FS$S" 2>/dev/null
echo "$(date +%H:%M) 完了"
cat "$L/chart_report$S.txt"
