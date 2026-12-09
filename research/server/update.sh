#!/bin/bash
# 更新の反映: git pull → 設定の確認 → ボットの再起動。設定に誤りがあれば再起動しない(前のまま動き続ける)
set -eu
R=$HOME/Trading-app/research
git -C "$HOME/Trading-app" pull -q
cd "$R"
"$HOME/fxvenv/bin/python" bot.py check
sudo systemctl restart fx-bot
sleep 5
systemctl is-active fx-bot >/dev/null && echo "再起動しました" || { echo "ボットが動いていません"; sudo journalctl -u fx-bot -n 20 --no-pager; exit 1; }
