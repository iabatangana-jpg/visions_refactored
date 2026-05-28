"""
Visions Talents — Alerting System
====================================
Affordable alerting using free/low-cost services.
No paid monitoring service required.

Alert channels (configure via .env):
  1. Email via SMTP (Gmail free tier, or any SMTP)
  2. Slack/Discord webhook (both free)
  3. Uptime Robot (free tier — pings /health every 5 minutes)

What triggers an alert:
  - Application error rate spike (5+ errors in 5 minutes)
  - Payroll calculation failure
  - Database connection failure
  - A user's account locked out (possible attack)
  - Celery task failure (scheduled notification not sent)
  - Health check endpoint returns non-200

Cost: €0/month using Gmail SMTP + free Slack/Discord webhook.
"""

import logging
import os
import smtplib
import time
import urllib.request
import urllib.parse
import json
from collections import defaultdict, deque
from datetime import datetime, timezone
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from threading import Lock

logger = logging.getLogger("visions.alerts")


# ── Configuration (all from .env) ─────────────────────────────────────────────

ALERT_EMAIL_TO      = os.getenv("ALERT_EMAIL_TO", "")
ALERT_EMAIL_FROM    = os.getenv("ALERT_EMAIL_FROM", "")
ALERT_EMAIL_PASS    = os.getenv("ALERT_EMAIL_PASSWORD", "")
SMTP_HOST           = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT           = int(os.getenv("SMTP_PORT", "465"))
SMTP_USE_SSL        = os.getenv("SMTP_USE_SSL", "true").lower() == "true"
SLACK_WEBHOOK_URL   = os.getenv("SLACK_WEBHOOK_URL", "")         # optional
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")       # optional
APP_NAME            = os.getenv("APP_NAME", "Visions Talents Payroll")
APP_URL             = os.getenv("DOMAIN", "payroll.visionstalents.com")

# Alert suppression: don't repeat the same alert within this many seconds
ALERT_COOLDOWN_SECS = int(os.getenv("ALERT_COOLDOWN_SECS", "300"))   # 5 minutes

# Error rate threshold: alert if this many errors in this window
ERROR_RATE_COUNT    = int(os.getenv("ERROR_RATE_COUNT", "5"))
ERROR_RATE_WINDOW   = int(os.getenv("ERROR_RATE_WINDOW_SECS", "300"))  # 5 minutes


# ── Alert deduplication ───────────────────────────────────────────────────────

_last_alert: dict = {}
_alert_lock  = Lock()
_error_times: deque = deque()   # sliding window of error timestamps


def _should_alert(alert_key: str) -> bool:
    """Return True if this alert should fire (not suppressed by cooldown)."""
    with _alert_lock:
        last = _last_alert.get(alert_key, 0)
        if time.time() - last > ALERT_COOLDOWN_SECS:
            _last_alert[alert_key] = time.time()
            return True
        return False


# ── Delivery functions ────────────────────────────────────────────────────────

def _send_email(subject: str, body: str) -> bool:
    """Send alert via Gmail SMTP. Returns True on success."""
    if not all([ALERT_EMAIL_TO, ALERT_EMAIL_FROM, ALERT_EMAIL_PASS]):
        return False
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"[{APP_NAME}] {subject}"
        msg["From"]    = ALERT_EMAIL_FROM
        msg["To"]      = ALERT_EMAIL_TO
        msg.attach(MIMEText(body, "plain"))

        if SMTP_USE_SSL:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=10) as server:
                server.login(ALERT_EMAIL_FROM, ALERT_EMAIL_PASS)
                server.sendmail(ALERT_EMAIL_FROM, ALERT_EMAIL_TO, msg.as_string())
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
                server.starttls()
                server.login(ALERT_EMAIL_FROM, ALERT_EMAIL_PASS)
                server.sendmail(ALERT_EMAIL_FROM, ALERT_EMAIL_TO, msg.as_string())
        logger.info("Alert email sent", extra={"subject": subject})
        return True
    except Exception as e:
        logger.error("Failed to send alert email: %s", str(e))
        return False


def _send_webhook(message: str, level: str = "warning") -> bool:
    """Send alert to Slack or Discord webhook."""
    sent = False

    # Slack format
    if SLACK_WEBHOOK_URL:
        try:
            emoji = {"info": ":information_source:", "warning": ":warning:", "error": ":red_circle:"}.get(level, ":warning:")
            payload = json.dumps({"text": f"{emoji} *{APP_NAME}*\n{message}"}).encode()
            req = urllib.request.Request(
                SLACK_WEBHOOK_URL,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=5)
            sent = True
        except Exception as e:
            logger.error("Slack webhook failed: %s", str(e))

    # Discord format
    if DISCORD_WEBHOOK_URL:
        try:
            colors = {"info": 3447003, "warning": 16776960, "error": 15158332}
            payload = json.dumps({
                "embeds": [{
                    "title":       f"{APP_NAME} — Alert",
                    "description": message,
                    "color":       colors.get(level, 16776960),
                    "timestamp":   datetime.now(timezone.utc).isoformat(),
                }]
            }).encode()
            req = urllib.request.Request(
                DISCORD_WEBHOOK_URL,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=5)
            sent = True
        except Exception as e:
            logger.error("Discord webhook failed: %s", str(e))

    return sent


