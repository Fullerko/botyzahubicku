"""Throttled Google Sheets retry worker.

The immediate paid-order export remains unchanged. This scheduler only catches
missed/failed paid orders in small batches, spread across the hour.
"""
import atexit
import os
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from .google_sheets_sync import sync_paid_orders_to_google_sheets

_scheduler = None


def start_google_sheets_scheduler(app):
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    if os.environ.get("GOOGLE_SHEETS_ENABLED", "1").strip().lower() in {"0", "false", "no", "off"}:
        app.logger.info("Google Sheets order sync is disabled.")
        return None

    credentials_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
    has_credentials = bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()) or bool(
        credentials_file and os.path.isfile(credentials_file)
    )
    if not has_credentials:
        app.logger.info("Google Sheets order sync is waiting for service-account credentials.")
        return None

    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return None

    def job():
        with app.app_context():
            try:
                # Small catch-up batch prevents a large burst of database and
                # Sheets API work. Paid orders are also exported immediately
                # by the payment endpoint, so this is only a safety net.
                result = sync_paid_orders_to_google_sheets(limit=5)
                app.logger.info("Google Sheets staggered retry result: %s", result)
                if not result.get("ok"):
                    app.logger.error("Google Sheets staggered retry reported errors: %s", result)
            except Exception:
                app.logger.exception("Google Sheets staggered retry crashed")

    scheduler = BackgroundScheduler(timezone="Europe/Prague")
    scheduler.add_job(
        job,
        trigger="interval",
        minutes=10,
        jitter=120,
        id="google_sheets_paid_order_sync_staggered",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=900,
        next_run_time=datetime.now() + timedelta(minutes=3),
    )
    scheduler.start()
    _scheduler = scheduler
    atexit.register(lambda: scheduler.shutdown(wait=False) if scheduler.running else None)
    app.logger.info(
        "Google Sheets retry scheduler started: first run in 3 minutes, "
        "then every 10 minutes with up to 2 minutes jitter; maximum 5 orders per run."
    )
    return scheduler
