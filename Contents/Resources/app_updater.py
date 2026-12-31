# -*- coding: utf-8 -*-
"""CineBox アプリ本体の更新（新しい版のZIPを選んで入れ替える）。

・入れ替えるのは「アプリのプログラム」だけ（Resources の .py と icon.icns、launcher、Info.plist）。
・保存データ（~/Library/Application Support/CineBox/ の中身）には一切触れない。
・入れ替える前に、今のプログラムを app_backup フォルダに控える（データ置き場の中に作る）。
・途中で失敗したら、控えから元に戻す。
・通信しない（インターネットから取ってこない）。無料のまま。
"""
import os, re, sys, time, shutil, zipfile, stat

MAX_FILE = 30 * 1024 * 1024
RES_ALLOWED = re.compile(r"^[A-Za-z0-9_]+\.py$")
EXTRA_ALLOWED = {"icon.icns"}
MARK = "CineBox.app/Contents/"


class UpdateError(Exception):
    pass


def data_dir():
    return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "CineBox")


def bundle_contents():
    """今動いているアプリの Contents フォルダ（Resources の1つ上）"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parse_version(text):
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums) or (0,)


def _read_const(src, name):
    m = re.search(r"^%s\s*=\s*[\"']([^\"']*)[\"']" % name, src, re.M)
    return m.group(1) if m else ""


def inspect_zip(zip_path):
    """ZIPを調べて、入れ替える内容を返す。おかしければ UpdateError。"""
    if not zipfile.is_zipfile(zip_path):
        raise UpdateError("ZIPファイルとして読めませんでした。CineBoxの配布ZIP（CineBox_v○.zip）を選んでください。")
    with zipfile.ZipFile(zip_path) as z:
        files = {}
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if info.is_dir() or MARK not in name:
                continue
            rel = name.split(MARK, 1)[1]
            if rel.startswith("/") or ".." in rel.split("/"):
                raise UpdateError("ZIPの中に危険なパスがあります: " + name)
            if info.file_size > MAX_FILE:
                raise UpdateError("大きすぎるファイルがあります: " + name)
            files[rel] = info
        if "Resources/app.py" not in files:
            raise UpdateError("このZIPの中に CineBox.app が見つかりません（Contents/Resources/app.py がありません）。")
        plan = []   # (相対パス, bytes, 実行権限か)
        for rel, info in sorted(files.items()):
            parts = rel.split("/")
            ok = False
            if parts[0] == "Resources" and len(parts) == 2 and (RES_ALLOWED.match(parts[1]) or parts[1] in EXTRA_ALLOWED):
                ok = True
            elif rel in ("MacOS/launcher", "Info.plist"):
                ok = True
            if not ok:
                continue
            data = z.read(info)
            if rel.endswith(".py"):
                try:
                    compile(data.decode("utf-8"), rel, "exec")
                except Exception as e:
                    raise UpdateError("ZIPの中の %s に文法エラーがあります（更新を中止しました）: %s" % (rel, e))
            plan.append((rel, data, rel == "MacOS/launcher"))
        app_src = dict((r, d) for r, d, _ in plan)["Resources/app.py"].decode("utf-8")
        return {
            "version": _read_const(app_src, "APP_VERSION"),
            "build": _read_const(app_src, "APP_BUILD_TAG"),
            "plan": plan,
        }


def current_version():
    src = ""
    try:
        with open(os.path.join(bundle_contents(), "Resources", "app.py"), encoding="utf-8") as fh:
            src = fh.read()
    except OSError:
        pass
    return _read_const(src, "APP_VERSION"), _read_const(src, "APP_BUILD_TAG")


def apply_update(info, contents=None, backup_root=None):
    """入れ替えを実行。成功したら控えのフォルダ名を返す。失敗したら元に戻して UpdateError。"""
    contents = contents or bundle_contents()
    if not os.path.isdir(os.path.join(contents, "Resources")):
        raise UpdateError("アプリの場所が見つかりません: " + contents)
    probe = os.path.join(contents, "Resources", ".cinebox_write_test")
    try:
        with open(probe, "w") as fh:
            fh.write("x")
        os.remove(probe)
    except OSError as e:
        raise UpdateError("アプリの中に書き込めません（CineBox.app が読み取り専用の場所にあるかもしれません）: %s" % e)

    cur_v, _ = current_version()
    backup_root = backup_root or os.path.join(data_dir(), "app_backup")
    backup = os.path.join(backup_root, "v%s_%s" % (cur_v or "unknown", time.strftime("%Y%m%d_%H%M%S")))
    os.makedirs(backup, exist_ok=True)

    targets = [rel for rel, _, _ in info["plan"]]
    existed = {}
    for rel in targets:                       # 1) 今のプログラムを控える
        p = os.path.join(contents, *rel.split("/"))
        existed[rel] = os.path.exists(p)
        if existed[rel]:
            d = os.path.join(backup, *rel.split("/"))
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(p, d)

    done = []
    try:
        for rel, data, exe in info["plan"]:   # 2) 新しい物を一時ファイルに書いて、1つずつ置き換える
            p = os.path.join(contents, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".new"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.chmod(tmp, 0o755 if exe else 0o644)
            os.replace(tmp, p)
            done.append(rel)
        shutil.rmtree(os.path.join(contents, "Resources", "__pycache__"), ignore_errors=True)
    except Exception as e:                    # 3) 失敗 → 控えから戻す
        for rel in done:
            p = os.path.join(contents, *rel.split("/"))
            b = os.path.join(backup, *rel.split("/"))
            try:
                if existed.get(rel) and os.path.exists(b):
                    shutil.copy2(b, p)
                elif not existed.get(rel) and os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        for rel in targets:
            try:
                os.remove(os.path.join(contents, *rel.split("/")) + ".new")
            except OSError:
                pass
        raise UpdateError("入れ替えに失敗したので、元に戻しました: %s" % e)
    return backup


def restart_command(contents=None):
    """アプリを閉じた後に起動し直すためのシェル命令（1秒待ってから開く）"""
    contents = contents or bundle_contents()
    app = os.path.dirname(contents)
    if app.endswith(".app"):
        return ["/bin/sh", "-c", 'sleep 1; /usr/bin/open -n "$1"', "sh", app]
    return None
