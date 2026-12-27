"""画面の言葉。もとの日本語をそのまま鍵にして英語へ置き換える。

{0} は変わる部分。PC 側サーバーから日本語で届くエラー文もここで訳す。
"""
import os
import re
from pathlib import Path

EN = {
    "ディスクシアター": "Disc Theater", "再読込": "Reload", "終了": "Quit", "閉じる": "Close",
    "低 2Mbps": "Low 2Mbps", "標準 5Mbps": "Standard 5Mbps", "高 10Mbps": "High 10Mbps", "最高 20Mbps": "Highest 20Mbps",
    "切": "Off", "入": "On", "自動": "Auto", "なし": "None",
    "まわりを暗く": "Dim", "真っ暗": "Pitch black", "オーロラの空": "Aurora sky", "夜の山": "Mountains at night",
    "日本語": "Japanese", "英語": "English", "フランス語": "French", "ドイツ語": "German", "スペイン語": "Spanish",
    "イタリア語": "Italian", "中国語": "Chinese", "韓国語": "Korean", "言語不明": "Unknown",
    "チャプター": "Chapter", "音声": "Audio", "字幕": "Subtitles", "集中": "Focus", "集中モード": "Focus mode", "設定": "Settings",
    "画質": "Quality", "横縞除去": "Deinterlacing", "タイトル": "Title", "本編": "Main feature", "本編 (自動)": "Main feature (auto)",
    "（看板などの文字だけかも）": " (maybe signs only)", "秒": " sec",
    "ディスクを読み込んでいます…": "Reading the disc…", "読み込み中…": "Loading…", "取り出しています…": "Ejecting…",
    "光学ドライブが見つかりません。": "No optical drive found.",
    "ディスクなし": "No disc", "動画ディスクではありません": "Not a video disc", "読み取りエラー: ": "Read error: ",
    "{0}: ドライブ": "Drive {0}:", "本編を再生": "Play main feature", "  — {0} から続き": "  — resume at {0}",
    "短い映像 (警告・ロゴ・予告など)": "Short clips (warnings, logos, trailers)", "取り出す": "Eject",
    "「再生」でやり直せます。": "Press play to try again.",
    "再生プログラムが終了しました。": "The player has stopped.", "再生が終わりました": "The end", "再生が止まりました。": "Playback stopped.",
    "集中モードを使えません": "Focus mode is not available",
    "mpv を起動できません": "Could not start mpv", "mpv に接続できません": "Could not connect to mpv",
    # 通信
    "servers.txt に PC の IP アドレスを書いてください。": "Write your PC's IP address in servers.txt.",
    "PC に接続できません。PC の電源とログオンを確認してください。": "Can't connect to the PC. Check that it is on and logged in.",
    "PC との通信が切れました ({0})": "Lost the connection to the PC ({0})", "サーバーエラー ({0})": "Server error ({0})",
    "別の再生が始まったため停止しました。": "Stopped because playback was started elsewhere.",
    # server.js から届くもの
    "ドライブが見つかりません。": "Drive not found.", "取り出せませんでした。": "Could not eject the disc.",
    "再生できるディスクが見つかりません。「ディスクを再読込」を押してください。": "No playable disc found. Go back and press Reload.",
    "そのタイトルはありません。": "That title does not exist.", "VLC を起動できません: {0}": "Could not start VLC: {0}",
    "Blu-ray を開けませんでした。コピー保護 (AACS / BD+) 付きのディスクは、この PC の VLC では再生できません。":
        "Could not open the Blu-ray. Copy-protected discs (AACS / BD+) can't be played by VLC on this PC.",
    "ディスクを読み取れませんでした。VLC 単体で再生できるか確認してください。": "Could not read the disc. Check whether VLC alone can play it.",
    "この端末 ({0}) は許可されていません。config.json の allow に追加してください。": "This device ({0}) is not allowed. Add it to \"allow\" in config.json on the PC.",
}
PATTERNS = [(re.compile(re.escape(k).replace(r"\{0\}", "(.*)"), re.S), v) for k, v in EN.items() if "{0}" in k]
code = "ja"


def use(language):
    global code
    code = "en" if language == "en" else "ja"


def t(text, *args):
    if code == "en":
        found = EN.get(text)
        if found is None:
            for pattern, english in PATTERNS:
                m = pattern.fullmatch(text)
                if m:
                    return english.replace("{0}", m[1])
        text = found or text
    return text.replace("{0}", str(args[0])) if args else text


def guess():
    """初めて使うときの言語。Steam の表示言語、分からなければ OS の言語に合わせる"""
    try:
        m = re.search(r'"language"\s+"(\w+)"', (Path.home() / ".steam/registry.vdf").read_text("utf-8", "replace"), re.I)
        if m:
            return "ja" if m[1].lower() == "japanese" else "en"
    except OSError:
        pass
    return "ja" if (os.environ.get("LC_ALL") or os.environ.get("LANG") or "").startswith("ja") else "en"
