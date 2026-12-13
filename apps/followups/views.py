from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.notifications.services import notify_followup_assigned

from .forms import FollowUpForm
from .models import FollowUp

P = FollowUp.Status.PENDING


def base_qs(user):
    return user.scope(FollowUp.objects.select_related("client", "assigned_to", "assigned_by"), "assigned_to")


@login_required
def followup_list(request):
    me, today = request.user, timezone.localdate()
    has_team = bool(me.creatable_roles())
    scope = request.GET.get("scope", "mine") if has_team else "mine"
    qs = base_qs(me)
    qs = qs.filter(assigned_to=me) if scope == "mine" else qs.exclude(assigned_to=me)
    tabs = {"due": qs.filter(status=P, due_date__lte=today),
            "upcoming": qs.filter(status=P, due_date__gt=today),
            "closed": qs.exclude(status=P).order_by("-due_date")}
    tab = request.GET.get("tab", "due")
    tab = tab if tab in tabs else "due"
    page = Paginator(tabs[tab], 25).get_page(request.GET.get("page"))
    return render(request, "followups/list.html", {
        "page": page, "tab": tab, "scope": scope, "has_team": has_team,
        "counts": {k: v.count() for k, v in tabs.items()}})


@login_required
def followup_create(request):
    form = FollowUpForm(request.POST or None, user=request.user, initial={"client": request.GET.get("client")})
    if request.method == "POST" and form.is_valid():
        f = form.save(commit=False)
        f.assigned_by = request.user
        f.save()
        if f.assigned_to_id != request.user.pk:
            notify_followup_assigned(f.assigned_to, f.pk, f.due_date.isoformat(), "/followups/")
        messages.success(request, _("Follow-up scheduled for %(name)s.") % {
            "name": f.assigned_to.display_name})
        return redirect("followup_list")
    return render(request, "followups/form.html", {"form": form})


@login_required
@require_POST
def followup_done(request, pk):
    f = get_object_or_404(base_qs(request.user), pk=pk)
    if f.assigned_to_id != request.user.pk and not request.user.can_manage(f.assigned_to):
        raise PermissionDenied
    if f.status == P:
        f.status, f.completed_at = FollowUp.Status.DONE, timezone.now()
        f.result_note = request.POST.get("result_note", "")[:250]
        f.save()
        messages.success(request, _("Follow-up marked done."))
    return redirect(request.META.get("HTTP_REFERER") or "followup_list")


@login_required
@require_POST
def followup_cancel(request, pk):
    f = get_object_or_404(base_qs(request.user), pk=pk)
    if f.assigned_by_id != request.user.pk and not request.user.can_manage(f.assigned_to):
        raise PermissionDenied
    if f.status == P:
        f.status = FollowUp.Status.CANCELLED
        f.save(update_fields=["status"])
        messages.success(request, _("Follow-up cancelled."))
    return redirect(request.META.get("HTTP_REFERER") or "followup_list")
