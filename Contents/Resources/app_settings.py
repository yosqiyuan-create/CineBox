"""CineBox — アプリ設定（再生に使うプレイヤー等）

config.json（TMDbのAPIキーと同じファイル）の中の別のキーとして保存する。
APIキーなど他のキーは書き換えず、そのまま残す。保存先はアプリの外
（~/Library/Application Support/CineBox/）なので、アプリを更新しても消えない。
"""
import os
import json
import unicodedata

APP_SUPPORT_DIR = os.path.expanduser("~/Library/Application Support/CineBox")
CONFIG_PATH = os.path.join(APP_SUPPORT_DIR, "config.json")

# 動画プレイヤーとして知られているアプリ（入っていれば一覧の上の方に出す）
KNOWN_PLAYERS = [
    "IINA", "VLC", "QuickTime Player", "Infuse", "Movist Pro", "Movist",
    "Elmedia Player", "MPlayerX", "Kodi", "Plex", "DivX Player",
]


def _read():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
            return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def get_player():
    """選んだプレイヤー名（例："VLC"）。未設定なら空文字（＝macOSの標準アプリで開く）。"""
    return (_read().get("player") or "").strip()


def set_player(name):
    """プレイヤー名を保存する。他のキー（TMDbのAPIキー等）はそのまま残す。"""
    cfg = _read()
    cfg["player"] = (name or "").strip()
    os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def list_installed_apps(search_dirs=None):
    """インストール済みアプリ名の一覧（動画プレイヤーとして有名な物を先頭に）。"""
    dirs = search_dirs or ["/Applications", "/System/Applications",
                           "/Applications/Utilities",
                           os.path.expanduser("~/Applications")]
    names = set()
    for d in dirs:
        try:
            for n in os.listdir(d):
                if n.endswith(".app"):
                    names.add(unicodedata.normalize("NFC", n[:-4]))
        except Exception:
            continue
    known = [k for k in KNOWN_PLAYERS if k in names]
    others = sorted(n for n in names if n not in KNOWN_PLAYERS)
    return known + others
