#!/data/data/com.termux/files/usr/bin/bash
# 押し目買い・戻り売り(dip.py)を全て測り、Trading-app に記録する(裏で動かす)。
#   termux-wake-lock; nohup bash ~/fx-research/run_dip.sh [--old] > ~/fx-research/data/run_dip.log 2>&1 &
#   進み具合: tail -3 ~/fx-research/data/run_dip.log
#   --old: 1時間足と上乗せを 2003〜2011年 / 2012〜2020年 で測る(1時間足が揃ってから)
O=""; for x in "$@"; do [ "$x" = "--old" ] && O="--old"; done
S=$([ -n "$O" ] && echo _old || echo "")
D=$HOME/fx-research
L=$HOME/projects/Trading-app/research/logs
mkdir -p "$L"
cd "$D" || exit 1
if [ -n "$O" ]; then JOBS="h1 addon"; else JOBS="d1 h1 m5 addon"; fi
k=0; N=$(echo $JOBS | wc -w)
for j in $JOBS; do
  k=$((k + 1))
  echo "$(date +%H:%M) $k/$N $j を測っています"
  if [ "$j" = "addon" ]; then python dip.py addon $O > "$L/dip_addon$S.txt" 2>&1 || { echo "失敗"; tail -5 "$L/dip_addon$S.txt"; }
  else python dip.py run --tf $j $O > "$L/dip_$j$S.txt" 2>&1 || { echo "失敗"; tail -5 "$L/dip_$j$S.txt"; }; fi
done
cp results/dip_*$S.csv "$HOME/projects/Trading-app/research/" 2>/dev/null
cd "$HOME/projects/Trading-app" && git pull -q origin main && git add research && git commit -qm "押し目買い・戻り売りの結果$S" && git push -q
python "$D/notify.py" send "押し目買い・戻り売りの結果ができました$S" 2>/dev/null
echo "$(date +%H:%M) 完了"
