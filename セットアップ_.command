#!/bin/zsh
# CineBox 初回セットアップ

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

DIR="${0:A:h}"
APP_NAME="CineBox.app"
SRC="$DIR/$APP_NAME"
DEST="$HOME/Desktop/$APP_NAME"

echo "CineBox セットアップを開始します..."
echo ""

if [ ! -d "$SRC" ]; then
    echo "エラー: CineBox.app が見つかりません。"
    echo "このセットアップファイルと同じフォルダに CineBox.app を置いてください。"
    read "?Enterキーで終了します..."
    exit 1
fi

# --- Python3 を探す（Homebrew優先。launcherと同じ順序）---
PYTHON3=""
for candidate in \
    /opt/homebrew/bin/python3.13 \
    /opt/homebrew/bin/python3.12 \
    /opt/homebrew/bin/python3.11 \
    /opt/homebrew/bin/python3.10 \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3.13 \
    /usr/local/bin/python3.12 \
    /usr/local/bin/python3.11 \
    /usr/local/bin/python3 \
    /usr/bin/python3; do
    if [ -x "$candidate" ]; then
        PYTHON3="$candidate"
        break
    fi
done

echo "1) Python3を確認しています..."
if [ -z "$PYTHON3" ]; then
    echo "   → 警告: Python3が見つかりません。"
    echo "     https://www.python.org または 'brew install python3' でインストールしてください。"
else
    echo "   → OK: $PYTHON3 ($("$PYTHON3" --version 2>&1))"
    if "$PYTHON3" -c "import tkinter" >/dev/null 2>&1; then
        echo "   → OK: tkinter使用可能"
    else
        echo "   → 警告: tkinterが見つかりません。"
        if command -v brew >/dev/null 2>&1; then
            PY_VER=$("$PYTHON3" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>/dev/null)
            echo "     brew install python-tk@${PY_VER} を実行しています..."
            brew install "python-tk@${PY_VER}" 2>&1 | tail -5
        else
            echo "     ターミナルで次を実行してください: brew install python-tk"
        fi
    fi
    if "$PYTHON3" -c "import PIL" >/dev/null 2>&1; then
        echo "   → OK: Pillow（画像表示用）使用可能"
    else
        echo "   → Pillow（ポスター画像表示用）をインストールしています..."
        "$PYTHON3" -m pip install --quiet --break-system-packages pillow 2>&1 | tail -5
    fi
fi

echo ""
echo "2) デスクトップにアプリをコピーしています..."
[ -d "$DEST" ] && rm -rf "$DEST"
cp -R "$SRC" "$DEST"
echo "   → 完了: $DEST"

echo ""
echo "3) quarantine属性を解除しています..."
xattr -dr com.apple.quarantine "$DEST" 2>/dev/null

echo ""
echo "4) 実行権限を付与しています..."
chmod +x "$DEST/Contents/MacOS/launcher"

echo ""
echo "セットアップ完了。CineBoxを起動します..."
sleep 1
open "$DEST"

echo ""
echo "以後は、デスクトップの CineBox.app をダブルクリックして起動してください。"
echo "（このフォルダの中のCineBox.appではなく、デスクトップにコピーされた方です）"
echo ""
read "?Enterキーでこのウィンドウを閉じます..."
