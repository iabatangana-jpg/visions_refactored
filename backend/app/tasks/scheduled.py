"""
Visions Talents — Scheduled Background Tasks
=============================================
Celery tasks that run automatically on a schedule.

Task schedule:
  - 1st working day of each month, 08:00 Kigali time:
      Send monthly review notification to all active employers

  - 14th of each month, 08:00:
      7-day warning before the 15th RRA deadline

  - 13th of each month, 08:00:
      48-hour warning

  - 14th of each month, 18:00:
      Final 24-hour warning

  - Daily at 06:00:
      Check for employers with stale onboarding (started but not completed)

How to run locally for testing:
  celery -A app.tasks.scheduled worker --loglevel=info
  celery -A app.tasks.scheduled beat --loglevel=info

In Docker, the worker and scheduler containers handle this automatically.
"""

import logging
from datetime import datetime, date, timedelta
from celery import Celery
from celery.schedules import crontab

logger = logging.getLogger(__name__)

# ── Celery app ────────────────────────────────────────────────────────────────
# The broker and result backend are set via environment variables.
# In Docker Compose, REDIS_URL=redis://redis:6379/0

import os
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

celery_app = Celery(
    "visions_tasks",
    broker=REDIS_URL,
    backend=REDIS_URL,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Africa/Kigali",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,          # Only acknowledge after completion (safer)
    worker_prefetch_multiplier=1, # Process one task at a time
)


# ── Beat schedule (the cron-like timer) ──────────────────────────────────────

celery_app.conf.beat_schedule = {

    # Monthly review notification — 1st of every month at 8am Kigali
    "monthly-review-notification": {
        "task":     "app.tasks.scheduled.send_monthly_review_notifications",
        "schedule": crontab(hour=8, minute=0, day_of_month=1),
    },

    # RRA deadline reminders
    "deadline-reminder-7-days": {
        "task":     "app.tasks.scheduled.send_deadline_reminder",
        "schedule": crontab(hour=8, minute=0, day_of_month=8),
        "kwargs":   {"days_before": 7},
    },
    "deadline-reminder-3-days": {
        "task":     "app.tasks.scheduled.send_deadline_reminder",
        "schedule": crontab(hour=8, minute=0, day_of_month=12),
        "kwargs":   {"days_before": 3},
    },
    "deadline-reminder-1-day": {
        "task":     "app.tasks.scheduled.send_deadline_reminder",
        "schedule": crontab(hour=8, minute=0, day_of_month=14),
        "kwargs":   {"days_before": 1},
    },

    # Daily stale onboarding check — 6am every day
    "check-stale-onboarding": {
        "task":     "app.tasks.scheduled.check_stale_onboarding",
        "schedule": crontab(hour=6, minute=0),
    },

    # Daily operator digest — 7am every day
    "operator-daily-digest": {
        "task":     "app.tasks.scheduled.send_operator_digest",
        "schedule": crontab(hour=7, minute=0),
    },
}


# ── Helper: get DB session inside a task ─────────────────────────────────────

