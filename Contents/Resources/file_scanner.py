"""CineBox — ファイルスキャン・タブ振り分けロジック

登録済み・接続中のHDDを走査し、動画/ISOファイルを検出して
映画・ドラマ・アニメ・音楽ライブ・成人作品・その他 の6分類に振り分ける
（映画・ドラマ・アニメは、app.py側でさらにTMDb照合結果の制作国を見て
「国内/海外」に分けて表示される。アニメはこのファイル内でのフォルダ名
判定に加え、app.py側でTMDbのジャンル「アニメーション」を検出した場合にも
自動的にこの分類へ移動する）。

現時点ではTMDb/DMM等のメタデータ取得は未実装のため、
rating/genre/year/country/cast等はNoneまたは空のまま返す。
画面側（app.py）はNone/空を「未取得」等の表示にフォールバックする。

【振り分けルール（暫定）】
・HDDのカスタム名、またはファイルまでの経路上のどこかのフォルダ名に
  「adult」「アダルト」「成人」「エロ」「ero」を含む → 成人作品
  （間にどんな名前のサブフォルダを挟んでいても、何階層下でも対象）
・ファイル名の先頭がAV型番形式（例：STARS-001） → 成人作品
・フォルダ名に「anime」「アニメ」を含む → アニメ
・フォルダ名に「drama」「ドラマ」を含む → ドラマ
・フォルダ名やファイル名に「live」「ライブ」「tour」「ツアー」等の
  ライブ・コンサート関連キーワードを含む → 音楽ライブ
・フォルダ名にキーワードが無くても、ファイル名に"S01E01"等の話数表記や
  シーズン専用フォルダがあれば → ドラマ（推測）
・経路上のフォルダ名・ファイル名に「trailer」「予告」「sample」
  「サンプル」「making」「メイキング」「特典」等を含む → その他
  （本編ではない付随的な映像・雑多なファイルの受け皿）
・それ以外 → 映画（デフォルト）
このルールは実際のフォルダ構成を見て調整可能。
"""
import os
import re
import unicodedata

import hdd_manager

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".flv", ".mpg", ".mpeg", ".ts", ".webm"}
ISO_EXT = ".iso"
SKIP_DIR_NAMES = {
    "$RECYCLE.BIN", "System Volume Information", ".Trashes", ".fseventsd",
    ".Spotlight-V100", ".TemporaryItems", ".DocumentRevisions-V100",
    ".PKInstallSandboxManager",
}

# フォルダ名にこれらのキーワードを含む場合、スキャン自体をスキップする
# （例："moon"：Moon Player等のVR/3D再生ソフト用フォルダには、同じ動画の
# 本編とは別に重複ファイルが入っていることがあり、一覧が二重に表示される
# 原因になるため、フォルダごとスキャン対象から除外する）
EXCLUDE_FOLDER_KEYWORDS = ["moon"]

# 3D変換ソフト（Owl3D等）が処理中に作る連番の分割一時ファイルを除外するパターン
# 例："Movie_chunk_0060.mov" のような形式
_CHUNK_PATTERN = re.compile(r"_chunk_\d+", re.IGNORECASE)

# 字幕ファイルの拡張子と、字幕をまとめて入れておく定番のサブフォルダ名
SUB_EXTS = {".srt", ".ass", ".vtt"}
SUB_DIR_NAMES = {"sub", "subs", "subtitle", "subtitles", "字幕"}
# 「3D」の判定：前後が英数字でない「3D」（例："Avatar 3D"、"アバター3D版"、"movie_3D_SBS"）。
# 全角の「３Ｄ」も同じ扱いにするため、NFKC正規化してから調べる。
_3D_PATTERN = re.compile(r"(?<![A-Za-z0-9])3D(?![A-Za-z0-9])", re.IGNORECASE)


def is_3d_path(rel_path):
    """ファイル名またはフォルダ名のどこかに「3D」があれば True"""
    return bool(_3D_PATTERN.search(unicodedata.normalize("NFKC", rel_path or "")))


# 字幕名に付きがちな「作品名ではない」語（言語・画質・配布元の目印）。比べる前に取り除く。
_SUB_NOISE_WORDS = {
    "ja", "jp", "jpn", "jap", "japanese", "en", "eng", "english", "zh", "chs", "cht", "chi",
    "ko", "kor", "sub", "subs", "subtitle", "subtitles", "forced", "sdh", "cc",
    "字幕", "日本語", "英語", "中文", "吹替", "吹き替え", "字幕版",
    "1080p", "720p", "480p", "2160p", "4k", "bluray", "bdrip", "brrip", "webrip", "web", "dl",
    "dvdrip", "hdrip", "x264", "x265", "h264", "h265", "hevc", "aac", "ac3", "dts",
}


