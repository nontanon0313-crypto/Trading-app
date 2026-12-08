# クラウド(Oracle Cloud Always Free)で自動売買を動かす手順

スマホの通信・電池・スリープに左右されずに、`bot.py`を24時間動かすための手順。スマホ(Termux)は、接続と確認に使う。

## 1. サーバーを作る(Oracleのコンソール)
- イメージ: Ubuntu(Always Free対象)。シェイプ: VM.Standard.E2.1.Micro(Always Free対象)。
- SSHキー: Termuxで `pkg install openssh && ssh-keygen -t ed25519`(質問はEnterのみ)を実行し、
  `cat ~/.ssh/id_ed25519.pub` の内容を「公開キーの貼付け」に入れる。
- 作成後、「パブリックIPアドレス」を控える。

## 2. Termuxから接続して準備する
```
ssh ubuntu@パブリックIP
sudo apt update && sudo apt install -y python3 python3-numpy git sqlite3
git clone https://github.com/nontanon0313-crypto/Trading-app.git
exit
```
(リポジトリが非公開の場合は、cloneのときにGitHubのユーザー名とアクセストークンを入力する)

## 3. 接続設定をTermuxからサーバーへ送る(gitには入れない)
```
scp ~/fx-research/.oanda.json ~/fx-research/.fred_key ubuntu@パブリックIP:Trading-app/research/
```

## 4. サーバーで初期化・確認する
```
ssh ubuntu@パブリックIP
cd Trading-app/research
python3 bot.py selftest && python3 oanda.py selftest
python3 fetch_macro.py run && python3 fetch_rates.py run && python3 oanda.py events
python3 oanda.py check && python3 bot.py check
```

## 5. 常に動かす(止まっても自動で再起動する)
```
sudo cp bot.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now bot
```
- 状態: `sudo systemctl status bot` / 記録: `journalctl -u bot -n 50` / 成績: `python3 bot.py status`
- 緊急停止: `touch STOP`(解除は `rm STOP`)。完全に止める: `sudo systemctl stop bot`

## 6. 手法・プログラムの更新
- 手法(strategies.json)だけの更新: `git pull` のみ。bot.pyは1分ごとに読み直すので、再起動は不要。
- プログラムの更新: `git pull && sudo systemctl restart bot`