def get_db_session():
    """
    Returns a SQLAlchemy session for use inside Celery tasks.
    Import here to avoid circular imports.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    engine = create_engine(os.getenv("DATABASE_URL"))
    Session = sessionmaker(bind=engine)
    return Session()


# ── Monthly review notification ───────────────────────────────────────────────

@celery_app.task(bind=True, max_retries=3, default_retry_delay=300)
def send_monthly_review_notifications(self):
    """
    Sent on the 1st of every month.
    Creates a notification record for each active employer
    and optionally sends email/WhatsApp.
    """
    now    = datetime.now()
    period = f"{now.year}-{now.month:02d}"

    logger.info("Starting monthly review notifications for period %s", period)

    try:
        db = get_db_session()
        from app.models.database import Employer, Notification, MonthlyReview

        # Find all active employers who have not yet responded this period
        responded_ids = {
            r.employer_id
            for r in db.query(MonthlyReview).filter(MonthlyReview.period == period).all()
        }

        employers = db.query(Employer).filter(
            Employer.is_active == True,
            Employer.onboarding_status == "active",
        ).all()

        sent = 0
        for employer in employers:
            if employer.id in responded_ids:
                continue   # Already responded this month

            # Create in-app notification
            notif = Notification(
                employer_id=employer.id,
                type="monthly",
                title=f"Monthly review — {now.strftime('%B %Y')}",
                message=(
                    f"The new payroll period has started. "
                    f"Please confirm whether your employer or employee "
                    f"information has changed for {now.strftime('%B %Y')}."
                ),
            )
            db.add(notif)
            sent += 1

            # TODO: send email
            # send_email.delay(employer.email, "Monthly payroll review", ...)

            # TODO: send WhatsApp if phone registered
            # if employer.phone_number:
            #     send_whatsapp.delay(employer.phone_number, ...)

        db.commit()
        logger.info("Monthly review notifications sent to %d employers", sent)
        return {"period": period, "sent": sent}

    except Exception as exc:
        logger.exception("Failed to send monthly review notifications")
        db.rollback()
        raise self.retry(exc=exc)

    finally:
        db.close()


# ── RRA deadline reminders ────────────────────────────────────────────────────

@celery_app.task(bind=True, max_retries=3, default_retry_delay=300)
def send_deadline_reminder(self, days_before: int = 7):
    """
    Send a deadline reminder to employers who have not yet declared.
    days_before: how many days before the 15th deadline this reminder is for.
    """
    now    = datetime.now()
    period = f"{now.year}-{now.month:02d}"
    deadline = date(now.year, now.month, 15)

    logger.info("Sending %d-day deadline reminder for %s", days_before, period)

    try:
        db = get_db_session()
        from app.models.database import Employer, PayrollPeriod, Notification

        # Find employers who have NOT declared this period yet
        declared_ids = {
            p.employer_id
            for p in db.query(PayrollPeriod).filter(
                PayrollPeriod.period_year == now.year,
                PayrollPeriod.period_month == now.month,
                PayrollPeriod.status == "declared",
            ).all()
        }

        employers = db.query(Employer).filter(
            Employer.is_active == True,
            Employer.onboarding_status == "active",
        ).all()

        sent = 0
        for employer in employers:
            if employer.id in declared_ids:
                continue  # Already declared — no reminder needed

            notif = Notification(
                employer_id=employer.id,
                type="deadline",
                title=f"RRA declaration due in {days_before} day{'s' if days_before != 1 else ''}",
                message=(
                    f"Your {now.strftime('%B %Y')} payroll declaration is due on "
                    f"{deadline.strftime('%d %B %Y')} ({days_before} days remaining). "
                    f"Please log in to complete your declaration."
                ),
            )
            db.add(notif)
            sent += 1

        db.commit()
        logger.info("Deadline reminders sent to %d employers (%d days before)", sent, days_before)
        return {"period": period, "days_before": days_before, "sent": sent}

    except Exception as exc:
        logger.exception("Failed to send deadline reminders")
        db.rollback()
        raise self.retry(exc=exc)

    finally:
        db.close()


# ── Stale onboarding check ────────────────────────────────────────────────────

@celery_app.task(bind=True, max_retries=2)
def check_stale_onboarding(self):
    """
    Find employers who started onboarding but never completed it.
    After 3 days incomplete, send a gentle reminder.
    After 7 days, flag for the operator dashboard.
    """
    try:
        db = get_db_session()
        from app.models.database import Employer, Notification

        cutoff_3  = datetime.now() - timedelta(days=3)
        cutoff_7  = datetime.now() - timedelta(days=7)

        stale_3 = db.query(Employer).filter(
            Employer.onboarding_status == "incomplete",
            Employer.created_at <= cutoff_3,
            Employer.created_at > cutoff_7,
        ).all()

        stale_7 = db.query(Employer).filter(
            Employer.onboarding_status == "incomplete",
            Employer.created_at <= cutoff_7,
        ).all()

        for employer in stale_3:
            notif = Notification(
                employer_id=employer.id,
                type="info",
                title="Complete your profile",
                message=(
                    f"You started setting up your payroll account 3 days ago "
                    f"but haven't finished yet. Log in to complete your profile — "
                    f"it only takes a few minutes."
                ),
            )
            db.add(notif)

        db.commit()
        logger.info("Stale onboarding: %d at 3 days, %d at 7 days", len(stale_3), len(stale_7))
        return {"stale_3": len(stale_3), "stale_7": len(stale_7)}

    except Exception as exc:
        logger.exception("Stale onboarding check failed")
        raise self.retry(exc=exc)

    finally:
        db.close()


# ── Operator daily digest ─────────────────────────────────────────────────────

@celery_app.task(bind=True, max_retries=2)
def send_operator_digest(self):
    """
    Daily summary for the Visions Talents team:
    - How many employers are active
    - How many declarations are pending for the current month
    - How many employers have not responded to the monthly review
    - Any accounts locked out due to failed logins
    Sent to the operator email address at 7am every day.
    """
    now    = datetime.now()
    period = f"{now.year}-{now.month:02d}"

    try:
        db = get_db_session()
        from app.models.database import Employer, PayrollPeriod, MonthlyReview

        total_active  = db.query(Employer).filter(Employer.is_active == True).count()
        declared      = db.query(PayrollPeriod).filter(
            PayrollPeriod.period_year == now.year,
            PayrollPeriod.period_month == now.month,
            PayrollPeriod.status == "declared",
        ).count()
        reviewed = db.query(MonthlyReview).filter(
            MonthlyReview.period == period
        ).count()

        digest = {
            "date":            now.strftime("%Y-%m-%d"),
            "period":          period,
            "active_employers":total_active,
            "declared":        declared,
            "pending":         total_active - declared,
            "reviewed":        reviewed,
            "not_reviewed":    total_active - reviewed,
        }

        # TODO: send digest email to operators
        # send_email(OPERATOR_EMAIL, f"Daily digest {now.strftime('%d %b')}", digest)

        logger.info("Operator digest: %s", digest)
        return digest

    except Exception as exc:
        logger.exception("Operator digest failed")
        raise self.retry(exc=exc)

    finally:
        db.close()


# ── Manual trigger helpers (for testing) ─────────────────────────────────────

def trigger_monthly_review_now():
    """
    Call this to manually trigger the monthly review notification.
    Useful for testing or if the scheduler missed a run.

    Usage from Python shell:
        from app.tasks.scheduled import trigger_monthly_review_now
        trigger_monthly_review_now()
    """
    result = send_monthly_review_notifications.delay()
    logger.info("Monthly review task queued: task_id=%s", result.id)
    return result.id


def trigger_deadline_reminder_now(days_before: int = 7):
    """
    Manually trigger a deadline reminder.

    Usage:
        from app.tasks.scheduled import trigger_deadline_reminder_now
        trigger_deadline_reminder_now(days_before=3)
    """
    result = send_deadline_reminder.delay(days_before=days_before)
    logger.info("Deadline reminder queued: days_before=%d task_id=%s", days_before, result.id)
    return result.id
