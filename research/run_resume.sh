#!/data/data/com.termux/files/usr/bin/bash
# ターミナルが落ちて止まった、データ取得の流れを続きから再開する(run_trades.sh の後半と、その後の2003〜2020年の1時間足)。
#   termux-wake-lock; nohup bash ~/fx-research/run_resume.sh > ~/fx-research/data/run_resume.log 2>&1 &
#   進み具合: tail -3 ~/fx-research/data/run_resume.log
# 順番: run_chart.sh の終了を待つ(同じデータを読み書きし、メモリも使うため) → 1分足の取得(2021〜2025年、続きから) →
#       5分足の検証(trades.py --base m1) → 記録 → 2003〜2020年の1時間足の取得(続きから) → candle_check.py → 記録
D=$HOME/fx-research
REPO=$HOME/projects/Trading-app
note() { echo "$(date +%m/%d_%H:%M) $1"; python "$D/notify.py" send "$1" 2>/dev/null; }
commit() { cd "$REPO" && git pull -q origin main && git add -A research && git commit -qm "$1" && git push -q; cd "$D"; }
cd "$D" || exit 1
while pgrep -f run_chart.sh >/dev/null; do sleep 60; done
note "データ取得を再開します(1分足 2021〜2025年)"
for i in 1 2 3 4 5; do python fetch_dukascopy.py run --start 2021-01-01 --end 2025-12-31 --symbols USDJPY,EURJPY,GBPJPY,AUDJPY,EURUSD,GBPUSD --workers 2 && break; sleep 600; done >> fetch_m1.txt 2>&1 || { note "1分足の取得に失敗しました"; exit 1; }
note "1分足の取得が終わりました。5分足の検証を始めます"
python trades.py run --base m1 > trades_m1.txt 2>&1 || { note "5分足の検証に失敗しました"; tail -5 trades_m1.txt; exit 1; }
cp trades_m1.txt fetch_m1.txt "$REPO/research/logs/"
f=results/trades_m1.csv.gz; [ -f $f ] && [ $(stat -c%s $f) -lt 45000000 ] && cp $f "$REPO/research/logs/"
commit "全手法の売買ごとの検証結果(5分足)"
note "5分足の検証が終わりました。2003〜2020年の1時間足を取得します"
for i in 1 2 3 4 5; do python fetch_hourly.py run --start 2003-01-01 --end 2020-12-31 && break; sleep 600; done > fetch_hourly_old.txt 2>&1 || { note "1時間足の取得に失敗しました"; exit 1; }
python candle_check.py run > "$REPO/research/logs/candle_check.txt" 2>&1
cp fetch_hourly_old.txt "$REPO/research/logs/"
commit "2003〜2020年の1時間足の取得と、日足のローソク足の確認"
note "2003〜2020年の1時間足が揃いました"
