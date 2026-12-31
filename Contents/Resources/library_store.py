# -*- coding: utf-8 -*-
"""CineBox — 前回の検索結果の保存・消した作品の記録・HDDの表示名

すべて ~/Library/Application Support/CineBox/ に保存する（アプリの外。更新しても消えない）。
・library_cache.json … HDDごとの「前回の検索結果」。起動時はこれを読むだけで、HDDは検索しない。
・hidden_works.json  … 「消去」した作品の記録（次の検索でも再登録しない。ここから戻せる）。
・hdd_aliases.json   … HDDの表示名（中の名前＝記号は変えない）。
HDDには一切書き込まない。
"""
import os
import json
import time

APP_SUPPORT_DIR = os.path.expanduser("~/Library/Application Support/CineBox")
CACHE_PATH = os.path.join(APP_SUPPORT_DIR, "library_cache.json")
HIDDEN_PATH = os.path.join(APP_SUPPORT_DIR, "hidden_works.json")
ALIAS_PATH = os.path.join(APP_SUPPORT_DIR, "hdd_aliases.json")


def _paths():
    """テストでHOMEを差し替えても追従できるよう、呼ぶたびに求める"""
    base = os.path.expanduser("~/Library/Application Support/CineBox")
    return (base, os.path.join(base, "library_cache.json"),
            os.path.join(base, "hidden_works.json"), os.path.join(base, "hdd_aliases.json"))


def _read(path, default):
    if not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except Exception:
        return default


def _write(path, obj):
    """途中で止まっても元のファイルを壊さないよう、一時ファイルに書いてから置き換える。
    失敗したら例外を投げる（呼ぶ側が画面にエラー全文を出す）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=list)
    os.replace(tmp, path)


# ── HDDの表示名 ───────────────────────────────────────
def load_aliases():
    return _read(_paths()[3], {})


def check_alias(hdd_name, alias, all_hdd_names, aliases=None):
    """表示名が使えるか調べる。戻り値: (ok, メッセージ)。
    ほかのHDDの表示名・ほかのHDDの元の名前と同じ名前は使えない。"""
    alias = (alias or "").strip()
    if not alias:
        return True, ""
    aliases = load_aliases() if aliases is None else aliases
    for other in all_hdd_names:
        if other == hdd_name:
            continue
        shown = aliases.get(other) or other
        if alias == shown or alias == other:
            return False, f"「{alias}」は、別のHDD（{other}）で使われています。別の名前にしてください。"
    return True, ""


def set_alias(hdd_name, alias, all_hdd_names):
    """表示名を保存する（空にすると元の名前に戻る）。戻り値: (ok, メッセージ)"""
    aliases = load_aliases()
    ok, msg = check_alias(hdd_name, alias, all_hdd_names, aliases)
    if not ok:
        return False, msg
    alias = (alias or "").strip()
    if alias:
        aliases[hdd_name] = alias
    else:
        aliases.pop(hdd_name, None)
    _write(_paths()[3], aliases)
    return True, "OK"


# ── 消した作品 ────────────────────────────────────────
def load_hidden():
    return _read(_paths()[2], {})


def hide(key, entry):
    h = load_hidden()
    entry = dict(entry)
    entry["hidden_at"] = time.strftime("%Y-%m-%d %H:%M")
    h[key] = entry
    _write(_paths()[2], h)


def unhide(key):
    h = load_hidden()
    entry = h.pop(key, None)
    _write(_paths()[2], h)
    return entry


# ── 前回の検索結果 ────────────────────────────────────
def load_cache():
    return _read(_paths()[1], {"version": 1, "hdds": {}})


def has_cache(hdd_name):
    return hdd_name in (load_cache().get("hdds") or {})


def save_hdds(data, hdd_status, names):
    """data（{タブ: [作品...]}）のうち、namesのHDDの分だけを保存し直す。
    ほかのHDD（未接続のHDDを含む）の保存内容はそのまま残す。"""
    cache = load_cache()
    cache.setdefault("hdds", {})
    roots = {h["name"]: h.get("path") for h in hdd_status}
    for name in names:
        tabs = {}
        for tab, items in data.items():
            mine = [it for it in items if it.get("hdd") == name]
            if mine:
                tabs[tab] = mine
        cache["hdds"][name] = {"root": roots.get(name), "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                               "tabs": tabs}
    _write(_paths()[1], cache)


def _rebase(item, old_root, new_root):
    def swap(p):
        if isinstance(p, str) and old_root and p.startswith(old_root):
            return new_root + p[len(old_root):]
        return p
    item["path"] = swap(item.get("path"))
    for ep in item.get("episode_files") or []:
        ep["path"] = swap(ep.get("path"))


def load_data(hdd_status, base_tabs):
    """接続中のHDDの「前回の検索結果」を読んで {タブ: [作品...]} にする。HDDは検索しない。
    HDDの場所（/Volumes/…）が前回と変わっていたら、パスだけ直す。"""
    cache = (load_cache().get("hdds") or {})
    result = {t: [] for t in base_tabs}
    for h in hdd_status:
        if not h.get("connected"):
            continue
        entry = cache.get(h["name"])
        if not entry:
            continue
        for tab, items in (entry.get("tabs") or {}).items():
            if tab not in result:
                result[tab] = []
            for it in items:
                if entry.get("root") and h.get("path") and entry["root"] != h["path"]:
                    _rebase(it, entry["root"], h["path"])
                result[tab].append(it)
    return result
