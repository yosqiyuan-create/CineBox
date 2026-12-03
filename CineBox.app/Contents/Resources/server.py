# -*- coding: utf-8 -*-
"""CINE BOX by Urushihara - local web app for Mac (stage 2).

Reads HDDs only (never writes, moves or deletes on them).
Data, settings (TMDb key) and posters are kept on this Mac only:
~/Library/Application Support/CineBox/
"""
import argparse
import hashlib
import secrets
import socket
import csv
import datetime
import difflib
import io
import json
import os
import platform
import plistlib
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from classifier import (CATS, VIDEO_EXTS, SUB_EXTS, classify_all, norm_key,  # noqa: E402
                        sub_info, tmdb_query)

VERSION = "2.3.0"
VOLUMES_ROOT = os.environ.get("CINEBOX_VOLUMES", "/Volumes")
TMDB_API = os.environ.get("CINEBOX_TMDB_API", "https://api.themoviedb.org/3")
TMDB_IMG = os.environ.get("CINEBOX_TMDB_IMG", "https://image.tmdb.org/t/p/w342")
TMDB_THUMB = os.environ.get("CINEBOX_TMDB_THUMB", "https://image.tmdb.org/t/p/w154")
DMM_API = os.environ.get("CINEBOX_DMM_API", "https://api.dmm.com/affiliate/v3")
DMM_INTERVAL = float(os.environ.get("CINEBOX_DMM_INTERVAL", "1.0"))   # seconds between DMM calls
SKIP_DIRS = {"$recycle.bin", "system volume information", ".spotlight-v100", ".trashes",
             ".fseventsd", ".temporaryitems", ".documentrevisions-v100", "recycler",
             "$extend", "found.000", "lost+found"}

DB_PATH = None
DATA_DIR = ""
DB_LOCK = threading.Lock()
SERVER = None
# One background job at a time: scan / tmdb / probe
STATE = {"running": False, "job": "", "letter": "", "phase": "", "found": 0, "done": 0, "total": 0,
         "cancel": False, "message": "", "error": "", "scanning": False}

# ---------------------------------------------------------------- log & errors
LOG_LOCK = threading.Lock()
LOG_LINES = []
LOG_SEQ = [0]
ERRORS = []


def log(msg, level="info"):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    with LOG_LOCK:
        LOG_SEQ[0] += 1
        LOG_LINES.append((LOG_SEQ[0], line, level))
        if len(LOG_LINES) > 1000:
            del LOG_LINES[:len(LOG_LINES) - 1000]


