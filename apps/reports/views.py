from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.exports import xlsx_response
from apps.audit.services import log
from apps.attendance.services import attendance_for_users
from apps.notifications.services import notify_report_returned
from apps.visits.models import Visit
from .forms import ReportForm
from .models import DailyReport

S = DailyReport.Status
MAX_DAYS_BACK = 7


def _parse(day):
    try:
        return date.fromisoformat(day)
    except ValueError:
        raise Http404


def visible_reports(user):
    return user.scope(DailyReport.objects.select_related("user", "reviewed_by"), "user")


@login_required
def report_today(request):
    return redirect("report_edit", day=timezone.localdate().isoformat())


@login_required
def report_list(request):
    return render(request, "reports/list.html", {"reports": DailyReport.objects.filter(user=request.user)[:60],
                                                  "today": timezone.localdate()})


@login_required
def report_edit(request, day):
    d, today = _parse(day), timezone.localdate()
    if d > today or (today - d).days > MAX_DAYS_BACK:
        raise Http404
    report = DailyReport.objects.filter(user=request.user, date=d).first() or DailyReport(user=request.user, date=d)
    if not report.is_editable:
        return redirect("report_detail", pk=report.pk)
    form = ReportForm(request.POST or None, instance=report)
    if request.method == "POST" and form.is_valid():
        rep = form.save(commit=False)
        if request.POST.get("action") == "submit":
            if not rep.summary.strip():
                form.add_error("summary", _("Write a short summary before submitting."))
            elif report.visits().filter(check_out_at__isnull=True).exists():
                form.add_error(None, _("You still have an open visit on this day. Check out first."))
            else:
                rep.status, rep.submitted_at = S.SUBMITTED, timezone.now()
                rep.save()
                messages.success(request, _("Report submitted.") + (_(" (marked late)") if rep.is_late else ""))
                return redirect("report_detail", pk=rep.pk)
        else:
            rep.save()
            messages.success(request, _("Draft saved."))
            return redirect("report_edit", day=day)
    attendance = attendance_for_users([request.user.pk], d)[request.user.pk]
    return render(request, "reports/edit.html", {
        "form": form, "r": report, "visits": report.visits(), "attendance": attendance,
    })


@login_required
def report_detail(request, pk):
    r = get_object_or_404(visible_reports(request.user), pk=pk)
    me = request.user
    return render(request, "reports/detail.html", {
        "r": r, "visits": r.visits(), "mine": r.user_id == me.pk,
        "can_review": (
            me.role != "DIV_MANAGER"
            and r.status == S.SUBMITTED and r.user_id != me.pk and me.can_manage(r.user)
        ),
        "attendance": attendance_for_users([r.user_id], r.date)[r.user_id]})


@login_required
@require_POST
def report_review(request, pk):
    r = get_object_or_404(visible_reports(request.user), pk=pk)
    if r.user_id == request.user.pk or not request.user.can_manage(r.user):
        raise PermissionDenied
    comment, action = request.POST.get("comment", "").strip(), request.POST.get("action")
    if r.status != S.SUBMITTED:
        messages.error(request, _("This report is not waiting for review."))
    elif action == "return" and not comment:
        messages.error(request, _("Please write a comment explaining what to change."))
    elif action in ("approve", "return"):
        r.status = S.APPROVED if action == "approve" else S.RETURNED
        r.manager_comment, r.reviewed_by, r.reviewed_at = comment, request.user, timezone.now()
        r.save()
        log(request, "REPORT_APPROVE" if action == "approve" else "REPORT_RETURN", r,
            f"{'Approved' if action == 'approve' else 'Returned'} report of {r.user.display_name} for {r.date}", comment=comment)
        if action == "return":
            notify_report_returned(r.user, r.pk, f"/reports/{r.pk}/")
        messages.success(request, _("Report approved.") if action == "approve" else _("Report returned to the sender."))
    return redirect("report_detail", pk=pk)


@login_required
def report_team(request):
    """Team board for one day: who submitted, who is missing, what is waiting for review."""
    me, today = request.user, timezone.localdate()
    try:
        d = date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        d = today
    people = list(me.visible_users().exclude(pk=me.pk).filter(is_active=True)
                  .select_related("division", "district", "upazila").order_by("role", "first_name"))
    reports = {r.user_id: r for r in DailyReport.objects.filter(date=d, user__in=people)}
    attendance = attendance_for_users([person.pk for person in people], d)
    counts = dict(Visit.objects.filter(user__in=people, check_in_at__date=d).values_list("user")
                  .annotate(n=Count("id")))
    rows = [{"u": u, "report": reports.get(u.pk), "visits": counts.get(u.pk, 0),
             "attendance": attendance[u.pk]} for u in people]
    missing = sum(1 for r in rows if not (r["report"] and r["report"].status in (S.SUBMITTED, S.APPROVED)) and r["visits"])
    if request.GET.get("export") == "xlsx":
        return xlsx_response(request, "team-reports", ["Date", "Name", "Role", "Area", "Visits", "Attendance", "Report status", "Late", "Submitted at"], (
            [d, r["u"].display_name, r["u"].get_role_display(), r["u"].area_display, r["visits"],
             r["attendance"]["status"],
             r["report"].get_status_display() if r["report"] else "No report", "Yes" if r["report"] and r["report"].is_late else "",
             r["report"].submitted_at if r["report"] else ""] for r in rows), "team reports")
    return render(request, "reports/team.html", {
        "rows": rows, "d": d, "prev": d - timedelta(days=1),
        "next": d + timedelta(days=1) if d < today else None, "missing": missing})