def _norm_name(filename):
    """字幕と動画のファイル名を「同じ作品か」比べるために、ゆるく正規化する
    （全角半角・大小文字・記号・言語や画質の目印の違いを無視する）。"""
    stem = unicodedata.normalize("NFKC", os.path.splitext(filename)[0]).lower()
    raw = re.sub(r"[\W_]+", " ", stem).strip()
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】", " ", stem)
    t = re.sub(r"[\W_]+", " ", t)
    words = [w for w in t.split() if w not in _SUB_NOISE_WORDS]
    t = " ".join(words).strip()
    return t or raw


def _name_score(video_fn, sub_fn):
    """動画と字幕のファイル名がどれだけ似ているか（0〜1）。"""
    a, b = _norm_name(video_fn), _norm_name(sub_fn)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 3 and short in long_:
        return 0.9
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


SUB_MATCH_THRESHOLD = 0.75


def match_subtitles(video_fn, video_fns, sub_names):
    """同じ場所にある字幕(sub_names)のうち、この動画(video_fn)の物と分かる物を返す。
    ・動画がフォルダに1本だけなら、そこにある字幕はすべてその動画の物
    ・複数あるときは、名前が最も似ている動画の字幕として割り当てる
      （名前が少し違っても、似ていれば同じ作品とみなす。他の動画の字幕は混ぜない）"""
    if not sub_names:
        return []
    if len(video_fns) <= 1:
        return list(sub_names)
    result = []
    for sn in sub_names:
        scores = [(_name_score(v, sn), v) for v in video_fns]
        best = max(sc for sc, _ in scores)
        if best < SUB_MATCH_THRESHOLD:
            continue
        mine = _name_score(video_fn, sn)
        if mine >= best - 1e-9:
            result.append(sn)
    return result


def _list_subtitle_candidates(dirpath):
    """フォルダ内の字幕ファイル名 ＋ Subs/字幕 等のサブフォルダ内の字幕
    （戻り値: [(ファイル名, フルパス), ...]）"""
    found = []
    try:
        entries = os.listdir(dirpath)
    except OSError:
        return found
    for f in entries:
        full = os.path.join(dirpath, f)
        if f.startswith("._"):
            continue
        if os.path.isfile(full) and os.path.splitext(f)[1].lower() in SUB_EXTS:
            found.append((f, full))
        elif os.path.isdir(full) and unicodedata.normalize("NFC", f).lower() in SUB_DIR_NAMES:
            try:
                for g in os.listdir(full):
                    gp = os.path.join(full, g)
                    if (not g.startswith("._") and os.path.isfile(gp)
                            and os.path.splitext(g)[1].lower() in SUB_EXTS):
                        found.append((g, gp))
            except OSError:
                pass
    return found


def find_subtitles(video_path):
    """コピー用：この動画と一緒に持っていくべき字幕ファイルのフルパス一覧"""
    dirpath = os.path.dirname(video_path)
    try:
        video_fns = [f for f in os.listdir(dirpath)
                     if not f.startswith("._") and not _CHUNK_PATTERN.search(f)
                     and os.path.splitext(f)[1].lower() in (VIDEO_EXTS | {ISO_EXT})]
    except OSError:
        return []
    cands = _list_subtitle_candidates(dirpath)
    by_name = {}
    for n, fp in cands:
        by_name.setdefault(n, fp)
    names = match_subtitles(os.path.basename(video_path), video_fns, list(by_name))
    return [by_name[n] for n in names]


def _has_subtitle(video_fn, video_fns, sub_names):
    """動画と同じ場所（またはSubs等のサブフォルダ）に、この動画の字幕があるか"""
    return bool(match_subtitles(video_fn, video_fns, sub_names))


