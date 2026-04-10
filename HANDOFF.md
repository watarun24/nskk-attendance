# 引き継ぎドキュメント — 例会出欠確認システム GCP移行

> 最終更新: 2026-04-05  
> 担当: w.nakamoto@cloudinnovation.co.jp

---

## プロジェクト概要

神奈川経営研究会の例会出欠データを自動収集・集計し、Webで可視化するシステムをGCPに構築する。

現在はGoogleスプレッドシートのGASで手動運用しているものを、**完全自動化**する。

---

## 現状（As-Is）

```
手動: nskk.findmaker.co.jp にログイン
  ↓
手動: Excelファイルをダウンロード
  ↓
手動: GoogleドライブのフォルダにアップロードA
  ↓
GAS手動実行: 「データを集約する」メニュー
  ↓
Googleスプレッドシートに集約（シート「貼付け」）
```

### 既存GASの処理内容（コード.js）
- **ソースフォルダID**: `1OuJrKz_K0dU9llfd9yJcsJETEYtYwmPG`
- **集約先スプレッドシートID**: `1Rfhu7h8kAv5Isue4jYiWcZE14zUI1zYV_2qxHfTjJ2w`
- **集約先シート名**: `貼付け`
- **読み込みシート名**: `神奈川経営研究会`
- 処理後のファイルはゴミ箱へ移動

### 集約先スプレッドシート
- タイトル: `4月例会_出欠一覧名簿`
- URL: https://docs.google.com/spreadsheets/d/1Rfhu7h8kAv5Isue4jYiWcZE14zUI1zYV_2qxHfTjJ2w/edit
- ※ 2026-04-05時点で全公開設定済み

---

## 目標（To-Be）

```
Cloud Scheduler (毎日19:00 JST)
  ↓ HTTP trigger
Cloud Run — Scraperサービス (Python + Playwright)
  ├─ Secret Manager からログイン情報取得
  ├─ nskk.findmaker.co.jp にログイン
  ├─ Excelファイルをダウンロード
  ├─ データ処理（出席率計算など）
  └─ Cloud Storage に結果JSON保存
  ↓
Cloud Run — Webサービス (Python Flask)
  ├─ Cloud Storage から最新データ読み込み
  └─ Web UI 表示（テーブル/ソート/フィルタ/グラフ）
```

---

## アーキテクチャ決定記録（ADR）

### ADR-001: スクレイピングにPlaywrightを採用
- **決定**: requests/BeautifulSoupではなくPlaywrightを使用
- **理由**: nskk.findmaker.co.jpがJSレンダリングを必要とする可能性、ログイン処理の安定性
- **代替案**: requests + BeautifulSoup（JS不要サイトなら十分）

### ADR-002: GCPサービスの選定
- **Cloud Run**: コンテナ実行。スケールゼロ対応でコスト効率◎
- **Secret Manager**: ログインID/パスワードの安全な管理
- **Cloud Scheduler**: 毎日19:00(JST) = 10:00(UTC) に定期実行
- **Cloud Storage**: 処理済みデータ（JSON）の永続化
- **代替案（却下）**: Cloud Functions（Playwrightのコンテナサイズが大きいため）

### ADR-003: Webホスティング
- **決定**: Cloud Run で Flask Webアプリとして同居、または別サービス
- **理由**: 追加サービス不要、URLが1つにまとまる
- **代替案**: Firebase Hosting（静的サイトなら安価だが、データ取得にAPI別途必要）

### ADR-004: ログイン情報の管理
- **決定**: GCP Secret Manager に格納
  - Secret名: `nskk-login-id`
  - Secret名: `nskk-login-password`
- **理由**: コードにハードコードしない、環境変数より安全

---

## セットアップ済みの内容

