"""
nskk-scraper: Cloud Run service for scraping attendance data from nskk.findmaker.co.jp
Triggered via HTTP GET /scrape, saves result JSON to Cloud Storage.
"""

import asyncio
import io
import json
import logging
import os
import tempfile
from datetime import datetime, timezone, timedelta
from typing import Optional

import openpyxl
from flask import Flask, jsonify
from playwright.async_api import async_playwright, Download

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("nskk-scraper")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
JST = timezone(timedelta(hours=9))
TARGET_URL = "https://nskk.findmaker.co.jp/"
SOURCE_SHEET_NAME = "神奈川経営研究会"

# Column indices in the Excel sheet (0-based).
# Based on confirmed sheet structure of "神奈川経営研究会":
#   A(0)=連番, B(1)=所属委員会, C(2)=会役職, D(3)=氏名,
#   E(4)=連絡日, F(5)=回答日, G(6)=イベント参加(出席/欠席),
#   H(7)=例会前委員会(参加/不参加), I(8)=深堀会(参加/不参加),
#   J(9)=オブザーブ招待数, K(10)=オブザーブ参加数, L(11)=メモ
COL_SEQ = 0          # 連番
COL_COMMITTEE = 1    # 所属委員会
COL_ROLE = 2         # 会役職
COL_NAME = 3         # 氏名
COL_CONTACT_DATE = 4 # 連絡日
COL_REPLY_DATE = 5   # 回答日
COL_ATTENDANCE = 6   # イベント参加 ("出席" / "欠席" / None)
COL_PRE_MEETING = 7  # 例会前委員会 ("参加" / "不参加" / None)
COL_FOLLOWUP = 8     # 深堀会 ("参加" / "不参加" / None)
COL_OBSERVE_INVITE = 9  # オブザーブ招待数
COL_OBSERVE_COUNT = 10  # オブザーブ参加数
COL_MEMO = 11        # メモ

ATTENDANCE_PRESENT = "出席"
ATTENDANCE_ABSENT = "欠席"
PARTICIPATE = "参加"
NOT_PARTICIPATE = "不参加"

# ---------------------------------------------------------------------------
# Credential helpers
# ---------------------------------------------------------------------------

def _get_secret(secret_id: str) -> str:
    """
    Fetch a secret from GCP Secret Manager.
    Falls back to environment variable on failure (local dev).
    """
    env_map = {
        "nskk-login-id": "NSKK_LOGIN_ID",
        "nskk-login-password": "NSKK_LOGIN_PASSWORD",
    }
    try:
        from google.cloud import secretmanager  # type: ignore
        project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "nskk-attendance-system")
        client = secretmanager.SecretManagerServiceClient()
        name = f"projects/{project_id}/secrets/{secret_id}/versions/latest"
        response = client.access_secret_version(request={"name": name})
        value = response.payload.data.decode("utf-8").strip()
        logger.info("Loaded secret '%s' from Secret Manager.", secret_id)
        return value
    except Exception as exc:
        env_key = env_map.get(secret_id, secret_id.upper().replace("-", "_"))
        value = os.environ.get(env_key, "")
        if value:
            logger.warning(
                "Secret Manager unavailable (%s); using env var %s.", exc, env_key
            )
            return value
        raise RuntimeError(
            f"Cannot obtain credential '{secret_id}': "
            f"Secret Manager failed and env var '{env_key}' is not set."
        ) from exc


# ---------------------------------------------------------------------------
# Playwright scraper
# ---------------------------------------------------------------------------

