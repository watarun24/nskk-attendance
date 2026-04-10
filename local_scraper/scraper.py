"""
nskk-local-scraper
==================
Pub/Sub からトリガーを受け取り、nskk.findmaker.co.jp から
Excel をダウンロードして出席率を計算し、GCS に JSON 保存する。

Mac のローカルで launchd デーモンとして常駐する。
"""

import asyncio
import base64
import io
import json
import logging
import os
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from typing import Optional

import openpyxl
from google.cloud import pubsub_v1, secretmanager, storage as gcs
from playwright.async_api import async_playwright

# ---------------------------------------------------------------------------
# Logging — ファイル + 標準出力の両方へ
# ---------------------------------------------------------------------------
LOG_FILE = os.path.expanduser("~/Library/Logs/nskk-scraper.log")
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("nskk-local-scraper")

# ---------------------------------------------------------------------------
# 定数
# ---------------------------------------------------------------------------
JST = timezone(timedelta(hours=9))
PROJECT_ID      = "nskk-attendance-system"
SUBSCRIPTION_ID = "nskk-scrape-sub"
GCS_BUCKET      = "nskk-attendance-data"
TARGET_URL      = "https://nskk.findmaker.co.jp/"
SOURCE_SHEET    = "神奈川経営研究会"

# 列インデックス (0-based)。出欠一覧名簿.xlsx 実調査済み (2026-04-10)
#   行1=イベント名タイトル, 行2=メンバー種別, 行3=ヘッダー, 行4以降=データ
#   A(0)=番号, B(1)=所属委員会, C(2)=会役職, D(3)=番号(委員会内),
#   E(4)=氏名, F(5)=連絡日, G(6)=回答日, H(7)=イベント参加,
#   I(8)=例会前委員会, J(9)=深堀会, K(10)=オブザーブ招待数確認,
#   L(11)=オブザーブ参加数, M(12)=メモ
COL_COMMITTEE   = 1
COL_ROLE        = 2
COL_NAME        = 4   # 氏名
COL_REPLY_DATE  = 6   # 回答日
COL_ATTENDANCE  = 7   # イベント参加 ("出席" / "欠席")
COL_PRE_MEETING = 8   # 例会前委員会 ("参加" / "不参加")
COL_FOLLOWUP    = 9   # 深堀会 ("参加" / "不参加")
COL_OBS_COUNT   = 11  # オブザーブ参加数
COL_MEMO        = 12  # メモ

PRESENT     = "出席"
ABSENT      = "欠席"
PARTICIPATE = "参加"

# ---------------------------------------------------------------------------
# 認証情報取得
# ---------------------------------------------------------------------------

def _get_secret(secret_id: str) -> str:
    """Secret Manager から認証情報を取得する。"""
    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{PROJECT_ID}/secrets/{secret_id}/versions/latest"
    response = client.access_secret_version(request={"name": name})
    value = response.payload.data.decode("utf-8").strip()
    logger.info("Secret '%s' を取得しました。", secret_id)
    return value


# ---------------------------------------------------------------------------
# Playwright スクレイパー
# ---------------------------------------------------------------------------