DRAMA_KEYWORDS = ["drama", "ドラマ"]
ADULT_KEYWORDS = ["adult", "アダルト", "成人", "エロ", "ero"]
ANIME_KEYWORDS = ["anime", "アニメ"]
MUSIC_KEYWORDS = [
    "live", "ライブ", "concert", "コンサート", "tour", "ツアー",
    "武道館", "アリーナ", "arena", "フェス", "festival", "unplugged",
]
# 本編ではない付随的な映像（予告・メイキング・特典映像等）や、まだ分類の
# 判断が付かない雑多なファイルを「その他」に振り分けるためのキーワード。
# ※動画の中身までは判定できないため、あくまでフォルダ名・ファイル名からの
#   推測。誤判定の元になりやすい短い単語（"tmp"「temp」「test」等、映画の
#   タイトルに偶然含まれうる単語）は含めていない
OTHER_KEYWORDS = [
    "trailer", "予告編", "予告",
    "sample", "サンプル", "preview",
    "making", "メイキング", "特典映像", "特典", "bonus",
    "未分類", "misc",
]

# AV作品の型番によくある形式（例：STARS-001, CMU-139, AED-258）。
# ファイル名の先頭がこの形式の場合、フォルダ分けされていなくても成人作品と判定する。
_AV_CODE_PATTERN = re.compile(r"^[A-Z]{2,6}-\d{3,6}")

# 「S01E01」のような話数表記（テレビシリーズの業界標準的な命名規則）。
# 「ドラマ」「アニメ」等のキーワードがフォルダ名に無くても、この表記があれば
# テレビシリーズ（ドラマ）だと強く推測できる
_SXXEXX_PATTERN = re.compile(r"S\d{1,2}E\d{1,3}", re.IGNORECASE)

# 「S01」「Season 1」「シーズン1」のような、シーズン専用フォルダの名前
_SEASON_FOLDER_PATTERN = re.compile(
    r"^(S\d{1,3}|Season\s*\d{1,3}|シーズン\s*\d{1,3}|第\s*\d{1,3}\s*シーズン)$",
    re.IGNORECASE,
)


def _is_season_folder(name):
    return bool(_SEASON_FOLDER_PATTERN.match(unicodedata.normalize("NFC", name).strip()))


_SEASON_NUM_PATTERN = re.compile(r"(\d{1,3})")


def _season_number_from_folder(name):
    """シーズンフォルダ名（例："S01"「シーズン2」）から、シーズン番号を取り出す。
    シーズンフォルダでなければNoneを返す。"""
    if not _is_season_folder(name):
        return None
    m = _SEASON_NUM_PATTERN.search(unicodedata.normalize("NFC", name))
    return int(m.group(1)) if m else None


# 話数タイトル自動取得用：ファイル名から (シーズン番号, 話数) を推測するための
# パターン群。"S01E01"形式を最優先し、無ければ「第◯話」「EP◯」等も試す
_SXXEXX_CAPTURE = re.compile(r"S(\d{1,2})E(\d{1,3})", re.IGNORECASE)
_EPISODE_NUM_PATTERNS = [
    re.compile(r"第\s*(\d{1,3})\s*話"),
    re.compile(r"\bEP\.?\s*(\d{1,3})\b", re.IGNORECASE),
    re.compile(r"[#＃]\s*(\d{1,3})\b"),
]


def parse_episode_number(rel_path):
    """話数ファイルのrel_pathから (シーズン番号, 話数) を推測する。
    ファイル名に"S01E01"形式があればそれを最優先で使う。無ければ、経路上の
    シーズンフォルダからシーズン番号を、ファイル名の「第◯話」等から話数を
    それぞれ個別に推測する。判明しなかった方はNoneを返す
    （season不明時に1として扱うかどうかは呼び出し側の判断に委ねる）。"""
    parts = rel_path.split("/")
    filename = unicodedata.normalize("NFC", parts[-1])

    m = _SXXEXX_CAPTURE.search(filename)
    if m:
        return int(m.group(1)), int(m.group(2))

    season = None
    for p in parts[:-1]:
        s = _season_number_from_folder(p)
        if s is not None:
            season = s

    for pat in _EPISODE_NUM_PATTERNS:
        m = pat.search(filename)
        if m:
            return season, int(m.group(1))

    return season, None


def _is_umbrella_folder(name):
    """フォルダ名が「ドラマ」「アニメ」等、作品名ではなく総称的なカテゴリー
    フォルダとして使われているかどうか（＝作品ごとのサブフォルダに分けず、
    直下に複数の無関係な作品ファイルを置いている可能性がある場合の判定に使う）。"""
    n = unicodedata.normalize("NFC", name).lower()
    return any(k in n for k in DRAMA_KEYWORDS) or any(k in n for k in ANIME_KEYWORDS)