def record_error(where, exc_or_msg, detail=None):
    if isinstance(exc_or_msg, BaseException):
        message = "%s: %s" % (type(exc_or_msg).__name__, exc_or_msg)
        detail = detail or "".join(traceback.format_exception(
            type(exc_or_msg), exc_or_msg, exc_or_msg.__traceback__))
    else:
        message = str(exc_or_msg)
    with LOG_LOCK:
        ERRORS.append({"id": (ERRORS[-1]["id"] + 1) if ERRORS else 1,
                       "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "where": where, "message": message, "detail": detail or ""})
        if len(ERRORS) > 50:
            del ERRORS[0]
    log("ERROR [%s] %s\n%s" % (where, message, detail or ""), level="error")


def environment_text():
    mac = platform.mac_ver()[0]
    return "CineBox %s / macOS %s / Python %s (%s) / ffprobe: %s / data: %s" % (
        VERSION, mac or platform.platform(), platform.python_version(), sys.executable,
        find_ffprobe() or "none", DATA_DIR)


def _thread_excepthook(args):
    record_error("thread " + getattr(args.thread, "name", "?"), args.exc_value)


if hasattr(threading, "excepthook"):
    threading.excepthook = _thread_excepthook


class UserError(Exception):
    """A message for the user (not a program error): shown as a notice, not as a crash report."""


def nfc(s):
    return unicodedata.normalize("NFC", s)


def now_text():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- settings (kept on this Mac only)
def settings_path():
    return os.path.join(DATA_DIR, "settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


FEATURE_DEFAULTS = {"feature_backup": True, "feature_meta_filter": True, "feature_remote": False}
SECRET_KEYS = ("tmdb_key", "dmm_api_id", "dmm_affiliate_id", "remote_pass_hash", "remote_pass_salt")


def feature(name):
    v = load_settings().get(name)
    return FEATURE_DEFAULTS.get(name, False) if v is None else bool(v)


def save_settings(d):
    tmp = settings_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, settings_path())
    try:
        os.chmod(settings_path(), 0o600)
    except OSError:
        pass


# ---------------------------------------------------------------- database
def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


FILE_COLS = ["hdd", "rel", "name", "folder", "size", "mtime", "cat_auto", "title", "season", "ep", "code",
             "kind", "series_key", "dup_key", "work_key", "flag_3d", "has_sub", "sub_ja", "added_scan"]


def init_db():
    with DB_LOCK:
        con = db()
        con.executescript("""
        CREATE TABLE IF NOT EXISTS hdds(
            id TEXT PRIMARY KEY, letter TEXT UNIQUE, name TEXT, fs TEXT,
            total INTEGER, last_scan TEXT, file_count INTEGER DEFAULT 0, used INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS files(
            hdd TEXT, rel TEXT, name TEXT, folder TEXT, size INTEGER, mtime REAL,
            cat_auto TEXT, title TEXT, season INTEGER, ep TEXT, code TEXT, kind TEXT,
            series_key TEXT, dup_key TEXT, dup_count INTEGER DEFAULT 1, dup_where TEXT DEFAULT '',
            PRIMARY KEY(hdd, rel));
        CREATE TABLE IF NOT EXISTS overrides(
            kind TEXT, key TEXT, cat TEXT, size INTEGER DEFAULT 0, mtime REAL DEFAULT 0,
            PRIMARY KEY(kind, key));
        CREATE TABLE IF NOT EXISTS tmdb(
            work_key TEXT PRIMARY KEY, query TEXT, status TEXT, media TEXT, tmdb_id INTEGER,
            title TEXT, original_title TEXT, year TEXT, genres TEXT, overview TEXT, rating REAL,
            poster TEXT, cat TEXT, updated TEXT);
        CREATE TABLE IF NOT EXISTS probe(
            hdd TEXT, rel TEXT, size INTEGER, mtime REAL, status TEXT, width INTEGER, height INTEGER,
            duration REAL, bitrate INTEGER, vcodec TEXT, acodec TEXT, PRIMARY KEY(hdd, rel));
        CREATE TABLE IF NOT EXISTS marks(
            work_key TEXT PRIMARY KEY, watched INTEGER DEFAULT 0, favorite INTEGER DEFAULT 0);
        """)
        # stage 1 -> stage 2 migration
        have = {r[1] for r in con.execute("PRAGMA table_info(files)")}
        for col, typ in (("work_key", "TEXT"), ("flag_3d", "INTEGER DEFAULT 0"), ("has_sub", "INTEGER DEFAULT 0"),
                         ("sub_ja", "INTEGER DEFAULT 0"), ("added_scan", "INTEGER DEFAULT 1")):
            if col not in have:
                con.execute("ALTER TABLE files ADD COLUMN %s %s" % (col, typ))
        tcols = {r[1] for r in con.execute("PRAGMA table_info(tmdb)")}
        for col, typ in (("source", "TEXT DEFAULT 'tmdb'"), ("actress", "TEXT"), ("maker", "TEXT"),
                         ("label", "TEXT"), ("confirmed", "INTEGER DEFAULT 0")):
            if col not in tcols:
                con.execute("ALTER TABLE tmdb ADD COLUMN %s %s" % (col, typ))
        hcols = {r[1] for r in con.execute("PRAGMA table_info(hdds)")}
        if "scan_no" not in hcols:
            con.execute("ALTER TABLE hdds ADD COLUMN scan_no INTEGER DEFAULT 0")
            con.execute("UPDATE hdds SET scan_no=1 WHERE last_scan IS NOT NULL")
        for ix in ("CREATE INDEX IF NOT EXISTS ix_files_dup ON files(dup_key)",
                   "CREATE INDEX IF NOT EXISTS ix_files_series ON files(series_key)",
                   "CREATE INDEX IF NOT EXISTS ix_files_work ON files(work_key)"):
            con.execute(ix)
        # fill work_key etc. for rows made by stage 1
        old = con.execute("SELECT DISTINCT hdd FROM files WHERE work_key IS NULL").fetchall()
        for h in old:
            rows = [{"hdd": r["hdd"], "rel": r["rel"], "size": r["size"], "mtime": r["mtime"]}
                    for r in con.execute("SELECT hdd, rel, size, mtime FROM files WHERE hdd=?", (h["hdd"],))]
            classify_all(rows)
            con.executemany("UPDATE files SET work_key=?, flag_3d=?, has_sub=? WHERE hdd=? AND rel=?",
                            [(r["work_key"], r["flag_3d"], r["sub_tag"], r["hdd"], r["rel"]) for r in rows])
            log("stage 1 data updated for stage 2 (%d files)" % len(rows))
        con.commit()
        con.close()


# ---------------------------------------------------------------- volumes
def diskutil_info(path):
    try:
        out = subprocess.run(["diskutil", "info", "-plist", path], capture_output=True, timeout=15)
        if out.returncode == 0:
            return plistlib.loads(out.stdout)
    except Exception:
        pass
    return {}


def list_volumes():
    vols = []
    try:
        names = sorted(os.listdir(VOLUMES_ROOT))
    except OSError:
        names = []
    for n in names:
        if n.startswith("."):
            continue
        p = os.path.join(VOLUMES_ROOT, n)
        try:
            if os.path.islink(p) and os.path.realpath(p) == "/":
                continue
            if not os.path.isdir(p):
                continue
        except OSError:
            continue
        info = diskutil_info(p)
        if info.get("Internal") and info.get("MountPoint") == "/":
            continue
        fs = (info.get("FilesystemType") or info.get("FilesystemName") or "").lower()
        vid = info.get("VolumeUUID") or info.get("DiskUUID") or ""
        total = info.get("TotalSize") or info.get("Size") or 0
        if not vid:
            vid = "name:%s:%s" % (nfc(n), total)
        writable = info.get("WritableVolume")
        if writable is None:
            writable = os.access(p, os.W_OK)
        vols.append({"id": vid, "name": nfc(n), "path": p, "fs": fs or "?", "total": int(total or 0),
                     "free": int(info.get("FreeSpace") or info.get("APFSContainerFree") or 0),
                     "writable": bool(writable)})
    return vols


def registered():
    with DB_LOCK:
        con = db()
        rows = [dict(r) for r in con.execute("SELECT * FROM hdds ORDER BY letter")]
        con.close()
    return rows


def find_mount(hdd_id):
    for v in list_volumes():
        if v["id"] == hdd_id:
            return v
    return None


def file_path(hdd_id, rel):
    vol = find_mount(hdd_id)
    if not vol:
        return None
    return os.path.join(vol["path"], *rel.split("/"))


# ---------------------------------------------------------------- jobs
def start_job(job, target, *args):
    if STATE["running"]:
        raise UserError("ほかの作業(%s)が動いています。終わってからもう一度押してください" %
                        {"scan": "スキャン", "tmdb": "TMDb照合", "dmm": "DMM照合", "probe": "画質の調査", "refetch": "画像と出演者の取り直し"}.get(STATE["job"], STATE["job"]))
    STATE.update(running=True, job=job, scanning=(job == "scan"), letter="", phase="準備中", found=0,
                 done=0, total=0, cancel=False, message="", error="")

    def run():
        try:
            target(*args)
        except UserError as e:
            STATE["error"] = str(e)
            log(str(e), level="warn")
        except Exception as e:
            STATE["error"] = str(e)
            record_error({"scan": "スキャン", "tmdb": "TMDb照合", "dmm": "DMM照合", "probe": "画質の調査", "refetch": "画像と出演者の取り直し"}.get(job, job), e)
        finally:
            STATE.update(running=False, scanning=False, phase="", cancel=False)
    threading.Thread(target=run, name=job, daemon=True).start()


# ---------------------------------------------------------------- scanning
def walk_videos(root):
    """Yield (rel, size, mtime, has_sub, sub_ja) for every video under root."""
    stack = [""]
    while stack:
        if STATE["cancel"]:
            return
        rel_dir = stack.pop()
        full = os.path.join(root, rel_dir) if rel_dir else root
        STATE["phase"] = "ファイルを探しています " + (rel_dir[-60:] if rel_dir else "")
        try:
            entries = list(os.scandir(full))
        except OSError as e:
            log("読めないフォルダを飛ばしました %r: %s" % (full, e), level="warn")
            continue
        names = [nfc(e.name) for e in entries]
        videos = []
        for e in entries:
            name = e.name
            if name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if name.lower() not in SKIP_DIRS:
                        stack.append((rel_dir + "/" + name) if rel_dir else name)
                elif e.is_file(follow_symlinks=False):
                    if os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                        st = e.stat(follow_symlinks=False)
                        videos.append((nfc(name), st.st_size, st.st_mtime))
            except OSError as ex:
                log("読めないファイルを飛ばしました %r: %s" % (name, ex), level="warn")
        for name, size, mt in videos:
            has, ja = sub_info(name, names, len(videos))
            STATE["found"] += 1
            yield nfc((rel_dir + "/" + name) if rel_dir else name), size, mt, has, ja


def recompute_duplicates(con):
    con.execute("UPDATE files SET dup_count=1, dup_where=''")
    groups = con.execute("SELECT dup_key, COUNT(*) c FROM files GROUP BY dup_key HAVING c>1").fetchall()
    letters = {r["id"]: r["letter"] for r in con.execute("SELECT id, letter FROM hdds")}
    for g in groups:
        cnt = {}
        for r in con.execute("SELECT hdd FROM files WHERE dup_key=?", (g["dup_key"],)):
            L = letters.get(r["hdd"], "?")
            cnt[L] = cnt.get(L, 0) + 1
        where = "、".join("%s×%d" % (k, cnt[k]) for k in sorted(cnt))
        con.execute("UPDATE files SET dup_count=?, dup_where=? WHERE dup_key=?", (g["c"], where, g["dup_key"]))


def do_scan(hdd_id):
    reg = [r for r in registered() if r["id"] == hdd_id]
    if not reg:
        raise UserError("登録されていないHDDです")
    vol = find_mount(hdd_id)
    if not vol:
        raise UserError("HDD %s がつながっていません" % reg[0]["letter"])
    L = reg[0]["letter"]
    STATE["letter"] = L
    log("スキャン開始 %s %s" % (L, vol["path"]))
    found = list(walk_videos(vol["path"]))
    if STATE["cancel"]:
        STATE["message"] = "スキャンを中止しました(前回の結果はそのままです)"
        log(STATE["message"])
        return
    STATE["phase"] = "分類しています"
    rows = [{"hdd": hdd_id, "rel": rel, "size": size, "mtime": mt, "has_sub": hs, "sub_ja": ja}
            for rel, size, mt, hs, ja in found]
    classify_all(rows)
    STATE["phase"] = "保存しています"
    with DB_LOCK:
        con = db()
        scan_no = (con.execute("SELECT scan_no FROM hdds WHERE id=?", (hdd_id,)).fetchone()[0] or 0) + 1
        old = {r["rel"]: (r["size"], r["mtime"], r["added_scan"]) for r in
               con.execute("SELECT rel, size, mtime, added_scan FROM files WHERE hdd=?", (hdd_id,))}
        new_rels = {r["rel"] for r in rows}
        gone = {}
        for rel, (sz, mt, added) in old.items():
            if rel not in new_rels:
                gone[(sz, int(mt))] = (rel, added)
        for r in rows:
            if r["rel"] in old:
                r["added_scan"] = old[r["rel"]][2] or 1
                continue
            src = gone.get((r["size"], int(r["mtime"])))
            if src:        # moved or renamed: keep manual choice, probe data and "new" state
                r["added_scan"] = src[1] or 1
                ov = con.execute("SELECT cat FROM overrides WHERE kind='file' AND key=?",
                                 (hdd_id + "::" + src[0],)).fetchone()
                if ov:
                    con.execute("INSERT OR REPLACE INTO overrides(kind,key,cat) VALUES('file',?,?)",
                                (hdd_id + "::" + r["rel"], ov["cat"]))
                con.execute("UPDATE OR IGNORE probe SET rel=? WHERE hdd=? AND rel=?", (r["rel"], hdd_id, src[0]))
            else:
                r["added_scan"] = scan_no
        for r in rows:
            if r.get("sub_tag") and not r.get("has_sub"):
                r["sub_ja"] = 1          # 「字幕版」 in the name = Japanese subtitles
            r["has_sub"] = 1 if (r.get("has_sub") or r.get("sub_tag")) else 0
        con.execute("DELETE FROM files WHERE hdd=?", (hdd_id,))
        con.executemany(
            "INSERT INTO files(%s) VALUES(%s)" % (",".join(FILE_COLS), ",".join("?" * len(FILE_COLS))),
            [tuple(r.get(c) for c in FILE_COLS) for r in rows])
        con.execute("DELETE FROM probe WHERE hdd=? AND rel NOT IN (SELECT rel FROM files WHERE hdd=?)",
                    (hdd_id, hdd_id))
        recompute_duplicates(con)
        con.execute("UPDATE hdds SET last_scan=?, file_count=?, used=?, name=?, fs=?, total=?, scan_no=? WHERE id=?",
                    (now_text(), len(rows), sum(r["size"] for r in rows), vol["name"], vol["fs"], vol["total"],
                     scan_no, hdd_id))
        con.commit()
        con.close()
    added = len(new_rels - set(old))
    removed = len(set(old) - new_rels)
    if old:
        STATE["message"] = "%s のスキャンが終わりました:%d件(増えた %d件/なくなった %d件)" % (L, len(rows), added, removed)
    else:
        STATE["message"] = "%s のスキャンが終わりました:%d件" % (L, len(rows))
    log(STATE["message"])


# ---------------------------------------------------------------- HTTP helper (urllib, falls back to curl)
def http_get(url, headers=None, binary=False, timeout=20):
    headers = headers or {}
    try:
        req = urllib.request.Request(url, headers=dict(headers, **{"User-Agent": "CineBox/" + VERSION}))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError("HTTP %d %s" % (e.code, body))
    except (urllib.error.URLError, ssl.SSLError) as e:
        # python.org builds sometimes lack root certificates: use macOS curl instead
        if not os.path.exists("/usr/bin/curl"):
            raise
        log("urllib failed (%s), using curl" % e, level="warn")
        cmd = ["/usr/bin/curl", "-sS", "-f", "-m", str(timeout)]
        for k, v in headers.items():
            cmd += ["-H", "%s: %s" % (k, v)]
        out = subprocess.run(cmd + [url], capture_output=True, timeout=timeout + 5)
        if out.returncode != 0:
            raise RuntimeError("curl: " + out.stderr.decode("utf-8", "replace").strip())
        data = out.stdout
    return data if binary else json.loads(data.decode("utf-8"))


# ---------------------------------------------------------------- TMDb
def tmdb_call(path, params, key):
    params = dict(params)
    headers = {"Accept": "application/json"}
    if key.startswith("eyJ") and len(key) > 60:      # v4 read access token
        headers["Authorization"] = "Bearer " + key
    else:                                            # v3 API key
        params["api_key"] = key
    return http_get(TMDB_API + path + "?" + urllib.parse.urlencode(params), headers)


def tmdb_test(key):
    tmdb_call("/configuration", {}, key)
    return True


def _similar(a, b):
    a, b = norm_key(a or ""), norm_key(b or "")
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def tmdb_pick(results, query, year, media):
    best, best_score = None, 0.0
    for i, r in enumerate(results[:10]):
        m = r.get("media_type") or media
        if m not in ("movie", "tv"):
            continue
        t = r.get("title") or r.get("name") or ""
        ot = r.get("original_title") or r.get("original_name") or ""
        sim = max(_similar(query, t), _similar(query, ot))
        d = (r.get("release_date") or r.get("first_air_date") or "")[:4]
        score = sim + (0.3 if year and d == str(year) else 0) - i * 0.02
        if sim >= 0.5 and score > best_score:
            best, best_score = dict(r, media_type=m), score
    return best


def tmdb_category(media, det):
    genres = [g.get("id") for g in det.get("genres", [])]
    lang = det.get("original_language") or ""
    countries = det.get("origin_country") or [c.get("iso_3166_1") for c in det.get("production_countries", [])]
    jp = lang == "ja" or "JP" in (countries or [])
    if 16 in genres:
        return "アニメ"
    if media == "tv":
        return "日本ドラマ" if jp else "海外ドラマ"
    return "日本映画" if jp else "海外映画"


def tmdb_match_one(work_key, title, kind, key):
    query, year = tmdb_query(title)
    picked = None
    if kind == "series":
        res = tmdb_call("/search/tv", {"query": query, "language": "ja-JP"}, key).get("results", [])
        picked = tmdb_pick(res, query, year, "tv")
    else:
        p = {"query": query, "language": "ja-JP"}
        if year:
            p["year"] = year
        res = tmdb_call("/search/movie", p, key).get("results", [])
        picked = tmdb_pick(res, query, year, "movie")
        if not picked and year:
            res = tmdb_call("/search/movie", {"query": query, "language": "ja-JP"}, key).get("results", [])
            picked = tmdb_pick(res, query, year, "movie")
    if not picked:
        res = tmdb_call("/search/multi", {"query": query, "language": "ja-JP"}, key).get("results", [])
        picked = tmdb_pick(res, query, year, None)
    if not picked:
        return {"work_key": work_key, "query": query, "status": "none"}
    media = picked["media_type"]
    det = tmdb_call("/%s/%d" % (media, picked["id"]), {"language": "ja-JP", "append_to_response": "credits"}, key)
    return tmdb_record(work_key, query, media, picked["id"], det)


def save_image(url, fname):
    dest = os.path.join(DATA_DIR, "posters", fname)
    if not os.path.exists(dest):
        try:
            img = http_get(url, binary=True)
            with open(dest + ".tmp", "wb") as fh:
                fh.write(img)
            os.replace(dest + ".tmp", dest)
        except Exception as e:
            log("画像を取得できませんでした %s: %s" % (fname, e), level="warn")
    return fname if os.path.exists(dest) else ""


def tmdb_record(work_key, query, media, tid, det):
    poster = save_image(TMDB_IMG + det["poster_path"], "%s_%d.jpg" % (media, tid)) if det.get("poster_path") else ""
    date = det.get("release_date") or det.get("first_air_date") or ""
    return {"work_key": work_key, "query": query, "status": "ok", "media": media, "tmdb_id": tid, "source": "tmdb",
            "title": det.get("title") or det.get("name") or "",
            "original_title": det.get("original_title") or det.get("original_name") or "",
            "year": date[:4], "genres": "・".join(g.get("name", "") for g in det.get("genres", [])),
            "overview": det.get("overview") or "", "rating": det.get("vote_average") or 0,
            "poster": poster, "cat": tmdb_category(media, det),
            "actress": "・".join(c.get("name", "") for c in ((det.get("credits") or {}).get("cast") or [])[:12] if c.get("name"))}


TMDB_FIELDS = ["work_key", "query", "status", "media", "tmdb_id", "title", "original_title", "year", "genres",
               "overview", "rating", "poster", "cat", "updated", "source", "actress", "maker", "label", "confirmed"]


def is_confirmed(work_key):
    with DB_LOCK:
        con = db()
        r = con.execute("SELECT confirmed FROM tmdb WHERE work_key=?", (work_key,)).fetchone()
        con.close()
    return bool(r and r["confirmed"])


def save_tmdb(row, force=False):
    """Save match info. A record the user confirmed is never replaced by automatic matching."""
    if not force and is_confirmed(row["work_key"]):
        return False
    row = dict(row, updated=now_text())
    row.setdefault("source", "tmdb")
    row.setdefault("confirmed", 0)
    with DB_LOCK:
        con = db()
        con.execute("INSERT OR REPLACE INTO tmdb(%s) VALUES(%s)" % (",".join(TMDB_FIELDS), ",".join("?" * len(TMDB_FIELDS))),
                    tuple(row.get(f) for f in TMDB_FIELDS))
        con.commit()
        con.close()
    return True


def do_tmdb(redo):
    key = (load_settings().get("tmdb_key") or "").strip()
    if not key:
        raise UserError("TMDbのAPIキーが入っていません。「設定」で入れてください")
    os.makedirs(os.path.join(DATA_DIR, "posters"), exist_ok=True)
    with DB_LOCK:
        con = db()
        # one search per work; adult works are never sent to TMDb
        works = con.execute(
            "SELECT f.work_key, MIN(f.title) title, MAX(f.kind) kind FROM files f "
            "LEFT JOIN tmdb t ON t.work_key=f.work_key "
            "WHERE f.work_key IS NOT NULL AND f.cat_auto<>'アダルト' AND f.code='' "
            "AND NOT EXISTS(SELECT 1 FROM overrides o WHERE o.cat='アダルト' AND "
            "((o.kind='file' AND o.key=f.hdd||'::'||f.rel) OR (o.kind='series' AND o.key=f.series_key))) "
            "AND COALESCE(t.confirmed,0)=0 "
            + ("" if redo else "AND (t.status IS NULL OR t.status='error') ") +
            "GROUP BY f.work_key ORDER BY title").fetchall()
        con.close()
    STATE["total"] = len(works)
    ok = none = err = 0
    log("TMDb照合を始めます:%d作品" % len(works))
    for w in works:
        if STATE["cancel"]:
            break
        STATE["phase"] = "照合中:" + (w["title"] or "")[:40]
        try:
            row = tmdb_match_one(w["work_key"], w["title"], w["kind"], key)
            if row["status"] == "ok":
                ok += 1
            else:
                none += 1
        except Exception as e:
            msg = str(e)
            if "HTTP 401" in msg:
                raise UserError("TMDbのAPIキーが正しくありません(401)。「設定」で確かめてください")
            err += 1
            log("照合エラー %s: %s" % (w["title"], msg), level="warn")
            row = {"work_key": w["work_key"], "query": w["title"], "status": "error"}
            if err >= 10 and ok == 0:
                save_tmdb(row)
                raise RuntimeError("TMDbにつながりません(10回続けて失敗):%s" % msg)
        save_tmdb(row)
        STATE["done"] += 1
        time.sleep(0.05)
    STATE["message"] = "TMDb照合:見つかった %d / 照合できず %d / エラー %d%s" % (
        ok, none, err, "(中止しました)" if STATE["cancel"] else "")
    log(STATE["message"])


# ---------------------------------------------------------------- DMM (FANZA) for adult works
CODE_NORM_RE = re.compile(r"^\d*([a-z]+)[-_ ]?0*(\d+)[a-z]?$")
_dmm_last = [0.0]


def code_norm(text):
    """'SSIS-123', 'ssis00123', '1ssis123' -> ('ssis', 123). None if it doesn't look like a code."""
    t = unicodedata.normalize("NFKC", text or "").strip().lower().replace("_", "-")
    m = CODE_NORM_RE.match(t.replace(" ", ""))
    return (m.group(1), int(m.group(2))) if m else None


def dmm_keys():
    st = load_settings()
    return (st.get("dmm_api_id") or "").strip(), (st.get("dmm_affiliate_id") or "").strip()


def dmm_call(params, api_id, aff_id):
    wait = DMM_INTERVAL - (time.time() - _dmm_last[0])
    if wait > 0:
        time.sleep(wait)                     # keep a gap between calls (rate limit)
    _dmm_last[0] = time.time()
    q = dict(params, api_id=api_id, affiliate_id=aff_id, site="FANZA", output="json")
    j = http_get(DMM_API + "/ItemList?" + urllib.parse.urlencode(q))
    res = j.get("result") or {}
    if str(res.get("status", "200")) != "200":
        raise RuntimeError("DMM: %s" % (res.get("message") or res.get("errors") or res))
    return res.get("items") or []


def dmm_names(info, key):
    return "・".join(x.get("name", "") for x in (info or {}).get(key, []) if x.get("name"))


def dmm_record(work_key, query, it):
    info = it.get("iteminfo") or {}
    img = (it.get("imageURL") or {})
    cid = re.sub(r"[^a-z0-9]", "", (it.get("content_id") or "x").lower())
    poster = save_image(img.get("large") or img.get("list") or img.get("small"), "dmm_%s.jpg" % cid) \
        if (img.get("large") or img.get("list") or img.get("small")) else ""
    return {"work_key": work_key, "query": query, "status": "ok", "media": "dmm", "tmdb_id": None,
            "source": "dmm", "title": it.get("title") or "", "original_title": it.get("content_id") or "",
            "year": (it.get("date") or "")[:10], "genres": dmm_names(info, "genre"), "overview": "",
            "rating": 0, "poster": poster, "cat": "アダルト", "actress": dmm_names(info, "actress"),
            "maker": dmm_names(info, "maker"), "label": dmm_names(info, "label")}


DMM_SEARCHES = [{"service": "digital", "floor": "videoa"}, {"service": "digital", "floor": "videoc"},
                {"service": "mono", "floor": "dvd"}]


def dmm_find(code, api_id, aff_id):
    """Find the item whose product code matches (absorbs case / hyphen / zero-padding differences)."""
    want = code_norm(code)
    if not want:
        return None
    letters, num = want
    for base in DMM_SEARCHES:
        for extra in ({"keyword": "%s-%03d" % (letters.upper(), num)}, {"cid": "%s%05d" % (letters, num)}):
            items = dmm_call(dict(base, hits=20, **extra), api_id, aff_id)
            for it in items:
                for f in (it.get("content_id"), it.get("product_id"), it.get("maker_product")):
                    if f and code_norm(f) == want:
                        return it
    return None


def do_dmm(redo):
    api_id, aff_id = dmm_keys()
    if not (api_id and aff_id):
        raise UserError("DMMの API ID とアフィリエイトID が入っていません。「設定」で入れてください")
    os.makedirs(os.path.join(DATA_DIR, "posters"), exist_ok=True)
    with DB_LOCK:
        con = db()
        works = con.execute(
            "SELECT f.work_key, MIN(f.code) code, MIN(f.title) title FROM files f "
            "LEFT JOIN tmdb t ON t.work_key=f.work_key WHERE f.code<>'' AND COALESCE(t.confirmed,0)=0 "
            + ("" if redo else "AND (t.status IS NULL OR t.status='error') ") +
            "GROUP BY f.work_key ORDER BY code").fetchall()
        con.close()
    STATE["total"] = len(works)
    ok = none = err = 0
    log("DMM照合を始めます:%d作品(%.1f秒間隔)" % (len(works), DMM_INTERVAL))
    for w in works:
        if STATE["cancel"]:
            break
        STATE["phase"] = "照合中:" + w["code"]
        code = w["code"]
        try:
            if code.upper().startswith("FC2"):
                row = {"work_key": w["work_key"], "query": code, "status": "none", "source": "dmm"}
            else:
                it = dmm_find(code, api_id, aff_id)
                row = dmm_record(w["work_key"], code, it) if it else \
                    {"work_key": w["work_key"], "query": code, "status": "none", "source": "dmm"}
            ok += row["status"] == "ok"
            none += row["status"] != "ok"
        except Exception as e:
            msg = str(e)
            if "HTTP 401" in msg or "HTTP 400" in msg and "api_id" in msg.lower():
                raise UserError("DMMの API ID またはアフィリエイトID が正しくありません。「設定」で確かめてください:" + msg)
            err += 1
            log("DMM照合エラー %s: %s" % (code, msg), level="warn")
            row = {"work_key": w["work_key"], "query": code, "status": "error", "source": "dmm"}
            if err >= 10 and ok == 0:
                save_tmdb(row)
                raise RuntimeError("DMMにつながりません(10回続けて失敗):%s" % msg)
        save_tmdb(row)
        STATE["done"] += 1
    STATE["message"] = "DMM照合:見つかった %d / 照合できず %d / エラー %d%s" % (
        ok, none, err, "(中止しました。もう一度押すと続きから再開します)" if STATE["cancel"] else "")
    log(STATE["message"])


# ---------------------------------------------------------------- candidates and manual confirmation
def work_info(work_key):
    with DB_LOCK:
        con = db()
        r = con.execute("SELECT MIN(title) title, MAX(kind) kind, MIN(code) code, MAX(cat_auto='アダルト') adult "
                        "FROM files WHERE work_key=?", (work_key,)).fetchone()
        con.close()
    return dict(r) if r else {}


def candidates(work_key, query, source):
    info = work_info(work_key)
    adult = source == "dmm" or (source != "tmdb" and (info.get("code") or info.get("adult")))
    out = []
    if adult:
        api_id, aff_id = dmm_keys()
        if not (api_id and aff_id):
            raise UserError("DMMの API ID とアフィリエイトID が入っていません。「設定」で入れてください")
        q = query or info.get("code") or info.get("title") or ""
        items = dmm_call({"service": "digital", "floor": "videoa", "hits": 20, "keyword": q}, api_id, aff_id)
        for it in items:
            img = it.get("imageURL") or {}
            out.append({"source": "dmm", "id": it.get("content_id"), "media": "dmm", "title": it.get("title"),
                        "sub": " ・ ".join(x for x in (it.get("content_id"), (it.get("date") or "")[:10],
                                                     dmm_names(it.get("iteminfo"), "actress")) if x),
                        "thumb": img.get("list") or img.get("small") or ""})
    else:
        key = (load_settings().get("tmdb_key") or "").strip()
        if not key:
            raise UserError("TMDbのAPIキーが入っていません。「設定」で入れてください")
        q, year = tmdb_query(query or info.get("title") or "")
        res = tmdb_call("/search/multi", {"query": q, "language": "ja-JP"}, key).get("results", [])
        for r in res[:20]:
            m = r.get("media_type")
            if m not in ("movie", "tv"):
                continue
            date = r.get("release_date") or r.get("first_air_date") or ""
            out.append({"source": "tmdb", "id": r.get("id"), "media": m, "title": r.get("title") or r.get("name"),
                        "sub": " ・ ".join(x for x in (date[:4], "映画" if m == "movie" else "テレビ",
                                                     r.get("original_title") or r.get("original_name") or "") if x),
                        "overview": (r.get("overview") or "")[:120],
                        "thumb": (TMDB_THUMB + r["poster_path"]) if r.get("poster_path") else ""})
    return out


def confirm_candidate(work_key, source, cid, media):
    if source == "dmm":
        api_id, aff_id = dmm_keys()
        items = dmm_call({"service": "digital", "floor": "videoa", "hits": 5, "cid": cid}, api_id, aff_id) or \
            dmm_call({"service": "digital", "floor": "videoa", "hits": 20, "keyword": cid}, api_id, aff_id)
        it = next((x for x in items if x.get("content_id") == cid), items[0] if items else None)
        if not it:
            raise UserError("その作品の情報を取れませんでした")
        row = dmm_record(work_key, cid, it)
    else:
        key = (load_settings().get("tmdb_key") or "").strip()
        det = tmdb_call("/%s/%d" % (media, int(cid)), {"language": "ja-JP", "append_to_response": "credits"}, key)
        row = tmdb_record(work_key, det.get("title") or det.get("name") or "", media, int(cid), det)
    row["confirmed"] = 1
    save_tmdb(row, force=True)
    return row


def confirm_manual(work_key, title, year, cat):
    info = work_info(work_key)
    row = {"work_key": work_key, "query": title, "status": "ok", "media": "manual", "source": "manual",
           "title": title or info.get("title") or "", "year": year or "", "cat": cat if cat in CATS else None,
           "confirmed": 1, "genres": "", "overview": "", "rating": 0, "poster": ""}
    with DB_LOCK:
        con = db()
        old = con.execute("SELECT * FROM tmdb WHERE work_key=?", (work_key,)).fetchone()
        con.close()
    if old and old["status"] == "ok" and not title:
        row = dict(old, confirmed=1)                       # keep the found info, just lock it
    if not row.get("cat"):
        row["cat"] = (old["cat"] if old and old["cat"] else None)
    save_tmdb(row, force=True)
    return row


# ---------------------------------------------------------------- probe (resolution / duration / bitrate / codec)
def find_ffprobe():
    for p in ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe", "/opt/local/bin/ffprobe"):
        if os.path.exists(p):
            return p
    return shutil.which("ffprobe")


def probe_ffprobe(exe, path):
    out = subprocess.run([exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                         capture_output=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.decode("utf-8", "replace").strip()[:200] or "ffprobe failed")
    j = json.loads(out.stdout.decode("utf-8", "replace"))
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), {})
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), {})
    fmt = j.get("format", {})

    def num(x, f=float):
        try:
            return f(x)
        except (TypeError, ValueError):
            return None
    return {"width": num(v.get("width"), int), "height": num(v.get("height"), int),
            "duration": num(fmt.get("duration")) or num(v.get("duration")),
            "bitrate": num(fmt.get("bit_rate"), int) or num(v.get("bit_rate"), int),
            "vcodec": v.get("codec_name"), "acodec": a.get("codec_name")}


