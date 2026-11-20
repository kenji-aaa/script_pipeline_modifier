マニュアル（studio_web/manual）の画像を撮り直すスクリプト

1. 開発用サーバーを起動する（ポート 8786・トークン devpreview）
   STUDIO_PORT=8786 STUDIO_TOKEN=devpreview で python studio.py --no-open
2. 順に実行する（Playwright と Edge が必要）
   python shots_subtitle.py       … 字幕調整の画像（01〜12・08c）
   python shots_studio.py         … 全体の画像（g00〜g10・g08b）
   python shots_studio_extra.py   … g05・g06b・g07 を印付きで撮り直す（shots_studio.py の後に）
   python shots_voice.py          … g04b（音声エンジンを VOICEVOX にしたところ。VOICEVOX が入っていること）
   python shots_images.py         … g05c（スライドの画像を差し替える画面）
   python shots_faithful.py       … g03b（台本作成の忠実モード）
   python shots_style.py         … 08・08c（見た目の欄だけ。素材がそろっていない動画フォルダでも撮れる）
   python shots_row.py           … 04・05・06（調整画面の全体・再生中・一覧で選んだ行だけ。素材がそろっていない動画フォルダでも撮れる）
   python shots_volume.py <動画フォルダ>  … 09_bgm（字幕調整の音・BGM。新しい版で書き出した動画のあるフォルダを指定。shots_subtitle.py の後に）

・画面はメンバーの表示（料金を出さない）で撮る。設定ファイル・メンバー登録は変えない
・保存・書き出し・費用のかかるボタンは押さない（確認の窓はすべて「いいえ」）
・テスト用の動画フォルダ（PROJ）は各スクリプトの先頭で指定
・フォルダ一覧にはデモ用の動画フォルダだけを出す（MARK_JS で隠す）。字幕調整の画面では保存・作業の呼び出しを止めて撮る
