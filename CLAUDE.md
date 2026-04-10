# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## プロジェクト概要

神奈川経営研究会の例会出欠データを `https://nskk.findmaker.co.jp/` から自動収集し、GCP上のWebで可視化するシステム。GASによる手動運用をGCPに移行済み。

## 実装済みアーキテクチャ

```
Cloud Scheduler (毎日19:00 JST = 0 10 * * * UTC)
  ↓ Pub/Sub topic: nskk-scrape-trigger
ローカル Mac (launchd: com.nskk.scraper)
  ← Pub/Sub subscription: nskk-scrape-sub を pull し続ける
  - Secret Manager から認証情報取得 (nskk-login-id / nskk-login-password)
  - Playwright で nskk.findmaker.co.jp にログイン → Excel ダウンロード
  - openpyxl で解析 → 出席率計算
  - GCS bucket: nskk-attendance-data → attendance_latest.json に保存
  ↓
Cloud Run: nskk-web (asia-northeast1)
  - Flask が GCS から attendance_latest.json を読み込み表示
  - URL: https://nskk-web-660315636397.asia-northeast1.run.app
```

**重要**: nskk.findmaker.co.jp は CloudFront WAF で GCP/クラウドIPをブロックする。そのためスクレイパーはローカル Mac でのみ動作する。`scraper/` ディレクトリの Cloud Run スクレイパーはこの制約発見前の実装で**現在未使用**。

## GCPリソースID

| 項目 | 値 |
|------|-----|
| GCPプロジェクト | `nskk-attendance-system` |
| GCS バケット | `nskk-attendance-data` |
| Pub/Sub トピック | `nskk-scrape-trigger` |
| Pub/Sub サブスクリプション | `nskk-scrape-sub` |
| Secret名 | `nskk-login-id` / `nskk-login-password` |
| GAS Script ID | `1-qjgVrH8fWEnsJ4U8qAYr5aGD52jCE7-Fxa8ri7vPSNV8AjrYHKvR3r_` |

## 開発コマンド

```bash
# ローカルスクレイパーを手動で1回実行（テスト用）
local_scraper/.venv/bin/python local_scraper/scraper.py --once

# Pub/Sub 経由でスクレイプをトリガー
gcloud pubsub topics publish nskk-scrape-trigger --message="manual" --project=nskk-attendance-system

# launchd デーモン操作
launchctl list | grep nskk
launchctl unload ~/Library/LaunchAgents/com.nskk.scraper.plist
launchctl load   ~/Library/LaunchAgents/com.nskk.scraper.plist

# スクレイパーログ
tail -f ~/Library/Logs/nskk-scraper.log

# web デプロイ
gcloud run deploy nskk-web --source ./web --region asia-northeast1 \
  --allow-unauthenticated --project nskk-attendance-system

# ローカルスクレイパーの再セットアップ（local_scraper/ 変更時）
bash local_scraper/install.sh

# GCS データ確認
gcloud storage cat gs://nskk-attendance-data/attendance_latest.json

# clasp (PATH 追加が必要)
export PATH="$PATH:/Users/nakamotowataru/.npm-global/bin"
clasp pull
```

## Excel 列構造（確認済み 2026-04-10）

シート名: `神奈川経営研究会`  
行1=イベント名タイトル, 行2=メンバー種別, 行3=ヘッダー, **行4以降=データ**

| 列(0-based) | 定数名 | 内容 | 値 |
|------------|--------|------|----|
| 1 | COL_COMMITTEE | 所属委員会 | "理事会" 等 |
| 2 | COL_ROLE | 会役職 | "事務局次長" 等 |
| 4 | COL_NAME | **氏名** | "上田 道弘" 等 |
| 6 | COL_REPLY_DATE | 回答日 | datetime |
| 7 | COL_ATTENDANCE | **イベント参加** | "出席" / "欠席" / None |
| 8 | COL_PRE_MEETING | 例会前委員会 | "参加" / "不参加" / None |
| 9 | COL_FOLLOWUP | 深堀会 | "参加" / "不参加" / None |
| 11 | COL_OBS_COUNT | オブザーブ参加数 | int |
| 12 | COL_MEMO | メモ | str / None |

`scraper/main.py` の列定義は古くて**間違っている**ため参照しないこと。正しいのは `local_scraper/scraper.py`。

## ローカルスクレイパーの Playwright フロー

1. `#txtLoginId`, `#txtPassword` に入力 → `#btnLogin` クリック
2. ログイン後に `a[href*="trgEventNo"]` を列挙し「出欠確認」または「例会」を含むリンクを `click()` で踏む（href の fmId=null バグを避けるため href ナビゲーションではなく DOM クリックを使う）
3. `#btnExlShukketsu` をクリック → Excel ダウンロード

## npm インストール時の注意

`~/.npm` がroot所有のため、グローバルインストール時は必ず `--cache /tmp/npm-cache` を付ける:

```bash
npm install -g <package> --cache /tmp/npm-cache
```