# タブの基本カテゴリー（この6つで管理し、映画・ドラマ・アニメはapp.py側で
# TMDb照合結果の制作国により「国内/海外」にさらに分けて表示する）
BASE_TABS = ["movie", "drama", "anime", "music", "adult", "other"]


def _categorize(hdd_name, rel_path):
    # 重要：macOSのファイルシステムは日本語ファイル名を「濁点が分離した」NFD形式で
    # 返すことがある（見た目は同じでも文字コード上は別物）。判定前にNFC形式へ
    # 正規化しないと、「アダルト」等のキーワード一致に失敗することがある。
    hdd_lower = unicodedata.normalize("NFC", hdd_name).lower()
    if any(k in hdd_lower for k in ADULT_KEYWORDS):
        return "adult"

    parts = rel_path.replace("\\", "/").split("/")
    top_folder = unicodedata.normalize("NFC", parts[0]).lower() if len(parts) > 1 else ""
    filename_part = unicodedata.normalize("NFC", parts[-1])
    filename_lower = filename_part.lower()

    # 「アダルト」フォルダの配下であれば、間にどんな名前のサブフォルダを
    # 挟んでいても（何階層下でも）成人作品とみなす。top_folderだけでなく、
    # ファイルまでの経路上の全フォルダ名を対象にする
    folder_chain = [unicodedata.normalize("NFC", p).lower() for p in parts[:-1]]
    if any(any(k in fp for k in ADULT_KEYWORDS) for fp in folder_chain):
        return "adult"
    # フォルダ分けされていなくても、ファイル名がAV型番の形式なら成人作品と判定
    if _AV_CODE_PATTERN.match(filename_part):
        return "adult"
    # フォルダ名にアニメ関連キーワードがあれば、ドラマ判定より先にアニメと判定する
    # （「アニメ」フォルダの中に「ドラマ」という単語が紛れているケースは想定しないため、
    #   ドラマ判定より前に置いても実害はなく、アニメ専用フォルダを取りこぼさない）
    if any(k in top_folder for k in ANIME_KEYWORDS):
        return "anime"
    if any(k in top_folder for k in DRAMA_KEYWORDS):
        return "drama"
    # フォルダ名 or ファイル名にライブ・コンサート関連キーワードがあれば音楽ライブ
    if any(k in top_folder for k in MUSIC_KEYWORDS) or any(k in filename_lower for k in MUSIC_KEYWORDS):
        return "music"
    # 「ドラマ」「アニメ」等のキーワードがフォルダ名に無くても、ファイル名に
    # "S01E01"のような話数表記があったり、"S01"等のシーズン専用フォルダに
    # 入っていたりする場合は、テレビシリーズ（ドラマ）だと推測して振り分ける
    # （本来アニメの場合も、TMDb照合後のジャンル判定で自動的にアニメへ移動する）
    if _SXXEXX_PATTERN.search(filename_part) or any(_is_season_folder(p) for p in parts[:-1]):
        return "drama"
    # 予告編・メイキング・特典映像等、本編ではない付随的な映像は「その他」に
    # 振り分ける。フォルダ名（経路上のどの階層でもよい）・ファイル名の
    # どちらかにキーワードがあれば対象とする
    if any(any(k in fp for k in OTHER_KEYWORDS) for fp in folder_chain) \
            or any(k in filename_lower for k in OTHER_KEYWORDS):
        return "other"
    return "movie"


def _make_title(filename):
    # 表示用タイトルはNFC正規化する（ファイルシステム呼び出し自体には
    # 元のfnをそのまま使うので、実ファイルへのアクセスには影響しない）
    return unicodedata.normalize("NFC", os.path.splitext(filename)[0])


def _extract_av_code(title):
    """タイトル（ファイル名から拡張子を除いたもの）の先頭からAV型番を抜き出す。
    見つからなければNoneを返す。"""
    m = _AV_CODE_PATTERN.match(title)
    return m.group(0) if m else None


# 話数ファイル名の「自然順」ソート用キー（"第2話" が "第10話" より前に来るよう、
# 文字列中の数字を数値として比較する）
def _natural_sort_key(text):
    return [int(tok) if tok.isdigit() else tok for tok in re.split(r"(\d+)", text)]


# シリーズ（ドラマ・アニメ）をフォルダ単位で1作品にまとめる対象カテゴリー
GROUPABLE_TABS = {"drama", "anime"}