### ローカル開発環境
| ツール | バージョン | 状態 |
|--------|-----------|------|
| Node.js | v25.8.0 | ✅ |
| clasp | 3.3.0 | ✅ インストール済み (`~/.npm-global/bin/`) |
| gcloud CLI | 563.0.0 | ✅ Homebrew でインストール済み |
| Playwright MCP | 最新 | ✅ `~/.mcp.json` に設定済み |

### 認証状態
| サービス | アカウント | 状態 |
|---------|-----------|------|
| clasp (Google) | w.nakamoto@cloudinnovation.co.jp | ✅ ログイン済み |
| gcloud | 未設定 | ⬜ 要: `gcloud auth login` |

### npm 注意事項
- `~/.npm` がroot所有のため、npm install -g は `--cache /tmp/npm-cache` オプションが必要
- clasp は `~/.npm-global/bin/clasp` にインストール済み
- PATH追加が必要: `export PATH="$PATH:/Users/nakamotowataru/.npm-global/bin"`

---

## 次のステップ（再起動後）

### Step 1: スプレッドシート構造の確認
- [ ] Playwright MCPが有効か確認（`/mcp` で playwright が表示されるか）
- [ ] Playwright MCPで集約先スプレッドシートを開き、列構造を把握
  - URL: https://docs.google.com/spreadsheets/d/1Rfhu7h8kAv5Isue4jYiWcZE14zUI1zYV_2qxHfTjJ2w/edit

### Step 2: GCPプロジェクト作成
```bash
gcloud auth login
gcloud projects create nskk-attendance-system --name="例会出欠確認システム"
gcloud config set project nskk-attendance-system
# 課金アカウントの紐付けが必要（コンソールで実施）
```

### Step 3: GCP APIの有効化
```bash
gcloud services enable run.googleapis.com
gcloud services enable secretmanager.googleapis.com
gcloud services enable cloudscheduler.googleapis.com
gcloud services enable storage.googleapis.com
gcloud services enable cloudbuild.googleapis.com
```

### Step 4: Secret Managerにログイン情報登録
```bash
echo -n "ログインID" | gcloud secrets create nskk-login-id --data-file=-
echo -n "パスワード" | gcloud secrets create nskk-login-password --data-file=-
```

### Step 5: アプリケーション実装
スプレッドシートの列構造が判明してから実装開始：
- `scraper/` — Playwright スクレイパー
- `web/` — Flask Web UI
- `Dockerfile` — Cloud Run用コンテナ

### Step 6: デプロイ
```bash
gcloud run deploy nskk-scraper --source ./scraper
gcloud run deploy nskk-web --source ./web
gcloud scheduler jobs create http nskk-daily \
  --schedule="0 10 * * *" \
  --uri="[Cloud Run URL]/scrape" \
  --time-zone="Asia/Tokyo"
```

---

## ファイル構成（予定）

```
例会出欠確認/
├── HANDOFF.md          # このファイル
├── ADR.md              # アーキテクチャ決定記録（詳細）
├── コード.js            # 既存GAS（参考用）
├── appsscript.json     # 既存GAS設定
├── scraper/            # Cloud Run スクレイパー（未作成）
│   ├── main.py
│   ├── requirements.txt
│   └── Dockerfile
└── web/                # Cloud Run Web UI（未作成）
    ├── app.py
    ├── requirements.txt
    ├── Dockerfile
    └── templates/
        └── index.html
```

---

## 重要なID・URL一覧

| 項目 | 値 |
|------|-----|
| GAS Script ID | `1-qjgVrH8fWEnsJ4U8qAYr5aGD52jCE7-Fxa8ri7vPSNV8AjrYHKvR3r_` |
| Drive ソースフォルダ | `1OuJrKz_K0dU9llfd9yJcsJETEYtYwmPG` |
| 集約先スプレッドシート | `1Rfhu7h8kAv5Isue4jYiWcZE14zUI1zYV_2qxHfTjJ2w` |
| 対象Webサイト | https://nskk.findmaker.co.jp/ |
| Googleアカウント | w.nakamoto@cloudinnovation.co.jp |
