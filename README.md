# ディスクシアター (steamframe-disc-stream)

**日本語** | [English](README.en.md)

![PC に入れた DVD や Blu-ray の映像を、家の LAN で Steam Frame に送り、大画面で見るイメージ図](docs/overview.svg)

Windows PC の光学ドライブに入れた **DVD / Blu-ray を、Steam Frame の中で見る**ためのアプリです。
最初の準備が済めば、PC に触らず Frame だけで操作できます。

- ディスクの本編を直接開くので、最初の警告やロゴ、メニューは出ません。
- 細い半透明の操作パネルが、3 秒で自動的に消えます。
- **集中モード**: 画面の外を暗くしたり、オーロラや夜山の景色にしたりできます。
- コントローラーのスティックで 10 秒送り・戻し。コントローラーを置くと、コントローラーとビームが消えます。
- 続きの再生位置と、音声・字幕・画質などの選択を覚えます。

## 仕組み

```
[ディスク] → Windows PC                                → 家の LAN → Steam Frame
             VLC が読んで H.264 / AAC に変換                         専用アプリ (GTK3 + mpv)
             Node.js (server.js) が 8787 番で配信                    Steam ライブラリーから起動
```

| 場所 | 役割 |
|---|---|
| `server.js` `dvd.js` | Windows 側のサーバー。npm パッケージは不要 |
| `frame/` | Steam Frame 側の専用アプリ |
| `public/` | ブラウザーで見るときの画面 (予備) |

## 必要なもの

