#!/bin/bash
# CineBox 修復＆インストール（ダブルクリックで実行）
# ・デスクトップの CineBox.app を、このフォルダの新しい CineBox.app に入れ替える
# ・実行権限・隔離属性・署名を整えて起動する
# ・保存データ（~/Library/Application Support/CineBox/）には一切触れない
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/CineBox.app"
DEST="$HOME/Desktop/CineBox.app"
DATA="$HOME/Library/Application Support/CineBox"
REPORT="$HOME/Desktop/CineBox_修復レポート.txt"

say() { echo "$1" | tee -a "$REPORT"; }
: > "$REPORT"

say "CineBox 修復を始めます（$(date '+%Y-%m-%d %H:%M:%S')）"
say "macOS $(sw_vers -productVersion 2>/dev/null) / $(uname -m)"
say ""

if [ ! -d "$SRC" ]; then
    say "エラー: このファイルと同じフォルダに CineBox.app がありません。"
    say "ZIPを展開した「CineBox_v0.5」フォルダの中で、このファイルをダブルクリックしてください。"
    read -r -p "Enterキーで終了します..." _
    exit 1
fi

say "1) 保存データの確認（触りません）"
if [ -d "$DATA" ]; then
    say "   → あります: $DATA"
    say "   → 中身: $(ls "$DATA" 2>/dev/null | tr '\n' ' ')"
else
    say "   → まだありません（初回起動時に作られます）"
fi

say ""
say "2) デスクトップのアプリを入れ替えます（アプリ本体だけ。データは消えません）"
if pgrep -f "CineBox.app/Contents/Resources/app.py" >/dev/null 2>&1; then
    say "   → 動いているCineBoxを終了します"
    pkill -f "CineBox.app/Contents/Resources/app.py" 2>/dev/null
    sleep 1
fi
if [ -e "$DEST" ] && [ "$SRC" != "$DEST" ]; then
    rm -rf "$DEST" || say "   → 古いアプリを消せませんでした: $DEST"
fi
if [ "$SRC" != "$DEST" ]; then
    /usr/bin/ditto --noqtn "$SRC" "$DEST" 2>>"$REPORT" || cp -R "$SRC" "$DEST" 2>>"$REPORT"
fi
if [ -d "$DEST" ]; then say "   → 完了: $DEST"; else say "   → 失敗: コピーできませんでした"; fi

say ""
say "3) 整えています（隔離属性の解除・実行権限・署名）"
xattr -cr "$DEST" 2>>"$REPORT"
chmod -R u+rwX,go+rX "$DEST" 2>>"$REPORT"
chmod 755 "$DEST/Contents/MacOS/launcher" 2>>"$REPORT"
if command -v codesign >/dev/null 2>&1; then
    codesign --force --deep --sign - "$DEST" >>"$REPORT" 2>&1 \
        && say "   → 署名: OK（ad-hoc）" || say "   → 署名: できませんでした（レポートを見てください）"
else
    say "   → 署名: codesign が無いので飛ばしました"
fi
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$DEST" 2>>"$REPORT"
chmod +x "$0" 2>/dev/null

say ""
say "4) 状態の確認"
say "   launcher: $(ls -l "$DEST/Contents/MacOS/launcher" 2>&1)"
say "   1行目: $(head -n 1 "$DEST/Contents/MacOS/launcher" 2>&1)"
say "   Info.plist: $(plutil -lint "$DEST/Contents/Info.plist" 2>&1)"
say "   実行ファイル指定: $(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$DEST/Contents/Info.plist" 2>&1)"
say "   隔離属性: $(xattr -l "$DEST" 2>/dev/null | head -n 3)"
PY=""
for p in /opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /opt/homebrew/bin/python3 \
         /usr/local/bin/python3.14 /usr/local/bin/python3.13 /usr/local/bin/python3.12 /usr/local/bin/python3.11 /usr/local/bin/python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /usr/bin/python3; do
    if [ -x "$p" ] && "$p" -c "import tkinter" >/dev/null 2>&1; then PY="$p"; break; fi
done
if [ -n "$PY" ]; then
    say "   Python(tkinter可): $PY ($("$PY" --version 2>&1))"
    "$PY" -c "import PIL" >/dev/null 2>&1 && say "   Pillow: OK" || { say "   Pillow: 入っていないので入れます"; "$PY" -m pip install --quiet --break-system-packages pillow >>"$REPORT" 2>&1 || "$PY" -m pip install --quiet pillow >>"$REPORT" 2>&1; }
else
    say "   Python: tkinterが使えるPythonが見つかりません"
    if command -v brew >/dev/null 2>&1; then
        say "   → brew install python-tk を実行します"
        brew install python-tk >>"$REPORT" 2>&1
    else
        say "   → https://www.python.org から Python 3 を入れてから、もう一度このファイルを実行してください"
    fi
fi

say ""
say "5) 起動します"
open "$DEST" 2>>"$REPORT"
sleep 4
if pgrep -f "CineBox.app/Contents/Resources/app.py" >/dev/null 2>&1; then
    say "   → 起動できました。以後はデスクトップの CineBox.app をダブルクリックしてください。"
else
    say "   → まだ起動していません。直接起動して原因を調べます:"
    "$DEST/Contents/MacOS/launcher" >>"$REPORT" 2>&1 &
    sleep 4
    if pgrep -f "CineBox.app/Contents/Resources/app.py" >/dev/null 2>&1; then
        say "   → 直接起動なら動きました（署名か起動登録の問題でした）。"
    else
        say "   → 起動できません。デスクトップの「CineBox_修復レポート.txt」の中身を、そのままClaudeに貼ってください。"
    fi
fi
say ""
read -r -p "Enterキーでこのウィンドウを閉じます..." _
