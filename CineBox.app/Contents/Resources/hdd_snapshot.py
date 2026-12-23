"""CineBox — HDD変化検知（前回スキャンとの差分＝追加/削除ファイルの検出）

HDDごとに「前回起動時にスキャンして見つかったファイル一覧（rel_path基準）」を
~/Library/Application Support/CineBox/hdd_snapshots.json に保存しておき、
次回起動時のスキャン結果と比較することで、増えたファイル・消えたファイルを検出する。

【重要な仕様】
・初めてスキャンするHDD（スナップショットがまだ無い）は、比較対象が無いため
  差分報告はせず、今回の結果をそのままベースラインとして保存するだけにする
  （さもないと「既存の全ファイルが新規追加された」という誤った報告になる）。
・比較対象はrel_path（HDDルートからの相対パス、NFC正規化済み）。
  file_scanner側でCineBox上からリネームした場合も、ディスク上では
  実際に別のパスになるため、「削除＋追加」として現れる（仕様として許容する）。
・接続されていないHDDは今回スキャンできていないため、差分判定の対象外
  （前回のスナップショットはそのまま保持し、次に接続された時に比較する）。
"""
import os
import json
from datetime import datetime

APP_SUPPORT_DIR = os.path.expanduser("~/Library/Application Support/CineBox")
SNAPSHOT_PATH = os.path.join(APP_SUPPORT_DIR, "hdd_snapshots.json")


def _load():
    if not os.path.isfile(SNAPSHOT_PATH):
        return {}
    try:
        with open(SNAPSHOT_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(snapshots):
    try:
        os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
        with open(SNAPSHOT_PATH, "w", encoding="utf-8") as f:
            json.dump(snapshots, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _current_rel_paths_by_hdd(data):
    """file_scanner.scan_all()の戻り値(data)から、
    HDD名 → その中で見つかった全ファイルのrel_pathの集合、を作る。"""
    by_hdd = {}
    for items in data.values():
        for item in items:
            hdd = item.get("hdd")
            rel = item.get("rel_path")
            if not hdd or not rel:
                continue
            by_hdd.setdefault(hdd, set()).add(rel)
    return by_hdd


def detect_and_update(data, hdd_status):
    """今回のスキャン結果(data)を、接続中HDDについて前回スナップショットと比較する。

    戻り値: {hdd_name: {"added": [rel_path, ...], "removed": [rel_path, ...]}}
            変化があったHDDのみを含む（初回スキャンのHDDや変化なしは含まれない）。
    比較後は必ず今回の結果を新しいベースラインとして保存し直す。
    """
    snapshots = _load()
    current_by_hdd = _current_rel_paths_by_hdd(data)
    connected_names = {h["name"] for h in hdd_status if h.get("connected")}

    changes = {}
    for hdd_name in connected_names:
        current_set = current_by_hdd.get(hdd_name, set())
        prev_entry = snapshots.get(hdd_name)

        if prev_entry is not None:
            prev_set = set(prev_entry.get("rel_paths") or [])
            added = sorted(current_set - prev_set)
            removed = sorted(prev_set - current_set)
            if added or removed:
                changes[hdd_name] = {"added": added, "removed": removed}

        snapshots[hdd_name] = {
            "rel_paths": sorted(current_set),
            "scanned_at": datetime.now().isoformat(timespec="seconds"),
        }

    _save(snapshots)
    return changes


# ── 「前回のスキャンから増えた作品」の保存 ─────────────────────
# スナップショット自体は起動のたびに上書きされるため、「増えた作品」の一覧は
# 別ファイルに残しておく（増えた時だけ更新し、増えていない起動では前回分を保持する）。
NEW_WORKS_PATH = os.path.join(APP_SUPPORT_DIR, "new_works.json")


def load_new_works():
    """戻り値: {"scanned_at": 日時, "works": [ {...}, ... ]}（無ければ空dict）"""
    if not os.path.isfile(NEW_WORKS_PATH):
        return {}
    try:
        with open(NEW_WORKS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_new_works(works):
    try:
        os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
        with open(NEW_WORKS_PATH, "w", encoding="utf-8") as f:
            json.dump({"scanned_at": datetime.now().isoformat(timespec="seconds"),
                       "works": works}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
