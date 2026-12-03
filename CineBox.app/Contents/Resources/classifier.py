# -*- coding: utf-8 -*-
"""CineBox stage 1: classify scanned video files without TMDb.

Input: list of dicts with keys hdd, rel (path with "/"), size.
Output: each dict gets cat, title, season, ep, code, dup_key, kind.
"""
import re
import unicodedata

CATS = ["海外映画", "日本映画", "海外ドラマ", "日本ドラマ", "アニメ", "アダルト", "未分類"]

VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".mpg", ".mpeg", ".ts",
    ".m2ts", ".mts", ".flv", ".webm", ".vob", ".rmvb", ".rm", ".3gp", ".divx",
    ".iso", ".asf", ".ogv",
}

# Folder names that are containers (service / storage), never a title.
GENERIC_FOLDERS = {
    "fod", "amazon", "amazon prime", "prime video", "netflix", "u-next", "unext",
    "hulu", "dtv", "dazn", "abema", "abematv", "disney+", "disney", "paravi",
    "telasa", "lemino", "tver", "movie", "movies", "video", "videos", "film",
    "films", "drama", "dramas", "anime", "download", "downloads", "新しいフォルダー",
    "新しいフォルダ", "映画", "ドラマ", "アニメ", "動画", "録画", "ダウンロード",
    "洋画", "邦画", "海外ドラマ", "国内ドラマ", "日本ドラマ", "韓国ドラマ", "その他",
    "未整理", "整理", "バックアップ", "backup", "new folder", "tv", "テレビ",
}

EXTRA_RE = re.compile(r"(予告|特報|trailer|ティザー|teaser|メイキング|making|特典|"
                      r"ダイジェスト|digest|sample|サンプル)", re.I)

# Adult product code like ABC-123, ABCD-00123, FC2-PPV-1234567
CODE_RE = re.compile(r"(?<![A-Za-z0-9])(FC2[-_ ]?PPV[-_ ]?\d{5,8}|[A-Za-z]{2,6}-\d{3,5})(?![0-9])", re.I)
CODE_NG_PREFIX = {"EP", "VOL", "PART", "DISC", "CD", "DVD", "BD", "MP", "HD", "SD",
                  "AAC", "AC", "DTS", "TS", "SEASON", "NO", "HEVC", "FHD", "UHD", "DIC"}
ADULT_WORD_RE = re.compile(r"(?<![a-z])(adult|porn|xxx|jav|av)(?![a-z])", re.I)
ADULT_JP = ("アダルト", "成人向", "成人", "18禁", "エロ動画", "AV女優", "無修正")

THREE_D_RE = re.compile(r"(?<![A-Za-z0-9])(3D|SBS|H-?SBS|HALF-?SBS|FULL-?SBS|H-?OU|HALF-?OU|MVC)(?![A-Za-z0-9])|立体|３Ｄ", re.I)
SUB_TAG_RE = re.compile(r"(字幕|subbed|(?<![a-z])subs?(?![a-z]))", re.I)
SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".smi", ".sup"}
JA_SUB_RE = re.compile(r"(?<![a-z])(ja|jp|jpn|japanese)(?![a-z])|日本語|日本", re.I)

ANIME_RE = re.compile(r"(アニメ|(?<![a-z])anime(?![a-z]))", re.I)
FOREIGN_HINT_RE = re.compile(r"(吹替|吹き替え|二か国語|二ヶ国語|日本語版)")

SEASON_RE = re.compile(
    r"(第\s*([0-9一二三四五六七八九十]+)\s*(シーズン|期|シリーズ|部)|"
    r"(?:シーズン|season|series)\s*([0-9]+)|(?<![A-Za-z])S([0-9]{1,2})$)", re.I)

KANJI_NUM = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


def kanji_to_int(s):
    if s.isdigit():
        return int(s)
    total, cur = 0, 0
    for ch in s:
        if ch == "十":
            total += (cur or 1) * 10
            cur = 0
        elif ch == "百":
            total += (cur or 1) * 100
            cur = 0
        elif ch in KANJI_NUM:
            cur = KANJI_NUM[ch]
        else:
            return None
    return total + cur


