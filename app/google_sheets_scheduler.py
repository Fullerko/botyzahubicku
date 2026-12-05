"""Low-frequency retry worker for paid-order Google Sheets export."""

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
                result = sync_paid_orders_to_google_sheets(limit=1)
                app.logger.info("Google Sheets sync result: %s", result)
                if not result.get("ok"):
                    app.logger.error("Google Sheets sync reported errors: %s", result)
            except Exception:
                app.logger.exception("Google Sheets scheduled sync crashed")

    scheduler = BackgroundScheduler(timezone="Europe/Prague")
    scheduler.add_job(
        job,
        trigger="interval",
        minutes=15,
        id="google_sheets_paid_order_sync",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        next_run_time=datetime.now() + timedelta(minutes=15),
    )
    scheduler.start()
    _scheduler = scheduler
    atexit.register(lambda: scheduler.shutdown(wait=False) if scheduler.running else None)
    app.logger.info("Google Sheets sync scheduler started: first run in 15 minutes, then every 15 minutes; max 1 order per run.")
    return scheduler
