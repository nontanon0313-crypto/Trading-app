# クラウド(Oracle Cloud)でボットを動かす

ボットはサーバーだけで動かす(端末では `bot.py run` を動かさない。同じ口座に2重に注文が出るため)。
サーバーのデータ(金利・VIX・指標日程)はサーバー上で取得する。端末の大きなデータ(candles.sqlite)は送らない。

## 1. サーバーを作る(最初の1回)
1. Termuxで鍵を作る: `pkg install -y openssh && ssh-keygen -t ed25519 -f ~/.ssh/oracle -N "" && cat ~/.ssh/oracle.pub`
2. Oracle Cloudの画面で「Compute → Instances → Create instance」
   - Image: Canonical Ubuntu 24.04
   - Shape: VM.Standard.E2.1.Micro(Always Free、1GB。setup.sh が2GBのスワップを作る)。
     Ampere A1(VM.Standard.A1.Flex、1 OCPU・6GB)が作れればそちらでもよい(同じ手順で動く)。
   - Networking: 既定のまま(パブリックIPを割り当てる)
   - Add SSH keys: 「Paste public keys」に、1で表示された1行を貼る
3. 作成後に表示される「Public IP address」を控える
4. Termuxで接続先を登録: `printf 'Host fx\n  HostName パブリックIP\n  User ubuntu\n  IdentityFile ~/.ssh/oracle\n' >> ~/.ssh/config`

注意: Always Free のアカウントでは、7日間 CPU(95パーセンタイル)・ネットワーク・メモリ(A1のみ)が全て20%未満の
インスタンスは「使われていない」とみなされ、止められることがある。ボットは負荷が軽いため当てはまりうる。
Pay As You Go への切り替えで避けられる(Always Free の範囲は切り替え後も無料。範囲外のものを作ると課金される)。
止められた場合は、毎日9時半の報告が届かなくなるので分かる。

## 2. 準備(setup.sh。何度実行してもよい)
- 1回目: `ssh fx "sudo apt-get update -q && sudo apt-get install -y -q git && git clone -q https://github.com/nontanon0313-crypto/Trading-app.git; bash Trading-app/research/server/setup.sh"`
- FREDのキーを送ってもう一度: `scp ~/fx-research/.fred_key fx:Trading-app/research/ && ssh fx bash Trading-app/research/server/setup.sh`
- 口座の審査が通ったら、OANDAの設定を送ってもう一度(ここでボットが動き始める):
  `scp ~/fx-research/.oanda.json fx:Trading-app/research/ && ssh fx bash Trading-app/research/server/setup.sh`

## 3. 通知(ntfy)
- スマホに ntfy アプリを入れ、トピックを購読する。トピック名: `ssh fx cat Trading-app/research/.ntfy`
  (トピック名を知っている人は誰でも通知を読めるので、他人に教えない)
- 試し: `ssh fx "cd Trading-app/research && ~/fxvenv/bin/python notify.py test"`
- 届くもの(notify.py): 重要=エラー・失敗・注文が約定しない・決済できない・設定を読めない・緊急停止 /
  通常=ボットの開始(再起動を含む)・約定・決済・毎日9時半の報告(時価評価額・保有・24時間の約定とエラーの件数)。
  同じ内容は1時間に1回まで。9時半の報告が届かなければ、ボットかサーバーが止まっている。

## 4. 日々の操作(Termuxから)
- 状況: `ssh fx "cd Trading-app/research && ~/fxvenv/bin/python bot.py status"`
- 記録: `ssh fx "sudo journalctl -u fx-bot -n 50 --no-pager"`
- 更新の反映(git pull → 確認 → 再起動。設定に誤りがあれば再起動しない): `ssh fx bash Trading-app/research/server/update.sh`
  strategies.json だけの変更は再起動しなくても1分以内に反映されるが、update.sh で確認してから反映する。
- 緊急停止(新規・決済とも止める): `ssh fx touch Trading-app/research/STOP` / 再開: `ssh fx rm Trading-app/research/STOP`
- ボット自体を止める: `ssh fx sudo systemctl stop fx-bot` / 動かす: `ssh fx sudo systemctl start fx-bot`
