"""CineBox — Wikipedia連携（TMDbに話数タイトルが無い場合の補助的な取得元）

TMDbは古い・マイナーな日本のドラマ等で話数タイトルの登録が無いことが多い。
そういった作品を対象に、日本語版Wikipediaの記事から話数タイトルを
拾えるだけ拾う、あくまでベストエフォートの補助機能。

【重要な限界】
記事のフォーマットはドラマごとにバラバラで、統一されたAPIがあるわけではない。
そのため、
・そもそも記事が無い/見つからない
・記事はあるが話数タイトルの記載が無い
・記載はあるが、このパーサーが対応していない書式
等の理由で、取得できないことは普通にある。取れたらラッキー、くらいの
位置づけとして扱うこと（TMDbのように構造化されたデータではない）。
"""
import json
import re
import urllib.parse
import urllib.request

API_BASE = "https://ja.wikipedia.org/w/api.php"
_USER_AGENT = "CineBox/0.1 (personal local media library app; contact: none)"


def _request(params):
    params = dict(params)
    params["format"] = "json"
    url = f"{API_BASE}?{urllib.parse.urlencode(params)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read().decode("utf-8"))
    except Exception:
        return None


def _search_page_title(query):
    """作品名で日本語版Wikipediaを検索し、最も近そうな記事タイトルを返す。"""
    data = _request({"action": "query", "list": "search", "srsearch": query, "srlimit": 3})
    if not data:
        return None
    results = (data.get("query") or {}).get("search") or []
    if not results:
        return None
    return results[0].get("title")


def _fetch_wikitext(page_title):
    data = _request({"action": "parse", "page": page_title, "prop": "wikitext"})
    if not data or "parse" not in data:
        return None
    wt = data["parse"].get("wikitext")
    if isinstance(wt, dict):
        return wt.get("*")
    return wt


# パターンA：「第1話「タイトル」」「第1話：タイトル」のような本文・箇条書き形式
_LIST_PATTERN = re.compile(
    r"第\s*(\d{1,3})\s*話[:：\s　]*[「『]?([^\n「』」\|]{1,40}?)[」』]?\s*(?:\n|$)"
)


def _clean_wiki_markup(text):
    """wikiリンク記法・強調記法などを簡易的に取り除く"""
    text = re.sub(r"\[\[[^\]|]*\|([^\]]+)\]\]", r"\1", text)  # [[表示名|実際の名前]]
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)            # [[名前]]
    text = text.replace("'''", "").replace("''", "")
    return text.strip()


def _parse_episode_list(wikitext):
    """wikitextから (話数 -> タイトル) をベストエフォートで抜き出す。"""
    if not wikitext:
        return {}
    result = {}

    for m in _LIST_PATTERN.finditer(wikitext):
        num = int(m.group(1))
        title = _clean_wiki_markup(m.group(2))
        if title and num not in result:
            result[num] = title

    # パターンB：wikitableの行（"|第1話" の次の行に "|タイトル" が来る形式）
    lines = wikitext.splitlines()
    pending_num = None
    for line in lines:
        line = line.strip()
        m = re.match(r"^\|\s*第?\s*(\d{1,3})\s*話?\s*$", line)
        if m:
            pending_num = int(m.group(1))
            continue
        if pending_num is not None and line.startswith("|") \
                and not line.startswith("|-") and not line.startswith("|}"):
            title = _clean_wiki_markup(line.lstrip("|").strip())
            if title and pending_num not in result:
                result[pending_num] = title
            pending_num = None
    return result


def get_episode_titles(series_title):
    """作品名からWikipediaを検索し、話数タイトルをベストエフォートで取得する。
    戻り値: {話数: タイトル}（見つからなければ空dict。失敗しても例外は出さない）"""
    try:
        page_title = _search_page_title(series_title)
        if not page_title:
            return {}
        wikitext = _fetch_wikitext(page_title)
        return _parse_episode_list(wikitext)
    except Exception:
        return {}
