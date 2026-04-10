#!/bin/bash
# nskk-local-scraper インストールスクリプト
# 実行: bash install.sh

set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON=/usr/local/bin/python3.13
VENV="$SCRIPT_DIR/.venv"
PLIST_SRC="$SCRIPT_DIR/com.nskk.scraper.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.nskk.scraper.plist"

echo "=== 1. 仮想環境を作成 ==="
"$PYTHON" -m venv "$VENV"
"$VENV/bin/pip" install --upgrade pip --quiet
"$VENV/bin/pip" install -r "$SCRIPT_DIR/requirements.txt" --quiet
"$VENV/bin/playwright" install chromium

echo "=== 2. GCP Application Default Credentials の確認 ==="
if ! gcloud auth application-default print-access-token &>/dev/null; then
  echo "ADC が未設定です。以下を実行してください:"
  echo "  gcloud auth application-default login"
  exit 1
fi
echo "ADC: OK"

echo "=== 3. launchd エージェントを配置 ==="
# plist 内のパスを実際のパスに置換して配置
sed "s|__VENV__|$VENV|g; s|__SCRIPT_DIR__|$SCRIPT_DIR|g; s|__HOME__|$HOME|g" \
  "$PLIST_SRC" > "$PLIST_DST"

# 既存エージェントをアンロード（エラー無視）
launchctl unload "$PLIST_DST" 2>/dev/null || true
launchctl load "$PLIST_DST"

echo ""
echo "=== インストール完了 ==="
echo "ログ:    ~/Library/Logs/nskk-scraper.log"
echo "停止:    launchctl unload ~/Library/LaunchAgents/com.nskk.scraper.plist"
echo "手動実行: $VENV/bin/python $SCRIPT_DIR/scraper.py --once"
