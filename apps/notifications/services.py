import logging
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils.translation import gettext, override

from .models import Notification
from .sms import SMSBackendError

logger = logging.getLogger(__name__)


def _safe_link(link):
    if not link:
        return ""
    value = str(link).strip()
    parsed = urlsplit(value)
    if ("\\" in value or any(ord(char) < 32 for char in value) or not value.startswith("/")
            or value.startswith("//") or parsed.scheme or parsed.netloc):
        return ""
    return value[:500]


def notify(user, kind, title, body, link="", dedupe_key=None):
    """Create an in-app notification and optionally dispatch an eligible SMS."""
    if not user or not getattr(user, "pk", None):
        raise ValueError("A saved recipient is required")
    with override(getattr(user, "language", "en") or "en"):
        values = {
            "kind": str(kind)[:64],
            "title": gettext(str(title))[:200],
            "body": gettext(str(body))[:2000],
            "link": _safe_link(link),
        }
    key = str(dedupe_key)[:255] if dedupe_key is not None else None
    if key is not None:
        try:
            with transaction.atomic():
                notification, created = Notification.objects.get_or_create(
                    user=user, dedupe_key=key, defaults=values)
        except IntegrityError:
            notification = Notification.objects.get(user=user, dedupe_key=key)
            created = False
    else:
        notification = Notification.objects.create(user=user, **values)
        created = True

    if created:
        phone = getattr(user, "phone", "")
        kinds = getattr(settings, "SMS_NOTIFICATION_KINDS", ())
        if isinstance(kinds, str):
            kinds = (kinds,)
        if phone and getattr(user, "sms_enabled", False) and values["kind"] in kinds:
            try:
                from .sms import send_sms
                send_sms(phone, f'{values["title"]}: {values["body"]}')
            except SMSBackendError as error:
                logger.warning("SMS delivery failed for notification kind %s: %s", values["kind"], error)
    return notification


def notify_report_returned(user, report_id, link="/reports/"):
    with override(getattr(user, "language", "en") or "en"):
        return notify(
            user, "report_returned", gettext("Report returned for changes"),
            gettext("Your report was returned. Please review it and make the requested changes."),
            link, f"report-returned:{report_id}",
        )


def notify_sale_decision(user, sale_id, approved, link="/"):
    with override(getattr(user, "language", "en") or "en"):
        kind = "sale_approved" if approved else "sale_rejected"
        title = gettext("Sale approved" if approved else "Sale rejected")
        body = gettext("Your sale has been approved." if approved else "Your sale was rejected. Please review the decision.")
        return notify(user, kind, title, body, link, f"{kind}:{sale_id}")


def notify_leave_decision(user, leave_id, approved, link="/"):
    with override(getattr(user, "language", "en") or "en"):
        kind = "leave_approved" if approved else "leave_rejected"
        title = gettext("Leave request approved" if approved else "Leave request rejected")
        body = gettext("Your leave request has been approved." if approved else "Your leave request was rejected.")
        return notify(user, kind, title, body, link, f"{kind}:{leave_id}")


def notify_followup_assigned(user, followup_id, due_date, link="/followups/"):
    with override(getattr(user, "language", "en") or "en"):
        body = gettext("A follow-up has been assigned to you, due %(date)s.") % {"date": due_date}
        return notify(
            user, "followup_assigned", gettext("New follow-up assigned"),
            body, link, f"followup-assigned:{followup_id}",
        )