def probe_mdls(path):
    out = subprocess.run(["mdls", "-name", "kMDItemPixelWidth", "-name", "kMDItemPixelHeight",
                          "-name", "kMDItemDurationSeconds", "-name", "kMDItemTotalBitRate",
                          "-name", "kMDItemCodecs", path], capture_output=True, timeout=20)
    txt = out.stdout.decode("utf-8", "replace")

    def val(k):
        m = re.search(k + r"\s*=\s*([^\n]+)", txt)
        if not m or "(null)" in m.group(1):
            return None
        return m.group(1).strip()
    w, h, d, b = val("kMDItemPixelWidth"), val("kMDItemPixelHeight"), val("kMDItemDurationSeconds"), val("kMDItemTotalBitRate")
    codecs = re.findall(r'"([^"]+)"', txt.split("kMDItemCodecs", 1)[1]) if "kMDItemCodecs" in txt else []
    r = {"width": int(float(w)) if w else None, "height": int(float(h)) if h else None,
         "duration": float(d) if d else None, "bitrate": int(float(b)) if b else None,
         "vcodec": codecs[0] if codecs else None, "acodec": codecs[1] if len(codecs) > 1 else None}
    if not any(r.values()):
        raise RuntimeError("no metadata")
    return r


def do_probe(scope):
    exe = find_ffprobe()
    if not exe:
        log("ffprobe が見つかりません。Macの情報(Spotlight)で調べます。詳しく調べるには Homebrew で ffmpeg を入れてください",
            level="warn")
    vols = {v["id"]: v for v in list_volumes()}
    with DB_LOCK:
        con = db()
        where = "f.dup_count>1" if scope == "dup" else "1=1"
        rows = con.execute(
            "SELECT f.hdd, f.rel, f.size, f.mtime, h.letter FROM files f JOIN hdds h ON h.id=f.hdd "
            "LEFT JOIN probe p ON p.hdd=f.hdd AND p.rel=f.rel "
            "WHERE %s AND (p.status IS NULL OR p.size<>f.size OR p.mtime<>f.mtime) "
            "ORDER BY f.dup_count DESC, h.letter" % where).fetchall()
        con.close()
    todo = [r for r in rows if r["hdd"] in vols]
    skipped = len(rows) - len(todo)
    STATE["total"] = len(todo)
    log("画質の調査を始めます:%d件(つながっていないHDDの %d件は飛ばします)" % (len(todo), skipped))
    ok = unknown = 0
    for r in todo:
        if STATE["cancel"]:
            break
        STATE["letter"] = r["letter"]
        STATE["phase"] = "調べています:" + r["rel"].split("/")[-1][:40]
        path = os.path.join(vols[r["hdd"]]["path"], *r["rel"].split("/"))
        info, status = {}, "unknown"
        try:
            info = probe_ffprobe(exe, path) if exe else probe_mdls(path)
            status = "ok" if (info.get("height") or info.get("duration")) else "unknown"
        except Exception as e:
            log("情報を取れませんでした(不明にします)%s: %s" % (r["rel"], str(e)[:160]), level="warn")
        ok += status == "ok"
        unknown += status != "ok"
        with DB_LOCK:
            con = db()
            con.execute("INSERT OR REPLACE INTO probe(hdd,rel,size,mtime,status,width,height,duration,bitrate,vcodec,acodec)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (r["hdd"], r["rel"], r["size"], r["mtime"], status, info.get("width"), info.get("height"),
                         info.get("duration"), info.get("bitrate"), info.get("vcodec"), info.get("acodec")))
            con.commit()
            con.close()
        STATE["done"] += 1
    STATE["message"] = "画質の調査:調べた %d件 / 不明 %d件%s%s" % (
        ok, unknown, "/HDDがつながっていないため %d件は後で" % skipped if skipped else "",
        "(中止しました)" if STATE["cancel"] else "")
    log(STATE["message"])


