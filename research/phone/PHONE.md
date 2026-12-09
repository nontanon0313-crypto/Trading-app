# 端末(Termux)でボットを動かす

クラウド(Oracle Cloud)の申込みができなかったため、ボットは端末で動かす(server/ の手順は将来クラウドへ移すとき用)。
ボットは ~/fx-research で動く。注文は銘柄ごとに1日1回、朝9時ごろだけ。毎朝8時10分にデータを更新する。
端末とクラウドの両方で動かさない(同じ口座に2重に注文が出るため)。

## 最初に1回
1. 設定アプリ → アプリ → Termux → バッテリー を「制限なし」(電池の最適化の対象から外す)
2. 通知: スマホに ntfy アプリを入れ、`cat ~/fx-research/.ntfy` のトピックを購読する。
   試し: `cd ~/fx-research && python notify.py test`
3. (任意)端末の再起動後に自動で始める: Termux:Boot アプリを入れて1回開き、`bash ~/fx-research/phone_bot.sh boot`

## 口座の審査が通ったら
- `~/fx-research/.oanda.json` を用意してから `bash ~/fx-research/phone_bot.sh start`

## 日々の操作
- 動いているか・保有: `bash ~/fx-research/phone_bot.sh status`
- 記録: `bash ~/fx-research/phone_bot.sh log`
- 止める: `bash ~/fx-research/phone_bot.sh stop`
- 緊急停止(動いたまま新規・決済を止める): `touch ~/fx-research/STOP` / 再開: `rm ~/fx-research/STOP`
- strategies.json の変更は、止めなくても1分以内に反映される。プログラムの変更は stop → start。

## 止まったときに分かること
- ボットが止まると「ボットが止まりました」の通知が来て、30秒後に自動で再起動する。
- 毎日9時半の報告が届かなければ、Termux ごと止まっている(電池の最適化・端末の再起動など)。
- データの取得(研究用)と同じデータファイルを使うため、書き込みが重なったときは最大2分待つ。