def _alert(key: str, subject: str, body: str, level: str = "warning"):
    """
    Internal: send alert via all configured channels if not suppressed.
    Never raises — alerting failures must not crash the application.
    """
    if not _should_alert(key):
        return
    try:
        _send_email(subject, body)
        _send_webhook(body, level)
        logger.warning("ALERT fired: %s", subject, extra={"alert_key": key, "level": level})
    except Exception as e:
        logger.error("Alerting system failure: %s", str(e))


# ── Public alert functions ────────────────────────────────────────────────────

def alert_error_spike():
    """
    Call from the global exception handler.
    Tracks error rate and alerts if too many errors in a short window.
    """
    now = time.time()
    _error_times.append(now)
    # Remove errors outside the window
    while _error_times and _error_times[0] < now - ERROR_RATE_WINDOW:
        _error_times.popleft()

    if len(_error_times) >= ERROR_RATE_COUNT:
        _alert(
            key="error_spike",
            subject=f"Error spike: {len(_error_times)} errors in {ERROR_RATE_WINDOW//60} minutes",
            body=(
                f"The application at {APP_URL} has logged {len(_error_times)} errors "
                f"in the past {ERROR_RATE_WINDOW//60} minutes.\n\n"
                f"Last error time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n\n"
                f"Check logs with:\n"
                f"  docker compose logs api --tail=50\n"
                f"  docker compose exec api grep ERROR /app/logs/error.log | tail -20"
            ),
            level="error",
        )


def alert_db_failure(error_detail: str):
    """Alert when the database becomes unreachable."""
    _alert(
        key="db_failure",
        subject="Database connection failure",
        body=(
            f"The database at {APP_URL} is not responding.\n\n"
            f"Error: {error_detail}\n\n"
            f"Recovery steps:\n"
            f"  docker compose ps\n"
            f"  docker compose restart db\n"
            f"  docker compose logs db --tail=30"
        ),
        level="error",
    )


def alert_payroll_failure(employer_id: int, error_detail: str):
    """Alert when a payroll calculation fails."""
    _alert(
        key=f"payroll_fail_{employer_id}",
        subject=f"Payroll calculation failure — employer {employer_id}",
        body=(
            f"A payroll calculation failed for employer_id={employer_id}.\n\n"
            f"Error: {error_detail}\n\n"
            f"The employer may have seen an error message. Check the audit log."
        ),
        level="error",
    )


def alert_account_lockout(identifier: str):
    """Alert when an account is locked due to repeated failed logins."""
    masked = identifier[:3] + "***" if "@" not in identifier else identifier.split("@")[0][:2] + "***@" + identifier.split("@")[1]
    _alert(
        key=f"lockout_{identifier[:8]}",
        subject="Account lockout — possible brute force attempt",
        body=(
            f"Account {masked} has been locked after repeated failed login attempts.\n\n"
            f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n\n"
            f"If this is unexpected, check for automated login attempts from a single IP.\n"
            f"Review logs: docker compose exec api grep 'Failed login' /app/logs/app.log | tail -20"
        ),
        level="warning",
    )


def alert_celery_failure(task_name: str, error_detail: str):
    """Alert when a scheduled Celery task fails."""
    _alert(
        key=f"celery_{task_name}",
        subject=f"Scheduled task failed: {task_name}",
        body=(
            f"The scheduled task '{task_name}' failed.\n\n"
            f"Error: {error_detail}\n\n"
            f"This may mean monthly review notifications or deadline reminders were not sent.\n"
            f"Check: docker compose logs scheduler --tail=30"
        ),
        level="error",
    )


def alert_startup(version: str = "2.0.0"):
    """Send a startup notification (info level — good for confirming deployments)."""
    _alert(
        key="startup",
        subject=f"Application started — v{version}",
        body=(
            f"{APP_NAME} v{version} started successfully.\n"
            f"URL: https://{APP_URL}\n"
            f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"
        ),
        level="info",
    )


# ── Health check endpoint data ────────────────────────────────────────────────

def get_health_status(db_ok: bool, redis_ok: bool) -> dict:
    """
    Returns structured health data for the /health endpoint.
    Used by Uptime Robot (free) to monitor the app every 5 minutes.
    If /health returns non-200, Uptime Robot sends you an email alert.

    Set up at: https://uptimerobot.com (free tier = 50 monitors)
    Add monitor: HTTP(s) | https://payroll.visionstalents.com/health
    Alert contact: your email address
    """
    overall = "ok" if (db_ok and redis_ok) else "degraded"
    return {
        "status":    overall,
        "version":   "2.0.0",
        "database":  "ok" if db_ok  else "error",
        "redis":     "ok" if redis_ok else "error",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
