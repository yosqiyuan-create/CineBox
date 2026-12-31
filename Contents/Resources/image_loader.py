"""CineBox — 画像読み込み（ポスター表示）

TMDbのポスター画像をダウンロードし、tkinter表示用に変換する。
Pillowが無い環境でも例外を出さず、呼び出し側でNone判定できるようにする
（Noneが返った場合は、呼び出し側が今まで通りの色付きプレースホルダーに
フォールバックする）。
"""
import os
import hashlib
import urllib.request

CACHE_DIR = os.path.expanduser("~/Library/Application Support/CineBox/poster_cache")
MANUAL_DIR = os.path.expanduser("~/Library/Application Support/CineBox/manual_posters")

try:
    from PIL import Image, ImageTk
    _PIL_AVAILABLE = True
except Exception:
    _PIL_AVAILABLE = False


def pil_available():
    return _PIL_AVAILABLE


def _cache_path(url):
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, h + ".jpg")


def cached_file_path(url):
    """指定URLの画像が既にキャッシュ済みなら、そのローカルファイルパスを返す
    （未取得ならNone）。画像コピー機能などで実ファイルが必要な時に使う。"""
    if not url:
        return None
    path = _cache_path(url)
    return path if os.path.isfile(path) else None


def _download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "CineBox/0.1"})
    with urllib.request.urlopen(req, timeout=10) as res:
        data = res.read()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(data)


def _resize_cover(img, size):
    """アスペクト比を保ったまま size を覆うように拡大縮小し、中央でクロップする"""
    target_w, target_h = size
    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w, new_h = max(1, int(src_w * scale)), max(1, int(src_h * scale))
    img = img.resize((new_w, new_h))
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return img.crop((left, top, left + target_w, top + target_h))


def load_thumbnail(url, size=(100, 140)):
    """URLから画像を取得し、指定サイズのtkinter PhotoImageを返す。
    取得・変換に失敗した場合はNoneを返す。"""
    if not _PIL_AVAILABLE or not url:
        return None
    try:
        path = _cache_path(url)
        if not os.path.isfile(path):
            _download(url, path)
        img = Image.open(path)
        img = img.convert("RGB")
        img = _resize_cover(img, size)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def manual_poster_path(item_path):
    """TMDb/DMM等に頼らず手動で貼り付けたサムネイル画像の保存先パスを返す
    （ファイルが実在するかどうかは問わない。呼び出し側でos.path.isfileを
    確認すること）。item_path（作品の実ファイル/フォルダの絶対パス）の
    ハッシュをファイル名にする。"""
    h = hashlib.sha256(item_path.encode("utf-8")).hexdigest()
    return os.path.join(MANUAL_DIR, h + ".png")


def load_local_thumbnail(path, size=(100, 140)):
    """ローカルの画像ファイルから、指定サイズのtkinter PhotoImageを作る
    （ダウンロードはしない。手動で貼り付けた画像の表示に使う）。
    失敗時はNoneを返す。"""
    if not _PIL_AVAILABLE or not path or not os.path.isfile(path):
        return None
    try:
        img = Image.open(path)
        img = img.convert("RGB")
        img = _resize_cover(img, size)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None
