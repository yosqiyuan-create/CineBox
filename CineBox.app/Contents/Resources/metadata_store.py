"""CineBox — 作品ごとの変更内容（観たい・TMDb照合結果など）を永続化する

アプリ本体の外（~/Library/Application Support/CineBox/）に保存するので、
アプリを更新（セットアップ_.commandの再実行）してもデータは消えない。
ファイルパスをキーにして保存する（リネーム時はapp.py側でキーを移行する）。
"""
import os
import json

APP_SUPPORT_DIR = os.path.expanduser("~/Library/Application Support/CineBox")
STORE_PATH = os.path.join(APP_SUPPORT_DIR, "metadata_store.json")

# 保存対象のフィールド（これ以外はスキャンのたびに毎回取り直す）
SAVED_FIELDS = [
    "watch", "rating", "genre", "year", "country", "runtime", "episodes",
    "desc", "poster_url", "tmdb_id", "tmdb_kind", "tmdb_title", "code",
    "category_override", "country_override", "cast",
    "watched", "favorite",   # v0.2：「観た」印とお気に入り（「観たい」のwatchとは別物）
]


def load():
    if not os.path.isfile(STORE_PATH):
        return {}
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save(store):
    try:
        os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
        with open(STORE_PATH, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def extract(item):
    """itemから保存対象フィールドだけを抜き出す（Noneは保存しない）"""
    return {k: item[k] for k in SAVED_FIELDS if item.get(k) is not None}


def apply(item, saved_data):
    """保存されていたデータをitemへ反映する"""
    for k, v in saved_data.items():
        if v is not None:
            item[k] = v
