#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CineBox — HDDメディアライブラリ v0.6 by Urushihara"""

import sys, os, itertools, shutil, unicodedata, re, json, zipfile
import tkinter as tk
from tkinter import ttk
import hdd_manager
import file_scanner
import tmdb_client
import image_loader
import metadata_store
import hdd_snapshot
import wiki_client
import app_settings
import iphone_export
import app_updater
import library_store

# ══════════════════════════════════════════════════════════
#  カラーパレット（Appleライトテーマ）
# ══════════════════════════════════════════════════════════
BG        = "#F2F2F7"
WHITE     = "#FFFFFF"
SEPARATOR = "#E5E5EA"
BORDER    = "#D1D1D6"
TEXT      = "#1C1C1E"
TEXT2     = "#6E6E73"
TEXT3     = "#8E8E93"
ACCENT    = "#007AFF"
ACCENT_H  = "#0062CC"
STAR      = "#FF9500"
GREEN     = "#34C759"
RED       = "#FF3B30"
TAG_BG    = "#E5F0FF"
TAG_FG    = "#0055CC"
ROW_A     = "#FFFFFF"
ROW_B     = "#FAFAFA"
SEL_COLOR = "#D6EBFF"
FONT      = "Helvetica"

APP_VERSION = "0.6"
APP_AUTHOR = "Urushihara"
APP_BUILD_TAG = "2026-12-31-hide-alias-manual-scan-46"
# 表示用タブ（ユーザーに見える9分類）。データ自体はfile_scanner.BASE_TABS
# （movie/drama/anime/music/adult/other）の6分類のまま保持し、映画・ドラマ・
# アニメはここでTMDb照合結果の制作国を見て「国内/海外」に振り分けて表示する。
TAB_LABELS = {
    "movie_intl": "🎬  海外映画",
    "movie_jp":   "🎌  国内映画",
    "drama_intl": "📺  海外ドラマ",
    "drama_jp":   "🗾  国内ドラマ",
    "anime_intl": "🌏  海外アニメ",
    "anime_jp":   "⛩️  国内アニメ",
    "music":      "🎵  音楽ライブ",
    "adult":      "🔞  成人作品",
    "other":      "📁  その他",
}
# 表示タブID → (元データのキー, 国内のみ抽出するか / Noneなら国別分けなし)
TAB_SOURCE = {
    "movie_intl": ("movie", False),
    "movie_jp":   ("movie", True),
    "drama_intl": ("drama", False),
    "drama_jp":   ("drama", True),
    "anime_intl": ("anime", False),
    "anime_jp":   ("anime", True),
    "music":      ("music", None),
    "adult":      ("adult", None),
    "other":      ("other", None),
}
THUMB_BG = {
    # TMDbが実際に返す日本語ジャンル名（映画・TVシリーズ両方、ja-JP）に合わせた
    # プレースホルダー配色。未登録のジャンル名は自動的にデフォルト色にフォールバックする
    "SF":"#1A2A4A","SF&ファンタジー":"#2A1A4A",
    "アクション":"#3A1A00","アクション&アドベンチャー":"#3A1A00","アドベンチャー":"#3A2A00",
    "スリラー":"#2A0000","ホラー":"#240018",
    "ドラマ":"#1A2A1A","ドキュメンタリー":"#1A2A2E",
    "犯罪":"#2A1A00","ミステリー":"#241A2A",
    "アニメ":"#1A1A3A","アニメーション":"#1A1A3A",
    "コメディ":"#1A2A2A","ファンタジー":"#2A1A2A",
    "ロマンス":"#3A1A2A","音楽":"#2A1A3A",
    "戦争":"#2A2A2A","戦争&政治":"#2A2A2A","西部劇":"#3A2A1A","歴史":"#2A2414",
    "ファミリー":"#1A2A3A","キッズ":"#1A3A2A","TVムービー":"#1E1E1E",
    "ニュース":"#1A1A1A","リアリティ":"#3A1A1A","ソープオペラ":"#3A0A2A","トークショー":"#0A2A3A",
}



