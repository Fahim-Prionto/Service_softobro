import ipaddress

from django.conf import settings


def _ip(request):
    if request is None:
        return None
    raw = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() if settings.USE_X_FORWARDED_FOR else ""
    raw = raw or request.META.get("REMOTE_ADDR", "")
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


def log(who, action, obj=None, summary="", **details):
    """log(request_or_user, "ACTION", object, "what happened", key=value...)"""
    from .models import AuditLog
    request = details.pop("_request", None)
    if who is not None and hasattr(who, "META"):
        request, who = who, getattr(who, "user", None)
    actor = who if who is not None and getattr(who, "pk", None) else None
    AuditLog.objects.create(
        actor=actor, actor_name=(actor.display_name if actor else str(details.get("username", "")))[:150],
        action=action, target_type=obj.__class__.__name__ if obj is not None else "",
        target_id=str(obj.pk) if obj is not None and obj.pk else "", summary=summary[:300],
        details=details, ip=_ip(request))
