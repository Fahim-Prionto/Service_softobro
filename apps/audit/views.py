from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render

from apps.accounts.exports import xlsx_response
from .models import AuditLog


@login_required
def audit_list(request):
    if request.user.role != "SUPER_ADMIN":
        raise PermissionDenied
    qs = AuditLog.objects.all()
    action, q, d_from, d_to = (request.GET.get(k, "") for k in ("action", "q", "from", "to"))
    if action:
        qs = qs.filter(action=action)
    if q:
        qs = qs.filter(Q(actor_name__icontains=q) | Q(summary__icontains=q))
    try:
        if d_from:
            qs = qs.filter(created_at__date__gte=d_from)
        if d_to:
            qs = qs.filter(created_at__date__lte=d_to)
    except Exception:
        pass
    if request.GET.get("export") == "xlsx":
        return xlsx_response(request, "audit-log", ["Time", "Who", "Action", "What", "Details", "IP"],
                             ([l.created_at, l.actor_name, l.action, l.summary, str(l.details), l.ip or ""] for l in qs),
                             "audit log")
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    actions = AuditLog.objects.order_by("action").values_list("action", flat=True).distinct()
    return render(request, "audit/list.html", {"page": page, "actions": actions, "action": action, "q": q,
                                               "d_from": d_from, "d_to": d_to})
