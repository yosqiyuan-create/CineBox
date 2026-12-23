"""CineBox — TMDb連携クライアント（Step 3）

config.json に書かれたAPIキーを使い、TMDbへタイトル検索を行う。
APIキーが未設定の場合は例外を出さず、呼び出し側が判定できるようNoneを返す。
"""
import os
import json
import re
import urllib.request
import urllib.parse

APP_SUPPORT_DIR = os.path.expanduser("~/Library/Application Support/CineBox")
CONFIG_PATH = os.path.join(APP_SUPPORT_DIR, "config.json")
BASE_URL = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/w500"

# TMDbのジャンルID「16」は映画・TVどちらのジャンル一覧でも共通で
# "Animation"（アニメーション）を指す。日本語ジャンル名の文字列一致だと
# 表記ゆれ（"アニメ"/"アニメーション"）で判定を取りこぼす恐れがあるため、
# アニメ判定はこのIDで行う（genre_idsの中にこのIDが含まれるかどうか）
ANIME_GENRE_ID = 16

_PLACEHOLDER = "ここにTMDbのAPIキーを貼り付けてください"


def ensure_config_exists():
    """config.jsonが無ければ、書き込み用のひな形を作る（アプリ更新で消えない場所）。"""
    try:
        os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
        if not os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump({"tmdb_api_key": _PLACEHOLDER}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _load_api_key():
    if not os.path.isfile(CONFIG_PATH):
        return None
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        key = cfg.get("tmdb_api_key", "").strip()
        if not key or key.startswith("ここに"):
            return None
        return key
    except Exception:
        return None


def save_api_key(key):
    """APIキーをconfig.jsonに保存する（アプリ内の入力ダイアログから呼ばれる）。"""
    ensure_config_exists()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    cfg["tmdb_api_key"] = key.strip()
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    _genre_cache.clear()  # 念のためキャッシュもリセット


def has_api_key():
    return _load_api_key() is not None


def clean_title_for_search(raw_title):
    """ファイル名からTMDb検索用にざっくり整形する（簡易版）。
    例：
      "Indiana Jones and the Raiders of the Lost Ark_t02" → "Indiana Jones and the Raiders of the Lost Ark"
      "13デイズ (字幕版)" → "13デイズ"
      "NOPE／ノープ(字幕版)" → "NOPE／ノープ"
    """
    t = raw_title
    # よくある付随表記を除去
    t = re.sub(r"\(字幕版\)|\(吹替版\)|（字幕版）|（吹替版）", "", t)
    # 末尾の "_t01" "_t02" のような内部管理用サフィックスを除去
    t = re.sub(r"_t\d+$", "", t)
    # 拡張子が万一残っていた場合の除去
    t = re.sub(r"\.(mp4|mkv|avi|mov|wmv|m4v|iso)$", "", t, flags=re.IGNORECASE)
    return t.strip()


def _request(path, params):
    api_key = _load_api_key()
    if not api_key:
        return None
    params = dict(params)
    params["api_key"] = api_key
    url = f"{BASE_URL}{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as res:
            return json.loads(res.read().decode("utf-8"))
    except Exception as e:
        return {"_error": str(e)}


def search_movie(raw_title, year=None):
    """映画をタイトルで検索し、最も一致度が高い1件を返す（見つからなければNone）。
    日本語(ja-JP)で見つからない場合、英語(en-US)でも再検索する。"""
    query = clean_title_for_search(raw_title)
    base_params = {"query": query, "include_adult": "false"}
    if year:
        base_params["year"] = year

    for lang in ("ja-JP", "en-US"):
        params = dict(base_params, language=lang)
        data = _request("/search/movie", params)
        result = _pick_best_result(data)
        if result:
            return result
    return None


def search_tv(raw_title):
    """ドラマ（TVシリーズ）をタイトルで検索し、最も一致度が高い1件を返す。
    日本語(ja-JP)で見つからない場合、英語(en-US)でも再検索する。"""
    query = clean_title_for_search(raw_title)
    for lang in ("ja-JP", "en-US"):
        params = {"query": query, "include_adult": "false", "language": lang}
        data = _request("/search/tv", params)
        result = _pick_best_result(data)
        if result:
            return result
    return None


def search_candidates(query, kind="movie", max_results=8):
    """手動検索用：候補を複数（人気順）返す。日本語・英語の両方で検索して統合する。
    kind: 'movie' または 'tv'"""
    path = f"/search/{kind}"
    seen_ids = set()
    combined = []
    for lang in ("ja-JP", "en-US"):
        params = {"query": query, "include_adult": "false", "language": lang}
        data = _request(path, params)
        if not data or "_error" in data:
            continue
        for raw in data.get("results") or []:
            if raw.get("id") in seen_ids:
                continue
            seen_ids.add(raw.get("id"))
            combined.append(_normalize(raw))
    combined.sort(key=lambda r: r.get("rating") or 0, reverse=True)
    return combined[:max_results]


def _pick_best_result(data):
    if not data or "_error" in data:
        return None
    results = data.get("results") or []
    if not results:
        return None
    # popularityが最も高いものを採用（簡易版。将来的にタイトル類似度も加味予定）
    best = max(results, key=lambda r: r.get("popularity", 0))
    return _normalize(best)


# 主要な国のISOコード→日本語名（TMDbのproduction_countries.nameは
# 日本語化されないことがあるため、判明している範囲は自前で変換する）
COUNTRY_NAME_JA = {
    "US": "アメリカ", "JP": "日本", "KR": "韓国", "GB": "イギリス",
    "FR": "フランス", "DE": "ドイツ", "CN": "中国", "IT": "イタリア",
    "CA": "カナダ", "IN": "インド", "HK": "香港", "TW": "台湾",
    "AU": "オーストラリア", "ES": "スペイン", "RU": "ロシア",
    "MX": "メキシコ", "BR": "ブラジル", "TH": "タイ", "NZ": "ニュージーランド",
    "SE": "スウェーデン", "DK": "デンマーク", "NO": "ノルウェー",
    "NL": "オランダ", "BE": "ベルギー", "CH": "スイス", "AT": "オーストリア",
}


def _country_name(iso_code, fallback):
    return COUNTRY_NAME_JA.get(iso_code, fallback or None)


def get_details(tmdb_id, kind="movie"):
    """検索結果には含まれない詳細情報（制作国・上映時間・話数・出演者）を取得する。
    kind: 'movie' または 'tv'
    append_to_response=credits を付けることで、追加のAPIコール無しに
    出演者情報も同時に取得する。"""
    if not tmdb_id:
        return None
    data = _request(f"/{kind}/{tmdb_id}", {"language": "ja-JP", "append_to_response": "credits"})
    if not data or "_error" in data:
        return None

    countries = data.get("production_countries") or []
    country = None
    if countries:
        country = _country_name(countries[0].get("iso_3166_1", ""), countries[0].get("name"))

    result = {"country": country}
    if kind == "movie":
        result["runtime"] = data.get("runtime")
    else:
        result["episodes"] = data.get("number_of_episodes")

    cast_raw = (data.get("credits") or {}).get("cast") or []
    result["cast"] = [
        {"person_id": c.get("id"), "name": c.get("name")}
        for c in cast_raw[:10] if c.get("name")
    ]
    return result


def get_person_credits(person_id):
    """出演者(person_id)が出演している映画・TVシリーズの一覧を、人気順に返す
    （ライブラリ内にある作品／無い作品を見分けるための、共演作品検出機能で使う）。
    戻り値: [{"tmdb_id":.., "title":.., "kind":"movie"/"tv", "year":.., "poster_url":..}, ...]"""
    if not person_id:
        return []
    data = _request(f"/person/{person_id}/combined_credits", {"language": "ja-JP"})
    if not data or "_error" in data:
        return []

    seen = set()
    results = []
    for raw in data.get("cast") or []:
        kind = raw.get("media_type")
        if kind not in ("movie", "tv"):
            continue
        tmdb_id = raw.get("id")
        key = (kind, tmdb_id)
        if tmdb_id is None or key in seen:
            continue
        seen.add(key)
        norm = _normalize(raw)
        norm["kind"] = kind
        results.append(norm)

    results.sort(key=lambda r: r.get("rating") or 0, reverse=True)
    return results


def get_season_episodes(tv_id, season_number):
    """指定シーズンの全話数タイトルを一括取得する（シーズン1つにつき1回の
    APIコールで済む）。話数タイトル自動取得・リネーム候補への反映で使う。
    古い・マイナーな日本のドラマ等は、TMDb上に日本語の話タイトル翻訳が
    無いことがあるため、日本語(ja-JP)で取れなかった話だけ英語(en-US)でも
    試し、それでもダメなら原題（無翻訳時のoriginal name）を使う。
    戻り値: {episode_number: 話タイトル}"""
    if not tv_id:
        return {}

    def _fetch(lang):
        data = _request(f"/tv/{tv_id}/season/{season_number}", {"language": lang})
        if not data or "_error" in data:
            return {}
        out = {}
        for ep in data.get("episodes") or []:
            num = ep.get("episode_number")
            name = ep.get("name")
            if num is not None and name:
                out[num] = name
        return out

    result = _fetch("ja-JP")
    # 日本語訳が無い話だけ、英語（無翻訳時は原題が入っていることが多い）で補完する
    en_result = _fetch("en-US")
    for num, name in en_result.items():
        if num not in result:
            result[num] = name
    return result


_genre_cache = {}


def get_genre_map(kind="movie"):
    """kind: 'movie' または 'tv'。ジャンルID→日本語名の辞書を返す（一度取得したらキャッシュ）"""
    if kind in _genre_cache:
        return _genre_cache[kind]
    data = _request(f"/genre/{kind}/list", {"language": "ja-JP"})
    mapping = {}
    if data and "genres" in data:
        for g in data["genres"]:
            mapping[g["id"]] = g["name"]
    _genre_cache[kind] = mapping
    return mapping


def genre_names(genre_ids, kind="movie"):
    """TMDbのジャンルIDリストを日本語名のリストに変換する"""
    mapping = get_genre_map(kind)
    return [mapping[gid] for gid in genre_ids if gid in mapping]


def _normalize(raw):
    title = raw.get("title") or raw.get("name") or ""
    date_str = raw.get("release_date") or raw.get("first_air_date") or ""
    year = int(date_str[:4]) if date_str[:4].isdigit() else None
    poster_path = raw.get("poster_path")
    return {
        "tmdb_id": raw.get("id"),
        "title": title,
        "year": year,
        "rating": raw.get("vote_average"),
        "overview": raw.get("overview") or "",
        "poster_url": (IMAGE_BASE + poster_path) if poster_path else None,
        "genre_ids": raw.get("genre_ids", []),
    }
