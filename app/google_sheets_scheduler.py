"""Periodic retry worker for paid-order Google Sheets export."""

import atexit
import os
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from .google_sheets_sync import sync_paid_orders_to_google_sheets

_scheduler = None


def start_google_sheets_scheduler(app):
    global _scheduler
    if _scheduler is not None:
        return

    if os.environ.get("GOOGLE_SHEETS_ENABLED", "1").strip().lower() in {"0", "false", "no", "off"}:
        app.logger.info("Google Sheets order sync is disabled.")
        return

    credentials_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
    has_credentials = bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()) or bool(
        credentials_file and os.path.isfile(credentials_file)
    )
    if not has_credentials:
        app.logger.info(
            "Google Sheets order sync is waiting for GOOGLE_SERVICE_ACCOUNT_JSON in Render Environment."
        )
        return

    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return

    def job():
        with app.app_context():
            result = sync_paid_orders_to_google_sheets()
            if result.get("sent"):
                app.logger.info("Google Sheets order sync: %s", result)
            if not result.get("ok"):
                app.logger.error("Google Sheets order sync issue: %s", result)

    scheduler = BackgroundScheduler(timezone="Europe/Prague")
    scheduler.add_job(
        job,
        trigger="interval",
        minutes=60,
        next_run_time=datetime.now().astimezone() + timedelta(seconds=30),
        id="google_sheets_paid_order_sync",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    _scheduler = scheduler
    atexit.register(lambda: scheduler.shutdown(wait=False))
