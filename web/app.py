"""
nskk-web: Cloud Run web service — reads attendance JSON from Cloud Storage
and serves a dashboard via Flask.
"""

import json
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

from flask import Flask, jsonify, render_template, abort

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("nskk-web")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
JST = timezone(timedelta(hours=9))
GCS_BUCKET = os.environ.get("GCS_BUCKET", "nskk-attendance-data")
GCS_OBJECT = "attendance_latest.json"
LOCAL_FALLBACK = "/tmp/attendance_latest.json"

# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_attendance_data() -> Optional[dict]:
    """
    Load attendance JSON from Cloud Storage.
    Falls back to LOCAL_FALLBACK path when GCS_BUCKET env var is not set
    (local development).
    """
    # Try GCS first
    try:
        from google.cloud import storage as gcs  # type: ignore
        client = gcs.Client()
        bucket = client.bucket(GCS_BUCKET)
        blob = bucket.blob(GCS_OBJECT)
        data = json.loads(blob.download_as_text(encoding="utf-8"))
        logger.info("Loaded data from gs://%s/%s", GCS_BUCKET, GCS_OBJECT)
        return data
    except Exception as exc:
        logger.warning("Failed to load from GCS: %s — trying local fallback", exc)

    # Local development fallback
    if os.path.exists(LOCAL_FALLBACK):
        with open(LOCAL_FALLBACK, encoding="utf-8") as f:
            data = json.load(f)
        logger.info("Loaded data from local fallback: %s", LOCAL_FALLBACK)
        return data

    logger.error("No data source available (GCS: failed, local: %s missing).", LOCAL_FALLBACK)
    return None


def _format_updated_at(iso_str: Optional[str]) -> str:
    """Return a human-readable JST timestamp string."""
    if not iso_str:
        return "不明"
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        dt_jst = dt.astimezone(JST)
        return dt_jst.strftime("%Y年%m月%d日 %H:%M JST")
    except ValueError:
        return iso_str


# ---------------------------------------------------------------------------
# Flask application
# ---------------------------------------------------------------------------

app = Flask(__name__)


@app.route("/health")
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/api/data")
def api_data():
    """Return raw attendance JSON (for debugging / API consumers)."""
    data = load_attendance_data()
    if data is None:
        return jsonify({"error": "データが取得できませんでした。"}), 503
    return jsonify(data), 200


@app.route("/")
def index():
    """Main dashboard page."""
    data = load_attendance_data()

    if data is None:
        return render_template(
            "index.html",
            error="出欠データがまだ生成されていません。スクレイパーを先に実行してください。",
            members=[],
            summary={},
            updated_at="",
        )

    members = data.get("members", [])
    summary = data.get("summary", {})
    updated_at = _format_updated_at(data.get("updated_at"))

    # Enrich members with display-friendly fields
    for m in members:
        # Attendance label
        if m.get("attended") is True:
            m["attendance_label"] = "出席"
            m["attendance_badge"] = "success"
        elif m.get("attended") is False:
            m["attendance_label"] = "欠席"
            m["attendance_badge"] = "danger"
        else:
            m["attendance_label"] = "未回答"
            m["attendance_badge"] = "secondary"

        # attendance_rate display (% or -)
        rate = m.get("attendance_rate")
        m["attendance_rate_pct"] = f"{rate * 100:.0f}%" if rate is not None else "-"

        # Pre-meeting label
        pm = m.get("pre_meeting_participated")
        m["pre_meeting_label"] = "参加" if pm is True else ("不参加" if pm is False else "-")

        # Follow-up label
        fu = m.get("followup_participated")
        m["followup_label"] = "参加" if fu is True else ("不参加" if fu is False else "-")

    return render_template(
        "index.html",
        error=None,
        members=members,
        summary=summary,
        updated_at=updated_at,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, debug=False)