# ---------------------------------------------------------------- queries
CAT_SQL = ("COALESCE((SELECT cat FROM overrides o WHERE o.kind='file' AND o.key=f.hdd||'::'||f.rel),"
           "(SELECT cat FROM overrides o WHERE o.kind='series' AND o.key=f.series_key AND f.series_key<>''),"
           "CASE WHEN t.status='ok' AND (t.confirmed=1 OR f.cat_auto<>'アダルト' OR t.source='dmm') THEN t.cat END, f.cat_auto)")
MANUAL_SQL = ("(EXISTS(SELECT 1 FROM overrides o WHERE o.kind='file' AND o.key=f.hdd||'::'||f.rel) OR "
              "EXISTS(SELECT 1 FROM overrides o WHERE o.kind='series' AND o.key=f.series_key AND f.series_key<>''))")
NEW_SQL = "(f.added_scan=h.scan_no AND h.scan_no>1)"
# 要確認: unclassified, or no match on TMDb / DMM, and not confirmed by hand
REVIEW_SQL = ("(COALESCE(t.confirmed,0)=0 AND (" + CAT_SQL + "='未分類' OR t.status IN ('none','error')))")
BASE_FROM = ("FROM files f JOIN hdds h ON h.id=f.hdd LEFT JOIN tmdb t ON t.work_key=f.work_key "
             "LEFT JOIN marks m ON m.work_key=f.work_key LEFT JOIN probe p ON p.hdd=f.hdd AND p.rel=f.rel")
