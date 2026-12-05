"""Low-memory periodic worker for email campaigns.

The scheduler first performs a cheap EXISTS query. It imports the campaign
sender and loads recipient/attachment data only when there is actual work.
"""

import atexit
import os

from apscheduler.schedulers.background import BackgroundScheduler

_scheduler = None


def start_emailing_scheduler(app):
    """Start one lightweight background worker for queued email campaigns."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    # Do not start a second scheduler in the Werkzeug reloader parent.
    if app.debug and os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
        return None

    def run_batch():
        try:
            # Keep the no-work path cheap: do not import the large emailing
            # service module or load campaign/recipient/attachment objects.
            with app.app_context():
                from . import db
                from .models import EmailCampaign, EmailCampaignRecipient

                has_pending_work = (
                    db.session.query(EmailCampaign.id)
                    .filter(EmailCampaign.status.in_(('queued', 'sending')))
                    .filter(
                        EmailCampaign.recipients.any(
                            EmailCampaignRecipient.status == 'pending'
                        )
                    )
                    .first()
                )

                if not has_pending_work:
                    return

                from .emailing_service import send_campaign_batch

                # Smaller batches limit peak memory from ORM objects, rendered
                # messages and campaign attachments on the 512 MB Render plan.
                batch_size = max(1, min(5, int(os.environ.get('EMAILING_SCHEDULER_BATCH_SIZE', '5') or 5)))
                result = send_campaign_batch(limit=batch_size)
                if result and (result.get('sent') or result.get('failed') or result.get('skipped')):
                    app.logger.info('Email campaign batch result: %s', result)
        except Exception as exc:
            try:
                app.logger.exception('Emailing scheduler failed: %s', exc)
            except Exception:
                print('Emailing scheduler failed:', exc)

    scheduler = BackgroundScheduler(timezone='Europe/Prague')
    scheduler.add_job(
        run_batch,
        'interval',
        seconds=60,
        id='emailing_send_batch',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    _scheduler = scheduler
    atexit.register(lambda: scheduler.shutdown(wait=False))
    app.logger.info('Emailing scheduler started with low-memory batch size.')
    return _scheduler
