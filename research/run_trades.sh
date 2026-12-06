# 全手法の売買ごとの検証を、1回でまとめて行う(1時間足のデータ → 結果を記録 → 1分足の取得 → 5分足 → 結果を記録)
cd ~/fx-research
python trades.py run --base h1 > trades_h1.txt 2>&1
cd ~/projects/Trading-app && git pull origin main && cp ~/fx-research/trades_h1.txt research/logs/ && { cp ~/fx-research/results/trades_h1.csv.gz research/logs/ 2>/dev/null; true; } && git add -A && git commit -m "全手法の売買ごとの検証結果(1時間足・4時間足・日足)" && git push origin main
cd ~/fx-research
for i in 1 2 3 4 5; do python fetch_dukascopy.py run --start 2021-01-01 --end 2025-12-31 --symbols USDJPY,EURJPY,GBPJPY,AUDJPY,EURUSD,GBPUSD --workers 2 && break; sleep 600; done > fetch_m1.txt 2>&1
python trades.py run --base m1 > trades_m1.txt 2>&1
cd ~/projects/Trading-app && git pull origin main && cp ~/fx-research/trades_m1.txt ~/fx-research/fetch_m1.txt research/logs/ && { cp ~/fx-research/results/trades_m1.csv.gz research/logs/ 2>/dev/null; true; } && git add -A && git commit -m "全手法の売買ごとの検証結果(5分足)" && git push origin main