def _group_series(items):
    """ドラマ・アニメの各話ファイル(items)のうち、同じフォルダにまとまっている
    ものを、1つの「作品（シリーズ）」の項目にまとめる。

    グルーピングの考え方：
    ・ファイルの直接の親フォルダを、その作品（シリーズ）のフォルダとみなす
      （例："おひかえあそばせ/ep01.mp4" → "おひかえあそばせ"というシリーズにまとめる）
    ・ただし親フォルダが「S01」「シーズン1」等のシーズン専用フォルダの場合は、
      さらに1つ上のフォルダ（＝作品名フォルダ）でまとめる
      （例："おひかえあそばせ/S01/ep01.mp4" → "おひかえあそばせ"というシリーズにまとめる）
    ・まとめ先が「ドラマ」「アニメ」等の総称フォルダそのものになってしまう場合
      （＝作品ごとのサブフォルダに分けず、直下に複数の無関係な作品ファイルを
      置いているケース）は、無関係な作品同士を1つにまとめてしまわないよう、
      単独の作品のままにする
    """
    groups = {}      # (hdd, folder_rel_path) -> [item, ...]
    standalone = []

    for it in items:
        rel = it["rel_path"]
        parts = rel.split("/")
        folder_parts = parts[:-1]

        if not folder_parts:
            # フォルダに入っていない（HDD直下に置かれている）ファイルはまとめようがない
            standalone.append(it)
            continue

        if len(folder_parts) >= 2 and _is_season_folder(folder_parts[-1]):
            # 末尾がシーズン専用フォルダなら、その1つ上（作品名フォルダ）でまとめる
            group_folder_parts = folder_parts[:-1]
        else:
            group_folder_parts = folder_parts

        if len(group_folder_parts) == 1 and _is_umbrella_folder(group_folder_parts[0]):
            standalone.append(it)
            continue

        climb_count = len(folder_parts) - len(group_folder_parts)
        folder_rel = "/".join(group_folder_parts)
        groups.setdefault((it["hdd"], folder_rel), []).append((it, climb_count))

    result = list(standalone)
    for (hdd, folder_rel), pairs in groups.items():
        eps = [p[0] for p in pairs]
        climb_count = pairs[0][1]  # 同じグループ内の各話は基本的に同じ深さのはず
        result.append(_make_series_item(hdd, folder_rel, eps, climb_count))
    return result


def _make_series_item(hdd, folder_rel, eps, climb_count=0):
    """同じフォルダにまとまっている話数ファイル群(eps)から、1つのシリーズ項目を作る。
    climb_count は、話数ファイルの直接の親フォルダから、実際のグループ化先
    フォルダ（シーズンフォルダを除いた作品名フォルダ）まで遡る階層数。"""
    eps_sorted = sorted(eps, key=lambda e: _natural_sort_key(os.path.basename(e["rel_path"])))
    folder_name = folder_rel.split("/")[-1]

    # NFC/NFD正規化の影響を受けないよう、絶対パスの文字列操作（NFC変換済みの
    # rel_pathとの突き合わせ等）はせず、os.path.dirname()を必要な回数だけ
    # 辿ることでフォルダの絶対パスを求める
    folder_full_path = os.path.dirname(eps_sorted[0]["path"])
    for _ in range(climb_count):
        folder_full_path = os.path.dirname(folder_full_path)

    total_size = sum(e.get("size") or 0 for e in eps_sorted)

    episode_files = [{
        "title": e["title"],
        "filename": os.path.basename(e["path"]),
        "path": e["path"],
        "rel_path": e["rel_path"],
        "size": e.get("size") or 0,
        "is_iso": e.get("is_iso", False),
        "is_3d": bool(e.get("is_3d")),
        "has_sub": bool(e.get("has_sub")),
    } for e in eps_sorted]

    return {
        "title": folder_name,
        "hdd": hdd,
        "path": folder_full_path,
        "rel_path": folder_rel,
        "size": total_size,
        "is_iso": False,
        "is_group": True,           # 複数話をまとめた「シリーズ」項目であることを示すフラグ
        "episode_files": episode_files,
        "rating": None,
        "genre": None,
        "year": None,
        "country": None,
        "cast": [],
        "desc": "メタデータ未取得（TMDb/DMM連携は今後実装予定）",
        "watch": False,
        "watched": False,
        "favorite": False,
        "is_3d": any(e.get("is_3d") for e in eps_sorted),
        "has_sub": any(e.get("has_sub") for e in eps_sorted),
        "episodes": None,  # TMDb照合済みの公式話数（劇場版として照合された場合はNoneのまま）
        "runtime": None,   # 劇場版（アニメの場合）として照合された場合の上映時間
    }