async def download_excel(login_id: str, password: str) -> bytes:
    """
    Log in to nskk.findmaker.co.jp and download the attendance Excel file.

    TODO: The exact selectors below are placeholders — adjust to match the
          actual page structure of nskk.findmaker.co.jp once you can inspect
          the site. The flow assumed here is:
          1. Open login page
          2. Fill login form and submit
          3. Navigate to the download page / click download button
          4. Capture the downloaded file
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(accept_downloads=True)
        page = await context.new_page()

        logger.info("Navigating to login page: %s", TARGET_URL)
        await page.goto(TARGET_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(3000)  # Extra wait for JS rendering

        # Debug: log page title/URL to catch unexpected redirects or bot challenges
        title = await page.title()
        logger.info("Page title: '%s', URL: %s", title, page.url)

        # Debug: save screenshot to GCS for visual inspection
        screenshot_bytes = await page.screenshot()
        bucket_name = os.environ.get("GCS_BUCKET", "")
        if bucket_name:
            try:
                from google.cloud import storage as gcs_storage
                gcs_storage.Client().bucket(bucket_name).blob("debug_screenshot.png").upload_from_string(
                    screenshot_bytes, content_type="image/png"
                )
                logger.info("Debug screenshot saved to gs://%s/debug_screenshot.png", bucket_name)
            except Exception as e:
                logger.warning("Could not save screenshot: %s", e)

        # Login form selectors confirmed via DOM inspection on 2026-04-10:
        #   #txtLoginId  — ログインID テキストボックス (name="loginId")
        #   #txtPassword — パスワード テキストボックス (name="password")
        #   #btnLogin    — Loginボタン (type="button", not "submit")
        logger.info("Filling login form.")
        await page.fill('#txtLoginId', login_id)
        await page.fill('#txtPassword', password)
        await page.click('#btnLogin')
        await page.wait_for_load_state("networkidle")
        logger.info("Logged in. Current URL: %s", page.url)

        # Dump page links for first-run debugging (helps identify download selector)
        links = await page.evaluate(
            "() => Array.from(document.querySelectorAll('a, button')).map(e => ({tag: e.tagName, id: e.id, text: e.textContent.trim().slice(0, 60), href: e.href || ''}))"
        )
        logger.info("Post-login elements: %s", links)

        # --- TODO: Navigate to the download section and click the download button ---
        # Run /scrape once, check Cloud Logging output for "Post-login elements"
        # to identify the correct selector, then replace the placeholder below.
        logger.info("Looking for download button.")
        async with page.expect_download() as download_info:
            # TODO: Replace with the actual selector once post-login DOM is confirmed
            await page.click('a[href*="excel"], a[href*="download"], button:has-text("ダウンロード"), a:has-text("Excel"), a:has-text("出力")')
        download: Download = await download_info.value
        logger.info("Download started: %s", download.suggested_filename)

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name

        await download.save_as(tmp_path)
        await browser.close()

        with open(tmp_path, "rb") as f:
            data = f.read()
        os.unlink(tmp_path)
        logger.info("Downloaded %d bytes.", len(data))
        return data


# ---------------------------------------------------------------------------
# Excel parsing
# ---------------------------------------------------------------------------

def _cell_str(cell) -> Optional[str]:
    """Return stripped string value of a cell, or None if empty."""
    v = cell.value
    if v is None:
        return None
    s = str(v).strip()
    return s if s else None


def parse_excel(excel_bytes: bytes) -> list[dict]:
    """
    Parse the attendance Excel file and return a list of member records.

    Sheet: "神奈川経営研究会"
    Header row (row 1) is skipped; data starts from row 2.

    Returns list of dicts:
        {
            "seq": int,
            "committee": str,
            "role": str,
            "name": str,
            "reply_date": str | None,   # ISO date string
            "attendance": str | None,   # "出席" / "欠席" / None (no reply)
            "pre_meeting": str | None,  # "参加" / "不参加" / None
            "followup": str | None,     # "参加" / "不参加" / None
            "observe_count": int,
            "memo": str | None,
        }
    """
    wb = openpyxl.load_workbook(io.BytesIO(excel_bytes), data_only=True)

    if SOURCE_SHEET_NAME not in wb.sheetnames:
        available = wb.sheetnames
        raise ValueError(
            f"Sheet '{SOURCE_SHEET_NAME}' not found. Available: {available}"
        )

    ws = wb[SOURCE_SHEET_NAME]
    records = []

    for row in ws.iter_rows(min_row=2):  # Skip header row
        # Skip completely empty rows
        if all(cell.value is None for cell in row):
            continue

        def get(col_idx: int):
            if col_idx < len(row):
                return _cell_str(row[col_idx])
            return None

        def get_int(col_idx: int) -> int:
            if col_idx < len(row):
                v = row[col_idx].value
                try:
                    return int(v) if v is not None else 0
                except (TypeError, ValueError):
                    return 0
            return 0

        name = get(COL_NAME)
        if not name:
            continue  # Skip rows without a name

        # Normalize reply_date to ISO string
        reply_val = None
        if COL_REPLY_DATE < len(row):
            rv = row[COL_REPLY_DATE].value
            if rv is not None:
                if hasattr(rv, "isoformat"):
                    reply_val = rv.date().isoformat() if hasattr(rv, "date") else str(rv)
                else:
                    reply_val = str(rv).strip() or None

        records.append({
            "seq": get_int(COL_SEQ),
            "committee": get(COL_COMMITTEE) or "",
            "role": get(COL_ROLE) or "",
            "name": name,
            "reply_date": reply_val,
            "attendance": get(COL_ATTENDANCE),
            "pre_meeting": get(COL_PRE_MEETING),
            "followup": get(COL_FOLLOWUP),
            "observe_count": get_int(COL_OBSERVE_COUNT),
            "memo": get(COL_MEMO),
        })

    logger.info("Parsed %d member records from Excel.", len(records))
    return records


# ---------------------------------------------------------------------------
# Attendance calculation
# ---------------------------------------------------------------------------

def calculate_attendance(records: list[dict]) -> dict:
    """
    Calculate attendance statistics and produce the output JSON structure.

    For this month's Excel (single-event snapshot):
    - attended = True  when attendance == "出席"
    - attended = False when attendance == "欠席"
    - attended = None  when no reply yet

    Since this is a per-event file (not a multi-month history), the
    attendance_rate per member is set to 1.0 / 0.0 / None accordingly.
    When a multi-month history is aggregated (multiple Excel files), the
    caller should compute a rolling rate.
    """
    members = []
    total_replied = 0
    total_present = 0

    for rec in records:
        att = rec["attendance"]
        attended: Optional[bool]
        if att == ATTENDANCE_PRESENT:
            attended = True
            total_replied += 1
            total_present += 1
        elif att == ATTENDANCE_ABSENT:
            attended = False
            total_replied += 1
        else:
            attended = None  # No reply

        members.append({
            "seq": rec["seq"],
            "name": rec["name"],
            "committee": rec["committee"],
            "role": rec["role"],
            "attended": attended,
            "pre_meeting_participated": rec["pre_meeting"] == PARTICIPATE if rec["pre_meeting"] else None,
            "followup_participated": rec["followup"] == PARTICIPATE if rec["followup"] else None,
            "observe_count": rec["observe_count"],
            "reply_date": rec["reply_date"],
            "memo": rec["memo"],
            # Single-event: attendance_rate is 1.0/0.0/null
            "attendance_rate": (1.0 if attended is True else 0.0) if attended is not None else None,
        })

    total = len(records)
    rate = round(total_present / total_replied, 4) if total_replied > 0 else 0.0

    return {
        "updated_at": datetime.now(JST).isoformat(),
        "members": members,
        "summary": {
            "total": total,
            "replied": total_replied,
            "attended": total_present,
            "absent": total_replied - total_present,
            "no_reply": total - total_replied,
            "rate": rate,
        },
    }


# ---------------------------------------------------------------------------
# Cloud Storage
# ---------------------------------------------------------------------------

def save_result(payload: dict) -> str:
    """
    Save the result JSON to Cloud Storage or local fallback.
    Returns a string describing where it was saved.
    """
    json_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    bucket_name = os.environ.get("GCS_BUCKET", "")

    if bucket_name:
        from google.cloud import storage as gcs  # type: ignore
        client = gcs.Client()
        bucket = client.bucket(bucket_name)
        blob = bucket.blob("attendance_latest.json")
        blob.upload_from_string(json_bytes, content_type="application/json; charset=utf-8")
        destination = f"gs://{bucket_name}/attendance_latest.json"
        logger.info("Saved to %s", destination)
        return destination
    else:
        local_path = "/tmp/attendance_latest.json"
        with open(local_path, "wb") as f:
            f.write(json_bytes)
        logger.info("GCS_BUCKET not set; saved locally to %s", local_path)
        return local_path


# ---------------------------------------------------------------------------
# Flask application
# ---------------------------------------------------------------------------

app = Flask(__name__)


@app.route("/health")
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/scrape")
def scrape():
    """
    Main scrape endpoint.  Triggered by Cloud Scheduler (or manually).
    Runs the Playwright scraper in a dedicated event loop.
    """
    logger.info("=== /scrape endpoint called ===")
    try:
        login_id = _get_secret("nskk-login-id")
        password = _get_secret("nskk-login-password")
    except RuntimeError as exc:
        logger.error("Credential error: %s", exc)
        return jsonify({"status": "error", "message": str(exc)}), 500

    try:
        excel_bytes = asyncio.run(download_excel(login_id, password))
    except Exception as exc:
        logger.exception("Failed to download Excel: %s", exc)
        return jsonify({"status": "error", "message": f"Download failed: {exc}"}), 500

    try:
        records = parse_excel(excel_bytes)
    except Exception as exc:
        logger.exception("Failed to parse Excel: %s", exc)
        return jsonify({"status": "error", "message": f"Parse failed: {exc}"}), 500

    try:
        payload = calculate_attendance(records)
    except Exception as exc:
        logger.exception("Failed to calculate attendance: %s", exc)
        return jsonify({"status": "error", "message": f"Calculation failed: {exc}"}), 500

    try:
        destination = save_result(payload)
    except Exception as exc:
        logger.exception("Failed to save result: %s", exc)
        return jsonify({"status": "error", "message": f"Save failed: {exc}"}), 500

    summary = payload["summary"]
    logger.info(
        "Done. total=%d replied=%d attended=%d rate=%.4f saved=%s",
        summary["total"], summary["replied"], summary["attended"],
        summary["rate"], destination,
    )
    return jsonify({
        "status": "ok",
        "saved_to": destination,
        "summary": summary,
    }), 200


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)