EP_PATTERNS = [
    re.compile(r"S(\d{1,2})\s*E(\d{1,4})", re.I),                       # S01E02
    re.compile(r"第\s*([0-9]+|[一二三四五六七八九十百〇]+)\s*(話|回|夜|章)"),  # 第1話
    re.compile(r"(?<![0-9])([0-9]{1,4})\s*話"),                          # 1話
    re.compile(r"(?<![A-Za-z])(?:EP|Episode|E)\s*\.?\s*([0-9]{1,4})(?![0-9])", re.I),
    re.compile(r"[#＃]\s*([0-9]{1,4})(?![0-9])"),
    re.compile(r"(最終話|最終回)"),
]


def nfkc(s):
    return unicodedata.normalize("NFKC", s)


def detect_episode(stem):
    """Return (ep_number or None, matched_text or None, season or None)."""
    t = nfkc(stem)
    for i, pat in enumerate(EP_PATTERNS):
        m = pat.search(t)
        if not m:
            continue
        if i == 0:
            return int(m.group(2)), m.group(0), int(m.group(1))
        if i == 5:
            return 999, m.group(0), None
        n = kanji_to_int(m.group(1))
        if n is not None:
            return n, m.group(0), None
    return None, None, None


def detect_code(text):
    t = nfkc(text)
    for m in CODE_RE.finditer(t):
        raw = m.group(1).upper().replace("_", "-").replace(" ", "-")
        if raw.startswith("FC2"):
            num = re.sub(r"\D", "", raw[3:])
            return "FC2-PPV-" + num
        pre, num = raw.split("-", 1)
        if pre in CODE_NG_PREFIX:
            continue
        return "%s-%03d" % (pre, int(num))
    return None


def season_of(folder):
    m = SEASON_RE.search(nfkc(folder).strip())
    if not m:
        return None
    for g in (m.group(2), m.group(4), m.group(5)):
        if g:
            return kanji_to_int(g)
    return None


def is_generic(folder):
    return nfkc(folder).strip().lower() in GENERIC_FOLDERS


NOISE_BRACKET_RE = re.compile(
    r"[\(（\[【［「『<＜〔]\s*([^\)）\]】］」』>＞〕]*)\s*[\)）\]】］」』>＞〕]")
NOISE_WORDS = [
    "映画", "劇場公開版", "解説放送版", "字幕版", "字幕", "吹替版", "吹き替え版", "吹替",
    "日本語吹替版", "日本語字幕版", "デジタルリマスター版", "デジタルリマスター", "リマスター版",
    "hd", "fhd", "uhd", "4k", "8k", "1080p", "720p", "480p", "2160p", "sd", "dvd", "bd",
    "blu-ray", "bluray", "x264", "x265", "h264", "h265", "hevc", "aac", "web-dl", "webrip",
    "高画質", "低画質", "コピー", "copy", "新", "完全版",
]
# 完全版 / ディレクターズカット treatment is still undecided; 完全版 is treated as noise for now.


def clean_title(text):
    """Readable title: remove known noise tags in brackets and trailing noise."""
    t = nfkc(text)

    def repl(m):
        inner = m.group(1).strip().lower()
        if not inner or inner in NOISE_WORDS:
            return " "
        return m.group(0)
    t = NOISE_BRACKET_RE.sub(repl, t)
    words = t.split()
    while words and words[-1].lower().strip("-_.") in NOISE_WORDS:
        words.pop()
    t = " ".join(words)
    t = re.sub(r"\s*-\s*コピー$", "", t)
    t = re.sub(r"\s*\(\d\)$", "", t)          # "name (2)" copies
    return t.strip(" 　-_.") or nfkc(text).strip()


def norm_key(text):
    t = clean_title(text).lower()
    t = NOISE_BRACKET_RE.sub(
        lambda m: " " if m.group(1).strip().lower() in NOISE_WORDS else m.group(0), t)
    t = re.sub(r"[\s　・･\-_.,，、。!！?？~〜～:：;；'\"”“’‘/／\\|]+", "", t)
    t = re.sub(r"[\(（\[【［「『<＜〔\)）\]】］」』>＞〕]", "", t)
    return t


