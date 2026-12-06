# トレンドフォローとキャリーの検証を、取得から結果のgitへの記録まで、まとめて行う
cd ~/fx-research
{
  python fetch_rates.py run && python carry_trend.py run
} > carry_trend.txt 2>&1
cd ~/projects/Trading-app && git pull origin main && mkdir -p research/logs && cp ~/fx-research/carry_trend.txt research/logs/ && { cp ~/fx-research/results/carry_trend_daily.csv research/logs/ 2>/dev/null; true; } && git add -A && git commit -m "トレンドフォローとキャリーの検証結果" && git push origin main