async def download_excel(login_id: str, password: str) -> bytes:
    """
    nskk.findmaker.co.jp にログインして当月の出欠一覧名簿 Excel をダウンロードし、
    バイト列で返す。

    確認済みの操作フロー (2026-04-10):
      1. ログイン → /mypage?fmId=...
      2. カレンダーから当月の「出欠確認」イベントリンクを取得 (trgEventNo)
      3. /eventInput/onClickEdit?fmId=...&trgEventNo=... へ移動
      4. #btnExlShukketsu (出欠一覧名簿) をクリック → Excel ダウンロード
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(accept_downloads=True)
        page = await context.new_page()

        # ---- ログイン ----
        logger.info("ログインページへ移動: %s", TARGET_URL)
        await page.goto(TARGET_URL, wait_until="domcontentloaded")
        await page.wait_for_selector("#txtLoginId", timeout=30000)

        logger.info("フォームに入力中")
        await page.fill("#txtLoginId", login_id)
        await page.fill("#txtPassword", password)
        await page.click("#btnLogin")
        await page.wait_for_load_state("networkidle")
        logger.info("ログイン完了。URL: %s", page.url)

        # fmId をURLから取得（セッションID）
        fm_id = page.url.split("fmId=")[-1] if "fmId=" in page.url else ""

        # ---- 当月の出欠確認イベントを探してクリック ----
        # href を直接使うと fmId=null になる場合があるため、要素を直接クリックする
        logger.info("当月の出欠確認イベントを検索中")
        event_links = await page.evaluate(
            "() => Array.from(document.querySelectorAll('a[href*=\"trgEventNo\"]'))"
            ".map(e => ({text: e.textContent.trim(), href: e.href}))"
        )
        logger.info("イベントリンク一覧: %s", json.dumps(event_links, ensure_ascii=False))

        # 「出欠確認」→「例会」の優先順でテキストを決定
        target_text = None
        for ev in event_links:
            if "出欠確認" in ev["text"]:
                target_text = ev["text"]
                logger.info("対象イベント: %s", ev["text"])
                break
        if not target_text:
            for ev in event_links:
                if "例会" in ev["text"]:
                    target_text = ev["text"]
                    logger.info("対象イベント(例会): %s", ev["text"])
                    break

        if not target_text:
            raise RuntimeError(
                f"当月の出欠確認イベントが見つかりません。イベント一覧: {event_links}"
            )

        # ---- 要素を直接クリックしてイベントページへ移動 ----
        # href の fmId=null を避けるため click() を使う
        await page.locator(f'a[href*="trgEventNo"]:has-text("{target_text}")').first.click()
        await page.wait_for_load_state("networkidle")
        logger.info("イベントページ到達。URL: %s", page.url)

        # ---- 出欠一覧名簿 Excel をダウンロード ----
        # #btnExlShukketsu = 「出欠一覧名簿」ボタン (確認済み 2026-04-10)
        logger.info("出欠一覧名簿ボタンをクリック (#btnExlShukketsu)")
        await page.wait_for_selector("#btnExlShukketsu", timeout=15000)
        # モーダルなしで直接ダウンロードされることを確認済み (2026-04-10)
        async with page.expect_download(timeout=60000) as dl_info:
            await page.click("#btnExlShukketsu")
        download = await dl_info.value
        logger.info("ダウンロード開始: %s", download.suggested_filename)

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name
        await download.save_as(tmp_path)
        await browser.close()

        with open(tmp_path, "rb") as f:
            data = f.read()
        os.unlink(tmp_path)
        logger.info("ダウンロード完了: %d bytes", len(data))
        return data


# ---------------------------------------------------------------------------
# Excel 解析
# ---------------------------------------------------------------------------

def _cell_str(cell) -> Optional[str]:
    v = cell.value
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def parse_excel(excel_bytes: bytes) -> list[dict]:
    wb = openpyxl.load_workbook(io.BytesIO(excel_bytes), data_only=True)
    if SOURCE_SHEET not in wb.sheetnames:
        raise ValueError(f"シート '{SOURCE_SHEET}' が見つかりません。存在するシート: {wb.sheetnames}")

    ws = wb[SOURCE_SHEET]
    records = []

    for row in ws.iter_rows(min_row=4):  # 行1=タイトル, 行2=サブタイトル, 行3=ヘッダー
        if all(c.value is None for c in row):
            continue

        def get(idx):
            return _cell_str(row[idx]) if idx < len(row) else None

        def get_int(idx):
            if idx < len(row):
                try:
                    return int(row[idx].value) if row[idx].value is not None else 0
                except (TypeError, ValueError):
                    return 0
            return 0

        name = get(COL_NAME)
        if not name:
            continue

        reply_val = None
        if COL_REPLY_DATE < len(row):
            rv = row[COL_REPLY_DATE].value
            if rv is not None:
                reply_val = rv.date().isoformat() if hasattr(rv, "date") else str(rv).strip() or None

        records.append({
            "committee":   get(COL_COMMITTEE) or "",
            "role":        get(COL_ROLE) or "",
            "name":        name,
            "reply_date":  reply_val,
            "attendance":  get(COL_ATTENDANCE),
            "pre_meeting": get(COL_PRE_MEETING),
            "followup":    get(COL_FOLLOWUP),
            "obs_count":   get_int(COL_OBS_COUNT),
            "memo":        get(COL_MEMO),
        })

    logger.info("%d 件のレコードを解析しました。", len(records))
    return records


# ---------------------------------------------------------------------------
# 出席率計算
# ---------------------------------------------------------------------------

def calculate(records: list[dict]) -> dict:
    members = []
    total_replied = total_present = 0

    for rec in records:
        att = rec["attendance"]
        if att == PRESENT:
            attended, total_replied, total_present = True, total_replied + 1, total_present + 1
        elif att == ABSENT:
            attended, total_replied = False, total_replied + 1
        else:
            attended = None

        members.append({
            "name":                    rec["name"],
            "committee":               rec["committee"],
            "role":                    rec["role"],
            "attended":                attended,
            "pre_meeting_participated": rec["pre_meeting"] == PARTICIPATE if rec["pre_meeting"] else None,
            "followup_participated":   rec["followup"] == PARTICIPATE if rec["followup"] else None,
            "obs_count":               rec["obs_count"],
            "reply_date":              rec["reply_date"],
            "memo":                    rec["memo"],
            "attendance_rate":         (1.0 if attended else 0.0) if attended is not None else None,
        })

    total = len(records)
    rate = round(total_present / total_replied, 4) if total_replied else 0.0

    return {
        "updated_at": datetime.now(JST).isoformat(),
        "members": members,
        "summary": {
            "total":     total,
            "replied":   total_replied,
            "attended":  total_present,
            "absent":    total_replied - total_present,
            "no_reply":  total - total_replied,
            "rate":      rate,
        },
    }


# ---------------------------------------------------------------------------
# GCS 保存
# ---------------------------------------------------------------------------

def save_to_gcs(payload: dict) -> str:
    json_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    blob = gcs.Client().bucket(GCS_BUCKET).blob("attendance_latest.json")
    blob.upload_from_string(json_bytes, content_type="application/json; charset=utf-8")
    dest = f"gs://{GCS_BUCKET}/attendance_latest.json"
    logger.info("保存完了: %s", dest)
    return dest


# ---------------------------------------------------------------------------
# スクレイプ処理（メイン）
# ---------------------------------------------------------------------------

def run_scrape():
    logger.info("=== スクレイプ開始 ===")
    try:
        login_id = _get_secret("nskk-login-id")
        password = _get_secret("nskk-login-password")
        excel_bytes = asyncio.run(download_excel(login_id, password))
        records = parse_excel(excel_bytes)
        payload = calculate(records)
        dest = save_to_gcs(payload)
        s = payload["summary"]
        logger.info(
            "=== 完了 total=%d replied=%d attended=%d rate=%.4f saved=%s ===",
            s["total"], s["replied"], s["attended"], s["rate"], dest,
        )
    except Exception:
        logger.exception("スクレイプ処理でエラーが発生しました。")


# ---------------------------------------------------------------------------
# Pub/Sub pull ループ
# ---------------------------------------------------------------------------

def pubsub_loop():
    """
    Pub/Sub サブスクリプションを pull し続け、メッセージ受信時に
    スクレイプを実行する。launchd により自動再起動される。
    """
    subscriber = pubsub_v1.SubscriberClient()
    subscription_path = subscriber.subscription_path(PROJECT_ID, SUBSCRIPTION_ID)
    logger.info("Pub/Sub 待機中: %s", subscription_path)

    def callback(message: pubsub_v1.types.PubsubMessage):
        data = message.data.decode("utf-8")
        logger.info("メッセージ受信: %s", data)
        message.ack()  # 先に ack してから処理（重複実行防止）
        run_scrape()

    streaming_pull = subscriber.subscribe(subscription_path, callback=callback)
    logger.info("ストリーミング pull 開始")

    try:
        streaming_pull.result()  # 無限待機
    except Exception as e:
        logger.error("Pub/Sub ループ終了: %s", e)
        streaming_pull.cancel()
        streaming_pull.result()


# ---------------------------------------------------------------------------
# エントリーポイント
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--once":
        # 手動テスト用: メッセージを待たず即スクレイプ
        run_scrape()
    else:
        pubsub_loop()