def has_japanese(s):
    return re.search(r"[぀-ヿ㐀-鿿]", s) is not None


def has_kana_or_kanji_beyond_katakana(s):
    """True if text has hiragana or kanji (katakana-only titles are often foreign)."""
    return re.search(r"[぀-ゟ㐀-鿿]", s) is not None


def guess_japan(texts):
    joined = nfkc(" ".join(texts))
    if FOREIGN_HINT_RE.search(joined):
        return False
    return has_kana_or_kanji_beyond_katakana(joined)


def classify_all(rows):
    """rows: list of dict(hdd, rel, size). Mutates and returns rows."""
    # Pass 1: per-file facts and folder statistics
    folder_videos = {}      # (hdd, folder) -> count of non-extra videos
    folder_subdirs = {}     # (hdd, folder) -> set of child folders that hold videos
    for r in rows:
        parts = r["rel"].split("/")
        r["_parts"] = parts
        r["name"] = parts[-1]
        r["folder"] = "/".join(parts[:-1])
        stem = r["name"].rsplit(".", 1)[0]
        r["_stem"] = stem
        r["_extra"] = bool(EXTRA_RE.search(nfkc(stem)))
        ep, ep_txt, ep_season = detect_episode(stem)
        r["_ep"], r["_ep_txt"], r["_ep_season"] = ep, ep_txt, ep_season
        r["code"] = detect_code(stem) or ""
        key = (r["hdd"], r["folder"])
        if not r["_extra"]:
            folder_videos[key] = folder_videos.get(key, 0) + 1
        for i in range(len(parts) - 1):
            parent = (r["hdd"], "/".join(parts[:i]))
            folder_subdirs.setdefault(parent, set()).add(parts[i])

    def is_container(hdd, folder):
        if folder == "":
            return True
        name = folder.split("/")[-1]
        if is_generic(name):
            return True
        return len(folder_subdirs.get((hdd, folder), ())) >= 3

    # Pass 2: decide title / series
    for r in rows:
        hdd, folder, parts = r["hdd"], r["folder"], r["_parts"]
        path_text = nfkc("/".join(parts[:-1]))
        adult = bool(r["code"])
        if not adult:
            for seg in parts[:-1]:
                s = nfkc(seg)
                if ADULT_WORD_RE.search(s) or any(w in s for w in ADULT_JP):
                    adult = True
                    break
        anime = bool(ANIME_RE.search(path_text))

        title_folder = None
        season = r["_ep_season"]
        if folder and not is_container(hdd, folder):
            fname = parts[-2]
            s = season_of(fname)
            if s is not None and len(parts) >= 3 and not is_container(hdd, "/".join(parts[:-2])):
                title_folder = parts[-3]
                season = season if season is not None else s
            elif s is not None and len(parts) >= 3:
                title_folder = fname
                season = season if season is not None else s
            else:
                title_folder = fname
        n_in_folder = folder_videos.get((hdd, folder), 0)
        series = False
        if title_folder is not None:
            # a title folder with 2+ main videos (or season folders) is a series
            if n_in_folder >= 2 or season is not None or r["_ep"] is not None:
                series = True
            title = clean_title(title_folder)
            if season is not None:
                title = re.sub(r"\s*(第\s*[0-9一二三四五六七八九十]+\s*(シーズン|期)|"
                               r"(シーズン|season)\s*[0-9]*)\s*$", "", title, flags=re.I).strip() or title
        else:
            # loose file in a container folder
            if r["_ep"] is not None and r["_ep_txt"]:
                before = nfkc(r["_stem"]).split(r["_ep_txt"])[0]
                before = clean_title(before) if before.strip() else ""
                if before:
                    series = True
                    title = before
                else:
                    title = clean_title(r["_stem"])
            else:
                title = clean_title(r["_stem"])
        if adult and r["code"] and not series:
            title = r["code"]

        r["title"] = title
        r["season"] = season if (series and season is not None) else None
        if series:
            if r["_extra"]:
                r["ep"] = "おまけ"
            elif r["_ep"] == 999:
                r["ep"] = "最終話"
            elif r["_ep"] is not None:
                r["ep"] = str(r["_ep"])
            else:
                r["ep"] = ""
        else:
            r["ep"] = ""
        r["kind"] = "series" if series else "single"

        # category
        if adult:
            cat = "アダルト"
        elif anime:
            cat = "アニメ"
        else:
            texts = [title, r["_stem"]] + list(parts[:-1])
            jp = guess_japan([t for t in texts if not is_generic(t)])
            if series:
                cat = "日本ドラマ" if jp else "海外ドラマ"
            else:
                cat = "日本映画" if jp else "海外映画"
        r["cat_auto"] = cat

        # series key and duplicate key
        r["series_key"] = (hdd + "::" + norm_key(title)) if series else ""
        if adult and r["code"]:
            dk = "code:" + r["code"]
        elif series:
            sk = norm_key(title) + "|s%s" % (r["season"] or 1)
            if r["_ep"] is not None and not r["_extra"]:
                dk = "ep:" + sk + "|" + str(r["_ep"])
            else:
                dk = "ep:" + sk + "|" + norm_key(r["_stem"])
        else:
            dk = "t:" + norm_key(title)
        r["dup_key"] = dk
        r["work_key"] = ("series:" + norm_key(title)) if series else dk
        r["flag_3d"] = 1 if THREE_D_RE.search(nfkc(r["_stem"])) else 0
        r["sub_tag"] = 1 if SUB_TAG_RE.search(nfkc(r["_stem"])) else 0

    # Series without any detectable episode numbers: keep file stem in key (already done).
    # Series-level Japan guess: use all episode names in the series for a stable answer.
    by_series = {}
    for r in rows:
        if r["kind"] == "series" and r["cat_auto"] not in ("アダルト", "アニメ"):
            by_series.setdefault(r["series_key"], []).append(r)
    for sk, items in by_series.items():
        texts = [items[0]["title"]] + [x["_stem"] for x in items]
        jp = guess_japan(texts)
        for x in items:
            x["cat_auto"] = "日本ドラマ" if jp else "海外ドラマ"

    for r in rows:
        for k in [k for k in r if k.startswith("_")]:
            del r[k]
    return rows


