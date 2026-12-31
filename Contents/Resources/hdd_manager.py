"""CineBox — HDD検出・管理ロジック（Step 2）

外付けHDDの検出、隠しJSON(.cinebox_id.json)による名前管理、
接続中/切断中の判定を担当するモジュール。
GUI(app.py)からは refresh_status() だけを呼べばよい。
"""
import os
import json
from datetime import date

MARKER = ".cinebox_id.json"
VOLUMES_DIR = "/Volumes"
APP_SUPPORT_DIR = os.path.expanduser("~/Library/Application Support/CineBox")
REGISTRY_FILE = os.path.join(APP_SUPPORT_DIR, "known_hdds.json")


def _boot_volume_realpath():
    return os.path.realpath("/")


def _is_external_candidate(path):
    try:
        if os.path.realpath(path) == _boot_volume_realpath():
            return False
    except Exception:
        pass
    return True


def _read_marker(full_path):
    marker_path = os.path.join(full_path, MARKER)
    if os.path.isfile(marker_path):
        try:
            with open(marker_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def list_unregistered_drives():
    """現在接続中で、まだ .cinebox_id.json が無い（＝未登録の）ドライブ一覧を返す。
    戻り値: [(volume_name, full_path), ...]"""
    return [(name, full_path) for name, full_path, marker in scan_connected_drives() if marker is None]


def register_hdd(path, custom_name):
    """指定パスのドライブに .cinebox_id.json を書き込み、カスタム名で登録する。
    アプリ内の「＋ 新しいHDDを登録」ボタンから呼ばれる
    （従来の「HDD名前登録_.command」と同じ仕組み）。
    戻り値: (成功したかどうか, メッセージ)"""
    custom_name = (custom_name or "").strip()
    if not custom_name:
        return False, "名前を入力してください。"

    # レジストリ（過去に見つかった名前）だけでなく、まだレジストリに反映されて
    # いない可能性がある「現在接続中のドライブのマーカー」も含めて重複チェックする
    existing_names = set(load_registry().keys())
    for _, _, marker in scan_connected_drives():
        if marker and marker.get("hdd_name"):
            existing_names.add(marker["hdd_name"])

    if custom_name in existing_names:
        return False, f"「{custom_name}」は既に使われている名前です。別の名前を付けてください。"

    if not os.path.isdir(path):
        return False, "ドライブが見つかりません（未接続の可能性があります）。"

    marker_path = os.path.join(path, MARKER)
    try:
        with open(marker_path, "w", encoding="utf-8") as f:
            json.dump({"hdd_name": custom_name}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return False, f"登録に失敗しました: {e}"

    return True, "OK"


def scan_connected_drives():
    """現在接続中の外付けドライブを列挙する。
    戻り値: [(volume_name, full_path, marker_data_or_None), ...]
    """
    result = []
    if not os.path.isdir(VOLUMES_DIR):
        return result
    for name in sorted(os.listdir(VOLUMES_DIR)):
        if name.startswith("."):
            continue
        full_path = os.path.join(VOLUMES_DIR, name)
        if not os.path.isdir(full_path):
            continue
        if not _is_external_candidate(full_path):
            continue
        result.append((name, full_path, _read_marker(full_path)))
    return result


def load_registry():
    if os.path.isfile(REGISTRY_FILE):
        try:
            with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_registry(registry):
    try:
        os.makedirs(APP_SUPPORT_DIR, exist_ok=True)
        with open(REGISTRY_FILE, "w", encoding="utf-8") as f:
            json.dump(registry, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def refresh_status():
    """現在の接続状況を確認し、既知HDDレジストリを更新して返す。

    レジストリ(~/Library/Application Support/CineBox/known_hdds.json)には
    過去に一度でも見つかったカスタム名を蓄積する。これにより、
    今は未接続のHDDも「知っているが未接続」として表示できる
    （＝要件の「○ move3（未接続）※データは残る」を実現する）。

    戻り値: [{"name": str, "connected": bool, "path": str|None,
              "volume_label": str|None}, ...]  （名前順）
    """
    registry = load_registry()
    connected = {}

    for volume_name, full_path, marker_data in scan_connected_drives():
        if marker_data and marker_data.get("hdd_name"):
            custom_name = marker_data["hdd_name"]
            connected[custom_name] = (volume_name, full_path)
            registry[custom_name] = {
                "last_seen": date.today().isoformat(),
                "volume_label": volume_name,
            }

    save_registry(registry)

    result = []
    for custom_name in sorted(registry.keys()):
        if custom_name in connected:
            volume_name, full_path = connected[custom_name]
            result.append({
                "name": custom_name,
                "connected": True,
                "path": full_path,
                "volume_label": volume_name,
            })
        else:
            result.append({
                "name": custom_name,
                "connected": False,
                "path": None,
                "volume_label": registry[custom_name].get("volume_label"),
            })
    return result