SORTS = {"hdd": "h.letter", "cat": CAT_SQL, "title": "COALESCE(t.title, f.title)", "ep": "CAST(f.ep AS INTEGER)",
         "name": "f.name", "folder": "f.folder", "size": "f.size", "dup": "f.dup_count",
         "res": "COALESCE(p.height,0)", "dur": "COALESCE(p.duration,0)", "year": "t.year",
         "rating": "COALESCE(t.rating,0)", "new": NEW_SQL}
FILE_SELECT = ("SELECT h.letter, f.hdd, f.rel, f.name, f.folder, f.size, f.title, f.season, f.ep, f.code, f.kind, "
               "f.series_key, f.dup_key, f.dup_count, f.dup_where, f.work_key, f.flag_3d, f.has_sub, f.sub_ja, "
               + CAT_SQL + " AS cat, " + MANUAL_SQL + " AS manual, " + NEW_SQL + " AS is_new, "
               "t.status AS tmdb_status, t.title AS t_title, t.year AS t_year, t.poster AS poster, "
               "t.rating AS rating, t.genres AS genres, t.source AS source, COALESCE(t.confirmed,0) AS confirmed, "
               "t.actress AS actress, t.maker AS maker, " + REVIEW_SQL + " AS review, "
               "COALESCE(m.watched,0) AS watched, COALESCE(m.favorite,0) AS favorite, "
               "p.status AS p_status, p.width, p.height, p.duration, p.bitrate, p.vcodec, p.acodec ")


def build_where(q):
    where, args = [], []
    if q.get("review") == "1":
        where.append(REVIEW_SQL)
    elif q.get("review") != "all":
        where.append("NOT " + REVIEW_SQL)          # the normal list never mixes in 要確認 items
    if q.get("hdd"):
        where.append("h.letter=?")
        args.append(q["hdd"])
    if q.get("cat"):
        where.append(CAT_SQL + "=?")
        args.append(q["cat"])
    if q.get("dup") == "1":
        where.append("f.dup_count>1")
    if q.get("kind"):
        where.append("f.kind=?")
        args.append(q["kind"])
    if q.get("watched") == "yes":
        where.append("COALESCE(m.watched,0)=1")
    elif q.get("watched") == "no":
        where.append("COALESCE(m.watched,0)=0")
    if q.get("fav") == "1":
        where.append("COALESCE(m.favorite,0)=1")
    if q.get("d3") == "1":
        where.append("f.flag_3d=1")
    if q.get("sub") == "1":
        where.append("f.has_sub=1")
    if q.get("new") == "1":
        where.append(NEW_SQL)
    if q.get("tmdb") == "ok":
        where.append("t.status='ok'")
    elif q.get("tmdb") == "none":
        where.append("t.status IN ('none','error')")
    elif q.get("tmdb") == "confirmed":
        where.append("t.confirmed=1")
    elif q.get("tmdb") == "never":
        where.append("t.status IS NULL")
    if feature("feature_meta_filter"):
        if q.get("person"):
            where.append("t.status='ok' AND t.actress LIKE ?")
            args.append("%" + q["person"].strip() + "%")
        if q.get("genre"):
            where.append("t.status='ok' AND ('・' || t.genres || '・') LIKE ?")
            args.append("%・" + q["genre"].strip() + "・%")
        if q.get("decade"):
            d = int(q["decade"])
            where.append("t.status='ok' AND CAST(substr(t.year,1,4) AS INTEGER) BETWEEN ? AND ?")
            args += [d, d + 9]
        if q.get("year"):
            where.append("t.status='ok' AND substr(t.year,1,4)=?")
            args.append(str(q["year"]).strip()[:4])
    if q.get("work"):
        where.append("f.work_key=?")
        args.append(q["work"])
    if q.get("q"):
        for word in q["q"].split():
            where.append("(f.title LIKE ? OR f.name LIKE ? OR f.folder LIKE ? OR t.title LIKE ? OR t.original_title LIKE ?)")
            w = "%" + unicodedata.normalize("NFKC", word) + "%"
            w2 = "%" + word + "%"
            args += [w, w2, w2, w2, w2]
    return (" WHERE " + " AND ".join(where)) if where else "", args


def query_files(q):
    where, args = build_where(q)
    sort = SORTS.get(q.get("sort"), "h.letter")
    direction = "DESC" if q.get("dir") == "desc" else "ASC"
    per = min(max(int(q.get("per") or 200), 10), 1000)
    page = max(int(q.get("page") or 1), 1)
    with DB_LOCK:
        con = db()
        total = con.execute("SELECT COUNT(*) " + BASE_FROM + where, args).fetchone()[0]
        rows = con.execute(FILE_SELECT + BASE_FROM + where + " ORDER BY " + sort + " " + direction +
                           ", h.letter, f.title, f.season, CAST(f.ep AS INTEGER), f.name LIMIT ? OFFSET ?",
                           args + [per, (page - 1) * per]).fetchall()
        con.close()
    return {"total": total, "page": page, "per": per, "rows": [dict(r) for r in rows]}


def query_works(q):
    """One entry per work (for the poster view)."""
    where, args = build_where(q)
    per = min(max(int(q.get("per") or 120), 10), 500)
    page = max(int(q.get("page") or 1), 1)
    sort = {"title": "title", "year": "t.year", "rating": "COALESCE(t.rating,0)", "new": "is_new",
            "hdd": "MIN(h.letter)", "size": "SUM(f.size)"}.get(q.get("sort"), "title")
    direction = "DESC" if q.get("dir") == "desc" else "ASC"
    with DB_LOCK:
        con = db()
        total = con.execute("SELECT COUNT(DISTINCT f.work_key) " + BASE_FROM + where, args).fetchone()[0]
        rows = con.execute(
            "SELECT f.work_key, COALESCE(t.title, MIN(f.title)) AS title, MIN(f.title) AS f_title, MAX(f.kind) kind, "
            "COUNT(*) files, SUM(f.size) size, GROUP_CONCAT(DISTINCT h.letter) letters, MAX(f.dup_count) dup, "
            "MAX(" + CAT_SQL + ") cat, t.status tmdb_status, t.year, t.poster, t.rating, t.genres, t.source source, "
            "COALESCE(t.confirmed,0) confirmed, t.actress actress, MIN(f.name) first_name, MIN(f.code) code, "
            "COALESCE(m.watched,0) watched, COALESCE(m.favorite,0) favorite, MAX(f.flag_3d) flag_3d, "
            "MAX(f.has_sub) has_sub, MAX(" + NEW_SQL + ") is_new, MAX(COALESCE(p.height,0)) height "
            + BASE_FROM + where + " GROUP BY f.work_key ORDER BY " + sort + " " + direction + ", title LIMIT ? OFFSET ?",
            args + [per, (page - 1) * per]).fetchall()
        con.close()
    return {"total": total, "page": page, "per": per, "rows": [dict(r) for r in rows]}


def work_detail(work_key):
    with DB_LOCK:
        con = db()
        t = con.execute("SELECT * FROM tmdb WHERE work_key=?", (work_key,)).fetchone()
        m = con.execute("SELECT * FROM marks WHERE work_key=?", (work_key,)).fetchone()
        files = con.execute(FILE_SELECT + BASE_FROM + " WHERE f.work_key=? ORDER BY f.season, "
                            "CAST(f.ep AS INTEGER), f.name, h.letter", (work_key,)).fetchall()
        con.close()
    return {"tmdb": dict(t) if t else None, "watched": m["watched"] if m else 0,
            "favorite": m["favorite"] if m else 0, "files": [dict(r) for r in files]}


