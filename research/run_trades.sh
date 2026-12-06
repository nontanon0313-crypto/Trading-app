# 全手法の売買ごとの検証を、金利の取得から結果のgitへの記録まで、まとめて行う
cd ~/fx-research
{
  python fetch_rates.py run && python trades.py run --base h1 && python trades.py run --base m1
} > trades.txt 2>&1
cd ~/projects/Trading-app && git pull origin main && mkdir -p research/logs && cp ~/fx-research/trades.txt research/logs/ && { cp ~/fx-research/results/trades_h1.csv.gz ~/fx-research/results/trades_m1.csv.gz research/logs/ 2>/dev/null; true; } && git add -A && git commit -m "全手法の売買ごとの検証結果" && git push origin main