**Windows PC**
- Windows 10 / 11 と、DVD または Blu-ray ドライブ
- [VLC media player](https://www.videolan.org/vlc/) (3.0.11 で確認)
- [Node.js](https://nodejs.org/) 18 以上 (24 で確認)

**Steam Frame**
- SteamOS (0.5.12 で確認)
- PC と同じ LAN につながっていること

---

## 準備 1: Windows 側

1. このリポジトリーを好きなフォルダーに置きます。

   ```
   git clone https://github.com/ondorela/steamframe-disc-stream.git
   cd steamframe-disc-stream
   ```

2. `config.example.json` を `config.json` という名前でコピーします。

   ```
   copy config.example.json config.json
   ```

3. `config.json` をメモ帳などで開き、`allow` を **Steam Frame の IP アドレス**に書き換えます。
   IP アドレスは Frame のネットワーク設定で確認できます。

   | 項目 | 意味 |
   |---|---|
   | `port` | 配信に使う番号。普通は 8787 のまま |
   | `allow` | 接続を許可する端末の IP アドレス。`["192.168.1.20", "192.168.1.21"]` のように複数書けます |
   | `vlc` | `vlc.exe` の場所。区切りは `/` で書きます |

4. 動くか試します。「disc-stream 起動中」と出れば成功です。`Ctrl + C` で止まります。

   ```
   node server.js
   ```

5. `install-autostart.bat` をダブルクリックします。次のログオンから、画面なしで自動的に起動します。
   すぐ動かすときは `autostart.vbs` をダブルクリックします。

6. Frame から PC につながらないときだけ、`allow-firewall.bat` を実行します (管理者の確認が出ます)。
   `config.json` の `allow` に書いた端末にだけ、ポートを開きます。

> PC の IP アドレスは、PowerShell で `ipconfig` を実行すると「IPv4 アドレス」に出ます。準備 2 で使います。
> IP アドレスが変わるとつながらなくなるので、ルーターの設定で PC と Frame を固定しておくと安心です。

## 準備 2: Steam Frame 側

Frame をデスクトップモードにして、端末 (Konsole) で実行します。SSH でもできます。

1. 同じリポジトリーを置いて、`frame` フォルダーに入ります。

   ```
   git clone https://github.com/ondorela/steamframe-disc-stream.git
   cd steamframe-disc-stream/frame
   ```

   PC の `frame` フォルダーを `scp -r` などでコピーしても構いません。

2. PC の IP アドレスを `servers.txt` に書きます (数字は自分の PC のものに)。

   ```
   echo 192.168.1.10 > servers.txt
   ```

   PC が何台もあるときは、1 行に 1 台ずつ書くと、全部のディスクが 1 つの一覧に並びます。後ろに名前も付けられます (例: `192.168.1.11 書斎`)。
   準備 1 は、ディスクを入れる PC すべてで行います。電源の切れている PC は飛ばします。

3. 再生に使う mpv を用意します。SteamOS の公式パッケージを `vendor/` に展開するだけで、システムには入れません。

   ```
   bash fetch-mpv.sh
   ```

4. 集中モードの背景を作ります。SteamVR に付属の画像から作り、`rooms/` に置きます。

   ```
   bash make-rooms.sh
   ```

5. Steam ライブラリーに登録します。**Steam が動いている状態で**実行してください。

   ```
   bash install-vr-menu.sh
   ```

   `steamos` 以外のユーザーのフォルダーに置いたときは `sudo bash install-vr-menu.sh` にします。
   「DISC_THEATER_READY」と出れば完了です。

これで Steam ライブラリーの「非 Steam」に「**ディスクシアター**」が出ます。

### 任意: コントローラーの自動オフ

「置いたら消える」機能は、SteamVR のダッシュボードのデバッグ口 (Frame の中からだけ使える 8089 番) を使います。
[controller.py](frame/controller.py) がここから、SteamVR の電源メニューと同じ「コントローラーの電源を切る」を呼びます。
有効になっていなければ、この機能だけが働きません。有効にするには、`steamos` ユーザーで次を実行し、SteamVR を再起動します。

```
export LD_LIBRARY_PATH=/opt/steamvr/bin/linuxarm64
/opt/steamvr/bin/linuxarm64/vrcmd --set-settings-bool VRWebHelper.DebuggerEnabled 1
/opt/steamvr/bin/linuxarm64/vrcmd --set-settings-int VRWebHelper.DebuggerPort 8089
```

有効にすると、Frame の中で動くほかのプログラムからもこの口を使えます。気になる場合は設定しないでください。
元に戻すときは `DebuggerEnabled` の `1` を `0` にして実行します (`true` / `false` では正しく設定されません)。

---

## 使い方

1. PC にディスクを入れます。
2. Frame の Steam ライブラリーから「ディスクシアター」を起動します。
3. 見たいタイトルを選びます。一番長いものが本編です。2 分未満の映像は「短い映像」にまとめてあります。

ディスクを入れ替えると、15 秒以内に一覧に出ます。「取り出す」ボタンでディスクも出せます。

### 再生中の操作

| したいこと | 操作 |
|---|---|
| パネルを出す | ポインターをはっきり動かすか、映像をクリック |
| パネルを消す | 3 秒待つか、映像をクリック |
| 好きな場所へ移動 | パネルのバーをクリック、またはつかんで動かす |
| 10 秒進む / 戻る | スティックを右 / 左。倒し続けると 20 秒、30 秒と増えます |
| 音声・字幕・チャプターを選ぶ | パネル右側のボタン |
| 集中モード | 「集中」ボタン |
| 画質・横縞除去・タイトル・言語 | 「設定」ボタン |
| 一覧に戻る | パネル左端の矢印。続きの位置は保存されます |

キーボード: `Space` 再生 / 一時停止、`←` `→` 10 秒移動、`S` 字幕、`A` 音声、`C` チャプター、`F` 集中モード、`Esc` 戻る

### 日本語と英語の切り替え

最初の画面の右上にある「English」/「日本語」ボタンか、再生中の「設定」→「Language / 言語」で切り替えます。選んだ言語は覚えます。
初めて起動したときは、Steam の言語 (分からなければ OS の言語) に合わせます。

### コントローラーを置いたとき

再生中に 15 秒触れないでいると、コントローラーの電源を切ります。もう一度使うときは、電源を入れ直してください。

---

## 困ったとき

| 症状 | 確認すること |
|---|---|
| 「PC に接続できません」 | PC が起動してログオン済みか。`servers.txt` の IP アドレスが合っているか。だめなら `allow-firewall.bat` |
| 「この端末 (…) は許可されていません」 | 表示された IP アドレスを `config.json` の `allow` に足し、サーバーを再起動する |
| 映像が途切れる | 「設定」→「画質」を下げる |
| 動きに横縞が出る | 「設定」→「横縞除去」を「入」にする |
| 字幕が出ない | 同じ言語が 2 つあるとき、2 つ目は看板などの文字だけのことがあります。1 つ目を選ぶ |
| Blu-ray が開けない | コピー保護付きのディスクは再生できません (下の「制限」) |
| SteamOS の更新後に再生できない | `fetch-mpv.sh` をもう一度実行する |

**サーバーの再起動**: `stop.bat` を実行してから `autostart.vbs` をダブルクリックします。

**記録 (ログ) の場所**
- Windows: `%LOCALAPPDATA%\disc-stream.log`
- Frame: `/tmp/disc-theater-1000.log`

**自動起動をやめる**: `Win + R` で `shell:startup` を開き、`disc-stream` を消します。

**更新する**: 両方で `git pull` を実行し、Windows はサーバーを、Frame はアプリを再起動します。`config.json` と `servers.txt` は変わりません。

## 制限

- **コピー保護 (AACS / BD+) 付きの市販 Blu-ray は再生できません。** 保護を解除する機能は入っていません。保護なしの Blu-ray も、まだ実物では試していません。
- 音声はステレオになります。
- DVD / Blu-ray のメニュー画面は使えません。
- 同時に見られるのは 1 台です。
- 数話入った DVD では、話の境目で 3 秒ほど読み込みが入ります。
- SteamVR の非公式な機能も使うため、更新でスティック操作や自動オフが動かなくなることがあります。再生とパネルの操作には影響しません。

## 安全について

- 通信は暗号化していません。**家の LAN の中だけで使い、インターネットに公開しないでください。**
- サーバーは、`config.json` の `allow` に書いた端末と PC 自身からの接続だけを受け付けます。
- 変換した映像は PC の一時フォルダーに短い間だけ置き、停止すると消します。
- `config.json` と `servers.txt` には家の IP アドレスが入るので、git の対象から外してあります。

---

## 開発メモ

直すときにはまりやすい点です。

- **DVD の時計**: DVD は話の境目などで内部の時計 (STC) が 0 に戻ります。VLC 3.0.11 の変換はそこをまたぐと音声が消えるので、`server.js` の `findJump` で区切り、アプリが次の開始位置 (`dvd.js` の `starts`) から再生し直します。
- **変換を休ませる方法**: VLC の一時停止は使いません。休んだ分だけ出力の時刻が飛び、上の区切りと見分けられなくなるためです。`freeze` がプロセスごと止めます。
- **mpv は `--vo=x11`**: GPU 出力にすると、Steam から起動したときだけ Gamescope WSI が映像を前面に直接表示し、パネルが点滅して押せなくなります。SSH からの起動では再現しません。
- **画面の言葉** (`i18n.py`): 日本語の文をそのまま鍵にして英語へ置き換えます。文を足したら `EN` に英語も足します。PC から届くエラー文もここで訳します。
- **操作パネル** (`hud.py`): mpv の OSD として映像に合成しています。
- **集中モード** (`vr_room.py`): SteamVR のオーバーレイで周囲を箱のように囲みます。SteamVR の設定は変えません。
- **コントローラー** (`controller.py`): `127.0.0.1:27062` で SteamVR が配っている入力を読むだけで、ほかの操作は奪いません。
- **SSH で試すとき**: 音声を出せないユーザーでは mpv が止まるので、`DISC_MPV_ARGS=--ao=null` を付けます。接続先は `DISC_SERVER` でも指定できます。

## 注意

- **作者の PC と Steam Frame でだけ動作を確認しています。** ほかの環境では、手順の調整が必要になるかもしれません。
- 個人が作った非公式のアプリです。Valve、VideoLAN、mpv の各プロジェクトとは関係ありません。
- コピー保護を解除する機能は含みません。ディスクの読み取りは、インストール済みの VLC に任せています。
- 保護されたディスクの再生や複製の扱いは、国によって違います。お住まいの国の法律に従って使ってください。

## ライセンス

このアプリは [MIT License](LICENSE) です。同梱・参考にしたものは、それぞれのライセンスに従います。

## 参考にしたもの

- [Frametop](https://github.com/Frametop/frametop) — MIT License, Copyright (c) 2026 DeeJanuz。
  `frame/controller.py` の SteamVR との通信方法は、Frametop の `input/vrws.py` などを参考にしました。

## 同梱しているもの

- [hls.js](https://github.com/video-dev/hls.js) 1.7.5 (`public/hls.min.js`) — Apache License 2.0。全文は `public/hls.js-LICENSE.txt`

mpv と SteamVR の背景画像は同梱せず、準備のときに Frame の上で用意します。