def summary():
    with DB_LOCK:
        con = db()
        rows = con.execute("SELECT h.letter, " + CAT_SQL + " AS xcat, COUNT(*) c, "
                           "SUM(CASE WHEN f.dup_count>1 THEN 1 ELSE 0 END) d, SUM(CASE WHEN " + NEW_SQL +
                           " THEN 1 ELSE 0 END) n " + BASE_FROM + " GROUP BY h.letter, xcat").fetchall()
        waste = con.execute("SELECT COALESCE(SUM(s),0), COUNT(*) FROM (SELECT SUM(size)-MAX(size) s FROM files "
                            "GROUP BY dup_key HAVING COUNT(*)>1)").fetchone()
        tm = con.execute("SELECT status, COUNT(*) FROM tmdb GROUP BY status").fetchall()
        pr = con.execute("SELECT COUNT(*) FROM probe WHERE status='ok'").fetchone()[0]
        rv = con.execute("SELECT COUNT(*), COUNT(DISTINCT f.work_key) " + BASE_FROM + " WHERE " + REVIEW_SQL).fetchone()
        src = con.execute("SELECT COALESCE(source,'tmdb') s, status, COUNT(*) c FROM tmdb GROUP BY s, status").fetchall()
        conf = con.execute("SELECT COUNT(*) FROM tmdb WHERE confirmed=1").fetchone()[0]
        con.close()
    out = {}
    for r in rows:
        d = out.setdefault(r["letter"], {"cats": {}, "total": 0, "dup": 0, "new": 0})
        d["cats"][r["xcat"]] = r["c"]
        d["total"] += r["c"]
        d["dup"] += r["d"]
        d["new"] += r["n"]
    by_src = {}
    for r in src:
        by_src.setdefault(r["s"], {})[r["status"]] = r["c"]
    return {"hdds": out, "waste": waste[0], "waste_groups": waste[1], "tmdb": by_src.get("tmdb", {}),
            "dmm": by_src.get("dmm", {}), "probed": pr, "review_files": rv[0], "review_works": rv[1],
            "confirmed": conf}


def facets():
    """Genres / decades / people found in matched works (for the filter menus)."""
    with DB_LOCK:
        con = db()
        rows = con.execute("SELECT genres, year, actress FROM tmdb WHERE status='ok'").fetchall()
        con.close()
    genres, decades, people = {}, {}, {}
    for r in rows:
        for g in (r["genres"] or "").split("・"):
            if g:
                genres[g] = genres.get(g, 0) + 1
        y = (r["year"] or "")[:4]
        if y.isdigit():
            d = int(y) // 10 * 10
            decades[d] = decades.get(d, 0) + 1
        for a in (r["actress"] or "").split("・"):
            if a:
                people[a] = people.get(a, 0) + 1
    return {"genres": sorted(genres, key=lambda g: -genres[g]),
            "decades": sorted(decades, reverse=True),
            "people": sorted(people, key=lambda a: -people[a])[:300]}


# ---------------------------------------------------------------- backup / restore
BACKUP_TABLES = ("hdds", "files", "overrides", "tmdb", "probe", "marks")


def make_backup():
    with DB_LOCK:
        con = db()
        data = {t: [dict(r) for r in con.execute("SELECT * FROM %s" % t)] for t in BACKUP_TABLES}
        con.close()
    st = {k: v for k, v in load_settings().items() if k not in SECRET_KEYS}
    return {"app": "CineBox", "kind": "backup", "version": VERSION,
            "exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "note": "API keys and the iPhone passcode are not included. Poster images are re-downloaded after restore.",
            "settings": st, "tables": data}


def backup_counts(b):
    t = b.get("tables") or {}
    return {"hdds": len(t.get("hdds", [])), "files": len(t.get("files", [])), "matched": len(t.get("tmdb", [])),
            "marks": len(t.get("marks", [])),
            "confirmed": sum(1 for r in t.get("tmdb", []) if r.get("confirmed")),
            "exported_at": b.get("exported_at", ""), "version": b.get("version", "")}


def restore_backup(b):
    if not isinstance(b, dict) or b.get("app") != "CineBox" or "tables" not in b:
        raise UserError("CineBox のバックアップファイルではありません")
    # keep a copy of the current database first
    bdir = os.path.join(DATA_DIR, "backups")
    os.makedirs(bdir, exist_ok=True)
    safety = os.path.join(bdir, "before_restore_%s.db" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    with DB_LOCK:
        con = db()
        try:
            dst = sqlite3.connect(safety)
            con.backup(dst)
            dst.close()
            con.execute("BEGIN")
            for t in BACKUP_TABLES:
                cols = [r[1] for r in con.execute("PRAGMA table_info(%s)" % t)]
                con.execute("DELETE FROM %s" % t)
                for row in b["tables"].get(t, []):
                    use = [c for c in cols if c in row]
                    if use:
                        con.execute("INSERT OR REPLACE INTO %s(%s) VALUES(%s)" % (t, ",".join(use), ",".join("?" * len(use))),
                                    tuple(row[c] for c in use))
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
    st = load_settings()
    for k, v in (b.get("settings") or {}).items():
        if k not in SECRET_KEYS:
            st[k] = v
    save_settings(st)
    log("バックアップから復元しました(%s 書き出し分)。復元前のデータは %s に保存しました" % (b.get("exported_at"), safety))
    apply_remote_setting()
    return safety


def do_refetch():
    """After a restore (or for older data): re-download missing posters/jackets and fill in cast names."""
    key = (load_settings().get("tmdb_key") or "").strip()
    api_id, aff_id = dmm_keys()
    os.makedirs(os.path.join(DATA_DIR, "posters"), exist_ok=True)
    with DB_LOCK:
        con = db()
        rows = [dict(r) for r in con.execute("SELECT * FROM tmdb WHERE status='ok' AND source IN ('tmdb','dmm')")]
        con.close()
    todo = [r for r in rows if (r["poster"] and not os.path.exists(os.path.join(DATA_DIR, "posters", r["poster"])))
            or (r["source"] == "tmdb" and not r.get("actress")) or (r["source"] == "dmm" and not r["poster"])]
    STATE["total"] = len(todo)
    ok = skip = 0
    for r in todo:
        if STATE["cancel"]:
            break
        STATE["phase"] = "取り直し中:" + (r["title"] or "")[:40]
        try:
            if r["source"] == "tmdb" and key and r.get("tmdb_id"):
                det = tmdb_call("/%s/%d" % (r["media"], int(r["tmdb_id"])), {"language": "ja-JP", "append_to_response": "credits"}, key)
                new = tmdb_record(r["work_key"], r["query"], r["media"], int(r["tmdb_id"]), det)
            elif r["source"] == "dmm" and api_id and aff_id and r.get("original_title"):
                items = dmm_call({"service": "digital", "floor": "videoa", "hits": 5, "cid": r["original_title"]}, api_id, aff_id)
                it = next((x for x in items if x.get("content_id") == r["original_title"]), None)
                new = dmm_record(r["work_key"], r["query"], it) if it else None
            else:
                new = None
            if new:
                keep = {k: r[k] for k in ("confirmed", "cat", "title", "year") if r.get(k) not in (None, "")} if r.get("confirmed") else {}
                new.update(keep)
                new["confirmed"] = r.get("confirmed") or 0
                save_tmdb(new, force=True)
                ok += 1
            else:
                skip += 1
        except Exception as e:
            skip += 1
            log("取り直しできませんでした %s: %s" % (r["title"], e), level="warn")
        STATE["done"] += 1
    STATE["message"] = "画像と出演者の取り直し:%d件 / 取り直せなかった %d件%s" % (
        ok, skip, "(APIキーが無い物は飛ばしました)" if (not key or not (api_id and aff_id)) and skip else "")
    log(STATE["message"])


# ---------------------------------------------------------------- iPhone (read-only catalog over LAN / Tailscale)
REMOTE = {"server": None, "port": 8766, "tokens": {}, "fails": []}
REMOTE_KEYS = ("hdd", "cat", "kind", "watched", "fav", "new", "d3", "sub", "q", "person", "genre", "decade", "year",
               "sort", "dir", "page", "per", "dup")


def hash_pass(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 120000).hex()


def local_addresses():
    addrs = []
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, timeout=5).stdout.decode("utf-8", "replace")
        addrs = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out)
    except Exception:
        pass
    try:
        s2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s2.connect(("192.0.2.1", 9))          # no packet is sent; just picks the main interface
        addrs.append(s2.getsockname()[0])
        s2.close()
    except Exception:
        pass
    out = []
    for a in addrs:
        if a.startswith("127.") or a in [x["ip"] for x in out]:
            continue
        p = [int(x) for x in a.split(".")]
        kind = "Tailscale" if p[0] == 100 and 64 <= p[1] <= 127 else "自宅のネットワーク"
        out.append({"ip": a, "kind": kind, "url": "http://%s:%d/" % (a, REMOTE["port"])})
    return out


def apply_remote_setting():
    """Start or stop the iPhone server to match the settings."""
    st = load_settings()
    want = feature("feature_remote") and bool(st.get("remote_pass_hash"))
    if want and not REMOTE["server"]:
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", REMOTE["port"]), RemoteHandler)
        except OSError as e:
            raise UserError("iPhone用の受け口(ポート %d)を開けませんでした:%s" % (REMOTE["port"], e))
        REMOTE["server"] = srv
        threading.Thread(target=srv.serve_forever, name="remote", daemon=True).start()
        log("iPhoneから見る:オン(ポート %d、パスコード必須、見る専用)" % REMOTE["port"])
    elif not want and REMOTE["server"]:
        srv = REMOTE["server"]
        REMOTE["server"] = None
        REMOTE["tokens"].clear()
        threading.Thread(target=srv.shutdown, daemon=True).start()
        srv.server_close()
        log("iPhoneから見る:オフ")