YEAR_RE = re.compile(r"[\(（\[]?\s*((?:19|20)\d\d)\s*年?\s*[\)）\]]?")
QUERY_NOISE_RE = re.compile(r"(デジタルリマスター(版)?\s*\d*|リマスター版|公開\d+周年記念版|劇場公開版|完全版|"
                            r"ディレクターズ・?カット(版)?|[0-9]+(st|nd|rd|th)\s*シーズン|シーズン\s*\d*|season\s*\d+)", re.I)


def tmdb_query(title):
    """(query, year or None) for a TMDb search from a cleaned title."""
    t = nfkc(title)
    year = None
    m = YEAR_RE.search(t)
    if m:
        year = int(m.group(1))
        t = t[:m.start()] + " " + t[m.end():]
    t = QUERY_NOISE_RE.sub(" ", t)
    t = re.sub(r"[「」『』【】\[\]]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -_・")
    return (t or nfkc(title)), year


def sub_info(video_name, folder_files, videos_in_folder):
    """Return (has_sub, ja) from subtitle files in the same folder."""
    stem = nfkc(video_name.rsplit(".", 1)[0]).lower()
    has, ja = 0, 0
    for f in folder_files:
        ext = ("." + f.rsplit(".", 1)[-1].lower()) if "." in f else ""
        if ext not in SUB_EXTS:
            continue
        fs = nfkc(f.rsplit(".", 1)[0]).lower()
        if fs.startswith(stem) or stem.startswith(fs) or videos_in_folder == 1:
            has = 1
            rest = fs[len(stem):] if fs.startswith(stem) else fs
            if JA_SUB_RE.search(rest) or not re.search(r"[.\-_ ](en|eng|english|ko|kor|zh|chi|chs|cht|fr|de|es)$", rest):
                ja = 1
    return has, ja