class CineBoxApp:

    def __init__(self):
        self.root       = tk.Tk()
        self.root.title("CineBox — 起動中...")
        self.root.geometry("1100x730")
        self.root.update()
        self._tab       = "movie_intl"
        self._sel_frame = None
        self._sel_orig  = None
        self._detail_popup = None
        self._photo_refs = []  # PhotoImageがGCされないよう保持しておくためのリスト
        self._last_rename = None  # 直近のリネーム操作（元に戻す用）
        self._search_query = ""
        self._sort_mode = "rating"  # 並び替え：評価順／年代順／あいうえお（デフォルトは評価順）
        self._rec_items = []
        self._rec_iter = None
        self._current_rec_item = None
        import queue
        self._ui_queue = queue.Queue()   # 別スレッドから画面操作を頼むための待ち行列
        self._error_log = []       # 画面に出し続けるエラーの記録（全文）
        self._new_works = {}       # 前回のスキャンから増えた作品
        self._dup_groups = []      # 重複グループ（無駄な容量の計算用）
        # tkinterのコールバック内で起きた予期しないエラーも、画面に全文を出す
        self.root.report_callback_exception = self._on_tk_exception
        self.root.after(50, self._drain_ui_queue)
        # 実際に接続中/登録済みのHDDを取得（_build_ui より前に必要）
        self._hdd_status    = hdd_manager.refresh_status()
        self._hdd_on_names  = {h["name"] for h in self._hdd_status if h["connected"]}
        self._hdd_all_names = [h["name"] for h in self._hdd_status]
        # config.json（APIキー保存用）が無ければひな形を作る
        tmdb_client.ensure_config_exists()
        # v0.6：起動時にHDDの検索（スキャン）はしない。前回の検索結果を読むだけ。
        # 検索は、HDDごとの「検索」ボタンを押した時だけ行う。
        self._aliases = library_store.load_aliases()   # HDDの表示名
        self._hidden  = library_store.load_hidden()    # 「消去」した作品の記録
        self._scanning = False
        self._data = library_store.load_data(self._hdd_status, file_scanner.BASE_TABS)
        self._drop_hidden(self._data)
        self._hdd_changes = {}
        # 前回までに保存された変更内容（観たい・TMDb照合結果など）を反映する
        self._metadata_store = metadata_store.load()
        self._apply_saved_metadata()
        self._update_new_works()
        # TMDbのAPIキーが設定されていれば、未照合の映画・ドラマのメタデータを照合する
        if tmdb_client.has_api_key():
            self.root.title("CineBox — TMDbと照合中...")
            self.root.update()
            self._match_tmdb_metadata()
        # 起動時点の状態を自動でクリップボードにコピー（ファイルは作らない）
        self._copy_to_clipboard(self._generate_activity_log())
        # ライブラリの実データから「おすすめ」候補を作る（TMDb評価が高く、
        # まだ「観たい」チェックが付いていない＝未視聴と思われる作品を優先）
        self._build_recommendations()
        self._setup_window()
        self._build_ui()
        self._rotate_rec()
        # HDD変化検知：前回スキャンから増減があれば起動後にトーストで知らせる
        if self._hdd_changes:
            total_added = sum(len(c["added"]) for c in self._hdd_changes.values())
            total_removed = sum(len(c["removed"]) for c in self._hdd_changes.values())
            parts = []
            if total_added:
                parts.append(f"追加{total_added}件")
            if total_removed:
                parts.append(f"削除{total_removed}件")
            msg = "HDD変化を検知：" + "・".join(parts)
            self.root.after(600, lambda: self._show_toast(msg, "詳細を見る", self._open_hdd_changes_dialog))

    # ── TMDb照合：映画・ドラマのタイトルをTMDbで検索し、メタデータを補完する ──
    def _apply_saved_metadata(self):
        """前回保存された変更内容（観たい・TMDb照合結果など）を、
        今回のスキャン結果(self._data)へ反映する。
        保存キーは「HDDのカスタム名::HDD内相対パス」だが、この方式を
        導入する前に保存されたデータ（絶対パスがキー）もそのまま読めるよう、
        新キーで見つからなければ旧キー（絶対パス）でも探し、見つかったら
        新キーへ移行する（PC間のデータ統合・エクスポート/インポートを
        成立させるための前提の変更）。"""
        migrated = False
        for tab_items in self._data.values():
            for item in tab_items:
                new_key = self._meta_key(item)
                saved = self._metadata_store.get(new_key)
                if saved is None:
                    old_saved = self._metadata_store.get(item["path"])
                    if old_saved is not None:
                        saved = old_saved
                        self._metadata_store[new_key] = old_saved
                        self._metadata_store.pop(item["path"], None)
                        migrated = True
                if saved:
                    metadata_store.apply(item, saved)
        if migrated:
            metadata_store.save(self._metadata_store)

        # 手動でカテゴリを変更したものがあれば、自動分類の結果を上書きして
        # 正しいカテゴリのリストへ実際に移動する
        for base_tab in list(self._data.keys()):
            to_move = []
            for item in self._data[base_tab]:
                override = item.get("category_override")
                if override and override != base_tab and override in self._data:
                    to_move.append(item)
            for item in to_move:
                self._data[base_tab].remove(item)
                self._data[item["category_override"]].append(item)

    def _meta_key(self, item):
        """metadata_store保存用のキーを作る。HDDのカスタム名＋HDD内相対パスを
        使うことで、Mac/Windowsどちらでも、また同じHDDが違うパス
        （/Volumes/xxx等）でマウントされても同じキーになる（PC間の
        データ統合・エクスポート/インポートを成立させるための前提）。"""
        return f"{item.get('hdd')}::{item.get('rel_path')}"

    def _persist_item(self, item):
        """1作品分の変更内容をディスクへ書き込む（都度保存・ファイルは小さいので毎回書いてOK）"""
        self._metadata_store[self._meta_key(item)] = metadata_store.extract(item)
        metadata_store.save(self._metadata_store)

    def _move_item_to_category(self, item, target_base_tab):
        """作品を別のカテゴリー（movie/drama/music/adult/other）へ手動で移動する"""
        current_base_tab, _ = TAB_SOURCE.get(self._tab, (self._tab, None))
        if current_base_tab == target_base_tab:
            return
        try:
            self._data[current_base_tab].remove(item)
        except ValueError:
            pass
        self._data[target_base_tab].append(item)
        item["category_override"] = target_base_tab
        self._persist_item(item)

    def _reset_item_data(self, item):
        """作品ごとに保存された情報（評価・観たい・TMDb照合結果・カテゴリ変更等）を
        リセットする。動画ファイル自体は一切削除しない。"""
        from tkinter import messagebox
        confirmed = messagebox.askyesno(
            "データをリセット",
            f"「{item['title']}」の評価・ジャンル・観たい等の情報をリセットしますか？\n"
            "動画ファイル自体は削除されません。"
        )
        if not confirmed:
            return

        # 保存データ（アプリの外の記録）を削除
        # （現在の保存キーは「HDD名::相対パス」。旧形式の絶対パスのキーも念のため消す）
        self._metadata_store.pop(self._meta_key(item), None)
        self._metadata_store.pop(item["path"], None)
        metadata_store.save(self._metadata_store)

        # 手動でカテゴリを変えていた場合は、自動判定のカテゴリへ戻す
        auto_tab = file_scanner._categorize(item["hdd"], item["rel_path"])
        current_base, _ = TAB_SOURCE.get(self._tab, (self._tab, None))
        if auto_tab != current_base and auto_tab in self._data:
            try:
                self._data[current_base].remove(item)
            except ValueError:
                pass
            self._data[auto_tab].append(item)

        # itemの内容を初期状態へ戻す
        item["rating"] = None
        item["genre"] = None
        item["year"] = None
        item["country"] = None
        item["cast"] = []
        item["desc"] = "メタデータ未取得（TMDb/DMM連携は今後実装予定）"
        item["watch"] = False
        item["poster_url"] = None
        item["tmdb_id"] = None
        item["tmdb_title"] = None
        item.pop("category_override", None)
        item.pop("country_override", None)
        item.pop("episodes", None)
        item.pop("runtime", None)
        item.pop("code", None)
        if auto_tab == "adult":
            item["code"] = file_scanner._extract_av_code(item["title"])
        elif auto_tab == "drama":
            item["episodes"] = None
        elif auto_tab == "movie":
            item["runtime"] = None
        elif auto_tab == "anime":
            item["runtime"] = None
            item["episodes"] = None
        # 観た／お気に入りの印はご自身の印なので、リセットしても残す（保存し直す）
        marks = {k: True for k in ("watched", "favorite") if item.get(k)}
        if marks:
            self._metadata_store[self._meta_key(item)] = marks
            metadata_store.save(self._metadata_store)

        if getattr(self, "_detail_popup", None) is not None:
            try:
                self._detail_popup.destroy()
            except Exception:
                pass
            self._detail_popup = None
        self._populate()
        self._show_toast("データをリセットしました（ファイルは削除していません）")

    def _match_tmdb_metadata(self):
        for tab, kind in (("movie", "movie"), ("drama", "tv")):
            for item in list(self._data.get(tab, [])):
                if item.get("tmdb_id"):
                    continue  # 保存済みデータで既に照合済みなら再取得しない
                try:
                    if kind == "movie":
                        match = tmdb_client.search_movie(item["title"], item.get("year"))
                    else:
                        match = tmdb_client.search_tv(item["title"])
                except Exception:
                    match = None
                if match:
                    self._apply_tmdb_match(item, match, kind)
                    self._persist_item(item)
                    # TMDbのジャンルが「アニメーション」だった場合、ユーザーが
                    # 手動でカテゴリを指定していない限りアニメタブへ自動的に移動する
                    if (tmdb_client.ANIME_GENRE_ID in (match.get("genre_ids") or [])
                            and not item.get("category_override")):
                        self._data[tab].remove(item)
                        self._data.setdefault("anime", []).append(item)
                        item["category_override"] = "anime"  # 次回起動時もアニメ側を維持
                        self._persist_item(item)

        # アニメ：劇場版（movie）とシリーズ版（tv）のどちらの可能性もあるため、
        # まず映画として検索し、見つからなければドラマ（TVシリーズ）として検索する
        for item in self._data.get("anime", []):
            if item.get("tmdb_id"):
                continue
            match = None
            kind = "movie"
            try:
                match = tmdb_client.search_movie(item["title"], item.get("year"))
            except Exception:
                match = None
            if not match:
                kind = "tv"
                try:
                    match = tmdb_client.search_tv(item["title"])
                except Exception:
                    match = None
            if match:
                self._apply_tmdb_match(item, match, kind)
                self._persist_item(item)

        # 救済措置：出演者機能が実装される前にTMDb照合済みだった作品は、
        # tmdb_idはあるのに出演者情報だけが無い状態になっている。
        # そのような作品には、出演者情報だけを後から追加取得する。
        for base_tab in ("movie", "drama", "anime"):
            for item in self._data.get(base_tab, []):
                if not item.get("tmdb_id") or item.get("cast"):
                    continue
                kind = item.get("tmdb_kind")
                if kind not in ("movie", "tv"):
                    if base_tab == "movie":
                        kind = "movie"
                    elif base_tab == "drama":
                        kind = "tv"
                    else:
                        # アニメはepisodesがあればtv、runtimeがあればmovieと推測。
                        # どちらも無ければmovieから試す
                        kind = "tv" if item.get("episodes") else "movie"
                try:
                    details = tmdb_client.get_details(item["tmdb_id"], kind)
                    if not details or not details.get("cast"):
                        # 推測したkindが外れていた場合は、もう一方も試す
                        alt_kind = "tv" if kind == "movie" else "movie"
                        alt_details = tmdb_client.get_details(item["tmdb_id"], alt_kind)
                        if alt_details and alt_details.get("cast"):
                            details, kind = alt_details, alt_kind
                except Exception:
                    details = None
                if details and details.get("cast"):
                    item["cast"] = details["cast"]
                    item["tmdb_kind"] = kind
                    self._persist_item(item)

        # 話数タイトル自動取得：フォルダにまとまったシリーズ（is_group）で、
        # TVシリーズとして照合済みのものには、各話数ファイルにTMDbの公式話数
        # タイトルを紐付ける。episode_files自体は保存対象外（毎回スキャンし
        # 直す生データ）のため、既に照合済みの作品も含めて毎回実行する
        for base_tab in ("drama", "anime"):
            for item in self._data.get(base_tab, []):
                if item.get("is_group") and item.get("tmdb_id") and item.get("tmdb_kind") == "tv":
                    self._apply_episode_titles(item)

    def _apply_episode_titles(self, item):
        """シリーズ項目(item)の各話数ファイルに、TMDbの公式話数タイトルを
        紐付ける（item["episode_files"][i]["tmdb_episode_title"]）。
        リネーム候補の提案に使う。"""
        episodes = item.get("episode_files") or []
        if not episodes:
            return

        # 各話数ファイルの (シーズン, 話数) を推測する。話数が不明なファイルは、
        # 同じシーズン内でのファイル名の自然順（1始まり、既知の番号と被らない
        # 番号）を仮の話数として割り当てる
        raw = {}
        season_groups = {}
        for ep in episodes:
            season, ep_num = file_scanner.parse_episode_number(ep["rel_path"])
            if season is None:
                season = 1
            raw[ep["rel_path"]] = (season, ep_num)
            season_groups.setdefault(season, []).append(ep)

        parsed = {}
        for season, eps_in_season in season_groups.items():
            known_nums = {raw[e["rel_path"]][1] for e in eps_in_season if raw[e["rel_path"]][1] is not None}
            unknown = [e for e in eps_in_season if raw[e["rel_path"]][1] is None]
            unknown_sorted = sorted(unknown, key=lambda e=None: file_scanner._natural_sort_key(os.path.basename(e["rel_path"])))
            next_num = 1
            for e in unknown_sorted:
                while next_num in known_nums:
                    next_num += 1
                parsed[e["rel_path"]] = (season, next_num)
                known_nums.add(next_num)
                next_num += 1
            for e in eps_in_season:
                season2, num2 = raw[e["rel_path"]]
                if num2 is not None:
                    parsed[e["rel_path"]] = (season2, num2)

        needed_seasons = {s for (s, _) in parsed.values()}
        season_cache = {}
        for season in needed_seasons:
            try:
                season_cache[season] = tmdb_client.get_season_episodes(item["tmdb_id"], season)
            except Exception:
                season_cache[season] = {}

        for ep in episodes:
            season, num = parsed.get(ep["rel_path"], (1, None))
            if num is None:
                continue
            title = season_cache.get(season, {}).get(num)
            if title:
                ep["tmdb_episode_title"] = title
                ep["tmdb_season"] = season
                ep["tmdb_episode_num"] = num
                ep["episode_title_source"] = "tmdb"

        # TMDbに話数タイトルが無かった作品（古い・マイナーな日本のドラマ等に
        # 多い）は、Wikipediaからベストエフォートで補完を試みる。
        # Wikipediaの記事は話数番号のみで管理されシーズンを区別しないことが
        # 多いため、話数番号だけで突き合わせる（シーズンをまたいでも、まだ
        # タイトルが無い話にだけ適用する）
        still_missing = [ep for ep in episodes if not ep.get("tmdb_episode_title")]
        if still_missing:
            series_name = item.get("tmdb_title") or item["title"]
            try:
                wiki_titles = wiki_client.get_episode_titles(series_name)
            except Exception:
                wiki_titles = {}
            if wiki_titles:
                for ep in still_missing:
                    season, num = parsed.get(ep["rel_path"], (1, None))
                    if num is None:
                        continue
                    title = wiki_titles.get(num)
                    if title:
                        ep["tmdb_episode_title"] = title
                        ep["tmdb_season"] = season
                        ep["tmdb_episode_num"] = num
                        ep["episode_title_source"] = "wikipedia"

    def _apply_tmdb_match(self, item, match, kind):
        """TMDbの検索結果1件を、作品データ(item)に反映する（自動照合・手動選択の両方から使う）"""
        item["rating"] = match.get("rating")
        if match.get("year"):
            item["year"] = match["year"]
        if match.get("overview"):
            item["desc"] = match["overview"]
        names = tmdb_client.genre_names(match.get("genre_ids", []), kind)
        if names:
            item["genre"] = names[0]
        item["tmdb_id"] = match.get("tmdb_id")
        item["tmdb_kind"] = kind  # 共演作品検出時の一致判定に使う（movie/tvのID空間は別なため）
        item["poster_url"] = match.get("poster_url")
        item["tmdb_title"] = match.get("title")  # リネーム提案用の正式タイトル

        # 検索結果には含まれない制作国・上映時間（話数）を追加取得
        if item["tmdb_id"]:
            try:
                details = tmdb_client.get_details(item["tmdb_id"], kind)
            except Exception:
                details = None
            if details:
                if details.get("country"):
                    item["country"] = details["country"]
                if kind == "movie" and details.get("runtime"):
                    item["runtime"] = details["runtime"]
                if kind == "tv" and details.get("episodes"):
                    item["episodes"] = details["episodes"]
                if details.get("cast"):
                    item["cast"] = details["cast"]

    # ── リネーム機能 ──────────────────────────────────────
    def _hdd_root_for(self, item):
        for h in self._hdd_status:
            if h["name"] == item.get("hdd"):
                return h.get("path")
        return None

    def _suggest_rename_name(self, item):
        if item.get("is_group"):
            # フォルダ単位のシリーズ項目：拡張子は無く、フォルダ名そのものを提案する
            tmdb_title = item.get("tmdb_title")
            year = item.get("year")
            if tmdb_title:
                base = tmdb_title
                if year:
                    base += f" ({year})"
                return base
            return item["title"]

        ext = os.path.splitext(item["path"])[1]
        original_title = item["title"]

        # 元のファイル名にある(字幕版)/(吹替版)の表記は保持する
        suffix = ""
        for pat in ["(字幕版)", "(吹替版)", "（字幕版）", "（吹替版）"]:
            if pat in original_title:
                suffix = " " + pat.replace("（", "(").replace("）", ")")
                break

        tmdb_title = item.get("tmdb_title")
        year = item.get("year")

        if tmdb_title:
            base = tmdb_title
            if year:
                base += f" ({year})"
            return f"{base}{suffix}{ext}"
        return f"{original_title}{ext}"

    def _open_category_dialog(self, item, on_rematch=None):
        popup = tk.Toplevel(self.root)
        popup.title("カテゴリを変更")
        popup.configure(bg=WHITE)
        current_base, _ = TAB_SOURCE.get(self._tab, (self._tab, None))
        show_country_section = current_base in ("movie", "drama", "anime")
        popup.geometry("360x520" if show_country_section else "360x340")
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="どのカテゴリに移動しますか？", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w", pady=(0,4))
        tk.Label(content, text="自動判定が間違っている場合、ここで直接指定できます。",
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=300, justify="left").pack(anchor="w", pady=(0,12))

        options = [
            ("movie", "🎬  映画"),
            ("drama", "📺  ドラマ"),
            ("anime", "⛩️  アニメ"),
            ("music", "🎵  音楽ライブ"),
            ("adult", "🔞  成人作品"),
            ("other", "📁  その他"),
        ]
        option_labels = dict(options)

        def pick(target):
            popup.destroy()
            if target == current_base:
                return
            self._move_item_to_category(item, target)
            if getattr(self, "_detail_popup", None) is not None:
                try:
                    self._detail_popup.destroy()
                except Exception:
                    pass
                self._detail_popup = None
            self._populate()
            self._show_toast(f"「{option_labels[target]}」に移動しました")

        for tab_id, label in options:
            is_current = tab_id == current_base
            row = tk.Label(content, text=label + ("　（現在）" if is_current else ""),
                           font=(FONT,12, "bold" if is_current else "normal"),
                           bg=(BG if is_current else WHITE), fg=(TEXT3 if is_current else TEXT),
                           anchor="w", padx=10, pady=8,
                           cursor="arrow" if is_current else "hand2")
            row.pack(fill=tk.X, pady=2)
            if not is_current:
                row.bind("<Button-1>", lambda e, t=tab_id: pick(t))
                row.bind("<Enter>", lambda e, w=row: w.config(bg=SEPARATOR))
                row.bind("<Leave>", lambda e, w=row: w.config(bg=WHITE))

        # 映画・ドラマ・アニメには、国内/海外の手動指定セクションを追加する
        # （TMDb照合結果の制作国による自動判定が間違っている場合や、
        #   まだ未照合の作品を先に振り分けたい場合に使う）
        if show_country_section:
            tk.Frame(content, bg=SEPARATOR, height=1).pack(fill=tk.X, pady=(14,10))
            tk.Label(content, text="国内 / 海外", font=(FONT,13,"bold"),
                     bg=WHITE, fg=TEXT).pack(anchor="w", pady=(0,4))
            tk.Label(content, text="TMDbの制作国による自動判定より、ここでの指定が優先されます。",
                     font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=300, justify="left").pack(anchor="w", pady=(0,10))

            is_domestic_now = self._is_domestic(item)
            has_override = item.get("country_override") in ("jp", "intl")

            def pick_country(target):
                popup.destroy()
                if target == "auto":
                    item.pop("country_override", None)
                    label_shown = "自動判定"
                else:
                    item["country_override"] = target
                    label_shown = "国内" if target == "jp" else "海外"
                self._persist_item(item)
                self._populate()
                self._show_toast(f"「{label_shown}」に設定しました")

            country_options = [("jp", "🇯🇵  国内"), ("intl", "🌏  海外")]
            for target, label in country_options:
                is_current = (not has_override and target == ("jp" if is_domestic_now else "intl")) \
                              or (has_override and item.get("country_override") == target)
                row = tk.Label(content, text=label + ("　（現在）" if is_current else ""),
                               font=(FONT,12, "bold" if is_current else "normal"),
                               bg=(BG if is_current else WHITE), fg=(TEXT3 if is_current else TEXT),
                               anchor="w", padx=10, pady=8,
                               cursor="arrow" if is_current else "hand2")
                row.pack(fill=tk.X, pady=2)
                if not is_current:
                    row.bind("<Button-1>", lambda e, t=target: pick_country(t))
                    row.bind("<Enter>", lambda e, w=row: w.config(bg=SEPARATOR))
                    row.bind("<Leave>", lambda e, w=row: w.config(bg=WHITE))

            if has_override:
                reset_row = tk.Label(content, text="🔄  自動判定に戻す（手動指定を解除）",
                                     font=(FONT,11), bg=WHITE, fg=ACCENT,
                                     anchor="w", padx=10, pady=6, cursor="hand2")
                reset_row.pack(fill=tk.X, pady=(4,0))
                reset_row.bind("<Button-1>", lambda e=None: pick_country("auto"))
                reset_row.bind("<Enter>", lambda e=None: reset_row.config(bg=SEPARATOR))
                reset_row.bind("<Leave>", lambda e=None: reset_row.config(bg=WHITE))

    # ── HDD変化検知：詳細ポップアップ ──────────────────────
    def _open_hdd_changes_dialog(self):
        """前回起動時からのファイル増減（HDDごとの追加/削除）を一覧表示する"""
        popup = tk.Toplevel(self.root)
        popup.title("HDD変化の検知")
        popup.configure(bg=WHITE)
        popup.geometry("560x640")
        popup.minsize(440, 360)
        popup.transient(self.root)
        popup.grab_set()

        header = tk.Frame(popup, bg=WHITE)
        header.pack(fill=tk.X, padx=20, pady=(18,8))
        tk.Label(header, text="📊  前回起動時からの変化", font=(FONT,14,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(header, text="HDDごとに、前回のスキャン以降に増えた／消えたファイルです。",
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=500, justify="left").pack(anchor="w", pady=(2,0))

        wrap = tk.Frame(popup, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        wrap.pack(fill=tk.BOTH, expand=True, padx=20, pady=(8,12))
        canvas = tk.Canvas(wrap, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=WHITE)
        wid = canvas.create_window((0,0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e=None: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e=None: canvas.itemconfig(wid, width=e.width))

        for hdd_name, ch in self._hdd_changes.items():
            sec = tk.Frame(inner, bg=WHITE)
            sec.pack(fill=tk.X, padx=14, pady=(12,4))
            on = hdd_name in self._hdd_on_names
            tk.Label(sec, text=("● " if on else "○ ") + self._hdd_disp(hdd_name), font=(FONT,12,"bold"),
                     bg=WHITE, fg=TEXT if on else TEXT3).pack(anchor="w")

            added = ch.get("added") or []
            removed = ch.get("removed") or []

            if added:
                tk.Label(inner, text=f"➕ 追加されたファイル（{len(added)}件）", font=(FONT,10,"bold"),
                         bg=WHITE, fg=GREEN).pack(anchor="w", padx=14, pady=(6,2))
                for p in added:
                    tk.Label(inner, text=p, font=(FONT,10), bg=WHITE, fg=TEXT,
                             wraplength=490, justify="left", anchor="w").pack(fill=tk.X, padx=28)

            if removed:
                tk.Label(inner, text=f"➖ 消えたファイル（{len(removed)}件）", font=(FONT,10,"bold"),
                         bg=WHITE, fg=RED).pack(anchor="w", padx=14, pady=(6,2))
                for p in removed:
                    tk.Label(inner, text=p, font=(FONT,10), bg=WHITE, fg=TEXT2,
                             wraplength=490, justify="left", anchor="w").pack(fill=tk.X, padx=28)

            tk.Frame(inner, bg=SEPARATOR, height=1).pack(fill=tk.X, padx=14, pady=(10,0))

        footer = tk.Frame(popup, bg=WHITE)
        footer.pack(fill=tk.X, padx=20, pady=(0,16))
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    # ── 新しいHDDの登録 ────────────────────────────────────
    def _open_add_hdd_dialog(self):
        """接続中だが未登録（.cinebox_id.jsonが無い）のドライブに、
        カスタム名を付けて登録する。従来の「HDD名前登録_.command」と
        同じ処理を、アプリ画面内から実行できるようにしたもの。"""
        candidates = hdd_manager.list_unregistered_drives()
        if not candidates:
            self._show_toast("登録できる新しいHDDが見つかりません（すべて登録済みか、未接続です）")
            return

        popup = tk.Toplevel(self.root)
        popup.title("新しいHDDを登録")
        popup.configure(bg=WHITE)
        popup.geometry("420x420")
        popup.minsize(360, 300)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="登録するドライブを選んでください", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w", pady=(0,4))
        tk.Label(content, text="まだCineBoxに登録されていない、接続中のドライブの一覧です。",
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=370, justify="left").pack(anchor="w", pady=(0,10))

        selected = {"path": None, "volume_name": None}
        row_widgets = {}

        def select_drive(volume_name, path):
            selected["path"] = path
            selected["volume_name"] = volume_name
            for vn, row in row_widgets.items():
                is_sel = vn == volume_name
                row.config(bg=(BG if is_sel else WHITE), fg=(TEXT if is_sel else TEXT2))

        wrap = tk.Frame(content, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        wrap.pack(fill=tk.X, pady=(0,12))
        for volume_name, path in candidates:
            row = tk.Label(wrap, text=f"💽  {volume_name}", font=(FONT,11), bg=WHITE, fg=TEXT2,
                           anchor="w", padx=10, pady=8, cursor="hand2")
            row.pack(fill=tk.X)
            row.bind("<Button-1>", lambda e, vn=volume_name, p=path: select_drive(vn, p))
            row_widgets[volume_name] = row
        # 候補が1つだけなら、最初から選択済みにしておく
        if len(candidates) == 1:
            select_drive(*candidates[0])

        tk.Label(content, text="このHDDに付ける名前", font=(FONT,11), bg=WHITE, fg=TEXT2).pack(anchor="w")
        name_var = tk.StringVar()
        entry = tk.Entry(content, textvariable=name_var, font=(FONT,13), bg=BG,
                         relief="flat", highlightthickness=1, highlightbackground=BORDER)
        entry.pack(fill=tk.X, pady=(4,4), ipady=7)
        entry.focus_set()

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=RED)
        status_lbl.pack(anchor="w")

        def do_register():
            if not selected["path"]:
                status_lbl.config(text="登録するドライブを選んでください。")
                return
            name = name_var.get().strip()
            ok, msg = hdd_manager.register_hdd(selected["path"], name)
            if not ok:
                status_lbl.config(text=msg)
                return
            popup.destroy()
            self._show_toast(f"「{name}」として登録しました。画面上部の「🔍検索」を押すと、中の作品を読み込みます")
            self._full_rescan_and_rebuild()

        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X, pady=(10,0))
        self._btn(footer, "登録する", cmd=do_register, px=14, py=7).pack(side=tk.LEFT)
        self._btn(footer, "キャンセル", cmd=popup.destroy, px=14, py=7,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

    def _full_rescan_and_rebuild(self):
        """HDD一覧を取り直し、前回の検索結果から画面全体を作り直す（HDDは検索しない）。
        新しいHDDを登録した直後などに使う。検索は各HDDの「検索」ボタンで行う。"""
        self.root.title("CineBox — 読み込み中...")
        self.root.update()
        self._hdd_status    = hdd_manager.refresh_status()
        self._hdd_on_names   = {h["name"] for h in self._hdd_status if h["connected"]}
        self._hdd_all_names  = [h["name"] for h in self._hdd_status]
        self._data = library_store.load_data(self._hdd_status, file_scanner.BASE_TABS)
        self._drop_hidden(self._data)
        self._hdd_changes = {}
        self._apply_saved_metadata()
        self._update_new_works()
        if tmdb_client.has_api_key():
            self.root.title("CineBox — TMDbと照合中...")
            self.root.update()
            self._match_tmdb_metadata()
        self._build_recommendations()
        self._rebuild_ui()

    def _rebuild_ui(self):
        """画面部品をすべて作り直す（データはそのまま）。"""
        for w in self.root.winfo_children():
            w.destroy()
        # 壊した画面部品への古い参照を捨てる（残っていると、作り直しの途中で
        # 「bad window path name」のエラーになる）
        for a in ("_inner", "_canvas", "_err_holder", "_dup_btn", "_new_btn", "_player_btn"):
            if hasattr(self, a):
                delattr(self, a)
        self._photo_refs = []
        self._detail_popup = None
        self._sel_frame = None
        self._sel_orig = None
        self._setup_window()
        self._build_ui()
        self._rotate_rec()

    # ── HDDの表示名（中の名前＝記号は変えない） ─────────────────
    def _hdd_disp(self, name):
        """画面に出すHDDの名前。表示名を付けていればそれ、無ければ元の名前。"""
        return (getattr(self, "_aliases", None) or {}).get(name) or name

    def _hdd_key_from_disp(self, disp):
        for n in self._hdd_all_names:
            if self._hdd_disp(n) == disp:
                return n
        return disp

    # ── 前回の検索結果の保存 ───────────────────────────────
    def _save_cache_for(self, hdd_names):
        import traceback
        try:
            library_store.save_hdds(self._data, self._hdd_status, set(hdd_names))
        except Exception:
            self._log_error("検索結果の保存に失敗しました（次に開いた時、前の状態に戻る可能性があります）\n"
                            + traceback.format_exc())

    def _save_cache_for_item(self, item):
        if item and item.get("hdd"):
            self._save_cache_for([item["hdd"]])

    # ── HDDごとの「検索」：押した時だけ、そのHDDを検索する ───────────
    def _start_hdd_scan(self, name):
        import threading, traceback
        if self._scanning:
            self._show_toast("いま別のHDDを検索中です。終わってからもう一度押してください")
            return
        st = [h for h in self._hdd_status if h["name"] == name]
        if not st or not st[0].get("connected"):
            self._show_toast(f"「{self._hdd_disp(name)}」は接続されていません")
            return
        self._scanning = True
        disp = self._hdd_disp(name)
        progress = tk.Toplevel(self.root)
        progress.title("検索中...")
        progress.configure(bg=WHITE)
        progress.geometry("420x150")
        progress.resizable(False, False)
        progress.transient(self.root)
        progress.protocol("WM_DELETE_WINDOW", lambda: None)
        f = tk.Frame(progress, bg=WHITE, padx=20, pady=18)
        f.pack(fill=tk.BOTH, expand=True)
        tk.Label(f, text=f"🔍  「{disp}」を検索しています", font=(FONT,12,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(f, text="HDDの中を読むだけです（書き込みません）。終わるまでお待ちください。",
                 font=(FONT,9), bg=WHITE, fg=TEXT3).pack(anchor="w", pady=(2,10))
        pbar = ttk.Progressbar(f, orient="horizontal", length=380, mode="indeterminate")
        pbar.pack()
        pbar.start(12)

        def finish_ok(result):
            pbar.stop()
            progress.destroy()
            try:
                self._apply_scan_result(name, st, result)
            except Exception:
                self._log_error(f"「{disp}」の検索結果を取り込めませんでした\n" + traceback.format_exc())
            finally:
                self._scanning = False

        def finish_error(tb):
            pbar.stop()
            progress.destroy()
            self._scanning = False
            self._log_error(f"「{disp}」の検索に失敗しました\n" + tb)

        def worker():
            try:
                result = file_scanner.scan_all(st)
                self._call_in_ui(finish_ok, result)
            except Exception:
                self._call_in_ui(finish_error, traceback.format_exc())

        threading.Thread(target=worker, daemon=True).start()

    def _apply_scan_result(self, name, st, result):
        """1つのHDDの検索結果を取り込む。そのHDDの分だけ入れ替え、ほかのHDDはそのまま。"""
        self._drop_hidden(result)
        for tab in list(self._data.keys()):
            self._data[tab] = [it for it in self._data[tab] if it.get("hdd") != name]
        for tab, items in result.items():
            self._data.setdefault(tab, []).extend(items)
        self._hdd_changes = hdd_snapshot.detect_and_update(result, st)
        self._apply_saved_metadata()
        self._update_new_works()
        if tmdb_client.has_api_key():
            self.root.title("CineBox — TMDbと照合中...")
            self.root.update()
            self._match_tmdb_metadata()
        self._save_cache_for([name])
        self._build_recommendations()
        total = sum(1 for items in self._data.values() for it in items if it.get("hdd") == name)
        self._rebuild_ui()
        self._show_toast(f"「{self._hdd_disp(name)}」の検索が終わりました：{total}件")
        if self._hdd_changes:
            added = sum(len(c["added"]) for c in self._hdd_changes.values())
            removed = sum(len(c["removed"]) for c in self._hdd_changes.values())
            parts = ([f"追加{added}件"] if added else []) + ([f"削除{removed}件"] if removed else [])
            msg = "HDD変化を検知：" + "・".join(parts)
            self.root.after(1500, lambda: self._show_toast(msg, "詳細を見る", self._open_hdd_changes_dialog))

    # ── 作品の登録だけを消す（「消去」）。HDDのファイルは消さない ─────────
    def _drop_hidden(self, data):
        keys = set(self._hidden or {})
        if not keys:
            return
        for tab in list(data.keys()):
            data[tab] = [it for it in data[tab] if self._meta_key(it) not in keys]

    def _hide_item(self, item):
        """CineBoxの登録だけを消し、次の検索でも再登録されないよう記録する。
        観た・お気に入り・ポスター等の保存データは残す（「戻す」で元通りになる）。"""
        import traceback, copy
        from tkinter import messagebox
        title = item.get("title") or ""
        if not messagebox.askyesno("登録の消去", f"『{title}』の登録を消しますか。HDDのファイルは残ります"):
            return
        key = self._meta_key(item)
        base = self._find_item_base_tab(item)
        root_path = None
        for h in self._hdd_status:
            if h["name"] == item.get("hdd"):
                root_path = h.get("path")
        try:
            snap = json.loads(json.dumps(copy.deepcopy(item), default=list))
            entry = {"title": title, "hdd": item.get("hdd"), "rel_path": item.get("rel_path"),
                     "tab": base, "root": root_path, "item": snap}
            library_store.hide(key, entry)
            self._hidden = library_store.load_hidden()
        except Exception:
            self._log_error(f"『{title}』の登録を消せませんでした（何も変えていません）\n" + traceback.format_exc())
            return
        if base:
            try:
                self._data[base].remove(item)
            except ValueError:
                pass
        self._save_cache_for_item(item)
        popup = getattr(self, "_detail_popup", None)
        if popup is not None:
            try:
                popup.destroy()
            except Exception:
                pass
            self._detail_popup = None
        self._build_recommendations()
        self._populate()
        self._show_toast(f"『{title}』の登録を消しました（設定の「消した作品を戻す」から戻せます）")

    def _restore_hidden(self, key):
        import traceback
        try:
            entry = library_store.unhide(key)
            self._hidden = library_store.load_hidden()
        except Exception:
            self._log_error("消した作品を戻せませんでした\n" + traceback.format_exc())
            return False
        item = (entry or {}).get("item")
        tab = (entry or {}).get("tab")
        st = [h for h in self._hdd_status if h["name"] == (entry or {}).get("hdd")]
        if item and tab and st and st[0].get("connected"):
            old_root, new_root = entry.get("root"), st[0].get("path")
            if old_root and new_root and old_root != new_root:
                library_store._rebase(item, old_root, new_root)
            self._data.setdefault(tab, []).append(item)
            self._apply_saved_metadata()
            self._save_cache_for([item["hdd"]])
            self._build_recommendations()
            self._populate()
            self._show_toast(f"『{item.get('title')}』を戻しました")
        else:
            self._show_toast("戻す準備ができました。そのHDDをつないで「検索」を押すと一覧に出ます")
        return True

    # ── 設定（HDDの表示名・検索／消した作品を戻す） ─────────────────
    def _open_settings_dialog(self):
        import traceback
        popup = tk.Toplevel(self.root)
        popup.title("設定")
        popup.configure(bg=WHITE)
        popup.geometry("640x620")
        popup.minsize(520, 420)
        popup.transient(self.root)
        self._settings_popup = popup
        state = {"dirty": False}

        def close():
            popup.destroy()
            if state["dirty"]:
                self._rebuild_ui()          # 表示名の変更を、一覧・絞り込み・詳細へ反映
        popup.protocol("WM_DELETE_WINDOW", close)

        outer = tk.Frame(popup, bg=WHITE)
        outer.pack(fill=tk.BOTH, expand=True)
        footer = tk.Frame(outer, bg=WHITE)
        footer.pack(fill=tk.X, side=tk.BOTTOM, padx=20, pady=(0,14))
        self._btn(footer, "閉じる", cmd=close, px=16, py=7).pack(side=tk.RIGHT)
        canvas = tk.Canvas(outer, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=WHITE)
        wid = canvas.create_window((0,0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e=None: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e=None: canvas.itemconfig(wid, width=e.width))
        self._settings_inner = inner

        def render():
            for w in inner.winfo_children():
                w.destroy()
            body = tk.Frame(inner, bg=WHITE)
            body.pack(fill=tk.X, padx=20, pady=16)

            # ① HDDの名前と検索
            tk.Label(body, text="💽  HDDの名前と検索", font=(FONT,13,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")
            tk.Label(body, text=("「表示名」を書き換えると、一覧・絞り込み・作品の詳細・iPhone用書き出しの名前が変わります。"
                                 "変わるのはCineBoxの中の表示名だけで、HDD自体の名前やCineBoxの中の記号は変わりません"
                                 "（作品との結び付きもそのままです）。空にして保存すると元の名前に戻ります。"),
                     font=(FONT,9), bg=WHITE, fg=TEXT3, wraplength=560, justify="left").pack(anchor="w", pady=(2,8))
            if not self._hdd_status:
                tk.Label(body, text="登録されたHDDはまだありません。", font=(FONT,10), bg=WHITE, fg=TEXT3).pack(anchor="w")
            for h in self._hdd_status:
                name = h["name"]
                on = h["connected"]
                row = tk.Frame(body, bg=BG, padx=10, pady=8)
                row.pack(fill=tk.X, pady=3)
                top = tk.Frame(row, bg=BG)
                top.pack(fill=tk.X)
                tk.Label(top, text=("● " if on else "○ ") + f"元の名前：{name}" + ("" if on else "（未接続）"),
                         font=(FONT,10), bg=BG, fg=GREEN if on else TEXT3).pack(side=tk.LEFT)
                scan = self._btn(top, "🔍 検索", cmd=lambda n=name: (close(), self._start_hdd_scan(n)),
                                 px=10, py=4, fs=10, bg=ACCENT if on else SEPARATOR, fg=WHITE if on else TEXT3)
                scan.pack(side=tk.RIGHT)
                line = tk.Frame(row, bg=BG)
                line.pack(fill=tk.X, pady=(6,0))
                tk.Label(line, text="表示名", font=(FONT,10), bg=BG, fg=TEXT2).pack(side=tk.LEFT)
                var = tk.StringVar(value=(self._aliases or {}).get(name, ""))
                ent = tk.Entry(line, textvariable=var, font=(FONT,12), bg=WHITE, relief="flat",
                               highlightthickness=1, highlightbackground=BORDER)
                ent.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8,8), ipady=4)
                msg = tk.Label(row, text="", font=(FONT,9), bg=BG, fg=RED, anchor="w", justify="left", wraplength=540)
                def save(n=name, v=var, m=msg):
                    try:
                        ok, text = library_store.set_alias(n, v.get(), self._hdd_all_names)
                    except Exception:
                        self._log_error("HDDの表示名を保存できませんでした\n" + traceback.format_exc())
                        return
                    if not ok:
                        m.config(text="⚠ " + text, fg=RED)
                        self._show_toast("⚠ " + text)
                        return
                    self._aliases = library_store.load_aliases()
                    state["dirty"] = True
                    m.config(text="保存しました。" + (f"表示名：「{self._hdd_disp(n)}」" if v.get().strip() else "元の名前に戻しました。"), fg=GREEN)
                self._btn(line, "保存", cmd=save, px=12, py=5, fs=10).pack(side=tk.LEFT)
                msg.pack(fill=tk.X, pady=(4,0))
                ent.bind("<Return>", lambda e=None, f=save: f())

            tk.Frame(body, bg=SEPARATOR, height=1).pack(fill=tk.X, pady=14)

            # ② 消した作品を戻す
            tk.Label(body, text="↩  消した作品を戻す", font=(FONT,13,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")
            tk.Label(body, text=("「消去」した作品の一覧です。「戻す」を押すと一覧に戻ります（観た・お気に入りなどの印も元のままです）。"
                                 "ここにある作品は、HDDを検索しても再登録されません。"),
                     font=(FONT,9), bg=WHITE, fg=TEXT3, wraplength=560, justify="left").pack(anchor="w", pady=(2,8))
            hidden = self._hidden or {}
            if not hidden:
                tk.Label(body, text="消した作品はありません。", font=(FONT,10), bg=WHITE, fg=TEXT3).pack(anchor="w")
            for key, e in sorted(hidden.items(), key=lambda kv: kv[1].get("hidden_at", ""), reverse=True):
                row = tk.Frame(body, bg=BG, padx=10, pady=8)
                row.pack(fill=tk.X, pady=3)
                left = tk.Frame(row, bg=BG)
                left.pack(side=tk.LEFT, fill=tk.X, expand=True)
                tk.Label(left, text=e.get("title") or key, font=(FONT,11,"bold"), bg=BG, fg=TEXT,
                         anchor="w", wraplength=400, justify="left").pack(anchor="w")
                tk.Label(left, text=f"{self._hdd_disp(e.get('hdd'))}　{e.get('rel_path') or ''}　（{e.get('hidden_at','')}に消去）",
                         font=(FONT,9), bg=BG, fg=TEXT3, anchor="w", wraplength=400, justify="left").pack(anchor="w")
                def do_restore(k=key):
                    if self._restore_hidden(k):
                        render()
                self._btn(row, "戻す", cmd=do_restore, px=14, py=5, fs=10).pack(side=tk.RIGHT)
        render()

    def _open_episode_rename_dialog(self, series_item, ep, on_rematch=None):
        """シリーズ内の1話だけをリネームするダイアログ。TMDbから取得できた
        公式話数タイトルがあれば、それを使った名前を提案する。"""
        ext = os.path.splitext(ep["path"])[1]
        season = ep.get("tmdb_season")
        num = ep.get("tmdb_episode_num")
        if season is None or num is None:
            season, num = file_scanner.parse_episode_number(ep["rel_path"])
            if season is None:
                season = 1

        tmdb_title = ep.get("tmdb_episode_title")
        series_name = series_item.get("tmdb_title") or series_item["title"]
        if tmdb_title and num is not None:
            suggested = f"{series_name}_S{season:02d}E{num:02d}_{tmdb_title}{ext}"
        else:
            suggested = os.path.basename(ep["path"])

        popup = tk.Toplevel(self.root)
        popup.title("話数のファイル名を変更")
        popup.configure(bg=WHITE)
        popup.geometry("460x300")
        popup.minsize(380, 260)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="話数のファイル名を変更", font=(FONT,14,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        if tmdb_title:
            source = ep.get("episode_title_source")
            source_label = "Wikipedia（要確認）" if source == "wikipedia" else "TMDb"
            tk.Label(content, text=f"{source_label}の話数タイトル: 第{num}話「{tmdb_title}」",
                     font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=400, justify="left").pack(anchor="w", pady=(4,0))
        else:
            tk.Label(content, text="この話のタイトルはまだ取得できていません（TMDb/Wikipediaどちらにも無いか、未照合です）。",
                     font=(FONT,10), bg=WHITE, fg=TEXT3, wraplength=400, justify="left").pack(anchor="w", pady=(4,0))

        tk.Label(content, text="変更前：", font=(FONT,10), bg=WHITE, fg=TEXT2).pack(anchor="w", pady=(12,0))
        tk.Label(content, text=os.path.basename(ep["path"]), font=(FONT,11), bg=WHITE, fg=TEXT,
                 wraplength=400, justify="left").pack(anchor="w")

        tk.Label(content, text="変更後：", font=(FONT,10), bg=WHITE, fg=TEXT2).pack(anchor="w", pady=(10,0))
        name_var = tk.StringVar(value=suggested)
        entry = tk.Entry(content, textvariable=name_var, font=(FONT,12), bg=BG,
                         relief="flat", highlightthickness=1, highlightbackground=BORDER)
        entry.pack(fill=tk.X, pady=(2,4), ipady=6)
        entry.focus_set()
        entry.select_range(0, tk.END)

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=RED)
        status_lbl.pack(anchor="w")

        def on_confirm():
            new_name = name_var.get().strip()
            if not new_name:
                status_lbl.config(text="名前を入力してください。")
                return
            old_path = ep["path"]
            directory = os.path.dirname(old_path)
            new_path = os.path.join(directory, new_name)
            if new_path == old_path:
                popup.destroy()
                return
            if os.path.exists(new_path):
                status_lbl.config(text="その名前のファイルは既に存在します。")
                return
            try:
                os.rename(old_path, new_path)
            except Exception as e:
                status_lbl.config(text=f"変更に失敗しました: {e}")
                return
            root = self._hdd_root_for(series_item)
            ep["path"] = new_path
            ep["filename"] = new_name
            ep["rel_path"] = os.path.relpath(new_path, root) if root else new_name
            ep["title"] = file_scanner._make_title(new_name)
            self._save_cache_for_item(series_item)
            popup.destroy()
            self._show_toast("話数のファイル名を変更しました")
            if on_rematch:
                on_rematch()

        btn_row = tk.Frame(content, bg=WHITE)
        btn_row.pack(fill=tk.X, pady=(16,0))
        self._btn(btn_row, "変更する", cmd=on_confirm, px=16, py=8).pack(side=tk.LEFT)
        self._btn(btn_row, "キャンセル", cmd=popup.destroy, px=16, py=8,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

        popup.bind("<Return>", lambda e=None: on_confirm())

    def _open_rename_dialog(self, item, on_rematch=None):
        popup = tk.Toplevel(self.root)
        popup.title("リネーム")
        popup.configure(bg=WHITE)
        popup.geometry("520x300")
        popup.minsize(440, 280)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=22, pady=20)

        tk.Label(content, text=("フォルダ名を変更（シリーズ全体）" if item.get("is_group") else "ファイル名を変更"),
                 font=(FONT,14,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")

        current_name = os.path.basename(item["path"])
        tk.Label(content, text="変更前：", font=(FONT,10), bg=WHITE, fg=TEXT2).pack(anchor="w", pady=(12,0))
        tk.Label(content, text=current_name, font=(FONT,11), bg=WHITE, fg=TEXT,
                 wraplength=470, justify="left").pack(anchor="w")

        tk.Label(content, text="変更後：", font=(FONT,10), bg=WHITE, fg=TEXT2).pack(anchor="w", pady=(12,4))

        name_var = tk.StringVar(value=self._suggest_rename_name(item))
        entry = tk.Entry(content, textvariable=name_var, font=(FONT,12), bg=BG, fg=TEXT,
                         bd=0, insertbackground=TEXT)
        entry.pack(fill=tk.X, ipady=7)
        entry.focus_set()
        entry.select_range(0, tk.END)

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=RED)
        status_lbl.pack(anchor="w", pady=(8,0))

        def on_confirm():
            new_name = name_var.get().strip()
            if not new_name:
                status_lbl.config(text="ファイル名が空です。")
                return
            if "/" in new_name or ":" in new_name:
                status_lbl.config(text="ファイル名に「/」や「:」は使えません。")
                return
            ok, msg = self._perform_rename(item, new_name)
            if ok:
                popup.destroy()
                if on_rematch:
                    on_rematch()
                self._populate()
                self._show_toast("名前を変更しました", "元に戻す", self._undo_last_rename)
            else:
                status_lbl.config(text=msg)

        btn_row = tk.Frame(content, bg=WHITE)
        btn_row.pack(fill=tk.X, pady=(16,0))
        self._btn(btn_row, "変更する", cmd=on_confirm, px=16, py=8).pack(side=tk.LEFT)
        self._btn(btn_row, "キャンセル", cmd=popup.destroy, px=16, py=8,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

        popup.bind("<Return>", lambda e=None: on_confirm())

    # ── 手動メタデータ入力（DMM等、API連携できないサイトのページから
    #    サムネイル・出演者を1つずつ手作業でコピーしてくる用途） ──────
    def _load_item_thumbnail(self, item, size):
        """サムネイル画像を読み込む。手動で貼り付けた画像があればそれを
        優先し、無ければ従来通りTMDbのポスターURLから読み込む。"""
        manual_path = image_loader.manual_poster_path(item["path"])
        if os.path.isfile(manual_path):
            photo = image_loader.load_local_thumbnail(manual_path, size=size)
            if photo:
                return photo
        return image_loader.load_thumbnail(item.get("poster_url"), size=size)

    def _paste_clipboard_image_to(self, dest_path):
        """クリップボードにコピーされている画像をdest_pathへPNGとして保存する。
        ブラウザ（DMM等）で画像を右クリック→コピーし、この機能で貼り付ける
        使い方を想定。macOSのクリップボードから画像データを取り出すため、
        AppleScript経由で書き出す。"""
        import subprocess
        script = f'''
        set theFile to POSIX file "{dest_path}"
        try
            set theClip to the clipboard as «class PNGf»
        on error
            return "NO_IMAGE"
        end try
        set fileRef to open for access theFile with write permission
        set eof fileRef to 0
        write theClip to fileRef
        close access fileRef
        return "OK"
        '''
        try:
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            result = subprocess.run(["osascript", "-e", script],
                                    capture_output=True, text=True, timeout=15)
            output = (result.stdout or "").strip()
            if output == "NO_IMAGE":
                return False, "クリップボードに画像が見つかりません。ブラウザで画像を右クリック→コピーしてから、もう一度試してください。"
            if result.returncode != 0:
                return False, (result.stderr or "不明なエラー").strip()
            return True, "OK"
        except Exception as e:
            return False, str(e)

    def _open_manual_cast_dialog(self, item, on_rematch=None):
        """出演者を手動で入力するダイアログ（DMM等、TMDbに情報が無い作品向け）。
        名前をカンマまたは改行区切りで入力する。TMDbの人物IDは無いため、
        共演作品検出機能はこの手動入力分には使えない（名前の表示のみ）。"""
        popup = tk.Toplevel(self.root)
        popup.title("出演者を入力")
        popup.configure(bg=WHITE)
        popup.geometry("420x400")
        popup.minsize(360, 340)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="出演者を入力", font=(FONT,14,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(content, text="名前をカンマ、または改行区切りで入力してください。",
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=370, justify="left").pack(anchor="w", pady=(4,10))

        existing = ", ".join(
            (c.get("name") if isinstance(c, dict) else c) for c in (item.get("cast") or [])
        )
        text_box = tk.Text(content, font=(FONT,12), bg=BG, relief="flat",
                           highlightthickness=1, highlightbackground=BORDER, height=8)
        text_box.pack(fill=tk.BOTH, expand=True, pady=(0,6))
        text_box.insert("1.0", existing)
        text_box.focus_set()

        # DMM等のページからコピーした名前をそのまま貼り付けられるようにする
        # （tkinterの入力欄はCmd+Vが効かないことがあるため、ボタンと
        #   右クリックメニューの両方を用意する）
        def do_paste():
            try:
                clip = self.root.clipboard_get()
            except Exception:
                clip = ""
            if clip:
                text_box.insert(tk.INSERT, clip.strip())

        paste_row = tk.Frame(content, bg=WHITE)
        paste_row.pack(fill=tk.X, pady=(0,10))
        self._btn(paste_row, "📋 貼り付け", cmd=do_paste, px=10, py=6, fs=10,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT)
        self._btn(paste_row, "全て削除", cmd=lambda: text_box.delete("1.0", "end"), px=10, py=6, fs=10,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(6,0))

        ctx_menu = tk.Menu(text_box, tearoff=0)
        ctx_menu.add_command(label="貼り付け", command=do_paste)
        ctx_menu.add_command(label="全て削除", command=lambda: text_box.delete("1.0", "end"))
        def show_ctx_menu(e):
            ctx_menu.tk_popup(e.x_root, e.y_root)
        text_box.bind("<Button-2>", show_ctx_menu)   # macOSの右クリック
        text_box.bind("<Button-3>", show_ctx_menu)   # 環境によってはこちら

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=RED)
        status_lbl.pack(anchor="w")

        def on_save():
            raw = text_box.get("1.0", "end").strip()
            names = [n.strip() for n in re.split(r"[,、\n]+", raw) if n.strip()] if raw else []
            item["cast"] = [{"name": n, "person_id": None} for n in names]
            self._persist_item(item)
            popup.destroy()
            self._show_toast("出演者を保存しました" if names else "出演者を空にしました")
            if on_rematch:
                on_rematch()

        btn_row = tk.Frame(content, bg=WHITE)
        btn_row.pack(fill=tk.X, pady=(4,0))
        self._btn(btn_row, "保存する", cmd=on_save, px=16, py=8).pack(side=tk.LEFT)
        self._btn(btn_row, "キャンセル", cmd=popup.destroy, px=16, py=8,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

    # ── 重複ファイルの削除（Finderのゴミ箱へ移動する。完全削除はしない） ──
    def _move_to_trash(self, path):
        """ファイル（またはフォルダ）をFinder経由でゴミ箱へ移動する。
        os.removeによる完全削除はせず、間違えても取り消せるようにするため、
        必ずこの方法を使う。"""
        import subprocess
        escaped = path.replace("\\", "\\\\").replace('"', '\\"')
        script = f'tell application "Finder" to delete POSIX file "{escaped}"'
        try:
            result = subprocess.run(["osascript", "-e", script],
                                    capture_output=True, text=True, timeout=30)
            if result.returncode != 0:
                return False, (result.stderr or "不明なエラー").strip()
            return True, "OK"
        except Exception as e:
            return False, str(e)

    def _find_item_base_tab(self, item):
        for base_tab, lst in self._data.items():
            if item in lst:
                return base_tab
        return None

    def _remove_item_from_library(self, item):
        """データ上から作品を取り除く（ファイル自体はこの時点で既にゴミ箱へ
        移動済みという前提。metadata_storeのキーも一緒に削除する）"""
        base_tab = self._find_item_base_tab(item)
        if base_tab:
            try:
                self._data[base_tab].remove(item)
            except ValueError:
                pass
        self._metadata_store.pop(self._meta_key(item), None)
        metadata_store.save(self._metadata_store)

    def _open_duplicate_manager_dialog(self, group_items, heading):
        """重複ファイルの一覧を表示し、不要な方をゴミ箱へ移動できるようにする
        ダイアログ。「⚠ 同名あり」「📏 容量一致で別名あり」バッジから開く。"""
        popup = tk.Toplevel(self.root)
        popup.title("重複ファイルの整理")
        popup.configure(bg=WHITE)
        popup.geometry("560x520")
        popup.minsize(440, 360)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="🗑  重複ファイルの整理", font=(FONT,14,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(content, text=heading, font=(FONT,10), bg=WHITE, fg=TEXT2,
                 wraplength=500, justify="left").pack(anchor="w", pady=(2,10))
        tk.Label(content, text="「ファイル消去」を押すと、確認のあとFinderのゴミ箱へ移します（完全には消えません）。1つずつ、手で選んで消します。",
                 font=(FONT,10), bg=WHITE, fg=TEXT3).pack(anchor="w", pady=(0,10))

        wrap = tk.Frame(content, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        wrap.pack(fill=tk.BOTH, expand=True, pady=(0,10))
        canvas = tk.Canvas(wrap, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=WHITE)
        wid = canvas.create_window((0,0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e=None: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e=None: canvas.itemconfig(wid, width=e.width))

        remaining = list(group_items)

        def render_rows():
            for w in inner.winfo_children():
                w.destroy()
            if len(remaining) < 2:
                tk.Label(inner, text="重複は解消されました。", font=(FONT,11),
                         bg=WHITE, fg=TEXT2).pack(anchor="w", padx=12, pady=16)
                return
            for i, it in enumerate(remaining):
                row_bg = ROW_A if i % 2 == 0 else ROW_B
                row = tk.Frame(inner, bg=row_bg, padx=10, pady=8)
                row.pack(fill=tk.X)

                left = tk.Frame(row, bg=row_bg)
                left.pack(side=tk.LEFT, fill=tk.X, expand=True)
                title_txt = it["title"] + ("（シリーズ全" + str(len(it.get("episode_files") or [])) + "話）" if it.get("is_group") else "")
                tk.Label(left, text=title_txt, font=(FONT,11,"bold"), bg=row_bg, fg=TEXT,
                         anchor="w", wraplength=340, justify="left").pack(anchor="w")
                on = it.get("hdd") in self._hdd_on_names
                meta_txt = f"{self._hdd_disp(it.get('hdd'))}　{self._human_size(it.get('size') or 0)}　{it.get('rel_path') or ''}"
                tk.Label(left, text=meta_txt, font=(FONT,9), bg=row_bg,
                         fg=TEXT2 if on else RED, anchor="w", wraplength=340, justify="left").pack(anchor="w")

                del_btn = tk.Label(row, text="🗑 ファイル消去", font=(FONT,10,"bold"), bg="#FFD6D6",
                                   fg="#B00020", padx=8, pady=5, cursor="hand2")
                del_btn.pack(side=tk.RIGHT, padx=(8,0))
                del_btn.bind("<Button-1>", lambda e, it=it: do_delete(it))

        def do_delete(it):
            import traceback
            if it.get("hdd") not in self._hdd_on_names:
                self._show_toast("このHDDは接続されていません。")
                return
            if not os.path.exists(it["path"]):
                self._show_toast("ファイル（またはフォルダ）が見つかりません。")
                return
            from tkinter import messagebox
            fname = os.path.basename(it["path"])
            warn = ""
            if it.get("is_group"):
                warn = f"\n\n※これはシリーズ全体（{len(it.get('episode_files') or [])}話）が入ったフォルダです。フォルダごとゴミ箱へ移ります。"
            if not messagebox.askyesno(
                "ファイル消去の確認",
                f"このファイルをゴミ箱へ移しますか。\nファイル名：{fname}\nHDD：{self._hdd_disp(it.get('hdd'))}\n"
                f"大きさ：{self._human_size(it.get('size') or 0)}{warn}"):
                return
            ok, msg = self._move_to_trash(it["path"])
            if not ok:
                # ゴミ箱へ移せなかった時は、完全に消す方へは切り替えない。エラーを全文で出すだけ。
                self._log_error("ファイル消去：ゴミ箱へ移せませんでした（ファイルは消していません）\n"
                                f"ファイル名：{fname}\nHDD：{self._hdd_disp(it.get('hdd'))}\n場所：{it['path']}\n"
                                f"エラーの全文：\n{msg}")
                return
            self._remove_item_from_library(it)
            self._save_cache_for_item(it)
            try:
                remaining.remove(it)
            except ValueError:
                pass
            render_rows()
            self._populate()
            self._show_toast(f"「{it['title']}」をゴミ箱へ移しました")

        render_rows()

        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X)
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    def _build_recommendations(self):
        """ライブラリの実データから「おすすめ」の候補を作る。
        TMDb評価が付いていて、まだ「観たい」チェックが付いていない
        （＝おそらく未視聴の）作品を優先する。該当が少なすぎる場合は、
        視聴済みも含めて評価がある作品全体から選ぶ。
        （music/adult/otherはTMDb照合の対象外＝ratingが付かないため、
        自然にこの「おすすめ」の対象からも外れる）"""
        all_items = self._all_items_flat()
        # 「観た」印の付いた作品は、おすすめから常に外す
        rated = [i for i in all_items
                 if isinstance(i.get("rating"), (int, float)) and not i.get("watched")]
        unwatched = [i for i in rated if not i.get("watch")]
        pool = unwatched if len(unwatched) >= 3 else rated
        pool_sorted = sorted(pool, key=lambda i: i["rating"], reverse=True)
        self._rec_items = pool_sorted[:15]
        self._rec_iter = itertools.cycle(self._rec_items) if self._rec_items else None
        self._current_rec_item = None

    def _rec_text_for(self, item):
        stars = f"★{item['rating']:.1f}/10"
        bits = [b for b in [item.get("genre"), f"{item['year']}年" if item.get("year") else None] if b]
        base = f"{item['title']}  {stars}"
        return f"{base}  ─  {'・'.join(bits)}" if bits else base

    def _perform_rename(self, item, new_name):
        old_path = item["path"]
        old_key = self._meta_key(item)  # rel_pathを書き換える前に、旧キーを控えておく
        directory = os.path.dirname(old_path)
        new_path = os.path.join(directory, new_name)

        if new_path == old_path:
            return False, "変更前と同じ名前です。"
        if os.path.exists(new_path):
            msg = "その名前のフォルダは既に存在します。" if item.get("is_group") else "その名前のファイルは既に存在します。"
            return False, msg

        try:
            os.rename(old_path, new_path)
        except Exception as e:
            return False, f"変更に失敗しました: {e}"

        self._last_rename = {"old_path": old_path, "new_path": new_path}

        item["path"] = new_path
        root = self._hdd_root_for(item)
        item["rel_path"] = os.path.relpath(new_path, root) if root else new_name
        if item.get("is_group"):
            # フォルダ名には拡張子の概念が無いため、_make_title（拡張子除去）は使わない
            item["title"] = unicodedata.normalize("NFC", new_name)
            # フォルダ配下の各話のパスも、新しいフォルダ名に合わせて更新する
            for ep in item.get("episode_files", []):
                ep["path"] = os.path.join(new_path, ep["filename"])
                ep["rel_path"] = os.path.relpath(ep["path"], root) if root else ep["filename"]
        else:
            item["title"] = file_scanner._make_title(new_name)

        # 保存データのキーをリネーム後のパスへ移行してから保存
        self._metadata_store.pop(old_key, None)
        self._persist_item(item)
        self._save_cache_for_item(item)

        return True, "OK"

    def _undo_last_rename(self):
        info = getattr(self, "_last_rename", None)
        if not info:
            return
        old_path, new_path = info["old_path"], info["new_path"]
        if not os.path.exists(new_path):
            return
        try:
            os.rename(new_path, old_path)
        except Exception:
            return
        for tab_items in self._data.values():
            for it in tab_items:
                if it.get("path") == new_path:
                    current_key = self._meta_key(it)  # rel_pathを書き換える前に控えておく
                    it["path"] = old_path
                    root = self._hdd_root_for(it)
                    old_name = os.path.basename(old_path)
                    it["rel_path"] = os.path.relpath(old_path, root) if root else old_name
                    if it.get("is_group"):
                        it["title"] = unicodedata.normalize("NFC", old_name)
                        for ep in it.get("episode_files", []):
                            ep["path"] = os.path.join(old_path, ep["filename"])
                            ep["rel_path"] = os.path.relpath(ep["path"], root) if root else ep["filename"]
                    else:
                        it["title"] = file_scanner._make_title(old_name)
                    self._metadata_store.pop(current_key, None)
                    self._persist_item(it)
                    self._save_cache_for_item(it)
                    break
        self._last_rename = None
        self._populate()

    def _log_error(self, message):
        """エラーの全文をメイン画面（下部の赤い枠）に出し続け、クリップボードにも
        コピーする。枠は「閉じる」を押すまで消えない（数秒で消えるトーストだけに
        しない）。別スレッドから呼ばれても安全なよう、画面操作は本体スレッドへ回す。"""
        import datetime, threading
        if threading.current_thread() is not threading.main_thread():
            try:
                self._call_in_ui(lambda m=message: self._log_error(m))
            except Exception:
                pass
            return
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self._error_log.append(f"[{ts}] {message}")
        del self._error_log[:-30]   # 古いものから捨てて最新30件まで
        try:
            self._copy_to_clipboard(self._error_full_text())
        except Exception:
            pass
        self._refresh_error_panel()
        first_line = str(message).strip().splitlines()[0] if str(message).strip() else "エラー"
        self._show_toast(first_line[:80] + "　（下の赤い枠に全文があります）")

    def _call_in_ui(self, fn, *args):
        """別スレッド（コピー・書き出しの作業スレッド）から、画面の操作を本体スレッドへ
        頼む。tkinterを別スレッドから直接触ると不安定になるため、待ち行列を経由する。"""
        self._ui_queue.put((fn, args))

    def _drain_ui_queue(self):
        import queue
        try:
            while True:
                fn, args = self._ui_queue.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    import traceback
                    self._log_error("画面の更新中にエラーが起きました\n" + traceback.format_exc())
        except queue.Empty:
            pass
        try:
            self.root.after(50, self._drain_ui_queue)
        except Exception:
            pass

    def _on_tk_exception(self, exc, val, tb):
        """画面操作中に起きた想定外のエラー。標準ではターミナルに出るだけなので、
        全文をメイン画面に出す。"""
        import traceback
        try:
            text = "".join(traceback.format_exception(exc, val, tb))
            self._log_error("予期しないエラーが起きました\n" + text)
        except Exception:
            traceback.print_exception(exc, val, tb)

    def _error_full_text(self):
        return (f"==== CineBox v{APP_VERSION} エラーログ（{APP_BUILD_TAG}） ====\n"
                + "\n\n".join(self._error_log))

    def _build_error_panel(self):
        """メイン画面下部のエラー表示枠の置き場所を作る（エラーが無い間は高さゼロ）。"""
        self._err_holder = tk.Frame(self.root, bg=BG)
        self._err_holder.pack(fill=tk.X, side=tk.BOTTOM)
        self._refresh_error_panel()

    def _refresh_error_panel(self):
        holder = getattr(self, "_err_holder", None)
        try:
            if holder is None or not holder.winfo_exists():
                return
        except Exception:
            return
        for w in holder.winfo_children():
            w.destroy()
        if not self._error_log:
            return
        pbg = "#FFF1F0"
        panel = tk.Frame(holder, bg=pbg, highlightbackground=RED, highlightthickness=1)
        panel.pack(fill=tk.X, padx=20, pady=(0,8))
        head = tk.Frame(panel, bg=pbg)
        head.pack(fill=tk.X, padx=10, pady=(8,4))
        tk.Label(head, text=f"⚠ エラーが{len(self._error_log)}件あります（閉じるまでここに残ります）",
                 font=(FONT,11,"bold"), bg=pbg, fg="#B00020").pack(side=tk.LEFT)
        close_b = self._btn(head, "✖ 閉じる", cmd=self._clear_errors, px=10, py=4, fs=10,
                            bg=BG, fg=TEXT, hov=SEPARATOR)
        close_b.pack(side=tk.RIGHT)
        copy_b = self._btn(head, "📋 全部コピー", cmd=self._copy_all_errors, px=10, py=4, fs=10,
                           bg="#B00020", fg=WHITE, hov="#8A0019")
        copy_b.pack(side=tk.RIGHT, padx=(0,6))

        body = tk.Frame(panel, bg=pbg)
        body.pack(fill=tk.X, padx=10, pady=(0,8))
        full = self._error_full_text()
        n_lines = min(8, max(3, full.count("\n") + 1))
        txt = tk.Text(body, height=n_lines, wrap="word", font=(FONT,10), bg=WHITE, fg=TEXT,
                      bd=0, highlightbackground=BORDER, highlightthickness=1)
        sb = tk.Scrollbar(body, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        txt.pack(side=tk.LEFT, fill=tk.X, expand=True)
        txt.insert("1.0", full)
        txt.see("end")
        txt.config(state="disabled")   # 読み取り専用（選択・コピーはできる）

        menu = tk.Menu(txt, tearoff=0)
        menu.add_command(label="選択部分をコピー",
                         command=lambda: (self.root.clipboard_clear(),
                                          self.root.clipboard_append(txt.get("sel.first", "sel.last"))
                                          if txt.tag_ranges("sel") else None))
        menu.add_command(label="全部コピー", command=self._copy_all_errors)
        def popup_menu(e):
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()
        for ev in ("<Button-2>", "<Button-3>", "<Control-Button-1>"):
            txt.bind(ev, popup_menu)

    def _copy_all_errors(self):
        self._copy_to_clipboard(self._error_full_text())
        self._show_toast("エラーの全文をコピーしました")

    def _clear_errors(self):
        self._error_log = []
        self._refresh_error_panel()

    def _show_toast(self, message, action_label=None, action_cmd=None):
        """画面下部に短い通知を表示する。action_label/action_cmdを指定すると
        リンク付きの通知（例：「元に戻す」）になる。"""
        toast = tk.Toplevel(self.root)
        toast.overrideredirect(True)
        toast.configure(bg="#1A1A1A")
        try:
            toast.attributes("-topmost", True)
        except Exception:
            pass

        frame = tk.Frame(toast, bg="#1A1A1A", padx=14, pady=10)
        frame.pack()
        tk.Label(frame, text=message, font=(FONT,10), bg="#1A1A1A", fg=WHITE).pack(side=tk.LEFT)

        if action_label and action_cmd:
            def run_action():
                action_cmd()
                try:
                    toast.destroy()
                except Exception:
                    pass
            action_btn = tk.Label(frame, text=action_label, font=(FONT,10,"bold"),
                                  bg="#1A1A1A", fg="#4DA3FF", cursor="hand2")
            action_btn.pack(side=tk.LEFT, padx=(12,0))
            action_btn.bind("<Button-1>", lambda e=None: run_action())

        self.root.update_idletasks()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        toast.update_idletasks()
        tw, th = toast.winfo_width(), toast.winfo_height()
        x = rx + (rw - tw) // 2
        y = ry + rh - th - 40
        toast.geometry(f"+{x}+{y}")

        toast.after(6000, lambda: toast.destroy() if toast.winfo_exists() else None)

    def _open_manual_search_dialog(self, item, on_rematch):
        is_anime_tab = self._tab in ("anime_jp", "anime_intl")
        if is_anime_tab:
            # アニメは劇場版（movie）とシリーズ版（tv）のどちらもあり得るため、
            # 既に一方で照合済みならその種別を初期値にし、未照合ならmovieを初期値にする
            if item.get("episodes") is not None:
                initial_kind = "tv"
            else:
                initial_kind = "movie"
        else:
            initial_kind = "movie" if self._tab in ("movie_jp", "movie_intl") else "tv"
        kind_state = {"kind": initial_kind}

        popup = tk.Toplevel(self.root)
        popup.title("TMDbで手動検索")
        popup.configure(bg=WHITE)
        popup.geometry("480x560")
        popup.minsize(420, 400)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="タイトルで検索", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w", pady=(0,8))

        search_row = tk.Frame(content, bg=WHITE)
        search_row.pack(fill=tk.X, pady=(0,10))
        query_var = tk.StringVar(value=tmdb_client.clean_title_for_search(item["title"]))
        entry = tk.Entry(search_row, textvariable=query_var, font=(FONT,12),
                         bg=BG, fg=TEXT, bd=0, insertbackground=TEXT)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7)
        entry.focus_set()
        entry.select_range(0, tk.END)

        if is_anime_tab:
            kind_row = tk.Frame(content, bg=WHITE)
            kind_row.pack(fill=tk.X, pady=(0,10))
            tk.Label(kind_row, text="検索対象：", font=(FONT,10), bg=WHITE, fg=TEXT2).pack(side=tk.LEFT)
            kind_btn_labels = {}
            def set_kind(new_kind):
                kind_state["kind"] = new_kind
                for k, lbl in kind_btn_labels.items():
                    active = k == new_kind
                    lbl.config(fg=ACCENT if active else TEXT2, font=(FONT,10,"bold" if active else "normal"))
                do_search()
            for k, txt in (("movie", "劇場版（映画）"), ("tv", "シリーズ版（TV）")):
                is_active = k == initial_kind
                lbl = tk.Label(kind_row, text=txt, font=(FONT,10,"bold" if is_active else "normal"),
                               bg=WHITE, fg=ACCENT if is_active else TEXT2, cursor="hand2", padx=8)
                lbl.pack(side=tk.LEFT)
                lbl.bind("<Button-1>", lambda e, kk=k: set_kind(kk))
                kind_btn_labels[k] = lbl

        result_wrap = tk.Frame(content, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        result_wrap.pack(fill=tk.BOTH, expand=True)
        result_canvas = tk.Canvas(result_wrap, bg=WHITE, highlightthickness=0)
        result_sb = tk.Scrollbar(result_wrap, orient="vertical", command=result_canvas.yview)
        result_canvas.configure(yscrollcommand=result_sb.set)
        result_sb.pack(side=tk.RIGHT, fill=tk.Y)
        result_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        result_inner = tk.Frame(result_canvas, bg=WHITE)
        rwid = result_canvas.create_window((0,0), window=result_inner, anchor="nw")
        result_inner.bind("<Configure>", lambda e=None: result_canvas.configure(scrollregion=result_canvas.bbox("all")))
        result_canvas.bind("<Configure>", lambda e=None: result_canvas.itemconfig(rwid, width=e.width))

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=TEXT2)

        def pick(match):
            self._apply_tmdb_match(item, match, kind_state["kind"])
            self._persist_item(item)
            popup.destroy()
            on_rematch()      # 詳細ポップアップを再描画
            self._populate()  # 一覧側（サムネイル・評価）も更新

        def do_search():
            for w in result_inner.winfo_children():
                w.destroy()
            q = query_var.get().strip()
            if not q:
                return
            status_lbl.config(text="検索中...")
            status_lbl.pack(anchor="w", pady=(8,0))
            popup.update()
            try:
                candidates = tmdb_client.search_candidates(q, kind=kind_state["kind"], max_results=8)
            except Exception:
                candidates = []
            status_lbl.pack_forget()

            if not candidates:
                tk.Label(result_inner, text="見つかりませんでした。別のキーワードで試してください。",
                         font=(FONT,10), bg=WHITE, fg=TEXT3, pady=20).pack()
                return

            for i, cand in enumerate(candidates):
                row_bg = ROW_A if i % 2 == 0 else ROW_B
                row = tk.Frame(result_inner, bg=row_bg, padx=10, pady=8, cursor="hand2")
                row.pack(fill=tk.X)
                if i > 0:
                    tk.Frame(result_inner, bg=SEPARATOR, height=1).pack(fill=tk.X)
                title_txt = cand["title"] + (f"（{cand['year']}）" if cand.get("year") else "")
                tl = tk.Label(row, text=title_txt, font=(FONT,11,"bold"),
                             bg=row_bg, fg=TEXT, anchor="w")
                tl.pack(fill=tk.X)
                rating = cand.get("rating")
                sub = f"★ {rating:.1f}" if isinstance(rating, (int,float)) else "評価なし"
                sl = tk.Label(row, text=sub, font=(FONT,9), bg=row_bg, fg=STAR, anchor="w")
                sl.pack(fill=tk.X)
                for w in (row, tl, sl):
                    w.bind("<Button-1>", lambda e, c=cand: pick(c))

        self._btn(search_row, "検索", cmd=do_search, px=14, py=7).pack(side=tk.LEFT, padx=(8,0))
        popup.bind("<Return>", lambda e=None: do_search())

        do_search()  # 開いた時点で一度自動検索しておく

    # ── 動作ログ：生成してクリップボードへコピー（ファイルは作らない）──
    def _generate_activity_log(self):
        import datetime
        lines = []
        lines.append("=" * 50)
        lines.append("CineBox 動作ログ")
        lines.append(f"生成日時: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"コードバージョン: {APP_BUILD_TAG}")
        lines.append(f"TMDb APIキー: {'設定済み' if tmdb_client.has_api_key() else '未設定'}")
        lines.append(f"Pillow(画像表示): {'利用可能' if image_loader.pil_available() else '利用不可'}")
        lines.append("=" * 50)
        lines.append("")

        error_log = getattr(self, "_error_log", None)
        if error_log:
            lines.append("【このセッション中に発生したエラー】")
            lines.extend(f"  {e}" for e in error_log)
            lines.append("")

        lines.append("【HDD検出結果】")
        if not self._hdd_status:
            lines.append("  （登録済みHDDなし）")
        for h in self._hdd_status:
            state = "接続中" if h["connected"] else "未接続"
            path = h.get("path") or "(未接続のためパスなし)"
            lines.append(f"  - {self._hdd_disp(h['name'])}（元の名前：{h['name']}）  [{state}]  {path}")
        lines.append("")

        lines.append("【HDD変化検知（前回スキャンとの差分）】")
        if not self._hdd_changes:
            lines.append("  変化なし（または全HDDが今回初めてのスキャン）")
        else:
            for hdd_name, ch in self._hdd_changes.items():
                lines.append(f"  - {self._hdd_disp(hdd_name)}：追加{len(ch.get('added') or [])}件・削除{len(ch.get('removed') or [])}件")
        lines.append("")

        for tab_id, tab_label in TAB_LABELS.items():
            items = self._items_for_tab(tab_id)
            title_counts = {}
            for it in items:
                title_counts[it["title"]] = title_counts.get(it["title"], 0) + 1
            lines.append(f"【{tab_label} タブ】 {len(items)}件")
            for it in items:
                dup_mark = "  ← 同名あり" if title_counts.get(it["title"], 0) > 1 else ""
                lines.append(f"  - {it['title']}")
                lines.append(f"      HDD: {self._hdd_disp(it['hdd'])} / パス: {it.get('rel_path','?')}{dup_mark}")
            lines.append("")

        lines.append("=" * 50)
        lines.append("ログ終了")
        lines.append("=" * 50)
        return "\n".join(lines)

    def _copy_to_clipboard(self, text):
        """pbcopy経由でクリップボードにコピーする（ファイルを作らない）。
        失敗してもアプリの動作は止めない。"""
        try:
            import subprocess
            p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
            p.communicate(text.encode("utf-8"))
        except Exception:
            # pbcopyが無い環境（Windows変換後など）ではtkinterのクリップボードで代替
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(text)
                self.root.update()
            except Exception:
                pass

    def _copy_image_to_clipboard(self, image_path):
        """画像ファイルをクリップボードに画像としてコピーする（osascript経由）。
        戻り値: (成功したか, メッセージ)"""
        if not image_path or not os.path.isfile(image_path):
            return False, "画像がまだ取得できていません。"
        try:
            import subprocess
            script = f'set the clipboard to (read (POSIX file "{image_path}") as JPEG picture)'
            result = subprocess.run(["osascript", "-e", script],
                                    capture_output=True, text=True, timeout=10)
            if result.returncode != 0:
                return False, f"コピーに失敗しました: {result.stderr.strip()}"
            return True, "画像をコピーしました"
        except Exception as e:
            return False, f"コピーに失敗しました: {e}"

    def _human_size(self, num_bytes):
        n = float(num_bytes or 0)
        for unit in ["B", "KB", "MB", "GB", "TB"]:
            if n < 1024:
                return f"{n:.1f}{unit}"
            n /= 1024
        return f"{n:.1f}PB"

    def _open_copy_dialog(self, item):
        """「ファイルをコピー」ボタンの入口。シリーズ（フォルダにまとまった
        ドラマ・アニメ）の場合は、まず話数選択ダイアログを挟む。"""
        if item.get("is_group"):
            self._open_episode_select_dialog(item)
        else:
            self._open_copy_destination_dialog(item, None)

    def _open_episode_select_dialog(self, item):
        """シリーズのうち、どの話をコピーするか選択するダイアログ。
        デフォルトは全話選択済みなので、そのまま次へ進めば「全話コピー」になる。"""
        episodes = item.get("episode_files") or []

        popup = tk.Toplevel(self.root)
        popup.title("コピーする話数を選択")
        popup.configure(bg=WHITE)
        popup.geometry("480x580")
        popup.minsize(400, 380)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text=f"「{item['title']}」のどの話をコピーしますか？", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT, wraplength=430, justify="left").pack(anchor="w", pady=(0,4))
        tk.Label(content, text=f"全{len(episodes)}話（チェックを外すと除外されます。すべてチェックしたままなら全話コピーになります）",
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=430, justify="left").pack(anchor="w", pady=(0,10))

        selected = {ep["rel_path"]: tk.BooleanVar(value=True) for ep in episodes}
        row_labels = {}

        def refresh_row(rp):
            lbl = row_labels[rp]
            checked = selected[rp].get()
            lbl.config(text=("☑  " if checked else "☐  ") + lbl.ep_title)

        btn_row = tk.Frame(content, bg=WHITE)
        btn_row.pack(fill=tk.X, pady=(0,8))
        def select_all():
            for rp, v in selected.items():
                v.set(True)
                refresh_row(rp)
        def deselect_all():
            for rp, v in selected.items():
                v.set(False)
                refresh_row(rp)
        self._btn(btn_row, "すべて選択", cmd=select_all, px=10, py=5, fs=10,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT)
        self._btn(btn_row, "すべて解除", cmd=deselect_all, px=10, py=5, fs=10,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(6,0))

        wrap = tk.Frame(content, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        wrap.pack(fill=tk.BOTH, expand=True, pady=(0,10))
        canvas = tk.Canvas(wrap, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=WHITE)
        wid = canvas.create_window((0,0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e=None: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e=None: canvas.itemconfig(wid, width=e.width))

        for i, ep in enumerate(episodes):
            rp = ep["rel_path"]
            row_bg = ROW_A if i % 2 == 0 else ROW_B
            row = tk.Label(inner, text="☑  " + ep["title"], font=(FONT,11), bg=row_bg, fg=TEXT,
                           anchor="w", padx=10, pady=7, cursor="hand2")
            row.ep_title = ep["title"]
            row.pack(fill=tk.X)
            def toggle(e, rp=rp):
                selected[rp].set(not selected[rp].get())
                refresh_row(rp)
            row.bind("<Button-1>", toggle)
            row_labels[rp] = row

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=RED)
        status_lbl.pack(anchor="w")

        def proceed():
            chosen = [ep for ep in episodes if selected[ep["rel_path"]].get()]
            if not chosen:
                status_lbl.config(text="1話以上選択してください。")
                return
            popup.destroy()
            self._open_copy_destination_dialog(item, chosen)

        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X, pady=(6,0))
        self._btn(footer, "次へ：コピー先を選ぶ", cmd=proceed, px=14, py=7).pack(side=tk.LEFT)
        self._btn(footer, "キャンセル", cmd=popup.destroy, px=14, py=7,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

    def _open_copy_destination_dialog(self, item, episodes):
        """コピー先（登録済み他HDD、または任意のフォルダ）を選ぶダイアログを開く。
        episodesがNoneなら単一ファイルのコピー、リストならシリーズの選択した話数
        だけをまとめてコピーする。"""
        popup = tk.Toplevel(self.root)
        popup.title("コピー先を選択")
        popup.configure(bg=WHITE)
        popup.geometry("420x420")
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="コピー先を選んでください", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w", pady=(0,4))
        if episodes is None:
            subtitle = os.path.basename(item["path"])
        else:
            total = len(item.get("episode_files") or [])
            subtitle = f"{os.path.basename(item['path'])}（{len(episodes)}/{total}話を選択中）"
        tk.Label(content, text=subtitle, font=(FONT,10),
                 bg=WHITE, fg=TEXT2, wraplength=380, justify="left").pack(anchor="w", pady=(0,12))

        required_size = item.get("size") if episodes is None else sum(ep.get("size") or 0 for ep in episodes)

        def start_copy_to(dest_dir):
            popup.destroy()
            if episodes is None:
                self._start_file_copy(item, dest_dir)
            else:
                self._start_group_copy(item, dest_dir, episodes)

        any_hdd = False
        for h in self._hdd_status:
            if not h.get("connected") or h["name"] == item.get("hdd"):
                continue
            any_hdd = True
            free_bytes = None
            try:
                free_bytes = shutil.disk_usage(h["path"]).free
            except Exception:
                pass
            insufficient = (required_size and free_bytes is not None and required_size > free_bytes)
            space_txt = f"　空き: {self._human_size(free_bytes)}" if free_bytes is not None else ""
            if insufficient:
                space_txt += "（容量不足）"
            row = tk.Label(content, text=f"💾  {self._hdd_disp(h['name'])}{space_txt}", font=(FONT,12),
                           bg=WHITE, fg=("#B00020" if insufficient else TEXT), anchor="w", padx=10, pady=8,
                           cursor="hand2")
            row.pack(fill=tk.X, pady=2)
            row.bind("<Button-1>", lambda e, d=h["path"]: start_copy_to(d))
            row.bind("<Enter>", lambda e, w=row: w.config(bg=SEPARATOR))
            row.bind("<Leave>", lambda e, w=row: w.config(bg=WHITE))

        if not any_hdd:
            tk.Label(content, text="（他に接続中のHDDはありません）", font=(FONT,10),
                     bg=WHITE, fg=TEXT3).pack(anchor="w", pady=(0,6))

        tk.Frame(content, bg=SEPARATOR, height=1).pack(fill=tk.X, pady=10)

        def browse_other():
            from tkinter import filedialog
            popup.destroy()
            chosen = filedialog.askdirectory(title="コピー先のフォルダを選択（USB等）")
            if chosen:
                if episodes is None:
                    self._start_file_copy(item, chosen)
                else:
                    self._start_group_copy(item, chosen, episodes)

        browse_row = tk.Label(content, text="📁  他の場所を選ぶ（USB等）...", font=(FONT,12,"bold"),
                              bg=WHITE, fg=ACCENT, anchor="w", padx=10, pady=8, cursor="hand2")
        browse_row.pack(fill=tk.X, pady=2)
        browse_row.bind("<Button-1>", lambda e=None: browse_other())
        browse_row.bind("<Enter>", lambda e=None: browse_row.config(bg=TAG_BG))
        browse_row.bind("<Leave>", lambda e=None: browse_row.config(bg=WHITE))

    def _check_disk_space(self, dest_dir, required_size):
        """コピー先の空き容量が足りているか事前に確認する。
        戻り値: (足りていればTrue, 理由を含むメッセージ)"""
        if not required_size:
            return True, "OK"
        try:
            free = shutil.disk_usage(dest_dir).free
        except Exception:
            return True, "OK"  # 空き容量が取得できない場合はチェックせず進める
        if required_size > free:
            return False, (
                f"コピー先の空き容量が足りません（必要: {self._human_size(required_size)} / "
                f"空き: {self._human_size(free)}）"
            )
        return True, "OK"

    def _friendly_copy_error(self, e):
        """コピー失敗時の例外を、わかりやすい日本語メッセージに変換する。"""
        if isinstance(e, OSError) and getattr(e, "errno", None) == 28:  # ENOSPC
            return "コピー先の空き容量が不足しました（コピー中に容量が足りなくなりました）"
        return str(e)

    def _start_file_copy(self, item, dest_dir):
        """実際にファイルをコピーする（進捗バー付き・バックグラウンド実行）"""
        import threading

        src_path = item["path"]
        filename = os.path.basename(src_path)
        dest_path = os.path.join(dest_dir, filename)

        if not os.path.isdir(dest_dir):
            self._log_error("コピー先が見つかりません（未接続の可能性があります）")
            return
        if not os.path.isfile(src_path):
            self._log_error("元のファイルが見つかりません。")
            return
        if os.path.abspath(dest_path) == os.path.abspath(src_path):
            self._show_toast("コピー元と同じ場所です。")
            return
        if os.path.exists(dest_path):
            from tkinter import messagebox
            if not messagebox.askyesno("上書き確認",
                                       f"「{filename}」は既にコピー先に存在します。上書きしますか？"):
                return

        try:
            total_size = os.path.getsize(src_path)
        except OSError:
            total_size = 0

        # 同じ作品の字幕ファイル（.srt/.ass/.vtt。名前が少し違っても同じ作品と
        # 分かる物）も一緒にコピーする。容量チェックにも含める
        sub_paths = file_scanner.find_subtitles(src_path)
        sub_total = sum(os.path.getsize(sp) for sp in sub_paths if os.path.isfile(sp))

        ok, msg = self._check_disk_space(dest_dir, total_size + sub_total)
        if not ok:
            self._log_error(msg)
            return

        progress = tk.Toplevel(self.root)
        progress.title("コピー中...")
        progress.configure(bg=WHITE)
        progress.geometry("440x160")
        progress.resizable(False, False)
        progress.transient(self.root)
        progress.protocol("WM_DELETE_WINDOW", lambda: None)  # ×で閉じられないようにする

        content = tk.Frame(progress, bg=WHITE, padx=20, pady=18)
        content.pack(fill=tk.BOTH, expand=True)
        tk.Label(content, text=f"コピー中：{filename}", font=(FONT,11,"bold"),
                 bg=WHITE, fg=TEXT, wraplength=400, justify="left").pack(anchor="w")
        tk.Label(content, text=f"コピー先: {dest_dir}", font=(FONT,9),
                 bg=WHITE, fg=TEXT3, wraplength=400, justify="left").pack(anchor="w", pady=(2,10))

        pbar = ttk.Progressbar(content, orient="horizontal", length=400, mode="determinate", maximum=100)
        pbar.pack()
        status_lbl = tk.Label(content, text="0%", font=(FONT,10), bg=WHITE, fg=TEXT2)
        status_lbl.pack(anchor="w", pady=(6,0))

        cancel_flag = {"cancelled": False}
        def do_cancel():
            cancel_flag["cancelled"] = True
        cancel_btn = self._btn(content, "キャンセル", cmd=do_cancel, px=12, py=5, fs=10,
                               bg=BG, fg=TEXT, hov=SEPARATOR)
        cancel_btn.pack(anchor="e", pady=(8,0))

        def update_progress(copied, total):
            pct = min(100, int(copied * 100 / total)) if total else 0
            pbar["value"] = pct
            status_lbl.config(text=f"{pct}%  （{self._human_size(copied)} / {self._human_size(total)}）")

        def finish_ok(sub_count=0, sub_failed=None):
            progress.destroy()
            extra = f"（字幕{sub_count}件も一緒に）" if sub_count else ""
            self._show_toast(f"コピー完了：{filename}{extra}")
            if sub_failed:
                self._log_error("字幕ファイルのコピーに失敗した物があります：\n" + "\n".join(sub_failed))

        def finish_cancelled():
            progress.destroy()
            self._show_toast("コピーをキャンセルしました")

        def finish_error(msg):
            progress.destroy()
            self._log_error(f"コピー失敗：{msg}")

        def do_copy():
            copied = 0
            last_pct = -1
            chunk_size = 4 * 1024 * 1024  # 4MB
            try:
                with open(src_path, "rb") as fsrc, open(dest_path, "wb") as fdst:
                    while True:
                        if cancel_flag["cancelled"]:
                            break
                        chunk = fsrc.read(chunk_size)
                        if not chunk:
                            break
                        fdst.write(chunk)
                        copied += len(chunk)
                        pct = int(copied * 100 / total_size) if total_size else 0
                        if pct != last_pct:
                            last_pct = pct
                            self._call_in_ui(update_progress, copied, total_size)

                if cancel_flag["cancelled"]:
                    try:
                        os.remove(dest_path)
                    except Exception:
                        pass
                    self._call_in_ui(finish_cancelled)
                else:
                    try:
                        shutil.copystat(src_path, dest_path)
                    except Exception:
                        pass
                    sub_count, sub_failed = self._copy_subtitle_files(sub_paths, dest_dir)
                    self._call_in_ui(finish_ok, sub_count, sub_failed)
            except Exception as e:
                try:
                    if os.path.exists(dest_path):
                        os.remove(dest_path)
                except Exception:
                    pass
                self._call_in_ui(finish_error, self._friendly_copy_error(e))

        threading.Thread(target=do_copy, daemon=True).start()

    def _copy_subtitle_files(self, sub_paths, dest_dir):
        """字幕ファイルをコピー先へコピーする。戻り値: (コピーできた数, 失敗の説明リスト)。
        字幕のコピーに失敗しても、動画のコピー自体は成功扱いにする。"""
        ok_count, failed = 0, []
        for sp in sub_paths:
            try:
                shutil.copyfile(sp, os.path.join(dest_dir, os.path.basename(sp)))
                try:
                    shutil.copystat(sp, os.path.join(dest_dir, os.path.basename(sp)))
                except Exception:
                    pass
                ok_count += 1
            except Exception as e:
                failed.append(f"{os.path.basename(sp)}：{self._friendly_copy_error(e)}")
        return ok_count, failed

    def _start_group_copy(self, item, dest_dir, episodes):
        """シリーズ（フォルダにまとまったドラマ・アニメ）のうち、選択された話数だけを
        まとめて別のHDD/フォルダへコピーする（コピー先にも同名フォルダを作る）"""
        import threading

        if not os.path.isdir(dest_dir):
            self._log_error("コピー先が見つかりません（未接続の可能性があります）")
            return

        folder_name = os.path.basename(item["path"])
        dest_series_dir = os.path.join(dest_dir, folder_name)

        if os.path.abspath(dest_series_dir) == os.path.abspath(item["path"]):
            self._show_toast("コピー元と同じ場所です。")
            return

        # 既に存在するファイルがあれば、1件ずつではなくまとめて一度だけ確認する
        existing = [ep for ep in episodes
                    if os.path.exists(os.path.join(dest_series_dir, ep["filename"]))]
        if existing:
            from tkinter import messagebox
            if not messagebox.askyesno(
                "上書き確認",
                f"コピー先に既に{len(existing)}件のファイルが存在します。上書きしますか？"):
                return

        try:
            os.makedirs(dest_series_dir, exist_ok=True)
        except Exception as e:
            self._log_error(f"フォルダの作成に失敗しました：{e}")
            return

        total_size = sum(ep.get("size") or 0 for ep in episodes)
        # 各話に付いている字幕ファイルも一緒にコピーする（容量チェックにも含める）
        ep_subs = {}
        for ep in episodes:
            ep_subs[ep["path"]] = file_scanner.find_subtitles(ep["path"])
        sub_total = sum(os.path.getsize(sp) for lst in ep_subs.values() for sp in lst if os.path.isfile(sp))

        ok, msg = self._check_disk_space(dest_series_dir, total_size + sub_total)
        if not ok:
            self._log_error(msg)
            return

        progress = tk.Toplevel(self.root)
        progress.title("コピー中...")
        progress.configure(bg=WHITE)
        progress.geometry("460x180")
        progress.resizable(False, False)
        progress.transient(self.root)
        progress.protocol("WM_DELETE_WINDOW", lambda: None)  # ×で閉じられないようにする

        content = tk.Frame(progress, bg=WHITE, padx=20, pady=18)
        content.pack(fill=tk.BOTH, expand=True)
        tk.Label(content, text=f"コピー中：{folder_name}（全{len(episodes)}話）", font=(FONT,11,"bold"),
                 bg=WHITE, fg=TEXT, wraplength=420, justify="left").pack(anchor="w")
        file_lbl = tk.Label(content, text="", font=(FONT,9), bg=WHITE, fg=TEXT3,
                            wraplength=420, justify="left")
        file_lbl.pack(anchor="w", pady=(2,10))

        pbar = ttk.Progressbar(content, orient="horizontal", length=420, mode="determinate", maximum=100)
        pbar.pack()
        status_lbl = tk.Label(content, text="0%", font=(FONT,10), bg=WHITE, fg=TEXT2)
        status_lbl.pack(anchor="w", pady=(6,0))

        cancel_flag = {"cancelled": False}
        def do_cancel():
            cancel_flag["cancelled"] = True
        cancel_btn = self._btn(content, "キャンセル", cmd=do_cancel, px=12, py=5, fs=10,
                               bg=BG, fg=TEXT, hov=SEPARATOR)
        cancel_btn.pack(anchor="e", pady=(8,0))

        def update_progress(copied, total, current_name, done_count):
            pct = min(100, int(copied * 100 / total)) if total else 0
            pbar["value"] = pct
            file_lbl.config(text=f"{done_count}/{len(episodes)}話：{current_name}")
            status_lbl.config(text=f"{pct}%  （{self._human_size(copied)} / {self._human_size(total)}）")

        def finish_ok(count, sub_count=0, sub_failed=None):
            progress.destroy()
            extra = f"（字幕{sub_count}件も一緒に）" if sub_count else ""
            self._show_toast(f"コピー完了：全{count}話{extra}")
            if sub_failed:
                self._log_error("字幕ファイルのコピーに失敗した物があります：\n" + "\n".join(sub_failed))

        def finish_cancelled(count):
            progress.destroy()
            self._show_toast(f"コピーをキャンセルしました（{count}話コピー済み）")

        def finish_error(msg):
            progress.destroy()
            self._log_error(f"コピー失敗：{msg}")

        def do_copy():
            copied_total = 0
            done_count = 0
            sub_count = 0
            sub_failed = []
            chunk_size = 4 * 1024 * 1024  # 4MB
            try:
                for ep in episodes:
                    if cancel_flag["cancelled"]:
                        break
                    src_path = ep["path"]
                    dest_path = os.path.join(dest_series_dir, ep["filename"])
                    if not os.path.isfile(src_path):
                        continue  # 元ファイルが見つからない場合はスキップして続行する

                    with open(src_path, "rb") as fsrc, open(dest_path, "wb") as fdst:
                        while True:
                            if cancel_flag["cancelled"]:
                                break
                            chunk = fsrc.read(chunk_size)
                            if not chunk:
                                break
                            fdst.write(chunk)
                            copied_total += len(chunk)
                            self._call_in_ui(update_progress, copied_total, total_size, ep["title"], done_count+1)

                    if cancel_flag["cancelled"]:
                        try:
                            os.remove(dest_path)
                        except Exception:
                            pass
                        break

                    try:
                        shutil.copystat(src_path, dest_path)
                    except Exception:
                        pass
                    done_count += 1
                    c, f = self._copy_subtitle_files(ep_subs.get(src_path) or [], dest_series_dir)
                    sub_count += c
                    sub_failed += f

                if cancel_flag["cancelled"]:
                    self._call_in_ui(finish_cancelled, done_count)
                else:
                    self._call_in_ui(finish_ok, done_count, sub_count, sub_failed)
            except Exception as e:
                self._call_in_ui(finish_error, self._friendly_copy_error(e))

        threading.Thread(target=do_copy, daemon=True).start()

    def _copy_log_now(self):
        """フッターの「ログをコピー」ボタン用：今の状態を改めてコピーする。"""
        self._copy_to_clipboard(self._generate_activity_log())
        if hasattr(self, "_log_btn"):
            orig = self._log_btn.cget("text")
            self._log_btn.config(text="コピーしました ✓")
            self.root.after(1500, lambda: self._log_btn.config(text=orig))

    # ── ウィンドウ ────────────────────────────────────────
    def _setup_window(self):
        self.root.title("CineBox")
        self.root.configure(bg=BG)
        self.root.geometry("1100x730")
        self.root.minsize(900, 620)
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"+{(sw-1100)//2}+{(sh-730)//2}")
        try:
            self.root.createcommand("tk::mac::Quit", self.root.destroy)
        except Exception:
            pass

    # ── tk.Button を使わないボタン作成 ───────────────────
    def _btn(self, parent, text, cmd=None,
             bg=ACCENT, fg=WHITE, hov=None, px=12, py=6, fs=11, fw="normal"):
        orig, h = bg, hov or ACCENT_H
        b = tk.Label(parent, text=text, bg=orig, fg=fg,
                     font=(FONT, fs, fw), padx=px, pady=py, cursor="hand2")
        b.bind("<Enter>",    lambda e=None: b.config(bg=h))
        b.bind("<Leave>",    lambda e=None: b.config(bg=orig))
        b.bind("<Button-1>", lambda e=None: cmd() if cmd else None)
        return b

    # ── UI 全体 ───────────────────────────────────────────
    # 重要：ここでの並び順がそのまま「作られる順番」。
    # _build_tabs() の時点では、まだリスト(_inner)は存在しないので、
    # タブ構築の中でデータ描画（_populate）を呼び出してはいけない。
    # 全パーツを組み終えてから最後に1回だけ self._switch(self._tab)
    # を呼び、そこで初めて描画する。
    def _build_ui(self):
        self._build_header()
        tk.Frame(self.root, bg=SEPARATOR, height=1).pack(fill=tk.X)
        self._build_tabs()
        tk.Frame(self.root, bg=SEPARATOR, height=1).pack(fill=tk.X)
        self._build_search()
        # フッター・エラー枠は先に「下側」へ確保する。こうすると、画面が低い時に
        # 削られるのは作品一覧の方で、フッターやエラー枠が見切れない。
        self._build_footer()
        tk.Frame(self.root, bg=SEPARATOR, height=1).pack(fill=tk.X, side=tk.BOTTOM)
        self._build_error_panel()
        self._build_content()
        # 全パーツ（_inner 含む）が揃った後で初回表示を行う
        self._switch(self._tab)

    # ── ヘッダー ──────────────────────────────────────────
    def _build_header(self):
        bar = tk.Frame(self.root, bg=WHITE, height=52)
        bar.pack(fill=tk.X)
        bar.pack_propagate(False)
        inner = tk.Frame(bar, bg=WHITE)
        inner.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)

        lf = tk.Frame(inner, bg=WHITE)
        lf.pack(side=tk.LEFT)
        tk.Label(lf, text="🎬", font=(FONT, 20), bg=WHITE).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(lf, text="CineBox", font=(FONT, 17, "bold"), bg=WHITE, fg=TEXT).pack(side=tk.LEFT)
        tk.Label(lf, text=f"by {APP_AUTHOR}", font=(FONT, 10), bg=WHITE, fg=TEXT2).pack(side=tk.LEFT, padx=(8,0), pady=(5,0))
        tk.Label(lf, text=f"v{APP_VERSION}", font=(FONT, 11, "bold"), bg=WHITE, fg=ACCENT).pack(side=tk.LEFT, padx=(8,0), pady=(4,0))
        tk.Label(lf, text=f"({APP_BUILD_TAG})", font=(FONT, 8), bg=WHITE, fg=TEXT3).pack(side=tk.LEFT, padx=(6,0), pady=(6,0))

        rf = tk.Frame(inner, bg=WHITE)
        rf.pack(side=tk.RIGHT)
        tk.Label(rf, text="HDD：", font=(FONT, 11), bg=WHITE, fg=TEXT2).pack(side=tk.LEFT, padx=(0,4))
        if not self._hdd_status:
            tk.Label(rf, text="未登録（「HDD名前登録」を実行してください）",
                     font=(FONT, 10), bg=WHITE, fg=TEXT3).pack(side=tk.LEFT)
        for hdd in self._hdd_status:
            name = hdd["name"]
            on = hdd["connected"]
            f = tk.Frame(rf, bg=WHITE)
            f.pack(side=tk.LEFT, padx=4)
            tk.Label(f, text="●" if on else "○", font=(FONT, 9),
                     bg=WHITE, fg=GREEN if on else TEXT3).pack(side=tk.LEFT)
            tk.Label(f, text=self._hdd_disp(name), font=(FONT, 10),
                     bg=WHITE, fg=TEXT if on else TEXT3).pack(side=tk.LEFT, padx=(2,0))
            scan_lbl = tk.Label(f, text="🔍検索", font=(FONT, 9, "bold"),
                                bg=BG if on else WHITE, fg=ACCENT if on else TEXT3,
                                padx=6, pady=2, cursor="hand2" if on else "arrow")
            scan_lbl.pack(side=tk.LEFT, padx=(4,0))
            scan_lbl.bind("<Button-1>", lambda e=None, n=name: self._start_hdd_scan(n))

        add_hdd_btn = tk.Label(rf, text="＋ HDDを登録", font=(FONT,10,"bold"), bg=BG, fg=ACCENT,
                               padx=8, pady=4, cursor="hand2")
        add_hdd_btn.pack(side=tk.LEFT, padx=(10,0))
        add_hdd_btn.bind("<Button-1>", lambda e=None: self._open_add_hdd_dialog())
        add_hdd_btn.bind("<Enter>", lambda e=None: add_hdd_btn.config(bg=SEPARATOR))
        add_hdd_btn.bind("<Leave>", lambda e=None: add_hdd_btn.config(bg=BG))

        set_btn = tk.Label(rf, text="⚙ 設定", font=(FONT,10,"bold"), bg=BG, fg=TEXT2,
                           padx=8, pady=4, cursor="hand2")
        set_btn.pack(side=tk.LEFT, padx=(6,0))
        set_btn.bind("<Button-1>", lambda e=None: self._open_settings_dialog())
        set_btn.bind("<Enter>", lambda e=None: set_btn.config(bg=SEPARATOR))
        set_btn.bind("<Leave>", lambda e=None: set_btn.config(bg=BG))

    # ── タブ ──────────────────────────────────────────────
    def _build_tabs(self):
        bar = tk.Frame(self.root, bg=WHITE)
        bar.pack(fill=tk.X)
        self._tabs = {}
        for tid, label in TAB_LABELS.items():
            wrap = tk.Frame(bar, bg=WHITE)
            wrap.pack(side=tk.LEFT)
            lbl = tk.Label(wrap, text=label, font=(FONT, 12),
                           bg=WHITE, fg=TEXT2, padx=12, pady=10, cursor="hand2")
            lbl.pack()
            line = tk.Frame(wrap, height=3, bg=WHITE)
            line.pack(fill=tk.X)
            active = tid == self._tab
            lbl.config(fg=ACCENT if active else TEXT2,
                       font=(FONT, 12, "bold" if active else "normal"))
            line.config(bg=ACCENT if active else WHITE)
            self._tabs[tid] = (lbl, line)
            lbl.bind("<Button-1>", lambda e, t=tid: self._switch(t))
        # ここでは _switch() を呼ばない（_build_ui の最後で1回だけ呼ぶ）

    def _switch(self, tab):
        self._tab = tab
        self._sel_frame = None
        self._sel_orig  = None
        for tid, (lbl, line) in self._tabs.items():
            active = tid == tab
            lbl.config(fg=ACCENT if active else TEXT2,
                       font=(FONT, 12, "bold" if active else "normal"))
            line.config(bg=ACCENT if active else WHITE)
        # 安全弁：万一まだ _inner が無ければ何もせず抜ける
        if hasattr(self, "_inner"):
            self._populate()

    # ── 検索・フィルターエリア ────────────────────────────
    def _genre_filter_options(self):
        """ジャンル絞り込みドロップダウンの選択肢を、TMDbが実際に返す
        日本語ジャンル名（映画＋TVシリーズ、重複除去）から作る。
        こうすることで、「アニメ」等の独自の呼び方ではなく、実際にitem["genre"]に
        入っている値（例："アニメーション"）と表記が一致するようにする。
        TMDb APIキー未設定・取得失敗時は、代表的なジャンル名の固定リストへ
        フォールバックする。"""
        names = set()
        if tmdb_client.has_api_key():
            try:
                names |= set(tmdb_client.get_genre_map("movie").values())
                names |= set(tmdb_client.get_genre_map("tv").values())
            except Exception:
                pass
        if not names:
            names = {
                "アクション", "アドベンチャー", "アニメーション", "コメディ", "犯罪",
                "ドキュメンタリー", "ドラマ", "ファミリー", "ファンタジー", "歴史", "ホラー",
                "音楽", "ミステリー", "ロマンス", "SF", "TVムービー", "スリラー", "戦争", "西部劇",
            }
        return ["すべて"] + sorted(names)

    def _build_search(self):
        area = tk.Frame(self.root, bg=BG)
        area.pack(fill=tk.X, padx=20, pady=10)

        # 行1：検索ボックス
        r1 = tk.Frame(area, bg=BG)
        r1.pack(fill=tk.X, pady=(0, 8))
        box = tk.Frame(r1, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(box, text="🔍", bg=WHITE, font=(FONT, 13), padx=8).pack(side=tk.LEFT)
        ent = tk.Entry(box, bg=WHITE, fg=TEXT, bd=0, font=(FONT, 13), insertbackground=TEXT)
        ent.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=8, padx=(0,8))
        self._search_entry = ent
        self._search_placeholder = "タイトル・出演者・品番を検索..."
        ent.insert(0, self._search_placeholder); ent.config(fg=TEXT3)
        def fi(e):
            if ent.get() == self._search_placeholder: ent.delete(0, tk.END); ent.config(fg=TEXT)
        def fo(e):
            if not ent.get(): ent.insert(0, self._search_placeholder); ent.config(fg=TEXT3)
        ent.bind("<FocusIn>", fi); ent.bind("<FocusOut>", fo)
        ent.bind("<Return>", lambda e=None: self._do_search())
        self._btn(r1, "検索", cmd=self._do_search, px=18, py=7).pack(side=tk.LEFT, padx=(8,0))

        # 行2：フィルター + 並び替え
        r2 = tk.Frame(area, bg=BG)
        r2.pack(fill=tk.X)
        tk.Label(r2, text="絞り込み：", font=(FONT, 11), bg=BG, fg=TEXT2).pack(side=tk.LEFT)
        self._filter_vars = {}
        for fid, flabel, vals, w in [
            ("genre",   "ジャンル", self._genre_filter_options(), 12),
            ("country", "国",      ["すべて","日本","アメリカ","韓国","フランス","イギリス","中国"], 9),
            ("hdd",     "HDD",     ["すべて"]+[self._hdd_disp(n) for n in self._hdd_all_names], 11),
            ("rating",  "評価",    ["すべて","★9.0以上","★8.0以上","★7.0以上","★6.0以上"], 11),
        ]:
            tk.Label(r2, text=flabel, font=(FONT,9), bg=BG, fg=TEXT3).pack(side=tk.LEFT, padx=(6,1))
            v = tk.StringVar(value="すべて")
            cb = ttk.Combobox(r2, textvariable=v, values=vals, width=w,
                               state="readonly", font=(FONT,11))
            cb.pack(side=tk.LEFT, padx=(0,2))
            cb.bind("<<ComboboxSelected>>", lambda e=None: self._populate())
            self._filter_vars[fid] = v

        # 観たいのみ
        self._watch_only = tk.BooleanVar(value=False)
        wb = tk.Label(r2, text="☑  観たいのみ", font=(FONT,11),
                      bg=BG, fg=TEXT2, padx=10, pady=3,
                      cursor="hand2", relief="solid", bd=1)
        wb.pack(side=tk.LEFT, padx=(8,4))
        def toggle_watch():
            v2 = not self._watch_only.get()
            self._watch_only.set(v2)
            wb.config(bg=ACCENT if v2 else BG, fg=WHITE if v2 else TEXT2,
                      relief="flat" if v2 else "solid")
            self._populate()
        wb.bind("<Button-1>", lambda e=None: toggle_watch())

        # 未照合のみ（TMDbで一致しなかった/成人作品なら品番が取れなかったもの）
        self._unmatched_only = tk.BooleanVar(value=False)
        ub = tk.Label(r2, text="❓  未照合のみ", font=(FONT,11),
                      bg=BG, fg=TEXT2, padx=10, pady=3,
                      cursor="hand2", relief="solid", bd=1)
        ub.pack(side=tk.LEFT, padx=4)
        def toggle_unmatched():
            v2 = not self._unmatched_only.get()
            self._unmatched_only.set(v2)
            ub.config(bg=ACCENT if v2 else BG, fg=WHITE if v2 else TEXT2,
                      relief="flat" if v2 else "solid")
            self._populate()
        ub.bind("<Button-1>", lambda e=None: toggle_unmatched())

        # 行3：観てない／お気に入り／3D／字幕 の絞り込み ＋ 新着・重複容量の表示
        r3 = tk.Frame(area, bg=BG)
        r3.pack(fill=tk.X, pady=(8,0))
        tk.Label(r3, text="印で絞り込み：", font=(FONT,11), bg=BG, fg=TEXT2).pack(side=tk.LEFT)
        self._flag_filters = {}
        for fid, flabel in [("unwatched", "⬜ 観てない物だけ"), ("favorite", "★ お気に入りだけ"),
                            ("is_3d", "🕶 3Dのみ"), ("has_sub", "💬 字幕ありのみ")]:
            var = tk.BooleanVar(value=False)
            lb = tk.Label(r3, text=flabel, font=(FONT,11), bg=BG, fg=TEXT2, padx=10, pady=3,
                          cursor="hand2", relief="solid", bd=1)
            lb.pack(side=tk.LEFT, padx=(6,0))
            def toggle_flag(var=var, lb=lb):
                v2 = not var.get()
                var.set(v2)
                lb.config(bg=ACCENT if v2 else BG, fg=WHITE if v2 else TEXT2,
                          relief="flat" if v2 else "solid")
                self._populate()
            lb.bind("<Button-1>", lambda e, f=toggle_flag: f())
            self._flag_filters[fid] = var
        self._dup_btn = tk.Label(r3, text="💾 重複 計算中", font=(FONT,11), bg=BG, fg=TEXT2,
                                 padx=10, pady=3, cursor="hand2", relief="solid", bd=1)
        self._dup_btn.pack(side=tk.RIGHT, padx=(6,0))
        self._dup_btn.bind("<Button-1>", lambda e=None: self._open_dup_capacity_dialog())
        self._new_btn = tk.Label(r3, text="🆕 新着", font=(FONT,11), bg=BG, fg=TEXT2,
                                 padx=10, pady=3, cursor="hand2", relief="solid", bd=1)
        self._new_btn.pack(side=tk.RIGHT, padx=(6,0))
        self._new_btn.bind("<Button-1>", lambda e=None: self._open_new_works_dialog())

        # 並び替え
        tk.Label(r2, text="並び替え：", font=(FONT,11), bg=BG, fg=TEXT2).pack(side=tk.RIGHT, padx=(8,0))
        self._sort_btns = {}
        for sid, slabel in [("year","年代順"),("alpha","あいうえお"),("rating","評価順")]:
            sb = tk.Label(r2, text=slabel, font=(FONT,11),
                          bg=BG, fg=TEXT2, padx=8, pady=3, cursor="hand2")
            sb.pack(side=tk.RIGHT, padx=2)
            self._sort_btns[sid] = sb
            sb.bind("<Button-1>", lambda e, s=sid: self._set_sort(s))
        self._set_sort("rating")

    def _set_sort(self, sid):
        self._sort_mode = sid
        for k, b in self._sort_btns.items():
            b.config(bg=ACCENT if k==sid else BG, fg=WHITE if k==sid else TEXT2)
        # 初回のUI構築時（_inner がまだ無い段階）はここでは再描画しない。
        # 最終的に _build_ui() の最後で _switch() → _populate() が呼ばれ、
        # そこで初期の並び順（評価順）が反映される。
        if hasattr(self, "_inner"):
            self._populate()

    # ── メインコンテンツ（リスト）──────────────────────────
    def _build_content(self):
        cf = tk.Frame(self.root, bg=BG)
        cf.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0,10))

        lf = tk.Frame(cf, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        lf.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._build_list(lf)

    # ── リスト ────────────────────────────────────────────
    def _build_list(self, parent):
        hdr = tk.Frame(parent, bg=BG)
        hdr.pack(fill=tk.X)
        tk.Label(hdr, text="  作品一覧（ダブルクリックで詳細）", font=(FONT,10,"bold"),
                 bg=BG, fg=TEXT2, anchor="w", pady=5).pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Frame(parent, bg=SEPARATOR, height=1).pack(fill=tk.X)

        wrap = tk.Frame(parent, bg=WHITE)
        wrap.pack(fill=tk.BOTH, expand=True)
        self._canvas = tk.Canvas(wrap, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._inner = tk.Frame(self._canvas, bg=WHITE)
        wid = self._canvas.create_window((0,0), window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", lambda e=None: self._canvas.configure(
            scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>", lambda e=None: self._canvas.itemconfig(wid, width=e.width))

        def on_scroll(e):
            d = -1 if (e.num==4 or getattr(e,"delta",0)>0) else 1
            self._canvas.yview_scroll(d, "units")
        for w in (self._canvas, self._inner):
            w.bind("<MouseWheel>", on_scroll)
            w.bind("<Button-4>",   on_scroll)
            w.bind("<Button-5>",   on_scroll)
        # 注意：ここでは populate() を呼ばない。
        # _build_ui() の最後で self._switch() が一度だけ呼ぶことで初期描画する
        # （二重に呼ぶと無駄な再描画になるため統一した）。

    def _do_search(self):
        val = self._search_entry.get()
        if val == self._search_placeholder:
            val = ""
        self._search_query = val.strip()
        self._populate()

    # ══════════════════════════════════════════════════════
    #  v0.2 追加機能：印（観た／お気に入り）・3D/字幕バッジ・再生・
    #  新着一覧・重複容量
    # ══════════════════════════════════════════════════════
    def _add_feature_badges(self, parent, item, small=True):
        """「3D」「字幕あり」の印（スキャン時に自動判定した結果を表示する）"""
        specs = []
        if item.get("is_3d"):
            specs.append(("3D", "#EDE7FF", "#5B2BD0"))
        if item.get("has_sub"):
            specs.append(("字幕あり", "#E3F7EA", "#12784A"))
        for text, bg, fg in specs:
            lb = tk.Label(parent, text=text, font=(FONT, 9 if small else 10, "bold"),
                          bg=bg, fg=fg, padx=5, pady=1)
            lb.pack(side=tk.LEFT, padx=(6, 0))
            lb._keep_bg = True

    def _add_mark_toggles(self, parent, item, bg, fs=11, pad_first=14, on_change=None):
        """「観た／観てない」と「お気に入り」の切り替え表示。押すたびに切り替わり、
        すぐ保存される（再スキャンしても、保存データから復元される）。"""
        wt = tk.Label(parent, font=(FONT, fs), bg=bg, cursor="hand2")
        fv = tk.Label(parent, font=(FONT, fs), bg=bg, cursor="hand2")

        def paint():
            watched = bool(item.get("watched"))
            fav = bool(item.get("favorite"))
            wt.config(text="✅ 観た" if watched else "⬜ 観てない", fg=GREEN if watched else TEXT3)
            fv.config(text="★ お気に入り" if fav else "☆ お気に入り", fg=STAR if fav else TEXT3)

        def toggle_watched(e=None):
            item["watched"] = not item.get("watched")
            if item["watched"]:
                item["watch"] = False   # 観た作品は「観たい」ではなくなる（印を二重にしない）
            self._persist_item(item)
            self._build_recommendations()   # 観た作品はおすすめから外す
            paint()
            if on_change:
                on_change()

        def toggle_fav(e=None):
            item["favorite"] = not item.get("favorite")
            self._persist_item(item)
            paint()
            if on_change:
                on_change()

        wt.bind("<Button-1>", toggle_watched)
        fv.bind("<Button-1>", toggle_fav)
        paint()
        wt.pack(side=tk.LEFT, padx=(pad_first, 0))
        fv.pack(side=tk.LEFT, padx=(10, 0))
        return wt, fv

    def _populate_keep_scroll(self):
        """一覧の作り直しを予約する。クリックを処理している最中に、そのクリックされた
        部品ごと一覧を壊さないよう、少し待ってから作り直す。"""
        if getattr(self, "_repop_job", None) is not None:
            return   # 既に予約済み（連打しても1回にまとめる）
        def run():
            self._repop_job = None
            self._populate_keep_scroll_now()
        self._repop_job = self.root.after(40, run)

    def _populate_keep_scroll_now(self):
        """一覧を作り直す時に、スクロール位置を先頭へ戻さない（詳細での切り替え用）"""
        try:
            pos = self._canvas.yview()[0]
        except Exception:
            pos = 0
        self._populate()
        try:
            self.root.update_idletasks()
            self._canvas.yview_moveto(pos)
        except Exception:
            pass

    # ── 再生・Finder表示 ───────────────────────────────────
    def _play_item(self, item, ep=None):
        """作品を、設定で選んだプレイヤーで開く。シリーズは話数を選んでから再生する。"""
        if item.get("is_group") and ep is None:
            eps = item.get("episode_files") or []
            if not eps:
                self._log_error(f"再生できるファイルが見つかりません：{item.get('title')}")
                return
            if len(eps) == 1:
                ep = eps[0]
            else:
                self._open_episode_picker(item)
                return
        self._launch_player(ep["path"] if ep else item["path"])

    def _launch_player(self, path):
        import subprocess
        if not os.path.exists(path):
            self._log_error("再生できません：ファイルが見つかりません。"
                            "HDDが接続されていない可能性があります。\n" + str(path))
            return
        player = app_settings.get_player()
        cmd = ["open", "-a", player, path] if player else ["open", path]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                self._log_error(f"プレイヤーで開けませんでした（{player or '標準アプリ'}）\n"
                                f"{(r.stderr or r.stdout).strip()}\n{path}")
        except Exception as e:
            self._log_error(f"プレイヤーで開けませんでした：{e}\n{path}")

    def _reveal_in_finder(self, item, path=None):
        """Finderでその場所を表示する（ファイルが選択された状態で開く）"""
        import subprocess
        target = path or item.get("path")
        if not target or not os.path.exists(target):
            self._log_error("Finderで表示できません：場所が見つかりません。"
                            "HDDが接続されていない可能性があります。\n" + str(target))
            return
        try:
            r = subprocess.run(["open", "-R", target], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                self._log_error(f"Finderで表示できませんでした\n{(r.stderr or r.stdout).strip()}\n{target}")
        except Exception as e:
            self._log_error(f"Finderで表示できませんでした：{e}\n{target}")

    def _make_scroll_area(self, popup, parent):
        """ダイアログ内のスクロールできる一覧領域を作り、中身を入れるFrameを返す"""
        wrap = tk.Frame(parent, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        canvas = tk.Canvas(wrap, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=WHITE)
        wid = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e=None: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e=None: canvas.itemconfig(wid, width=e.width))

        def on_scroll(e):
            d = -1 if (e.num == 4 or getattr(e, "delta", 0) > 0) else 1
            canvas.yview_scroll(d, "units")
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            popup.bind(ev, on_scroll)
        return inner

    def _open_episode_picker(self, item):
        """シリーズの再生：話数を選んでから再生する"""
        popup = tk.Toplevel(self.root)
        popup.title("再生する話数を選択")
        popup.configure(bg=WHITE)
        popup.geometry("520x560")
        popup.minsize(420, 360)
        popup.transient(self.root)

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
        tk.Label(content, text="▶  再生する話数を選択", font=(FONT, 14, "bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        pl = app_settings.get_player() or "標準アプリ"
        tk.Label(content, text=f"{item['title']}　（プレイヤー：{pl}）", font=(FONT, 10), bg=WHITE,
                 fg=TEXT2, wraplength=470, justify="left").pack(anchor="w", pady=(2, 10))
        inner = self._make_scroll_area(popup, content)
        eps = item.get("episode_files") or []
        for i, ep in enumerate(eps):
            row_bg = ROW_A if i % 2 == 0 else ROW_B
            row = tk.Frame(inner, bg=row_bg, cursor="hand2")
            row.pack(fill=tk.X)
            lbls = [tk.Label(row, text="▶  " + ep["title"], font=(FONT, 11), bg=row_bg, fg=TEXT,
                             anchor="w", padx=10, pady=6, wraplength=440, justify="left")]
            lbls[0].pack(fill=tk.X)
            sub = ep.get("tmdb_episode_title")
            if sub and sub != ep["title"]:
                l2 = tk.Label(row, text=sub, font=(FONT, 9), bg=row_bg, fg=ACCENT, anchor="w",
                              padx=28, pady=0)
                l2.pack(fill=tk.X, pady=(0, 6))
                lbls.append(l2)
            def go(e=None, ep=ep):
                popup.destroy()
                self._play_item(item, ep)
            for w in [row] + lbls:
                w.bind("<Button-1>", go)

        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X)
        self._btn(footer, "📁 フォルダをFinderで表示", px=12, py=7, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=lambda: self._reveal_in_finder(item)).pack(side=tk.LEFT)
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    def _open_player_settings_dialog(self):
        """再生に使うプレイヤーを選ぶ（選んだ物は保存され、次回以降も使われる）"""
        popup = tk.Toplevel(self.root)
        popup.title("再生プレイヤーの設定")
        popup.configure(bg=WHITE)
        popup.geometry("440x560")
        popup.minsize(380, 380)
        popup.transient(self.root)

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
        tk.Label(content, text="🎞  再生プレイヤーの設定", font=(FONT, 14, "bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(content, text="「▶ 再生」で動画を開くアプリを選びます。選んだ物は覚えておきます。",
                 font=(FONT, 10), bg=WHITE, fg=TEXT2, wraplength=390, justify="left"
                 ).pack(anchor="w", pady=(2, 10))

        apps = app_settings.list_installed_apps()
        entries = ["（標準：macOSの既定のアプリ）"] + apps
        lb_frame = tk.Frame(content, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        lb_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        sb = tk.Scrollbar(lb_frame, orient="vertical")
        lb = tk.Listbox(lb_frame, bg=WHITE, fg=TEXT, selectbackground=ACCENT, selectforeground=WHITE,
                        font=(FONT, 12), bd=0, highlightthickness=0, activestyle="none",
                        exportselection=False, yscrollcommand=sb.set)
        sb.config(command=lb.yview)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        for e in entries:
            lb.insert(tk.END, e)
        current = app_settings.get_player()
        sel_idx = entries.index(current) if current in entries else 0
        lb.selection_set(sel_idx)
        lb.see(sel_idx)

        def do_save():
            sel = lb.curselection()
            idx = sel[0] if sel else 0
            name = "" if idx == 0 else entries[idx]
            try:
                app_settings.set_player(name)
            except Exception as e:
                self._log_error(f"プレイヤー設定を保存できませんでした：{e}")
                return
            self._player_btn.config(text="🎞 プレイヤー：" + (name or "標準"))
            popup.destroy()
            self._show_toast("プレイヤーを「" + (name or "標準") + "」にしました")

        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X)
        self._btn(footer, "保存", px=14, py=7, cmd=do_save).pack(side=tk.LEFT)
        self._btn(footer, "キャンセル", px=14, py=7, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=popup.destroy).pack(side=tk.LEFT, padx=(8, 0))

    # ── 前回のスキャンから増えた作品 ───────────────────────
    _BASE_LABELS = {"movie": "映画", "drama": "ドラマ", "anime": "アニメ",
                    "music": "音楽ライブ", "adult": "成人作品", "other": "その他"}

    def _update_new_works(self):
        """HDD変化検知で「追加」とされたファイルから、増えた作品の一覧を作る。
        増えた時だけ保存し直し、増えていない起動では前回の一覧をそのまま残す。"""
        added_by_hdd = {h: set(c.get("added") or [])
                        for h, c in (self._hdd_changes or {}).items() if c.get("added")}
        works = []
        if added_by_hdd:
            for base, items in self._data.items():
                for it in items:
                    added = added_by_hdd.get(it.get("hdd"))
                    if not added:
                        continue
                    if it.get("rel_path") not in added:
                        continue
                    # （変化検知は「作品単位」。シリーズはフォルダ1つが1作品として数えられる）
                    w = {"title": it["title"], "hdd": it["hdd"], "rel_path": it["rel_path"],
                         "category": self._BASE_LABELS.get(base, base)}
                    if it.get("is_group"):
                        w["total_episodes"] = len(it.get("episode_files") or [])
                    works.append(w)
            if works:
                hdd_snapshot.save_new_works(works)
        self._new_works = hdd_snapshot.load_new_works()

    def _open_new_works_dialog(self):
        data = self._new_works or {}
        works = data.get("works") or []
        popup = tk.Toplevel(self.root)
        popup.title("前回から増えた作品")
        popup.configure(bg=WHITE)
        popup.geometry("600x560")
        popup.minsize(440, 360)
        popup.transient(self.root)
        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
        tk.Label(content, text="🆕  前回のスキャンから増えた作品", font=(FONT, 14, "bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        if works:
            when = (data.get("scanned_at") or "").replace("T", " ")
            note = f"{len(works)}件（{when} のスキャンで見つかりました）"
        else:
            note = ("増えた作品はまだありません。前回より後にHDDへ追加された動画が、"
                    "次のスキャン（起動・再スキャン）で見つかるとここに並びます。")
        tk.Label(content, text=note, font=(FONT, 10), bg=WHITE, fg=TEXT2,
                 wraplength=540, justify="left").pack(anchor="w", pady=(2, 10))
        inner = self._make_scroll_area(popup, content)
        for i, w in enumerate(works):
            row_bg = ROW_A if i % 2 == 0 else ROW_B
            row = tk.Frame(inner, bg=row_bg, padx=10, pady=7)
            row.pack(fill=tk.X)
            extra = f"  📺 {w['total_episodes']}話" if w.get("total_episodes") is not None else ""
            tk.Label(row, text=f"[{w.get('category')}]  {w['title']}{extra}", font=(FONT, 11, "bold"),
                     bg=row_bg, fg=TEXT, anchor="w", wraplength=520, justify="left").pack(anchor="w")
            tk.Label(row, text=f"{self._hdd_disp(w.get('hdd'))}　{w.get('rel_path')}", font=(FONT, 9), bg=row_bg,
                     fg=TEXT3, anchor="w", wraplength=520, justify="left").pack(anchor="w")
        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X)
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    # ── 重複で無駄になっている容量 ─────────────────────────
    def _compute_dup_groups(self):
        """重複（同じタイトル、または容量が完全に一致）でつながる作品をグループにし、
        各グループで一番大きい1つを残した場合に空く容量（＝無駄な容量の目安）を出す。
        戻り値: [{"items": [...], "waste": バイト数}, ...]（無駄が大きい順）"""
        items = self._all_items_flat()
        n = len(items)
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        by_size, by_title = {}, {}
        for idx, it in enumerate(items):
            size = it.get("size") or 0
            if size > 0:
                by_size.setdefault(size, []).append(idx)
            t = it.get("title")
            if t:
                by_title.setdefault(t, []).append(idx)
        for table in (by_size, by_title):
            for idxs in table.values():
                for j in idxs[1:]:
                    union(idxs[0], j)

        comps = {}
        for idx in range(n):
            comps.setdefault(find(idx), []).append(items[idx])
        groups = []
        for members in comps.values():
            if len(members) < 2:
                continue
            sizes = [m.get("size") or 0 for m in members]
            waste = sum(sizes) - max(sizes)
            groups.append({"items": members, "waste": waste})
        groups.sort(key=lambda g: g["waste"], reverse=True)
        return groups

    def _update_info_bar(self):
        """検索行の右端にある「重複で無駄な容量」「前回から増えた作品」の表示を更新する"""
        try:
            self._dup_groups = self._compute_dup_groups()
            waste = sum(g["waste"] for g in self._dup_groups)
            if getattr(self, "_dup_btn", None) is not None and self._dup_btn.winfo_exists():
                self._dup_btn.config(
                    text=f"💾 重複 約{self._human_size(waste)}（{len(self._dup_groups)}組）"
                    if self._dup_groups else "💾 重複なし")
            n_new = len((self._new_works or {}).get("works") or [])
            if getattr(self, "_new_btn", None) is not None and self._new_btn.winfo_exists():
                self._new_btn.config(text=f"🆕 新着 {n_new}件" if n_new else "🆕 新着なし")
        except Exception as e:
            self._log_error(f"情報表示の更新に失敗しました：{e}")

    def _open_dup_capacity_dialog(self):
        groups = self._compute_dup_groups()
        total = sum(g["waste"] for g in groups)
        popup = tk.Toplevel(self.root)
        popup.title("重複で無駄な容量")
        popup.configure(bg=WHITE)
        popup.geometry("600x560")
        popup.minsize(440, 360)
        popup.transient(self.root)
        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
        tk.Label(content, text="💾  重複で無駄になっている容量", font=(FONT, 14, "bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        if groups:
            note = (f"合計：約 {self._human_size(total)}（{len(groups)}組）\n"
                    "同じタイトル、または容量がぴったり同じ作品を重複とみなし、各組で一番大きい1つを"
                    "残した場合に空く容量の目安です。行を押すと、その組の整理画面（ゴミ箱へ移動）が開きます。")
        else:
            note = "重複しているファイルは見つかりませんでした。"
        tk.Label(content, text=note, font=(FONT, 10), bg=WHITE, fg=TEXT2,
                 wraplength=540, justify="left").pack(anchor="w", pady=(2, 10))
        inner = self._make_scroll_area(popup, content)
        for i, g in enumerate(groups):
            row_bg = ROW_A if i % 2 == 0 else ROW_B
            row = tk.Frame(inner, bg=row_bg, padx=10, pady=7, cursor="hand2")
            row.pack(fill=tk.X)
            first = g["items"][0]
            more = f"（ほか{len(g['items'])-1}件）"
            l1 = tk.Label(row, text=f"{first['title']} {more}", font=(FONT, 11, "bold"), bg=row_bg,
                          fg=TEXT, anchor="w", wraplength=400, justify="left")
            l1.pack(side=tk.LEFT, fill=tk.X, expand=True)
            l2 = tk.Label(row, text=f"約 {self._human_size(g['waste'])}", font=(FONT, 11, "bold"),
                          bg=row_bg, fg="#B00020")
            l2.pack(side=tk.RIGHT)
            def open_group(e=None, g=g):
                popup.destroy()
                self._open_duplicate_manager_dialog(
                    g["items"], f"重複している{len(g['items'])}件です。1つ残すと約{self._human_size(g['waste'])}空きます。")
            for w in (row, l1, l2):
                w.bind("<Button-1>", open_group)
        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X)
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    def _all_items_flat(self):
        """全カテゴリを横断した全itemのリスト（カテゴリ移動・容量重複チェック用）"""
        result = []
        for lst in self._data.values():
            result.extend(lst)
        return result

    def _open_costar_dialog(self, person_id, person_name):
        """出演者名をクリックした時に、その人が出ている他の作品を検出して表示する。
        TMDb上のその人の全出演作（ライブラリの外も含む）と、ライブラリ内の
        照合済み作品（tmdb_id基準）を突き合わせ、「ライブラリにある/無い」を
        分けて表示する（＝ライブラリ内検索＋TMDb横断のハイブリッド）。"""
        if not tmdb_client.has_api_key():
            self._show_toast("TMDb APIキーが未設定です。")
            return

        # ライブラリ内の照合済み作品を (tmdb_id, kind) → item の形で索引化
        local_index = {}
        for it in self._all_items_flat():
            tid = it.get("tmdb_id")
            tk_kind = it.get("tmdb_kind")
            if tid and tk_kind:
                local_index[(tid, tk_kind)] = it

        popup = tk.Toplevel(self.root)
        popup.title(f"{person_name} の出演作品")
        popup.configure(bg=WHITE)
        popup.geometry("520x620")
        popup.minsize(420, 380)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text=f"🎭  {person_name}", font=(FONT,14,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        status_lbl = tk.Label(content, text="TMDbで出演作を検索中...", font=(FONT,10),
                              bg=WHITE, fg=TEXT2)
        status_lbl.pack(anchor="w", pady=(2,10))
        popup.update()

        try:
            credits = tmdb_client.get_person_credits(person_id)
        except Exception:
            credits = []

        in_library = []
        not_in_library = []
        for c in credits:
            key = (c.get("tmdb_id"), c.get("kind"))
            local_item = local_index.get(key)
            if local_item is not None:
                in_library.append((c, local_item))
            else:
                not_in_library.append(c)

        status_lbl.config(text=f"全{len(credits)}作品中、ライブラリ内で{len(in_library)}作品が見つかりました")

        wrap = tk.Frame(content, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        wrap.pack(fill=tk.BOTH, expand=True, pady=(0,10))
        canvas = tk.Canvas(wrap, bg=WHITE, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg=WHITE)
        wid = canvas.create_window((0,0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e=None: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e=None: canvas.itemconfig(wid, width=e.width))

        def jump_to(local_item):
            popup.destroy()
            self._open_detail_popup(local_item)

        if in_library:
            tk.Label(inner, text=f"📚  ライブラリにある作品（{len(in_library)}）", font=(FONT,11,"bold"),
                     bg=WHITE, fg=TEXT).pack(anchor="w", padx=12, pady=(10,4))
            for i, (c, local_item) in enumerate(in_library):
                row_bg = ROW_A if i % 2 == 0 else ROW_B
                year_txt = f"（{c['year']}）" if c.get("year") else ""
                row = tk.Label(inner, text=f"✔  {c['title']}{year_txt}", font=(FONT,11), bg=row_bg,
                               fg=ACCENT, anchor="w", padx=10, pady=6, cursor="hand2")
                row.pack(fill=tk.X)
                row.bind("<Button-1>", lambda e, it=local_item: jump_to(it))

        if not_in_library:
            tk.Label(inner, text=f"➕  ライブラリに無い作品（{len(not_in_library)}）", font=(FONT,11,"bold"),
                     bg=WHITE, fg=TEXT).pack(anchor="w", padx=12, pady=(14,4))
            for i, c in enumerate(not_in_library):
                row_bg = ROW_A if i % 2 == 0 else ROW_B
                year_txt = f"（{c['year']}）" if c.get("year") else ""
                kind_badge = "📺" if c.get("kind") == "tv" else "🎬"
                tk.Label(inner, text=f"{kind_badge}  {c['title']}{year_txt}", font=(FONT,11), bg=row_bg,
                         fg=TEXT2, anchor="w", padx=10, pady=6).pack(fill=tk.X)

        if not credits:
            tk.Label(inner, text="TMDbから出演作品を取得できませんでした。", font=(FONT,11),
                     bg=WHITE, fg=TEXT2).pack(anchor="w", padx=12, pady=10)

        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X)
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    def _compute_size_duplicates(self):
        """ライブラリ全体で、ファイルサイズが完全一致するのにタイトルが違う
        組み合わせを探す。戻り値: {path: [一致した他の作品のタイトル, ...]}"""
        size_map = {}
        for item in self._all_items_flat():
            size = item.get("size")
            if not size:
                continue
            size_map.setdefault(size, []).append(item)

        result = {}
        for size, items in size_map.items():
            if len(items) < 2:
                continue
            for item in items:
                others = [i["title"] for i in items
                         if i is not item and i.get("title") != item.get("title")]
                if others:
                    result[item["path"]] = others
        return result

    def _items_for_tab(self, display_tab):
        """表示タブID（例："movie_jp"）に対応する実データを返す。
        映画・ドラマ・アニメは、手動で国内/海外を指定していればそれを優先し、
        無指定の場合はTMDb照合済みの制作国（country）を見て振り分ける
        （未照合＝country未確定のものは「海外」側に暫定的に入り、照合が
        完了すると自動的に正しい方へ移る）。"""
        base_key, want_domestic = TAB_SOURCE.get(display_tab, (display_tab, None))
        items = self._data.get(base_key, [])
        if want_domestic is None:
            return items
        return [i for i in items if self._is_domestic(i) == want_domestic]

    def _is_domestic(self, item):
        """その項目が「国内」側に入るかどうかを判定する（手動指定＞TMDbの制作国）。"""
        override = item.get("country_override")
        if override == "jp":
            return True
        if override == "intl":
            return False
        return item.get("country") == "日本"

    # 評価フィルターの選択肢文字列（例："★8.0以上"）から、10点満点でのしきい値を
    # 取り出す。保存されているitem["rating"]はTMDbそのままの10点満点の値で、
    # 画面の表示（★8.4 / 10）と同じ尺度なので、換算せずそのまま比べる。
    _RATING_FILTER_THRESHOLDS = {"★9.0以上": 9.0, "★8.0以上": 8.0, "★7.0以上": 7.0, "★6.0以上": 6.0}

    def _filtered_items(self):
        items = self._items_for_tab(self._tab)

        if getattr(self, "_watch_only", None) and self._watch_only.get():
            items = [i for i in items if i.get("watch")]

        if getattr(self, "_unmatched_only", None) and self._unmatched_only.get():
            items = [i for i in items if i.get("rating") is None]

        flags = getattr(self, "_flag_filters", {})
        if "unwatched" in flags and flags["unwatched"].get():
            items = [i for i in items if not i.get("watched")]
        if "favorite" in flags and flags["favorite"].get():
            items = [i for i in items if i.get("favorite")]
        if "is_3d" in flags and flags["is_3d"].get():
            items = [i for i in items if i.get("is_3d")]
        if "has_sub" in flags and flags["has_sub"].get():
            items = [i for i in items if i.get("has_sub")]

        fv = getattr(self, "_filter_vars", {})

        genre_sel = fv["genre"].get() if "genre" in fv else "すべて"
        if genre_sel != "すべて":
            # 完全一致ではなく部分一致にしているのは、TMDbのジャンル名の表記ゆれ
            # （例："アニメ"選択時に実際の値が"アニメーション"になっているケース）を
            # 取りこぼさないようにするため
            items = [i for i in items if genre_sel in (i.get("genre") or "")]

        country_sel = fv["country"].get() if "country" in fv else "すべて"
        if country_sel != "すべて":
            items = [i for i in items if i.get("country") == country_sel]

        hdd_sel = fv["hdd"].get() if "hdd" in fv else "すべて"
        if hdd_sel != "すべて":
            hdd_key = self._hdd_key_from_disp(hdd_sel)
            items = [i for i in items if i.get("hdd") == hdd_key]

        rating_sel = fv["rating"].get() if "rating" in fv else "すべて"
        threshold = self._RATING_FILTER_THRESHOLDS.get(rating_sel)
        if threshold is not None:
            items = [i for i in items
                     if isinstance(i.get("rating"), (int, float)) and i["rating"] >= threshold]

        query = getattr(self, "_search_query", "").strip().lower()
        if query:
            result = []
            for it in items:
                haystacks = [
                    it.get("title") or "",
                    it.get("code") or "",
                    " ".join(c.get("name","") for c in (it.get("cast") or [])),
                ]
                if any(query in h.lower() for h in haystacks):
                    result.append(it)
            items = result

        return self._sort_items(items)

    def _sort_items(self, items):
        """現在選択中の並び替えモード（評価順／年代順／あいうえお）を適用する。
        いずれのモードでも、値が未取得の項目は一覧の末尾へまとめる。"""
        mode = getattr(self, "_sort_mode", "rating")
        if mode == "year":
            return sorted(items, key=lambda i: (i.get("year") is None, -(i.get("year") or 0)))
        if mode == "alpha":
            return sorted(items, key=lambda i: i.get("title") or "")
        # デフォルト：評価順（高い順）
        return sorted(items, key=lambda i: (i.get("rating") is None, -(i.get("rating") or 0)))

    def _populate(self):
        if not hasattr(self, "_inner"):
            return
        for w in self._inner.winfo_children():
            w.destroy()
        self._photo_refs.clear()  # 前のタブの画像参照を解放
        self._canvas.yview_moveto(0)
        self._update_info_bar()
        items = self._filtered_items()
        if not items:
            query = getattr(self, "_search_query", "")
            if query:
                msg = f"「{query}」に一致する作品がありません"
            elif getattr(self, "_unmatched_only", None) and self._unmatched_only.get():
                msg = "未照合の作品はありません"
            elif getattr(self, "_watch_only", None) and self._watch_only.get():
                msg = "「観たい」に登録した作品がありません"
            elif any(v.get() for v in getattr(self, "_flag_filters", {}).values()):
                msg = "この印の条件に合う作品がありません"
            else:
                msg = "データがありません"
                unscanned = [h["name"] for h in self._hdd_status
                             if h["connected"] and not library_store.has_cache(h["name"])]
                if unscanned:
                    msg = ("まだ検索していないHDDがあります：" + "・".join(self._hdd_disp(n) for n in unscanned)
                           + "\n画面の上の「🔍検索」を押すと、そのHDDの作品を読み込みます")
            tk.Label(self._inner, text=msg,
                     font=(FONT,13), fg=TEXT3, bg=WHITE, pady=60).pack()
            return
        # 同じタイトルが何回登場するかを事前に集計（重複ファイル名の警告表示に使う）
        title_counts = {}
        for it in items:
            title_counts[it["title"]] = title_counts.get(it["title"], 0) + 1
        # ライブラリ全体で容量が完全一致するのにタイトルが違うものも検出
        size_dups = self._compute_size_duplicates()
        for i, item in enumerate(items):
            is_dup = title_counts.get(item["title"], 0) > 1
            size_dup_titles = size_dups.get(item["path"])
            self._make_row(i, item, is_dup, size_dup_titles)

    def _make_row(self, idx, item, is_dup=False, size_dup_titles=None):
        row_bg = ROW_A if idx%2==0 else ROW_B
        outer = tk.Frame(self._inner, bg=row_bg)
        outer.pack(fill=tk.X)
        if idx > 0:
            tk.Frame(outer, bg=SEPARATOR, height=1).pack(fill=tk.X)

        inner = tk.Frame(outer, bg=row_bg, padx=14, pady=12)
        inner.pack(fill=tk.X)

        # サムネイル（はっきりわかる大きさ。TMDbのポスターがあれば実画像を表示）
        tbg = THUMB_BG.get(item.get("genre") or "", "#2C2C2E")
        thumb = tk.Frame(inner, bg=tbg, width=100, height=140)
        thumb.pack(side=tk.LEFT)
        thumb.pack_propagate(False)

        photo = self._load_item_thumbnail(item, size=(100, 140))
        if photo:
            self._photo_refs.append(photo)  # GC防止のため保持
            tk.Label(thumb, image=photo, bg=tbg, bd=0).place(x=0, y=0, relwidth=1, relheight=1)
        else:
            tk.Label(thumb, text="🎬", font=(FONT,32), bg=tbg, fg=WHITE).place(relx=.5, rely=.5, anchor="center")

        if item.get("is_iso"):
            tk.Label(thumb, text="ISO", font=(FONT,8,"bold"), bg="#333333",
                     fg=WHITE, padx=4, pady=1).place(relx=1.0, rely=1.0, anchor="se", x=-4, y=-4)

        # サムネイルの右：情報エリア
        info = tk.Frame(inner, bg=row_bg)
        info.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(14,0))

        # 詳細を確実に開けるボタン（ダブルクリックが認識されない環境向けの保険）
        def open_detail_safe(it=item):
            self._open_detail_safe(it)
        detail_btn = tk.Label(inner, text="詳細 ▸", font=(FONT,10,"bold"), bg=BG, fg=ACCENT,
                              padx=8, pady=4, cursor="hand2")
        detail_btn.pack(side=tk.RIGHT, padx=(8,0), anchor="n")
        detail_btn.bind("<Button-1>", lambda e=None: open_detail_safe())
        detail_btn.bind("<Enter>", lambda e=None: detail_btn.config(bg=SEPARATOR))
        detail_btn.bind("<Leave>", lambda e=None: detail_btn.config(bg=BG))

        # タイトル行
        top = tk.Frame(info, bg=row_bg)
        top.pack(fill=tk.X)

        t = item["title"]
        tl = tk.Label(top, text=(t if len(t)<=40 else t[:39]+"…"),
                      font=(FONT,15,"bold"), bg=row_bg, fg=TEXT, anchor="w")
        tl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        if is_dup:
            dup_badge = tk.Label(top, text="⚠ 同名あり", font=(FONT,9,"bold"), bg="#FFE5B4",
                                 fg="#B25E00", padx=5, pady=1, cursor="hand2")
            dup_badge.pack(side=tk.LEFT, padx=(6,0))
            def open_title_dups(e=None, it=item):
                group = [i for i in self._all_items_flat() if i.get("title") == it.get("title")]
                self._open_duplicate_manager_dialog(group, f"タイトル「{it['title']}」が{len(group)}件あります。")
            dup_badge.bind("<Button-1>", open_title_dups)

        if item.get("is_group"):
            ep_count = len(item.get("episode_files") or [])
            tk.Label(top, text=f"📺 {ep_count}話", font=(FONT,9,"bold"), bg=TAG_BG,
                     fg=TAG_FG, padx=5, pady=1).pack(side=tk.LEFT, padx=(6,0))

        if size_dup_titles:
            size_badge = tk.Label(top, text="📏 容量一致で別名あり", font=(FONT,9,"bold"),
                                  bg="#FFD6D6", fg="#B00020", padx=5, pady=1, cursor="hand2")
            size_badge.pack(side=tk.LEFT, padx=(6,0))
            def open_size_dups(e=None, it=item):
                target_size = it.get("size")
                group = [i for i in self._all_items_flat() if i.get("size") == target_size]
                self._open_duplicate_manager_dialog(
                    group, f"「{it['title']}」と同じ容量（{self._human_size(target_size or 0)}）の作品が{len(group)}件あります。")
            size_badge.bind("<Button-1>", open_size_dups)

        self._add_feature_badges(top, item, small=True)

        if self._tab=="adult" and item.get("code"):
            tk.Label(top, text=f"[{item['code']}]", font=(FONT,9),
                     bg=row_bg, fg=TEXT3).pack(side=tk.LEFT, padx=(4,0))

        rating = item.get("rating")
        rating_text = f"★{rating:.1f} / 10" if isinstance(rating, (int, float)) else "未評価"
        tk.Label(top, text=rating_text, font=(FONT,12),
                 bg=row_bg, fg=STAR, padx=6).pack(side=tk.RIGHT)
        hdd = item["hdd"]
        tk.Label(top, text=self._hdd_disp(hdd), font=(FONT,10,"bold"), bg=row_bg,
                 fg=GREEN if hdd in self._hdd_on_names else TEXT3, padx=4).pack(side=tk.RIGHT)

        # ジャンル・年・国
        mid = tk.Frame(info, bg=row_bg)
        mid.pack(fill=tk.X, pady=(6,0))
        genre = item.get("genre") or "未分類"
        tk.Label(mid, text=genre, font=(FONT,9),
                 bg=TAG_BG, fg=TAG_FG, padx=5, pady=1).pack(side=tk.LEFT)
        year = item.get("year")
        tk.Label(mid, text=(f"  {year}年" if year else "  年不明"), font=(FONT,10),
                 bg=row_bg, fg=TEXT2).pack(side=tk.LEFT)
        country = item.get("country")
        if country:
            tk.Label(mid, text=f"  {country}", font=(FONT,10),
                     bg=row_bg, fg=TEXT2).pack(side=tk.LEFT)

        # あらすじ（一覧画面でも内容がわかるよう、サムネイルの横に短く表示する）
        desc_lbl = None
        desc = item.get("desc")
        if desc and desc != "メタデータ未取得（TMDb/DMM連携は今後実装予定）":
            preview = desc if len(desc) <= 110 else desc[:109] + "…"
            desc_lbl = tk.Label(info, text=preview, font=(FONT,10), bg=row_bg, fg=TEXT2,
                                wraplength=620, justify="left", anchor="w")
            desc_lbl.pack(fill=tk.X, pady=(4,0))

        # ファイルパス（参考表示。重複がある場合は見分けやすいよう強調）
        relp = item.get("rel_path")
        if relp:
            rp = tk.Label(info, text=("📁 " + relp) if is_dup else relp,
                          font=(FONT,9,"bold" if is_dup else "normal"),
                          bg=row_bg, fg=("#B25E00" if is_dup else TEXT3), anchor="w")
            rp.pack(fill=tk.X, pady=(4,0))

        # 観たいチェックボックス
        bottom = tk.Frame(info, bg=row_bg)
        bottom.pack(fill=tk.X, pady=(8,0))
        ck = tk.Label(bottom, text="☑ 観たい" if item.get("watch") else "☐ 観たい",
                      font=(FONT,11), bg=row_bg, fg=ACCENT, cursor="hand2")
        ck.pack(side=tk.LEFT)
        def toggle(item=item, ck=ck):
            item["watch"] = not item.get("watch", False)
            if item["watch"]:
                item["watched"] = False   # 「観たい」にしたら「観た」は外れる（印を二重にしない）
            ck.config(text="☑ 観たい" if item["watch"] else "☐ 観たい")
            self._persist_item(item)
            self._build_recommendations()
            self._populate_keep_scroll()
        ck.bind("<Button-1>", lambda e=None: toggle())
        # 「観た／観てない」とお気に入りの星（押すたびに切り替わり、保存される）
        self._add_mark_toggles(bottom, item, row_bg, fs=11, on_change=self._populate_keep_scroll)
        del_lbl = tk.Label(bottom, text="🗑 消去", font=(FONT,10), bg=row_bg, fg="#B00020", cursor="hand2")
        del_lbl.pack(side=tk.RIGHT)
        del_lbl.bind("<Button-1>", lambda e=None, it=item: self._hide_item(it))
        # 再生・Finder表示（右端）
        fin_b = self._btn(bottom, "📁 Finder", cmd=lambda it=item: self._reveal_in_finder(it),
                          px=8, py=3, fs=10, bg=BG, fg=TEXT, hov=SEPARATOR)
        fin_b.pack(side=tk.RIGHT, padx=(6,0))
        fin_b._keep_bg = True
        play_b = self._btn(bottom, "▶ 再生", cmd=lambda it=item: self._play_item(it),
                           px=10, py=3, fs=10, fw="bold")
        play_b.pack(side=tk.RIGHT)
        play_b._keep_bg = True

        # クリックで選択ハイライト、ダブルクリックで詳細を大きく開く
        def on_click(e, it=item, fr=outer, bg=row_bg):
            self._on_select(it, fr, bg)
        def on_double(e, it=item):
            open_detail_safe(it)
        click_targets = [outer, inner, thumb, info, top, tl, mid]
        if desc_lbl is not None:
            click_targets.append(desc_lbl)
        for w in click_targets:
            w.bind("<Button-1>", on_click)
            w.bind("<Double-Button-1>", on_double)

        def on_scroll(e):
            d = -1 if (e.num==4 or getattr(e,"delta",0)>0) else 1
            self._canvas.yview_scroll(d, "units")
        scroll_targets = [outer, inner, thumb, info, top, mid]
        if desc_lbl is not None:
            scroll_targets.append(desc_lbl)
        for w in scroll_targets:
            w.bind("<MouseWheel>", on_scroll)
            w.bind("<Button-4>",   on_scroll)
            w.bind("<Button-5>",   on_scroll)

    def _on_select(self, item, frame, orig_bg):
        if self._sel_frame is not None:
            try: self._deep_bg(self._sel_frame, self._sel_orig)
            except Exception: pass
        self._deep_bg(frame, SEL_COLOR)
        self._sel_frame = frame
        self._sel_orig  = orig_bg

    def _deep_bg(self, w, color):
        if getattr(w, "_keep_bg", False):   # 再生ボタン等：選択ハイライトで色を変えない
            return
        try:
            if w.cget("bg") != TAG_BG:
                w.config(bg=color)
        except Exception:
            pass
        for c in w.winfo_children():
            self._deep_bg(c, color)

    # ── 詳細（ダブルクリックで開くポップアップ）──────────
    def _open_detail_safe(self, item):
        """詳細ポップアップを開く。途中で失敗した場合は、半端に開いた窓を閉じて、
        エラーの全文をメイン画面に出す（黙って開かない、ということが無いようにする）。"""
        try:
            self._open_detail_popup(item)
        except Exception:
            import traceback
            tb = traceback.format_exc()
            pop = getattr(self, "_detail_popup", None)
            if pop is not None:
                try:
                    pop.destroy()
                except Exception:
                    pass
                self._detail_popup = None
            self._log_error("詳細を開けませんでした\n作品：" + str(item.get("title")) + "\n" + tb)

    def _open_detail_popup(self, item):
        # 既に開いていれば閉じてから開き直す（多重ウィンドウ防止）
        if getattr(self, "_detail_popup", None) is not None:
            try:
                self._detail_popup.destroy()
            except Exception:
                pass
            self._detail_popup = None

        popup = tk.Toplevel(self.root)
        self._detail_popup = popup
        popup.title(item.get("title") or "詳細")
        popup.configure(bg=WHITE)
        popup.geometry("640x800")
        popup.minsize(480, 400)
        popup.transient(self.root)

        def on_close():
            self._detail_popup = None
            popup.destroy()
        popup.protocol("WM_DELETE_WINDOW", on_close)

        # スクロール可能にする（内容が長くても下のボタンが隠れないように）
        outer_wrap = tk.Frame(popup, bg=WHITE)
        outer_wrap.pack(fill=tk.BOTH, expand=True)
        popup_canvas = tk.Canvas(outer_wrap, bg=WHITE, highlightthickness=0)
        popup_sb = tk.Scrollbar(outer_wrap, orient="vertical", command=popup_canvas.yview)
        popup_canvas.configure(yscrollcommand=popup_sb.set)
        popup_sb.pack(side=tk.RIGHT, fill=tk.Y)
        popup_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        content = tk.Frame(popup_canvas, bg=WHITE)
        cwid = popup_canvas.create_window((0,0), window=content, anchor="nw")
        content.bind("<Configure>", lambda e=None: popup_canvas.configure(scrollregion=popup_canvas.bbox("all")))
        popup_canvas.bind("<Configure>", lambda e=None: popup_canvas.itemconfig(cwid, width=e.width))

        def on_scroll(e):
            d = -1 if (e.num == 4 or getattr(e, "delta", 0) > 0) else 1
            popup_canvas.yview_scroll(d, "units")
        popup_canvas.bind("<MouseWheel>", on_scroll)
        popup_canvas.bind("<Button-4>", on_scroll)
        popup_canvas.bind("<Button-5>", on_scroll)
        content.bind("<MouseWheel>", on_scroll)

        content_pad = tk.Frame(content, bg=WHITE)
        content_pad.pack(fill=tk.BOTH, expand=True, padx=22, pady=20)

        def refresh():
            for w in content_pad.winfo_children():
                w.destroy()
            self._build_detail_widgets(content_pad, item, thumb_height=320, wraplength=560,
                                       on_rematch=refresh)
            popup.title(item.get("title") or "詳細")
            popup_canvas.update_idletasks()
            popup_canvas.configure(scrollregion=popup_canvas.bbox("all"))

        refresh()
        popup.focus_set()

    def _build_detail_widgets(self, parent, item, thumb_height=190, wraplength=345, on_rematch=None):
        """詳細情報のウィジェット一式を parent の中に構築する
        （現在は詳細ポップアップから利用。サイズはパラメータで調整可能）。"""

        # サムネイル（TMDbのポスターがあれば実画像。無ければプレースホルダー）
        tbg = THUMB_BG.get(item.get("genre") or "", "#2C2C2E")
        poster_w = 220
        th = tk.Frame(parent, bg=tbg, width=poster_w, height=thumb_height)
        th.pack(pady=(0,4))
        th.pack_propagate(False)

        photo = self._load_item_thumbnail(item, size=(poster_w, thumb_height))
        if photo:
            self._photo_refs.append(photo)
            tk.Label(th, image=photo, bg=tbg, bd=0).place(x=0, y=0, relwidth=1, relheight=1)
        else:
            tk.Label(th, text="🎬", font=(FONT,52), bg=tbg, fg=WHITE).place(relx=.5, rely=.4, anchor="center")
            tk.Label(th, text="サムネイル（取得後に表示）", font=(FONT,10),
                     bg=tbg, fg="#888").place(relx=.5, rely=.8, anchor="center")
        scb = tk.Label(th, text="🖼 コピー", font=(FONT,9), bg="#404040",
                       fg=WHITE, padx=6, pady=3, cursor="hand2")
        scb.place(relx=1.0, y=6, anchor="ne", x=-6)
        scb.bind("<Enter>", lambda e=None: scb.config(bg="#1A1A1A"))
        scb.bind("<Leave>", lambda e=None: scb.config(bg="#404040"))

        def do_copy_image(e=None):
            cached = image_loader.cached_file_path(item.get("poster_url"))
            ok, msg = self._copy_image_to_clipboard(cached)
            self._show_toast(msg)
        scb.bind("<Button-1>", do_copy_image)

        # 成人作品タブでは、DMM等のページから画像を右クリック→コピーして
        # そのまま貼り付けられるようにする（TMDb連携が無いため）
        if self._tab == "adult":
            pst = tk.Label(th, text="🖼 貼り付け", font=(FONT,9), bg="#404040",
                          fg=WHITE, padx=6, pady=3, cursor="hand2")
            pst.place(relx=1.0, y=32, anchor="ne", x=-6)
            pst.bind("<Enter>", lambda e=None: pst.config(bg="#1A1A1A"))
            pst.bind("<Leave>", lambda e=None: pst.config(bg="#404040"))

            def do_paste_image(e=None):
                dest = image_loader.manual_poster_path(item["path"])
                ok, msg = self._paste_clipboard_image_to(dest)
                if ok:
                    self._show_toast("サムネイルを貼り付けました")
                    if on_rematch:
                        on_rematch()
                else:
                    self._show_toast(msg)
            pst.bind("<Button-1>", do_paste_image)

        # 出演者（サムネイルのすぐ下に表示。クリックすると、その人が出ている
        # 他の作品を検出するダイアログを開く）
        cast = item.get("cast", [])
        if cast:
            cast_row = tk.Frame(parent, bg=WHITE)
            cast_row.pack(fill=tk.X, pady=(4,0))
            tk.Label(cast_row, text="出演：", font=(FONT,10), bg=WHITE, fg=TEXT2,
                     anchor="w").pack(side=tk.LEFT, anchor="n")
            cast_wrap = tk.Frame(cast_row, bg=WHITE)
            cast_wrap.pack(side=tk.LEFT, fill=tk.X)
            for c in cast:
                name = c.get("name") if isinstance(c, dict) else c
                if not name:
                    continue
                person_id = c.get("person_id") if isinstance(c, dict) else None
                lbl = tk.Label(cast_wrap, text=name, font=(FONT,10), bg=WHITE,
                               fg=ACCENT if person_id else TEXT, anchor="w",
                               cursor="hand2" if person_id else "arrow")
                lbl.pack(anchor="w")
                if person_id:
                    lbl.bind("<Button-1>", lambda e, pid=person_id, nm=name: self._open_costar_dialog(pid, nm))

        # タイトル
        tk.Label(parent, text=item["title"], font=(FONT,17,"bold"),
                 bg=WHITE, fg=TEXT, wraplength=wraplength, justify="left").pack(fill=tk.X, pady=(12,4))

        # 評価
        rf = tk.Frame(parent, bg=WHITE)
        rf.pack(fill=tk.X, pady=(0,8))
        rating = item.get("rating")
        if isinstance(rating, (int, float)):
            tk.Label(rf, text=f"★ {rating:.1f}", font=(FONT,15,"bold"), bg=WHITE, fg=STAR).pack(side=tk.LEFT)
            tk.Label(rf, text=" / 10", font=(FONT,12), bg=WHITE, fg=TEXT3).pack(side=tk.LEFT, pady=(2,0))
        else:
            tk.Label(rf, text="評価：未取得", font=(FONT,12), bg=WHITE, fg=TEXT3).pack(side=tk.LEFT)

        if item.get("is_3d") or item.get("has_sub"):
            bdg = tk.Frame(parent, bg=WHITE)
            bdg.pack(fill=tk.X, pady=(0,6))
            self._add_feature_badges(bdg, item, small=False)

        tk.Frame(parent, bg=SEPARATOR, height=1).pack(fill=tk.X, pady=6)

        # 情報グリッド
        rows = [
            ("ジャンル", item.get("genre") or "未取得"),
            ("制作年",   f"{item['year']}年" if item.get("year") else "未取得"),
            ("制作国",   item.get("country") or "未取得"),
        ]
        if   self._tab in ("movie_jp", "movie_intl"): rows.append(("上映時間", f"{item['runtime']}分" if item.get("runtime") else "未取得"))
        elif self._tab in ("drama_jp", "drama_intl"): rows.append(("話数",     f"{item['episodes']}話" if item.get("episodes") else "未取得"))
        elif self._tab in ("anime_jp", "anime_intl"):
            # アニメは劇場版（上映時間）とシリーズ版（話数）のどちらの可能性もあるため、
            # TMDb照合済みの方だけを表示する（両方未取得なら「未取得」）
            if item.get("runtime"):
                rows.append(("上映時間", f"{item['runtime']}分"))
            elif item.get("episodes"):
                rows.append(("話数", f"{item['episodes']}話"))
            else:
                rows.append(("上映時間/話数", "未取得"))
        elif self._tab=="adult": rows.append(("品番",     item.get("code") or "未取得"))

        for label, val in rows:
            r = tk.Frame(parent, bg=WHITE)
            r.pack(fill=tk.X, pady=2)
            tk.Label(r, text=label+"：", font=(FONT,11), bg=WHITE, fg=TEXT2, width=7, anchor="w").pack(side=tk.LEFT)
            tk.Label(r, text=val, font=(FONT,12,"bold"), bg=WHITE, fg=TEXT).pack(side=tk.LEFT)

        # ファイルパス
        relp = item.get("rel_path")
        if relp:
            r = tk.Frame(parent, bg=WHITE)
            r.pack(fill=tk.X, pady=2)
            tk.Label(r, text="場所：", font=(FONT,11), bg=WHITE, fg=TEXT2, width=7, anchor="w").pack(side=tk.LEFT)
            tk.Label(r, text=relp, font=(FONT,10), bg=WHITE, fg=TEXT2,
                     wraplength=wraplength-80, anchor="w", justify="left").pack(side=tk.LEFT, fill=tk.X)

        # シリーズ（フォルダにまとまったドラマ・アニメ）の場合は、収録されている
        # 話数の一覧をここに表示する
        if item.get("is_group"):
            eps = item.get("episode_files") or []
            r = tk.Frame(parent, bg=WHITE)
            r.pack(fill=tk.X, pady=(6,2))
            tk.Label(r, text="収録話数：", font=(FONT,11), bg=WHITE, fg=TEXT2, width=7, anchor="w").pack(side=tk.LEFT)
            tk.Label(r, text=f"{len(eps)}話（このHDD上・クリックでリネーム）", font=(FONT,12,"bold"), bg=WHITE, fg=TEXT).pack(side=tk.LEFT)

            ep_wrap = tk.Frame(parent, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
            ep_wrap.pack(fill=tk.X, pady=(4,4))
            for i, ep in enumerate(eps):
                erow_bg = ROW_A if i % 2 == 0 else ROW_B
                erow = tk.Frame(ep_wrap, bg=erow_bg, cursor="hand2")
                erow.pack(fill=tk.X)
                tmdb_title = ep.get("tmdb_episode_title")
                title_lbl = tk.Label(erow, text=ep["title"], font=(FONT,10), bg=erow_bg, fg=TEXT,
                                     anchor="w", padx=8, pady=2,
                                     wraplength=wraplength-20, justify="left")
                title_lbl.pack(fill=tk.X, pady=(4, 0 if tmdb_title else 4))
                if tmdb_title and tmdb_title != ep["title"]:
                    source = ep.get("episode_title_source")
                    if source == "wikipedia":
                        label_txt = f"Wikipedia: {tmdb_title}（要確認）"
                        label_fg = "#B25E00"
                    else:
                        label_txt = f"TMDb: {tmdb_title}"
                        label_fg = ACCENT
                    sub_lbl = tk.Label(erow, text=label_txt, font=(FONT,9), bg=erow_bg, fg=label_fg,
                                       anchor="w", padx=8, pady=2,
                                       wraplength=wraplength-20, justify="left")
                    sub_lbl.pack(fill=tk.X, pady=(0,4))
                for w in (erow,) + tuple(erow.winfo_children()):
                    w.bind("<Button-1>", lambda e, ep=ep: self._open_episode_rename_dialog(item, ep, on_rematch))

        tk.Frame(parent, bg=SEPARATOR, height=1).pack(fill=tk.X, pady=6)

        # HDD情報
        hdd = item["hdd"]
        on  = hdd in self._hdd_on_names
        hf = tk.Frame(parent, bg=WHITE)
        hf.pack(fill=tk.X, pady=3)
        tk.Label(hf, text="📀 保存先：", font=(FONT,11), bg=WHITE, fg=TEXT2).pack(side=tk.LEFT)
        tk.Label(hf, text="●" if on else "○", font=(FONT,10), bg=WHITE,
                 fg=GREEN if on else RED).pack(side=tk.LEFT, padx=2)
        tk.Label(hf, text=self._hdd_disp(hdd), font=(FONT,12,"bold"), bg=WHITE,
                 fg=TEXT if on else TEXT3).pack(side=tk.LEFT)
        if not on:
            tk.Label(hf, text="（未接続）", font=(FONT,10), bg=WHITE, fg=RED).pack(side=tk.LEFT, padx=4)

        tk.Frame(parent, bg=SEPARATOR, height=1).pack(fill=tk.X, pady=8)

        # 再生・Finder表示・観た・お気に入り
        bf0 = tk.Frame(parent, bg=WHITE)
        bf0.pack(fill=tk.X, pady=(0,8))
        self._btn(bf0, "▶  再生", px=14, py=7, fs=12, fw="bold",
                  cmd=lambda: self._play_item(item)).pack(side=tk.LEFT, padx=(0,6))
        self._btn(bf0, "📁  Finderで表示", px=12, py=7, fs=11, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=lambda: self._reveal_in_finder(item)).pack(side=tk.LEFT, padx=(0,6))
        self._add_mark_toggles(bf0, item, WHITE, fs=12, pad_first=8,
                               on_change=self._populate_keep_scroll)

        # アクションボタン
        bf = tk.Frame(parent, bg=WHITE)
        bf.pack(fill=tk.X)
        def do_copy_path():
            self._copy_to_clipboard(item["path"])
            self._show_toast("ファイルの場所をコピーしました")
        self._btn(bf, "📋  場所をコピー", px=12, py=6, fs=11,
                  cmd=do_copy_path).pack(side=tk.LEFT, padx=(0,6))
        self._btn(bf, "📀  ファイルをコピー", px=12, py=6, fs=11, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=lambda: self._open_copy_dialog(item)).pack(side=tk.LEFT, padx=(0,6))
        self._btn(bf, "✏  リネーム", px=12, py=6, fs=11, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=lambda: self._open_rename_dialog(item, on_rematch)).pack(side=tk.LEFT, padx=(0,6))

        if self._tab in ("movie_jp", "movie_intl", "drama_jp", "drama_intl", "anime_jp", "anime_intl") and tmdb_client.has_api_key() and on_rematch is not None:
            self._btn(bf, "🔍  手動で検索", px=12, py=6, fs=11, bg=BG, fg=TEXT, hov=SEPARATOR,
                      cmd=lambda: self._open_manual_search_dialog(item, on_rematch)).pack(side=tk.LEFT)

        if self._tab == "adult":
            self._btn(bf, "🎭  出演者を入力", px=12, py=6, fs=11, bg=BG, fg=TEXT, hov=SEPARATOR,
                      cmd=lambda: self._open_manual_cast_dialog(item, on_rematch)).pack(side=tk.LEFT)

        # 登録だけを消す（HDDのファイルは消えない）
        bf_del = tk.Frame(parent, bg=WHITE)
        bf_del.pack(fill=tk.X, pady=(10,0))
        self._btn(bf_del, "🗑  消去（登録だけ）", px=12, py=6, fs=11, bg="#FFD6D6", fg="#B00020", hov="#FFC2C2",
                  cmd=lambda: self._hide_item(item)).pack(side=tk.LEFT)
        tk.Label(bf_del, text="CineBoxの登録だけ消します。HDDのファイルは残ります。",
                 font=(FONT,9), bg=WHITE, fg=TEXT3).pack(side=tk.LEFT, padx=(10,0))

        bf2 = tk.Frame(parent, bg=WHITE)
        bf2.pack(fill=tk.X, pady=(6,0))
        self._btn(bf2, "📁  カテゴリを変更", px=12, py=6, fs=11, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=lambda: self._open_category_dialog(item, on_rematch)).pack(side=tk.LEFT, padx=(0,6))
        self._btn(bf2, "🗑  データをリセット", px=12, py=6, fs=11, bg=BG, fg=RED, hov="#FFE5E5",
                  cmd=lambda: self._reset_item_data(item)).pack(side=tk.LEFT)

    # ── フッター（おすすめ）──────────────────────────────
    def _build_footer(self):
        foot = tk.Frame(self.root, bg=WHITE, pady=8)
        foot.pack(fill=tk.X, padx=20, side=tk.BOTTOM)
        tk.Label(foot, text="🌟 おすすめ：", font=(FONT,11,"bold"),
                 bg=WHITE, fg=TEXT2).pack(side=tk.LEFT)
        self._rec_lbl = tk.Label(foot, text="", font=(FONT,11), bg=WHITE, fg=ACCENT)
        self._rec_lbl.pack(side=tk.LEFT, padx=6)
        self._rec_lbl.bind("<Button-1>", lambda e=None: self._open_detail_safe(self._current_rec_item)
                            if self._current_rec_item else None)

        self._log_btn = self._btn(foot, "📋 動作ログをコピー", cmd=self._copy_log_now,
                                   px=10, py=5, fs=10, bg=BG, fg=TEXT2, hov=SEPARATOR)
        self._log_btn.pack(side=tk.RIGHT)

        self._btn(foot, "📥 データを読み込む", cmd=self._open_import_dialog,
                  px=10, py=5, fs=10, bg=BG, fg=TEXT2, hov=SEPARATOR).pack(side=tk.RIGHT, padx=(0,8))
        self._btn(foot, "📤 データを抽出", cmd=self._open_export_dialog,
                  px=10, py=5, fs=10, bg=BG, fg=TEXT2, hov=SEPARATOR).pack(side=tk.RIGHT, padx=(0,8))
        self._btn(foot, "📱 iPhone用に書き出す", cmd=self._open_iphone_export_dialog,
                  px=10, py=5, fs=10, bg=BG, fg=TEXT2, hov=SEPARATOR).pack(side=tk.RIGHT, padx=(0,8))
        self._btn(foot, "🔄 アプリを更新", cmd=self._open_update_dialog,
                  px=10, py=5, fs=10, bg=BG, fg=TEXT2, hov=SEPARATOR).pack(side=tk.RIGHT, padx=(0,8))

        cur_player = app_settings.get_player()
        self._player_btn = self._btn(foot, "🎞 プレイヤー：" + (cur_player or "標準"),
                                     cmd=self._open_player_settings_dialog,
                                     px=10, py=5, fs=10, bg=BG, fg=TEXT2, hov=SEPARATOR)
        self._player_btn.pack(side=tk.RIGHT, padx=(0,8))

        has_key = tmdb_client.has_api_key()
        key_label = "🔑 TMDbキー設定済み" if has_key else "🔑 TMDbキーを設定"
        key_bg = BG if has_key else STAR
        key_fg = TEXT2 if has_key else WHITE
        self._api_key_btn = self._btn(foot, key_label, cmd=self._open_api_key_dialog,
                                       px=10, py=5, fs=10, bg=key_bg, fg=key_fg,
                                       hov=(SEPARATOR if has_key else "#E68600"))
        self._api_key_btn.pack(side=tk.RIGHT, padx=(0,8))
        # おすすめの文字列は最後に詰め直す（幅が足りない時に、右側のボタンではなく
        # おすすめの文字列の方が削られるようにする）
        self._rec_lbl.pack_forget()
        self._rec_lbl.pack(side=tk.LEFT, padx=6)

    # ── PC間のデータ統合：抽出（エクスポート）／読み込み（インポート） ──
    def _open_export_dialog(self):
        """評価・観たい・TMDb照合結果・カテゴリ変更・出演者・手動サムネイル等の
        メタデータを、ポスター画像・手動貼り付け画像も含めて1つのzipファイルに
        書き出す。別のMac/Windows PCで同じCineBoxを使っている場合、そのファイルを
        USB・AirDrop・クラウド等で渡して「📥 データを読み込む」で取り込めば、
        評価やカテゴリ分け・画像を共有できる（動画ファイル自体はコピーされない。
        あくまで付随情報のみ）。"""
        from tkinter import filedialog
        import datetime
        default_name = f"CineBox_export_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        path = filedialog.asksaveasfilename(
            title="データを抽出",
            defaultextension=".zip",
            initialfile=default_name,
            filetypes=[("CineBoxデータファイル", "*.zip")],
        )
        if not path:
            return
        try:
            payload = {
                "cinebox_export_version": 2,
                "exported_at": datetime.datetime.now().isoformat(timespec="seconds"),
                "metadata": self._metadata_store,
            }
            image_count = 0
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("metadata.json", json.dumps(payload, ensure_ascii=False, indent=2))
                if os.path.isdir(image_loader.CACHE_DIR):
                    for fn in os.listdir(image_loader.CACHE_DIR):
                        fp = os.path.join(image_loader.CACHE_DIR, fn)
                        if os.path.isfile(fp):
                            zf.write(fp, arcname=f"poster_cache/{fn}")
                            image_count += 1
                if os.path.isdir(image_loader.MANUAL_DIR):
                    for fn in os.listdir(image_loader.MANUAL_DIR):
                        fp = os.path.join(image_loader.MANUAL_DIR, fn)
                        if os.path.isfile(fp):
                            zf.write(fp, arcname=f"manual_posters/{fn}")
                            image_count += 1
            self._show_toast(f"書き出しました：{os.path.basename(path)}（データ{len(self._metadata_store)}件・画像{image_count}枚）")
        except Exception as e:
            self._log_error(f"データの抽出に失敗しました：{e}")

    # ── アプリの更新（新しい版のZIPを選んで、アプリ本体だけ入れ替える） ──────────
    def _open_update_dialog(self):
        """保存データには触れない。通信もしない。入れ替え前に今のプログラムを控える。"""
        import traceback
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="新しい版のCineBoxのZIPを選んでください（例：CineBox_v0_5.zip）",
            filetypes=[("ZIPファイル", "*.zip")])
        if not path:
            return
        try:
            info = app_updater.inspect_zip(path)
        except app_updater.UpdateError as e:
            self._log_error(f"アプリの更新を中止しました\n{e}")
            return
        except Exception:
            self._log_error("アプリの更新の準備に失敗しました\n" + traceback.format_exc())
            return
        cur_v, cur_b = app_updater.current_version()
        new_v, new_b = info["version"], info["build"]
        if app_updater.parse_version(new_v) > app_updater.parse_version(cur_v):
            kind = "新しい版に更新します"
        elif app_updater.parse_version(new_v) == app_updater.parse_version(cur_v):
            kind = "同じ版です（入れ直します）"
        else:
            kind = "古い版に戻します"

        dlg = tk.Toplevel(self.root)
        dlg.title("アプリを更新")
        dlg.configure(bg=WHITE)
        dlg.geometry("480x300")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        body = tk.Frame(dlg, bg=WHITE, padx=22, pady=18)
        body.pack(fill=tk.BOTH, expand=True)
        tk.Label(body, text="🔄  アプリを更新", font=(FONT,13,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(body, text=kind, font=(FONT,10), bg=WHITE, fg=ACCENT).pack(anchor="w", pady=(2,10))
        tk.Label(body, text=f"今の版：v{cur_v}", font=(FONT,11), bg=WHITE, fg=TEXT2).pack(anchor="w")
        tk.Label(body, text=f"新しい版：v{new_v}", font=(FONT,11,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(body, text=("入れ替えるのはアプリ本体だけです。\n"
                             "保存データ（印・手動修正・ポスター・HDD登録など）は消えません。\n"
                             "今のプログラムは、念のため控えを残してから入れ替えます。\n"
                             "入れ替えたあと、自動で開き直します。"),
                 font=(FONT,9), bg=WHITE, fg=TEXT3, justify="left").pack(anchor="w", pady=(12,0))
        row = tk.Frame(body, bg=WHITE)
        row.pack(side=tk.BOTTOM, fill=tk.X)

        def do_update():
            dlg.destroy()
            try:
                backup = app_updater.apply_update(info)
            except app_updater.UpdateError as e:
                self._log_error(f"アプリの更新に失敗しました\n{e}")
                return
            except Exception:
                self._log_error("アプリの更新に失敗しました\n" + traceback.format_exc())
                return
            self._finish_update(new_v, backup)

        self._btn(row, "更新する", cmd=do_update, px=18, py=7, fs=11, fw="bold").pack(side=tk.RIGHT)
        self._btn(row, "やめる", cmd=dlg.destroy, px=14, py=7, fs=11,
                  bg=BG, fg=TEXT2, hov=SEPARATOR).pack(side=tk.RIGHT, padx=(0,10))

    def _finish_update(self, new_v, backup):
        import subprocess
        cmd = app_updater.restart_command()
        popup = tk.Toplevel(self.root)
        popup.title("更新できました")
        popup.configure(bg=WHITE)
        popup.geometry("440x200")
        popup.resizable(False, False)
        popup.transient(self.root)
        popup.protocol("WM_DELETE_WINDOW", lambda: None)
        f = tk.Frame(popup, bg=WHITE, padx=22, pady=18)
        f.pack(fill=tk.BOTH, expand=True)
        tk.Label(f, text=f"✅  v{new_v} に更新しました", font=(FONT,13,"bold"), bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(f, text=("保存データはそのままです。\n前のプログラムの控え：\n" + backup),
                 font=(FONT,9), bg=WHITE, fg=TEXT3, justify="left", wraplength=390).pack(anchor="w", pady=(10,0))

        def restart():
            try:
                if cmd:
                    subprocess.Popen(cmd, start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                self._log_error(f"自動で開き直せませんでした。CineBoxを開き直してください：{e}")
                return
            self.root.destroy()

        label = "閉じて開き直す" if cmd else "閉じる（CineBoxを開き直してください）"
        self._btn(f, label, cmd=restart if cmd else self.root.destroy,
                  px=18, py=7, fs=11, fw="bold").pack(side=tk.BOTTOM, anchor="e")

    def _open_iphone_export_dialog(self):
        """iPhone閲覧用Web版へ渡すための書き出し（cinebox-iphone.zip）。
        data.json（作品一覧＋今のバックアップと同じ内容）と posters フォルダ
        （今保存されているポスター画像をそのまま）を1つのZIPにまとめる。
        APIキー・パスコード類は入れない。HDDへは何も書き込まない。"""
        import threading, traceback
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(
            title="iPhone用に書き出す",
            defaultextension=".zip",
            initialfile=iphone_export.DEFAULT_ZIP_NAME,
            filetypes=[("ZIPファイル", "*.zip")],
        )
        if not path:
            return
        try:
            works, sources = iphone_export.build_works(self._data, self._is_domestic, self._meta_key, hdd_label=self._hdd_disp)
            store_copy = json.loads(json.dumps(self._metadata_store))   # 書き出し中に変わらないよう複製
        except Exception:
            self._log_error("iPhone用の書き出しの準備に失敗しました\n" + traceback.format_exc())
            return

        progress = tk.Toplevel(self.root)
        progress.title("iPhone用に書き出し中...")
        progress.configure(bg=WHITE)
        progress.geometry("440x170")
        progress.resizable(False, False)
        progress.transient(self.root)
        progress.protocol("WM_DELETE_WINDOW", lambda: None)
        content = tk.Frame(progress, bg=WHITE, padx=20, pady=18)
        content.pack(fill=tk.BOTH, expand=True)
        tk.Label(content, text="📱  iPhone用に書き出し中", font=(FONT,12,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(content, text=f"作品{len(works)}件・ポスター{len(sources)}枚", font=(FONT,9),
                 bg=WHITE, fg=TEXT3).pack(anchor="w", pady=(2,10))
        pbar = ttk.Progressbar(content, orient="horizontal", length=400, mode="determinate", maximum=100)
        pbar.pack()
        status_lbl = tk.Label(content, text="準備中...", font=(FONT,10), bg=WHITE, fg=TEXT2)
        status_lbl.pack(anchor="w", pady=(6,0))

        def on_progress(done, total, message):
            def upd():
                try:
                    pbar["value"] = int(done * 100 / total) if total else 0
                    status_lbl.config(text=f"{int(done * 100 / total) if total else 0}%  {message}")
                except tk.TclError:
                    pass
            self._call_in_ui(upd)

        def finish_ok(result):
            progress.destroy()
            self._show_iphone_export_result(path, result)

        def finish_error(tb):
            progress.destroy()
            self._log_error("iPhone用の書き出しに失敗しました\n" + tb)

        def worker():
            try:
                result = iphone_export.write_zip(path, works, store_copy, sources, on_progress)
                self._call_in_ui(finish_ok, result)
            except Exception:
                self._call_in_ui(finish_error, traceback.format_exc())

        threading.Thread(target=worker, daemon=True).start()

    def _show_iphone_export_result(self, path, result):
        """書き出し完了の表示（作品数・ポスター枚数・ZIPの大きさ）"""
        popup = tk.Toplevel(self.root)
        popup.title("書き出し完了")
        popup.configure(bg=WHITE)
        popup.geometry("460x270")
        popup.transient(self.root)
        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=22, pady=18)
        tk.Label(content, text="✅  iPhone用に書き出しました", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(content, text=f"作品：{result['works']}件\nポスター：{result['posters']}枚\n"
                               f"ZIPの大きさ：{self._human_size(result['bytes'])}",
                 font=(FONT,12), bg=WHITE, fg=TEXT, justify="left").pack(anchor="w", pady=(12,6))
        tk.Label(content, text=path, font=(FONT,9), bg=WHITE, fg=TEXT3, wraplength=410,
                 justify="left").pack(anchor="w")
        footer = tk.Frame(content, bg=WHITE)
        footer.pack(fill=tk.X, side=tk.BOTTOM)
        self._btn(footer, "📁 Finderで表示", px=12, py=7, bg=BG, fg=TEXT, hov=SEPARATOR,
                  cmd=lambda: self._reveal_in_finder(None, path)).pack(side=tk.LEFT)
        self._btn(footer, "閉じる", px=14, py=7, cmd=popup.destroy).pack(side=tk.RIGHT)

    def _open_import_dialog(self):
        """他のMac/Windows PCで書き出したデータファイル（zip、または旧形式の
        json）を読み込む。"""
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="データを読み込む",
            filetypes=[("CineBoxデータファイル", "*.zip *.json"), ("すべてのファイル", "*.*")],
        )
        if not path:
            return
        image_count = 0
        try:
            if zipfile.is_zipfile(path):
                incoming_meta, image_count = self._extract_import_zip(path)
            else:
                # 旧形式（画像を含まない、metadata.jsonのみのプレーンなJSON）
                with open(path, "r", encoding="utf-8") as f:
                    incoming = json.load(f)
                incoming_meta = incoming.get("metadata") if isinstance(incoming, dict) else None
        except Exception as e:
            self._log_error(f"データの読み込みに失敗しました：{e}")
            return
        if not isinstance(incoming_meta, dict):
            self._show_toast("このファイルはCineBoxのデータファイルではないようです。")
            return
        self._open_import_mode_dialog(incoming_meta, path, image_count)

    def _extract_import_zip(self, path):
        """zip形式のエクスポートファイルから、metadataと画像を取り出す。
        画像はそのままローカルのキャッシュ／手動画像フォルダへコピーする
        （ファイル名はハッシュ値なので、同名なら同じ内容として安全に
        上書きしてよい）。戻り値: (metadata辞書 または None, 取り込んだ画像枚数)"""
        image_count = 0
        metadata = None
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            if "metadata.json" in names:
                with zf.open("metadata.json") as f:
                    payload = json.load(f)
                metadata = payload.get("metadata")
            os.makedirs(image_loader.CACHE_DIR, exist_ok=True)
            os.makedirs(image_loader.MANUAL_DIR, exist_ok=True)
            for name in names:
                if name.endswith("/"):
                    continue
                if name.startswith("poster_cache/"):
                    dest_dir = image_loader.CACHE_DIR
                elif name.startswith("manual_posters/"):
                    dest_dir = image_loader.MANUAL_DIR
                else:
                    continue
                dest = os.path.join(dest_dir, os.path.basename(name))
                with zf.open(name) as src, open(dest, "wb") as dst:
                    dst.write(src.read())
                image_count += 1
        return metadata, image_count

    def _open_import_mode_dialog(self, incoming_meta, source_path, image_count=0):
        """読み込んだデータを、今のデータへどう反映するか選ぶダイアログ。"""
        popup = tk.Toplevel(self.root)
        popup.title("データの読み込み方法")
        popup.configure(bg=WHITE)
        popup.geometry("460x340")
        popup.minsize(400, 320)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)

        tk.Label(content, text="読み込み方法を選んでください", font=(FONT,13,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w", pady=(0,4))
        summary = f"{os.path.basename(source_path)}（データ{len(incoming_meta)}件"
        summary += f"・画像{image_count}枚）" if image_count else "）"
        tk.Label(content, text=summary,
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=400, justify="left").pack(anchor="w", pady=(0,14))

        def do_import(overwrite):
            added = 0
            updated = 0
            for key, val in incoming_meta.items():
                if not isinstance(val, dict):
                    continue
                if key in self._metadata_store:
                    local = self._metadata_store[key]
                    if overwrite:
                        for mk_ in ("watched", "favorite"):
                            if local.get(mk_) is True and val.get(mk_) is not True:
                                val = dict(val); val[mk_] = True
                        if local != val:
                            self._metadata_store[key] = val
                            updated += 1
                    else:
                        # ローカルに既にある値は保持し、ローカルに無い項目だけ埋める
                        merged = dict(local)
                        changed = False
                        for k2, v2 in val.items():
                            if merged.get(k2) is None and v2 is not None:
                                merged[k2] = v2
                                changed = True
                        if changed:
                            self._metadata_store[key] = merged
                            updated += 1
                else:
                    self._metadata_store[key] = val
                    added += 1
            # 「観た」「お気に入り」の印は、どちらかのPCで付けていれば残す（消さない）
            for key, val in incoming_meta.items():
                if not isinstance(val, dict) or key not in self._metadata_store:
                    continue
                merged_marks = self._metadata_store[key]
                for mk_ in ("watched", "favorite"):
                    if val.get(mk_) is True:
                        merged_marks[mk_] = True
                if merged_marks.get("watched"):
                    merged_marks["watch"] = False   # 観た作品は「観たい」ではなくなる
            metadata_store.save(self._metadata_store)
            self._apply_saved_metadata()
            self._build_recommendations()
            popup.destroy()
            self._populate()
            self._show_toast(f"読み込み完了：新規{added}件・更新{updated}件")

        opt1 = tk.Label(content, text="🆕  空いている項目だけ埋める（推奨）", font=(FONT,12,"bold"),
                        bg=BG, fg=TEXT, anchor="w", padx=10, pady=10, cursor="hand2")
        opt1.pack(fill=tk.X, pady=(0,2))
        tk.Label(content, text="ローカルに既にある評価・カテゴリ等はそのまま保持し、無い項目だけ取り込みます。",
                 font=(FONT,9), bg=WHITE, fg=TEXT3, wraplength=400, justify="left").pack(anchor="w", pady=(0,10))
        opt1.bind("<Button-1>", lambda e=None: do_import(False))

        opt2 = tk.Label(content, text="♻️  読み込んだ内容で上書きする", font=(FONT,12,"bold"),
                        bg=BG, fg=TEXT, anchor="w", padx=10, pady=10, cursor="hand2")
        opt2.pack(fill=tk.X, pady=(0,2))
        tk.Label(content, text="同じ作品のデータがあれば、読み込んだ内容で丸ごと置き換えます。",
                 font=(FONT,9), bg=WHITE, fg=TEXT3, wraplength=400, justify="left").pack(anchor="w")
        opt2.bind("<Button-1>", lambda e=None: do_import(True))

        self._btn(content, "キャンセル", cmd=popup.destroy, px=14, py=7,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(anchor="e", pady=(16,0))

    def _open_api_key_dialog(self):
        popup = tk.Toplevel(self.root)
        popup.title("TMDb APIキー設定")
        popup.configure(bg=WHITE)
        popup.geometry("480x230")
        popup.minsize(420, 230)
        popup.transient(self.root)
        popup.grab_set()

        content = tk.Frame(popup, bg=WHITE)
        content.pack(fill=tk.BOTH, expand=True, padx=24, pady=20)

        tk.Label(content, text="TMDb APIキー", font=(FONT,14,"bold"),
                 bg=WHITE, fg=TEXT).pack(anchor="w")
        tk.Label(content, text="themoviedb.org で取得したAPIキー（v3）をここに貼り付けてください。",
                 font=(FONT,10), bg=WHITE, fg=TEXT2, wraplength=420, justify="left").pack(anchor="w", pady=(4,12))

        entry_var = tk.StringVar(value=tmdb_client._load_api_key() or "")

        entry_row = tk.Frame(content, bg=WHITE)
        entry_row.pack(fill=tk.X, pady=(0,14))
        entry = tk.Entry(entry_row, textvariable=entry_var, font=(FONT,12),
                         bg=BG, fg=TEXT, bd=0, insertbackground=TEXT)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=8)
        entry.focus_set()
        entry.select_range(0, tk.END)

        def do_paste():
            try:
                clip = self.root.clipboard_get()
            except Exception:
                clip = ""
            if clip:
                entry.delete(0, tk.END)
                entry.insert(0, clip.strip())
                status_lbl.config(text="")

        self._btn(entry_row, "📋 貼り付け", cmd=do_paste, px=10, py=8, fs=10,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

        # 右クリックでも貼り付けできるようにする（tkinterの入力欄は既定でメニューが無いため）
        ctx_menu = tk.Menu(entry, tearoff=0)
        ctx_menu.add_command(label="貼り付け", command=do_paste)
        ctx_menu.add_command(label="全て削除", command=lambda: entry.delete(0, tk.END))
        def show_ctx_menu(e):
            ctx_menu.tk_popup(e.x_root, e.y_root)
        entry.bind("<Button-2>", show_ctx_menu)   # macOSの右クリック
        entry.bind("<Button-3>", show_ctx_menu)   # 環境によってはこちら

        status_lbl = tk.Label(content, text="", font=(FONT,10), bg=WHITE, fg=RED)
        status_lbl.pack(anchor="w", pady=(0,6))

        def on_save():
            key = entry_var.get().strip()
            if not key:
                status_lbl.config(text="キーが空です。")
                return
            tmdb_client.save_api_key(key)
            popup.destroy()
            # 保存直後にすぐ再照合し、結果を一覧へ反映する
            self.root.title("CineBox — TMDbと照合中...")
            self.root.update()
            self._match_tmdb_metadata()
            self.root.title("CineBox")
            self._populate()
            # フッターのボタン表示も更新
            self._api_key_btn.config(text="🔑 TMDbキー設定済み", bg=BG, fg=TEXT2)

        btn_frame = tk.Frame(content, bg=WHITE)
        btn_frame.pack(fill=tk.X, pady=(4,0))
        self._btn(btn_frame, "保存して照合", cmd=on_save, px=16, py=8).pack(side=tk.LEFT)
        self._btn(btn_frame, "キャンセル", cmd=popup.destroy, px=16, py=8,
                  bg=BG, fg=TEXT, hov=SEPARATOR).pack(side=tk.LEFT, padx=(8,0))

        popup.bind("<Return>", lambda e=None: on_save())

    def _rotate_rec(self):
        if self._rec_iter is not None:
            item = next(self._rec_iter)
            self._current_rec_item = item
            self._rec_lbl.config(text=self._rec_text_for(item), fg=ACCENT, cursor="hand2")
        else:
            self._current_rec_item = None
            self._rec_lbl.config(
                text="おすすめできる作品がまだありません（TMDb照合が完了すると表示されます）",
                fg=TEXT3, cursor="arrow")
        job = getattr(self, "_rot_job", None)
        if job is not None:
            try:
                self.root.after_cancel(job)   # 再スキャン等で何重にも回らないようにする
            except Exception:
                pass
        self._rot_job = self.root.after(5000, self._rotate_rec)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    try:
        CineBoxApp().run()
    except Exception as ex:
        import traceback, subprocess
        print(traceback.format_exc(), file=sys.stderr)
        try:
            subprocess.run(["osascript", "-e",
                f'display alert "CineBox エラー" message "{str(ex)}" as critical buttons {{"OK"}}'])
        except Exception:
            pass
        sys.exit(1)