class RemoteHandler(BaseHTTPRequestHandler):
    """Read-only catalog for iPhone. Nothing here can play, scan, match or edit."""

    def log_message(self, fmt, *a):
        pass

    def send_json(self, obj, code=200, cookie=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        c = self.headers.get("Cookie") or ""
        m = re.search(r"cbt=([A-Za-z0-9_\-]+)", c)
        exp = REMOTE["tokens"].get(m.group(1)) if m else None
        return bool(exp and exp > time.time())

    def do_GET(self):
        try:
            if not feature("feature_remote"):
                return self.send_json({"error": "off"}, 404)
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items() if k in REMOTE_KEYS}
            if u.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "remote.html"), "rb") as fh:
                    data = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/icon.png":
                with open(os.path.join(HERE, "icon.png"), "rb") as fh:
                    data = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(data)
                return
            if not self.authed():
                return self.send_json({"error": "login"}, 401)
            if u.path == "/r/info":
                self.send_json({"version": VERSION, "cats": CATS, "meta": feature("feature_meta_filter"),
                                "hdds": [r["letter"] for r in registered()]})
            elif u.path == "/r/works":
                q["review"] = "0"
                self.send_json(query_works(q))
            elif u.path == "/r/work":
                d = work_detail(urllib.parse.parse_qs(u.query).get("key", [""])[0])
                d["files"] = [{k: f.get(k) for k in ("letter", "name", "ep", "season", "height", "width", "duration",
                                                     "size", "flag_3d", "has_sub")} for f in d["files"]]
                self.send_json(d)
            elif u.path == "/r/facets":
                self.send_json(facets() if feature("feature_meta_filter") else {"genres": [], "decades": [], "people": []})
            elif u.path.startswith("/poster/"):
                name = os.path.basename(urllib.parse.unquote(u.path[8:]))
                fp = os.path.join(DATA_DIR, "posters", name)
                if re.fullmatch(r"((movie|tv)_\d+|dmm_[a-z0-9]+)\.jpg", name) and os.path.exists(fp):
                    with open(fp, "rb") as fh:
                        data = fh.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "private, max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_json({"error": "no poster"}, 404)
            else:
                self.send_json({"error": "not found"}, 404)
        except Exception as e:
            record_error("iPhone画面 " + self.path, e)
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        try:
            if not feature("feature_remote") or urllib.parse.urlparse(self.path).path != "/r/login":
                return self.send_json({"error": "not found"}, 404)   # iPhone side is read-only
            now = time.time()
            REMOTE["fails"] = [t for t in REMOTE["fails"] if now - t < 60]
            if len(REMOTE["fails"]) >= 5:
                return self.send_json({"error": "パスコードを続けてまちがえました。1分待ってからもう一度入れてください"}, 429)
            n = int(self.headers.get("Content-Length") or 0)
            b = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
            st = load_settings()
            salt, h = st.get("remote_pass_salt"), st.get("remote_pass_hash")
            if not (salt and h) or not secrets.compare_digest(hash_pass(str(b.get("passcode", "")), salt), h):
                REMOTE["fails"].append(now)
                log("iPhone:パスコードちがい(%s)" % self.client_address[0], level="warn")
                return self.send_json({"error": "パスコードがちがいます"}, 403)
            tok = secrets.token_urlsafe(24)
            REMOTE["tokens"][tok] = now + 30 * 86400
            log("iPhone:ログイン(%s)" % self.client_address[0])
            self.send_json({"ok": True}, cookie="cbt=%s; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict" % tok)
        except Exception as e:
            record_error("iPhone画面 " + self.path, e)
            self.send_json({"error": str(e)}, 500)


def dup_group(key):
    with DB_LOCK:
        con = db()
        rows = con.execute(FILE_SELECT + ", h.name AS hdd_name " + BASE_FROM +
                           " WHERE f.dup_key=? ORDER BY h.letter, f.folder, f.name", (key,)).fetchall()
        con.close()
    rows = [dict(r) for r in rows]
    # quality ranking: resolution, then bitrate; flag short copies
    known = [r for r in rows if r.get("p_status") == "ok"]
    if known:
        best = max(known, key=lambda r: ((r["height"] or 0) * (r["width"] or 0), r["bitrate"] or 0, r["size"]))
        longest = max((r["duration"] or 0) for r in known)
        for r in rows:
            r["best"] = r is best
            r["short"] = bool(longest and r.get("duration") and r["duration"] < longest * 0.9)
    return rows


def export_csv(q):
    q = dict(q, per=1000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["HDD", "種別", "作品名", "TMDbの作品名", "公開年", "話", "ファイル名", "フォルダ", "サイズ(GB)",
                "解像度", "再生時間(分)", "観た", "お気に入り", "3D", "字幕", "新着", "重複", "重複の場所"])
    page = 1
    while True:
        q["page"] = page
        res = query_files(q)
        for r in res["rows"]:
            w.writerow([r["letter"], r["cat"], r["title"], r["t_title"] or "", r["t_year"] or "", r["ep"], r["name"],
                        r["folder"].replace("/", "\\"), "%.2f" % (r["size"] / 1e9),
                        ("%dx%d" % (r["width"], r["height"])) if r["height"] else ("不明" if r["p_status"] else ""),
                        ("%.0f" % (r["duration"] / 60)) if r["duration"] else "",
                        "○" if r["watched"] else "", "★" if r["favorite"] else "", "3D" if r["flag_3d"] else "",
                        "字幕" if r["has_sub"] else "", "新着" if r["is_new"] else "",
                        ("%d か所" % r["dup_count"]) if r["dup_count"] > 1 else "", r["dup_where"]])
        if page * res["per"] >= res["total"]:
            break
        page += 1
    return ("﻿" + buf.getvalue()).encode("utf-8")


def installed_players():
    names = set()
    for d in ("/Applications", os.path.expanduser("~/Applications"), "/System/Applications"):
        try:
            for n in os.listdir(d):
                if n.endswith(".app"):
                    names.add(n[:-4])
        except OSError:
            pass
    likely = re.compile(r"(iina|vlc|infuse|cinema|player|movist|elmedia|quicktime|mpv|plex|vibe|シネマ)", re.I)
    return sorted([n for n in names if likely.search(n)], key=str.lower), sorted(names, key=str.lower)


