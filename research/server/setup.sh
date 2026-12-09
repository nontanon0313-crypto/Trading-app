#!/bin/bash
# サーバー(Ubuntu 24.04)の準備。何度実行しても同じ状態になる。
#   1回目: 必要なものを入れ、リポジトリを取得し、通知のトピックを作る
#   .fred_key を置いた後: 金利・VIXなどを取得する
#   .oanda.json も置いた後: 動作確認をして、ボットを常に動かす(止まっても30秒後に自動で再起動、サーバーの再起動後も自動で開始)
set -eu
REPO=https://github.com/nontanon0313-crypto/Trading-app.git
DIR=$HOME/Trading-app
R=$DIR/research
PY=$HOME/fxvenv/bin/python

echo "== 必要なものを入れます"
sudo apt-get update -q >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q git python3-venv sqlite3 >/dev/null

mem=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
if [ "$mem" -lt 2000 ] && ! swapon --show | grep -q .; then
  echo "== メモリが${mem}MBのため、2GBのスワップを作ります"
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "== リポジトリ"
[ -d "$DIR/.git" ] || git clone -q "$REPO" "$DIR"
git -C "$DIR" pull -q
[ -x "$PY" ] || python3 -m venv "$HOME/fxvenv"
"$HOME/fxvenv/bin/pip" install -q --upgrade pip numpy
mkdir -p "$R/data"
[ -f "$R/.ntfy" ] || echo "fx-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')" > "$R/.ntfy"

echo "== ボットの常時実行の設定"
sudo tee /etc/systemd/system/fx-bot.service >/dev/null <<UNIT
[Unit]
Description=FX bot
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$R
Environment=PATH=$HOME/fxvenv/bin:/usr/local/bin:/usr/bin:/bin
Environment=PYTHONUNBUFFERED=1
ExecStart=$PY bot.py run
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload

cd "$R"
if [ ! -f .fred_key ]; then
  echo "== まだ .fred_key がありません。端末から送ってから、もう一度このスクリプトを実行してください"
  exit 0
fi
if [ ! -f data/.initial_done ]; then
  echo "== 金利・VIX・長期金利を取得します(初回のみ、数分)"
  "$PY" fetch_macro.py run >/dev/null && "$PY" fetch_rates.py run >/dev/null && "$PY" fetch_longterm.py run >/dev/null
  touch data/.initial_done
fi
"$PY" daily_pf.py fetch | tail -4
"$PY" oanda.py events >/dev/null || echo "指標日程の取得に失敗しました(ボットが毎朝やり直します)"
if [ ! -f .oanda.json ]; then
  echo "== まだ .oanda.json がありません(口座の審査が通ったら送ってください)。ボットはまだ動かしません"
  exit 0
fi
"$PY" bot.py check
sudo systemctl enable --now fx-bot >/dev/null 2>&1
sudo systemctl restart fx-bot
sleep 5
systemctl is-active fx-bot >/dev/null && echo "== ボットを動かしました" || { echo "== ボットが動いていません"; sudo journalctl -u fx-bot -n 20 --no-pager; exit 1; }
