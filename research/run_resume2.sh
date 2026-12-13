#!/data/data/com.termux/files/usr/bin/bash
# 2003〜2020年の1時間足を先に取り、古い期間の確認を済ませてから、1分足(GBPUSDの残り)の取得に戻る(2026-12-12)。
#   termux-wake-lock; nohup bash ~/fx-research/run_resume2.sh > ~/fx-research/data/run_resume2.log 2>&1 &
#   進み具合: tail -3 ~/fx-research/data/run_resume2.log
# 順番: 2003〜2020年の1時間足(為替6組だけ。銀・金は2003年ごろの価格が想定の範囲外で止まるため除く。続きから) → candle_check.py → 記録 →
#       古い期間の確認(手法Aの決済148通り・損切りと利確96通りとランダムとの比較、リスクとリターン、
#       移動平均線から離れたら伸び続けるか、押し目買い・戻り売り) → 記録 →
#       1分足の取得(2021〜2025年、続きから) → 5分足の検証(trades.py --base m1) → 記録
D=$HOME/fx-research
REPO=$HOME/projects/Trading-app
L=$REPO/research/logs
note() { echo "$(date +%m/%d_%H:%M) $1"; python "$D/notify.py" send "$1" 2>/dev/null; }
commit() { cd "$REPO" && git pull -q origin main && git add -A research && git commit -qm "$1" && git push -q; cd "$D"; }
cd "$D" || exit 1
note "2003〜2020年の1時間足を取得します"
for i in 1 2 3 4 5; do python fetch_hourly.py run --start 2003-01-01 --end 2020-12-31 --symbols USDJPY,EURJPY,GBPJPY,AUDJPY,EURUSD,GBPUSD && break; sleep 600; done > fetch_hourly_old.txt 2>&1 || { note "1時間足の取得に失敗しました"; exit 1; }
python candle_check.py run > "$L/candle_check.txt" 2>&1
cp fetch_hourly_old.txt "$L/"
commit "2003〜2020年の1時間足の取得と、日足のローソク足の確認"
note "2003〜2020年の1時間足が揃いました。古い期間の確認を始めます"
python hold.py run --set 2 --old > "$L/hold_set2_old.txt" 2>&1
python hold.py random --set 2 --old > "$L/hold_set2_random_old.txt" 2>&1
python hold.py run --set 3 --old > "$L/hold_set3_old.txt" 2>&1
python hold.py random --set 3 --old > "$L/hold_set3_random_old.txt" 2>&1
python risk.py run --old > "$L/risk_old.txt" 2>&1
python ma_trend.py run --old > "$L/ma_trend_old.txt" 2>&1
cp results/ma_trend_old.csv "$REPO/research/" 2>/dev/null
bash run_dip.sh --old
commit "2003〜2020年での確認(手法Aの決済・損切りと利確・リスク・伸び続けるか)"
note "2003〜2020年での確認が終わりました。1分足の取得に戻ります"
for i in 1 2 3 4 5; do python fetch_dukascopy.py run --start 2021-01-01 --end 2025-12-31 --symbols USDJPY,EURJPY,GBPJPY,AUDJPY,EURUSD,GBPUSD --workers 2 && break; sleep 600; done >> fetch_m1.txt 2>&1 || { note "1分足の取得に失敗しました"; exit 1; }
note "1分足の取得が終わりました。5分足の検証を始めます"
python trades.py run --base m1 > trades_m1.txt 2>&1 || { note "5分足の検証に失敗しました"; tail -5 trades_m1.txt; exit 1; }
cp trades_m1.txt fetch_m1.txt "$L/"
f=results/trades_m1.csv.gz; [ -f $f ] && [ $(stat -c%s $f) -lt 45000000 ] && cp $f "$L/"
commit "全手法の売買ごとの検証結果(5分足)"
note "1分足の取得と5分足の検証が終わりました"
