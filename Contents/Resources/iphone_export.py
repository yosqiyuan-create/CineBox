"""CineBox — iPhone閲覧用Web版へ渡すための書き出し（cinebox-iphone.zip）

ZIPの中身:
  data.json   … 作品一覧（works）＋ 今のバックアップと同じ内容（metadata）
  posters/    … 今保存されているポスター画像（大きさは変えず、そのまま）

・HDDには一切書き込まない（読むのはアプリのデータ置き場と、メモリ上の一覧だけ）
・APIキー・パスコード類は絶対に入れない（書き出す項目を明示的に選び、
  最後に「秘密の値が混ざっていないか」を検査してから書く）
"""
import os
import re
import json
import zipfile
import datetime

import image_loader
import tmdb_client

EXPORT_FORMAT_VERSION = 1
DEFAULT_ZIP_NAME = "cinebox-iphone.zip"

# 元データのキー → iPhone用の分類名
_CATEGORY_FIXED = {"anime": "アニメ", "adult": "アダルト", "music": "未分類", "other": "未分類"}


def category_of(base, domestic):
    """分類（海外映画／日本映画／海外ドラマ／日本ドラマ／アニメ／アダルト／未分類）"""
    if base == "movie":
        return "日本映画" if domestic else "海外映画"
    if base == "drama":
        return "日本ドラマ" if domestic else "海外ドラマ"
    return _CATEGORY_FIXED.get(base, "未分類")


def poster_source(item):
    """作品のポスター画像の実ファイルパス（手動貼り付け優先。無ければNone）"""
    mp = image_loader.manual_poster_path(item["path"])
    if os.path.isfile(mp):
        return mp
    return image_loader.cached_file_path(item.get("poster_url"))


def build_works(data, is_domestic, meta_key, hdd_label=None):
    """画面上の一覧（再スキャンで印・手動修正を反映済みのもの）から、
    iPhone用の作品リストを作る。戻り値: (works, poster_sources)
    poster_sources: {ZIP内のファイル名: 元ファイルのパス}"""
    works, sources = [], {}
    for base, items in data.items():
        for it in items:
            src = poster_source(it)
            poster_name = ""
            if src:
                poster_name = os.path.basename(src)
                sources[poster_name] = src
            eps = it.get("episode_files") or []
            works.append({
                "id": meta_key(it),
                "title": it.get("title") or "",
                "category": category_of(base, is_domestic(it)),
                "year": it.get("year"),
                "genre": it.get("genre"),
                "rating": it.get("rating"),          # TMDbの10点満点のまま
                "rating_max": 10,
                "watched": bool(it.get("watched")),   # 観た／観てない
                "favorite": bool(it.get("favorite")),
                "watch_wish": bool(it.get("watch")),  # 「観たい」
                "hdd": (hdd_label(it.get("hdd")) if hdd_label else it.get("hdd")) or "",
                "poster": poster_name,                # ポスター無しは空文字
                "desc": it.get("desc"),
                "cast": it.get("cast"),
                "country": it.get("country"),
                "runtime": it.get("runtime"),
                "is_series": bool(it.get("is_group")),
                "episode_count": len(eps) if it.get("is_group") else None,
                "is_3d": bool(it.get("is_3d")),
                "has_sub": bool(it.get("has_sub")),
                "size": it.get("size"),
                "rel_path": it.get("rel_path"),
            })
    works.sort(key=lambda w: (w["category"], w["title"]))
    return works, sources


def _secret_values():
    """設定ファイル等にある、ZIPへ入れてはいけない値（APIキー・パスコード等）"""
    vals = set()
    try:
        with open(tmdb_client.CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        if isinstance(cfg, dict):
            for k, v in cfg.items():
                if isinstance(v, str) and len(v) >= 4 and re.search(r"key|pass|token|secret|code", k, re.I):
                    vals.add(v)
    except Exception:
        pass
    try:
        k = tmdb_client._load_api_key()
        if k and len(k) >= 4:
            vals.add(k)
    except Exception:
        pass
    return vals


_SECRET_KEY_NAMES = re.compile(r"api[_-]?key|passcode|password|パスコード|secret|token", re.I)


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


def assert_no_secrets(text):
    """書き出す内容に秘密の値（APIキー・パスコード等）や、秘密らしい項目名が
    混ざっていたら例外にして中止する（あらすじ等の文章中の単語は対象外）"""
    for v in _secret_values():
        if v in text:
            raise RuntimeError("書き出す内容にAPIキー等の秘密の値が混ざっていたため、中止しました。")
    for k in _walk_keys(json.loads(text)):
        if _SECRET_KEY_NAMES.search(k):
            raise RuntimeError(f"書き出す内容に秘密らしい項目名（{k}）が含まれていたため、中止しました。")


def write_zip(path, works, store, sources, progress=None):
    """ZIPを書く。progress(done, total, message) で進み具合を知らせる。
    戻り値: {"works": 件数, "posters": 枚数, "bytes": ZIPの大きさ}"""
    payload = {
        "cinebox_iphone_export_version": EXPORT_FORMAT_VERSION,
        "cinebox_export_version": 2,    # 今のバックアップと同じ形式（metadata）も併せて入れる
        "exported_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "works": works,
        "metadata": store,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    assert_no_secrets(text)
    names = sorted(sources)
    total = len(names) + 2
    tmp_path = path + ".part"
    try:
        with zipfile.ZipFile(tmp_path, "w") as zf:
            if progress:
                progress(0, total, "作品データを書いています")
            zf.writestr("data.json", text.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
            if progress:
                progress(1, total, "ポスターを入れています")
            for i, name in enumerate(names, start=1):
                # 画像は既に圧縮済みなので、大きさを変えず・そのまま格納する
                zf.write(sources[name], arcname=f"posters/{name}", compress_type=zipfile.ZIP_STORED)
                if progress and (i % 10 == 0 or i == len(names)):
                    progress(1 + i, total, f"ポスター {i}/{len(names)} 枚")
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    if progress:
        progress(total, total, "完了")
    return {"works": len(works), "posters": len(names), "bytes": os.path.getsize(path)}
