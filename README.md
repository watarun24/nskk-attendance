# 例会出欠確認システム

神奈川経営研究会の例会出欠データを自動収集し、Webで可視化するシステムです。  
従来のGoogleスプレッドシート+GASによる手動運用をGCPで完全自動化しました。

## システム概要

```
Cloud Scheduler (毎日19:00 JST)
  ↓ Pub/Sub
ローカル Mac スクレイパー
  ↓ Excel取得・解析
Cloud Storage (JSON)
  ↓
Cloud Run Web UI
```

- **スクレイパー**: Playwright でログイン → Excel ダウンロード → 出席率計算 → GCS 保存
- **Web UI**: Flask + Bootstrap 5 + DataTables + Chart.js で出欠一覧・グラフ表示

> **注意**: 対象サイト（nskk.findmaker.co.jp）は CloudFront WAF でクラウドIPをブロックするため、スクレイパーはローカル Mac 上で launchd デーモンとして動作し、Pub/Sub 経由でトリガーを受け取ります。

## ディレクトリ構成

```
├── local_scraper/          # ローカル Mac スクレイパー（メイン）
│   ├── scraper.py          # Pub/Sub pull ループ + Playwright スクレイパー
│   ├── requirements.txt
│   ├── install.sh          # launchd デーモンのインストールスクリプト
│   └── com.nskk.scraper.plist  # launchd 設定ファイル
├── web/                    # Cloud Run Web UI
│   ├── app.py              # Flask アプリ
│   ├── requirements.txt
│   ├── Dockerfile
│   └── templates/
│       └── index.html      # Bootstrap 5 ダッシュボード
├── scraper/                # Cloud Run スクレイパー（未使用・参照用）
├── コード.js               # 移行元 GAS コード（参照用）
└── CLAUDE.md               # AI アシスタント向けガイド
```

## セットアップ

### 前提条件

- macOS（launchd デーモン用）
- Python 3.13
- gcloud CLI（認証済み）
- GCPプロジェクト `nskk-attendance-system`

### ローカルスクレイパーのインストール

```bash
bash local_scraper/install.sh
```

インストールスクリプトが以下を自動実行します：
1. Python 仮想環境の作成・依存関係インストール
2. Playwright Chromium のインストール
3. launchd デーモンの登録（ログイン時自動起動）

### 手動実行（テスト用）

```bash
local_scraper/.venv/bin/python local_scraper/scraper.py --once
```

### Web UI デプロイ

```bash
gcloud run deploy nskk-web --source ./web --region asia-northeast1 \
  --allow-unauthenticated --project nskk-attendance-system
```

## GCPリソース

| リソース | 名前 |
|---------|------|
| プロジェクト | `nskk-attendance-system` |
| Cloud Run | `nskk-web` (asia-northeast1) |
| GCS バケット | `nskk-attendance-data` |
| Pub/Sub トピック | `nskk-scrape-trigger` |
| Pub/Sub サブスクリプション | `nskk-scrape-sub` |
| Cloud Scheduler | `nskk-daily` (毎日19:00 JST) |
| Secret Manager | `nskk-login-id` / `nskk-login-password` |

## ログ確認

```bash
tail -f ~/Library/Logs/nskk-scraper.log
```