# ---------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, ctype, cache=False):
        with open(path, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        try:
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            p = u.path
            if p in ("/", "/index.html"):
                self.send_file(os.path.join(HERE, "index.html"), "text/html; charset=utf-8")
            elif p == "/icon.png":
                self.send_file(os.path.join(HERE, "icon.png"), "image/png", True)
            elif p.startswith("/poster/"):
                name = os.path.basename(urllib.parse.unquote(p[8:]))
                fp = os.path.join(DATA_DIR, "posters", name)
                if re.fullmatch(r"((movie|tv)_\d+|dmm_[a-z0-9]+)\.jpg", name) and os.path.exists(fp):
                    self.send_file(fp, "image/jpeg", True)
                else:
                    self.send_json({"error": "no poster"}, 404)
            elif p == "/api/ping":
                self.send_json({"ok": True, "version": VERSION})
            elif p == "/api/volumes":
                regs = registered()
                vols = list_volumes()
                by_id = {r["id"]: r for r in regs}
                for v in vols:
                    v["letter"] = by_id[v["id"]]["letter"] if v["id"] in by_id else ""
                connected = {v["id"] for v in vols}
                for r in regs:
                    r["connected"] = r["id"] in connected
                self.send_json({"volumes": vols, "registered": regs, "cats": CATS})
            elif p == "/api/status":
                self.send_json(STATE)
            elif p == "/api/log":
                since = int(q.get("since") or 0)
                with LOG_LOCK:
                    lines = [{"seq": n, "text": t, "level": lv} for n, t, lv in LOG_LINES if n > since]
                    errs = list(ERRORS)
                self.send_json({"lines": lines[-500:], "errors": errs, "env": environment_text(),
                                "log_file": os.path.join(DATA_DIR, "logs", "app.log")})
            elif p == "/api/summary":
                self.send_json(summary())
            elif p == "/api/files":
                self.send_json(query_files(q))
            elif p == "/api/works":
                self.send_json(query_works(q))
            elif p == "/api/work":
                self.send_json(work_detail(q.get("key", "")))
            elif p == "/api/facets":
                self.send_json(facets() if feature("feature_meta_filter") else {"genres": [], "decades": [], "people": []})
            elif p == "/api/backup":
                if not feature("feature_backup"):
                    raise UserError("バックアップの機能はオフになっています(設定で切り替えられます)")
                data = json.dumps(make_backup(), ensure_ascii=False, indent=1).encode("utf-8")
                fname = "CineBox_backup_%s.json" % datetime.datetime.now().strftime("%Y%m%d_%H%M")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(fname))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                log("バックアップを書き出しました(%s)" % fname)
            elif p == "/api/group":
                self.send_json(dup_group(q.get("key", "")))
            elif p == "/api/settings":
                s = load_settings()
                k = s.get("tmdb_key") or ""
                likely, all_apps = installed_players()
                d_id, d_aff = s.get("dmm_api_id") or "", s.get("dmm_affiliate_id") or ""
                feats = {n: feature(n) for n in FEATURE_DEFAULTS}
                self.send_json({"features": feats, "has_passcode": bool(s.get("remote_pass_hash")),
                                "remote_running": bool(REMOTE["server"]), "remote_port": REMOTE["port"],
                                "remote_urls": local_addresses() if feats["feature_remote"] else [],
                                "has_key": bool(k), "key_hint": ("…" + k[-4:]) if k else "",
                                "has_dmm": bool(d_id and d_aff), "dmm_hint": ("…" + d_id[-4:]) if d_id else "",
                                "dmm_affiliate_id": d_aff,
                                "player": s.get("player", ""), "players": likely, "apps": all_apps,
                                "ffprobe": find_ffprobe() or "", "data_dir": DATA_DIR, "version": VERSION})
            elif p == "/api/export.csv":
                data = export_csv(q)
                fname = "CineBox_一覧_%s.csv" % datetime.datetime.now().strftime("%Y%m%d_%H%M")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(fname))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_json({"error": "not found"}, 404)
        except UserError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:
            record_error("画面の読み込み " + self.path, e)
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        try:
            p = urllib.parse.urlparse(self.path).path
            b = self.body()
            if p == "/api/register":
                letter = (b.get("letter") or "").strip().upper()
                if not letter or len(letter) > 3:
                    return self.send_json({"error": "記号を入れてください(例:A)"}, 400)
                vol = find_mount(b.get("id"))
                if not vol:
                    return self.send_json({"error": "HDDが見つかりません"}, 400)
                with DB_LOCK:
                    con = db()
                    other = con.execute("SELECT id FROM hdds WHERE letter=?", (letter,)).fetchone()
                    if other and other["id"] != vol["id"]:
                        con.close()
                        return self.send_json({"error": "記号「%s」はもう使われています" % letter}, 400)
                    if con.execute("SELECT 1 FROM hdds WHERE id=?", (vol["id"],)).fetchone():
                        con.execute("UPDATE hdds SET letter=?, name=? WHERE id=?", (letter, vol["name"], vol["id"]))
                    else:
                        con.execute("INSERT INTO hdds(id,letter,name,fs,total,scan_no) VALUES(?,?,?,?,?,0)",
                                    (vol["id"], letter, vol["name"], vol["fs"], vol["total"]))
                    recompute_duplicates(con)
                    con.commit()
                    con.close()
                log("HDD登録 %s → %s" % (vol["name"], letter))
                self.send_json({"ok": True})
            elif p == "/api/unregister":
                hid = b.get("id")
                with DB_LOCK:
                    con = db()
                    con.execute("DELETE FROM files WHERE hdd=?", (hid,))
                    con.execute("DELETE FROM probe WHERE hdd=?", (hid,))
                    con.execute("DELETE FROM overrides WHERE key LIKE ?", (hid + "::%",))
                    con.execute("DELETE FROM hdds WHERE id=?", (hid,))
                    recompute_duplicates(con)
                    con.commit()
                    con.close()
                self.send_json({"ok": True})
            elif p == "/api/scan":
                start_job("scan", do_scan, b.get("id"))
                self.send_json({"ok": True})
            elif p == "/api/tmdb":
                if not (load_settings().get("tmdb_key") or "").strip():
                    raise UserError("TMDbのAPIキーが入っていません。「設定」で入れてください")
                start_job("tmdb", do_tmdb, bool(b.get("redo")))
                self.send_json({"ok": True})
            elif p == "/api/dmm":
                a_id, a_aff = dmm_keys()
                if not (a_id and a_aff):
                    raise UserError("DMMの API ID とアフィリエイトID が入っていません。「設定」で入れてください")
                start_job("dmm", do_dmm, bool(b.get("redo")))
                self.send_json({"ok": True})
            elif p == "/api/candidates":
                self.send_json({"items": candidates(b.get("work_key"), (b.get("query") or "").strip(), b.get("source"))})
            elif p == "/api/confirm":
                row = confirm_candidate(b["work_key"], b.get("source"), b.get("id"), b.get("media"))
                log("確定:%s → %s" % (b["work_key"], row.get("title")))
                self.send_json({"ok": True, "title": row.get("title")})
            elif p == "/api/confirm/manual":
                row = confirm_manual(b["work_key"], (b.get("title") or "").strip(), (b.get("year") or "").strip(),
                                     b.get("cat") or "")
                log("手入力で確定:%s → %s" % (b["work_key"], row.get("title")))
                self.send_json({"ok": True})
            elif p == "/api/confirm/undo":
                with DB_LOCK:
                    con = db()
                    con.execute("UPDATE tmdb SET confirmed=0 WHERE work_key=?", (b["work_key"],))
                    con.execute("DELETE FROM tmdb WHERE work_key=? AND source='manual'", (b["work_key"],))
                    con.commit()
                    con.close()
                self.send_json({"ok": True})
            elif p == "/api/restore/preview":
                if not feature("feature_backup"):
                    raise UserError("バックアップの機能はオフになっています")
                bk = b.get("data")
                if not isinstance(bk, dict) or bk.get("app") != "CineBox" or "tables" not in bk:
                    raise UserError("CineBox のバックアップファイルではありません")
                self.send_json({"backup": backup_counts(bk), "current": backup_counts(make_backup())})
            elif p == "/api/restore":
                if not feature("feature_backup"):
                    raise UserError("バックアップの機能はオフになっています")
                if STATE["running"]:
                    raise UserError("ほかの作業が動いています。終わってから復元してください")
                if b.get("confirm") != "replace":
                    raise UserError("復元するには「置き換える」を選んでください")
                safety = restore_backup(b.get("data"))
                self.send_json({"ok": True, "safety": safety})
            elif p == "/api/refetch":
                start_job("refetch", do_refetch)
                self.send_json({"ok": True})
            elif p == "/api/probe":
                start_job("probe", do_probe, b.get("scope") or "all")
                self.send_json({"ok": True})
            elif p in ("/api/scan/cancel", "/api/cancel"):
                STATE["cancel"] = True
                self.send_json({"ok": True})
            elif p == "/api/setcat":
                cat = b.get("cat")
                if cat not in CATS and cat != "":
                    return self.send_json({"error": "bad category"}, 400)
                with DB_LOCK:
                    con = db()
                    if b.get("series_key"):
                        kind, key = "series", b["series_key"]
                        con.execute("DELETE FROM overrides WHERE kind='file' AND key IN "
                                    "(SELECT hdd||'::'||rel FROM files WHERE series_key=?)", (key,))
                    else:
                        kind, key = "file", b["hdd"] + "::" + b["rel"]
                    if cat == "":
                        con.execute("DELETE FROM overrides WHERE kind=? AND key=?", (kind, key))
                    else:
                        con.execute("INSERT OR REPLACE INTO overrides(kind,key,cat) VALUES(?,?,?)", (kind, key, cat))
                    con.commit()
                    con.close()
                self.send_json({"ok": True})
            elif p == "/api/mark":
                wk = b.get("work_key")
                field = b.get("field")
                if not wk or field not in ("watched", "favorite"):
                    return self.send_json({"error": "bad mark"}, 400)
                with DB_LOCK:
                    con = db()
                    con.execute("INSERT OR IGNORE INTO marks(work_key) VALUES(?)", (wk,))
                    con.execute("UPDATE marks SET %s=? WHERE work_key=?" % field, (1 if b.get("value") else 0, wk))
                    con.commit()
                    con.close()
                self.send_json({"ok": True})
            elif p == "/api/tmdb/one":
                key = (load_settings().get("tmdb_key") or "").strip()
                if not key:
                    return self.send_json({"error": "TMDbのAPIキーが入っていません。「設定」で入れてください"}, 400)
                os.makedirs(os.path.join(DATA_DIR, "posters"), exist_ok=True)
                title = (b.get("title") or "").strip()
                row = tmdb_match_one(b["work_key"], title, b.get("kind") or "single", key)
                save_tmdb(row, force=True)
                self.send_json({"ok": True, "status": row["status"]})
            elif p == "/api/open":
                path = file_path(b.get("hdd"), b.get("rel", ""))
                if not path:
                    return self.send_json({"error": "このファイルのHDDがつながっていません"}, 400)
                if not os.path.exists(path):
                    return self.send_json({"error": "ファイルが見つかりません(移動・削除されたかもしれません。再スキャンしてください):" + path}, 400)
                if b.get("action") == "reveal":
                    cmd = ["open", "-R", path]
                else:
                    player = (load_settings().get("player") or "").strip()
                    cmd = ["open", "-a", player, path] if player else ["open", path]
                out = subprocess.run(cmd, capture_output=True, timeout=20)
                if out.returncode != 0:
                    raise RuntimeError("開けませんでした: %s\n%s" % (" ".join(cmd), out.stderr.decode("utf-8", "replace")))
                log(("Finderで表示 " if b.get("action") == "reveal" else "再生 ") + path)
                self.send_json({"ok": True})
            elif p == "/api/settings":
                s = load_settings()
                if "tmdb_key" in b:
                    s["tmdb_key"] = (b.get("tmdb_key") or "").strip()
                if "player" in b:
                    s["player"] = (b.get("player") or "").strip()
                for k2 in ("dmm_api_id", "dmm_affiliate_id"):
                    if b.get(k2):
                        s[k2] = b[k2].strip()
                for f in FEATURE_DEFAULTS:
                    if f in b:
                        s[f] = bool(b[f])
                if b.get("remote_passcode"):
                    pc = str(b["remote_passcode"]).strip()
                    if len(pc) < 4:
                        raise UserError("パスコードは4文字以上にしてください")
                    s["remote_pass_salt"] = secrets.token_hex(16)
                    s["remote_pass_hash"] = hash_pass(pc, s["remote_pass_salt"])
                    REMOTE["tokens"].clear()           # new passcode: everyone logs in again
                if s.get("feature_remote") and not s.get("remote_pass_hash"):
                    raise UserError("「iPhoneから見る」をオンにするには、パスコードを決めてください")
                save_settings(s)
                apply_remote_setting()
                self.send_json({"ok": True})
            elif p == "/api/settings/testdmm":
                a_id = (b.get("dmm_api_id") or dmm_keys()[0]).strip()
                a_aff = (b.get("dmm_affiliate_id") or dmm_keys()[1]).strip()
                if not (a_id and a_aff):
                    return self.send_json({"error": "API ID とアフィリエイトID を入れてください"}, 400)
                try:
                    dmm_call({"service": "digital", "floor": "videoa", "hits": 1}, a_id, a_aff)
                except Exception as e:
                    return self.send_json({"error": "つながりませんでした:" + str(e)}, 400)
                self.send_json({"ok": True})
            elif p == "/api/settings/test":
                key = (b.get("tmdb_key") or load_settings().get("tmdb_key") or "").strip()
                if not key:
                    return self.send_json({"error": "APIキーが入っていません"}, 400)
                try:
                    tmdb_test(key)
                except Exception as e:
                    return self.send_json({"error": "つながりませんでした:" + str(e)}, 400)
                self.send_json({"ok": True})
            elif p == "/api/clientlog":
                record_error("画面(ブラウザ)", b.get("message", ""), b.get("detail", ""))
                self.send_json({"ok": True})
            elif p == "/api/errors/clear":
                with LOG_LOCK:
                    del ERRORS[:]
                self.send_json({"ok": True})
            elif p == "/api/quit":
                self.send_json({"ok": True})
                log("終了します")
                threading.Thread(target=lambda: (time.sleep(0.5), SERVER.shutdown()), daemon=True).start()
            else:
                self.send_json({"error": "not found"}, 404)
        except UserError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:
            record_error("操作 " + self.path, e)
            self.send_json({"error": str(e)}, 500)


def main():
    global DB_PATH, SERVER, DATA_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--data", default=os.path.expanduser("~/Library/Application Support/CineBox"))
    a = ap.parse_args()
    DATA_DIR = a.data
    os.makedirs(os.path.join(a.data, "posters"), exist_ok=True)
    DB_PATH = os.path.join(a.data, "cinebox.db")
    init_db()
    SERVER = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)    # the Mac screen: this Mac only
    REMOTE["port"] = a.port + 1
    try:
        apply_remote_setting()
    except Exception as e:
        record_error("iPhoneから見る", e)
    log("CineBox %s started on http://127.0.0.1:%d  data=%s" % (VERSION, a.port, a.data))
    SERVER.serve_forever()
    log("CineBox stopped")


if __name__ == "__main__":
    main()