def _blank_item(fn, hdd_name, full_path, rel_path, size, is_iso, tab):
    title = _make_title(fn)
    item = {
        "title": title,
        "hdd": hdd_name,
        "path": full_path,
        "rel_path": rel_path,
        "size": size,
        "is_iso": is_iso,
        "rating": None,
        "genre": None,
        "year": None,
        "country": None,
        "cast": [],
        "desc": "メタデータ未取得（TMDb/DMM連携は今後実装予定）",
        "watch": False,
        "watched": False,   # 「観た」印（「観たい」のwatchとは別）
        "favorite": False,  # お気に入り
        "is_3d": False,     # スキャン時に毎回判定（保存しない）
        "has_sub": False,
    }
    if tab == "adult":
        item["code"] = _extract_av_code(title)
    elif tab == "drama":
        item["episodes"] = None
    elif tab == "movie":
        item["runtime"] = None
    elif tab == "anime":
        # アニメは劇場版（movie扱い）とシリーズ版（tv扱い）のどちらもあり得るため、
        # TMDb照合で判明するまでは両方の欄をNoneのまま持たせておく
        item["runtime"] = None
        item["episodes"] = None
    return item


def scan_all(hdd_status=None):
    """接続中の登録済みHDD全てをスキャンする。
    戻り値: {"movie": [...], "drama": [...], "music": [...], "adult": [...], "other": [...]}
    """
    if hdd_status is None:
        hdd_status = hdd_manager.refresh_status()

    result = {tab: [] for tab in BASE_TABS}
    seen_real_paths = set()  # 同一実体ファイルの二重検出を防ぐ（マウント重複・シンボリックリンク対策）

    for hdd in hdd_status:
        if not hdd.get("connected") or not hdd.get("path"):
            continue
        hdd_name = hdd["name"]
        root_path = hdd["path"]

        for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
            # 字幕判定の準備：この階層の動画の一覧と、字幕ファイル
            # （Subs/字幕 等のサブフォルダの中の字幕も含める）
            video_fns_in_dir = [
                f for f in filenames
                if not f.startswith("._") and not _CHUNK_PATTERN.search(f)
                and (os.path.splitext(f)[1].lower() in VIDEO_EXTS
                     or os.path.splitext(f)[1].lower() == ISO_EXT)]
            sub_names = []
            if video_fns_in_dir:
                sub_names = [n for n, _ in _list_subtitle_candidates(dirpath)]
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".")
                and d not in SKIP_DIR_NAMES
                and not any(k in d.lower() for k in EXCLUDE_FOLDER_KEYWORDS)
            ]
            for fn in filenames:
                # macOSがexFAT/NTFS等で自動生成する管理用ファイル（実体ではない）
                if fn.startswith("._"):
                    continue
                # 3D変換ソフト等が処理中に作る連番の分割一時ファイル
                if _CHUNK_PATTERN.search(fn):
                    continue

                ext = os.path.splitext(fn)[1].lower()
                is_iso = ext == ISO_EXT
                if ext not in VIDEO_EXTS and not is_iso:
                    continue

                full_path = os.path.join(dirpath, fn)

                try:
                    real_path = os.path.realpath(full_path)
                except OSError:
                    real_path = full_path
                if real_path in seen_real_paths:
                    continue
                seen_real_paths.add(real_path)

                try:
                    size = os.path.getsize(full_path)
                except OSError:
                    size = 0
                # ファイルシステム呼び出し(realpath/getsize)は元のfnで済ませた後、
                # 表示・保存用のrel_pathをNFC正規化する
                rel_path = unicodedata.normalize("NFC", os.path.relpath(full_path, root_path))
                tab = _categorize(hdd_name, rel_path)
                new_item = _blank_item(fn, hdd_name, full_path, rel_path, size, is_iso, tab)
                new_item["is_3d"] = is_3d_path(rel_path)
                new_item["has_sub"] = _has_subtitle(fn, video_fns_in_dir, sub_names)
                result[tab].append(new_item)

    # ドラマ・アニメは、同じサブフォルダにまとまっている話数ファイルを
    # 1つの作品（シリーズ）としてまとめる
    for cat in GROUPABLE_TABS:
        result[cat] = _group_series(result[cat])

    return result
